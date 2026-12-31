"""Drives one synchronisation from greeting to commit.

I/O-free like `trade_session`: frames in, frames out. The transport supplies the
bytes, whether that is a LAN socket or a Cloudflared tunnel - the protocol does
not know or care which, and neither does this driver.

Commit ordering
---------------
::

    exchange vectors -> exchange events -> reconcile independently
    -> compare state hashes -> back up -> write journal -> READY
    -> persist merged state -> COMMIT -> COMMITTED -> advance watermarks

The backup and the journal both land before any state is replaced, so an
interruption anywhere leaves a recoverable position: either the journal is
absent and nothing was touched, or it is present and the merge can be finished
from the events it holds.

The Swift counterpart is `Sources/PokeTokenBarKit/Protocol/SyncSession.swift`.
"""

from __future__ import annotations

import time

from . import crypto, reconciler, sync_protocol as sp, wire
from .canonical import tagged_hash_hex
from .event import SyncEvent, Watermarks
from .event_ledger import EventLedger
from .sync_protocol import SyncJournal, SyncPreview

CLIENT_HELLO = "SYNC_CLIENT_HELLO"


def invite_proof(session_id: str, client_public_key: bytes, invite_secret: bytes) -> str:
    """Proof the joiner holds the remote-sync invite secret."""
    return tagged_hash_hex("ptb.sync-invite-proof.v1", {
        "sessionId": session_id,
        "clientPublicKey": client_public_key.hex(),
        "secret": invite_secret.hex(),
    })


def device_challenge_signature(private_key, session_id: str, challenge: bytes) -> bytes:
    """Sign a per-session challenge with the persistent device identity.

    This is what replaces the pairing code on every LAN sync after the first.
    The challenge is fresh each time, so a recorded signature cannot be replayed,
    and the pairing code itself is never stored or reused as a key.
    """
    return crypto.sign(private_key, challenge_message(session_id, challenge))


def challenge_message(session_id: str, challenge: bytes) -> bytes:
    return b"ptb.sync-challenge.v1|" + session_id.encode() + b"|" + challenge


class SyncDriver:
    def __init__(self, *, session_id: str, is_host: bool, profile_id: str,
                 device_id: str, display_name: str, platform: str,
                 ledger: EventLedger, identity_key=None,
                 trusted_peers: dict | None = None, clock=None,
                 require_trusted_peer: bool = False,
                 require_confirmation: bool = False,
                 auto_approve_trivial: bool = False,
                 persist_journal_callback=None, apply_callback=None) -> None:
        self.session_id = session_id
        self.is_host = is_host
        self.profile_id = profile_id
        self.device_id = device_id
        self.display_name = display_name
        self.platform = platform
        # Work on an isolated candidate ledger. EventLedger is a mutable Python
        # object (unlike Swift's value type); sharing the store's instance would
        # let an unapproved preview insert peer events into live/persisted state.
        # The application receives this copy only from the commit callback.
        self.ledger = EventLedger.from_canonical(ledger.canonical())
        self.identity_key = identity_key
        # deviceId -> Ed25519 public key hex, for LAN peers already paired.
        self.trusted_peers = dict(trusted_peers or {})
        self.require_trusted_peer = require_trusted_peer
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.require_confirmation = require_confirmation
        self.auto_approve_trivial = auto_approve_trivial
        self.persist_journal_callback = persist_journal_callback or (lambda _journal: None)
        self.apply_callback = apply_callback
        self.awaiting_approval = False

        self.session = sp.Session(profile_id, device_id, is_host)
        self.channel: wire.SecureChannel | None = None
        self.journal: SyncJournal | None = None
        self.preview: SyncPreview | None = None
        self.merged_state = None
        self.error: str | None = None
        self.committed = False
        self._challenge = crypto.random_bytes(32)
        self._peer_verified = False
        self.peer_identity_public_key_hex: str | None = None
        self._incoming: list[SyncEvent] = []
        self._before_state = None

    # ---- handshake -----------------------------------------------------

    def start_as_joiner(self, host_public_key: bytes, invite_secret: bytes) -> list[bytes]:
        ephemeral = crypto.generate_ephemeral()
        public = crypto.public_bytes(ephemeral)
        secret = crypto.shared_secret(ephemeral, host_public_key)
        keys = crypto.session_keys(secret, self.session_id, invite_secret,
                                   "sync", sp.VERSION)
        self.channel = wire.SecureChannel(self.session_id, keys, is_initiator=True)

        hello = wire.frame(wire.canonical.encode({
            "protocolVersion": sp.VERSION,
            "sessionId": self.session_id,
            "type": CLIENT_HELLO,
            "clientPublicKey": public.hex(),
            "inviteProof": invite_proof(self.session_id, public, invite_secret),
        }))
        return [hello, self._send(sp.SYNC_HELLO, self._hello_payload())]

    def accept_client_hello(self, frame_body: bytes, host_private_key,
                            invite_secret: bytes) -> None:
        try:
            root = wire.canonical.parse(frame_body)
        except (ValueError, wire.canonical.CanonicalError) as exc:
            raise wire.WireError(f"client hello is not canonical JSON: {exc}") from exc
        if not isinstance(root, dict) or root.get("type") != CLIENT_HELLO:
            raise wire.WireError("expected a sync client hello")
        if root.get("protocolVersion") != sp.VERSION:
            raise wire.BadProtocolVersion(str(root.get("protocolVersion")))
        if root.get("sessionId") != self.session_id:
            raise wire.WrongSession("client hello is for a different session")

        public = bytes.fromhex(root.get("clientPublicKey") or "")
        if len(public) != crypto.KEY_BYTES:
            raise wire.WireError("bad client public key")
        expected = invite_proof(self.session_id, public, invite_secret)
        if not crypto.constant_time_equals(
                (root.get("inviteProof") or "").encode(), expected.encode()):
            raise wire.WireError("invite proof does not match")

        secret = crypto.shared_secret(host_private_key, public)
        keys = crypto.session_keys(secret, self.session_id, invite_secret,
                                   "sync", sp.VERSION)
        self.channel = wire.SecureChannel(self.session_id, keys, is_initiator=False)

    def _hello_payload(self) -> dict:
        public_hex = None
        signature_hex = None
        if self.identity_key is not None:
            public_hex = crypto.public_bytes(self.identity_key).hex()
            signature_hex = device_challenge_signature(
                self.identity_key, self.session_id, self._challenge).hex()
        return sp.hello_payload(self.profile_id, self.device_id, self.display_name,
                                self.platform, public_hex,
                                self._challenge.hex(), signature_hex)

    # ---- inbound -------------------------------------------------------

    def handle(self, frame_body: bytes) -> list[bytes]:
        if self.channel is None:
            raise wire.WireError("no secure channel")
        type, payload = self.channel.open(frame_body)
        handler = {
            sp.SYNC_HELLO: self._on_hello,
            sp.SYNC_HELLO_ACK: self._on_hello_ack,
            sp.SYNC_STATE_VECTOR: self._on_state_vector,
            sp.SYNC_EVENTS: self._on_events,
            sp.SYNC_EVENTS_REQUEST: self._on_events_request,
            sp.SYNC_RECONCILE: self._on_reconcile,
            sp.SYNC_RECONCILE_ACK: self._on_reconcile_ack,
            sp.SYNC_READY: self._on_ready,
            sp.SYNC_COMMIT: self._on_commit,
            sp.SYNC_COMMITTED: self._on_committed,
            sp.PING: lambda _p: [self._send(sp.PONG, {})],
            sp.PONG: lambda _p: [],
            sp.ERROR: self._on_error,
        }.get(type)
        if handler is None:
            return [self._send(sp.ERROR, sp.error_payload("unknown_type", type))]
        return handler(payload) or []

    def _on_hello(self, payload: dict) -> list[bytes]:
        self.session.greet(payload)
        self._verify_peer_identity(payload)
        return [self._send(sp.SYNC_HELLO_ACK, self._hello_payload()),
                self._send(sp.SYNC_STATE_VECTOR,
                           sp.state_vector_payload(self.ledger.watermarks))]

    def _on_hello_ack(self, payload: dict) -> list[bytes]:
        self.session.greet(payload)
        self._verify_peer_identity(payload)
        return [self._send(sp.SYNC_STATE_VECTOR,
                           sp.state_vector_payload(self.ledger.watermarks))]

    def _verify_peer_identity(self, payload: dict) -> None:
        """For a peer we have paired with, the signature is not optional.

        Discovery on a LAN says a device *exists*; it says nothing about whether
        it is allowed. A known device that cannot sign the challenge is refused,
        which is what makes revocation mean something.
        """
        peer_device = payload.get("deviceId")
        if not peer_device or peer_device == self.device_id:
            raise sp.SyncError("Sync requires two different device identities.")
        expected_key = self.trusted_peers.get(peer_device)
        public_hex = payload.get("identityPublicKeyHex")
        if isinstance(public_hex, str) and len(public_hex) == 64:
            self.peer_identity_public_key_hex = public_hex
        if expected_key is None:
            if self.require_trusted_peer:
                raise sp.SyncError(
                    f"{payload.get('displayName') or 'that device'} is not a trusted "
                    "local device. Pair it again with a one-time code.")
            return                              # not a trusted-LAN peer
        signature_hex = payload.get("signatureHex")
        challenge_hex = payload.get("challengeHex")
        if public_hex != expected_key or not signature_hex or not challenge_hex:
            raise sp.SyncError(
                f"{payload.get('displayName') or 'that device'} could not prove its "
                "identity. If you revoked it, pair it again to sync.")
        message = challenge_message(self.session_id, bytes.fromhex(challenge_hex))
        if not crypto.verify(bytes.fromhex(signature_hex), message,
                             bytes.fromhex(public_hex)):
            raise sp.SyncError("the other device's identity signature did not verify")
        self._peer_verified = True

    def _on_state_vector(self, payload: dict) -> list[bytes]:
        self.session.receive_vector(payload)
        missing = self.ledger.missing_from(self.session.peer_watermarks)
        self.session.events_sent()
        return [self._send(sp.SYNC_EVENTS, sp.events_payload(missing))]

    def _on_events_request(self, payload: dict) -> list[bytes]:
        wanted = Watermarks.from_canonical(payload.get("watermarks"))
        return [self._send(sp.SYNC_EVENTS,
                           sp.events_payload(self.ledger.missing_from(wanted)))]

    def _on_events(self, payload: dict) -> list[bytes]:
        self._incoming = [e for e in (SyncEvent.from_canonical(x)
                                      for x in payload.get("events") or []) if e]
        self.session.events_received()
        if self.session.state != sp.EVENTS_EXCHANGED:
            return []
        return self._reconcile()

    def _reconcile(self) -> list[bytes]:
        """Merge, derive, and announce the resulting hash.

        The state before the merge is kept so the preview can describe the
        difference rather than just the destination.
        """
        self._before_state = reconciler.reconcile(self.ledger, self.profile_id)
        outgoing = len(self.ledger.missing_from(self.session.peer_watermarks))
        added = self.ledger.insert_many(self._incoming)
        state = reconciler.reconcile(self.ledger, self.profile_id)
        self.merged_state = state
        self.preview = self._build_preview(self._before_state, state, added, outgoing)
        self.session.reconciled(state.state_hash())
        return [self._send(sp.SYNC_RECONCILE,
                           sp.reconcile_payload(state.state_hash(), len(self.ledger.events)))]

    def _build_preview(self, before, after, incoming: int, outgoing: int) -> SyncPreview:
        before_ids = set(before.collection)
        after_ids = set(after.collection)
        return SyncPreview(
            incoming_event_count=incoming,
            outgoing_event_count=outgoing,
            peer_display_name=self.session.peer_display_name,
            progression_gained=after.wallet.earned - before.wallet.earned,
            pokemon_gained=len(after_ids - before_ids),
            pokemon_removed=len(before_ids - after_ids),
            trades_gained=len(set(after.trades) - set(before.trades)),
            currency_delta=after.wallet.spendable - before.wallet.spendable,
            recovery_xp=after.pending_recovery_xp,
            notes=list(after.notes))

    def _on_reconcile(self, payload: dict) -> list[bytes]:
        state_hash = payload.get("stateHash")
        if not isinstance(state_hash, str):
            return [self._send(sp.ERROR, sp.error_payload("bad_reconcile", "missing hash"))]
        self.session.peer_reconciled(state_hash)
        out = [self._send(sp.SYNC_RECONCILE_ACK,
                          {"stateHash": self.session.self_state_hash or ""})]
        if self.session.state == sp.RECONCILED:
            out.extend(self._go_ready())
        return out

    def _on_reconcile_ack(self, payload: dict) -> list[bytes]:
        state_hash = payload.get("stateHash")
        if isinstance(state_hash, str) and self.session.peer_state_hash is None:
            self.session.peer_reconciled(state_hash)
        if self.session.state == sp.RECONCILED:
            return self._go_ready()
        return []

    def _go_ready(self) -> list[bytes]:
        """Write the journal, then say we are ready.

        Order matters: announcing readiness before the journal exists would let
        the peer commit against a promise this device could not keep after a
        crash.
        """
        if self.journal is not None:
            return []
        needs_confirmation = (self.require_confirmation and not (
            self.auto_approve_trivial and self.preview is not None
            and self.preview.is_trivial))
        self.journal = SyncJournal(
            session_id=self.session_id, profile_id=self.profile_id,
            peer_device_id=self.session.peer_device_id or "",
            state_hash=self.session.self_state_hash or "",
            merged_events=self.ledger.ordered(),
            peer_watermarks=self.session.peer_watermarks,
            stage="preview" if needs_confirmation else "ready",
            updated_at_ms=self.clock())
        self.persist_journal_callback(self.journal)
        if needs_confirmation:
            self.awaiting_approval = True
            return []
        return self._announce_ready()

    def approve(self) -> list[bytes]:
        """User accepted the concrete preview; announce durable readiness."""
        if self.journal is None:
            raise sp.SyncError("There is no reconciled sync to approve yet.")
        if self.session.self_ready:
            return []
        self.awaiting_approval = False
        return self._announce_ready()

    def keepalive(self) -> list[bytes]:
        """Return an authenticated heartbeat while either user reviews."""
        return [self._send(sp.PING, {})]

    def _announce_ready(self) -> list[bytes]:
        if self.journal is not None:
            self.journal.stage = "ready"
            self.journal.updated_at_ms = self.clock()
            self.persist_journal_callback(self.journal)
        self.session.ready_self()
        out = [self._send(sp.SYNC_READY, {"stateHash": self.journal.state_hash})]
        if self.session.state == sp.READY:
            out.extend(self._commit())
        return out

    def _on_ready(self, payload: dict) -> list[bytes]:
        if self.journal is None or self.journal.state_hash != payload.get("stateHash"):
            raise sp.SyncError("The peer approved a different sync preview.")
        self.session.ready_peer()
        if self.session.state == sp.READY:
            return self._commit()
        return []

    def _commit(self) -> list[bytes]:
        if self.committed:
            return []
        # A local READY alone is not consent from both users. Only after
        # both approvals is it safe to persist a replayable decision.
        if self.journal is not None:
            self.journal.stage = "committed"
            self.journal.updated_at_ms = self.clock()
            self.persist_journal_callback(self.journal)
        if self.apply_callback is not None:
            self.apply_callback(self.merged_state, self.ledger)
        self.committed = True
        # Watermarks only advance once the merge is durable; acknowledging
        # events that were not persisted is how a device silently loses them.
        self.ledger.watermarks = self.ledger.watermarks.merged(self.session.peer_watermarks)
        self.session.mark_committed()
        self.persist_journal_callback(None)
        return [self._send(sp.SYNC_COMMIT, {"stateHash": self.session.self_state_hash or ""}),
                self._send(sp.SYNC_COMMITTED, {})]

    def _on_commit(self, payload: dict) -> list[bytes]:
        if (not self.session.self_ready or not self.session.peer_ready or
                self.session.self_state_hash != payload.get("stateHash")):
            raise sp.SyncError("Both devices must approve the same preview first.")
        return self._commit()

    def _on_committed(self, payload: dict) -> list[bytes]:
        self.session.mark_committed()
        return []

    def _on_error(self, payload: dict) -> list[bytes]:
        self.error = payload.get("message") or "sync error"
        return []

    def _send(self, type: str, payload: dict) -> bytes:
        if self.channel is None:
            raise wire.WireError("no secure channel")
        return self.channel.seal(type, payload)
