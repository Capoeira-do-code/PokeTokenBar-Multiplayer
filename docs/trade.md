# Trade protocol v1 (overview)

The normative byte-level specification is
[trade-protocol-v1.md](trade-protocol-v1.md).

A `PTB1` code contains a session UUID, ephemeral X25519 host public key,
128-bit invite secret, expiry and endpoint, protected by Base58Check. It is an
opaque encoding, not encryption; the secret and one-use host gate provide
admission control. The client proves possession before key agreement. HKDF-SHA256
derives directional ChaCha20-Poly1305 keys; monotonically increasing sequence
numbers and authenticated headers reject replay, reorder and cross-session use.

Peers exchange only display name, platform, tradeable collection, available
Rare Candy/Mints/Shiny Charms, and spendable game-token balance. A capability
flag keeps Pokémon/token-only trades compatible with older v1 builds. Each
offer update clears both locks and confirmations.

Offer editing is live: selecting or removing a Pokemon, changing an item
quantity, or editing game tokens publishes a debounced `PROPOSAL_UPDATE` to the
other trainer. Lock flushes the current draft first. Authenticated `PING`/`PONG`
frames keep review sessions alive, and closing an active trade requires
confirmation and sends `ABORT` before the transport is removed.

Commit uses two phases:

1. Reserve offered UUIDs, game tokens and item quantities and persist the journal.
2. Both peers lock, confirm and persist `PREPARED` nonces.
3. The host derives the deterministic commit certificate; both persist it.
4. Project the transfer into the atomic native save, then mark `APPLIED`.

Before a certificate, restart releases reservations. After a certificate,
restart finishes projection. A trade ID in the completed set is a no-op on all
replays. Historical Dex records remain even when current ownership moves;
committed item deltas are also recorded in the event ledger so later device
sync cannot undo the transfer.

PokeTokenBar game tokens are local game currency. They do not create usage,
level Pokemon, change API history, or represent account credit.
