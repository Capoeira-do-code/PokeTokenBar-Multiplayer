import Foundation

/// Deterministic JSON used for every value that is hashed or signed.
///
/// `JSONEncoder` and Python's `json.dumps` disagree about key order, float
/// formatting, unicode escaping and separators, so anything whose bytes have to
/// match across the two implementations is built from this type instead. The
/// grammar is fixed by `docs/portable-save-v1.md` and is deliberately smaller
/// than JSON: there are **no floating point numbers**, because no two runtimes
/// agree on how to print them. Fractions travel as integer parts-per-million.
public indirect enum CanonicalValue: Equatable, Sendable {
    case null
    case bool(Bool)
    case int(Int64)
    case string(String)
    case array([CanonicalValue])
    case object([String: CanonicalValue])

    // Ergonomic constructors — the payload builders read as data, not as calls.
    public static func int(_ v: Int) -> CanonicalValue { .int(Int64(v)) }
    public static func uint(_ v: UInt64) -> CanonicalValue { .int(Int64(bitPattern: v)) }
}

extension CanonicalValue: ExpressibleByStringLiteral {
    public init(stringLiteral value: String) { self = .string(value) }
}
extension CanonicalValue: ExpressibleByIntegerLiteral {
    public init(integerLiteral value: Int) { self = .int(Int64(value)) }
}
extension CanonicalValue: ExpressibleByBooleanLiteral {
    public init(booleanLiteral value: Bool) { self = .bool(value) }
}
extension CanonicalValue: ExpressibleByArrayLiteral {
    public init(arrayLiteral elements: CanonicalValue...) { self = .array(elements) }
}
extension CanonicalValue: ExpressibleByDictionaryLiteral {
    public init(dictionaryLiteral elements: (String, CanonicalValue)...) {
        self = .object(Dictionary(uniqueKeysWithValues: elements))
    }
}
extension CanonicalValue: ExpressibleByNilLiteral {
    public init(nilLiteral: ()) { self = .null }
}

public enum CanonicalJSON {
    /// Serialize to the canonical byte string.
    ///
    /// Keys are ordered by their **UTF-8 byte sequence** rather than by any
    /// locale or UTF-16 collation, so the ordering is a property of the bytes
    /// and cannot drift between platforms.
    public static func encode(_ value: CanonicalValue) -> Data {
        var out = Data()
        write(value, into: &out)
        return out
    }

    public static func encodeToString(_ value: CanonicalValue) -> String {
        String(decoding: encode(value), as: UTF8.self)
    }

    private static func write(_ value: CanonicalValue, into out: inout Data) {
        switch value {
        case .null:
            out.append(contentsOf: Array("null".utf8))
        case .bool(let b):
            out.append(contentsOf: Array((b ? "true" : "false").utf8))
        case .int(let i):
            out.append(contentsOf: Array(String(i).utf8))
        case .string(let s):
            writeString(s, into: &out)
        case .array(let items):
            out.append(UInt8(ascii: "["))
            for (i, item) in items.enumerated() {
                if i > 0 { out.append(UInt8(ascii: ",")) }
                write(item, into: &out)
            }
            out.append(UInt8(ascii: "]"))
        case .object(let dict):
            out.append(UInt8(ascii: "{"))
            let keys = dict.keys.sorted { Array($0.utf8).lexicographicallyPrecedes(Array($1.utf8)) }
            for (i, key) in keys.enumerated() {
                if i > 0 { out.append(UInt8(ascii: ",")) }
                writeString(key, into: &out)
                out.append(UInt8(ascii: ":"))
                write(dict[key]!, into: &out)
            }
            out.append(UInt8(ascii: "}"))
        }
    }

    /// Only the three escapes JSON actually requires. Non-ASCII is emitted as
    /// raw UTF-8: `\u` escaping is where implementations diverge (surrogate
    /// pairs, case of the hex digits) and skipping it removes the whole class.
    private static func writeString(_ s: String, into out: inout Data) {
        out.append(UInt8(ascii: "\""))
        for scalar in s.unicodeScalars {
            switch scalar {
            case "\"":
                out.append(contentsOf: Array("\\\"".utf8))
            case "\\":
                out.append(contentsOf: Array("\\\\".utf8))
            default:
                if scalar.value < 0x20 {
                    out.append(contentsOf: Array(String(format: "\\u%04x", scalar.value).utf8))
                } else {
                    out.append(contentsOf: Array(String(scalar).utf8))
                }
            }
        }
        out.append(UInt8(ascii: "\""))
    }

    // MARK: parsing

    /// Parse arbitrary JSON into a `CanonicalValue`.
    ///
    /// Non-integral numbers are rejected rather than rounded: silently turning
    /// `0.5` into `0` would let two peers agree on a hash over values they do
    /// not actually share.
    public static func parse(_ data: Data) throws -> CanonicalValue {
        let obj = try JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed])
        return try convert(obj)
    }

    public enum ParseError: Error, Equatable {
        case nonIntegralNumber(String)
        case unsupportedType(String)
    }

    private static func convert(_ any: Any) throws -> CanonicalValue {
        switch any {
        case is NSNull:
            return .null
        case let n as NSNumber:
            // NSNumber erases Bool into 0/1, so the ObjC type encoding is the
            // only way left to tell `true` from `1`.
            if CFGetTypeID(n) == CFBooleanGetTypeID() { return .bool(n.boolValue) }
            // Read integers as integers. Going through `doubleValue` first
            // silently rounds anything past 2^53 — 9007199254740993 comes back
            // as ...992, which is a hash mismatch rather than a visible error.
            let encoding = n.objCType.pointee
            if encoding != 0x66 /* f */ && encoding != 0x64 /* d */ {
                return .int(n.int64Value)
            }
            let d = n.doubleValue
            guard d == d.rounded(), let i = Int64(exactly: d) else {
                throw ParseError.nonIntegralNumber(n.stringValue)
            }
            return .int(i)
        case let s as String:
            return .string(s)
        case let a as [Any]:
            return .array(try a.map(convert))
        case let o as [String: Any]:
            var dict: [String: CanonicalValue] = [:]
            for (k, v) in o { dict[k] = try convert(v) }
            return .object(dict)
        default:
            throw ParseError.unsupportedType(String(describing: type(of: any)))
        }
    }
}

// MARK: - convenience accessors

public extension CanonicalValue {
    var objectValue: [String: CanonicalValue]? { if case .object(let o) = self { return o }; return nil }
    var arrayValue: [CanonicalValue]? { if case .array(let a) = self { return a }; return nil }
    var stringValue: String? { if case .string(let s) = self { return s }; return nil }
    var intValue: Int64? { if case .int(let i) = self { return i }; return nil }
    var boolValue: Bool? { if case .bool(let b) = self { return b }; return nil }
    var isNull: Bool { if case .null = self { return true }; return false }

    subscript(key: String) -> CanonicalValue? { objectValue?[key] }

    /// `nil` and `.null` collapse to the same thing — an absent optional field.
    static func optional(_ value: CanonicalValue?) -> CanonicalValue { value ?? .null }
    static func strings(_ values: [String]) -> CanonicalValue { .array(values.map { .string($0) }) }
    static func ints(_ values: [Int]) -> CanonicalValue { .array(values.map { .int(Int64($0)) }) }
}
