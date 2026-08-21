import Foundation
import CryptoKit

/// Base58Check — the encoding behind the shareable invite codes.
///
/// Base58 rather than Base64 because the alphabet omits `0`, `O`, `I` and `l`,
/// which is what makes a code survive being read aloud or retyped. The trailing
/// checksum turns a typo into "that code is not valid" instead of a confusing
/// failure deeper in the handshake.
public enum Base58Check {
    static let alphabet = Array("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")

    public enum DecodeError: Error, Equatable {
        case invalidCharacter(Character)
        case tooShort
        case badChecksum
    }

    // MARK: raw base58

    public static func encodeRaw(_ data: Data) -> String {
        // Leading zero bytes carry no magnitude, so big-number conversion drops
        // them; base58 represents each one as a literal '1' to keep length.
        let leadingZeros = data.prefix { $0 == 0 }.count
        var digits: [UInt8] = []
        for byte in data.dropFirst(leadingZeros) {
            var carry = Int(byte)
            for i in digits.indices {
                carry += Int(digits[i]) << 8
                digits[i] = UInt8(carry % 58)
                carry /= 58
            }
            while carry > 0 {
                digits.append(UInt8(carry % 58))
                carry /= 58
            }
        }
        return String(repeating: "1", count: leadingZeros)
            + String(digits.reversed().map { alphabet[Int($0)] })
    }

    public static func decodeRaw(_ text: String) throws -> Data {
        var lookup: [Character: UInt8] = [:]
        for (i, c) in alphabet.enumerated() { lookup[c] = UInt8(i) }

        let leadingOnes = text.prefix { $0 == "1" }.count
        var bytes: [UInt8] = []
        for char in text.dropFirst(leadingOnes) {
            guard let value = lookup[char] else { throw DecodeError.invalidCharacter(char) }
            var carry = Int(value)
            for i in bytes.indices {
                carry += Int(bytes[i]) * 58
                bytes[i] = UInt8(carry & 0xFF)
                carry >>= 8
            }
            while carry > 0 {
                bytes.append(UInt8(carry & 0xFF))
                carry >>= 8
            }
        }
        return Data(repeating: 0, count: leadingOnes) + Data(bytes.reversed())
    }

    // MARK: checksummed

    static func checksum(_ payload: Data) -> Data {
        Data(SHA256.hash(data: Data(SHA256.hash(data: payload))).prefix(4))
    }

    public static func encode(_ payload: Data) -> String {
        encodeRaw(payload + checksum(payload))
    }

    public static func decode(_ text: String) throws -> Data {
        let raw = try decodeRaw(text)
        // `>= 4`, not `> 4`: an empty payload is a valid thing to encode, and
        // rejecting it here made the checksum-only code look like corruption.
        guard raw.count >= 4 else { throw DecodeError.tooShort }
        let payload = Data(raw.prefix(raw.count - 4))
        let found = Data(raw.suffix(4))
        guard checksum(payload) == found else { throw DecodeError.badChecksum }
        return payload
    }

    // MARK: grouping

    /// Break a code into hyphenated groups so it can be read back a chunk at a
    /// time. Purely cosmetic — `ungroup` is what the parser sees.
    public static func group(_ body: String, prefix: String, size: Int = 5) -> String {
        var groups: [String] = []
        var index = body.startIndex
        while index < body.endIndex {
            let end = body.index(index, offsetBy: size, limitedBy: body.endIndex) ?? body.endIndex
            groups.append(String(body[index..<end]))
            index = end
        }
        return ([prefix] + groups).joined(separator: "-")
    }

    /// Strip the prefix, hyphens and stray whitespace a pasted code picks up.
    public static func ungroup(_ code: String, prefix: String) -> String? {
        let cleaned = code.split(whereSeparator: { $0 == "-" || $0.isWhitespace }).map(String.init)
        guard let head = cleaned.first, head.uppercased() == prefix.uppercased() else { return nil }
        return cleaned.dropFirst().joined()
    }
}
