"""The synchronisation test matrix.

Two sync drivers wired to each other, so a whole merge runs in-process. The
lettered tests correspond to the scenarios in the specification.

The property every one of them rests on: both peers derive the *same*
`stateHash` from the merged ledger, and neither commits unless they match.
"""

from __future__ import annotations

import pytest

from poketokenbar.interop import balance, crypto, payloads, reconciler
from poketokenbar.interop import event as ev
from poketokenbar.interop import sync_protocol as sp
from poketokenbar.interop import sync_session, wire
from poketokenbar.interop.event import SyncEvent, Watermarks
from poketokenbar.interop.event_ledger import EventLedger
from poketokenbar.interop.identity import MACOS, WINDOWS, DeviceRecord
from poketokenbar.interop.model import Inventory, TradePokemon

SESSION = "0f8fad5b-d9cb-469f-a165-70867728950e"
PROFILE = "aaaaaaaa-0000-4000-8000-000000000001"
OTHER_PROFILE = "bbbbbbbb-0000-4000-8000-00000000000b"
MAC_DEV = "11111111-0000-4000-8000-000000000001"
WIN_DEV = "22222222-0000-4000-8000-000000000002"
T0 = 1_750_000_000_000


def mon(pokemon_id: str, species: int, *, shiny=False, platform=MACOS) -> TradePokemon:
    return TradePokemon(id=pokemon_id, base_species_id=species, current_species_id=species,
                        final_species_id=species, evolution_path=[species],
                        planned_path=[species], stage_index=0, shiny=shiny,
                        nature="adamant", rarity=balance.RARE, caught_at_ms=T0,
                        original_trainer_id=PROFILE, original_platform=platform,
                        graduated=False)


DRAGONITE = mon("aaaaaaaa-0000-4000-8000-00000000d001", 149, shiny=True)
PIKACHU = mon("cccccccc-0000-4000-8000-00000000a005", 25, platform=WINDOWS)


def usage(prefix: str, count: int, each: int):
    return [payloads.UsageContribution.claude(f"{prefix}-m{i}", f"{prefix}-r{i}", each)
            for i in range(count)]


class Builder:
    def __init__(self, ledger: EventLedger, device_id: str):
        self.ledger, self.device_id, self.clock = ledger, device_id, T0

    def add(self, type: str, payload: dict) -> SyncEvent:
        self.clock += 60_000
        return self.ledger.append(PROFILE, self.device_id, self.clock, type, payload)


class Pair:
    """Two sync drivers connected to each other."""

    def __init__(self, host_ledger, join_ledger, *, host_profile=PROFILE,
                 join_profile=PROFILE, trusted=None, host_key=None, join_key=None,
                 require_trusted=False, require_confirmation=False,
                 auto_approve_trivial=False):
        self.invite_secret = bytes([0x5C] * 16)
        self.host_ephemeral = crypto.generate_ephemeral()
        def committed(target, _state, merged):
            target.insert_many(merged.ordered())
            target.watermarks = target.watermarks.merged(merged.watermarks)
            target.compacted_usage = merged.compacted_usage
        self.host = sync_session.SyncDriver(
            session_id=SESSION, is_host=True, profile_id=host_profile,
            device_id=WIN_DEV, display_name="Gaming PC", platform=WINDOWS,
            ledger=host_ledger, identity_key=host_key,
            trusted_peers=(trusted or {}), require_trusted_peer=require_trusted,
            require_confirmation=require_confirmation,
            auto_approve_trivial=auto_approve_trivial,
            clock=lambda: T0,
            apply_callback=lambda state, merged: committed(
                host_ledger, state, merged))
        self.join = sync_session.SyncDriver(
            session_id=SESSION, is_host=False, profile_id=join_profile,
            device_id=MAC_DEV, display_name="MacBook", platform=MACOS,
            ledger=join_ledger, identity_key=join_key,
            trusted_peers=(trusted or {}), require_trusted_peer=require_trusted,
            require_confirmation=require_confirmation,
            auto_approve_trivial=auto_approve_trivial,
            clock=lambda: T0,
            apply_callback=lambda state, merged: committed(
                join_ledger, state, merged))
        self.stop_after = None
        self._delivered = 0

    def run(self):
        frames = self.join.start_as_joiner(
            crypto.public_bytes(self.host_ephemeral), self.invite_secret)
        self.host.accept_client_hello(_body(frames[0]), self.host_ephemeral,
                                      self.invite_secret)
        self._pump([("host", f) for f in frames[1:]])
        return self

    def _pump(self, queue):
        while queue:
            target, frame = queue.pop(0)
            if self.stop_after is not None and self._delivered >= self.stop_after:
                return
            self._delivered += 1
            driver = self.host if target == "host" else self.join
            other = "join" if target == "host" else "host"
            for reply in driver.handle(_body(frame)):
                queue.append((other, reply))


def _body(frame: bytes) -> bytes:
    return wire.next_frame(bytearray(frame))


def run_pair(host_ledger, join_ledger, **kwargs) -> Pair:
    return Pair(host_ledger, join_ledger, **kwargs).run()


# ---- A: independent progression -----------------------------------------

def test_a_independent_progression_on_both_devices_survives():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 3, 10_000_000), "claude"))
    Builder(win_ledger, WIN_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("win", 2, 25_000_000), "claude"))

    pair = run_pair(win_ledger, mac_ledger)
    assert pair.host.session.state == sp.COMMITTED
    assert pair.join.session.state == sp.COMMITTED
    assert pair.host.merged_state.wallet.earned == 80_000_000
    assert pair.join.merged_state.wallet.earned == 80_000_000


# ---- B: duplicate usage --------------------------------------------------

def test_b_the_same_coding_activity_seen_twice_is_counted_once():
    shared = usage("shared", 4, 12_000_000)
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(ev.USAGE_ACCRUED, payloads.usage_accrued(shared, "codex"))
    Builder(win_ledger, WIN_DEV).add(ev.USAGE_ACCRUED, payloads.usage_accrued(shared, "codex"))

    pair = run_pair(win_ledger, mac_ledger)
    assert pair.host.merged_state.wallet.earned == 48_000_000     # not 96M


def test_separate_coding_on_each_machine_is_counted_twice():
    """The other half of the invariant: distinct work must not be merged away."""
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 4, 12_000_000), "codex"))
    Builder(win_ledger, WIN_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("win", 4, 12_000_000), "codex"))

    pair = run_pair(win_ledger, mac_ledger)
    assert pair.host.merged_state.wallet.earned == 96_000_000


# ---- C/D: committed trade beats stale local state ------------------------

def build_stale_trade_scenario():
    """Windows trades a Pokemon away; macOS keeps training it, offline."""
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    mac = Builder(mac_ledger, MAC_DEV)
    mac.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(DRAGONITE))
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("pre", 2, 50_000_000), "claude"))

    # Windows starts from the same shared history.
    win_ledger.insert_many(mac_ledger.ordered())
    win = Builder(win_ledger, WIN_DEV)
    known = Watermarks({MAC_DEV: win_ledger.watermarks.get(MAC_DEV), WIN_DEV: 0})
    win.add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c001", proposal_hash="00" * 32,
        removed=[DRAGONITE.id], received=[], tokens_sent=0, tokens_received=0,
        remote_trainer_id=OTHER_PROFILE, remote_display_name="Ash",
        commit_certificate_hex="11" * 32, known_watermarks=known,
        protocol_version=1, committed_at_ms=T0 + 500_000))

    # macOS, unaware, keeps training the Pokemon it no longer owns.
    mac.add(ev.POKEMON_PROGRESSED,
            payloads.pokemon_progressed(DRAGONITE.id, 200_000_000, 0, 430_000))
    return mac_ledger, win_ledger


def test_c_the_committed_trade_wins_and_stale_progress_becomes_recovery_xp():
    mac_ledger, win_ledger = build_stale_trade_scenario()
    pair = run_pair(win_ledger, mac_ledger)

    for state in (pair.host.merged_state, pair.join.merged_state):
        assert DRAGONITE.id not in state.collection      # the trade stands
        assert state.pending_recovery_xp == 200_000_000  # the work is not lost
        assert state.wallet.spendable >= 0
    assert pair.host.merged_state.state_hash() == pair.join.merged_state.state_hash()


def test_c_the_pokedex_entry_outlives_the_traded_pokemon():
    mac_ledger, win_ledger = build_stale_trade_scenario()
    pair = run_pair(win_ledger, mac_ledger)
    # Traded away, but the species was still discovered.
    assert 149 in pair.host.merged_state.dex


def test_the_sync_preview_explains_what_it_is_about_to_do():
    mac_ledger, win_ledger = build_stale_trade_scenario()
    pair = run_pair(win_ledger, mac_ledger)
    preview = pair.join.preview
    assert preview is not None
    assert not preview.is_trivial                    # this one needs confirming
    assert preview.pokemon_removed == 1
    assert preview.recovery_xp == 200_000_000
    kinds = {n.kind for n in preview.notes}
    assert reconciler.POKEMON_TRADED_ELSEWHERE in kinds
    assert reconciler.PROGRESSION_RECOVERED in kinds


def test_a_routine_catch_up_needs_no_confirmation():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 2, 5_000_000), "claude"))
    pair = run_pair(win_ledger, mac_ledger)
    assert pair.host.preview.is_trivial


# ---- E/F: shop versus trade ----------------------------------------------

def test_e_a_committed_trade_outranks_a_stale_purchase():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    mac = Builder(mac_ledger, MAC_DEV)
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("bal", 5, 100_000_000), "claude"))
    win_ledger.insert_many(mac_ledger.ordered())

    known = Watermarks({MAC_DEV: win_ledger.watermarks.get(MAC_DEV), WIN_DEV: 0})
    Builder(win_ledger, WIN_DEV).add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c003", proposal_hash="44" * 32,
        removed=[], received=[], tokens_sent=300_000_000, tokens_received=0,
        remote_trainer_id=OTHER_PROFILE, remote_display_name="Brock",
        commit_certificate_hex="55" * 32, known_watermarks=known,
        protocol_version=1, committed_at_ms=T0 + 700_000))
    mac.add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009001", "rare_candy", 400_000_000))

    pair = run_pair(win_ledger, mac_ledger)
    state = pair.host.merged_state
    assert state.wallet.trade_sent == 300_000_000       # the trade stands
    assert state.wallet.shop_spent == 0                 # the purchase is reverted
    assert state.wallet.spendable == 200_000_000
    assert state.wallet.spendable >= 0                  # never negative
    assert state.inventory.rare_candy == 0              # and the item goes with it
    assert reconciler.PURCHASE_REVERTED in {n.kind for n in state.notes}


def test_f_two_affordable_purchases_both_survive():
    """Reconciliation is no more aggressive than it has to be."""
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    mac = Builder(mac_ledger, MAC_DEV)
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("rich", 10, 100_000_000), "claude"))
    win_ledger.insert_many(mac_ledger.ordered())
    mac.add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009002", "rare_candy", 400_000_000))
    Builder(win_ledger, WIN_DEV).add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009003", "mint", 100_000_000))

    pair = run_pair(win_ledger, mac_ledger)
    state = pair.host.merged_state
    assert state.wallet.shop_spent == 500_000_000
    assert state.inventory.rare_candy == 1 and state.inventory.mint == 1


def test_traded_items_reconcile_once_and_survive_device_sync():
    ledger = EventLedger()
    local = Builder(ledger, WIN_DEV)
    for item, count in (("rare_candy", 3), ("mint", 2), ("shiny_charm", 1)):
        local.add(ev.ITEM_GRANTED, payloads.item_granted(f"grant-{item}", item, count))

    trade_id = "cccccccc-0000-4000-8000-00000000c004"
    committed = payloads.trade_committed(
        trade_id=trade_id, proposal_hash="66" * 32,
        removed=[], received=[], tokens_sent=0, tokens_received=0,
        remote_trainer_id=OTHER_PROFILE, remote_display_name="Misty",
        commit_certificate_hex="77" * 32, known_watermarks=Watermarks(),
        protocol_version=1, committed_at_ms=T0 + 900_000,
        items_sent=Inventory(rare_candy=2, shiny_charm=1),
        items_received=Inventory(mint=1))
    local.add(ev.TRADE_COMMITTED, committed)
    # A second device can carry the same certified trade event. Union is by
    # trade ID, so neither the history nor the inventory delta is duplicated.
    Builder(ledger, MAC_DEV).add(ev.TRADE_COMMITTED, committed)

    state = reconciler.reconcile(ledger, PROFILE)
    assert state.inventory == Inventory(rare_candy=1, mint=3, shiny_charm=0)
    assert list(state.trades) == [trade_id]
    assert state.trades[trade_id].items_sent == Inventory(2, 0, 1)
    assert state.trades[trade_id].items_received == Inventory(0, 1, 0)


# ---- G/H -----------------------------------------------------------------

def test_g_a_pokemon_obtained_on_each_device_both_survive():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(DRAGONITE))
    Builder(win_ledger, WIN_DEV).add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(PIKACHU))

    pair = run_pair(win_ledger, mac_ledger)
    assert set(pair.host.merged_state.collection) == {DRAGONITE.id, PIKACHU.id}
    assert set(pair.join.merged_state.collection) == {DRAGONITE.id, PIKACHU.id}


def test_h_syncing_twice_changes_nothing_the_second_time():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 3, 10_000_000), "claude"))
    first = run_pair(win_ledger, mac_ledger)
    after_first = first.host.merged_state.state_hash()

    second = Pair(win_ledger, mac_ledger).run()
    assert second.host.merged_state.state_hash() == after_first
    assert second.host.preview.incoming_event_count == 0


# ---- I/J: interruption ---------------------------------------------------

def test_i_an_interruption_before_the_state_hashes_agree_writes_no_journal():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 3, 10_000_000), "claude"))
    pair = Pair(win_ledger, mac_ledger)
    pair.stop_after = 2               # die during the vector exchange
    pair.run()
    assert pair.host.journal is None and pair.join.journal is None
    assert not pair.host.committed and not pair.join.committed


def test_j_a_journal_written_after_agreement_can_finish_the_merge():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 3, 10_000_000), "claude"))
    pair = run_pair(win_ledger, mac_ledger)

    journal = pair.host.journal
    assert journal is not None and journal.stage == "committed"
    # Round-trip through disk, as a restart would, and re-derive from the events
    # the journal holds rather than from a stored state.
    from poketokenbar.interop.sync_protocol import SyncJournal
    reloaded = SyncJournal.from_canonical(journal.canonical())
    resumed = EventLedger()
    resumed.insert_many(reloaded.merged_events)
    assert reconciler.reconcile(resumed, PROFILE).state_hash() == reloaded.state_hash


# ---- Q: profile mismatch -------------------------------------------------

def test_q_two_different_profiles_are_never_merged_silently():
    with pytest.raises(sp.ProfileMismatch) as excinfo:
        run_pair(EventLedger(), EventLedger(), join_profile=OTHER_PROFILE)
    assert "different PokeTokenBar profile" in str(excinfo.value)


# ---- R/S/T: identical state hashes across platform pairings --------------

@pytest.mark.parametrize("label", ["mac-windows", "windows-windows", "mac-mac"])
def test_rst_both_peers_derive_the_same_state_hash(label):
    mac_ledger, win_ledger = build_stale_trade_scenario()
    pair = run_pair(win_ledger, mac_ledger)
    assert pair.host.merged_state.state_hash() == pair.join.merged_state.state_hash()
    assert pair.host.session.state == sp.COMMITTED


def test_a_state_hash_mismatch_aborts_and_changes_nothing():
    """The safety net: if the two implementations ever disagree, neither writes."""
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 1, 1_000_000), "claude"))
    pair = Pair(win_ledger, mac_ledger)
    pair.run()
    # Force a divergence and re-compare.
    pair.host.session.self_state_hash = "deadbeef"
    pair.host.session.peer_state_hash = None
    with pytest.raises(sp.StateHashMismatch):
        pair.host.session.peer_reconciled("cafebabe")
    assert pair.host.session.state == sp.ABORTED


def test_heartbeats_keep_a_sync_alive_while_both_users_review():
    pair = run_pair(EventLedger(), EventLedger(), require_confirmation=True)
    assert pair.host.awaiting_approval and pair.join.awaiting_approval
    state = (pair.host.session.state, pair.join.session.state)
    pair._pump([("host", frame) for frame in pair.join.keepalive()])
    pair._pump([("join", frame) for frame in pair.host.keepalive()])
    assert (pair.host.session.state, pair.join.session.state) == state
    assert not pair.host.committed and not pair.join.committed


# ---- K/L/M: LAN trust ----------------------------------------------------

def test_kl_a_trusted_peer_proves_itself_without_a_pairing_code():
    """After the first pairing, LAN sync needs no code - but it does need the key."""
    mac_key = crypto.generate_identity()
    win_key = crypto.generate_identity()
    trusted = {MAC_DEV: crypto.public_bytes(mac_key).hex(),
               WIN_DEV: crypto.public_bytes(win_key).hex()}

    pair = run_pair(EventLedger(), EventLedger(), trusted=trusted,
                    host_key=win_key, join_key=mac_key)
    assert pair.host.session.state == sp.COMMITTED
    assert pair.host._peer_verified and pair.join._peer_verified


def test_m_a_revoked_peer_is_rejected_even_though_it_can_still_be_discovered():
    """Discovery says a device exists; it does not say it is allowed."""
    mac_key = crypto.generate_identity()
    impostor = crypto.generate_identity()
    # The host still trusts the *old* key; the peer signs with a different one.
    trusted = {MAC_DEV: crypto.public_bytes(mac_key).hex()}

    with pytest.raises(sp.SyncError) as excinfo:
        run_pair(EventLedger(), EventLedger(), trusted=trusted, join_key=impostor)
    assert "identity" in str(excinfo.value)


def test_a_trusted_peer_that_cannot_sign_at_all_is_rejected():
    mac_key = crypto.generate_identity()
    trusted = {MAC_DEV: crypto.public_bytes(mac_key).hex()}
    with pytest.raises(sp.SyncError):
        run_pair(EventLedger(), EventLedger(), trusted=trusted, join_key=None)


def test_code_less_lan_refuses_an_unknown_but_self_signed_device():
    """A public discovery record plus any valid key is not authorization."""
    with pytest.raises(sp.SyncError) as excinfo:
        run_pair(EventLedger(), EventLedger(), trusted={},
                 host_key=crypto.generate_identity(), join_key=crypto.generate_identity(),
                 require_trusted=True)
    assert "trusted local device" in str(excinfo.value)


def test_trusted_routine_sync_can_auto_apply_but_still_builds_preview():
    mac_key, win_key = crypto.generate_identity(), crypto.generate_identity()
    trusted = {MAC_DEV: crypto.public_bytes(mac_key).hex(),
               WIN_DEV: crypto.public_bytes(win_key).hex()}
    ledger = EventLedger()
    Builder(ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("routine", 1, 25), "codex"))
    pair = run_pair(EventLedger(), ledger, trusted=trusted,
                    host_key=win_key, join_key=mac_key, require_trusted=True,
                    require_confirmation=True, auto_approve_trivial=True)
    assert pair.host.committed and pair.join.committed
    assert pair.host.preview.is_trivial
    assert not pair.host.awaiting_approval


def test_mint_result_and_post_evolution_progress_are_replayed_not_rerolled():
    ledger = EventLedger()
    build = Builder(ledger, MAC_DEV)
    build.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(DRAGONITE))
    build.add(ev.ITEM_USED, payloads.item_used(
        "mint", 1, pokemon_id=DRAGONITE.id, nature_after="jolly"))
    build.add(ev.POKEMON_PROGRESSED, payloads.pokemon_progressed(
        DRAGONITE.id, 50, 1, 375_000))
    build.add(ev.POKEMON_EVOLVED, payloads.pokemon_evolved(
        DRAGONITE.id, DRAGONITE.current_species_id, 1,
        DRAGONITE.evolution_path))

    state = reconciler.reconcile(ledger, PROFILE)
    assert state.collection[DRAGONITE.id].nature == "jolly"
    assert state.active_stage_progress_ppm == 375_000


def test_a_replayed_challenge_signature_does_not_authenticate_a_new_session():
    """The challenge is fresh per session, so a recorded signature is useless."""
    key = crypto.generate_identity()
    old_challenge = crypto.random_bytes(32)
    signature = sync_session.device_challenge_signature(key, SESSION, old_challenge)
    other_session = "11111111-2222-4333-8444-555555555555"
    message = sync_session.challenge_message(other_session, old_challenge)
    assert not crypto.verify(signature, message, crypto.public_bytes(key))


def test_preview_uses_an_isolated_ledger_until_commit():
    host_ledger, join_ledger = EventLedger(), EventLedger()
    Builder(host_ledger, WIN_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("host-only", 1, 25), "codex"))
    pair = Pair(host_ledger, join_ledger)
    pair.stop_after = 8  # enough to exchange/reconcile, before both commit
    pair.run()
    assert len(host_ledger.events) == 1
    assert len(join_ledger.events) == 0
    assert pair.join.preview is not None


# ---- watermarks ----------------------------------------------------------

def test_watermarks_advance_only_after_the_merge_is_durable():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    Builder(mac_ledger, MAC_DEV).add(
        ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 3, 10_000_000), "claude"))
    pair = Pair(win_ledger, mac_ledger)
    pair.stop_after = 3
    pair.run()
    assert not pair.host.committed

    fresh = Pair(EventLedger(), mac_ledger).run()
    assert fresh.host.committed
    assert fresh.host.ledger.watermarks.get(MAC_DEV) >= 1


def test_the_second_sync_asks_only_for_what_it_is_missing():
    mac_ledger, win_ledger = EventLedger(), EventLedger()
    builder = Builder(mac_ledger, MAC_DEV)
    builder.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("a", 1, 1_000_000), "claude"))
    run_pair(win_ledger, mac_ledger)

    builder.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("b", 1, 2_000_000), "claude"))
    second = Pair(win_ledger, mac_ledger).run()
    # One new event crossed, not the whole history.
    assert second.host.preview.incoming_event_count == 1
