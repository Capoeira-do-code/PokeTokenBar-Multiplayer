import Foundation

/// The trade wire protocol and its state machine.
///
/// Documented in full in `docs/trade-protocol-v1.md`. The two properties worth
/// stating here, because everything else follows from them:
///
/// **The proposal hash is symmetric.** Parties are sorted by trainer id before
/// hashing, so both peers compute the same `proposalHash` for the same trade
/// regardless of who is hosting. If it depended on who spoke first, the two
/// sides would compare different hashes and no trade would ever commit.
///
/// **Nothing commits on one side's say-so.** Both peers must lock, both must
/// confirm, and both must reach PREPARED and contribute a random nonce before a
/// commit certificate exists. Any edit to either offer clears both locks and
/// both confirmations, so a trade can never be committed against an offer the
/// user has not seen in its final form.
public enum TradeProtocol {
    public static let version = 1

    public enum MessageType: String, Sendable, CaseIterable {
        case hello = "HELLO"
        case helloAck = "HELLO_ACK"
        case collection = "COLLECTION"
        case proposal = "PROPOSAL"
        case proposalUpdate = "PROPOSAL_UPDATE"
        case lock = "LOCK"
        case unlock = "UNLOCK"
        case confirm = "CONFIRM"
        case prepare = "PREPARE"
        case prepared = "PREPARED"
        case commitCertificate = "COMMIT_CERTIFICATE"
        case apply = "APPLY"
        case committed = "COMMITTED"
        case abort = "ABORT"
        case ping = "PING"
        case pong = "PONG"
        case error = "ERROR"
    }

    /// What one trainer is putting up.
    ///
    /// Every asset class may be empty, or the offer may combine Pokemon,
    /// game tokens and inventory items — every combination is just a value of
    /// this type, so none of them needs a special case.
    public struct Offer: Equatable, Sendable {
        public var pokemon: [UUID]
        public var tokens: Int
        public var items: PortableInventory

        public init(pokemon: [UUID] = [], tokens: Int = 0,
                    items: PortableInventory = PortableInventory()) {
            self.pokemon = pokemon
            self.tokens = max(0, tokens)
            self.items = items
        }

        public var isEmpty: Bool { pokemon.isEmpty && tokens == 0 && items.isEmpty }

        public var canonical: CanonicalValue {
            // Sorted so that re-ordering the UI list does not change the hash.
            var value: [String: CanonicalValue] = [
                "pokemon": .strings(pokemon.map(\.ptbString).sorted()),
                "tokens": .int(tokens),
            ]
            // Preserve the exact original v1 hash when no objects are offered,
            // so updated clients can still trade Pokemon/tokens with v1 peers.
            if !items.isEmpty { value["items"] = items.canonical }
            return .object(value)
        }

        public init(stored value: CanonicalValue) {
            pokemon = value.list("pokemon").compactMap { $0.stringValue.flatMap(UUID.init(uuidString:)) }
            tokens = max(0, value.int("tokens"))
            items = PortableInventory(stored: value["items"] ?? .object([:]))
        }
    }

    /// A complete trade, from both sides' point of view.
    public struct Proposal: Equatable, Sendable {
        public var tradeID: UUID
        public var partyA: UUID
        public var partyB: UUID
        public var offerA: Offer
        public var offerB: Offer

        /// Builds a proposal with the parties in canonical order.
        ///
        /// The caller passes "mine" and "theirs"; this sorts them by trainer id
        /// so both peers produce the same value and therefore the same hash.
        public init(tradeID: UUID, selfTrainer: UUID, selfOffer: Offer,
                    peerTrainer: UUID, peerOffer: Offer) {
            self.tradeID = tradeID
            if selfTrainer.ptbString <= peerTrainer.ptbString {
                partyA = selfTrainer; offerA = selfOffer
                partyB = peerTrainer; offerB = peerOffer
            } else {
                partyA = peerTrainer; offerA = peerOffer
                partyB = selfTrainer; offerB = selfOffer
            }
        }

        public init(tradeID: UUID, partyA: UUID, offerA: Offer, partyB: UUID, offerB: Offer) {
            self.tradeID = tradeID
            self.partyA = partyA
            self.offerA = offerA
            self.partyB = partyB
            self.offerB = offerB
        }

        public var canonical: CanonicalValue {
            .object([
                "tradeId": .string(tradeID.ptbString),
                "partyA": .string(partyA.ptbString),
                "partyB": .string(partyB.ptbString),
                "offerA": offerA.canonical,
                "offerB": offerB.canonical,
                "protocolVersion": .int(version),
            ])
        }

        public var proposalHash: String {
            StableHash.taggedHex("ptb.trade-proposal.v1", canonical)
        }

        public init?(stored value: CanonicalValue) {
            guard let tradeID = value.uuidOrNil("tradeId"),
                  let partyA = value.uuidOrNil("partyA"),
                  let partyB = value.uuidOrNil("partyB") else { return nil }
            self.tradeID = tradeID
            self.partyA = partyA
            self.partyB = partyB
            offerA = Offer(stored: value["offerA"] ?? .object([:]))
            offerB = Offer(stored: value["offerB"] ?? .object([:]))
        }

        public func offer(for trainer: UUID) -> Offer {
            trainer == partyA ? offerA : offerB
        }
        public func counterOffer(for trainer: UUID) -> Offer {
            trainer == partyA ? offerB : offerA
        }
    }

    /// Proof that both sides reached PREPARED.
    ///
    /// Each party contributes a random nonce that only it knows until it sends
    /// PREPARED. A certificate can therefore only be computed once *both* have
    /// committed to the trade — which is what makes it safe to treat the
    /// certificate's existence as "this trade is going to happen" and finish
    /// applying it after a crash.
    ///
    /// Deriving it from the session keys instead would not work: both peers can
    /// compute every session key, so such a token would prove nothing about the
    /// other side.
    public struct CommitCertificate: Equatable, Sendable {
        public var tradeID: UUID
        public var proposalHash: String
        public var partyA: UUID
        public var partyB: UUID
        public var nonceAHex: String
        public var nonceBHex: String

        public init(tradeID: UUID, proposalHash: String, partyA: UUID, partyB: UUID,
                    nonceAHex: String, nonceBHex: String) {
            self.tradeID = tradeID
            self.proposalHash = proposalHash
            self.partyA = partyA
            self.partyB = partyB
            self.nonceAHex = nonceAHex
            self.nonceBHex = nonceBHex
        }

        public var canonical: CanonicalValue {
            .object([
                "tradeId": .string(tradeID.ptbString),
                "proposalHash": .string(proposalHash),
                "partyA": .string(partyA.ptbString),
                "partyB": .string(partyB.ptbString),
                "nonceA": .string(nonceAHex),
                "nonceB": .string(nonceBHex),
            ])
        }

        public var value: String {
            StableHash.taggedHex("ptb.trade-certificate.v1", canonical)
        }

        public init?(stored value: CanonicalValue) {
            guard let tradeID = value.uuidOrNil("tradeId"),
                  let partyA = value.uuidOrNil("partyA"),
                  let partyB = value.uuidOrNil("partyB") else { return nil }
            self.tradeID = tradeID
            self.proposalHash = value.str("proposalHash")
            self.partyA = partyA
            self.partyB = partyB
            self.nonceAHex = value.str("nonceA")
            self.nonceBHex = value.str("nonceB")
        }
    }

    // MARK: state machine

    public enum State: String, Sendable, Equatable, CaseIterable {
        case idle
        case connected
        case exchangingCollections
        case negotiating
        case locked
        case confirmed
        case preparing
        case prepared
        case committing
        case committed
        case aborted
    }

    public enum ProtocolError: Error, Equatable {
        case unexpectedMessage(type: String, state: State)
        case proposalHashMismatch(expected: String, found: String)
        case offerChangedAfterLock
        case notOwned(UUID)
        case insufficientTokens(required: Int, available: Int)
        case alreadyCommitted(UUID)
        case peerRejected(String)
        case versionMismatch(found: Int, supported: Int)
    }

    /// Tracks one trade's negotiation.
    ///
    /// Kept free of I/O so the whole state machine can be driven in tests
    /// without a socket — the disconnect, duplicate-message and restart cases
    /// are all just call sequences against this type.
    public struct Session: Equatable, Sendable {
        public private(set) var state: State = .idle
        public private(set) var proposal: Proposal?
        public private(set) var selfLocked = false
        public private(set) var peerLocked = false
        public private(set) var selfConfirmed = false
        public private(set) var peerConfirmed = false
        public private(set) var selfNonceHex: String?
        public private(set) var peerNonceHex: String?
        public private(set) var certificate: CommitCertificate?
        public let selfTrainer: UUID
        public private(set) var peerTrainer: UUID?
        public let isHost: Bool

        public init(selfTrainer: UUID, isHost: Bool) {
            self.selfTrainer = selfTrainer
            self.isHost = isHost
        }

        public var bothLocked: Bool { selfLocked && peerLocked }
        public var bothConfirmed: Bool { selfConfirmed && peerConfirmed }

        /// True once the trade is safe to apply even if the connection dies.
        public var isCommitPointReached: Bool { certificate != nil }

        public mutating func connected(peerTrainer: UUID) {
            self.peerTrainer = peerTrainer
            state = .connected
        }

        public mutating func collectionsExchanged() {
            if state == .connected { state = .exchangingCollections }
        }

        /// Any change to either offer clears both locks and both confirmations.
        ///
        /// The rule the specification is emphatic about, and the reason it is
        /// enforced here rather than in the UI: a peer that edits its offer
        /// after you confirmed must not be able to commit the trade you agreed
        /// to a moment ago.
        public mutating func updateProposal(_ next: Proposal) {
            let changed = proposal?.proposalHash != next.proposalHash
            proposal = next
            if changed {
                selfLocked = false
                peerLocked = false
                selfConfirmed = false
                peerConfirmed = false
                selfNonceHex = nil
                peerNonceHex = nil
                certificate = nil
            }
            if state != .negotiating { state = .negotiating }
        }

        public mutating func lockSelf() {
            guard proposal != nil else { return }
            selfLocked = true
            if bothLocked { state = .locked }
        }

        public mutating func lockPeer() {
            guard proposal != nil else { return }
            peerLocked = true
            if bothLocked { state = .locked }
        }

        public mutating func unlockSelf() {
            selfLocked = false
            selfConfirmed = false
            peerConfirmed = false
            state = .negotiating
        }

        public mutating func unlockPeer() {
            peerLocked = false
            selfConfirmed = false
            peerConfirmed = false
            state = .negotiating
        }

        /// Confirmation is only meaningful once both offers are locked.
        public mutating func confirmSelf() throws {
            guard bothLocked else {
                throw ProtocolError.unexpectedMessage(type: MessageType.confirm.rawValue,
                                                      state: state)
            }
            selfConfirmed = true
            if bothConfirmed { state = .confirmed }
        }

        public mutating func confirmPeer() throws {
            guard bothLocked else {
                throw ProtocolError.unexpectedMessage(type: MessageType.confirm.rawValue,
                                                      state: state)
            }
            peerConfirmed = true
            if bothConfirmed { state = .confirmed }
        }

        public mutating func beginPrepare(nonceHex: String) {
            selfNonceHex = nonceHex
            state = .preparing
        }

        public mutating func peerPrepared(nonceHex: String) {
            peerNonceHex = nonceHex
            if selfNonceHex != nil { state = .prepared }
        }

        /// Both nonces are in, so the certificate can be computed.
        public mutating func makeCertificate() -> CommitCertificate? {
            guard let proposal, let selfNonceHex, let peerNonceHex else { return nil }
            let isA = selfTrainer == proposal.partyA
            let certificate = CommitCertificate(
                tradeID: proposal.tradeID, proposalHash: proposal.proposalHash,
                partyA: proposal.partyA, partyB: proposal.partyB,
                nonceAHex: isA ? selfNonceHex : peerNonceHex,
                nonceBHex: isA ? peerNonceHex : selfNonceHex)
            self.certificate = certificate
            state = .committing
            return certificate
        }

        /// Accept a certificate the peer computed, checking it against ours.
        public mutating func adoptCertificate(_ incoming: CommitCertificate) throws {
            guard let proposal else {
                throw ProtocolError.unexpectedMessage(
                    type: MessageType.commitCertificate.rawValue, state: state)
            }
            guard incoming.proposalHash == proposal.proposalHash else {
                throw ProtocolError.proposalHashMismatch(expected: proposal.proposalHash,
                                                         found: incoming.proposalHash)
            }
            certificate = incoming
            peerNonceHex = selfTrainer == proposal.partyA ? incoming.nonceBHex : incoming.nonceAHex
            state = .committing
        }

        public mutating func markCommitted() { state = .committed }
        public mutating func abort() { state = .aborted }
    }

    // MARK: payload helpers

    public static func helloPayload(trainerID: UUID, displayName: String,
                                    platform: PortablePlatform) -> CanonicalValue {
        // Only what the other trainer needs to see. No device id, no profile id,
        // no OS account name.
        .object([
            "protocolVersion": .int(version),
            "trainerId": .string(trainerID.ptbString),
            "displayName": .string(displayName),
            "platform": .string(platform.rawValue),
        ])
    }

    public static func collectionPayload(_ pokemon: [TradePokemon],
                                         spendableTokens: Int,
                                         inventory: PortableInventory? = nil) -> CanonicalValue {
        var payload: [String: CanonicalValue] = [
            "pokemon": .array(pokemon.sorted { $0.id.ptbString < $1.id.ptbString }.map(\.stored)),
            "spendableTokens": .int(spendableTokens),
        ]
        if let inventory {
            payload["inventory"] = inventory.canonical
            payload["supportsItemTrade"] = .bool(true)
        }
        return .object(payload)
    }

    public static func errorPayload(code: String, message: String) -> CanonicalValue {
        .object(["code": .string(code), "message": .string(message)])
    }

    public static func newNonceHex() -> String {
        PTBCrypto.randomBytes(32).ptbHex
    }
}
