"""The primitive set shared by trading and syncing.

Nothing here is novel: X25519 for agreement, HKDF-SHA256 to turn a shared secret
into keys, ChaCha20-Poly1305 for the record layer, Ed25519 for the persistent
device identity. The value this module adds is *pinning the framing* - nonce
construction, key direction and the exact HKDF inputs - because that is where
two independent implementations drift apart, and the Swift side has to land on
the same bytes.

The Swift counterpart is `Sources/PokeTokenBarKit/Crypto/PTBCrypto.swift`.
"""

from __future__ import annotations

import hmac
import os
import uuid as _uuid
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey)
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
# Bearer secrets in invite codes. 128 bits is the floor set by the protocol
# docs; anything shorter is guessable within an invite's lifetime.
INVITE_SECRET_BYTES = 16


class CryptoError(Exception):
    """AEAD open failed, or a key was the wrong size."""


def random_bytes(count: int) -> bytes:
    return os.urandom(count)


def uuid_bytes(value: str) -> bytes:
    """Raw 16 bytes of a UUID string.

    Used for hashing and key derivation, where the text form's hyphens and case
    would be one more thing for the two implementations to agree about.
    """
    return _uuid.UUID(value).bytes


# ---- key agreement -------------------------------------------------------

def generate_ephemeral() -> X25519PrivateKey:
    return X25519PrivateKey.generate()


def ephemeral_from_raw(raw: bytes) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(raw)


def public_bytes(key) -> bytes:
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def private_bytes(key) -> bytes:
    return key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )


def shared_secret(private_key: X25519PrivateKey, peer_public: bytes) -> bytes:
    return private_key.exchange(X25519PublicKey.from_public_bytes(peer_public))


# ---- KDF -----------------------------------------------------------------

def hkdf(secret: bytes, salt: bytes, info: bytes, output_bytes: int) -> bytes:
    """HKDF-SHA256, with salt and info passed through verbatim.

    Verbatim matters: `fixtures/crypto-vectors.json` pins the exact derivation,
    and any normalisation here would only show up as a cross-platform mismatch.
    """
    return HKDF(algorithm=hashes.SHA256(), length=output_bytes,
                salt=salt, info=info).derive(secret)


@dataclass(frozen=True)
class SessionKeys:
    """Session keys for one encrypted channel.

    Two keys, not one: each direction gets its own so both peers can start their
    nonce counters at zero without ever colliding. A single shared key would need
    negotiated nonce ranges, which is a bug waiting to happen.
    """

    initiator_to_responder: bytes
    responder_to_initiator: bytes

    def send_key(self, is_initiator: bool) -> bytes:
        return self.initiator_to_responder if is_initiator else self.responder_to_initiator

    def receive_key(self, is_initiator: bool) -> bytes:
        return self.responder_to_initiator if is_initiator else self.initiator_to_responder


def session_keys(secret: bytes, session_id: str, invite_secret: bytes,
                 purpose: str, protocol_version: int) -> SessionKeys:
    """Derive both directional keys.

    The session id and the invite secret go into the salt rather than the IKM:
    binding the keys to *this* session means a shared secret recovered from one
    handshake cannot be replayed into another, and mixing in the invite secret
    means holding the tunnel URL alone is not enough to talk to the host.
    """
    salt = uuid_bytes(session_id) + invite_secret
    info = f"poketokenbar/{purpose}/v{protocol_version}".encode("utf-8")
    okm = hkdf(secret, salt, info, 2 * KEY_BYTES)
    return SessionKeys(okm[:KEY_BYTES], okm[KEY_BYTES:])


# ---- AEAD ----------------------------------------------------------------

def nonce(sequence: int) -> bytes:
    """Nonce from a counter: 4 zero bytes then the big-endian sequence.

    Deterministic rather than random because the sequence number is already on
    the wire for replay protection - deriving the nonce from it means a receiver
    can reject a repeat without keeping a nonce history.
    """
    return b"\x00\x00\x00\x00" + sequence.to_bytes(8, "big")


def seal(plaintext: bytes, key: bytes, sequence: int, aad: bytes) -> bytes:
    if len(key) != KEY_BYTES:
        raise CryptoError("bad key length")
    # ciphertext||tag only - the nonce is reconstructed from the sequence.
    return ChaCha20Poly1305(key).encrypt(nonce(sequence), plaintext, aad)


def open_box(ciphertext: bytes, key: bytes, sequence: int, aad: bytes) -> bytes:
    if len(key) != KEY_BYTES:
        raise CryptoError("bad key length")
    try:
        return ChaCha20Poly1305(key).decrypt(nonce(sequence), ciphertext, aad)
    except InvalidTag as exc:
        raise CryptoError("authentication failed") from exc


# ---- device identity -----------------------------------------------------

def generate_identity() -> Ed25519PrivateKey:
    """Long-lived Ed25519 identity for a paired device.

    Separate from the ephemeral agreement keys on purpose: the identity is what
    a peer remembers across pairings, and it only ever signs. It is never used to
    encrypt, so compromising a session cannot forge one.
    """
    return Ed25519PrivateKey.generate()


def identity_from_raw(raw: bytes) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign(private_key: Ed25519PrivateKey, message: bytes) -> bytes:
    return private_key.sign(message)


def verify(signature: bytes, message: bytes, public_key: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
        return True
    except (InvalidSignature, ValueError):
        return False


def constant_time_equals(a: bytes, b: bytes) -> bool:
    """Comparing bearer tokens with `==` leaks their prefix length via timing."""
    return hmac.compare_digest(a, b)
