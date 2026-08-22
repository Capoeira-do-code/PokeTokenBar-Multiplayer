"""The two platforms' progression economies, side by side.

They are **not** normalised into one. macOS graduates a common line at 750M
tokens over per-stage budgets that reset on each evolution; Windows does it at
300M measured cumulatively from the hatch. Rewriting either would change what
existing players have already earned.

What crosses the boundary is the *fraction* - "43% of the way to the next
evolution" - re-expressed against the destination's own thresholds.

Every figure here is integer arithmetic. `game.py` writes the multipliers as
floats; they are restated as exact fractions so both languages land on the same
integer without either having to reproduce the other's float rounding.
`tests/test_balance.py` pins these against the live `game.py` values.

The Swift counterpart is `Sources/PokeTokenBarKit/Model/Balance.swift`.
"""

from __future__ import annotations

# ---- rarity --------------------------------------------------------------

COMMON = "common"
UNCOMMON = "uncommon"
RARE = "rare"
VERY_RARE = "veryRare"
LEGENDARY = "legendary"

RARITIES = [COMMON, UNCOMMON, RARE, VERY_RARE, LEGENDARY]
SORT_RANK = {r: i for i, r in enumerate(RARITIES)}

# Windows spells them capitalised, with a space in "Very Rare".
_WINDOWS_LABEL = {
    COMMON: "Common", UNCOMMON: "Uncommon", RARE: "Rare",
    VERY_RARE: "Very Rare", LEGENDARY: "Legendary",
}
_FROM_WINDOWS = {v: k for k, v in _WINDOWS_LABEL.items()}


def windows_label(rarity: str) -> str:
    return _WINDOWS_LABEL.get(rarity, "Common")


def from_windows(label: str) -> str:
    return _FROM_WINDOWS.get(label, COMMON)


def mac_raw(rarity: str) -> str:
    """The macOS grade a canonical rarity maps onto.

    `veryRare` has no macOS equivalent and folds down to `rare` - the nearest
    grade that does not *inflate* the graduation cost, so an imported Pokemon is
    never made harder to raise than it was on the platform it came from.
    """
    return RARE if rarity == VERY_RARE else rarity


def from_mac(raw: str) -> str:
    return raw if raw in RARITIES else COMMON


# ---- macOS ---------------------------------------------------------------

MAC_EGG_HATCH = 5_000_000

_MAC_GRADUATE = {
    COMMON: 750_000_000,
    UNCOMMON: 1_875_000_000,
    # `veryRare` has no macOS grade of its own; it is raised as a Rare.
    RARE: 3_000_000_000,
    VERY_RARE: 3_000_000_000,
    LEGENDARY: 6_000_000_000,
}


def mac_graduation_total(rarity: str) -> int:
    return _MAC_GRADUATE.get(rarity, _MAC_GRADUATE[COMMON])


def mac_phase_threshold(rarity: str, total_forms: int, stage_index: int) -> int:
    """Tokens needed to finish `stage_index` of a `total_forms`-form line.

    Integer restatement of Swift's `PokemonBalance.phaseThreshold`: cost rises
    with the stage so the whole line still totals `mac_graduation_total`.
    Rounding is half-up, matching `Double.rounded()` for these positive values.
    """
    k = max(1, min(total_forms, 12))
    i = stage_index + 1
    denominator = k * (k + 1) // 2
    numerator = mac_graduation_total(rarity) * i
    return (numerator * 2 + denominator) // (2 * denominator)


def mac_stage_bounds(rarity: str, total_forms: int) -> list[int]:
    """Cumulative token cost at each stage boundary: `[0, ..., graduation]`."""
    k = max(1, min(total_forms, 12))
    bounds, running = [0], 0
    for stage in range(k):
        running += mac_phase_threshold(rarity, k, stage)
        bounds.append(running)
    return bounds


# ---- Windows -------------------------------------------------------------

WINDOWS_EGG_HATCH = 25_000_000
_WINDOWS_BASE = 300_000_000

# BASE_GRADUATE_TOKENS * RARITY_MULTIPLIER, as exact rationals.
_WINDOWS_MULTIPLIER = {
    COMMON: (1, 1),
    UNCOMMON: (8, 5),      # 1.6
    RARE: (27, 10),        # 2.7
    VERY_RARE: (9, 2),     # 4.5
    LEGENDARY: (8, 1),     # 8.0
}

# EVOLVE_FRACTIONS, as exact rationals. Lines longer than three forms have no
# entry in the Python table and so evolve only at graduation.
_WINDOWS_EVOLVE = {
    2: [(2, 5)],                # 0.40
    3: [(1, 4), (3, 5)],        # 0.25, 0.60
}


def windows_graduation_total(rarity: str) -> int:
    num, den = _WINDOWS_MULTIPLIER.get(rarity, (1, 1))
    return _WINDOWS_BASE * num // den


def windows_stage_bounds(rarity: str, path_length: int) -> list[int]:
    """Cumulative token cost at each stage boundary, measured from the hatch.

    Windows anchors progress at the hatch and never resets it, so unlike macOS
    these bounds *are* the raw progress values the save stores.
    """
    total = windows_graduation_total(rarity)
    bounds = [0]
    for num, den in _WINDOWS_EVOLVE.get(path_length, []):
        bounds.append(total * num // den)
    bounds.append(total)
    return bounds


# ---- fraction transfer ---------------------------------------------------

# Parts-per-million is the unit fractions travel in. Floats are banned from the
# canonical encoding - no two runtimes print them the same way - and a millionth
# of an evolution is far finer than anything a player can perceive.
PPM_SCALE = 1_000_000


def clamp_ppm(ppm: int) -> int:
    return min(max(0, ppm), PPM_SCALE)


def progress_ppm(current: int, stage_start: int, stage_end: int) -> int:
    """Where within its current stage a companion stands, in ppm."""
    span = stage_end - stage_start
    if span <= 0:
        return 0
    into = min(max(0, current - stage_start), span)
    return clamp_ppm(into * PPM_SCALE // span)


def tokens_for_ppm(ppm: int, stage_start: int, stage_end: int) -> int:
    """The inverse: how many tokens a ppm figure is worth against a stage span."""
    span = max(0, stage_end - stage_start)
    return stage_start + (span * clamp_ppm(ppm)) // PPM_SCALE
