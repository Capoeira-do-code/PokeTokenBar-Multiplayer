import Foundation
import CryptoKit

/// The primitive set shared by trading and syncing.
///
/// Nothing here is novel: X25519 for agreement, HKDF-SHA256 to turn a shared
/// secret into keys, ChaCha20-Poly1305 for the record layer, Ed25519 for the
/// persistent device identity. The value this file adds is *pinning the
/// framing* — nonce construction, key direction and the exact HKDF inputs —
/// because that is where two independent implementations drift apart, and the
/// Python side has to land on the same bytes.
public enum PTBCrypto {
    public static let keyBytes = 32
    public static let nonceBytes = 12
    public static let tagBytes = 16
    /// Bearer secrets in invite codes. 128 bits is the floor set by the
    /// protocol docs; anything shorter is guessable within an invite's lifetime.
    public static let inviteSecretBytes = 16

    // MARK: random

    public static func randomBytes(_ count: Int) -> Data {
        var data = Data(count: count)
        data.withUnsafeMutableBytes { buffer in
            guard let base = buffer.baseAddress else { return }
            // SecRandomCopyBytes without the Security import: /dev/urandom is
            // the same CSPRNG and keeps this file free of platform frameworks.
            arc4random_buf(base, count)
        }
        return data
    }

    // MARK: key agreement

    public struct EphemeralKeyPair: Sendable {
        public let privateKey: Curve25519.KeyAgreement.PrivateKey
        public var publicKeyData: Data { privateKey.publicKey.rawRepresentation }
        public init() { privateKey = Curve25519.KeyAgreement.PrivateKey() }
        public init(rawPrivateKey: Data) throws {
            privateKey = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: rawPrivateKey)
        }
    }

    public static func sharedSecret(privateKey: Curve25519.KeyAgreement.PrivateKey,
                                    peerPublicKey: Data) throws -> Data {
        let peer = try Curve25519.KeyAgreement.PublicKey(rawRepresentation: peerPublicKey)
        let secret = try privateKey.sharedSecretFromKeyAgreement(with: peer)
        return secret.withUnsafeBytes { Data($0) }
    }

    // MARK: KDF

    /// HKDF-SHA256. `salt` and `info` are passed through verbatim so the vectors
    /// in `fixtures/crypto-vectors.json` can pin the exact derivation.
    public static func hkdf(secret: Data, salt: Data, info: Data, outputBytes: Int) -> Data {
        let key = HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: secret),
                                         salt: salt,
                                         info: info,
                                         outputByteCount: outputBytes)
        return key.withUnsafeBytes { Data($0) }
    }

    /// Session keys for one encrypted channel.
    ///
    /// Two keys, not one: each direction gets its own so both peers can start
    /// their nonce counters at zero without ever colliding. A single shared key
    /// would need negotiated nonce ranges, which is a bug waiting to happen.
    public struct SessionKeys: Sendable, Equatable {
        public let initiatorToResponder: Data
        public let responderToInitiator: Data

        /// Key for the direction *this* peer sends on.
        public func sendKey(isInitiator: Bool) -> Data {
            isInitiator ? initiatorToResponder : responderToInitiator
        }
        /// Key for the direction this peer receives on.
        public func receiveKey(isInitiator: Bool) -> Data {
            isInitiator ? responderToInitiator : initiatorToResponder
        }
    }

    /// Derive both directional keys.
    ///
    /// The session id and the invite secret are folded into the salt rather than
    /// the IKM: binding the keys to *this* session means a shared secret
    /// recovered from one handshake cannot be replayed into another, and mixing
    /// in the invite secret means holding the tunnel URL alone is not enough to
    /// talk to the host.
    public static func sessionKeys(sharedSecret: Data,
                                   sessionID: UUID,
                                   inviteSecret: Data,
                                   purpose: String,
                                   protocolVersion: Int) -> SessionKeys {
        var salt = Data(sessionID.ptbBytes)
        salt.append(inviteSecret)
        let info = Data("poketokenbar/\(purpose)/v\(protocolVersion)".utf8)
        let okm = hkdf(secret: sharedSecret, salt: salt, info: info, outputBytes: 2 * keyBytes)
        return SessionKeys(initiatorToResponder: Data(okm.prefix(keyBytes)),
                           responderToInitiator: Data(okm.suffix(keyBytes)))
    }

    // MARK: AEAD

    public enum CryptoError: Error, Equatable {
        case badKeyLength
        case sealFailed
        case openFailed
        case messageTooLarge(Int)
    }

    /// Nonce from a counter: 4 zero bytes then the big-endian sequence.
    ///
    /// Deterministic rather than random because the sequence number is already
    /// on the wire for replay protection — deriving the nonce from it means a
    /// receiver can reject a repeat without keeping a nonce history.
    public static func nonce(sequence: UInt64) -> Data {
        var data = Data(repeating: 0, count: 4)
        withUnsafeBytes(of: sequence.bigEndian) { data.append(contentsOf: $0) }
        return data
    }

    public static func seal(plaintext: Data, key: Data, sequence: UInt64,
                            aad: Data) throws -> Data {
        guard key.count == keyBytes else { throw CryptoError.badKeyLength }
        let box = try ChaChaPoly.seal(plaintext,
                                      using: SymmetricKey(data: key),
                                      nonce: try ChaChaPoly.Nonce(data: nonce(sequence: sequence)),
                                      authenticating: aad)
        // ciphertext||tag only — the nonce is reconstructed from the sequence.
        return box.ciphertext + box.tag
    }

    public static func open(ciphertext: Data, key: Data, sequence: UInt64,
                            aad: Data) throws -> Data {
        guard key.count == keyBytes else { throw CryptoError.badKeyLength }
        guard ciphertext.count >= tagBytes else { throw CryptoError.openFailed }
        let body = Data(ciphertext.prefix(ciphertext.count - tagBytes))
        let tag = Data(ciphertext.suffix(tagBytes))
        do {
            let box = try ChaChaPoly.SealedBox(nonce: try ChaChaPoly.Nonce(data: nonce(sequence: sequence)),
                                               ciphertext: body,
                                               tag: tag)
            return try ChaChaPoly.open(box, using: SymmetricKey(data: key), authenticating: aad)
        } catch {
            throw CryptoError.openFailed
        }
    }

    // MARK: device identity

    /// Long-lived Ed25519 identity for a paired device.
    ///
    /// Separate from the ephemeral agreement keys on purpose: the identity is
    /// what a peer remembers across pairings, and it only ever signs. It is
    /// never used to encrypt, so compromising a session cannot forge one.
    public struct DeviceIdentityKey: Sendable {
        public let privateKey: Curve25519.Signing.PrivateKey
        public var publicKeyData: Data { privateKey.publicKey.rawRepresentation }
        public var privateKeyData: Data { privateKey.rawRepresentation }

        public init() { privateKey = Curve25519.Signing.PrivateKey() }
        public init(rawPrivateKey: Data) throws {
            privateKey = try Curve25519.Signing.PrivateKey(rawRepresentation: rawPrivateKey)
        }
        public func sign(_ message: Data) throws -> Data {
            try privateKey.signature(for: message)
        }
    }

    public static func verify(signature: Data, message: Data, publicKey: Data) -> Bool {
        guard let key = try? Curve25519.Signing.PublicKey(rawRepresentation: publicKey) else {
            return false
        }
        return key.isValidSignature(signature, for: message)
    }

    /// Constant-time equality for secrets. Comparing bearer tokens with `==`
    /// leaks their prefix length through timing.
    public static func constantTimeEquals(_ a: Data, _ b: Data) -> Bool {
        guard a.count == b.count else { return false }
        var diff: UInt8 = 0
        for i in 0..<a.count { diff |= a[i] ^ b[i] }
        return diff == 0
    }
}

public extension UUID {
    /// Raw 16 bytes, for hashing and key derivation where the text form's
    /// hyphens and case would be an extra thing to agree on.
    var ptbBytes: [UInt8] {
        let u = uuid
        return [u.0, u.1, u.2, u.3, u.4, u.5, u.6, u.7,
                u.8, u.9, u.10, u.11, u.12, u.13, u.14, u.15]
    }
}
