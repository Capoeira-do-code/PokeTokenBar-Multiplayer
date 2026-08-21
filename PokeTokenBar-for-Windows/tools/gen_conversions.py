"""Pin the two conversion implementations to the same bytes.

For each native fixture this records the portable save Python produces - its
payload hash plus the fields most likely to drift - and the Swift check suite
converts the same file and compares. A payload hash match means the two
converters agree on every hashed field at once, which is a stronger statement
than any list of assertions.

    python tools/gen_conversions.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from poketokenbar.interop import save_converter  # noqa: E402
from poketokenbar.interop.identity import MACOS, WINDOWS, Identity  # noqa: E402

WIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
MAC_ROOT = WIN_ROOT.parent / "PokeTokenBar"

PROFILE = "aaaaaaaa-0000-4000-8000-00000000000a"
TRAINER = "cccccccc-0000-4000-8000-00000000000c"
MAC_DEVICE = "11111111-0000-4000-8000-000000000001"
WIN_DEVICE = "22222222-0000-4000-8000-000000000002"
NOW_MS = 1_760_000_000_000
APP = "test"

MAC_ID = Identity(PROFILE, MAC_DEVICE, TRAINER, "MacBook", MACOS)
WIN_ID = Identity(PROFILE, WIN_DEVICE, TRAINER, "Gaming PC", WINDOWS)

# (fixture, platform, lifetime tokens the receiving machine reports)
CASES = [
    ("mac-current.json", MACOS, 0),
    ("mac-old.json", MACOS, 0),
    ("mac-large-dex.json", MACOS, 0),
    ("windows-current.json", WINDOWS, 3_400_000_000),
    ("windows-old.json", WINDOWS, 500_000_000),
    ("windows-empty.json", WINDOWS, 0),
]


def summarise(save) -> dict:
    payload = save.payload
    active = payload.active
    return {
        "payloadHash": save.payload_hash(),
        "collectionIds": sorted(p.id for p in payload.collection),
        "dexSpeciesIds": sorted(r.species_id for r in payload.dex),
        "walletEarned": payload.wallet.earned,
        "walletSpendable": payload.wallet.spendable,
        "inventory": payload.inventory.canonical(),
        "activePokemonId": active.pokemon_id if active else None,
        "activeStageProgressPpm": active.stage_progress_ppm if active else None,
        "activeNativeStageTokens": active.native_stage_tokens if active else None,
        "eggProgressPpm": payload.egg.progress_ppm if payload.egg else None,
        "eggTierFloor": payload.egg.tier_floor if payload.egg else None,
        "shinyCount": sum(1 for p in payload.collection if p.shiny),
        "conversionNotes": sorted(save.conversion_notes),
        "preview": save.preview(),
    }


def main() -> int:
    saves_dir = WIN_ROOT / "fixtures" / "saves"
    cases = []
    for name, platform, lifetime in CASES:
        raw = json.loads((saves_dir / name).read_text(encoding="utf-8"))
        if platform == MACOS:
            save = save_converter.from_mac(raw, MAC_ID, APP, "MacBook", NOW_MS)
        else:
            save = save_converter.from_windows(raw, WIN_ID, APP, "Gaming PC", NOW_MS, lifetime)

        # And back out again, to both platforms, so the reverse direction is
        # pinned as well.
        to_mac, mac_notes = save_converter.to_mac(save, language="en")
        to_win, win_notes = save_converter.to_windows(save, lifetime_tokens=5_000_000_000,
                                                      started_at="2026-08-21T00:00:00Z")
        cases.append({
            "fixture": name,
            "sourcePlatform": platform,
            "lifetimeTokens": lifetime,
            "portable": summarise(save),
            "toMac": {
                "usedSinceInstall": to_mac.get("usedSinceInstall"),
                "spentTokens": to_mac.get("spentTokens"),
                "tradeCredits": to_mac.get("tradeCredits"),
                "eggUsage": to_mac.get("eggUsage"),
                "eggTier": to_mac.get("eggTier"),
                "dexCount": len(to_mac.get("dex") or []),
                "dexIds": sorted(d["id"] for d in (to_mac.get("dex") or [])),
                "activeUsedAtStage": (to_mac.get("active") or {}).get("usedAtStage"),
                "activeStageIndex": (to_mac.get("active") or {}).get("stageIndex"),
                "activeRarity": (to_mac.get("active") or {}).get("rarity"),
                "activePathIDs": (to_mac.get("active") or {}).get("pathIDs"),
                "inventory": to_mac.get("inventory"),
                "notes": sorted(set(mac_notes)),
            },
            "toWindows": {
                "spent": to_win.get("spent"),
                "tradeCredits": to_win.get("trade_credits"),
                "currencyAnchor": to_win.get("currency_anchor"),
                "candies": to_win.get("candies"),
                "mints": to_win.get("mints"),
                "shinyCharms": to_win.get("shiny_charms"),
                "catchLogCount": len(to_win.get("catch_log") or []),
                "catchLogUuids": sorted(r["uuid"] for r in (to_win.get("catch_log") or [])),
                "pokedexCount": len(to_win.get("pokedex") or {}),
                "companion": to_win.get("companion"),
                "notes": sorted(set(win_notes)),
            },
        })

    bundle = {"cases": cases}
    for root in (WIN_ROOT, MAC_ROOT):
        target = root / "fixtures"
        if not target.parent.exists():
            continue
        target.mkdir(parents=True, exist_ok=True)
        (target / "conversion-vectors.json").write_text(
            json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"written   -> {target / 'conversion-vectors.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
