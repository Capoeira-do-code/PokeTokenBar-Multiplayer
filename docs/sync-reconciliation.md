# Sync and deterministic reconciliation (overview)

The normative message, journal and state-machine specification is
[sync-protocol-v1.md](sync-protocol-v1.md).

Sync exchanges watermark vectors followed by missing immutable events. Event
IDs are `(deviceId, sequence)` and insertion is idempotent. Both peers sort the
same canonical event set and derive the same state hash before either commits.
The journal holds merged events and the agreed hash before `READY`; watermarks
advance only after durable commit.

Reconciliation rules prioritize committed trades over stale ownership,
deduplicate usage contribution IDs, preserve non-conflicting acquisitions and
purchases, and never allow a negative wallet. A shop purchase that conflicts
with a committed token transfer is reverted deterministically. Random outcomes
are recorded in hatch/grant events and never rerolled elsewhere.

Progress earned on a stale copy of a Pokemon that was traded is not allowed to
undo the trade. Its valid amount becomes `pendingRecoveryXp`, which is applied
to the current companion or retained until one exists. Reconciliation notes
explain every reverted conflict and recovery decision.

LAN discovery is not authorization. First pairing exchanges one-time proof and
long-lived Ed25519 device public keys; later LAN syncs authenticate fresh
challenges. Revocation keeps historical events/watermarks but removes future
access. Remote sessions always require a fresh expiring `PTBSYNC1` code and do
not create standing authorization. Synchronization is optional: failure leaves
normal offline play available.

Both clients show review and approval as separate steps, and both must approve
before either save changes. Authenticated heartbeats keep the connection alive
while a user reads the preview. A non-trivial preview asks whether to keep the
safe combined save or cancel and leave the current device unchanged; keeping
only the other device is handled explicitly through Transfer/import rather
than silently discarding local events.

After a successful coded LAN sync, both installations retain only the peer's
public identity key. They advertise rotating ephemeral endpoints with a
profile fingerprint, then permit one-click or optional five-minute auto-sync
only after mutual signature verification. Mint nature and Rare Candy progress
are persisted as deterministic event results, so they converge without rerolls.
