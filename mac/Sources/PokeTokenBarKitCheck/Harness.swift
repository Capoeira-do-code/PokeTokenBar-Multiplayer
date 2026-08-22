import Foundation

/// Minimal assertion harness.
///
/// This is deliberately not XCTest: XCTest's framework ships inside Xcode, and
/// `PokeTokenBarKit` has to stay verifiable on a machine that only has the
/// Command Line Tools installed. Everything here is one process, one exit code.
public final class Check {
    private(set) var passed = 0
    private(set) var failed: [String] = []
    private var group = ""

    public init() {}

    public func section(_ name: String) {
        group = name
        print("\n\u{001B}[1m\(name)\u{001B}[0m")
    }

    public func expect(_ name: String, _ condition: Bool, _ detail: @autoclosure () -> String = "") {
        if condition {
            passed += 1
            print("  ok    \(name)")
        } else {
            let d = detail()
            failed.append("\(group) / \(name)\(d.isEmpty ? "" : ": \(d)")")
            print("  FAIL  \(name)\(d.isEmpty ? "" : " — \(d)")")
        }
    }

    public func equal<T: Equatable>(_ name: String, _ actual: T, _ expected: T) {
        expect(name, actual == expected, "got \(actual), want \(expected)")
    }

    public func throwsError(_ name: String, _ body: () throws -> Void) {
        do {
            try body()
            expect(name, false, "expected a throw, got none")
        } catch {
            expect(name, true)
        }
    }

    public func noThrow(_ name: String, _ body: () throws -> Void) {
        do {
            try body()
            expect(name, true)
        } catch {
            expect(name, false, "threw \(error)")
        }
    }

    public func finish() -> Never {
        print("\n" + String(repeating: "─", count: 60))
        if failed.isEmpty {
            print("\u{001B}[32mPASS\u{001B}[0m — \(passed) checks")
            exit(0)
        }
        print("\u{001B}[31mFAIL\u{001B}[0m — \(passed) passed, \(failed.count) failed")
        for f in failed { print("  • \(f)") }
        exit(1)
    }
}

/// Repository paths resolved from this file's location, so the runner works
/// from any working directory without SwiftPM resource bundling.
public enum Repo {
    public static let root: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()   // PokeTokenBarKitCheck
        .deletingLastPathComponent()   // Sources
        .deletingLastPathComponent()   // repo root
    public static let fixtures = root.appendingPathComponent("fixtures")
}
