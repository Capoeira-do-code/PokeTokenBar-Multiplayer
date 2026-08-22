import Foundation

/// The durable half of a trade: reservations, the journal, and crash recovery.
///
/// A trade moves assets between two machines that can each lose power at any
/// moment. The rule that makes that survivable is a single ordering:
///
/// ```
/// reserve  →  persist journal  →  both PREPARED  →  persist certificate  →  apply
/// ```
///
/// The certificate is the commit point. Written before anything is applied, so
/// a restart can tell the two cases apart with no ambiguity:
///
/// - **certificate present** — both sides agreed; finish applying, exactly once.
/// - **certificate absent** — nobody can have committed; release the
///   reservations and abort.
///
/// There is no third case, which is what stops a crash from duplicating or
/// deleting a Pokemon.
public struct TradeJournal: Equatable, Sendable {
    public enum Stage: String, Sendable, Equatable {
        /// Assets are reserved and the proposal is fixed. Safe to abort.
        case reserved
        /// This side has sent PREPARED. Still safe to abort — the peer cannot
        /// have a certificate unless it also has our nonce, and if it does we
        /// will find that out on reconnect.
        case prepared
        /// A certificate exists. The trade *will* happen; only "apply it" and
        /// "already applied it" remain.
        case committed
        /// Applied to the game state. Kept so a replayed APPLY is a no-op.
        case applied
        case aborted
    }

    public var tradeID: UUID
    public var stage: Stage
    public var proposal: TradeProtocol.Proposal
    public var selfTrainer: UUID
    public var peerTrainer: UUID
    public var peerDisplayName: String
    /// Pokemon this side is giving up, held out of every other transaction.
    public var reservedPokemon: [UUID]
    /// Game tokens held out of the shop and out of any other trade.
    public var reservedTokens: Int
    /// Inventory quantities held out of use and any other trade.
    public var reservedItems: PortableInventory
    /// Full records for what is coming in, so APPLY needs nothing from the wire.
    public var incomingPokemon: [TradePokemon]
    public var incomingTokens: Int
    public var incomingItems: PortableInventory
    public var selfNonceHex: String?
    public var certificate: TradeProtocol.CommitCertificate?
    public var updatedAtMs: Int64

    public init(tradeID: UUID, stage: Stage, proposal: TradeProtocol.Proposal,
                selfTrainer: UUID, peerTrainer: UUID, peerDisplayName: String,
                reservedPokemon: [UUID], reservedTokens: Int,
                reservedItems: PortableInventory = PortableInventory(),
                incomingPokemon: [TradePokemon] = [], incomingTokens: Int = 0,
                incomingItems: PortableInventory = PortableInventory(),
                selfNonceHex: String? = nil,
                certificate: TradeProtocol.CommitCertificate? = nil,
                updatedAtMs: Int64) {
        self.tradeID = tradeID
        self.stage = stage
        self.proposal = proposal
        self.selfTrainer = selfTrainer
        self.peerTrainer = peerTrainer
        self.peerDisplayName = peerDisplayName
        self.reservedPokemon = reservedPokemon
        self.reservedTokens = reservedTokens
        self.reservedItems = reservedItems
        self.incomingPokemon = incomingPokemon
        self.incomingTokens = incomingTokens
        self.incomingItems = incomingItems
        self.selfNonceHex = selfNonceHex
        self.certificate = certificate
        self.updatedAtMs = updatedAtMs
    }

    public var canonical: CanonicalValue {
        .object([
            "tradeId": .string(tradeID.ptbString),
            "stage": .string(stage.rawValue),
            "proposal": proposal.canonical,
            "selfTrainer": .string(selfTrainer.ptbString),
            "peerTrainer": .string(peerTrainer.ptbString),
            "peerDisplayName": .string(peerDisplayName),
            "reservedPokemon": .strings(reservedPokemon.map(\.ptbString).sorted()),
            "reservedTokens": .int(reservedTokens),
            "reservedItems": reservedItems.canonical,
            "incomingPokemon": .array(incomingPokemon
                .sorted { $0.id.ptbString < $1.id.ptbString }.map(\.stored)),
            "incomingTokens": .int(incomingTokens),
            "incomingItems": incomingItems.canonical,
            "selfNonce": selfNonceHex.map { CanonicalValue.string($0) } ?? .null,
            "certificate": certificate?.canonical ?? .null,
            "updatedAtMs": .int(updatedAtMs),
        ])
    }

    public init?(stored value: CanonicalValue) {
        guard let tradeID = value.uuidOrNil("tradeId"),
              let stage = Stage(rawValue: value.str("stage")),
              let rawProposal = value["proposal"],
              let proposal = TradeProtocol.Proposal(stored: rawProposal),
              let selfTrainer = value.uuidOrNil("selfTrainer"),
              let peerTrainer = value.uuidOrNil("peerTrainer") else { return nil }
        self.tradeID = tradeID
        self.stage = stage
        self.proposal = proposal
        self.selfTrainer = selfTrainer
        self.peerTrainer = peerTrainer
        peerDisplayName = value.str("peerDisplayName")
        reservedPokemon = value.list("reservedPokemon")
            .compactMap { $0.stringValue.flatMap(UUID.init(uuidString:)) }
        reservedTokens = value.int("reservedTokens")
        reservedItems = PortableInventory(stored: value["reservedItems"] ?? .object([:]))
        incomingPokemon = value.list("incomingPokemon").compactMap(TradePokemon.init(stored:))
        incomingTokens = value.int("incomingTokens")
        incomingItems = PortableInventory(stored: value["incomingItems"] ?? .object([:]))
        selfNonceHex = value.strOrNil("selfNonce")
        certificate = value["certificate"].flatMap(TradeProtocol.CommitCertificate.init(stored:))
        updatedAtMs = value.int64OrNil("updatedAtMs") ?? 0
    }
}

/// Every in-flight and finished trade this device knows about.
public struct TradeLedger: Equatable, Sendable {
    public private(set) var journals: [UUID: TradeJournal]
    /// Trades already applied. The idempotency gate: an APPLY for an id in here
    /// does nothing, however many times it arrives.
    public private(set) var completedTradeIDs: Set<UUID>

    public init() {
        journals = [:]
        completedTradeIDs = []
    }

    public enum LedgerError: Error, Equatable {
        case pokemonNotOwned(UUID)
        case pokemonAlreadyReserved(UUID)
        case insufficientTokens(required: Int, available: Int)
        case insufficientItems(required: PortableInventory, available: PortableInventory)
        case alreadyCompleted(UUID)
        case noSuchTrade(UUID)
        case notAtCommitPoint(UUID)
    }

    // MARK: reservations

    /// Pokemon held by an unfinished trade.
    ///
    /// A reserved Pokemon cannot be offered in a second trade, discarded, or
    /// otherwise disposed of — the reservation is what stops the same Dragonite
    /// being promised to two trainers at once.
    public var reservedPokemon: Set<UUID> {
        var out: Set<UUID> = []
        for journal in journals.values where journal.stage != .aborted && journal.stage != .applied {
            out.formUnion(journal.reservedPokemon)
        }
        return out
    }

    /// Game tokens held by unfinished trades, and therefore unavailable to the
    /// shop or to another trade.
    public var reservedTokens: Int {
        journals.values
            .filter { $0.stage != .aborted && $0.stage != .applied }
            .reduce(0) { $0 + $1.reservedTokens }
    }

    /// What the shop may actually spend right now.
    public func availableTokens(walletSpendable: Int) -> Int {
        max(0, walletSpendable - reservedTokens)
    }

    public var reservedItems: PortableInventory {
        journals.values
            .filter { $0.stage != .aborted && $0.stage != .applied }
            .reduce(PortableInventory()) { $0.adding($1.reservedItems) }
    }

    public func availableItems(ownedItems: PortableInventory) -> PortableInventory {
        ownedItems.subtracting(reservedItems)
    }

    /// Check an offer against the live state before anything is written.
    ///
    /// Runs *before* the journal so a trade that cannot be honoured is refused
    /// while refusing is still free.
    public func validateOffer(_ offer: TradeProtocol.Offer,
                              ownedPokemon: Set<UUID>,
                              walletSpendable: Int,
                              ownedItems: PortableInventory = PortableInventory()) throws {
        for id in offer.pokemon {
            guard ownedPokemon.contains(id) else { throw LedgerError.pokemonNotOwned(id) }
            guard !reservedPokemon.contains(id) else { throw LedgerError.pokemonAlreadyReserved(id) }
        }
        let available = availableTokens(walletSpendable: walletSpendable)
        guard offer.tokens <= available else {
            throw LedgerError.insufficientTokens(required: offer.tokens, available: available)
        }
        let itemAvailability = availableItems(ownedItems: ownedItems)
        guard itemAvailability.covers(offer.items) else {
            throw LedgerError.insufficientItems(required: offer.items,
                                                available: itemAvailability)
        }
    }

    // MARK: journal transitions

    @discardableResult
    public mutating func reserve(tradeID: UUID, proposal: TradeProtocol.Proposal,
                                 selfTrainer: UUID, peerTrainer: UUID, peerDisplayName: String,
                                 ownedPokemon: Set<UUID>, walletSpendable: Int,
                                 ownedItems: PortableInventory = PortableInventory(),
                                 incomingPokemon: [TradePokemon], nowMs: Int64) throws -> TradeJournal {
        guard !completedTradeIDs.contains(tradeID) else {
            throw LedgerError.alreadyCompleted(tradeID)
        }
        let offer = proposal.offer(for: selfTrainer)
        let incoming = proposal.counterOffer(for: selfTrainer)
        try validateOffer(offer, ownedPokemon: ownedPokemon,
                          walletSpendable: walletSpendable, ownedItems: ownedItems)

        let journal = TradeJournal(
            tradeID: tradeID, stage: .reserved, proposal: proposal,
            selfTrainer: selfTrainer, peerTrainer: peerTrainer,
            peerDisplayName: peerDisplayName,
            reservedPokemon: offer.pokemon, reservedTokens: offer.tokens,
            reservedItems: offer.items,
            incomingPokemon: incomingPokemon, incomingTokens: incoming.tokens,
            incomingItems: incoming.items,
            updatedAtMs: nowMs)
        journals[tradeID] = journal
        return journal
    }

    public mutating func markPrepared(tradeID: UUID, nonceHex: String, nowMs: Int64) throws {
        guard var journal = journals[tradeID] else { throw LedgerError.noSuchTrade(tradeID) }
        journal.stage = .prepared
        journal.selfNonceHex = nonceHex
        journal.updatedAtMs = nowMs
        journals[tradeID] = journal
    }

    /// The commit point. After this returns, the trade is going to happen.
    public mutating func recordCertificate(_ certificate: TradeProtocol.CommitCertificate,
                                           nowMs: Int64) throws {
        guard var journal = journals[certificate.tradeID] else {
            throw LedgerError.noSuchTrade(certificate.tradeID)
        }
        journal.stage = .committed
        journal.certificate = certificate
        journal.updatedAtMs = nowMs
        journals[certificate.tradeID] = journal
    }

    /// What a completed trade did, ready to be turned into a ledger event.
    public struct AppliedTrade: Equatable, Sendable {
        public var tradeID: UUID
        public var proposalHash: String
        public var removedPokemon: [UUID]
        public var receivedPokemon: [TradePokemon]
        public var tokensSent: Int
        public var tokensReceived: Int
        public var itemsSent: PortableInventory
        public var itemsReceived: PortableInventory
        public var peerTrainer: UUID
        public var peerDisplayName: String
        public var certificateHex: String
    }

    /// Apply once, and only once.
    ///
    /// Returns `nil` if the trade has already been applied, which is what makes
    /// a duplicate APPLY — from a retransmission, a reconnect, or a restart
    /// resuming the same journal — harmless.
    public mutating func apply(
        tradeID: UUID, nowMs: Int64,
        project: ((AppliedTrade) throws -> Void)? = nil
    ) throws -> AppliedTrade? {
        guard let journal = journals[tradeID] else { throw LedgerError.noSuchTrade(tradeID) }
        if completedTradeIDs.contains(tradeID) || journal.stage == .applied { return nil }
        guard let certificate = journal.certificate, journal.stage == .committed else {
            throw LedgerError.notAtCommitPoint(tradeID)
        }

        let result = AppliedTrade(
            tradeID: tradeID, proposalHash: certificate.proposalHash,
            removedPokemon: journal.reservedPokemon,
            receivedPokemon: journal.incomingPokemon,
            tokensSent: journal.reservedTokens,
            tokensReceived: journal.incomingTokens,
            itemsSent: journal.reservedItems,
            itemsReceived: journal.incomingItems,
            peerTrainer: journal.peerTrainer,
            peerDisplayName: journal.peerDisplayName,
            certificateHex: certificate.value)
        // Project the native save while the journal still says committed. If
        // persistence fails, restart recovery can safely retry the projection.
        try project?(result)
        var applied = journal
        applied.stage = .applied
        applied.updatedAtMs = nowMs
        journals[tradeID] = applied
        completedTradeIDs.insert(tradeID)
        return result
    }

    /// Release everything a trade was holding.
    ///
    /// Refuses once a certificate exists: at that point the peer may already
    /// have applied its side, and aborting here would delete a Pokemon that the
    /// other trainer has already received.
    public mutating func abort(tradeID: UUID, nowMs: Int64) throws {
        guard var journal = journals[tradeID] else { throw LedgerError.noSuchTrade(tradeID) }
        guard journal.certificate == nil else { throw LedgerError.notAtCommitPoint(tradeID) }
        journal.stage = .aborted
        journal.reservedPokemon = []
        journal.reservedTokens = 0
        journal.reservedItems = PortableInventory()
        journal.updatedAtMs = nowMs
        journals[tradeID] = journal
    }

    // MARK: recovery

    public enum Recovery: Equatable, Sendable {
        /// A certificate was persisted: finish applying it, exactly once.
        case finishApplying(UUID)
        /// No certificate: nobody committed. Release and forget.
        case releaseReservations(UUID)
    }

    /// What to do about every unfinished trade after a restart.
    ///
    /// Called on launch, before the UI is usable, so the answer to "did that
    /// trade go through?" is settled before the player can start another one.
    public func pendingRecovery() -> [Recovery] {
        journals.values
            .sorted { $0.tradeID.ptbString < $1.tradeID.ptbString }
            .compactMap { journal in
                switch journal.stage {
                case .committed:
                    return .finishApplying(journal.tradeID)
                case .reserved, .prepared:
                    return .releaseReservations(journal.tradeID)
                case .applied, .aborted:
                    return nil
                }
            }
    }

    /// Run the recovery decisions. Returns the trades that were finished off.
    @discardableResult
    public mutating func recover(nowMs: Int64) -> [AppliedTrade] {
        var applied: [AppliedTrade] = []
        for action in pendingRecovery() {
            switch action {
            case .finishApplying(let id):
                // `try?` on a throwing function returning an optional gives a
                // doubly-wrapped value; flatten it rather than binding twice.
                if let result = (try? apply(tradeID: id, nowMs: nowMs)) ?? nil {
                    applied.append(result)
                }
            case .releaseReservations(let id):
                try? abort(tradeID: id, nowMs: nowMs)
            }
        }
        return applied
    }

    /// Drop finished journals, keeping the completed-id set that guards against
    /// re-application. The ids are small; the journals are not.
    public mutating func pruneFinished(keepingCompletedIDs: Bool = true) {
        for (id, journal) in journals where journal.stage == .applied || journal.stage == .aborted {
            journals[id] = nil
            if !keepingCompletedIDs { completedTradeIDs.remove(id) }
        }
    }

    // MARK: serialization

    public var canonical: CanonicalValue {
        .object([
            "journals": .array(journals.values
                .sorted { $0.tradeID.ptbString < $1.tradeID.ptbString }
                .map(\.canonical)),
            "completedTradeIds": .strings(completedTradeIDs.map(\.ptbString).sorted()),
        ])
    }

    public init(stored value: CanonicalValue) {
        self.init()
        for raw in value.list("journals") {
            guard let journal = TradeJournal(stored: raw) else { continue }
            journals[journal.tradeID] = journal
        }
        for raw in value.list("completedTradeIds") {
            if let id = raw.stringValue.flatMap(UUID.init(uuidString:)) {
                completedTradeIDs.insert(id)
            }
        }
    }
}
