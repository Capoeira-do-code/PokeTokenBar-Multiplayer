"""Base58Check - the encoding behind the shareable invite codes.

Base58 rather than Base64 because the alphabet omits `0`, `O`, `I` and `l`,
which is what makes a code survive being read aloud or retyped. The trailing
checksum turns a typo into "that code is not valid" instead of a confusing
failure deeper in the handshake.

The Swift counterpart is `Sources/PokeTokenBarKit/Canonical/Base58Check.swift`.
"""

from __future__ import annotations

import hashlib

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_LOOKUP = {c: i for i, c in enumerate(ALPHABET)}


class Base58Error(ValueError):
    """Malformed base58 text, or a payload whose checksum does not match."""


def encode_raw(data: bytes) -> str:
    # Leading zero bytes carry no magnitude, so big-number conversion drops
    # them; base58 represents each one as a literal '1' to keep the length.
    leading = len(data) - len(data.lstrip(b"\x00"))
    num = int.from_bytes(data, "big")
    out = ""
    while num > 0:
        num, rem = divmod(num, 58)
        out = ALPHABET[rem] + out
    return "1" * leading + out


def decode_raw(text: str) -> bytes:
    leading = len(text) - len(text.lstrip("1"))
    num = 0
    for ch in text[leading:]:
        digit = _LOOKUP.get(ch)
        if digit is None:
            raise Base58Error(f"invalid base58 character: {ch!r}")
        num = num * 58 + digit
    body = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    return b"\x00" * leading + body


def _checksum(payload: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]


def encode(payload: bytes) -> str:
    return encode_raw(payload + _checksum(payload))


def decode(text: str) -> bytes:
    raw = decode_raw(text)
    # `< 4`, not `<= 4`: an empty payload is a valid thing to encode, and
    # rejecting it here made the checksum-only code look like corruption.
    if len(raw) < 4:
        raise Base58Error("code too short")
    payload, found = raw[:-4], raw[-4:]
    if _checksum(payload) != found:
        raise Base58Error("checksum mismatch")
    return payload


def group(body: str, prefix: str, size: int = 5) -> str:
    """Break a code into hyphenated groups so it reads a chunk at a time."""
    chunks = [body[i:i + size] for i in range(0, len(body), size)]
    return "-".join([prefix] + chunks)


def ungroup(code: str, prefix: str) -> str | None:
    """Strip the prefix, hyphens and stray whitespace a pasted code picks up."""
    parts = code.replace("-", " ").split()
    if not parts or parts[0].upper() != prefix.upper():
        return None
    return "".join(parts[1:])
