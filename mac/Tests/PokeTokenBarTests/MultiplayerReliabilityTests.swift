import XCTest
import PokeTokenBarKit
@testable import PokeTokenBar

@MainActor
final class MultiplayerReliabilityTests: XCTestCase {
    private func portable() -> PortableSave {
        PortableSave(appVersion: "test", sourcePlatform: .windows, sourceDevice: "PC",
                     exportedAtMs: 1, payload: .init(identity: .fresh(platform: .windows)))
    }

    private func tempURL() throws -> URL {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: directory) }
        return directory.appendingPathComponent("companion-state.json")
    }

    func testLocalTradeProjectionPreservesIndividualDetailsButDoesNotOfferReleasedPokemon() throws {
        var local = CompanionState()
        local.active = MonState(baseID: 201, pathIDs: [201], stageIndex: 0, usedAtStage: 17,
                                rarity: .common, totalForms: 1, profile: .generate(seed: 9),
                                hasGrowthBoost: true, form: PokemonForm("b"), prayers: .init(count: 2))
        local.dex = [
            DexEntry(baseID: 201, finalID: 201, chainOrder: [201], rarity: .common,
                     caughtAt: nil, profile: .generate(seed: 10), form: PokemonForm("a")),
            DexEntry(baseID: 7, finalID: 7, chainOrder: [7], rarity: .common,
                     caughtAt: nil, releasedAt: Date())
        ]
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(local))
        let save = SaveConverter.fromMac(stateObject: try XCTUnwrap(json as? [String: Any]),
                                         identity: .fresh(platform: .macOS), appVersion: "test",
                                         sourceDevice: "test", exportedAtMs: 1).save
        XCTAssertEqual(save.payload.collection.count, 2)
        XCTAssertTrue(save.payload.dex.contains { $0.speciesID == 7 })
        let decoded = try PortableTransfer.decode(save.encoded(), current: local,
                                                  appVersion: "test", deviceName: "test")
        var state = decoded.envelope.state
        state.retainLocalDetails(from: local)
        XCTAssertEqual(state.active?.profile, local.active?.profile)
        XCTAssertEqual(state.active?.form, PokemonForm("b"))
        XCTAssertEqual(state.active?.prayers?.count, 2)
        XCTAssertTrue(state.active?.hasGrowthBoost == true)
        XCTAssertEqual(state.dex.first?.profile, local.dex.first?.profile)
        XCTAssertEqual(state.dex.first?.form, PokemonForm("a"))
        XCTAssertEqual(state.dex.last?.releasedAt, local.dex.last?.releasedAt)

        var incoming = decoded.envelope.state
        incoming.active?.id = UUID().uuidString
        incoming.retainLocalDetails(from: local)
        XCTAssertNil(incoming.active?.profile)
        XCTAssertNil(incoming.active?.prayers)
    }

    func testTradeBalanceSurvivesNativeProjectionAndRestartWithoutChangingUsage() throws {
        let path = try tempURL()
        var save = portable()
        for (sent, received, adjustment) in [(0, 100, -10), (200, 30, 0)] {
            save.payload.wallet = .init(earned: 1_000, shopSpent: 20,
                                        tradeReceived: received, tradeSent: sent,
                                        adjustments: adjustment)
            let store = CompanionStore(fileURL: path)
            let transfer = try store.decodedTransfer(save.encoded(), appVersion: "test", deviceName: "Mac")
            try store.applySave(transfer.envelope, todayTokensByProvider: [:],
                                todayDate: "2026-01-01", hasUsageData: false)
            let reloaded = CompanionStore(fileURL: path)
            XCTAssertEqual(reloaded.availableTokens, save.payload.wallet.spendable)
            XCTAssertEqual(reloaded.state.usedSinceInstall, 1_000)
            XCTAssertEqual(reloaded.state.spentTokens, 20)
        }
    }

    func testPortableRejectsDuplicateIdentityAndOverflowingWalletBeforeProjection() {
        var save = portable()
        let device = PortableDeviceRecord(deviceID: UUID(), displayName: "PC", platform: .windows)
        save.payload.devices = [device, device]
        XCTAssertThrowsError(try PortableSave.decode(save.encoded()))
        save.payload.devices = []
        let trade = PortableTradeRecord(tradeID: UUID(), committedAtMs: 0, remoteTrainerID: nil,
                                        remoteDisplayName: "Peer", pokemonSent: [], pokemonReceived: [],
                                        tokensSent: 0, tokensReceived: 0, protocolVersion: 1)
        save.payload.tradeHistory = [trade, trade]
        XCTAssertThrowsError(try PortableSave.decode(save.encoded()))
        save.payload.tradeHistory = []
        save.payload.wallet = .init(earned: Int.max, tradeReceived: 1)
        XCTAssertThrowsError(try PortableSave.decode(save.encoded()))
    }

    func testMetadataPreservesOtherOwnedIndividualsButNotDiscardedActiveOrTradedGraduates() {
        var stored = portable().payload
        let received = TradePokemon(id: UUID(), baseSpeciesID: 1, currentSpeciesID: 1,
                                    finalSpeciesID: 1, evolutionPath: [1], plannedPath: [1],
                                    stageIndex: 0, isShiny: false, nature: nil, rarity: .veryRare,
                                    caughtAtMs: nil, originalTrainerID: UUID(),
                                    originalPlatform: .windows, graduated: false)
        var discarded = received
        discarded.id = UUID()
        var traded = received
        traded.id = UUID()
        traded.graduated = true
        stored.collection = [received, discarded, traded]
        stored.active = .init(pokemonID: discarded.id, stageProgressPpm: 10)
        stored.dex = [.init(speciesID: 1, shiny: true, count: 2)]
        var native = portable().payload
        PortableTransfer.mergeMetadata(stored, into: &native)
        XCTAssertEqual(native.collection, [received])
        XCTAssertEqual(native.dex, stored.dex)
    }

    func testOfflineActiveShowsCachedNameOrSpeciesNumberInsteadOfEgg() throws {
        let path = try tempURL()
        var state = CompanionState()
        state.language = .en
        state.active = MonState(baseID: 1, pathIDs: [1], stageIndex: 0,
                                usedAtStage: 0, rarity: .common, totalForms: 1)
        try JSONEncoder().encode(state).write(to: path)
        XCTAssertEqual(CompanionStore(fileURL: path).displayName, "#1")
        state.dex = [.init(baseID: 1, finalID: 1, chainOrder: [1], rarity: .common,
                           caughtAt: nil, names: [1: ["en": "Cached"]])]
        try JSONEncoder().encode(state).write(to: path)
        XCTAssertEqual(CompanionStore(fileURL: path).displayName, "Cached")
    }

    func testFailedNativeWriteLeavesLiveStateUntouched() throws {
        let path = try tempURL()
        try FileManager.default.createDirectory(at: path, withIntermediateDirectories: false)
        let store = CompanionStore(fileURL: path)
        var save = portable()
        save.payload.wallet.earned = 1_000
        let transfer = try store.decodedTransfer(save.encoded(), appVersion: "test", deviceName: "Mac")
        XCTAssertThrowsError(try store.applySave(transfer.envelope, todayTokensByProvider: [:],
                                                  todayDate: "2026-02-01", hasUsageData: false))
        XCTAssertEqual(store.availableTokens, 0)
    }
}
