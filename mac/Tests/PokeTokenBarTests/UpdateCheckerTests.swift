import XCTest
@testable import PokeTokenBar

final class UpdateCheckerTests: XCTestCase {
    func testUpdaterIsBoundToTheForkRepository() {
        XCTAssertEqual(UpdateChecker.repository,
                       "Capoeira-do-code/PokeTokenBar-Multiplayer")
    }

    func testComparisonAcceptsMainAheadOfEmbeddedCommit() throws {
        let revision = String(repeating: "b", count: 40)
        let data = try JSONSerialization.data(withJSONObject: [
            "status": "ahead",
            "ahead_by": 2,
            "html_url": "https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/compare/aaaaaaaa...main",
            "commits": [["sha": revision]],
        ])

        let update = UpdateChecker.parseComparison(data)

        XCTAssertEqual(update?.revision, revision)
        XCTAssertEqual(update?.version, "bbbbbbb")
    }

    func testComparisonRejectsSameOrOlderMain() throws {
        for status in ["identical", "behind"] {
            let data = try JSONSerialization.data(withJSONObject: [
                "status": status,
                "ahead_by": 0,
                "html_url": "https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/compare/a...main",
                "commits": [],
            ])
            XCTAssertNil(UpdateChecker.parseComparison(data))
        }
    }

    func testComparisonRejectsAURLFromAnyOtherRepository() throws {
        let data = try JSONSerialization.data(withJSONObject: [
            "status": "ahead",
            "ahead_by": 1,
            "html_url": "https://github.com/chattymin/PokeTokenBar/compare/a...main",
            "commits": [["sha": String(repeating: "c", count: 40)]],
        ])

        XCTAssertNil(UpdateChecker.parseComparison(data))
    }

    func testCommitValidationRequiresAFullHexSHA() {
        XCTAssertTrue(UpdateChecker.isCommitSHA(String(repeating: "a", count: 40)))
        XCTAssertFalse(UpdateChecker.isCommitSHA("abc1234"))
        XCTAssertFalse(UpdateChecker.isCommitSHA(String(repeating: "z", count: 40)))
    }
}
