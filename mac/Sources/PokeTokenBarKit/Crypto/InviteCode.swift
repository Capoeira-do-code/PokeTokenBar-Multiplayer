import Foundation

/// Opaque, one-time invite codes for trades and remote syncs.
///
/// The tunnel URL is never shown to the user. Two reasons: a
/// `*.trycloudflare.com` address pasted into a chat is a bearer credential that
/// outlives the conversation, and showing it invites people to hand round the
/// URL instead of the code, which skips the invite secret that actually
/// authenticates the peer.
///
/// The code carries the endpoint *inside* a checksummed binary payload. That is
/// encoding, not encryption, and this comment says so plainly: secrecy comes
/// from the 128-bit invite secret and the one-time semantics the host enforces,
/// not from the wrapper.
///
/// Layout (all integers big-endian):
/// ```
///   0        protocol version
///   1        kind (1 = trade, 2 = sync)
///   2..17    session id (16, raw UUID)
///   18..49   host ephemeral X25519 public key (32)
///   50..65   invite secret (16 = 128 bits)
///   66..73   expiry, Unix seconds (8, signed)
///   74       endpoint length L
///   75..74+L endpoint, UTF-8
///   +16      profile id, raw UUID, sync codes only (kind == 2)
/// ```
/// then Base58Check over the whole thing.
public enum InviteCode {
    public static let protocolVersion = 1
    /// Roughly ten minutes, per the protocol docs. Long enough to paste into a
    /// chat window and short enough that a leaked code is not a standing
    /// invitation.
    public static let defaultTTL: TimeInterval = 600
    public static let maxEndpointBytes = 255
    static let minimumBytes = 75

    public enum Kind: Int, Sendable, Equatable {
        case trade = 1
        case sync = 2

        public var prefix: String {
            switch self {
            case .trade: return "PTB1"
            case .sync: return "PTBSYNC1"
            }
        }
    }

    public enum InviteError: Error, Equatable {
        case notAnInviteCode
        case badChecksum
        case truncated
        case prefixPayloadMismatch
        case badHostKey
        case weakSecret
        case endpointTooLong
        case missingProfileID
        case expired
    }

    public struct Payload: Equatable, Sendable {
        public var kind: Kind
        public var protocolVersion: Int
        public var sessionID: UUID
        public var hostPublicKey: Data
        public var inviteSecret: Data
        public var expiresAt: Date
        public var endpoint: String
        /// Sync codes carry the profile so the joiner can refuse a merge between
        /// two genuinely different profiles before any state moves.
        public var profileID: UUID?

        public init(kind: Kind, protocolVersion: Int = InviteCode.protocolVersion,
                    sessionID: UUID, hostPublicKey: Data, inviteSecret: Data,
                    expiresAt: Date, endpoint: String, profileID: UUID? = nil) {
            self.kind = kind
            self.protocolVersion = protocolVersion
            self.sessionID = sessionID
            self.hostPublicKey = hostPublicKey
            self.inviteSecret = inviteSecret
            self.expiresAt = expiresAt
            self.endpoint = endpoint
            self.profileID = profileID
        }

        public func isExpired(now: Date = Date()) -> Bool { now > expiresAt }
    }

    // MARK: encode

    public static func encode(_ payload: Payload) throws -> String {
        guard payload.hostPublicKey.count == PTBCrypto.keyBytes else { throw InviteError.badHostKey }
        guard payload.inviteSecret.count >= PTBCrypto.inviteSecretBytes else { throw InviteError.weakSecret }
        let endpoint = Data(payload.endpoint.utf8)
        guard endpoint.count <= maxEndpointBytes else { throw InviteError.endpointTooLong }

        var body = Data()
        body.append(UInt8(payload.protocolVersion & 0xFF))
        body.append(UInt8(payload.kind.rawValue & 0xFF))
        body.append(contentsOf: payload.sessionID.ptbBytes)
        body.append(payload.hostPublicKey)
        body.append(payload.inviteSecret.prefix(PTBCrypto.inviteSecretBytes))
        let seconds = Int64(payload.expiresAt.timeIntervalSince1970.rounded())
        withUnsafeBytes(of: seconds.bigEndian) { body.append(contentsOf: $0) }
        body.append(UInt8(endpoint.count))
        body.append(endpoint)
        if payload.kind == .sync {
            guard let profile = payload.profileID else { throw InviteError.missingProfileID }
            body.append(contentsOf: profile.ptbBytes)
        }

        return Base58Check.group(Base58Check.encode(body), prefix: payload.kind.prefix)
    }

    // MARK: decode

    public static func decode(_ code: String) throws -> Payload {
        let text = code.trimmingCharacters(in: .whitespacesAndNewlines)
        var kind: Kind?
        var grouped = ""
        // Longer prefix first: "PTBSYNC1" would never match once "PTB1" has been
        // tried against it.
        for candidate in [Kind.sync, Kind.trade] {
            if let body = Base58Check.ungroup(text, prefix: candidate.prefix) {
                kind = candidate
                grouped = body
                break
            }
        }
        guard let kind else { throw InviteError.notAnInviteCode }

        let raw: Data
        do {
            raw = try Base58Check.decode(grouped)
        } catch Base58Check.DecodeError.badChecksum {
            throw InviteError.badChecksum
        } catch {
            throw InviteError.notAnInviteCode
        }

        guard raw.count >= minimumBytes else { throw InviteError.truncated }
        let bytes = [UInt8](raw)
        let version = Int(bytes[0])
        guard Int(bytes[1]) == kind.rawValue else { throw InviteError.prefixPayloadMismatch }
        let sessionID = uuid(from: Array(bytes[2..<18]))
        let hostKey = Data(bytes[18..<50])
        let secret = Data(bytes[50..<66])
        var seconds: Int64 = 0
        for byte in bytes[66..<74] { seconds = (seconds << 8) | Int64(byte) }
        let length = Int(bytes[74])
        let end = 75 + length
        guard bytes.count >= end else { throw InviteError.truncated }
        let endpoint = String(decoding: bytes[75..<end], as: UTF8.self)

        var profileID: UUID?
        if kind == .sync {
            guard bytes.count >= end + 16 else { throw InviteError.missingProfileID }
            profileID = uuid(from: Array(bytes[end..<(end + 16)]))
        }

        return Payload(kind: kind, protocolVersion: version, sessionID: sessionID,
                       hostPublicKey: hostKey, inviteSecret: secret,
                       expiresAt: Date(timeIntervalSince1970: TimeInterval(seconds)),
                       endpoint: endpoint, profileID: profileID)
    }

    public static func newSecret() -> Data {
        PTBCrypto.randomBytes(PTBCrypto.inviteSecretBytes)
    }

    public static func defaultExpiry(now: Date = Date()) -> Date {
        now.addingTimeInterval(defaultTTL)
    }

    private static func uuid(from bytes: [UInt8]) -> UUID {
        UUID(uuid: (bytes[0], bytes[1], bytes[2], bytes[3],
                    bytes[4], bytes[5], bytes[6], bytes[7],
                    bytes[8], bytes[9], bytes[10], bytes[11],
                    bytes[12], bytes[13], bytes[14], bytes[15]))
    }
}
