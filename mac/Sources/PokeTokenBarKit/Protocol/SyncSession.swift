import Foundation

/// Drives one synchronisation from greeting to commit.
///
/// I/O-free like `TradeDriver`: frames in, frames out. The transport supplies
/// the bytes, whether that is a LAN socket or a Cloudflared tunnel — the
/// protocol does not know or care which, and neither does this driver.
///
/// ## Commit ordering
/// ```
/// exchange vectors → exchange events → reconcile independently
/// → compare state hashes → back up → write journal → READY
/// → persist merged state → COMMIT → COMMITTED → advance watermarks
/// ```
/// The backup and the journal both land before any state is replaced, so an
/// interruption anywhere leaves a recoverable position: either the journal is
/// absent and nothing was touched, or it is present and the merge can be
/// finished from the events it holds.
public final class SyncDriver {
    public let sessionID: UUID
    public let isHost: Bool
    public let profileID: UUID
    public let deviceID: UUID
    public let displayName: String
    public let platform: PortablePlatform

    public private(set) var ledger: EventLedger
    public private(set) var session: SyncProtocol.Session
    public private(set) var channel: SecureChannel?
    public private(set) var journal: SyncJournal?
    public private(set) var preview: SyncPreview?
    public private(set) var mergedState: CanonicalGameState?
    public private(set) var committed = false
    public private(set) var awaitingApproval = false
    public private(set) var lastError: String?
    public private(set) var peerVerified = false
    public private(set) var peerIdentityPublicKeyHex: String?

    private let identityKey: PTBCrypto.DeviceIdentityKey?
    /// deviceId → Ed25519 public key hex, for LAN peers already paired.
    private let trustedPeers: [UUID: String]
    private let requireTrustedPeer: Bool
    private let requireConfirmation: Bool
    private let autoApproveTrivial: Bool
    private let persistJournal: ((SyncJournal?) throws -> Void)?
    private let applyProjection: ((CanonicalGameState, EventLedger) throws -> Void)?
    private let clock: () -> Int64
    private let challenge: Data
    private var incoming: [SyncEvent] = []

    public static let clientHello = "SYNC_CLIENT_HELLO"

    public init(sessionID: UUID, isHost: Bool, profileID: UUID, deviceID: UUID,
                displayName: String, platform: PortablePlatform, ledger: EventLedger,
                identityKey: PTBCrypto.DeviceIdentityKey? = nil,
                trustedPeers: [UUID: String] = [:],
                requireTrustedPeer: Bool = false,
                requireConfirmation: Bool = false,
                autoApproveTrivial: Bool = false,
                persistJournal: ((SyncJournal?) throws -> Void)? = nil,
                applyProjection: ((CanonicalGameState, EventLedger) throws -> Void)? = nil,
                clock: @escaping () -> Int64 = { Int64(Date().timeIntervalSince1970 * 1000) }) {
        self.sessionID = sessionID
        self.isHost = isHost
        self.profileID = profileID
        self.deviceID = deviceID
        self.displayName = displayName
        self.platform = platform
        self.ledger = ledger
        self.identityKey = identityKey
        self.trustedPeers = trustedPeers
        self.requireTrustedPeer = requireTrustedPeer
        self.requireConfirmation = requireConfirmation
        self.autoApproveTrivial = autoApproveTrivial
        self.persistJournal = persistJournal
        self.applyProjection = applyProjection
        self.clock = clock
        self.challenge = PTBCrypto.randomBytes(32)
        self.session = SyncProtocol.Session(profileID: profileID, deviceID: deviceID,
                                            isHost: isHost)
    }

    /// Proof the joiner holds the remote-sync invite secret.
    public static func inviteProof(sessionID: UUID, clientPublicKey: Data,
                                   inviteSecret: Data) -> String {
        StableHash.taggedHex("ptb.sync-invite-proof.v1", .object([
            "sessionId": .string(sessionID.ptbString),
            "clientPublicKey": .string(clientPublicKey.ptbHex),
            "secret": .string(inviteSecret.ptbHex),
        ]))
    }

    /// The message a device signs to prove it still holds its identity key.
    ///
    /// This is what replaces the pairing code on every LAN sync after the first.
    /// The challenge is fresh each time, so a recorded signature cannot be
    /// replayed, and the pairing code itself is never stored or reused as a key.
    public static func challengeMessage(sessionID: UUID, challenge: Data) -> Data {
        var out = Data("ptb.sync-challenge.v1|".utf8)
        out.append(Data(sessionID.ptbString.utf8))
        out.append(Data("|".utf8))
        out.append(challenge)
        return out
    }

    // MARK: handshake

    public func startAsJoiner(hostPublicKey: Data, inviteSecret: Data) throws -> [Data] {
        let ephemeral = PTBCrypto.EphemeralKeyPair()
        let publicKey = ephemeral.publicKeyData
        let secret = try PTBCrypto.sharedSecret(privateKey: ephemeral.privateKey,
                                                peerPublicKey: hostPublicKey)
        let keys = PTBCrypto.sessionKeys(sharedSecret: secret, sessionID: sessionID,
                                         inviteSecret: inviteSecret, purpose: "sync",
                                         protocolVersion: SyncProtocol.version)
        let channel = SecureChannel(sessionID: sessionID, keys: keys, isInitiator: true)
        self.channel = channel

        let hello = try Wire.frame(CanonicalJSON.encode(.object([
            "protocolVersion": .int(SyncProtocol.version),
            "sessionId": .string(sessionID.ptbString),
            "type": .string(SyncDriver.clientHello),
            "clientPublicKey": .string(publicKey.ptbHex),
            "inviteProof": .string(SyncDriver.inviteProof(
                sessionID: sessionID, clientPublicKey: publicKey, inviteSecret: inviteSecret)),
        ])))
        return [hello, try send(.hello, helloPayload())]
    }

    public func acceptClientHello(frameBody: Data,
                                  hostPrivateKey: PTBCrypto.EphemeralKeyPair,
                                  inviteSecret: Data) throws {
        guard let root = try? CanonicalJSON.parse(frameBody), let dict = root.objectValue,
              dict["type"]?.stringValue == SyncDriver.clientHello else {
            throw Wire.WireError.malformed("expected a sync client hello")
        }
        let version = Int(dict["protocolVersion"]?.intValue ?? 0)
        guard version == SyncProtocol.version else {
            throw Wire.WireError.badProtocolVersion(found: version,
                                                    supported: SyncProtocol.version)
        }
        guard dict["sessionId"]?.stringValue == sessionID.ptbString else {
            throw Wire.WireError.wrongSession
        }
        guard let hex = dict["clientPublicKey"]?.stringValue,
              let publicKey = Data(ptbHex: hex), publicKey.count == PTBCrypto.keyBytes else {
            throw Wire.WireError.malformed("bad client public key")
        }
        let expected = SyncDriver.inviteProof(sessionID: sessionID,
                                              clientPublicKey: publicKey,
                                              inviteSecret: inviteSecret)
        guard PTBCrypto.constantTimeEquals(Data((dict["inviteProof"]?.stringValue ?? "").utf8),
                                           Data(expected.utf8)) else {
            throw Wire.WireError.malformed("invite proof does not match")
        }
        let secret = try PTBCrypto.sharedSecret(privateKey: hostPrivateKey.privateKey,
                                                peerPublicKey: publicKey)
        let keys = PTBCrypto.sessionKeys(sharedSecret: secret, sessionID: sessionID,
                                         inviteSecret: inviteSecret, purpose: "sync",
                                         protocolVersion: SyncProtocol.version)
        channel = SecureChannel(sessionID: sessionID, keys: keys, isInitiator: false)
    }

    private func helloPayload() -> CanonicalValue {
        var publicHex: String?
        var signatureHex: String?
        if let identityKey {
            publicHex = identityKey.publicKeyData.ptbHex
            let message = SyncDriver.challengeMessage(sessionID: sessionID, challenge: challenge)
            signatureHex = (try? identityKey.sign(message))?.ptbHex
        }
        return SyncProtocol.helloPayload(profileID: profileID, deviceID: deviceID,
                                         displayName: displayName, platform: platform,
                                         identityPublicKeyHex: publicHex,
                                         challengeHex: challenge.ptbHex,
                                         signatureHex: signatureHex)
    }

    // MARK: inbound

    @discardableResult
    public func handle(frameBody: Data) throws -> [Data] {
        guard let channel else { throw Wire.WireError.malformed("no secure channel") }
        let (rawType, payload) = try channel.open(frameBody: frameBody)
        guard let type = SyncProtocol.MessageType(rawValue: rawType) else {
            return [try send(.error, SyncProtocol.errorPayload(code: "unknown_type",
                                                               message: rawType))]
        }
        switch type {
        case .hello:
            try session.greet(payload)
            try verifyPeerIdentity(payload)
            return [try send(.helloAck, helloPayload()),
                    try send(.stateVector, SyncProtocol.stateVectorPayload(ledger.watermarks))]
        case .helloAck:
            try session.greet(payload)
            try verifyPeerIdentity(payload)
            return [try send(.stateVector, SyncProtocol.stateVectorPayload(ledger.watermarks))]
        case .stateVector:
            session.receiveVector(payload)
            let missing = ledger.events(missingFrom: session.peerWatermarks)
            session.eventsSent()
            return [try send(.events, SyncProtocol.eventsPayload(missing))]
        case .eventsRequest:
            let wanted = DeviceWatermarks(stored: payload["watermarks"] ?? .object([:]))
            return [try send(.events, SyncProtocol.eventsPayload(
                ledger.events(missingFrom: wanted)))]
        case .events:
            incoming = payload.list("events").compactMap(SyncEvent.init(stored:))
            session.eventsReceived()
            guard session.state == .eventsExchanged else { return [] }
            return try reconcile()
        case .reconcile:
            let hash = payload.str("stateHash")
            guard !hash.isEmpty else {
                return [try send(.error, SyncProtocol.errorPayload(
                    code: "bad_reconcile", message: "missing hash"))]
            }
            try session.peerReconciled(stateHash: hash)
            var out = [try send(.reconcileAck,
                                .object(["stateHash": .string(session.selfStateHash ?? "")]))]
            if session.state == .reconciled { out += try goReady() }
            return out
        case .reconcileAck:
            let hash = payload.str("stateHash")
            if !hash.isEmpty, session.peerStateHash == nil {
                try session.peerReconciled(stateHash: hash)
            }
            return session.state == .reconciled ? try goReady() : []
        case .ready:
            guard let journal, payload.str("stateHash") == journal.stateHash else {
                throw SyncProtocol.SyncError.malformed("The peer approved a different sync preview.")
            }
            session.readyPeer()
            return session.state == .ready ? try commit() : []
        case .commit:
            guard session.selfReady, session.peerReady,
                  payload.str("stateHash") == session.selfStateHash else {
                throw SyncProtocol.SyncError.malformed("Both devices must approve the same preview first.")
            }
            return try commit()
        case .committed:
            session.markCommitted()
            return []
        case .ping:
            return [try send(.pong, .object([:]))]
        case .pong:
            return []
        case .error:
            lastError = payload.strOrNil("message") ?? "sync error"
            return []
        }
    }

    /// For a peer we have paired with, the signature is not optional.
    ///
    /// Discovery on a LAN says a device *exists*; it says nothing about whether
    /// it is allowed. A known device that cannot sign the challenge is refused,
    /// which is what makes revocation mean something.
    private func verifyPeerIdentity(_ payload: CanonicalValue) throws {
        guard let peerDevice = payload.uuidOrNil("deviceId") else {
            throw SyncProtocol.SyncError.malformed("peer did not identify its device")
        }
        guard peerDevice != deviceID else {
            throw SyncProtocol.SyncError.malformed("Sync requires two different device identities.")
        }
        let publicHex = payload.strOrNil("identityPublicKeyHex")
        if let publicHex, Data(ptbHex: publicHex)?.count == PTBCrypto.keyBytes {
            peerIdentityPublicKeyHex = publicHex
        }
        guard let expectedKey = trustedPeers[peerDevice] else {
            if requireTrustedPeer {
                throw SyncProtocol.SyncError.identityUnproven(deviceID: peerDevice)
            }
            return
        }
        guard let publicHex, publicHex == expectedKey,
              let signatureHex = payload.strOrNil("signatureHex"),
              let challengeHex = payload.strOrNil("challengeHex"),
              let signature = Data(ptbHex: signatureHex),
              let peerChallenge = Data(ptbHex: challengeHex),
              let publicKey = Data(ptbHex: publicHex) else {
            throw SyncProtocol.SyncError.identityUnproven(deviceID: peerDevice)
        }
        let message = SyncDriver.challengeMessage(sessionID: sessionID, challenge: peerChallenge)
        guard PTBCrypto.verify(signature: signature, message: message, publicKey: publicKey) else {
            throw SyncProtocol.SyncError.identityUnproven(deviceID: peerDevice)
        }
        peerVerified = true
    }

    // MARK: reconcile & commit

    /// Merge, derive, and announce the resulting hash.
    ///
    /// The state before the merge is kept so the preview can describe the
    /// difference rather than just the destination.
    private func reconcile() throws -> [Data] {
        let before = Reconciler.reconcile(ledger: ledger, profileID: profileID).state
        let outgoing = ledger.events(missingFrom: session.peerWatermarks).count
        let added = try ledger.insert(contentsOf: incoming)
        let result = Reconciler.reconcile(ledger: ledger, profileID: profileID)
        mergedState = result.state
        preview = buildPreview(before: before, after: result.state,
                               incoming: added, outgoing: outgoing)
        try session.reconciled(stateHash: result.state.stateHash)
        return [try send(.reconcile, SyncProtocol.reconcilePayload(
            stateHash: result.state.stateHash, eventCount: ledger.events.count))]
    }

    private func buildPreview(before: CanonicalGameState, after: CanonicalGameState,
                              incoming: Int, outgoing: Int) -> SyncPreview {
        var preview = SyncPreview()
        preview.incomingEventCount = incoming
        preview.outgoingEventCount = outgoing
        preview.peerDisplayName = session.peerDisplayName
        preview.progressionGained = after.wallet.earned - before.wallet.earned
        let beforeIDs = Set(before.collection.keys)
        let afterIDs = Set(after.collection.keys)
        preview.pokemonGained = afterIDs.subtracting(beforeIDs).count
        preview.pokemonRemoved = beforeIDs.subtracting(afterIDs).count
        preview.tradesGained = Set(after.trades.keys).subtracting(before.trades.keys).count
        preview.currencyDelta = after.wallet.spendable - before.wallet.spendable
        preview.recoveryXP = after.pendingRecoveryXP
        preview.notes = after.notes
        return preview
    }

    /// Write the journal, then say we are ready.
    ///
    /// Order matters: announcing readiness before the journal exists would let
    /// the peer commit against a promise this device could not keep after a
    /// crash.
    private func goReady() throws -> [Data] {
        guard journal == nil else { return [] }
        let needsConfirmation = requireConfirmation && !(
            autoApproveTrivial && preview?.isTrivial == true)
        journal = SyncJournal(sessionID: sessionID, profileID: profileID,
                              peerDeviceID: session.peerDeviceID,
                              stateHash: session.selfStateHash ?? "",
                              mergedEvents: ledger.ordered,
                              peerWatermarks: session.peerWatermarks,
                              stage: needsConfirmation ? .preview : .ready,
                              updatedAtMs: clock())
        try persistJournal?(journal)
        if needsConfirmation {
            awaitingApproval = true
            return []
        }
        return try announceReady()
    }

    /// User accepted the concrete preview. No peer can commit until both sides
    /// have independently reached this call.
    @discardableResult
    public func approve() throws -> [Data] {
        guard journal != nil else {
            throw SyncProtocol.SyncError.malformed("there is no sync preview to approve")
        }
        guard !session.selfReady else { return [] }
        awaitingApproval = false
        return try announceReady()
    }

    /// Authenticated heartbeat used while either device reviews the preview.
    public func keepalive() throws -> [Data] {
        [try send(.ping, .object([:]))]
    }

    private func announceReady() throws -> [Data] {
        journal?.stage = .ready
        journal?.updatedAtMs = clock()
        try persistJournal?(journal)
        session.readySelf()
        var out = [try send(.ready, .object(["stateHash": .string(journal?.stateHash ?? "")]))]
        if session.state == .ready { out += try commit() }
        return out
    }

    private func commit() throws -> [Data] {
        guard !committed else { return [] }
        guard let mergedState else {
            throw SyncProtocol.SyncError.malformed("sync reached commit without a merged state")
        }
        // Only a journal persisted after both approvals can safely be
        // replayed after interruption. A local READY alone is insufficient.
        journal?.stage = .committed
        journal?.updatedAtMs = clock()
        try persistJournal?(journal)
        try applyProjection?(mergedState, ledger)
        committed = true
        // Watermarks only advance once the merge is durable; acknowledging
        // events that were not persisted is how a device silently loses them.
        ledger.mergeWatermarks(session.peerWatermarks)
        session.markCommitted()
        try persistJournal?(nil)
        return [try send(.commit, .object(["stateHash": .string(session.selfStateHash ?? "")])),
                try send(.committed, .object([:]))]
    }

    private func send(_ type: SyncProtocol.MessageType, _ payload: CanonicalValue) throws -> Data {
        guard let channel else { throw Wire.WireError.malformed("no secure channel") }
        return try channel.seal(type: type.rawValue, payload: payload)
    }
}
