# Portable save v1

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

Windows progress is converted from cumulative stage bounds to parts per
million; macOS stage progress is converted from the current phase threshold.
Returning to the source platform restores exact native counters when possible.
Windows `Very Rare` displays as `Rare` on macOS and is called out in conversion
notes. Device-local usage baselines and reward-window bookkeeping are rebased,
not copied.

Legacy ownership migration uses stored UUIDs when present. Older catch records
receive content-derived UUIDs; new hatches receive one random UUID that never
changes. In current Windows saves `collection` is authoritative ownership and
`catch_log` is history, so trading something away cannot resurrect it.
