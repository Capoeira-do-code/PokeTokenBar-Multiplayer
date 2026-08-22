"""Persistent trust between paired devices, and the first-pairing handshake.

The distinction this module exists to enforce:

**Local network** - pairing happens once, with a `PTBSYNC1` code. After that the
two devices remember each other's Ed25519 public keys and every later sync
authenticates by signing a fresh challenge. No code, ever again, until one side
revokes the other.

**Remote (Cloudflared)** - every session needs a new code. Nothing is
remembered, because a standing authorisation to reach this machine over the
public internet is not something a trade invite should be able to create. The
tunnel URL is forgotten the moment the session ends.

The pairing code itself is *never stored and never used as a key*. It
authenticates one exchange, during which the two devices swap long-lived
identity keys; those keys do the work from then on. Keeping the code would turn
a one-time secret into a permanent one.

The Swift counterpart is `Sources/PokeTokenBarKit/Transport/TrustStore.swift`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import crypto
from .canonical import tagged_hash_hex
from .identity import DeviceRecord


@dataclass
class TrustedPeer:
    """A device this one has paired with over the local network."""

    device_id: str
    profile_id: str
    display_name: str
    platform: str
    identity_public_key_hex: str
    paired_at_ms: int
    last_sync_ms: int | None = None
    last_seen_host: str | None = None
    revoked: bool = False

    def canonical(self) -> dict:
        return {
            "deviceId": self.device_id,
            "profileId": self.profile_id,
            "displayName": self.display_name,
            "platform": self.platform,
            "identityPublicKeyHex": self.identity_public_key_hex,
            "pairedAtMs": self.paired_at_ms,
            "lastSyncMs": self.last_sync_ms,
            # Not part of trust - just somewhere to start looking next time.
            "lastSeenHost": self.last_seen_host,
            "revoked": self.revoked,
        }

    @classmethod
    def from_canonical(cls, d: dict) -> "TrustedPeer | None":
        if not d or not d.get("deviceId") or not d.get("identityPublicKeyHex"):
            return None
        return cls(d["deviceId"], d.get("profileId") or "", d.get("displayName") or "",
                   d.get("platform") or "", d["identityPublicKeyHex"],
                   int(d.get("pairedAtMs") or 0),
                   d.get("lastSyncMs"), d.get("lastSeenHost"),
                   bool(d.get("revoked")))

    def as_device_record(self) -> DeviceRecord:
        return DeviceRecord(
            device_id=self.device_id, display_name=self.display_name,
            platform=self.platform,
            identity_public_key_hex=None if self.revoked else self.identity_public_key_hex,
            paired_at_ms=self.paired_at_ms, last_sync_ms=self.last_sync_ms,
            trusted_local=not self.revoked, revoked=self.revoked)


def pairing_proof(code_secret: bytes, session_id: str, device_id: str,
                  identity_public_key: bytes) -> str:
    """Bind an identity key to the one-time pairing secret.

    Without this, a device on the same network could answer the pairing
    handshake with *its* key and be trusted forever. The proof is only
    computable by whoever holds the code, and it is discarded as soon as pairing
    completes.
    """
    return tagged_hash_hex("ptb.pairing-proof.v1", {
        "sessionId": session_id,
        "deviceId": device_id,
        "identityPublicKeyHex": identity_public_key.hex(),
        "secret": code_secret.hex(),
    })


class TrustStore:
    """Which devices are trusted for code-less LAN sync, and this device's key."""

    def __init__(self, identity_private_key: bytes | None = None) -> None:
        self.peers: dict[str, TrustedPeer] = {}
        self._identity_raw = identity_private_key or crypto.private_bytes(
            crypto.generate_identity())

    # ---- this device ---------------------------------------------------

    @property
    def identity_key(self):
        return crypto.identity_from_raw(self._identity_raw)

    @property
    def identity_public_key(self) -> bytes:
        return crypto.public_bytes(self.identity_key)

    @property
    def identity_public_key_hex(self) -> str:
        return self.identity_public_key.hex()

    # ---- pairing -------------------------------------------------------

    def complete_pairing(self, *, device_id: str, profile_id: str, display_name: str,
                         platform: str, identity_public_key_hex: str,
                         code_secret: bytes, session_id: str, offered_proof: str,
                         now_ms: int | None = None) -> TrustedPeer:
        """Record a peer as trusted, once it has proved it holds the code.

        Re-pairing an existing peer replaces its key, which is how a revoked
        device is brought back: the user issues a new code and the old key is
        simply overwritten.
        """
        expected = pairing_proof(code_secret, session_id, device_id,
                                 bytes.fromhex(identity_public_key_hex))
        if not crypto.constant_time_equals(offered_proof.encode(), expected.encode()):
            raise PermissionError(
                "That device could not prove it has the pairing code.")
        now = int(time.time() * 1000) if now_ms is None else now_ms
        peer = TrustedPeer(device_id=device_id, profile_id=profile_id,
                           display_name=display_name, platform=platform,
                           identity_public_key_hex=identity_public_key_hex,
                           paired_at_ms=now)
        self.peers[device_id] = peer
        return peer

    def remember_authenticated_pair(self, *, device_id: str, profile_id: str,
                                    display_name: str, platform: str,
                                    identity_public_key_hex: str,
                                    now_ms: int | None = None) -> TrustedPeer:
        """Remember the identity exchanged inside a code-authenticated session.

        The encrypted sync channel has already proved possession of the
        one-time code before its signed HELLO can be read, so storing the key at
        successful commit is equivalent to ``complete_pairing``'s standalone
        proof without retaining or reusing the code secret.
        """
        raw = bytes.fromhex(identity_public_key_hex)
        if len(raw) != crypto.KEY_BYTES:
            raise ValueError("The peer identity key is invalid.")
        now = int(time.time() * 1000) if now_ms is None else now_ms
        peer = TrustedPeer(
            device_id=device_id, profile_id=profile_id,
            display_name=display_name, platform=platform,
            identity_public_key_hex=identity_public_key_hex,
            paired_at_ms=now, last_sync_ms=now)
        self.peers[device_id] = peer
        return peer

    def revoke(self, device_id: str) -> bool:
        """Withdraw future authorisation without deleting history.

        The peer keeps its row and everything it contributed to the ledger stays
        valid; only its ability to open a new session goes away. Deleting it
        would strand the watermark for events it legitimately produced.
        """
        peer = self.peers.get(device_id)
        if peer is None:
            return False
        peer.revoked = True
        return True

    def rename(self, device_id: str, display_name: str) -> bool:
        peer = self.peers.get(device_id)
        if peer is None:
            return False
        peer.display_name = display_name
        return True

    def record_sync(self, device_id: str, now_ms: int | None = None,
                    host: str | None = None) -> None:
        peer = self.peers.get(device_id)
        if peer is None:
            return
        peer.last_sync_ms = int(time.time() * 1000) if now_ms is None else now_ms
        if host:
            peer.last_seen_host = host

    # ---- queries -------------------------------------------------------

    @property
    def trusted_keys(self) -> dict[str, str]:
        """deviceId -> public key hex, for the sync driver's identity check.

        Revoked peers are absent, which is what turns revocation into a refusal
        rather than a warning.
        """
        return {p.device_id: p.identity_public_key_hex
                for p in self.peers.values() if not p.revoked}

    def is_trusted(self, device_id: str) -> bool:
        peer = self.peers.get(device_id)
        return peer is not None and not peer.revoked

    def active_peers(self) -> list[TrustedPeer]:
        return sorted((p for p in self.peers.values() if not p.revoked),
                      key=lambda p: p.display_name.lower())

    def all_peers(self) -> list[TrustedPeer]:
        return sorted(self.peers.values(), key=lambda p: (p.revoked, p.display_name.lower()))

    # ---- serialization -------------------------------------------------

    def canonical(self) -> dict:
        return {
            # The private key lives here because it is device-local and never
            # leaves: it is not part of any save, export or sync payload.
            "identityPrivateKeyHex": self._identity_raw.hex(),
            "peers": [self.peers[k].canonical() for k in sorted(self.peers)],
        }

    @classmethod
    def from_canonical(cls, d: dict | None) -> "TrustStore":
        d = d or {}
        raw = d.get("identityPrivateKeyHex")
        try:
            key = bytes.fromhex(raw) if isinstance(raw, str) and raw else None
            if key is not None and len(key) != 32:
                key = None
        except ValueError:
            key = None
        store = cls(key)
        for entry in d.get("peers") or []:
            peer = TrustedPeer.from_canonical(entry)
            if peer:
                store.peers[peer.device_id] = peer
        return store
