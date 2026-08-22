from poketokenbar.interop import canonical
from poketokenbar.interop.local_discovery import LocalDiscovery, profile_fingerprint


PROFILE = "aaaaaaaa-0000-4000-8000-000000000001"


def test_profile_fingerprint_matches_swift_vector():
    assert profile_fingerprint(PROFILE) == "8f8e71bb82ed2160"


def test_discovery_record_has_rotating_trusted_session_context():
    service = LocalDiscovery(
        "11111111-0000-4000-8000-000000000001", "Desktop", "windows",
        PROFILE, 43821,
        session_id="0f8fad5b-d9cb-469f-a165-70867728950e",
        host_public_key_hex="11" * 32, session_nonce_hex="22" * 32)
    packet = service._payload()
    assert packet.startswith(b"PTBDISC1")
    record = canonical.parse(packet[len(b"PTBDISC1"):])
    assert record["fingerprint"] == "8f8e71bb82ed2160"
    assert record["port"] == 43821
    assert record["hostPublicKeyHex"] == "11" * 32
    assert record["sessionNonceHex"] == "22" * 32

    service.update_session(
        session_id="11111111-2222-4333-8444-555555555555",
        host_public_key_hex="33" * 32, session_nonce_hex="44" * 32)
    rotated = canonical.parse(service._payload()[len(b"PTBDISC1"):])
    assert rotated["sessionId"] != record["sessionId"]
    assert rotated["hostPublicKeyHex"] == "33" * 32
