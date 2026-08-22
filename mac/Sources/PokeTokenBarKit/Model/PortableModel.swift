import Foundation

/// Which app a piece of state came from. Recorded, never guessed.
public enum PortablePlatform: String, Sendable, Equatable, CaseIterable {
    case macOS = "macos"
    case windows = "windows"
}

// MARK: - decoding helpers

/// Lenient readers over `CanonicalValue`.
///
/// Deliberately forgiving in the same spirit as the app's own save decoding: a
/// portable save arrives from outside this process, and one unreadable field
/// should cost that field, not the whole Pokedex. The *envelope* is where
/// strictness lives — see `PortableSave.decode`.
public extension CanonicalValue {
    func int(_ key: String, _ fallback: Int = 0) -> Int {
        guard let v = self[key]?.intValue else { return fallback }
        return Int(clamping: v)
    }
    func intOrNil(_ key: String) -> Int? {
        guard let v = self[key]?.intValue else { return nil }
        return Int(clamping: v)
    }
    func int64OrNil(_ key: String) -> Int64? { self[key]?.intValue }
    func bool(_ key: String, _ fallback: Bool = false) -> Bool { self[key]?.boolValue ?? fallback }
    func str(_ key: String, _ fallback: String = "") -> String { self[key]?.stringValue ?? fallback }
    func strOrNil(_ key: String) -> String? { self[key]?.stringValue }
    func uuidOrNil(_ key: String) -> UUID? {
        guard let s = self[key]?.stringValue else { return nil }
        return UUID(uuidString: s)
    }
    func list(_ key: String) -> [CanonicalValue] { self[key]?.arrayValue ?? [] }
    func intList(_ key: String) -> [Int] {
        list(key).compactMap { $0.intValue.map { Int(clamping: $0) } }
    }
}

// MARK: - individual Pokemon

/// One individually owned Pokemon.
///
/// The `id` is the whole point of this type. Before it, both apps tracked
/// ownership as an aggregate — a Pokedex count on Windows, a list of graduation
/// records on macOS — and neither can express "this specific Dragonite moved to
/// another trainer". Trades, sync and reconciliation all key off this UUID, and
/// it is **never** regenerated: a Pokemon that moves between machines keeps the
/// id it was born with, which is what makes "at most one current owner"
/// checkable at all.
public struct TradePokemon: Equatable, Sendable, Identifiable {
    public var id: UUID
    public var baseSpeciesID: Int
    public var currentSpeciesID: Int
    public var finalSpeciesID: Int
    /// The path actually walked so far, first form to current.
    public var evolutionPath: [Int]
    /// The full branch chosen at hatch, including forms not yet reached.
    public var plannedPath: [Int]
    public var stageIndex: Int
    public var isShiny: Bool
    public var nature: String?
    public var rarity: PortableRarity
    public var caughtAtMs: Int64?
    public var originalTrainerID: UUID?
    public var originalPlatform: PortablePlatform
    /// True once the line finished — a Pokedex/catch-log entry rather than the
    /// companion currently being raised.
    public var graduated: Bool
    /// Localised chain names macOS caches on its Dex entries. Display-only, and
    /// deliberately outside the content hash: it is backfilled asynchronously
    /// from PokeAPI, so hashing it would make two honest peers disagree.
    public var names: [Int: [String: String]]?

    public init(id: UUID, baseSpeciesID: Int, currentSpeciesID: Int, finalSpeciesID: Int,
                evolutionPath: [Int], plannedPath: [Int], stageIndex: Int,
                isShiny: Bool, nature: String?, rarity: PortableRarity,
                caughtAtMs: Int64?, originalTrainerID: UUID?,
                originalPlatform: PortablePlatform, graduated: Bool,
                names: [Int: [String: String]]? = nil) {
        self.id = id
        self.baseSpeciesID = baseSpeciesID
        self.currentSpeciesID = currentSpeciesID
        self.finalSpeciesID = finalSpeciesID
        self.evolutionPath = evolutionPath
        self.plannedPath = plannedPath
        self.stageIndex = stageIndex
        self.isShiny = isShiny
        self.nature = nature
        self.rarity = rarity
        self.caughtAtMs = caughtAtMs
        self.originalTrainerID = originalTrainerID
        self.originalPlatform = originalPlatform
        self.graduated = graduated
        self.names = names
    }

    /// The hashed form. `names` is absent by design — see the property comment.
    public var canonical: CanonicalValue {
        .object([
            "id": .string(id.ptbString),
            "baseSpeciesId": .int(baseSpeciesID),
            "currentSpeciesId": .int(currentSpeciesID),
            "finalSpeciesId": .int(finalSpeciesID),
            "evolutionPath": .ints(evolutionPath),
            "plannedPath": .ints(plannedPath),
            "stageIndex": .int(stageIndex),
            "shiny": .bool(isShiny),
            "nature": nature.map { CanonicalValue.string($0) } ?? .null,
            "rarity": .string(rarity.rawValue),
            "caughtAtMs": caughtAtMs.map { CanonicalValue.int($0) } ?? .null,
            "originalTrainerId": originalTrainerID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "originalPlatform": .string(originalPlatform.rawValue),
            "graduated": .bool(graduated),
        ])
    }

    /// Serialized form: the hashed fields plus the display-only extras.
    public var stored: CanonicalValue {
        guard var dict = canonical.objectValue else { return canonical }
        if let names, !names.isEmpty {
            dict["names"] = .object(Dictionary(uniqueKeysWithValues: names.map { id, byLang in
                (String(id), CanonicalValue.object(byLang.mapValues { .string($0) }))
            }))
        }
        return .object(dict)
    }

    public init?(stored value: CanonicalValue) {
        guard let id = value.uuidOrNil("id") else { return nil }
        self.id = id
        baseSpeciesID = value.int("baseSpeciesId")
        currentSpeciesID = value.int("currentSpeciesId")
        finalSpeciesID = value.int("finalSpeciesId")
        evolutionPath = value.intList("evolutionPath")
        plannedPath = value.intList("plannedPath")
        stageIndex = value.int("stageIndex")
        isShiny = value.bool("shiny")
        nature = value.strOrNil("nature")
        rarity = PortableRarity(rawValue: value.str("rarity")) ?? .common
        caughtAtMs = value.int64OrNil("caughtAtMs")
        originalTrainerID = value.uuidOrNil("originalTrainerId")
        originalPlatform = PortablePlatform(rawValue: value.str("originalPlatform")) ?? .macOS
        graduated = value.bool("graduated")
        if let raw = value["names"]?.objectValue {
            var out: [Int: [String: String]] = [:]
            for (key, sub) in raw {
                guard let sid = Int(key), let byLang = sub.objectValue else { continue }
                out[sid] = byLang.compactMapValues { $0.stringValue }
            }
            names = out.isEmpty ? nil : out
        }
    }
}

// MARK: - companion / egg

/// The Pokemon currently being raised, expressed portably.
///
/// The progress fraction is what crosses platforms; `nativeStageTokens` rides
/// along so a save that goes out and comes back to the *same* platform lands on
/// the exact token count it left with, rather than one rounded through ppm.
public struct PortableActiveCompanion: Equatable, Sendable {
    public var pokemonID: UUID
    public var stageProgressPpm: Int
    public var nativeStageTokens: Int?
    public var nativePlatform: PortablePlatform?

    public init(pokemonID: UUID, stageProgressPpm: Int,
                nativeStageTokens: Int? = nil, nativePlatform: PortablePlatform? = nil) {
        self.pokemonID = pokemonID
        self.stageProgressPpm = PortableBalance.clampPpm(stageProgressPpm)
        self.nativeStageTokens = nativeStageTokens
        self.nativePlatform = nativePlatform
    }

    public var canonical: CanonicalValue {
        .object([
            "pokemonId": .string(pokemonID.ptbString),
            "stageProgressPpm": .int(stageProgressPpm),
        ])
    }

    public var stored: CanonicalValue {
        guard var dict = canonical.objectValue else { return canonical }
        dict["nativeStageTokens"] = nativeStageTokens.map { CanonicalValue.int($0) } ?? .null
        dict["nativePlatform"] = nativePlatform.map { CanonicalValue.string($0.rawValue) } ?? .null
        return .object(dict)
    }

    public init?(stored value: CanonicalValue) {
        guard let id = value.uuidOrNil("pokemonId") else { return nil }
        pokemonID = id
        stageProgressPpm = PortableBalance.clampPpm(value.int("stageProgressPpm"))
        nativeStageTokens = value.intOrNil("nativeStageTokens")
        nativePlatform = value.strOrNil("nativePlatform").flatMap(PortablePlatform.init(rawValue:))
    }
}

/// An unhatched egg. `tierFloor` is a purchased guarantee and travels with the
/// save — it was paid for, and it belongs to the profile rather than the device.
public struct PortableEgg: Equatable, Sendable {
    public var progressPpm: Int
    public var tierFloor: PortableRarity?
    public var pendingHatchSpeciesID: Int?
    public var nativeTokens: Int?
    public var nativePlatform: PortablePlatform?

    public init(progressPpm: Int, tierFloor: PortableRarity? = nil,
                pendingHatchSpeciesID: Int? = nil,
                nativeTokens: Int? = nil, nativePlatform: PortablePlatform? = nil) {
        self.progressPpm = PortableBalance.clampPpm(progressPpm)
        self.tierFloor = tierFloor
        self.pendingHatchSpeciesID = pendingHatchSpeciesID
        self.nativeTokens = nativeTokens
        self.nativePlatform = nativePlatform
    }

    public var canonical: CanonicalValue {
        .object([
            "progressPpm": .int(progressPpm),
            "tierFloor": tierFloor.map { CanonicalValue.string($0.rawValue) } ?? .null,
            "pendingHatchSpeciesId": pendingHatchSpeciesID.map { CanonicalValue.int($0) } ?? .null,
        ])
    }

    public var stored: CanonicalValue {
        guard var dict = canonical.objectValue else { return canonical }
        dict["nativeTokens"] = nativeTokens.map { CanonicalValue.int($0) } ?? .null
        dict["nativePlatform"] = nativePlatform.map { CanonicalValue.string($0.rawValue) } ?? .null
        return .object(dict)
    }

    public init(stored value: CanonicalValue) {
        progressPpm = PortableBalance.clampPpm(value.int("progressPpm"))
        tierFloor = value.strOrNil("tierFloor").flatMap(PortableRarity.init(rawValue:))
        pendingHatchSpeciesID = value.intOrNil("pendingHatchSpeciesId")
        nativeTokens = value.intOrNil("nativeTokens")
        nativePlatform = value.strOrNil("nativePlatform").flatMap(PortablePlatform.init(rawValue:))
    }
}

// MARK: - Pokedex history

/// A species the profile has *ever* obtained.
///
/// Separate from the collection on purpose. Trading a Pokemon away removes it
/// from the collection; it must not remove the fact that the species was once
/// caught, or a trade would silently erase Pokedex completion.
public struct PortableDexRecord: Equatable, Sendable {
    public var speciesID: Int
    public var shiny: Bool
    public var count: Int
    public var firstSeenMs: Int64?

    public init(speciesID: Int, shiny: Bool, count: Int, firstSeenMs: Int64? = nil) {
        self.speciesID = speciesID
        self.shiny = shiny
        self.count = max(0, count)
        self.firstSeenMs = firstSeenMs
    }

    public var canonical: CanonicalValue {
        .object([
            "speciesId": .int(speciesID),
            "shiny": .bool(shiny),
            "count": .int(count),
            "firstSeenMs": firstSeenMs.map { CanonicalValue.int($0) } ?? .null,
        ])
    }

    public init(stored value: CanonicalValue) {
        speciesID = value.int("speciesId")
        shiny = value.bool("shiny")
        count = max(0, value.int("count"))
        firstSeenMs = value.int64OrNil("firstSeenMs")
    }

    /// Union rule: any device having seen it shiny makes it shiny, and the
    /// highest count wins. Both directions of a merge give the same answer.
    public static func merged(_ a: PortableDexRecord, _ b: PortableDexRecord) -> PortableDexRecord {
        PortableDexRecord(speciesID: a.speciesID,
                          shiny: a.shiny || b.shiny,
                          count: max(a.count, b.count),
                          firstSeenMs: [a.firstSeenMs, b.firstSeenMs].compactMap { $0 }.min())
    }
}

// MARK: - inventory & wallet

public struct PortableInventory: Equatable, Sendable {
    public var rareCandy: Int
    public var mint: Int
    public var shinyCharm: Int

    public init(rareCandy: Int = 0, mint: Int = 0, shinyCharm: Int = 0) {
        self.rareCandy = max(0, rareCandy)
        self.mint = max(0, mint)
        self.shinyCharm = max(0, shinyCharm)
    }

    public var isEmpty: Bool { rareCandy == 0 && mint == 0 && shinyCharm == 0 }

    public func adding(_ other: PortableInventory) -> PortableInventory {
        PortableInventory(rareCandy: rareCandy + other.rareCandy,
                          mint: mint + other.mint,
                          shinyCharm: shinyCharm + other.shinyCharm)
    }

    public func subtracting(_ other: PortableInventory) -> PortableInventory {
        PortableInventory(rareCandy: max(0, rareCandy - other.rareCandy),
                          mint: max(0, mint - other.mint),
                          shinyCharm: max(0, shinyCharm - other.shinyCharm))
    }

    public func covers(_ other: PortableInventory) -> Bool {
        rareCandy >= other.rareCandy && mint >= other.mint
            && shinyCharm >= other.shinyCharm
    }

    public var canonical: CanonicalValue {
        .object(["rareCandy": .int(rareCandy), "mint": .int(mint), "shinyCharm": .int(shinyCharm)])
    }

    public init(stored value: CanonicalValue) {
        rareCandy = max(0, value.int("rareCandy"))
        mint = max(0, value.int("mint"))
        shinyCharm = max(0, value.int("shinyCharm"))
    }
}

/// The game-currency ledger.
///
/// **These are PokeTokenBar game tokens.** They are not Claude, Codex, OpenAI or
/// Anthropic account credits, and moving them between trainers does not touch
/// any provider's usage counters or billing. `earned` is the only field that
/// tracks real coding usage, and trading can never change it — that is why
/// `tradeReceived`/`tradeSent` are separate columns rather than adjustments to
/// `earned`.
public struct PortableWallet: Equatable, Sendable {
    public var earned: Int
    public var shopSpent: Int
    public var tradeReceived: Int
    public var tradeSent: Int
    public var adjustments: Int

    public init(earned: Int = 0, shopSpent: Int = 0, tradeReceived: Int = 0,
                tradeSent: Int = 0, adjustments: Int = 0) {
        self.earned = earned
        self.shopSpent = shopSpent
        self.tradeReceived = tradeReceived
        self.tradeSent = tradeSent
        self.adjustments = adjustments
    }

    /// What the shop may spend. Never negative: reconciliation reverts whatever
    /// it must to keep this true (see `Reconciler`).
    public var spendable: Int {
        earned - shopSpent + tradeReceived - tradeSent + adjustments
    }

    /// Net effect of trading, which the native saves fold into a single field.
    public var tradeCredits: Int { tradeReceived - tradeSent }

    public var canonical: CanonicalValue {
        .object([
            "earned": .int(earned), "shopSpent": .int(shopSpent),
            "tradeReceived": .int(tradeReceived), "tradeSent": .int(tradeSent),
            "adjustments": .int(adjustments),
        ])
    }

    public init(stored value: CanonicalValue) {
        earned = value.int("earned")
        shopSpent = value.int("shopSpent")
        tradeReceived = value.int("tradeReceived")
        tradeSent = value.int("tradeSent")
        adjustments = value.int("adjustments")
    }
}

// MARK: - trade history

/// A completed trade, kept for the user's own record.
///
/// Note what is *not* here: no tunnel URL, no invite code, no endpoint. Those
/// are transport details with bearer-credential value, and writing them into a
/// file that gets exported and shared would outlive the session they belonged to.
public struct PortableTradeRecord: Equatable, Sendable {
    public var tradeID: UUID
    public var committedAtMs: Int64
    public var remoteTrainerID: UUID?
    public var remoteDisplayName: String
    public var pokemonSent: [UUID]
    public var pokemonReceived: [UUID]
    public var tokensSent: Int
    public var tokensReceived: Int
    public var itemsSent: PortableInventory
    public var itemsReceived: PortableInventory
    public var protocolVersion: Int

    public init(tradeID: UUID, committedAtMs: Int64, remoteTrainerID: UUID?,
                remoteDisplayName: String, pokemonSent: [UUID], pokemonReceived: [UUID],
                tokensSent: Int, tokensReceived: Int,
                itemsSent: PortableInventory = PortableInventory(),
                itemsReceived: PortableInventory = PortableInventory(),
                protocolVersion: Int) {
        self.tradeID = tradeID
        self.committedAtMs = committedAtMs
        self.remoteTrainerID = remoteTrainerID
        self.remoteDisplayName = remoteDisplayName
        self.pokemonSent = pokemonSent
        self.pokemonReceived = pokemonReceived
        self.tokensSent = tokensSent
        self.tokensReceived = tokensReceived
        self.itemsSent = itemsSent
        self.itemsReceived = itemsReceived
        self.protocolVersion = protocolVersion
    }

    public var canonical: CanonicalValue {
        var value: [String: CanonicalValue] = [
            "tradeId": .string(tradeID.ptbString),
            "committedAtMs": .int(committedAtMs),
            "remoteTrainerId": remoteTrainerID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "remoteDisplayName": .string(remoteDisplayName),
            "pokemonSent": .strings(pokemonSent.map(\.ptbString).sorted()),
            "pokemonReceived": .strings(pokemonReceived.map(\.ptbString).sorted()),
            "tokensSent": .int(tokensSent),
            "tokensReceived": .int(tokensReceived),
            "protocolVersion": .int(protocolVersion),
        ]
        // Preserve schema-v1 payload hashes for historical records. Item
        // fields are additive and only enter canonical bytes when something
        // actually moved.
        if !itemsSent.isEmpty || !itemsReceived.isEmpty {
            value["itemsSent"] = itemsSent.canonical
            value["itemsReceived"] = itemsReceived.canonical
        }
        return .object(value)
    }

    public init?(stored value: CanonicalValue) {
        guard let id = value.uuidOrNil("tradeId") else { return nil }
        tradeID = id
        committedAtMs = value.int64OrNil("committedAtMs") ?? 0
        remoteTrainerID = value.uuidOrNil("remoteTrainerId")
        remoteDisplayName = value.str("remoteDisplayName")
        pokemonSent = value.list("pokemonSent").compactMap { $0.stringValue.flatMap(UUID.init(uuidString:)) }
        pokemonReceived = value.list("pokemonReceived").compactMap { $0.stringValue.flatMap(UUID.init(uuidString:)) }
        tokensSent = value.int("tokensSent")
        tokensReceived = value.int("tokensReceived")
        itemsSent = PortableInventory(stored: value["itemsSent"] ?? .object([:]))
        itemsReceived = PortableInventory(stored: value["itemsReceived"] ?? .object([:]))
        protocolVersion = value.int("protocolVersion", 1)
    }
}
