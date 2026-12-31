"""A tiny full-duplex byte stream carried by an HTTP Quick Tunnel.

Cloudflared Quick Tunnels forward HTTP (including WebSockets), not arbitrary
TCP.  The trade and sync protocol drivers already speak a framed byte stream,
so this module adapts that stream to two deliberately small HTTP operations:

* ``POST`` appends client-to-host bytes.
* ``GET`` long-polls one host-to-client byte chunk.

The bytes remain end-to-end encrypted by :mod:`wire`; Cloudflare only sees
length, timing and ciphertext.  A random route capability is embedded inside
the opaque Base58Check invite and is never displayed as a URL.
"""

from __future__ import annotations

import ipaddress
import queue
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, urlunsplit

import requests

from .wire import MAX_FRAME_BYTES

MAX_CHUNK_BYTES = MAX_FRAME_BYTES + 4
POLL_SECONDS = 1.0
USER_AGENT = "PokeTokenBar/1 quick-tunnel"


class HTTPDuplexError(ConnectionError):
    pass


def validate_remote_endpoint(endpoint: str) -> str:
    """Accept only Quick Tunnel HTTPS URLs (plus loopback HTTP for tests).

    Invite codes are bearer data and may be pasted from an untrusted source.
    Restricting the destination prevents a crafted code from turning the app
    into a generic request client for arbitrary intranet services.
    """
    parts = urlsplit(endpoint)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The invite contains an invalid remote endpoint.")
    host = (parts.hostname or "").lower().rstrip(".")
    is_quick_tunnel = (
        parts.scheme == "https" and host.endswith(".trycloudflare.com")
    )
    is_test_loopback = False
    if parts.scheme == "http" and host:
        try:
            is_test_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_test_loopback = host == "localhost"
    if not (is_quick_tunnel or is_test_loopback):
        raise ValueError("The invite does not point to a Cloudflare Quick Tunnel.")
    if not parts.path.startswith("/ptb-v1/") or len(parts.path) < 24:
        raise ValueError("The invite contains an invalid session route.")
    if parts.port not in (None, 80, 443) and not is_test_loopback:
        raise ValueError("The invite contains an invalid tunnel port.")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


class QueueConnection:
    """The host side of the HTTP bridge, shaped like the socket API we use."""

    def __init__(self, incoming: queue.Queue, outgoing: queue.Queue) -> None:
        self._incoming = incoming
        self._outgoing = outgoing
        self._timeout = POLL_SECONDS
        self._closed = False

    def settimeout(self, timeout: float) -> None:
        self._timeout = max(0.05, float(timeout))

    def sendall(self, data: bytes) -> None:
        if self._closed:
            raise HTTPDuplexError("The remote session is closed.")
        if not data or len(data) > MAX_CHUNK_BYTES:
            raise HTTPDuplexError("The remote frame has an invalid size.")
        self._outgoing.put(bytes(data))

    def recv(self, _maximum: int) -> bytes:
        if self._closed:
            return b""
        try:
            chunk = self._incoming.get(timeout=self._timeout)
        except queue.Empty as exc:
            raise socket.timeout() from exc
        if chunk is None:
            return b""
        return chunk

    def close(self) -> None:
        self._closed = True
        self._incoming.put(None)


class HTTPDuplexHost:
    """Loopback-only HTTP server that cloudflared may expose temporarily."""

    def __init__(self) -> None:
        self._incoming: queue.Queue[bytes | None] = queue.Queue()
        self._outgoing: queue.Queue[bytes | None] = queue.Queue()
        self._route = "/ptb-v1/" + secrets.token_urlsafe(24)
        self._closed = False
        self._stopped = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                if self.path != owner._route or owner._closed:
                    self._empty(404)
                    return
                try:
                    size = int(self.headers.get("Content-Length", "-1"))
                except ValueError:
                    size = -1
                if not 0 < size <= MAX_CHUNK_BYTES:
                    self._empty(413)
                    return
                body = self.rfile.read(size)
                if len(body) != size:
                    self._empty(400)
                    return
                owner._incoming.put(body)
                self._empty(204)

            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                if self.path == owner._route + "/ready" and not owner._closed:
                    self.send_response(200)
                    self.send_header("Content-Length", "4")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(b"PTB1")
                    return
                if self.path != owner._route or owner._closed:
                    self._empty(404)
                    return
                try:
                    body = owner._outgoing.get(timeout=POLL_SECONDS)
                except queue.Empty:
                    self._empty(204)
                    return
                if body is None:
                    self._empty(410)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _empty(self, status: int) -> None:
                self.send_response(status)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, _format: str, *_args) -> None:
                # Invite material and client addresses must not reach app logs.
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.connection = QueueConnection(self._incoming, self._outgoing)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="poketokenbar-quick-tunnel-http",
            daemon=True,
        )
        self._thread.start()

    @property
    def local_port(self) -> int:
        return int(self._server.server_address[1])

    def endpoint(self, public_url: str) -> str:
        return public_url.rstrip("/") + self._route

    def ready_endpoint(self, public_url: str) -> str:
        """Wait for actual public reachability without consuming session data."""
        endpoint = validate_remote_endpoint(self.endpoint(public_url))
        remote = endpoint.startswith("https://")
        # Querying a new hostname too early can cache a negative DNS answer.
        if remote and self._stopped.wait(12):
            raise HTTPDuplexError("Cancelled")
        deadline = time.monotonic() + 36
        while not self._stopped.is_set():
            try:
                with requests.get(endpoint + "/ready", allow_redirects=False, timeout=4,
                                  headers={"Cache-Control": "no-store", "User-Agent": USER_AGENT}) as reply:
                    if reply.status_code == 200 and reply.content == b"PTB1":
                        return endpoint
            except requests.RequestException:
                pass
            if not remote or time.monotonic() >= deadline:
                raise HTTPDuplexError("The public connection is not ready. Generate a new code.")
            self._stopped.wait(2)
        raise HTTPDuplexError("Cancelled")

    def wait_until_drained(self, timeout: float = 5.0) -> bool:
        """Wait until the peer has fetched all final protocol messages."""
        # Queue.unfinished_tasks cannot help because HTTP GET owns task_done;
        # polling emptiness is enough here and bounded by the caller's timeout.
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._outgoing.empty():
                return True
            time.sleep(0.05)
        return self._outgoing.empty()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stopped.set()
        self.connection.close()
        self._outgoing.put(None)
        self._server.shutdown()
        self._server.server_close()


class HTTPDuplexClient:
    """Client half of the Quick Tunnel stream."""

    def __init__(self, endpoint: str) -> None:
        self.endpoint = validate_remote_endpoint(endpoint)
        self._timeout = POLL_SECONDS + 2
        self._closed = False
        self._send_session = requests.Session()
        self._receive_session = requests.Session()
        for session in (self._send_session, self._receive_session):
            session.headers.update({"User-Agent": USER_AGENT, "Cache-Control": "no-store"})

    def settimeout(self, timeout: float) -> None:
        self._timeout = max(POLL_SECONDS + 1, float(timeout) + 1)

    def sendall(self, data: bytes) -> None:
        if self._closed:
            raise HTTPDuplexError("The remote session is closed.")
        if not data or len(data) > MAX_CHUNK_BYTES:
            raise HTTPDuplexError("The remote frame has an invalid size.")
        try:
            response = self._send_session.post(
                self.endpoint, data=data,
                headers={"Content-Type": "application/octet-stream"},
                timeout=(10, self._timeout), allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise HTTPDuplexError("Could not send through the Quick Tunnel.") from exc
        if response.status_code != 204:
            raise HTTPDuplexError(
                f"The Quick Tunnel refused the session ({response.status_code}).")

    def recv(self, _maximum: int) -> bytes:
        if self._closed:
            return b""
        try:
            response = self._receive_session.get(
                self.endpoint, timeout=(10, self._timeout), allow_redirects=False)
        except requests.Timeout as exc:
            raise socket.timeout() from exc
        except requests.RequestException as exc:
            raise HTTPDuplexError("Could not receive through the Quick Tunnel.") from exc
        if response.status_code == 204:
            raise socket.timeout()
        if response.status_code == 410:
            return b""
        if response.status_code != 200:
            raise HTTPDuplexError(
                f"The Quick Tunnel refused the session ({response.status_code}).")
        if not response.content or len(response.content) > MAX_CHUNK_BYTES:
            raise HTTPDuplexError("The Quick Tunnel returned an invalid frame.")
        return response.content

    def close(self) -> None:
        self._closed = True
        self._send_session.close()
        self._receive_session.close()
