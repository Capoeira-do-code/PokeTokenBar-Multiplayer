import Foundation

/// Readers for each platform's *own* save file.
///
/// These deliberately do not go through `CanonicalJSON`. A native save is not
/// canonical: macOS writes `Date` as a floating-point interval, encodes
/// `[Int: [String: String]]` as a flat alternating array, and `Set` as an
/// unordered list. Canonical parsing rejects floats on purpose, so native files
/// are read with `JSONSerialization` and normalised on the way in.
///
/// Both platforms can read both formats. That is the whole point: a Windows user
/// handed a macOS export should not have to convert it somewhere else first.
enum NativeJSON {
    static func object(_ data: Data) -> [String: Any]? {
        (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }

    static func int(_ dict: [String: Any], _ key: String, _ fallback: Int = 0) -> Int {
        if let n = dict[key] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() {
            return Int(clamping: n.int64Value)
        }
        return fallback
    }

    static func intOrNil(_ dict: [String: Any], _ key: String) -> Int? {
        guard let n = dict[key] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        return Int(clamping: n.int64Value)
    }

    static func bool(_ dict: [String: Any], _ key: String, _ fallback: Bool = false) -> Bool {
        (dict[key] as? Bool) ?? fallback
    }

    static func string(_ dict: [String: Any], _ key: String, _ fallback: String = "") -> String {
        (dict[key] as? String) ?? fallback
    }

    static func stringOrNil(_ dict: [String: Any], _ key: String) -> String? {
        dict[key] as? String
    }

    static func ints(_ dict: [String: Any], _ key: String) -> [Int] {
        (dict[key] as? [Any])?.compactMap { ($0 as? NSNumber).map { Int(clamping: $0.int64Value) } } ?? []
    }

    static func dicts(_ dict: [String: Any], _ key: String) -> [[String: Any]] {
        (dict[key] as? [Any])?.compactMap { $0 as? [String: Any] } ?? []
    }

    /// macOS dates arrive two different ways and both have to work.
    ///
    /// `CompanionStore.save()` uses a plain `JSONEncoder`, so `caughtAt` is a
    /// `Double` counting from 2001-01-01. `SaveTransfer.encode` sets
    /// `.iso8601`, so the same field in an *exported* envelope is a string.
    /// Reading only one of them would make exports and live saves behave
    /// differently for no reason the user could see.
    static func macDateMs(_ dict: [String: Any], _ key: String) -> Int64? {
        if let text = dict[key] as? String {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            let date = formatter.date(from: text) ?? {
                let plain = ISO8601DateFormatter()
                plain.formatOptions = [.withInternetDateTime]
                return plain.date(from: text)
            }()
            return date.map { Int64(($0.timeIntervalSince1970 * 1000).rounded()) }
        }
        if let n = dict[key] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() {
            // Seconds since the Apple reference date (2001-01-01).
            let date = Date(timeIntervalSinceReferenceDate: n.doubleValue)
            return Int64((date.timeIntervalSince1970 * 1000).rounded())
        }
        return nil
    }

    /// ISO-8601 as the Windows side writes it (`datetime.isoformat`).
    static func isoMs(_ dict: [String: Any], _ key: String) -> Int64? {
        guard let text = dict[key] as? String, !text.isEmpty else { return nil }
        for options in [[ISO8601DateFormatter.Options.withInternetDateTime, .withFractionalSeconds],
                        [ISO8601DateFormatter.Options.withInternetDateTime]] {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = ISO8601DateFormatter.Options(options)
            if let date = formatter.date(from: text) {
                return Int64((date.timeIntervalSince1970 * 1000).rounded())
            }
        }
        // Python's `isoformat()` omits the zone for a naive datetime; the
        // Windows app writes UTC, so read it as such rather than dropping it.
        let naive = DateFormatter()
        naive.locale = Locale(identifier: "en_US_POSIX")
        naive.timeZone = TimeZone(identifier: "UTC")
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss"] {
            naive.dateFormat = format
            if let date = naive.date(from: text) {
                return Int64((date.timeIntervalSince1970 * 1000).rounded())
            }
        }
        return nil
    }

    static func msToISO(_ ms: Int64?) -> String? {
        guard let ms else { return nil }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: Date(timeIntervalSince1970: Double(ms) / 1000))
    }

    /// Swift encodes `[Int: V]` as a flat `[k, v, k, v, …]` array, not an object.
    /// Both shapes are accepted so a hand-edited save still loads.
    static func intKeyedNames(_ raw: Any?) -> [Int: [String: String]]? {
        func languages(_ any: Any) -> [String: String]? {
            (any as? [String: Any])?.compactMapValues { $0 as? String }
        }
        if let flat = raw as? [Any] {
            var out: [Int: [String: String]] = [:]
            var index = 0
            while index + 1 < flat.count {
                if let key = (flat[index] as? NSNumber)?.intValue, let value = languages(flat[index + 1]) {
                    out[key] = value
                }
                index += 2
            }
            return out.isEmpty ? nil : out
        }
        if let object = raw as? [String: Any] {
            var out: [Int: [String: String]] = [:]
            for (key, value) in object {
                if let id = Int(key), let langs = languages(value) { out[id] = langs }
            }
            return out.isEmpty ? nil : out
        }
        return nil
    }
}

/// What kind of file the user just picked.
public enum SaveFormat: String, Sendable, Equatable {
    /// `poketokenbar.portable-save` — the cross-platform format.
    case portable
    /// `poketokenbar.save` — the existing macOS export envelope.
    case macEnvelope
    /// A bare macOS `companion-state.json`.
    case macRawState
    /// A Windows `save.json`.
    case windowsRawState
}

public enum SaveDetection {
    public enum DetectionError: Error, Equatable {
        case notASaveFile
        case newerSchema(found: Int, supported: Int)
        case fileTooLarge(bytes: Int, limit: Int)
        case unreadable(String)
    }

    /// Mirrors `SaveTransfer.maxFileBytes`. A save is a few KB; without a cap a
    /// huge JSON blocks the UI thread for seconds while it parses.
    public static let maxFileBytes = 8 * 1024 * 1024

    /// Work out which of the four formats a file is, before trying to use it.
    ///
    /// Order matters. The two envelope formats declare themselves, so they are
    /// checked first and a newer schema is reported as *"update the app"* rather
    /// than *"this is not a save"* — the existing macOS code learned that
    /// distinction the hard way and it is preserved here.
    ///
    /// The bare-state formats have no marker, so they are identified by fields
    /// only they have. That is why the marker check has to come first: a
    /// portable save also contains a `dex`, and guessing would misread it.
    public static func detect(_ data: Data) throws -> SaveFormat {
        guard data.count <= maxFileBytes else {
            throw DetectionError.fileTooLarge(bytes: data.count, limit: maxFileBytes)
        }
        guard let root = NativeJSON.object(data) else { throw DetectionError.notASaveFile }

        if let format = root["format"] as? String {
            let schema = NativeJSON.int(root, "schema", 0)
            switch format {
            case PortableSave.formatID:
                guard schema <= PortableSave.schemaVersion else {
                    throw DetectionError.newerSchema(found: schema, supported: PortableSave.schemaVersion)
                }
                return .portable
            case "poketokenbar.save":
                guard schema <= 1 else {
                    throw DetectionError.newerSchema(found: schema, supported: 1)
                }
                return .macEnvelope
            default:
                throw DetectionError.notASaveFile
            }
        }

        // Windows: a `companion` object plus its own aggregate Pokedex.
        if root["companion"] is [String: Any] || root["catch_log"] is [Any] || root["currency_anchor"] != nil {
            return .windowsRawState
        }
        // macOS: the lifetime counter and the Dex list are both distinctive.
        if root["usedSinceInstall"] != nil || root["collectedFinals"] != nil
            || (root["dex"] is [Any] && root["spentTokens"] != nil) {
            return .macRawState
        }
        throw DetectionError.notASaveFile
    }
}
