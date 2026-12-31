# PokeTokenBar synchronization protocol v1

Sync uses the framing, X25519, HKDF-SHA256, ChaCha20-Poly1305, replay rules and
HTTP/LAN transports defined in [trade protocol v1](trade-protocol-v1.md), with
HKDF info `poketokenbar/sync/v1`, plaintext handshake type
`SYNC_CLIENT_HELLO`, invite-proof tag `ptb.sync-invite-proof.v1`, and code
prefix `PTBSYNC1-`. A sync invite appends the raw 16-byte `profileId` after the
endpoint. A different profile is refused before event exchange.

Every remote Quick Tunnel sync requires a fresh code. Tunnel endpoints and
temporary secrets are discarded when the session commits, cancels or expires.
LAN pairing additionally exchanges persistent Ed25519 public identity keys;
future trusted sessions sign `ptb.sync-challenge.v1|<session-id>|<32 random
bytes>`. Discovery is never authorization, and revocation removes the key from
the accepted set without deleting historical events.

Trusted discovery uses UDP multicast `224.0.0.251:5353`. A canonical JSON
datagram prefixed by `PTBDISC1` carries `deviceId`, display name, platform,
TCP port, the first 16 hex characters of
`taggedHash("ptb.profile-fingerprint.v1", {profileId})`, a fresh `sessionId`,
ephemeral X25519 `hostPublicKeyHex`, and a 32-byte `sessionNonceHex`. The nonce
is public KDF context, not authorization. A code-less connection is accepted
only when the HELLO device ID is already paired and its Ed25519 signature
verifies against the pinned key. The endpoint context rotates after an accepted
connection. Auto-sync is off by default and attempts a trusted peer no more
than once per five minutes; stable device-ID ordering prevents both peers from
initiating simultaneously.

## Event and vector model

An immutable event is:

```json
{"deviceId":"<uuid>","deviceSequence":1,"eventId":"<derived uuid>","payload":{},"profileId":"<uuid>","timestampMs":0,"type":"USAGE_ACCRUED"}
```

`eventId = derivedUUID("ptb.event.v1", "<deviceId>:<deviceSequence>")`.
Sequence starts at 1 and increases monotonically per device. Timestamps are for
display only. A vector is an object mapping device UUID to the greatest durable
sequence, for example `{"device-a":381,"device-b":204}`. Insertion is
idempotent by event ID; a different payload in the same `(device,sequence)`
slot is corruption, not an update.

Event types are `USAGE_ACCRUED`, `USAGE_COMPACTED`, `POKEMON_HATCHED`,
`POKEMON_EVOLVED`, `POKEMON_GRADUATED`, `POKEMON_PROGRESSED`,
`POKEMON_DISCARDED`, `SHOP_PURCHASED`, `SHOP_PURCHASE_REVERTED`, `ITEM_USED`,
`ITEM_GRANTED`, `POKEMON_PINNED`, `TRADE_PREPARED`, `TRADE_COMMITTED`,
`CURRENCY_ADJUSTMENT`, `PROGRESSION_RECOVERY`, `DEVICE_PAIRED`, and
`DEVICE_REVOKED`. Random outcomes are complete event payloads and are never
rerolled by a receiving device. Usage payloads contain anonymous contribution
IDs and counts, never raw coding content.

`POKEMON_EVOLVED` carries the resulting species, stage and realized path.
`POKEMON_PROGRESSED` carries the resulting stage/fraction. A Mint's
`ITEM_USED` carries `pokemonId` and `natureAfter`; the receiver applies the
recorded nature rather than rolling another. Rare Candy use also emits a
`POKEMON_PROGRESSED` result. These fields make ordinary gameplay replayable,
not merely its inventory cost.

## Messages and normal flow

| Type | Payload |
|---|---|
| `SYNC_HELLO`, `SYNC_HELLO_ACK` | `{protocolVersion,profileId,deviceId,displayName,platform,identityPublicKeyHex,challengeHex,signatureHex}` |
| `SYNC_STATE_VECTOR` | `{watermarks:{deviceId:sequence…}}` |
| `SYNC_EVENTS_REQUEST` | `{watermarks:{…}}` |
| `SYNC_EVENTS` | `{events:[SyncEvent…]}` |
| `SYNC_RECONCILE` | `{stateHash,eventCount}` |
| `SYNC_RECONCILE_ACK` | `{stateHash}` |
| `SYNC_READY` | `{stateHash}`; the journal is already durable. |
| `SYNC_COMMIT` | `{stateHash}`; local projection is durable. |
| `SYNC_COMMITTED` | `{}` |
| `PING`, `PONG` | `{}` |
| `ERROR` | `{code,message}` |

```text
HELLO ↔ HELLO_ACK
→ STATE_VECTOR ↔ STATE_VECTOR
→ missing EVENTS ↔ missing EVENTS
→ reconcile independently
→ RECONCILE(hash) ↔ RECONCILE_ACK(hash)
→ user preview/approval where required
→ persist journal → READY ↔ READY
→ backup + atomic projection → COMMIT ↔ COMMIT → COMMITTED
→ advance watermarks → remove journal
```

No projection is allowed if state hashes differ. The canonical state hash is
tagged SHA-256 under `ptb.state.v1`, over sorted ownership, historical Dex,
wallet, inventory, active/egg state, trades, devices and pending recovery XP.

## Deterministic reconciliation

- Usage is additive by unique `UsageContributionId`; the same observed coding
  contribution counts once, independent activity counts on both devices.
- Dex and trade history are unions by species and trade UUID.
- Committed trades are authoritative for Pokémon UUID ownership and currency.
- Progress causally made on a stale, traded-away Pokémon becomes equal
  `reconciliationXP`; it is applied to a valid active companion/egg without
  fabricating usage or shop currency.
- A shop purchase that would make the wallet negative after an external trade
  is deterministically reverted, its item/effect removed, and a preview note
  emitted. Non-conflicting purchases survive.
- Active ownership is valid or deterministically replaced. Random hatches and
  evolutions use their recorded event result.
- Language, window/pet position, provider settings, API credentials and local
  usage logs stay device-local.

Before applying, each device stores a `preview`/`ready` journal containing
session/profile/peer IDs, agreed hash, merged events and peer vector, and creates
a timestamped native backup (latest five retained). On restart, the app discards
`preview` and `ready` journals because neither proves both devices approved.
After both approvals, the app persists a `committed` journal before applying
the native save. Recovery rechecks its hash and replays its events. Watermarks move
only after durable projection, so an interrupted acknowledgment cannot lose an
event.
