"""Production LAN transport for the encrypted trade state machine.

The protocol driver remains deterministic and I/O-free.  This controller owns
one TCP connection, keeps all socket work off Tk's thread, and publishes a
small thread-safe snapshot for the UI.  Invite secrets are one-use and never
written to disk; transaction reservations and certificates are persisted by
``MultiplayerStore`` before their protocol frames leave the process.
"""

from __future__ import annotations

import socket
import threading
import time
import uuid
from dataclasses import dataclass

from .interop import crypto, invite, trade_protocol, wire
from .interop.cloudflared import CloudflaredManager
from .interop.http_duplex import HTTPDuplexClient, HTTPDuplexHost
from .interop.identity import WINDOWS
from .interop.model import Inventory
from .interop.trade_session import TradeDriver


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


class TradeController:
    def __init__(self, store, lifetime_tokens, changed=None,
                 tunnel_manager=None) -> None:
        self.store = store
        self._lifetime_tokens = lifetime_tokens
        self._changed = changed or (lambda: None)
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._listener: socket.socket | None = None
        self._socket = None
        self._remote_connection = None
        self._http_host: HTTPDuplexHost | None = None
        self._remote_session = False
        self._tunnel_manager = tunnel_manager or CloudflaredManager()
        self._remote_cleanup_started = False
        self._session_allowed = lambda: True
        self._generation = 0
        self._driver: TradeDriver | None = None
        self._code = ""
        self._status = "Idle"
        self._error = ""
        self._closed = False
        self._queued_offer = None
        self._offer_worker_running = False

    def configure_session_guard(self, allowed) -> None:
        """Prevent trade and sync from mutating the live game concurrently."""
        self._session_allowed = allowed or (lambda: True)

    def is_active(self) -> bool:
        with self._lock:
            return not self._closed and self._status != "Idle"

    def _ensure_session_allowed(self) -> None:
        if not self._session_allowed():
            raise RuntimeError("Finish or cancel the current device sync first.")

    def host_lan(self) -> str:
        self._ensure_session_allowed()
        self.close()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", 0))
        listener.listen(1)
        listener.settimeout(1.0)
        private = crypto.generate_ephemeral()
        secret = invite.new_secret()
        session_id = str(uuid.uuid4())
        host = _lan_address()
        endpoint = f"tcp://{host}:{listener.getsockname()[1]}"
        code = invite.encode(invite.InvitePayload(
            kind=invite.KIND_TRADE, protocol_version=1,
            session_id=session_id, host_public_key=crypto.public_bytes(private),
            invite_secret=secret, expires_at=invite.default_expiry(),
            endpoint=endpoint))
        with self._lock:
            self._closed = False
            self._remote_session = False
            self._listener = listener
            self._code = code
            self._status = "Waiting for the other trainer"
            self._error = ""
            self._driver = self._new_driver(session_id, True)
        threading.Thread(target=self._accept, args=(private, secret),
                         name="poke-trade-host", daemon=True).start()
        self._notify()
        return code

    def host_remote(self) -> str:
        """Host one Internet trade through a loopback-only Quick Tunnel."""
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
                kind=invite.KIND_TRADE, protocol_version=1,
                session_id=session_id,
                host_public_key=crypto.public_bytes(private),
                invite_secret=secret, expires_at=expires_at,
                endpoint=endpoint))
        except Exception:
            http_host.close()
            self._tunnel_manager.stop()
            raise
        with self._lock:
            cancelled = self._closed or generation != self._generation
            if not cancelled:
                self._remote_session = True
                self._http_host = http_host
                self._remote_connection = http_host.connection
                self._remote_cleanup_started = False
                self._code = code
                self._status = "Waiting through encrypted Quick Tunnel"
                self._error = ""
                self._driver = self._new_driver(session_id, True)
        if cancelled:
            http_host.close()
            self._tunnel_manager.stop()
            raise RuntimeError("Quick Tunnel startup was cancelled.")
        threading.Thread(
            target=self._accept_remote, args=(http_host.connection, private, secret),
            name="poke-trade-tunnel-host", daemon=True).start()
        threading.Thread(
            target=self._watch_remote, args=(session_id, expires_at),
            name="poke-trade-tunnel-watch", daemon=True).start()
        self._notify()
        return code

    def host_remote_async(self) -> None:
        """Start cloudflared off the UI thread and publish progress/errors."""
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

        threading.Thread(target=start, name="poke-trade-tunnel-start",
                         daemon=True).start()

    def join(self, code: str) -> None:
        self._ensure_session_allowed()
        parsed = invite.decode(code)
        if parsed.kind != invite.KIND_TRADE:
            raise ValueError("That is a sync code, not a trade code.")
        if parsed.protocol_version != 1 or parsed.is_expired():
            raise ValueError("The trade code has expired or uses another protocol version.")
        endpoint = parsed.endpoint
        if endpoint.startswith("tcp://"):
            _tcp_endpoint(endpoint)  # validate synchronously for useful UI errors
        else:
            # Validate before the background thread and before changing state.
            HTTPDuplexClient(endpoint).close()
        self.close()
        with self._lock:
            self._closed = False
            self._remote_session = not endpoint.startswith("tcp://")
            self._status = "Connecting"
            self._error = ""
            self._driver = self._new_driver(parsed.session_id, False)
        threading.Thread(target=self._connect,
                         args=(endpoint, parsed.host_public_key,
                               parsed.invite_secret),
                         name="poke-trade-join", daemon=True).start()
        self._notify()

    def set_offer(self, pokemon_ids: list[str], tokens: int, items=None) -> None:
        with self._lock:
            driver = self._require_driver()
            tokens = max(0, int(tokens))
            if isinstance(items, Inventory):
                offered_items = items
            else:
                offered_items = Inventory.from_stored(items or {})
            unknown = set(pokemon_ids) - set(driver.owned)
            if unknown:
                raise ValueError("The offer contains a Pokemon you do not own.")
            if tokens > self.store.game.currency(self._lifetime_tokens()):
                raise ValueError("The offer exceeds the available game-token balance.")
            if not self.store.tradeable_inventory().covers(offered_items):
                raise ValueError("The offer contains more items than are available.")
            if not offered_items.is_empty and not driver.peer_supports_items:
                raise ValueError("The other trainer needs a newer build to trade items.")
            unique_pokemon = list(dict.fromkeys(pokemon_ids))
            if (driver.self_offer.pokemon == unique_pokemon and
                    driver.self_offer.tokens == tokens and
                    driver.self_offer.items == offered_items):
                self._error = ""
                return
            frames = driver.set_offer(unique_pokemon, tokens, offered_items)
            self._send(frames)
            self._error = ""
        self._notify()

    def queue_offer(self, pokemon_ids: list[str], tokens: int, items=None) -> None:
        """Coalesce live UI drafts and publish them away from Tk's thread."""
        with self._lock:
            self._queued_offer = (
                self._generation, list(pokemon_ids), int(tokens), items)
            if self._offer_worker_running:
                return
            self._offer_worker_running = True

        def publish_latest() -> None:
            while True:
                with self._lock:
                    draft, self._queued_offer = self._queued_offer, None
                if draft is not None:
                    generation, pokemon, offered_tokens, offered_items = draft
                    with self._lock:
                        current = generation == self._generation and not self._closed
                    if current:
                        try:
                            self.set_offer(pokemon, offered_tokens, offered_items)
                        except Exception as exc:
                            with self._lock:
                                if generation == self._generation and not self._closed:
                                    self._error = str(exc) or type(exc).__name__
                            self._notify()
                with self._lock:
                    if self._queued_offer is None:
                        self._offer_worker_running = False
                        return

        threading.Thread(target=publish_latest, name="poke-trade-live-offer",
                         daemon=True).start()

    def lock_offer(self) -> None:
        with self._lock:
            frames = self._require_driver().lock()
            self._send(frames)
        self._notify()

    def unlock_offer(self) -> None:
        with self._lock:
            frames = self._require_driver().unlock()
            self._send(frames)
        self._notify()

    def confirm(self) -> None:
        with self._lock:
            frames = self._require_driver().confirm()
            self._send(frames)
        self.store.persist_trade_ledger()
        self._finish_if_applied()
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
        self.store.persist_trade_ledger()
        self.close()
        with self._lock:
            self._status = "Cancelled"
            self._error = ""
        self._notify()

    def close(self) -> None:
        with self._lock:
            self._generation += 1
            self._closed = True
            sockets = (self._socket, self._listener, self._remote_connection)
            http_host = self._http_host
            self._socket = None
            self._listener = None
            self._remote_connection = None
            self._http_host = None
            self._remote_session = False
            self._code = ""
            self._queued_offer = None
        for sock in sockets:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
                except Exception:
                    pass
        if http_host is not None:
            http_host.close()
        self._tunnel_manager.stop()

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
            wallet_spendable=self.store.game.currency(self._lifetime_tokens()),
            owned_items=self.store.current_inventory(),
            persist_callback=self.store.persist_trade_ledger,
            apply_callback=lambda applied: self.store.finish_trade(
                applied, self._lifetime_tokens()))

    def _accept(self, private, secret: bytes) -> None:
        conn = None
        try:
            while not self._closed:
                try:
                    conn, _address = self._listener.accept()
                    break
                except socket.timeout:
                    continue
            else:
                return
            conn.settimeout(1.0)
            with self._lock:
                self._socket = conn
                self._status = "Authenticating one-use code"
                # Burn the bearer secret as soon as one connection is accepted.
                self._code = ""
                listener, self._listener = self._listener, None
            if listener:
                listener.close()
            body, buffered = self._receive_one(conn)
            self._driver.accept_client_hello(body, private, secret)
            self._status = "Connected"
            self._notify()
            self._read_loop(conn, buffered)
        except Exception as exc:
            self._fail(exc)
        finally:
            self._release_connection(conn)

    def _accept_remote(self, conn, private, secret: bytes) -> None:
        try:
            conn.settimeout(1.0)
            body, buffered = self._receive_one(conn)
            with self._lock:
                if self._closed:
                    return
                self._socket = conn
                self._code = ""  # the one-use bearer capability is now burned
                self._status = "Authenticating one-use code"
            self._driver.accept_client_hello(body, private, secret)
            self._status = "Connected"
            self._notify()
            self._read_loop(conn, buffered)
        except Exception as exc:
            self._fail(exc)
        finally:
            self._release_connection(conn)

    def _connect(self, endpoint: str, public: bytes, secret: bytes) -> None:
        conn = None
        try:
            if endpoint.startswith("tcp://"):
                host, port = _tcp_endpoint(endpoint)
                conn = socket.create_connection((host, port), timeout=10)
            else:
                conn = HTTPDuplexClient(endpoint)
            conn.settimeout(1.0)
            with self._lock:
                self._socket = conn
                self._status = "Connected"
            self._send(self._driver.start_as_joiner(public, secret))
            self._notify()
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
            if changed:
                self._socket = None
        if changed:
            self._notify()

    def _read_loop(self, conn: socket.socket, buffered: bytes = b"") -> None:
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
                self.store.persist_trade_ledger()
                self._finish_if_applied()
                self._status = "Trade committed" if self._driver.applied else "Connected"
                if self._driver.session.state == trade_protocol.ABORTED:
                    self._status = "Cancelled by the other trainer"
                self._notify()
                if self._driver.session.state == trade_protocol.ABORTED:
                    return
                # Every final frame has already been flushed above. Direct TCP
                # sessions and HTTP joiners can release immediately; a Quick
                # Tunnel host remains until the peer drains the response.
                if self._driver.applied and not self._remote_session:
                    return
            try:
                chunk = conn.recv(65536)
                if not chunk:
                    if not self.snapshot().committed:
                        raise ConnectionError("The other trainer disconnected.")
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
                    raise TimeoutError("The trade connection timed out.")
                continue

    @staticmethod
    def _receive_one(conn: socket.socket) -> tuple[bytes, bytes]:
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
                        "The secure trade handshake timed out. Check the connection and try again.")
                continue
            if not chunk:
                raise ConnectionError("Connection closed during handshake.")
            buffer.extend(chunk)

    def _send(self, frames: list[bytes]) -> None:
        if not frames:
            return
        with self._send_lock:
            sock = self._socket
            if sock is None:
                raise ConnectionError("No trainer is connected yet.")
            for frame in frames:
                sock.sendall(frame)

    def _finish_if_applied(self) -> None:
        driver = self._driver
        if driver and driver.applied:
            self.store.finish_trade(driver.applied, self._lifetime_tokens())
            self._finish_remote_soon()

    def _finish_remote_soon(self) -> None:
        """Let the peer fetch final frames, then remove the public endpoint."""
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

        threading.Thread(target=clean, name="poke-trade-tunnel-clean",
                         daemon=True).start()

    def _watch_remote(self, session_id: str, expires_at: int) -> None:
        """Close an expired invite and detect a dead cloudflared child."""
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
                self._fail(TimeoutError("The one-time trade code expired."))
                self.close()
                return
            time.sleep(1)

    def _require_driver(self) -> TradeDriver:
        with self._lock:
            if self._driver is None or self._socket is None:
                raise RuntimeError("Connect to another trainer first.")
            return self._driver

    def _fail(self, exc: Exception) -> None:
        with self._lock:
            if self._closed or (self._driver is not None and self._driver.applied is not None):
                return
            self._error = str(exc) or type(exc).__name__
            self._status = "Failed"
        self.store.persist_trade_ledger()
        self._notify()

    def _notify(self) -> None:
        try:
            self._changed()
        except Exception:
            pass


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
    if not endpoint.startswith("tcp://"):
        raise ValueError("This build cannot open that trade transport.")
    host_port = endpoint[6:]
    host, separator, raw_port = host_port.rpartition(":")
    if not separator or not host:
        raise ValueError("The trade code contains an invalid endpoint.")
    port = int(raw_port)
    if not 1 <= port <= 65535:
        raise ValueError("The trade code contains an invalid port.")
    return host, port
