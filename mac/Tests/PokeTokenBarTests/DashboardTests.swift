import XCTest
import SwiftUI
import PokeTokenBarKit
@testable import PokeTokenBar

@MainActor
final class DashboardTests: XCTestCase {
    func testTradeRejectsMalformedDraftInsteadOfOfferingDifferentAmount() {
        for input in ["", "-5", "1.5", "1e2", "+2", "1 0", "11", String(repeating: "9", count: 30)] {
            XCTAssertNil(SessionInput.tokens(input, available: 10), input)
        }
        XCTAssertEqual(SessionInput.tokens(" 10 ", available: 10), 10)
        XCTAssertEqual(SessionInput.tokens("0", available: 0), 0)
    }

    func testInviteFeedbackBeforeConnecting() throws {
        let id = UUID()
        let now = Date()
        let code = try InviteCode.encode(.init(
            kind: .sync, sessionID: UUID(), hostPublicKey: Data(repeating: 1, count: 32),
            inviteSecret: Data(repeating: 2, count: 16), expiresAt: now.addingTimeInterval(60),
            endpoint: "tcp://127.0.0.1:8800", profileID: id))
        try SessionInput.validate(code, for: .sync, profileID: id, now: now)
        XCTAssertThrowsError(try SessionInput.validate(code, for: .sync, profileID: UUID())) {
            XCTAssertEqual($0 as? SessionInput.Problem, .differentProfile)
        }
        XCTAssertThrowsError(try SessionInput.validate(code, for: .trade, profileID: id)) {
            XCTAssertEqual($0 as? SessionInput.Problem, .wrongKind)
        }
        XCTAssertThrowsError(try SessionInput.validate(code, for: .sync, profileID: id,
                                                       now: now.addingTimeInterval(120))) {
            XCTAssertEqual($0 as? SessionInput.Problem, .expired)
        }
        XCTAssertThrowsError(try SessionInput.validate("PTB1-bad", for: .trade, profileID: id)) {
            XCTAssertEqual($0 as? SessionInput.Problem, .invalid)
        }
    }

    func testTradeInvitationAcceptsACompleteCodeUntilExpiry() throws {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        let code = try InviteCode.encode(.init(
            kind: .trade, sessionID: UUID(), hostPublicKey: Data(repeating: 3, count: 32),
            inviteSecret: Data(repeating: 4, count: 16), expiresAt: InviteCode.defaultExpiry(now: now),
            endpoint: "tcp://127.0.0.1:8800"))
        XCTAssertTrue(code.hasPrefix("PTB1-"))
        try SessionInput.validate(code, for: .trade, profileID: UUID(), now: now.addingTimeInterval(599))
        XCTAssertThrowsError(try SessionInput.validate(code, for: .trade, profileID: UUID(),
                                                       now: now.addingTimeInterval(601))) {
            XCTAssertEqual($0 as? SessionInput.Problem, .expired)
        }
        for truncated in [String(code.dropLast()), String(code.prefix(17)) + "…" + String(code.suffix(9))] {
            XCTAssertThrowsError(try SessionInput.validate(truncated, for: .trade, profileID: UUID(), now: now)) {
                XCTAssertEqual($0 as? SessionInput.Problem, .invalid)
            }
        }
    }

    func testImportCapsReadAtEightMiB() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: url) }
        let bytes = Data(repeating: 65, count: SaveTransfer.maxFileBytes)
        try bytes.write(to: url)
        XCTAssertEqual(try SettingsView.readSave(at: url).count, bytes.count)
        try (bytes + Data([0])).write(to: url)
        XCTAssertThrowsError(try SettingsView.readSave(at: url)) { error in
            guard case SaveTransferError.fileTooLarge = error else { return XCTFail("\(error)") }
        }
    }

    func testDeviceShortcutAndSettingsAreIndependent() {
        let nav = PopoverNavigation()
        nav.openSettings(.devices)
        XCTAssertTrue(nav.showSettings)
        XCTAssertEqual(nav.settingsPage, .devices)
        nav.showsTrainerCard = true
        nav.reset()
        XCTAssertFalse(nav.showsTrainerCard)
        nav.openSettings()
        XCTAssertEqual(nav.settingsPage, .general)
    }

    func testBreakdownDoesNotInventCacheUsage() {
        let daily = DashboardProvider().daily
        for lang in AppLanguage.allCases {
            let parts = TokenMix(daily: daily, l: L(lang)).parts
            XCTAssertEqual(parts.map(\.tokens), [305_000, 72_000, 0, 1_078_000])
            XCTAssertEqual(Set(parts.map(\.label)).count, 4)
            XCTAssertTrue(parts.allSatisfy { !$0.label.isEmpty })
        }
    }

    func testZeroBreakdownStillShowsCountsAndFitsThePopover() {
        let empty = DailyUsage(date: LocalUsageReader.todayKey(), inputTokens: 0, outputTokens: 0,
                               cacheCreationTokens: 0, cacheReadTokens: 0, totalTokens: 0, totalCost: 0)
        let view = TokenMix(daily: empty, l: L(.es))
        let width = PopoverMetrics.contentWidth
        let size = NSHostingController(rootView: view).sizeThatFits(in: CGSize(width: width, height: 300))
        XCTAssertLessThanOrEqual(size.width, width)
        XCTAssertGreaterThan(size.height, 20)
        XCTAssertLessThan(size.height, 60)
    }

    func testUsageFitsEveryLanguage() {
        for lang in AppLanguage.allCases {
            let view = TokenMix(daily: DashboardProvider().daily, l: L(lang))
            let width = PopoverMetrics.contentWidth - 24
            let size = NSHostingController(rootView: view).sizeThatFits(in: CGSize(width: width, height: 300))
            XCTAssertLessThanOrEqual(size.width, width)
            XCTAssertLessThan(size.height, 60)
        }
    }
}

private struct DashboardProvider: UsageProvider {
    var id = "codex"
    var displayName = "Codex"
    var daily = DailyUsage(date: LocalUsageReader.todayKey(), inputTokens: 305000,
                           outputTokens: 72000, cacheCreationTokens: 0, cacheReadTokens: 1078000,
                           totalTokens: 1455000, totalCost: 2.31)
    func fetchDaily() async throws -> DailyUsage? { daily }
    func fetchEnrichment() async -> ProviderEnrichment {
        ProviderEnrichment(weekTotal: PeriodUsage(period: "w", totalTokens: 12300500, totalCost: 18.72),
                           monthTotal: PeriodUsage(period: "m", totalTokens: 49000000, totalCost: 74.92),
                           periodsOK: true)
    }
}

private struct PreviewLimits: CodexLimitsProviding {
    func fetch() async throws -> CodexRateLimitStatus? {
        let json = #"{"rateLimits":{"primary":{"usedPercent":38,"windowDurationMins":300},"secondary":{"usedPercent":65,"windowDurationMins":10080},"planType":"plus"}}"#
        return try JSONDecoder().decode(CodexRateLimitStatus.self, from: Data(json.utf8))
    }
}

extension DashboardTests {
    func testRenderPreviews() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let out = env["PTB_RENDER_DIR"], let base = env["PTB_STATE_DIR"] else {
            throw XCTSkip("Run scripts/capture-ui.sh to render an isolated desktop preview.")
        }
        let directory = URL(fileURLWithPath: base, isDirectory: true).standardizedFileURL
        guard directory.lastPathComponent.hasPrefix("ptb-render."),
              try FileManager.default.contentsOfDirectory(atPath: directory.path).isEmpty,
              CompanionStore.defaultURL().deletingLastPathComponent().standardizedFileURL == directory else {
            return XCTFail("The preview needs an empty, isolated state directory.")
        }
        let name = "PTB.preview.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: name)!
        defer { defaults.removePersistentDomain(forName: name) }
        defaults.set(0, forKey: "refreshInterval")
        defaults.set(false, forKey: "limitNotifications")
        defaults.set(true, forKey: "disableKeychainAccess")
        defaults.set(false, forKey: "statusChecksEnabled")
        var first = DashboardProvider()
        first.daily.modelCosts = [
            "gpt-5.4": .init(input: 210000, output: 51000, cacheRead: 630000, cost: 1.59, costCoverage: .estimate),
            "gpt-5.3-codex": .init(input: 95000, output: 21000, cacheRead: 448000, cost: 0.72, costCoverage: .estimate)
        ]
        first.daily.costCoverage = .estimate
        var second = DashboardProvider(id: "claude_code", displayName: "Claude Code",
            daily: DailyUsage(date: LocalUsageReader.todayKey(), inputTokens: 15900, outputTokens: 13100,
                              cacheCreationTokens: 45000, cacheReadTokens: 455000, totalTokens: 529000,
                              totalCost: 0.55, costCoverage: .estimate))
        second.daily.modelCosts = [
            "claude-sonnet-4-6": .init(input: 15900, output: 13100, cacheWrite: 45000, cacheRead: 455000,
                                        cost: 0.55, costCoverage: .estimate)
        ]
        let usage = UsageStore(providers: [first, second], codexLimitsProvider: PreviewLimits(),
                               autoRefresh: false, defaults: defaults)
        await usage.refresh(scheduleEmptyRetry: false)
        var state = CompanionState()
        state.eggUsage = 3150000
        state.usedSinceInstall = 185500000
        state.language = .es
        state.inventory = ["rareCandy": 3, "mint": 2]
        try JSONEncoder().encode(state).write(to: CompanionStore.defaultURL())
        let companion = CompanionStore()
        let mp = MultiplayerStore(companion: companion, usage: usage)
        let sync = MacSyncController(store: mp)
        let trade = MacTradeController(store: mp)
        let nav = PopoverNavigation()
        let router = TradeWindowRouter()
        let updater = UpdateChecker()
        func render(_ view: some View, file: String, scheme: ColorScheme, size: CGSize? = nil) throws {
            let root = view.environment(usage).environment(companion).environment(mp).environment(sync)
                .environment(trade).environment(nav).environment(router).environment(updater)
                .background(Color(nsColor: .windowBackgroundColor))
                .environment(\.colorScheme, scheme)
            let host = NSHostingController(rootView: root)
            let rect = CGRect(origin: .zero, size: size ?? host.view.fittingSize)
            let window = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
            window.appearance = NSAppearance(named: scheme == .dark ? .darkAqua : .aqua)
            window.contentViewController = host
            window.setContentSize(rect.size)
            host.view.layoutSubtreeIfNeeded()
            let bounds = host.view.bounds
            XCTAssertEqual(bounds.width, size?.width ?? PopoverMetrics.width, accuracy: 1)
            XCTAssertGreaterThan(bounds.height, 200)
            XCTAssertLessThanOrEqual(bounds.height, size?.height ?? 660)
            let rep = try XCTUnwrap(host.view.bitmapImageRepForCachingDisplay(in: bounds))
            host.view.cacheDisplay(in: bounds, to: rep)
            let bytes = try XCTUnwrap(rep.representation(using: .png, properties: [:]))
            try bytes.write(to: URL(fileURLWithPath: out).appendingPathComponent("\(file).png"))
        }
        let cached = await SpriteLoader.eggImage(cacheOnly: true)
        if let cached { XCTAssertIdentical(SpriteLoader.cachedEggImage(), cached) }
        nav.providerID = "codex"
        try render(PopoverView(), file: "dashboard", scheme: .dark)
        try render(PopoverView(), file: "day", scheme: .light)
        nav.showingCosts = true
        try render(PopoverView(), file: "costs", scheme: .dark)
        nav.reset()
        let additional = ["Gemini", "Antigravity", "OpenCode", "Hermes Agent", "Cursor", "Grok", "Copilot", "Kiro"]
            .map { DashboardProvider(id: $0.lowercased(), displayName: $0) }
        let many = UsageStore(providers: [DashboardProvider(), second] + additional,
                              codexLimitsProvider: PreviewLimits(), autoRefresh: false, defaults: defaults)
        await many.refresh(scheduleEmptyRetry: false)
        XCTAssertEqual(many.snapshots.count, 10)
        try render(PopoverView().environment(many), file: "providers", scheme: .light)
        nav.showsTrainerCard = true
        try render(PopoverView(), file: "trainer", scheme: .dark)
        nav.reset()
        let empty = CompanionStore(fileURL: directory.appendingPathComponent("empty.json"))
        empty.setLanguage(.es)
        let fresh = UsageStore(providers: [], autoRefresh: false, defaults: defaults)
        try render(PopoverView().environment(empty).environment(fresh), file: "first-run", scheme: .dark)
        let example = directory.appendingPathComponent("active.json")
        state.eggUsage = 0
        state.active = MonState(baseID: 1, pathIDs: [1], stageIndex: 0,
                                usedAtStage: 80_000_000, rarity: .common, totalForms: 3)
        state.dex = (4...28).map { id in
            DexEntry(baseID: id, finalID: id, chainOrder: [id], rarity: rarityDisplayOrder[id % 4],
                     caughtAt: nil, names: [id: ["es": "#" + String(id)]])
        }
        try JSONEncoder().encode(state).write(to: example)
        let active = CompanionStore(fileURL: example)
        try render(PopoverView().environment(active), file: "active", scheme: .dark)
        nav.tab = .collection
        try render(PopoverView().environment(active), file: "grid", scheme: .dark)
        nav.showingCollectionLog = true
        try render(PopoverView().environment(active), file: "log", scheme: .light)
        nav.showingCollectionLog = false
        nav.tab = .shop
        try render(PopoverView(), file: "shop", scheme: .dark)
        nav.tab = .bag
        try render(PopoverView(), file: "bag", scheme: .dark)
        try render(PopoverView().environment(empty), file: "empty-bag", scheme: .light)
        nav.tab = .collection
        try render(PopoverView(), file: "collection", scheme: .dark)
        nav.openSettings(.credits)
        try render(PopoverView(), file: "credits", scheme: .light)
        nav.openSettings(.devices)
        try render(PopoverView(), file: "devices", scheme: .dark)
        nav.openSettings(.general)
        try render(PopoverView(), file: "settings", scheme: .light)
        nav.openSettings(.saves)
        try render(PopoverView(), file: "saves", scheme: .dark)
        try render(MultiplayerView(), file: "trade", scheme: .dark, size: CGSize(width: 620, height: 360))
        try render(MultiplayerView(), file: "trade-light", scheme: .light, size: CGSize(width: 560, height: 300))
        let create = SessionControls(kind: .trade, active: true, invite: "", hostLAN: {}, hostInternet: {},
                                     join: { _ in }, cancel: {})
        let sharing = SharedTradeCode(code: "PTB1-DEMO-0000-0000-0000-0000-0000-0000",
                                      expiry: Date().addingTimeInterval(587), cancel: {})
        try render(create.padding(.horizontal, 22).padding(.vertical, 20)
            .frame(maxHeight: .infinity, alignment: .top), file: "trade-create",
            scheme: .dark, size: CGSize(width: 620, height: 360))
        try render(sharing.padding(.horizontal, 22).padding(.vertical, 20)
            .frame(maxHeight: .infinity, alignment: .top), file: "trade-share",
            scheme: .dark, size: CGSize(width: 620, height: 360))
        for language in AppLanguage.allCases where language != .es {
            nav.reset()
            companion.setLanguage(language)
            try render(PopoverView(), file: "home-\(language.rawValue)", scheme: .light)
            nav.tab = .shop
            try render(PopoverView(), file: "shop-\(language.rawValue)", scheme: .dark)
        }
    }
}
