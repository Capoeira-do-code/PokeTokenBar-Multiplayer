# PokeTokenBar trade protocol v1

This document is the normative interoperability contract for Swift and Python.
All UUID text is lowercase RFC 4122 with hyphens. All JSON is UTF-8 canonical
JSON: object keys sorted lexicographically, no insignificant whitespace,
integers only, and literal `true`, `false`, or `null`.

## Invite and transport

A host accepts exactly one connection. LAN endpoints are `tcp://host:port`.
Internet endpoints are HTTPS URLs under `*.trycloudflare.com` with an
unguessable `/ptb-v1/<route>` path; the local HTTP bridge binds only to
`127.0.0.1`. The user sees the Base58Check code, never the endpoint.

Before issuing an Internet invite, the host requests `GET /ptb-v1/<route>/ready`
through its own public HTTPS address. A ready bridge returns status 200 and
the four bytes `PTB1` with caching disabled. This request never touches the
session queues and does not use up the invite. The host can replace an
unreachable tunnel once before publishing. A Cloudflare rate limit at startup
ends the attempt. The joiner uses the ordinary session endpoint, so older
clients do not need to understand the readiness path.

The decoded `PTB1-…` body is big-endian:

| Offset | Value |
|---:|---|
| 0 | protocol version `1` |
| 1 | kind `1` (trade) |
| 2…17 | raw session/trade UUID |
| 18…49 | host ephemeral X25519 public key |
| 50…65 | 16-byte random invite secret |
| 66…73 | signed Unix expiry seconds |
| 74 | endpoint UTF-8 byte length `L` |
| 75…74+L | endpoint |

The body plus a four-byte double-SHA-256 checksum is Base58 encoded, grouped in
human-readable chunks, and prefixed `PTB1-`. Implementations reject a bad
prefix/kind, checksum, key size, secret size, endpoint, version, or expiry.
Default expiry is 600 seconds. Acceptance burns the invite and closes the
listener to additional peers.

## Handshake and record layer

The joiner sends one plaintext, length-framed canonical object:

```json
{"clientPublicKey":"<32-byte hex>","inviteProof":"<tagged SHA-256 hex>","protocolVersion":1,"sessionId":"<uuid>","type":"CLIENT_HELLO"}
```

`inviteProof = taggedHash("ptb.trade-invite-proof.v1", {clientPublicKey,
secret, sessionId})`. The host compares it in constant time. Both compute
X25519 and HKDF-SHA256 with:

- input key material: the 32-byte X25519 shared secret;
- salt: raw 16-byte session UUID followed by the 16-byte invite secret;
- info: UTF-8 `poketokenbar/trade/v1`;
- output: 64 bytes; first 32 are initiator→responder, last 32 responder→initiator.

Every frame is a four-byte unsigned big-endian length followed by at most
1,048,576 bytes. Encrypted frame bodies are canonical objects:

```json
{"ciphertext":"<ciphertext||tag hex>","protocolVersion":1,"seq":1,"sessionId":"<uuid>","type":"HELLO"}
```

ChaCha20-Poly1305 uses nonce `00000000 || uint64_be(seq)` and canonical
`{protocolVersion,seq,sessionId,type}` as AAD. Each direction starts at sequence
1 and accepts exactly the next value. A gap, replay, wrong session/type/version,
bad tag, or oversized frame aborts. Idle peers send `PING`; `PONG` replies.
Twenty seconds is the keepalive interval and 90 seconds the connection timeout.

## Messages

After `CLIENT_HELLO`, every message is encrypted. Payloads are:

| Type | Payload and meaning |
|---|---|
| `HELLO`, `HELLO_ACK` | `{protocolVersion, trainerId, displayName, platform}`. No profile/device/OS username. |
| `COLLECTION` | `{pokemon:[TradePokemon…], spendableTokens, inventory:{rareCandy,mint,shinyCharm}, supportsItemTrade:true}`. Excludes reserved assets. `inventory` and the capability flag are optional for older v1 peers. |
| `PROPOSAL`, `PROPOSAL_UPDATE` | `{offer:{pokemon:[uuid…],tokens,items:{rareCandy,mint,shinyCharm}}}`. IDs are sorted and all quantities are non-negative. `items` is omitted when empty, preserving the original v1 canonical bytes and hash. |
| `LOCK` | `{proposalHash}`. Refused if it is not the locally computed hash. |
| `UNLOCK` | `{}`. Clears confirmations. |
| `CONFIRM` | `{proposalHash}`. Valid only after both locks. |
| `PREPARE` | `{proposalHash}`. Assets have been validated, reserved and journaled. |
| `PREPARED` | `{nonce}` with a fresh 32-byte hex nonce. |
| `COMMIT_CERTIFICATE` | `{tradeId,proposalHash,partyA,partyB,nonceA,nonceB}`. Persist before applying. |
| `APPLY` | Requests idempotent projection after the certificate exists. |
| `COMMITTED` | `{tradeId}`. Projection and completed-ID record are durable. |
| `ABORT` | `{reason}`. Releases reservations only before a certificate. |
| `PING`, `PONG` | `{}`. |
| `ERROR` | `{code,message}`. |

`TradePokemon` is `{id,baseSpeciesId,currentSpeciesId,finalSpeciesId,
evolutionPath,plannedPath,stageIndex,shiny,nature,rarity,caughtAtMs,
originalTrainerId,originalPlatform,graduated}` plus optional display-only
`names`. The immutable UUID is never regenerated during transfer.

Item-capable builds advertise `supportsItemTrade: true`. A missing or false
flag disables item selection but leaves Pokémon/game-token trades compatible
with earlier v1 builds. Inventory keys are always `rareCandy`, `mint`, and
`shinyCharm`; each value is an integer count. An item offer is part of the
proposal hash and therefore cannot change after lock without clearing both
locks and confirmations.

## Proposal and state machine

A proposal is `{tradeId,partyA,partyB,offerA,offerB,protocolVersion}`. Parties
are ordered by lowercase trainer UUID, not by host/joiner role. Its hash is the
tagged SHA-256 of canonical bytes under `ptb.trade-proposal.v1`.

```text
HELLO ↔ HELLO_ACK → COLLECTION ↔ COLLECTION
→ PROPOSAL_UPDATE* → LOCK ↔ LOCK → CONFIRM ↔ CONFIRM
→ reserve + PREPARE/PREPARED ↔ PREPARE/PREPARED
→ host COMMIT_CERTIFICATE → APPLY → COMMITTED
```

Any changed offer clears both locks, confirmations, nonces and prior proposal
certificate. Before prepare, each side rechecks ownership, spendable game
currency and item inventory, then persists Pokémon, token and item reservations
plus the incoming asset counts. Reserved items cannot be used or offered
elsewhere. The certificate value is the tagged hash
`ptb.trade-certificate.v1` of its canonical object. The certificate is the
commit point: before it, restart/abort releases reservations; after it, restart
finishes the exact projection. `completedTradeIds` makes repeated certificate,
apply, committed, or transport packets no-ops.

Only PokeTokenBar game objects are sent. Provider credits, usage logs, prompts,
responses, credentials, paths and project data never enter this protocol.
