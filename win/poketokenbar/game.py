"""The companion: eggs hatch, Pokemon evolve, graduate, and fill a Pokedex.

Progress is driven by one monotonic number — lifetime tokens burned across all
Claude Code sessions. Each phase records the lifetime total it began at, so
progress is `lifetime - anchor` and nothing double-counts when the app restarts.

On first run the anchor is set to the current lifetime total, so an existing
3-billion-token history does not instantly graduate a shelf of Pokemon.
"""

from __future__ import annotations

import json
import os
import random
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .i18n import lang, nature as tr_nature, rarity as tr_rarity, t
from .pokedata import Pokedex

NATURES = [
    "Hardy", "Lonely", "Brave", "Adamant", "Naughty",
    "Bold", "Docile", "Relaxed", "Impish", "Lax",
    "Timid", "Hasty", "Serious", "Jolly", "Naive",
    "Modest", "Mild", "Quiet", "Bashful", "Rash",
    "Calm", "Gentle", "Sassy", "Careful", "Quirky",
]

# Tokens needed for an egg to hatch. Rarity is unknown until it does, so this
# cannot depend on the species.
EGG_HATCH_TOKENS = 25_000_000

# Tokens from hatch to graduation for a Common line. Calibrated so heavy use
# (~100M tokens/day) graduates a common in about three days.
BASE_GRADUATE_TOKENS = 300_000_000

RARITY_MULTIPLIER = {
    "Common": 1.0,
    "Uncommon": 1.6,
    "Rare": 2.7,
    "Very Rare": 4.5,
    "Legendary": 8.0,
}

# Fraction of the graduation total at which each evolution fires, by line length.
EVOLVE_FRACTIONS = {1: [], 2: [0.40], 3: [0.25, 0.60]}

BASE_SHINY_ODDS = 256          # 1 in N
SHINY_CHARM_FACTOR = 0.6       # charm multiplies the denominator

# A Rare Candy is worth this fraction of the current graduation total.
CANDY_VALUE_FRACTION = 0.05

SHOP_PRICES = {
    "rare_candy": 40_000_000,
    "mint": 25_000_000,
    "shiny_charm": 600_000_000,
    "egg_plain": 60_000_000,
    "egg_uncommon": 150_000_000,
    "egg_rare": 400_000_000,
}

# Minimum rarity guaranteed by each graded egg.
EGG_FLOORS = {
    "egg_plain": None,
    "egg_uncommon": ("Uncommon", "Rare", "Very Rare", "Legendary"),
    "egg_rare": ("Rare", "Very Rare", "Legendary"),
}

RARITY_ORDER = ["Common", "Uncommon", "Rare", "Very Rare", "Legendary"]


class SaveUnreadable(Exception):
    """The save exists but could not be parsed.

    Raised rather than handled quietly: starting a fresh egg here would erase a
    player's collection to work around what is usually a transient problem.
    """


@dataclass
class Companion:
    """The Pokemon (or egg) currently being raised."""

    hatched: bool = False
    path: list[int] = field(default_factory=list)   # chosen evolution branch
    stage: int = 0                                  # index into path
    shiny: bool = False
    nature: str = "Hardy"
    rarity: str = "Common"
    anchor: int = 0            # lifetime tokens when this phase started
    bonus: int = 0             # tokens granted by Rare Candy
    born_at: str = ""
    egg_floor: list[str] | None = None
    # Immutable ownership id for the individual currently being raised. Older
    # saves do not have it; MultiplayerStore assigns a deterministic migration
    # id once the profile identity is known.
    uuid: str = ""
    original_trainer: str = ""
    original_platform: str = "windows"

    @property
    def species_id(self) -> int | None:
        return self.path[self.stage] if self.hatched and self.path else None

    def to_dict(self) -> dict:
        return {
            "hatched": self.hatched, "path": self.path, "stage": self.stage,
            "shiny": self.shiny, "nature": self.nature, "rarity": self.rarity,
            "anchor": self.anchor, "bonus": self.bonus, "born_at": self.born_at,
            "egg_floor": self.egg_floor, "uuid": self.uuid,
            "original_trainer": self.original_trainer,
            "original_platform": self.original_platform,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Companion":
        return cls(**{k: d.get(k, getattr(cls(), k)) for k in cls().to_dict()})


class Game:
    def __init__(self, dex: Pokedex, path: Path) -> None:
        self.dex = dex
        self.path = path
        self.companion = Companion()
        self.pokedex: dict[int, dict] = {}     # species id -> {"shiny": bool, "count": int}
        self.catch_log: list[dict] = []
        self.candies = 0
        self.mints = 0
        self.shiny_charms = 0
        self.spent = 0                          # tokens spent in the shop
        # Net PokeTokenBar game currency moved by committed trades. This never
        # changes provider usage, billing data, or progression counters.
        self.trade_credits = 0
        # Individually owned Pokemon, keyed by immutable UUID. `catch_log`
        # remains historical (what this installation raised); trading removes
        # ownership here without erasing Pokedex/catch history.
        self.collection: dict[str, dict] = {}
        self.collection_migrated = False
        # Reservations are device-local and rebuilt from the transaction
        # journal on launch. They are deliberately not written into save.json.
        self.reserved_tokens = 0
        self.reserved_pokemon: set[str] = set()
        self.reserved_items = {"rare_candy": 0, "mint": 0, "shiny_charm": 0}
        # Shop currency accrues from install onward, like the companion's
        # progress. Counting a pre-existing multi-billion-token history would
        # make every item affordable on day one.
        self.currency_anchor = 0
        # Rare Candy is only paid for windows that complete after install, for
        # the same reason progress is anchored: a long pre-existing history must
        # not pay out retroactively, and lowering the budget must not either.
        self.started_at = ""
        self.credited_blocks: list[str] = []    # block starts already paid out
        self.initialized = False
        self.rng = random.Random()
        self._lock = threading.RLock()

    # ---- persistence -----------------------------------------------

    def load(self, lifetime_tokens: int) -> None:
        data = {}
        if self.path.exists() and self.path.stat().st_size > 0:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                # Keep the file exactly as it is so it can be recovered by hand.
                raise SaveUnreadable(str(exc)) from exc
            if not isinstance(data, dict):
                raise SaveUnreadable("save is not a JSON object")

        if data:
            self.collection_migrated = "collection" in data
            self.companion = Companion.from_dict(data.get("companion", {}))
            self.pokedex = {int(k): v for k, v in data.get("pokedex", {}).items()}
            self.catch_log = data.get("catch_log", [])
            self.candies = data.get("candies", 0)
            self.mints = data.get("mints", 0)
            self.shiny_charms = data.get("shiny_charms", 0)
            self.spent = data.get("spent", 0)
            self.trade_credits = data.get("trade_credits", 0)
            self.collection = {
                str(row.get("id")): row for row in (data.get("collection") or [])
                if isinstance(row, dict) and row.get("id")
            }
            self.currency_anchor = data.get("currency_anchor", 0)
            self.credited_blocks = data.get("credited_blocks", [])
            self.started_at = data.get("started_at", "")
            if not self.started_at:                  # save from an older version
                self.started_at = datetime.now(timezone.utc).isoformat()
            self.initialized = True
        else:
            # First run: start a fresh egg and an empty wallet from this moment.
            self.companion = Companion(anchor=lifetime_tokens)
            self.currency_anchor = lifetime_tokens
            self.started_at = datetime.now(timezone.utc).isoformat()
            self.collection_migrated = True
            self.initialized = True
            self.save()

    def save(self) -> None:
        with self._lock:
            payload = self.native_state()
            self._write_atomic(payload)

    def native_state(self) -> dict:
        """Return the complete native save without device-local secrets."""
        return {
            "companion": self.companion.to_dict(),
            "pokedex": self.pokedex,
            "catch_log": self.catch_log,
            "collection": [self.collection[k] for k in sorted(self.collection)],
            "candies": self.candies,
            "mints": self.mints,
            "shiny_charms": self.shiny_charms,
            "spent": self.spent,
            "trade_credits": self.trade_credits,
            "currency_anchor": self.currency_anchor,
            "started_at": self.started_at,
            "credited_blocks": self.credited_blocks,
        }

    def replace_state(self, data: dict) -> None:
        """Replace the live game from an already validated native state.

        Callers create a pre-import/pre-sync backup before reaching this method.
        The final write is atomic and the running UI sees the new objects
        immediately; no process restart is required.
        """
        with self._lock:
            # Build a candidate first. Conversion errors or an atomic-write
            # failure must leave the running game on the same save as disk.
            candidate = Game(self.dex, self.path)
            candidate._load_replacement(data, self.started_at)
            self._write_atomic(candidate.native_state())
            for key, value in vars(candidate).items():
                if key not in {"dex", "path", "rng", "_lock"}:
                    setattr(self, key, value)

    def _load_replacement(self, data: dict, started_at: str) -> None:
        self.companion = Companion.from_dict(data.get("companion", {}))
        self.pokedex = {int(k): v for k, v in (data.get("pokedex") or {}).items()}
        self.catch_log = list(data.get("catch_log") or [])
        self.collection = {
            str(row.get("id")): dict(row) for row in (data.get("collection") or [])
            if isinstance(row, dict) and row.get("id")
        }
        self.collection_migrated = True
        self.candies = max(0, int(data.get("candies") or 0))
        self.mints = max(0, int(data.get("mints") or 0))
        self.shiny_charms = max(0, int(data.get("shiny_charms") or 0))
        self.spent = max(0, int(data.get("spent") or 0))
        self.trade_credits = int(data.get("trade_credits") or 0)
        self.currency_anchor = int(data.get("currency_anchor") or 0)
        self.started_at = str(data.get("started_at") or started_at)
        self.credited_blocks = list(data.get("credited_blocks") or [])[-500:]
        self.initialized = True

    def _write_atomic(self, payload: dict) -> None:
        """Flush a complete save, then publish it with one atomic replace."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=str(self.path.parent),
                prefix="save.", suffix=".tmp", delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                json.dump(payload, handle, ensure_ascii=False, indent=1)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    # ---- derived numbers -------------------------------------------

    def graduate_total(self) -> int:
        mult = RARITY_MULTIPLIER.get(self.companion.rarity, 1.0)
        return int(BASE_GRADUATE_TOKENS * mult)

    def progress(self, lifetime_tokens: int) -> int:
        return max(0, lifetime_tokens - self.companion.anchor) + self.companion.bonus

    def goal(self) -> int:
        """Tokens needed to reach the next milestone (hatch, evolve, graduate)."""
        c = self.companion
        if not c.hatched:
            return EGG_HATCH_TOKENS
        total = self.graduate_total()
        fractions = EVOLVE_FRACTIONS.get(len(c.path), [])
        if c.stage < len(fractions):
            return int(total * fractions[c.stage])
        return total

    def currency(self, lifetime_tokens: int) -> int:
        return max(0, lifetime_tokens - self.currency_anchor - self.spent
                   + self.trade_credits - self.reserved_tokens)

    # ---- the loop --------------------------------------------------

    def update(self, lifetime_tokens: int, completed_blocks: list) -> list[str]:
        """Advance the companion. Returns human-readable event lines."""
        events: list[str] = []
        events.extend(self._award_candies(completed_blocks))

        # A single update can cross several milestones at once (the app may
        # have been closed for days), so loop until nothing more fires.
        for _ in range(64):
            c = self.companion
            progress = self.progress(lifetime_tokens)
            if progress < self.goal():
                break
            if not c.hatched:
                events.append(self._hatch(lifetime_tokens))
            elif c.stage < len(c.path) - 1:
                events.append(self._evolve())
            else:
                events.append(self._graduate(lifetime_tokens))

        if events:
            self.save()
        return events

    def _award_candies(self, completed_blocks: list) -> list[str]:
        events = []
        try:
            since = datetime.fromisoformat(self.started_at)
        except ValueError:
            since = datetime.now(timezone.utc)
        for block in completed_blocks:
            if block.end <= since:
                continue          # finished before this install; not our reward
            key = block.start.isoformat()
            if key in self.credited_blocks:
                continue
            self.credited_blocks.append(key)
            self.candies += 1
            events.append(t("ev.candy_earned"))
        # Keep the ledger bounded.
        self.credited_blocks = self.credited_blocks[-500:]
        return events

    def _roll_species(self, floor: list[str] | None) -> int:
        pool = self.dex.bases
        if floor:
            allowed = set(floor)
            filtered = [sid for sid in pool if self.dex.species[sid].rarity in allowed]
            pool = filtered or pool
        weights = [self.dex.species[sid].capture_rate for sid in pool]
        return self.rng.choices(pool, weights=weights, k=1)[0]

    def _hatch(self, lifetime_tokens: int) -> str:
        c = self.companion
        base = self._roll_species(c.egg_floor)
        species = self.dex.species[base]

        odds = BASE_SHINY_ODDS * (SHINY_CHARM_FACTOR ** self.shiny_charms)
        c.shiny = self.rng.random() < 1 / max(1.0, odds)
        c.nature = self.rng.choice(NATURES)
        c.path = self.dex.evolution_path(base, self.rng)
        c.stage = 0
        c.hatched = True
        c.rarity = species.rarity
        c.anchor = lifetime_tokens
        c.bonus = 0
        c.egg_floor = None
        c.born_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        c.uuid = c.uuid or str(uuid.uuid4())

        self.collection[c.uuid] = self._companion_collection_row(graduated=False)

        self._record(base)
        return t("ev.hatched", name=species.name(lang()), rarity=tr_rarity(c.rarity),
                 nature=tr_nature(c.nature),
                 shiny=t("ev.shiny_suffix") if c.shiny else "")

    def _evolve(self) -> str:
        c = self.companion
        before = self.dex.species[c.path[c.stage]].name(lang())
        c.stage += 1
        after_species = self.dex.species[c.path[c.stage]]
        self._record(after_species.id)
        if c.uuid:
            self.collection[c.uuid] = self._companion_collection_row(graduated=False)
        return t("ev.evolved", before=before, after=after_species.name(lang()))

    def _graduate(self, lifetime_tokens: int) -> str:
        c = self.companion
        final = self.dex.species[c.path[-1]]
        self.catch_log.insert(0, {
            "uuid": c.uuid,
            "line": c.path,
            "final": final.id,
            "shiny": c.shiny,
            "nature": c.nature,
            "rarity": c.rarity,
            "caught_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        self.catch_log = self.catch_log[:300]
        if c.uuid:
            self.collection[c.uuid] = self._companion_collection_row(graduated=True)
        name = final.name(lang())
        self.companion = Companion(anchor=lifetime_tokens)
        return t("ev.graduated", name=name)

    def _record(self, species_id: int) -> None:
        entry = self.pokedex.setdefault(species_id, {"shiny": False, "count": 0})
        entry["count"] += 1
        if self.companion.shiny:
            entry["shiny"] = True

    # ---- bag & shop ------------------------------------------------

    def use_candy(self) -> str | None:
        if self.candies - self.reserved_items["rare_candy"] <= 0:
            return None
        if not self.companion.hatched:
            return t("ev.candy_need")
        self.candies -= 1
        self.companion.bonus += int(self.graduate_total() * CANDY_VALUE_FRACTION)
        self.save()
        return t("ev.candy_used")

    def use_mint(self) -> str | None:
        if self.mints - self.reserved_items["mint"] <= 0:
            return None
        if not self.companion.hatched:
            return t("ev.mint_need")
        self.mints -= 1
        old = self.companion.nature
        choices = [n for n in NATURES if n != old]
        self.companion.nature = self.rng.choice(choices)
        if self.companion.uuid:
            self.collection[self.companion.uuid] = self._companion_collection_row(
                graduated=False)
        self.save()
        return t("ev.mint_used", old=tr_nature(old), new=tr_nature(self.companion.nature))

    def buy(self, item: str, lifetime_tokens: int) -> str:
        price = SHOP_PRICES.get(item)
        if price is None:
            return t("ev.unknown_item")
        if self.currency(lifetime_tokens) < price:
            return t("ev.too_poor")
        self.spent += price

        if item == "rare_candy":
            self.candies += 1
            msg = t("ev.bought", item=t("item.rare_candy"))
        elif item == "mint":
            self.mints += 1
            msg = t("ev.bought", item=t("item.mint"))
        elif item == "shiny_charm":
            self.shiny_charms += 1
            msg = t("ev.charm_bought", odds=f"{self.shiny_odds():.0f}")
        else:
            floor = EGG_FLOORS.get(item)
            if self.companion.uuid:
                # Buying a fresh egg is an explicit discard, not a graduation.
                self.collection.pop(self.companion.uuid, None)
            self.companion = Companion(
                anchor=lifetime_tokens,
                egg_floor=list(floor) if floor else None,
            )
            msg = t("ev.egg_bought", item=t(f"item.{item}"))
        self.save()
        return msg

    def shiny_odds(self) -> float:
        return BASE_SHINY_ODDS * (SHINY_CHARM_FACTOR ** self.shiny_charms)

    # ---- multiplayer ownership ------------------------------------

    def _companion_collection_row(self, graduated: bool) -> dict:
        c = self.companion
        path = list(c.path)
        current = c.species_id or (path[0] if path else 0)
        return {
            "id": c.uuid,
            "baseSpeciesId": path[0] if path else current,
            "currentSpeciesId": path[-1] if graduated and path else current,
            "finalSpeciesId": path[-1] if path else current,
            "evolutionPath": path if graduated else path[:c.stage + 1],
            "plannedPath": path,
            "stageIndex": len(path) - 1 if graduated and path else c.stage,
            "shiny": bool(c.shiny),
            "nature": c.nature.lower() if c.nature else None,
            "rarity": "veryRare" if c.rarity == "Very Rare" else c.rarity.lower(),
            "caughtAtMs": _iso_to_ms(c.born_at),
            "originalTrainerId": c.original_trainer or None,
            "originalPlatform": c.original_platform or "windows",
            "graduated": bool(graduated),
        }

    def set_reservations(self, pokemon_ids, tokens: int, items=None) -> None:
        with self._lock:
            self.reserved_pokemon = set(pokemon_ids)
            self.reserved_tokens = max(0, int(tokens))
            self.reserved_items = {
                "rare_candy": max(0, int(getattr(items, "rare_candy", 0))),
                "mint": max(0, int(getattr(items, "mint", 0))),
                "shiny_charm": max(0, int(getattr(items, "shiny_charm", 0))),
            }

    def apply_trade(self, applied, lifetime_tokens: int) -> None:
        """Apply one journal-certified trade to the native game exactly once.

        Idempotency is owned by TradeLedger.completed_trade_ids. This method is
        deliberately a pure projection of that result into the native save.
        """
        with self._lock:
            sent_items = applied.items_sent
            received_items = applied.items_received
            if (self.candies < sent_items.rare_candy
                    or self.mints < sent_items.mint
                    or self.shiny_charms < sent_items.shiny_charm):
                raise ValueError("The item inventory changed before trade commit.")
            removed = set(applied.removed_pokemon)
            for pokemon_id in removed:
                self.collection.pop(pokemon_id, None)
            if self.companion.uuid and self.companion.uuid in removed:
                self.companion = Companion(anchor=lifetime_tokens)

            for mon in applied.received_pokemon:
                self.collection[mon.id] = mon.stored()
                # Receiving a Pokemon discovers every realised form, but does
                # not claim this installation raised it in the catch log.
                realised = mon.evolution_path[:mon.stage_index + 1] or [mon.current_species_id]
                for species_id in realised:
                    entry = self.pokedex.setdefault(species_id,
                                                    {"shiny": False, "count": 0})
                    entry["count"] = max(1, int(entry.get("count") or 0))
                    entry["shiny"] = bool(entry.get("shiny") or mon.shiny)

            self.candies += received_items.rare_candy - sent_items.rare_candy
            self.mints += received_items.mint - sent_items.mint
            self.shiny_charms += received_items.shiny_charm - sent_items.shiny_charm

            self.trade_credits += int(applied.tokens_received) - int(applied.tokens_sent)
            self.reserved_pokemon.difference_update(removed)
            self.reserved_tokens = 0
            self.reserved_items = {"rare_candy": 0, "mint": 0, "shiny_charm": 0}
            self.save()


def _iso_to_ms(text: str) -> int | None:
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except (TypeError, ValueError, OverflowError):
        return None
