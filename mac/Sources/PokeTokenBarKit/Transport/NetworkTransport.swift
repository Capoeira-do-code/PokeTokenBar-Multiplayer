import Foundation
import Network

/// Byte-stream abstraction shared by LAN TCP and Cloudflared HTTP transports.
/// Trade/Sync drivers continue to own framing and end-to-end encryption.
public protocol PTBByteConnection: AnyObject, Sendable {
    func send(_ data: Data) async throws
    func receive() async throws -> Data
    func close()
}

public enum PTBTransportError: Error, Equatable {
    case closed
    case connectionFailed(String)
    case malformedHTTP
    case responseStatus(Int)
    case invalidEndpoint
    case oversizedFrame
}

// MARK: - direct LAN TCP

public final class PTBTCPConnection: PTBByteConnection, @unchecked Sendable {
    // HTTP bridge responses add a small header around an already bounded wire
    // frame. Wire still enforces its own exact 1 MiB protocol limit.
    private static let transportChunkLimit = Wire.maxFrameBytes + 64 * 1024
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "poketokenbar.tcp.connection")
    private let lock = NSLock()
    private var started = false
    private var closed = false

    public init(connection: NWConnection) {
        self.connection = connection
    }

    public static func connect(host: String, port: UInt16) async throws -> PTBTCPConnection {
        let connection = PTBTCPConnection(connection: NWConnection(
            host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: .tcp))
        try await connection.start()
        return connection
    }

    public func start() async throws {
        let shouldStart = lock.withLock {
            if started { return false }
            started = true
            return true
        }
        guard shouldStart else { return }
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            let once = ResumeOnce(continuation)
            connection.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    once.resume(returning: ())
                case .failed(let error), .waiting(let error):
                    once.resume(throwing: PTBTransportError.connectionFailed(error.localizedDescription))
                case .cancelled:
                    once.resume(throwing: PTBTransportError.closed)
                default:
                    break
                }
            }
            connection.start(queue: queue)
        }
    }

    public func send(_ data: Data) async throws {
        guard !data.isEmpty, data.count <= Self.transportChunkLimit else {
            throw PTBTransportError.oversizedFrame
        }
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            connection.send(content: data, completion: .contentProcessed { error in
                if let error {
                    continuation.resume(throwing: PTBTransportError.connectionFailed(
                        error.localizedDescription))
                } else {
                    continuation.resume(returning: ())
                }
            })
        }
    }

    public func receive() async throws -> Data {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Data, Error>) in
            connection.receive(minimumIncompleteLength: 1,
                               maximumLength: Self.transportChunkLimit) { data, _, complete, error in
                if let error {
                    continuation.resume(throwing: PTBTransportError.connectionFailed(
                        error.localizedDescription))
                } else if let data, !data.isEmpty {
                    continuation.resume(returning: data)
                } else if complete {
                    continuation.resume(throwing: PTBTransportError.closed)
                } else {
                    continuation.resume(throwing: PTBTransportError.closed)
                }
            }
        }
    }

    public func close() {
        lock.lock()
        guard !closed else { lock.unlock(); return }
        closed = true
        lock.unlock()
        connection.cancel()
    }
}

public final class PTBTCPListener: @unchecked Sendable {
    private let listener: NWListener
    private let queue = DispatchQueue(label: "poketokenbar.tcp.listener")
    private let lock = NSLock()
    private var pendingConnection: NWConnection?
    private var acceptContinuation: CheckedContinuation<PTBTCPConnection, Error>?
    private var closed = false

    public init() throws {
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: "0.0.0.0", port: .any)
        listener = try NWListener(using: parameters, on: .any)
    }

    public func start() async throws -> UInt16 {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<UInt16, Error>) in
            let once = ResumeOnce(continuation)
            listener.stateUpdateHandler = { [weak self] state in
                guard let self else { return }
                switch state {
                case .ready:
                    if let port = self.listener.port?.rawValue {
                        once.resume(returning: port)
                    } else {
                        once.resume(throwing: PTBTransportError.connectionFailed("missing port"))
                    }
                case .failed(let error), .waiting(let error):
                    once.resume(throwing: PTBTransportError.connectionFailed(error.localizedDescription))
                case .cancelled:
                    once.resume(throwing: PTBTransportError.closed)
                default:
                    break
                }
            }
            listener.newConnectionHandler = { [weak self] connection in
                self?.received(connection)
            }
            listener.start(queue: queue)
        }
    }

    public func accept() async throws -> PTBTCPConnection {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<PTBTCPConnection, Error>) in
            lock.lock()
            if closed {
                lock.unlock()
                continuation.resume(throwing: PTBTransportError.closed)
            } else if let pendingConnection {
                self.pendingConnection = nil
                lock.unlock()
                let wrapped = PTBTCPConnection(connection: pendingConnection)
                Task {
                    do { try await wrapped.start(); continuation.resume(returning: wrapped) }
                    catch { continuation.resume(throwing: error) }
                }
            } else {
                acceptContinuation = continuation
                lock.unlock()
            }
        }
    }

    private func received(_ connection: NWConnection) {
        lock.lock()
        guard !closed else { lock.unlock(); connection.cancel(); return }
        if let continuation = acceptContinuation {
            acceptContinuation = nil
            lock.unlock()
            listener.cancel() // one invite accepts exactly one TCP peer
            let wrapped = PTBTCPConnection(connection: connection)
            Task {
                do { try await wrapped.start(); continuation.resume(returning: wrapped) }
                catch { continuation.resume(throwing: error) }
            }
        } else if pendingConnection == nil {
            pendingConnection = connection
            lock.unlock()
        } else {
            lock.unlock()
            connection.cancel()
        }
    }

    public func close() {
        lock.lock()
        guard !closed else { lock.unlock(); return }
        closed = true
        let continuation = acceptContinuation
        acceptContinuation = nil
        let pending = pendingConnection
        pendingConnection = nil
        lock.unlock()
        continuation?.resume(throwing: PTBTransportError.closed)
        pending?.cancel()
        listener.cancel()
    }
}

// MARK: - HTTP duplex stream for Cloudflared Quick Tunnels

private actor PTBHTTPMailbox {
    private var incoming: [Data] = []
    private var outgoing: [Data] = []
    private var incomingWaiter: CheckedContinuation<Data, Error>?
    private var isClosed = false

    func pushIncoming(_ data: Data) {
        guard !isClosed else { return }
        if let waiter = incomingWaiter {
            incomingWaiter = nil
            waiter.resume(returning: data)
        } else {
            incoming.append(data)
        }
    }

    func nextIncoming() async throws -> Data {
        if !incoming.isEmpty { return incoming.removeFirst() }
        if isClosed { throw PTBTransportError.closed }
        return try await withCheckedThrowingContinuation { incomingWaiter = $0 }
    }

    func pushOutgoing(_ data: Data) {
        guard !isClosed else { return }
        outgoing.append(data)
    }

    func takeOutgoing() -> Data? {
        outgoing.isEmpty ? nil : outgoing.removeFirst()
    }

    func close() {
        isClosed = true
        incomingWaiter?.resume(throwing: PTBTransportError.closed)
        incomingWaiter = nil
        incoming.removeAll()
        outgoing.removeAll()
    }
}

private final class PTBHTTPHostConnection: PTBByteConnection, @unchecked Sendable {
    private let mailbox: PTBHTTPMailbox
    init(mailbox: PTBHTTPMailbox) { self.mailbox = mailbox }

    func send(_ data: Data) async throws {
        guard !data.isEmpty, data.count <= Wire.maxFrameBytes + 4 else {
            throw PTBTransportError.oversizedFrame
        }
        await mailbox.pushOutgoing(data)
    }

    func receive() async throws -> Data { try await mailbox.nextIncoming() }
    func close() { Task { await mailbox.close() } }
}

public final class PTBHTTPDuplexHost: @unchecked Sendable {
    private let listener: NWListener
    private let queue = DispatchQueue(label: "poketokenbar.http.host")
    private let mailbox = PTBHTTPMailbox()
    private let route = "/ptb-v1/" + UUID().uuidString.replacingOccurrences(of: "-", with: "")
    public private(set) var localPort: UInt16?
    public lazy var connection: PTBByteConnection = PTBHTTPHostConnection(mailbox: mailbox)

    public init() throws {
        let parameters = NWParameters.tcp
        // The public Internet must only reach this through the explicit
        // cloudflared child; never expose the HTTP bridge on the LAN.
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        listener = try NWListener(using: parameters, on: .any)
    }

    public func start() async throws -> UInt16 {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<UInt16, Error>) in
            let once = ResumeOnce(continuation)
            listener.stateUpdateHandler = { [weak self] state in
                guard let self else { return }
                switch state {
                case .ready:
                    guard let port = self.listener.port?.rawValue else {
                        once.resume(throwing: PTBTransportError.connectionFailed("missing port"))
                        return
                    }
                    self.localPort = port
                    once.resume(returning: port)
                case .failed(let error), .waiting(let error):
                    once.resume(throwing: PTBTransportError.connectionFailed(error.localizedDescription))
                case .cancelled:
                    once.resume(throwing: PTBTransportError.closed)
                default:
                    break
                }
            }
            listener.newConnectionHandler = { [weak self] connection in
                guard let self else { connection.cancel(); return }
                Task { await self.handleHTTP(connection) }
            }
            listener.start(queue: queue)
        }
    }

    public func endpoint(publicURL: URL) -> URL {
        publicURL.appending(path: String(route.dropFirst()))
    }

    /// The public name appears in cloudflared's output before DNS and the
    /// upstream route are ready. Probe a separate path so even a delayed GET
    /// cannot take the first frame from the other trainer's queue.
    public func readyEndpoint(publicURL: URL) async throws -> URL {
        let endpoint = try PTBHTTPDuplexClient.validated(endpoint(publicURL: publicURL))
        let remote = endpoint.scheme == "https"
        if remote {
            // An early NXDOMAIN can stay cached longer than tunnel startup.
            // Some new names still returned negative answers after 8 s.
            try await Task.sleep(for: .seconds(12))
        }
        let session = URLSession(configuration: .ephemeral)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: endpoint.appending(path: "ready"),
                                 cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: 4)
        request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
        let deadline = ContinuousClock.now.advanced(by: .seconds(36))
        repeat {
            try Task.checkCancellation()
            if let (bytes, response) = try? await session.data(for: request),
               (response as? HTTPURLResponse)?.statusCode == 200,
               response.url == request.url, bytes == Data("PTB1".utf8) {
                try Task.checkCancellation()
                return endpoint
            }
            try Task.checkCancellation()
            guard remote, ContinuousClock.now < deadline else {
                throw PTBTransportError.connectionFailed("The public connection is not ready. Generate a new code.")
            }
            try await Task.sleep(for: .seconds(2))
        } while true
    }

    private func handleHTTP(_ raw: NWConnection) async {
        let connection = PTBTCPConnection(connection: raw)
        do {
            try await connection.start()
            let request = try await readRequest(from: connection)
            if request.method == "GET", request.path == route + "/ready" {
                try await respond(200, body: Data("PTB1".utf8), to: connection)
                connection.close()
                return
            }
            guard request.path == route else {
                try await respond(404, to: connection); connection.close(); return
            }
            switch request.method {
            case "POST":
                guard !request.body.isEmpty, request.body.count <= Wire.maxFrameBytes + 4 else {
                    try await respond(413, to: connection); connection.close(); return
                }
                await mailbox.pushIncoming(request.body)
                try await respond(204, to: connection)
            case "GET":
                if let data = await mailbox.takeOutgoing() {
                    try await respond(200, body: data, to: connection)
                } else {
                    try await respond(204, to: connection)
                }
            default:
                try await respond(405, to: connection)
            }
        } catch {
            // A malformed unauthenticated HTTP request never reaches a driver.
        }
        connection.close()
    }

    private struct Request { var method: String; var path: String; var body: Data }

    private func readRequest(from connection: PTBByteConnection) async throws -> Request {
        let marker = Data("\r\n\r\n".utf8)
        var buffer = Data()
        var headerEnd: Data.Index?
        while headerEnd == nil {
            buffer.append(try await connection.receive())
            guard buffer.count <= 32 * 1024 + Wire.maxFrameBytes + 4 else {
                throw PTBTransportError.malformedHTTP
            }
            headerEnd = buffer.range(of: marker)?.upperBound
        }
        let end = headerEnd!
        guard let head = String(data: buffer[..<end], encoding: .utf8) else {
            throw PTBTransportError.malformedHTTP
        }
        let lines = head.components(separatedBy: "\r\n")
        let requestLine = lines.first?.split(separator: " ") ?? []
        guard requestLine.count >= 2 else { throw PTBTransportError.malformedHTTP }
        let length = lines.dropFirst().compactMap { line -> Int? in
            let parts = line.split(separator: ":", maxSplits: 1)
            guard parts.count == 2,
                  parts[0].trimmingCharacters(in: .whitespaces).lowercased() == "content-length"
            else { return nil }
            return Int(parts[1].trimmingCharacters(in: .whitespaces))
        }.first ?? 0
        guard length >= 0, length <= Wire.maxFrameBytes + 4 else {
            throw PTBTransportError.oversizedFrame
        }
        while buffer.count - end < length { buffer.append(try await connection.receive()) }
        return Request(method: String(requestLine[0]), path: String(requestLine[1]),
                       body: Data(buffer[end..<(end + length)]))
    }

    private func respond(_ status: Int, body: Data = Data(),
                         to connection: PTBByteConnection) async throws {
        let reason = [200: "OK", 204: "No Content", 404: "Not Found",
                      405: "Method Not Allowed", 413: "Payload Too Large"][status] ?? "Error"
        var response = Data("HTTP/1.1 \(status) \(reason)\r\nContent-Length: \(body.count)\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Type: application/octet-stream\r\n\r\n".utf8)
        response.append(body)
        try await connection.send(response)
    }

    public func close() {
        listener.cancel()
        connection.close()
    }
}

public final class PTBHTTPDuplexClient: PTBByteConnection, @unchecked Sendable {
    public let endpoint: URL
    private let session: URLSession
    private let lock = NSLock()
    private var closed = false

    public init(endpoint: URL) throws {
        self.endpoint = try Self.validated(endpoint)
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        session = URLSession(configuration: configuration)
    }

    public static func validated(_ endpoint: URL) throws -> URL {
        guard var components = URLComponents(url: endpoint, resolvingAgainstBaseURL: false),
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              let host = components.host?.lowercased(),
              components.path.hasPrefix("/ptb-v1/"), components.path.count >= 24 else {
            throw PTBTransportError.invalidEndpoint
        }
        let quickTunnel = components.scheme == "https" && host.hasSuffix(".trycloudflare.com")
        let testLoopback = components.scheme == "http" && ["127.0.0.1", "::1", "localhost"].contains(host)
        guard quickTunnel || testLoopback else { throw PTBTransportError.invalidEndpoint }
        if quickTunnel { components.port = nil }
        guard let clean = components.url else { throw PTBTransportError.invalidEndpoint }
        return clean
    }

    public func send(_ data: Data) async throws {
        guard !data.isEmpty, data.count <= Wire.maxFrameBytes + 4 else {
            throw PTBTransportError.oversizedFrame
        }
        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        request.httpBody = data
        request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
        let (_, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw PTBTransportError.malformedHTTP }
        guard http.statusCode == 204 else { throw PTBTransportError.responseStatus(http.statusCode) }
    }

    public func receive() async throws -> Data {
        while true {
            var request = URLRequest(url: endpoint)
            request.httpMethod = "GET"
            request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else {
                throw PTBTransportError.malformedHTTP
            }
            if http.statusCode == 204 {
                try await Task.sleep(for: .milliseconds(150))
                continue
            }
            if http.statusCode == 410 { throw PTBTransportError.closed }
            guard http.statusCode == 200 else {
                throw PTBTransportError.responseStatus(http.statusCode)
            }
            guard !data.isEmpty, data.count <= Wire.maxFrameBytes + 4 else {
                throw PTBTransportError.oversizedFrame
            }
            return data
        }
    }

    public func close() {
        lock.lock()
        guard !closed else { lock.unlock(); return }
        closed = true
        lock.unlock()
        session.invalidateAndCancel()
    }
}

/// A continuation that may be resumed by several Network.framework states.
private final class ResumeOnce<T: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<T, Error>?
    init(_ continuation: CheckedContinuation<T, Error>) { self.continuation = continuation }
    func resume(returning value: T) {
        lock.lock(); let current = continuation; continuation = nil; lock.unlock()
        current?.resume(returning: value)
    }
    func resume(throwing error: Error) {
        lock.lock(); let current = continuation; continuation = nil; lock.unlock()
        current?.resume(throwing: error)
    }
}
