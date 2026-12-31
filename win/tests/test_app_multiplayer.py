from __future__ import annotations

import time
import json

from poketokenbar.interop.http_duplex import HTTPDuplexError, HTTPDuplexHost
from poketokenbar.interop.identity import Identity, WINDOWS
from poketokenbar.interop.model import Inventory, TradePokemon
from poketokenbar.interop.trade_ledger import AppliedTrade, TradeLedger
from poketokenbar.interop.event_ledger import EventLedger
from poketokenbar.interop.trust_store import TrustStore
from poketokenbar.interop import event as ev, payloads
from poketokenbar.trade_controller import TradeController
from poketokenbar.sync_controller import SyncController
from poketokenbar.game import Game
from poketokenbar.multiplayer_store import MultiplayerStore
from poketokenbar.pokedata import Pokedex


class _Game:
    def __init__(self, inventory: Inventory | None = None) -> None:
        self.reserved = (set(), 0)
        inventory = inventory or Inventory()
        self.candies = inventory.rare_candy
        self.mints = inventory.mint
        self.shiny_charms = inventory.shiny_charm

    def currency(self, _lifetime: int) -> int:
        return 1_000


class _Store:
    def __init__(self, name: str, mon: TradePokemon,
                 inventory: Inventory | None = None) -> None:
        self.identity = Identity.fresh(WINDOWS, name)
        self.display_name = name
        self.trade_ledger = TradeLedger()
        self.game = _Game(inventory)
        self._owned = {mon.id: mon}
        self.finished = []
        self.persisted = 0

    def owned_pokemon(self):
        return dict(self._owned)

    def current_inventory(self):
        return Inventory(self.game.candies, self.game.mints, self.game.shiny_charms)

    def tradeable_inventory(self):
        return self.trade_ledger.available_items(self.current_inventory())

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


class _Tunnel:
    def __init__(self, url):
        self.url = url
        self.is_running = True


class _LoopbackTunnelManager:
    """Expose the HTTP bridge directly while exercising remote semantics."""

    def __init__(self):
        self.tunnel = None
        self.stops = 0

    def start(self, local_port):
        self.tunnel = _Tunnel(f"http://127.0.0.1:{local_port}")
        return self.tunnel

    def stop(self):
        self.stops += 1
        self.tunnel = None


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
        _wait(lambda: not host.snapshot().connected and not join.snapshot().connected)

        assert a.finished[0].removed_pokemon == [a_id]
        assert b.finished[0].removed_pokemon == [b_id]
        assert a.persisted > 0 and b.persisted > 0
        # Replaying the product callback cannot project the transaction twice.
        a.finish_trade(a.finished[0], 10_000)
        assert len(a.finished) == 1
    finally:
        host.close()
        join.close()


def test_real_lan_controller_commits_item_offers_in_both_directions():
    a_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    b_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    a = _Store("A", _mon(a_id, 25), Inventory(rare_candy=3, shiny_charm=1))
    b = _Store("B", _mon(b_id, 133), Inventory(mint=2))
    host = TradeController(a, lambda: 10_000)
    join = TradeController(b, lambda: 10_000)
    try:
        join.join(host.host_lan())
        _wait(lambda: host.snapshot().peer_supports_items
              and join.snapshot().peer_supports_items)

        host.set_offer([], 0, Inventory(rare_candy=2, shiny_charm=1))
        join.set_offer([], 0, Inventory(mint=1))
        # A late offer invalidates both locks. Both peers must have seen
        # the same items before we simulate the trainers locking them.
        _wait(lambda: host.snapshot().peer_offer_items == Inventory(mint=1)
              and join.snapshot().peer_offer_items == Inventory(rare_candy=2, shiny_charm=1))
        host.lock_offer()
        join.lock_offer()
        _wait(lambda: host.snapshot().peer_locked and join.snapshot().peer_locked)
        host.confirm()
        join.confirm()
        _wait(lambda: len(a.finished) == 1 and len(b.finished) == 1)

        assert a.finished[0].items_sent == Inventory(2, 0, 1)
        assert a.finished[0].items_received == Inventory(0, 1, 0)
        assert b.finished[0].items_sent == Inventory(0, 1, 0)
        assert b.finished[0].items_received == Inventory(2, 0, 1)
    finally:
        host.close()
        join.close()


def test_cancel_before_publication_does_not_restart_the_tunnel(monkeypatch):
    manager = _LoopbackTunnelManager()
    store = _Store("A", _mon("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 25))
    host = TradeController(store, lambda: 10_000, tunnel_manager=manager)
    attempts = []

    def cancel(bridge, public_url):
        attempts.append(manager.tunnel)
        host.close()
        raise HTTPDuplexError("Cancelled")

    monkeypatch.setattr(HTTPDuplexHost, "ready_endpoint", cancel)
    assert host.host_remote() == ""
    assert len(attempts) == 1
    assert manager.tunnel is None
    assert not host.is_active() and not host.snapshot().code


def test_remote_trade_only_publishes_after_successful_retry(monkeypatch):
    manager = _LoopbackTunnelManager()
    store = _Store("A", _mon("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 25))
    host = TradeController(store, lambda: 10_000, tunnel_manager=manager)
    probe = HTTPDuplexHost.ready_endpoint
    attempts = []

    def delayed(bridge, public_url):
        assert not host.snapshot().code
        attempts.append(manager.tunnel)
        if len(attempts) == 1:
            raise HTTPDuplexError("Not reachable yet")
        return probe(bridge, public_url)

    monkeypatch.setattr(HTTPDuplexHost, "ready_endpoint", delayed)
    try:
        code = host.host_remote()
        assert len(attempts) == 2 and attempts[0] is not attempts[1]
        assert code.startswith("PTB1-") and host.snapshot().code == code
    finally:
        host.close()
    assert manager.tunnel is None


def test_remote_trade_uses_http_bridge_and_removes_one_time_endpoint():
    a_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    b_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    a, b = _Store("A", _mon(a_id, 25)), _Store("B", _mon(b_id, 133))
    manager = _LoopbackTunnelManager()
    host = TradeController(a, lambda: 10_000, tunnel_manager=manager)
    join = TradeController(b, lambda: 10_000)
    try:
        code = host.host_remote()
        assert code.startswith("PTB1-")
        assert "127.0.0.1" not in code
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
        _wait(lambda: manager.tunnel is None)

        assert host.snapshot().code == ""
        assert a.finished[0].removed_pokemon == [a_id]
        assert b.finished[0].removed_pokemon == [b_id]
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


def test_committed_trade_debits_tokens_once_persists_and_allows_a_retrade(tmp_path):
    """Wallet, items, and immutable Pokemon IDs survive real store writes."""
    save_path = tmp_path / "save.json"
    game = Game(Pokedex(tmp_path / "cache"), save_path)
    game.load(0)
    game.spent = 100
    game.candies = 3
    game.mints = 1
    game.shiny_charms = 1
    first = _mon("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 25)
    second = _mon("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", 133)
    game.collection = {first.id: first.stored()}
    game.save()
    store = MultiplayerStore(tmp_path, game, "A")
    store.initialize_game(1_000)

    outbound = AppliedTrade(
        trade_id="trade-outbound", proposal_hash="proposal-1",
        removed_pokemon=[first.id], received_pokemon=[second],
        tokens_sent=250, tokens_received=25,
        peer_trainer="trainer-b", peer_display_name="B",
        certificate_hex="certificate-1",
        items_sent=Inventory(rare_candy=2, shiny_charm=1),
        items_received=Inventory(mint=2),
    )
    store.finish_trade(outbound, 1_000)

    assert game.currency(1_000) == 675  # 1,000 - 100 shop - 250 + 25
    assert (game.candies, game.mints, game.shiny_charms) == (1, 3, 0)
    assert set(game.collection) == {second.id}
    assert game.reserved_tokens == 0
    # Replaying the same certificate is idempotent.
    store.finish_trade(outbound, 1_000)
    assert game.currency(1_000) == 675
    assert len(store.trade_history) == 1

    # A new trade ID between the same trainers is valid, and may send back a
    # Pokemon received earlier because ownership is based on its stable UUID.
    returned = AppliedTrade(
        trade_id="trade-return", proposal_hash="proposal-2",
        removed_pokemon=[second.id], received_pokemon=[first],
        tokens_sent=0, tokens_received=0,
        peer_trainer="trainer-b", peer_display_name="B",
        certificate_hex="certificate-2",
    )
    store.finish_trade(returned, 1_000)
    assert set(game.collection) == {first.id}
    assert len(store.trade_history) == 2

    reloaded = Game(Pokedex(tmp_path / "cache-reloaded"), save_path)
    reloaded.load(1_000)
    assert reloaded.currency(1_000) == 675
    assert (reloaded.candies, reloaded.mints, reloaded.shiny_charms) == (1, 3, 0)
    assert set(reloaded.collection) == {first.id}

    persisted_store = MultiplayerStore(tmp_path, reloaded, "A")
    assert persisted_store.trade_history[0].items_sent == Inventory(2, 0, 1)
    assert persisted_store.trade_history[0].items_received == Inventory(0, 2, 0)


def test_paired_device_nickname_is_local_and_survives_restart(tmp_path):
    game = Game(Pokedex(tmp_path / "cache"), tmp_path / "save.json")
    store = MultiplayerStore(tmp_path, game, "A")
    peer = Identity.fresh(WINDOWS, "Original name")
    store.trust.remember_authenticated_pair(
        device_id=peer.device_id, profile_id=store.identity.profile_id,
        display_name=peer.display_name, platform=WINDOWS,
        identity_public_key_hex=TrustStore().identity_public_key_hex)
    store.persist()

    assert store.rename_peer(peer.device_id, "  Gaming   PC  ")
    reloaded = MultiplayerStore(tmp_path, game, "A")
    assert reloaded.trust.peers[peer.device_id].display_name == "Gaming PC"
    # Nicknames are private trust metadata, never synchronization events.
    assert not any(event.type == ev.DEVICE_PAIRED for event in reloaded.ledger.events.values())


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
        self.paired = []

    def set_pending_sync_journal(self, journal):
        self.journal = journal.canonical() if journal else None

    def apply_reconciled(self, state, ledger, _lifetime):
        self.applied = state
        self.ledger = ledger
        self.journal = None

    def remember_lan_peer(self, *, device_id, display_name, platform,
                          public_key_hex):
        self.paired.append(device_id)
        self.trust.remember_authenticated_pair(
            device_id=device_id, profile_id=self.identity.profile_id,
            display_name=display_name, platform=platform,
            identity_public_key_hex=public_key_hex)

    def record_trusted_sync(self, device_id, host=None):
        self.trust.record_sync(device_id, host=host)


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
        _wait(lambda: not host.snapshot().connected and not join.snapshot().connected)
        assert a.applied.wallet.earned == 350
        assert b.applied.wallet.earned == 350
        assert a.applied.state_hash() == b.applied.state_hash()
        assert a.paired == [second.device_id]
        assert b.paired == [first.device_id]
        assert a.trust.is_trusted(second.device_id)
        assert b.trust.is_trusted(first.device_id)
    finally:
        host.close()
        join.close()


def test_remote_sync_uses_fresh_http_tunnel_and_requires_both_approvals():
    first = Identity.fresh(WINDOWS, "A")
    second = Identity(first.profile_id, Identity.fresh().device_id,
                      first.trainer_id, "B", WINDOWS)
    a, b = _SyncStore(first, 100), _SyncStore(second, 250)
    manager = _LoopbackTunnelManager()
    host = SyncController(a, lambda: 0, tunnel_manager=manager)
    join = SyncController(b, lambda: 0)
    try:
        code = host.host_remote()
        assert code.startswith("PTBSYNC1-")
        assert "127.0.0.1" not in code
        join.join(code)
        _wait(lambda: host.snapshot().awaiting_approval and
              join.snapshot().awaiting_approval)
        host.approve()
        assert not host.snapshot().committed
        join.approve()
        _wait(lambda: host.snapshot().committed and join.snapshot().committed)
        _wait(lambda: manager.tunnel is None)

        assert a.applied.state_hash() == b.applied.state_hash()
        assert host.snapshot().code == ""
    finally:
        host.close()
        join.close()


def _sync_pair():
    first = Identity.fresh(WINDOWS, "A")
    second = Identity(first.profile_id, Identity.fresh().device_id,
                      first.trainer_id, "B", WINDOWS)
    return (SyncController(_SyncStore(first, 100), lambda: 0),
            SyncController(_SyncStore(second, 250), lambda: 0))


def test_approval_that_commits_locally_also_records_pair_and_releases_both_guards():
    host, join = _sync_pair()
    try:
        # Force each side to commit in approve(), rather than on the TCP
        # reader thread. Previously the last approver could miss the pairing.
        for first, last in ((host, join), (join, host)):
            join.join(host.host_lan())
            _wait(lambda: host.snapshot().awaiting_approval and join.snapshot().awaiting_approval)
            first.approve()
            _wait(lambda: last.snapshot().peer_approved)
            last.approve()
            _wait(lambda: not host.is_active() and not join.is_active())
            assert first.snapshot().committed and last.snapshot().committed
            assert last.store.trust.is_trusted(first.store.identity.device_id)
            assert first.store.trust.is_trusted(last.store.identity.device_id)
            assert last.snapshot().status == "Sync committed"
    finally:
        host.close()
        join.close()


def test_cancel_after_only_one_approval_does_not_apply_on_restart():
    host, join = _sync_pair()
    try:
        join.join(host.host_lan())
        _wait(lambda: host.snapshot().awaiting_approval and join.snapshot().awaiting_approval)
        host.approve()
        _wait(lambda: join.snapshot().peer_approved)
        join.close()
        _wait(lambda: not host.is_active())
        assert not host.snapshot().committed and not join.snapshot().committed
        assert host.store.journal is None and join.store.journal is None
        assert join.snapshot().preview is None and join.snapshot().status == "Idle"
    finally:
        host.close()
        join.close()


def test_rehosting_and_locking_the_last_draft_never_publishes_a_stale_offer():
    host = TradeController(_Store("A", _mon("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 1)), lambda: 0)
    join = TradeController(_Store("B", _mon("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", 2)), lambda: 0)
    try:
        host.host_lan()
        join.join(host.host_lan())
        _wait(lambda: host.snapshot().status == "Connected" and join.snapshot().status == "Connected")
        for draft in range(10):
            host.queue_offer([], draft)
        host.lock_offer([], 99)
        _wait(lambda: join.snapshot().peer_locked)
        assert host.snapshot().self_locked
        assert host.snapshot().self_offer_tokens == join.snapshot().peer_offer_tokens == 99
        host.cancel()
        _wait(lambda: not host.is_active() and not join.is_active())
        assert not host.snapshot().peer_name and not host.snapshot().self_locked
        assert join.snapshot().status == "Cancelled by the other trainer"
    finally:
        host.close()
        join.close()


def test_expired_lan_and_http_codes_close_the_listener_and_release_the_guard(monkeypatch):
    from poketokenbar.interop import invite

    monkeypatch.setattr(invite, "default_expiry", lambda: int(time.time()) - 1)
    manager = _LoopbackTunnelManager()
    trade = TradeController(_Store("A", _mon("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 1)),
                            lambda: 0, tunnel_manager=manager)
    try:
        for host in (trade.host_lan, trade.host_remote):
            host()
            _wait(lambda: not trade.is_active())
            assert "expired" in trade.snapshot().error
            assert not trade.snapshot().code
            assert manager.tunnel is None
    finally:
        trade.close()


def _game_store(directory, lifetime):
    directory.mkdir(exist_ok=True)
    game = Game(Pokedex(directory / "cache"), directory / "save.json")
    game.load(lifetime)
    store = MultiplayerStore(directory, game, "Test")
    store.initialize_game(lifetime)
    return store


def test_relaunch_captures_offline_usage_exactly_once_and_sync_preserves_local_egg(tmp_path):
    from poketokenbar.interop import reconciler

    _game_store(tmp_path, 1000)
    store = _game_store(tmp_path, 1500)
    store.game.credited_blocks = ["paid-window"]
    store.game.companion.egg_floor = ["Rare", "Very Rare", "Legendary"]
    store.capture_refresh(1500)
    store.capture_refresh(1500)
    state = reconciler.reconcile(store.ledger, store.identity.profile_id)
    assert state.wallet.earned == 500
    before = store.game.companion.to_dict()
    store.apply_reconciled(state, store.ledger, 1500)
    assert store.game.currency(1500) == 500
    assert store.game.companion.to_dict() == before
    assert store.game.credited_blocks == ["paid-window"]


def test_failed_portable_import_preserves_native_and_multiplayer_state(tmp_path, monkeypatch):
    import pytest

    source = _game_store(tmp_path / "source", 0)
    target = _game_store(tmp_path / "target", 10)
    incoming = source.portable_save(300)
    plan = target.prepare_import(incoming.encoded(), 10)
    before = target.game.native_state()
    before_identity = target.identity
    before_metadata = target.path.read_bytes()

    def fail(*args):
        raise OSError("no space left")

    for obj, method in ((target.game, "_write_atomic"), (target, "persist")):
        with monkeypatch.context() as context:
            context.setattr(obj, method, fail)
            with pytest.raises(OSError):
                target.apply_import(plan, 10)
        assert target.identity == before_identity
        assert target.game.native_state() == before
        assert json.loads(target.game.path.read_text()) == before
        assert target.path.read_bytes() == before_metadata


def test_real_stores_share_a_portable_save_trade_then_sync_and_restart(tmp_path):
    """Exercise all three product paths with the actual on-disk game stores."""
    original = _game_store(tmp_path / "original", 0)
    other = _game_store(tmp_path / "other", 0)
    paired = _game_store(tmp_path / "paired", 0)
    original.game.candies = 5
    other.game.mints = 2
    for store in (original, other):
        store.capture_refresh(100)
        store.game.save()

    plan = paired.prepare_import(original.portable_save(100).encoded(), 0)
    paired.apply_import(plan, 0)
    assert paired.identity.device_id != original.identity.device_id
    assert paired.identity.trainer_id == original.identity.trainer_id

    host = TradeController(original, lambda: 100)
    peer = TradeController(other, lambda: 100)
    try:
        peer.join(host.host_lan())
        _wait(lambda: host.snapshot().peer_supports_items and peer.snapshot().peer_supports_items)
        host.set_offer([], 25, Inventory(rare_candy=1))
        peer.set_offer([], 10, Inventory(mint=1))
        _wait(lambda: host.snapshot().peer_offer_tokens == 10 and
              peer.snapshot().peer_offer_tokens == 25)
        host.lock_offer()
        peer.lock_offer()
        _wait(lambda: host.snapshot().peer_locked and peer.snapshot().peer_locked)
        host.confirm()
        peer.confirm()
        _wait(lambda: not host.is_active() and not peer.is_active())
        assert host.snapshot().committed and peer.snapshot().committed
    finally:
        host.close()
        peer.close()

    source = SyncController(original, lambda: 100)
    target = SyncController(paired, lambda: 0)
    try:
        target.join(source.host_lan())
        _wait(lambda: source.snapshot().awaiting_approval and target.snapshot().awaiting_approval)
        source.approve()
        target.approve()
        _wait(lambda: not source.is_active() and not target.is_active())
        assert source.snapshot().committed and target.snapshot().committed
    finally:
        source.close()
        target.close()

    for store, lifetime, balance, inventory in (
        (original, 100, 85, Inventory(4, 1, 0)),
        (other, 100, 115, Inventory(1, 1, 0)),
        (paired, 0, 85, Inventory(4, 1, 0)),
    ):
        loaded = _game_store(store.directory, lifetime)
        assert loaded.game.currency(lifetime) == balance
        assert loaded.current_inventory() == inventory
        assert len(loaded.trade_history) == 1
