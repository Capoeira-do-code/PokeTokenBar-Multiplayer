import Foundation
import PokeTokenBarKit

/// Runs a whole synchronisation between the Swift implementation and the Python
/// one, over a real TCP socket, on the specification's hardest scenario.
///
/// The ledger the Python host brings contains a committed trade that the Swift
/// side has never seen, for a Pokemon the Swift side still believes it owns and
/// has since trained. Getting the same answer on both machines requires the two
/// implementations to agree about ownership, about which progression counts as
/// recoverable, about Pokedex history surviving a trade, and about the exact
/// canonical bytes of the resulting state.
///
/// If any of that diverges the state hashes differ and neither side commits —
/// which is the designed failure mode, and exactly what this check asserts is
/// *not* happening.
enum CrossSyncChecks {
    static let profileID = UUID(uuidString: "aaaaaaaa-0000-4000-8000-000000000001")!
    static let macDeviceID = UUID(uuidString: "11111111-0000-4000-8000-000000000001")!
    static let winDeviceID = UUID(uuidString: "22222222-0000-4000-8000-000000000002")!
    static let sessionID = UUID(uuidString: "0f8fad5b-d9cb-469f-a165-70867728950e")!
    static let dragoniteID = UUID(uuidString: "aaaaaaaa-0000-4000-8000-00000000d001")!
    static let t0: Int64 = 1_750_000_000_000

    /// The Mac's own ledger: the shared history, plus training it did offline on
    /// a Pokemon that had already been traded away by the other device.
    static func buildMacLedger() throws -> EventLedger {
        var ledger = EventLedger()
        var clock = t0

        func add(_ device: UUID, _ type: SyncEventType, _ payload: CanonicalValue) throws {
            clock += 60_000
            _ = try ledger.append(profileID: profileID, deviceID: device,
                                  timestampMs: clock, type: type, payload: payload)
        }

        let dragonite = TradePokemon(
            id: dragoniteID, baseSpeciesID: 147, currentSpeciesID: 149, finalSpeciesID: 149,
            evolutionPath: [147, 148, 149], plannedPath: [147, 148, 149], stageIndex: 2,
            isShiny: true, nature: "adamant", rarity: .rare, caughtAtMs: t0,
            originalTrainerID: profileID, originalPlatform: .macOS, graduated: false)
        try add(macDeviceID, .pokemonHatched, EventPayload.pokemonHatched(dragonite))
        try add(macDeviceID, .usageAccrued, EventPayload.usageAccrued(
            (0..<2).map { UsageContribution.claude(messageID: "pre-m\($0)",
                                                   requestID: "pre-r\($0)",
                                                   amount: 50_000_000) },
            provider: "claude"))
        // The training that happened after the trade the Mac never saw.
        try add(macDeviceID, .pokemonProgressed, EventPayload.pokemonProgressed(
            pokemonID: dragoniteID, amount: 200_000_000,
            stageIndexAfter: 2, stageProgressPpmAfter: 430_000))
        return ledger
    }

    static func run(_ check: Check) throws {
        check.section("cross-language sync — Swift joins a Python host over TCP")

        guard let python = ProcessInfo.processInfo.environment["PTB_PYTHON"] else {
            check.expect("PTB_PYTHON is set so the cross-language sync can run", false,
                         "set PTB_PYTHON to the Python interpreter with `cryptography` installed")
            return
        }
        let script = Repo.root.deletingLastPathComponent()
            .appendingPathComponent("win/tools/sync_host.py")
        guard FileManager.default.fileExists(atPath: script.path) else {
            check.expect("the Windows app is in the monorepo", false, script.path)
            return
        }

        let hostLog = FileManager.default.temporaryDirectory
            .appendingPathComponent("ptb-sync-host-\(UUID().uuidString).log")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [script.path]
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
            check.expect("the Python host announced a sync code", false,
                         String(decoding: stderr.fileHandleForReading.availableData, as: UTF8.self))
            return
        }

        let invitePayload = try InviteCode.decode(code)
        check.equal("the code is a sync invite", invitePayload.kind, .sync)
        check.equal("the sync invite carries the profile", invitePayload.profileID, profileID)
        check.expect("the code does not leak the endpoint as readable text",
                     !code.lowercased().contains("127.0.0.1"))

        let port = UInt16(invitePayload.endpoint
            .replacingOccurrences(of: "tcp://127.0.0.1:", with: "")) ?? 0
        guard let socket = TCPClient(host: "127.0.0.1", port: port) else {
            check.expect("connected to the Python host", false, "port \(port)")
            return
        }
        defer { socket.close() }

        let driver = SyncDriver(sessionID: sessionID, isHost: false, profileID: profileID,
                                deviceID: macDeviceID, displayName: "MacBook",
                                platform: .macOS, ledger: try buildMacLedger(),
                                clock: { t0 })

        for frame in try driver.startAsJoiner(hostPublicKey: invitePayload.hostPublicKey,
                                              inviteSecret: invitePayload.inviteSecret) {
            try socket.write(frame)
        }

        var buffer = Data()
        let deadline = Date().addingTimeInterval(25)
        while Date() < deadline, !driver.committed {
            guard let chunk = socket.read(timeout: 5), !chunk.isEmpty else { break }
            buffer.append(chunk)
            while let body = try Wire.nextFrame(from: &buffer) {
                for reply in try driver.handle(frameBody: body) {
                    try socket.write(reply, afterCommit: driver.committed)
                }
            }
        }

        guard driver.committed, let merged = driver.mergedState else {
            process.waitUntilExit()
            let hostSaid = (try? String(contentsOf: hostLog, encoding: .utf8))
                ?? reader.nextJSONLine(timeout: 5).map { CanonicalJSON.encodeToString($0) }
                ?? "no detail"
            check.expect("the sync committed on the Swift side", false,
                         "state \(driver.session.state), error \(driver.lastError ?? "none"); host: \(hostSaid)")
            return
        }
        check.expect("the sync committed on the Swift side", true)

        // The scenario's required outcome, from the Swift side.
        check.expect("the traded Pokemon was removed here too",
                     merged.collection[dragoniteID] == nil)
        check.expect("its Pokedex entries survived the trade", merged.dex[149] != nil)
        check.equal("the stale training became recovery XP",
                    merged.pendingRecoveryXP, 200_000_000)
        check.equal("legitimate coding usage was kept", merged.wallet.earned, 100_000_000)
        check.expect("the wallet is not negative", merged.wallet.spendable >= 0)
        check.equal("no invariant was violated", merged.violatedInvariants().map(\.rawValue), [])

        if let preview = driver.preview {
            check.expect("the preview flags this as needing confirmation", !preview.isTrivial)
            check.equal("the preview counts the removed Pokemon", preview.pokemonRemoved, 1)
            check.equal("the preview reports the recovery", preview.recoveryXP, 200_000_000)
            check.expect("the preview names the reconciliation reasons",
                         Set(preview.notes.map(\.kind)).isSuperset(of:
                            [.pokemonTradedElsewhere, .progressionRecovered]))
        } else {
            check.expect("a preview was produced", false)
        }

        // And the Python side must have derived byte-identical state.
        guard let committed = reader.nextJSONLine(timeout: 20) else {
            check.expect("the Python host reported its result", false)
            return
        }
        check.equal("Python also committed", committed.str("event"), "committed")
        check.equal("both sides derived the same state hash",
                    merged.stateHash, committed.str("stateHash"))
        check.equal("both sides hold the same collection",
                    merged.collection.keys.map(\.ptbString).sorted(),
                    committed.list("collectionIds").compactMap(\.stringValue).sorted())
        check.equal("both sides hold the same Pokedex",
                    merged.dex.keys.sorted(), committed.intList("dexSpeciesIds").sorted())
        check.equal("both sides agree on earned usage",
                    merged.wallet.earned, committed.int("walletEarned"))
        check.equal("both sides agree on the recovery credit",
                    merged.pendingRecoveryXP, committed.int("pendingRecoveryXp"))
        check.equal("both sides reached the same reconciliation conclusions",
                    Set(merged.notes.map(\.kind.rawValue)).sorted(),
                    Set(committed.list("noteKinds").compactMap(\.stringValue)).sorted())
        check.equal("Python reports no violated invariants",
                    committed.list("violatedInvariants").compactMap(\.stringValue), [])
        check.equal("both sides ended up with the same event count",
                    driver.ledger.events.count, committed.int("eventCount"))

        // Watermarks moved forward on both sides, so a second sync is cheap.
        check.expect("the Swift side advanced its watermark for the Windows device",
                     driver.ledger.watermarks[winDeviceID] >= 1,
                     "got \(driver.ledger.watermarks[winDeviceID])")

        process.waitUntilExit()
    }
}
