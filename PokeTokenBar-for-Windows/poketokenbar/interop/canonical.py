"""Deterministic JSON used for every value that is hashed or signed.

`json.dumps` and Swift's `JSONEncoder` disagree about key order, float
formatting, unicode escaping and separators, so anything whose bytes have to
match across the two implementations is built through here instead. The grammar
is fixed by `docs/portable-save-v1.md` and is deliberately smaller than JSON:
there are **no floating point numbers**, because no two runtimes agree on how to
print them. Fractions travel as integer parts-per-million.

The Swift counterpart is `Sources/PokeTokenBarKit/Canonical/CanonicalJSON.swift`.
"""

from __future__ import annotations

import hashlib
import uuid

__all__ = ["encode", "encode_str", "parse", "tagged_hash", "tagged_hash_hex",
           "derive_uuid", "CanonicalError"]


class CanonicalError(ValueError):
    """A value that cannot be represented in the canonical grammar."""


def _write_string(s: str, out: bytearray) -> None:
    """Only the three escapes JSON actually requires.

    Non-ASCII is emitted as raw UTF-8: `\\u` escaping is where implementations
    diverge (surrogate pairs, the case of the hex digits) and skipping it
    removes the whole class of mismatch.
    """
    out += b'"'
    for ch in s:
        if ch == '"':
            out += b'\\"'
        elif ch == "\\":
            out += b"\\\\"
        elif ord(ch) < 0x20:
            out += f"\\u{ord(ch):04x}".encode("ascii")
        else:
            out += ch.encode("utf-8")
    out += b'"'


def _write(value, out: bytearray) -> None:
    if value is None:
        out += b"null"
    elif value is True:
        out += b"true"
    elif value is False:
        out += b"false"
    elif isinstance(value, int):
        # bool is a subclass of int, hence the identity checks above.
        out += str(value).encode("ascii")
    elif isinstance(value, str):
        _write_string(value, out)
    elif isinstance(value, (list, tuple)):
        out += b"["
        for i, item in enumerate(value):
            if i:
                out += b","
            _write(item, out)
        out += b"]"
    elif isinstance(value, dict):
        out += b"{"
        # Ordered by the UTF-8 *bytes* of the key rather than by Python's
        # code-point ordering, so the ordering is a property of the encoded form
        # and cannot drift between platforms.
        keys = sorted(value.keys(), key=lambda k: k.encode("utf-8"))
        for i, key in enumerate(keys):
            if not isinstance(key, str):
                raise CanonicalError(f"object key must be str, got {type(key).__name__}")
            if i:
                out += b","
            _write_string(key, out)
            out += b":"
            _write(value[key], out)
        out += b"}"
    elif isinstance(value, float):
        raise CanonicalError(
            "floats are not representable in canonical JSON; "
            "carry fractions as integer parts-per-million"
        )
    else:
        raise CanonicalError(f"unsupported type {type(value).__name__}")


def encode(value) -> bytes:
    out = bytearray()
    _write(value, out)
    return bytes(out)


def encode_str(value) -> str:
    return encode(value).decode("utf-8")


def parse(data: bytes):
    """Parse arbitrary JSON, rejecting non-integral numbers.

    Rounding `0.5` to `0` would let two peers agree on a hash over values they
    do not actually share, so it is an error instead.
    """
    import json

    def hook(pairs):
        return {k: v for k, v in pairs}

    def check(text):
        raise CanonicalError(f"non-integral number: {text}")

    return json.loads(data.decode("utf-8"), object_pairs_hook=hook, parse_float=check)


def tagged_hash(tag: str, value) -> bytes:
    """`SHA-256(len(tag) || tag || canonical(value))`.

    The tag is what stops a value hashed for one purpose being replayed as a
    hash for another; it is length-prefixed so no tag can be confused with the
    start of the payload.
    """
    tag_bytes = tag.encode("utf-8")
    if len(tag_bytes) > 255:
        raise CanonicalError("domain tag too long")
    return hashlib.sha256(bytes([len(tag_bytes)]) + tag_bytes + encode(value)).digest()


def tagged_hash_hex(tag: str, value) -> str:
    return tagged_hash(tag, value).hex()


def derive_uuid(namespace: str, name: str) -> str:
    """Deterministic UUID from a namespace and a name, lowercase hyphenated.

    Used wherever two machines must independently arrive at the *same* id
    without talking to each other. RFC 4122 v5 would do the job but is specified
    over SHA-1; this uses SHA-256 and stamps the version/variant bits by hand so
    both languages implement it in a dozen lines with a hash they already have.
    """
    digest = hashlib.sha256(namespace.encode("utf-8") + b"\x00" + name.encode("utf-8")).digest()
    b = bytearray(digest[:16])
    b[6] = (b[6] & 0x0F) | 0x80          # version 8 (custom)
    b[8] = (b[8] & 0x3F) | 0x80          # RFC 4122 variant
    return str(uuid.UUID(bytes=bytes(b)))
