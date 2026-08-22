from __future__ import annotations

import time
import json

from poketokenbar.interop.identity import Identity, WINDOWS
from poketokenbar.interop.model import TradePokemon
from poketokenbar.interop.trade_ledger import TradeLedger
from poketokenbar.interop.event_ledger import EventLedger
from poketokenbar.interop.trust_store import TrustStore
from poketokenbar.interop import event as ev, payloads
from poketokenbar.trade_controller import TradeController
from poketokenbar.sync_controller import SyncController
from poketokenbar.game import Game
from poketokenbar.multiplayer_store import MultiplayerStore
from poketokenbar.pokedata import Pokedex


class _Game:
    def __init__(self) -> None:
        self.reserved = (set(), 0)

    def currency(self, _lifetime: int) -> int:
        return 1_000


class _Store:
    def __init__(self, name: str, mon: TradePokemon) -> None:
        self.identity = Identity.fresh(WINDOWS, name)
        self.display_name = name
        self.trade_ledger = TradeLedger()
        self.game = _Game()
        self._owned = {mon.id: mon}
        self.finished = []
        self.persisted = 0

    def owned_pokemon(self):
        return dict(self._owned)

    def persist_trade_ledger(self):
        self.persisted += 1

    def finish_trade(self, applied, _lifetime):
        if applied.trade_id not in {x.trade_id for x in self.finished}:
            self.finished.append(applied)


def _mon(identifier: str, species: int) -> TradePokemon:
    return TradePokemon(
        id=identifier, base_species_id=species, current_species_id=species,
        final_species_id=species, evolution_path=[species],
        planned_path=[species], graduated=True)


def _wait(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("timed out waiting for LAN trade")


def test_real_lan_controller_commits_once_and_persists_the_journal():
    a_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    b_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    a, b = _Store("A", _mon(a_id, 25)), _Store("B", _mon(b_id, 133))
    host = TradeController(a, lambda: 10_000)
    join = TradeController(b, lambda: 10_000)
    try:
        code = host.host_lan()
        assert code.startswith("PTB1-")
        join.join(code)
        _wait(lambda: len(host.snapshot().peer_collection) == 1 and
              len(join.snapshot().peer_collection) == 1)

        host.set_offer([a_id], 25)
        join.set_offer([b_id], 10)
        _wait(lambda: host.snapshot().peer_offer_pokemon == (b_id,) and
              join.snapshot().peer_offer_pokemon == (a_id,))
        host.lock_offer()
        join.lock_offer()
        _wait(lambda: host.snapshot().peer_locked and join.snapshot().peer_locked)
        host.confirm()
        join.confirm()
        _wait(lambda: len(a.finished) == 1 and len(b.finished) == 1)

        assert a.finished[0].removed_pokemon == [a_id]
        assert b.finished[0].removed_pokemon == [b_id]
        assert a.persisted > 0 and b.persisted > 0
        # Replaying the product callback cannot project the transaction twice.
        a.finish_trade(a.finished[0], 10_000)
        assert len(a.finished) == 1
    finally:
        host.close()
        join.close()


def _legacy_state(include_collection: bool) -> dict:
    state = {
        "companion": {"hatched": False, "anchor": 0, "bonus": 0},
        "pokedex": {"25": {"shiny": False, "count": 1}},
        "catch_log": [{"line": [25], "final": 25, "shiny": False,
                       "nature": "Hardy", "rarity": "Common",
                       "caught_at": "2025-01-02T03:04:05+00:00"}],
        "currency_anchor": 0, "started_at": "2025-01-01T00:00:00+00:00",
    }
    if include_collection:
        state["collection"] = []
    return state


def test_legacy_catch_log_migrates_once_but_cannot_resurrect_traded_pokemon(tmp_path):
    save_path = tmp_path / "save.json"
    save_path.write_text(json.dumps(_legacy_state(False)), encoding="utf-8")
    game = Game(Pokedex(tmp_path / "cache"), save_path)
    game.load(1_000)
    MultiplayerStore(tmp_path, game, "A").initialize_game(1_000)
    assert len(game.collection) == 1
    assert game.catch_log[0]["uuid"] in game.collection

    # `collection: []` is authoritative in current saves: the historical row
    # describes something once raised, not something still owned.
    other = tmp_path / "other"
    other.mkdir()
    current_path = other / "save.json"
    current_path.write_text(json.dumps(_legacy_state(True)), encoding="utf-8")
    current = Game(Pokedex(other / "cache"), current_path)
    current.load(1_000)
    MultiplayerStore(other, current, "B").initialize_game(1_000)
    assert current.collection == {}


class _SyncStore:
    def __init__(self, identity, amount):
        self.identity = identity
        self.display_name = identity.display_name
        self.ledger = EventLedger()
        self.trust = TrustStore()
        contribution = payloads.UsageContribution.device_local(
            identity.device_id, "test", f"usage-{amount}", amount)
        self.ledger.append(identity.profile_id, identity.device_id, 1, ev.USAGE_ACCRUED,
                           payloads.usage_accrued([contribution], "test"))
        self.journal = None
        self.applied = None

    def set_pending_sync_journal(self, journal):
        self.journal = journal.canonical() if journal else None

    def apply_reconciled(self, state, ledger, _lifetime):
        self.applied = state
        self.ledger = ledger
        self.journal = None


def test_real_lan_sync_waits_for_both_previews_then_commits():
    first = Identity.fresh(WINDOWS, "A")
    second = Identity(first.profile_id, Identity.fresh().device_id,
                      first.trainer_id, "B", WINDOWS)
    a, b = _SyncStore(first, 100), _SyncStore(second, 250)
    host, join = SyncController(a, lambda: 0), SyncController(b, lambda: 0)
    try:
        code = host.host_lan()
        assert code.startswith("PTBSYNC1-")
        join.join(code)
        _wait(lambda: host.snapshot().awaiting_approval and
              join.snapshot().awaiting_approval)
        assert host.snapshot().preview.progression_gained == 250
        assert join.snapshot().preview.progression_gained == 100
        host.approve()
        assert not host.snapshot().committed
        join.approve()
        _wait(lambda: host.snapshot().committed and join.snapshot().committed)
        assert a.applied.wallet.earned == 350
        assert b.applied.wallet.earned == 350
        assert a.applied.state_hash() == b.applied.state_hash()
    finally:
        host.close()
        join.close()
