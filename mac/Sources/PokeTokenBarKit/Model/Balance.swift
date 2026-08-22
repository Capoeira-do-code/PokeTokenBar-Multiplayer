import Foundation

/// Rarity in the portable format.
///
/// Five levels, not four: Windows has a `Very Rare` grade that macOS does not,
/// and the canonical model has to be able to hold it or a Pokemon that crosses
/// Windows -> macOS -> Windows would come back demoted. macOS stores the
/// canonical value on the collection entry and *displays* a downgrade; its own
/// balance maths still only ever sees four grades.
public enum PortableRarity: String, Codable, Sendable, CaseIterable, Equatable {
    case common, uncommon, rare, veryRare, legendary

    public var sortRank: Int {
        switch self {
        case .common: return 0
        case .uncommon: return 1
        case .rare: return 2
        case .veryRare: return 3
        case .legendary: return 4
        }
    }

    /// The macOS grade this maps onto. `veryRare` has no macOS equivalent and
    /// folds down to `rare` — the nearest grade that does not *inflate* the
    /// graduation cost, so an imported Pokemon is never made harder to raise
    /// than it was on the platform it came from.
    public var macRawValue: String {
        switch self {
        case .veryRare: return "rare"
        default: return rawValue
        }
    }

    public static func fromMac(_ raw: String) -> PortableRarity {
        PortableRarity(rawValue: raw) ?? .common
    }

    /// The Windows label, which is capitalised and spells `Very Rare` with a space.
    public var windowsLabel: String {
        switch self {
        case .common: return "Common"
        case .uncommon: return "Uncommon"
        case .rare: return "Rare"
        case .veryRare: return "Very Rare"
        case .legendary: return "Legendary"
        }
    }

    public static func fromWindows(_ label: String) -> PortableRarity {
        switch label {
        case "Common": return .common
        case "Uncommon": return .uncommon
        case "Rare": return .rare
        case "Very Rare": return .veryRare
        case "Legendary": return .legendary
        default: return .common
        }
    }
}

/// The two platforms' progression economies, side by side.
///
/// They are **not** normalised into one. macOS graduates a common line at 750M
/// tokens over per-stage budgets that reset on each evolution; Windows does it
/// at 300M measured cumulatively from the hatch. Rewriting either would change
/// what existing players have already earned.
///
/// What crosses the boundary is the *fraction* — "43% of the way to the next
/// evolution" — re-expressed against the destination's own thresholds. Every
/// figure below is integer arithmetic: `PokemonBalance.phaseThreshold` in the
/// app uses `Double`, and `IntegerBalanceParity` in the check suite pins the two
/// against each other across the whole parameter space so this file can stay
/// exact without changing the app's behaviour.
public enum PortableBalance {

    // MARK: macOS

    public enum Mac {
        public static let eggHatchThreshold = 5_000_000

        public static func graduationTotal(_ rarity: PortableRarity) -> Int {
            switch rarity {
            case .common:            return   750_000_000
            case .uncommon:          return 1_875_000_000
            // `veryRare` has no macOS grade of its own; it is raised as a Rare.
            case .rare, .veryRare:   return 3_000_000_000
            case .legendary:         return 6_000_000_000
            }
        }

        /// Tokens needed to finish stage `stageIndex` of a `totalForms`-form line.
        ///
        /// Integer restatement of `PokemonBalance.phaseThreshold`: cost rises
        /// with the stage so that the whole line still totals `graduationTotal`.
        /// Rounding is half-up, matching `Double.rounded()` for these positive
        /// values.
        public static func phaseThreshold(rarity: PortableRarity, totalForms: Int,
                                          stageIndex: Int) -> Int {
            let k = max(1, min(totalForms, 12))
            let i = stageIndex + 1
            let denominator = k * (k + 1) / 2
            let numerator = graduationTotal(rarity) * i
            return (numerator * 2 + denominator) / (2 * denominator)
        }

        /// Cumulative token cost at each stage boundary: `[0, …, graduationTotal]`.
        public static func stageBounds(rarity: PortableRarity, totalForms: Int) -> [Int] {
            let k = max(1, min(totalForms, 12))
            var bounds = [0]
            var running = 0
            for stage in 0..<k {
                running += phaseThreshold(rarity: rarity, totalForms: k, stageIndex: stage)
                bounds.append(running)
            }
            return bounds
        }
    }

    // MARK: Windows

    public enum Windows {
        public static let eggHatchThreshold = 25_000_000
        static let baseGraduate = 300_000_000

        /// `BASE_GRADUATE_TOKENS * RARITY_MULTIPLIER`, as exact rationals.
        ///
        /// The Python source writes the multipliers as floats (1.6, 2.7, 4.5);
        /// they are restated here as fractions so both languages land on the
        /// same integer without either having to reproduce the other's float
        /// rounding.
        static func multiplier(_ rarity: PortableRarity) -> (num: Int, den: Int) {
            switch rarity {
            case .common:    return (1, 1)
            case .uncommon:  return (8, 5)     // 1.6
            case .rare:      return (27, 10)   // 2.7
            case .veryRare:  return (9, 2)     // 4.5
            case .legendary: return (8, 1)     // 8.0
            }
        }

        public static func graduationTotal(_ rarity: PortableRarity) -> Int {
            let m = multiplier(rarity)
            return baseGraduate * m.num / m.den
        }

        /// `EVOLVE_FRACTIONS`, as exact rationals. Lines longer than three forms
        /// have no entry in the Python table and so evolve only at graduation.
        static func evolveFractions(pathLength: Int) -> [(num: Int, den: Int)] {
            switch pathLength {
            case 2:  return [(2, 5)]                 // 0.40
            case 3:  return [(1, 4), (3, 5)]         // 0.25, 0.60
            default: return []
            }
        }

        /// Cumulative token cost at each stage boundary, measured from the hatch.
        ///
        /// Windows anchors progress at the hatch and never resets it, so unlike
        /// macOS these bounds *are* the raw progress values the save stores.
        public static func stageBounds(rarity: PortableRarity, pathLength: Int) -> [Int] {
            let total = graduationTotal(rarity)
            var bounds = [0]
            for f in evolveFractions(pathLength: pathLength) {
                bounds.append(total * f.num / f.den)
            }
            bounds.append(total)
            return bounds
        }
    }

    // MARK: fraction transfer

    /// Parts-per-million is the unit fractions travel in.
    ///
    /// Floats are banned from the canonical encoding — no two runtimes print
    /// them the same way — and a millionth of an evolution is far finer than
    /// anything a player can perceive.
    public static let ppmScale = 1_000_000

    public static func clampPpm(_ ppm: Int) -> Int { min(max(0, ppm), ppmScale) }

    /// Where within its current stage a companion stands, in ppm.
    public static func progressPpm(current: Int, stageStart: Int, stageEnd: Int) -> Int {
        let span = stageEnd - stageStart
        guard span > 0 else { return 0 }
        let into = min(max(0, current - stageStart), span)
        return clampPpm(Int((Int64(into) * Int64(ppmScale)) / Int64(span)))
    }

    /// The inverse: how many tokens a ppm figure is worth against a stage span.
    public static func tokensForPpm(_ ppm: Int, stageStart: Int, stageEnd: Int) -> Int {
        let span = max(0, stageEnd - stageStart)
        let scaled = (Int64(span) * Int64(clampPpm(ppm))) / Int64(ppmScale)
        return stageStart + Int(scaled)
    }
}
