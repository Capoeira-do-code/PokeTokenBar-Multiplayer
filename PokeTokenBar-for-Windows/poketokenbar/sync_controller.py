"""Confirmed, encrypted LAN synchronization for the running Windows app."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from dataclasses import dataclass

from .interop import crypto, invite, wire
from .interop.identity import WINDOWS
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
    committed: bool
    preview: object | None


class SyncController:
    def __init__(self, store, lifetime_tokens, changed=None) -> None:
        self.store = store
        self._lifetime = lifetime_tokens
        self._changed = changed or (lambda: None)
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._listener = None
        self._socket = None
        self._driver = None
        self._code = ""
        self._status = "Idle"
        self._error = ""
        self._closed = False

    def host_lan(self) -> str:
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
            self._driver = self._new_driver(session_id, True)
            self._code, self._status, self._error = code, "Waiting for paired profile", ""
        threading.Thread(target=self._accept, args=(private, secret),
                         name="poke-sync-host", daemon=True).start()
        self._notify()
        return code

    def join(self, code: str) -> None:
        parsed = invite.decode(code)
        if parsed.kind != invite.KIND_SYNC:
            raise ValueError("That is a trade code, not a sync code.")
        if parsed.is_expired() or parsed.protocol_version != 1:
            raise ValueError("The sync code expired or uses another protocol version.")
        if parsed.profile_id != self.store.identity.profile_id:
            raise ValueError("That device belongs to another profile. Import its save instead.")
        host, port = _tcp_endpoint(parsed.endpoint)
        self.close()
        with self._lock:
            self._closed = False
            self._driver = self._new_driver(parsed.session_id, False)
            self._status, self._error = "Connecting", ""
        threading.Thread(target=self._connect,
                         args=(host, port, parsed.host_public_key, parsed.invite_secret),
                         name="poke-sync-join", daemon=True).start()
        self._notify()

    def approve(self) -> None:
        driver = self._require_driver()
        self._send(driver.approve())
        self._notify()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            sockets = (self._socket, self._listener)
            self._socket = self._listener = None
            self._code = ""
        for sock in sockets:
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass

    def snapshot(self) -> SyncSnapshot:
        with self._lock:
            d = self._driver
            return SyncSnapshot(
                self._status, self._code, self._error, self._socket is not None,
                d.session.peer_display_name if d else "",
                bool(d and d.awaiting_approval), bool(d and d.committed),
                d.preview if d else None)

    def _new_driver(self, session_id: str, host: bool) -> SyncDriver:
        identity = self.store.identity
        return SyncDriver(
            session_id=session_id, is_host=host,
            profile_id=identity.profile_id, device_id=identity.device_id,
            display_name=self.store.display_name, platform=WINDOWS,
            ledger=self.store.ledger, identity_key=self.store.trust.identity_key,
            trusted_peers=self.store.trust.trusted_keys,
            require_confirmation=True,
            persist_journal_callback=self.store.set_pending_sync_journal,
            apply_callback=lambda state, ledger: self.store.apply_reconciled(
                state, ledger, self._lifetime()))

    def _accept(self, private, secret) -> None:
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

    def _connect(self, host, port, public, secret) -> None:
        try:
            conn = socket.create_connection((host, port), timeout=10)
            conn.settimeout(1)
            with self._lock:
                self._socket = conn
                self._status = "Connected; reconciling"
            self._send(self._driver.start_as_joiner(public, secret))
            self._read_loop(conn)
        except Exception as exc:
            self._fail(exc)

    def _read_loop(self, conn, buffered=b"") -> None:
        buffer = bytearray(buffered)
        last = time.monotonic()
        while not self._closed:
            while True:
                body = wire.next_frame(buffer)
                if body is None:
                    break
                self._send(self._driver.handle(body))
                if self._driver.committed:
                    self._status = "Sync committed"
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
                if time.monotonic() - last > wire.TIMEOUT:
                    raise TimeoutError("The sync connection timed out.")

    @staticmethod
    def _receive_one(conn):
        buffer = bytearray()
        while True:
            body = wire.next_frame(buffer)
            if body is not None:
                return body, bytes(buffer)
            chunk = conn.recv(65536)
            if not chunk:
                raise ConnectionError("Connection closed during sync handshake.")
            buffer.extend(chunk)

    def _send(self, frames) -> None:
        if not frames:
            return
        with self._send_lock:
            if self._socket is None:
                raise ConnectionError("No device is connected.")
            for frame in frames:
                self._socket.sendall(frame)

    def _require_driver(self):
        if self._driver is None or self._socket is None:
            raise RuntimeError("Connect to another device first.")
        return self._driver

    def _fail(self, exc) -> None:
        with self._lock:
            self._status, self._error = "Failed", str(exc) or type(exc).__name__
        self._notify()

    def _notify(self):
        try:
            self._changed()
        except Exception:
            pass
