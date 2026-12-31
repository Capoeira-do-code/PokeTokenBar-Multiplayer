"""Confirmed, encrypted LAN synchronization for the running Windows app."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from dataclasses import dataclass

from .interop import crypto, invite
from .interop.identity import WINDOWS
from .interop.local_discovery import LocalDiscovery
from .interop.sync_session import SyncDriver
from .session_transport import SessionTransport


@dataclass(frozen=True)
class SyncSnapshot:
    status: str
    code: str
    error: str
    connected: bool
    peer_name: str
    awaiting_approval: bool
    self_approved: bool
    peer_approved: bool
    committed: bool
    preview: object | None


class SyncController(SessionTransport):
    def __init__(self, store, lifetime_tokens, changed=None, tunnel_manager=None):
        super().__init__(invite.KIND_SYNC, store, lifetime_tokens, changed, tunnel_manager)
        self._peer_saved = False
        self._trusted_listener = None
        self._discovery = None
        self._trusted_context = None
        self._service_started = False
        self._shutdown = threading.Event()
        self._auto_enabled = lambda: False
        self._auto_last_attempt: dict[str, float] = {}

    def configure_auto_sync(self, enabled) -> None:
        self._auto_enabled = enabled or (lambda: False)

    def start_local_service(self) -> None:
        """Advertise a trusted-only LAN endpoint; safe to call repeatedly."""
        with self._lock:
            if self._service_started:
                return
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("0.0.0.0", 0))
            listener.listen(4)
            listener.settimeout(1)
            self._trusted_listener = listener
            self._service_started = True
            self._shutdown.clear()
            self._rotate_trusted_context_locked()
            session_id, private, nonce = self._trusted_context
            discovery = LocalDiscovery(
                self.store.identity.device_id, self.store.display_name, WINDOWS,
                self.store.identity.profile_id, listener.getsockname()[1],
                session_id=session_id,
                host_public_key_hex=crypto.public_bytes(private).hex(),
                session_nonce_hex=nonce.hex())
            self._discovery = discovery
        discovery.start()
        threading.Thread(target=self._trusted_accept_loop,
                         name="poke-sync-trusted-host", daemon=True).start()
        threading.Thread(target=self._auto_loop,
                         name="poke-sync-auto", daemon=True).start()

    def shutdown(self) -> None:
        self.close()
        self._shutdown.set()
        with self._lock:
            listener, discovery = self._trusted_listener, self._discovery
            self._trusted_listener = self._discovery = None
            self._service_started = False
        if listener:
            try:
                listener.close()
            except OSError:
                pass
        if discovery:
            discovery.stop()

    def trusted_visible(self):
        discovery = self._discovery
        if discovery is None:
            return []
        return discovery.trusted_visible(self.store.trust.trusted_keys)

    def sync_trusted(self, device_id: str) -> None:
        self._ensure_session_allowed()
        peer = next((p for p in self.trusted_visible() if p.device_id == device_id), None)
        if peer is None:
            raise ConnectionError("That trusted device is not currently reachable on the LAN.")
        try:
            public = bytes.fromhex(peer.host_public_key_hex)
            nonce = bytes.fromhex(peer.session_nonce_hex)
            uuid.UUID(peer.session_id)
        except (ValueError, TypeError) as exc:
            raise ValueError("The trusted device advertised an invalid session.") from exc
        if len(public) != crypto.KEY_BYTES or len(nonce) != crypto.KEY_BYTES:
            raise ValueError("The trusted device advertised an invalid key.")
        self._join("trusted", (peer.host, peer.port), peer.session_id, public, nonce)

    def approve(self) -> None:
        with self._lock:
            driver = self._require_driver()
            try:
                with self._game_transaction():
                    frames = driver.approve()
                    self._publish_state()
                self._send(frames)
            except Exception as exc:
                self._end(self._generation, exc)
                raise
        self._notify()

    def _committed(self):
        return self._driver is not None and self._driver.committed

    def _publish_state(self):
        if self._committed():
            # Either approve() or handling a peer frame can commit. Record the
            # pairing before sending the last ACK: the peer can close as soon
            # as it sees our READY, before the final two frames are flushed.
            self._status = "Sync committed"
            self._record_peer_after_commit()
            return True
        if self._driver.awaiting_approval:
            self._status = "Review and approve the sync preview"
        elif self._driver.session.self_ready:
            self._status = "Waiting for the other device to approve"
        else:
            self._status = "Connected; reconciling"
        return False

    def _on_disconnect(self):
        self._peer_saved = False
        if self._driver and self._driver.journal and not self._committed():
            if not (self._driver.session.self_ready and self._driver.session.peer_ready):
                self.store.set_pending_sync_journal(None)
                self._driver.journal = None
                self._driver.awaiting_approval = False

    def snapshot(self) -> SyncSnapshot:
        with self._lock:
            d = self._driver
            return SyncSnapshot(
                self._status, self._code, self._error, self._socket is not None,
                d.session.peer_display_name if d else "",
                bool(d and d.awaiting_approval),
                bool(d and d.session.self_ready),
                bool(d and d.session.peer_ready),
                bool(d and d.committed),
                d.preview if d else None)

    def _new_driver(self, session_id: str, host: bool) -> SyncDriver:
        remote = self._mode == "remote"
        trusted_only = self._mode == "trusted"
        identity = self.store.identity
        return SyncDriver(
            session_id=session_id, is_host=host,
            profile_id=identity.profile_id, device_id=identity.device_id,
            display_name=self.store.display_name, platform=WINDOWS,
            ledger=self.store.ledger, identity_key=self.store.trust.identity_key,
            trusted_peers={} if remote else self.store.trust.trusted_keys,
            require_trusted_peer=trusted_only,
            require_confirmation=True,
            auto_approve_trivial=trusted_only,
            persist_journal_callback=self.store.set_pending_sync_journal,
            apply_callback=lambda state, ledger: self.store.apply_reconciled(
                state, ledger, self._lifetime()))

    def _record_peer_after_commit(self) -> None:
        with self._lock:
            if self._peer_saved or self._driver is None:
                return
            driver, mode = self._driver, self._mode
        peer_id = driver.session.peer_device_id
        if not peer_id:
            return
        if mode == "lan_pairing":
            key = driver.peer_identity_public_key_hex
            if not key:
                raise PermissionError("The paired device did not provide an identity key.")
            self.store.remember_lan_peer(
                device_id=peer_id,
                display_name=driver.session.peer_display_name,
                platform=driver.session.peer_platform,
                public_key_hex=key)
        elif mode == "trusted":
            self.store.record_trusted_sync(peer_id)
        with self._lock:
            self._peer_saved = True

    def _rotate_trusted_context_locked(self) -> None:
        self._trusted_context = (
            str(uuid.uuid4()), crypto.generate_ephemeral(), crypto.random_bytes(32))
        if self._discovery is not None:
            session_id, private, nonce = self._trusted_context
            self._discovery.update_session(
                session_id=session_id,
                host_public_key_hex=crypto.public_bytes(private).hex(),
                session_nonce_hex=nonce.hex())

    def _trusted_accept_loop(self):
        listener = self._trusted_listener
        while listener is not None and listener is self._trusted_listener:
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if not self._session_allowed():
                conn.close()
                continue
            with self._lock:
                if self.is_active() or listener is not self._trusted_listener:
                    conn.close()
                    continue
                self._generation += 1
                generation = self._generation
                session_id, private, nonce = self._trusted_context
                self._mode = "trusted"
                self._socket = conn
                self._status, self._error = "Authenticating trusted local device", ""
            error = None
            try:
                with self._lock:
                    if generation != self._generation:
                        continue
                    self._driver = self._new_driver(session_id, True)
                self._handshake(generation, conn, private, nonce)
            except Exception as exc:
                error = exc
            finally:
                self._end(generation, error, conn)
                with self._lock:
                    if listener is self._trusted_listener:
                        self._rotate_trusted_context_locked()

    def _auto_loop(self) -> None:
        while not self._shutdown.wait(10):
            try:
                if not self._auto_enabled():
                    continue
                if not self._session_allowed():
                    continue
                if self.is_active():
                    continue
                # Stable ordering prevents two installations auto-connecting to
                # one another at the same moment.
                peers = [p for p in self.trusted_visible()
                         if self.store.identity.device_id < p.device_id]
                now = time.monotonic()
                peer = next((p for p in peers
                             if now - self._auto_last_attempt.get(p.device_id, -300) >= 300), None)
                if peer is not None:
                    self._auto_last_attempt[peer.device_id] = now
                    self.sync_trusted(peer.device_id)
            except Exception:
                pass
