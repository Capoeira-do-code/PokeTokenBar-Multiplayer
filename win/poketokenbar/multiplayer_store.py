"""Durable bridge between the native Windows game and interoperability core.

The protocol modules deliberately contain no UI or filesystem I/O.  This module
is the missing product layer: it gives the running tray app a persistent profile
identity, individual ownership, event/trade journals, portable save operations,
and atomic projections back into the real ``save.json``.

Device trust (including the private Ed25519 key) is stored only in
``multiplayer-state.json``.  It is never copied into a portable save or sent as
part of a sync payload.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .interop import event as ev
from .interop import payloads, portable_save, reconciler, save_converter
from .interop.event_ledger import EventLedger
from .interop.identity import WINDOWS, DeviceRecord, Identity
from .interop.model import (ActiveCompanion, DexRecord, Egg, Inventory,
                            TradePokemon, TradeRecord, Wallet)
from .interop.portable_save import Payload, PortableSave
from .interop.trade_ledger import TradeLedger
from .interop.trust_store import TrustStore
from .interop.sync_protocol import SyncJournal


STATE_FORMAT = "poketokenbar.windows-multiplayer"
STATE_SCHEMA = 1
BACKUPS_TO_KEEP = 5


class MultiplayerStateError(RuntimeError):
    pass


class ImportRejected(MultiplayerStateError):
    pass


@dataclass
class ImportPlan:
    portable: PortableSave
    native_state: dict
    preview: dict
    notes: list[str]


def _now_ms() -> int:
    return int(time.time() * 1000)


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(path.parent),
            prefix=path.stem + ".", suffix=".tmp", delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(value, handle, ensure_ascii=False, indent=1, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
        try:
            directory = os.open(str(path.parent), os.O_RDONLY)
        except OSError:
            directory = None
        if directory is not None:
            try:
                os.fsync(directory)
            except OSError:
                pass
            finally:
                os.close(directory)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


class MultiplayerStore:
    """Own all shared state and project it into the native Windows game."""

    def __init__(self, directory: Path, game, display_name: str = "Trainer") -> None:
        self.directory = Path(directory)
        self.path = self.directory / "multiplayer-state.json"
        self.game = game
        self._lock = threading.RLock()

        self.identity = Identity.fresh(WINDOWS, display_name or "Trainer")
        self.ledger = EventLedger()
        self.trade_ledger = TradeLedger()
        self.trade_history: list[TradeRecord] = []
        self.trust = TrustStore()
        self.observed_lifetime = 0
        self.pending_sync_journal: dict | None = None
        self.last_sync_notes: list[dict] = []
        self._known_collection: dict[str, dict] = {}
        self._known_inventory = (0, 0, 0)
        self._load()

    def game_transaction(self):
        """Keep game mutations and their ledger events together during sync."""
        return self._lock

    # ---- persistence -------------------------------------------------

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            root = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            # Never replace an unreadable transaction journal with a fresh one.
            # Preserve it in place so the user can restore it or update the app.
            raise MultiplayerStateError(
                f"Multiplayer state could not be read; it was not overwritten: {exc}") from exc
        if not isinstance(root, dict) or root.get("format") != STATE_FORMAT:
            raise MultiplayerStateError("multiplayer-state.json has an unknown format")
        schema = root.get("schema") if isinstance(root.get("schema"), int) else 0
        if schema > STATE_SCHEMA:
            raise MultiplayerStateError(
                f"Multiplayer state schema {schema} needs a newer PokeTokenBar build")

        identity = Identity.from_canonical(root.get("identity") or {})
        if identity is not None:
            self.identity = identity
        self.ledger = EventLedger.from_canonical(root.get("ledger") or {})
        self.trade_ledger = TradeLedger.from_canonical(root.get("tradeLedger") or {})
        self.trade_history = [
            record for record in (TradeRecord.from_stored(x)
                                  for x in root.get("tradeHistory") or []) if record
        ]
        self.trust = TrustStore.from_canonical(root.get("trust") or {})
        self.observed_lifetime = max(0, int(root.get("observedLifetime") or 0))
        journal = root.get("pendingSyncJournal")
        self.pending_sync_journal = journal if isinstance(journal, dict) else None
        self.last_sync_notes = [x for x in root.get("lastSyncNotes") or []
                                if isinstance(x, dict)]

    def persist(self) -> None:
        with self._lock:
            _atomic_json(self.path, {
                "format": STATE_FORMAT,
                "schema": STATE_SCHEMA,
                "identity": self.identity.canonical(),
                "ledger": self.ledger.canonical(),
                "tradeLedger": self.trade_ledger.canonical(),
                "tradeHistory": [x.canonical() for x in self.trade_history],
                # Device-local only. Portable exports intentionally omit this.
                "trust": self.trust.canonical(),
                "observedLifetime": self.observed_lifetime,
                "pendingSyncJournal": self.pending_sync_journal,
                "lastSyncNotes": self.last_sync_notes[-50:],
            })

    # ---- native migration and capture --------------------------------

    def initialize_game(self, lifetime_tokens: int) -> None:
        """Migrate ownership once, seed the ledger, and recover transactions."""
        with self._lock:
            native = self.game.native_state()
            if not self.game.collection_migrated:
                native.pop("collection", None)
            converted = save_converter.from_windows(
                native, self.identity, __version__,
                self.display_name, _now_ms(), lifetime_tokens)

            if not self.game.collection:
                self.game.collection = {
                    mon.id: mon.stored() for mon in converted.payload.collection
                }
                active = converted.payload.active
                if active and self.game.companion.hatched:
                    self.game.companion.uuid = active.pokemon_id
                    self.game.companion.original_trainer = self.identity.trainer_id
                    self.game.companion.original_platform = WINDOWS
                # Store migration ids in historical catch rows as well. The
                # converter's ordering is deterministic and includes an index
                # tie-breaker for identical records.
                graduated = [m for m in converted.payload.collection if m.graduated]
                by_signature: dict[tuple, list[str]] = {}
                for mon in graduated:
                    key = (tuple(mon.evolution_path), mon.final_species_id,
                           bool(mon.shiny), (mon.nature or "").lower(), mon.caught_at_ms)
                    by_signature.setdefault(key, []).append(mon.id)
                for row in self.game.catch_log:
                    key = (tuple(row.get("line") or []), int(row.get("final") or 0),
                           bool(row.get("shiny")), str(row.get("nature") or "").lower(),
                           save_converter.iso_ms(row, "caught_at"))
                    ids = by_signature.get(key) or []
                    if ids and not row.get("uuid"):
                        row["uuid"] = ids.pop(0)
                self.game.save()
            else:
                # Keep the active projection fresh after an older build that
                # had a collection but no UUID on Companion.
                if self.game.companion.hatched and not self.game.companion.uuid:
                    active = next((m for m in converted.payload.collection
                                   if not m.graduated), None)
                    if active:
                        self.game.companion.uuid = active.id

            if not self.ledger.events:
                self._seed_ledger(converted.payload, lifetime_tokens)
                self.observed_lifetime = lifetime_tokens

            self._recover_pending_sync(lifetime_tokens)

            # Certificate present means commit; no certificate means release.
            self.trade_ledger.recover(
                _now_ms(), lambda value: self.finish_trade(value, lifetime_tokens))
            self._sync_reservations()
            # For an existing ledger the first capture_refresh must see
            # usage accrued while the app was closed.
            self._take_snapshot()
            self.persist()

    def _recover_pending_sync(self, lifetime_tokens: int) -> None:
        """Only a committed journal proves both users approved this result."""
        if not self.pending_sync_journal:
            return
        journal = SyncJournal.from_canonical(self.pending_sync_journal)
        if journal is None:
            raise MultiplayerStateError("The pending sync journal is unreadable.")
        if journal.stage in ("preview", "ready"):
            self.pending_sync_journal = None
            return
        if journal.stage != "committed" or journal.profile_id != self.identity.profile_id:
            raise MultiplayerStateError("The pending sync journal belongs to a different profile.")
        recovered = EventLedger()
        recovered.insert_many(journal.merged_events)
        recovered.watermarks = recovered.watermarks.merged(journal.peer_watermarks)
        state = reconciler.reconcile(recovered, journal.profile_id)
        if state.state_hash() != journal.state_hash:
            raise MultiplayerStateError(
                "The pending sync journal no longer matches its agreed state hash.")
        self.apply_reconciled(state, recovered, lifetime_tokens)

    @property
    def display_name(self) -> str:
        return self.identity.display_name or "Trainer"

    def rename_this_device(self, value: str) -> None:
        value = " ".join(str(value).split())[:48] or "Trainer"
        with self._lock:
            self.identity.display_name = value
            self.persist()

    def rename_peer(self, device_id: str, value: str) -> bool:
        """Set a device-local nickname without adding it to the sync ledger."""
        value = " ".join(str(value).split())[:48]
        if device_id == self.identity.device_id or not value:
            return False
        with self._lock:
            changed = self.trust.rename(device_id, value)
            if changed:
                self.persist()
            return changed

    def _seed_ledger(self, payload: Payload, lifetime_tokens: int) -> None:
        now = _now_ms()
        profile, device = self.identity.profile_id, self.identity.device_id
        earned = max(0, lifetime_tokens - int(self.game.currency_anchor))
        if earned:
            contribution = payloads.UsageContribution.device_local(
                device, "windows", "pre-multiplayer-baseline", earned)
            self.ledger.append(profile, device, now, ev.USAGE_ACCRUED,
                               payloads.usage_accrued([contribution], "windows"))
        for mon in payload.collection:
            self.ledger.append(profile, device, now, ev.POKEMON_HATCHED,
                               payloads.pokemon_hatched(mon))
            if mon.graduated:
                self.ledger.append(profile, device, now, ev.POKEMON_GRADUATED,
                                   payloads.pokemon_graduated(
                                       mon.id, mon.final_species_id,
                                       mon.caught_at_ms or now))
        if payload.active:
            self.ledger.append(profile, device, now, ev.POKEMON_PROGRESSED,
                               payloads.pokemon_progressed(
                                   payload.active.pokemon_id, 0,
                                   self.game.companion.stage, payload.active.stage_progress_ppm))
        for item, count in (("rare_candy", payload.inventory.rare_candy),
                            ("mint", payload.inventory.mint),
                            ("shiny_charm", payload.inventory.shiny_charm)):
            if count:
                self.ledger.append(profile, device, now, ev.ITEM_GRANTED,
                                   payloads.item_granted(
                                       f"migration:{device}:{item}", item, count))
        if self.game.spent:
            self.ledger.append(profile, device, now, ev.CURRENCY_ADJUSTMENT,
                               payloads.currency_adjustment(
                                   -int(self.game.spent), "pre-ledger shop spending"))
        if self.game.trade_credits:
            self.ledger.append(profile, device, now, ev.CURRENCY_ADJUSTMENT,
                               payloads.currency_adjustment(
                                   int(self.game.trade_credits), "legacy trade credit"))
        self.ledger.append(profile, device, now, ev.DEVICE_PAIRED,
                           payloads.device_paired(self.current_device_record()))

    def capture_refresh(self, lifetime_tokens: int) -> None:
        """Append usage/progression and lifecycle changes made by Game.update."""
        with self._lock:
            profile, device, now = (self.identity.profile_id,
                                    self.identity.device_id, _now_ms())
            delta = max(0, lifetime_tokens - self.observed_lifetime)
            if delta:
                contribution = payloads.UsageContribution.device_local(
                    device, "windows", f"lifetime:{lifetime_tokens}", delta)
                self.ledger.append(profile, device, now, ev.USAGE_ACCRUED,
                                   payloads.usage_accrued([contribution], "windows"))
                if self.game.companion.uuid:
                    portable = self.portable_save(lifetime_tokens)
                    active = portable.payload.active
                    if active:
                        self.ledger.append(profile, device, now, ev.POKEMON_PROGRESSED,
                                           payloads.pokemon_progressed(
                                               active.pokemon_id, delta,
                                               self.game.companion.stage,
                                               active.stage_progress_ppm))
                self.observed_lifetime = lifetime_tokens

            current = self.game.collection
            for pokemon_id, raw in current.items():
                before = self._known_collection.get(pokemon_id)
                mon = TradePokemon.from_stored(raw)
                if mon is None:
                    continue
                if before is None:
                    self.ledger.append(profile, device, now, ev.POKEMON_HATCHED,
                                       payloads.pokemon_hatched(mon))
                    if mon.graduated:
                        self.ledger.append(profile, device, now, ev.POKEMON_GRADUATED,
                                           payloads.pokemon_graduated(
                                               mon.id, mon.final_species_id,
                                               mon.caught_at_ms or now))
                    continue
                previous = TradePokemon.from_stored(before)
                if previous and mon.stage_index != previous.stage_index:
                    self.ledger.append(profile, device, now, ev.POKEMON_EVOLVED,
                                       payloads.pokemon_evolved(
                                           mon.id, mon.current_species_id,
                                           mon.stage_index, mon.evolution_path))
                if previous and mon.graduated and not previous.graduated:
                    self.ledger.append(profile, device, now, ev.POKEMON_GRADUATED,
                                       payloads.pokemon_graduated(
                                           mon.id, mon.final_species_id,
                                           mon.caught_at_ms or now))

            inventory = (self.game.candies, self.game.mints, self.game.shiny_charms)
            for item, old, new in zip(("rare_candy", "mint", "shiny_charm"),
                                      self._known_inventory, inventory):
                if new > old:
                    self.ledger.append(profile, device, now, ev.ITEM_GRANTED,
                                       payloads.item_granted(
                                           f"runtime:{device}:{item}:{now}",
                                           item, new - old))
            self._take_snapshot()
            self.persist()

    def _take_snapshot(self) -> None:
        self._known_collection = {k: dict(v) for k, v in self.game.collection.items()}
        self._known_inventory = (self.game.candies, self.game.mints,
                                 self.game.shiny_charms)

    # ---- actions which must enter the event ledger --------------------

    def buy(self, item: str, lifetime_tokens: int) -> str:
        with self._lock:
            if item.startswith("egg") and self.game.companion.uuid in self.trade_ledger.reserved_pokemon:
                return "This companion is reserved for a trade."
            return self._buy(item, lifetime_tokens)

    def _buy(self, item: str, lifetime_tokens: int) -> str:
        before_spent = self.game.spent
        active_before = self.game.companion.uuid
        result = self.game.buy(item, lifetime_tokens)
        if self.game.spent == before_spent:
            return result
        now = _now_ms()
        purchase_id = f"{self.identity.device_id}:{self.ledger.next_sequence(self.identity.device_id)}"
        self.ledger.append(self.identity.profile_id, self.identity.device_id, now,
                           ev.SHOP_PURCHASED,
                           payloads.shop_purchased(
                               purchase_id, item, self.game.spent - before_spent,
                               (self.game.companion.egg_floor or [None])[0]))
        if active_before and not self.game.companion.uuid:
            self.ledger.append(self.identity.profile_id, self.identity.device_id, now,
                               ev.POKEMON_DISCARDED,
                               payloads.pokemon_discarded(active_before, "fresh egg"))
        # SHOP_PURCHASED owns the inventory increase.  Snapshot it before the
        # generic refresh capture so it is not also represented as ITEM_GRANTED.
        self._known_inventory = (self.game.candies, self.game.mints,
                                 self.game.shiny_charms)
        self.capture_refresh(lifetime_tokens)
        return result

    def use_item(self, item: str, lifetime_tokens: int) -> str | None:
        with self._lock:
            return self._use_item(item, lifetime_tokens)

    def _use_item(self, item: str, lifetime_tokens: int) -> str | None:
        fn = self.game.use_candy if item == "rare_candy" else self.game.use_mint
        before = (self.game.candies, self.game.mints, self.game.shiny_charms)
        before_bonus = int(self.game.companion.bonus)
        result = fn()
        after = (self.game.candies, self.game.mints, self.game.shiny_charms)
        if after != before:
            portable = self.portable_save(lifetime_tokens)
            active = portable.payload.active
            mon = next((p for p in portable.payload.collection
                        if active and p.id == active.pokemon_id), None)
            self.ledger.append(self.identity.profile_id, self.identity.device_id,
                               _now_ms(), ev.ITEM_USED,
                               payloads.item_used(
                                   item, 1,
                                   pokemon_id=active.pokemon_id if active else None,
                                   nature_after=mon.nature if item == "mint" and mon else None))
            if item == "rare_candy" and active and mon:
                self.ledger.append(
                    self.identity.profile_id, self.identity.device_id, _now_ms(),
                    ev.POKEMON_PROGRESSED,
                    payloads.pokemon_progressed(
                        active.pokemon_id,
                        max(0, int(self.game.companion.bonus) - before_bonus),
                        mon.stage_index, active.stage_progress_ppm))
            self._take_snapshot()
            self.persist()
        return result

    # ---- portable save ------------------------------------------------

    def portable_save(self, lifetime_tokens: int, pinned_species: int | None = None) -> PortableSave:
        base = save_converter.from_windows(
            self.game.native_state(), self.identity, __version__, self.display_name,
            _now_ms(), lifetime_tokens)
        collection = [p for p in (TradePokemon.from_stored(raw)
                                   for raw in self.game.collection.values()) if p]
        base.payload.collection = collection
        if self.game.companion.uuid and base.payload.active:
            base.payload.active.pokemon_id = self.game.companion.uuid
        base.payload.identity = self.identity
        base.payload.devices = self.device_records()
        base.payload.trade_history = list(self.trade_history)
        base.payload.ledger = self.ledger
        base.payload.pinned_species_id = pinned_species

        earned = max(0, lifetime_tokens - int(self.game.currency_anchor))
        sent = sum(max(0, record.tokens_sent) for record in self.trade_history)
        received = sum(max(0, record.tokens_received) for record in self.trade_history)
        known_net = received - sent
        base.payload.wallet = Wallet(
            earned=earned, shop_spent=max(0, int(self.game.spent)),
            trade_received=received, trade_sent=sent,
            adjustments=int(self.game.trade_credits) - known_net)
        return base

    def export_to(self, path: Path, lifetime_tokens: int,
                  pinned_species: int | None = None) -> Path:
        data = self.portable_save(lifetime_tokens, pinned_species).encoded()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        try:
            with open(tmp, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        return path

    def prepare_import(self, data: bytes, lifetime_tokens: int) -> ImportPlan:
        kind = portable_save.detect(data)
        root = json.loads(data.decode("utf-8-sig"))
        if kind == portable_save.FORMAT_PORTABLE:
            incoming = PortableSave.decode(data)
        elif kind == portable_save.FORMAT_MAC_ENVELOPE:
            exported = root.get("exportedAt")
            when = _iso_ms(exported) or _now_ms()
            incoming = save_converter.from_mac(
                root.get("state") or {}, self.identity, root.get("appVersion") or "",
                root.get("sourceDevice") or "Mac", when)
        elif kind == portable_save.FORMAT_MAC_RAW:
            incoming = save_converter.from_mac(
                root, self.identity, "legacy", "Mac", _now_ms())
        elif kind == portable_save.FORMAT_WINDOWS_RAW:
            incoming = save_converter.from_windows(
                root, self.identity, "legacy", "Windows", _now_ms(),
                lifetime_tokens)
        else:  # pragma: no cover - detect is exhaustive
            raise ImportRejected("Unsupported save format")

        self._validate_portable(incoming)
        native, notes = save_converter.to_windows(
            incoming, lifetime_tokens, self.game.started_at or
            datetime.now(timezone.utc).isoformat())
        native["collection"] = [m.stored() for m in incoming.payload.collection]
        self._preserve_native_fields(native, incoming.payload)
        preview = incoming.preview(self._species_name)
        return ImportPlan(incoming, native, preview,
                          list(incoming.conversion_notes) + notes)

    def _preserve_native_fields(self, native: dict, payload: Payload) -> None:
        # Reward windows are local. Clearing them would pay out the same
        # completed window again after every import or sync.
        native["credited_blocks"] = list(self.game.credited_blocks)
        if payload.active:
            mon = next(p for p in payload.collection if p.id == payload.active.pokemon_id)
            native["companion"].update(
                uuid=mon.id, original_trainer=mon.original_trainer_id or payload.identity.trainer_id,
                original_platform=mon.original_platform)

    def apply_import(self, plan: ImportPlan, lifetime_tokens: int) -> None:
        with self._lock:
            previous = self.game.native_state()
            previous_store = vars(self).copy()
            self._backup("pre-import")
            self.game.replace_state(plan.native_state)
            try:
                self._adopt_import(plan, lifetime_tokens)
            except Exception:
                vars(self).update(previous_store)
                self.game.replace_state(previous)
                raise

    def _adopt_import(self, plan: ImportPlan, lifetime_tokens: int) -> None:
        old_trust = self.trust
        self.identity = self.identity.adopting_profile(plan.portable.payload.identity)
        # Persistent authorisation is profile-scoped. A different imported
        # profile must pair again, but the device private key stays local.
        if any(peer.profile_id != self.identity.profile_id
               for peer in old_trust.peers.values()):
            self.trust = TrustStore.from_canonical({
                "identityPrivateKeyHex": old_trust.canonical()["identityPrivateKeyHex"],
                "peers": [],
            })
        self.ledger = plan.portable.payload.ledger
        self.trade_history = list(plan.portable.payload.trade_history)
        self.trade_ledger = TradeLedger()
        self.trade_ledger.completed_trade_ids.update(
            record.trade_id for record in self.trade_history)
        self.pending_sync_journal = None
        self.last_sync_notes = []
        if not self.ledger.events:
            self._seed_ledger(plan.portable.payload, lifetime_tokens)
        self.observed_lifetime = lifetime_tokens
        self._take_snapshot()
        self.persist()

    def _validate_portable(self, save: PortableSave) -> None:
        ids = [mon.id for mon in save.payload.collection]
        if len(ids) != len(set(ids)):
            raise ImportRejected("The save contains a duplicated Pokemon ownership ID.")
        active = save.payload.active
        if active and active.pokemon_id not in set(ids):
            raise ImportRejected("The active Pokemon is not present in the owned collection.")
        if save.payload.wallet.spendable < 0:
            raise ImportRejected("The save's game-token wallet is negative.")
        if any(value < 0 for value in (
                save.payload.inventory.rare_candy, save.payload.inventory.mint,
                save.payload.inventory.shiny_charm)):
            raise ImportRejected("The save contains a negative inventory count.")

    # ---- trade projection --------------------------------------------

    def owned_pokemon(self) -> dict[str, TradePokemon]:
        return {mon.id: mon for mon in (TradePokemon.from_stored(raw)
                                        for raw in self.game.collection.values())
                if mon and mon.id not in self.trade_ledger.reserved_pokemon}

    def current_inventory(self) -> Inventory:
        return Inventory(self.game.candies, self.game.mints, self.game.shiny_charms)

    def tradeable_inventory(self) -> Inventory:
        return self.trade_ledger.available_items(self.current_inventory())

    def persist_trade_ledger(self) -> None:
        self._sync_reservations()
        self.persist()

    def finish_trade(self, applied, lifetime_tokens: int) -> None:
        with self._lock:
            if applied.trade_id in {record.trade_id for record in self.trade_history}:
                return
            self.game.apply_trade(applied, lifetime_tokens)
            self._record_applied_trade(applied)
            self._sync_reservations()
            self._take_snapshot()
            self.persist()

    def _record_applied_trade(self, applied) -> None:
        now = _now_ms()
        record = TradeRecord(
            trade_id=applied.trade_id, committed_at_ms=now,
            remote_trainer_id=applied.peer_trainer,
            remote_display_name=applied.peer_display_name,
            pokemon_sent=list(applied.removed_pokemon),
            pokemon_received=[p.id for p in applied.received_pokemon],
            tokens_sent=applied.tokens_sent, tokens_received=applied.tokens_received,
            protocol_version=1,
            items_sent=applied.items_sent, items_received=applied.items_received)
        self.trade_history.append(record)
        self.ledger.append(
            self.identity.profile_id, self.identity.device_id, now,
            ev.TRADE_COMMITTED,
            payloads.trade_committed(
                applied.trade_id, applied.proposal_hash,
                list(applied.removed_pokemon), list(applied.received_pokemon),
                applied.tokens_sent, applied.tokens_received,
                applied.peer_trainer, applied.peer_display_name,
                applied.certificate_hex, self.ledger.watermarks, 1, now,
                items_sent=applied.items_sent,
                items_received=applied.items_received))

    def _sync_reservations(self) -> None:
        self.game.set_reservations(self.trade_ledger.reserved_pokemon,
                                   self.trade_ledger.reserved_tokens,
                                   self.trade_ledger.reserved_items)

    # ---- sync projection ---------------------------------------------

    def set_pending_sync_journal(self, journal) -> None:
        with self._lock:
            if journal and journal.stage in ("ready", "committed"):
                included = {event.event_id for event in journal.merged_events}
                if not self.ledger.events.keys() <= included:
                    raise MultiplayerStateError(
                        "Local progress changed during sync. Reconnect for a fresh preview.")
            self.pending_sync_journal = journal.canonical() if journal else None
            self.persist()

    def apply_reconciled(self, state: reconciler.GameState, ledger: EventLedger,
                         lifetime_tokens: int) -> None:
        if state.violated_invariants():
            raise MultiplayerStateError(
                "Refusing sync because the reconciled state violates: " +
                ", ".join(state.violated_invariants()))
        with self._lock:
            self._backup("pre-sync")
            payload = Payload(
                identity=self.identity,
                devices=list(state.devices.values()) or self.device_records(),
                collection=list(state.collection.values()),
                active=(ActiveCompanion(state.active_pokemon_id,
                                        state.active_stage_progress_ppm)
                        if state.active_pokemon_id else None),
                egg=state.egg or Egg(), dex=list(state.dex.values()),
                inventory=state.inventory, wallet=state.wallet,
                pinned_species_id=state.pinned_species_id,
                trade_history=list(state.trades.values()), ledger=ledger)
            portable = PortableSave(__version__, WINDOWS, self.display_name,
                                    _now_ms(), payload)
            native, _ = save_converter.to_windows(
                portable, lifetime_tokens, self.game.started_at or
                datetime.now(timezone.utc).isoformat())
            native["collection"] = [mon.stored() for mon in payload.collection]
            self._preserve_native_fields(native, payload)
            if not payload.active and not self.game.companion.hatched:
                # The v1 ledger does not encode egg progress. Reapplying an
                # otherwise unchanged sync must not reset the local incubator.
                native["companion"] = self.game.companion.to_dict()
            if state.pending_recovery_xp:
                native["companion"]["bonus"] = int(
                    native["companion"].get("bonus") or 0) + state.pending_recovery_xp
                ledger.append(self.identity.profile_id, self.identity.device_id,
                              _now_ms(), ev.PROGRESSION_RECOVERY,
                              payloads.progression_recovery(
                                  state.pending_recovery_xp,
                                  state.active_pokemon_id,
                                  state.active_pokemon_id is None))
            self.game.replace_state(native)
            self.ledger = ledger
            self.trade_history = list(state.trades.values())
            self.trade_ledger.completed_trade_ids.update(state.trades)
            self.last_sync_notes = [note.canonical() for note in state.notes]
            self.pending_sync_journal = None
            self.observed_lifetime = lifetime_tokens
            self._take_snapshot()
            self.persist()

    # ---- devices/backups ---------------------------------------------

    def current_device_record(self) -> DeviceRecord:
        return DeviceRecord(
            self.identity.device_id, self.display_name, WINDOWS,
            self.trust.identity_public_key_hex, trusted_local=True)

    def device_records(self) -> list[DeviceRecord]:
        records = {self.identity.device_id: self.current_device_record()}
        for peer in self.trust.all_peers():
            records[peer.device_id] = peer.as_device_record()
        return list(records.values())

    def remember_lan_peer(self, *, device_id: str, display_name: str,
                          platform: str, public_key_hex: str) -> None:
        """Persist trust only after a code-authenticated LAN sync commits."""
        with self._lock:
            already = self.trust.is_trusted(device_id)
            peer = self.trust.remember_authenticated_pair(
                device_id=device_id, profile_id=self.identity.profile_id,
                display_name=display_name, platform=platform,
                identity_public_key_hex=public_key_hex)
            if not already:
                self.ledger.append(
                    self.identity.profile_id, self.identity.device_id, _now_ms(),
                    ev.DEVICE_PAIRED, payloads.device_paired(peer.as_device_record()))
            self.persist()

    def record_trusted_sync(self, device_id: str, host: str | None = None) -> None:
        with self._lock:
            self.trust.record_sync(device_id, host=host)
            self.persist()

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            changed = self.trust.revoke(device_id)
            if changed:
                self.ledger.append(self.identity.profile_id,
                                   self.identity.device_id, _now_ms(),
                                   ev.DEVICE_REVOKED,
                                   payloads.device_revoked(device_id, "user revoked"))
                self.persist()
            return changed

    def _backup(self, prefix: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S-%f")
        backup = self.directory / f"{prefix}-{stamp}.json"
        if self.game.path.exists():
            shutil.copy2(self.game.path, backup)
            with open(backup, "rb+") as handle:
                os.fsync(handle.fileno())
        else:
            _atomic_json(backup, self.game.native_state())
        backups = sorted(self.directory.glob(f"{prefix}-*.json"))
        for stale in backups[:-BACKUPS_TO_KEEP]:
            try:
                stale.unlink()
            except OSError:
                pass
        return backup

    def _species_name(self, species_id: int) -> str:
        species = self.game.dex.species.get(species_id)
        return species.name("en") if species else f"#{species_id}"


def _iso_ms(value) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except (ValueError, OverflowError):
        return None
