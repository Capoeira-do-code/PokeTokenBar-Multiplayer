"""What a device did, recorded so other devices can replay it.

Two rules shape this module.

**Ordering is causal, not chronological.** `(device_id, device_sequence)` is the
ordering that means anything; `timestamp_ms` is for showing the user and is never
consulted to decide what happened first. Two machines' clocks disagree routinely,
and a laptop with a wrong date must not be able to rewrite another device's
history by claiming an earlier time.

**Random outcomes are recorded, never re-rolled.** A `POKEMON_HATCHED` event
carries the species, path, shininess, nature and rarity that were actually
rolled. A peer replaying it copies that result. If each device rolled its own
dice from the same event, the same hatch would produce a different Pokemon on
every machine and no two peers would ever agree on a state hash.

The Swift counterpart is `Sources/PokeTokenBarKit/Ledger/SyncEvent.swift`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .canonical import derive_uuid, tagged_hash_hex

# ---- event types ---------------------------------------------------------

USAGE_ACCRUED = "USAGE_ACCRUED"
USAGE_COMPACTED = "USAGE_COMPACTED"

POKEMON_HATCHED = "POKEMON_HATCHED"
POKEMON_EVOLVED = "POKEMON_EVOLVED"
POKEMON_GRADUATED = "POKEMON_GRADUATED"
POKEMON_PROGRESSED = "POKEMON_PROGRESSED"
POKEMON_DISCARDED = "POKEMON_DISCARDED"

SHOP_PURCHASED = "SHOP_PURCHASED"
SHOP_PURCHASE_REVERTED = "SHOP_PURCHASE_REVERTED"
ITEM_USED = "ITEM_USED"
ITEM_GRANTED = "ITEM_GRANTED"

POKEMON_PINNED = "POKEMON_PINNED"

TRADE_PREPARED = "TRADE_PREPARED"
TRADE_COMMITTED = "TRADE_COMMITTED"

CURRENCY_ADJUSTMENT = "CURRENCY_ADJUSTMENT"
PROGRESSION_RECOVERY = "PROGRESSION_RECOVERY"

DEVICE_PAIRED = "DEVICE_PAIRED"
DEVICE_REVOKED = "DEVICE_REVOKED"

ALL_TYPES = {
    USAGE_ACCRUED, USAGE_COMPACTED, POKEMON_HATCHED, POKEMON_EVOLVED,
    POKEMON_GRADUATED, POKEMON_PROGRESSED, POKEMON_DISCARDED, SHOP_PURCHASED,
    SHOP_PURCHASE_REVERTED, ITEM_USED, ITEM_GRANTED, POKEMON_PINNED,
    TRADE_PREPARED, TRADE_COMMITTED, CURRENCY_ADJUSTMENT, PROGRESSION_RECOVERY,
    DEVICE_PAIRED, DEVICE_REVOKED,
}


def derived_event_id(device_id: str, sequence: int) -> str:
    """The id is *derived* from `(device_id, sequence)` rather than random.

    That makes idempotent application free: the same slot delivered twice carries
    the same id, so a set keyed by id de-duplicates without any content
    comparison. It also makes a forged replacement detectable - `content_hash`
    differs while the id does not, which `EventLedger.insert` reports as a
    conflict instead of silently accepting either version.
    """
    return derive_uuid("ptb.event.v1", f"{device_id}:{sequence}")


@dataclass
class SyncEvent:
    profile_id: str
    device_id: str
    device_sequence: int          # monotonic per device, starting at 1
    timestamp_ms: int             # display only; never used for ordering
    type: str
    payload: dict = field(default_factory=dict)

    @property
    def event_id(self) -> str:
        return derived_event_id(self.device_id, self.device_sequence)

    def canonical(self) -> dict:
        return {
            "eventId": self.event_id,
            "profileId": self.profile_id,
            "deviceId": self.device_id,
            "deviceSequence": self.device_sequence,
            "timestampMs": self.timestamp_ms,
            "type": self.type,
            "payload": self.payload,
        }

    def content_hash(self) -> str:
        return tagged_hash_hex("ptb.event.v1", self.canonical())

    @classmethod
    def from_canonical(cls, d: dict) -> "SyncEvent | None":
        if not d or d.get("type") not in ALL_TYPES:
            return None
        if not d.get("profileId") or not d.get("deviceId"):
            return None
        return cls(d["profileId"], d["deviceId"],
                   max(0, int(d.get("deviceSequence") or 0)),
                   int(d.get("timestampMs") or 0), d["type"],
                   d.get("payload") or {})

    def order_key(self) -> tuple:
        """Total order used for folding and hashing.

        `(device_id, device_sequence)` - deterministic, and it respects each
        device's own ordering. It does **not** claim to know cross-device
        causality; where that matters (a committed trade versus a stale purchase)
        `reconciler` decides by domain rule rather than by position in this list.
        """
        return (self.device_id, self.device_sequence)


class Watermarks:
    """How far along each device this profile has caught up.

    The vector is what turns "sync" into a small request: a peer sends its
    watermarks, and the other side replies with exactly the events past them
    rather than the whole history.
    """

    __slots__ = ("sequences",)

    def __init__(self, sequences: dict[str, int] | None = None) -> None:
        self.sequences = dict(sequences or {})

    def get(self, device_id: str) -> int:
        return self.sequences.get(device_id, 0)

    def observe(self, event: SyncEvent) -> None:
        current = self.sequences.get(event.device_id, 0)
        if event.device_sequence > current:
            self.sequences[event.device_id] = event.device_sequence

    def merged(self, other: "Watermarks") -> "Watermarks":
        """Element-wise maximum.

        Watermarks only ever move forward, so merging two views of the world can
        never lose ground.
        """
        out = dict(self.sequences)
        for device, seq in other.sequences.items():
            out[device] = max(out.get(device, 0), seq)
        return Watermarks(out)

    def covers(self, event: SyncEvent) -> bool:
        return self.get(event.device_id) >= event.device_sequence

    def canonical(self) -> dict:
        return dict(self.sequences)

    @classmethod
    def from_canonical(cls, d: dict | None) -> "Watermarks":
        out = {}
        for key, value in (d or {}).items():
            if isinstance(value, int) and value >= 0:
                out[key] = value
        return cls(out)

    def __eq__(self, other) -> bool:
        return isinstance(other, Watermarks) and self.sequences == other.sequences

    def __repr__(self) -> str:
        return f"Watermarks({self.sequences!r})"
