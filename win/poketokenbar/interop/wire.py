"""The framing shared by the trade and sync protocols.

One frame is a 4-byte big-endian length followed by canonical JSON. Length
prefixing rather than newline delimiting because payloads carry arbitrary UTF-8
(trainer names, Pokemon names) and a delimiter is one more thing to escape
correctly on two sides.

After the handshake every frame is::

    {"protocolVersion", "sessionId", "seq", "type", "ciphertext"}

The four header fields are the AEAD's associated data, so a frame cannot be
replayed under a different type, sequence, session or protocol version - the tag
covers all of them even though only the payload is encrypted.

The Swift counterpart is `Sources/PokeTokenBarKit/Protocol/WireProtocol.swift`.
"""

from __future__ import annotations

from . import canonical, crypto

PROTOCOL_VERSION = 1

# 1 MiB. A collection message for a full Pokedex is tens of KB; the cap is there
# so a peer cannot make the other side allocate without bound before a single
# byte has been authenticated.
MAX_FRAME_BYTES = 1024 * 1024

PING_INTERVAL = 20      # seconds idle before a keepalive goes out
TIMEOUT = 90            # seconds idle before the session is considered dead


class WireError(Exception):
    """Malformed, oversized, replayed or unauthenticated frame."""


class FrameTooLarge(WireError):
    pass


class BadProtocolVersion(WireError):
    pass


class WrongSession(WireError):
    pass


class ReplayedSequence(WireError):
    pass


class DecryptionFailed(WireError):
    pass


# ---- framing -------------------------------------------------------------

def frame(body: bytes) -> bytes:
    if len(body) > MAX_FRAME_BYTES:
        raise FrameTooLarge(f"{len(body)} bytes exceeds the {MAX_FRAME_BYTES} limit")
    return len(body).to_bytes(4, "big") + body


def next_frame(buffer: bytearray) -> bytes | None:
    """Pull one complete frame off the front of a buffer.

    Returns None when more bytes are needed, so a caller can feed it a growing
    buffer without tracking parse state itself.
    """
    if len(buffer) < 4:
        return None
    length = int.from_bytes(buffer[:4], "big")
    if length > MAX_FRAME_BYTES:
        raise FrameTooLarge(f"{length} bytes exceeds the {MAX_FRAME_BYTES} limit")
    if len(buffer) < 4 + length:
        return None
    body = bytes(buffer[4:4 + length])
    del buffer[:4 + length]
    return body


def header_canonical(protocol_version: int, session_id: str, seq: int, type: str) -> dict:
    return {"protocolVersion": protocol_version, "sessionId": session_id,
            "seq": seq, "type": type}


def header_aad(protocol_version: int, session_id: str, seq: int, type: str) -> bytes:
    """Exactly the bytes fed to the AEAD as associated data."""
    return canonical.encode(header_canonical(protocol_version, session_id, seq, type))


class SecureChannel:
    """An authenticated, encrypted, replay-resistant message stream.

    Cloudflare's TLS terminates at Cloudflare. That is fine for transport, but it
    means the tunnel operator sits between the two trainers, so the payload is
    encrypted end to end underneath it - the peers hold the only copy of the key,
    derived from their own X25519 exchange plus the invite secret.

    Each direction has its own key and its own counter, both starting at 1. A
    receiver accepts only the next expected sequence: a replayed frame carries a
    used number and a reordered one carries a gap, and both are refused before
    the payload is even decrypted.
    """

    __slots__ = ("session_id", "is_initiator", "_send_key", "_receive_key",
                 "_send_seq", "_expected_receive_seq")

    def __init__(self, session_id: str, keys: crypto.SessionKeys, is_initiator: bool) -> None:
        self.session_id = session_id
        self.is_initiator = is_initiator
        self._send_key = keys.send_key(is_initiator)
        self._receive_key = keys.receive_key(is_initiator)
        self._send_seq = 0
        self._expected_receive_seq = 1

    @property
    def next_send_sequence(self) -> int:
        return self._send_seq + 1

    def seal(self, type: str, payload: dict) -> bytes:
        """Encrypt one message and return the framed bytes ready to write."""
        self._send_seq += 1
        aad = header_aad(PROTOCOL_VERSION, self.session_id, self._send_seq, type)
        plaintext = canonical.encode(payload)
        if len(plaintext) > MAX_FRAME_BYTES:
            raise FrameTooLarge(f"payload is {len(plaintext)} bytes")
        ciphertext = crypto.seal(plaintext, self._send_key, self._send_seq, aad)
        body = header_canonical(PROTOCOL_VERSION, self.session_id, self._send_seq, type)
        body["ciphertext"] = ciphertext.hex()
        return frame(canonical.encode(body))

    def open(self, frame_body: bytes) -> tuple[str, dict]:
        """Decrypt one frame body. The sequence must be exactly the next expected."""
        try:
            root = canonical.parse(frame_body)
        except (canonical.CanonicalError, ValueError) as exc:
            raise WireError(f"frame is not canonical JSON: {exc}") from exc
        if not isinstance(root, dict):
            raise WireError("frame is not an object")

        version = root.get("protocolVersion")
        if version != PROTOCOL_VERSION:
            raise BadProtocolVersion(
                f"peer speaks protocol {version}; this build speaks {PROTOCOL_VERSION}")
        if root.get("sessionId") != self.session_id:
            raise WrongSession("frame belongs to a different session")

        seq = root.get("seq")
        if not isinstance(seq, int) or seq < 0:
            raise WireError("missing sequence")
        if seq != self._expected_receive_seq:
            raise ReplayedSequence(
                f"expected sequence {self._expected_receive_seq}, got {seq}")

        type = root.get("type")
        if not isinstance(type, str):
            raise WireError("missing type")
        hex_ct = root.get("ciphertext")
        if not isinstance(hex_ct, str):
            raise WireError("missing ciphertext")
        try:
            ciphertext = bytes.fromhex(hex_ct)
        except ValueError as exc:
            raise WireError("ciphertext is not hex") from exc

        aad = header_aad(version, self.session_id, seq, type)
        try:
            plaintext = crypto.open_box(ciphertext, self._receive_key, seq, aad)
        except crypto.CryptoError as exc:
            raise DecryptionFailed(str(exc)) from exc

        try:
            payload = canonical.parse(plaintext)
        except (canonical.CanonicalError, ValueError) as exc:
            raise WireError(f"payload is not canonical JSON: {exc}") from exc

        # Only advance once the frame has fully verified, so a rejected frame
        # does not consume the slot its retransmission needs.
        self._expected_receive_seq += 1
        return type, payload
