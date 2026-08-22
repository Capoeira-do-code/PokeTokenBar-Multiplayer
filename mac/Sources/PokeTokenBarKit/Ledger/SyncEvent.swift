import Foundation

/// What a device did, recorded so other devices can replay it.
///
/// Two rules shape this type.
///
/// **Ordering is causal, not chronological.** `(deviceId, deviceSequence)` is
/// the ordering that means anything; `timestampMs` is for showing the user and
/// is never consulted to decide what happened first. Two machines' clocks
/// disagree routinely, and a laptop with a wrong date must not be able to
/// rewrite another device's history by claiming an earlier time.
///
/// **Random outcomes are recorded, never re-rolled.** A `pokemonHatched` event
/// carries the species, path, shininess, nature and rarity that were actually
/// rolled. A peer replaying it copies that result. If each device rolled its own
/// dice from the same event, the same hatch would produce a different Pokemon on
/// every machine and no two peers would ever agree on a state hash.
public enum SyncEventType: String, Sendable, Equatable, CaseIterable {
    case usageAccrued = "USAGE_ACCRUED"
    /// Old usage events folded into one total once every known device has them.
    case usageCompacted = "USAGE_COMPACTED"

    case pokemonHatched = "POKEMON_HATCHED"
    case pokemonEvolved = "POKEMON_EVOLVED"
    case pokemonGraduated = "POKEMON_GRADUATED"
    case pokemonProgressed = "POKEMON_PROGRESSED"
    case pokemonDiscarded = "POKEMON_DISCARDED"

    case shopPurchased = "SHOP_PURCHASED"
    case shopPurchaseReverted = "SHOP_PURCHASE_REVERTED"
    case itemUsed = "ITEM_USED"
    case itemGranted = "ITEM_GRANTED"

    case pokemonPinned = "POKEMON_PINNED"

    case tradePrepared = "TRADE_PREPARED"
    case tradeCommitted = "TRADE_COMMITTED"

    case currencyAdjustment = "CURRENCY_ADJUSTMENT"
    case progressionRecovery = "PROGRESSION_RECOVERY"

    case devicePaired = "DEVICE_PAIRED"
    case deviceRevoked = "DEVICE_REVOKED"
}

/// One immutable entry in the append-only ledger.
public struct SyncEvent: Equatable, Sendable, Identifiable {
    public var eventID: UUID
    public var profileID: UUID
    public var deviceID: UUID
    /// Monotonic per device, starting at 1. Gaps mean events are missing.
    public var deviceSequence: UInt64
    /// Display only. Never used for ordering — see the type comment.
    public var timestampMs: Int64
    public var type: SyncEventType
    public var payload: CanonicalValue

    public var id: UUID { eventID }

    public init(profileID: UUID, deviceID: UUID, deviceSequence: UInt64,
                timestampMs: Int64, type: SyncEventType, payload: CanonicalValue) {
        self.eventID = SyncEvent.derivedID(deviceID: deviceID, sequence: deviceSequence)
        self.profileID = profileID
        self.deviceID = deviceID
        self.deviceSequence = deviceSequence
        self.timestampMs = timestampMs
        self.type = type
        self.payload = payload
    }

    /// The id is *derived* from `(deviceId, sequence)` rather than random.
    ///
    /// That makes idempotent application free: the same slot delivered twice
    /// carries the same id, so a set keyed by id de-duplicates without any
    /// content comparison. It also makes a forged replacement detectable —
    /// `contentHash` differs while the id does not, which `EventLedger.insert`
    /// reports as a conflict instead of silently accepting either version.
    public static func derivedID(deviceID: UUID, sequence: UInt64) -> UUID {
        DerivedUUID.derive(namespace: "ptb.event.v1",
                           name: "\(deviceID.ptbString):\(sequence)")
    }

    /// Hashed form. Everything that defines the event's effect is in here.
    public var canonical: CanonicalValue {
        .object([
            "eventId": .string(eventID.ptbString),
            "profileId": .string(profileID.ptbString),
            "deviceId": .string(deviceID.ptbString),
            "deviceSequence": .int(Int64(deviceSequence)),
            "timestampMs": .int(timestampMs),
            "type": .string(type.rawValue),
            "payload": payload,
        ])
    }

    public var contentHash: String {
        StableHash.taggedHex("ptb.event.v1", canonical)
    }

    public init?(stored value: CanonicalValue) {
        guard let profile = value.uuidOrNil("profileId"),
              let device = value.uuidOrNil("deviceId"),
              let type = SyncEventType(rawValue: value.str("type")) else { return nil }
        let sequence = UInt64(max(0, value.int64OrNil("deviceSequence") ?? 0))
        self.profileID = profile
        self.deviceID = device
        self.deviceSequence = sequence
        self.timestampMs = value.int64OrNil("timestampMs") ?? 0
        self.type = type
        self.payload = value["payload"] ?? .object([:])
        // Recomputed rather than trusted: a stored id that disagrees with its
        // slot is corruption, and recomputing makes the invariant hold by
        // construction instead of by hope.
        self.eventID = SyncEvent.derivedID(deviceID: device, sequence: sequence)
    }

    /// Total order used for folding and for hashing.
    ///
    /// `(deviceId, deviceSequence)` — deterministic, and it respects each
    /// device's own ordering. It does **not** claim to know cross-device
    /// causality; where that matters (a committed trade versus a stale purchase)
    /// `Reconciler` decides by domain rule rather than by position in this list.
    public static func canonicalOrder(_ a: SyncEvent, _ b: SyncEvent) -> Bool {
        if a.deviceID != b.deviceID {
            return a.deviceID.ptbString < b.deviceID.ptbString
        }
        return a.deviceSequence < b.deviceSequence
    }
}

/// How far along each device this profile has caught up.
///
/// The vector is what turns "sync" into a small request: a peer sends its
/// watermarks, and the other side replies with exactly the events past them
/// rather than the whole history.
public struct DeviceWatermarks: Equatable, Sendable {
    public private(set) var sequences: [UUID: UInt64]

    public init(_ sequences: [UUID: UInt64] = [:]) { self.sequences = sequences }

    public subscript(device: UUID) -> UInt64 {
        get { sequences[device] ?? 0 }
        set { sequences[device] = max(sequences[device] ?? 0, newValue) }
    }

    public mutating func observe(_ event: SyncEvent) {
        self[event.deviceID] = event.deviceSequence
    }

    /// Element-wise maximum. Watermarks only ever move forward, so merging two
    /// views of the world can never lose ground.
    public func merged(with other: DeviceWatermarks) -> DeviceWatermarks {
        var out = sequences
        for (device, seq) in other.sequences {
            out[device] = max(out[device] ?? 0, seq)
        }
        return DeviceWatermarks(out)
    }

    /// True if this vector already covers the event.
    public func covers(_ event: SyncEvent) -> Bool {
        self[event.deviceID] >= event.deviceSequence
    }

    public var canonical: CanonicalValue {
        .object(Dictionary(uniqueKeysWithValues: sequences.map {
            ($0.key.ptbString, CanonicalValue.int(Int64($0.value)))
        }))
    }

    public init(stored value: CanonicalValue) {
        var out: [UUID: UInt64] = [:]
        for (key, v) in value.objectValue ?? [:] {
            guard let id = UUID(uuidString: key), let seq = v.intValue, seq >= 0 else { continue }
            out[id] = UInt64(seq)
        }
        sequences = out
    }

    public var devices: [UUID] { Array(sequences.keys) }
}
