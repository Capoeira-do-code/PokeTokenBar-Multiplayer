import Foundation

/// Explicit conversion between the two native saves and the portable format.
///
/// Not a field copy. The two apps disagree about almost everything structural:
///
/// - macOS keeps a list of graduated `DexEntry` records (each already carrying a
///   UUID); Windows keeps an aggregate species map plus an id-less `catch_log`.
/// - macOS measures companion progress per stage and resets it on evolution;
///   Windows measures it cumulatively from the hatch.
/// - macOS has four rarity grades, Windows five.
/// - macOS's wallet is `usedSinceInstall - spentTokens`; Windows's is
///   `lifetime - currency_anchor - spent`.
///
/// So each direction is written out. Where something cannot survive the trip it
/// is recorded in `conversionNotes` and surfaced in the import preview rather
/// than dropped quietly.
public enum SaveConverter {

    public struct Conversion: Sendable {
        public var save: PortableSave
        public var notes: [String]
    }

    /// Windows `catch_log` rows have no id of their own.
    ///
    /// One is derived from the row's *content* so that two machines importing
    /// the same Windows save independently agree on which Pokemon is which — a
    /// random UUID here would make the same Dragonite two different Pokemon and
    /// break the one-owner invariant the moment they synced.
    ///
    /// The index is a tie-break for genuinely identical rows (same species, same
    /// second, same nature), which the log can contain.
    public static func derivedPokemonID(profileID: UUID, caughtAt: String, finalID: Int,
                                        line: [Int], nature: String, shiny: Bool,
                                        duplicateIndex: Int) -> UUID {
        let name = [profileID.ptbString, caughtAt, String(finalID),
                    line.map(String.init).joined(separator: "."),
                    nature, shiny ? "1" : "0", String(duplicateIndex)].joined(separator: "|")
        return DerivedUUID.derive(namespace: "ptb.pokemon.v1", name: name)
    }

    /// macOS's active companion has no stored id either — the app only ever had
    /// one at a time, so it never needed one. Derived the same way, from the
    /// fields that identify that individual.
    public static func derivedActiveID(profileID: UUID, baseID: Int, path: [Int],
                                       nature: String, shiny: Bool) -> UUID {
        let name = ["active", profileID.ptbString, String(baseID),
                    path.map(String.init).joined(separator: "."),
                    nature, shiny ? "1" : "0"].joined(separator: "|")
        return DerivedUUID.derive(namespace: "ptb.pokemon.v1", name: name)
    }

    // MARK: macOS -> portable

    /// Read a macOS save — either a bare `companion-state.json` or the state
    /// inside a `poketokenbar.save` envelope — into the portable model.
    public static func fromMac(stateObject state: [String: Any],
                               identity: PortableIdentity,
                               appVersion: String,
                               sourceDevice: String,
                               exportedAtMs: Int64) -> Conversion {
        var notes: [String] = []
        var collection: [TradePokemon] = []
        var dex: [Int: PortableDexRecord] = [:]

        // Graduated lines. `DexEntry.id` is already a UUID string, so ownership
        // ids survive a macOS round trip untouched.
        for entry in NativeJSON.dicts(state, "dex") {
            let chain = NativeJSON.ints(entry, "chainOrder")
            let baseID = NativeJSON.int(entry, "baseID", chain.first ?? 0)
            let finalID = NativeJSON.int(entry, "finalID", chain.last ?? baseID)
            let shiny = NativeJSON.bool(entry, "isShiny")
            let caughtMs = NativeJSON.macDateMs(entry, "caughtAt")
            let id = (NativeJSON.stringOrNil(entry, "id").flatMap(UUID.init(uuidString:)))
                ?? derivedPokemonID(profileID: identity.profileID,
                                    caughtAt: String(caughtMs ?? 0), finalID: finalID,
                                    line: chain, nature: NativeJSON.string(entry, "nature"),
                                    shiny: shiny, duplicateIndex: collection.count)
            // A released companion remains in the Pokédex, but is no longer owned.
            if entry["releasedAt"] == nil {
                collection.append(TradePokemon(
                    id: id, baseSpeciesID: baseID, currentSpeciesID: finalID, finalSpeciesID: finalID,
                    evolutionPath: chain, plannedPath: chain,
                    stageIndex: max(0, chain.count - 1), isShiny: shiny,
                    nature: NativeJSON.stringOrNil(entry, "nature"),
                    rarity: PortableRarity.fromMac(NativeJSON.string(entry, "rarity", "common")),
                    caughtAtMs: caughtMs, originalTrainerID: identity.trainerID,
                    originalPlatform: .macOS, graduated: true,
                    names: NativeJSON.intKeyedNames(entry["names"])))
            }
            for species in chain {
                let existing = dex[species]
                dex[species] = PortableDexRecord(
                    speciesID: species, shiny: (existing?.shiny ?? false) || shiny,
                    count: (existing?.count ?? 0) + 1,
                    firstSeenMs: [existing?.firstSeenMs, caughtMs].compactMap { $0 }.min())
            }
        }

        // The companion being raised, if any.
        var active: PortableActiveCompanion?
        if let mon = state["active"] as? [String: Any] {
            let path = NativeJSON.ints(mon, "pathIDs")
            let planned = NativeJSON.ints(mon, "plannedPathIDs").isEmpty
                ? path : NativeJSON.ints(mon, "plannedPathIDs")
            let stageIndex = max(0, min(NativeJSON.int(mon, "stageIndex"), max(0, path.count - 1)))
            let baseID = NativeJSON.int(mon, "baseID", path.first ?? 0)
            let rarity = PortableRarity.fromMac(NativeJSON.string(mon, "rarity", "common"))
            let shiny = NativeJSON.bool(mon, "isShiny")
            let nature = NativeJSON.stringOrNil(mon, "nature")
            let totalForms = max(1, NativeJSON.int(mon, "totalForms", max(1, planned.count)))
            let usedAtStage = max(0, NativeJSON.int(mon, "usedAtStage"))
            let threshold = PortableBalance.Mac.phaseThreshold(
                rarity: rarity, totalForms: totalForms, stageIndex: stageIndex)
            let ppm = PortableBalance.progressPpm(current: usedAtStage, stageStart: 0, stageEnd: threshold)

            let id = NativeJSON.stringOrNil(mon, "id").flatMap(UUID.init(uuidString:))
                ?? derivedActiveID(profileID: identity.profileID, baseID: baseID,
                                   path: planned, nature: nature ?? "", shiny: shiny)
            collection.append(TradePokemon(
                id: id, baseSpeciesID: baseID,
                currentSpeciesID: path.indices.contains(stageIndex) ? path[stageIndex] : baseID,
                finalSpeciesID: planned.last ?? baseID,
                evolutionPath: path, plannedPath: planned, stageIndex: stageIndex,
                isShiny: shiny, nature: nature, rarity: rarity,
                caughtAtMs: nil, originalTrainerID: identity.trainerID,
                originalPlatform: .macOS, graduated: false))
            active = PortableActiveCompanion(pokemonID: id, stageProgressPpm: ppm,
                                             nativeStageTokens: usedAtStage, nativePlatform: .macOS)
            for species in path.prefix(stageIndex + 1) where dex[species] == nil {
                dex[species] = PortableDexRecord(speciesID: species, shiny: shiny, count: 1)
            }
            if NativeJSON.intOrNil(mon, "dittoDisguise") != nil {
                notes.append("A disguised Ditto keeps its identity, but the disguise is a macOS-only effect and will not display on Windows.")
            }
        }

        // The egg, if there is no companion.
        var egg: PortableEgg?
        if active == nil {
            let used = max(0, NativeJSON.int(state, "eggUsage"))
            egg = PortableEgg(
                progressPpm: PortableBalance.progressPpm(
                    current: used, stageStart: 0, stageEnd: PortableBalance.Mac.eggHatchThreshold),
                tierFloor: NativeJSON.stringOrNil(state, "eggTier").map(PortableRarity.fromMac),
                pendingHatchSpeciesID: NativeJSON.intOrNil(state, "pendingHatchID"),
                nativeTokens: used, nativePlatform: .macOS)
        }

        let inventoryRaw = (state["inventory"] as? [String: Any]) ?? [:]
        let inventory = PortableInventory(
            rareCandy: NativeJSON.int(inventoryRaw, "rareCandy"),
            mint: NativeJSON.int(inventoryRaw, "mint"),
            shinyCharm: NativeJSON.int(inventoryRaw, "shinyCharm"))

        // macOS folds trade credit into a single field it did not use to have;
        // absent means zero, which is exactly right for a pre-trading save.
        let wallet = PortableWallet(
            earned: max(0, NativeJSON.int(state, "usedSinceInstall")),
            shopSpent: max(0, NativeJSON.int(state, "spentTokens")),
            tradeReceived: max(0, NativeJSON.int(state, "tradeCredits")),
            tradeSent: max(0, -max(Int.min + 1, NativeJSON.int(state, "tradeCredits"))))

        let payload = PortableSave.Payload(
            identity: identity,
            devices: [PortableDeviceRecord(deviceID: identity.deviceID,
                                           displayName: identity.displayName ?? sourceDevice,
                                           platform: .macOS)],
            collection: collection, active: active, egg: egg,
            dex: Array(dex.values), inventory: inventory, wallet: wallet,
            pinnedSpeciesID: NativeJSON.intOrNil(state, "representativeSpeciesID"),
            tradeHistory: [], ledger: EventLedger())

        if NativeJSON.stringOrNil(state, "language") != nil {
            notes.append("Interface language stays with each device and was not exported.")
        }

        return Conversion(save: PortableSave(appVersion: appVersion, sourcePlatform: .macOS,
                                             sourceDevice: sourceDevice, exportedAtMs: exportedAtMs,
                                             payload: payload, conversionNotes: notes),
                          notes: notes)
    }

    // MARK: Windows -> portable

    public static func fromWindows(stateObject state: [String: Any],
                                   identity: PortableIdentity,
                                   appVersion: String,
                                   sourceDevice: String,
                                   exportedAtMs: Int64,
                                   lifetimeTokens: Int) -> Conversion {
        var notes: [String] = []
        var collection: [TradePokemon] = []
        var dex: [Int: PortableDexRecord] = [:]

        // The aggregate Pokedex is *history*, not ownership. It is read into the
        // Dex and never into the collection: an aggregate count cannot say which
        // individual Pokemon you hold, which is the whole reason the collection
        // exists.
        if let pokedex = state["pokedex"] as? [String: Any] {
            for (key, value) in pokedex {
                guard let species = Int(key), let record = value as? [String: Any] else { continue }
                dex[species] = PortableDexRecord(
                    speciesID: species, shiny: NativeJSON.bool(record, "shiny"),
                    count: max(0, NativeJSON.int(record, "count")))
            }
        }

        // `catch_log` rows *are* individuals, so they become owned Pokemon.
        var usedIDs: [String: Int] = [:]
        for row in NativeJSON.dicts(state, "catch_log") {
            let line = NativeJSON.ints(row, "line")
            let finalID = NativeJSON.int(row, "final", line.last ?? 0)
            let caughtAt = NativeJSON.string(row, "caught_at")
            let nature = NativeJSON.string(row, "nature")
            let shiny = NativeJSON.bool(row, "shiny")
            let id: UUID
            if let stored = NativeJSON.stringOrNil(row, "uuid").flatMap(UUID.init(uuidString:)) {
                // A save this build has already migrated keeps the id it was given.
                id = stored
            } else {
                let key = "\(caughtAt)|\(finalID)|\(nature)|\(shiny)"
                let index = usedIDs[key, default: 0]
                usedIDs[key] = index + 1
                id = derivedPokemonID(profileID: identity.profileID, caughtAt: caughtAt,
                                      finalID: finalID, line: line, nature: nature,
                                      shiny: shiny, duplicateIndex: index)
            }
            collection.append(TradePokemon(
                id: id, baseSpeciesID: line.first ?? finalID, currentSpeciesID: finalID,
                finalSpeciesID: finalID, evolutionPath: line, plannedPath: line,
                stageIndex: max(0, line.count - 1), isShiny: shiny,
                nature: nature.isEmpty ? nil : nature.lowercased(),
                rarity: PortableRarity.fromWindows(NativeJSON.string(row, "rarity", "Common")),
                caughtAtMs: NativeJSON.isoMs(row, "caught_at"),
                originalTrainerID: identity.trainerID, originalPlatform: .windows,
                graduated: true))
        }

        // The companion.
        var active: PortableActiveCompanion?
        var egg: PortableEgg?
        let companion = (state["companion"] as? [String: Any]) ?? [:]
        let anchor = NativeJSON.int(companion, "anchor")
        let bonus = NativeJSON.int(companion, "bonus")
        let progress = max(0, lifetimeTokens - anchor) + bonus

        if NativeJSON.bool(companion, "hatched") {
            let path = NativeJSON.ints(companion, "path")
            let stage = max(0, min(NativeJSON.int(companion, "stage"), max(0, path.count - 1)))
            let rarity = PortableRarity.fromWindows(NativeJSON.string(companion, "rarity", "Common"))
            let shiny = NativeJSON.bool(companion, "shiny")
            let nature = NativeJSON.string(companion, "nature", "Hardy").lowercased()
            let bounds = PortableBalance.Windows.stageBounds(rarity: rarity, pathLength: path.count)
            let start = bounds.indices.contains(stage) ? bounds[stage] : 0
            let end = bounds.indices.contains(stage + 1) ? bounds[stage + 1] : max(start + 1, bounds.last ?? 1)
            let ppm = PortableBalance.progressPpm(current: progress, stageStart: start, stageEnd: end)

            let id = derivedActiveID(profileID: identity.profileID,
                                     baseID: path.first ?? 0, path: path,
                                     nature: nature, shiny: shiny)
            collection.append(TradePokemon(
                id: id, baseSpeciesID: path.first ?? 0,
                currentSpeciesID: path.indices.contains(stage) ? path[stage] : (path.first ?? 0),
                finalSpeciesID: path.last ?? 0, evolutionPath: Array(path.prefix(stage + 1)),
                plannedPath: path, stageIndex: stage, isShiny: shiny,
                nature: nature.isEmpty ? nil : nature, rarity: rarity,
                caughtAtMs: NativeJSON.isoMs(companion, "born_at"),
                originalTrainerID: identity.trainerID, originalPlatform: .windows,
                graduated: false))
            active = PortableActiveCompanion(pokemonID: id, stageProgressPpm: ppm,
                                             nativeStageTokens: progress, nativePlatform: .windows)
            if rarity == .veryRare {
                notes.append("\"Very Rare\" has no macOS equivalent; on macOS this Pokemon is raised as Rare but keeps its original grade.")
            }
        } else {
            let floor = (companion["egg_floor"] as? [Any])?.compactMap { $0 as? String } ?? []
            egg = PortableEgg(
                progressPpm: PortableBalance.progressPpm(
                    current: progress, stageStart: 0,
                    stageEnd: PortableBalance.Windows.eggHatchThreshold),
                // The Windows floor is a *list* of acceptable grades; the
                // portable model stores the lowest, which is the same guarantee.
                tierFloor: floor.compactMap { PortableRarity.fromWindows($0) }
                    .min(by: { $0.sortRank < $1.sortRank }),
                pendingHatchSpeciesID: nil,
                nativeTokens: progress, nativePlatform: .windows)
        }

        let inventory = PortableInventory(
            rareCandy: NativeJSON.int(state, "candies"),
            mint: NativeJSON.int(state, "mints"),
            shinyCharm: NativeJSON.int(state, "shiny_charms"))

        // Windows anchors its wallet against lifetime usage; the portable model
        // keeps `earned` absolute, so the anchor is resolved here rather than
        // exported as a machine-specific baseline.
        let credits = NativeJSON.int(state, "trade_credits")
        let wallet = PortableWallet(
            earned: max(0, lifetimeTokens - NativeJSON.int(state, "currency_anchor")),
            shopSpent: max(0, NativeJSON.int(state, "spent")),
            tradeReceived: max(0, credits), tradeSent: max(0, -max(Int.min + 1, credits)))

        let payload = PortableSave.Payload(
            identity: identity,
            devices: [PortableDeviceRecord(deviceID: identity.deviceID,
                                           displayName: identity.displayName ?? sourceDevice,
                                           platform: .windows)],
            collection: collection, active: active, egg: egg,
            dex: Array(dex.values), inventory: inventory, wallet: wallet,
            pinnedSpeciesID: nil, tradeHistory: [], ledger: EventLedger())

        if !NativeJSON.string(state, "started_at").isEmpty {
            notes.append("Rare Candy credit windows are tracked per device and were not exported.")
        }

        return Conversion(save: PortableSave(appVersion: appVersion, sourcePlatform: .windows,
                                             sourceDevice: sourceDevice, exportedAtMs: exportedAtMs,
                                             payload: payload, conversionNotes: notes),
                          notes: notes)
    }

    // MARK: portable -> macOS

    /// Build a macOS `companion-state.json` object from a portable save.
    ///
    /// `lifetimeTokens` is not needed here: macOS stores `usedSinceInstall`
    /// absolutely, so the wallet maps straight across.
    public static func toMac(_ save: PortableSave, language: String,
                             existingCandyGrantTier: [String: Any] = [:]) -> ([String: Any], [String]) {
        var notes: [String] = []
        let payload = save.payload
        var state: [String: Any] = [:]

        state["usedSinceInstall"] = payload.wallet.earned
        state["spentTokens"] = payload.wallet.shopSpent
        state["tradeCredits"] = payload.wallet.tradeCredits + payload.wallet.adjustments
        // A device ledger, not progress: the receiving Mac re-seeds it from its
        // own usage rather than inheriting another machine's daily baseline.
        state["installBaselineSet"] = false
        state["lastDate"] = ""
        // Language is a device preference and stays with the device.
        state["language"] = language
        state["candyGrantTier"] = existingCandyGrantTier
        state["candyFeatureSeeded"] = true
        state["inventory"] = ["rareCandy": payload.inventory.rareCandy,
                              "mint": payload.inventory.mint,
                              "shinyCharm": payload.inventory.shinyCharm]

        var dexRows: [[String: Any]] = []
        var collectedFinals: Set<String> = []
        for mon in payload.collection where mon.graduated {
            var row: [String: Any] = [
                "id": mon.id.ptbString,
                "baseID": mon.baseSpeciesID,
                "finalID": mon.finalSpeciesID,
                "chainOrder": mon.evolutionPath.isEmpty ? [mon.finalSpeciesID] : mon.evolutionPath,
                "rarity": mon.rarity.macRawValue,
                "isShiny": mon.isShiny,
            ]
            if let nature = mon.nature { row["nature"] = nature }
            if let names = mon.names {
                row["names"] = Dictionary(uniqueKeysWithValues: names.map { (String($0.key), $0.value) })
            }
            if let ms = mon.caughtAtMs {
                // macOS's own encoder writes this as an interval from 2001.
                row["caughtAt"] = Date(timeIntervalSince1970: Double(ms) / 1000)
                    .timeIntervalSinceReferenceDate
            }
            if mon.rarity == .veryRare {
                notes.append("A \"Very Rare\" Pokemon is shown as Rare on macOS; the original grade is preserved and restored if the save returns to Windows.")
            }
            dexRows.append(row)
            collectedFinals.insert("\(mon.baseSpeciesID):\(mon.finalSpeciesID)")
        }
        state["dex"] = dexRows
        state["collectedFinals"] = Array(collectedFinals)

        if let active = payload.active,
           let mon = payload.collection.first(where: { $0.id == active.pokemonID }) {
            let totalForms = max(1, mon.plannedPath.count)
            let threshold = PortableBalance.Mac.phaseThreshold(
                rarity: mon.rarity, totalForms: totalForms, stageIndex: mon.stageIndex)
            // Same platform, same threshold: use the exact token count rather
            // than one rounded through parts-per-million.
            let used: Int
            if active.nativePlatform == .macOS, let native = active.nativeStageTokens,
               native <= threshold {
                used = native
            } else {
                used = PortableBalance.tokensForPpm(active.stageProgressPpm,
                                                    stageStart: 0, stageEnd: threshold)
                if active.nativePlatform == .windows {
                    notes.append("Evolution progress was carried across as a percentage (\(active.stageProgressPpm / 10_000)%) and re-scaled to macOS thresholds.")
                }
            }
            var mons: [String: Any] = [
                "id": mon.id.ptbString,
                "baseID": mon.baseSpeciesID,
                "pathIDs": mon.evolutionPath.isEmpty ? [mon.baseSpeciesID] : mon.evolutionPath,
                "plannedPathIDs": mon.plannedPath.isEmpty ? [mon.baseSpeciesID] : mon.plannedPath,
                "stageIndex": mon.stageIndex,
                "usedAtStage": used,
                "rarity": mon.rarity.macRawValue,
                "totalForms": totalForms,
                "isShiny": mon.isShiny,
                "dittoRevealed": false,
            ]
            if let nature = mon.nature { mons["nature"] = nature }
            if mon.rarity == .veryRare {
                // Warn for the companion too, not just graduated lines: this is
                // the Pokemon the player is looking at, so a silent regrade here
                // is the one they would actually notice.
                notes.append("A \"Very Rare\" Pokemon is shown as Rare on macOS; the original grade is preserved and restored if the save returns to Windows.")
            }
            state["active"] = mons
            state["eggUsage"] = 0
        } else if let egg = payload.egg {
            let used: Int
            if egg.nativePlatform == .macOS, let native = egg.nativeTokens {
                used = min(native, PortableBalance.Mac.eggHatchThreshold)
            } else {
                used = PortableBalance.tokensForPpm(egg.progressPpm, stageStart: 0,
                                                    stageEnd: PortableBalance.Mac.eggHatchThreshold)
            }
            state["eggUsage"] = used
            if let tier = egg.tierFloor { state["eggTier"] = tier.macRawValue }
            if let pending = egg.pendingHatchSpeciesID { state["pendingHatchID"] = pending }
        } else {
            state["eggUsage"] = 0
        }

        if let pinned = payload.pinnedSpeciesID { state["representativeSpeciesID"] = pinned }
        return (state, notes)
    }

    // MARK: portable -> Windows

    /// Build a Windows `save.json` object.
    ///
    /// Windows measures everything against `lifetime_tokens`, which is a
    /// property of *this* machine's logs, so the caller has to supply it. The
    /// anchors are then solved so the imported wallet and progress come out
    /// right on top of whatever history this PC already has.
    public static func toWindows(_ save: PortableSave, lifetimeTokens: Int,
                                 startedAt: String) -> ([String: Any], [String]) {
        var notes: [String] = []
        let payload = save.payload
        var state: [String: Any] = [:]

        var pokedex: [String: Any] = [:]
        var catchLog: [[String: Any]] = []
        for record in payload.dex.sorted(by: { $0.speciesID < $1.speciesID }) {
            pokedex[String(record.speciesID)] = ["shiny": record.shiny,
                                                 "count": max(1, record.count)]
        }
        for mon in payload.collection.sorted(by: { ($0.caughtAtMs ?? 0) > ($1.caughtAtMs ?? 0) })
        where mon.graduated {
            // The id is written back into the row so the next export produces
            // the same one, rather than re-deriving and drifting.
            catchLog.append([
                "uuid": mon.id.ptbString,
                "line": mon.evolutionPath.isEmpty ? [mon.finalSpeciesID] : mon.evolutionPath,
                "final": mon.finalSpeciesID,
                "shiny": mon.isShiny,
                "nature": (mon.nature ?? "hardy").capitalizedFirst,
                "rarity": mon.rarity.windowsLabel,
                "caught_at": NativeJSON.msToISO(mon.caughtAtMs) ?? startedAt,
            ])
        }
        state["pokedex"] = pokedex
        state["catch_log"] = Array(catchLog.prefix(300))
        if catchLog.count > 300 {
            notes.append("Windows keeps the 300 most recent catches; \(catchLog.count - 300) older entries stay in the Pokedex but not in the catch log.")
        }

        state["candies"] = payload.inventory.rareCandy
        state["mints"] = payload.inventory.mint
        state["shiny_charms"] = payload.inventory.shinyCharm
        state["spent"] = payload.wallet.shopSpent
        state["trade_credits"] = payload.wallet.tradeCredits + payload.wallet.adjustments
        // Solve the anchor so `lifetime - anchor - spent` reproduces what the
        // profile actually earned, whatever this PC's own history happens to be.
        state["currency_anchor"] = lifetimeTokens - payload.wallet.earned
        state["started_at"] = startedAt
        state["credited_blocks"] = [String]()

        var companion: [String: Any] = [:]
        if let active = payload.active,
           let mon = payload.collection.first(where: { $0.id == active.pokemonID }) {
            let path = mon.plannedPath.isEmpty ? [mon.baseSpeciesID] : mon.plannedPath
            let bounds = PortableBalance.Windows.stageBounds(rarity: mon.rarity, pathLength: path.count)
            let stage = max(0, min(mon.stageIndex, max(0, path.count - 1)))
            let start = bounds.indices.contains(stage) ? bounds[stage] : 0
            let end = bounds.indices.contains(stage + 1) ? bounds[stage + 1] : max(start + 1, bounds.last ?? 1)
            let progress: Int
            if active.nativePlatform == .windows, let native = active.nativeStageTokens {
                progress = native
            } else {
                progress = PortableBalance.tokensForPpm(active.stageProgressPpm,
                                                        stageStart: start, stageEnd: end)
                if active.nativePlatform == .macOS {
                    notes.append("Evolution progress was carried across as a percentage (\(active.stageProgressPpm / 10_000)%) and re-scaled to Windows thresholds.")
                }
            }
            companion = [
                "hatched": true,
                "path": path,
                "stage": stage,
                "shiny": mon.isShiny,
                "nature": (mon.nature ?? "hardy").capitalizedFirst,
                "rarity": mon.rarity.windowsLabel,
                // `anchor` at lifetime with the whole progress in `bonus` is
                // exact and avoids a negative anchor when the profile has more
                // progress than this PC has lifetime tokens.
                "anchor": lifetimeTokens,
                "bonus": progress,
                "born_at": NativeJSON.msToISO(mon.caughtAtMs) ?? startedAt,
                "egg_floor": NSNull(),
            ]
        } else {
            let egg = payload.egg ?? PortableEgg(progressPpm: 0)
            let progress: Int
            if egg.nativePlatform == .windows, let native = egg.nativeTokens {
                progress = min(native, PortableBalance.Windows.eggHatchThreshold)
            } else {
                progress = PortableBalance.tokensForPpm(
                    egg.progressPpm, stageStart: 0,
                    stageEnd: PortableBalance.Windows.eggHatchThreshold)
            }
            var floor: Any = NSNull()
            if let tier = egg.tierFloor {
                // The portable model stores the *lowest* acceptable grade; the
                // Windows list is that grade and everything above it.
                floor = PortableRarity.allCases
                    .filter { $0.sortRank >= tier.sortRank }
                    .map(\.windowsLabel)
            }
            companion = [
                "hatched": false, "path": [Int](), "stage": 0, "shiny": false,
                "nature": "Hardy", "rarity": "Common",
                "anchor": lifetimeTokens, "bonus": progress,
                "born_at": "", "egg_floor": floor,
            ]
        }
        state["companion"] = companion
        return (state, notes)
    }
}

extension String {
    /// Windows stores natures capitalised ("Adamant"); the portable form is
    /// lowercase. Only the first letter differs, so this is the whole mapping.
    var capitalizedFirst: String {
        guard let first else { return self }
        return String(first).uppercased() + dropFirst()
    }
}
