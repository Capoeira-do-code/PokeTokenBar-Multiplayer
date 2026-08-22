"""The portable game objects: Pokemon, companion, egg, Pokedex, wallet, trades.

Every type here has a `canonical()` that produces exactly the dict the Swift side
hashes, and a `stored()` where the two differ - display-only extras live outside
the hash so that a peer backfilling sprite names does not look like a state
divergence.

The Swift counterpart is `Sources/PokeTokenBarKit/Model/PortableModel.swift`.
"""

from __future__ import annotations

import uuid as _uuid
from dataclasses import dataclass, field

from . import balance
from .identity import MACOS, WINDOWS


def _valid_uuid(value) -> bool:
    """Ids are UUIDs, and both platforms must agree on that.

    Swift's `UUID(uuidString:)` rejects a non-hex id outright. Python used to
    accept any string, so a malformed id survived a Windows save and then
    silently disappeared when macOS parsed it - which reads as a lost Pokemon
    rather than as the bad data it is.
    """
    if not isinstance(value, str) or not value:
        return False
    try:
        _uuid.UUID(value)
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _clean_int(value, fallback: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else fallback


@dataclass
class TradePokemon:
    """One individually owned Pokemon.

    The `id` is the whole point of this type. Before it, both apps tracked
    ownership as an aggregate - a Pokedex count on Windows, a list of graduation
    records on macOS - and neither can express "this specific Dragonite moved to
    another trainer". Trades, sync and reconciliation all key off this UUID, and
    it is **never** regenerated: a Pokemon that moves between machines keeps the
    id it was born with, which is what makes "at most one current owner"
    checkable at all.
    """

    id: str
    base_species_id: int
    current_species_id: int
    final_species_id: int
    evolution_path: list[int] = field(default_factory=list)
    planned_path: list[int] = field(default_factory=list)
    stage_index: int = 0
    shiny: bool = False
    nature: str | None = None
    rarity: str = balance.COMMON
    caught_at_ms: int | None = None
    original_trainer_id: str | None = None
    original_platform: str = WINDOWS
    # True once the line finished - a Pokedex/catch-log entry rather than the
    # companion currently being raised.
    graduated: bool = False
    # Localised chain names macOS caches on its Dex entries. Display-only, and
    # deliberately outside the content hash: it is backfilled asynchronously from
    # PokeAPI, so hashing it would make two honest peers disagree.
    names: dict[int, dict[str, str]] | None = None

    def canonical(self) -> dict:
        return {
            "id": self.id,
            "baseSpeciesId": self.base_species_id,
            "currentSpeciesId": self.current_species_id,
            "finalSpeciesId": self.final_species_id,
            "evolutionPath": list(self.evolution_path),
            "plannedPath": list(self.planned_path),
            "stageIndex": self.stage_index,
            "shiny": bool(self.shiny),
            "nature": self.nature,
            "rarity": self.rarity,
            "caughtAtMs": self.caught_at_ms,
            "originalTrainerId": self.original_trainer_id,
            "originalPlatform": self.original_platform,
            "graduated": bool(self.graduated),
        }

    def stored(self) -> dict:
        out = self.canonical()
        if self.names:
            out["names"] = {str(k): dict(v) for k, v in self.names.items()}
        return out

    @classmethod
    def from_stored(cls, d: dict) -> "TradePokemon | None":
        if not isinstance(d, dict) or not _valid_uuid(d.get("id")):
            return None
        names = None
        raw_names = d.get("names")
        if isinstance(raw_names, dict):
            names = {}
            for key, sub in raw_names.items():
                try:
                    names[int(key)] = {k: v for k, v in (sub or {}).items()
                                       if isinstance(v, str)}
                except (TypeError, ValueError):
                    continue
            names = names or None
        rarity = d.get("rarity")
        return cls(
            id=d["id"],
            base_species_id=_clean_int(d.get("baseSpeciesId")),
            current_species_id=_clean_int(d.get("currentSpeciesId")),
            final_species_id=_clean_int(d.get("finalSpeciesId")),
            evolution_path=[x for x in (d.get("evolutionPath") or []) if isinstance(x, int)],
            planned_path=[x for x in (d.get("plannedPath") or []) if isinstance(x, int)],
            stage_index=_clean_int(d.get("stageIndex")),
            shiny=bool(d.get("shiny")),
            nature=d.get("nature") if isinstance(d.get("nature"), str) else None,
            rarity=rarity if rarity in balance.RARITIES else balance.COMMON,
            caught_at_ms=d.get("caughtAtMs") if isinstance(d.get("caughtAtMs"), int) else None,
            original_trainer_id=d.get("originalTrainerId"),
            original_platform=d.get("originalPlatform") or WINDOWS,
            graduated=bool(d.get("graduated")),
            names=names,
        )


@dataclass
class ActiveCompanion:
    """The Pokemon currently being raised, expressed portably.

    The progress fraction is what crosses platforms; `native_stage_tokens` rides
    along so a save that goes out and comes back to the *same* platform lands on
    the exact token count it left with, rather than one rounded through ppm.
    """

    pokemon_id: str
    stage_progress_ppm: int = 0
    native_stage_tokens: int | None = None
    native_platform: str | None = None

    def canonical(self) -> dict:
        return {"pokemonId": self.pokemon_id,
                "stageProgressPpm": balance.clamp_ppm(self.stage_progress_ppm)}

    def stored(self) -> dict:
        out = self.canonical()
        out["nativeStageTokens"] = self.native_stage_tokens
        out["nativePlatform"] = self.native_platform
        return out

    @classmethod
    def from_stored(cls, d: dict) -> "ActiveCompanion | None":
        if not isinstance(d, dict) or not d.get("pokemonId"):
            return None
        return cls(d["pokemonId"], balance.clamp_ppm(_clean_int(d.get("stageProgressPpm"))),
                   d.get("nativeStageTokens") if isinstance(d.get("nativeStageTokens"), int) else None,
                   d.get("nativePlatform"))


@dataclass
class Egg:
    """An unhatched egg.

    `tier_floor` is a purchased guarantee and travels with the save - it was paid
    for, and it belongs to the profile rather than the device.
    """

    progress_ppm: int = 0
    tier_floor: str | None = None
    pending_hatch_species_id: int | None = None
    native_tokens: int | None = None
    native_platform: str | None = None

    def canonical(self) -> dict:
        return {
            "progressPpm": balance.clamp_ppm(self.progress_ppm),
            "tierFloor": self.tier_floor,
            "pendingHatchSpeciesId": self.pending_hatch_species_id,
        }

    def stored(self) -> dict:
        out = self.canonical()
        out["nativeTokens"] = self.native_tokens
        out["nativePlatform"] = self.native_platform
        return out

    @classmethod
    def from_stored(cls, d: dict) -> "Egg":
        d = d or {}
        tier = d.get("tierFloor")
        return cls(balance.clamp_ppm(_clean_int(d.get("progressPpm"))),
                   tier if tier in balance.RARITIES else None,
                   d.get("pendingHatchSpeciesId") if isinstance(d.get("pendingHatchSpeciesId"), int) else None,
                   d.get("nativeTokens") if isinstance(d.get("nativeTokens"), int) else None,
                   d.get("nativePlatform"))


@dataclass
class DexRecord:
    """A species the profile has *ever* obtained.

    Separate from the collection on purpose. Trading a Pokemon away removes it
    from the collection; it must not remove the fact that the species was once
    caught, or a trade would silently erase Pokedex completion.
    """

    species_id: int
    shiny: bool = False
    count: int = 0
    first_seen_ms: int | None = None

    def canonical(self) -> dict:
        return {"speciesId": self.species_id, "shiny": bool(self.shiny),
                "count": max(0, self.count), "firstSeenMs": self.first_seen_ms}

    @classmethod
    def from_stored(cls, d: dict) -> "DexRecord":
        d = d or {}
        return cls(_clean_int(d.get("speciesId")), bool(d.get("shiny")),
                   max(0, _clean_int(d.get("count"))),
                   d.get("firstSeenMs") if isinstance(d.get("firstSeenMs"), int) else None)

    @staticmethod
    def merged(a: "DexRecord", b: "DexRecord") -> "DexRecord":
        """Any device having seen it shiny makes it shiny; highest count wins.

        Both directions of a merge give the same answer.
        """
        seen = [x for x in (a.first_seen_ms, b.first_seen_ms) if x is not None]
        return DexRecord(a.species_id, a.shiny or b.shiny,
                         max(a.count, b.count), min(seen) if seen else None)


@dataclass
class Inventory:
    rare_candy: int = 0
    mint: int = 0
    shiny_charm: int = 0

    @property
    def is_empty(self) -> bool:
        return self.rare_candy == 0 and self.mint == 0 and self.shiny_charm == 0

    def added(self, other: "Inventory") -> "Inventory":
        return Inventory(self.rare_candy + other.rare_candy,
                         self.mint + other.mint,
                         self.shiny_charm + other.shiny_charm)

    def subtracting(self, other: "Inventory") -> "Inventory":
        return Inventory(max(0, self.rare_candy - other.rare_candy),
                         max(0, self.mint - other.mint),
                         max(0, self.shiny_charm - other.shiny_charm))

    def covers(self, other: "Inventory") -> bool:
        return (self.rare_candy >= other.rare_candy
                and self.mint >= other.mint
                and self.shiny_charm >= other.shiny_charm)

    def canonical(self) -> dict:
        return {"rareCandy": max(0, self.rare_candy), "mint": max(0, self.mint),
                "shinyCharm": max(0, self.shiny_charm)}

    @classmethod
    def from_stored(cls, d: dict) -> "Inventory":
        d = d or {}
        return cls(max(0, _clean_int(d.get("rareCandy"))),
                   max(0, _clean_int(d.get("mint"))),
                   max(0, _clean_int(d.get("shinyCharm"))))


@dataclass
class Wallet:
    """The game-currency ledger.

    **These are PokeTokenBar game tokens.** They are not Claude, Codex, OpenAI or
    Anthropic account credits, and moving them between trainers does not touch
    any provider's usage counters or billing. `earned` is the only field that
    tracks real coding usage, and trading can never change it - that is why
    `trade_received`/`trade_sent` are separate columns rather than adjustments to
    `earned`.
    """

    earned: int = 0
    shop_spent: int = 0
    trade_received: int = 0
    trade_sent: int = 0
    adjustments: int = 0

    @property
    def spendable(self) -> int:
        """What the shop may spend.

        Never negative: reconciliation reverts whatever it must to keep this
        true (see `reconciler`).
        """
        return (self.earned - self.shop_spent + self.trade_received
                - self.trade_sent + self.adjustments)

    @property
    def trade_credits(self) -> int:
        """Net effect of trading, which the native saves fold into one field."""
        return self.trade_received - self.trade_sent

    def canonical(self) -> dict:
        return {"earned": self.earned, "shopSpent": self.shop_spent,
                "tradeReceived": self.trade_received, "tradeSent": self.trade_sent,
                "adjustments": self.adjustments}

    @classmethod
    def from_stored(cls, d: dict) -> "Wallet":
        d = d or {}
        return cls(_clean_int(d.get("earned")), _clean_int(d.get("shopSpent")),
                   _clean_int(d.get("tradeReceived")), _clean_int(d.get("tradeSent")),
                   _clean_int(d.get("adjustments")))


@dataclass
class TradeRecord:
    """A completed trade, kept for the user's own record.

    Note what is *not* here: no tunnel URL, no invite code, no endpoint. Those
    are transport details with bearer-credential value, and writing them into a
    file that gets exported and shared would outlive the session they belonged
    to.
    """

    trade_id: str
    committed_at_ms: int = 0
    remote_trainer_id: str | None = None
    remote_display_name: str = ""
    pokemon_sent: list[str] = field(default_factory=list)
    pokemon_received: list[str] = field(default_factory=list)
    tokens_sent: int = 0
    tokens_received: int = 0
    protocol_version: int = 1
    items_sent: Inventory = field(default_factory=Inventory)
    items_received: Inventory = field(default_factory=Inventory)

    def canonical(self) -> dict:
        value = {
            "tradeId": self.trade_id,
            "committedAtMs": self.committed_at_ms,
            "remoteTrainerId": self.remote_trainer_id,
            "remoteDisplayName": self.remote_display_name,
            "pokemonSent": sorted(self.pokemon_sent),
            "pokemonReceived": sorted(self.pokemon_received),
            "tokensSent": self.tokens_sent,
            "tokensReceived": self.tokens_received,
            "protocolVersion": self.protocol_version,
        }
        # Preserve schema-v1 payload hashes for historical records. Item fields
        # are an additive v1 extension and only enter the canonical bytes when
        # an item actually moved.
        if not self.items_sent.is_empty or not self.items_received.is_empty:
            value["itemsSent"] = self.items_sent.canonical()
            value["itemsReceived"] = self.items_received.canonical()
        return value

    @classmethod
    def from_stored(cls, d: dict) -> "TradeRecord | None":
        if not isinstance(d, dict) or not d.get("tradeId"):
            return None
        return cls(d["tradeId"], _clean_int(d.get("committedAtMs")),
                   d.get("remoteTrainerId"), d.get("remoteDisplayName") or "",
                   [x for x in (d.get("pokemonSent") or []) if isinstance(x, str)],
                   [x for x in (d.get("pokemonReceived") or []) if isinstance(x, str)],
                   _clean_int(d.get("tokensSent")), _clean_int(d.get("tokensReceived")),
                   _clean_int(d.get("protocolVersion"), 1),
                   Inventory.from_stored(d.get("itemsSent") or {}),
                   Inventory.from_stored(d.get("itemsReceived") or {}))
