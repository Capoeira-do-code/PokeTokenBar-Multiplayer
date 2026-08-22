import Foundation

/// The synchronisation wire protocol and its state machine.
///
/// Documented in full in `docs/sync-protocol-v1.md`.
///
/// This is not "copy the newer save over the older one". Two installations can
/// each be used for a week; both hold real progress, and picking a winner throws
/// half of it away. Instead each side sends what the other is missing, both
/// reconcile the merged ledger *independently*, and both compute a `stateHash`.
/// Only if the two hashes match does either commit.
///
/// That last step is the safety net for the whole design. If the two
/// implementations ever disagree about a conflict rule, the hashes diverge and
/// the sync aborts with both states intact — which is recoverable — rather than
/// writing two different "merged" states to two machines, which is not.
public enum SyncProtocol {
    public static let version = 1

    public enum MessageType: String, Sendable, CaseIterable {
        case hello = "SYNC_HELLO"
        case helloAck = "SYNC_HELLO_ACK"
        case stateVector = "SYNC_STATE_VECTOR"
        case eventsRequest = "SYNC_EVENTS_REQUEST"
        case events = "SYNC_EVENTS"
        case reconcile = "SYNC_RECONCILE"
        case reconcileAck = "SYNC_RECONCILE_ACK"
        case ready = "SYNC_READY"
        case commit = "SYNC_COMMIT"
        case committed = "SYNC_COMMITTED"
        case ping = "PING"
        case pong = "PONG"
        case error = "ERROR"
    }

    public enum State: String, Sendable, Equatable {
        case idle
        case greeted
        case vectorsExchanged
        case eventsExchanged
        case reconciled
        case ready
        case committed
        case aborted
    }

    public enum SyncError: Error, Equatable {
        /// The peer belongs to a different profile. Never merged silently: two
        /// profiles have unrelated Pokemon UUIDs, unrelated wallets and
        /// unrelated trade histories, and combining them would invent ownership
        /// that never existed on either side.
        case profileMismatch(local: UUID, peer: UUID)
        /// Both sides reconciled the same events into different states. Aborts
        /// with both states untouched — a mismatch means one implementation has
        /// a bug, and guessing which would corrupt the good one.
        case stateHashMismatch(local: String, peer: String)
        case identityUnproven(deviceID: UUID)
        case malformed(String)
    }

    // MARK: payloads

    /// Who is calling.
    ///
    /// The signature fields are used by trusted LAN sync, where each peer proves
    /// it still holds the Ed25519 key it was paired with. Remote (Cloudflared)
    /// sync leaves them empty: there the invite secret is the authentication,
    /// and it is deliberately one-time.
    public static func helloPayload(profileID: UUID, deviceID: UUID, displayName: String,
                                    platform: PortablePlatform,
                                    identityPublicKeyHex: String? = nil,
                                    challengeHex: String? = nil,
                                    signatureHex: String? = nil) -> CanonicalValue {
        .object([
            "protocolVersion": .int(version),
            "profileId": .string(profileID.ptbString),
            "deviceId": .string(deviceID.ptbString),
            "displayName": .string(displayName),
            "platform": .string(platform.rawValue),
            "identityPublicKeyHex": identityPublicKeyHex.map { CanonicalValue.string($0) } ?? .null,
            "challengeHex": challengeHex.map { CanonicalValue.string($0) } ?? .null,
            "signatureHex": signatureHex.map { CanonicalValue.string($0) } ?? .null,
        ])
    }

    public static func stateVectorPayload(_ watermarks: DeviceWatermarks) -> CanonicalValue {
        .object(["watermarks": watermarks.canonical])
    }

    public static func eventsPayload(_ events: [SyncEvent]) -> CanonicalValue {
        .object(["events": .array(events.map(\.canonical))])
    }

    public static func reconcilePayload(stateHash: String, eventCount: Int) -> CanonicalValue {
        .object(["stateHash": .string(stateHash), "eventCount": .int(eventCount)])
    }

    public static func errorPayload(code: String, message: String) -> CanonicalValue {
        .object(["code": .string(code), "message": .string(message)])
    }

    // MARK: session

    public struct Session: Sendable {
        public private(set) var state: State = .idle
        public let profileID: UUID
        public let deviceID: UUID
        public let isHost: Bool
        public private(set) var peerDeviceID: UUID?
        public private(set) var peerDisplayName = ""
        public private(set) var peerPlatform = ""
        public private(set) var peerWatermarks = DeviceWatermarks()
        public private(set) var selfStateHash: String?
        public private(set) var peerStateHash: String?
        public private(set) var selfReady = false
        public private(set) var peerReady = false
        public private(set) var peerEventsReceived = false
        public private(set) var selfEventsSent = false

        public init(profileID: UUID, deviceID: UUID, isHost: Bool) {
            self.profileID = profileID
            self.deviceID = deviceID
            self.isHost = isHost
        }

        /// Record the peer, refusing a different profile outright.
        public mutating func greet(_ payload: CanonicalValue) throws {
            guard let peerProfile = payload.uuidOrNil("profileId") else {
                throw SyncError.malformed("peer did not identify its profile")
            }
            guard peerProfile == profileID else {
                throw SyncError.profileMismatch(local: profileID, peer: peerProfile)
            }
            peerDeviceID = payload.uuidOrNil("deviceId")
            peerDisplayName = payload.str("displayName")
            peerPlatform = payload.str("platform")
            state = .greeted
        }

        public mutating func receiveVector(_ payload: CanonicalValue) {
            peerWatermarks = DeviceWatermarks(stored: payload["watermarks"] ?? .object([:]))
            state = .vectorsExchanged
        }

        public mutating func eventsReceived() {
            peerEventsReceived = true
            if selfEventsSent { state = .eventsExchanged }
        }

        public mutating func eventsSent() {
            selfEventsSent = true
            if peerEventsReceived { state = .eventsExchanged }
        }

        public mutating func reconciled(stateHash: String) throws {
            selfStateHash = stateHash
            if peerStateHash != nil { try compare() }
        }

        public mutating func peerReconciled(stateHash: String) throws {
            peerStateHash = stateHash
            if selfStateHash != nil { try compare() }
        }

        private mutating func compare() throws {
            guard selfStateHash == peerStateHash else {
                state = .aborted
                throw SyncError.stateHashMismatch(local: selfStateHash ?? "",
                                                  peer: peerStateHash ?? "")
            }
            state = .reconciled
        }

        public mutating func readySelf() {
            selfReady = true
            if peerReady { state = .ready }
        }

        public mutating func readyPeer() {
            peerReady = true
            if selfReady { state = .ready }
        }

        public mutating func markCommitted() { state = .committed }
        public mutating func abort() { state = .aborted }
    }
}

/// Crash safety for the commit half of a sync.
///
/// Written once both sides agree on the state hash and before the reconciled
/// state is persisted. A restart that finds a journal knows the merge was agreed
/// and can finish it; one that finds none knows nothing was applied.
///
/// The merged *event set* is stored rather than the derived state: events are
/// the source of truth, and re-deriving from them on resume cannot drift from
/// what the peer computed.
public struct SyncJournal: Equatable, Sendable {
    public enum Stage: String, Sendable, Equatable { case preview, ready, committed }

    public var sessionID: UUID
    public var profileID: UUID
    public var peerDeviceID: UUID?
    public var stateHash: String
    public var mergedEvents: [SyncEvent]
    public var peerWatermarks: DeviceWatermarks
    public var stage: Stage
    public var backupPath: String?
    public var updatedAtMs: Int64

    public init(sessionID: UUID, profileID: UUID, peerDeviceID: UUID?, stateHash: String,
                mergedEvents: [SyncEvent], peerWatermarks: DeviceWatermarks,
                stage: Stage = .ready, backupPath: String? = nil, updatedAtMs: Int64) {
        self.sessionID = sessionID
        self.profileID = profileID
        self.peerDeviceID = peerDeviceID
        self.stateHash = stateHash
        self.mergedEvents = mergedEvents
        self.peerWatermarks = peerWatermarks
        self.stage = stage
        self.backupPath = backupPath
        self.updatedAtMs = updatedAtMs
    }

    public var canonical: CanonicalValue {
        .object([
            "sessionId": .string(sessionID.ptbString),
            "profileId": .string(profileID.ptbString),
            "peerDeviceId": peerDeviceID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "stateHash": .string(stateHash),
            "mergedEvents": .array(mergedEvents.map(\.canonical)),
            "peerWatermarks": peerWatermarks.canonical,
            "stage": .string(stage.rawValue),
            "backupPath": backupPath.map { CanonicalValue.string($0) } ?? .null,
            "updatedAtMs": .int(updatedAtMs),
        ])
    }

    public init?(stored value: CanonicalValue) {
        guard let sessionID = value.uuidOrNil("sessionId"),
              let profileID = value.uuidOrNil("profileId") else { return nil }
        self.sessionID = sessionID
        self.profileID = profileID
        peerDeviceID = value.uuidOrNil("peerDeviceId")
        stateHash = value.str("stateHash")
        mergedEvents = value.list("mergedEvents").compactMap(SyncEvent.init(stored:))
        peerWatermarks = DeviceWatermarks(stored: value["peerWatermarks"] ?? .object([:]))
        stage = Stage(rawValue: value.str("stage")) ?? .ready
        backupPath = value.strOrNil("backupPath")
        updatedAtMs = value.int64OrNil("updatedAtMs") ?? 0
    }
}

/// What the merge is about to do, in terms a player can check.
///
/// Shown before anything is written when the reconciliation is non-trivial. A
/// sync that silently reverts a purchase or removes a Pokemon is
/// indistinguishable from a bug, so those outcomes get stated up front.
public struct SyncPreview: Equatable, Sendable {
    public var incomingEventCount = 0
    public var outgoingEventCount = 0
    public var peerDisplayName = ""
    public var progressionGained = 0
    public var pokemonGained = 0
    public var pokemonRemoved = 0
    public var tradesGained = 0
    public var currencyDelta = 0
    public var recoveryXP = 0
    public var notes: [ReconciliationNote] = []

    public init() {}

    /// True when nothing needs the user's attention.
    ///
    /// A routine catch-up can apply without a dialog; anything that removes a
    /// Pokemon, reverts a purchase or moves progression cannot.
    public var isTrivial: Bool {
        notes.isEmpty && pokemonRemoved == 0 && recoveryXP == 0
    }
}
