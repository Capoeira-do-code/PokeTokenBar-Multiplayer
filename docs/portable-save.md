# Portable save v1

This is the normative manual backup/migration format shared by both apps. It is
separate from event-based device synchronization.

```json
{
  "appVersion": "string",
  "conversionNotes": ["string"],
  "exportedAtMs": 0,
  "format": "poketokenbar.portable-save",
  "payload": {
    "active": null,
    "collection": [],
    "devices": [],
    "dex": [],
    "egg": null,
    "identity": {},
    "inventory": {},
    "ledger": {},
    "pinnedSpeciesId": null,
    "tradeHistory": [],
    "wallet": {}
  },
  "payloadHash": "hex",
  "schema": 1,
  "sourceDevice": "user-selected display name",
  "sourcePlatform": "macos|windows"
}
```

`poketokenbar.portable-save`, schema `1`, is canonical UTF-8 JSON. The envelope
contains app/source metadata, conversion notes, a payload and a SHA-256 tagged
`payloadHash`. Import is capped at 8 MiB, rejects a newer schema, validates the
hash when present, rejects duplicate ownership UUIDs, negative inventory or
wallet state, and an active Pokemon absent from the owned collection.

The payload contains profile/device/trainer identity, individually owned
Pokemon, active/egg progress, historical Dex, inventory, game-token wallet,
trade history and the event ledger. It excludes UI settings, window position,
device private keys, credentials, account identifiers, code content and raw
usage logs.

Important payload shapes are:

- `identity`: `{profileId,deviceId,trainerId,displayName,platform}`. On import,
  `profileId` and `trainerId` are adopted; the receiving installation keeps or
  generates a fresh `deviceId`.
- `collection[]`: the `TradePokemon` object defined in the trade protocol. UUID
  is immutable and the array is authoritative current ownership.
- `active`: `{pokemonId,stageProgressPpm,nativeStageTokens,nativePlatform}`.
  PPM is clamped to `0…1_000_000`.
- `egg`: `{progressPpm,tierFloor,pendingHatchSpeciesId,nativeTokens,
  nativePlatform}`.
- `dex[]`: historical `{speciesId,shiny,count,firstSeenMs}` records. Trading an
  individual away never erases them.
- `inventory`: non-negative `rareCandy`, `mint`, and `shinyCharm` counts.
- `wallet`: non-negative `earned`, `shopSpent`, `tradeReceived`, `tradeSent`,
  and signed reconciliation `adjustments`; `spendable = earned - shopSpent +
  tradeReceived - tradeSent + adjustments` must be non-negative.
- `tradeHistory[]`: committed trade ID/time/peer, sent/received Pokémon UUIDs,
  game-token amounts, `itemsSent`/`itemsReceived` inventory counts, and protocol
  version. No code, URL or tunnel endpoint is stored.
- `ledger`: append-only sync events and device watermarks.

`payloadHash = taggedSHA256("ptb.portable-save.v1", canonical(payload))`.

Windows progress is converted from cumulative stage bounds to parts per
million; macOS stage progress is converted from the current phase threshold.
Returning to the source platform restores exact native counters when possible.
Windows `Very Rare` displays as `Rare` on macOS and is called out in conversion
notes. Device-local usage baselines and reward-window bookkeeping are rebased,
not copied.

Exact migration rules:

1. Detect portable, official Mac envelope/raw state, or Windows raw `save.json`
   before decoding; arbitrary JSON and newer schemas are rejected.
2. Collection and catch-log individuals keep a valid stored UUID. A legacy row
   without one receives a deterministic content-derived UUID so repeated
   imports do not manufacture duplicates.
3. Preserve species branch, current/final form, stage, shiny, nature, rarity,
   catch date and original trainer/platform. Display-only names may be
   backfilled later and do not affect hashes.
4. Map active/egg growth by the fraction of its current destination milestone,
   never by copying the other platform's raw balance counter. Exact native
   counters are reused only when returning to the same platform.
5. Preserve actual spendable game currency through wallet components; do not
   change provider usage totals or pretend trade credits are coding activity.
6. Preserve historical Dex, inventory, pin where representable, completed trade
   IDs/history, device public records and event ledger. Unsupported detail is
   retained where possible and always reported in `conversionNotes`.
7. Keep receiving-device language, paths, refresh settings, provider tracking,
   credentials and private device key. Rebase imported usage accounting against
   the receiving device's current local observations.
8. Preview first, create `pre-import-<timestamp>.json`, keep at least five,
   write atomically, then reload. Parse/validation/persistence failure leaves the
   original save untouched.

Legacy ownership migration uses stored UUIDs when present. Older catch records
receive content-derived UUIDs; new hatches receive one random UUID that never
changes. In current Windows saves `collection` is authoritative ownership and
`catch_log` is history, so trading something away cannot resurrect it.
