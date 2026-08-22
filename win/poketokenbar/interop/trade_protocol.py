"""The trade wire protocol and its state machine.

Documented in full in `docs/trade-protocol-v1.md`. The two properties worth
stating here, because everything else follows from them:

**The proposal hash is symmetric.** Parties are sorted by trainer id before
hashing, so both peers compute the same `proposalHash` for the same trade
regardless of who is hosting. If it depended on who spoke first, the two sides
would compare different hashes and no trade would ever commit.

**Nothing commits on one side's say-so.** Both peers must lock, both must
confirm, and both must reach PREPARED and contribute a random nonce before a
commit certificate exists. Any edit to either offer clears both locks and both
confirmations, so a trade can never be committed against an offer the user has
not seen in its final form.

The Swift counterpart is `Sources/PokeTokenBarKit/Protocol/TradeProtocol.swift`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import crypto
from .canonical import tagged_hash_hex
from .model import Inventory, TradePokemon

VERSION = 1

# message types
HELLO = "HELLO"
HELLO_ACK = "HELLO_ACK"
COLLECTION = "COLLECTION"
PROPOSAL = "PROPOSAL"
PROPOSAL_UPDATE = "PROPOSAL_UPDATE"
LOCK = "LOCK"
UNLOCK = "UNLOCK"
CONFIRM = "CONFIRM"
PREPARE = "PREPARE"
PREPARED = "PREPARED"
COMMIT_CERTIFICATE = "COMMIT_CERTIFICATE"
APPLY = "APPLY"
COMMITTED = "COMMITTED"
ABORT = "ABORT"
PING = "PING"
PONG = "PONG"
ERROR = "ERROR"

# states
IDLE = "idle"
CONNECTED = "connected"
EXCHANGING_COLLECTIONS = "exchangingCollections"
NEGOTIATING = "negotiating"
LOCKED = "locked"
CONFIRMED = "confirmed"
PREPARING = "preparing"
STATE_PREPARED = "prepared"
COMMITTING = "committing"
STATE_COMMITTED = "committed"
ABORTED = "aborted"


class ProtocolError(Exception):
    pass


class UnexpectedMessage(ProtocolError):
    pass


class ProposalHashMismatch(ProtocolError):
    pass


@dataclass
class Offer:
    """What one trainer is putting up.

    Both halves may be empty, one may be empty, or both may hold Pokemon and
    tokens - every combination the specification lists is just a value of this
    type, so none of them needs a special case.
    """

    pokemon: list[str] = field(default_factory=list)
    tokens: int = 0
    items: Inventory = field(default_factory=Inventory)

    @property
    def is_empty(self) -> bool:
        return not self.pokemon and self.tokens == 0 and self.items.is_empty

    def canonical(self) -> dict:
        # Sorted so that re-ordering the UI list does not change the hash.
        value = {"pokemon": sorted(self.pokemon), "tokens": max(0, self.tokens)}
        # Omit an empty inventory so item-capable builds retain the exact v1
        # proposal hash when trading only Pokemon/tokens with an older build.
        if not self.items.is_empty:
            value["items"] = self.items.canonical()
        return value

    @classmethod
    def from_canonical(cls, d: dict) -> "Offer":
        d = d or {}
        tokens = d.get("tokens")
        return cls([p for p in (d.get("pokemon") or []) if isinstance(p, str)],
                   max(0, tokens if isinstance(tokens, int) else 0),
                   Inventory.from_stored(d.get("items") or {}))


@dataclass
class Proposal:
    """A complete trade, from both sides' point of view."""

    trade_id: str
    party_a: str
    party_b: str
    offer_a: Offer
    offer_b: Offer

    @classmethod
    def between(cls, trade_id: str, self_trainer: str, self_offer: Offer,
                peer_trainer: str, peer_offer: Offer) -> "Proposal":
        """Build a proposal with the parties in canonical order.

        The caller passes "mine" and "theirs"; this sorts them by trainer id so
        both peers produce the same value and therefore the same hash.
        """
        if self_trainer <= peer_trainer:
            return cls(trade_id, self_trainer, peer_trainer, self_offer, peer_offer)
        return cls(trade_id, peer_trainer, self_trainer, peer_offer, self_offer)

    def canonical(self) -> dict:
        return {
            "tradeId": self.trade_id,
            "partyA": self.party_a,
            "partyB": self.party_b,
            "offerA": self.offer_a.canonical(),
            "offerB": self.offer_b.canonical(),
            "protocolVersion": VERSION,
        }

    def proposal_hash(self) -> str:
        return tagged_hash_hex("ptb.trade-proposal.v1", self.canonical())

    @classmethod
    def from_canonical(cls, d: dict) -> "Proposal | None":
        if not d or not d.get("tradeId") or not d.get("partyA") or not d.get("partyB"):
            return None
        return cls(d["tradeId"], d["partyA"], d["partyB"],
                   Offer.from_canonical(d.get("offerA")),
                   Offer.from_canonical(d.get("offerB")))

    def offer_for(self, trainer: str) -> Offer:
        return self.offer_a if trainer == self.party_a else self.offer_b

    def counter_offer_for(self, trainer: str) -> Offer:
        return self.offer_b if trainer == self.party_a else self.offer_a


@dataclass
class CommitCertificate:
    """Proof that both sides reached PREPARED.

    Each party contributes a random nonce that only it knows until it sends
    PREPARED. A certificate can therefore only be computed once *both* have
    committed to the trade - which is what makes it safe to treat the
    certificate's existence as "this trade is going to happen" and finish
    applying it after a crash.

    Deriving it from the session keys instead would not work: both peers can
    compute every session key, so such a token would prove nothing about the
    other side.
    """

    trade_id: str
    proposal_hash: str
    party_a: str
    party_b: str
    nonce_a: str
    nonce_b: str

    def canonical(self) -> dict:
        return {"tradeId": self.trade_id, "proposalHash": self.proposal_hash,
                "partyA": self.party_a, "partyB": self.party_b,
                "nonceA": self.nonce_a, "nonceB": self.nonce_b}

    def value(self) -> str:
        return tagged_hash_hex("ptb.trade-certificate.v1", self.canonical())

    @classmethod
    def from_canonical(cls, d: dict) -> "CommitCertificate | None":
        if not d or not d.get("tradeId"):
            return None
        return cls(d["tradeId"], d.get("proposalHash") or "", d.get("partyA") or "",
                   d.get("partyB") or "", d.get("nonceA") or "", d.get("nonceB") or "")


class Session:
    """Tracks one trade's negotiation.

    Kept free of I/O so the whole state machine can be driven in tests without a
    socket - the disconnect, duplicate-message and restart cases are all just
    call sequences against this class.
    """

    def __init__(self, self_trainer: str, is_host: bool) -> None:
        self.state = IDLE
        self.proposal: Proposal | None = None
        self.self_locked = False
        self.peer_locked = False
        self.self_confirmed = False
        self.peer_confirmed = False
        self.self_nonce: str | None = None
        self.peer_nonce: str | None = None
        self.certificate: CommitCertificate | None = None
        self.self_trainer = self_trainer
        self.peer_trainer: str | None = None
        self.is_host = is_host

    @property
    def both_locked(self) -> bool:
        return self.self_locked and self.peer_locked

    @property
    def both_confirmed(self) -> bool:
        return self.self_confirmed and self.peer_confirmed

    @property
    def is_commit_point_reached(self) -> bool:
        """True once the trade is safe to apply even if the connection dies."""
        return self.certificate is not None

    def connected(self, peer_trainer: str) -> None:
        self.peer_trainer = peer_trainer
        self.state = CONNECTED

    def collections_exchanged(self) -> None:
        if self.state == CONNECTED:
            self.state = EXCHANGING_COLLECTIONS

    def update_proposal(self, next_proposal: Proposal) -> None:
        """Any change to either offer clears both locks and both confirmations.

        The rule the specification is emphatic about, and the reason it is
        enforced here rather than in the UI: a peer that edits its offer after
        you confirmed must not be able to commit the trade you agreed to a
        moment ago.
        """
        changed = (self.proposal is None
                   or self.proposal.proposal_hash() != next_proposal.proposal_hash())
        self.proposal = next_proposal
        if changed:
            self.self_locked = self.peer_locked = False
            self.self_confirmed = self.peer_confirmed = False
            self.self_nonce = self.peer_nonce = None
            self.certificate = None
        if self.state != NEGOTIATING:
            self.state = NEGOTIATING

    def lock_self(self) -> None:
        if self.proposal is None:
            return
        self.self_locked = True
        if self.both_locked:
            self.state = LOCKED

    def lock_peer(self) -> None:
        if self.proposal is None:
            return
        self.peer_locked = True
        if self.both_locked:
            self.state = LOCKED

    def unlock_self(self) -> None:
        self.self_locked = False
        self.self_confirmed = self.peer_confirmed = False
        self.state = NEGOTIATING

    def unlock_peer(self) -> None:
        self.peer_locked = False
        self.self_confirmed = self.peer_confirmed = False
        self.state = NEGOTIATING

    def confirm_self(self) -> None:
        """Confirmation is only meaningful once both offers are locked."""
        if not self.both_locked:
            raise UnexpectedMessage(f"CONFIRM while in state {self.state}")
        self.self_confirmed = True
        if self.both_confirmed:
            self.state = CONFIRMED

    def confirm_peer(self) -> None:
        if not self.both_locked:
            raise UnexpectedMessage(f"CONFIRM while in state {self.state}")
        self.peer_confirmed = True
        if self.both_confirmed:
            self.state = CONFIRMED

    def begin_prepare(self, nonce: str) -> None:
        self.self_nonce = nonce
        self.state = PREPARING

    def peer_prepared(self, nonce: str) -> None:
        self.peer_nonce = nonce
        if self.self_nonce is not None:
            self.state = STATE_PREPARED

    def make_certificate(self) -> CommitCertificate | None:
        """Both nonces are in, so the certificate can be computed."""
        if self.proposal is None or self.self_nonce is None or self.peer_nonce is None:
            return None
        is_a = self.self_trainer == self.proposal.party_a
        certificate = CommitCertificate(
            self.proposal.trade_id, self.proposal.proposal_hash(),
            self.proposal.party_a, self.proposal.party_b,
            self.self_nonce if is_a else self.peer_nonce,
            self.peer_nonce if is_a else self.self_nonce)
        self.certificate = certificate
        self.state = COMMITTING
        return certificate

    def adopt_certificate(self, incoming: CommitCertificate) -> None:
        """Accept a certificate the peer computed, checking it against ours."""
        if self.proposal is None:
            raise UnexpectedMessage("COMMIT_CERTIFICATE before a proposal")
        if incoming.proposal_hash != self.proposal.proposal_hash():
            raise ProposalHashMismatch(
                f"peer certificate is for {incoming.proposal_hash}, "
                f"this side has {self.proposal.proposal_hash()}")
        self.certificate = incoming
        self.peer_nonce = (incoming.nonce_b if self.self_trainer == self.proposal.party_a
                           else incoming.nonce_a)
        self.state = COMMITTING

    def mark_committed(self) -> None:
        self.state = STATE_COMMITTED

    def abort(self) -> None:
        self.state = ABORTED


# ---- payload helpers -----------------------------------------------------

def hello_payload(trainer_id: str, display_name: str, platform: str) -> dict:
    # Only what the other trainer needs to see. No device id, no profile id, no
    # OS account name.
    return {"protocolVersion": VERSION, "trainerId": trainer_id,
            "displayName": display_name, "platform": platform}


def collection_payload(pokemon: list[TradePokemon], spendable_tokens: int,
                       inventory: Inventory | None = None) -> dict:
    payload = {"pokemon": [p.stored() for p in sorted(pokemon, key=lambda p: p.id)],
               "spendableTokens": spendable_tokens}
    if inventory is not None:
        payload["inventory"] = inventory.canonical()
        payload["supportsItemTrade"] = True
    return payload


def error_payload(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def new_nonce() -> str:
    return crypto.random_bytes(32).hex()
