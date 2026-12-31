"""The canonical cross-platform save.

Wrapped in an envelope for exactly the reason the existing macOS `SaveEnvelope`
is: the payload decodes leniently so that one damaged field costs that field
rather than the whole Pokedex - which also means *any* JSON would "load
successfully" as an empty profile. The `format` and `schema` fields have no
defaults and are checked first, so picking the wrong file fails as "that is not a
save" instead of silently wiping progress.

`payloadHash` is over the canonical bytes. It catches a truncated download or a
hand-edit, and it gives an import preview something to state plainly.

The Swift counterpart is `Sources/PokeTokenBarKit/Model/PortableSave.swift`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import canonical
from .event_ledger import EventLedger
from .identity import MACOS, WINDOWS, DeviceRecord, Identity
from .model import (ActiveCompanion, DexRecord, Egg, Inventory, TradePokemon,
                    TradeRecord, Wallet)

FORMAT_ID = "poketokenbar.portable-save"
SCHEMA_VERSION = 1

MAC_ENVELOPE_FORMAT = "poketokenbar.save"
MAC_ENVELOPE_SCHEMA = 1

# Mirrors `SaveTransfer.maxFileBytes`. A save is a few KB; without a cap a huge
# JSON blocks the UI thread for seconds while it parses.
MAX_FILE_BYTES = 8 * 1024 * 1024

# Format ids returned by `detect`.
FORMAT_PORTABLE = "portable"
FORMAT_MAC_ENVELOPE = "macEnvelope"
FORMAT_MAC_RAW = "macRawState"
FORMAT_WINDOWS_RAW = "windowsRawState"


class SaveError(Exception):
    """Base class for every refusal to read a save file."""


class NotASaveFile(SaveError):
    pass


class NewerSchema(SaveError):
    def __init__(self, found: int, supported: int) -> None:
        super().__init__(
            f"This save was written by a newer version of PokeTokenBar "
            f"(schema {found}; this build understands {supported}). "
            "Update the app and try again.")
        self.found, self.supported = found, supported


class FileTooLarge(SaveError):
    def __init__(self, size: int, limit: int) -> None:
        super().__init__(f"That file is {size} bytes; saves are under {limit}.")
        self.size, self.limit = size, limit


class PayloadHashMismatch(SaveError):
    pass


def detect(data: bytes) -> str:
    """Work out which of the four formats a file is, before trying to use it.

    Order matters. The two envelope formats declare themselves, so they are
    checked first and a newer schema is reported as *"update the app"* rather
    than *"this is not a save"* - the existing macOS code learned that
    distinction the hard way and it is preserved here.

    The bare-state formats have no marker, so they are identified by fields only
    they have. That is why the marker check has to come first: a portable save
    also contains a `dex`, and guessing would misread it.
    """
    import json

    if len(data) > MAX_FILE_BYTES:
        raise FileTooLarge(len(data), MAX_FILE_BYTES)
    try:
        root = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise NotASaveFile(str(exc)) from exc
    if not isinstance(root, dict):
        raise NotASaveFile("save is not a JSON object")

    marker = root.get("format")
    if isinstance(marker, str):
        schema = root.get("schema")
        schema = schema if isinstance(schema, int) else 0
        if marker == FORMAT_ID:
            if schema > SCHEMA_VERSION:
                raise NewerSchema(schema, SCHEMA_VERSION)
            return FORMAT_PORTABLE
        if marker == MAC_ENVELOPE_FORMAT:
            if schema > MAC_ENVELOPE_SCHEMA:
                raise NewerSchema(schema, MAC_ENVELOPE_SCHEMA)
            return FORMAT_MAC_ENVELOPE
        raise NotASaveFile(f"unknown save format {marker!r}")

    # Windows: a `companion` object plus its own aggregate Pokedex.
    if isinstance(root.get("companion"), dict) or isinstance(root.get("catch_log"), list) \
            or "currency_anchor" in root:
        return FORMAT_WINDOWS_RAW
    # macOS: the lifetime counter and the Dex list are both distinctive.
    if "usedSinceInstall" in root or "collectedFinals" in root \
            or (isinstance(root.get("dex"), list) and "spentTokens" in root):
        return FORMAT_MAC_RAW
    raise NotASaveFile("no recognisable PokeTokenBar save fields")


@dataclass
class Payload:
    identity: Identity
    devices: list[DeviceRecord] = field(default_factory=list)
    collection: list[TradePokemon] = field(default_factory=list)
    active: ActiveCompanion | None = None
    egg: Egg | None = None
    dex: list[DexRecord] = field(default_factory=list)
    inventory: Inventory = field(default_factory=Inventory)
    wallet: Wallet = field(default_factory=Wallet)
    pinned_species_id: int | None = None
    trade_history: list[TradeRecord] = field(default_factory=list)
    ledger: EventLedger = field(default_factory=EventLedger)

    def canonical(self) -> dict:
        """Sorted everywhere, so the same profile always hashes the same.

        Note what is absent, and stays absent: no API keys, no OAuth tokens, no
        prompts or responses, no project names or paths, no raw session logs, no
        UI language, no window or pet position. Coding activity is present only
        as anonymous contribution ids and token counts.
        """
        return {
            "identity": self.identity.canonical(),
            "devices": [d.canonical() for d in sorted(self.devices, key=lambda d: d.device_id)],
            "collection": [p.stored() for p in sorted(self.collection, key=lambda p: p.id)],
            "active": self.active.stored() if self.active else None,
            "egg": self.egg.stored() if self.egg else None,
            "dex": [r.canonical() for r in sorted(self.dex, key=lambda r: r.species_id)],
            "inventory": self.inventory.canonical(),
            "wallet": self.wallet.canonical(),
            "pinnedSpeciesId": self.pinned_species_id,
            "tradeHistory": [t.canonical() for t in
                             sorted(self.trade_history, key=lambda t: t.trade_id)],
            "ledger": self.ledger.canonical(),
        }

    @classmethod
    def from_canonical(cls, d: dict) -> "Payload | None":
        identity = Identity.from_canonical((d or {}).get("identity") or {})
        if identity is None:
            return None
        egg_raw = d.get("egg")
        return cls(
            identity=identity,
            devices=[r for r in (DeviceRecord.from_canonical(x)
                                 for x in d.get("devices") or []) if r],
            collection=[p for p in (TradePokemon.from_stored(x)
                                    for x in d.get("collection") or []) if p],
            active=ActiveCompanion.from_stored(d.get("active") or {}),
            egg=Egg.from_stored(egg_raw) if isinstance(egg_raw, dict) else None,
            dex=[DexRecord.from_stored(x) for x in d.get("dex") or []],
            inventory=Inventory.from_stored(d.get("inventory") or {}),
            wallet=Wallet.from_stored(d.get("wallet") or {}),
            pinned_species_id=d.get("pinnedSpeciesId")
            if isinstance(d.get("pinnedSpeciesId"), int) else None,
            trade_history=[t for t in (TradeRecord.from_stored(x)
                                       for x in d.get("tradeHistory") or []) if t],
            ledger=EventLedger.from_canonical(d.get("ledger") or {}),
        )


@dataclass
class PortableSave:
    app_version: str
    source_platform: str
    source_device: str
    exported_at_ms: int
    payload: Payload
    # Anything the conversion could not carry across exactly. Shown in the
    # import preview - a lossy conversion the user is not told about is
    # indistinguishable from a bug.
    conversion_notes: list[str] = field(default_factory=list)

    def payload_hash(self) -> str:
        return canonical.tagged_hash_hex("ptb.portable-save.v1", self.payload.canonical())

    def canonical(self) -> dict:
        return {
            "format": FORMAT_ID,
            "schema": SCHEMA_VERSION,
            "appVersion": self.app_version,
            "sourcePlatform": self.source_platform,
            "sourceDevice": self.source_device,
            "exportedAtMs": self.exported_at_ms,
            "conversionNotes": list(self.conversion_notes),
            "payload": self.payload.canonical(),
            "payloadHash": self.payload_hash(),
        }

    def encoded(self) -> bytes:
        return canonical.encode(self.canonical())

    @classmethod
    def decode(cls, data: bytes) -> "PortableSave":
        """Strict on the envelope, lenient inside it.

        The same split the macOS implementation uses, and for the same reason.
        """
        import json

        if len(data) > MAX_FILE_BYTES:
            raise FileTooLarge(len(data), MAX_FILE_BYTES)
        try:
            root = json.loads(data.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise NotASaveFile(str(exc)) from exc
        if not isinstance(root, dict) or root.get("format") != FORMAT_ID:
            raise NotASaveFile("not a portable PokeTokenBar save")
        schema = root.get("schema")
        schema = schema if isinstance(schema, int) else 0
        if schema > SCHEMA_VERSION:
            raise NewerSchema(schema, SCHEMA_VERSION)

        payload = Payload.from_canonical(root.get("payload") or {})
        if payload is None:
            raise NotASaveFile("save payload is unreadable")

        wallet = payload.wallet
        columns = [wallet.earned, wallet.shop_spent, wallet.trade_received, wallet.trade_sent]
        inventory = root["payload"].get("inventory") or {}
        counts = [inventory.get(k, 0) for k in ("rareCandy", "mint", "shinyCharm")]
        owned = {p.id for p in payload.collection}
        limit = 1_000_000_000_000_000
        if (len(owned) != len(payload.collection)
                or (payload.active and payload.active.pokemon_id not in owned)
                or len({d.device_id for d in payload.devices}) != len(payload.devices)
                or len({t.trade_id for t in payload.trade_history}) != len(payload.trade_history)
                or any(type(n) is not int or not 0 <= n <= limit for n in columns + counts)
                or abs(wallet.adjustments) > limit or wallet.spendable < 0):
            raise NotASaveFile("Invalid ownership, device, trade or wallet records.")

        save = cls(
            app_version=root.get("appVersion") or "",
            source_platform=root.get("sourcePlatform") or MACOS,
            source_device=root.get("sourceDevice") or "",
            exported_at_ms=int(root.get("exportedAtMs") or 0),
            payload=payload,
            conversion_notes=[n for n in root.get("conversionNotes") or []
                              if isinstance(n, str)],
        )

        # The hash is advisory for older files that predate it, but a *present*
        # hash that disagrees means the file was altered after export and the
        # import should stop rather than apply half-trusted state.
        declared = root.get("payloadHash")
        if isinstance(declared, str) and declared:
            actual = save.payload_hash()
            if declared != actual:
                raise PayloadHashMismatch(
                    "This save file has been modified since it was exported "
                    "and cannot be trusted.")
        return save

    # ---- preview -------------------------------------------------------

    def preview(self, species_name=None) -> dict:
        """What the confirmation dialog shows before anything is overwritten.

        Deliberately concrete. "Are you sure?" tells the user nothing; "this
        replaces 41 Pokemon including 3 shinies" lets them notice they picked the
        wrong file.
        """
        name_of = species_name or (lambda sid: f"#{sid}")
        active = None
        if self.payload.active:
            active = next((p for p in self.payload.collection
                           if p.id == self.payload.active.pokemon_id), None)
        if active is not None:
            current = name_of(active.current_species_id) + (" ✨" if active.shiny else "")
        elif self.payload.egg is not None:
            current = "Egg"
        else:
            current = "—"
        return {
            "sourcePlatform": self.source_platform,
            "sourceDevice": self.source_device,
            "exportedAtMs": self.exported_at_ms,
            "pokemonCount": len(self.payload.collection),
            "shinyCount": sum(1 for p in self.payload.collection if p.shiny),
            "dexCount": len(self.payload.dex),
            "currentPokemon": current,
            "spendableTokens": self.payload.wallet.spendable,
            "lifetimeTokens": self.payload.wallet.earned,
            "rareCandy": self.payload.inventory.rare_candy,
            "mints": self.payload.inventory.mint,
            "shinyCharms": self.payload.inventory.shiny_charm,
            "tradeCount": len(self.payload.trade_history),
            "eventCount": len(self.payload.ledger.events),
            "conversionNotes": list(self.conversion_notes),
        }
