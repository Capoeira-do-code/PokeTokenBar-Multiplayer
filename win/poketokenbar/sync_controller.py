"""Confirmed, encrypted LAN synchronization for the running Windows app."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from dataclasses import dataclass

from .interop import crypto, invite, wire
from .interop.cloudflared import CloudflaredManager
from .interop.http_duplex import HTTPDuplexClient, HTTPDuplexHost
from .interop.identity import WINDOWS
from .interop.local_discovery import LocalDiscovery
from .interop.sync_session import SyncDriver
from .trade_controller import _lan_address, _tcp_endpoint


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


class SyncController:
    def __init__(self, store, lifetime_tokens, changed=None,
                 tunnel_manager=None) -> None:
        self.store = store
        self._lifetime = lifetime_tokens
        self._changed = changed or (lambda: None)
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._listener = None
        self._trusted_listener = None
        self._discovery = None
        self._trusted_context = None
        self._service_started = False
        self._shutdown = threading.Event()
        self._auto_enabled = lambda: False
        self._session_allowed = lambda: True
        self._auto_last_attempt: dict[str, float] = {}
        self._socket = None
        self._remote_connection = None
        self._http_host = None
        self._tunnel_manager = tunnel_manager or CloudflaredManager()
        self._remote_cleanup_started = False
        self._mode = "idle"
        self._peer_saved = False
        self._generation = 0
        self._driver = None
        self._code = ""
        self._status = "Idle"
        self._error = ""
        self._closed = False

    def configure_auto_sync(self, enabled) -> None:
        self._auto_enabled = enabled or (lambda: False)

    def configure_session_guard(self, allowed) -> None:
        self._session_allowed = allowed or (lambda: True)

    def is_active(self) -> bool:
        with self._lock:
            return (self._mode != "idle" or self._socket is not None or
                    self._listener is not None or self._http_host is not None)

    def _ensure_session_allowed(self) -> None:
        if not self._session_allowed():
            raise RuntimeError("Finish or cancel the current trade first.")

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
        self.close()
        with self._lock:
            self._closed = False
            self._mode = "trusted"
            self._peer_saved = False
            self._driver = self._new_driver(
                peer.session_id, False, trusted_only=True)
            self._status, self._error = f"Connecting to {peer.display_name}", ""
        threading.Thread(
            target=self._connect_trusted, args=(peer, public, nonce),
            name="poke-sync-trusted-join", daemon=True).start()
        self._notify()

    def host_lan(self) -> str:
        self._ensure_session_allowed()
        self.close()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", 0))
        listener.listen(1)
        listener.settimeout(1)
        private = crypto.generate_ephemeral()
        secret = invite.new_secret()
        session_id = str(uuid.uuid4())
        endpoint = f"tcp://{_lan_address()}:{listener.getsockname()[1]}"
        code = invite.encode(invite.InvitePayload(
            kind=invite.KIND_SYNC, protocol_version=1, session_id=session_id,
            host_public_key=crypto.public_bytes(private), invite_secret=secret,
            expires_at=invite.default_expiry(), endpoint=endpoint,
            profile_id=self.store.identity.profile_id))
        with self._lock:
            self._closed = False
            self._listener = listener
            self._mode = "lan_pairing"
            self._peer_saved = False
            self._driver = self._new_driver(session_id, True)
            self._code, self._status, self._error = code, "Waiting for paired profile", ""
        threading.Thread(target=self._accept, args=(private, secret),
                         name="poke-sync-host", daemon=True).start()
        self._notify()
        return code

    def host_remote(self) -> str:
        """Host one confirmed Internet sync through a fresh Quick Tunnel."""
        self._ensure_session_allowed()
        self.close()
        with self._lock:
            generation = self._generation
            self._closed = False
        private = crypto.generate_ephemeral()
        secret = invite.new_secret()
        session_id = str(uuid.uuid4())
        expires_at = invite.default_expiry()
        http_host = HTTPDuplexHost()
        try:
            tunnel = self._tunnel_manager.start(http_host.local_port)
            endpoint = http_host.endpoint(tunnel.url)
            code = invite.encode(invite.InvitePayload(
                kind=invite.KIND_SYNC, protocol_version=1,
                session_id=session_id,
                host_public_key=crypto.public_bytes(private),
                invite_secret=secret, expires_at=expires_at,
                endpoint=endpoint, profile_id=self.store.identity.profile_id))
        except Exception:
            http_host.close()
            self._tunnel_manager.stop()
            raise
        with self._lock:
            cancelled = self._closed or generation != self._generation
            if not cancelled:
                self._http_host = http_host
                self._remote_connection = http_host.connection
                self._remote_cleanup_started = False
                self._mode = "remote"
                self._peer_saved = False
                self._driver = self._new_driver(session_id, True, remote=True)
                self._code = code
                self._status = "Waiting through encrypted Quick Tunnel"
                self._error = ""
        if cancelled:
            http_host.close()
            self._tunnel_manager.stop()
            raise RuntimeError("Quick Tunnel startup was cancelled.")
        threading.Thread(
            target=self._accept_remote, args=(http_host.connection, private, secret),
            name="poke-sync-tunnel-host", daemon=True).start()
        threading.Thread(
            target=self._watch_remote, args=(session_id, expires_at),
            name="poke-sync-tunnel-watch", daemon=True).start()
        self._notify()
        return code

    def host_remote_async(self) -> None:
        self._ensure_session_allowed()
        self.close()
        with self._lock:
            self._closed = False
            self._status = "Starting cloudflared Quick Tunnel"
            self._error = ""
        self._notify()

        def start() -> None:
            try:
                self.host_remote()
            except Exception as exc:
                self._fail(exc)

        threading.Thread(target=start, name="poke-sync-tunnel-start",
                         daemon=True).start()

    def join(self, code: str) -> None:
        self._ensure_session_allowed()
        parsed = invite.decode(code)
        if parsed.kind != invite.KIND_SYNC:
            raise ValueError("That is a trade code, not a sync code.")
        if parsed.is_expired() or parsed.protocol_version != 1:
            raise ValueError("The sync code expired or uses another protocol version.")
        if parsed.profile_id != self.store.identity.profile_id:
            raise ValueError(
                "These are different game saves. Open Transfer and import the save "
                "you want to keep on the other device before pairing sync.")
        endpoint = parsed.endpoint
        if endpoint.startswith("tcp://"):
            _tcp_endpoint(endpoint)
        else:
            HTTPDuplexClient(endpoint).close()
        self.close()
        with self._lock:
            self._closed = False
            self._mode = "lan_pairing" if endpoint.startswith("tcp://") else "remote"
            self._peer_saved = False
            self._driver = self._new_driver(
                parsed.session_id, False, remote=not endpoint.startswith("tcp://"))
            self._status, self._error = "Connecting", ""
        threading.Thread(target=self._connect,
                         args=(endpoint, parsed.host_public_key, parsed.invite_secret),
                         name="poke-sync-join", daemon=True).start()
        self._notify()

    def approve(self) -> None:
        with self._lock:
            frames = self._require_driver().approve()
            self._send(frames)
        self._notify()

    def close(self) -> None:
        with self._lock:
            clear_preview = bool(
                self._driver and self._driver.journal and
                self._driver.journal.stage == "preview")
            self._generation += 1
            self._closed = True
            sockets = (self._socket, self._listener, self._remote_connection)
            http_host = self._http_host
            self._socket = self._listener = self._remote_connection = None
            self._http_host = None
            self._code = ""
            self._mode = "idle"
        if clear_preview:
            self.store.set_pending_sync_journal(None)
        for sock in sockets:
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass
                except Exception:
                    pass
        if http_host is not None:
            http_host.close()
        self._tunnel_manager.stop()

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

    def _new_driver(self, session_id: str, host: bool, *, remote: bool = False,
                    trusted_only: bool = False) -> SyncDriver:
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

    def _accept(self, private, secret) -> None:
        conn = None
        try:
            while not self._closed:
                try:
                    conn, _ = self._listener.accept()
                    break
                except socket.timeout:
                    continue
            else:
                return
            conn.settimeout(1)
            with self._lock:
                self._socket = conn
                listener, self._listener = self._listener, None
                self._code = ""
            if listener:
                listener.close()
            body, buffered = self._receive_one(conn)
            self._driver.accept_client_hello(body, private, secret)
            self._status = "Connected; reconciling"
            self._read_loop(conn, buffered)
        except Exception as exc:
            self._fail(exc)
        finally:
            self._release_connection(conn)

    def _accept_remote(self, conn, private, secret) -> None:
        try:
            conn.settimeout(1)
            body, buffered = self._receive_one(conn)
            with self._lock:
                if self._closed:
                    return
                self._socket = conn
                self._code = ""
                self._status = "Authenticating one-use code"
            self._driver.accept_client_hello(body, private, secret)
            self._status = "Connected; reconciling"
            self._read_loop(conn, buffered)
        except Exception as exc:
            self._fail(exc)
        finally:
            self._release_connection(conn)

    def _connect(self, endpoint, public, secret) -> None:
        conn = None
        try:
            if endpoint.startswith("tcp://"):
                host, port = _tcp_endpoint(endpoint)
                conn = socket.create_connection((host, port), timeout=10)
            else:
                conn = HTTPDuplexClient(endpoint)
            conn.settimeout(1)
            with self._lock:
                self._socket = conn
                self._status = "Connected; reconciling"
            self._send(self._driver.start_as_joiner(public, secret))
            self._read_loop(conn)
        except Exception as exc:
            self._fail(exc)
        finally:
            self._release_connection(conn)

    def _connect_trusted(self, peer, public: bytes, nonce: bytes) -> None:
        conn = None
        try:
            conn = socket.create_connection((peer.host, peer.port), timeout=10)
            conn.settimeout(1)
            with self._lock:
                self._socket = conn
                self._status = f"Authenticated local sync with {peer.display_name}"
            self._send(self._driver.start_as_joiner(public, nonce))
            self._read_loop(conn)
        except Exception as exc:
            self._fail(exc)
        finally:
            self._release_connection(conn)

    def _release_connection(self, conn) -> None:
        if conn is None:
            return
        try:
            conn.close()
        except Exception:
            pass
        with self._lock:
            changed = self._socket is conn
            if self._socket is conn:
                self._socket = None
        if changed:
            self._notify()

    def _read_loop(self, conn, buffered=b"") -> None:
        buffer = bytearray(buffered)
        last = time.monotonic()
        last_ping = last
        while not self._closed:
            while True:
                body = wire.next_frame(buffer)
                if body is None:
                    break
                with self._lock:
                    replies = self._driver.handle(body)
                    self._send(replies)
                if self._driver.committed:
                    self._status = "Sync committed"
                    self._record_peer_after_commit()
                if self._driver.committed:
                    self._finish_remote_soon()
                    # TCP sessions are complete once the final encrypted commit
                    # frame has been sent. Releasing them here lets the newly
                    # paired device immediately use the persistent trusted
                    # listener without requiring a manual Cancel first. The
                    # HTTP tunnel stays open until the peer drains that frame.
                    if self._mode in ("trusted", "lan_pairing"):
                        return
                elif self._driver.awaiting_approval:
                    self._status = "Review and approve the sync preview"
                self._notify()
            try:
                chunk = conn.recv(65536)
                if not chunk:
                    if not self._driver.committed:
                        raise ConnectionError("The other device disconnected before commit.")
                    return
                buffer.extend(chunk)
                last = time.monotonic()
            except socket.timeout:
                now = time.monotonic()
                if now - last_ping >= wire.PING_INTERVAL:
                    with self._lock:
                        frames = self._driver.keepalive()
                        self._send(frames)
                    last_ping = now
                if now - last > wire.TIMEOUT:
                    raise TimeoutError("The sync connection timed out.")

    @staticmethod
    def _receive_one(conn):
        buffer = bytearray()
        deadline = time.monotonic() + 15
        while True:
            body = wire.next_frame(buffer)
            if body is not None:
                return body, bytes(buffer)
            try:
                chunk = conn.recv(65536)
            except socket.timeout:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "The secure sync handshake timed out. Check the connection and try again.")
                continue
            if not chunk:
                raise ConnectionError("Connection closed during sync handshake.")
            buffer.extend(chunk)

    def _send(self, frames) -> None:
        if not frames:
            return
        with self._send_lock:
            sock = self._socket
            if sock is None:
                raise ConnectionError("No device is connected.")
            for frame in frames:
                sock.sendall(frame)

    def _require_driver(self):
        if self._driver is None or self._socket is None:
            raise RuntimeError("Connect to another device first.")
        return self._driver

    def _fail(self, exc) -> None:
        with self._lock:
            if self._closed or (self._driver is not None and self._driver.committed):
                return
            self._status, self._error = "Failed", str(exc) or type(exc).__name__
        self._notify()

    def _finish_remote_soon(self) -> None:
        with self._lock:
            if self._http_host is None or self._remote_cleanup_started:
                return
            self._remote_cleanup_started = True
            http_host = self._http_host

        def clean() -> None:
            http_host.wait_until_drained()
            self._tunnel_manager.stop()
            http_host.close()
            with self._lock:
                if self._http_host is http_host:
                    self._http_host = None
                    self._remote_connection = None

        threading.Thread(target=clean, name="poke-sync-tunnel-clean",
                         daemon=True).start()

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

    def _trusted_accept_loop(self) -> None:
        while not self._shutdown.is_set():
            listener = self._trusted_listener
            if listener is None:
                return
            try:
                conn, address = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._lock:
                busy = (not self._session_allowed() or self._socket is not None or
                        self._listener is not None or self._http_host is not None)
                context = self._trusted_context
                if not busy and context is not None:
                    session_id, private, nonce = context
                    self._closed = False
                    self._mode = "trusted"
                    self._peer_saved = False
                    self._socket = conn
                    self._driver = self._new_driver(
                        session_id, True, trusted_only=True)
                    self._status, self._error = "Authenticating trusted local device", ""
            if busy or context is None:
                conn.close()
                continue
            conn.settimeout(1)
            try:
                body, buffered = self._receive_one(conn)
                self._driver.accept_client_hello(body, private, nonce)
                self._read_loop(conn, buffered)
                if self._driver and self._driver.session.peer_device_id:
                    self.store.record_trusted_sync(
                        self._driver.session.peer_device_id, host=address[0])
            except Exception as exc:
                self._fail(exc)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
                with self._lock:
                    if self._socket is conn:
                        self._socket = None
                    self._rotate_trusted_context_locked()
                self._notify()

    def _auto_loop(self) -> None:
        while not self._shutdown.wait(10):
            try:
                if not self._auto_enabled():
                    continue
                if not self._session_allowed():
                    continue
                with self._lock:
                    if self._socket is not None or self._listener is not None or self._http_host is not None:
                        continue
                # Stable ordering prevents two installations auto-connecting to
                # one another at the same moment.
                peers = [p for p in self.trusted_visible()
                         if self.store.identity.device_id < p.device_id]
                now = time.monotonic()
                peer = next((p for p in peers
                             if now - self._auto_last_attempt.get(p.device_id, 0) >= 300), None)
                if peer is not None:
                    self._auto_last_attempt[peer.device_id] = now
                    self.sync_trusted(peer.device_id)
            except Exception:
                pass

    def _watch_remote(self, session_id: str, expires_at: int) -> None:
        while not self._closed:
            with self._lock:
                driver = self._driver
                active = driver is not None and driver.session_id == session_id
                code_unused = bool(self._code)
            if not active:
                return
            tunnel = self._tunnel_manager.tunnel
            if tunnel is not None and not tunnel.is_running:
                self._fail(ConnectionError("cloudflared stopped unexpectedly."))
                self.close()
                return
            if code_unused and time.time() > expires_at:
                self._fail(TimeoutError("The one-time sync code expired."))
                self.close()
                return
            time.sleep(1)

    def _notify(self):
        try:
            self._changed()
        except Exception:
            pass
