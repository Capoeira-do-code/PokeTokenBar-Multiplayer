"""Run the Python side of a synchronisation over a real socket.

Started by the Swift check suite. Builds a ledger containing the "stale trade"
scenario from the specification, hosts a sync, and reports what it merged.

The point of the exercise: both implementations must reconcile the *same*
merged ledger into the *same* `stateHash`. If they disagree, neither commits -
so this test failing is the difference between catching a divergence in CI and
shipping two apps that refuse to sync with each other.

    python tools/sync_host.py
"""

from __future__ import annotations

import argparse
import json
import pathlib
import socket
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from poketokenbar.interop import crypto, invite, payloads, reconciler  # noqa: E402
from poketokenbar.interop import event as ev  # noqa: E402
from poketokenbar.interop import sync_protocol as sp  # noqa: E402
from poketokenbar.interop import sync_session, wire  # noqa: E402
from poketokenbar.interop.event import Watermarks  # noqa: E402
from poketokenbar.interop.event_ledger import EventLedger  # noqa: E402
from poketokenbar.interop.identity import WINDOWS  # noqa: E402

SESSION = "0f8fad5b-d9cb-469f-a165-70867728950e"
PROFILE = "aaaaaaaa-0000-4000-8000-000000000001"
MAC_DEV = "11111111-0000-4000-8000-000000000001"
WIN_DEV = "22222222-0000-4000-8000-000000000002"
OTHER_TRAINER = "bbbbbbbb-0000-4000-8000-00000000000b"
DRAGONITE = "aaaaaaaa-0000-4000-8000-00000000d001"
T0 = 1_750_000_000_000


def build_ledger() -> EventLedger:
    """Windows has committed a trade the Mac side has not seen."""
    ledger = EventLedger()
    clock = T0

    def add(device, type, payload):
        nonlocal clock
        clock += 60_000
        return ledger.append(PROFILE, device, clock, type, payload)

    # Shared history: the Mac hatched the Dragonite and did some coding.
    add(MAC_DEV, ev.POKEMON_HATCHED, payloads.pokemon_hatched(
        __import__("poketokenbar.interop.model", fromlist=["TradePokemon"]).TradePokemon(
            id=DRAGONITE, base_species_id=147, current_species_id=149,
            final_species_id=149, evolution_path=[147, 148, 149],
            planned_path=[147, 148, 149], stage_index=2, shiny=True,
            nature="adamant", rarity="rare", caught_at_ms=T0,
            original_trainer_id=PROFILE, original_platform="macos", graduated=False)))
    add(MAC_DEV, ev.USAGE_ACCRUED, payloads.usage_accrued(
        [payloads.UsageContribution.claude(f"pre-m{i}", f"pre-r{i}", 50_000_000)
         for i in range(2)], "claude"))

    # Then Windows traded it away, knowing only what it had merged by then.
    known = Watermarks({MAC_DEV: ledger.watermarks.get(MAC_DEV), WIN_DEV: 0})
    add(WIN_DEV, ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c001", proposal_hash="00" * 32,
        removed=[DRAGONITE], received=[], tokens_sent=0, tokens_received=0,
        remote_trainer_id=OTHER_TRAINER, remote_display_name="Ash",
        commit_certificate_hex="11" * 32, known_watermarks=known,
        protocol_version=1, committed_at_ms=T0 + 500_000))
    return ledger


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    host_key = crypto.generate_ephemeral()
    invite_secret = invite.new_secret()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(args.timeout)
    port = server.getsockname()[1]

    code = invite.encode(invite.InvitePayload(
        kind=invite.KIND_SYNC, protocol_version=sp.VERSION, session_id=SESSION,
        host_public_key=crypto.public_bytes(host_key), invite_secret=invite_secret,
        expires_at=invite.default_expiry(), endpoint=f"tcp://127.0.0.1:{port}",
        profile_id=PROFILE))
    emit({"event": "listening", "port": port, "code": code})

    ledger = build_ledger()
    driver = sync_session.SyncDriver(
        session_id=SESSION, is_host=True, profile_id=PROFILE, device_id=WIN_DEV,
        display_name="Gaming PC", platform=WINDOWS, ledger=ledger, clock=lambda: T0)

    conn, _ = server.accept()
    conn.settimeout(args.timeout)
    server.close()

    buffer = bytearray()
    handshaken = False
    deadline = time.time() + args.timeout
    try:
        while time.time() < deadline and not driver.committed:
            data = conn.recv(65536)
            if not data:
                break
            buffer += data
            while True:
                body = wire.next_frame(buffer)
                if body is None:
                    break
                if not handshaken:
                    driver.accept_client_hello(body, host_key, invite_secret)
                    handshaken = True
                    continue
                for chunk in driver.handle(body):
                    conn.sendall(chunk)
    except Exception as exc:
        import os
        import traceback
        detail = traceback.format_exc()
        emit({"event": "exception", "error": f"{type(exc).__name__}: {exc}",
              "traceback": detail})
        log = os.environ.get("PTB_HOST_LOG")
        if log:
            try:
                pathlib.Path(log).write_text(detail, encoding="utf-8")
            except OSError:
                pass
        raise
    finally:
        try:
            conn.close()
        except OSError:
            pass

    if not driver.committed or driver.merged_state is None:
        emit({"event": "failed", "error": driver.error or "sync did not commit",
              "state": driver.session.state})
        return 1

    state = driver.merged_state
    emit({
        "event": "committed",
        "stateHash": state.state_hash(),
        "eventCount": len(driver.ledger.events),
        "collectionIds": sorted(state.collection),
        "dexSpeciesIds": sorted(state.dex),
        "walletEarned": state.wallet.earned,
        "walletSpendable": state.wallet.spendable,
        "pendingRecoveryXp": state.pending_recovery_xp,
        "noteKinds": sorted({n.kind for n in state.notes}),
        "peerDisplayName": driver.session.peer_display_name,
        "watermarks": driver.ledger.watermarks.canonical(),
        "violatedInvariants": state.violated_invariants(),
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
