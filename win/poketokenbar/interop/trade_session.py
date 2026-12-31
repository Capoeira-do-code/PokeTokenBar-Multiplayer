"""Drives one trade from handshake to commit.

Deliberately I/O-free: `start()` and `handle()` take and return *frames*, so the
whole protocol - including every disconnect, duplicate and restart case - can be
exercised without a socket. `trade_transport.py` supplies the bytes.

Handshake
---------
The joiner opens with a single plaintext frame carrying its ephemeral public key
and a proof that it holds the invite secret. Everything after that is encrypted.

The proof exists so the host can reject a stranger before doing key-agreement
work, and so an invite can be burned on first use. It is not what provides
secrecy - the invite secret is mixed into the HKDF salt, so a peer without it
cannot produce a frame the other side will decrypt at all.

Commit
------
The host computes the certificate once both nonces are in and sends it. Both
sides persist it *before* applying, so a crash at any point leaves exactly one
recoverable answer. See `trade_ledger` for why that ordering matters.

The Swift counterpart is `Sources/PokeTokenBarKit/Protocol/TradeSession.swift`.
"""

from __future__ import annotations

import time

from . import crypto, trade_protocol as tp, wire
from .canonical import tagged_hash_hex
from .model import Inventory, TradePokemon
from .trade_ledger import TradeLedger
from .trade_protocol import CommitCertificate, Offer, Proposal

CLIENT_HELLO = "CLIENT_HELLO"


def invite_proof(session_id: str, client_public_key: bytes, invite_secret: bytes) -> str:
    """Proof the joiner holds the invite secret.

    A hash, not a signature: there is no long-lived key here, and the secret is
    a shared bearer credential. Compared in constant time by the host.
    """
    return tagged_hash_hex("ptb.trade-invite-proof.v1", {
        "sessionId": session_id,
        "clientPublicKey": client_public_key.hex(),
        "secret": invite_secret.hex(),
    })


class TradeDriver:
    """One side of a trade.

    `outbound` frames are returned rather than written, so the caller owns the
    socket and this owns the rules.
    """

    def __init__(self, *, session_id: str, is_host: bool, trainer_id: str,
                 display_name: str, platform: str, ledger: TradeLedger,
                 owned_pokemon: dict[str, TradePokemon], wallet_spendable: int,
                 owned_items: Inventory | None = None,
                 clock=None, persist_callback=None, apply_callback=None,
                 validate_live_offer=None) -> None:
        self.session_id = session_id
        self.is_host = is_host
        self.trainer_id = trainer_id
        self.display_name = display_name
        self.platform = platform
        self.ledger = ledger
        self.owned = dict(owned_pokemon)
        self.wallet_spendable = wallet_spendable
        self.owned_items = owned_items or Inventory()
        self.clock = clock or (lambda: int(time.time() * 1000))
        # Product callers use this hook to durably publish every transaction
        # journal transition before the protocol sends the corresponding frame.
        # Tests and pure protocol users can continue omitting it.
        self.persist_callback = persist_callback or (lambda: None)
        self.apply_callback = apply_callback
        self.validate_live_offer = validate_live_offer

        self.session = tp.Session(trainer_id, is_host)
        self.channel: wire.SecureChannel | None = None
        self.peer_display_name = ""
        self.peer_platform = ""
        self.peer_collection: list[TradePokemon] = []
        self.peer_spendable = 0
        self.peer_inventory = Inventory()
        self.peer_supports_items = False
        self.self_offer = Offer()
        self.peer_offer = Offer()
        # Whether the peer has stated an offer at all. Distinct from "the offer
        # is non-empty": giving a Pokemon away for nothing is a legal trade, and
        # a caller waiting for the peer to declare must not hang on it.
        self.peer_offer_seen = False
        self.applied = None
        self.error: str | None = None
        self._collection_sent = False

    # ---- handshake -----------------------------------------------------

    def start_as_joiner(self, host_public_key: bytes, invite_secret: bytes) -> list[bytes]:
        """Open the connection: plaintext key exchange, then an encrypted HELLO."""
        ephemeral = crypto.generate_ephemeral()
        public = crypto.public_bytes(ephemeral)
        secret = crypto.shared_secret(ephemeral, host_public_key)
        keys = crypto.session_keys(secret, self.session_id, invite_secret,
                                   "trade", tp.VERSION)
        self.channel = wire.SecureChannel(self.session_id, keys, is_initiator=True)

        hello = wire.frame(wire.canonical.encode({
            "protocolVersion": tp.VERSION,
            "sessionId": self.session_id,
            "type": CLIENT_HELLO,
            "clientPublicKey": public.hex(),
            "inviteProof": invite_proof(self.session_id, public, invite_secret),
        }))
        encrypted = self.channel.seal(tp.HELLO, tp.hello_payload(
            self.trainer_id, self.display_name, self.platform))
        return [hello, encrypted]

    def accept_client_hello(self, frame_body: bytes, host_private_key,
                            invite_secret: bytes) -> None:
        """Host side of the handshake. Raises if the peer cannot prove the invite."""
        try:
            root = wire.canonical.parse(frame_body)
        except (ValueError, wire.canonical.CanonicalError) as exc:
            raise wire.WireError(f"client hello is not canonical JSON: {exc}") from exc
        if not isinstance(root, dict) or root.get("type") != CLIENT_HELLO:
            raise wire.WireError("expected a client hello")
        if root.get("protocolVersion") != tp.VERSION:
            raise wire.BadProtocolVersion(
                f"peer speaks protocol {root.get('protocolVersion')}")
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
                                   "trade", tp.VERSION)
        # The host is the responder; key direction follows from that, not from
        # who happens to speak first.
        self.channel = wire.SecureChannel(self.session_id, keys, is_initiator=False)

    # ---- offers --------------------------------------------------------

    def set_offer(self, pokemon: list[str], tokens: int,
                  items: Inventory | None = None) -> list[bytes]:
        """Change what this side is putting up, and tell the peer.

        Every change re-derives the proposal, which clears both locks and both
        confirmations - see `Session.update_proposal`.
        """
        self.self_offer = Offer(list(pokemon), max(0, tokens), items or Inventory())
        # Update *this* side's session too, not just the peer's. Without it the
        # stored proposal keeps the previous offer, so a later LOCK or
        # certificate is checked against a version of the trade that no longer
        # exists — and editing your own offer would not clear your own lock.
        self.session.update_proposal(self._proposal())
        return [self._send(tp.PROPOSAL_UPDATE, {"offer": self.self_offer.canonical()})]

    def lock(self) -> list[bytes]:
        self.session.lock_self()
        return [self._send(tp.LOCK, {"proposalHash": self._proposal().proposal_hash()})]

    def unlock(self) -> list[bytes]:
        self.session.unlock_self()
        return [self._send(tp.UNLOCK, {})]

    def confirm(self) -> list[bytes]:
        """Confirm, and if the peer already has, begin the two-phase commit."""
        self.session.confirm_self()
        out = [self._send(tp.CONFIRM, {"proposalHash": self._proposal().proposal_hash()})]
        if self.session.both_confirmed:
            out.extend(self._begin_prepare())
        return out

    def keepalive(self) -> list[bytes]:
        """Return an authenticated heartbeat for an otherwise idle trade."""
        return [self._send(tp.PING, {})]

    def abort_trade(self, reason: str = "cancelled by trainer") -> list[bytes]:
        """Tell the peer the user cancelled, then release local reservations."""
        frames = [self._send(tp.ABORT, {"reason": reason})]
        self.release_uncommitted()
        self.session.abort()
        return frames

    # ---- inbound -------------------------------------------------------

    def handle(self, frame_body: bytes) -> list[bytes]:
        """Process one frame *body* and return framed replies.

        Bodies in, frames out: the transport owns `wire.next_frame`, and keeping
        that split means the driver never has to care whether the bytes arrived
        in one read or five.
        """
        if self.channel is None:
            raise wire.WireError("no secure channel")
        type, payload = self.channel.open(frame_body)
        handler = getattr(self, f"_on_{type.lower()}", None)
        if handler is None:
            return [self._send(tp.ERROR, tp.error_payload("unknown_type", type))]
        return handler(payload) or []

    def _on_hello(self, payload: dict) -> list[bytes]:
        self._absorb_peer(payload)
        return [self._send(tp.HELLO_ACK, tp.hello_payload(
            self.trainer_id, self.display_name, self.platform))] + self._send_collection()

    def _on_hello_ack(self, payload: dict) -> list[bytes]:
        self._absorb_peer(payload)
        return self._send_collection()

    def _on_collection(self, payload: dict) -> list[bytes]:
        self.peer_collection = [p for p in (TradePokemon.from_stored(x)
                                            for x in payload.get("pokemon") or []) if p]
        spendable = payload.get("spendableTokens")
        self.peer_spendable = spendable if isinstance(spendable, int) else 0
        self.peer_supports_items = payload.get("supportsItemTrade") is True
        self.peer_inventory = Inventory.from_stored(payload.get("inventory") or {})
        self.session.collections_exchanged()
        self.session.update_proposal(self._proposal())
        return []

    def _on_proposal_update(self, payload: dict) -> list[bytes]:
        self.peer_offer = Offer.from_canonical(payload.get("offer") or {})
        self.peer_offer_seen = True
        self.session.update_proposal(self._proposal())
        return []

    _on_proposal = _on_proposal_update

    def _on_lock(self, payload: dict) -> list[bytes]:
        expected = self._proposal().proposal_hash()
        if payload.get("proposalHash") != expected:
            # The peer locked a version of the offer this side never saw.
            return [self._send(tp.ERROR, tp.error_payload(
                "proposal_mismatch", "the offers changed; please review again"))]
        self.session.lock_peer()
        return []

    def _on_unlock(self, payload: dict) -> list[bytes]:
        self.session.unlock_peer()
        return []

    def _on_confirm(self, payload: dict) -> list[bytes]:
        if payload.get("proposalHash") != self._proposal().proposal_hash():
            return [self._send(tp.ERROR, tp.error_payload(
                "proposal_mismatch", "the offers changed; please review again"))]
        self.session.confirm_peer()
        if self.session.both_confirmed and self.session.self_nonce is None \
                and self.session.self_confirmed:
            return self._begin_prepare()
        return []

    def _on_prepare(self, payload: dict) -> list[bytes]:
        return []

    def _on_prepared(self, payload: dict) -> list[bytes]:
        nonce = payload.get("nonce")
        if not isinstance(nonce, str):
            return [self._send(tp.ERROR, tp.error_payload("bad_prepared", "missing nonce"))]
        self.session.peer_prepared(nonce)
        # By convention the host mints the certificate; one author avoids two
        # certificates racing for the same trade.
        if self.is_host and self.session.self_nonce is not None:
            certificate = self.session.make_certificate()
            if certificate is not None:
                self.ledger.record_certificate(certificate, self.clock())
                self.persist_callback()
                out = [self._send(tp.COMMIT_CERTIFICATE, certificate.canonical())]
                out.extend(self._apply_now())
                return out
        return []

    def _on_commit_certificate(self, payload: dict) -> list[bytes]:
        certificate = CommitCertificate.from_canonical(payload)
        if certificate is None:
            return [self._send(tp.ERROR, tp.error_payload("bad_certificate", "unreadable"))]
        self.session.adopt_certificate(certificate)
        # Persist *before* applying. This is the commit point.
        self.ledger.record_certificate(certificate, self.clock())
        self.persist_callback()
        return self._apply_now()

    def _on_apply(self, payload: dict) -> list[bytes]:
        return self._apply_now()

    def _on_committed(self, payload: dict) -> list[bytes]:
        self.session.mark_committed()
        return []

    def _on_abort(self, payload: dict) -> list[bytes]:
        self.error = payload.get("reason") or "the other trainer cancelled"
        self.release_uncommitted()
        self.session.abort()
        return []

    def _on_error(self, payload: dict) -> list[bytes]:
        self.error = payload.get("message") or "protocol error"
        return []

    def _on_ping(self, payload: dict) -> list[bytes]:
        return [self._send(tp.PONG, {})]

    def _on_pong(self, payload: dict) -> list[bytes]:
        return []

    # ---- two-phase commit ----------------------------------------------

    def _begin_prepare(self) -> list[bytes]:
        """Reserve, journal, then announce readiness with a fresh nonce."""
        proposal = self._proposal()
        wanted = set(proposal.counter_offer_for(self.trainer_id).pokemon)
        incoming = [p for p in self.peer_collection if p.id in wanted]
        if ({p.id for p in incoming} != wanted or len(incoming) != len(wanted)
                or not wanted.isdisjoint(self.owned)):
            raise ValueError("The offered collection changed. Reconnect and review it.")
        if self.validate_live_offer is not None:
            self.validate_live_offer(self.self_offer)
        self.ledger.reserve(
            trade_id=proposal.trade_id, proposal=proposal, self_trainer=self.trainer_id,
            peer_trainer=self.session.peer_trainer or "",
            peer_display_name=self.peer_display_name,
            owned_pokemon=set(self.owned), wallet_spendable=self.wallet_spendable,
            incoming_pokemon=incoming, now_ms=self.clock(),
            owned_items=self.owned_items)

        nonce = tp.new_nonce()
        self.session.begin_prepare(nonce)
        self.ledger.mark_prepared(proposal.trade_id, nonce, self.clock())
        self.persist_callback()
        return [self._send(tp.PREPARE, {"proposalHash": proposal.proposal_hash()}),
                self._send(tp.PREPARED, {"nonce": nonce})]

    def _apply_now(self) -> list[bytes]:
        proposal = self._proposal()
        applied = self.ledger.apply(proposal.trade_id, self.clock(), self.apply_callback)
        if applied is None:
            return []                      # already done; a replay changes nothing
        self.persist_callback()
        self.applied = applied
        self.session.mark_committed()
        return [self._send(tp.COMMITTED, {"tradeId": proposal.trade_id})]

    def release_uncommitted(self) -> None:
        proposal = self.session.proposal
        journal = self.ledger.journals.get(proposal.trade_id) if proposal else None
        if journal is None or journal.certificate is not None or journal.stage == tp.ABORTED:
            return
        self.ledger.abort(proposal.trade_id, self.clock())
        self.persist_callback()

    # ---- helpers -------------------------------------------------------

    def _absorb_peer(self, payload: dict) -> None:
        trainer = payload.get("trainerId")
        if not isinstance(trainer, str) or not trainer:
            raise ValueError("The other trainer did not provide an identity.")
        if trainer == self.trainer_id:
            raise ValueError("These devices share a trainer. Use Devices & Sync instead.")
        self.session.connected(trainer)
        self.peer_display_name = payload.get("displayName") or ""
        self.peer_platform = payload.get("platform") or ""

    def _send_collection(self) -> list[bytes]:
        if self._collection_sent:
            return []
        self._collection_sent = True
        tradeable = [p for p in self.owned.values()
                     if p.id not in self.ledger.reserved_pokemon]
        return [self._send(tp.COLLECTION, tp.collection_payload(
            tradeable, self.ledger.available_tokens(self.wallet_spendable),
            self.ledger.available_items(self.owned_items)))]

    def _proposal(self) -> Proposal:
        return Proposal.between(self.session_id, self.trainer_id, self.self_offer,
                                self.session.peer_trainer or "", self.peer_offer)

    def _send(self, type: str, payload: dict) -> bytes:
        if self.channel is None:
            raise wire.WireError("no secure channel")
        return self.channel.seal(type, payload)
