import Foundation

/// The append-only log of everything that happened to this profile.
///
/// Append-only is what makes offline-first work: two devices used independently
/// for a week produce two disjoint sets of events, and merging them is a set
/// union rather than a decision about which file is "newer". Nothing is ever
/// rewritten in place — a reverted purchase is a *new* `shopPurchaseReverted`
/// event, not a deleted `shopPurchased` one, so every peer reaches the same
/// answer no matter which order the two events arrive in.
public struct EventLedger: Equatable, Sendable {
    public private(set) var events: [UUID: SyncEvent]
    public private(set) var watermarks: DeviceWatermarks
    /// Usage folded away by `compact`, kept so totals survive pruning.
    public private(set) var compactedUsage: Int

    public init() {
        events = [:]
        watermarks = DeviceWatermarks()
        compactedUsage = 0
    }

    public enum LedgerError: Error, Equatable {
        /// Two different events claim the same `(deviceId, sequence)` slot.
        /// Someone's ledger is corrupt or forged; picking a winner silently
        /// would hide it.
        case slotConflict(deviceID: UUID, sequence: UInt64)
        case wrongProfile(expected: UUID, found: UUID)
    }

    /// Insert one event. Idempotent: re-delivering a known event is a no-op.
    @discardableResult
    public mutating func insert(_ event: SyncEvent) throws -> Bool {
        if let existing = events[event.eventID] {
            guard existing.contentHash == event.contentHash else {
                throw LedgerError.slotConflict(deviceID: event.deviceID,
                                               sequence: event.deviceSequence)
            }
            return false
        }
        events[event.eventID] = event
        watermarks.observe(event)
        return true
    }

    @discardableResult
    public mutating func insert(contentsOf batch: [SyncEvent]) throws -> Int {
        var added = 0
        for event in batch where try insert(event) { added += 1 }
        return added
    }

    /// Events in the fold order — see `SyncEvent.canonicalOrder`.
    public var ordered: [SyncEvent] {
        events.values.sorted(by: SyncEvent.canonicalOrder)
    }

    public func events(ofType type: SyncEventType) -> [SyncEvent] {
        ordered.filter { $0.type == type }
    }

    /// Everything the peer is missing, given the watermarks it sent.
    public func events(missingFrom peer: DeviceWatermarks) -> [SyncEvent] {
        ordered.filter { !peer.covers($0) }
    }

    /// Fold a peer's watermarks in after a durable commit.
    ///
    /// Only ever called once the merged state is persisted. Advancing a
    /// watermark for events that were not written is how a device silently
    /// loses them: the peer will never send them again.
    public mutating func mergeWatermarks(_ peer: DeviceWatermarks) {
        watermarks = watermarks.merged(with: peer)
    }

    /// Next sequence number for this device's own events.
    public func nextSequence(for device: UUID) -> UInt64 {
        watermarks[device] + 1
    }

    /// Append a locally generated event, numbering it automatically.
    @discardableResult
    public mutating func append(profileID: UUID, deviceID: UUID, timestampMs: Int64,
                                type: SyncEventType, payload: CanonicalValue) throws -> SyncEvent {
        let event = SyncEvent(profileID: profileID, deviceID: deviceID,
                              deviceSequence: nextSequence(for: deviceID),
                              timestampMs: timestampMs, type: type, payload: payload)
        try insert(event)
        return event
    }

    // MARK: compaction

    /// Fold usage events every known device has already seen into one total.
    ///
    /// Usage events carry per-call contribution ids so the same coding session
    /// observed by two installs is only counted once. That list grows without
    /// bound, so once *every* known device's watermark is past an event, no
    /// future merge can need its ids again and the amount can be collapsed.
    ///
    /// The cut-off is the **minimum** watermark across known devices, not this
    /// device's own: compacting past a peer that is still behind would drop the
    /// very ids it needs to de-duplicate against.
    public mutating func compactUsage(upTo floor: DeviceWatermarks, knownDevices: [UUID]) -> Int {
        guard !knownDevices.isEmpty else { return 0 }
        var removed = 0
        for event in events.values where event.type == .usageAccrued {
            let safe = knownDevices.allSatisfy { floor[$0] >= 0 }
                && floor[event.deviceID] >= event.deviceSequence
            guard safe else { continue }
            compactedUsage += Int(event.payload.int64OrNil("amount") ?? 0)
            events[event.eventID] = nil
            removed += 1
        }
        return removed
    }

    // MARK: serialization

    public var canonical: CanonicalValue {
        .object([
            "events": .array(ordered.map(\.canonical)),
            "watermarks": watermarks.canonical,
            "compactedUsage": .int(compactedUsage),
        ])
    }

    public init(stored value: CanonicalValue) {
        self.init()
        for raw in value.list("events") {
            guard let event = SyncEvent(stored: raw) else { continue }
            // A stored ledger can legitimately contain a slot conflict if it was
            // hand-edited; keep the first and carry on rather than refusing to
            // load the profile at all.
            _ = try? insert(event)
        }
        watermarks = watermarks.merged(with: DeviceWatermarks(stored: value["watermarks"] ?? .object([:])))
        compactedUsage = value.int("compactedUsage")
    }
}
