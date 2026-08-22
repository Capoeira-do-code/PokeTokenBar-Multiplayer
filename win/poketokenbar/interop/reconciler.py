"""Folds a ledger into the one game state every peer must agree on.

The whole design rests on refusing to answer "which save is newer". Two machines
used independently for a week both hold real progress, and picking a winner
throws half of it away. Instead each domain gets an explicit rule:

    coding usage      union of unique contribution ids
    Pokedex history   union - a trade never un-discovers a species
    trade history     union by tradeId
    committed trades  authoritative; they bind another trainer
    owned Pokemon     ever-created minus ever-removed, keyed by immutable UUID
    inventory         rebuilt from purchase/grant/use events
    game currency     rebuilt from the ledger, floored at zero by reverting
    UI preferences    never here - they stay device-local

Every pass is order-independent: they compute over *sets*, so two peers that
received the same events in different orders still land on the same bytes.

The Swift counterpart is `Sources/PokeTokenBarKit/Ledger/Reconciler.swift`, and
`tests/test_cross_platform.py` pins the two to the same state hash.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import balance, event as ev, payloads
from .canonical import tagged_hash_hex
from .event import SyncEvent, Watermarks
from .event_ledger import EventLedger
from .identity import MACOS, DeviceRecord
from .model import (ActiveCompanion, DexRecord, Egg, Inventory, TradePokemon,
                    TradeRecord, Wallet)

# note kinds
POKEMON_TRADED_ELSEWHERE = "pokemonTradedElsewhere"
PROGRESSION_RECOVERED = "progressionRecovered"
PURCHASE_REVERTED = "purchaseReverted"
ACTIVE_COMPANION_REPLACED = "activeCompanionReplaced"
DUPLICATE_USAGE_IGNORED = "duplicateUsageIgnored"
PROFILE_MISMATCH = "profileMismatch"


@dataclass
class ReconciliationNote:
    """Something reconciliation had to decide, in words a player can act on.

    Surfaced in the sync preview. A merge that silently reverts a purchase or
    deletes a Pokemon is indistinguishable from a bug, so every non-obvious
    outcome leaves one of these behind.
    """

    kind: str
    message: str
    subject_id: str | None = None
    amount: int | None = None

    def canonical(self) -> dict:
        return {"kind": self.kind, "message": self.message,
                "subjectId": self.subject_id, "amount": self.amount}


@dataclass
class GameState:
    """The shared game state, derived from the ledger and nothing else.

    This is the value two peers compare hashes over. It contains only what is
    *shared*: no window position, no floating-pet coordinates, no chosen UI
    language, no filesystem paths, and nothing sourced from a coding session
    beyond the anonymous contribution ids that make usage countable once.
    """

    profile_id: str
    collection: dict[str, TradePokemon] = field(default_factory=dict)
    dex: dict[int, DexRecord] = field(default_factory=dict)
    wallet: Wallet = field(default_factory=Wallet)
    inventory: Inventory = field(default_factory=Inventory)
    active_pokemon_id: str | None = None
    active_stage_progress_ppm: int = 0
    egg: Egg | None = None
    pinned_species_id: int | None = None
    trades: dict[str, TradeRecord] = field(default_factory=dict)
    devices: dict[str, DeviceRecord] = field(default_factory=dict)
    # Legitimate progression that lost its Pokemon and has not been re-homed
    # yet. Carried in the shared state so both peers agree it is owed.
    pending_recovery_xp: int = 0
    # Advisory, and excluded from the hash - two peers can word things
    # differently without that meaning their game states disagree.
    notes: list[ReconciliationNote] = field(default_factory=list)
    # Also excluded: derivable from the ledger, so hashing it would only add a
    # second way to disagree.
    reverted_purchase_ids: set = field(default_factory=set)

    def canonical(self) -> dict:
        """Every collection sorted, so two peers holding the same facts
        serialize the same bytes regardless of insertion order."""
        return {
            "profileId": self.profile_id,
            "collection": [p.canonical() for p in
                           sorted(self.collection.values(), key=lambda p: p.id)],
            "dex": [r.canonical() for r in
                    sorted(self.dex.values(), key=lambda r: r.species_id)],
            "wallet": self.wallet.canonical(),
            "inventory": self.inventory.canonical(),
            "activePokemonId": self.active_pokemon_id,
            "activeStageProgressPpm": self.active_stage_progress_ppm,
            "egg": self.egg.canonical() if self.egg else None,
            "pinnedSpeciesId": self.pinned_species_id,
            "trades": [t.canonical() for t in
                       sorted(self.trades.values(), key=lambda t: t.trade_id)],
            "devices": [d.canonical() for d in
                        sorted(self.devices.values(), key=lambda d: d.device_id)],
            "pendingRecoveryXp": self.pending_recovery_xp,
        }

    def state_hash(self) -> str:
        """What the two peers exchange and must agree on before either commits."""
        return tagged_hash_hex("ptb.state.v1", self.canonical())

    # ---- invariants ----------------------------------------------------

    def violated_invariants(self) -> list[str]:
        """Checks that must hold after any import, trade or sync.

        Returned rather than asserted so callers can refuse to *commit* a merge
        that would violate one, instead of crashing on a state already on disk.
        """
        bad = []
        if self.wallet.spendable < 0:
            bad.append("walletNonNegative")
        if any(key != mon.id for key, mon in self.collection.items()):
            bad.append("singleOwnerPerPokemon")
        for mon in self.collection.values():
            if mon.graduated and mon.final_species_id not in self.dex:
                bad.append("dexNeverShrinksBelowCollection")
                break
        if self.active_pokemon_id and self.active_pokemon_id not in self.collection:
            bad.append("activePokemonIsOwned")
        inv = self.inventory
        if inv.rare_candy < 0 or inv.mint < 0 or inv.shiny_charm < 0:
            bad.append("inventoryNonNegative")
        return bad

    @property
    def live_companions(self) -> list[TradePokemon]:
        return sorted((p for p in self.collection.values() if not p.graduated),
                      key=lambda p: p.id)

    @property
    def shiny_count(self) -> int:
        return sum(1 for p in self.collection.values() if p.shiny)


@dataclass
class _Ownership:
    ever_existed: dict[str, TradePokemon] = field(default_factory=dict)
    traded_away: dict[str, SyncEvent] = field(default_factory=dict)
    discarded: set = field(default_factory=set)

    @property
    def owned(self) -> set:
        return set(self.ever_existed) - set(self.traded_away) - self.discarded


def reconcile(ledger: EventLedger, profile_id: str) -> GameState:
    state = GameState(profile_id=profile_id)
    events = ledger.ordered()

    _apply_usage(events, ledger, state)
    ownership = _apply_ownership(events, state)
    _apply_pokemon_lifecycle(events, ownership, state)
    _apply_pokemon_item_effects(events, ownership, state)
    _apply_dex(events, state)
    _apply_recovery(events, ownership, state)
    _apply_trades_and_shop(events, state)
    _apply_inventory(events, state)
    _apply_devices(events, state)
    _apply_active(events, ownership, state)
    _apply_pin(events, state)
    return state


def _apply_pokemon_lifecycle(events, ownership: _Ownership,
                             state: GameState) -> None:
    """Project evolution/graduation events onto the owned collection."""
    for event in sorted(events, key=SyncEvent.order_key):
        pokemon_id = event.payload.get("pokemonId")
        if pokemon_id not in ownership.owned:
            continue
        mon = state.collection.get(pokemon_id)
        if mon is None:
            continue
        if event.type == ev.POKEMON_EVOLVED:
            stage = max(0, int(event.payload.get("stageIndex") or 0))
            species = int(event.payload.get("toSpeciesId") or 0)
            path = [x for x in event.payload.get("path") or [] if isinstance(x, int)]
            mon.stage_index = stage
            if species > 0:
                mon.current_species_id = species
            if path:
                mon.evolution_path = path
        elif event.type == ev.POKEMON_GRADUATED:
            mon.graduated = True
            species = int(event.payload.get("finalSpeciesId") or 0)
            if species > 0:
                mon.current_species_id = species
                mon.final_species_id = species
            mon.stage_index = max(mon.stage_index, len(mon.evolution_path) - 1)


def _apply_pokemon_item_effects(events, ownership: _Ownership,
                                state: GameState) -> None:
    """Replay deterministic item results, never the random action itself."""
    for event in sorted(events, key=SyncEvent.order_key):
        if event.type != ev.ITEM_USED:
            continue
        pokemon_id = event.payload.get("pokemonId")
        if pokemon_id not in ownership.owned:
            continue
        mon = state.collection.get(pokemon_id)
        nature = event.payload.get("natureAfter")
        if mon is not None and isinstance(nature, str) and nature:
            mon.nature = nature


# ---- usage ---------------------------------------------------------------

def _apply_usage(events, ledger: EventLedger, state: GameState) -> None:
    """Union of unique contribution ids.

    Where the same id turns up twice with different amounts, the larger wins: a
    streaming call is logged repeatedly as its output grows, and the biggest
    observation is the finished one. Both apps' own log readers already resolve
    it this way.
    """
    by_contribution: dict[str, int] = {}
    duplicates = 0
    for event in events:
        if event.type != ev.USAGE_ACCRUED:
            continue
        for contribution in payloads.contributions_in(event.payload):
            if contribution.id in by_contribution:
                duplicates += 1
                by_contribution[contribution.id] = max(
                    by_contribution[contribution.id], contribution.amount)
            else:
                by_contribution[contribution.id] = contribution.amount

    earned = sum(by_contribution.values()) + ledger.compacted_usage
    for event in events:
        if event.type == ev.USAGE_COMPACTED:
            earned += int(event.payload.get("amount") or 0)
    state.wallet.earned = earned

    if duplicates:
        state.notes.append(ReconciliationNote(
            DUPLICATE_USAGE_IGNORED,
            f"{duplicates} coding usage record(s) were seen by more than one "
            "device and counted once.", amount=duplicates))


# ---- ownership -----------------------------------------------------------

def _apply_ownership(events, state: GameState) -> _Ownership:
    """Ownership as a set computation, not a replay.

    Deliberately order-independent: a trade event can arrive before the hatch
    that created the Pokemon it removes, because they came from different
    devices. Computing "ever existed minus ever removed" gives the same answer
    either way, which a sequential replay would not.
    """
    own = _Ownership()

    for event in events:
        if event.type == ev.POKEMON_HATCHED:
            mon = payloads.pokemon_in(event.payload)
            if mon:
                own.ever_existed[mon.id] = mon
        elif event.type == ev.TRADE_COMMITTED:
            for raw in event.payload.get("pokemonReceived") or []:
                mon = TradePokemon.from_stored(raw)
                if mon:
                    own.ever_existed[mon.id] = mon

    # Removals in their own pass so they cannot depend on arrival order.
    for event in events:
        if event.type == ev.TRADE_COMMITTED:
            for raw in event.payload.get("pokemonRemoved") or []:
                if isinstance(raw, str):
                    own.traded_away[raw] = event
        elif event.type == ev.POKEMON_DISCARDED:
            target = event.payload.get("pokemonId")
            if isinstance(target, str):
                own.discarded.add(target)

    # Evolutions and graduations mutate what survived.
    for event in sorted(events, key=SyncEvent.order_key):
        target = event.payload.get("pokemonId")
        mon = own.ever_existed.get(target) if isinstance(target, str) else None
        if mon is None:
            continue
        if event.type == ev.POKEMON_EVOLVED:
            mon.current_species_id = event.payload.get("toSpeciesId", mon.current_species_id)
            mon.stage_index = event.payload.get("stageIndex", mon.stage_index)
            path = event.payload.get("path") or []
            if path:
                mon.evolution_path = list(path)
        elif event.type == ev.POKEMON_GRADUATED:
            mon.graduated = True
            mon.final_species_id = event.payload.get("finalSpeciesId", mon.final_species_id)
            mon.current_species_id = mon.final_species_id
            if mon.caught_at_ms is None:
                mon.caught_at_ms = event.payload.get("atMs")

    for pokemon_id in own.owned:
        state.collection[pokemon_id] = own.ever_existed[pokemon_id]
    return own


# ---- Pokedex history -----------------------------------------------------

def _apply_dex(events, state: GameState) -> None:
    """Union, and only ever union.

    Trading a Dragonite away removes it from the collection; it must not remove
    the fact that Dratini, Dragonair and Dragonite were once obtained, or a trade
    would silently roll back Pokedex completion.
    """
    def record(species_id, shiny: bool, at_ms) -> None:
        if not isinstance(species_id, int) or species_id <= 0:
            return
        existing = state.dex.get(species_id)
        if existing is None:
            state.dex[species_id] = DexRecord(species_id, shiny, 1, at_ms)
            return
        seen = [x for x in (existing.first_seen_ms, at_ms) if isinstance(x, int)]
        state.dex[species_id] = DexRecord(species_id, existing.shiny or shiny,
                                          existing.count + 1,
                                          min(seen) if seen else None)

    for event in sorted(events, key=SyncEvent.order_key):
        if event.type == ev.POKEMON_HATCHED:
            mon = payloads.pokemon_in(event.payload)
            if mon:
                # Every form the Pokemon has actually reached counts as
                # obtained, not just the one it hatched as. A companion that
                # arrives mid-line - imported, or received in a trade - has
                # genuinely been each of its earlier forms, and recording only
                # the base would drop them from the Pokedex the moment it was
                # traded away.
                realised = (mon.evolution_path[:mon.stage_index + 1]
                            if mon.evolution_path else [mon.base_species_id])
                at_ms = mon.caught_at_ms if mon.caught_at_ms is not None else event.timestamp_ms
                for species in realised:
                    record(species, mon.shiny, at_ms)
        elif event.type == ev.POKEMON_EVOLVED:
            target = event.payload.get("pokemonId")
            mon = state.collection.get(target) if isinstance(target, str) else None
            record(event.payload.get("toSpeciesId"), bool(mon and mon.shiny),
                   event.timestamp_ms)
        elif event.type == ev.TRADE_COMMITTED:
            # A received Pokemon's whole realised line counts as discovered.
            for raw in event.payload.get("pokemonReceived") or []:
                mon = TradePokemon.from_stored(raw)
                if not mon:
                    continue
                for species in mon.evolution_path:
                    record(species, mon.shiny,
                           mon.caught_at_ms if mon.caught_at_ms is not None else event.timestamp_ms)


# ---- stale progression -> recovery XP ------------------------------------

def _apply_recovery(events, own: _Ownership, state: GameState) -> None:
    """Turn progress that lost its Pokemon into credit for a live one.

    The distinction that matters: progress the *trading* device had already
    counted went away with the Pokemon and must not come back, or currency and
    progression would be duplicated across the trade. Progress the trading device
    had never seen - earned on a stale peer after the trade happened, in its own
    timeline - is legitimate coding work that simply landed on a Pokemon that no
    longer exists.

    `knownWatermarks` on the commit event separates the two without any appeal to
    wall-clock time: if the committing device's vector already covered that
    progression event, it was accounted for; if not, it was not.

    A discarded Pokemon earns nothing back. Buying a fresh egg already means
    "throw this one away, growth included" on both platforms.
    """
    owned = own.owned
    recovered = 0
    affected = set()

    for event in events:
        if event.type != ev.POKEMON_PROGRESSED:
            continue
        target = event.payload.get("pokemonId")
        if not isinstance(target, str) or target in owned:
            continue
        trade = own.traded_away.get(target)
        if trade is None:
            continue                          # discarded earns nothing
        vector = Watermarks.from_canonical(trade.payload.get("knownWatermarks"))
        if vector.covers(event):
            continue                          # already priced into the trade
        recovered += max(0, int(event.payload.get("amount") or 0))
        affected.add(target)

    consumed = sum(max(0, int(e.payload.get("amount") or 0))
                   for e in events if e.type == ev.PROGRESSION_RECOVERY)
    state.pending_recovery_xp = max(0, recovered - consumed)

    for pokemon_id in sorted(affected):
        state.notes.append(ReconciliationNote(
            POKEMON_TRADED_ELSEWHERE,
            "A Pokemon was traded away from another device while this one was "
            "offline, so it has been removed here.", subject_id=pokemon_id))
    if state.pending_recovery_xp > 0:
        state.notes.append(ReconciliationNote(
            PROGRESSION_RECOVERED,
            f"{state.pending_recovery_xp} tokens of progress made on a Pokemon "
            "that had already been traded away will be transferred to your "
            "current Pokemon.", amount=state.pending_recovery_xp))


# ---- trades, then the shop -----------------------------------------------

def _apply_trades_and_shop(events, state: GameState) -> None:
    """Committed trades bind another trainer, so they are applied first and
    never rolled back. Purchases are then replayed against what is left, and any
    that no longer fit are reverted.

    Purchases are ordered by `(device_id, device_sequence)` - the same canonical
    order used everywhere else. Wall-clock time is deliberately not consulted: a
    device with a wrong date would otherwise get to decide whose purchase
    survives.

    Only as many purchases are reverted as it takes to reach a non-negative
    balance. Two devices that each bought something affordable both keep it.
    """
    sent = received = 0
    for event in events:
        if event.type != ev.TRADE_COMMITTED:
            continue
        trade_id = event.payload.get("tradeId")
        if not isinstance(trade_id, str) or trade_id in state.trades:
            # Union by tradeId: the same commit replayed from two peers is one
            # trade, and applying it twice is what would duplicate currency.
            continue
        tokens_sent = max(0, int(event.payload.get("tokensSent") or 0))
        tokens_received = max(0, int(event.payload.get("tokensReceived") or 0))
        items_sent = Inventory.from_stored(event.payload.get("itemsSent") or {})
        items_received = Inventory.from_stored(event.payload.get("itemsReceived") or {})
        sent += tokens_sent
        received += tokens_received
        state.trades[trade_id] = TradeRecord(
            trade_id,
            int(event.payload.get("committedAtMs") or event.timestamp_ms),
            event.payload.get("remoteTrainerId"),
            event.payload.get("remoteDisplayName") or "",
            [x for x in (event.payload.get("pokemonRemoved") or []) if isinstance(x, str)],
            [m.id for m in (TradePokemon.from_stored(r)
                            for r in event.payload.get("pokemonReceived") or []) if m],
            tokens_sent, tokens_received,
            int(event.payload.get("protocolVersion") or 1),
            items_sent, items_received)

    state.wallet.trade_sent = sent
    state.wallet.trade_received = received

    for event in events:
        if event.type == ev.CURRENCY_ADJUSTMENT:
            state.wallet.adjustments += int(event.payload.get("amount") or 0)

    explicitly_reverted = {
        event.payload["purchaseId"] for event in events
        if event.type == ev.SHOP_PURCHASE_REVERTED
        and isinstance(event.payload.get("purchaseId"), str)
    }

    spent = 0
    auto_reverted = []
    for event in sorted(events, key=SyncEvent.order_key):
        if event.type != ev.SHOP_PURCHASED:
            continue
        purchase_id = event.payload.get("purchaseId")
        if not isinstance(purchase_id, str) or purchase_id in explicitly_reverted:
            continue
        price = max(0, int(event.payload.get("price") or 0))
        state.wallet.shop_spent = spent + price
        if state.wallet.spendable < 0:
            auto_reverted.append((purchase_id, event.payload.get("item") or "", price))
            continue                          # leave `spent` where it was
        spent += price
    state.wallet.shop_spent = spent
    state.reverted_purchase_ids = explicitly_reverted | {p[0] for p in auto_reverted}

    for purchase_id, item, price in auto_reverted:
        state.notes.append(ReconciliationNote(
            PURCHASE_REVERTED,
            f"The {item} purchase was reverted because {price} game tokens had "
            "already been committed in a trade from another device.",
            subject_id=purchase_id, amount=price))


# ---- inventory -----------------------------------------------------------

def _apply_inventory(events, state: GameState) -> None:
    """Rebuilt from events rather than carried as a count, so a reverted purchase
    takes its item with it without anyone having to remember to subtract one."""
    counts: dict[str, int] = {}
    seen_grants = set()
    seen_trades = set()

    for event in sorted(events, key=SyncEvent.order_key):
        if event.type == ev.SHOP_PURCHASED:
            purchase_id = event.payload.get("purchaseId")
            if purchase_id in state.reverted_purchase_ids:
                continue
            item = event.payload.get("item") or ""
            if item.startswith("egg"):
                continue                      # eggs are an action, not stock
            counts[item] = counts.get(item, 0) + 1
        elif event.type == ev.ITEM_GRANTED:
            # Grants carry their own id so the same limit window paying out on
            # two devices is still one candy.
            grant_id = event.payload.get("grantId")
            if not grant_id or grant_id in seen_grants:
                continue
            seen_grants.add(grant_id)
            item = event.payload.get("item") or ""
            counts[item] = counts.get(item, 0) + max(1, int(event.payload.get("count") or 1))
        elif event.type == ev.ITEM_USED:
            item = event.payload.get("item") or ""
            counts[item] = counts.get(item, 0) - max(1, int(event.payload.get("count") or 1))
        elif event.type == ev.TRADE_COMMITTED:
            trade_id = event.payload.get("tradeId")
            if not isinstance(trade_id, str) or trade_id in seen_trades:
                continue
            seen_trades.add(trade_id)
            sent = Inventory.from_stored(event.payload.get("itemsSent") or {})
            received = Inventory.from_stored(event.payload.get("itemsReceived") or {})
            counts["rare_candy"] = counts.get("rare_candy", 0) + received.rare_candy - sent.rare_candy
            counts["mint"] = counts.get("mint", 0) + received.mint - sent.mint
            counts["shiny_charm"] = (counts.get("shiny_charm", 0)
                                      + received.shiny_charm - sent.shiny_charm)

    state.inventory = Inventory(max(0, counts.get("rare_candy", 0)),
                                max(0, counts.get("mint", 0)),
                                max(0, counts.get("shiny_charm", 0)))


# ---- devices -------------------------------------------------------------

def _apply_devices(events, state: GameState) -> None:
    for event in sorted(events, key=SyncEvent.order_key):
        if event.type == ev.DEVICE_PAIRED:
            device = DeviceRecord.from_canonical(event.payload.get("device") or {})
            if device:
                state.devices[device.device_id] = device
        elif event.type == ev.DEVICE_REVOKED:
            device_id = event.payload.get("deviceId")
            if not isinstance(device_id, str):
                continue
            # Revocation keeps the row. Deleting it would strand the watermark
            # for events the device legitimately contributed.
            existing = state.devices.get(device_id) or DeviceRecord(device_id, "", MACOS)
            state.devices[device_id] = existing.revoking()


# ---- active companion ----------------------------------------------------

def _apply_active(events, own: _Ownership, state: GameState) -> None:
    """Pick the companion, and make sure it is one that still exists.

    If the device's own active Pokemon was traded away by a peer, another
    device's valid companion is adopted; failing that the profile falls back to
    an egg. The choice runs over canonical order so every peer picks the same one
    - arbitrary, but identical everywhere, which is what the state hash requires.
    """
    candidate = None
    stage_progress: dict[str, tuple[int, int]] = {}

    for event in sorted(events, key=SyncEvent.order_key):
        if event.type == ev.POKEMON_HATCHED:
            mon = payloads.pokemon_in(event.payload)
            if mon:
                candidate = mon.id
        elif event.type == ev.POKEMON_PROGRESSED:
            target = event.payload.get("pokemonId")
            if isinstance(target, str):
                stage_progress[target] = (
                    int(event.payload.get("stageIndexAfter") or 0),
                    balance.clamp_ppm(
                        int(event.payload.get("stageProgressPpmAfter") or 0)))
        elif event.type == ev.POKEMON_EVOLVED:
            target = event.payload.get("pokemonId")
            if isinstance(target, str):
                evolved_stage = int(event.payload.get("stageIndex") or 0)
                if stage_progress.get(target, (-1, 0))[0] != evolved_stage:
                    stage_progress[target] = (evolved_stage, 0)
        elif event.type in (ev.POKEMON_GRADUATED, ev.POKEMON_DISCARDED):
            if event.payload.get("pokemonId") == candidate:
                candidate = None

    live = {p for p in own.owned
            if p in state.collection and not state.collection[p].graduated}
    if candidate is not None and candidate in live:
        state.active_pokemon_id = candidate
    else:
        replacement = max(live) if live else None
        if candidate is not None and replacement != candidate:
            state.notes.append(ReconciliationNote(
                ACTIVE_COMPANION_REPLACED,
                "Your current Pokemon is no longer available, so you are back to an egg."
                if replacement is None else
                "Your current Pokemon is no longer available; a Pokemon from "
                "another device has taken its place.",
                subject_id=replacement))
        state.active_pokemon_id = replacement

    state.active_stage_progress_ppm = (
        stage_progress.get(state.active_pokemon_id, (0, 0))[1]
        if state.active_pokemon_id else 0)
    if state.active_pokemon_id is None and state.egg is None:
        state.egg = Egg(progress_ppm=0)


def _apply_pin(events, state: GameState) -> None:
    for event in sorted(events, key=SyncEvent.order_key):
        if event.type == ev.POKEMON_PINNED:
            species = event.payload.get("speciesId")
            state.pinned_species_id = species if isinstance(species, int) else None
    # A pin only survives if the species is still somewhere in the Pokedex.
    if state.pinned_species_id is not None and state.pinned_species_id not in state.dex:
        state.pinned_species_id = None
