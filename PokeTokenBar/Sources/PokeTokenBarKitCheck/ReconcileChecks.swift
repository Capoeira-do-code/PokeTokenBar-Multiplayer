import Foundation
import PokeTokenBarKit

/// Replays the shared reconciliation scenarios and compares Swift's answer to
/// Python's, field by field and then by state hash.
///
/// The state hash is the check that matters. Two peers only commit a sync when
/// their hashes agree, so if the two implementations resolved a conflict
/// differently — reverted a different purchase, adopted a different companion,
/// counted usage twice — real devices would refuse to sync and the user would
/// see "sync failed" with no explanation. This suite turns that into a build
/// failure instead.
enum ReconcileChecks {
    static func run(_ check: Check) throws {
        check.section("reconciliation — scenarios shared with Python")
        guard let cases = try Fixture.load("reconciliation-scenarios.json")["cases"]?.arrayValue else {
            check.expect("scenarios present", false); return
        }

        for item in cases {
            let name = item["name"]?.stringValue ?? "?"
            guard let profileID = item.uuidOrNil("profileId"),
                  let rawLedger = item["ledger"],
                  let expected = item["expected"] else {
                check.expect("\(name): well formed", false); continue
            }

            let ledger = EventLedger(stored: rawLedger)
            let result = Reconciler.reconcile(ledger: ledger, profileID: profileID)
            let state = result.state

            check.equal("\(name): stateHash", state.stateHash,
                        expected["stateHash"]?.stringValue ?? "")
            check.equal("\(name): wallet spendable", state.wallet.spendable,
                        expected.int("walletSpendable"))
            check.equal("\(name): wallet earned", state.wallet.earned,
                        expected.int("walletEarned"))
            check.equal("\(name): shop spent", state.wallet.shopSpent,
                        expected.int("shopSpent"))
            check.equal("\(name): collection", state.collection.keys.map(\.ptbString).sorted(),
                        expected.list("collectionIds").compactMap(\.stringValue).sorted())
            check.equal("\(name): dex", state.dex.keys.sorted(),
                        expected.intList("dexSpeciesIds").sorted())
            check.equal("\(name): pending recovery XP", state.pendingRecoveryXP,
                        expected.int("pendingRecoveryXp"))
            check.equal("\(name): active companion", state.activePokemonID?.ptbString,
                        expected.strOrNil("activePokemonId"))
            check.equal("\(name): trades", state.trades.keys.map(\.ptbString).sorted(),
                        expected.list("tradeIds").compactMap(\.stringValue).sorted())
            check.equal("\(name): revoked devices",
                        state.devices.values.filter(\.revoked).map(\.deviceID.ptbString).sorted(),
                        expected.list("revokedDeviceIds").compactMap(\.stringValue).sorted())
            check.equal("\(name): note kinds",
                        Set(result.notes.map(\.kind.rawValue)).sorted(),
                        Set(expected.list("noteKinds").compactMap(\.stringValue)).sorted())

            if let inv = expected["inventory"] {
                check.equal("\(name): inventory",
                            [state.inventory.rareCandy, state.inventory.mint, state.inventory.shinyCharm],
                            [inv.int("rareCandy"), inv.int("mint"), inv.int("shinyCharm")])
            }

            // Every scenario must leave a state that satisfies the invariants —
            // an unreconcilable ledger is a bug in the rules, not a valid answer.
            check.equal("\(name): invariants hold",
                        state.violatedInvariants().map(\.rawValue).sorted(),
                        expected.list("violatedInvariants").compactMap(\.stringValue).sorted())
        }

        try orderIndependence(check, cases: cases)
        try balanceParity(check)
    }

    /// The fold must not depend on the order events arrived in.
    ///
    /// Two devices merging the same set of events will insert them in whatever
    /// order the network delivered. If the answer depended on that, two peers
    /// with identical knowledge could still disagree on the hash.
    static func orderIndependence(_ check: Check, cases: [CanonicalValue]) throws {
        check.section("reconciliation — order independence")
        for item in cases {
            let name = item["name"]?.stringValue ?? "?"
            guard let profileID = item.uuidOrNil("profileId"),
                  let raw = item["ledger"] else { continue }

            let forward = EventLedger(stored: raw)
            let baseline = Reconciler.reconcile(ledger: forward, profileID: profileID).state.stateHash

            // Rebuild from the reversed event list.
            var reversed = EventLedger()
            for event in forward.ordered.reversed() { _ = try? reversed.insert(event) }
            let reversedHash = Reconciler.reconcile(ledger: reversed, profileID: profileID).state.stateHash
            check.equal("\(name): reversed insertion", reversedHash, baseline)

            // And from a deterministic shuffle that is still stable run to run.
            var shuffled = EventLedger()
            for event in forward.ordered.sorted(by: { $0.contentHash < $1.contentHash }) {
                _ = try? shuffled.insert(event)
            }
            let shuffledHash = Reconciler.reconcile(ledger: shuffled, profileID: profileID).state.stateHash
            check.equal("\(name): hash-order insertion", shuffledHash, baseline)
        }
    }

    /// Pins the Kit's integer balance maths against the app's `Double` version.
    ///
    /// `PortableBalance.Mac.phaseThreshold` restates `PokemonBalance.phaseThreshold`
    /// in integers so it can be exact and match Python. If the two ever disagree,
    /// an imported save would land on a different evolution boundary than the
    /// app expects — so the whole parameter space is compared here rather than a
    /// couple of sample values.
    static func balanceParity(_ check: Check) throws {
        check.section("balance — integer restatement matches the app's Double maths")
        var mismatches: [String] = []
        for rarity in PortableRarity.allCases {
            let total = Double(PortableBalance.Mac.graduationTotal(rarity))
            for k in 1...12 {
                for stage in 0..<k {
                    let denom = Double(k * (k + 1)) / 2.0
                    let asDouble = Int((total * Double(stage + 1) / denom).rounded())
                    let asInteger = PortableBalance.Mac.phaseThreshold(
                        rarity: rarity, totalForms: k, stageIndex: stage)
                    if asDouble != asInteger {
                        mismatches.append("\(rarity.rawValue) k=\(k) s=\(stage): \(asInteger) vs \(asDouble)")
                    }
                }
            }
        }
        check.expect("all 240 (rarity, forms, stage) combinations agree",
                     mismatches.isEmpty, mismatches.prefix(3).joined(separator: "; "))

        // The per-stage costs must still add up to the advertised total, or a
        // line would graduate early or late.
        for rarity in PortableRarity.allCases {
            for k in 1...12 {
                let bounds = PortableBalance.Mac.stageBounds(rarity: rarity, totalForms: k)
                check.expect("mac bounds sum to graduation (\(rarity.rawValue), k=\(k))",
                             abs(bounds.last! - PortableBalance.Mac.graduationTotal(rarity)) <= k,
                             "got \(bounds.last!)")
            }
        }

        check.section("balance — fraction transfer between platforms")
        // The specification's worked example: 43% of the way to the next
        // evolution on one platform is 43% on the other, against its own
        // thresholds.
        let macBounds = PortableBalance.Mac.stageBounds(rarity: .common, totalForms: 3)
        let winBounds = PortableBalance.Windows.stageBounds(rarity: .common, pathLength: 3)
        let macTokens = PortableBalance.tokensForPpm(430_000, stageStart: macBounds[1], stageEnd: macBounds[2])
        let ppm = PortableBalance.progressPpm(current: macTokens, stageStart: macBounds[1], stageEnd: macBounds[2])
        check.equal("mac 43% round-trips through ppm", ppm, 430_000)
        let winTokens = PortableBalance.tokensForPpm(ppm, stageStart: winBounds[1], stageEnd: winBounds[2])
        let backPpm = PortableBalance.progressPpm(current: winTokens, stageStart: winBounds[1], stageEnd: winBounds[2])
        check.equal("windows lands on the same fraction", backPpm, 430_000)
        check.expect("the raw token counts genuinely differ between platforms",
                     macTokens != winTokens, "mac \(macTokens) vs win \(winTokens)")
    }
}
