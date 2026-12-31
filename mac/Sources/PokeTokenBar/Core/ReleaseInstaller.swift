import Foundation
import CryptoKit

/// The only supported distribution channel is a stable Release of this fork.
struct ReleaseAsset: Equatable, Sendable {
    let version: String
    let url: URL
    let size: Int
    let sha256: String
    static let name = "PokeTokenBar-macOS.zip"
    static let latestURL = URL(string: "https://api.github.com/repos/\(UpdateChecker.repository)/releases/latest")!

    static func components(_ value: String) throws -> [Int] {
        let parts = value.split(separator: ".", omittingEmptySubsequences: false)
        let values = parts.compactMap { Int($0) }
        guard parts.count == 3, values.count == 3, values.allSatisfy({ (0...999999).contains($0) }),
              values.map(String.init).joined(separator: ".") == value else { throw URLError(.cannotParseResponse) }
        return values
    }

    static func parse(_ data: Data, current: String) throws -> Self? {
        struct Release: Decodable {
            struct File: Decodable {
                let name: String
                let size: Int
                let digest: String?
                let browser_download_url: String
            }
            let tag_name: String
            let draft, prerelease: Bool
            let assets: [File]
        }
        let release = try JSONDecoder().decode(Release.self, from: data)
        guard !release.draft, !release.prerelease, release.tag_name.first == "v"
        else { throw URLError(.cannotParseResponse) }
        let version = String(release.tag_name.dropFirst())
        guard try components(current).lexicographicallyPrecedes(components(version)) else { return nil }
        let expected = "https://github.com/\(UpdateChecker.repository)/releases/download/v\(version)/\(name)"
        guard let file = release.assets.first(where: { $0.name == name }),
              file.browser_download_url == expected, let url = URL(string: expected),
              (1...268435456).contains(file.size), let digest = file.digest,
              digest.hasPrefix("sha256:"), digest.utf8.count == 71,
              digest.dropFirst(7).allSatisfy({ $0.isHexDigit })
        else { throw URLError(.cannotParseResponse) }
        return Self(version: version, url: url, size: file.size, sha256: String(digest.dropFirst(7)).lowercased())
    }

    static func latest(current: String) async throws -> Self? {
        var request = URLRequest(url: latestURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 18)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("PokeTokenBar/\(current)", forHTTPHeaderField: "User-Agent")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, http.url == latestURL
        else { throw URLError(.badServerResponse) }
        return try parse(data, current: current)
    }

    func verify(_ file: URL) throws {
        let info = try file.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
        guard info.fileSize == size, info.isRegularFile == true, info.isSymbolicLink != true
        else { throw URLError(.cannotDecodeRawData) }
        let hash = SHA256.hash(data: try Data(contentsOf: file, options: .mappedIfSafe))
        guard hash.map({ String(format: "%02x", $0) }).joined() == sha256 else { throw URLError(.cannotDecodeRawData) }
    }

    func download() async throws -> URL {
        let (temp, response) = try await URLSession.shared.download(for: URLRequest(url: url, timeoutInterval: 120))
        defer { try? FileManager.default.removeItem(at: temp) }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, http.url?.scheme == "https"
        else { throw URLError(.badServerResponse) }
        try verify(temp)
        let local = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".zip")
        try FileManager.default.moveItem(at: temp, to: local)
        return local
    }

    private static func run(_ path: String, _ arguments: [String]) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: path)
        process.arguments = arguments
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw URLError(.cannotDecodeContentData) }
    }

    /// Keep a verified copy on the same volume until the final atomic swap.
    func prepare(_ archive: URL, installed: URL) throws -> URL {
        try verify(archive)
        let fm = FileManager.default
        let staging = try fm.url(for: .itemReplacementDirectory, in: .userDomainMask,
                                 appropriateFor: installed, create: true)
        do {
            try Self.run("/usr/bin/ditto", ["-x", "-k", archive.path, staging.path])
            let newApp = staging.appendingPathComponent("PokeTokenBar.app")
            let info = newApp.appendingPathComponent("Contents/Info.plist")
            guard try newApp.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true,
                  let dict = try PropertyListSerialization.propertyList(from: Data(contentsOf: info), format: nil) as? [String: Any],
                  dict["CFBundleIdentifier"] as? String == "io.github.chattymin.poketokenbar",
                  dict["CFBundleShortVersionString"] as? String == version,
                  dict["CFBundleExecutable"] as? String == "PokeTokenBar",
                  fm.isExecutableFile(atPath: newApp.appendingPathComponent("Contents/MacOS/PokeTokenBar").path)
            else { throw URLError(.cannotDecodeContentData) }
            try Self.run("/usr/bin/codesign", ["--verify", "--deep", "--strict", newApp.path])
            return newApp
        } catch {
            try? fm.removeItem(at: staging)
            throw error
        }
    }

    static func swap(_ a: URL, _ b: URL) throws {
        guard renameatx_np(AT_FDCWD, a.path, AT_FDCWD, b.path, UInt32(RENAME_SWAP)) == 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
    }

    /// Wait outside the app process so SingleInstance does not reject the new launch.
    static func restart(installed: URL, staged: URL) throws {
        try swap(installed, staged)
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sh")
        process.arguments = ["-c", """
            while /bin/kill -0 "$1" 2>/dev/null; do /bin/sleep 0.2; done
            if /usr/bin/open -n "$2"; then
                /bin/rm -rf "$4"
            elif /bin/mv "$2" "$4/failed.app" && /bin/mv "$3" "$2"; then
                /usr/bin/open -n "$2"
            fi
            """, "ptb-update", String(ProcessInfo.processInfo.processIdentifier), installed.path,
            staged.path, staged.deletingLastPathComponent().path]
        do { try process.run() }
        catch {
            try swap(installed, staged)
            throw error
        }
    }
}
