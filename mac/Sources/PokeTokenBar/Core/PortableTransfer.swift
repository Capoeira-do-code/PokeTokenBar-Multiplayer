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
        // The current app does not yet project every event into its ledger, but
        // it does preserve ledger/trade fields whenever a portable save was
        // imported, so a Mac -> Windows -> Mac transfer never strips them.
        if let stored = try? loadPortableMetadata() {
            converted.save.payload.ledger = stored.payload.ledger
            converted.save.payload.tradeHistory = stored.payload.tradeHistory
            converted.save.payload.devices = stored.payload.devices
        }
        return converted.save.encoded()
    }

    static func decode(_ data: Data, current: CompanionState,
                       appVersion: String, deviceName: String) throws -> Decoded {
        switch try SaveDetection.detect(data) {
        case .macEnvelope:
            return Decoded(envelope: try SaveTransfer.decode(data), notes: [], portable: nil)

        case .portable:
            let portable = try PortableSave.decode(data)
            try validate(portable)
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

    private static func validate(_ save: PortableSave) throws {
        let ids = save.payload.collection.map(\.id)
        guard Set(ids).count == ids.count else { throw PortableSave.PortableError.unreadablePayload }
        if let active = save.payload.active {
            guard ids.contains(active.pokemonID) else {
                throw PortableSave.PortableError.unreadablePayload
            }
        }
        guard save.payload.wallet.spendable >= 0,
              save.payload.inventory.rareCandy >= 0,
              save.payload.inventory.mint >= 0,
              save.payload.inventory.shinyCharm >= 0 else {
            throw PortableSave.PortableError.unreadablePayload
        }
    }

    private static func adoptProfile(_ imported: PortableIdentity) {
        let defaults = UserDefaults.standard
        defaults.set(imported.profileID.uuidString.lowercased(), forKey: Key.profile)
        defaults.set(imported.trainerID.uuidString.lowercased(), forKey: Key.trainer)
    }

    /// Called only after the user confirmed and CompanionStore durably applied
    /// the imported state. Preview/cancel must have no identity side effects.
    static func commitMetadata(_ save: PortableSave?) {
        guard let save else { return }
        adoptProfile(save.payload.identity)
        try? persistPortableMetadata(save)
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
        let base = FileManager.default.urls(for: .applicationSupportDirectory,
                                            in: .userDomainMask).first!
        return base.appendingPathComponent("PokeTokenBar", isDirectory: true)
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
