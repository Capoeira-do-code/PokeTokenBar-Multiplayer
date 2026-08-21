import Foundation
import PokeTokenBarKit

/// Converts the same native fixtures Python converted and compares the results.
///
/// The payload hash is the headline check: it covers every hashed field at once,
/// so a single mismatch means the two converters disagree somewhere rather than
/// leaving it to a list of assertions to happen to cover the right field. The
/// individual comparisons are there to say *where* when it does mismatch.
enum ConversionChecks {
    static let profileID = UUID(uuidString: "aaaaaaaa-0000-4000-8000-00000000000a")!
    static let trainerID = UUID(uuidString: "cccccccc-0000-4000-8000-00000000000c")!
    static let macDeviceID = UUID(uuidString: "11111111-0000-4000-8000-000000000001")!
    static let winDeviceID = UUID(uuidString: "22222222-0000-4000-8000-000000000002")!
    static let nowMs: Int64 = 1_760_000_000_000

    static var macIdentity: PortableIdentity {
        PortableIdentity(profileID: profileID, deviceID: macDeviceID, trainerID: trainerID,
                         displayName: "MacBook", platform: .macOS)
    }
    static var winIdentity: PortableIdentity {
        PortableIdentity(profileID: profileID, deviceID: winDeviceID, trainerID: trainerID,
                         displayName: "Gaming PC", platform: .windows)
    }

    static func loadSave(_ name: String) throws -> [String: Any] {
        let url = Repo.fixtures.appendingPathComponent("saves").appendingPathComponent(name)
        guard let object = NativeJSONBridge.object(try Data(contentsOf: url)) else {
            throw NSError(domain: "fixture", code: 1)
        }
        return object
    }

    static func run(_ check: Check) throws {
        try conversionVectors(check)
        try detection(check)
        try roundTrips(check)
    }

    static func conversionVectors(_ check: Check) throws {
        check.section("save conversion — vectors from Python")
        guard let cases = try Fixture.load("conversion-vectors.json")["cases"]?.arrayValue else {
            check.expect("cases present", false); return
        }

        for item in cases {
            let name = item.str("fixture")
            let platform = PortablePlatform(rawValue: item.str("sourcePlatform")) ?? .macOS
            let lifetime = item.int("lifetimeTokens")
            guard let expected = item["portable"] else { continue }

            let raw = try loadSave(name)
            let conversion: SaveConverter.Conversion
            switch platform {
            case .macOS:
                conversion = SaveConverter.fromMac(stateObject: raw, identity: macIdentity,
                                                   appVersion: "test", sourceDevice: "MacBook",
                                                   exportedAtMs: nowMs)
            case .windows:
                conversion = SaveConverter.fromWindows(stateObject: raw, identity: winIdentity,
                                                       appVersion: "test", sourceDevice: "Gaming PC",
                                                       exportedAtMs: nowMs, lifetimeTokens: lifetime)
            }
            let save = conversion.save
            let payload = save.payload

            check.equal("\(name): payloadHash", save.payloadHash, expected.str("payloadHash"))
            check.equal("\(name): collection ids",
                        payload.collection.map(\.id.ptbString).sorted(),
                        expected.list("collectionIds").compactMap(\.stringValue).sorted())
            check.equal("\(name): dex species",
                        payload.dex.map(\.speciesID).sorted(),
                        expected.intList("dexSpeciesIds").sorted())
            check.equal("\(name): wallet earned", payload.wallet.earned, expected.int("walletEarned"))
            check.equal("\(name): wallet spendable", payload.wallet.spendable,
                        expected.int("walletSpendable"))
            check.equal("\(name): shiny count", payload.collection.filter(\.isShiny).count,
                        expected.int("shinyCount"))
            check.equal("\(name): active id", payload.active?.pokemonID.ptbString,
                        expected.strOrNil("activePokemonId"))
            check.equal("\(name): active progress ppm", payload.active?.stageProgressPpm,
                        expected.intOrNil("activeStageProgressPpm"))
            check.equal("\(name): active native tokens", payload.active?.nativeStageTokens,
                        expected.intOrNil("activeNativeStageTokens"))
            check.equal("\(name): egg progress ppm", payload.egg?.progressPpm,
                        expected.intOrNil("eggProgressPpm"))
            check.equal("\(name): egg tier floor", payload.egg?.tierFloor?.rawValue,
                        expected.strOrNil("eggTierFloor"))
            check.equal("\(name): conversion notes", conversion.notes.sorted(),
                        expected.list("conversionNotes").compactMap(\.stringValue).sorted())

            // The reverse direction, to both platforms.
            if let wantMac = item["toMac"] {
                let (macState, macNotes) = SaveConverter.toMac(save, language: "en")
                check.equal("\(name): →mac usedSinceInstall",
                            NativeJSONBridge.int(macState, "usedSinceInstall"),
                            wantMac.int("usedSinceInstall"))
                check.equal("\(name): →mac spentTokens",
                            NativeJSONBridge.int(macState, "spentTokens"),
                            wantMac.int("spentTokens"))
                check.equal("\(name): →mac eggUsage",
                            NativeJSONBridge.int(macState, "eggUsage"), wantMac.int("eggUsage"))
                check.equal("\(name): →mac dex count",
                            NativeJSONBridge.dicts(macState, "dex").count, wantMac.int("dexCount"))
                check.equal("\(name): →mac dex ids",
                            NativeJSONBridge.dicts(macState, "dex")
                                .compactMap { $0["id"] as? String }.sorted(),
                            wantMac.list("dexIds").compactMap(\.stringValue).sorted())
                let active = macState["active"] as? [String: Any]
                check.equal("\(name): →mac usedAtStage",
                            active.map { NativeJSONBridge.int($0, "usedAtStage") },
                            wantMac.intOrNil("activeUsedAtStage"))
                check.equal("\(name): →mac active rarity",
                            active.map { NativeJSONBridge.string($0, "rarity") },
                            wantMac.strOrNil("activeRarity"))
                check.equal("\(name): →mac notes", Set(macNotes).sorted(),
                            wantMac.list("notes").compactMap(\.stringValue).sorted())
            }

            if let wantWin = item["toWindows"] {
                let (winState, winNotes) = SaveConverter.toWindows(
                    save, lifetimeTokens: 5_000_000_000, startedAt: "2026-08-21T00:00:00Z")
                check.equal("\(name): →win spent",
                            NativeJSONBridge.int(winState, "spent"), wantWin.int("spent"))
                check.equal("\(name): →win currency anchor",
                            NativeJSONBridge.int(winState, "currency_anchor"),
                            wantWin.int("currencyAnchor"))
                check.equal("\(name): →win candies",
                            NativeJSONBridge.int(winState, "candies"), wantWin.int("candies"))
                check.equal("\(name): →win catch log count",
                            NativeJSONBridge.dicts(winState, "catch_log").count,
                            wantWin.int("catchLogCount"))
                check.equal("\(name): →win catch log uuids",
                            NativeJSONBridge.dicts(winState, "catch_log")
                                .compactMap { $0["uuid"] as? String }.sorted(),
                            wantWin.list("catchLogUuids").compactMap(\.stringValue).sorted())
                if let companion = winState["companion"] as? [String: Any],
                   let wantCompanion = wantWin["companion"] {
                    check.equal("\(name): →win companion hatched",
                                NativeJSONBridge.bool(companion, "hatched"),
                                wantCompanion.bool("hatched"))
                    check.equal("\(name): →win companion bonus",
                                NativeJSONBridge.int(companion, "bonus"),
                                wantCompanion.int("bonus"))
                    check.equal("\(name): →win companion rarity",
                                NativeJSONBridge.string(companion, "rarity"),
                                wantCompanion.str("rarity"))
                    check.equal("\(name): →win companion nature",
                                NativeJSONBridge.string(companion, "nature"),
                                wantCompanion.str("nature"))
                }
                check.equal("\(name): →win notes", Set(winNotes).sorted(),
                            wantWin.list("notes").compactMap(\.stringValue).sorted())
            }
        }
    }

    static func detection(_ check: Check) throws {
        check.section("save conversion — format detection and refusals")
        let expectations: [(String, SaveFormat)] = [
            ("mac-current.json", .macRawState),
            ("mac-old.json", .macRawState),
            ("mac-envelope.json", .macEnvelope),
            ("windows-current.json", .windowsRawState),
            ("windows-old.json", .windowsRawState),
            ("windows-empty.json", .windowsRawState),
        ]
        for (name, want) in expectations {
            let url = Repo.fixtures.appendingPathComponent("saves").appendingPathComponent(name)
            check.noThrow("detect \(name)") {
                check.equal("\(name) format", try SaveDetection.detect(try Data(contentsOf: url)), want)
            }
        }

        func data(_ name: String) throws -> Data {
            try Data(contentsOf: Repo.fixtures.appendingPathComponent("saves")
                .appendingPathComponent(name))
        }
        check.throwsError("a foreign JSON file is refused") {
            _ = try SaveDetection.detect(try data("foreign.json"))
        }
        check.throwsError("a truncated file is refused") {
            _ = try SaveDetection.detect(try data("corrupt-truncated.json"))
        }
        // The distinction the existing macOS code makes, preserved: a newer
        // schema means "update the app", not "this is not a save".
        do {
            _ = try SaveDetection.detect(try data("future-schema.json"))
            check.expect("a newer schema is reported as such", false, "no error thrown")
        } catch SaveDetection.DetectionError.newerSchema(let found, let supported) {
            check.expect("a newer schema is reported as such", found == 99 && supported == 1)
        } catch {
            check.expect("a newer schema is reported as such", false, "\(error)")
        }
        check.throwsError("an oversized file is refused before parsing") {
            _ = try SaveDetection.detect(Data(repeating: 0x20, count: SaveDetection.maxFileBytes + 1))
        }
    }

    static func roundTrips(_ check: Check) throws {
        check.section("save conversion — round trips")

        // mac → portable → mac must be exact for the fields the app reads back.
        let macRaw = try loadSave("mac-current.json")
        let macSave = SaveConverter.fromMac(stateObject: macRaw, identity: macIdentity,
                                            appVersion: "test", sourceDevice: "MacBook",
                                            exportedAtMs: nowMs).save
        let (macBack, _) = SaveConverter.toMac(macSave, language: "ko")
        check.equal("mac→portable→mac lifetime",
                    NativeJSONBridge.int(macBack, "usedSinceInstall"),
                    NativeJSONBridge.int(macRaw, "usedSinceInstall"))
        check.equal("mac→portable→mac spent",
                    NativeJSONBridge.int(macBack, "spentTokens"),
                    NativeJSONBridge.int(macRaw, "spentTokens"))
        if let before = macRaw["active"] as? [String: Any],
           let after = macBack["active"] as? [String: Any] {
            check.equal("mac→portable→mac usedAtStage is exact, not re-rounded",
                        NativeJSONBridge.int(after, "usedAtStage"),
                        NativeJSONBridge.int(before, "usedAtStage"))
            check.equal("mac→portable→mac shiny", NativeJSONBridge.bool(after, "isShiny"), true)
            check.equal("mac→portable→mac nature", NativeJSONBridge.string(after, "nature"), "modest")
        } else {
            check.expect("mac→portable→mac keeps the companion", false)
        }
        check.equal("mac→portable→mac dex ids",
                    NativeJSONBridge.dicts(macBack, "dex").compactMap { $0["id"] as? String }.sorted(),
                    NativeJSONBridge.dicts(macRaw, "dex").compactMap { $0["id"] as? String }.sorted())
        check.equal("interface language is the receiving device's, not the file's",
                    NativeJSONBridge.string(macBack, "language"), "ko")

        // The envelope encoding and the live-save encoding must agree.
        let envelope = try loadSave("mac-envelope.json")
        if let inner = envelope["state"] as? [String: Any] {
            let fromEnvelope = SaveConverter.fromMac(stateObject: inner, identity: macIdentity,
                                                     appVersion: "test", sourceDevice: "MacBook",
                                                     exportedAtMs: nowMs).save
            let dragonite = fromEnvelope.payload.collection.first { $0.finalSpeciesID == 149 }
            check.equal("ISO-8601 dates in an export read the same as the live save's Double",
                        dragonite?.caughtAtMs, 1_750_000_000_000)
        }

        // A portable save survives encode → decode byte for byte.
        check.noThrow("portable save round-trips through its own encoding") {
            let encoded = macSave.encoded()
            let decoded = try PortableSave.decode(encoded)
            check.equal("payload hash stable", decoded.payloadHash, macSave.payloadHash)
            check.equal("re-encode is byte identical", decoded.encoded(), encoded)
        }

        // Tampering has to be caught.
        check.throwsError("a tampered payload is refused") {
            var encoded = String(decoding: macSave.encoded(), as: UTF8.self)
            encoded = encoded.replacingOccurrences(of: "\"earned\":4200000000",
                                                   with: "\"earned\":9900000000")
            _ = try PortableSave.decode(Data(encoded.utf8))
        }

        check.section("save conversion — preview")
        let preview = macSave.preview()
        check.equal("preview counts Pokemon", preview.pokemonCount, 3)
        check.equal("preview counts shinies", preview.shinyCount, 2)
        check.equal("preview reports the source platform", preview.sourcePlatform, .macOS)
        check.expect("preview reports spendable tokens", preview.spendableTokens == 3_100_000_000,
                     "got \(preview.spendableTokens)")
    }
}

/// `NativeJSON` is internal to the Kit; the check suite needs the same readers.
enum NativeJSONBridge {
    static func object(_ data: Data) -> [String: Any]? {
        (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }
    static func int(_ dict: [String: Any], _ key: String, _ fallback: Int = 0) -> Int {
        guard let n = dict[key] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else {
            return fallback
        }
        return Int(clamping: n.int64Value)
    }
    static func bool(_ dict: [String: Any], _ key: String, _ fallback: Bool = false) -> Bool {
        (dict[key] as? Bool) ?? fallback
    }
    static func string(_ dict: [String: Any], _ key: String, _ fallback: String = "") -> String {
        (dict[key] as? String) ?? fallback
    }
    static func dicts(_ dict: [String: Any], _ key: String) -> [[String: Any]] {
        (dict[key] as? [Any])?.compactMap { $0 as? [String: Any] } ?? []
    }
}
