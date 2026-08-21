import Foundation
import CryptoKit

/// Content hashes over canonical JSON.
///
/// Every hash in the protocol is `SHA-256(domain-tag || canonical-bytes)`. The
/// tag is what stops a value hashed for one purpose from being replayed as a
/// hash for another — a proposal and a state that happened to serialize
/// identically would otherwise share a hash.
public enum StableHash {
    public static func sha256(_ data: Data) -> Data {
        Data(SHA256.hash(data: data))
    }

    /// Domain-separated hash of a canonical value. The tag is length-prefixed so
    /// that no tag can be confused with the start of the payload.
    public static func tagged(_ tag: String, _ value: CanonicalValue) -> Data {
        var input = Data()
        let tagBytes = Array(tag.utf8)
        input.append(UInt8(tagBytes.count))
        input.append(contentsOf: tagBytes)
        input.append(CanonicalJSON.encode(value))
        return sha256(input)
    }

    public static func taggedHex(_ tag: String, _ value: CanonicalValue) -> String {
        tagged(tag, value).ptbHex
    }
}

public extension Data {
    var ptbHex: String { map { String(format: "%02x", $0) }.joined() }

    /// Parse hex, rejecting odd lengths and non-hex digits.
    init?(ptbHex hex: String) {
        guard hex.count % 2 == 0 else { return nil }
        var out = Data(capacity: hex.count / 2)
        var index = hex.startIndex
        while index < hex.endIndex {
            let next = hex.index(index, offsetBy: 2)
            guard let byte = UInt8(hex[index..<next], radix: 16) else { return nil }
            out.append(byte)
            index = next
        }
        self = out
    }
}
