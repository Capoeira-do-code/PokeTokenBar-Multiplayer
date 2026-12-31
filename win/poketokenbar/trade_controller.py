"""Production LAN transport for the encrypted trade state machine.

The protocol driver remains deterministic and I/O-free.  This controller owns
one TCP connection, keeps all socket work off Tk's thread, and publishes a
small thread-safe snapshot for the UI.  Invite secrets are one-use and never
written to disk; transaction reservations and certificates are persisted by
``MultiplayerStore`` before their protocol frames leave the process.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from .interop import invite, trade_protocol
from .interop.identity import WINDOWS
from .interop.model import Inventory
from .interop.trade_session import TradeDriver
from .session_transport import SessionTransport


@dataclass(frozen=True)
class TradeSnapshot:
    status: str
    code: str
    error: str
    connected: bool
    peer_name: str
    peer_platform: str
    peer_collection: tuple
    peer_spendable: int
    peer_inventory: Inventory
    peer_supports_items: bool
    self_offer_pokemon: tuple[str, ...]
    self_offer_tokens: int
    self_offer_items: Inventory
    peer_offer_pokemon: tuple[str, ...]
    peer_offer_tokens: int
    peer_offer_items: Inventory
    self_locked: bool
    peer_locked: bool
    self_confirmed: bool
    peer_confirmed: bool
    committed: bool


class TradeController(SessionTransport):
    def __init__(self, store, lifetime_tokens, changed=None, tunnel_manager=None):
        super().__init__(invite.KIND_TRADE, store, lifetime_tokens, changed, tunnel_manager)
        self._queued_offer = None
        self._offer_worker_running = False

    def _committed(self):
        return self._driver is not None and self._driver.applied is not None

    def _publish_state(self):
        if self._committed():
            self._status = "Trade committed"
            return True
        if self._driver.session.state == trade_protocol.ABORTED:
            self._status = "Cancelled by the other trainer"
            return True
        if self._driver.session.proposal is not None:
            self._status = "Connected"
        if self._driver.error:
            self._error = self._driver.error
        return False

    def _on_disconnect(self):
        self._queued_offer = None
        if self._driver is not None and not self._committed():
            self._driver.release_uncommitted()

    def set_offer(self, pokemon_ids: list[str], tokens: int, items=None) -> None:
        with self._lock:
            self._send(self._offer_frames(pokemon_ids, tokens, items))
        self._notify()

    def _offer_frames(self, pokemon_ids, tokens, items):
        driver = self._require_driver()
        if driver.session.proposal is None:
            raise RuntimeError("Wait until both collections are ready.")
        if driver.session.self_locked:
            raise RuntimeError("Unlock the offer before changing it.")
        tokens = int(tokens)
        offered_items = items if isinstance(items, Inventory) else Inventory.from_stored(items or {})
        unique_pokemon = sorted(set(pokemon_ids))
        if set(unique_pokemon) - set(driver.owned):
            raise ValueError("The offer contains a Pokemon you do not own.")
        if not 0 <= tokens <= self.store.game.currency(self._lifetime()):
            raise ValueError("The offer exceeds the available game-token balance.")
        if not self.store.tradeable_inventory().covers(offered_items):
            raise ValueError("The offer contains more items than are available.")
        if not offered_items.is_empty and not driver.peer_supports_items:
            raise ValueError("The other trainer needs a newer build to trade items.")
        self._error = ""
        if (driver.self_offer.pokemon == unique_pokemon and
                driver.self_offer.tokens == tokens and
                driver.self_offer.items == offered_items):
            return []
        return driver.set_offer(unique_pokemon, tokens, offered_items)

    def queue_offer(self, pokemon_ids: list[str], tokens: int, items=None) -> None:
        """Coalesce live UI drafts away from Tk's thread."""
        with self._lock:
            self._queued_offer = (list(pokemon_ids), int(tokens), items)
            if self._offer_worker_running:
                return
            self._offer_worker_running = True

        def publish_latest():
            while True:
                with self._lock:
                    draft, self._queued_offer = self._queued_offer, None
                    if draft is None:
                        self._offer_worker_running = False
                        return
                    try:
                        self._send(self._offer_frames(*draft))
                    except Exception as exc:
                        self._error = str(exc) or type(exc).__name__
                self._notify()

        self._start_worker(publish_latest)

    def lock_offer(self, pokemon_ids=None, tokens=0, items=None) -> None:
        """Publish the final draft and lock its hash without an intervening edit."""
        with self._lock:
            driver = self._require_driver()
            if driver.session.proposal is None:
                raise RuntimeError("Wait until both collections are ready.")
            draft = (pokemon_ids, tokens, items) if pokemon_ids is not None else self._queued_offer
            self._queued_offer = None
            frames = self._offer_frames(*draft) if draft is not None else []
            self._send(frames + driver.lock())
        self._notify()

    def unlock_offer(self) -> None:
        with self._lock:
            frames = self._require_driver().unlock()
            self._send(frames)
        self._notify()

    def confirm(self) -> None:
        with self._lock:
            driver = self._require_driver()
            try:
                with self._game_transaction():
                    frames = driver.confirm()
                self._send(frames)
            except Exception as exc:
                self._end(self._generation, exc)
                raise
        self._notify()

    def cancel(self) -> None:
        """Best-effort peer notification followed by a local, durable abort."""
        frames = []
        with self._lock:
            driver = self._driver
            http_host = self._http_host
            if (driver is not None and self._socket is not None and
                    driver.channel is not None and driver.applied is None):
                try:
                    frames = driver.abort_trade("cancelled by the other trainer")
                except Exception:
                    frames = []
            try:
                self._send(frames)
            except Exception:
                pass
        if frames and http_host is not None:
            http_host.wait_until_drained(timeout=1.5)
        self.close()
        with self._lock:
            self._status = "Cancelled"
            self._error = ""
        self._notify()

    def snapshot(self) -> TradeSnapshot:
        with self._lock:
            d = self._driver
            s = d.session if d else None
            return TradeSnapshot(
                status=self._status, code=self._code, error=self._error,
                connected=self._socket is not None,
                peer_name=d.peer_display_name if d else "",
                peer_platform=d.peer_platform if d else "",
                peer_collection=tuple(d.peer_collection) if d else (),
                peer_spendable=d.peer_spendable if d else 0,
                peer_inventory=d.peer_inventory if d else Inventory(),
                peer_supports_items=bool(d and d.peer_supports_items),
                self_offer_pokemon=tuple(d.self_offer.pokemon) if d else (),
                self_offer_tokens=d.self_offer.tokens if d else 0,
                self_offer_items=d.self_offer.items if d else Inventory(),
                peer_offer_pokemon=tuple(d.peer_offer.pokemon) if d else (),
                peer_offer_tokens=d.peer_offer.tokens if d else 0,
                peer_offer_items=d.peer_offer.items if d else Inventory(),
                self_locked=bool(s and s.self_locked),
                peer_locked=bool(s and s.peer_locked),
                self_confirmed=bool(s and s.self_confirmed),
                peer_confirmed=bool(s and s.peer_confirmed),
                committed=bool(d and d.applied))

    def _new_driver(self, session_id: str, is_host: bool) -> TradeDriver:
        identity = self.store.identity
        return TradeDriver(
            session_id=session_id, is_host=is_host,
            trainer_id=identity.trainer_id, display_name=self.store.display_name,
            platform=WINDOWS, ledger=self.store.trade_ledger,
            owned_pokemon=self.store.owned_pokemon(),
            wallet_spendable=self.store.game.currency(self._lifetime()),
            owned_items=self.store.current_inventory(),
            validate_live_offer=lambda offer: self.store.trade_ledger.validate_offer(
                offer, set(self.store.owned_pokemon()),
                self.store.game.currency(self._lifetime()), self.store.current_inventory()),
            persist_callback=self.store.persist_trade_ledger,
            apply_callback=lambda applied: self.store.finish_trade(
                applied, self._lifetime()))
