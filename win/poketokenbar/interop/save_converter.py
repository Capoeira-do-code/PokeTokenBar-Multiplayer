"""Explicit conversion between the two native saves and the portable format.

Not a field copy. The two apps disagree about almost everything structural:

- macOS keeps a list of graduated `DexEntry` records (each already carrying a
  UUID); Windows keeps an aggregate species map plus an id-less `catch_log`.
- macOS measures companion progress per stage and resets it on evolution;
  Windows measures it cumulatively from the hatch.
- macOS has four rarity grades, Windows five.
- macOS's wallet is `usedSinceInstall - spentTokens`; Windows's is
  `lifetime - currency_anchor - spent`.

So each direction is written out. Where something cannot survive the trip it is
recorded in the conversion notes and surfaced in the import preview rather than
dropped quietly.

The Swift counterpart is `Sources/PokeTokenBarKit/Convert/SaveConverter.swift`,
and `tests/test_cross_platform.py` pins the two together.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import balance
from .canonical import derive_uuid
from .event_ledger import EventLedger
from .identity import MACOS, WINDOWS, DeviceRecord, Identity
from .model import (ActiveCompanion, DexRecord, Egg, Inventory, TradePokemon,
                    Wallet)
from .portable_save import Payload, PortableSave

# macOS writes `Date` as seconds from 2001-01-01; Unix time is from 1970.
APPLE_EPOCH_OFFSET = 978_307_200


# ---- shared helpers ------------------------------------------------------

def _int(d: dict, key: str, fallback: int = 0) -> int:
    value = d.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else fallback


def _int_or_none(d: dict, key: str):
    value = d.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str(d: dict, key: str, fallback: str = "") -> str:
    value = d.get(key)
    return value if isinstance(value, str) else fallback


def _ints(d: dict, key: str) -> list[int]:
    return [x for x in (d.get(key) or []) if isinstance(x, int) and not isinstance(x, bool)]


def mac_date_ms(d: dict, key: str) -> int | None:
    """macOS dates arrive two different ways and both have to work.

    `CompanionStore.save()` uses a plain `JSONEncoder`, so `caughtAt` is a float
    counting from 2001-01-01. `SaveTransfer.encode` sets `.iso8601`, so the same
    field in an *exported* envelope is a string. Reading only one of them would
    make exports and live saves behave differently for no reason the user could
    see.
    """
    value = d.get(key)
    if isinstance(value, str) and value:
        return iso_ms(d, key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(round((float(value) + APPLE_EPOCH_OFFSET) * 1000))
    return None


def iso_ms(d: dict, key: str) -> int | None:
    text = d.get(key)
    if not isinstance(text, str) or not text:
        return None
    raw = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # The Windows app writes UTC via `datetime.now(timezone.utc)`, but
        # `isoformat()` on a naive value drops the marker; read it as UTC rather
        # than as local time, which would shift every catch date.
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(round(parsed.timestamp() * 1000))


def ms_to_iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mac_names(raw) -> dict | None:
    """Swift encodes `[Int: V]` as a flat `[k, v, k, v, ...]` array, not an object.

    Both shapes are accepted so a hand-edited save still loads.
    """
    def languages(value):
        if not isinstance(value, dict):
            return None
        return {k: v for k, v in value.items() if isinstance(v, str)}

    out: dict[int, dict] = {}
    if isinstance(raw, list):
        for i in range(0, len(raw) - 1, 2):
            key, value = raw[i], raw[i + 1]
            langs = languages(value)
            if isinstance(key, int) and langs:
                out[key] = langs
    elif isinstance(raw, dict):
        for key, value in raw.items():
            langs = languages(value)
            try:
                if langs:
                    out[int(key)] = langs
            except (TypeError, ValueError):
                continue
    return out or None


def derived_pokemon_id(profile_id: str, caught_at: str, final_id: int, line: list[int],
                       nature: str, shiny: bool, duplicate_index: int) -> str:
    """Windows `catch_log` rows have no id of their own.

    One is derived from the row's *content* so that two machines importing the
    same Windows save independently agree on which Pokemon is which - a random
    UUID here would make the same Dragonite two different Pokemon and break the
    one-owner invariant the moment they synced.

    The index is a tie-break for genuinely identical rows (same species, same
    second, same nature), which the log can contain.
    """
    name = "|".join([profile_id, caught_at, str(final_id),
                     ".".join(str(x) for x in line), nature,
                     "1" if shiny else "0", str(duplicate_index)])
    return derive_uuid("ptb.pokemon.v1", name)


def derived_active_id(profile_id: str, base_id: int, path: list[int],
                      nature: str, shiny: bool) -> str:
    """macOS's active companion has no stored id either.

    The app only ever had one at a time, so it never needed one. Derived the same
    way, from the fields that identify that individual.
    """
    name = "|".join(["active", profile_id, str(base_id),
                     ".".join(str(x) for x in path), nature, "1" if shiny else "0"])
    return derive_uuid("ptb.pokemon.v1", name)


# ---- macOS -> portable ---------------------------------------------------

def from_mac(state: dict, identity: Identity, app_version: str, source_device: str,
             exported_at_ms: int) -> PortableSave:
    notes: list[str] = []
    collection: list[TradePokemon] = []
    dex: dict[int, DexRecord] = {}

    # Graduated lines. `DexEntry.id` is already a UUID string, so ownership ids
    # survive a macOS round trip untouched.
    for entry in state.get("dex") or []:
        if not isinstance(entry, dict):
            continue
        chain = _ints(entry, "chainOrder")
        base_id = _int(entry, "baseID", chain[0] if chain else 0)
        final_id = _int(entry, "finalID", chain[-1] if chain else base_id)
        shiny = bool(entry.get("isShiny"))
        caught_ms = mac_date_ms(entry, "caughtAt")
        stored_id = entry.get("id")
        pokemon_id = stored_id if isinstance(stored_id, str) and stored_id else \
            derived_pokemon_id(identity.profile_id, str(caught_ms or 0), final_id,
                               chain, _str(entry, "nature"), shiny, len(collection))
        collection.append(TradePokemon(
            id=pokemon_id, base_species_id=base_id, current_species_id=final_id,
            final_species_id=final_id, evolution_path=chain, planned_path=chain,
            stage_index=max(0, len(chain) - 1), shiny=shiny,
            nature=entry.get("nature") if isinstance(entry.get("nature"), str) else None,
            rarity=balance.from_mac(_str(entry, "rarity", "common")),
            caught_at_ms=caught_ms, original_trainer_id=identity.trainer_id,
            original_platform=MACOS, graduated=True, names=mac_names(entry.get("names"))))
        for species in chain:
            existing = dex.get(species)
            seen = [x for x in ((existing.first_seen_ms if existing else None), caught_ms)
                    if x is not None]
            dex[species] = DexRecord(species, (existing.shiny if existing else False) or shiny,
                                     (existing.count if existing else 0) + 1,
                                     min(seen) if seen else None)

    # The companion being raised, if any.
    active = None
    mon = state.get("active")
    if isinstance(mon, dict):
        path = _ints(mon, "pathIDs")
        planned = _ints(mon, "plannedPathIDs") or path
        stage_index = max(0, min(_int(mon, "stageIndex"), max(0, len(path) - 1)))
        base_id = _int(mon, "baseID", path[0] if path else 0)
        rarity = balance.from_mac(_str(mon, "rarity", "common"))
        shiny = bool(mon.get("isShiny"))
        nature = mon.get("nature") if isinstance(mon.get("nature"), str) else None
        total_forms = max(1, _int(mon, "totalForms", max(1, len(planned))))
        used_at_stage = max(0, _int(mon, "usedAtStage"))
        threshold = balance.mac_phase_threshold(rarity, total_forms, stage_index)
        ppm = balance.progress_ppm(used_at_stage, 0, threshold)

        pokemon_id = derived_active_id(identity.profile_id, base_id, planned,
                                       nature or "", shiny)
        collection.append(TradePokemon(
            id=pokemon_id, base_species_id=base_id,
            current_species_id=path[stage_index] if stage_index < len(path) else base_id,
            final_species_id=planned[-1] if planned else base_id,
            evolution_path=path, planned_path=planned, stage_index=stage_index,
            shiny=shiny, nature=nature, rarity=rarity, caught_at_ms=None,
            original_trainer_id=identity.trainer_id, original_platform=MACOS,
            graduated=False))
        active = ActiveCompanion(pokemon_id, ppm, used_at_stage, MACOS)
        for species in path[:stage_index + 1]:
            if species not in dex:
                dex[species] = DexRecord(species, shiny, 1)
        if _int_or_none(mon, "dittoDisguise") is not None:
            notes.append("A disguised Ditto keeps its identity, but the disguise is a "
                         "macOS-only effect and will not display on Windows.")

    # The egg, if there is no companion.
    egg = None
    if active is None:
        used = max(0, _int(state, "eggUsage"))
        tier = state.get("eggTier")
        egg = Egg(balance.progress_ppm(used, 0, balance.MAC_EGG_HATCH),
                  balance.from_mac(tier) if isinstance(tier, str) else None,
                  _int_or_none(state, "pendingHatchID"), used, MACOS)

    inv_raw = state.get("inventory") if isinstance(state.get("inventory"), dict) else {}
    inventory = Inventory(_int(inv_raw, "rareCandy"), _int(inv_raw, "mint"),
                          _int(inv_raw, "shinyCharm"))

    # macOS folds trade credit into a single field it did not use to have; absent
    # means zero, which is exactly right for a pre-trading save.
    credits = _int(state, "tradeCredits")
    wallet = Wallet(earned=max(0, _int(state, "usedSinceInstall")),
                    shop_spent=max(0, _int(state, "spentTokens")),
                    trade_received=max(0, credits), trade_sent=max(0, -credits))

    if isinstance(state.get("language"), str):
        notes.append("Interface language stays with each device and was not exported.")

    payload = Payload(
        identity=identity,
        devices=[DeviceRecord(identity.device_id, identity.display_name or source_device, MACOS)],
        collection=collection, active=active, egg=egg, dex=list(dex.values()),
        inventory=inventory, wallet=wallet,
        pinned_species_id=_int_or_none(state, "representativeSpeciesID"),
        trade_history=[], ledger=EventLedger())

    return PortableSave(app_version, MACOS, source_device, exported_at_ms, payload, notes)


# ---- Windows -> portable -------------------------------------------------

def from_windows(state: dict, identity: Identity, app_version: str, source_device: str,
                 exported_at_ms: int, lifetime_tokens: int) -> PortableSave:
    notes: list[str] = []
    collection: list[TradePokemon] = []
    dex: dict[int, DexRecord] = {}

    # The aggregate Pokedex is *history*, not ownership. It is read into the Dex
    # and never into the collection: an aggregate count cannot say which
    # individual Pokemon you hold, which is the whole reason the collection
    # exists.
    for key, record in (state.get("pokedex") or {}).items():
        try:
            species = int(key)
        except (TypeError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        dex[species] = DexRecord(species, bool(record.get("shiny")),
                                 max(0, _int(record, "count")))

    # Current Windows saves carry authoritative individual ownership.  The
    # catch log remains history and may include Pokemon traded away, so it must
    # not be treated as ownership once this field exists.
    raw_collection = state.get("collection")
    if isinstance(raw_collection, list):
        collection = [mon for mon in (TradePokemon.from_stored(row)
                                      for row in raw_collection) if mon]

    # Legacy `catch_log` rows are the only individual records available, so
    # they become owned Pokemon during the one-time migration.
    used_ids: dict[str, int] = {}
    for row in ([] if isinstance(raw_collection, list)
                else (state.get("catch_log") or [])):
        if not isinstance(row, dict):
            continue
        line = _ints(row, "line")
        final_id = _int(row, "final", line[-1] if line else 0)
        caught_at = _str(row, "caught_at")
        nature = _str(row, "nature")
        shiny = bool(row.get("shiny"))
        stored = row.get("uuid")
        if isinstance(stored, str) and stored:
            # A save this build has already migrated keeps the id it was given.
            pokemon_id = stored
        else:
            key = f"{caught_at}|{final_id}|{nature}|{shiny}"
            index = used_ids.get(key, 0)
            used_ids[key] = index + 1
            pokemon_id = derived_pokemon_id(identity.profile_id, caught_at, final_id,
                                            line, nature, shiny, index)
        collection.append(TradePokemon(
            id=pokemon_id, base_species_id=line[0] if line else final_id,
            current_species_id=final_id, final_species_id=final_id,
            evolution_path=line, planned_path=line,
            stage_index=max(0, len(line) - 1), shiny=shiny,
            nature=nature.lower() or None,
            rarity=balance.from_windows(_str(row, "rarity", "Common")),
            caught_at_ms=iso_ms(row, "caught_at"),
            original_trainer_id=identity.trainer_id, original_platform=WINDOWS,
            graduated=True))

    companion = state.get("companion") if isinstance(state.get("companion"), dict) else {}
    anchor = _int(companion, "anchor")
    bonus = _int(companion, "bonus")
    progress = max(0, lifetime_tokens - anchor) + bonus

    active = None
    egg = None
    if companion.get("hatched"):
        path = _ints(companion, "path")
        stage = max(0, min(_int(companion, "stage"), max(0, len(path) - 1)))
        rarity = balance.from_windows(_str(companion, "rarity", "Common"))
        shiny = bool(companion.get("shiny"))
        nature = _str(companion, "nature", "Hardy").lower()
        bounds = balance.windows_stage_bounds(rarity, len(path))
        start = bounds[stage] if stage < len(bounds) else 0
        end = bounds[stage + 1] if stage + 1 < len(bounds) else max(start + 1, bounds[-1])
        ppm = balance.progress_ppm(progress, start, end)

        stored_id = companion.get("uuid")
        pokemon_id = (stored_id if isinstance(stored_id, str) and stored_id else
                      derived_active_id(identity.profile_id, path[0] if path else 0,
                                        path, nature, shiny))
        known = next((mon for mon in collection if mon.id == pokemon_id), None)
        if known is None:
            collection.append(TradePokemon(
                id=pokemon_id, base_species_id=path[0] if path else 0,
                current_species_id=path[stage] if stage < len(path) else (path[0] if path else 0),
                final_species_id=path[-1] if path else 0,
                evolution_path=path[:stage + 1], planned_path=path, stage_index=stage,
                shiny=shiny, nature=nature or None, rarity=rarity,
                caught_at_ms=iso_ms(companion, "born_at"),
                original_trainer_id=_str(companion, "original_trainer",
                                         identity.trainer_id),
                original_platform=_str(companion, "original_platform", WINDOWS),
                graduated=False))
        active = ActiveCompanion(pokemon_id, ppm, progress, WINDOWS)
        if rarity == balance.VERY_RARE:
            notes.append('"Very Rare" has no macOS equivalent; on macOS this Pokemon '
                         "is raised as Rare but keeps its original grade.")
    else:
        floor = [x for x in (companion.get("egg_floor") or []) if isinstance(x, str)]
        # The Windows floor is a *list* of acceptable grades; the portable model
        # stores the lowest, which is the same guarantee.
        tier = min((balance.from_windows(x) for x in floor),
                   key=lambda r: balance.SORT_RANK[r], default=None)
        egg = Egg(balance.progress_ppm(progress, 0, balance.WINDOWS_EGG_HATCH),
                  tier, None, progress, WINDOWS)

    inventory = Inventory(_int(state, "candies"), _int(state, "mints"),
                          _int(state, "shiny_charms"))

    # Windows anchors its wallet against lifetime usage; the portable model keeps
    # `earned` absolute, so the anchor is resolved here rather than exported as a
    # machine-specific baseline.
    credits = _int(state, "trade_credits")
    wallet = Wallet(earned=max(0, lifetime_tokens - _int(state, "currency_anchor")),
                    shop_spent=max(0, _int(state, "spent")),
                    trade_received=max(0, credits), trade_sent=max(0, -credits))

    if _str(state, "started_at"):
        notes.append("Rare Candy credit windows are tracked per device and were not exported.")

    payload = Payload(
        identity=identity,
        devices=[DeviceRecord(identity.device_id, identity.display_name or source_device, WINDOWS)],
        collection=collection, active=active, egg=egg, dex=list(dex.values()),
        inventory=inventory, wallet=wallet, pinned_species_id=None,
        trade_history=[], ledger=EventLedger())

    return PortableSave(app_version, WINDOWS, source_device, exported_at_ms, payload, notes)


# ---- portable -> macOS ---------------------------------------------------

def to_mac(save: PortableSave, language: str = "en",
           existing_candy_grant_tier: dict | None = None) -> tuple[dict, list[str]]:
    """Build a macOS `companion-state.json` object from a portable save.

    `lifetime_tokens` is not needed here: macOS stores `usedSinceInstall`
    absolutely, so the wallet maps straight across.
    """
    notes: list[str] = []
    payload = save.payload
    state: dict = {
        "usedSinceInstall": payload.wallet.earned,
        "spentTokens": payload.wallet.shop_spent,
        "tradeCredits": payload.wallet.trade_credits + payload.wallet.adjustments,
        # A device ledger, not progress: the receiving Mac re-seeds it from its
        # own usage rather than inheriting another machine's daily baseline.
        "installBaselineSet": False,
        "lastDate": "",
        # Language is a device preference and stays with the device.
        "language": language,
        "candyGrantTier": existing_candy_grant_tier or {},
        "candyFeatureSeeded": True,
        "inventory": {"rareCandy": payload.inventory.rare_candy,
                      "mint": payload.inventory.mint,
                      "shinyCharm": payload.inventory.shiny_charm},
    }

    dex_rows = []
    collected_finals = set()
    for mon in payload.collection:
        if not mon.graduated:
            continue
        row = {
            "id": mon.id,
            "baseID": mon.base_species_id,
            "finalID": mon.final_species_id,
            "chainOrder": mon.evolution_path or [mon.final_species_id],
            "rarity": balance.mac_raw(mon.rarity),
            "isShiny": mon.shiny,
        }
        if mon.nature:
            row["nature"] = mon.nature
        if mon.caught_at_ms is not None:
            # macOS's own encoder writes this as an interval from 2001.
            row["caughtAt"] = mon.caught_at_ms / 1000 - APPLE_EPOCH_OFFSET
        if mon.rarity == balance.VERY_RARE:
            notes.append('A "Very Rare" Pokemon is shown as Rare on macOS; the '
                         "original grade is preserved and restored if the save "
                         "returns to Windows.")
        dex_rows.append(row)
        collected_finals.add(f"{mon.base_species_id}:{mon.final_species_id}")
    state["dex"] = dex_rows
    state["collectedFinals"] = sorted(collected_finals)

    active = payload.active
    mon = next((p for p in payload.collection if active and p.id == active.pokemon_id), None)
    if active is not None and mon is not None:
        total_forms = max(1, len(mon.planned_path))
        threshold = balance.mac_phase_threshold(mon.rarity, total_forms, mon.stage_index)
        if active.native_platform == MACOS and active.native_stage_tokens is not None \
                and active.native_stage_tokens <= threshold:
            # Same platform, same threshold: use the exact token count rather
            # than one rounded through parts-per-million.
            used = active.native_stage_tokens
        else:
            used = balance.tokens_for_ppm(active.stage_progress_ppm, 0, threshold)
            if active.native_platform == WINDOWS:
                notes.append("Evolution progress was carried across as a percentage "
                             f"({active.stage_progress_ppm // 10_000}%) and re-scaled "
                             "to macOS thresholds.")
        mon_state = {
            "baseID": mon.base_species_id,
            "pathIDs": mon.evolution_path or [mon.base_species_id],
            "plannedPathIDs": mon.planned_path or [mon.base_species_id],
            "stageIndex": mon.stage_index,
            "usedAtStage": used,
            "rarity": balance.mac_raw(mon.rarity),
            "totalForms": total_forms,
            "isShiny": mon.shiny,
            "dittoRevealed": False,
        }
        if mon.nature:
            mon_state["nature"] = mon.nature
        if mon.rarity == balance.VERY_RARE:
            # Warn for the companion too, not just graduated lines: this is the
            # Pokemon the player is looking at, so a silent regrade here is the
            # one they would actually notice.
            notes.append('A "Very Rare" Pokemon is shown as Rare on macOS; the '
                         "original grade is preserved and restored if the save "
                         "returns to Windows.")
        state["active"] = mon_state
        state["eggUsage"] = 0
    elif payload.egg is not None:
        egg = payload.egg
        if egg.native_platform == MACOS and egg.native_tokens is not None:
            used = min(egg.native_tokens, balance.MAC_EGG_HATCH)
        else:
            used = balance.tokens_for_ppm(egg.progress_ppm, 0, balance.MAC_EGG_HATCH)
        state["eggUsage"] = used
        if egg.tier_floor:
            state["eggTier"] = balance.mac_raw(egg.tier_floor)
        if egg.pending_hatch_species_id is not None:
            state["pendingHatchID"] = egg.pending_hatch_species_id
    else:
        state["eggUsage"] = 0

    if payload.pinned_species_id is not None:
        state["representativeSpeciesID"] = payload.pinned_species_id
    return state, notes


# ---- portable -> Windows -------------------------------------------------

def to_windows(save: PortableSave, lifetime_tokens: int,
               started_at: str) -> tuple[dict, list[str]]:
    """Build a Windows `save.json` object.

    Windows measures everything against `lifetime_tokens`, which is a property of
    *this* machine's logs, so the caller has to supply it. The anchors are then
    solved so the imported wallet and progress come out right on top of whatever
    history this PC already has.
    """
    notes: list[str] = []
    payload = save.payload
    state: dict = {}

    pokedex = {}
    for record in sorted(payload.dex, key=lambda r: r.species_id):
        pokedex[str(record.species_id)] = {"shiny": record.shiny,
                                           "count": max(1, record.count)}
    catch_log = []
    for mon in sorted(payload.collection, key=lambda p: -(p.caught_at_ms or 0)):
        if not mon.graduated:
            continue
        # The id is written back into the row so the next export produces the
        # same one, rather than re-deriving and drifting.
        catch_log.append({
            "uuid": mon.id,
            "line": mon.evolution_path or [mon.final_species_id],
            "final": mon.final_species_id,
            "shiny": mon.shiny,
            "nature": (mon.nature or "hardy").capitalize(),
            "rarity": balance.windows_label(mon.rarity),
            "caught_at": ms_to_iso(mon.caught_at_ms) or started_at,
        })
    if len(catch_log) > 300:
        notes.append(f"Windows keeps the 300 most recent catches; "
                     f"{len(catch_log) - 300} older entries stay in the Pokedex "
                     "but not in the catch log.")
    state["pokedex"] = pokedex
    state["catch_log"] = catch_log[:300]
    state["collection"] = [mon.stored() for mon in payload.collection]

    state["candies"] = payload.inventory.rare_candy
    state["mints"] = payload.inventory.mint
    state["shiny_charms"] = payload.inventory.shiny_charm
    state["spent"] = payload.wallet.shop_spent
    state["trade_credits"] = payload.wallet.trade_credits + payload.wallet.adjustments
    # Solve the anchor so `lifetime - anchor - spent` reproduces what the profile
    # actually earned, whatever this PC's own history happens to be.
    state["currency_anchor"] = lifetime_tokens - payload.wallet.earned
    state["started_at"] = started_at
    state["credited_blocks"] = []

    active = payload.active
    mon = next((p for p in payload.collection if active and p.id == active.pokemon_id), None)
    if active is not None and mon is not None:
        path = mon.planned_path or [mon.base_species_id]
        bounds = balance.windows_stage_bounds(mon.rarity, len(path))
        stage = max(0, min(mon.stage_index, max(0, len(path) - 1)))
        start = bounds[stage] if stage < len(bounds) else 0
        end = bounds[stage + 1] if stage + 1 < len(bounds) else max(start + 1, bounds[-1])
        if active.native_platform == WINDOWS and active.native_stage_tokens is not None:
            progress = active.native_stage_tokens
        else:
            progress = balance.tokens_for_ppm(active.stage_progress_ppm, start, end)
            if active.native_platform == MACOS:
                notes.append("Evolution progress was carried across as a percentage "
                             f"({active.stage_progress_ppm // 10_000}%) and re-scaled "
                             "to Windows thresholds.")
        companion = {
            "hatched": True, "path": path, "stage": stage, "shiny": mon.shiny,
            "nature": (mon.nature or "hardy").capitalize(),
            "rarity": balance.windows_label(mon.rarity),
            # `anchor` at lifetime with the whole progress in `bonus` is exact
            # and avoids a negative anchor when the profile has more progress
            # than this PC has lifetime tokens.
            "anchor": lifetime_tokens, "bonus": progress,
            "born_at": ms_to_iso(mon.caught_at_ms) or started_at,
            "egg_floor": None,
        }
    else:
        egg = payload.egg or Egg()
        if egg.native_platform == WINDOWS and egg.native_tokens is not None:
            progress = min(egg.native_tokens, balance.WINDOWS_EGG_HATCH)
        else:
            progress = balance.tokens_for_ppm(egg.progress_ppm, 0, balance.WINDOWS_EGG_HATCH)
        floor = None
        if egg.tier_floor:
            # The portable model stores the *lowest* acceptable grade; the
            # Windows list is that grade and everything above it.
            floor = [balance.windows_label(r) for r in balance.RARITIES
                     if balance.SORT_RANK[r] >= balance.SORT_RANK[egg.tier_floor]]
        companion = {
            "hatched": False, "path": [], "stage": 0, "shiny": False,
            "nature": "Hardy", "rarity": "Common",
            "anchor": lifetime_tokens, "bonus": progress,
            "born_at": "", "egg_floor": floor,
        }
    state["companion"] = companion
    return state, notes
