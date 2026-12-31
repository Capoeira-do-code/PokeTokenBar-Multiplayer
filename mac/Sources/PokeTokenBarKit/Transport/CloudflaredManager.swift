import Foundation
import CryptoKit
import Darwin

/// Finds and owns one Cloudflare Quick Tunnel child process.
///
/// A system binary is reused when available. Otherwise a pinned official archive
/// is downloaded into Application Support and SHA-256 verified before execution.
/// Every caller owns the manager for one trade/sync session and must call
/// `stop()` on completion/cancel; `deinit` is a final safety net so a public
/// tunnel cannot outlive the feature that opened it.
public final class PTBCloudflaredManager: @unchecked Sendable {
    public enum ManagerError: Error, Equatable {
        case cannotExecute
        case installFailed(String)
        case launchFailed(String)
        case rateLimited
        case urlTimeout
        case cancelled
    }

    public static let managedVersion = "2026.8.2"
    private let executableOverride: URL?
    private let lock = NSLock()
    private var generation = 0
    private var process: Process?
    private var outputPipe: Pipe?
    public private(set) var tunnelURL: URL?

    public init(executableOverride: URL? = nil) {
        self.executableOverride = executableOverride
    }

    public var isRunning: Bool {
        lock.withLock { process?.isRunning == true }
    }

    /// Retry an unpropagated hostname once, before a code exists. Never
    /// replay any handshake, offer or confirmation through a second tunnel.
    public func openBridge(_ host: PTBHTTPDuplexHost, port: UInt16) async throws -> URL {
        let first = try await start(localPort: port)
        let endpoint: URL
        do {
            endpoint = try await host.readyEndpoint(publicURL: first)
        } catch PTBTransportError.connectionFailed {
            try Task.checkCancellation()
            let replacement = try await start(localPort: port)
            endpoint = try await host.readyEndpoint(publicURL: replacement)
        }
        try Task.checkCancellation()
        guard isRunning else { throw ManagerError.urlTimeout }
        return endpoint
    }

    public func start(localPort: UInt16, timeout: TimeInterval = 30) async throws -> URL {
        try Task.checkCancellation()
        let token = resetProcess()
        let executable: URL
        if let found = Self.findExecutable(override: executableOverride) {
            let valid = await Task.detached { Self.version(executable: found) != nil }.value
            if valid {
                executable = found
            } else if executableOverride != nil {
                throw ManagerError.cannotExecute
            } else {
                executable = try await PTBManagedCloudflaredInstaller.shared.install()
            }
        } else {
            executable = try await PTBManagedCloudflaredInstaller.shared.install()
        }
        try Task.checkCancellation()
        return try await Task.detached(priority: .userInitiated) { [self] in
            try startBlocking(executable: executable, localPort: localPort, timeout: timeout, token: token)
        }.value
    }

    private func startBlocking(executable: URL, localPort: UInt16,
                               timeout: TimeInterval, token: Int) throws -> URL {
        guard Self.version(executable: executable) != nil else {
            throw ManagerError.cannotExecute
        }

        let child = Process()
        child.executableURL = executable
        child.arguments = ["tunnel", "--url", "http://127.0.0.1:\(localPort)",
                           "--no-autoupdate"]
        let pipe = Pipe()
        child.standardOutput = pipe
        child.standardError = pipe
        let output = CloudflaredOutput()
        pipe.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                output.eof.signal()
                output.signal.signal()
                return
            }
            output.append(data)
        }
        child.terminationHandler = { _ in output.signal.signal() }

        // A cancellation during installation or the version check must not
        // leave a new process running after the session has been dismissed.
        try lock.withLock {
            guard generation == token else {
                pipe.fileHandleForReading.readabilityHandler = nil
                throw ManagerError.cancelled
            }
            do { try child.run() }
            catch {
                pipe.fileHandleForReading.readabilityHandler = nil
                throw ManagerError.launchFailed(error.localizedDescription)
            }
            process = child
            outputPipe = pipe
            tunnelURL = nil
        }

        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if output.rateLimited {
                clearIfOwned(child)
                terminate(child)
                throw ManagerError.rateLimited
            }
            if let url = output.url {
                let owned = lock.withLock { () -> Bool in
                    guard process === child else { return false }
                    tunnelURL = url
                    return true
                }
                if owned { return url }
                terminate(child)
                throw ManagerError.cancelled
            }
            let owned = lock.withLock { process === child }
            if !owned {
                terminate(child)
                throw ManagerError.cancelled
            }
            if !child.isRunning {
                // The termination callback can run before the last stderr chunk.
                _ = output.eof.wait(timeout: .now() + 0.3)
                clearIfOwned(child)
                if output.rateLimited { throw ManagerError.rateLimited }
                throw ManagerError.launchFailed("cloudflared exited before creating a tunnel")
            }
            _ = output.signal.wait(timeout: .now() + 0.1)
        }
        clearIfOwned(child)
        terminate(child)
        throw ManagerError.urlTimeout
    }

    public func stop() { _ = resetProcess() }

    private func resetProcess() -> Int {
        let owned: (Process?, Pipe?, Int) = lock.withLock {
            generation += 1
            let result = (process, outputPipe, generation)
            process = nil
            outputPipe = nil
            tunnelURL = nil
            return result
        }
        terminate(owned.0)
        owned.1?.fileHandleForReading.readabilityHandler = nil
        return owned.2
    }

    private func clearIfOwned(_ child: Process) {
        lock.withLock {
            guard process === child else { return }
            process = nil
            outputPipe = nil
            tunnelURL = nil
        }
    }

    private func terminate(_ child: Process?) {
        guard let child, child.isRunning else { return }
        child.terminate()
        let deadline = Date().addingTimeInterval(2)
        while child.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.02) }
        if child.isRunning {
            Darwin.kill(child.processIdentifier, SIGKILL)
        }
    }

    public static func findExecutable(override: URL? = nil) -> URL? {
        var candidates: [URL] = []
        if let override { candidates.append(override) }
        let path = ProcessInfo.processInfo.environment["PATH"] ?? ""
        candidates += path.split(separator: ":").map {
            URL(fileURLWithPath: String($0)).appendingPathComponent("cloudflared")
        }
        candidates.append(Self.managedExecutableURL)
        candidates += ["/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared",
                       "/usr/bin/cloudflared"].map(URL.init(fileURLWithPath:))
        return candidates.first {
            FileManager.default.isExecutableFile(atPath: $0.path)
                && !((try? $0.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) ?? true)
        }
    }

    public static func version(executable: URL, timeout: TimeInterval = 5) -> String? {
        let process = Process()
        process.executableURL = executable
        process.arguments = ["--version"]
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        do { try process.run() } catch { return nil }
        let deadline = Date().addingTimeInterval(timeout)
        while process.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.02) }
        if process.isRunning {
            process.terminate()
            return nil
        }
        guard process.terminationStatus == 0 else { return nil }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        return String(data: data, encoding: .utf8)?
            .split(whereSeparator: \Character.isNewline).first.map(String.init)
    }

    public static var managedExecutableURL: URL {
        let base = FileManager.default.urls(
            for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support", isDirectory: true)
        return base.appendingPathComponent("PokeTokenBar/bin", isDirectory: true)
            .appendingPathComponent("cloudflared-\(managedVersion)")
    }

    public static var managedAsset: (name: String, sha256: String, url: URL) {
#if arch(arm64)
        let name = "cloudflared-darwin-arm64.tgz"
        let hash = "9042c2c5d8b2de78e60f313d5fb31b6c5c1cebde787a3caf1f2c9588084ac442"
#elseif arch(x86_64)
        let name = "cloudflared-darwin-amd64.tgz"
        let hash = "f1727723c586500e2092368ae21871b3df7ddfd2cb097f22d81bee4a9c458bb4"
#else
        let name = "unsupported"
        let hash = ""
#endif
        let url = URL(string:
            "https://github.com/cloudflare/cloudflared/releases/download/" +
            "\(managedVersion)/\(name)")!
        return (name, hash, url)
    }

    deinit { stop() }
}

private actor PTBManagedCloudflaredInstaller {
    static let shared = PTBManagedCloudflaredInstaller()

    func install() async throws -> URL {
        let fileManager = FileManager.default
        let target = PTBCloudflaredManager.managedExecutableURL
        if fileManager.isExecutableFile(atPath: target.path),
           PTBCloudflaredManager.version(executable: target) != nil {
            return target
        }

        let asset = PTBCloudflaredManager.managedAsset
        guard asset.sha256.count == 64 else {
            throw PTBCloudflaredManager.ManagerError.installFailed(
                "this Mac architecture has no managed cloudflared build")
        }
        let directory = target.deletingLastPathComponent()
        let staging = directory.appendingPathComponent(
            ".cloudflared-install-\(UUID().uuidString)", isDirectory: true)
        do {
            try fileManager.createDirectory(at: staging, withIntermediateDirectories: true)
            defer { try? fileManager.removeItem(at: staging) }

            let archive = staging.appendingPathComponent(asset.name)
            let (downloaded, response) = try await URLSession.shared.download(from: asset.url)
            guard let http = response as? HTTPURLResponse,
                  (200..<300).contains(http.statusCode) else {
                throw PTBCloudflaredManager.ManagerError.installFailed(
                    "the official download server returned an unexpected response")
            }
            try fileManager.moveItem(at: downloaded, to: archive)
            let bytes = try Data(contentsOf: archive, options: [.mappedIfSafe])
            let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
            guard digest == asset.sha256 else {
                throw PTBCloudflaredManager.ManagerError.installFailed(
                    "the download failed its SHA-256 integrity check; nothing was installed")
            }

            let extracted = staging.appendingPathComponent("cloudflared")
            let tar = Process()
            tar.executableURL = URL(fileURLWithPath: "/usr/bin/tar")
            tar.arguments = ["-xzf", archive.path, "-C", staging.path, "cloudflared"]
            try tar.run()
            tar.waitUntilExit()
            guard tar.terminationStatus == 0,
                  fileManager.fileExists(atPath: extracted.path) else {
                throw PTBCloudflaredManager.ManagerError.installFailed(
                    "the verified archive could not be extracted")
            }
            try fileManager.setAttributes([.posixPermissions: 0o700],
                                          ofItemAtPath: extracted.path)
            guard PTBCloudflaredManager.version(executable: extracted) != nil else {
                throw PTBCloudflaredManager.ManagerError.installFailed(
                    "the verified cloudflared binary cannot run on this Mac")
            }

            if fileManager.fileExists(atPath: target.path) {
                try fileManager.removeItem(at: target)
            }
            try fileManager.moveItem(at: extracted, to: target)
            return target
        } catch let error as PTBCloudflaredManager.ManagerError {
            throw error
        } catch {
            throw PTBCloudflaredManager.ManagerError.installFailed(
                error.localizedDescription)
        }
    }
}

private final class CloudflaredOutput: @unchecked Sendable {
    let signal = DispatchSemaphore(value: 0)
    let eof = DispatchSemaphore(value: 0)
    private let lock = NSLock()
    private var buffer = Data()
    private var found: URL?
    private var throttled = false
    var rateLimited: Bool { lock.withLock { throttled } }

    var url: URL? { lock.withLock { found } }

    func append(_ data: Data) {
        lock.withLock {
            buffer.append(data)
            // Bound diagnostic text even if a noisy child never returns a URL.
            if buffer.count > 256 * 1024 { buffer.removeFirst(buffer.count - 128 * 1024) }
            guard found == nil else { return }
            let text = String(decoding: buffer, as: UTF8.self)
            if text.localizedCaseInsensitiveContains("too many requests") ||
               text.range(of: #"(?i)(status|error|code)[ :=]+429\b"#, options: .regularExpression) != nil {
                throttled = true
            } else if let range = text.range(
                of: #"https://(?!api\.)[a-z0-9][a-z0-9-]*\.trycloudflare\.com"#,
                options: [.regularExpression, .caseInsensitive]),
               let candidate = URL(string: String(text[range])) {
                found = candidate
            }
        }
        signal.signal()
    }
}

extension PTBCloudflaredManager.ManagerError: LocalizedError {
    public var errorDescription: String? {
        switch self {
        case .cannotExecute:
            return "cloudflared was found but could not be executed."
        case .installFailed(let detail):
            return "cloudflared could not be installed automatically: \(detail)"
        case .launchFailed(let detail):
            return "cloudflared failed: \(detail)"
        case .rateLimited:
            return "Cloudflare has temporarily limited new connections. Wait before generating another code."
        case .urlTimeout:
            return "cloudflared did not create a Quick Tunnel in time."
        case .cancelled:
            return "cloudflared startup was cancelled."
        }
    }
}
