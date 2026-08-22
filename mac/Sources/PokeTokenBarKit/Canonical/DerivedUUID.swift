import Foundation
import CryptoKit

/// Deterministic UUIDs derived from a namespace and a name.
///
/// Used wherever two machines must independently arrive at the *same* id
/// without talking to each other: migrating a Windows `catch_log` row to an
/// owned Pokemon, naming an event from `(deviceId, sequence)`, and so on. RFC
/// 4122 v5 would do the job but is specified over SHA-1; this uses SHA-256 and
/// stamps the version/variant bits by hand so both languages can implement it
/// in a dozen lines with a hash they already have.
public enum DerivedUUID {
    /// `SHA-256(namespace || 0x00 || name)`, first 16 bytes, version 8, RFC 4122 variant.
    public static func derive(namespace: String, name: String) -> UUID {
        var input = Data(namespace.utf8)
        input.append(0x00)
        input.append(Data(name.utf8))
        var bytes = Array(SHA256.hash(data: input).prefix(16))
        bytes[6] = (bytes[6] & 0x0F) | 0x80   // version 8 (custom)
        bytes[8] = (bytes[8] & 0x3F) | 0x80   // RFC 4122 variant
        return UUID(uuid: (bytes[0], bytes[1], bytes[2], bytes[3],
                           bytes[4], bytes[5], bytes[6], bytes[7],
                           bytes[8], bytes[9], bytes[10], bytes[11],
                           bytes[12], bytes[13], bytes[14], bytes[15]))
    }

    /// Lowercase hyphenated form. `UUID.uuidString` is uppercase, and the
    /// canonical encoding hashes the string, so the case has to be pinned.
    public static func string(namespace: String, name: String) -> String {
        derive(namespace: namespace, name: name).ptbString
    }
}

public extension UUID {
    /// Lowercase canonical text form used everywhere in the wire formats.
    var ptbString: String { uuidString.lowercased() }
}
