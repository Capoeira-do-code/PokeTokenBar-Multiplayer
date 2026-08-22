import Foundation
import PokeTokenBarKit

/// Loads a fixture bundle as a `CanonicalValue` tree.
///
/// The fixtures are the shared contract with the Python implementation, so they
/// are read through the same canonical parser the protocol uses rather than
/// through `Codable` — a mismatch in number handling should surface here rather
/// than silently at a hash comparison later.
enum Fixture {
    static func load(_ name: String) throws -> CanonicalValue {
        let url = Repo.fixtures.appendingPathComponent(name)
        let data = try Data(contentsOf: url)
        return try CanonicalJSON.parse(data)
    }

    static func hex(_ value: CanonicalValue?) -> Data {
        guard let s = value?.stringValue, let d = Data(ptbHex: s) else { return Data() }
        return d
    }
}
