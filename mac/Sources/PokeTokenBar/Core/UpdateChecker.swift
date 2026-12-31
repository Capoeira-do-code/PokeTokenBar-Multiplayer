import AppKit
import Observation

/// Compares the source commit embedded in this build with this project's main
/// branch. This deliberately does not consult the upstream project or infer an
/// update from unrelated release version numbers.
@MainActor
@Observable
final class UpdateChecker {
    struct Available: Equatable {
        let version: String
        let revision: String
        let url: String
    }

    nonisolated static let repository = "Capoeira-do-code/PokeTokenBar-Multiplayer"

    private(set) var available: Available?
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
                forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "0"
        let embedded = currentCommit
            ?? (Bundle.main.object(forInfoDictionaryKey: "PTBSourceCommit") as? String) ?? ""
        self.currentCommit = Self.isCommitSHA(embedded) ? embedded.lowercased() : ""
        self.clock = clock
        self.defaults = defaults
    }

    /// Ask GitHub whether `main` contains commits beyond this exact build.
    func check(minInterval: TimeInterval = 1800) async {
        if let last = lastChecked, clock().timeIntervalSince(last) < minInterval { return }
        guard !currentCommit.isEmpty,
              let url = URL(string: "https://api.github.com/repos/\(Self.repository)/compare/\(currentCommit)...main")
        else { return }
        var request = URLRequest(url: url, timeoutInterval: 15)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("PokeTokenBar/\(currentVersion)", forHTTPHeaderField: "User-Agent")
        guard let (data, response) = try? await URLSession.shared.data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return }

        guard let result = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let status = result["status"] as? String else { return }
        let candidate = Self.parseComparison(data)
        guard candidate != nil || status == "identical" || status == "behind" else { return }
        lastChecked = clock()
        let skipped = defaults.string(forKey: "skippedUpdateCommit")
        available = candidate?.revision == skipped ? nil : candidate
    }

    func skipCurrent() {
        if let revision = available?.revision {
            defaults.set(revision, forKey: "skippedUpdateCommit")
        }
        available = nil
    }

    /// Source builds cannot be safely replaced in place. Open this repository's
    /// exact comparison page, from which the user can review/download the update.
    func applyUpdate() {
        guard let update = available, !isUpdating,
              let url = URL(string: update.url) else { return }
        isUpdating = true
        NSWorkspace.shared.open(url)
        isUpdating = false
    }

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
