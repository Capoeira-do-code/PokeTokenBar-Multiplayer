"""The trade test matrix.

Two drivers are wired directly to each other, so a full trade - handshake,
negotiation, lock, confirm, two-phase commit - runs in-process with no socket.
Every failure case in the specification is a call sequence against that pair.

The invariants under test, restated: no scenario may duplicate a Pokemon, lose
one, drive a wallet negative, or apply currency twice.
"""

from __future__ import annotations

import pytest

from poketokenbar.interop import balance, crypto
from poketokenbar.interop import trade_protocol as tp
from poketokenbar.interop import trade_session, wire
from poketokenbar.interop.identity import MACOS, WINDOWS
from poketokenbar.interop.model import Inventory, TradePokemon, TradeRecord
from poketokenbar.interop.trade_ledger import (InsufficientItems, InsufficientTokens,
                                               NotAtCommitPoint,
                                               PokemonAlreadyReserved, PokemonNotOwned,
                                               TradeLedger)

SESSION = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
MAC_TRAINER = "11111111-0000-4000-8000-00000000000a"
WIN_TRAINER = "22222222-0000-4000-8000-00000000000b"
NOW = 1_760_000_000_000


def mon(pokemon_id: str, species: int, *, shiny=False, rarity=balance.RARE,
        platform=MACOS) -> TradePokemon:
    return TradePokemon(id=pokemon_id, base_species_id=species,
                        current_species_id=species, final_species_id=species,
                        evolution_path=[species], planned_path=[species],
                        stage_index=0, shiny=shiny, nature="adamant", rarity=rarity,
                        caught_at_ms=NOW, original_trainer_id=None,
                        original_platform=platform, graduated=True)


DRAGONITE = mon("aaaaaaaa-0000-4000-8000-0000000000d1", 149, shiny=True)
GENGAR = mon("bbbbbbbb-0000-4000-8000-00000000e001", 94, platform=WINDOWS)
PIKACHU = mon("cccccccc-0000-4000-8000-00000000a005", 25, rarity=balance.COMMON)
SNORLAX = mon("dddddddd-0000-4000-8000-0000000005a0", 143, platform=WINDOWS)


def body(frame: bytes) -> bytes:
    """Strip the length prefix, as a real transport's reader would.

    The drivers return wire-framed bytes and consume frame *bodies*; this is the
    one line of transport the in-process harness has to stand in for.
    """
    return wire.next_frame(bytearray(frame))


class Pair:
    """Two drivers connected to each other, delivering frames both ways."""

    def __init__(self, host_owned, host_wallet, join_owned, join_wallet,
                 host_items=None, join_items=None,
                 host_platform=WINDOWS, join_platform=MACOS):
        self.host_ledger = TradeLedger()
        self.join_ledger = TradeLedger()
        self.invite_secret = bytes([0xAB] * 16)
        self.host_key = crypto.generate_ephemeral()

        self.host = trade_session.TradeDriver(
            session_id=SESSION, is_host=True, trainer_id=WIN_TRAINER,
            display_name="Gaming PC", platform=host_platform, ledger=self.host_ledger,
            owned_pokemon={p.id: p for p in host_owned}, wallet_spendable=host_wallet,
            owned_items=host_items or Inventory(),
            clock=lambda: NOW)
        self.join = trade_session.TradeDriver(
            session_id=SESSION, is_host=False, trainer_id=MAC_TRAINER,
            display_name="MacBook", platform=join_platform, ledger=self.join_ledger,
            owned_pokemon={p.id: p for p in join_owned}, wallet_spendable=join_wallet,
            owned_items=join_items or Inventory(),
            clock=lambda: NOW)

        self.dropped_after: str | None = None
        self._delivered = 0

    def connect(self):
        frames = self.join.start_as_joiner(
            crypto.public_bytes(self.host_key), self.invite_secret)
        self.host.accept_client_hello(body(frames[0]), self.host_key, self.invite_secret)
        self.pump(from_join=frames[1:])

    def pump(self, from_join=(), from_host=()):
        """Deliver frames until both sides go quiet."""
        queue = [("host", f) for f in from_join] + [("join", f) for f in from_host]
        while queue:
            target, frame_body = queue.pop(0)
            if self.dropped_after is not None and self._delivered >= self._drop_at:
                return
            driver = self.host if target == "host" else self.join
            other = "join" if target == "host" else "host"
            self._delivered += 1
            for reply in driver.handle(body(frame_body)):
                queue.append((other, reply))

    def drop_after(self, count: int):
        self.dropped_after = "count"
        self._drop_at = count


def make_pair(**kwargs) -> Pair:
    pair = Pair(**kwargs)
    pair.connect()
    return pair


# ---- handshake -----------------------------------------------------------

def test_the_handshake_establishes_an_encrypted_channel():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0,
                     host_items=Inventory(3, 0, 1), join_items=Inventory(0, 2, 0))
    assert pair.host.session.peer_trainer == MAC_TRAINER
    assert pair.join.session.peer_trainer == WIN_TRAINER
    assert pair.host.peer_display_name == "MacBook"
    assert pair.join.peer_display_name == "Gaming PC"
    # Each side saw the other's tradeable collection.
    assert [p.id for p in pair.host.peer_collection] == [DRAGONITE.id]
    assert [p.id for p in pair.join.peer_collection] == [GENGAR.id]
    assert pair.host.peer_inventory == Inventory(0, 2, 0)
    assert pair.join.peer_inventory == Inventory(3, 0, 1)
    assert pair.host.peer_supports_items and pair.join.peer_supports_items


def test_a_peer_without_the_invite_secret_is_rejected():
    pair = Pair(host_owned=[GENGAR], host_wallet=0, join_owned=[DRAGONITE], join_wallet=0)
    frames = pair.join.start_as_joiner(crypto.public_bytes(pair.host_key), b"\x00" * 16)
    with pytest.raises(wire.WireError):
        pair.host.accept_client_hello(frames[0], pair.host_key, pair.invite_secret)


def test_a_frame_for_another_session_is_rejected():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    other = wire.SecureChannel(
        "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
        crypto.session_keys(b"\x01" * 32, "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                            b"\x02" * 16, "trade", 1), True)
    frame = other.seal(tp.LOCK, {})
    with pytest.raises(wire.WrongSession):
        pair.host.handle(body(frame))


def test_a_replayed_frame_is_rejected():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    frame = body(pair.join.lock()[0])
    pair.host.handle(frame)
    with pytest.raises(wire.ReplayedSequence):
        pair.host.handle(frame)


def test_a_malformed_frame_is_rejected():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    with pytest.raises(wire.WireError):
        pair.host.handle(b"this is not canonical json")


def test_an_oversized_frame_is_refused_before_allocation():
    buffer = bytearray((wire.MAX_FRAME_BYTES + 1).to_bytes(4, "big"))
    with pytest.raises(wire.FrameTooLarge):
        wire.next_frame(buffer)


def test_an_idle_trade_heartbeat_keeps_the_encrypted_session_usable():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    state = (pair.host.session.state, pair.join.session.state)
    pair.pump(from_join=pair.join.keepalive())
    pair.pump(from_host=pair.host.keepalive())
    assert (pair.host.session.state, pair.join.session.state) == state
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    assert pair.host.peer_offer.pokemon == [DRAGONITE.id]


def test_cancelling_tells_the_peer_and_aborts_both_sessions():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.abort_trade("cancelled from the close button"))
    assert pair.join.session.state == tp.ABORTED
    assert pair.host.session.state == tp.ABORTED
    assert pair.host.error == "cancelled from the close button"


# ---- the proposal --------------------------------------------------------

def test_both_sides_compute_the_same_proposal_hash():
    """The parties are sorted, so hosting does not change the hash."""
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    pair.pump(from_host=pair.host.set_offer([GENGAR.id], 0))
    assert pair.host._proposal().proposal_hash() == pair.join._proposal().proposal_hash()


def test_editing_an_offer_clears_both_locks_and_confirmations():
    """The rule that stops a trade committing against an offer you never saw."""
    pair = make_pair(host_owned=[GENGAR, SNORLAX], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    pair.pump(from_host=pair.host.set_offer([GENGAR.id], 0))
    pair.pump(from_join=pair.join.lock())
    pair.pump(from_host=pair.host.lock())
    assert pair.host.session.both_locked and pair.join.session.both_locked

    # The host swaps what it is offering.
    pair.pump(from_host=pair.host.set_offer([SNORLAX.id], 0))
    for driver in (pair.host, pair.join):
        assert not driver.session.self_locked
        assert not driver.session.peer_locked
        assert not driver.session.self_confirmed
        assert not driver.session.peer_confirmed


def test_confirming_before_both_sides_lock_is_refused():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    with pytest.raises(tp.UnexpectedMessage):
        pair.join.confirm()


# ---- committing ----------------------------------------------------------

def run_trade(pair, join_pokemon=(), join_tokens=0, host_pokemon=(), host_tokens=0,
              join_items=None, host_items=None):
    pair.pump(from_join=pair.join.set_offer(
        list(join_pokemon), join_tokens, join_items or Inventory()))
    pair.pump(from_host=pair.host.set_offer(
        list(host_pokemon), host_tokens, host_items or Inventory()))
    pair.pump(from_join=pair.join.lock())
    pair.pump(from_host=pair.host.lock())
    pair.pump(from_join=pair.join.confirm())
    pair.pump(from_host=pair.host.confirm())
    return pair


@pytest.mark.parametrize("host_platform,join_platform", [
    (WINDOWS, MACOS),      # Windows host, macOS joins
    (MACOS, WINDOWS),      # macOS host, Windows joins
    (MACOS, MACOS),
    (WINDOWS, WINDOWS),
])
def test_a_trade_commits_in_every_platform_pairing(host_platform, join_platform):
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0,
                     host_platform=host_platform, join_platform=join_platform)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])

    assert pair.join.applied is not None
    assert pair.host.applied is not None
    assert pair.join.applied.removed_pokemon == [DRAGONITE.id]
    assert [p.id for p in pair.join.applied.received_pokemon] == [GENGAR.id]
    assert pair.host.applied.removed_pokemon == [GENGAR.id]
    assert [p.id for p in pair.host.applied.received_pokemon] == [DRAGONITE.id]
    # Both sides derived the same certificate from the same two nonces.
    assert pair.host.session.certificate.value() == pair.join.session.certificate.value()


def test_pokemon_for_tokens():
    pair = make_pair(host_owned=[], host_wallet=500_000_000,
                     join_owned=[DRAGONITE], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_tokens=300_000_000)
    assert pair.join.applied.tokens_received == 300_000_000
    assert pair.join.applied.tokens_sent == 0
    assert pair.host.applied.tokens_sent == 300_000_000


def test_pokemon_and_tokens_for_pokemon():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=400_000_000)
    run_trade(pair, join_pokemon=[DRAGONITE.id], join_tokens=250_000_000,
              host_pokemon=[GENGAR.id])
    assert pair.join.applied.tokens_sent == 250_000_000
    assert pair.host.applied.tokens_received == 250_000_000


def test_multiple_pokemon_each_way():
    pair = make_pair(host_owned=[GENGAR, SNORLAX], host_wallet=0,
                     join_owned=[DRAGONITE, PIKACHU], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id, PIKACHU.id],
              host_pokemon=[GENGAR.id, SNORLAX.id])
    assert sorted(pair.join.applied.removed_pokemon) == sorted([DRAGONITE.id, PIKACHU.id])
    assert sorted(p.id for p in pair.join.applied.received_pokemon) == \
        sorted([GENGAR.id, SNORLAX.id])


def test_tokens_for_tokens():
    pair = make_pair(host_owned=[], host_wallet=900_000_000,
                     join_owned=[], join_wallet=100_000_000)
    run_trade(pair, join_tokens=50_000_000, host_tokens=600_000_000)
    assert pair.join.applied.tokens_sent == 50_000_000
    assert pair.join.applied.tokens_received == 600_000_000


def test_a_shiny_keeps_its_identity_across_the_trade():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])
    received = pair.host.applied.received_pokemon[0]
    assert received.id == DRAGONITE.id          # the UUID is never regenerated
    assert received.shiny is True
    assert received.nature == "adamant"
    assert received.rarity == balance.RARE


def test_a_zero_token_trade_is_valid():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])
    assert pair.join.applied.tokens_sent == 0 and pair.join.applied.tokens_received == 0


def test_items_can_be_exchanged_alone_or_with_other_assets():
    pair = make_pair(
        host_owned=[GENGAR], host_wallet=0, join_owned=[DRAGONITE], join_wallet=0,
        host_items=Inventory(rare_candy=3, shiny_charm=1),
        join_items=Inventory(rare_candy=1, mint=2))
    run_trade(
        pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id],
        join_items=Inventory(mint=1),
        host_items=Inventory(rare_candy=2, shiny_charm=1))

    assert pair.host.applied.items_sent == Inventory(2, 0, 1)
    assert pair.host.applied.items_received == Inventory(0, 1, 0)
    assert pair.join.applied.items_sent == Inventory(0, 1, 0)
    assert pair.join.applied.items_received == Inventory(2, 0, 1)
    assert pair.host.session.certificate.value() == pair.join.session.certificate.value()


def test_an_itemless_offer_keeps_the_original_v1_canonical_shape():
    assert tp.Offer([DRAGONITE.id], 25).canonical() == {
        "pokemon": [DRAGONITE.id], "tokens": 25}
    assert tp.Offer([], 0, Inventory(mint=1)).canonical() == {
        "pokemon": [], "tokens": 0,
        "items": {"rareCandy": 0, "mint": 1, "shinyCharm": 0},
    }

    historical = TradeRecord(trade_id=SESSION)
    assert "itemsSent" not in historical.canonical()
    historical.items_received = Inventory(mint=1)
    assert historical.canonical()["itemsReceived"]["mint"] == 1


# ---- reservations --------------------------------------------------------

def test_reserved_tokens_are_unavailable_to_the_shop():
    """Rule 23: 500M wallet, 300M offered, 200M left for anything else."""
    ledger = TradeLedger()
    proposal = tp.Proposal.between(SESSION, MAC_TRAINER, tp.Offer([], 300_000_000),
                                   WIN_TRAINER, tp.Offer())
    ledger.reserve(trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon=set(), wallet_spendable=500_000_000,
                   incoming_pokemon=[], now_ms=NOW)
    assert ledger.reserved_tokens == 300_000_000
    assert ledger.available_tokens(500_000_000) == 200_000_000


def test_a_reserved_pokemon_cannot_enter_a_second_trade():
    ledger = TradeLedger()
    first = tp.Proposal.between(SESSION, MAC_TRAINER, tp.Offer([DRAGONITE.id], 0),
                                WIN_TRAINER, tp.Offer())
    ledger.reserve(trade_id=SESSION, proposal=first, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon={DRAGONITE.id}, wallet_spendable=0,
                   incoming_pokemon=[], now_ms=NOW)
    with pytest.raises(PokemonAlreadyReserved):
        ledger.validate_offer(tp.Offer([DRAGONITE.id], 0), {DRAGONITE.id}, 0)


def test_offering_a_pokemon_you_do_not_own_is_refused():
    ledger = TradeLedger()
    with pytest.raises(PokemonNotOwned):
        ledger.validate_offer(tp.Offer([DRAGONITE.id], 0), set(), 0)


def test_offering_more_tokens_than_you_have_is_refused():
    ledger = TradeLedger()
    with pytest.raises(InsufficientTokens):
        ledger.validate_offer(tp.Offer([], 900_000_000), set(), 100_000_000)


def test_aborting_releases_the_reservations():
    ledger = TradeLedger()
    proposal = tp.Proposal.between(SESSION, MAC_TRAINER,
                                   tp.Offer([DRAGONITE.id], 300_000_000),
                                   WIN_TRAINER, tp.Offer())
    ledger.reserve(trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon={DRAGONITE.id}, wallet_spendable=500_000_000,
                   incoming_pokemon=[], now_ms=NOW)
    ledger.abort(SESSION, NOW)
    assert ledger.reserved_tokens == 0
    assert ledger.reserved_pokemon == set()


def test_reserved_items_cannot_be_used_twice_and_abort_releases_them():
    ledger = TradeLedger()
    offered = Inventory(rare_candy=2, shiny_charm=1)
    owned = Inventory(rare_candy=3, mint=2, shiny_charm=1)
    proposal = tp.Proposal.between(
        SESSION, MAC_TRAINER, tp.Offer([], 0, offered),
        WIN_TRAINER, tp.Offer([], 0, Inventory(mint=1)))
    ledger.reserve(
        trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
        peer_trainer=WIN_TRAINER, peer_display_name="PC",
        owned_pokemon=set(), wallet_spendable=0, owned_items=owned,
        incoming_pokemon=[], now_ms=NOW)

    assert ledger.reserved_items == offered
    assert ledger.available_items(owned) == Inventory(1, 2, 0)
    with pytest.raises(InsufficientItems):
        ledger.validate_offer(
            tp.Offer([], 0, Inventory(rare_candy=2)), set(), 0, owned)

    reloaded = TradeLedger.from_canonical(ledger.canonical())
    assert reloaded.reserved_items == offered
    reloaded.abort(SESSION, NOW)
    assert reloaded.reserved_items == Inventory()
    assert reloaded.available_items(owned) == owned


def test_offering_more_items_than_owned_is_refused():
    with pytest.raises(InsufficientItems):
        TradeLedger().validate_offer(
            tp.Offer([], 0, Inventory(mint=2)), set(), 0, Inventory(mint=1))


# ---- idempotency and crash recovery --------------------------------------

def test_applying_the_same_trade_twice_does_nothing_the_second_time():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])
    assert pair.join_ledger.apply(SESSION, NOW) is None
    assert pair.join_ledger.apply(SESSION, NOW) is None


def test_a_duplicate_commit_certificate_is_harmless():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])
    certificate = pair.join.session.certificate
    before = pair.join.applied
    pair.join._on_commit_certificate(certificate.canonical())
    assert pair.join.applied is before      # unchanged; apply() returned None


def test_restarting_before_the_certificate_releases_everything():
    """No certificate means nobody committed; the safe answer is to let go."""
    ledger = TradeLedger()
    proposal = tp.Proposal.between(SESSION, MAC_TRAINER,
                                   tp.Offer([DRAGONITE.id], 100_000_000),
                                   WIN_TRAINER, tp.Offer())
    ledger.reserve(trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon={DRAGONITE.id}, wallet_spendable=500_000_000,
                   incoming_pokemon=[], now_ms=NOW)
    ledger.mark_prepared(SESSION, "ab" * 32, NOW)

    # Round-trip through disk, as a restart would.
    reloaded = TradeLedger.from_canonical(ledger.canonical())
    assert reloaded.pending_recovery() == [(TradeLedger.RELEASE_RESERVATIONS, SESSION)]
    reloaded.recover(NOW)
    assert reloaded.reserved_tokens == 0
    assert reloaded.reserved_pokemon == set()
    assert SESSION not in reloaded.completed_trade_ids


def test_restarting_after_the_certificate_finishes_the_trade_exactly_once():
    """A certificate means both sides agreed; the safe answer is to finish."""
    ledger = TradeLedger()
    proposal = tp.Proposal.between(SESSION, MAC_TRAINER, tp.Offer([DRAGONITE.id], 0),
                                   WIN_TRAINER, tp.Offer([GENGAR.id], 0))
    ledger.reserve(trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon={DRAGONITE.id}, wallet_spendable=0,
                   incoming_pokemon=[GENGAR], now_ms=NOW)
    certificate = tp.CommitCertificate(SESSION, proposal.proposal_hash(),
                                       proposal.party_a, proposal.party_b,
                                       "aa" * 32, "bb" * 32)
    ledger.record_certificate(certificate, NOW)

    reloaded = TradeLedger.from_canonical(ledger.canonical())
    assert reloaded.pending_recovery() == [(TradeLedger.FINISH_APPLYING, SESSION)]
    applied = reloaded.recover(NOW)
    assert len(applied) == 1
    assert applied[0].removed_pokemon == [DRAGONITE.id]
    assert [p.id for p in applied[0].received_pokemon] == [GENGAR.id]

    # And running recovery again does not apply it a second time.
    assert reloaded.recover(NOW) == []


def test_native_projection_failure_keeps_committed_journal_recoverable():
    """Never mark APPLIED before the valuable save has reached disk."""
    ledger = TradeLedger()
    proposal = tp.Proposal.between(SESSION, MAC_TRAINER,
                                   tp.Offer([DRAGONITE.id], 0),
                                   WIN_TRAINER, tp.Offer([GENGAR.id], 0))
    ledger.reserve(trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon={DRAGONITE.id}, wallet_spendable=0,
                   incoming_pokemon=[GENGAR], now_ms=NOW)
    ledger.record_certificate(
        tp.CommitCertificate(SESSION, proposal.proposal_hash(), proposal.party_a,
                             proposal.party_b, "aa" * 32, "bb" * 32), NOW)

    def disk_full(_applied):
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        ledger.apply(SESSION, NOW, disk_full)
    assert ledger.pending_recovery() == [(TradeLedger.FINISH_APPLYING, SESSION)]
    assert SESSION not in ledger.completed_trade_ids


def test_a_committed_trade_cannot_be_aborted():
    """Past the commit point the peer may already hold the Pokemon."""
    ledger = TradeLedger()
    proposal = tp.Proposal.between(SESSION, MAC_TRAINER, tp.Offer([DRAGONITE.id], 0),
                                   WIN_TRAINER, tp.Offer())
    ledger.reserve(trade_id=SESSION, proposal=proposal, self_trainer=MAC_TRAINER,
                   peer_trainer=WIN_TRAINER, peer_display_name="PC",
                   owned_pokemon={DRAGONITE.id}, wallet_spendable=0,
                   incoming_pokemon=[], now_ms=NOW)
    ledger.record_certificate(
        tp.CommitCertificate(SESSION, proposal.proposal_hash(), proposal.party_a,
                             proposal.party_b, "aa" * 32, "bb" * 32), NOW)
    with pytest.raises(NotAtCommitPoint):
        ledger.abort(SESSION, NOW)


def test_a_trade_already_completed_cannot_be_re_reserved():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])
    from poketokenbar.interop.trade_ledger import AlreadyCompleted
    with pytest.raises(AlreadyCompleted):
        pair.join_ledger.reserve(
            trade_id=SESSION, proposal=pair.join._proposal(), self_trainer=MAC_TRAINER,
            peer_trainer=WIN_TRAINER, peer_display_name="PC",
            owned_pokemon={DRAGONITE.id}, wallet_spendable=0,
            incoming_pokemon=[], now_ms=NOW)


# ---- disconnects ---------------------------------------------------------

def test_disconnecting_before_lock_leaves_nothing_reserved():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    # Connection dies here.
    assert pair.join_ledger.reserved_pokemon == set()
    assert pair.join_ledger.pending_recovery() == []


def test_disconnecting_after_lock_but_before_confirm_reserves_nothing():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    pair.pump(from_host=pair.host.set_offer([GENGAR.id], 0))
    pair.pump(from_join=pair.join.lock())
    pair.pump(from_host=pair.host.lock())
    # Reservation only happens at PREPARE, which confirmation triggers.
    assert pair.join_ledger.reserved_pokemon == set()


def test_disconnecting_during_prepare_leaves_a_releasable_journal():
    pair = make_pair(host_owned=[GENGAR], host_wallet=0,
                     join_owned=[DRAGONITE], join_wallet=0)
    pair.pump(from_join=pair.join.set_offer([DRAGONITE.id], 0))
    pair.pump(from_host=pair.host.set_offer([GENGAR.id], 0))
    pair.pump(from_join=pair.join.lock())
    pair.pump(from_host=pair.host.lock())
    pair.pump(from_host=pair.host.confirm())
    # This side confirms and prepares, but the frames never reach the peer.
    pair.join.confirm()

    assert pair.join_ledger.reserved_pokemon == {DRAGONITE.id}
    assert pair.join_ledger.pending_recovery() == [
        (TradeLedger.RELEASE_RESERVATIONS, SESSION)]
    pair.join_ledger.recover(NOW)
    assert pair.join_ledger.reserved_pokemon == set()
    assert pair.join.applied is None


# ---- invariants ----------------------------------------------------------

def test_no_scenario_duplicates_or_loses_a_pokemon():
    """Every Pokemon in the trade ends up with exactly one owner."""
    pair = make_pair(host_owned=[GENGAR, SNORLAX], host_wallet=0,
                     join_owned=[DRAGONITE, PIKACHU], join_wallet=0)
    run_trade(pair, join_pokemon=[DRAGONITE.id], host_pokemon=[GENGAR.id])

    join_after = (set(pair.join.owned)
                  - set(pair.join.applied.removed_pokemon)
                  | {p.id for p in pair.join.applied.received_pokemon})
    host_after = (set(pair.host.owned)
                  - set(pair.host.applied.removed_pokemon)
                  | {p.id for p in pair.host.applied.received_pokemon})

    assert join_after == {PIKACHU.id, GENGAR.id}
    assert host_after == {SNORLAX.id, DRAGONITE.id}
    assert join_after & host_after == set()          # no Pokemon has two owners
    assert join_after | host_after == {
        DRAGONITE.id, PIKACHU.id, GENGAR.id, SNORLAX.id}   # and none was lost


def test_currency_is_conserved_across_the_trade():
    pair = make_pair(host_owned=[], host_wallet=1_000_000_000,
                     join_owned=[], join_wallet=500_000_000)
    run_trade(pair, join_tokens=200_000_000, host_tokens=300_000_000)

    join_after = 500_000_000 - pair.join.applied.tokens_sent + pair.join.applied.tokens_received
    host_after = 1_000_000_000 - pair.host.applied.tokens_sent + pair.host.applied.tokens_received
    assert join_after == 600_000_000
    assert host_after == 900_000_000
    assert join_after + host_after == 1_500_000_000    # nothing created or destroyed
    assert join_after >= 0 and host_after >= 0
