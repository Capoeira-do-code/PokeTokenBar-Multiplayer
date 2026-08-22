import Foundation

/// Folds a ledger into the one game state every peer must agree on.
///
/// The whole design rests on refusing to answer "which save is newer". Two
/// machines used independently for a week both hold real progress, and picking a
/// winner throws half of it away. Instead each domain gets an explicit rule:
///
/// | domain              | rule                                                    |
/// |---------------------|---------------------------------------------------------|
/// | coding usage        | union of unique contribution ids                        |
/// | Pokedex history     | union — a trade never un-discovers a species            |
/// | trade history       | union by `tradeId`                                      |
/// | committed trades    | authoritative; they bind another trainer                |
/// | owned Pokemon       | ever-created minus ever-removed, keyed by immutable UUID |
/// | inventory           | rebuilt from purchase/grant/use events                  |
/// | game currency       | rebuilt from the ledger, floored at zero by reverting   |
/// | UI preferences      | never here — they stay device-local                     |
///
/// Every pass is order-independent: they compute over *sets*, so two peers that
/// received the same events in different orders still land on the same bytes.
public enum Reconciler {

    public struct Result: Equatable, Sendable {
        public var state: CanonicalGameState
        public var notes: [ReconciliationNote]
    }

    public static func reconcile(ledger: EventLedger, profileID: UUID) -> Result {
        var state = CanonicalGameState(profileID: profileID)
        var notes: [ReconciliationNote] = []
        let events = ledger.ordered

        applyUsage(events, ledger: ledger, into: &state, notes: &notes)
        let ownership = applyOwnership(events, into: &state)
        applyPokemonLifecycle(events, ownership: ownership, into: &state)
        applyPokemonItemEffects(events, ownership: ownership, into: &state)
        applyDex(events, into: &state)
        applyRecovery(events, ownership: ownership, into: &state, notes: &notes)
        applyTradesAndShop(events, into: &state, notes: &notes)
        applyInventory(events, into: &state)
        applyDevices(events, into: &state)
        applyActiveCompanion(events, ownership: ownership, into: &state, notes: &notes)
        applyPin(events, into: &state)

        state.notes = notes
        return Result(state: state, notes: notes)
    }

    private static func applyPokemonLifecycle(
        _ events: [SyncEvent], ownership: Ownership,
        into state: inout CanonicalGameState
    ) {
        for event in events.sorted(by: SyncEvent.canonicalOrder) {
            guard let pokemonID = event.payload.uuidOrNil("pokemonId"),
                  ownership.owned.contains(pokemonID),
                  var pokemon = state.collection[pokemonID] else { continue }
            switch event.type {
            case .pokemonEvolved:
                pokemon.stageIndex = max(0, event.payload.int("stageIndex"))
                let species = event.payload.int("toSpeciesId")
                if species > 0 { pokemon.currentSpeciesID = species }
                let path = event.payload.intList("path")
                if !path.isEmpty { pokemon.evolutionPath = path }
            case .pokemonGraduated:
                pokemon.graduated = true
                let species = event.payload.int("finalSpeciesId")
                if species > 0 {
                    pokemon.currentSpeciesID = species
                    pokemon.finalSpeciesID = species
                }
                pokemon.stageIndex = max(pokemon.stageIndex,
                                         max(0, pokemon.evolutionPath.count - 1))
            default:
                continue
            }
            state.collection[pokemonID] = pokemon
        }
    }

    /// Random item actions carry their resulting value. Reconciliation applies
    /// that value and never rolls the RNG again on the receiving platform.
    private static func applyPokemonItemEffects(
        _ events: [SyncEvent], ownership: Ownership,
        into state: inout CanonicalGameState
    ) {
        for event in events.sorted(by: SyncEvent.canonicalOrder) where event.type == .itemUsed {
            guard let pokemonID = event.payload.uuidOrNil("pokemonId"),
                  ownership.owned.contains(pokemonID),
                  var pokemon = state.collection[pokemonID],
                  let nature = event.payload.strOrNil("natureAfter"), !nature.isEmpty else { continue }
            pokemon.nature = nature
            state.collection[pokemonID] = pokemon
        }
    }

    // MARK: usage

    /// Union of unique contribution ids.
    ///
    /// Where the same id turns up twice with different amounts, the larger wins:
    /// a streaming call is logged repeatedly as its output grows, and the
    /// biggest observation is the finished one. Both apps' own log readers
    /// already resolve it this way.
    private static func applyUsage(_ events: [SyncEvent], ledger: EventLedger,
                                   into state: inout CanonicalGameState,
                                   notes: inout [ReconciliationNote]) {
        var byContribution: [UUID: Int] = [:]
        var duplicates = 0
        for event in events where event.type == .usageAccrued {
            for contribution in EventPayload.contributions(in: event.payload) {
                if let existing = byContribution[contribution.id] {
                    duplicates += 1
                    byContribution[contribution.id] = max(existing, contribution.amount)
                } else {
                    byContribution[contribution.id] = contribution.amount
                }
            }
        }
        var earned = byContribution.values.reduce(0, +) + ledger.compactedUsage
        for event in events where event.type == .usageCompacted {
            earned += Int(event.payload.int64OrNil("amount") ?? 0)
        }
        state.wallet.earned = earned
        if duplicates > 0 {
            notes.append(ReconciliationNote(
                kind: .duplicateUsageIgnored,
                message: "\(duplicates) coding usage record(s) were seen by more than one device and counted once.",
                amount: duplicates))
        }
    }

    // MARK: ownership

    /// Who exists, who was removed, and why.
    struct Ownership: Equatable {
        /// Every Pokemon that has ever been created or received.
        var everExisted: [UUID: TradePokemon] = [:]
        /// Removed by a committed trade, mapped to the trade that took it.
        var tradedAway: [UUID: SyncEvent] = [:]
        /// Thrown away by the owner (a fresh-egg reroll).
        var discarded: Set<UUID> = []

        var owned: Set<UUID> {
            Set(everExisted.keys).subtracting(tradedAway.keys).subtracting(discarded)
        }
    }

    /// Ownership as a set computation, not a replay.
    ///
    /// Deliberately order-independent: a trade event can arrive before the hatch
    /// that created the Pokemon it removes, because they came from different
    /// devices. Computing "ever existed minus ever removed" gives the same
    /// answer either way, which a sequential replay would not.
    private static func applyOwnership(_ events: [SyncEvent],
                                       into state: inout CanonicalGameState) -> Ownership {
        var ownership = Ownership()

        for event in events {
            switch event.type {
            case .pokemonHatched:
                if let mon = EventPayload.pokemon(in: event.payload) {
                    ownership.everExisted[mon.id] = mon
                }
            case .tradeCommitted:
                for raw in event.payload.list("pokemonReceived") {
                    if let mon = TradePokemon(stored: raw) { ownership.everExisted[mon.id] = mon }
                }
            default:
                break
            }
        }

        // Removals in their own pass so they cannot depend on arrival order.
        for event in events {
            switch event.type {
            case .tradeCommitted:
                for raw in event.payload.list("pokemonRemoved") {
                    guard let id = raw.stringValue.flatMap(UUID.init(uuidString:)) else { continue }
                    ownership.tradedAway[id] = event
                }
            case .pokemonDiscarded:
                if let id = event.payload.uuidOrNil("pokemonId") { ownership.discarded.insert(id) }
            default:
                break
            }
        }

        // Evolutions and graduations mutate what survived.
        for event in events.sorted(by: SyncEvent.canonicalOrder) {
            switch event.type {
            case .pokemonEvolved:
                guard let id = event.payload.uuidOrNil("pokemonId"),
                      var mon = ownership.everExisted[id] else { continue }
                mon.currentSpeciesID = event.payload.int("toSpeciesId", mon.currentSpeciesID)
                mon.stageIndex = event.payload.int("stageIndex", mon.stageIndex)
                let path = event.payload.intList("path")
                if !path.isEmpty { mon.evolutionPath = path }
                ownership.everExisted[id] = mon
            case .pokemonGraduated:
                guard let id = event.payload.uuidOrNil("pokemonId"),
                      var mon = ownership.everExisted[id] else { continue }
                mon.graduated = true
                mon.finalSpeciesID = event.payload.int("finalSpeciesId", mon.finalSpeciesID)
                mon.currentSpeciesID = mon.finalSpeciesID
                if mon.caughtAtMs == nil { mon.caughtAtMs = event.payload.int64OrNil("atMs") }
                ownership.everExisted[id] = mon
            default:
                break
            }
        }

        for id in ownership.owned {
            state.collection[id] = ownership.everExisted[id]
        }
        return ownership
    }

    // MARK: Pokedex history

    /// Union, and only ever union.
    ///
    /// Trading a Dragonite away removes it from the collection; it must not
    /// remove the fact that Dratini, Dragonair and Dragonite were once
    /// obtained, or a trade would silently roll back Pokedex completion.
    private static func applyDex(_ events: [SyncEvent], into state: inout CanonicalGameState) {
        func record(_ speciesID: Int, shiny: Bool, atMs: Int64?) {
            guard speciesID > 0 else { return }
            let incoming = PortableDexRecord(speciesID: speciesID, shiny: shiny,
                                             count: 1, firstSeenMs: atMs)
            if let existing = state.dex[speciesID] {
                state.dex[speciesID] = PortableDexRecord(
                    speciesID: speciesID,
                    shiny: existing.shiny || shiny,
                    count: existing.count + 1,
                    firstSeenMs: [existing.firstSeenMs, atMs].compactMap { $0 }.min())
            } else {
                state.dex[speciesID] = incoming
            }
        }

        for event in events.sorted(by: SyncEvent.canonicalOrder) {
            switch event.type {
            case .pokemonHatched:
                guard let mon = EventPayload.pokemon(in: event.payload) else { continue }
                // Every form the Pokemon has actually reached counts as
                // obtained, not just the one it hatched as. A companion that
                // arrives mid-line — imported, or received in a trade — has
                // genuinely been each of its earlier forms, and recording only
                // the base would drop them from the Pokedex the moment it was
                // traded away.
                let realised = mon.evolutionPath.isEmpty
                    ? [mon.baseSpeciesID]
                    : Array(mon.evolutionPath.prefix(mon.stageIndex + 1))
                for species in realised {
                    record(species, shiny: mon.isShiny, atMs: mon.caughtAtMs ?? event.timestampMs)
                }
            case .pokemonEvolved:
                let shiny = state.collection[event.payload.uuidOrNil("pokemonId") ?? UUID()]?.isShiny ?? false
                record(event.payload.int("toSpeciesId"), shiny: shiny, atMs: event.timestampMs)
            case .tradeCommitted:
                // A received Pokemon's whole realised line counts as discovered.
                for raw in event.payload.list("pokemonReceived") {
                    guard let mon = TradePokemon(stored: raw) else { continue }
                    for species in mon.evolutionPath {
                        record(species, shiny: mon.isShiny, atMs: mon.caughtAtMs ?? event.timestampMs)
                    }
                }
            default:
                break
            }
        }
    }

    // MARK: stale progression -> recovery XP

    /// Turn progress that lost its Pokemon into credit for a live one.
    ///
    /// The distinction that matters: progress the *trading* device had already
    /// counted went away with the Pokemon and must not come back, or currency
    /// and progression would be duplicated across the trade. Progress the
    /// trading device had never seen — earned on a stale peer after the trade
    /// happened, in its own timeline — is legitimate coding work that simply
    /// landed on a Pokemon that no longer exists.
    ///
    /// `knownWatermarks` on the commit event separates the two without any
    /// appeal to wall-clock time: if the committing device's vector already
    /// covered that progression event, it was accounted for; if not, it was not.
    ///
    /// A discarded Pokemon earns nothing back. Buying a fresh egg already means
    /// "throw this one away, growth included" on both platforms.
    private static func applyRecovery(_ events: [SyncEvent], ownership: Ownership,
                                      into state: inout CanonicalGameState,
                                      notes: inout [ReconciliationNote]) {
        let owned = ownership.owned
        var recovered = 0
        var affected: Set<UUID> = []

        for event in events where event.type == .pokemonProgressed {
            guard let target = event.payload.uuidOrNil("pokemonId"), !owned.contains(target) else { continue }
            guard let trade = ownership.tradedAway[target] else { continue }   // discarded earns nothing
            let vector = DeviceWatermarks(stored: trade.payload["knownWatermarks"] ?? .object([:]))
            guard !vector.covers(event) else { continue }                     // already priced into the trade
            recovered += max(0, event.payload.int("amount"))
            affected.insert(target)
        }

        // Credit already re-homed by a device that got here first.
        var consumed = 0
        for event in events where event.type == .progressionRecovery {
            consumed += max(0, event.payload.int("amount"))
        }

        state.pendingRecoveryXP = max(0, recovered - consumed)

        for id in affected.sorted(by: { $0.ptbString < $1.ptbString }) {
            notes.append(ReconciliationNote(
                kind: .pokemonTradedElsewhere,
                message: "A Pokemon was traded away from another device while this one was offline, so it has been removed here.",
                subjectID: id))
        }
        if state.pendingRecoveryXP > 0 {
            notes.append(ReconciliationNote(
                kind: .progressionRecovered,
                message: "\(state.pendingRecoveryXP) tokens of progress made on a Pokemon that had already been traded away will be transferred to your current Pokemon.",
                amount: state.pendingRecoveryXP))
        }
    }

    // MARK: trades, then the shop

    /// Committed trades bind another trainer, so they are applied first and
    /// never rolled back. Purchases are then replayed against what is left, and
    /// any that no longer fit are reverted.
    ///
    /// Purchases are ordered by `(deviceId, deviceSequence)` — the same
    /// canonical order used everywhere else. Wall-clock time is deliberately not
    /// consulted: a device with a wrong date would otherwise get to decide whose
    /// purchase survives.
    ///
    /// Only as many purchases are reverted as it takes to reach a non-negative
    /// balance. Two devices that each bought something affordable both keep it.
    private static func applyTradesAndShop(_ events: [SyncEvent],
                                           into state: inout CanonicalGameState,
                                           notes: inout [ReconciliationNote]) {
        var sent = 0, received = 0
        for event in events where event.type == .tradeCommitted {
            guard let tradeID = event.payload.uuidOrNil("tradeId") else { continue }
            // Union by tradeId: the same commit replayed from two peers is one
            // trade, and applying it twice is what would duplicate currency.
            guard state.trades[tradeID] == nil else { continue }
            let tokensSent = max(0, event.payload.int("tokensSent"))
            let tokensReceived = max(0, event.payload.int("tokensReceived"))
            let itemsSent = PortableInventory(
                stored: event.payload["itemsSent"] ?? .object([:]))
            let itemsReceived = PortableInventory(
                stored: event.payload["itemsReceived"] ?? .object([:]))
            sent += tokensSent
            received += tokensReceived
            state.trades[tradeID] = PortableTradeRecord(
                tradeID: tradeID,
                committedAtMs: event.payload.int64OrNil("committedAtMs") ?? event.timestampMs,
                remoteTrainerID: event.payload.uuidOrNil("remoteTrainerId"),
                remoteDisplayName: event.payload.str("remoteDisplayName"),
                pokemonSent: event.payload.list("pokemonRemoved")
                    .compactMap { $0.stringValue.flatMap(UUID.init(uuidString:)) },
                pokemonReceived: event.payload.list("pokemonReceived")
                    .compactMap { TradePokemon(stored: $0)?.id },
                tokensSent: tokensSent, tokensReceived: tokensReceived,
                itemsSent: itemsSent, itemsReceived: itemsReceived,
                protocolVersion: event.payload.int("protocolVersion", 1))
        }
        state.wallet.tradeSent = sent
        state.wallet.tradeReceived = received

        for event in events where event.type == .currencyAdjustment {
            state.wallet.adjustments += event.payload.int("amount")
        }

        var explicitlyReverted: Set<UUID> = []
        for event in events where event.type == .shopPurchaseReverted {
            if let id = event.payload.uuidOrNil("purchaseId") { explicitlyReverted.insert(id) }
        }

        var spent = 0
        var autoReverted: [(id: UUID, item: String, price: Int)] = []
        for event in events.sorted(by: SyncEvent.canonicalOrder) where event.type == .shopPurchased {
            guard let id = event.payload.uuidOrNil("purchaseId") else { continue }
            if explicitlyReverted.contains(id) { continue }
            let price = max(0, event.payload.int("price"))
            state.wallet.shopSpent = spent + price
            if state.wallet.spendable < 0 {
                autoReverted.append((id, event.payload.str("item"), price))
                continue                                   // leave `spent` where it was
            }
            spent += price
        }
        state.wallet.shopSpent = spent
        state.revertedPurchaseIDs = explicitlyReverted.union(autoReverted.map(\.id))

        for reverted in autoReverted {
            notes.append(ReconciliationNote(
                kind: .purchaseReverted,
                message: "The \(reverted.item) purchase was reverted because \(reverted.price) game tokens had already been committed in a trade from another device.",
                subjectID: reverted.id, amount: reverted.price))
        }
    }

    // MARK: inventory

    /// Rebuilt from events rather than carried as a count, so a reverted
    /// purchase takes its item with it without anyone having to remember to
    /// subtract one.
    private static func applyInventory(_ events: [SyncEvent], into state: inout CanonicalGameState) {
        var counts: [String: Int] = [:]
        var seenGrants: Set<String> = []
        var seenTrades: Set<UUID> = []

        for event in events.sorted(by: SyncEvent.canonicalOrder) {
            switch event.type {
            case .shopPurchased:
                guard let id = event.payload.uuidOrNil("purchaseId"),
                      !state.revertedPurchaseIDs.contains(id) else { continue }
                let item = event.payload.str("item")
                if item.hasPrefix("egg") { continue }     // eggs are an action, not stock
                counts[item, default: 0] += 1
            case .itemGranted:
                // Grants carry their own id so the same limit window paying out
                // on two devices is still one candy.
                let grantID = event.payload.str("grantId")
                guard !grantID.isEmpty, seenGrants.insert(grantID).inserted else { continue }
                counts[event.payload.str("item"), default: 0] += max(1, event.payload.int("count"))
            case .itemUsed:
                counts[event.payload.str("item"), default: 0] -= max(1, event.payload.int("count"))
            case .tradeCommitted:
                guard let tradeID = event.payload.uuidOrNil("tradeId"),
                      seenTrades.insert(tradeID).inserted else { continue }
                let sent = PortableInventory(
                    stored: event.payload["itemsSent"] ?? .object([:]))
                let received = PortableInventory(
                    stored: event.payload["itemsReceived"] ?? .object([:]))
                counts["rare_candy", default: 0] += received.rareCandy - sent.rareCandy
                counts["mint", default: 0] += received.mint - sent.mint
                counts["shiny_charm", default: 0] += received.shinyCharm - sent.shinyCharm
            default:
                break
            }
        }

        state.inventory = PortableInventory(
            rareCandy: max(0, counts["rare_candy"] ?? 0),
            mint: max(0, counts["mint"] ?? 0),
            shinyCharm: max(0, counts["shiny_charm"] ?? 0))
    }

    // MARK: devices

    private static func applyDevices(_ events: [SyncEvent], into state: inout CanonicalGameState) {
        for event in events.sorted(by: SyncEvent.canonicalOrder) {
            switch event.type {
            case .devicePaired:
                guard let raw = event.payload["device"],
                      let device = PortableDeviceRecord(stored: raw) else { continue }
                state.devices[device.deviceID] = device
            case .deviceRevoked:
                guard let id = event.payload.uuidOrNil("deviceId") else { continue }
                // Revocation keeps the row. Deleting it would strand the
                // watermark for events the device legitimately contributed.
                state.devices[id] = (state.devices[id] ?? PortableDeviceRecord(
                    deviceID: id, displayName: "", platform: .macOS)).revoking()
            default:
                break
            }
        }
    }

    // MARK: active companion

    /// Pick the companion, and make sure it is one that still exists.
    ///
    /// If the device's own active Pokemon was traded away by a peer, another
    /// device's valid companion is adopted; failing that the profile falls back
    /// to an egg. The choice runs over canonical order so every peer picks the
    /// same one — arbitrary, but identical everywhere, which is what the state
    /// hash requires.
    private static func applyActiveCompanion(_ events: [SyncEvent], ownership: Ownership,
                                             into state: inout CanonicalGameState,
                                             notes: inout [ReconciliationNote]) {
        var candidate: UUID?
        var progressPpm = 0
        var stageProgress: [UUID: (stage: Int, ppm: Int)] = [:]

        for event in events.sorted(by: SyncEvent.canonicalOrder) {
            switch event.type {
            case .pokemonHatched:
                if let mon = EventPayload.pokemon(in: event.payload) { candidate = mon.id }
            case .pokemonProgressed:
                guard let id = event.payload.uuidOrNil("pokemonId") else { continue }
                stageProgress[id] = (
                    event.payload.int("stageIndexAfter"),
                    PortableBalance.clampPpm(event.payload.int("stageProgressPpmAfter")))
            case .pokemonEvolved:
                if let id = event.payload.uuidOrNil("pokemonId") {
                    let evolvedStage = event.payload.int("stageIndex")
                    if stageProgress[id]?.stage != evolvedStage {
                        stageProgress[id] = (evolvedStage, 0)
                    }
                }
            case .pokemonGraduated, .pokemonDiscarded:
                if event.payload.uuidOrNil("pokemonId") == candidate { candidate = nil }
            default:
                break
            }
        }

        let live = ownership.owned.filter { state.collection[$0]?.graduated == false }
        if let chosen = candidate, live.contains(chosen) {
            state.activePokemonID = chosen
        } else {
            let replacement = live.sorted { $0.ptbString < $1.ptbString }.last
            if candidate != nil && replacement != candidate {
                notes.append(ReconciliationNote(
                    kind: .activeCompanionReplaced,
                    message: replacement == nil
                        ? "Your current Pokemon is no longer available, so you are back to an egg."
                        : "Your current Pokemon is no longer available; a Pokemon from another device has taken its place.",
                    subjectID: replacement))
            }
            state.activePokemonID = replacement
        }

        if let active = state.activePokemonID { progressPpm = stageProgress[active]?.ppm ?? 0 }
        state.activeStageProgressPpm = progressPpm
        if state.activePokemonID == nil { state.egg = state.egg ?? PortableEgg(progressPpm: 0) }
    }

    private static func applyPin(_ events: [SyncEvent], into state: inout CanonicalGameState) {
        for event in events.sorted(by: SyncEvent.canonicalOrder) where event.type == .pokemonPinned {
            state.pinnedSpeciesID = event.payload.intOrNil("speciesId")
        }
        // A pin only survives if the species is still somewhere in the Pokedex.
        if let pinned = state.pinnedSpeciesID, state.dex[pinned] == nil {
            state.pinnedSpeciesID = nil
        }
    }
}
