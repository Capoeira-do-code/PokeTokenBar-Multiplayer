import AppKit
import Observation

/// Checks for stable releases. Source checkouts are never overwritten.
@MainActor
@Observable
final class UpdateChecker {
    struct Available: Equatable {
        let version: String
        let revision: String
        let url: String
    }

    nonisolated static let repository = "Capoeira-do-code/PokeTokenBar-Multiplayer"

    private(set) var available: ReleaseAsset?
    private(set) var downloaded: URL?
    private(set) var checking = false
    private(set) var failure: Failure?
    enum Failure { case connection, download, install, busy }
    var sessionBusy: () -> Bool = { false }
    var canInstall: Bool {
        let bundle = Bundle.main
        return bundle.bundleURL.pathExtension == "app" &&
            bundle.bundleIdentifier == "io.github.chattymin.poketokenbar" &&
            bundle.object(forInfoDictionaryKey: "PTBSourceCommit") != nil
    }
    func action(_ l: L) -> String {
        if !canInstall { return l.openRelease }
        return downloaded == nil ? l.downloadUpdate : l.installRestart
    }
    func message(_ l: L) -> String? {
        switch failure {
        case .connection: l.updateConnection
        case .download: l.updateDownloadFailure
        case .install: l.updateInstallFailure
        case .busy: l.sessionBusy
        case nil: nil
        }
    }
    private(set) var isUpdating = false

    let currentVersion: String
    let currentCommit: String
    private let defaults: UserDefaults
    private let clock: () -> Date
    private var lastChecked: Date?

    var currentRevisionLabel: String {
        currentCommit.isEmpty ? "v\(currentVersion)" : String(currentCommit.prefix(7))
    }

    init(currentVersion: String? = nil, currentCommit: String? = nil,
         defaults: UserDefaults = .standard, clock: @escaping () -> Date = Date.init) {
        self.currentVersion = currentVersion
            ?? (Bundle.main.object(
                forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "2.6.0"
        let embedded = currentCommit
            ?? (Bundle.main.object(forInfoDictionaryKey: "PTBSourceCommit") as? String) ?? ""
        self.currentCommit = Self.isCommitSHA(embedded) ? embedded.lowercased() : ""
        self.clock = clock
        self.defaults = defaults
    }

    func check(minInterval: TimeInterval = 21600) async {
        guard !checking, !isUpdating, downloaded == nil else { return }
        if let last = lastChecked, clock().timeIntervalSince(last) < minInterval { return }
        lastChecked = clock()
        checking = true
        defer { checking = false }
        do {
            let result = try await ReleaseAsset.latest(current: currentVersion)
            let skipped = defaults.string(forKey: "skippedRelease")
            available = minInterval > 0 && result?.version == skipped ? nil : result
            failure = nil
        } catch { failure = .connection }
    }

    func skipCurrent() {
        guard !isUpdating else { return }
        if let version = available?.version { defaults.set(version, forKey: "skippedRelease") }
        if let downloaded { try? FileManager.default.removeItem(at: downloaded) }
        downloaded = nil
        available = nil
        failure = nil
    }

    func applyUpdate() {
        guard let update = available, !isUpdating, !checking else { return }
        guard canInstall else {
            NSWorkspace.shared.open(URL(string: "https://github.com/\(Self.repository)/releases/latest")!)
            return
        }
        failure = nil
        isUpdating = true
        Task {
            defer { isUpdating = false }
            guard let archive = downloaded else {
                do { downloaded = try await update.download() }
                catch { failure = .download }
                return
            }
            guard !sessionBusy() else { failure = .busy; return }
            let target = Bundle.main.bundleURL
            do {
                let staged = try await Task.detached {
                    try update.prepare(archive, installed: target)
                }.value
                guard !sessionBusy() else {
                    try? FileManager.default.removeItem(at: staged.deletingLastPathComponent())
                    failure = .busy
                    return
                }
                try ReleaseAsset.restart(installed: target, staged: staged)
                try? FileManager.default.removeItem(at: archive)
                NSApp.terminate(nil)
            } catch {
                try? FileManager.default.removeItem(at: archive)
                downloaded = nil
                failure = .install
            }
        }
    }

    // Comparison data from pre-release builds can identify a revision, never an installer.
    nonisolated static func parseComparison(_ data: Data) -> Available? {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let ahead = json["ahead_by"] as? Int, ahead > 0,
              let status = json["status"] as? String,
              status == "ahead" || status == "diverged",
              let commits = json["commits"] as? [[String: Any]],
              let latest = commits.last,
              let revision = latest["sha"] as? String,
              isCommitSHA(revision),
              let html = json["html_url"] as? String,
              isOwnRepositoryURL(html)
        else { return nil }
        return Available(
            version: String(revision.prefix(7)),
            revision: revision.lowercased(),
            url: html)
    }

    nonisolated static func isCommitSHA(_ value: String) -> Bool {
        value.count == 40 && value.allSatisfy { $0.isHexDigit }
    }

    private nonisolated static func isOwnRepositoryURL(_ value: String) -> Bool {
        guard let url = URL(string: value), url.scheme == "https",
              url.host == "github.com" else { return false }
        return url.path.hasPrefix("/\(repository)/compare/")
    }
}
