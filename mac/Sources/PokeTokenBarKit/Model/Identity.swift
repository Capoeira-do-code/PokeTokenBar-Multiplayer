import Foundation

/// Who you are, and which machine you are on.
///
/// Three separate ideas, deliberately not collapsed into one:
///
/// - **profileId** — the PokeTokenBar profile. Shared by every paired device,
///   and carried by a portable save so importing on a new machine continues the
///   same profile rather than starting a second one.
/// - **deviceId** — one installation. A save copied to another machine keeps the
///   profile and gets a *fresh* device id; cloning one would make two machines
///   claim the same slot in every watermark vector and quietly lose events.
/// - **trainerId** — the identity shown to the other party in a trade, so trade
///   history can say who a Pokemon came from without exposing a device.
///
/// All three are random. None is derived from an email address, hostname, OS
/// username or IP: those identify the *person* to anyone the code is shared
/// with, and the game needs none of that to work.
public struct PortableIdentity: Equatable, Sendable {
    public var profileID: UUID
    public var deviceID: UUID
    public var trainerID: UUID
    /// Optional, user-chosen. Never auto-filled from the OS account name — a
    /// trade invite would otherwise leak whatever the machine happens to be
    /// called.
    public var displayName: String?
    public var platform: PortablePlatform

    public init(profileID: UUID, deviceID: UUID, trainerID: UUID,
                displayName: String? = nil, platform: PortablePlatform) {
        self.profileID = profileID
        self.deviceID = deviceID
        self.trainerID = trainerID
        self.displayName = displayName
        self.platform = platform
    }

    public static func fresh(platform: PortablePlatform, displayName: String? = nil) -> PortableIdentity {
        PortableIdentity(profileID: UUID(), deviceID: UUID(), trainerID: UUID(),
                         displayName: displayName, platform: platform)
    }

    /// Adopt a profile from an imported save while staying a distinct device.
    ///
    /// This is the rule that keeps import and sync from colliding: the history,
    /// trades and Pokemon UUIDs come across intact, but the machine that
    /// received them is a new participant in the ledger and says so.
    public func adoptingProfile(from imported: PortableIdentity) -> PortableIdentity {
        PortableIdentity(profileID: imported.profileID,
                         deviceID: deviceID,
                         trainerID: imported.trainerID,
                         displayName: displayName,
                         platform: platform)
    }

    public var canonical: CanonicalValue {
        .object([
            "profileId": .string(profileID.ptbString),
            "deviceId": .string(deviceID.ptbString),
            "trainerId": .string(trainerID.ptbString),
            "displayName": displayName.map { CanonicalValue.string($0) } ?? .null,
            "platform": .string(platform.rawValue),
        ])
    }

    public init?(stored value: CanonicalValue) {
        guard let profile = value.uuidOrNil("profileId"),
              let device = value.uuidOrNil("deviceId") else { return nil }
        profileID = profile
        deviceID = device
        trainerID = value.uuidOrNil("trainerId") ?? profile
        displayName = value.strOrNil("displayName")
        platform = PortablePlatform(rawValue: value.str("platform")) ?? .macOS
    }
}

/// A device this profile knows about.
///
/// `trustedLocal` is what lets LAN sync skip the pairing code on every run after
/// the first. Revoking clears it (and the key) but keeps the row: the events
/// that device already contributed stay valid, and deleting it would strand
/// their watermark.
public struct PortableDeviceRecord: Equatable, Sendable {
    public var deviceID: UUID
    public var displayName: String
    public var platform: PortablePlatform
    /// Ed25519 public key. `nil` once revoked.
    public var identityPublicKeyHex: String?
    public var pairedAtMs: Int64?
    public var lastSyncMs: Int64?
    public var trustedLocal: Bool
    public var revoked: Bool

    public init(deviceID: UUID, displayName: String, platform: PortablePlatform,
                identityPublicKeyHex: String? = nil, pairedAtMs: Int64? = nil,
                lastSyncMs: Int64? = nil, trustedLocal: Bool = false, revoked: Bool = false) {
        self.deviceID = deviceID
        self.displayName = displayName
        self.platform = platform
        self.identityPublicKeyHex = identityPublicKeyHex
        self.pairedAtMs = pairedAtMs
        self.lastSyncMs = lastSyncMs
        self.trustedLocal = trustedLocal
        self.revoked = revoked
    }

    public var canonical: CanonicalValue {
        .object([
            "deviceId": .string(deviceID.ptbString),
            "displayName": .string(displayName),
            "platform": .string(platform.rawValue),
            "identityPublicKeyHex": identityPublicKeyHex.map { CanonicalValue.string($0) } ?? .null,
            "pairedAtMs": pairedAtMs.map { CanonicalValue.int($0) } ?? .null,
            "lastSyncMs": lastSyncMs.map { CanonicalValue.int($0) } ?? .null,
            "trustedLocal": .bool(trustedLocal),
            "revoked": .bool(revoked),
        ])
    }

    public init?(stored value: CanonicalValue) {
        guard let id = value.uuidOrNil("deviceId") else { return nil }
        deviceID = id
        displayName = value.str("displayName")
        platform = PortablePlatform(rawValue: value.str("platform")) ?? .macOS
        identityPublicKeyHex = value.strOrNil("identityPublicKeyHex")
        pairedAtMs = value.int64OrNil("pairedAtMs")
        lastSyncMs = value.int64OrNil("lastSyncMs")
        trustedLocal = value.bool("trustedLocal")
        revoked = value.bool("revoked")
    }

    /// Revocation is not deletion. Future authorisation goes away; the record
    /// and everything it already contributed stay.
    public func revoking() -> PortableDeviceRecord {
        var copy = self
        copy.trustedLocal = false
        copy.revoked = true
        copy.identityPublicKeyHex = nil
        return copy
    }
}
