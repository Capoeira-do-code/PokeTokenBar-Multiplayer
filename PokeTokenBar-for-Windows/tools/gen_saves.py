"""Write the native save fixtures the import matrix is tested against.

Handwritten rather than captured, so each one isolates something specific: an
old save missing fields a newer build added, a shiny with a branch evolution, a
Very Rare grade macOS has no name for, a Pokedex large enough to exercise the
Windows catch-log cap.

    python tools/gen_saves.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

WIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
MAC_ROOT = WIN_ROOT.parent / "PokeTokenBar"

APPLE_EPOCH = 978_307_200


def mac_current() -> dict:
    """A current macOS save: shiny, branch evolution, natures, cached names."""
    return {
        "installBaselineSet": True,
        "usedSinceInstall": 4_200_000_000,
        "spentTokens": 1_100_000_000,
        "eggUsage": 0,
        "eggTier": None,
        "pendingHatchID": None,
        "claimedTodayTokensByProvider": {"claude": 120_000_000, "codex": 30_000_000},
        "lastDate": "2026-08-20",
        "active": {
            "baseID": 133, "pathIDs": [133, 196], "plannedPathIDs": [133, 196],
            "stageIndex": 1, "usedAtStage": 322_500_000,
            "rarity": "uncommon", "totalForms": 2, "isShiny": True,
            "nature": "modest", "dittoRevealed": False,
        },
        "representativeSpeciesID": 149,
        "dex": [
            {
                "id": "0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0",
                "baseID": 147, "finalID": 149, "chainOrder": [147, 148, 149],
                "rarity": "rare",
                "caughtAt": 1_750_000_000 - APPLE_EPOCH,
                "isShiny": True, "nature": "adamant",
                # Swift encodes [Int: [String:String]] as a flat alternating array.
                "names": [147, {"en": "Dratini", "ko": "미뇽"},
                          148, {"en": "Dragonair"},
                          149, {"en": "Dragonite", "ja": "カイリュー"}],
            },
            {
                "id": "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
                "baseID": 172, "finalID": 26, "chainOrder": [172, 25, 26],
                "rarity": "common",
                "caughtAt": 1_752_000_000 - APPLE_EPOCH,
                "isShiny": False, "nature": "jolly",
            },
        ],
        "collectedFinals": ["147:149", "172:26"],
        "language": "ko",
        "inventory": {"rareCandy": 3, "mint": 1, "shinyCharm": 1},
        "candyGrantTier": {"claude:weekly:2026-W34": 1},
        "candyFeatureSeeded": True,
    }


def mac_envelope() -> dict:
    """The existing macOS export envelope, which dates differently (ISO-8601)."""
    state = mac_current()
    for entry in state["dex"]:
        # SaveTransfer.encode uses .iso8601 where the live save uses a Double.
        seconds = entry["caughtAt"] + APPLE_EPOCH
        from datetime import datetime, timezone
        entry["caughtAt"] = datetime.fromtimestamp(seconds, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    return {
        "format": "poketokenbar.save",
        "schema": 1,
        "appVersion": "1.9.0",
        "exportedAt": "2026-08-21T09:15:00Z",
        "sourceDevice": "Roberto's MacBook Pro",
        "state": state,
    }


def mac_old() -> dict:
    """A save from before shiny, nature, cached names and per-provider ledgers."""
    return {
        "usedSinceInstall": 900_000_000,
        "spentTokens": 0,
        "eggUsage": 2_500_000,
        # The superseded aggregate key; the current build ignores it by design.
        "claimedTodayTokens": 44_000_000,
        "lastDate": "2025-11-02",
        "active": None,
        "dex": [
            {"baseID": 1, "finalID": 3, "chainOrder": [1, 2, 3], "rarity": "uncommon"},
        ],
        "collectedFinals": ["1:3"],
        "language": "en",
        "inventory": {},
    }


def windows_current() -> dict:
    """A current Windows save, including a Very Rare grade macOS cannot name."""
    return {
        "companion": {
            "hatched": True, "path": [252, 253, 254], "stage": 1,
            "shiny": False, "nature": "Timid", "rarity": "Very Rare",
            "anchor": 3_000_000_000, "bonus": 0,
            "born_at": "2026-08-01T12:00:00+00:00", "egg_floor": None,
        },
        "pokedex": {
            "147": {"shiny": True, "count": 1},
            "148": {"shiny": True, "count": 1},
            "149": {"shiny": True, "count": 1},
            "252": {"shiny": False, "count": 1},
            "253": {"shiny": False, "count": 1},
        },
        "catch_log": [
            {"line": [147, 148, 149], "final": 149, "shiny": True, "nature": "Adamant",
             "rarity": "Rare", "caught_at": "2026-07-15T08:30:00+00:00"},
            {"line": [4, 5, 6], "final": 6, "shiny": False, "nature": "Brave",
             "rarity": "Uncommon", "caught_at": "2026-06-02T19:05:00+00:00"},
        ],
        "candies": 5, "mints": 2, "shiny_charms": 1,
        "spent": 640_000_000,
        "currency_anchor": 1_000_000_000,
        "started_at": "2026-05-01T00:00:00+00:00",
        "credited_blocks": ["2026-08-20T10:00:00+00:00"],
    }


def windows_old() -> dict:
    """An early Windows save: no `started_at`, no ids on the catch log."""
    return {
        "companion": {
            "hatched": False, "path": [], "stage": 0, "shiny": False,
            "nature": "Hardy", "rarity": "Common",
            "anchor": 500_000_000, "bonus": 0, "born_at": "",
        },
        "pokedex": {"25": {"shiny": False, "count": 2}},
        "catch_log": [
            # Two identical rows: the id derivation has to disambiguate them.
            {"line": [172, 25], "final": 25, "shiny": False, "nature": "Naive",
             "rarity": "Common", "caught_at": "2026-01-01T00:00:00+00:00"},
            {"line": [172, 25], "final": 25, "shiny": False, "nature": "Naive",
             "rarity": "Common", "caught_at": "2026-01-01T00:00:00+00:00"},
        ],
        "candies": 0, "mints": 0, "shiny_charms": 0,
        "spent": 0, "currency_anchor": 500_000_000,
    }


def windows_empty() -> dict:
    """A brand-new Windows profile: empty Pokedex, unstarted egg."""
    return {
        "companion": {"hatched": False, "path": [], "stage": 0, "shiny": False,
                      "nature": "Hardy", "rarity": "Common", "anchor": 0,
                      "bonus": 0, "born_at": "", "egg_floor": ["Rare", "Very Rare", "Legendary"]},
        "pokedex": {}, "catch_log": [], "candies": 0, "mints": 0,
        "shiny_charms": 0, "spent": 0, "currency_anchor": 0,
        "started_at": "2026-08-21T00:00:00+00:00", "credited_blocks": [],
    }


def mac_large_dex() -> dict:
    """A macOS save with a Pokedex past the Windows catch-log cap of 300."""
    state = mac_old()
    state["dex"] = [
        {"id": f"{i:08x}-0000-4000-8000-{i:012x}",
         "baseID": (i % 400) + 1, "finalID": (i % 400) + 1,
         "chainOrder": [(i % 400) + 1], "rarity": "common",
         "caughtAt": 1_700_000_000 + i - APPLE_EPOCH,
         "isShiny": i % 37 == 0}
        for i in range(320)
    ]
    state["collectedFinals"] = sorted({f"{d['baseID']}:{d['finalID']}" for d in state["dex"]})
    return state


def future_schema() -> dict:
    return {"format": "poketokenbar.portable-save", "schema": 99,
            "appVersion": "9.9.9", "payload": {}}


def foreign() -> dict:
    return {"name": "something else entirely", "items": [1, 2, 3]}


SAVES = {
    "mac-current.json": mac_current,
    "mac-envelope.json": mac_envelope,
    "mac-old.json": mac_old,
    "mac-large-dex.json": mac_large_dex,
    "windows-current.json": windows_current,
    "windows-old.json": windows_old,
    "windows-empty.json": windows_empty,
    "future-schema.json": future_schema,
    "foreign.json": foreign,
}


def main() -> int:
    for root in (WIN_ROOT, MAC_ROOT):
        target = root / "fixtures" / "saves"
        if not root.exists():
            continue
        target.mkdir(parents=True, exist_ok=True)
        for name, builder in SAVES.items():
            (target / name).write_text(
                json.dumps(builder(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        # Not valid JSON at all - the importer must fail without touching the
        # existing save.
        (target / "corrupt-truncated.json").write_text(
            '{"format": "poketokenbar.portable-save", "schema": 1, "payl',
            encoding="utf-8")
        print(f"written   -> {target} ({len(SAVES) + 1} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
