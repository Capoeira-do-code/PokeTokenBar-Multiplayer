"""The append-only log of everything that happened to this profile.

Append-only is what makes offline-first work: two devices used independently for
a week produce two disjoint sets of events, and merging them is a set union
rather than a decision about which file is "newer". Nothing is ever rewritten in
place - a reverted purchase is a *new* `SHOP_PURCHASE_REVERTED` event, not a
deleted `SHOP_PURCHASED` one, so every peer reaches the same answer no matter
which order the two events arrive in.

The Swift counterpart is `Sources/PokeTokenBarKit/Ledger/EventLedger.swift`.
"""

from __future__ import annotations

from .event import USAGE_ACCRUED, SyncEvent, Watermarks


class SlotConflict(Exception):
    """Two different events claim the same `(device_id, sequence)` slot.

    Someone's ledger is corrupt or forged; picking a winner silently would hide
    it.
    """


class EventLedger:
    __slots__ = ("events", "watermarks", "compacted_usage")

    def __init__(self) -> None:
        self.events: dict[str, SyncEvent] = {}
        self.watermarks = Watermarks()
        # Usage folded away by `compact_usage`, kept so totals survive pruning.
        self.compacted_usage = 0

    # ---- mutation ------------------------------------------------------

    def insert(self, event: SyncEvent) -> bool:
        """Insert one event. Idempotent: re-delivering a known event is a no-op."""
        existing = self.events.get(event.event_id)
        if existing is not None:
            if existing.content_hash() != event.content_hash():
                raise SlotConflict(
                    f"device {event.device_id} sequence {event.device_sequence} "
                    "has two different events")
            return False
        self.events[event.event_id] = event
        self.watermarks.observe(event)
        return True

    def insert_many(self, batch) -> int:
        return sum(1 for event in batch if self.insert(event))

    def append(self, profile_id: str, device_id: str, timestamp_ms: int,
               type: str, payload: dict) -> SyncEvent:
        """Append a locally generated event, numbering it automatically."""
        event = SyncEvent(profile_id, device_id, self.next_sequence(device_id),
                          timestamp_ms, type, payload)
        self.insert(event)
        return event

    # ---- queries -------------------------------------------------------

    def ordered(self) -> list[SyncEvent]:
        """Events in the fold order - see `SyncEvent.order_key`."""
        return sorted(self.events.values(), key=SyncEvent.order_key)

    def of_type(self, type: str) -> list[SyncEvent]:
        return [e for e in self.ordered() if e.type == type]

    def missing_from(self, peer: Watermarks) -> list[SyncEvent]:
        """Everything the peer is missing, given the watermarks it sent."""
        return [e for e in self.ordered() if not peer.covers(e)]

    def next_sequence(self, device_id: str) -> int:
        return self.watermarks.get(device_id) + 1

    # ---- compaction ----------------------------------------------------

    def compact_usage(self, floor: Watermarks, known_devices: list[str]) -> int:
        """Fold usage events every known device has already seen into one total.

        Usage events carry per-call contribution ids so the same coding session
        observed by two installs is only counted once. That list grows without
        bound, so once *every* known device's watermark is past an event, no
        future merge can need its ids again and the amount can be collapsed.

        The cut-off is the caller-supplied floor - the **minimum** watermark
        across known devices, not this device's own: compacting past a peer that
        is still behind would drop the very ids it needs to de-duplicate against.
        """
        if not known_devices:
            return 0
        removed = 0
        for event_id, event in list(self.events.items()):
            if event.type != USAGE_ACCRUED:
                continue
            if floor.get(event.device_id) < event.device_sequence:
                continue
            self.compacted_usage += int(event.payload.get("amount") or 0)
            del self.events[event_id]
            removed += 1
        return removed

    # ---- serialization -------------------------------------------------

    def canonical(self) -> dict:
        return {
            "events": [e.canonical() for e in self.ordered()],
            "watermarks": self.watermarks.canonical(),
            "compactedUsage": self.compacted_usage,
        }

    @classmethod
    def from_canonical(cls, d: dict | None) -> "EventLedger":
        ledger = cls()
        for raw in (d or {}).get("events") or []:
            event = SyncEvent.from_canonical(raw)
            if event is None:
                continue
            try:
                ledger.insert(event)
            except SlotConflict:
                # A stored ledger can legitimately contain a slot conflict if it
                # was hand-edited; keep the first and carry on rather than
                # refusing to load the profile at all.
                continue
        ledger.watermarks = ledger.watermarks.merged(
            Watermarks.from_canonical((d or {}).get("watermarks")))
        ledger.compacted_usage = int((d or {}).get("compactedUsage") or 0)
        return ledger
