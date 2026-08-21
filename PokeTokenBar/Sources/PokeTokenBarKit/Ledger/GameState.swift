import Foundation

/// Something reconciliation had to decide, in words a player can act on.
///
/// Surfaced in the sync preview. A merge that silently reverts a purchase or
/// deletes a Pokemon is indistinguishable from a bug, so every non-obvious
/// outcome leaves one of these behind.
public struct ReconciliationNote: Equatable, Sendable {
    public enum Kind: String, Sendable, Equatable {
        case pokemonTradedElsewhere
        case progressionRecovered
        case purchaseReverted
        case activeCompanionReplaced
        case duplicateUsageIgnored
        case profileMismatch
    }

    public var kind: Kind
    public var message: String
    public var subjectID: UUID?
    public var amount: Int?

    public init(kind: Kind, message: String, subjectID: UUID? = nil, amount: Int? = nil) {
        self.kind = kind
        self.message = message
        self.subjectID = subjectID
        self.amount = amount
    }

    public var canonical: CanonicalValue {
        .object([
            "kind": .string(kind.rawValue),
            "message": .string(message),
            "subjectId": subjectID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "amount": amount.map { CanonicalValue.int($0) } ?? .null,
        ])
    }
}

/// The shared game state, derived from the ledger and nothing else.
///
/// This is the value two peers compare hashes over. It contains only what is
/// *shared*: no window position, no floating-pet coordinates, no chosen UI
/// language, no filesystem paths, and nothing sourced from a coding session
/// beyond the anonymous contribution ids that make usage countable once.
public struct CanonicalGameState: Equatable, Sendable {
    public var profileID: UUID
    /// Individually owned, tradeable Pokemon, keyed by their immutable UUID.
    public var collection: [UUID: TradePokemon]
    /// Species ever obtained. Never reduced by a trade.
    public var dex: [Int: PortableDexRecord]
    public var wallet: PortableWallet
    public var inventory: PortableInventory
    public var activePokemonID: UUID?
    public var activeStageProgressPpm: Int
    public var egg: PortableEgg?
    public var pinnedSpeciesID: Int?
    public var trades: [UUID: PortableTradeRecord]
    public var devices: [UUID: PortableDeviceRecord]
    /// Legitimate progression that lost its Pokemon and has not been re-homed
    /// yet. Carried in the shared state so both peers agree it is owed.
    public var pendingRecoveryXP: Int
    /// Advisory. Excluded from `stateHash` — two peers can word things
    /// differently without that meaning their game states disagree.
    public var notes: [ReconciliationNote]
    /// Purchases reconciliation declined to honour. Also excluded from the hash:
    /// it is bookkeeping for the inventory pass and is fully derivable from the
    /// ledger, so hashing it would only add a second way to disagree.
    public var revertedPurchaseIDs: Set<UUID>

    public init(profileID: UUID) {
        self.profileID = profileID
        collection = [:]
        dex = [:]
        wallet = PortableWallet()
        inventory = PortableInventory()
        activePokemonID = nil
        activeStageProgressPpm = 0
        egg = nil
        pinnedSpeciesID = nil
        trades = [:]
        devices = [:]
        pendingRecoveryXP = 0
        notes = []
        revertedPurchaseIDs = []
    }

    /// The hashed form. Every collection is sorted so that two peers holding the
    /// same facts serialize the same bytes regardless of insertion order.
    public var canonical: CanonicalValue {
        .object([
            "profileId": .string(profileID.ptbString),
            "collection": .array(collection.values
                .sorted { $0.id.ptbString < $1.id.ptbString }
                .map(\.canonical)),
            "dex": .array(dex.values
                .sorted { $0.speciesID < $1.speciesID }
                .map(\.canonical)),
            "wallet": wallet.canonical,
            "inventory": inventory.canonical,
            "activePokemonId": activePokemonID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "activeStageProgressPpm": .int(activeStageProgressPpm),
            "egg": egg?.canonical ?? .null,
            "pinnedSpeciesId": pinnedSpeciesID.map { CanonicalValue.int($0) } ?? .null,
            "trades": .array(trades.values
                .sorted { $0.tradeID.ptbString < $1.tradeID.ptbString }
                .map(\.canonical)),
            "devices": .array(devices.values
                .sorted { $0.deviceID.ptbString < $1.deviceID.ptbString }
                .map(\.canonical)),
            "pendingRecoveryXp": .int(pendingRecoveryXP),
        ])
    }

    /// What the two peers exchange and must agree on before either commits.
    public var stateHash: String { StableHash.taggedHex("ptb.state.v1", canonical) }

    // MARK: invariants

    public enum Invariant: String, Sendable, Equatable, CaseIterable {
        case walletNonNegative
        case singleOwnerPerPokemon
        case dexNeverShrinksBelowCollection
        case activePokemonIsOwned
        case inventoryNonNegative
    }

    /// Checks that must hold after any import, trade or sync.
    ///
    /// Returned rather than asserted so callers can refuse to *commit* a merge
    /// that would violate one, instead of crashing on a state that is already
    /// on disk.
    public func violatedInvariants() -> [Invariant] {
        var bad: [Invariant] = []
        if wallet.spendable < 0 { bad.append(.walletNonNegative) }
        // The dictionary key *is* the id, so a duplicate cannot be represented;
        // this catches an entry filed under the wrong key.
        if collection.contains(where: { $0.key != $0.value.id }) {
            bad.append(.singleOwnerPerPokemon)
        }
        for mon in collection.values where mon.graduated {
            if dex[mon.finalSpeciesID] == nil { bad.append(.dexNeverShrinksBelowCollection); break }
        }
        if let active = activePokemonID, collection[active] == nil {
            bad.append(.activePokemonIsOwned)
        }
        if inventory.rareCandy < 0 || inventory.mint < 0 || inventory.shinyCharm < 0 {
            bad.append(.inventoryNonNegative)
        }
        return bad
    }

    /// Owned Pokemon still being raised — everything except finished lines.
    public var liveCompanions: [TradePokemon] {
        collection.values.filter { !$0.graduated }.sorted { $0.id.ptbString < $1.id.ptbString }
    }

    public var tradeableCount: Int { collection.count }
    public var shinyCount: Int { collection.values.filter(\.isShiny).count }
}
