import Foundation
import PokeTokenBarKit

/// Verifies the Swift primitives against the vectors Python generated.
///
/// These are the checks that would catch the two implementations drifting: a
/// different HKDF info string, a nonce built little-endian on one side, key
/// ordering that follows code points rather than UTF-8 bytes.
enum CryptoChecks {
    static func run(_ check: Check) throws {
        try canonical(check)
        try derivedUUIDs(check)
        try base58(check)
        try crypto(check)
        try invites(check)
    }

    static func canonical(_ check: Check) throws {
        check.section("canonical JSON — vectors from Python")
        let bundle = try Fixture.load("canonical-vectors.json")
        let tag = bundle["tag"]?.stringValue ?? "ptb.test"
        guard let cases = bundle["cases"]?.arrayValue else {
            check.expect("cases present", false); return
        }
        for (i, item) in cases.enumerated() {
            let value = item["value"] ?? .null
            let expected = item["encoded"]?.stringValue ?? ""
            let actual = CanonicalJSON.encodeToString(value)
            check.expect("encode[\(i)]", actual == expected, "got \(actual) want \(expected)")
            let hash = StableHash.taggedHex(tag, value)
            check.expect("hash[\(i)]", hash == (item["sha256"]?.stringValue ?? ""),
                         "got \(hash)")
        }

        check.section("canonical JSON — local invariants")
        // Key order must come from the encoded bytes, so two dictionaries built
        // in different orders have to serialize identically.
        let a = CanonicalValue.object(["z": 1, "a": 2, "m": 3])
        let b = CanonicalValue.object(["m": 3, "z": 1, "a": 2])
        check.equal("insertion order is irrelevant",
                    CanonicalJSON.encodeToString(a), CanonicalJSON.encodeToString(b))
        check.throwsError("floats are rejected") {
            _ = try CanonicalJSON.parse(Data(#"{"x":1.5}"#.utf8))
        }
        check.noThrow("integral doubles are accepted") {
            _ = try CanonicalJSON.parse(Data(#"{"x":2.0}"#.utf8))
        }
    }

    static func derivedUUIDs(_ check: Check) throws {
        check.section("derived UUIDs")
        guard let cases = try Fixture.load("derived-uuid-vectors.json")["cases"]?.arrayValue else {
            check.expect("cases present", false); return
        }
        for item in cases {
            let ns = item["namespace"]?.stringValue ?? ""
            let name = item["name"]?.stringValue ?? ""
            let want = item["uuid"]?.stringValue ?? ""
            let got = DerivedUUID.string(namespace: ns, name: name)
            check.expect("derive(\(ns), \(name))", got == want, "got \(got) want \(want)")
        }
    }

    static func base58(_ check: Check) throws {
        check.section("base58check")
        guard let cases = try Fixture.load("base58-vectors.json")["cases"]?.arrayValue else {
            check.expect("cases present", false); return
        }
        for item in cases {
            let payload = Fixture.hex(item["payload_hex"])
            let rawWant = item["raw"]?.stringValue ?? ""
            let checkWant = item["check"]?.stringValue ?? ""
            check.equal("encodeRaw(\(payload.ptbHex))", Base58Check.encodeRaw(payload), rawWant)
            check.equal("encode(\(payload.ptbHex))", Base58Check.encode(payload), checkWant)
            check.noThrow("roundtrip(\(payload.ptbHex))") {
                let back = try Base58Check.decode(checkWant)
                guard back == payload else { throw Base58Check.DecodeError.badChecksum }
            }
        }
        // Derived from a known-good code rather than typed by hand: a literal
        // guessed "corrupt" string is quite likely to be a *valid* encoding of
        // something else, which is how this check first passed for the wrong
        // reason.
        check.throwsError("corrupted checksum is rejected") {
            let good = Base58Check.encode(Data("hello world".utf8))
            var chars = Array(good)
            chars[0] = chars[0] == "z" ? "y" : "z"
            _ = try Base58Check.decode(String(chars))
        }
    }

    static func crypto(_ check: Check) throws {
        check.section("crypto — vectors from Python")
        let bundle = try Fixture.load("crypto-vectors.json")

        if let x = bundle["x25519"]?.objectValue {
            let privA = Fixture.hex(x["private_a_hex"])
            let pubB = Fixture.hex(x["public_b_hex"])
            check.noThrow("x25519 shared secret matches") {
                let key = try PTBCrypto.EphemeralKeyPair(rawPrivateKey: privA)
                check.equal("public_a", key.publicKeyData.ptbHex,
                            x["public_a_hex"]?.stringValue ?? "")
                let secret = try PTBCrypto.sharedSecret(privateKey: key.privateKey,
                                                        peerPublicKey: pubB)
                check.equal("shared", secret.ptbHex, x["shared_hex"]?.stringValue ?? "")
            }
        }

        if let hkdfCases = bundle["hkdf"]?.arrayValue {
            for (i, item) in hkdfCases.enumerated() {
                let okm = PTBCrypto.hkdf(secret: Fixture.hex(item["secret_hex"]),
                                         salt: Fixture.hex(item["salt_hex"]),
                                         info: Data((item["info"]?.stringValue ?? "").utf8),
                                         outputBytes: Int(item["length"]?.intValue ?? 32))
                check.equal("hkdf[\(i)]", okm.ptbHex, item["okm_hex"]?.stringValue ?? "")
            }
        }

        if let sk = bundle["session_keys"]?.objectValue,
           let x = bundle["x25519"]?.objectValue {
            let keys = PTBCrypto.sessionKeys(
                sharedSecret: Fixture.hex(x["shared_hex"]),
                sessionID: UUID(uuidString: sk["session_id"]?.stringValue ?? "") ?? UUID(),
                inviteSecret: Fixture.hex(sk["invite_secret_hex"]),
                purpose: sk["purpose"]?.stringValue ?? "trade",
                protocolVersion: Int(sk["protocol_version"]?.intValue ?? 1))
            check.equal("session key i→r", keys.initiatorToResponder.ptbHex,
                        sk["initiator_to_responder_hex"]?.stringValue ?? "")
            check.equal("session key r→i", keys.responderToInitiator.ptbHex,
                        sk["responder_to_initiator_hex"]?.stringValue ?? "")
        }

        if let nonces = bundle["nonce"]?.arrayValue {
            for item in nonces {
                let seq = UInt64(bitPattern: item["sequence"]?.intValue ?? 0)
                check.equal("nonce(\(seq))", PTBCrypto.nonce(sequence: seq).ptbHex,
                            item["nonce_hex"]?.stringValue ?? "")
            }
        }

        if let aead = bundle["aead"]?.objectValue {
            let key = Fixture.hex(aead["key_hex"])
            let seq = UInt64(bitPattern: aead["sequence"]?.intValue ?? 0)
            let aad = Data((aead["aad_utf8"]?.stringValue ?? "").utf8)
            let plaintext = Data((aead["plaintext_utf8"]?.stringValue ?? "").utf8)
            let want = aead["ciphertext_hex"]?.stringValue ?? ""
            check.noThrow("aead seal matches Python byte for byte") {
                let sealed = try PTBCrypto.seal(plaintext: plaintext, key: key,
                                                sequence: seq, aad: aad)
                check.equal("ciphertext", sealed.ptbHex, want)
            }
            check.noThrow("aead opens Python's ciphertext") {
                let opened = try PTBCrypto.open(ciphertext: Fixture.hex(aead["ciphertext_hex"]),
                                                key: key, sequence: seq, aad: aad)
                check.equal("plaintext", String(decoding: opened, as: UTF8.self),
                            aead["plaintext_utf8"]?.stringValue ?? "")
            }
            check.throwsError("aead rejects a tampered AAD") {
                _ = try PTBCrypto.open(ciphertext: Fixture.hex(aead["ciphertext_hex"]),
                                       key: key, sequence: seq, aad: Data("wrong".utf8))
            }
            check.throwsError("aead rejects a replayed sequence") {
                _ = try PTBCrypto.open(ciphertext: Fixture.hex(aead["ciphertext_hex"]),
                                       key: key, sequence: seq &+ 1, aad: aad)
            }
        }

        if let ed = bundle["ed25519"]?.objectValue {
            let message = Data((ed["message_utf8"]?.stringValue ?? "").utf8)
            // Signature *bytes* are not compared. RFC 8032 permits a hedged
            // (randomised) variant and CryptoKit uses it, so signing the same
            // message twice on this machine already differs. Cross-verification
            // is the property that has to hold, and it is checked below.
            check.noThrow("ed25519 derives the same public key from the seed") {
                let key = try PTBCrypto.DeviceIdentityKey(rawPrivateKey: Fixture.hex(ed["private_hex"]))
                check.equal("public", key.publicKeyData.ptbHex, ed["public_hex"]?.stringValue ?? "")
                let mine = try key.sign(message)
                check.expect("Swift's own signature verifies",
                             PTBCrypto.verify(signature: mine, message: message,
                                              publicKey: key.publicKeyData))
            }
            check.expect("ed25519 verifies Python's signature",
                         PTBCrypto.verify(signature: Fixture.hex(ed["signature_hex"]),
                                          message: message,
                                          publicKey: Fixture.hex(ed["public_hex"])))
            check.expect("ed25519 rejects a tampered message",
                         !PTBCrypto.verify(signature: Fixture.hex(ed["signature_hex"]),
                                           message: Data("tampered".utf8),
                                           publicKey: Fixture.hex(ed["public_hex"])))
        }
    }

    static func invites(_ check: Check) throws {
        check.section("invite codes — vectors from Python")
        guard let cases = try Fixture.load("invite-vectors.json")["cases"]?.arrayValue else {
            check.expect("cases present", false); return
        }
        for item in cases {
            let code = item["code"]?.stringValue ?? ""
            guard let fields = item["fields"]?.objectValue else { continue }
            check.noThrow("decode \(fields["kind"]?.intValue ?? 0)") {
                let payload = try InviteCode.decode(code)
                check.equal("sessionId", payload.sessionID.ptbString,
                            fields["sessionId"]?.stringValue ?? "")
                check.equal("hostPublicKey", payload.hostPublicKey.ptbHex,
                            fields["hostPublicKeyHex"]?.stringValue ?? "")
                check.equal("inviteSecret", payload.inviteSecret.ptbHex,
                            fields["inviteSecretHex"]?.stringValue ?? "")
                check.equal("endpoint", payload.endpoint, fields["endpoint"]?.stringValue ?? "")
                check.equal("expiresAt", Int64(payload.expiresAt.timeIntervalSince1970),
                            fields["expiresAt"]?.intValue ?? 0)
                check.equal("profileId", payload.profileID?.ptbString,
                            fields["profileId"]?.stringValue)
                // Re-encoding has to reproduce Python's exact code, which pins
                // the field layout as well as the values.
                check.equal("re-encode", try InviteCode.encode(payload), code)
            }
        }

        check.section("invite codes — rejection paths")
        let good = cases.first?["code"]?.stringValue ?? ""
        check.throwsError("a flipped character fails the checksum") {
            var chars = Array(good)
            // Skip the "PTB1-" prefix so the mutation lands in the payload.
            let index = chars.count - 3
            chars[index] = chars[index] == "a" ? "b" : "a"
            _ = try InviteCode.decode(String(chars))
        }
        check.throwsError("a foreign string is not an invite") {
            _ = try InviteCode.decode("https://calm-forest-1234.trycloudflare.com")
        }
        check.throwsError("the raw tunnel URL is not accepted as a code") {
            _ = try InviteCode.decode("PTB1-https://calm-forest-1234.trycloudflare.com")
        }
        check.expect("the code does not leak the endpoint as readable text",
                     !good.lowercased().contains("trycloudflare"))
    }
}
