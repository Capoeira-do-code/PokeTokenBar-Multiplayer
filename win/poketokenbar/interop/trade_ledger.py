"""The durable half of a trade: reservations, the journal, and crash recovery.

A trade moves assets between two machines that can each lose power at any
moment. The rule that makes that survivable is a single ordering::

    reserve -> persist journal -> both PREPARED -> persist certificate -> apply

The certificate is the commit point. Written before anything is applied, so a
restart can tell the two cases apart with no ambiguity:

- **certificate present** - both sides agreed; finish applying, exactly once.
- **certificate absent** - nobody can have committed; release the reservations
  and abort.

There is no third case, which is what stops a crash from duplicating or deleting
a Pokemon.

The Swift counterpart is `Sources/PokeTokenBarKit/Protocol/TradeLedger.swift`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import Inventory, TradePokemon
from .trade_protocol import CommitCertificate, Proposal

# journal stages
RESERVED = "reserved"      # assets held, proposal fixed; safe to abort
PREPARED = "prepared"      # this side sent PREPARED; still safe to abort
COMMITTED = "committed"    # a certificate exists; the trade *will* happen
APPLIED = "applied"        # applied to the game state; replays are no-ops
ABORTED = "aborted"


class LedgerError(Exception):
    pass


class PokemonNotOwned(LedgerError):
    pass


class PokemonAlreadyReserved(LedgerError):
    pass


class InsufficientTokens(LedgerError):
    pass


class InsufficientItems(LedgerError):
    pass


class AlreadyCompleted(LedgerError):
    pass


class NoSuchTrade(LedgerError):
    pass


class NotAtCommitPoint(LedgerError):
    pass


@dataclass
class TradeJournal:
    trade_id: str
    stage: str
    proposal: Proposal
    self_trainer: str
    peer_trainer: str
    peer_display_name: str = ""
    # Pokemon this side is giving up, held out of every other transaction.
    reserved_pokemon: list[str] = field(default_factory=list)
    # Game tokens held out of the shop and out of any other trade.
    reserved_tokens: int = 0
    # Inventory quantities held out of item use and any other trade.
    reserved_items: Inventory = field(default_factory=Inventory)
    # Full records for what is coming in, so APPLY needs nothing from the wire.
    incoming_pokemon: list[TradePokemon] = field(default_factory=list)
    incoming_tokens: int = 0
    incoming_items: Inventory = field(default_factory=Inventory)
    self_nonce: str | None = None
    certificate: CommitCertificate | None = None
    updated_at_ms: int = 0

    def canonical(self) -> dict:
        return {
            "tradeId": self.trade_id,
            "stage": self.stage,
            "proposal": self.proposal.canonical(),
            "selfTrainer": self.self_trainer,
            "peerTrainer": self.peer_trainer,
            "peerDisplayName": self.peer_display_name,
            "reservedPokemon": sorted(self.reserved_pokemon),
            "reservedTokens": self.reserved_tokens,
            "reservedItems": self.reserved_items.canonical(),
            "incomingPokemon": [p.stored() for p in
                                sorted(self.incoming_pokemon, key=lambda p: p.id)],
            "incomingTokens": self.incoming_tokens,
            "incomingItems": self.incoming_items.canonical(),
            "selfNonce": self.self_nonce,
            "certificate": self.certificate.canonical() if self.certificate else None,
            "updatedAtMs": self.updated_at_ms,
        }

    @classmethod
    def from_canonical(cls, d: dict) -> "TradeJournal | None":
        proposal = Proposal.from_canonical((d or {}).get("proposal") or {})
        if not d or not d.get("tradeId") or proposal is None:
            return None
        return cls(
            trade_id=d["tradeId"], stage=d.get("stage") or RESERVED, proposal=proposal,
            self_trainer=d.get("selfTrainer") or "", peer_trainer=d.get("peerTrainer") or "",
            peer_display_name=d.get("peerDisplayName") or "",
            reserved_pokemon=[x for x in (d.get("reservedPokemon") or []) if isinstance(x, str)],
            reserved_tokens=int(d.get("reservedTokens") or 0),
            reserved_items=Inventory.from_stored(d.get("reservedItems") or {}),
            incoming_pokemon=[p for p in (TradePokemon.from_stored(x)
                                          for x in d.get("incomingPokemon") or []) if p],
            incoming_tokens=int(d.get("incomingTokens") or 0),
            incoming_items=Inventory.from_stored(d.get("incomingItems") or {}),
            self_nonce=d.get("selfNonce"),
            certificate=CommitCertificate.from_canonical(d.get("certificate") or {}),
            updated_at_ms=int(d.get("updatedAtMs") or 0),
        )


@dataclass
class AppliedTrade:
    """What a completed trade did, ready to be turned into a ledger event."""

    trade_id: str
    proposal_hash: str
    removed_pokemon: list[str]
    received_pokemon: list[TradePokemon]
    tokens_sent: int
    tokens_received: int
    peer_trainer: str
    peer_display_name: str
    certificate_hex: str
    items_sent: Inventory = field(default_factory=Inventory)
    items_received: Inventory = field(default_factory=Inventory)


class TradeLedger:
    """Every in-flight and finished trade this device knows about."""

    __slots__ = ("journals", "completed_trade_ids")

    def __init__(self) -> None:
        self.journals: dict[str, TradeJournal] = {}
        # Trades already applied. The idempotency gate: an APPLY for an id in
        # here does nothing, however many times it arrives.
        self.completed_trade_ids: set[str] = set()

    # ---- reservations --------------------------------------------------

    @property
    def reserved_pokemon(self) -> set[str]:
        """Pokemon held by an unfinished trade.

        A reserved Pokemon cannot be offered in a second trade, discarded, or
        otherwise disposed of - the reservation is what stops the same Dragonite
        being promised to two trainers at once.
        """
        out: set[str] = set()
        for journal in self.journals.values():
            if journal.stage not in (ABORTED, APPLIED):
                out.update(journal.reserved_pokemon)
        return out

    @property
    def reserved_tokens(self) -> int:
        """Game tokens held by unfinished trades, unavailable to the shop."""
        return sum(j.reserved_tokens for j in self.journals.values()
                   if j.stage not in (ABORTED, APPLIED))

    def available_tokens(self, wallet_spendable: int) -> int:
        """What the shop may actually spend right now."""
        return max(0, wallet_spendable - self.reserved_tokens)

    @property
    def reserved_items(self) -> Inventory:
        out = Inventory()
        for journal in self.journals.values():
            if journal.stage not in (ABORTED, APPLIED):
                out = out.added(journal.reserved_items)
        return out

    def available_items(self, owned_items: Inventory) -> Inventory:
        return owned_items.subtracting(self.reserved_items)

    def validate_offer(self, offer, owned_pokemon: set[str], wallet_spendable: int,
                       owned_items: Inventory | None = None) -> None:
        """Check an offer against the live state before anything is written.

        Runs *before* the journal so a trade that cannot be honoured is refused
        while refusing is still free.
        """
        reserved = self.reserved_pokemon
        for pokemon_id in offer.pokemon:
            if pokemon_id not in owned_pokemon:
                raise PokemonNotOwned(pokemon_id)
            if pokemon_id in reserved:
                raise PokemonAlreadyReserved(pokemon_id)
        available = self.available_tokens(wallet_spendable)
        if offer.tokens > available:
            raise InsufficientTokens(
                f"offer needs {offer.tokens} tokens; {available} are available")
        available_items = self.available_items(owned_items or Inventory())
        if not available_items.covers(offer.items):
            raise InsufficientItems(
                "the offer contains more items than are available")

    # ---- journal transitions -------------------------------------------

    def reserve(self, trade_id: str, proposal: Proposal, self_trainer: str,
                peer_trainer: str, peer_display_name: str, owned_pokemon: set[str],
                wallet_spendable: int, incoming_pokemon: list[TradePokemon],
                now_ms: int, owned_items: Inventory | None = None) -> TradeJournal:
        if trade_id in self.completed_trade_ids:
            raise AlreadyCompleted(trade_id)
        offer = proposal.offer_for(self_trainer)
        incoming = proposal.counter_offer_for(self_trainer)
        self.validate_offer(offer, owned_pokemon, wallet_spendable, owned_items)

        journal = TradeJournal(
            trade_id=trade_id, stage=RESERVED, proposal=proposal,
            self_trainer=self_trainer, peer_trainer=peer_trainer,
            peer_display_name=peer_display_name,
            reserved_pokemon=list(offer.pokemon), reserved_tokens=offer.tokens,
            reserved_items=offer.items,
            incoming_pokemon=list(incoming_pokemon), incoming_tokens=incoming.tokens,
            incoming_items=incoming.items,
            updated_at_ms=now_ms)
        self.journals[trade_id] = journal
        return journal

    def mark_prepared(self, trade_id: str, nonce: str, now_ms: int) -> None:
        journal = self.journals.get(trade_id)
        if journal is None:
            raise NoSuchTrade(trade_id)
        journal.stage = PREPARED
        journal.self_nonce = nonce
        journal.updated_at_ms = now_ms

    def record_certificate(self, certificate: CommitCertificate, now_ms: int) -> None:
        """The commit point. After this returns, the trade is going to happen."""
        journal = self.journals.get(certificate.trade_id)
        if journal is None:
            raise NoSuchTrade(certificate.trade_id)
        journal.stage = COMMITTED
        journal.certificate = certificate
        journal.updated_at_ms = now_ms

    def apply(self, trade_id: str, now_ms: int, project=None) -> AppliedTrade | None:
        """Apply once, and only once.

        Returns None if the trade has already been applied, which is what makes
        a duplicate APPLY - from a retransmission, a reconnect, or a restart
        resuming the same journal - harmless.
        """
        journal = self.journals.get(trade_id)
        if journal is None:
            raise NoSuchTrade(trade_id)
        if trade_id in self.completed_trade_ids or journal.stage == APPLIED:
            return None
        if journal.certificate is None or journal.stage != COMMITTED:
            raise NotAtCommitPoint(trade_id)

        result = AppliedTrade(
            trade_id=trade_id, proposal_hash=journal.certificate.proposal_hash,
            removed_pokemon=list(journal.reserved_pokemon),
            received_pokemon=list(journal.incoming_pokemon),
            tokens_sent=journal.reserved_tokens,
            tokens_received=journal.incoming_tokens,
            items_sent=journal.reserved_items,
            items_received=journal.incoming_items,
            peer_trainer=journal.peer_trainer,
            peer_display_name=journal.peer_display_name,
            certificate_hex=journal.certificate.value())
        # The native save is the valuable state. Project and durably write it
        # while the journal still says COMMITTED; a crash/exception therefore
        # leaves recovery able to retry. Only then close the idempotency gate.
        if project is not None:
            project(result)
        journal.stage = APPLIED
        journal.updated_at_ms = now_ms
        self.completed_trade_ids.add(trade_id)
        return result

    def abort(self, trade_id: str, now_ms: int) -> None:
        """Release everything a trade was holding.

        Refuses once a certificate exists: at that point the peer may already
        have applied its side, and aborting here would delete a Pokemon that the
        other trainer has already received.
        """
        journal = self.journals.get(trade_id)
        if journal is None:
            raise NoSuchTrade(trade_id)
        if journal.certificate is not None:
            raise NotAtCommitPoint(trade_id)
        journal.stage = ABORTED
        journal.reserved_pokemon = []
        journal.reserved_tokens = 0
        journal.reserved_items = Inventory()
        journal.updated_at_ms = now_ms

    # ---- recovery ------------------------------------------------------

    FINISH_APPLYING = "finishApplying"
    RELEASE_RESERVATIONS = "releaseReservations"

    def pending_recovery(self) -> list[tuple[str, str]]:
        """What to do about every unfinished trade after a restart.

        Called on launch, before the UI is usable, so the answer to "did that
        trade go through?" is settled before the player can start another one.
        """
        out = []
        for trade_id in sorted(self.journals):
            stage = self.journals[trade_id].stage
            if stage == COMMITTED:
                out.append((self.FINISH_APPLYING, trade_id))
            elif stage in (RESERVED, PREPARED):
                out.append((self.RELEASE_RESERVATIONS, trade_id))
        return out

    def recover(self, now_ms: int, project=None) -> list[AppliedTrade]:
        """Run the recovery decisions. Returns the trades that were finished off."""
        applied = []
        for action, trade_id in self.pending_recovery():
            try:
                if action == self.FINISH_APPLYING:
                    result = self.apply(trade_id, now_ms, project)
                    if result is not None:
                        applied.append(result)
                else:
                    self.abort(trade_id, now_ms)
            except LedgerError:
                continue
        return applied

    def prune_finished(self, keep_completed_ids: bool = True) -> None:
        """Drop finished journals, keeping the completed-id set that guards
        against re-application. The ids are small; the journals are not."""
        for trade_id, journal in list(self.journals.items()):
            if journal.stage in (APPLIED, ABORTED):
                del self.journals[trade_id]
                if not keep_completed_ids:
                    self.completed_trade_ids.discard(trade_id)

    # ---- serialization -------------------------------------------------

    def canonical(self) -> dict:
        return {
            "journals": [self.journals[k].canonical() for k in sorted(self.journals)],
            "completedTradeIds": sorted(self.completed_trade_ids),
        }

    @classmethod
    def from_canonical(cls, d: dict | None) -> "TradeLedger":
        ledger = cls()
        for raw in (d or {}).get("journals") or []:
            journal = TradeJournal.from_canonical(raw)
            if journal:
                ledger.journals[journal.trade_id] = journal
        for raw in (d or {}).get("completedTradeIds") or []:
            if isinstance(raw, str):
                ledger.completed_trade_ids.add(raw)
        return ledger
