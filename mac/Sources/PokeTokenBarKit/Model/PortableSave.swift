import Foundation

/// The canonical cross-platform save.
///
/// Wrapped in an envelope for exactly the reason the existing macOS
/// `SaveEnvelope` is: the payload decodes leniently so that one damaged field
/// costs that field rather than the whole Pokedex — which also means *any* JSON
/// would "load successfully" as an empty profile. The `format` and `schema`
/// fields have no defaults and are checked first, so picking the wrong file
/// fails as "that is not a save" instead of silently wiping progress.
///
/// `payloadHash` is over the canonical bytes. It catches a truncated download or
/// a hand-edit, and it gives an import preview something to state plainly.
public struct PortableSave: Equatable, Sendable {
    public static let formatID = "poketokenbar.portable-save"
    public static let schemaVersion = 1

    public var appVersion: String
    public var sourcePlatform: PortablePlatform
    public var sourceDevice: String
    public var exportedAtMs: Int64
    public var payload: Payload
    /// Anything the conversion could not carry across exactly. Shown in the
    /// import preview — a lossy conversion the user is not told about is
    /// indistinguishable from a bug.
    public var conversionNotes: [String]

    public struct Payload: Equatable, Sendable {
        public var identity: PortableIdentity
        public var devices: [PortableDeviceRecord]
        public var collection: [TradePokemon]
        public var active: PortableActiveCompanion?
        public var egg: PortableEgg?
        public var dex: [PortableDexRecord]
        public var inventory: PortableInventory
        public var wallet: PortableWallet
        public var pinnedSpeciesID: Int?
        public var tradeHistory: [PortableTradeRecord]
        public var ledger: EventLedger

        public init(identity: PortableIdentity,
                    devices: [PortableDeviceRecord] = [],
                    collection: [TradePokemon] = [],
                    active: PortableActiveCompanion? = nil,
                    egg: PortableEgg? = nil,
                    dex: [PortableDexRecord] = [],
                    inventory: PortableInventory = PortableInventory(),
                    wallet: PortableWallet = PortableWallet(),
                    pinnedSpeciesID: Int? = nil,
                    tradeHistory: [PortableTradeRecord] = [],
                    ledger: EventLedger = EventLedger()) {
            self.identity = identity
            self.devices = devices
            self.collection = collection
            self.active = active
            self.egg = egg
            self.dex = dex
            self.inventory = inventory
            self.wallet = wallet
            self.pinnedSpeciesID = pinnedSpeciesID
            self.tradeHistory = tradeHistory
            self.ledger = ledger
        }

        /// Sorted everywhere, so the same profile always hashes the same.
        ///
        /// Note what is absent, and stays absent: no API keys, no OAuth tokens,
        /// no prompts or responses, no project names or paths, no raw session
        /// logs, no UI language, no window or pet position. Coding activity is
        /// present only as anonymous contribution ids and token counts.
        public var canonical: CanonicalValue {
            .object([
                "identity": identity.canonical,
                "devices": .array(devices.sorted { $0.deviceID.ptbString < $1.deviceID.ptbString }
                    .map(\.canonical)),
                "collection": .array(collection.sorted { $0.id.ptbString < $1.id.ptbString }
                    .map(\.stored)),
                "active": active?.stored ?? .null,
                "egg": egg?.stored ?? .null,
                "dex": .array(dex.sorted { $0.speciesID < $1.speciesID }.map(\.canonical)),
                "inventory": inventory.canonical,
                "wallet": wallet.canonical,
                "pinnedSpeciesId": pinnedSpeciesID.map { CanonicalValue.int($0) } ?? .null,
                "tradeHistory": .array(tradeHistory.sorted { $0.tradeID.ptbString < $1.tradeID.ptbString }
                    .map(\.canonical)),
                "ledger": ledger.canonical,
            ])
        }

        public init?(stored value: CanonicalValue) {
            guard let raw = value["identity"], let identity = PortableIdentity(stored: raw) else {
                return nil
            }
            self.identity = identity
            devices = value.list("devices").compactMap(PortableDeviceRecord.init(stored:))
            collection = value.list("collection").compactMap(TradePokemon.init(stored:))
            active = value["active"].flatMap(PortableActiveCompanion.init(stored:))
            egg = (value["egg"]?.isNull ?? true) ? nil : PortableEgg(stored: value["egg"]!)
            dex = value.list("dex").map(PortableDexRecord.init(stored:))
            inventory = PortableInventory(stored: value["inventory"] ?? .object([:]))
            wallet = PortableWallet(stored: value["wallet"] ?? .object([:]))
            pinnedSpeciesID = value.intOrNil("pinnedSpeciesId")
            tradeHistory = value.list("tradeHistory").compactMap(PortableTradeRecord.init(stored:))
            ledger = EventLedger(stored: value["ledger"] ?? .object([:]))
        }
    }

    public init(appVersion: String, sourcePlatform: PortablePlatform, sourceDevice: String,
                exportedAtMs: Int64, payload: Payload, conversionNotes: [String] = []) {
        self.appVersion = appVersion
        self.sourcePlatform = sourcePlatform
        self.sourceDevice = sourceDevice
        self.exportedAtMs = exportedAtMs
        self.payload = payload
        self.conversionNotes = conversionNotes
    }

    public var payloadHash: String { StableHash.taggedHex("ptb.portable-save.v1", payload.canonical) }

    public var canonical: CanonicalValue {
        .object([
            "format": .string(PortableSave.formatID),
            "schema": .int(PortableSave.schemaVersion),
            "appVersion": .string(appVersion),
            "sourcePlatform": .string(sourcePlatform.rawValue),
            "sourceDevice": .string(sourceDevice),
            "exportedAtMs": .int(exportedAtMs),
            "conversionNotes": .strings(conversionNotes),
            "payload": payload.canonical,
            "payloadHash": .string(payloadHash),
        ])
    }

    public func encoded() -> Data { CanonicalJSON.encode(canonical) }

    public enum PortableError: Error, Equatable {
        case notASaveFile
        case newerSchema(found: Int, supported: Int)
        case fileTooLarge(bytes: Int, limit: Int)
        case payloadHashMismatch(expected: String, found: String)
        case unreadablePayload
    }

    /// Strict on the envelope, lenient inside it — the same split the macOS
    /// implementation already uses, and for the same reason.
    public static func decode(_ data: Data) throws -> PortableSave {
        guard data.count <= SaveDetection.maxFileBytes else {
            throw PortableError.fileTooLarge(bytes: data.count, limit: SaveDetection.maxFileBytes)
        }
        guard let root = try? CanonicalJSON.parse(data), let dict = root.objectValue else {
            throw PortableError.notASaveFile
        }
        guard dict["format"]?.stringValue == formatID else { throw PortableError.notASaveFile }
        let schema = Int(dict["schema"]?.intValue ?? 0)
        guard schema <= schemaVersion else {
            throw PortableError.newerSchema(found: schema, supported: schemaVersion)
        }
        guard let rawPayload = dict["payload"], let payload = Payload(stored: rawPayload) else {
            throw PortableError.unreadablePayload
        }

        // These arrays are keyed by identity in the live application.
        // Validate before constructing dictionaries or adding wallet columns.
        let wallet = payload.wallet
        let limit = 1_000_000_000_000_000
        let columns = [wallet.earned, wallet.shopSpent, wallet.tradeReceived, wallet.tradeSent]
        let counts = ["rareCandy", "mint", "shinyCharm"].map {
            rawPayload["inventory"]?.int($0) ?? 0
        }
        let owned = Set(payload.collection.map(\.id))
        guard owned.count == payload.collection.count,
              payload.active.map({ owned.contains($0.pokemonID) }) ?? true,
              Set(payload.devices.map(\.deviceID)).count == payload.devices.count,
              Set(payload.tradeHistory.map(\.tradeID)).count == payload.tradeHistory.count,
              (columns + counts).allSatisfy({ (0...limit).contains($0) }),
              (-limit...limit).contains(wallet.adjustments), wallet.spendable >= 0 else {
            throw PortableError.unreadablePayload
        }

        let save = PortableSave(
            appVersion: root.str("appVersion"),
            sourcePlatform: PortablePlatform(rawValue: root.str("sourcePlatform")) ?? .macOS,
            sourceDevice: root.str("sourceDevice"),
            exportedAtMs: root.int64OrNil("exportedAtMs") ?? 0,
            payload: payload,
            conversionNotes: root.list("conversionNotes").compactMap(\.stringValue))

        // The hash is advisory for older files that predate it, but a *present*
        // hash that disagrees means the file was altered after export and the
        // import should stop rather than apply half-trusted state.
        if let declared = root.strOrNil("payloadHash"), !declared.isEmpty {
            guard declared == save.payloadHash else {
                throw PortableError.payloadHashMismatch(expected: declared, found: save.payloadHash)
            }
        }
        return save
    }

    // MARK: preview

    /// What the confirmation dialog shows before anything is overwritten.
    ///
    /// Deliberately concrete. "Are you sure?" tells the user nothing; "this
    /// replaces 41 Pokemon including 3 shinies" lets them notice they picked the
    /// wrong file.
    public struct Preview: Equatable, Sendable {
        public var sourcePlatform: PortablePlatform
        public var sourceDevice: String
        public var exportedAtMs: Int64
        public var pokemonCount: Int
        public var shinyCount: Int
        public var dexCount: Int
        public var currentPokemon: String
        public var spendableTokens: Int
        public var lifetimeTokens: Int
        public var rareCandy: Int
        public var mints: Int
        public var shinyCharms: Int
        public var tradeCount: Int
        public var eventCount: Int
        public var conversionNotes: [String]
    }

    public func preview(speciesName: (Int) -> String = { "#\($0)" }) -> Preview {
        let active = payload.active.flatMap { a in payload.collection.first { $0.id == a.pokemonID } }
        let currentName: String
        if let active {
            currentName = speciesName(active.currentSpeciesID) + (active.isShiny ? " ✨" : "")
        } else if payload.egg != nil {
            currentName = "Egg"
        } else {
            currentName = "—"
        }
        return Preview(
            sourcePlatform: sourcePlatform,
            sourceDevice: sourceDevice,
            exportedAtMs: exportedAtMs,
            pokemonCount: payload.collection.count,
            shinyCount: payload.collection.filter(\.isShiny).count,
            dexCount: payload.dex.count,
            currentPokemon: currentName,
            spendableTokens: payload.wallet.spendable,
            lifetimeTokens: payload.wallet.earned,
            rareCandy: payload.inventory.rareCandy,
            mints: payload.inventory.mint,
            shinyCharms: payload.inventory.shinyCharm,
            tradeCount: payload.tradeHistory.count,
            eventCount: payload.ledger.events.count,
            conversionNotes: conversionNotes)
    }
}
