import Foundation
import PokeTokenBarKit

/// Runs a whole trade between the Swift implementation and the Python one, over
/// a real TCP socket.
///
/// This is the check that the two are actually interoperable rather than merely
/// consistent with the same fixtures. Everything has to line up at once: the
/// plaintext handshake framing, the X25519 exchange, the HKDF salt and info
/// strings, ChaCha20-Poly1305 with a counter-derived nonce, the canonical JSON
/// of every payload, the symmetric proposal hash, and the commit certificate
/// built from two independently generated nonces.
///
/// Skipped with a clear message when `PTB_PYTHON` is not set, so the suite still
/// runs on a machine without the Python environment.
enum CrossTradeChecks {
    static let joinerTrainer = UUID(uuidString: "11111111-0000-4000-8000-00000000000a")!
    static let sessionID = UUID(uuidString: "7c9e6679-7425-40de-944b-e07fc1f90ae7")!

    static var dragonite: TradePokemon {
        TradePokemon(id: UUID(uuidString: "aaaaaaaa-0000-4000-8000-0000000000d1")!,
                     baseSpeciesID: 147, currentSpeciesID: 149, finalSpeciesID: 149,
                     evolutionPath: [147, 148, 149], plannedPath: [147, 148, 149],
                     stageIndex: 2, isShiny: true, nature: "adamant", rarity: .rare,
                     caughtAtMs: 1_750_000_000_000, originalTrainerID: joinerTrainer,
                     originalPlatform: .macOS, graduated: true)
    }

    static func run(_ check: Check) throws {
        check.section("cross-language trade — Swift joins a Python host over TCP")

        guard let python = ProcessInfo.processInfo.environment["PTB_PYTHON"] else {
            check.expect("PTB_PYTHON is set so the cross-language trade can run", false,
                         "set PTB_PYTHON to the Python interpreter with `cryptography` installed")
            return
        }
        let script = Repo.root.deletingLastPathComponent()
            .appendingPathComponent("win/tools/trade_host.py")
        guard FileManager.default.fileExists(atPath: script.path) else {
            check.expect("the Windows app is in the monorepo", false, script.path)
            return
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [script.path, "--offer-tokens", "50000000"]
        // Reading the child's stderr from here races with the child flushing
        // it, so failures are written to a file instead.
        let hostLog = FileManager.default.temporaryDirectory
            .appendingPathComponent("ptb-trade-host-\(UUID().uuidString).log")
        var environment = ProcessInfo.processInfo.environment
        environment["PTB_HOST_LOG"] = hostLog.path
        process.environment = environment
        let stdout = Pipe()
        let stderr = Pipe()
        process.standardOutput = stdout
        process.standardError = stderr
        try process.run()
        defer { if process.isRunning { process.terminate() } }

        let reader = LineReader(handle: stdout.fileHandleForReading)
        guard let listening = reader.nextJSONLine(timeout: 20),
              let code = listening["code"]?.stringValue else {
            let errText = String(decoding: stderr.fileHandleForReading.availableData, as: UTF8.self)
            check.expect("the Python host announced an invite code", false, errText)
            return
        }

        // The invite is opaque: the endpoint has to be decoded out of it, which
        // is exactly what the real joiner does.
        let invitePayload = try InviteCode.decode(code)
        check.equal("invite session matches", invitePayload.sessionID, sessionID)
        check.expect("invite has not expired", !invitePayload.isExpired())
        check.expect("invite endpoint is loopback",
                     invitePayload.endpoint.hasPrefix("tcp://127.0.0.1:"),
                     invitePayload.endpoint)

        let port = UInt16(invitePayload.endpoint
            .replacingOccurrences(of: "tcp://127.0.0.1:", with: "")) ?? 0
        guard let socket = TCPClient(host: "127.0.0.1", port: port) else {
            check.expect("connected to the Python host", false, "port \(port)")
            return
        }
        defer { socket.close() }

        var ledger = TradeLedger()
        let driver = TradeDriver(
            sessionID: sessionID, isHost: false, trainerID: joinerTrainer,
            displayName: "MacBook", platform: .macOS, ledger: ledger,
            ownedPokemon: [dragonite.id: dragonite], walletSpendable: 900_000_000,
            ownedItems: PortableInventory(mint: 2))

        for frame in try driver.startAsJoiner(hostPublicKey: invitePayload.hostPublicKey,
                                              inviteSecret: invitePayload.inviteSecret) {
            try socket.write(frame)
        }

        let trace = ProcessInfo.processInfo.environment["PTB_TRACE"] != nil
        func peekType(_ body: Data) -> String {
            ((try? CanonicalJSON.parse(body))?["type"]?.stringValue) ?? "?"
        }
        var buffer = Data()
        var offered = false
        let deadline = Date().addingTimeInterval(25)

        /// Take whatever step the current state allows.
        ///
        /// Driven by the session's own flags rather than local booleans, so a
        /// lock cleared by a late offer change is simply re-taken — which is
        /// what a person looking at the screen would do, and what stops the two
        /// sides racing to lock against different versions of the proposal.
        func advance() throws {
            if !offered, !driver.peerCollection.isEmpty {
                for frame in try driver.setOffer(
                    pokemon: [dragonite.id], tokens: 0,
                    items: PortableInventory(mint: 1)) {
                    try socket.write(frame)
                }
                offered = true
            }
            // Both offers have to be on the table before locking; locking
            // earlier pins a proposal the peer has not seen.
            if offered, driver.peerOfferSeen, !driver.session.selfLocked {
                for frame in try driver.lock() { try socket.write(frame) }
            }
            if driver.session.bothLocked, !driver.session.selfConfirmed {
                for frame in try driver.confirm() { try socket.write(frame) }
            }
        }

        while Date() < deadline, driver.applied == nil {
            guard let chunk = socket.read(timeout: 5), !chunk.isEmpty else { break }
            buffer.append(chunk)
            while let body = try Wire.nextFrame(from: &buffer) {
                if trace {
                    FileHandle.standardError.write(Data("[swift] in  \(peekType(body))\n".utf8))
                }
                for reply in try driver.handle(frameBody: body) {
                    try socket.write(reply, afterCommit: driver.applied != nil)
                }
                try advance()
                if trace {
                    FileHandle.standardError.write(Data("[swift]     state=\(driver.session.state) peerColl=\(driver.peerCollection.count) peerOfferSeen=\(driver.peerOfferSeen) selfLocked=\(driver.session.selfLocked) peerLocked=\(driver.session.peerLocked) selfConf=\(driver.session.selfConfirmed) peerConf=\(driver.session.peerConfirmed)\n".utf8))
                }
            }
        }

        ledger = driver.ledger
        guard let applied = driver.applied else {
            // The host reports failures as JSON events on stdout, because a
            // traceback that only reaches stderr is a dead end from over here.
            process.waitUntilExit()
            let hostSaid = (try? String(contentsOf: hostLog, encoding: .utf8))
                ?? reader.nextJSONLine(timeout: 5).map { CanonicalJSON.encodeToString($0) }
                ?? String(decoding: stderr.fileHandleForReading.availableData, as: UTF8.self)
            check.expect("the trade committed on the Swift side", false,
                         "state \(driver.session.state), error \(driver.lastError ?? "none"); host: \(hostSaid)")
            return
        }

        check.expect("the trade committed on the Swift side", true)
        check.equal("Swift gave up its Dragonite", applied.removedPokemon, [dragonite.id])
        check.equal("Swift received the Python host's Gengar",
                    applied.receivedPokemon.map(\.id.ptbString),
                    ["bbbbbbbb-0000-4000-8000-00000000e001"])
        check.equal("Swift received the offered tokens", applied.tokensReceived, 50_000_000)
        check.equal("Swift sent no tokens", applied.tokensSent, 0)
        check.equal("Swift sent its offered Mint", applied.itemsSent,
                    PortableInventory(mint: 1))
        check.equal("Swift received the offered items", applied.itemsReceived,
                    PortableInventory(rareCandy: 2, shinyCharm: 1))

        // The Very Rare grade Windows has and macOS does not must survive the
        // wire intact rather than arriving as Rare.
        check.equal("the Very Rare grade crossed the wire unchanged",
                    applied.receivedPokemon.first?.rarity, .veryRare)

        // And the Python side's own view has to agree, field for field.
        guard let committed = reader.nextJSONLine(timeout: 20) else {
            check.expect("the Python host reported its result", false)
            return
        }
        check.equal("Python also committed", committed.str("event"), "committed")
        check.equal("both sides derived the same proposal hash",
                    applied.proposalHash, committed.str("proposalHash"))
        check.equal("both sides derived the same commit certificate",
                    applied.certificateHex, committed.str("certificate"))
        check.equal("Python gave up the Gengar Swift received",
                    committed.list("removedPokemon").compactMap(\.stringValue),
                    applied.receivedPokemon.map(\.id.ptbString))
        check.equal("Python received the Dragonite Swift gave up",
                    committed.list("receivedPokemon").compactMap(\.stringValue),
                    applied.removedPokemon.map(\.ptbString))
        check.equal("token flows agree", committed.int("tokensSent"), applied.tokensReceived)
        check.equal("Python sent the Rare Candy Swift received",
                    committed["itemsSent"]?.int("rareCandy") ?? -1,
                    applied.itemsReceived.rareCandy)
        check.equal("Python sent the Shiny Charm Swift received",
                    committed["itemsSent"]?.int("shinyCharm") ?? -1,
                    applied.itemsReceived.shinyCharm)
        check.equal("Python received the Mint Swift sent",
                    committed["itemsReceived"]?.int("mint") ?? -1,
                    applied.itemsSent.mint)

        // No Pokemon gained or lost an owner across the two machines.
        let swiftAfter = Set(["aaaaaaaa-0000-4000-8000-0000000000d1"])
            .subtracting(applied.removedPokemon.map(\.ptbString))
            .union(applied.receivedPokemon.map(\.id.ptbString))
        let pythonAfter = Set(["bbbbbbbb-0000-4000-8000-00000000e001"])
            .subtracting(committed.list("removedPokemon").compactMap(\.stringValue))
            .union(committed.list("receivedPokemon").compactMap(\.stringValue))
        check.expect("no Pokemon ended up with two owners",
                     swiftAfter.intersection(pythonAfter).isEmpty)
        check.equal("no Pokemon was lost", swiftAfter.union(pythonAfter).sorted(),
                    ["aaaaaaaa-0000-4000-8000-0000000000d1",
                     "bbbbbbbb-0000-4000-8000-00000000e001"])

        process.waitUntilExit()
    }
}

/// Reads newline-delimited JSON from a pipe with a deadline.
final class LineReader {
    private let handle: FileHandle
    private var buffer = Data()

    init(handle: FileHandle) { self.handle = handle }

    func nextJSONLine(timeout: TimeInterval) -> CanonicalValue? {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if let newline = buffer.firstIndex(of: 0x0A) {
                let line = Data(buffer[buffer.startIndex..<newline])
                buffer = Data(buffer[buffer.index(after: newline)...])
                if let value = try? CanonicalJSON.parse(line) { return value }
                continue
            }
            let chunk = handle.availableData
            if chunk.isEmpty { Thread.sleep(forTimeInterval: 0.05) } else { buffer.append(chunk) }
        }
        return nil
    }
}

/// A minimal blocking TCP client.
///
/// `Network.framework` would be the idiomatic choice, but it is callback-driven
/// and this check wants a straight line; POSIX sockets keep the test readable.
final class TCPClient {
    private let fd: Int32

    init?(host: String, port: UInt16) {
        fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return nil }
        // A host can close once it has committed. Return EPIPE on a late
        // acknowledgement instead of terminating the whole test process.
        var noSignal: Int32 = 1
        guard setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal,
                         socklen_t(MemoryLayout<Int32>.size)) == 0 else {
            Darwin.close(fd)
            return nil
        }
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = port.bigEndian
        address.sin_addr.s_addr = inet_addr(host)
        let result = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard result == 0 else { Darwin.close(fd); return nil }
    }

    func write(_ data: Data, afterCommit: Bool = false) throws {
        try data.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            var sent = 0
            while sent < data.count {
                let n = send(fd, base.advanced(by: sent), data.count - sent, 0)
                guard n > 0 else {
                    let code = n == 0 ? EPIPE : errno
                    if code == EINTR { continue }
                    // We still require the peer's independent commit result
                    // and compare both projections below the protocol layer.
                    if afterCommit && (code == EPIPE || code == ECONNRESET) { return }
                    throw POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO)
                }
                sent += n
            }
        }
    }

    func read(timeout: TimeInterval) -> Data? {
        var tv = timeval(tv_sec: Int(timeout), tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        var scratch = [UInt8](repeating: 0, count: 65536)
        let n = recv(fd, &scratch, scratch.count, 0)
        guard n > 0 else { return n == 0 ? Data() : nil }
        return Data(scratch.prefix(n))
    }

    func close() { Darwin.close(fd) }
}
