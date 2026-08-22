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

from .interop import crypto, invite, wire
from .interop.identity import WINDOWS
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
    peer_offer_pokemon: tuple[str, ...]
    peer_offer_tokens: int
    self_locked: bool
    peer_locked: bool
    self_confirmed: bool
    peer_confirmed: bool
    committed: bool


class TradeController:
    def __init__(self, store, lifetime_tokens, changed=None) -> None:
        self.store = store
        self._lifetime_tokens = lifetime_tokens
        self._changed = changed or (lambda: None)
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._listener: socket.socket | None = None
        self._socket: socket.socket | None = None
        self._driver: TradeDriver | None = None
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
            self._listener = listener
            self._code = code
            self._status = "Waiting for the other trainer"
            self._error = ""
            self._driver = self._new_driver(session_id, True)
        threading.Thread(target=self._accept, args=(private, secret),
                         name="poke-trade-host", daemon=True).start()
        self._notify()
        return code

    def join(self, code: str) -> None:
        parsed = invite.decode(code)
        if parsed.kind != invite.KIND_TRADE:
            raise ValueError("That is a sync code, not a trade code.")
        if parsed.protocol_version != 1 or parsed.is_expired():
            raise ValueError("The trade code has expired or uses another protocol version.")
        host, port = _tcp_endpoint(parsed.endpoint)
        self.close()
        with self._lock:
            self._closed = False
            self._status = "Connecting"
            self._error = ""
            self._driver = self._new_driver(parsed.session_id, False)
        threading.Thread(target=self._connect,
                         args=(host, port, parsed.host_public_key,
                               parsed.invite_secret),
                         name="poke-trade-join", daemon=True).start()
        self._notify()

    def set_offer(self, pokemon_ids: list[str], tokens: int) -> None:
        driver = self._require_driver()
        tokens = max(0, int(tokens))
        unknown = set(pokemon_ids) - set(driver.owned)
        if unknown:
            raise ValueError("The offer contains a Pokemon you do not own.")
        if tokens > self.store.game.currency(self._lifetime_tokens()):
            raise ValueError("The offer exceeds the available game-token balance.")
        self._send(driver.set_offer(list(dict.fromkeys(pokemon_ids)), tokens))
        self._notify()

    def lock_offer(self) -> None:
        driver = self._require_driver()
        self._send(driver.lock())
        self._notify()

    def unlock_offer(self) -> None:
        driver = self._require_driver()
        self._send(driver.unlock())
        self._notify()

    def confirm(self) -> None:
        driver = self._require_driver()
        self._send(driver.confirm())
        self.store.persist_trade_ledger()
        self._finish_if_applied()
        self._notify()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            sockets = (self._socket, self._listener)
            self._socket = None
            self._listener = None
            self._code = ""
        for sock in sockets:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def snapshot(self) -> TradeSnapshot:
        with self._lock:
            d = self._driver
            s = d.session if d else None
            return TradeSnapshot(
                self._status, self._code, self._error,
                self._socket is not None, d.peer_display_name if d else "",
                d.peer_platform if d else "", tuple(d.peer_collection) if d else (),
                d.peer_spendable if d else 0,
                tuple(d.peer_offer.pokemon) if d else (),
                d.peer_offer.tokens if d else 0,
                bool(s and s.self_locked), bool(s and s.peer_locked),
                bool(s and s.self_confirmed), bool(s and s.peer_confirmed),
                bool(d and d.applied))

    def _new_driver(self, session_id: str, is_host: bool) -> TradeDriver:
        identity = self.store.identity
        return TradeDriver(
            session_id=session_id, is_host=is_host,
            trainer_id=identity.trainer_id, display_name=self.store.display_name,
            platform=WINDOWS, ledger=self.store.trade_ledger,
            owned_pokemon=self.store.owned_pokemon(),
            wallet_spendable=self.store.game.currency(self._lifetime_tokens()),
            persist_callback=self.store.persist_trade_ledger,
            apply_callback=lambda applied: self.store.finish_trade(
                applied, self._lifetime_tokens()))

    def _accept(self, private, secret: bytes) -> None:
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

    def _connect(self, host: str, port: int, public: bytes, secret: bytes) -> None:
        try:
            conn = socket.create_connection((host, port), timeout=10)
            conn.settimeout(1.0)
            with self._lock:
                self._socket = conn
                self._status = "Connected"
            self._send(self._driver.start_as_joiner(public, secret))
            self._notify()
            self._read_loop(conn)
        except Exception as exc:
            self._fail(exc)

    def _read_loop(self, conn: socket.socket, buffered: bytes = b"") -> None:
        buffer = bytearray(buffered)
        last = time.monotonic()
        while not self._closed:
            while True:
                body = wire.next_frame(buffer)
                if body is None:
                    break
                replies = self._driver.handle(body)
                self.store.persist_trade_ledger()
                self._send(replies)
                self._finish_if_applied()
                self._status = "Trade committed" if self._driver.applied else "Connected"
                self._notify()
            try:
                chunk = conn.recv(65536)
                if not chunk:
                    if not self.snapshot().committed:
                        raise ConnectionError("The other trainer disconnected.")
                    return
                buffer.extend(chunk)
                last = time.monotonic()
            except socket.timeout:
                if time.monotonic() - last > wire.TIMEOUT:
                    raise TimeoutError("The trade connection timed out.")
                continue

    @staticmethod
    def _receive_one(conn: socket.socket) -> tuple[bytes, bytes]:
        buffer = bytearray()
        while True:
            body = wire.next_frame(buffer)
            if body is not None:
                return body, bytes(buffer)
            chunk = conn.recv(65536)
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

    def _require_driver(self) -> TradeDriver:
        with self._lock:
            if self._driver is None or self._socket is None:
                raise RuntimeError("Connect to another trainer first.")
            return self._driver

    def _fail(self, exc: Exception) -> None:
        with self._lock:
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
