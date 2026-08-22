import Foundation
import Darwin

/// Finds and owns one Cloudflare Quick Tunnel child process.
///
/// The binary is detected, never bundled. Every caller owns the manager for one
/// trade/sync session and must call `stop()` on completion/cancel; `deinit` is a
/// final safety net so a public tunnel cannot outlive the feature that opened it.
public final class PTBCloudflaredManager: @unchecked Sendable {
    public enum ManagerError: Error, Equatable {
        case notInstalled(String)
        case cannotExecute
        case launchFailed(String)
        case urlTimeout
        case cancelled
    }

    public static let installHint = "brew install cloudflared"
    private let executableOverride: URL?
    private let lock = NSLock()
    private var process: Process?
    private var outputPipe: Pipe?
    public private(set) var tunnelURL: URL?

    public init(executableOverride: URL? = nil) {
        self.executableOverride = executableOverride
    }

    public var isRunning: Bool {
        lock.withLock { process?.isRunning == true }
    }

    public func start(localPort: UInt16, timeout: TimeInterval = 30) async throws -> URL {
        try await Task.detached(priority: .userInitiated) { [self] in
            try startBlocking(localPort: localPort, timeout: timeout)
        }.value
    }

    private func startBlocking(localPort: UInt16, timeout: TimeInterval) throws -> URL {
        stop()
        guard let executable = Self.findExecutable(override: executableOverride) else {
            throw ManagerError.notInstalled(Self.installHint)
        }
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
            if data.isEmpty { output.signal.signal(); return }
            output.append(data)
        }
        child.terminationHandler = { _ in output.signal.signal() }

        do { try child.run() }
        catch {
            pipe.fileHandleForReading.readabilityHandler = nil
            throw ManagerError.launchFailed(error.localizedDescription)
        }
        lock.withLock {
            process = child
            outputPipe = pipe
            tunnelURL = nil
        }

        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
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
                clearIfOwned(child)
                throw ManagerError.launchFailed("cloudflared exited before creating a tunnel")
            }
            _ = output.signal.wait(timeout: .now() + 0.1)
        }
        clearIfOwned(child)
        terminate(child)
        throw ManagerError.urlTimeout
    }

    public func stop() {
        let owned: (Process?, Pipe?) = lock.withLock {
            let result = (process, outputPipe)
            process = nil
            outputPipe = nil
            tunnelURL = nil
            return result
        }
        terminate(owned.0)
        owned.1?.fileHandleForReading.readabilityHandler = nil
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

    deinit { stop() }
}

private final class CloudflaredOutput: @unchecked Sendable {
    let signal = DispatchSemaphore(value: 0)
    private let lock = NSLock()
    private var buffer = Data()
    private var found: URL?

    var url: URL? { lock.withLock { found } }

    func append(_ data: Data) {
        lock.withLock {
            buffer.append(data)
            // Bound diagnostic text even if a noisy child never returns a URL.
            if buffer.count > 256 * 1024 { buffer.removeFirst(buffer.count - 128 * 1024) }
            if found == nil, let text = String(data: buffer, encoding: .utf8),
               let range = text.range(
                of: #"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com"#,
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
        case .notInstalled(let hint):
            return "cloudflared is not installed. Install it with: \(hint)"
        case .cannotExecute:
            return "cloudflared was found but could not be executed."
        case .launchFailed(let detail):
            return "cloudflared failed: \(detail)"
        case .urlTimeout:
            return "cloudflared did not create a Quick Tunnel in time."
        case .cancelled:
            return "cloudflared startup was cancelled."
        }
    }
}
