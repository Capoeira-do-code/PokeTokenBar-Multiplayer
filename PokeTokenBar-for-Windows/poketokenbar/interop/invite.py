"""Opaque, one-time invite codes for trades and remote syncs.

The tunnel URL is never shown to the user. Two reasons: a `*.trycloudflare.com`
address pasted into a chat is a bearer credential that outlives the
conversation, and showing it invites people to hand round the URL instead of the
code, which skips the invite secret that actually authenticates the peer.

The code carries the endpoint *inside* a checksummed binary payload. That is
encoding, not encryption, and the docstring says so: secrecy comes from the
128-bit invite secret and the one-time semantics enforced by the host, not from
the wrapper.

Layout (all integers big-endian):

    0        protocol version
    1        kind (1 = trade, 2 = sync)
    2..17    session id (16, raw UUID)
    18..49   host ephemeral X25519 public key (32)
    50..65   invite secret (16 = 128 bits)
    66..73   expiry, Unix seconds (8, signed)
    74       endpoint length L
    75..74+L endpoint, UTF-8
    +16      profile id, raw UUID, sync codes only (kind == 2)

then Base58Check over the whole thing.

The Swift counterpart is `Sources/PokeTokenBarKit/Crypto/InviteCode.swift`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from . import base58check, crypto

KIND_TRADE = 1
KIND_SYNC = 2

PREFIX_TRADE = "PTB1"
PREFIX_SYNC = "PTBSYNC1"

PROTOCOL_VERSION = 1

# Roughly ten minutes, per the protocol docs. Long enough to paste into a chat
# window and short enough that a leaked code is not a standing invitation.
DEFAULT_TTL_SECONDS = 600

MAX_ENDPOINT_BYTES = 255


class InviteError(ValueError):
    """Malformed, truncated, or expired invite code."""


def prefix_for(kind: int) -> str:
    if kind == KIND_TRADE:
        return PREFIX_TRADE
    if kind == KIND_SYNC:
        return PREFIX_SYNC
    raise InviteError(f"unknown invite kind {kind}")


@dataclass
class InvitePayload:
    kind: int
    protocol_version: int
    session_id: str
    host_public_key: bytes
    invite_secret: bytes
    expires_at: int
    endpoint: str
    profile_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "protocolVersion": self.protocol_version,
            "sessionId": self.session_id,
            "hostPublicKeyHex": self.host_public_key.hex(),
            "inviteSecretHex": self.invite_secret.hex(),
            "expiresAt": self.expires_at,
            "endpoint": self.endpoint,
            "profileId": self.profile_id,
        }

    def is_expired(self, now: int | None = None) -> bool:
        return (int(time.time()) if now is None else now) > self.expires_at


def encode(payload: InvitePayload) -> str:
    if len(payload.host_public_key) != crypto.KEY_BYTES:
        raise InviteError("host public key must be 32 bytes")
    if len(payload.invite_secret) < crypto.INVITE_SECRET_BYTES:
        raise InviteError("invite secret must be at least 128 bits")
    endpoint = payload.endpoint.encode("utf-8")
    if len(endpoint) > MAX_ENDPOINT_BYTES:
        raise InviteError("endpoint too long")

    body = bytearray()
    body.append(payload.protocol_version & 0xFF)
    body.append(payload.kind & 0xFF)
    body += crypto.uuid_bytes(payload.session_id)
    body += payload.host_public_key
    body += payload.invite_secret[:crypto.INVITE_SECRET_BYTES]
    body += payload.expires_at.to_bytes(8, "big", signed=True)
    body.append(len(endpoint))
    body += endpoint
    if payload.kind == KIND_SYNC:
        if not payload.profile_id:
            raise InviteError("sync invites must carry a profile id")
        body += crypto.uuid_bytes(payload.profile_id)

    return base58check.group(base58check.encode(bytes(body)),
                             prefix_for(payload.kind))


def decode(code: str) -> InvitePayload:
    text = code.strip()
    kind = None
    for candidate in (KIND_SYNC, KIND_TRADE):
        # Check the longer prefix first: "PTBSYNC1" would otherwise never match
        # once "PTB1" has been tried against it.
        body = base58check.ungroup(text, prefix_for(candidate))
        if body is not None:
            kind, grouped = candidate, body
            break
    if kind is None:
        raise InviteError("not a PokeTokenBar invite code")

    try:
        raw = base58check.decode(grouped)
    except base58check.Base58Error as exc:
        raise InviteError(str(exc)) from exc

    if len(raw) < 75:
        raise InviteError("invite code truncated")
    version = raw[0]
    encoded_kind = raw[1]
    if encoded_kind != kind:
        raise InviteError("invite prefix does not match its payload")
    import uuid as _uuid
    session_id = str(_uuid.UUID(bytes=raw[2:18]))
    host_public = raw[18:50]
    secret = raw[50:66]
    expires_at = int.from_bytes(raw[66:74], "big", signed=True)
    length = raw[74]
    end = 75 + length
    if len(raw) < end:
        raise InviteError("invite code truncated")
    endpoint = raw[75:end].decode("utf-8")

    profile_id = None
    if kind == KIND_SYNC:
        if len(raw) < end + 16:
            raise InviteError("sync invite missing profile id")
        profile_id = str(_uuid.UUID(bytes=raw[end:end + 16]))

    return InvitePayload(kind=kind, protocol_version=version, session_id=session_id,
                         host_public_key=host_public, invite_secret=secret,
                         expires_at=expires_at, endpoint=endpoint,
                         profile_id=profile_id)


def new_secret() -> bytes:
    return crypto.random_bytes(crypto.INVITE_SECRET_BYTES)


def default_expiry(now: int | None = None) -> int:
    return (int(time.time()) if now is None else now) + DEFAULT_TTL_SECONDS
