import Foundation
import XCTest
import CryptoKit
@testable import PokeTokenBar

final class ReleaseAndPriceTests: XCTestCase {
    let prices = Data("""
    {
      "openai":{"models":{"gpt-test":{"cost":{"input":2,"output":5,"cache_read":0.2,"tiers":[
        {"tier":{"type":"context","size":1000},"input":4,"output":10,"cache_read":0.4}]}}}},
      "anthropic":{"models":{"claude-test":{"cost":{"input":1,"output":6,"cache_write":2,"cache_read":0.1}}}},
      "google":{"models":{"gemini-invalid":{"cost":{"input":true,"output":1}}}}
    }
    """.utf8)

    func testRateFeedAndThresholds() throws {
        let index = try PriceFeed.parse(prices)
        let plan = try XCTUnwrap(index["openai/gpt-test"])
        XCTAssertEqual(plan.rate(prompt: 1000), .perMillion(2, 5, 0, 0.2))
        XCTAssertEqual(plan.rate(prompt: 1001), .perMillion(4, 10, 0, 0.4))
        XCTAssertNil(index["gemini-invalid"])
        XCTAssertThrowsError(try PriceFeed.parse(Data("{}".utf8)))
    }

    @MainActor
    func testRatesPersistAndSurviveOfflineRefresh() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let data = prices
        let live = PriceRefresh(folder: dir, book: OnlineRates()) { data }
        await live.refresh {}
        XCTAssertNotNil(live.date)
        let book = OnlineRates()
        let cached = PriceRefresh(folder: dir, book: book) { throw URLError(.notConnectedToInternet) }
        await cached.refresh {}
        XCTAssertFalse(cached.offline)
        await cached.refresh(force: true) {}
        XCTAssertTrue(cached.offline)
        XCTAssertNotNil(book.lookup("gpt-test", fallback: ""))
    }

    func testDetailsReconcileWithHeaderAndExcludeUnknownPrices() throws {
        let today = LocalUsageReader.todayKey()
        let entries = [
            LocalUsageReader.Entry(id: "a", date: Date(), localDay: today, model: "gpt-5.4", input: 1000,
                                   output: 100, cacheWrite: 0, cacheRead: 50),
            LocalUsageReader.Entry(id: "b", date: Date(), localDay: today, model: "gpt-5.4", input: 10,
                                   output: 100, cacheWrite: 0, cacheRead: 0, explicitCost: 1.5),
            LocalUsageReader.Entry(id: "c", date: Date(), localDay: today, model: "missing", input: 99,
                                   output: 0, cacheWrite: 0, cacheRead: 0)
        ]
        let day = try XCTUnwrap(LocalUsageReader.daily(entries: entries, localDay: today))
        let period = LocalUsageReader.period(entries: entries, periodKey: today, fromDay: today, toDay: today)
        let s = ProviderSnapshot(providerID: "codex", displayName: "Codex", today: day,
                                 weekTotal: period, monthTotal: period, fetchedAt: Date())
        for window in CostWindow.allCases {
            let report = CostReport(snapshots: [s], window: window, today: today)
            XCTAssertEqual(report.total.amount, 1.5040125, accuracy: 1e-8)
            XCTAssertEqual(report.total, day.usageCost)
            XCTAssertTrue(report.total.coverage.unknown)
            XCTAssertEqual(report.tokens, 1359)
            XCTAssertEqual(report.lines.count, 2)
            XCTAssertEqual(report.lines.first?.breakdown?.cacheRead, 50)
            XCTAssertFalse(try XCTUnwrap(report.lines.last).amount.coverage.hasKnown)
        }
    }

    func fixture(version: String = "2.10.0", url: String? = nil, prerelease: Bool = false,
                 digest: String = "sha256:" + String(repeating: "a", count: 64)) throws -> Data {
        let path = url ?? "https://github.com/\(UpdateChecker.repository)/releases/download/v\(version)/\(ReleaseAsset.name)"
        return try JSONSerialization.data(withJSONObject: [
            "tag_name": "v" + version, "prerelease": prerelease, "draft": false,
            "assets": [["name": ReleaseAsset.name, "browser_download_url": path, "digest": digest, "size": 3]]
        ])
    }

    func testReleaseValidation() throws {
        XCTAssertEqual(try ReleaseAsset.parse(fixture(), current: "2.9.9")?.version, "2.10.0")
        XCTAssertNil(try ReleaseAsset.parse(fixture(), current: "2.10.0"))
        XCTAssertNil(try ReleaseAsset.parse(fixture(), current: "3.0.0"))
        XCTAssertThrowsError(try ReleaseAsset.parse(fixture(url: "https://github.com/other/file"), current: "2.0.0"))
        XCTAssertThrowsError(try ReleaseAsset.parse(fixture(prerelease: true), current: "2.0.0"))
        XCTAssertThrowsError(try ReleaseAsset.parse(fixture(digest: ""), current: "2.0.0"))
        XCTAssertThrowsError(try ReleaseAsset.parse(fixture(version: "../1"), current: "2.0.0"))
    }

    func testArchiveIntegrityAndAtomicSwap() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: dir) }
        let a = dir.appendingPathComponent("a")
        let b = dir.appendingPathComponent("b")
        let value = Data("abc".utf8)
        try value.write(to: a)
        try Data("bad".utf8).write(to: b)
        let digest = "sha256:" + SHA256.hash(data: value).map { String(format: "%02x", $0) }.joined()
        let release = try XCTUnwrap(ReleaseAsset.parse(fixture(digest: digest), current: "2.6.0"))
        try release.verify(a)
        XCTAssertThrowsError(try release.verify(b))
        try ReleaseAsset.swap(a, b)
        try release.verify(b)
        XCTAssertThrowsError(try release.verify(a))
        try Data("ab".utf8).write(to: a)
        XCTAssertThrowsError(try release.verify(a))
    }

    // Opt-in smoke checks use only public catalogs and an isolated staging directory.
    func testLivePricesAndPackagedUpdate() async throws {
        guard let path = ProcessInfo.processInfo.environment["PTB_TEST_UPDATE_ZIP"] else {
            throw XCTSkip("Set PTB_TEST_UPDATE_ZIP to exercise the live price catalog and a packaged app.")
        }
        let data = try await PriceFeed.request()
        let index = try PriceFeed.parse(data)
        XCTAssertNotNil(index["gpt-5.4"])
        XCTAssertNotNil(index["claude-sonnet-4-6"])
        let file = URL(fileURLWithPath: path)
        let bytes = try Data(contentsOf: file)
        let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        let release = ReleaseAsset(version: "2.6.0", url: file, size: bytes.count, sha256: digest)
        let sample = FileManager.default.temporaryDirectory.appendingPathComponent("demo-\(UUID().uuidString).app")
        let prepared = try release.prepare(file, installed: sample)
        defer { try? FileManager.default.removeItem(at: prepared.deletingLastPathComponent()) }
        XCTAssertEqual(prepared.lastPathComponent, "PokeTokenBar.app")
    }
}
