import Foundation
import Observation

/// Only provider-native text SKUs. Never guess a price from a name fragment or
/// use a reseller's price when a session omits the provider.
struct PriceSchedule: Sendable, Equatable {
    var base: ModelRate
    var tiers: [Int: ModelRate] = [:]
    func rate(prompt: Double) -> ModelRate {
        guard let limit = tiers.keys.filter({ prompt > Double($0) }).max() else { return base }
        return tiers[limit] ?? base
    }
}

enum PriceFeed {
    static let source = URL(string: "https://models.dev/api.json")!
    static let providers = ["openai", "anthropic", "google", "xai", "moonshotai", "deepseek", "mistral", "zai"]
    static let maxBytes = 24 * 1024 * 1024
    typealias Index = [String: PriceSchedule]
    typealias Object = [String: Any]

    private static func rate(_ raw: Object) -> ModelRate? {
        func amount(_ key: String, optional: Bool = false) -> Double? {
            guard let value = raw[key] else { return optional ? 0 : nil }
            guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
                  n.doubleValue.isFinite, (0...10000).contains(n.doubleValue) else { return nil }
            return n.doubleValue
        }
        guard let input = amount("input"), let output = amount("output"),
              input > 0, output > 0, let write = amount("cache_write", optional: true),
              let read = amount("cache_read", optional: true) else { return nil }
        return .perMillion(input, output, write, read)
    }

    static func parse(_ data: Data) throws -> Index {
        guard data.count <= maxBytes, let root = try JSONSerialization.jsonObject(with: data) as? Object
        else { throw URLError(.cannotParseResponse) }
        var result: Index = [:]
        for provider in providers {
            guard let section = root[provider] as? Object, let models = section["models"] as? Object else { continue }
            for (id, value) in models {
                guard !id.isEmpty, id.count < 150, let model = value as? Object,
                      let cost = model["cost"] as? Object, let rate = rate(cost) else { continue }
                if let modalities = model["modalities"] as? Object,
                   let output = modalities["output"] as? [String], !output.contains("text") { continue }
                var schedule = PriceSchedule(base: rate)
                for tier in cost["tiers"] as? [Object] ?? [] {
                    guard let info = tier["tier"] as? Object, info["type"] as? String == "context",
                          let limit = info["size"] as? Int, limit > 0,
                          let amount = self.rate(tier) else { continue }
                    schedule.tiers[limit] = amount
                }
                let key = id.lowercased()
                result[provider + "/" + key] = schedule
                result[key] = schedule
            }
        }
        guard result.keys.contains(where: { $0.hasPrefix("openai/gpt-") }),
              result.keys.contains(where: { $0.hasPrefix("anthropic/claude-") })
        else { throw URLError(.cannotParseResponse) }
        return result
    }

    static func request() async throws -> Data {
        let request = URLRequest(url: source, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        let (file, response) = try await URLSession.shared.download(for: request)
        defer { try? FileManager.default.removeItem(at: file) }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              http.url == source, try file.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? Int.max <= maxBytes
        else { throw URLError(.badServerResponse) }
        return try Data(contentsOf: file)
    }
}

/// Readers run off the main thread. Publish an entire validated catalog in
/// one swap, so lookups never see a partially parsed response.
final class OnlineRates: @unchecked Sendable {
    static let shared = OnlineRates()
    private let lock = NSLock()
    private var prices: PriceFeed.Index = [:]
    func publish(_ rates: PriceFeed.Index) { lock.withLock { prices = rates } }
    func lookup(_ name: String, fallback: String) -> PriceSchedule? {
        lock.withLock { prices[name] ?? prices[fallback] }
    }
}

@MainActor @Observable
final class PriceRefresh {
    static let shared = PriceRefresh()
    private(set) var date: Date?
    private(set) var fetching = false
    private(set) var offline = false
    private var lastAttempt: Date?
    private let file: URL
    private let book: OnlineRates
    private let fetch: @Sendable () async throws -> Data

    init(folder: URL = URL.cachesDirectory.appendingPathComponent("PokeTokenBar", isDirectory: true),
         book: OnlineRates = .shared, fetch: @escaping @Sendable () async throws -> Data = PriceFeed.request) {
        self.file = folder.appendingPathComponent("model-rates-v1.json")
        self.fetch = fetch
        self.book = book
    }

    func refresh(force: Bool = false, onChange: () async -> Void) async {
        guard !fetching else { return }
        if !force, let lastAttempt, Date().timeIntervalSince(lastAttempt) < 3600 { return }
        lastAttempt = Date()
        fetching = true
        defer { fetching = false }
        let file = self.file
        if date == nil, let modified = try? file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate,
           modified <= Date(), let cached = await Task.detached(priority: .utility, operation: {
               try? PriceFeed.parse(Data(contentsOf: file, options: .mappedIfSafe))
           }).value {
            book.publish(cached)
            date = modified
            await onChange()
        }
        if !force, let date, Date().timeIntervalSince(date) < 86400 { return }
        do {
            let data = try await fetch()
            let index = try await Task.detached(priority: .utility) {
                let index = try PriceFeed.parse(data)
                try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
                try? data.write(to: file, options: .atomic)
                return index
            }.value
            book.publish(index)
            date = Date()
            offline = false
            await onChange()
        } catch { offline = true }
    }
}
