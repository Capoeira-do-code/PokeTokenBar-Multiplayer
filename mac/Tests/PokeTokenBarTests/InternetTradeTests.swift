import Foundation
import XCTest
import PokeTokenBarKit
@testable import PokeTokenBar

/// Explicit live gate. Never opens a tunnel during the regular test suite.
@MainActor
final class InternetTradeTests: XCTestCase {
    enum Failure: Error { case startup, connection, offer, ready, commit, peer, invalidCode }

    func testLiveTrade() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let role = env["PTB_INTERNET_TEST"], ["mac", "desktop", "loopback"].contains(role),
              let python = env["PTB_PYTHON"], let script = env["PTB_PEER_SCRIPT"],
              let state = env["PTB_STATE_DIR"] else {
            throw XCTSkip("Use scripts/test-internet.sh to test an actual public tunnel.")
        }
        let directory = URL(fileURLWithPath: state, isDirectory: true).standardizedFileURL
        guard directory.lastPathComponent.hasPrefix("ptb-internet."),
              try FileManager.default.contentsOfDirectory(atPath: directory.path).isEmpty,
              CompanionStore.defaultURL().deletingLastPathComponent().standardizedFileURL == directory
        else { return XCTFail("Refusing to use a real save.") }

        var save = CompanionState()
        save.usedSinceInstall = 100
        let preferences = try XCTUnwrap(UserDefaults(suiteName: "ptb-test-" + UUID().uuidString))
        save.usedSinceInstall += 2 * Mint.price
        save.eggPrayers = PrayerRecord(count: 4)
        try JSONEncoder().encode(save).write(to: CompanionStore.defaultURL())
        let companion = CompanionStore(defaults: preferences)
        let usage = UsageStore(providers: [], autoRefresh: false)
        let store = MultiplayerStore(companion: companion, usage: usage)
        let purchases = store.ledger.events(ofType: .shopPurchased).count
        XCTAssertFalse(store.buy(.mint, count: 3))
        XCTAssertTrue(store.buy(.mint, count: 2))
        XCTAssertEqual(store.ledger.events(ofType: .shopPurchased).count, purchases + 2)
        XCTAssertEqual(try store.spendableTokens(), 100)
        let trade = MacTradeController(store: store)
        let peer = Process()
        let input = Pipe(), output = Pipe()
        peer.executableURL = URL(fileURLWithPath: python)
        peer.arguments = [script, role, PTBCloudflaredManager.managedExecutableURL.path]
        peer.standardOutput = output
        peer.standardInput = input
        defer {
            try? input.fileHandleForWriting.close()
            if peer.isRunning { peer.terminate() }
            trade.cancel()
        }

        func wait(_ phase: Failure, until condition: () -> Bool) async throws {
            let deadline = ContinuousClock.now.advanced(by: .seconds(phase == .startup ? 180 : 90))
            while !condition() {
                if trade.errorMessage != nil || ContinuousClock.now > deadline ||
                    (phase != .startup && !peer.isRunning && peer.terminationStatus != 0) {
                    throw phase
                }
                try await Task.sleep(for: .milliseconds(50))
            }
        }

        if role == "mac" {
            trade.hostInternet()
            try await wait(.startup) { !trade.inviteCode.isEmpty }
            guard try InviteCode.decode(trade.inviteCode).endpoint.hasPrefix("https://") else {
                throw Failure.invalidCode
            }
            try peer.run()
            try input.fileHandleForWriting.write(contentsOf: Data((trade.inviteCode + "\n").utf8))
        } else {
            try peer.run()
            let data = await Task.detached { output.fileHandleForReading.availableData }.value
            let code = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            let expected = role == "loopback" ? "http://127.0.0.1:" : "https://"
            guard let invitation = try? InviteCode.decode(code),
                  invitation.endpoint.hasPrefix(expected) else { throw Failure.invalidCode }
            trade.join(code: code)
        }
        print("\(role) invitation handed directly to peer")
        try await wait(.connection) { !trade.peerName.isEmpty && trade.peerSupportsItems }
        XCTAssertTrue(trade.inviteCode.isEmpty)
        trade.updateOffer(pokemon: [], tokens: 25, items: PortableInventory(mint: 1))
        try await wait(.offer) {
            trade.selfOffer.tokens == 25 && trade.peerOffer.tokens == 10 && trade.peerOffer.items.rareCandy == 1
        }
        trade.lockOffer()
        try await wait(.ready) { trade.peerLocked && trade.selfLocked }
        trade.confirm()
        try await wait(.commit) { trade.committed && !trade.isActive }
        try await wait(.peer) { !peer.isRunning }
        XCTAssertEqual(peer.terminationStatus, 0)
        let result = output.fileHandleForReading.readDataToEndOfFile()
        let remoteID = String(decoding: result, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        XCTAssertEqual(store.tradeHistory.count, 1)
        XCTAssertTrue(UUID(uuidString: remoteID) == store.tradeHistory.first?.tradeID && !remoteID.isEmpty)
        XCTAssertEqual(try store.spendableTokens(), 85)
        XCTAssertEqual(companion.state.eggPrayers?.count, 4)
        XCTAssertEqual(try store.currentInventory(), PortableInventory(rareCandy: 1, mint: 1))
    }
}
