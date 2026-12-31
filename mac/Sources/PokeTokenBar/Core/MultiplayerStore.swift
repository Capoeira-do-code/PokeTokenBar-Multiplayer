import Foundation
import Observation
import PokeTokenBarKit

/// Durable product bridge between the native macOS companion save and the
/// platform-neutral trade/sync core.
///
/// Private device keys and in-flight journals stay in multiplayer-state.json;
/// portable exports receive only public game events, device records and trade
/// history. Every ownership/currency projection goes through CompanionStore's
/// existing backup + atomic save path.
@MainActor
@Observable
final class MultiplayerStore {
    private static let format = "poketokenbar.macos-multiplayer"
    private static let schema = 1

    private let companion: CompanionStore
    private let usage: UsageStore
    private(set) var identity: PortableIdentity
    private(set) var ledger: EventLedger
    private(set) var tradeLedger: TradeLedger
    private(set) var tradeHistory: [PortableTradeRecord]
    private(set) var devices: [UUID: PortableDeviceRecord]
    private(set) var trustedKeys: [UUID: String]
    private var deviceAliases: [UUID: String]
    private(set) var identityKey: PTBCrypto.DeviceIdentityKey
    private(set) var pendingSyncJournal: SyncJournal?
    private(set) var lastSyncNotes: [ReconciliationNote] = []
    private(set) var errorMessage: String?
    private var observedEarned = 0
    private var knownCollection: [UUID: TradePokemon] = [:]
    private var knownInventory = PortableInventory()
    private var knownPinnedSpeciesID: Int?
    private var hasNativeSnapshot = false
    private(set) var isAvailable = true

    private var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    }

    init(companion: CompanionStore, usage: UsageStore) {
        self.companion = companion
        self.usage = usage
        identity = PortableTransfer.identity(deviceName: "Trainer")
        ledger = EventLedger()
        tradeLedger = TradeLedger()
        tradeHistory = []
        devices = [:]
        trustedKeys = [:]
        deviceAliases = [:]
        identityKey = PTBCrypto.DeviceIdentityKey()
        pendingSyncJournal = nil

        do {
            try load()
            try initializeFromNativeSave()
            try recoverTransactions()
            if !hasNativeSnapshot { try takeNativeSnapshot() }
            try persist()
        } catch {
            // Never overwrite unreadable multiplayer state. The original file
            // remains available for recovery and product actions are refused.
            isAvailable = false
            errorMessage = error.localizedDescription
            AppLog.write("multiplayer state unavailable: \(error)")
        }
    }

    var displayName: String { identity.displayName?.nilIfBlank ?? "Trainer" }

    var currentDevice: PortableDeviceRecord {
        PortableDeviceRecord(
            deviceID: identity.deviceID, displayName: displayName, platform: .macOS,
            identityPublicKeyHex: identityKey.publicKeyData.ptbHex,
            pairedAtMs: nil, lastSyncMs: nil, trustedLocal: true, revoked: false)
    }

    var deviceRecords: [PortableDeviceRecord] {
        baseDeviceRecords.map { record in
            guard let alias = deviceAliases[record.deviceID] else { return record }
            var displayed = record
            displayed.displayName = alias
            return displayed
        }
    }

    /// Canonical device names received from their owners. User-assigned
    /// aliases are installation-local and must not leak into portable saves or
    /// overwrite another device during synchronization.
    private var baseDeviceRecords: [PortableDeviceRecord] {
        var all = devices
        all[identity.deviceID] = currentDevice
        return all.values.sorted { $0.displayName.localizedCaseInsensitiveCompare($1.displayName) == .orderedAscending }
    }

    func currentPortableSave() throws -> PortableSave {
        let data = try companion.exportedPortableSaveData(
            appVersion: appVersion, deviceName: displayName)
        var save = try PortableSave.decode(data)
        save.payload.identity = identity
        save.payload.ledger = ledger
        save.payload.tradeHistory = tradeHistory
        save.payload.devices = baseDeviceRecords
        return save
    }

    func ownedPokemon() throws -> [UUID: TradePokemon] {
        let reserved = tradeLedger.reservedPokemon
        return Dictionary(uniqueKeysWithValues: try currentPortableSave().payload.collection
            .filter { !reserved.contains($0.id) }.map { ($0.id, $0) })
    }

    func spendableTokens() throws -> Int {
        tradeLedger.availableTokens(walletSpendable: companion.availableTokens)
    }

    func tradeableInventory() throws -> PortableInventory {
        tradeLedger.availableItems(ownedItems: try currentInventory())
    }

    func currentInventory() throws -> PortableInventory {
        PortableInventory(rareCandy: companion.itemCount(.rareCandy),
                          mint: companion.itemCount(.mint),
                          shinyCharm: companion.itemCount(.shinyCharm))
    }

    func replaceTradeLedger(_ value: TradeLedger) throws {
        tradeLedger = value
        try persist()
    }

    func setPendingSyncJournal(_ value: SyncJournal?) throws {
        if let value, value.stage != .preview {
            let included = Set(value.mergedEvents.map(\.eventID))
            guard ledger.events.keys.allSatisfy(included.contains) else {
                throw MultiplayerStoreError.invalidProjection(
                    "Local progress changed during sync. Reconnect for a fresh preview.")
            }
        }
        pendingSyncJournal = value
        try persist()
    }

    func applyTrade(_ applied: TradeLedger.AppliedTrade) throws {
        guard !tradeHistory.contains(where: { $0.tradeID == applied.tradeID }) else { return }
        var save = try currentPortableSave()
        let removed = Set(applied.removedPokemon)
        let owned = Set(save.payload.collection.map(\.id))
        guard removed.isSubset(of: owned) else {
            throw MultiplayerStoreError.invalidProjection("a traded Pokémon is no longer owned")
        }
        guard applied.tokensSent <= save.payload.wallet.spendable else {
            throw MultiplayerStoreError.invalidProjection("the game-token wallet changed before commit")
        }
        guard save.payload.inventory.covers(applied.itemsSent) else {
            throw MultiplayerStoreError.invalidProjection(
                "the item inventory changed before commit")
        }

        save.payload.collection.removeAll { removed.contains($0.id) }
        let remaining = Set(save.payload.collection.map(\.id))
        guard applied.receivedPokemon.allSatisfy({ !remaining.contains($0.id) }) else {
            throw MultiplayerStoreError.invalidProjection("the incoming Pokémon already exists here")
        }
        save.payload.collection.append(contentsOf: applied.receivedPokemon)
        save.payload.wallet.tradeSent += applied.tokensSent
        save.payload.wallet.tradeReceived += applied.tokensReceived
        save.payload.inventory = save.payload.inventory
            .subtracting(applied.itemsSent).adding(applied.itemsReceived)

        if let active = save.payload.active, removed.contains(active.pokemonID) {
            if let replacement = save.payload.collection.first(where: { !$0.graduated }) {
                save.payload.active = PortableActiveCompanion(
                    pokemonID: replacement.id, stageProgressPpm: 0,
                    nativeStageTokens: 0, nativePlatform: .macOS)
                save.payload.egg = nil
            } else {
                save.payload.active = nil
                save.payload.egg = PortableEgg(progressPpm: 0, nativeTokens: 0,
                                                nativePlatform: .macOS)
            }
        }

        let now = Self.nowMs
        for pokemon in applied.receivedPokemon {
            let species = pokemon.graduated ? pokemon.finalSpeciesID : pokemon.currentSpeciesID
            let incoming = PortableDexRecord(speciesID: species, shiny: pokemon.isShiny,
                                             count: 1, firstSeenMs: now)
            if let index = save.payload.dex.firstIndex(where: { $0.speciesID == species }) {
                save.payload.dex[index] = .merged(save.payload.dex[index], incoming)
            } else {
                save.payload.dex.append(incoming)
            }
        }

        let record = PortableTradeRecord(
            tradeID: applied.tradeID, committedAtMs: now,
            remoteTrainerID: applied.peerTrainer,
            remoteDisplayName: applied.peerDisplayName,
            pokemonSent: applied.removedPokemon,
            pokemonReceived: applied.receivedPokemon.map(\.id),
            tokensSent: applied.tokensSent, tokensReceived: applied.tokensReceived,
            itemsSent: applied.itemsSent, itemsReceived: applied.itemsReceived,
            protocolVersion: TradeProtocol.version)
        var nextLedger = ledger
        try nextLedger.append(
            profileID: identity.profileID, deviceID: identity.deviceID,
            timestampMs: now, type: .tradeCommitted,
            payload: EventPayload.tradeCommitted(
                tradeID: applied.tradeID, proposalHash: applied.proposalHash,
                removed: applied.removedPokemon, received: applied.receivedPokemon,
                tokensSent: applied.tokensSent, tokensReceived: applied.tokensReceived,
                itemsSent: applied.itemsSent, itemsReceived: applied.itemsReceived,
                remoteTrainerID: applied.peerTrainer,
                remoteDisplayName: applied.peerDisplayName,
                commitCertificateHex: applied.certificateHex,
                knownWatermarks: ledger.watermarks,
                protocolVersion: TradeProtocol.version, committedAtMs: now))
        save.payload.tradeHistory.append(record)
        save.payload.ledger = nextLedger

        try applyPortable(save, recoveryXP: 0)
        ledger = nextLedger
        tradeHistory.append(record)
        try PortableTransfer.replaceMetadata(save)
        try takeNativeSnapshot(save)
        try persist()
    }

    func applyReconciled(_ state: CanonicalGameState, mergedLedger: EventLedger) throws {
        let violations = state.violatedInvariants()
        guard violations.isEmpty else {
            throw MultiplayerStoreError.invalidProjection(
                "sync violates \(violations.map(\.rawValue).joined(separator: ", "))")
        }
        let save = PortableSave(
            appVersion: appVersion, sourcePlatform: .macOS, sourceDevice: displayName,
            exportedAtMs: Self.nowMs,
            payload: PortableSave.Payload(
                identity: identity, devices: Array(state.devices.values),
                collection: Array(state.collection.values),
                active: state.activePokemonID.map {
                    PortableActiveCompanion(pokemonID: $0,
                                            stageProgressPpm: state.activeStageProgressPpm)
                },
                egg: state.activePokemonID == nil && companion.isEgg
                    ? try currentPortableSave().payload.egg : state.egg,
                dex: Array(state.dex.values),
                inventory: state.inventory, wallet: state.wallet,
                pinnedSpeciesID: state.pinnedSpeciesID,
                tradeHistory: Array(state.trades.values), ledger: mergedLedger))
        try applyPortable(save, recoveryXP: state.pendingRecoveryXP)

        var finalLedger = mergedLedger
        if state.pendingRecoveryXP > 0 {
            try finalLedger.append(
                profileID: identity.profileID, deviceID: identity.deviceID,
                timestampMs: Self.nowMs, type: .progressionRecovery,
                payload: EventPayload.progressionRecovery(
                    amount: state.pendingRecoveryXP,
                    appliedToPokemonID: state.activePokemonID,
                    appliedToEgg: state.activePokemonID == nil))
        }
        ledger = finalLedger
        tradeHistory = Array(state.trades.values)
        devices = state.devices
        lastSyncNotes = state.notes
        pendingSyncJournal = nil

        var stored = save
        stored.payload.ledger = finalLedger
        stored.payload.tradeHistory = tradeHistory
        stored.payload.devices = baseDeviceRecords
        try PortableTransfer.replaceMetadata(stored)
        try takeNativeSnapshot(stored)
        try persist()
    }

    func reloadAfterImport() throws {
        let previousProfile = identity.profileID
        identity = PortableTransfer.identity(deviceName: displayName)
        if previousProfile != identity.profileID {
            trustedKeys.removeAll()
            deviceAliases.removeAll()
        }
        pendingSyncJournal = nil
        lastSyncNotes = []
        if let imported = PortableTransfer.currentMetadata() {
            ledger = imported.payload.ledger
            tradeHistory = imported.payload.tradeHistory
            devices = Dictionary(uniqueKeysWithValues: imported.payload.devices.map { ($0.deviceID, $0) })
            tradeLedger = TradeLedger(stored: .object([
                "journals": .array([]),
                "completedTradeIds": .strings(tradeHistory.map { $0.tradeID.ptbString }),
            ]))
        }
        try initializeFromNativeSave()
        try takeNativeSnapshot()
        try persist()
    }

    func renameThisDevice(_ raw: String) throws {
        let clean = raw.split(whereSeparator: \Character.isWhitespace)
            .joined(separator: " ").prefix(48)
        identity.displayName = clean.isEmpty ? "Trainer" : String(clean)
        UserDefaults.standard.set(identity.displayName, forKey: "multiplayer.displayName")
        try persist()
    }

    func renamePeer(_ deviceID: UUID, to raw: String) throws {
        guard deviceID != identity.deviceID, devices[deviceID] != nil else { return }
        let clean = raw.split(whereSeparator: \Character.isWhitespace)
            .joined(separator: " ").prefix(48)
        if clean.isEmpty {
            deviceAliases[deviceID] = nil
        } else {
            deviceAliases[deviceID] = String(clean)
        }
        try persist()
    }

    func revoke(_ deviceID: UUID) throws {
        guard deviceID != identity.deviceID, var device = devices[deviceID] else { return }
        device = device.revoking()
        devices[deviceID] = device
        trustedKeys[deviceID] = nil
        try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                          timestampMs: Self.nowMs, type: .deviceRevoked,
                          payload: EventPayload.deviceRevoked(
                            deviceID: deviceID, reason: "user revoked"))
        try persist()
    }

    func rememberLANPeer(deviceID: UUID, displayName: String,
                         platform: PortablePlatform, publicKeyHex: String) throws {
        guard deviceID != identity.deviceID,
              let key = Data(ptbHex: publicKeyHex), key.count == PTBCrypto.keyBytes else {
            throw MultiplayerStoreError.invalidProjection("the peer identity key is invalid")
        }
        let now = Self.nowMs
        let wasTrusted = trustedKeys[deviceID] == publicKeyHex && devices[deviceID]?.revoked == false
        trustedKeys[deviceID] = publicKeyHex
        let record = PortableDeviceRecord(
            deviceID: deviceID, displayName: displayName, platform: platform,
            identityPublicKeyHex: publicKeyHex,
            pairedAtMs: devices[deviceID]?.pairedAtMs ?? now,
            lastSyncMs: now, trustedLocal: true, revoked: false)
        devices[deviceID] = record
        if !wasTrusted {
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .devicePaired,
                              payload: EventPayload.devicePaired(record))
        }
        try persist()
    }

    func recordTrustedSync(deviceID: UUID) throws {
        guard var device = devices[deviceID], !device.revoked else { return }
        device.lastSyncMs = Self.nowMs
        devices[deviceID] = device
        try persist()
    }

    /// Capture native game changes after UsageStore/CompanionStore finishes a
    /// refresh. This is deliberately a diff over portable game state: the
    /// provider parsers and UI remain unchanged, while every durable outcome is
    /// appended exactly once to the shared ledger.
    func captureRefresh() {
        guard isAvailable else { return }
        do {
            let save = try currentPortableSave()
            let now = Self.nowMs
            let earned = max(0, save.payload.wallet.earned)
            let delta = max(0, earned - observedEarned)
            if delta > 0 {
                let contribution = UsageContribution.deviceLocal(
                    deviceID: identity.deviceID, provider: "macos",
                    marker: "lifetime:\(earned)", amount: delta)
                try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                                  timestampMs: now, type: .usageAccrued,
                                  payload: EventPayload.usageAccrued([contribution], provider: "macos"))
                if let active = save.payload.active,
                   let pokemon = save.payload.collection.first(where: { $0.id == active.pokemonID }) {
                    try ledger.append(
                        profileID: identity.profileID, deviceID: identity.deviceID,
                        timestampMs: now, type: .pokemonProgressed,
                        payload: EventPayload.pokemonProgressed(
                            pokemonID: active.pokemonID, amount: delta,
                            stageIndexAfter: pokemon.stageIndex,
                            stageProgressPpmAfter: active.stageProgressPpm))
                }
            }

            let current = Dictionary(uniqueKeysWithValues: save.payload.collection.map { ($0.id, $0) })
            for pokemon in current.values.sorted(by: { $0.id.ptbString < $1.id.ptbString }) {
                guard let previous = knownCollection[pokemon.id] else {
                    if hasNativeSnapshot {
                        try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                                          timestampMs: now, type: .pokemonHatched,
                                          payload: EventPayload.pokemonHatched(pokemon))
                        if pokemon.graduated {
                            try ledger.append(
                                profileID: identity.profileID, deviceID: identity.deviceID,
                                timestampMs: now, type: .pokemonGraduated,
                                payload: EventPayload.pokemonGraduated(
                                    pokemonID: pokemon.id,
                                    finalSpeciesID: pokemon.finalSpeciesID,
                                    atMs: pokemon.caughtAtMs ?? now))
                        }
                    }
                    continue
                }
                if pokemon.stageIndex != previous.stageIndex {
                    try ledger.append(
                        profileID: identity.profileID, deviceID: identity.deviceID,
                        timestampMs: now, type: .pokemonEvolved,
                        payload: EventPayload.pokemonEvolved(
                            pokemonID: pokemon.id, toSpeciesID: pokemon.currentSpeciesID,
                            stageIndex: pokemon.stageIndex, path: pokemon.evolutionPath))
                }
                if pokemon.graduated && !previous.graduated {
                    try ledger.append(
                        profileID: identity.profileID, deviceID: identity.deviceID,
                        timestampMs: now, type: .pokemonGraduated,
                        payload: EventPayload.pokemonGraduated(
                            pokemonID: pokemon.id, finalSpeciesID: pokemon.finalSpeciesID,
                            atMs: pokemon.caughtAtMs ?? now))
                }
            }

            if hasNativeSnapshot {
                for (item, old, new) in [
                    ("rare_candy", knownInventory.rareCandy, save.payload.inventory.rareCandy),
                    ("mint", knownInventory.mint, save.payload.inventory.mint),
                    ("shiny_charm", knownInventory.shinyCharm, save.payload.inventory.shinyCharm),
                ] where new > old {
                    try ledger.append(
                        profileID: identity.profileID, deviceID: identity.deviceID,
                        timestampMs: now, type: .itemGranted,
                        payload: EventPayload.itemGranted(
                            grantID: "runtime:\(identity.deviceID.ptbString):\(item):\(now)",
                            item: item, count: new - old))
                }
                if save.payload.pinnedSpeciesID != knownPinnedSpeciesID {
                    try ledger.append(
                        profileID: identity.profileID, deviceID: identity.deviceID,
                        timestampMs: now, type: .pokemonPinned,
                        payload: EventPayload.pokemonPinned(
                            speciesID: save.payload.pinnedSpeciesID))
                }
            }

            try takeNativeSnapshot(save)
            try persistSharedMetadata(from: save)
            try persist()
            errorMessage = nil
        } catch {
            errorMessage = error.localizedDescription
            AppLog.write("multiplayer refresh capture failed: \(error)")
        }
    }

    @discardableResult
    func buy(_ kind: ItemKind, count: Int = 1) -> Bool {
        guard count > 0, count <= companion.maxBuyCount(kind),
              let price = companion.price(of: kind), price > 0,
              tradeLedger.availableTokens(walletSpendable: companion.availableTokens) / price >= count,
              companion.buy(kind, count: count) else { return false }
        do {
            // Protocol v1 records one unit per purchase on both clients.
            for _ in 0..<count {
                try ledger.append(
                    profileID: identity.profileID, deviceID: identity.deviceID,
                    timestampMs: Self.nowMs, type: .shopPurchased,
                    payload: EventPayload.shopPurchased(
                        purchaseID: UUID(), item: Self.portableItemName(kind), price: price))
            }
            try takeNativeSnapshot()
            try persistSharedMetadata()
            try persist()
        } catch {
            errorMessage = error.localizedDescription
            AppLog.write("shop ledger capture failed: \(error)")
        }
        return true
    }

    @discardableResult
    func buyEgg(_ tier: Rarity?) -> Bool {
        let activeBefore = try? currentPortableSave().payload.active?.pokemonID
        let price = companion.price(of: .egg(tier))
        guard tradeLedger.availableTokens(walletSpendable: companion.availableTokens) >= price,
              activeBefore.map({ !tradeLedger.reservedPokemon.contains($0) }) ?? true,
              companion.buyEgg(tier) else { return false }
        do {
            try ledger.append(
                profileID: identity.profileID, deviceID: identity.deviceID,
                timestampMs: Self.nowMs, type: .shopPurchased,
                payload: EventPayload.shopPurchased(
                    purchaseID: UUID(), item: "egg", price: price,
                    eggTier: tier.map { PortableRarity.fromMac($0.rawValue) }))
            if let activeBefore {
                try ledger.append(
                    profileID: identity.profileID, deviceID: identity.deviceID,
                    timestampMs: Self.nowMs, type: .pokemonDiscarded,
                    payload: EventPayload.pokemonDiscarded(
                        pokemonID: activeBefore, reason: "fresh egg"))
            }
            try takeNativeSnapshot()
            try persistSharedMetadata()
            try persist()
        } catch {
            errorMessage = error.localizedDescription
            AppLog.write("egg purchase ledger capture failed: \(error)")
        }
        return true
    }

    func use(_ kind: ItemKind, count: Int = 1) {
        guard count > 0, kind == .rareCandy || count == 1 else { return }
        let beforeSave = try? currentPortableSave()
        let before = beforeSave?.payload.inventory ?? PortableInventory()
        let available = tradeLedger.availableItems(ownedItems: before)
        guard Self.itemCount(kind, in: available) >= count else {
            errorMessage = "That item is reserved by an in-progress trade."
            return
        }
        switch kind {
        case .rareCandy: _ = companion.useRareCandy(count: count)
        case .mint: _ = companion.useMint()
        case .shinyCharm: return
        }
        guard let afterSave = try? currentPortableSave() else { return }
        let consumed = Self.itemCount(kind, in: before) - Self.itemCount(kind, in: afterSave.payload.inventory)
        guard consumed > 0 else { return }
        do {
            try ledger.append(
                profileID: identity.profileID, deviceID: identity.deviceID,
                timestampMs: Self.nowMs, type: .itemUsed,
                payload: EventPayload.itemUsed(
                    item: Self.portableItemName(kind), count: consumed,
                    pokemonID: beforeSave?.payload.active?.pokemonID,
                    natureAfter: kind == .mint
                        ? afterSave.payload.collection.first(where: {
                            $0.id == afterSave.payload.active?.pokemonID
                        })?.nature : nil))
            if kind == .rareCandy,
               let active = afterSave.payload.active,
               let pokemon = afterSave.payload.collection.first(where: { $0.id == active.pokemonID }) {
                try ledger.append(
                    profileID: identity.profileID, deviceID: identity.deviceID,
                    timestampMs: Self.nowMs, type: .pokemonProgressed,
                    payload: EventPayload.pokemonProgressed(
                        pokemonID: active.pokemonID, amount: RareCandy.xp * consumed,
                        stageIndexAfter: pokemon.stageIndex,
                        stageProgressPpmAfter: active.stageProgressPpm))
                if let previous = beforeSave?.payload.collection.first(where: { $0.id == active.pokemonID }),
                   previous.stageIndex != pokemon.stageIndex {
                    try ledger.append(
                        profileID: identity.profileID, deviceID: identity.deviceID,
                        timestampMs: Self.nowMs, type: .pokemonEvolved,
                        payload: EventPayload.pokemonEvolved(
                            pokemonID: pokemon.id, toSpeciesID: pokemon.currentSpeciesID,
                            stageIndex: pokemon.stageIndex, path: pokemon.evolutionPath))
                }
            } else if kind == .rareCandy,
                      let previous = beforeSave?.payload.active,
                      let graduated = afterSave.payload.collection.first(where: { $0.id == previous.pokemonID }) {
                try ledger.append(
                    profileID: identity.profileID, deviceID: identity.deviceID,
                    timestampMs: Self.nowMs, type: .pokemonProgressed,
                    payload: EventPayload.pokemonProgressed(
                        pokemonID: previous.pokemonID, amount: RareCandy.xp * consumed,
                        stageIndexAfter: graduated.stageIndex, stageProgressPpmAfter: 1_000_000))
                try ledger.append(
                    profileID: identity.profileID, deviceID: identity.deviceID,
                    timestampMs: Self.nowMs, type: .pokemonGraduated,
                    payload: EventPayload.pokemonGraduated(
                        pokemonID: graduated.id, finalSpeciesID: graduated.finalSpeciesID,
                        atMs: graduated.caughtAtMs ?? Self.nowMs))
            }
            try takeNativeSnapshot(afterSave)
            try persistSharedMetadata(from: afterSave)
            try persist()
        } catch {
            errorMessage = error.localizedDescription
            AppLog.write("item-use ledger capture failed: \(error)")
        }
    }

    // MARK: initialization / recovery

    private func initializeFromNativeSave() throws {
        if let metadata = PortableTransfer.currentMetadata() {
            if ledger.events.isEmpty { ledger = metadata.payload.ledger }
            if tradeHistory.isEmpty { tradeHistory = metadata.payload.tradeHistory }
            for device in metadata.payload.devices where devices[device.deviceID] == nil {
                devices[device.deviceID] = device
            }
        }
        guard ledger.events.isEmpty else { return }
        let save = try currentPortableSave()
        let now = Self.nowMs
        if save.payload.wallet.earned > 0 {
            let contribution = UsageContribution.deviceLocal(
                deviceID: identity.deviceID, provider: "macos",
                marker: "pre-multiplayer-baseline", amount: save.payload.wallet.earned)
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .usageAccrued,
                              payload: EventPayload.usageAccrued([contribution], provider: "macos"))
        }
        for pokemon in save.payload.collection {
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .pokemonHatched,
                              payload: EventPayload.pokemonHatched(pokemon))
            if pokemon.graduated {
                try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                                  timestampMs: now, type: .pokemonGraduated,
                                  payload: EventPayload.pokemonGraduated(
                                    pokemonID: pokemon.id,
                                    finalSpeciesID: pokemon.finalSpeciesID,
                                    atMs: pokemon.caughtAtMs ?? now))
            }
        }
        if let active = save.payload.active,
           let pokemon = save.payload.collection.first(where: { $0.id == active.pokemonID }) {
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .pokemonProgressed,
                              payload: EventPayload.pokemonProgressed(
                                pokemonID: active.pokemonID, amount: 0,
                                stageIndexAfter: pokemon.stageIndex,
                                stageProgressPpmAfter: active.stageProgressPpm))
        }
        for (item, count) in [("rare_candy", save.payload.inventory.rareCandy),
                              ("mint", save.payload.inventory.mint),
                              ("shiny_charm", save.payload.inventory.shinyCharm)] where count > 0 {
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .itemGranted,
                              payload: EventPayload.itemGranted(
                                grantID: "migration:\(identity.deviceID.ptbString):\(item)",
                                item: item, count: count))
        }
        let credits = save.payload.wallet.tradeCredits + save.payload.wallet.adjustments
        if credits != 0 {
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .currencyAdjustment,
                              payload: EventPayload.currencyAdjustment(
                                amount: credits, reason: "pre-ledger game credit"))
        }
        if save.payload.wallet.shopSpent > 0 {
            try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                              timestampMs: now, type: .currencyAdjustment,
                              payload: EventPayload.currencyAdjustment(
                                amount: -save.payload.wallet.shopSpent,
                                reason: "pre-ledger shop spending"))
        }
        devices[identity.deviceID] = currentDevice
        try ledger.append(profileID: identity.profileID, deviceID: identity.deviceID,
                          timestampMs: now, type: .devicePaired,
                          payload: EventPayload.devicePaired(currentDevice))
    }

    private func recoverTransactions() throws {
        for action in tradeLedger.pendingRecovery() {
            switch action {
            case .finishApplying(let tradeID):
                // applyTrade persists the current journal before closing the
                // idempotency gate. Avoid accessing the same inout property
                // in the projection callback while it is being mutated.
                var recovered = tradeLedger
                _ = try recovered.apply(tradeID: tradeID, nowMs: Self.nowMs, project: applyTrade)
                tradeLedger = recovered
            case .releaseReservations(let tradeID):
                try tradeLedger.abort(tradeID: tradeID, nowMs: Self.nowMs)
            }
        }
        if let journal = pendingSyncJournal, journal.stage == .committed {
            guard journal.profileID == identity.profileID else {
                throw MultiplayerStoreError.invalidProjection("Pending sync belongs to another profile.")
            }
            var recovered = EventLedger()
            try recovered.insert(contentsOf: journal.mergedEvents)
            recovered.mergeWatermarks(journal.peerWatermarks)
            let state = Reconciler.reconcile(ledger: recovered,
                                             profileID: journal.profileID).state
            guard state.stateHash == journal.stateHash else {
                throw MultiplayerStoreError.invalidProjection("pending sync hash mismatch")
            }
            try applyReconciled(state, mergedLedger: recovered)
        } else {
            // A local READY alone is not proof of the other user's approval.
            pendingSyncJournal = nil
        }
    }

    private func applyPortable(_ save: PortableSave, recoveryXP: Int) throws {
        let decoded = try companion.decodedTransfer(
            save.encoded(), appVersion: appVersion, deviceName: displayName)
        var envelope = decoded.envelope
        envelope.state.retainLocalDetails(from: companion.state)
        if recoveryXP > 0 {
            if envelope.state.active != nil {
                let current = min(max(0, envelope.state.active?.usedAtStage ?? 0),
                                  SaveTransfer.maxTokenValue)
                envelope.state.active?.usedAtStage = current + min(
                    recoveryXP, SaveTransfer.maxTokenValue - current)
            } else {
                let current = min(max(0, envelope.state.eggUsage), SaveTransfer.maxTokenValue)
                envelope.state.eggUsage = current + min(
                    recoveryXP, SaveTransfer.maxTokenValue - current)
            }
        }
        try companion.applySave(
            envelope, todayTokensByProvider: usage.todayTokensByProvider,
            todayDate: LocalUsageReader.todayKey(), hasUsageData: usage.hasUsageData)
    }

    private func takeNativeSnapshot(_ supplied: PortableSave? = nil) throws {
        let save: PortableSave
        if let supplied { save = supplied } else { save = try currentPortableSave() }
        observedEarned = max(0, save.payload.wallet.earned)
        knownCollection = Dictionary(uniqueKeysWithValues:
            save.payload.collection.map { ($0.id, $0) })
        knownInventory = save.payload.inventory
        knownPinnedSpeciesID = save.payload.pinnedSpeciesID
        hasNativeSnapshot = true
    }

    private func persistSharedMetadata(from supplied: PortableSave? = nil) throws {
        var save: PortableSave
        if let supplied { save = supplied } else { save = try currentPortableSave() }
        save.payload.identity = identity
        save.payload.ledger = ledger
        save.payload.tradeHistory = tradeHistory
        save.payload.devices = baseDeviceRecords
        try PortableTransfer.replaceMetadata(save)
    }

    private static func portableItemName(_ kind: ItemKind) -> String {
        switch kind {
        case .rareCandy: return "rare_candy"
        case .mint: return "mint"
        case .shinyCharm: return "shiny_charm"
        }
    }

    private static func itemCount(_ kind: ItemKind, in inventory: PortableInventory) -> Int {
        switch kind {
        case .rareCandy: return inventory.rareCandy
        case .mint: return inventory.mint
        case .shinyCharm: return inventory.shinyCharm
        }
    }

    // MARK: private state file

    private func load() throws {
        guard FileManager.default.fileExists(atPath: Self.fileURL.path) else { return }
        let root = try CanonicalJSON.parse(Data(contentsOf: Self.fileURL))
        guard root.str("format") == Self.format else { throw MultiplayerStoreError.unknownFormat }
        guard root.int("schema") <= Self.schema else { throw MultiplayerStoreError.newerSchema }
        if let value = root["identity"], let loaded = PortableIdentity(stored: value) {
            // Profile may have been adopted by a portable import while this
            // device/trainer identity remains installation-local.
            identity = loaded
        }
        ledger = EventLedger(stored: root["ledger"] ?? .object([:]))
        tradeLedger = TradeLedger(stored: root["tradeLedger"] ?? .object([:]))
        tradeHistory = root.list("tradeHistory").compactMap(PortableTradeRecord.init(stored:))
        let records = root.list("devices").compactMap(PortableDeviceRecord.init(stored:))
        guard Set(records.map(\.deviceID)).count == records.count else {
            throw MultiplayerStoreError.unknownFormat
        }
        devices = Dictionary(uniqueKeysWithValues: records.map { ($0.deviceID, $0) })
        if let keyHex = root.strOrNil("identityPrivateKey"), let keyData = Data(ptbHex: keyHex) {
            identityKey = try PTBCrypto.DeviceIdentityKey(rawPrivateKey: keyData)
        }
        trustedKeys = Dictionary(uniqueKeysWithValues:
            (root["trustedKeys"]?.objectValue ?? [:]).compactMap { key, value in
                guard let id = UUID(uuidString: key), let text = value.stringValue else { return nil }
                return (id, text)
            })
        deviceAliases = Dictionary(uniqueKeysWithValues:
            (root["deviceAliases"]?.objectValue ?? [:]).compactMap { key, value in
                guard let id = UUID(uuidString: key), let text = value.stringValue,
                      !text.isEmpty else { return nil }
                return (id, text)
            })
        if let raw = root["pendingSyncJournal"], !raw.isNull {
            guard let journal = SyncJournal(stored: raw) else { throw MultiplayerStoreError.unknownFormat }
            pendingSyncJournal = journal
        }
        lastSyncNotes = root.list("lastSyncNotes").compactMap { value in
            guard let kind = ReconciliationNote.Kind(rawValue: value.str("kind")) else { return nil }
            return ReconciliationNote(kind: kind, message: value.str("message"),
                                      subjectID: value.uuidOrNil("subjectId"),
                                      amount: value.intOrNil("amount"))
        }
        observedEarned = max(0, root.int("observedEarned"))
        let collection = root.list("knownCollection").compactMap(TradePokemon.init(stored:))
        guard Set(collection.map(\.id)).count == collection.count else {
            throw MultiplayerStoreError.unknownFormat
        }
        knownCollection = Dictionary(uniqueKeysWithValues: collection.map { ($0.id, $0) })
        knownInventory = PortableInventory(stored: root["knownInventory"] ?? .object([:]))
        knownPinnedSpeciesID = root.intOrNil("knownPinnedSpeciesId")
        hasNativeSnapshot = root.bool("hasNativeSnapshot")
    }

    func persist() throws {
        guard isAvailable else { throw MultiplayerStoreError.unknownFormat }
        let root = CanonicalValue.object([
            "format": .string(Self.format), "schema": .int(Self.schema),
            "identity": identity.canonical, "ledger": ledger.canonical,
            "tradeLedger": tradeLedger.canonical,
            "tradeHistory": .array(tradeHistory.map(\.canonical)),
            "devices": .array(baseDeviceRecords.map(\.canonical)),
            "deviceAliases": .object(Dictionary(uniqueKeysWithValues:
                deviceAliases.map { ($0.key.ptbString, CanonicalValue.string($0.value)) })),
            "identityPrivateKey": .string(identityKey.privateKeyData.ptbHex),
            "trustedKeys": .object(Dictionary(uniqueKeysWithValues:
                trustedKeys.map { ($0.key.ptbString, CanonicalValue.string($0.value)) })),
            "pendingSyncJournal": pendingSyncJournal?.canonical ?? .null,
            "lastSyncNotes": .array(lastSyncNotes.suffix(50).map(\.canonical)),
            "observedEarned": .int(observedEarned),
            "knownCollection": .array(knownCollection.values
                .sorted { $0.id.ptbString < $1.id.ptbString }.map(\.stored)),
            "knownInventory": knownInventory.canonical,
            "knownPinnedSpeciesId": knownPinnedSpeciesID.map { .int($0) } ?? .null,
            "hasNativeSnapshot": .bool(hasNativeSnapshot),
        ])
        try Self.atomicWrite(CanonicalJSON.encode(root), to: Self.fileURL)
    }

    private static var fileURL: URL {
        CompanionStore.defaultURL().deletingLastPathComponent()
            .appendingPathComponent("multiplayer-state.json")
    }

    private static func atomicWrite(_ data: Data, to url: URL) throws {
        try FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let temporary = url.deletingLastPathComponent()
            .appendingPathComponent(".\(url.lastPathComponent).\(UUID().uuidString).tmp")
        do {
            try data.write(to: temporary)
            let handle = try FileHandle(forWritingTo: temporary)
            try handle.synchronize()
            try handle.close()
            if FileManager.default.fileExists(atPath: url.path) {
                _ = try FileManager.default.replaceItemAt(url, withItemAt: temporary)
            } else {
                try FileManager.default.moveItem(at: temporary, to: url)
            }
        } catch {
            try? FileManager.default.removeItem(at: temporary)
            throw error
        }
    }

    private static var nowMs: Int64 { Int64((Date().timeIntervalSince1970 * 1000).rounded()) }
}

enum MultiplayerStoreError: LocalizedError {
    case unknownFormat
    case newerSchema
    case invalidProjection(String)

    var errorDescription: String? {
        switch self {
        case .unknownFormat: return "Multiplayer data could not be read. The original file was kept."
        case .newerSchema: return "Please update PokeTokenBar to open this multiplayer data."
        case .invalidProjection(let reason): return reason
        }
    }
}

private extension String {
    var nilIfBlank: String? { trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : self }
}
