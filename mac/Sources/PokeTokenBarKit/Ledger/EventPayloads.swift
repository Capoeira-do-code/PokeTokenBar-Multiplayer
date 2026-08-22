import Foundation

/// One unit of coding usage, identified so it can only ever be counted once.
///
/// Two installations can see the same Claude or Codex logs — a synced folder, a
/// restored backup, the same account on two machines reading a shared drive. If
/// both simply added what they saw, the profile would earn double for work that
/// happened once.
///
/// The id is derived from the *provider's own* record identity, not from
/// anything local. Both apps already de-duplicate Claude by
/// `(message.id, requestId)`, so two machines looking at the same call
/// independently arrive at the same id. Codex has no per-call id, so its
/// identity is the session plus the cumulative token counters at that event,
/// which is stable no matter where the rollout file happens to live.
public struct UsageContribution: Equatable, Sendable {
    public var id: UUID
    public var amount: Int

    public init(id: UUID, amount: Int) {
        self.id = id
        self.amount = max(0, amount)
    }

    public static func claude(messageID: String, requestID: String, amount: Int) -> UsageContribution {
        UsageContribution(id: DerivedUUID.derive(namespace: "ptb.usage.v1",
                                                 name: "claude|\(messageID)|\(requestID)"),
                          amount: amount)
    }

    /// Codex identity: session plus the cumulative counters the event reported.
    /// File paths are deliberately excluded — they are machine-specific, which
    /// is exactly what would break cross-device de-duplication.
    public static func codex(sessionID: String, cumulativeInput: Int,
                             cumulativeOutput: Int, cumulativeCached: Int,
                             amount: Int) -> UsageContribution {
        let name = "codex|\(sessionID)|\(cumulativeInput)|\(cumulativeOutput)|\(cumulativeCached)"
        return UsageContribution(id: DerivedUUID.derive(namespace: "ptb.usage.v1", name: name),
                                 amount: amount)
    }

    /// Fallback for a provider with no stable per-call identity. Scoped to the
    /// device so it can never collide with another machine's observation —
    /// which means it also cannot de-duplicate against one. That is the honest
    /// outcome: better to count separate work twice than to merge two
    /// unrelated events.
    public static func deviceLocal(deviceID: UUID, provider: String,
                                   marker: String, amount: Int) -> UsageContribution {
        let name = "local|\(deviceID.ptbString)|\(provider)|\(marker)"
        return UsageContribution(id: DerivedUUID.derive(namespace: "ptb.usage.v1", name: name),
                                 amount: amount)
    }

    public var canonical: CanonicalValue {
        .object(["id": .string(id.ptbString), "amount": .int(amount)])
    }

    public init?(stored value: CanonicalValue) {
        guard let id = value.uuidOrNil("id") else { return nil }
        self.id = id
        self.amount = max(0, value.int("amount"))
    }
}

/// Typed builders and readers for event payloads.
///
/// Free functions over `CanonicalValue` rather than a struct per event: the
/// payload has to stay an open canonical object so an older build can carry an
/// unknown event through a sync without dropping fields it cannot interpret.
public enum EventPayload {

    // MARK: usage

    public static func usageAccrued(_ contributions: [UsageContribution],
                                    provider: String) -> CanonicalValue {
        .object([
            "provider": .string(provider),
            "amount": .int(contributions.reduce(0) { $0 + $1.amount }),
            "contributions": .array(contributions
                .sorted { $0.id.ptbString < $1.id.ptbString }
                .map(\.canonical)),
        ])
    }

    public static func contributions(in payload: CanonicalValue) -> [UsageContribution] {
        payload.list("contributions").compactMap(UsageContribution.init(stored:))
    }

    public static func usageCompacted(amount: Int, replacedEvents: Int) -> CanonicalValue {
        .object(["amount": .int(amount), "replacedEvents": .int(replacedEvents)])
    }

    // MARK: Pokemon lifecycle

    /// The *result* of a hatch, never the inputs to one.
    ///
    /// Peers replay this verbatim. If each device re-rolled from a seed, one
    /// hatch would become a different Pokemon on every machine and no two would
    /// agree on a state hash.
    public static func pokemonHatched(_ pokemon: TradePokemon) -> CanonicalValue {
        .object(["pokemon": pokemon.stored])
    }

    public static func pokemon(in payload: CanonicalValue, key: String = "pokemon") -> TradePokemon? {
        payload[key].flatMap(TradePokemon.init(stored:))
    }

    public static func pokemonEvolved(pokemonID: UUID, toSpeciesID: Int,
                                      stageIndex: Int, path: [Int]) -> CanonicalValue {
        .object([
            "pokemonId": .string(pokemonID.ptbString),
            "toSpeciesId": .int(toSpeciesID),
            "stageIndex": .int(stageIndex),
            "path": .ints(path),
        ])
    }

    public static func pokemonGraduated(pokemonID: UUID, finalSpeciesID: Int,
                                        atMs: Int64) -> CanonicalValue {
        .object([
            "pokemonId": .string(pokemonID.ptbString),
            "finalSpeciesId": .int(finalSpeciesID),
            "atMs": .int(atMs),
        ])
    }

    /// A companion thrown away by buying a fresh egg. Not a graduation: the
    /// Pokedex is untouched, matching what both apps already do.
    public static func pokemonDiscarded(pokemonID: UUID, reason: String) -> CanonicalValue {
        .object(["pokemonId": .string(pokemonID.ptbString), "reason": .string(reason)])
    }

    /// Progress applied to a companion, carrying the *resulting* position.
    ///
    /// The resulting fraction is recorded rather than recomputed for the same
    /// reason hatch results are: the two platforms have different stage
    /// thresholds, and a peer replaying this must land where the originating
    /// device actually landed.
    public static func pokemonProgressed(pokemonID: UUID, amount: Int,
                                         stageIndexAfter: Int,
                                         stageProgressPpmAfter: Int) -> CanonicalValue {
        .object([
            "pokemonId": .string(pokemonID.ptbString),
            "amount": .int(amount),
            "stageIndexAfter": .int(stageIndexAfter),
            "stageProgressPpmAfter": .int(PortableBalance.clampPpm(stageProgressPpmAfter)),
        ])
    }

    public static func pokemonPinned(speciesID: Int?) -> CanonicalValue {
        .object(["speciesId": speciesID.map { CanonicalValue.int($0) } ?? .null])
    }

    // MARK: shop & items

    public static func shopPurchased(purchaseID: UUID, item: String, price: Int,
                                     eggTier: PortableRarity? = nil) -> CanonicalValue {
        .object([
            "purchaseId": .string(purchaseID.ptbString),
            "item": .string(item),
            "price": .int(price),
            "eggTier": eggTier.map { CanonicalValue.string($0.rawValue) } ?? .null,
        ])
    }

    public static func shopPurchaseReverted(purchaseID: UUID, reason: String) -> CanonicalValue {
        .object(["purchaseId": .string(purchaseID.ptbString), "reason": .string(reason)])
    }

    public static func itemUsed(item: String, count: Int, pokemonID: UUID? = nil,
                                natureAfter: String? = nil) -> CanonicalValue {
        var payload: [String: CanonicalValue] = [
            "item": .string(item), "count": .int(max(1, count))]
        if let pokemonID { payload["pokemonId"] = .string(pokemonID.ptbString) }
        if let natureAfter { payload["natureAfter"] = .string(natureAfter) }
        return .object(payload)
    }

    public static func itemGranted(grantID: String, item: String, count: Int) -> CanonicalValue {
        .object(["grantId": .string(grantID), "item": .string(item), "count": .int(max(1, count))])
    }

    // MARK: trade

    /// Everything another device needs to reconcile around a finished trade.
    ///
    /// `knownWatermarks` is the load-bearing field. It records what the trading
    /// device had already merged at the moment it committed, which is how a
    /// stale peer later tells apart "progress that went away with the Pokemon"
    /// from "progress I earned that the trading device never saw" — only the
    /// latter becomes recovery XP.
    public static func tradeCommitted(tradeID: UUID, proposalHash: String,
                                      removed: [UUID], received: [TradePokemon],
                                      tokensSent: Int, tokensReceived: Int,
                                      itemsSent: PortableInventory = PortableInventory(),
                                      itemsReceived: PortableInventory = PortableInventory(),
                                      remoteTrainerID: UUID?, remoteDisplayName: String,
                                      commitCertificateHex: String,
                                      knownWatermarks: DeviceWatermarks,
                                      protocolVersion: Int, committedAtMs: Int64) -> CanonicalValue {
        .object([
            "tradeId": .string(tradeID.ptbString),
            "proposalHash": .string(proposalHash),
            "pokemonRemoved": .strings(removed.map(\.ptbString).sorted()),
            "pokemonReceived": .array(received
                .sorted { $0.id.ptbString < $1.id.ptbString }
                .map(\.stored)),
            "tokensSent": .int(tokensSent),
            "tokensReceived": .int(tokensReceived),
            "itemsSent": itemsSent.canonical,
            "itemsReceived": itemsReceived.canonical,
            "remoteTrainerId": remoteTrainerID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "remoteDisplayName": .string(remoteDisplayName),
            "commitCertificate": .string(commitCertificateHex),
            "knownWatermarks": knownWatermarks.canonical,
            "protocolVersion": .int(protocolVersion),
            "committedAtMs": .int(committedAtMs),
        ])
    }

    public static func tradePrepared(tradeID: UUID, proposalHash: String,
                                     reservedPokemon: [UUID], reservedTokens: Int,
                                     reservedItems: PortableInventory = PortableInventory()) -> CanonicalValue {
        .object([
            "tradeId": .string(tradeID.ptbString),
            "proposalHash": .string(proposalHash),
            "reservedPokemon": .strings(reservedPokemon.map(\.ptbString).sorted()),
            "reservedTokens": .int(reservedTokens),
            "reservedItems": reservedItems.canonical,
        ])
    }

    // MARK: currency & recovery

    public static func currencyAdjustment(amount: Int, reason: String) -> CanonicalValue {
        .object(["amount": .int(amount), "reason": .string(reason)])
    }

    /// Consumes pending recovery credit and puts it into a live companion.
    public static func progressionRecovery(amount: Int, appliedToPokemonID: UUID?,
                                           appliedToEgg: Bool) -> CanonicalValue {
        .object([
            "amount": .int(amount),
            "appliedToPokemonId": appliedToPokemonID.map { CanonicalValue.string($0.ptbString) } ?? .null,
            "appliedToEgg": .bool(appliedToEgg),
        ])
    }

    // MARK: devices

    public static func devicePaired(_ device: PortableDeviceRecord) -> CanonicalValue {
        .object(["device": device.canonical])
    }

    public static func deviceRevoked(deviceID: UUID, reason: String) -> CanonicalValue {
        .object(["deviceId": .string(deviceID.ptbString), "reason": .string(reason)])
    }
}
