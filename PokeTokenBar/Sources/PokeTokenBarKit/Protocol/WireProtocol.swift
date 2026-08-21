import Foundation

/// The framing shared by the trade and sync protocols.
///
/// One frame is a 4-byte big-endian length followed by canonical JSON. Length
/// prefixing rather than newline delimiting because payloads carry arbitrary
/// UTF-8 (trainer names, Pokemon names) and a delimiter is one more thing to
/// escape correctly on two sides.
///
/// After the handshake every frame is:
/// ```
/// { "protocolVersion", "sessionId", "seq", "type", "ciphertext" }
/// ```
/// The four header fields are the AEAD's associated data, so a frame cannot be
/// replayed under a different type, sequence, session or protocol version — the
/// tag covers all of them even though only the payload is encrypted.
public enum Wire {
    public static let protocolVersion = 1

    /// 1 MiB. A collection message for a full Pokedex is tens of KB; the cap is
    /// there so a peer cannot make the other side allocate without bound before
    /// a single byte has been authenticated.
    public static let maxFrameBytes = 1024 * 1024

    /// Idle time before a keepalive goes out.
    public static let pingInterval: TimeInterval = 20
    /// Idle time before the session is considered dead.
    public static let timeout: TimeInterval = 90

    public enum WireError: Error, Equatable {
        case frameTooLarge(Int)
        case truncated
        case malformed(String)
        case badProtocolVersion(found: Int, supported: Int)
        case wrongSession
        case replayedSequence(expected: UInt64, found: UInt64)
        case decryptionFailed
        case unknownType(String)
    }

    // MARK: framing

    public static func frame(_ body: Data) throws -> Data {
        guard body.count <= maxFrameBytes else { throw WireError.frameTooLarge(body.count) }
        var out = Data()
        withUnsafeBytes(of: UInt32(body.count).bigEndian) { out.append(contentsOf: $0) }
        out.append(body)
        return out
    }

    /// Pull one complete frame off the front of a buffer.
    ///
    /// Returns `nil` when more bytes are needed, so a caller can feed it a
    /// growing buffer without tracking parse state itself.
    public static func nextFrame(from buffer: inout Data) throws -> Data? {
        guard buffer.count >= 4 else { return nil }
        let bytes = [UInt8](buffer.prefix(4))
        let length = (UInt32(bytes[0]) << 24) | (UInt32(bytes[1]) << 16)
            | (UInt32(bytes[2]) << 8) | UInt32(bytes[3])
        guard length <= UInt32(maxFrameBytes) else { throw WireError.frameTooLarge(Int(length)) }
        guard buffer.count >= 4 + Int(length) else { return nil }
        let body = Data(buffer.dropFirst(4).prefix(Int(length)))
        buffer = Data(buffer.dropFirst(4 + Int(length)))
        return body
    }

    // MARK: header

    /// The authenticated, unencrypted part of a frame.
    public struct Header: Equatable, Sendable {
        public var protocolVersion: Int
        public var sessionID: UUID
        public var sequence: UInt64
        public var type: String

        public init(protocolVersion: Int = Wire.protocolVersion, sessionID: UUID,
                    sequence: UInt64, type: String) {
            self.protocolVersion = protocolVersion
            self.sessionID = sessionID
            self.sequence = sequence
            self.type = type
        }

        public var canonical: CanonicalValue {
            .object([
                "protocolVersion": .int(protocolVersion),
                "sessionId": .string(sessionID.ptbString),
                "seq": .int(Int64(sequence)),
                "type": .string(type),
            ])
        }

        /// Exactly the bytes fed to the AEAD as associated data.
        public var aad: Data { CanonicalJSON.encode(canonical) }
    }
}

/// An authenticated, encrypted, replay-resistant message stream.
///
/// Cloudflare's TLS terminates at Cloudflare. That is fine for transport, but it
/// means the tunnel operator sits between the two trainers, so the payload is
/// encrypted end to end underneath it — the peers hold the only copy of the key,
/// derived from their own X25519 exchange plus the invite secret.
///
/// Each direction has its own key and its own counter, both starting at 1. A
/// receiver accepts only the next expected sequence: a replayed frame carries a
/// used number and a reordered one carries a gap, and both are refused before
/// the payload is even decrypted.
public final class SecureChannel {
    public let sessionID: UUID
    public let isInitiator: Bool
    private let sendKey: Data
    private let receiveKey: Data
    private var sendSequence: UInt64 = 0
    private var expectedReceiveSequence: UInt64 = 1

    public init(sessionID: UUID, keys: PTBCrypto.SessionKeys, isInitiator: Bool) {
        self.sessionID = sessionID
        self.isInitiator = isInitiator
        self.sendKey = keys.sendKey(isInitiator: isInitiator)
        self.receiveKey = keys.receiveKey(isInitiator: isInitiator)
    }

    public var nextSendSequence: UInt64 { sendSequence + 1 }

    /// Encrypt one message and return the framed bytes ready to write.
    public func seal(type: String, payload: CanonicalValue) throws -> Data {
        sendSequence += 1
        let header = Wire.Header(sessionID: sessionID, sequence: sendSequence, type: type)
        let plaintext = CanonicalJSON.encode(payload)
        guard plaintext.count <= Wire.maxFrameBytes else {
            throw Wire.WireError.frameTooLarge(plaintext.count)
        }
        let ciphertext = try PTBCrypto.seal(plaintext: plaintext, key: sendKey,
                                            sequence: sendSequence, aad: header.aad)
        var body = header.canonical.objectValue ?? [:]
        body["ciphertext"] = .string(ciphertext.ptbHex)
        return try Wire.frame(CanonicalJSON.encode(.object(body)))
    }

    /// Decrypt one frame body. The sequence must be exactly the next expected.
    public func open(frameBody: Data) throws -> (type: String, payload: CanonicalValue) {
        guard let root = try? CanonicalJSON.parse(frameBody), let dict = root.objectValue else {
            throw Wire.WireError.malformed("frame is not a canonical object")
        }
        let version = Int(dict["protocolVersion"]?.intValue ?? 0)
        guard version == Wire.protocolVersion else {
            throw Wire.WireError.badProtocolVersion(found: version, supported: Wire.protocolVersion)
        }
        guard dict["sessionId"]?.stringValue == sessionID.ptbString else {
            throw Wire.WireError.wrongSession
        }
        guard let rawSequence = dict["seq"]?.intValue, rawSequence >= 0 else {
            throw Wire.WireError.malformed("missing sequence")
        }
        let sequence = UInt64(rawSequence)
        guard sequence == expectedReceiveSequence else {
            throw Wire.WireError.replayedSequence(expected: expectedReceiveSequence, found: sequence)
        }
        guard let type = dict["type"]?.stringValue else {
            throw Wire.WireError.malformed("missing type")
        }
        guard let hex = dict["ciphertext"]?.stringValue, let ciphertext = Data(ptbHex: hex) else {
            throw Wire.WireError.malformed("missing ciphertext")
        }

        let header = Wire.Header(protocolVersion: version, sessionID: sessionID,
                                 sequence: sequence, type: type)
        let plaintext: Data
        do {
            plaintext = try PTBCrypto.open(ciphertext: ciphertext, key: receiveKey,
                                           sequence: sequence, aad: header.aad)
        } catch {
            throw Wire.WireError.decryptionFailed
        }
        guard let payload = try? CanonicalJSON.parse(plaintext) else {
            throw Wire.WireError.malformed("payload is not canonical JSON")
        }
        // Only advance once the frame has fully verified, so a rejected frame
        // does not consume the slot its retransmission needs.
        expectedReceiveSequence += 1
        return (type, payload)
    }
}
