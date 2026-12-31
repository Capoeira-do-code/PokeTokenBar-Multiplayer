import Foundation
import PokeTokenBarKit

/// Product bridge between CompanionStore and the platform-neutral save core.
/// The interoperability package intentionally knows nothing about app storage;
/// this type owns the Mac's persistent profile/device identity and converts the
/// four accepted save formats into the existing, safely applied SaveEnvelope.
enum PortableTransfer {
    struct Decoded {
        var envelope: SaveEnvelope
        var notes: [String]
        var portable: PortableSave?
    }

    private enum Key {
        static let profile = "multiplayer.profileID"
        static let device = "multiplayer.deviceID"
        static let trainer = "multiplayer.trainerID"
        static let name = "multiplayer.displayName"
    }

    static func identity(deviceName: String) -> PortableIdentity {
        let defaults = UserDefaults.standard
        func persistentUUID(_ key: String) -> UUID {
            if let raw = defaults.string(forKey: key), let id = UUID(uuidString: raw) {
                return id
            }
            let id = UUID()
            defaults.set(id.uuidString.lowercased(), forKey: key)
            return id
        }
        let chosen = defaults.string(forKey: Key.name)
        return PortableIdentity(
            profileID: persistentUUID(Key.profile),
            deviceID: persistentUUID(Key.device),
            trainerID: persistentUUID(Key.trainer),
            displayName: (chosen?.isEmpty == false ? chosen : deviceName),
            platform: .macOS)
    }

    static func export(nativeEnvelope data: Data, appVersion: String,
                       deviceName: String) throws -> Data {
        guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let state = root["state"] as? [String: Any] else {
            throw SaveTransferError.notASaveFile
        }
        var converted = SaveConverter.fromMac(
            stateObject: state, identity: identity(deviceName: deviceName),
            appVersion: appVersion, sourceDevice: deviceName,
            exportedAtMs: Int64((Date().timeIntervalSince1970 * 1000).rounded()))
        if let stored = try? loadPortableMetadata(),
           stored.payload.identity.profileID == converted.save.payload.identity.profileID {
            mergeMetadata(stored.payload, into: &converted.save.payload)
        }
        return converted.save.encoded()
    }

    /// The native save has one active slot plus graduated records. Keep
    /// ownership of any other received individuals, and preserve provenance
    /// and historical Dex entries even after a trade or a second transfer.
    static func mergeMetadata(_ stored: PortableSave.Payload, into live: inout PortableSave.Payload) {
        live.ledger = stored.ledger
        live.tradeHistory = stored.tradeHistory
        live.devices = stored.devices
        let previous = Dictionary(stored.collection.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let nativeIDs = Set(live.collection.map(\.id))
        for index in live.collection.indices {
            guard let prior = previous[live.collection[index].id] else { continue }
            live.collection[index].originalTrainerID = prior.originalTrainerID
            live.collection[index].originalPlatform = prior.originalPlatform
            if prior.rarity == .veryRare { live.collection[index].rarity = .veryRare }
            if live.collection[index].names == nil { live.collection[index].names = prior.names }
        }
        live.collection += stored.collection.filter {
            !$0.graduated && $0.id != stored.active?.pokemonID && !nativeIDs.contains($0.id)
        }
        var dex = Dictionary(live.dex.map { ($0.speciesID, $0) }, uniquingKeysWith: PortableDexRecord.merged)
        for record in stored.dex {
            if let current = dex[record.speciesID] {
                dex[record.speciesID] = .merged(current, record)
            } else {
                dex[record.speciesID] = record
            }
        }
        live.dex = Array(dex.values)
        // Native saves store one signed net credit. Restore the breakdown
        // when it describes the same balance, keeping native usage/spending.
        let prior = stored.wallet
        if prior.tradeCredits + prior.adjustments == live.wallet.tradeCredits {
            live.wallet.tradeReceived = prior.tradeReceived
            live.wallet.tradeSent = prior.tradeSent
            live.wallet.adjustments = prior.adjustments
        }
    }

    static func decode(_ data: Data, current: CompanionState,
                       appVersion: String, deviceName: String) throws -> Decoded {
        switch try SaveDetection.detect(data) {
        case .macEnvelope:
            let envelope = try SaveTransfer.decode(data)
            let native = try JSONSerialization.jsonObject(with: JSONEncoder().encode(envelope.state))
            guard let state = native as? [String: Any] else { throw SaveTransferError.notASaveFile }
            let converted = SaveConverter.fromMac(
                stateObject: state, identity: identity(deviceName: deviceName),
                appVersion: envelope.appVersion, sourceDevice: envelope.sourceDevice,
                exportedAtMs: Int64(envelope.exportedAt.timeIntervalSince1970 * 1000))
            return Decoded(envelope: envelope, notes: converted.notes, portable: converted.save)

        case .portable:
            let portable = try PortableSave.decode(data)
            let (state, notes) = SaveConverter.toMac(
                portable, language: current.language.rawValue,
                existingCandyGrantTier: current.candyGrantTier.mapValues { $0 as Any })
            let envelope = try envelope(from: state, appVersion: appVersion,
                                        source: portable.sourceDevice)
            return Decoded(envelope: envelope,
                           notes: portable.conversionNotes + notes,
                           portable: portable)

        case .windowsRawState:
            guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                throw SaveTransferError.notASaveFile
            }
            let converted = SaveConverter.fromWindows(
                stateObject: root, identity: identity(deviceName: deviceName),
                appVersion: appVersion, sourceDevice: "Windows",
                exportedAtMs: Int64((Date().timeIntervalSince1970 * 1000).rounded()),
                lifetimeTokens: current.usedSinceInstall)
            let (state, notes) = SaveConverter.toMac(
                converted.save, language: current.language.rawValue,
                existingCandyGrantTier: current.candyGrantTier.mapValues { $0 as Any })
            return Decoded(
                envelope: try envelope(from: state, appVersion: appVersion, source: "Windows"),
                notes: converted.notes + notes, portable: converted.save)

        case .macRawState:
            guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                throw SaveTransferError.notASaveFile
            }
            let converted = SaveConverter.fromMac(
                stateObject: root, identity: identity(deviceName: deviceName),
                appVersion: appVersion, sourceDevice: "Mac",
                exportedAtMs: Int64((Date().timeIntervalSince1970 * 1000).rounded()))
            let (state, notes) = SaveConverter.toMac(
                converted.save, language: current.language.rawValue,
                existingCandyGrantTier: current.candyGrantTier.mapValues { $0 as Any })
            return Decoded(
                envelope: try envelope(from: state, appVersion: appVersion, source: "Mac"),
                notes: converted.notes + notes, portable: converted.save)
        }
    }

    private static func envelope(from object: [String: Any], appVersion: String,
                                 source: String) throws -> SaveEnvelope {
        let ready = jsonReady(object)
        let data = try JSONSerialization.data(withJSONObject: ready, options: [.sortedKeys])
        let state = try JSONDecoder().decode(CompanionState.self, from: data)
        return SaveEnvelope(format: SaveEnvelope.formatID,
                            schema: SaveEnvelope.schemaVersion,
                            appVersion: appVersion, exportedAt: Date(),
                            sourceDevice: source, state: SaveTransfer.sanitized(state))
    }

    private static func jsonReady(_ value: Any) -> Any {
        if let date = value as? Date { return date.timeIntervalSinceReferenceDate }
        if let list = value as? [Any] { return list.map(jsonReady) }
        if let dict = value as? [String: Any] {
            return dict.mapValues(jsonReady)
        }
        return value
    }

    private static func adoptProfile(_ imported: PortableIdentity) {
        let defaults = UserDefaults.standard
        defaults.set(imported.profileID.uuidString.lowercased(), forKey: Key.profile)
        defaults.set(imported.trainerID.uuidString.lowercased(), forKey: Key.trainer)
    }

    /// Called only after the user confirmed and CompanionStore durably applied
    /// the imported state. Preview/cancel must have no identity side effects.
    static func commitMetadata(_ save: PortableSave?) throws {
        guard let save else { return }
        try persistPortableMetadata(save)
        adoptProfile(save.payload.identity)
    }

    /// Product multiplayer bridge access. The metadata remains inside the app
    /// support directory; only portable exports include its public game data.
    static func currentMetadata() -> PortableSave? {
        try? loadPortableMetadata()
    }

    static func replaceMetadata(_ save: PortableSave) throws {
        try persistPortableMetadata(save)
    }

    private static var metadataURL: URL {
        CompanionStore.defaultURL().deletingLastPathComponent()
            .appendingPathComponent("portable-metadata.ptbsave")
    }

    private static func persistPortableMetadata(_ save: PortableSave) throws {
        try FileManager.default.createDirectory(
            at: metadataURL.deletingLastPathComponent(),
            withIntermediateDirectories: true)
        try save.encoded().write(to: metadataURL, options: .atomic)
    }

    private static func loadPortableMetadata() throws -> PortableSave {
        try PortableSave.decode(Data(contentsOf: metadataURL))
    }
}

extension CompanionState {
    /// Only for a trade or sync within this profile. Portable v1 carries ownership
    /// and progress, but has no fields for the individual Mac profiles or forms.
    mutating func retainLocalDetails(from local: CompanionState) {
        notifiedDexCompletions = local.notifiedDexCompletions
        dexCompletionsSeeded = local.dexCompletionsSeeded
        if representativeSpeciesID == local.representativeSpeciesID {
            representativeForm = local.representativeForm
        }
        if active == nil, local.active == nil, pendingHatchID == local.pendingHatchID {
            pendingForm = local.pendingForm
            eggPrayers = local.eggPrayers
        }
        if let prior = local.active, var mon = active,
           prior.id.lowercased() == mon.id.lowercased() {
            mon.profile = prior.profile
            mon.form = prior.form
            mon.prayers = prior.prayers
            mon.hasGrowthBoost = prior.hasGrowthBoost
            mon.dittoDisguise = prior.dittoDisguise
            mon.dittoRevealed = prior.dittoRevealed
            active = mon
        }
        let previous = Dictionary(local.dex.map { ($0.id.lowercased(), $0) },
                                  uniquingKeysWith: { first, _ in first })
        for index in dex.indices {
            let id = dex[index].id.lowercased()
            if let entry = previous[id], !entry.isReleased {
                dex[index].profile = entry.profile
                dex[index].form = entry.form
                dex[index].prayers = entry.prayers
                dex[index].namesVersion = entry.namesVersion
            } else if let prior = local.active, prior.id.lowercased() == id {
                dex[index].profile = prior.profile
                dex[index].form = prior.form
                dex[index].prayers = prior.prayers
            }
        }
        let owned = Set(dex.map { $0.id.lowercased() })
        dex += local.dex.filter { $0.isReleased && !owned.contains($0.id.lowercased()) }
        reconcileRepresentativeSelection()
    }
}
