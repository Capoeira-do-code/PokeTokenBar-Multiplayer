"""Typed builders and readers for event payloads.

Free functions over plain dicts rather than a class per event: the payload has
to stay an open canonical object so an older build can carry an unknown event
through a sync without dropping fields it cannot interpret.

The Swift counterpart is `Sources/PokeTokenBarKit/Ledger/EventPayloads.swift`.
"""

from __future__ import annotations

from dataclasses import dataclass

from .canonical import derive_uuid
from .model import Inventory, TradePokemon


@dataclass
class UsageContribution:
    """One unit of coding usage, identified so it can only ever be counted once.

    Two installations can see the same Claude or Codex logs - a synced folder, a
    restored backup, the same account on two machines reading a shared drive. If
    both simply added what they saw, the profile would earn double for work that
    happened once.

    The id is derived from the *provider's own* record identity, not from
    anything local. Both apps already de-duplicate Claude by
    `(message.id, requestId)`, so two machines looking at the same call
    independently arrive at the same id.
    """

    id: str
    amount: int

    def canonical(self) -> dict:
        return {"id": self.id, "amount": max(0, self.amount)}

    @classmethod
    def from_stored(cls, d: dict) -> "UsageContribution | None":
        if not isinstance(d, dict) or not d.get("id"):
            return None
        amount = d.get("amount")
        return cls(d["id"], max(0, amount if isinstance(amount, int) else 0))

    @staticmethod
    def claude(message_id: str, request_id: str, amount: int) -> "UsageContribution":
        return UsageContribution(
            derive_uuid("ptb.usage.v1", f"claude|{message_id}|{request_id}"),
            max(0, amount))

    @staticmethod
    def codex(session_id: str, cumulative_input: int, cumulative_output: int,
              cumulative_cached: int, amount: int) -> "UsageContribution":
        """Codex identity: session plus the cumulative counters the event reported.

        File paths are deliberately excluded - they are machine-specific, which
        is exactly what would break cross-device de-duplication.
        """
        name = (f"codex|{session_id}|{cumulative_input}|{cumulative_output}"
                f"|{cumulative_cached}")
        return UsageContribution(derive_uuid("ptb.usage.v1", name), max(0, amount))

    @staticmethod
    def device_local(device_id: str, provider: str, marker: str,
                     amount: int) -> "UsageContribution":
        """Fallback for a provider with no stable per-call identity.

        Scoped to the device so it can never collide with another machine's
        observation - which means it also cannot de-duplicate against one. That
        is the honest outcome: better to count separate work twice than to merge
        two unrelated events.
        """
        name = f"local|{device_id}|{provider}|{marker}"
        return UsageContribution(derive_uuid("ptb.usage.v1", name), max(0, amount))


# ---- usage ---------------------------------------------------------------

def usage_accrued(contributions: list[UsageContribution], provider: str) -> dict:
    return {
        "provider": provider,
        "amount": sum(max(0, c.amount) for c in contributions),
        "contributions": [c.canonical() for c in sorted(contributions, key=lambda c: c.id)],
    }


def contributions_in(payload: dict) -> list[UsageContribution]:
    out = []
    for raw in (payload or {}).get("contributions") or []:
        parsed = UsageContribution.from_stored(raw)
        if parsed is not None:
            out.append(parsed)
    return out


def usage_compacted(amount: int, replaced_events: int) -> dict:
    return {"amount": amount, "replacedEvents": replaced_events}


# ---- Pokemon lifecycle ---------------------------------------------------

def pokemon_hatched(pokemon: TradePokemon) -> dict:
    """The *result* of a hatch, never the inputs to one.

    Peers replay this verbatim. If each device re-rolled from a seed, one hatch
    would become a different Pokemon on every machine and no two would agree on
    a state hash.
    """
    return {"pokemon": pokemon.stored()}


def pokemon_in(payload: dict, key: str = "pokemon") -> TradePokemon | None:
    return TradePokemon.from_stored((payload or {}).get(key) or {})


def pokemon_evolved(pokemon_id: str, to_species_id: int, stage_index: int,
                    path: list[int]) -> dict:
    return {"pokemonId": pokemon_id, "toSpeciesId": to_species_id,
            "stageIndex": stage_index, "path": list(path)}


def pokemon_graduated(pokemon_id: str, final_species_id: int, at_ms: int) -> dict:
    return {"pokemonId": pokemon_id, "finalSpeciesId": final_species_id, "atMs": at_ms}


def pokemon_discarded(pokemon_id: str, reason: str) -> dict:
    """A companion thrown away by buying a fresh egg.

    Not a graduation: the Pokedex is untouched, matching what both apps do.
    """
    return {"pokemonId": pokemon_id, "reason": reason}


def pokemon_progressed(pokemon_id: str, amount: int, stage_index_after: int,
                       stage_progress_ppm_after: int) -> dict:
    """Progress applied to a companion, carrying the *resulting* position.

    The resulting fraction is recorded rather than recomputed for the same reason
    hatch results are: the two platforms have different stage thresholds, and a
    peer replaying this must land where the originating device actually landed.
    """
    from . import balance
    return {"pokemonId": pokemon_id, "amount": amount,
            "stageIndexAfter": stage_index_after,
            "stageProgressPpmAfter": balance.clamp_ppm(stage_progress_ppm_after)}


def pokemon_pinned(species_id: int | None) -> dict:
    return {"speciesId": species_id}


# ---- shop & items --------------------------------------------------------

def shop_purchased(purchase_id: str, item: str, price: int,
                   egg_tier: str | None = None) -> dict:
    return {"purchaseId": purchase_id, "item": item, "price": price,
            "eggTier": egg_tier}


def shop_purchase_reverted(purchase_id: str, reason: str) -> dict:
    return {"purchaseId": purchase_id, "reason": reason}


def item_used(item: str, count: int, *, pokemon_id: str | None = None,
              nature_after: str | None = None) -> dict:
    payload = {"item": item, "count": max(1, count)}
    if pokemon_id is not None:
        payload["pokemonId"] = pokemon_id
    if nature_after is not None:
        payload["natureAfter"] = nature_after
    return payload


def item_granted(grant_id: str, item: str, count: int) -> dict:
    return {"grantId": grant_id, "item": item, "count": max(1, count)}


# ---- trade ---------------------------------------------------------------

def trade_committed(trade_id: str, proposal_hash: str, removed: list[str],
                    received: list[TradePokemon], tokens_sent: int,
                    tokens_received: int, remote_trainer_id: str | None,
                    remote_display_name: str, commit_certificate_hex: str,
                    known_watermarks, protocol_version: int,
                    committed_at_ms: int, items_sent=None,
                    items_received=None) -> dict:
    """Everything another device needs to reconcile around a finished trade.

    `knownWatermarks` is the load-bearing field. It records what the trading
    device had already merged at the moment it committed, which is how a stale
    peer later tells apart "progress that went away with the Pokemon" from
    "progress I earned that the trading device never saw" - only the latter
    becomes recovery XP.
    """
    return {
        "tradeId": trade_id,
        "proposalHash": proposal_hash,
        "pokemonRemoved": sorted(removed),
        "pokemonReceived": [p.stored() for p in sorted(received, key=lambda p: p.id)],
        "tokensSent": tokens_sent,
        "tokensReceived": tokens_received,
        "itemsSent": (items_sent or Inventory()).canonical(),
        "itemsReceived": (items_received or Inventory()).canonical(),
        "remoteTrainerId": remote_trainer_id,
        "remoteDisplayName": remote_display_name,
        "commitCertificate": commit_certificate_hex,
        "knownWatermarks": known_watermarks.canonical(),
        "protocolVersion": protocol_version,
        "committedAtMs": committed_at_ms,
    }


def trade_prepared(trade_id: str, proposal_hash: str, reserved_pokemon: list[str],
                   reserved_tokens: int, reserved_items=None) -> dict:
    return {"tradeId": trade_id, "proposalHash": proposal_hash,
            "reservedPokemon": sorted(reserved_pokemon),
            "reservedTokens": reserved_tokens,
            "reservedItems": (reserved_items or Inventory()).canonical()}


# ---- currency & recovery -------------------------------------------------

def currency_adjustment(amount: int, reason: str) -> dict:
    return {"amount": amount, "reason": reason}


def progression_recovery(amount: int, applied_to_pokemon_id: str | None,
                         applied_to_egg: bool) -> dict:
    """Consumes pending recovery credit and puts it into a live companion."""
    return {"amount": amount, "appliedToPokemonId": applied_to_pokemon_id,
            "appliedToEgg": applied_to_egg}


# ---- devices -------------------------------------------------------------

def device_paired(device) -> dict:
    return {"device": device.canonical()}


def device_revoked(device_id: str, reason: str) -> dict:
    return {"deviceId": device_id, "reason": reason}
