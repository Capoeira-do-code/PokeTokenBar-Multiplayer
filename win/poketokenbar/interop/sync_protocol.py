"""The synchronisation wire protocol and its state machine.

Documented in full in `docs/sync-protocol-v1.md`.

This is not "copy the newer save over the older one". Two installations can each
be used for a week; both hold real progress, and picking a winner throws half of
it away. Instead each side sends what the other is missing, both reconcile the
merged ledger *independently*, and both compute a `stateHash`. Only if the two
hashes match does either commit.

That last step is the safety net for the whole design. If the two
implementations ever disagree about a conflict rule, the hashes diverge and the
sync aborts with both states intact - which is recoverable - rather than writing
two different "merged" states to two machines, which is not.

The Swift counterpart is `Sources/PokeTokenBarKit/Protocol/SyncProtocol.swift`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .event import SyncEvent, Watermarks

VERSION = 1

SYNC_HELLO = "SYNC_HELLO"
SYNC_HELLO_ACK = "SYNC_HELLO_ACK"
SYNC_STATE_VECTOR = "SYNC_STATE_VECTOR"
SYNC_EVENTS_REQUEST = "SYNC_EVENTS_REQUEST"
SYNC_EVENTS = "SYNC_EVENTS"
SYNC_RECONCILE = "SYNC_RECONCILE"
SYNC_RECONCILE_ACK = "SYNC_RECONCILE_ACK"
SYNC_READY = "SYNC_READY"
SYNC_COMMIT = "SYNC_COMMIT"
SYNC_COMMITTED = "SYNC_COMMITTED"
PING = "PING"
PONG = "PONG"
ERROR = "ERROR"

# states
IDLE = "idle"
GREETED = "greeted"
VECTORS_EXCHANGED = "vectorsExchanged"
EVENTS_EXCHANGED = "eventsExchanged"
RECONCILED = "reconciled"
READY = "ready"
COMMITTED = "committed"
ABORTED = "aborted"


class SyncError(Exception):
    pass


class ProfileMismatch(SyncError):
    """The peer belongs to a different PokeTokenBar profile.

    Never merged silently. Two profiles have unrelated Pokemon UUIDs, unrelated
    wallets and unrelated trade histories; combining them would invent ownership
    that never existed on either side.
    """


class StateHashMismatch(SyncError):
    """The two sides reconciled the same events into different states.

    Aborts the sync and leaves both states untouched. A mismatch means one
    implementation has a bug, and guessing which would corrupt the good one.
    """


# ---- payloads ------------------------------------------------------------

def hello_payload(profile_id: str, device_id: str, display_name: str,
                  platform: str, identity_public_key_hex: str | None = None,
                  challenge_hex: str | None = None,
                  signature_hex: str | None = None) -> dict:
    """Who is calling.

    The signature fields are used by trusted LAN sync, where each peer proves it
    still holds the Ed25519 key it was paired with. Remote (Cloudflared) sync
    leaves them empty: there the invite secret is the authentication, and it is
    deliberately one-time.
    """
    return {
        "protocolVersion": VERSION,
        "profileId": profile_id,
        "deviceId": device_id,
        "displayName": display_name,
        "platform": platform,
        "identityPublicKeyHex": identity_public_key_hex,
        "challengeHex": challenge_hex,
        "signatureHex": signature_hex,
    }


def state_vector_payload(watermarks: Watermarks) -> dict:
    return {"watermarks": watermarks.canonical()}


def events_payload(events: list[SyncEvent]) -> dict:
    return {"events": [e.canonical() for e in events]}


def reconcile_payload(state_hash: str, event_count: int) -> dict:
    return {"stateHash": state_hash, "eventCount": event_count}


def error_payload(code: str, message: str) -> dict:
    return {"code": code, "message": message}


# ---- journal -------------------------------------------------------------

@dataclass
class SyncJournal:
    """Crash safety for the commit half of a sync.

    Written once both sides agree on the state hash and before the reconciled
    state is persisted. A restart that finds a journal knows the merge was
    agreed and can finish it; one that finds none knows nothing was applied.

    The merged event set is stored rather than the derived state: events are the
    source of truth, and re-deriving from them on resume cannot drift from what
    the peer computed.
    """

    session_id: str
    profile_id: str
    peer_device_id: str
    state_hash: str
    merged_events: list[SyncEvent] = field(default_factory=list)
    peer_watermarks: Watermarks = field(default_factory=Watermarks)
    stage: str = "ready"          # "ready" -> "committed"
    backup_path: str | None = None
    updated_at_ms: int = 0

    def canonical(self) -> dict:
        return {
            "sessionId": self.session_id,
            "profileId": self.profile_id,
            "peerDeviceId": self.peer_device_id,
            "stateHash": self.state_hash,
            "mergedEvents": [e.canonical() for e in self.merged_events],
            "peerWatermarks": self.peer_watermarks.canonical(),
            "stage": self.stage,
            "backupPath": self.backup_path,
            "updatedAtMs": self.updated_at_ms,
        }

    @classmethod
    def from_canonical(cls, d: dict) -> "SyncJournal | None":
        if not d or not d.get("sessionId"):
            return None
        return cls(
            session_id=d["sessionId"], profile_id=d.get("profileId") or "",
            peer_device_id=d.get("peerDeviceId") or "",
            state_hash=d.get("stateHash") or "",
            merged_events=[e for e in (SyncEvent.from_canonical(x)
                                       for x in d.get("mergedEvents") or []) if e],
            peer_watermarks=Watermarks.from_canonical(d.get("peerWatermarks")),
            stage=d.get("stage") or "ready",
            backup_path=d.get("backupPath"),
            updated_at_ms=int(d.get("updatedAtMs") or 0),
        )


@dataclass
class SyncPreview:
    """What the merge is about to do, in terms a player can check.

    Shown before anything is written when the reconciliation is non-trivial.
    A sync that silently reverts a purchase or removes a Pokemon is
    indistinguishable from a bug, so those outcomes get stated up front.
    """

    incoming_event_count: int = 0
    outgoing_event_count: int = 0
    peer_display_name: str = ""
    progression_gained: int = 0
    pokemon_gained: int = 0
    pokemon_removed: int = 0
    trades_gained: int = 0
    currency_delta: int = 0
    recovery_xp: int = 0
    notes: list = field(default_factory=list)

    @property
    def is_trivial(self) -> bool:
        """True when nothing needs the user's attention.

        A routine catch-up can apply without a dialog; anything that removes a
        Pokemon, reverts a purchase or moves progression cannot.
        """
        return not self.notes and self.pokemon_removed == 0 and self.recovery_xp == 0


class Session:
    """Tracks one synchronisation."""

    def __init__(self, profile_id: str, device_id: str, is_host: bool) -> None:
        self.state = IDLE
        self.profile_id = profile_id
        self.device_id = device_id
        self.is_host = is_host
        self.peer_profile_id: str | None = None
        self.peer_device_id: str | None = None
        self.peer_display_name = ""
        self.peer_platform = ""
        self.peer_watermarks = Watermarks()
        self.self_state_hash: str | None = None
        self.peer_state_hash: str | None = None
        self.self_ready = False
        self.peer_ready = False
        self.peer_events_received = False
        self.self_events_sent = False

    def greet(self, payload: dict) -> None:
        """Record the peer, refusing a different profile outright."""
        peer_profile = payload.get("profileId")
        if not isinstance(peer_profile, str) or not peer_profile:
            raise SyncError("peer did not identify its profile")
        if peer_profile != self.profile_id:
            raise ProfileMismatch(
                "That device belongs to a different PokeTokenBar profile. "
                "Syncing would mix two unrelated collections, so it has been "
                "stopped. Use Import Save if you meant to replace this "
                "profile with that one.")
        self.peer_profile_id = peer_profile
        self.peer_device_id = payload.get("deviceId")
        self.peer_display_name = payload.get("displayName") or ""
        self.peer_platform = payload.get("platform") or ""
        self.state = GREETED

    def receive_vector(self, payload: dict) -> None:
        self.peer_watermarks = Watermarks.from_canonical(payload.get("watermarks"))
        self.state = VECTORS_EXCHANGED

    def events_received(self) -> None:
        self.peer_events_received = True
        if self.self_events_sent:
            self.state = EVENTS_EXCHANGED

    def events_sent(self) -> None:
        self.self_events_sent = True
        if self.peer_events_received:
            self.state = EVENTS_EXCHANGED

    def reconciled(self, state_hash: str) -> None:
        self.self_state_hash = state_hash
        if self.peer_state_hash is not None:
            self._compare()

    def peer_reconciled(self, state_hash: str) -> None:
        self.peer_state_hash = state_hash
        if self.self_state_hash is not None:
            self._compare()

    def _compare(self) -> None:
        if self.self_state_hash != self.peer_state_hash:
            self.state = ABORTED
            raise StateHashMismatch(
                "The two devices reconciled the same history into different "
                "states, so nothing has been changed on either. "
                f"This device: {self.self_state_hash}; "
                f"{self.peer_display_name or 'the other device'}: {self.peer_state_hash}.")
        self.state = RECONCILED

    def ready_self(self) -> None:
        self.self_ready = True
        if self.peer_ready:
            self.state = READY

    def ready_peer(self) -> None:
        self.peer_ready = True
        if self.self_ready:
            self.state = READY

    def mark_committed(self) -> None:
        self.state = COMMITTED

    def abort(self) -> None:
        self.state = ABORTED
