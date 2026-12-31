import Foundation

/// Drives one trade from handshake to commit.
///
/// Deliberately I/O-free: `start` and `handle` take and return *frames*, so the
/// whole protocol — including every disconnect, duplicate and restart case — can
/// be exercised without a socket. `TradeTransport` supplies the bytes.
///
/// Frames out, bodies in. The transport owns `Wire.nextFrame`, which keeps this
/// type from caring whether the bytes arrived in one read or five.
///
/// The Python counterpart is `poketokenbar/interop/trade_session.py`, and
/// `tools/cross_trade.py` runs the two against each other over a real socket.
public final class TradeDriver {
    public let sessionID: UUID
    public let isHost: Bool
    public let trainerID: UUID
    public let displayName: String
    public let platform: PortablePlatform

    public private(set) var ledger: TradeLedger
    public private(set) var session: TradeProtocol.Session
    public private(set) var channel: SecureChannel?
    public private(set) var peerDisplayName = ""
    public private(set) var peerPlatform = ""
    public private(set) var peerCollection: [TradePokemon] = []
    public private(set) var peerSpendableTokens = 0
    public private(set) var peerInventory = PortableInventory()
    public private(set) var peerSupportsItems = false
    public private(set) var selfOffer = TradeProtocol.Offer()
    public private(set) var peerOffer = TradeProtocol.Offer()
    /// Whether the peer has stated an offer at all. Distinct from "the offer is
    /// non-empty": giving a Pokemon away for nothing is a legal trade, and a
    /// caller waiting for the peer to declare must not hang on it.
    public private(set) var peerOfferSeen = false
    public private(set) var applied: TradeLedger.AppliedTrade?
    public private(set) var lastError: String?

    private var ownedPokemon: [UUID: TradePokemon]
    private var walletSpendable: Int
    private var ownedItems: PortableInventory
    private let clock: () -> Int64
    private let applyProjection: ((TradeLedger.AppliedTrade) throws -> Void)?
    /// Product persistence hook. The core remains I/O-free by default, while
    /// the apps can durably record reservations/certificates before frames
    /// announcing those transitions leave the process.
    private let persistLedger: ((TradeLedger) throws -> Void)?
    private let validateLiveOffer: ((TradeProtocol.Offer) throws -> Void)?
    private var collectionSent = false

    public init(sessionID: UUID, isHost: Bool, trainerID: UUID, displayName: String,
                platform: PortablePlatform, ledger: TradeLedger,
                ownedPokemon: [UUID: TradePokemon], walletSpendable: Int,
                ownedItems: PortableInventory = PortableInventory(),
                clock: @escaping () -> Int64 = { Int64(Date().timeIntervalSince1970 * 1000) },
                validateLiveOffer: ((TradeProtocol.Offer) throws -> Void)? = nil,
                persistLedger: ((TradeLedger) throws -> Void)? = nil,
                applyProjection: ((TradeLedger.AppliedTrade) throws -> Void)? = nil) {
        self.sessionID = sessionID
        self.isHost = isHost
        self.trainerID = trainerID
        self.displayName = displayName
        self.platform = platform
        self.ledger = ledger
        self.ownedPokemon = ownedPokemon
        self.walletSpendable = walletSpendable
        self.ownedItems = ownedItems
        self.clock = clock
        self.validateLiveOffer = validateLiveOffer
        self.persistLedger = persistLedger
        self.applyProjection = applyProjection
        self.session = TradeProtocol.Session(selfTrainer: trainerID, isHost: isHost)
    }

    static let clientHello = "CLIENT_HELLO"

    /// Proof the joiner holds the invite secret.
    ///
    /// A hash, not a signature: there is no long-lived key here, and the secret
    /// is a shared bearer credential. Compared in constant time by the host.
    public static func inviteProof(sessionID: UUID, clientPublicKey: Data,
                                   inviteSecret: Data) -> String {
        StableHash.taggedHex("ptb.trade-invite-proof.v1", .object([
            "sessionId": .string(sessionID.ptbString),
            "clientPublicKey": .string(clientPublicKey.ptbHex),
            "secret": .string(inviteSecret.ptbHex),
        ]))
    }

    // MARK: handshake

    /// Open the connection: plaintext key exchange, then an encrypted HELLO.
    public func startAsJoiner(hostPublicKey: Data, inviteSecret: Data) throws -> [Data] {
        let ephemeral = PTBCrypto.EphemeralKeyPair()
        let publicKey = ephemeral.publicKeyData
        let secret = try PTBCrypto.sharedSecret(privateKey: ephemeral.privateKey,
                                                peerPublicKey: hostPublicKey)
        let keys = PTBCrypto.sessionKeys(sharedSecret: secret, sessionID: sessionID,
                                         inviteSecret: inviteSecret, purpose: "trade",
                                         protocolVersion: TradeProtocol.version)
        let channel = SecureChannel(sessionID: sessionID, keys: keys, isInitiator: true)
        self.channel = channel

        let hello = try Wire.frame(CanonicalJSON.encode(.object([
            "protocolVersion": .int(TradeProtocol.version),
            "sessionId": .string(sessionID.ptbString),
            "type": .string(TradeDriver.clientHello),
            "clientPublicKey": .string(publicKey.ptbHex),
            "inviteProof": .string(TradeDriver.inviteProof(
                sessionID: sessionID, clientPublicKey: publicKey, inviteSecret: inviteSecret)),
        ])))
        let encrypted = try channel.seal(
            type: TradeProtocol.MessageType.hello.rawValue,
            payload: TradeProtocol.helloPayload(trainerID: trainerID,
                                                displayName: displayName, platform: platform))
        return [hello, encrypted]
    }

    /// Host side of the handshake. Throws if the peer cannot prove the invite.
    public func acceptClientHello(frameBody: Data,
                                  hostPrivateKey: PTBCrypto.EphemeralKeyPair,
                                  inviteSecret: Data) throws {
        guard let root = try? CanonicalJSON.parse(frameBody), let dict = root.objectValue else {
            throw Wire.WireError.malformed("client hello is not canonical JSON")
        }
        guard dict["type"]?.stringValue == TradeDriver.clientHello else {
            throw Wire.WireError.malformed("expected a client hello")
        }
        let version = Int(dict["protocolVersion"]?.intValue ?? 0)
        guard version == TradeProtocol.version else {
            throw Wire.WireError.badProtocolVersion(found: version,
                                                    supported: TradeProtocol.version)
        }
        guard dict["sessionId"]?.stringValue == sessionID.ptbString else {
            throw Wire.WireError.wrongSession
        }
        guard let hex = dict["clientPublicKey"]?.stringValue,
              let publicKey = Data(ptbHex: hex), publicKey.count == PTBCrypto.keyBytes else {
            throw Wire.WireError.malformed("bad client public key")
        }
        let expected = TradeDriver.inviteProof(sessionID: sessionID,
                                               clientPublicKey: publicKey,
                                               inviteSecret: inviteSecret)
        let offered = dict["inviteProof"]?.stringValue ?? ""
        guard PTBCrypto.constantTimeEquals(Data(offered.utf8), Data(expected.utf8)) else {
            throw Wire.WireError.malformed("invite proof does not match")
        }

        let secret = try PTBCrypto.sharedSecret(privateKey: hostPrivateKey.privateKey,
                                                peerPublicKey: publicKey)
        let keys = PTBCrypto.sessionKeys(sharedSecret: secret, sessionID: sessionID,
                                         inviteSecret: inviteSecret, purpose: "trade",
                                         protocolVersion: TradeProtocol.version)
        // The host is the responder; key direction follows from that, not from
        // who happens to speak first.
        channel = SecureChannel(sessionID: sessionID, keys: keys, isInitiator: false)
    }

    // MARK: offers

    /// Change what this side is putting up, and tell the peer.
    ///
    /// Updates *this* side's session too, not just the peer's. Without that the
    /// stored proposal keeps the previous offer, so a later LOCK or certificate
    /// is checked against a version of the trade that no longer exists — and
    /// editing your own offer would not clear your own lock.
    @discardableResult
    public func setOffer(pokemon: [UUID], tokens: Int,
                         items: PortableInventory = PortableInventory()) throws -> [Data] {
        selfOffer = TradeProtocol.Offer(pokemon: pokemon, tokens: tokens, items: items)
        session.updateProposal(currentProposal())
        return [try send(.proposalUpdate, .object(["offer": selfOffer.canonical]))]
    }

    @discardableResult
    public func lock() throws -> [Data] {
        session.lockSelf()
        return [try send(.lock, .object(["proposalHash": .string(currentProposal().proposalHash)]))]
    }

    @discardableResult
    public func unlock() throws -> [Data] {
        session.unlockSelf()
        return [try send(.unlock, .object([:]))]
    }

    /// Confirm, and if the peer already has, begin the two-phase commit.
    @discardableResult
    public func confirm() throws -> [Data] {
        try session.confirmSelf()
        var out = [try send(.confirm, .object(["proposalHash": .string(currentProposal().proposalHash)]))]
        if session.bothConfirmed { out += try beginPrepare() }
        return out
    }

    /// Authenticated heartbeat used while either trainer is reviewing an offer.
    public func keepalive() throws -> [Data] {
        [try send(.ping, .object([:]))]
    }

    @discardableResult
    public func abortTrade(reason: String) throws -> [Data] {
        let frames = [try send(.abort, .object(["reason": .string(reason)]))]
        try releaseUncommitted()
        session.abort()
        return frames
    }

    // MARK: inbound

    @discardableResult
    public func handle(frameBody: Data) throws -> [Data] {
        guard let channel else { throw Wire.WireError.malformed("no secure channel") }
        let (rawType, payload) = try channel.open(frameBody: frameBody)
        guard let type = TradeProtocol.MessageType(rawValue: rawType) else {
            return [try send(.error, TradeProtocol.errorPayload(code: "unknown_type",
                                                                message: rawType))]
        }
        switch type {
        case .hello:
            try absorbPeer(payload)
            var out = [try send(.helloAck, TradeProtocol.helloPayload(
                trainerID: trainerID, displayName: displayName, platform: platform))]
            out += try sendCollection()
            return out
        case .helloAck:
            try absorbPeer(payload)
            return try sendCollection()
        case .collection:
            peerCollection = payload.list("pokemon").compactMap(TradePokemon.init(stored:))
            peerSpendableTokens = payload.int("spendableTokens")
            peerSupportsItems = payload.bool("supportsItemTrade")
            peerInventory = PortableInventory(stored: payload["inventory"] ?? .object([:]))
            session.collectionsExchanged()
            session.updateProposal(currentProposal())
            return []
        case .proposal, .proposalUpdate:
            peerOffer = TradeProtocol.Offer(stored: payload["offer"] ?? .object([:]))
            peerOfferSeen = true
            session.updateProposal(currentProposal())
            return []
        case .lock:
            guard payload.str("proposalHash") == currentProposal().proposalHash else {
                // The peer locked a version of the offer this side never saw.
                return [try send(.error, TradeProtocol.errorPayload(
                    code: "proposal_mismatch",
                    message: "the offers changed; please review again"))]
            }
            session.lockPeer()
            return []
        case .unlock:
            session.unlockPeer()
            return []
        case .confirm:
            guard payload.str("proposalHash") == currentProposal().proposalHash else {
                return [try send(.error, TradeProtocol.errorPayload(
                    code: "proposal_mismatch",
                    message: "the offers changed; please review again"))]
            }
            try session.confirmPeer()
            if session.bothConfirmed && session.selfNonceHex == nil && session.selfConfirmed {
                return try beginPrepare()
            }
            return []
        case .prepare:
            return []
        case .prepared:
            let nonce = payload.str("nonce")
            guard !nonce.isEmpty else {
                return [try send(.error, TradeProtocol.errorPayload(
                    code: "bad_prepared", message: "missing nonce"))]
            }
            session.peerPrepared(nonceHex: nonce)
            // By convention the host mints the certificate; one author avoids
            // two certificates racing for the same trade.
            if isHost, session.selfNonceHex != nil,
               let certificate = session.makeCertificate() {
                try ledger.recordCertificate(certificate, nowMs: clock())
                try persistLedger?(ledger)
                var out = [try send(.commitCertificate, certificate.canonical)]
                out += try applyNow()
                return out
            }
            return []
        case .commitCertificate:
            guard let certificate = TradeProtocol.CommitCertificate(stored: payload) else {
                return [try send(.error, TradeProtocol.errorPayload(
                    code: "bad_certificate", message: "unreadable"))]
            }
            try session.adoptCertificate(certificate)
            // Persist *before* applying. This is the commit point.
            try ledger.recordCertificate(certificate, nowMs: clock())
            try persistLedger?(ledger)
            return try applyNow()
        case .apply:
            return try applyNow()
        case .committed:
            session.markCommitted()
            return []
        case .abort:
            lastError = payload.strOrNil("reason") ?? "the other trainer cancelled"
            try releaseUncommitted()
            session.abort()
            return []
        case .error:
            lastError = payload.strOrNil("message") ?? "protocol error"
            return []
        case .ping:
            return [try send(.pong, .object([:]))]
        case .pong:
            return []
        }
    }

    // MARK: two-phase commit

    /// Reserve, journal, then announce readiness with a fresh nonce.
    private func beginPrepare() throws -> [Data] {
        let proposal = currentProposal()
        let wanted = Set(proposal.counterOffer(for: trainerID).pokemon)
        let incoming = peerCollection.filter { wanted.contains($0.id) }
        guard Set(incoming.map(\.id)) == wanted, incoming.count == wanted.count,
              wanted.isDisjoint(with: ownedPokemon.keys) else {
            throw TradeProtocol.ProtocolError.peerRejected("The offered collection changed. Reconnect and review it.")
        }
        try validateLiveOffer?(selfOffer)
        _ = try ledger.reserve(tradeID: proposal.tradeID, proposal: proposal,
                               selfTrainer: trainerID,
                               peerTrainer: session.peerTrainer ?? trainerID,
                               peerDisplayName: peerDisplayName,
                               ownedPokemon: Set(ownedPokemon.keys),
                               walletSpendable: walletSpendable,
                               ownedItems: ownedItems,
                               incomingPokemon: incoming, nowMs: clock())
        let nonce = TradeProtocol.newNonceHex()
        session.beginPrepare(nonceHex: nonce)
        try ledger.markPrepared(tradeID: proposal.tradeID, nonceHex: nonce, nowMs: clock())
        try persistLedger?(ledger)
        return [try send(.prepare, .object(["proposalHash": .string(proposal.proposalHash)])),
                try send(.prepared, .object(["nonce": .string(nonce)]))]
    }

    private func applyNow() throws -> [Data] {
        let proposal = currentProposal()
        guard let result = try ledger.apply(tradeID: proposal.tradeID, nowMs: clock(),
                                            project: applyProjection) else {
            return []               // already done; a replay changes nothing
        }
        applied = result
        try persistLedger?(ledger)
        session.markCommitted()
        return [try send(.committed, .object(["tradeId": .string(proposal.tradeID.ptbString)]))]
    }

    /// Disconnecting before PREPARED/commit must not leave the live shop
    /// locked until restart. A certified transaction must still be replayed.
    public func releaseUncommitted() throws {
        guard let proposal = session.proposal, let journal = ledger.journals[proposal.tradeID],
              journal.stage == .reserved || journal.stage == .prepared else { return }
        try ledger.abort(tradeID: proposal.tradeID, nowMs: clock())
        try persistLedger?(ledger)
    }

    // MARK: helpers

    private func absorbPeer(_ payload: CanonicalValue) throws {
        guard let trainer = payload.uuidOrNil("trainerId") else {
            throw Wire.WireError.malformed("The other trainer did not provide an identity.")
        }
        guard trainer != trainerID else {
            throw TradeProtocol.ProtocolError.peerRejected(
                "These devices share a trainer. Use Devices & Sync instead.")
        }
        session.connected(peerTrainer: trainer)
        peerDisplayName = payload.str("displayName")
        peerPlatform = payload.str("platform")
    }

    private func sendCollection() throws -> [Data] {
        guard !collectionSent else { return [] }
        collectionSent = true
        let reserved = ledger.reservedPokemon
        let tradeable = ownedPokemon.values.filter { !reserved.contains($0.id) }
        return [try send(.collection, TradeProtocol.collectionPayload(
            tradeable,
            spendableTokens: ledger.availableTokens(walletSpendable: walletSpendable),
            inventory: ledger.availableItems(ownedItems: ownedItems)))]
    }

    public func currentProposal() -> TradeProtocol.Proposal {
        TradeProtocol.Proposal(tradeID: sessionID, selfTrainer: trainerID, selfOffer: selfOffer,
                               peerTrainer: session.peerTrainer ?? trainerID, peerOffer: peerOffer)
    }

    private func send(_ type: TradeProtocol.MessageType, _ payload: CanonicalValue) throws -> Data {
        guard let channel else { throw Wire.WireError.malformed("no secure channel") }
        return try channel.seal(type: type.rawValue, payload: payload)
    }
}
