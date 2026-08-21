"""Who you are, and which machine you are on.

Three separate ideas, deliberately not collapsed into one:

- **profile_id** - the PokeTokenBar profile. Shared by every paired device, and
  carried by a portable save so importing on a new machine continues the same
  profile rather than starting a second one.
- **device_id** - one installation. A save copied to another machine keeps the
  profile and gets a *fresh* device id; cloning one would make two machines claim
  the same slot in every watermark vector and quietly lose events.
- **trainer_id** - the identity shown to the other party in a trade, so trade
  history can say who a Pokemon came from without exposing a device.

All three are random. None is derived from an email address, hostname, OS
username or IP: those identify the *person* to anyone the code is shared with,
and the game needs none of that to work.

The Swift counterpart is `Sources/PokeTokenBarKit/Model/Identity.swift`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

MACOS = "macos"
WINDOWS = "windows"


@dataclass
class Identity:
    profile_id: str
    device_id: str
    trainer_id: str
    # Optional, user-chosen. Never auto-filled from the OS account name - a
    # trade invite would otherwise leak whatever the machine happens to be
    # called.
    display_name: str | None = None
    platform: str = WINDOWS

    @classmethod
    def fresh(cls, platform: str = WINDOWS, display_name: str | None = None) -> "Identity":
        return cls(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()),
                   display_name, platform)

    def adopting_profile(self, imported: "Identity") -> "Identity":
        """Adopt a profile from an imported save while staying a distinct device.

        This is the rule that keeps import and sync from colliding: the history,
        trades and Pokemon UUIDs come across intact, but the machine that
        received them is a new participant in the ledger and says so.
        """
        return Identity(imported.profile_id, self.device_id, imported.trainer_id,
                        self.display_name, self.platform)

    def canonical(self) -> dict:
        return {
            "profileId": self.profile_id,
            "deviceId": self.device_id,
            "trainerId": self.trainer_id,
            "displayName": self.display_name,
            "platform": self.platform,
        }

    @classmethod
    def from_canonical(cls, d: dict) -> "Identity | None":
        if not d or not d.get("profileId") or not d.get("deviceId"):
            return None
        return cls(d["profileId"], d["deviceId"],
                   d.get("trainerId") or d["profileId"],
                   d.get("displayName"), d.get("platform") or WINDOWS)


@dataclass
class DeviceRecord:
    """A device this profile knows about.

    `trusted_local` is what lets LAN sync skip the pairing code on every run
    after the first. Revoking clears it (and the key) but keeps the row: the
    events that device already contributed stay valid, and deleting it would
    strand their watermark.
    """

    device_id: str
    display_name: str = ""
    platform: str = WINDOWS
    identity_public_key_hex: str | None = None   # Ed25519; None once revoked
    paired_at_ms: int | None = None
    last_sync_ms: int | None = None
    trusted_local: bool = False
    revoked: bool = False

    def canonical(self) -> dict:
        return {
            "deviceId": self.device_id,
            "displayName": self.display_name,
            "platform": self.platform,
            "identityPublicKeyHex": self.identity_public_key_hex,
            "pairedAtMs": self.paired_at_ms,
            "lastSyncMs": self.last_sync_ms,
            "trustedLocal": self.trusted_local,
            "revoked": self.revoked,
        }

    @classmethod
    def from_canonical(cls, d: dict) -> "DeviceRecord | None":
        if not d or not d.get("deviceId"):
            return None
        return cls(d["deviceId"], d.get("displayName") or "",
                   d.get("platform") or WINDOWS, d.get("identityPublicKeyHex"),
                   d.get("pairedAtMs"), d.get("lastSyncMs"),
                   bool(d.get("trustedLocal")), bool(d.get("revoked")))

    def revoking(self) -> "DeviceRecord":
        """Revocation is not deletion.

        Future authorisation goes away; the record and everything it already
        contributed stay.
        """
        return DeviceRecord(self.device_id, self.display_name, self.platform,
                            None, self.paired_at_ms, self.last_sync_ms,
                            trusted_local=False, revoked=True)
