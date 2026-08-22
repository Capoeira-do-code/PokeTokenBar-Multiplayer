"""Finding trusted devices on the local network.

Advertised and browsed as `_poketokenbar._tcp`, which is the Bonjour/mDNS
service type macOS speaks natively.

**Discovery is not authorisation.** Anything on the network can see the
advertisement and read the TXT record; that is what mDNS is. What a peer cannot
do is sync, because `sync_session` demands an Ed25519 signature over a fresh
per-session challenge from a key recorded at pairing time. An unknown device gets
as far as being listed and no further, and a revoked one gets exactly as far.

The TXT record carries only a profile *fingerprint*, never the profile id
itself: a device should be able to recognise its own profile on the network
without broadcasting a stable identifier that anyone nearby could log.

The Swift counterpart is `Sources/PokeTokenBarKit/Transport/LocalDiscovery.swift`.
Both use the same compact multicast record so Windows needs no extra Bonjour
dependency and Mac/Windows can discover one another byte-for-byte.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass, field

from .canonical import tagged_hash_hex

SERVICE_TYPE = "_poketokenbar._tcp"
SERVICE_DOMAIN = "local."
MDNS_ADDRESS = "224.0.0.251"
MDNS_PORT = 5353

# How long a peer stays in the list after its last advertisement.
PEER_TTL_SECONDS = 90


def profile_fingerprint(profile_id: str) -> str:
    """A short, stable tag for a profile that is not the profile id.

    Lets two devices recognise each other on a network without either
    broadcasting an identifier that follows the user around.
    """
    return tagged_hash_hex("ptb.profile-fingerprint.v1", {"profileId": profile_id})[:16]


@dataclass
class DiscoveredPeer:
    device_id: str
    display_name: str
    platform: str
    host: str
    port: int
    profile_fingerprint: str
    session_id: str = ""
    host_public_key_hex: str = ""
    session_nonce_hex: str = ""
    last_seen: float = field(default_factory=time.time)

    @property
    def is_stale(self) -> bool:
        return time.time() - self.last_seen > PEER_TTL_SECONDS


class LocalDiscovery:
    """Advertises this device and collects the ones it can see.

    Deliberately best-effort. A network that blocks multicast, a VPN that
    swallows it, or a firewall prompt the user dismissed must all degrade to
    "no devices found" rather than to an error - LAN sync is a convenience, and
    failing to find a peer can never be allowed to interfere with normal use.
    """

    def __init__(self, device_id: str, display_name: str, platform: str,
                 profile_id: str, port: int, *, session_id: str = "",
                 host_public_key_hex: str = "", session_nonce_hex: str = "") -> None:
        self.device_id = device_id
        self.display_name = display_name
        self.platform = platform
        self.fingerprint = profile_fingerprint(profile_id)
        self.port = port
        self.session_id = session_id
        self.host_public_key_hex = host_public_key_hex
        self.session_nonce_hex = session_nonce_hex
        self.peers: dict[str, DiscoveredPeer] = {}
        self._socket: socket.socket | None = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self.error: str | None = None

    # ---- lifecycle -----------------------------------------------------

    def start(self) -> bool:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.bind(("", MDNS_PORT))
            membership = struct.pack("4sl", socket.inet_aton(MDNS_ADDRESS), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
            sock.settimeout(1.0)
        except OSError as exc:
            # Multicast is frequently unavailable; say so and carry on.
            self.error = f"local device discovery is unavailable ({exc})"
            return False

        self._socket = sock
        self._stop.clear()
        threading.Thread(target=self._listen, name="ptb-discovery-rx", daemon=True).start()
        threading.Thread(target=self._announce, name="ptb-discovery-tx", daemon=True).start()
        return True

    def stop(self) -> None:
        self._stop.set()
        sock, self._socket = self._socket, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def update_session(self, *, session_id: str, host_public_key_hex: str,
                       session_nonce_hex: str) -> None:
        """Rotate the advertised ephemeral trusted-sync context atomically."""
        with self._lock:
            self.session_id = session_id
            self.host_public_key_hex = host_public_key_hex
            self.session_nonce_hex = session_nonce_hex

    # ---- the wire ------------------------------------------------------

    def _payload(self) -> bytes:
        """A compact advertisement.

        Not a full DNS-SD record: this exchanges the same facts a TXT record
        would, over the same multicast group, without pulling in an mDNS library
        on a platform that has none built in. macOS matches the same record.
        """
        from . import canonical
        return b"PTBDISC1" + canonical.encode({
            "deviceId": self.device_id,
            "displayName": self.display_name,
            "platform": self.platform,
            "port": self.port,
            "fingerprint": self.fingerprint,
            "service": SERVICE_TYPE,
            "sessionId": self.session_id,
            "hostPublicKeyHex": self.host_public_key_hex,
            "sessionNonceHex": self.session_nonce_hex,
        })

    def _announce(self) -> None:
        while not self._stop.is_set():
            sock = self._socket
            if sock is None:
                return
            try:
                sock.sendto(self._payload(), (MDNS_ADDRESS, MDNS_PORT))
            except OSError:
                pass
            self._stop.wait(10)

    def _listen(self) -> None:
        from . import canonical
        while not self._stop.is_set():
            sock = self._socket
            if sock is None:
                return
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                self._expire()
                continue
            except OSError:
                return
            if not data.startswith(b"PTBDISC1"):
                continue
            try:
                record = canonical.parse(data[len(b"PTBDISC1"):])
            except (ValueError, canonical.CanonicalError):
                continue
            if not isinstance(record, dict):
                continue
            device_id = record.get("deviceId")
            if not isinstance(device_id, str) or device_id == self.device_id:
                continue                       # ignore our own announcements
            if record.get("fingerprint") != self.fingerprint:
                continue                       # a different profile entirely
            port = record.get("port")
            if not isinstance(port, int):
                continue
            with self._lock:
                self.peers[device_id] = DiscoveredPeer(
                    device_id=device_id,
                    display_name=record.get("displayName") or "",
                    platform=record.get("platform") or "",
                    host=address[0], port=port,
                    profile_fingerprint=record.get("fingerprint") or "",
                    session_id=record.get("sessionId") or "",
                    host_public_key_hex=record.get("hostPublicKeyHex") or "",
                    session_nonce_hex=record.get("sessionNonceHex") or "")
            self._expire()

    def _expire(self) -> None:
        with self._lock:
            for device_id, peer in list(self.peers.items()):
                if peer.is_stale:
                    del self.peers[device_id]

    # ---- queries -------------------------------------------------------

    def visible(self) -> list[DiscoveredPeer]:
        with self._lock:
            return sorted((p for p in self.peers.values() if not p.is_stale),
                          key=lambda p: p.display_name.lower())

    def trusted_visible(self, trusted_device_ids) -> list[DiscoveredPeer]:
        """Only devices that are both reachable *and* already paired.

        Being on the list here still does not authorise anything; the identity
        challenge in `sync_session` is what does.
        """
        allowed = set(trusted_device_ids)
        return [p for p in self.visible() if p.device_id in allowed]
