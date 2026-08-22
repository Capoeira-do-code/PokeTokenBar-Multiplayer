"""Run the Python side of a trade over a real socket, for cross-language testing.

Started by the Swift check suite. Binds 127.0.0.1 on an ephemeral port, prints a
PTB1 invite code on stdout, accepts exactly one peer, trades, and writes the
result as JSON on stdout.

This is the test that the two implementations genuinely interoperate: the same
handshake, the same HKDF inputs, the same ChaCha20-Poly1305 framing, the same
proposal hash and the same commit certificate, produced by two codebases that
share nothing but a specification.

    python tools/trade_host.py [--offer-tokens N]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import socket
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from poketokenbar.interop import balance, crypto, invite  # noqa: E402
from poketokenbar.interop import trade_protocol as tp  # noqa: E402
from poketokenbar.interop import trade_session, wire  # noqa: E402
from poketokenbar.interop.identity import WINDOWS  # noqa: E402
from poketokenbar.interop.model import Inventory, TradePokemon  # noqa: E402
from poketokenbar.interop.trade_ledger import TradeLedger  # noqa: E402

SESSION = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
HOST_TRAINER = "22222222-0000-4000-8000-00000000000b"

GENGAR = TradePokemon(
    id="bbbbbbbb-0000-4000-8000-00000000e001", base_species_id=92,
    current_species_id=94, final_species_id=94, evolution_path=[92, 93, 94],
    planned_path=[92, 93, 94], stage_index=2, shiny=False, nature="timid",
    rarity=balance.VERY_RARE, caught_at_ms=1_750_000_000_000,
    original_trainer_id=HOST_TRAINER, original_platform=WINDOWS, graduated=True)


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offer-tokens", type=int, default=50_000_000)
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    host_key = crypto.generate_ephemeral()
    invite_secret = invite.new_secret()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    # 127.0.0.1 only. A trade server must never be reachable from the LAN by
    # accident; remote access is Cloudflared's job and is opt-in.
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(args.timeout)
    port = server.getsockname()[1]

    code = invite.encode(invite.InvitePayload(
        kind=invite.KIND_TRADE, protocol_version=tp.VERSION, session_id=SESSION,
        host_public_key=crypto.public_bytes(host_key), invite_secret=invite_secret,
        expires_at=invite.default_expiry(), endpoint=f"tcp://127.0.0.1:{port}"))
    emit({"event": "listening", "port": port, "code": code})

    ledger = TradeLedger()
    driver = trade_session.TradeDriver(
        session_id=SESSION, is_host=True, trainer_id=HOST_TRAINER,
        display_name="Gaming PC", platform=WINDOWS, ledger=ledger,
        owned_pokemon={GENGAR.id: GENGAR}, wallet_spendable=500_000_000,
        owned_items=Inventory(rare_candy=3, shiny_charm=1))

    conn, _ = server.accept()
    conn.settimeout(args.timeout)
    server.close()

    buffer = bytearray()
    handshaken = False
    offered = False
    deadline = time.time() + args.timeout

    def send(frames) -> None:
        for chunk in frames:
            conn.sendall(chunk)

    def advance() -> None:
        """Take whatever step the current state allows.

        Driven by the session's own flags rather than local booleans, so a lock
        cleared by a late offer change is simply re-taken - which is what a
        person looking at the screen would do, and what stops the two sides
        racing to lock against different versions of the proposal.
        """
        nonlocal offered
        if not offered and driver.peer_collection:
            send(driver.set_offer(
                [GENGAR.id], args.offer_tokens,
                Inventory(rare_candy=2, shiny_charm=1)))
            offered = True
        # Both offers have to be on the table before locking; locking earlier
        # pins a proposal the peer has not seen and its LOCK will not match.
        if offered and driver.peer_offer_seen and not driver.session.self_locked:
            send(driver.lock())
        if driver.session.both_locked and not driver.session.self_confirmed:
            send(driver.confirm())

    try:
        while time.time() < deadline and driver.applied is None:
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
                send(driver.handle(body))
                advance()
    except Exception as exc:
        # Also written to a file named by PTB_HOST_LOG. Reading the child's
        # stderr from the other side races with the child flushing it, which
        # made failures here show up as a bare "Traceback (most recent call
        # last):" and nothing else.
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

    applied = driver.applied
    if applied is None:
        emit({"event": "failed", "error": driver.error or "trade did not commit",
              "state": driver.session.state})
        return 1

    emit({
        "event": "committed",
        "tradeId": applied.trade_id,
        "proposalHash": applied.proposal_hash,
        "certificate": applied.certificate_hex,
        "removedPokemon": sorted(applied.removed_pokemon),
        "receivedPokemon": sorted(p.id for p in applied.received_pokemon),
        "receivedDetail": [p.canonical() for p in applied.received_pokemon],
        "tokensSent": applied.tokens_sent,
        "tokensReceived": applied.tokens_received,
        "itemsSent": applied.items_sent.canonical(),
        "itemsReceived": applied.items_received.canonical(),
        "peerTrainer": applied.peer_trainer,
        "peerDisplayName": applied.peer_display_name,
        "state": driver.session.state,
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
