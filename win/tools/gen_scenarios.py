"""Build the reconciliation scenarios both implementations must agree on.

Each scenario is a whole event ledger plus the state Python's reconciler derives
from it. The Swift check suite replays the same ledgers and compares its own
`stateHash` — so a divergence in *either* implementation's conflict rules shows
up as a mismatched hash rather than as a bug someone finds months later.

The scenarios are lettered to match the sync test matrix in the specification.

    python tools/gen_scenarios.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from poketokenbar.interop import balance, event as ev, payloads, reconciler  # noqa: E402
from poketokenbar.interop.event import SyncEvent, Watermarks  # noqa: E402
from poketokenbar.interop.event_ledger import EventLedger  # noqa: E402
from poketokenbar.interop.identity import MACOS, WINDOWS, DeviceRecord  # noqa: E402
from poketokenbar.interop.model import Inventory, TradePokemon  # noqa: E402

WIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
MAC_ROOT = WIN_ROOT.parent / "mac"

# Fixed ids so the vectors are reproducible run to run.
PROFILE = "aaaaaaaa-0000-4000-8000-000000000001"
MAC_DEV = "11111111-0000-4000-8000-000000000001"
WIN_DEV = "22222222-0000-4000-8000-000000000002"
OTHER_PROFILE = "bbbbbbbb-0000-4000-8000-00000000000b"

DRAGONITE = "dddddddd-0000-4000-8000-00000000d001"
GENGAR = "eeeeeeee-0000-4000-8000-00000000e001"
PIKACHU = "ffffffff-0000-4000-8000-00000000f001"

T0 = 1_750_000_000_000


class Builder:
    """Accumulates events for one device, numbering them in order."""

    def __init__(self, ledger: EventLedger, device_id: str) -> None:
        self.ledger = ledger
        self.device_id = device_id
        self.clock = T0

    def add(self, type: str, payload: dict, step_ms: int = 60_000) -> SyncEvent:
        self.clock += step_ms
        return self.ledger.append(PROFILE, self.device_id, self.clock, type, payload)


def dragonite(owner_platform: str = MACOS) -> TradePokemon:
    return TradePokemon(
        id=DRAGONITE, base_species_id=147, current_species_id=149,
        final_species_id=149, evolution_path=[147, 148, 149],
        planned_path=[147, 148, 149], stage_index=2, shiny=True,
        nature="adamant", rarity=balance.RARE, caught_at_ms=T0,
        original_trainer_id=PROFILE, original_platform=owner_platform,
        graduated=False)


def gengar() -> TradePokemon:
    return TradePokemon(
        id=GENGAR, base_species_id=92, current_species_id=94, final_species_id=94,
        evolution_path=[92, 93, 94], planned_path=[92, 93, 94], stage_index=2,
        shiny=False, nature="timid", rarity=balance.VERY_RARE, caught_at_ms=T0,
        original_trainer_id=OTHER_PROFILE, original_platform=WINDOWS,
        graduated=False)


def pikachu() -> TradePokemon:
    return TradePokemon(
        id=PIKACHU, base_species_id=172, current_species_id=25, final_species_id=26,
        evolution_path=[172, 25], planned_path=[172, 25, 26], stage_index=1,
        shiny=False, nature="jolly", rarity=balance.COMMON, caught_at_ms=T0,
        original_trainer_id=PROFILE, original_platform=WINDOWS, graduated=False)


def usage(prefix: str, count: int, each: int) -> list:
    return [payloads.UsageContribution.claude(f"{prefix}-msg-{i}", f"{prefix}-req-{i}", each)
            for i in range(count)]


# ---- scenarios -----------------------------------------------------------

def scenario_a() -> tuple[EventLedger, str]:
    """A — independent progression on both devices survives the merge."""
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac", 3, 10_000_000), "claude"))
    win.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("win", 2, 25_000_000), "claude"))
    return ledger, "independent progression on both devices is additive"


def scenario_b() -> tuple[EventLedger, str]:
    """B — the same coding activity seen by both installs counts once."""
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    shared = usage("shared", 4, 12_000_000)
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(shared, "codex"))
    win.add(ev.USAGE_ACCRUED, payloads.usage_accrued(shared, "codex"))
    return ledger, "identical usage observed twice is counted once"


def scenario_c() -> tuple[EventLedger, str]:
    """C — Windows trades a Pokemon away while macOS keeps training it.

    The trade stands, the Pokemon leaves the collection on both devices, and the
    progress macOS made *after* the trade becomes recovery XP rather than being
    thrown away.
    """
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    mac.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(dragonite()))
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("mac-pre", 2, 50_000_000), "claude"))

    # Windows commits the trade knowing only what it had merged at that point.
    known = Watermarks({MAC_DEV: ledger.watermarks.get(MAC_DEV), WIN_DEV: 0})
    win.add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c001",
        proposal_hash="00" * 32, removed=[DRAGONITE], received=[gengar()],
        tokens_sent=0, tokens_received=0, remote_trainer_id=OTHER_PROFILE,
        remote_display_name="Ash", commit_certificate_hex="11" * 32,
        known_watermarks=known, protocol_version=1, committed_at_ms=T0 + 500_000))

    # macOS, still offline, keeps training the Pokemon it no longer owns.
    mac.add(ev.POKEMON_PROGRESSED,
            payloads.pokemon_progressed(DRAGONITE, 200_000_000, 2, 430_000))
    return ledger, "committed trade wins; stale progression becomes recovery XP"


def scenario_d() -> tuple[EventLedger, str]:
    """D — macOS trades, Windows evolves the stale copy."""
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    win.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(pikachu()))
    known = Watermarks({WIN_DEV: ledger.watermarks.get(WIN_DEV), MAC_DEV: 0})
    mac.add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c002",
        proposal_hash="22" * 32, removed=[PIKACHU], received=[],
        tokens_sent=0, tokens_received=0, remote_trainer_id=OTHER_PROFILE,
        remote_display_name="Misty", commit_certificate_hex="33" * 32,
        known_watermarks=known, protocol_version=1, committed_at_ms=T0 + 600_000))
    win.add(ev.POKEMON_EVOLVED, payloads.pokemon_evolved(PIKACHU, 26, 2, [172, 25, 26]))
    win.add(ev.POKEMON_PROGRESSED,
            payloads.pokemon_progressed(PIKACHU, 90_000_000, 2, 250_000))
    return ledger, "trade wins, the stale evolution disappears, progress is recovered"


def scenario_e() -> tuple[EventLedger, str]:
    """E — a committed trade spends currency a stale purchase also relied on."""
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("bal", 5, 100_000_000), "claude"))
    known = Watermarks({MAC_DEV: ledger.watermarks.get(MAC_DEV), WIN_DEV: 0})
    win.add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c003",
        proposal_hash="44" * 32, removed=[], received=[],
        tokens_sent=300_000_000, tokens_received=0, remote_trainer_id=OTHER_PROFILE,
        remote_display_name="Brock", commit_certificate_hex="55" * 32,
        known_watermarks=known, protocol_version=1, committed_at_ms=T0 + 700_000))
    mac.add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009001", "rare_candy", 400_000_000))
    return ledger, "committed trade outranks a stale purchase; wallet stays >= 0"


def scenario_f() -> tuple[EventLedger, str]:
    """F — two affordable purchases on two devices both survive."""
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("rich", 10, 100_000_000), "claude"))
    mac.add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009002", "rare_candy", 400_000_000))
    win.add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009003", "mint", 100_000_000))
    return ledger, "non-conflicting purchases are both kept"


def scenario_g() -> tuple[EventLedger, str]:
    """G — a Pokemon obtained on each device; both survive."""
    ledger = EventLedger()
    mac, win = Builder(ledger, MAC_DEV), Builder(ledger, WIN_DEV)
    mac.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(dragonite()))
    win.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(pikachu()))
    return ledger, "a Pokemon obtained on each device survives the merge"


def scenario_h() -> tuple[EventLedger, str]:
    """H — the same event delivered twice has no second effect."""
    ledger = EventLedger()
    mac = Builder(ledger, MAC_DEV)
    hatched = mac.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(dragonite()))
    mac.add(ev.SHOP_PURCHASED, payloads.shop_purchased(
        "99999999-0000-4000-8000-000000009004", "mint", 0))
    ledger.insert(hatched)            # replayed
    ledger.insert(hatched)            # and again
    return ledger, "re-delivering an event changes nothing"


def scenario_devices() -> tuple[EventLedger, str]:
    """M — a revoked device keeps its history but loses its trust."""
    ledger = EventLedger()
    mac = Builder(ledger, MAC_DEV)
    mac.add(ev.DEVICE_PAIRED, payloads.device_paired(DeviceRecord(
        WIN_DEV, "Gaming PC", WINDOWS, "ab" * 32, T0, T0, True, False)))
    mac.add(ev.USAGE_ACCRUED, payloads.usage_accrued(usage("dev", 1, 5_000_000), "claude"))
    mac.add(ev.DEVICE_REVOKED, payloads.device_revoked(WIN_DEV, "user revoked"))
    return ledger, "revocation clears trust without deleting history"


def scenario_graduation() -> tuple[EventLedger, str]:
    """Pokedex history outlives the Pokemon that created it."""
    ledger = EventLedger()
    win = Builder(ledger, WIN_DEV)
    win.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(dragonite()))
    win.add(ev.POKEMON_EVOLVED, payloads.pokemon_evolved(DRAGONITE, 148, 1, [147, 148]))
    win.add(ev.POKEMON_GRADUATED, payloads.pokemon_graduated(DRAGONITE, 149, T0 + 900_000))
    known = Watermarks({WIN_DEV: ledger.watermarks.get(WIN_DEV)})
    win.add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c005",
        proposal_hash="66" * 32, removed=[DRAGONITE], received=[],
        tokens_sent=0, tokens_received=0, remote_trainer_id=OTHER_PROFILE,
        remote_display_name="Gary", commit_certificate_hex="77" * 32,
        known_watermarks=known, protocol_version=1, committed_at_ms=T0 + 950_000))
    return ledger, "trading a Pokemon away does not erase its Pokedex entries"


def scenario_item_outcomes() -> tuple[EventLedger, str]:
    """N — peers replay item and evolution results without rerolling them."""
    ledger = EventLedger()
    win = Builder(ledger, WIN_DEV)
    win.add(ev.POKEMON_HATCHED, payloads.pokemon_hatched(pikachu()))
    win.add(ev.ITEM_GRANTED, payloads.item_granted(
        "99999999-0000-4000-8000-000000009005", "mint", 1))
    win.add(ev.ITEM_USED, payloads.item_used(
        "mint", 1, pokemon_id=PIKACHU, nature_after="timid"))
    # The progress result is emitted immediately before the matching evolution.
    # Reconciliation must keep the post-evolution fraction instead of resetting it.
    win.add(ev.POKEMON_PROGRESSED, payloads.pokemon_progressed(
        PIKACHU, 75_000_000, 2, 375_000))
    win.add(ev.POKEMON_EVOLVED, payloads.pokemon_evolved(
        PIKACHU, 26, 2, [172, 25, 26]))
    return ledger, "mint and post-evolution progress replay as recorded outcomes"


def scenario_item_trade() -> tuple[EventLedger, str]:
    """O — a committed item transfer survives cross-platform reconciliation."""
    ledger = EventLedger()
    win = Builder(ledger, WIN_DEV)
    for item, count in (("rare_candy", 3), ("mint", 2), ("shiny_charm", 1)):
        win.add(ev.ITEM_GRANTED, payloads.item_granted(
            f"99999999-0000-4000-8000-item-{item}", item, count))
    win.add(ev.TRADE_COMMITTED, payloads.trade_committed(
        trade_id="cccccccc-0000-4000-8000-00000000c004",
        proposal_hash="88" * 32, removed=[], received=[],
        tokens_sent=0, tokens_received=0, remote_trainer_id=OTHER_PROFILE,
        remote_display_name="Misty", commit_certificate_hex="99" * 32,
        known_watermarks=Watermarks({WIN_DEV: ledger.watermarks.get(WIN_DEV)}),
        protocol_version=1, committed_at_ms=T0 + 850_000,
        items_sent=Inventory(rare_candy=2, shiny_charm=1),
        items_received=Inventory(mint=1)))
    return ledger, "committed item deltas and history survive device sync"


SCENARIOS = {
    "A-independent-progression": scenario_a,
    "B-duplicate-usage": scenario_b,
    "C-stale-progression-recovery": scenario_c,
    "D-stale-evolution-discarded": scenario_d,
    "E-trade-beats-stale-purchase": scenario_e,
    "F-both-purchases-survive": scenario_f,
    "G-both-pokemon-survive": scenario_g,
    "H-duplicate-event-delivery": scenario_h,
    "M-device-revocation": scenario_devices,
    "N-item-outcomes": scenario_item_outcomes,
    "O-item-trade": scenario_item_trade,
    "P-dex-survives-trade": scenario_graduation,
}


def main() -> int:
    cases = []
    for name in sorted(SCENARIOS):
        ledger, description = SCENARIOS[name]()
        state = reconciler.reconcile(ledger, PROFILE)
        cases.append({
            "name": name,
            "description": description,
            "profileId": PROFILE,
            "ledger": ledger.canonical(),
            "expected": {
                "stateHash": state.state_hash(),
                "walletSpendable": state.wallet.spendable,
                "walletEarned": state.wallet.earned,
                "shopSpent": state.wallet.shop_spent,
                "collectionIds": sorted(state.collection),
                "dexSpeciesIds": sorted(state.dex),
                "pendingRecoveryXp": state.pending_recovery_xp,
                "activePokemonId": state.active_pokemon_id,
                "inventory": state.inventory.canonical(),
                "tradeIds": sorted(state.trades),
                "revokedDeviceIds": sorted(d for d, r in state.devices.items() if r.revoked),
                "violatedInvariants": state.violated_invariants(),
                "noteKinds": sorted({n.kind for n in state.notes}),
            },
        })

    bundle = {"cases": cases}
    for root in (WIN_ROOT, MAC_ROOT):
        target = root / "fixtures"
        if not target.parent.exists():
            continue
        target.mkdir(parents=True, exist_ok=True)
        (target / "reconciliation-scenarios.json").write_text(
            json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"written   -> {target / 'reconciliation-scenarios.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
