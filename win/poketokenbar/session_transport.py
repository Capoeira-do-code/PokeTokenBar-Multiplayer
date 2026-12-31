"""One-use LAN and Quick Tunnel transport shared by trade and device sync.

Each worker holds its generation for its entire lifetime. Closing a listener
or socket wakes its worker asynchronously, often *after* a replacement
session has started. A stale worker must never touch that replacement's
driver, publish a failure, or stop its tunnel.
"""

from __future__ import annotations

from contextlib import nullcontext
import socket
import threading
import time
import uuid

from .interop import crypto, invite, wire
from .interop.cloudflared import CloudflaredManager
from .interop.http_duplex import (HTTPDuplexClient, HTTPDuplexError, HTTPDuplexHost,
                                  validate_remote_endpoint)


def _lan_address() -> str:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        probe.close()


def _tcp_endpoint(endpoint: str) -> tuple[str, int]:
    host, sep, raw_port = endpoint.removeprefix("tcp://").rpartition(":")
    if not sep or not host or not raw_port.isdecimal() or not 1 <= int(raw_port) <= 65535:
        raise ValueError("The code contains an invalid LAN endpoint.")
    return host, int(raw_port)


class SessionTransport:
    """Own sockets, guard a single driver, and deliver frames in sequence."""

    def __init__(self, kind: int, store, lifetime_tokens, changed, tunnel_manager):
        self._kind = kind
        self._name = "trade" if kind == invite.KIND_TRADE else "sync"
        self.store = store
        self._game_transaction = getattr(store, "game_transaction", nullcontext)
        self._lifetime = lifetime_tokens
        self._changed = changed or (lambda: None)
        self._lock = threading.RLock()
        self._listener = self._socket = self._http_host = None
        self._tunnel_manager = tunnel_manager or CloudflaredManager()
        self._tunnel_start_lock = threading.Lock()
        self._session_allowed = lambda: True
        self._generation = 0
        self._mode = "idle"
        self._driver = None
        self._code = self._error = ""
        self._status = "Idle"

    def configure_session_guard(self, allowed) -> None:
        self._session_allowed = allowed or (lambda: True)

    def is_active(self) -> bool:
        with self._lock:
            return self._mode != "idle"

    def _ensure_session_allowed(self):
        if not self._session_allowed():
            other = "device sync" if self._kind == invite.KIND_TRADE else "trade"
            raise RuntimeError(f"Finish or cancel the current {other} first.")

    def _begin(self, mode, status):
        self._ensure_session_allowed()
        with self._lock:
            self.close()
            self._mode, self._status = mode, status
            return self._generation

    def _start_worker(self, target, *args):
        threading.Thread(target=target, args=args, name=f"poke-{self._name}-{target.__name__}",
                         daemon=True).start()

    def host_lan(self) -> str:
        generation = self._begin("lan_pairing", "Starting LAN service")
        try:
            with self._lock:
                if generation != self._generation:
                    return ""
                listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._listener = listener
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("0.0.0.0", 0))
                listener.listen(1)
                listener.settimeout(1)
                endpoint = f"tcp://{_lan_address()}:{listener.getsockname()[1]}"
                return self._publish_invite(generation, endpoint)
        except Exception as exc:
            self._end(generation, exc)
            raise

    def host_remote(self) -> str:
        generation = self._begin("remote", "Starting cloudflared Quick Tunnel")
        return self._start_tunnel(generation)

    def host_remote_async(self) -> None:
        generation = self._begin("remote", "Starting cloudflared Quick Tunnel")
        self._notify()

        def start():
            try:
                self._start_tunnel(generation)
            except Exception:
                # The worker has already published the failure to its session.
                pass

        self._start_worker(start)

    def _start_tunnel(self, generation):
        # A cancelled download can still be finishing in another worker.
        # Serialize starts so its cleanup cannot close the next tunnel.
        with self._tunnel_start_lock:
            try:
                with self._lock:
                    if generation != self._generation:
                        return ""
                    host = HTTPDuplexHost()
                    self._http_host = host
                # Retry a slow public hostname once. Only a verified endpoint
                # may be advertised, and we never replace it after publication.
                for attempt in range(2):
                    tunnel = self._tunnel_manager.start(host.local_port)
                    with self._lock:
                        if generation != self._generation:
                            self._tunnel_manager.stop()
                            return ""
                        self._status = "Checking public connection…"
                    self._notify()
                    try:
                        endpoint = host.ready_endpoint(tunnel.url)
                        break
                    except HTTPDuplexError:
                        with self._lock:
                            if generation != self._generation:
                                return ""
                        if attempt:
                            raise
                with self._lock:
                    if generation != self._generation:
                        return ""
                    self._check_tunnel()
                    return self._publish_invite(generation, endpoint)
            except Exception as exc:
                self._end(generation, exc)
                raise

    def _publish_invite(self, generation, endpoint):
        private = crypto.generate_ephemeral()
        secret = invite.new_secret()
        session_id = str(uuid.uuid4())
        expiry = invite.default_expiry()
        code = invite.encode(invite.InvitePayload(
            kind=self._kind, protocol_version=1, session_id=session_id,
            host_public_key=crypto.public_bytes(private), invite_secret=secret,
            expires_at=expiry, endpoint=endpoint,
            profile_id=self.store.identity.profile_id if self._kind == invite.KIND_SYNC else None))
        self._driver = self._new_driver(session_id, True)
        self._code = code
        if self._http_host is not None:
            self._status = "Waiting through encrypted Quick Tunnel"
        else:
            self._status = ("Waiting for the other trainer" if self._kind == invite.KIND_TRADE
                            else "Waiting for paired profile")
        self._start_worker(self._accept, generation, private, secret, expiry,
                           self._listener, self._http_host)
        self._notify()
        return code

    def join(self, code: str) -> None:
        parsed = invite.decode(code)
        if parsed.kind != self._kind:
            other = "sync" if self._kind == invite.KIND_TRADE else "trade"
            raise ValueError(f"That is a {other} code, not a {self._name} code.")
        if parsed.protocol_version != 1 or parsed.is_expired():
            raise ValueError(f"The {self._name} code expired or uses another protocol version.")
        if self._kind == invite.KIND_SYNC and parsed.profile_id != self.store.identity.profile_id:
            raise ValueError(
                "These are different game saves. Open Transfer and import the save "
                "you want to keep on the other device before pairing sync.")
        if parsed.endpoint.startswith("tcp://"):
            endpoint = _tcp_endpoint(parsed.endpoint)
            mode = "lan_pairing"
        else:
            endpoint = validate_remote_endpoint(parsed.endpoint)
            mode = "remote"
        self._join(mode, endpoint, parsed.session_id, parsed.host_public_key, parsed.invite_secret)

    def _join(self, mode, endpoint, session_id, public, secret):
        generation = self._begin(mode, "Connecting")
        try:
            with self._lock:
                if generation != self._generation:
                    return
                self._driver = self._new_driver(session_id, False)
            self._start_worker(self._connect, generation, endpoint, public, secret)
            self._notify()
        except Exception as exc:
            self._end(generation, exc)
            raise

    def _connect(self, generation, endpoint, public, secret):
        conn = None
        error = None
        try:
            conn = (socket.create_connection(endpoint, timeout=10)
                    if isinstance(endpoint, tuple) else HTTPDuplexClient(endpoint))
            conn.settimeout(1)
            with self._lock:
                if generation != self._generation:
                    return
                self._socket = conn
                self._status = "Authenticating"
                self._send(self._driver.start_as_joiner(public, secret))
            self._read_loop(generation, conn)
        except Exception as exc:
            error = exc
        finally:
            self._end(generation, error, conn)

    def _accept(self, generation, private, secret, expiry, listener, host):
        conn = None
        error = None
        try:
            if listener is not None:
                while generation == self._generation:
                    self._check_expiry(expiry)
                    try:
                        conn, _ = listener.accept()
                        break
                    except socket.timeout:
                        continue
                else:
                    return
                listener.close()
                self._check_expiry(expiry)
                with self._lock:
                    if generation != self._generation:
                        return
                    self._listener = None
                    self._socket = conn
                    self._code = ""
                    self._status = "Authenticating one-use code"
            else:
                conn = host.connection
            self._handshake(generation, conn, private, secret, expiry if host else None)
        except Exception as exc:
            error = exc
        finally:
            self._end(generation, error, conn)

    def _check_expiry(self, expiry):
        if time.time() > expiry:
            raise TimeoutError(f"The one-time {self._name} code expired.")

    def _check_tunnel(self):
        if self._http_host is not None:
            tunnel = self._tunnel_manager.tunnel
            if tunnel is None or not tunnel.is_running:
                raise ConnectionError("cloudflared stopped unexpectedly.")

    def _handshake(self, generation, conn, private, secret, remote_expiry=None):
        conn.settimeout(1)
        buffer = bytearray()
        deadline = time.monotonic() + 15
        while generation == self._generation:
            # The HTTP mailbox exists before a peer even sees the code. Give
            # them the full invite lifetime, then limit a partial handshake.
            if remote_expiry is not None:
                self._check_tunnel()
                self._check_expiry(remote_expiry)
            if (remote_expiry is None or buffer) and time.monotonic() >= deadline:
                raise TimeoutError(f"The secure {self._name} handshake timed out.")
            try:
                chunk = conn.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError("Connection closed during handshake.")
            if not buffer:
                deadline = time.monotonic() + 15
            buffer.extend(chunk)
            body = wire.next_frame(buffer)
            if body is None:
                continue
            with self._lock:
                if generation != self._generation:
                    return
                if remote_expiry is not None:
                    self._check_expiry(remote_expiry)
                self._socket = conn
                self._code = ""
                self._status = "Authenticating"
                self._driver.accept_client_hello(body, private, secret)
            self._read_loop(generation, conn, buffer)
            return

    def _read_loop(self, generation, conn, buffered=b""):
        buffer = bytearray(buffered)
        last = last_ping = time.monotonic()
        while generation == self._generation:
            while (body := wire.next_frame(buffer)) is not None:
                with self._lock:
                    if generation != self._generation:
                        return
                    with self._game_transaction():
                        replies = self._driver.handle(body)
                        done = self._publish_state()
                    self._send(replies)
                    # An HTTP joiner still has to GET the final ACK after the
                    # certificate/READY frame that committed its local state.
                    if self._mode == "remote" and self._http_host is None and self._committed():
                        done = False
                self._notify()
                if done:
                    return
            try:
                chunk = conn.recv(65536)
            except socket.timeout:
                with self._lock:
                    if generation != self._generation or self._committed():
                        return
                    self._check_tunnel()
                    now = time.monotonic()
                    if now - last > wire.TIMEOUT:
                        raise TimeoutError(f"The {self._name} connection timed out.")
                    if now - last_ping >= wire.PING_INTERVAL:
                        self._send(self._driver.keepalive())
                        last_ping = now
                continue
            if not chunk:
                raise ConnectionError("The other device disconnected.")
            buffer.extend(chunk)
            last = time.monotonic()

    def _send(self, frames):
        # Callers hold _lock from frame creation through the last write. This
        # keeps sequence order even when UI actions and replies race.
        if frames and self._socket is None:
            raise ConnectionError("No device is connected.")
        for frame in frames:
            self._socket.sendall(frame)

    def _require_driver(self):
        if self._driver is None or self._socket is None:
            raise RuntimeError("Connect to another device first.")
        return self._driver

    def _end(self, generation, error=None, conn=None):
        with self._lock:
            if generation != self._generation:
                if conn is not None:
                    conn.close()
                return
            committed = self._committed()
            host = self._http_host
        if committed and host is not None:
            host.wait_until_drained()
        with self._lock:
            if generation != self._generation:
                return
            if error is not None and not committed:
                self._error = str(error) or type(error).__name__
                self._status = "Failed"
            if conn is not None and conn is not self._socket:
                conn.close()
            self._disconnect()
        self._notify()

    def _disconnect(self):
        self._generation += 1
        self._mode = "idle"
        self._code = ""
        for resource in (self._socket, self._listener, self._http_host):
            if resource is not None:
                try:
                    resource.close()
                except OSError:
                    pass
        self._socket = self._listener = self._http_host = None
        self._tunnel_manager.stop()
        self._on_disconnect()

    def close(self):
        with self._lock:
            self._disconnect()
            self._driver = None
            self._status = "Idle"
            self._error = ""

    def _notify(self):
        try:
            self._changed()
        except Exception:
            pass
