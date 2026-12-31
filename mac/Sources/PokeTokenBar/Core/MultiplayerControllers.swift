import Foundation
import Observation
import PokeTokenBarKit
import Darwin

/// Secure-channel sequence numbers are minted before an async transport write.
/// Queue the writes so two UI/network tasks cannot deliver N+1 before N over
/// the HTTP bridge (separate POST requests may otherwise race one another).
@MainActor
private final class MacMultiplayerFrameSender {
    private struct Job {
        let frames: [Data]
        let connection: PTBByteConnection
        let continuation: CheckedContinuation<Void, Error>
    }
    private var jobs: [Job] = []
    private var draining = false

    func send(_ frames: [Data], to connection: PTBByteConnection) async throws {
        guard !frames.isEmpty else { return }
        try await withCheckedThrowingContinuation { continuation in
            jobs.append(Job(frames: frames, connection: connection,
                            continuation: continuation))
            guard !draining else { return }
            draining = true
            Task { await drain() }
        }
    }

    private func drain() async {
        while !jobs.isEmpty {
            let job = jobs.removeFirst()
            do {
                for frame in job.frames { try await job.connection.send(frame) }
                job.continuation.resume()
            } catch {
                job.continuation.resume(throwing: error)
            }
        }
        draining = false
    }
}

@MainActor
@Observable
final class MacTradeController {
    private let store: MultiplayerStore
    private let frameSender = MacMultiplayerFrameSender()
    private var driver: TradeDriver?
    private var connection: PTBByteConnection?
    private var listener: PTBTCPListener?
    private var httpHost: PTBHTTPDuplexHost?
    private var tunnel = PTBCloudflaredManager()
    private var sessionTask: Task<Void, Never>?
    private var expiryTask: Task<Void, Never>?
    private var heartbeatTask: Task<Void, Never>?
    private var lastReceive = ContinuousClock.now
    private var sessionAllowed: @MainActor () -> Bool = { true }
    private var generation = 0

    private(set) var status = "Idle"
    private(set) var inviteCode = ""
    private(set) var errorMessage: String?
    private(set) var peerName = ""
    private(set) var peerPlatform = ""
    private(set) var peerCollection: [TradePokemon] = []
    private(set) var peerSpendable = 0
    private(set) var peerInventory = PortableInventory()
    private(set) var peerSupportsItems = false
    private(set) var selfOffer = TradeProtocol.Offer()
    private(set) var peerOffer = TradeProtocol.Offer()
    private(set) var selfLocked = false
    private(set) var peerLocked = false
    private(set) var selfConfirmed = false
    private(set) var peerConfirmed = false
    private(set) var committed = false

    init(store: MultiplayerStore) { self.store = store }

    var isActive: Bool {
        sessionTask != nil || connection != nil || listener != nil || httpHost != nil
    }

    func configureSessionGuard(_ allowed: @escaping @MainActor () -> Bool) {
        sessionAllowed = allowed
    }

    func hostLAN() {
        guard canStartSession() else { return }
        reset()
        let token = generation
        sessionTask = Task { [weak self] in
            guard let self, self.generation == token else { return }
            defer { self.finishSessionTask(token: token) }
            do {
                let listener = try PTBTCPListener()
                self.listener = listener
                let port = try await listener.start()
                try self.ensureCurrent(token)
                let endpoint = "tcp://\(Self.lanAddress()):\(port)"
                let context = try self.makeHost(endpoint: endpoint)
                self.publishInvite(context.code, expiry: context.expiry, token: token)
                self.status = "Waiting for another trainer on the LAN"
                let connection = try await listener.accept()
                try self.ensureCurrent(token)
                self.connection = connection
                self.inviteCode = ""
                try await self.acceptAndRun(connection, privateKey: context.privateKey,
                                            secret: context.secret, token: token)
            } catch is CancellationError {
            } catch {
                self.fail(error, token: token)
            }
        }
    }

    func hostInternet() {
        guard canStartSession() else { return }
        reset()
        let token = generation
        status = "Starting local encrypted trade service…"
        sessionTask = Task { [weak self] in
            guard let self, self.generation == token else { return }
            defer { self.finishSessionTask(token: token) }
            do {
                let host = try PTBHTTPDuplexHost()
                self.httpHost = host
                let port = try await host.start()
                try self.ensureCurrent(token)
                self.status = "Starting Cloudflare Quick Tunnel…"
                let endpoint = try await self.tunnel.openBridge(host, port: port)
                try self.ensureCurrent(token)
                let context = try self.makeHost(endpoint: endpoint.absoluteString)
                self.connection = host.connection
                self.publishInvite(context.code, expiry: context.expiry, token: token)
                self.status = "Waiting through encrypted Quick Tunnel"
                try await self.acceptAndRun(host.connection, privateKey: context.privateKey,
                                            secret: context.secret, token: token)
            } catch is CancellationError {
            } catch {
                self.fail(error, token: token)
            }
        }
    }

    func join(code: String) {
        guard canStartSession() else { return }
        reset()
        let token = generation
        status = "Connecting…"
        let pastedCode = code.trimmingCharacters(in: .whitespacesAndNewlines)
        inviteCode = ""
        sessionTask = Task { [weak self] in
            guard let self, self.generation == token else { return }
            defer { self.finishSessionTask(token: token) }
            do {
                let payload = try InviteCode.decode(pastedCode)
                guard payload.kind == .trade else {
                    throw MacMultiplayerControllerError.wrongInviteKind
                }
                guard payload.protocolVersion == TradeProtocol.version, !payload.isExpired() else {
                    throw InviteCode.InviteError.expired
                }
                let connection = try await Self.connect(endpoint: payload.endpoint)
                try self.ensureCurrent(token)
                self.connection = connection
                self.driver = try self.makeDriver(sessionID: payload.sessionID, isHost: false)
                self.status = "Authenticating one-time code…"
                try await self.send(self.driver!.startAsJoiner(
                    hostPublicKey: payload.hostPublicKey,
                    inviteSecret: payload.inviteSecret))
                try self.ensureCurrent(token)
                self.inviteCode = ""
                self.startHeartbeat(token: token)
                try await self.readLoop(connection, token: token)
            } catch is CancellationError {
            } catch {
                self.fail(error, token: token)
            }
        }
    }

    func updateOffer(pokemon: [UUID], tokens: Int,
                     items: PortableInventory = PortableInventory()) {
        perform { driver in
            let offer = try self.validatedOffer(
                pokemon: pokemon, tokens: tokens, items: items, driver: driver)
            guard !driver.session.selfLocked, offer != driver.selfOffer else { return }
            try await self.send(driver.setOffer(
                pokemon: offer.pokemon, tokens: offer.tokens, items: offer.items))
        }
    }

    func lockOffer() { perform { try await self.send($0.lock()) } }
    func lockOffer(pokemon: [UUID], tokens: Int,
                   items: PortableInventory = PortableInventory()) {
        perform { driver in
            let offer = try self.validatedOffer(
                pokemon: pokemon, tokens: tokens, items: items, driver: driver)
            guard !driver.session.selfLocked else { return }
            var frames = [Data]()
            if offer != driver.selfOffer {
                frames += try driver.setOffer(
                    pokemon: offer.pokemon, tokens: offer.tokens, items: offer.items)
            }
            frames += try driver.lock()
            try await self.send(frames)
        }
    }
    func unlockOffer() { perform { try await self.send($0.unlock()) } }
    func confirm() { perform { try await self.send($0.confirm()) } }

    func cancel() {
        guard !committed, let currentDriver = driver, let currentConnection = connection,
              let frames = try? currentDriver.abortTrade(
                reason: "cancelled by the other trainer") else {
            reset()
            return
        }
        generation += 1
        let cancelToken = generation
        sessionTask?.cancel(); expiryTask?.cancel(); heartbeatTask?.cancel()
        sessionTask = nil; expiryTask = nil; heartbeatTask = nil
        listener?.close(); listener = nil
        status = "Cancelling trade…"
        Task { [weak self] in
            try? await self?.frameSender.send(frames, to: currentConnection)
            // An HTTP host needs a moment for the peer's next poll to drain the
            // encrypted ABORT before its public route disappears.
            if self?.httpHost != nil { try? await Task.sleep(for: .milliseconds(500)) }
            currentConnection.close()
            guard let self, self.generation == cancelToken else { return }
            self.reset()
        }
    }

    private func perform(
        _ operation: @escaping @MainActor (TradeDriver) async throws -> Void
    ) {
        let token = generation
        Task { [weak self] in
            guard let self, self.generation == token, !self.committed,
                  let driver = self.driver, driver.session.proposal != nil,
                  self.connection != nil else { return }
            do {
                try await operation(driver)
                try self.ensureCurrent(token)
                self.errorMessage = nil
                self.syncPublished()
            } catch {
                if self.generation == token { self.errorMessage = error.localizedDescription }
            }
        }
    }

    private func validatedOffer(pokemon: [UUID], tokens: Int,
                                items: PortableInventory,
                                driver: TradeDriver) throws -> TradeProtocol.Offer {
        guard tokens >= 0, tokens <= (try store.spendableTokens()) else {
            throw MacMultiplayerControllerError.invalidTokenOffer
        }
        guard (try store.tradeableInventory()).covers(items) else {
            throw MacMultiplayerControllerError.invalidItemOffer
        }
        guard items.isEmpty || driver.peerSupportsItems else {
            throw MacMultiplayerControllerError.itemTradeUnsupported
        }
        return TradeProtocol.Offer(
            pokemon: Array(Set(pokemon)).sorted { $0.uuidString < $1.uuidString },
            tokens: tokens, items: items)
    }

    private struct HostContext {
        var privateKey: PTBCrypto.EphemeralKeyPair
        var secret: Data
        var expiry: Date
        var code: String
    }

    private func makeHost(endpoint: String) throws -> HostContext {
        let privateKey = PTBCrypto.EphemeralKeyPair()
        let secret = InviteCode.newSecret()
        let expiry = InviteCode.defaultExpiry()
        let sessionID = UUID()
        driver = try makeDriver(sessionID: sessionID, isHost: true)
        let code = try InviteCode.encode(.init(
            kind: .trade, sessionID: sessionID,
            hostPublicKey: privateKey.publicKeyData, inviteSecret: secret,
            expiresAt: expiry, endpoint: endpoint))
        return HostContext(privateKey: privateKey, secret: secret,
                           expiry: expiry, code: code)
    }

    private func makeDriver(sessionID: UUID, isHost: Bool) throws -> TradeDriver {
        TradeDriver(
            sessionID: sessionID, isHost: isHost,
            trainerID: store.identity.trainerID, displayName: store.displayName,
            platform: .macOS, ledger: store.tradeLedger,
            ownedPokemon: try store.ownedPokemon(),
            walletSpendable: try store.spendableTokens(),
            ownedItems: try store.currentInventory(),
            validateLiveOffer: { [weak store = store] offer in
                guard let store else { throw MacMultiplayerControllerError.noSession }
                try store.tradeLedger.validateOffer(
                    offer, ownedPokemon: Set(try store.ownedPokemon().keys),
                    walletSpendable: try store.spendableTokens(), ownedItems: try store.currentInventory())
            },
            persistLedger: { [weak store = store] value in try store?.replaceTradeLedger(value) },
            applyProjection: { [weak store = store] applied in try store?.applyTrade(applied) })
    }

    private func publishInvite(_ code: String, expiry: Date, token: Int) {
        inviteCode = code
        expiryTask = Task { [weak self] in
            while let self, self.generation == token, !self.inviteCode.isEmpty {
                if self.httpHost != nil && !self.tunnel.isRunning {
                    self.stopWithMessage("cloudflared stopped unexpectedly.", token: token)
                    return
                }
                if Date() >= expiry {
                    self.stopWithMessage("The one-time trade code expired.", token: token)
                    return
                }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func acceptAndRun(_ connection: PTBByteConnection,
                              privateKey: PTBCrypto.EphemeralKeyPair,
                              secret: Data, token: Int) async throws {
        var buffer = Data()
        let hello = try await Self.nextBody(connection, buffer: &buffer)
        try ensureCurrent(token)
        inviteCode = "" // one use: burn before proof verification can retry
        try driver?.acceptClientHello(frameBody: hello,
                                      hostPrivateKey: privateKey, inviteSecret: secret)
        status = "Connected"
        startHeartbeat(token: token)
        try await readLoop(connection, initialBuffer: buffer, token: token)
    }

    private func startHeartbeat(token: Int) {
        heartbeatTask?.cancel()
        lastReceive = .now
        heartbeatTask = Task { [weak self] in
            while let self, self.generation == token, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(Wire.pingInterval))
                guard self.generation == token, !Task.isCancelled,
                      let driver = self.driver else { return }
                if self.lastReceive.duration(to: .now) >= .seconds(Wire.timeout) {
                    self.stopWithMessage("The connection timed out. Start a new session.", token: token)
                    return
                }
                do { try await self.send(driver.keepalive()) }
                catch {
                    self.fail(error, token: token)
                    return
                }
            }
        }
    }

    private func readLoop(_ connection: PTBByteConnection, initialBuffer: Data = Data(),
                          token: Int) async throws {
        var buffer = initialBuffer
        while generation == token {
            while let body = try Wire.nextFrame(from: &buffer) {
                try ensureCurrent(token)
                lastReceive = .now
                guard let driver else { throw MacMultiplayerControllerError.noSession }
                let replies = try driver.handle(frameBody: body)
                syncPublished()
                try await send(replies)
                try ensureCurrent(token)
                if driver.session.state == .aborted {
                    status = "Cancelled by the other trainer"
                    httpHost?.close(); httpHost = nil; tunnel.stop()
                    connection.close()
                    return
                }
                if driver.applied != nil {
                    status = "Trade committed"
                    committed = true
                    scheduleRemoteClose(token: token)
                    return
                }
            }
            buffer.append(try await connection.receive())
        }
    }

    private func send(_ frames: [Data]) async throws {
        guard let connection else { throw MacMultiplayerControllerError.noConnection }
        try await frameSender.send(frames, to: connection)
    }

    private func syncPublished() {
        guard let driver else { return }
        peerName = driver.session.proposal == nil ? "" : driver.peerDisplayName
        peerPlatform = driver.peerPlatform
        peerCollection = driver.peerCollection
        peerSpendable = driver.peerSpendableTokens
        peerInventory = driver.peerInventory
        peerSupportsItems = driver.peerSupportsItems
        selfOffer = driver.selfOffer
        peerOffer = driver.peerOffer
        selfLocked = driver.session.selfLocked
        peerLocked = driver.session.peerLocked
        selfConfirmed = driver.session.selfConfirmed
        peerConfirmed = driver.session.peerConfirmed
        committed = driver.applied != nil
        if let last = driver.lastError { errorMessage = last }
    }

    private func scheduleRemoteClose(token: Int) {
        guard httpHost != nil else { return }
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(2))
            guard let self, self.generation == token else { return }
            self.tunnel.stop()
            self.httpHost?.close()
            self.httpHost = nil
            self.connection?.close()
            self.connection = nil
        }
    }

    private func finishSessionTask(token: Int) {
        guard generation == token else { return }
        sessionTask = nil
        expiryTask?.cancel(); expiryTask = nil
        heartbeatTask?.cancel(); heartbeatTask = nil
        listener?.close()
        listener = nil
        if httpHost == nil {
            connection?.close()
            connection = nil
        }
    }

    private func canStartSession() -> Bool {
        guard store.isAvailable else {
            errorMessage = store.errorMessage
            return false
        }
        guard sessionAllowed() else {
            errorMessage = "Finish or cancel the current device sync first."
            return false
        }
        return true
    }

    private func reset() {
        try? driver?.releaseUncommitted()
        generation += 1
        sessionTask?.cancel(); expiryTask?.cancel(); heartbeatTask?.cancel()
        sessionTask = nil; expiryTask = nil; heartbeatTask = nil
        connection?.close(); listener?.close(); httpHost?.close(); tunnel.stop()
        connection = nil; listener = nil; httpHost = nil; driver = nil
        status = "Idle"; inviteCode = ""
        errorMessage = nil; peerName = ""; peerPlatform = ""
        peerCollection = []; peerSpendable = 0
        peerInventory = PortableInventory(); peerSupportsItems = false
        selfOffer = .init(); peerOffer = .init()
        selfLocked = false; peerLocked = false
        selfConfirmed = false; peerConfirmed = false; committed = false
    }

    private func fail(_ error: Error, token: Int) {
        guard generation == token else { return }
        if driver?.applied != nil {
            syncPublished()
            status = "Trade committed"
            scheduleRemoteClose(token: token)
            return
        }
        stopWithMessage(sessionErrorMessage(error), token: token)
    }

    private func stopWithMessage(_ message: String, token: Int) {
        guard generation == token else { return }
        reset()
        status = "Failed"
        errorMessage = message
    }

    private func ensureCurrent(_ token: Int) throws {
        guard generation == token, !Task.isCancelled else { throw CancellationError() }
    }

    fileprivate static func nextBody(_ connection: PTBByteConnection,
                                     buffer: inout Data) async throws -> Data {
        // The HTTP host has no accepted peer yet. Its own invite expiry
        // controls the wait. An accepted TCP connection must greet promptly.
        let deadline = Task {
            guard connection is PTBTCPConnection else { return }
            try await Task.sleep(for: .seconds(15))
            if !Task.isCancelled { connection.close() }
        }
        defer { deadline.cancel() }
        while true {
            if let body = try Wire.nextFrame(from: &buffer) { return body }
            buffer.append(try await connection.receive())
        }
    }

    fileprivate static func connect(endpoint: String) async throws -> PTBByteConnection {
        if endpoint.hasPrefix("tcp://") {
            guard let components = URLComponents(string: endpoint),
                  let host = components.host, let port = components.port,
                  (1...65_535).contains(port) else {
                throw MacMultiplayerControllerError.invalidEndpoint
            }
            return try await PTBTCPConnection.connect(host: host, port: UInt16(port))
        }
        guard let url = URL(string: endpoint) else {
            throw MacMultiplayerControllerError.invalidEndpoint
        }
        return try PTBHTTPDuplexClient(endpoint: url)
    }

    fileprivate static func lanAddress() -> String {
        var addresses: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&addresses) == 0, let first = addresses else { return "127.0.0.1" }
        defer { freeifaddrs(addresses) }
        for pointer in sequence(first: first, next: { $0.pointee.ifa_next }) {
            let interface = pointer.pointee
            guard let socketAddress = interface.ifa_addr,
                  socketAddress.pointee.sa_family == UInt8(AF_INET),
                  (interface.ifa_flags & UInt32(IFF_LOOPBACK)) == 0 else { continue }
            var address = socketAddress.pointee
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            if getnameinfo(&address, socklen_t(socketAddress.pointee.sa_len),
                           &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0 {
                return String(decoding: host.prefix { $0 != 0 }
                    .map { UInt8(bitPattern: $0) }, as: UTF8.self)
            }
        }
        return "127.0.0.1"
    }
}

@MainActor
@Observable
final class MacSyncController {
    private enum Mode { case idle, lanPairing, remote, trusted }
    private let store: MultiplayerStore
    private let frameSender = MacMultiplayerFrameSender()
    private var driver: SyncDriver?
    private var connection: PTBByteConnection?
    private var listener: PTBTCPListener?
    private var httpHost: PTBHTTPDuplexHost?
    private var tunnel = PTBCloudflaredManager()
    private var sessionTask: Task<Void, Never>?
    private var expiryTask: Task<Void, Never>?
    private var heartbeatTask: Task<Void, Never>?
    private var lastReceive = ContinuousClock.now
    private var trustedServiceTask: Task<Void, Never>?
    private var autoTask: Task<Void, Never>?
    private var trustedListener: PTBTCPListener?
    private var discovery: PTBLocalDiscovery?
    private var autoLastAttempt: [UUID: Date] = [:]
    private var sessionAllowed: @MainActor () -> Bool = { true }
    private var generation = 0
    private var mode: Mode = .idle
    private var peerSaved = false

    private(set) var status = "Idle"
    private(set) var inviteCode = ""
    private(set) var errorMessage: String?
    private(set) var peerName = ""
    private(set) var preview: SyncPreview?
    private(set) var awaitingApproval = false
    private(set) var selfApproved = false
    private(set) var peerApproved = false
    private(set) var committed = false
    private(set) var reachableTrustedPeers: [PTBDiscoveredPeer] = []
    var autoLocalSync: Bool {
        didSet { UserDefaults.standard.set(autoLocalSync, forKey: "multiplayer.autoLocalSync") }
    }

    init(store: MultiplayerStore) {
        self.store = store
        autoLocalSync = UserDefaults.standard.bool(forKey: "multiplayer.autoLocalSync")
    }

    var isActive: Bool {
        mode != .idle || sessionTask != nil || connection != nil ||
            listener != nil || httpHost != nil
    }

    func configureSessionGuard(_ allowed: @escaping @MainActor () -> Bool) {
        sessionAllowed = allowed
    }

    func startLocalService() {
        guard store.isAvailable, trustedServiceTask == nil else { return }
        trustedServiceTask = Task { [weak self] in await self?.trustedHostLoop() }
        autoTask = Task { [weak self] in await self?.autoSyncLoop() }
    }

    func shutdown() {
        trustedServiceTask?.cancel(); autoTask?.cancel()
        trustedServiceTask = nil; autoTask = nil
        trustedListener?.close(); trustedListener = nil
        discovery?.stop(); discovery = nil
        reset()
    }

    func hostLAN() { startHost(remote: false) }
    func hostInternet() { startHost(remote: true) }

    private func startHost(remote: Bool) {
        guard canStartSession() else { return }
        reset()
        mode = remote ? .remote : .lanPairing
        let token = generation
        sessionTask = Task { [weak self] in
            guard let self, self.generation == token else { return }
            defer { self.finishSessionTask(token: token) }
            do {
                let endpoint: String
                let connection: PTBByteConnection
                if remote {
                    self.status = "Starting local sync service…"
                    let host = try PTBHTTPDuplexHost()
                    self.httpHost = host
                    let port = try await host.start()
                    try self.ensureCurrent(token)
                    self.status = "Starting Cloudflare Quick Tunnel…"
                    endpoint = try await self.tunnel.openBridge(host, port: port).absoluteString
                    try self.ensureCurrent(token)
                    connection = host.connection
                    self.connection = connection
                } else {
                    let listener = try PTBTCPListener()
                    self.listener = listener
                    let port = try await listener.start()
                    try self.ensureCurrent(token)
                    endpoint = "tcp://\(MacTradeController.lanAddress()):\(port)"
                    connection = try await self.prepareHostAndAccept(
                        listener: listener, endpoint: endpoint, token: token)
                    return
                }
                try await self.prepareHost(connection: connection,
                                           endpoint: endpoint, token: token)
            } catch is CancellationError {
            } catch { self.fail(error, token: token) }
        }
    }

    private func prepareHostAndAccept(listener: PTBTCPListener, endpoint: String,
                                      token: Int) async throws -> PTBByteConnection {
        let context = try makeHost(endpoint: endpoint)
        publishInvite(context.code, expiry: context.expiry, token: token)
        status = "Waiting for another device on the LAN"
        let connection = try await listener.accept()
        try ensureCurrent(token)
        self.connection = connection
        inviteCode = ""
        try await acceptAndRun(connection, privateKey: context.privateKey,
                               secret: context.secret, token: token)
        return connection
    }

    private func prepareHost(connection: PTBByteConnection, endpoint: String,
                             token: Int) async throws {
        let context = try makeHost(endpoint: endpoint)
        publishInvite(context.code, expiry: context.expiry, token: token)
        status = "Waiting through encrypted Quick Tunnel"
        try await acceptAndRun(connection, privateKey: context.privateKey,
                               secret: context.secret, token: token)
    }

    func join(code: String) {
        guard canStartSession() else { return }
        reset()
        let token = generation
        status = "Connecting…"
        let pastedCode = code.trimmingCharacters(in: .whitespacesAndNewlines)
        inviteCode = ""
        sessionTask = Task { [weak self] in
            guard let self, self.generation == token else { return }
            defer { self.finishSessionTask(token: token) }
            do {
                let payload = try InviteCode.decode(pastedCode)
                guard payload.kind == .sync else { throw MacMultiplayerControllerError.wrongInviteKind }
                guard !payload.isExpired(), payload.protocolVersion == SyncProtocol.version else {
                    throw InviteCode.InviteError.expired
                }
                guard payload.profileID == self.store.identity.profileID else {
                    throw MacMultiplayerControllerError.profileMismatch
                }
                let connection = try await MacTradeController.connect(endpoint: payload.endpoint)
                try self.ensureCurrent(token)
                self.connection = connection
                self.mode = payload.endpoint.hasPrefix("tcp://") ? .lanPairing : .remote
                self.driver = self.makeDriver(
                    sessionID: payload.sessionID, isHost: false,
                    remote: self.mode == .remote)
                try await self.send(self.driver!.startAsJoiner(
                    hostPublicKey: payload.hostPublicKey, inviteSecret: payload.inviteSecret))
                try self.ensureCurrent(token)
                self.inviteCode = ""
                self.startHeartbeat(token: token)
                try await self.readLoop(connection, token: token)
            } catch is CancellationError {
            } catch { self.fail(error, token: token) }
        }
    }

    func approve() {
        let token = generation
        Task { [weak self] in
            guard let self, self.generation == token, let driver = self.driver,
                  driver.awaitingApproval else { return }
            do {
                let replies = try driver.approve()
                try self.publishAndRecord(driver)
                try await self.send(replies)
                try self.ensureCurrent(token)
                if driver.committed { self.closeAfterCommit(token: token) }
            } catch { self.fail(error, token: token) }
        }
    }

    func cancel() { reset() }

    func syncTrusted(deviceID: UUID) {
        guard canStartSession() else { return }
        guard let peer = reachableTrustedPeers.first(where: { $0.deviceID == deviceID }),
              store.trustedKeys[deviceID] != nil else {
            errorMessage = "That trusted device is not currently reachable on the LAN."
            return
        }
        reset()
        mode = .trusted
        let token = generation
        sessionTask = Task { [weak self] in
            guard let self, self.generation == token else { return }
            defer { self.finishSessionTask(token: token) }
            do {
                let connection = try await PTBTCPConnection.connect(
                    host: peer.host, port: peer.port)
                try self.ensureCurrent(token)
                self.connection = connection
                self.driver = self.makeDriver(
                    sessionID: peer.sessionID, isHost: false, trustedOnly: true)
                self.status = "Authenticated local sync with \(peer.displayName)"
                try await self.send(self.driver!.startAsJoiner(
                    hostPublicKey: peer.hostPublicKey,
                    inviteSecret: peer.sessionNonce))
                try self.ensureCurrent(token)
                self.startHeartbeat(token: token)
                try await self.readLoop(connection, token: token)
                connection.close()
                if self.connection === connection { self.connection = nil }
            } catch is CancellationError {
            } catch { self.fail(error, token: token) }
        }
    }

    private struct HostContext {
        var privateKey: PTBCrypto.EphemeralKeyPair
        var secret: Data
        var expiry: Date
        var code: String
    }

    private func makeHost(endpoint: String) throws -> HostContext {
        let key = PTBCrypto.EphemeralKeyPair()
        let secret = InviteCode.newSecret()
        let sessionID = UUID()
        driver = makeDriver(sessionID: sessionID, isHost: true, remote: mode == .remote)
        let expiry = InviteCode.defaultExpiry()
        let code = try InviteCode.encode(.init(
            kind: .sync, sessionID: sessionID, hostPublicKey: key.publicKeyData,
            inviteSecret: secret, expiresAt: expiry,
            endpoint: endpoint, profileID: store.identity.profileID))
        return HostContext(privateKey: key, secret: secret, expiry: expiry, code: code)
    }

    private func makeDriver(sessionID: UUID, isHost: Bool,
                            remote: Bool = false, trustedOnly: Bool = false) -> SyncDriver {
        SyncDriver(
            sessionID: sessionID, isHost: isHost,
            profileID: store.identity.profileID, deviceID: store.identity.deviceID,
            displayName: store.displayName, platform: .macOS,
            ledger: store.ledger, identityKey: store.identityKey,
            trustedPeers: remote ? [:] : store.trustedKeys,
            requireTrustedPeer: trustedOnly, requireConfirmation: true,
            autoApproveTrivial: trustedOnly,
            persistJournal: { [weak store = store] journal in try store?.setPendingSyncJournal(journal) },
            applyProjection: { [weak store = store] state, ledger in
                try store?.applyReconciled(state, mergedLedger: ledger)
            })
    }

    private func acceptAndRun(_ connection: PTBByteConnection,
                              privateKey: PTBCrypto.EphemeralKeyPair,
                              secret: Data, token: Int) async throws {
        var buffer = Data()
        let hello = try await MacTradeController.nextBody(connection, buffer: &buffer)
        try ensureCurrent(token)
        inviteCode = ""
        try driver?.acceptClientHello(frameBody: hello,
                                      hostPrivateKey: privateKey, inviteSecret: secret)
        startHeartbeat(token: token)
        try await readLoop(connection, initialBuffer: buffer, token: token)
    }

    private func startHeartbeat(token: Int) {
        heartbeatTask?.cancel()
        lastReceive = .now
        heartbeatTask = Task { [weak self] in
            while let self, self.generation == token, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(Wire.pingInterval))
                guard self.generation == token, !Task.isCancelled,
                      let driver = self.driver else { return }
                if self.lastReceive.duration(to: .now) >= .seconds(Wire.timeout) {
                    self.stopWithMessage("The connection timed out. Start a new session.", token: token)
                    return
                }
                do { try await self.send(driver.keepalive()) }
                catch {
                    self.fail(error, token: token)
                    return
                }
            }
        }
    }

    private func publishInvite(_ code: String, expiry: Date, token: Int) {
        inviteCode = code
        expiryTask = Task { [weak self] in
            while let self, self.generation == token, !self.inviteCode.isEmpty {
                if self.httpHost != nil && !self.tunnel.isRunning {
                    self.stopWithMessage("cloudflared stopped unexpectedly.", token: token)
                    return
                }
                if Date() >= expiry {
                    self.stopWithMessage("The one-time sync code expired.", token: token)
                    return
                }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func readLoop(_ connection: PTBByteConnection, initialBuffer: Data = Data(),
                          token: Int) async throws {
        var buffer = initialBuffer
        while generation == token {
            while let body = try Wire.nextFrame(from: &buffer) {
                try ensureCurrent(token)
                lastReceive = .now
                guard let driver else { throw MacMultiplayerControllerError.noSession }
                let replies = try driver.handle(frameBody: body)
                try publishAndRecord(driver)
                try await send(replies)
                try ensureCurrent(token)
                if driver.committed {
                    closeAfterCommit(token: token)
                    return
                }
            }
            buffer.append(try await connection.receive())
        }
    }

    private func publishAndRecord(_ driver: SyncDriver) throws {
        syncPublished()
        guard driver.committed else { return }
        status = "Sync committed"
        try recordPeerAfterCommit(driver)
    }

    private func closeAfterCommit(token: Int) {
        guard generation == token else { return }
        guard let host = httpHost else {
            connection?.close()
            return
        }
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(2))
            guard let self, self.generation == token, self.httpHost === host else { return }
            self.tunnel.stop()
            host.close()
            self.httpHost = nil
            self.connection?.close()
            self.connection = nil
        }
    }

    private func trustedHostLoop() async {
        while !Task.isCancelled {
            do {
                let listener = try PTBTCPListener()
                trustedListener = listener
                let port = try await listener.start()
                try Task.checkCancellation()
                let context = (
                    sessionID: UUID(), key: PTBCrypto.EphemeralKeyPair(),
                    nonce: PTBCrypto.randomBytes(PTBCrypto.keyBytes))
                if let discovery {
                    discovery.update(port: port, sessionID: context.sessionID,
                                     hostPublicKey: context.key.publicKeyData,
                                     sessionNonce: context.nonce)
                } else {
                    let service = PTBLocalDiscovery(
                        deviceID: store.identity.deviceID,
                        displayName: { [weak store = store] in store?.displayName ?? "Trainer" },
                        platform: .macOS, profileID: store.identity.profileID,
                        port: port, sessionID: context.sessionID,
                        hostPublicKey: context.key.publicKeyData,
                        sessionNonce: context.nonce)
                    discovery = service
                    _ = service.start()
                }
                let accepted = try await listener.accept()
                if Task.isCancelled { accepted.close(); return }
                trustedListener = nil
                guard sessionAllowed(), !isActive else {
                    accepted.close()
                    continue
                }
                generation += 1
                let token = generation
                mode = .trusted; peerSaved = false
                peerName = ""; preview = nil; errorMessage = nil
                awaitingApproval = false; selfApproved = false; peerApproved = false; committed = false
                connection = accepted
                driver = makeDriver(sessionID: context.sessionID, isHost: true,
                                    trustedOnly: true)
                status = "Authenticating trusted local device"
                do {
                    try await acceptAndRun(accepted, privateKey: context.key,
                                           secret: context.nonce, token: token)
                } catch {
                    fail(error, token: token)
                }
                accepted.close()
                finishSessionTask(token: token)
            } catch is CancellationError {
                return
            } catch PTBTransportError.closed {
                if Task.isCancelled { return }
            } catch {
                if !Task.isCancelled { AppLog.write("trusted LAN service: \(error)") }
            }
        }
    }

    private func autoSyncLoop() async {
        while !Task.isCancelled {
            reachableTrustedPeers = discovery?.visible(
                trustedDeviceIDs: Set(store.trustedKeys.keys)) ?? []
            if autoLocalSync, sessionAllowed(), mode == .idle,
               connection == nil, sessionTask == nil {
                let now = Date()
                if let peer = reachableTrustedPeers.first(where: {
                    store.identity.deviceID.ptbString < $0.deviceID.ptbString &&
                    now.timeIntervalSince(autoLastAttempt[$0.deviceID] ?? .distantPast) >= 300
                }) {
                    autoLastAttempt[peer.deviceID] = now
                    syncTrusted(deviceID: peer.deviceID)
                }
            }
            try? await Task.sleep(for: .seconds(10))
        }
    }

    private func send(_ frames: [Data]) async throws {
        guard let connection else { throw MacMultiplayerControllerError.noConnection }
        try await frameSender.send(frames, to: connection)
    }

    private func syncPublished() {
        guard let driver else { return }
        peerName = driver.session.peerDisplayName
        preview = driver.preview
        awaitingApproval = driver.awaitingApproval
        selfApproved = driver.session.selfReady
        peerApproved = driver.session.peerReady
        committed = driver.committed
        if let last = driver.lastError { errorMessage = last }
        if awaitingApproval { status = "Review and approve the sync preview" }
        else if selfApproved && !committed { status = "Waiting for the other device to approve" }
        else if !committed { status = "Connected; reconciling" }
    }

    private func recordPeerAfterCommit(_ driver: SyncDriver) throws {
        guard !peerSaved, let peerID = driver.session.peerDeviceID else { return }
        switch mode {
        case .lanPairing:
            guard let key = driver.peerIdentityPublicKeyHex,
                  let platform = PortablePlatform(rawValue: driver.session.peerPlatform) else {
                throw MacMultiplayerControllerError.missingPeerIdentity
            }
            try store.rememberLANPeer(
                deviceID: peerID, displayName: driver.session.peerDisplayName,
                platform: platform, publicKeyHex: key)
        case .trusted:
            try store.recordTrustedSync(deviceID: peerID)
        case .remote, .idle:
            break
        }
        peerSaved = true
    }

    private func finishSessionTask(token: Int) {
        guard generation == token else { return }
        sessionTask = nil
        expiryTask?.cancel(); expiryTask = nil
        listener?.close(); listener = nil
        heartbeatTask?.cancel(); heartbeatTask = nil
        mode = .idle
        if httpHost == nil {
            connection?.close()
            connection = nil
        }
    }

    private func ensureCurrent(_ token: Int) throws {
        guard generation == token, !Task.isCancelled else { throw CancellationError() }
    }

    private func canStartSession() -> Bool {
        guard store.isAvailable else {
            errorMessage = store.errorMessage
            return false
        }
        guard sessionAllowed() else {
            errorMessage = "Finish or cancel the current trade first."
            return false
        }
        return true
    }

    private func reset() {
        if let driver, driver.journal != nil, !driver.committed,
           !(driver.session.selfReady && driver.session.peerReady) {
            try? store.setPendingSyncJournal(nil)
        }
        generation += 1; sessionTask?.cancel(); expiryTask?.cancel(); heartbeatTask?.cancel()
        sessionTask = nil; expiryTask = nil; heartbeatTask = nil
        connection?.close(); listener?.close(); httpHost?.close(); tunnel.stop()
        connection = nil; listener = nil; httpHost = nil; driver = nil
        status = "Idle"; inviteCode = ""
        errorMessage = nil; peerName = ""; preview = nil
        awaitingApproval = false; selfApproved = false; peerApproved = false
        committed = false
        mode = .idle; peerSaved = false
    }

    private func fail(_ error: Error, token: Int) {
        guard generation == token else { return }
        if committed {
            // Closing the peer after writing our last ACK is normal. A local
            // projection can no longer be rolled back at this point.
            if !peerSaved { errorMessage = sessionErrorMessage(error) }
            closeAfterCommit(token: token)
            return
        }
        stopWithMessage(sessionErrorMessage(error), token: token)
    }

    private func stopWithMessage(_ message: String, token: Int) {
        guard generation == token else { return }
        reset()
        status = "Failed"
        errorMessage = message
    }
}

private func sessionErrorMessage(_ error: Error) -> String {
    switch error {
    case let TradeProtocol.ProtocolError.peerRejected(reason),
         let SyncProtocol.SyncError.malformed(reason),
         let Wire.WireError.malformed(reason),
         let PTBTransportError.connectionFailed(reason):
        return reason
    case PTBCloudflaredManager.ManagerError.urlTimeout,
         PTBCloudflaredManager.ManagerError.launchFailed:
        return "The public connection is not ready. Generate a new code."
    case PTBTransportError.closed:
        return "The other device disconnected. Start a new session to reconnect."
    case InviteCode.InviteError.expired:
        return "The code has expired. Ask the host for a new code."
    case is InviteCode.InviteError:
        return "Invalid invitation. Paste the complete one-time code."
    case SyncProtocol.SyncError.identityUnproven:
        return "This device could not prove its identity. Pair again with a LAN code."
    case SyncProtocol.SyncError.stateHashMismatch:
        return "The devices calculated different results. No changes were applied."
    default: return error.localizedDescription
    }
}

enum MacMultiplayerControllerError: LocalizedError {
    case wrongInviteKind
    case invalidEndpoint
    case invalidTokenOffer
    case invalidItemOffer
    case itemTradeUnsupported
    case noConnection
    case noSession
    case profileMismatch
    case missingPeerIdentity

    var errorDescription: String? {
        switch self {
        case .wrongInviteKind: return "That code is for a different PokeTokenBar action."
        case .invalidEndpoint: return "The invite contains an invalid endpoint."
        case .invalidTokenOffer: return "The game-token offer exceeds the available wallet."
        case .invalidItemOffer: return "The item offer exceeds your available inventory."
        case .itemTradeUnsupported: return "The other trainer needs a newer build to trade items."
        case .noConnection: return "No trainer or device is connected."
        case .noSession: return "The encrypted session is no longer available."
        case .profileMismatch: return "These are different game saves. Open Transfer and import the save you want to keep on the other device before pairing sync."
        case .missingPeerIdentity: return "The paired device did not provide a valid identity key."
        }
    }
}
