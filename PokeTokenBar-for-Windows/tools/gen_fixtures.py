"""Generate the cross-language test vectors both apps verify against.

Run from either repo root; writes identical files into both `fixtures/`
directories. The vectors are the contract: if a change here makes the Swift
checks fail, the two implementations have genuinely diverged.

    python tools/gen_fixtures.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from poketokenbar.interop import base58check, canonical, crypto  # noqa: E402
from poketokenbar.interop import invite as invite_mod  # noqa: E402

WIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
MAC_ROOT = WIN_ROOT.parent / "PokeTokenBar"


def canonical_vectors() -> dict:
    cases = [
        {},
        [],
        {"a": 1, "b": 2},
        {"b": 2, "a": 1},
        {"z": None, "y": True, "x": False},
        {"nested": {"deep": [1, [2, [3]]]}},
        {"neg": -42, "zero": 0, "big": 9007199254740993},
        {"unicode": "포켓몬 ✨ ポケモン"},
        {"escapes": 'quote " backslash \\ tab \t newline \n'},
        # Key ordering is defined over UTF-8 bytes, not code points; these two
        # orderings only agree if both sides sort the encoded form.
        {"é": 1, "z": 2, "a": 3},
        {"": "empty key"},
        [{"k": [True, False, None]}, 0],
    ]
    out = []
    for value in cases:
        encoded = canonical.encode_str(value)
        out.append({
            "value": value,
            "encoded": encoded,
            "sha256": canonical.tagged_hash_hex("ptb.test", value),
        })
    return {"tag": "ptb.test", "cases": out}


def uuid_vectors() -> dict:
    cases = [
        ("ptb.event.v1", "device-a:1"),
        ("ptb.event.v1", "device-a:2"),
        ("ptb.pokemon.v1", "profile:0:2026-01-01T00:00:00Z"),
        ("ptb.usage.v1", "claude|msg_123|req_456"),
        ("ptb.test", ""),
        ("", "ünïcödé"),
    ]
    return {"cases": [{"namespace": ns, "name": nm,
                       "uuid": canonical.derive_uuid(ns, nm)} for ns, nm in cases]}


def base58_vectors() -> dict:
    cases = [b"", b"\x00", b"\x00\x00\x01", bytes(range(32)),
             b"hello world", bytes([255] * 20)]
    return {"cases": [{"payload_hex": p.hex(),
                       "raw": base58check.encode_raw(p),
                       "check": base58check.encode(p)} for p in cases]}


def crypto_vectors() -> dict:
    # Fixed keys so the vectors are reproducible. These are test values only.
    priv_a = bytes(range(32))
    priv_b = bytes(range(32, 64))
    ka = crypto.ephemeral_from_raw(priv_a)
    kb = crypto.ephemeral_from_raw(priv_b)
    pub_a, pub_b = crypto.public_bytes(ka), crypto.public_bytes(kb)
    secret = crypto.shared_secret(ka, pub_b)

    session_id = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
    invite_secret = bytes([0xAB] * 16)
    keys = crypto.session_keys(secret, session_id, invite_secret, "trade", 1)

    aad = b"header-bytes"
    sealed = crypto.seal(b"the quick brown fox", keys.initiator_to_responder, 7, aad)

    ident_raw = bytes([0x11] * 32)
    ident = crypto.identity_from_raw(ident_raw)
    message = b"poketokenbar device challenge"

    return {
        "x25519": {
            "private_a_hex": priv_a.hex(), "private_b_hex": priv_b.hex(),
            "public_a_hex": pub_a.hex(), "public_b_hex": pub_b.hex(),
            "shared_hex": secret.hex(),
        },
        "hkdf": [
            {"secret_hex": secret.hex(), "salt_hex": (crypto.uuid_bytes(session_id)
                                                      + invite_secret).hex(),
             "info": "poketokenbar/trade/v1", "length": 64,
             "okm_hex": crypto.hkdf(secret,
                                    crypto.uuid_bytes(session_id) + invite_secret,
                                    b"poketokenbar/trade/v1", 64).hex()},
            {"secret_hex": "00" * 32, "salt_hex": "", "info": "", "length": 32,
             "okm_hex": crypto.hkdf(b"\x00" * 32, b"", b"", 32).hex()},
        ],
        "session_keys": {
            "session_id": session_id, "invite_secret_hex": invite_secret.hex(),
            "purpose": "trade", "protocol_version": 1,
            "initiator_to_responder_hex": keys.initiator_to_responder.hex(),
            "responder_to_initiator_hex": keys.responder_to_initiator.hex(),
        },
        "nonce": [{"sequence": s, "nonce_hex": crypto.nonce(s).hex()}
                  for s in (0, 1, 7, 4294967296, 18446744073709551615)],
        "aead": {
            "key_hex": keys.initiator_to_responder.hex(), "sequence": 7,
            "aad_utf8": aad.decode(), "plaintext_utf8": "the quick brown fox",
            "ciphertext_hex": sealed.hex(),
        },
        # Ed25519 signature bytes are deliberately NOT pinned. RFC 8032 permits
        # a hedged (randomised) variant and Apple's CryptoKit uses it, so the
        # same key over the same message produces a different signature on every
        # call. Verification is the property that actually has to hold across
        # the two implementations, so the vector carries one signature for the
        # other side to *verify* rather than to reproduce.
        "ed25519": {
            "private_hex": ident_raw.hex(),
            "public_hex": crypto.public_bytes(ident).hex(),
            "message_utf8": message.decode(),
            "signature_hex": crypto.sign(ident, message).hex(),
            "signature_is_deterministic": False,
        },
    }


def invite_vectors() -> dict:
    payload = invite_mod.InvitePayload(
        kind=invite_mod.KIND_TRADE,
        protocol_version=1,
        session_id="3f2504e0-4f89-41d3-9a0c-0305e82c3301",
        host_public_key=bytes(range(32)),
        invite_secret=bytes([0xAB] * 16),
        expires_at=1_800_000_000,
        endpoint="https://calm-forest-1234.trycloudflare.com",
    )
    sync_payload = invite_mod.InvitePayload(
        kind=invite_mod.KIND_SYNC,
        protocol_version=1,
        session_id="9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
        host_public_key=bytes([0x7] * 32),
        invite_secret=bytes([0x5C] * 16),
        expires_at=1_800_000_600,
        endpoint="tcp://192.168.1.44:52431",
        profile_id="1c2f3a4b-5c6d-4e8f-9a0b-1c2d3e4f5a6b",
    )
    return {"cases": [
        {"code": invite_mod.encode(payload), "fields": payload.to_dict()},
        {"code": invite_mod.encode(sync_payload), "fields": sync_payload.to_dict()},
    ]}


def main() -> int:
    bundles = {
        "canonical-vectors.json": canonical_vectors(),
        "derived-uuid-vectors.json": uuid_vectors(),
        "base58-vectors.json": base58_vectors(),
        "crypto-vectors.json": crypto_vectors(),
        "invite-vectors.json": invite_vectors(),
    }
    for root in (WIN_ROOT, MAC_ROOT):
        target = root / "fixtures"
        if not target.parent.exists():
            print(f"skip      -> {root} (not present)")
            continue
        target.mkdir(parents=True, exist_ok=True)
        for name, data in bundles.items():
            path = target / name
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
        print(f"written   -> {target} ({len(bundles)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
