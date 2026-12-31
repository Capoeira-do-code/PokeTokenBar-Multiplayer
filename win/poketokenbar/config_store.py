"""Durable, concurrent-safe settings persistence.

Why this module exists — the settings bug, and what actually caused it
=====================================================================

The report was "changing settings in the UI does not reliably persist, but
hand-editing `%LOCALAPPDATA%\\PokeTokenBarWin\\config.json` works". The save call
was already there (`cfg.save(self.app.config_path)`), so the write was not
missing. Four separate defects were:

1. **The write was not atomic and was never flushed.**
   `Config.save` used `Path.write_text`, which opens for truncation, writes, and
   closes with no `fsync`. Interrupt it — quit, crash, power loss, or the OS
   simply not having flushed yet — and `config.json` is left truncated.

2. **A truncated file was silently replaced by defaults.**
   `Config.load` caught `ValueError` and returned `cls()`. `App.__init__` then
   noticed the file did not match and wrote the defaults back out. So one
   interrupted write did not just lose that edit — it *permanently erased every
   setting*, which is exactly the reported symptom, and why hand-editing looked
   more reliable: nothing rewrote the file until the next save.

3. **Two threads wrote the same file with no lock.**
   `toggle_pet` runs on the pystray tray thread while `_save_settings`,
   `_toggle_pin` and the floating pet's drag handler run on the Tk thread. Two
   concurrent truncate-and-write cycles interleave into exactly the corrupt file
   in (1).

4. **Validation mutated the live config before it could fail.**
   `_save_settings` assigned the four numeric fields, *then* validated the two
   anchors and returned early on a bad one. The numbers were left applied in
   memory but never written, so the runtime and the file disagreed and the edit
   vanished at the next restart. It also meant one malformed field silently
   discarded every other valid change on the form.

The fixes, in order: write to a temporary file and `os.replace` it into place
with `fsync` on both the file and its directory; read the file back and compare
before reporting success; never overwrite a file that failed to parse (preserve
it and say so); serialise every write through one lock; and validate every field
independently so a bad value reports *that field* without discarding the rest.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path


class ConfigWriteFailed(Exception):
    """The settings could not be written, or did not read back as written.

    Raised rather than swallowed so the UI can say so. Reporting "Saved" over a
    failed write is how a settings bug stays invisible for months.
    """


class ConfigUnreadable(Exception):
    """The config file exists but could not be parsed.

    Carries the path the damaged original was preserved at, so the user is never
    told their settings "reset themselves".
    """

    def __init__(self, message: str, backup: Path | None, recovered=None) -> None:
        super().__init__(message)
        self.backup = backup
        self.recovered = recovered


# One lock per config path, shared by every `ConfigStore` pointing at it.
#
# Per-instance locks would not help: `Config.save` constructs a store on the fly
# for backwards compatibility, and the tray thread reaches the config through a
# different path than the Settings tab. The lock has to belong to the *file*, not
# to whichever object happened to be asked.
_PATH_LOCKS: dict[str, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = str(Path(path).resolve() if Path(path).parent.exists() else Path(path))
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


class ConfigStore:
    """Owns one `config.json` and every access to it.

    The lock is held across read-modify-write, so a tray-thread toggle cannot
    interleave with a Settings-tab save.
    """

    def __init__(self, path: Path, config_cls) -> None:
        self.path = Path(path)
        self.config_cls = config_cls
        self._lock = _lock_for(self.path)

    # ---- reading -------------------------------------------------------

    def load(self):
        """Read the config, or raise rather than silently defaulting.

        A missing file is a first run and returns defaults. A file that exists
        but will not parse is a *problem*, and returning defaults there is what
        turned one bad write into total settings loss. The damaged file is moved
        aside first so it can still be recovered by hand.
        """
        with self._lock:
            if not self.path.exists():
                return self.config_cls()
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            except OSError as exc:
                # Permission failures are not evidence of corrupted data.
                raise ConfigUnreadable(str(exc), None) from exc
            except ValueError as exc:
                backup = self._preserve_damaged()
                raise ConfigUnreadable(str(exc), backup) from exc
            if not isinstance(raw, dict):
                backup = self._preserve_damaged()
                raise ConfigUnreadable("config is not a JSON object", backup)
            known = {k: v for k, v in raw.items() if k in self.config_cls.__annotations__}
            # Dataclasses accept arbitrary JSON values despite annotations.
            # Bad types can otherwise break the refresh loop or turn the
            # literal string "false" into enabled automatic synchronization.
            defaults = self.config_cls()
            invalid = {k for k, v in known.items() if type(v) is not type(getattr(defaults, k))}
            for key, low, high in (("pet_size", 48, 192), ("refresh_minutes", 1, 60)):
                if key in known and key not in invalid and not low <= known[key] <= high:
                    invalid.add(key)
            if invalid:
                # Preserve valid settings when only some fields are unusable.
                recovered = self.config_cls(**{k: v for k, v in known.items() if k not in invalid})
                raise ConfigUnreadable(", ".join(sorted(invalid)), self._preserve_damaged(),
                                       recovered)
            try:
                return self.config_cls(**known)
            except (TypeError, ValueError) as exc:
                backup = self._preserve_damaged()
                raise ConfigUnreadable(str(exc), backup) from exc

    def load_or_default(self) -> tuple[object, str | None]:
        """`load`, but returning a message instead of raising.

        Startup has to proceed even with a damaged config; it just must not
        pretend nothing happened.
        """
        try:
            return self.load(), None
        except ConfigUnreadable as exc:
            kept = f" The previous file was kept at {exc.backup}." if exc.backup else ""
            if exc.recovered is not None:
                return exc.recovered, f"Only invalid settings were reset to defaults ({exc}).{kept}"
            return self.config_cls(), f"Settings could not be read and have been reset to defaults.{kept}"

    def _preserve_damaged(self) -> Path | None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S-%f")
        backup = self.path.with_name(f"config.corrupt-{stamp}.json")
        try:
            self.path.replace(backup)
            return backup
        except OSError:
            return None

    # ---- writing -------------------------------------------------------

    def save(self, config) -> None:
        """Write durably, then prove it.

        Temp file in the same directory (so `os.replace` is a same-volume atomic
        rename), `flush` + `fsync` before the rename, `fsync` on the directory
        after it so the rename itself is on disk, then read the file back and
        compare. Anything short of that can report success over a write that is
        still only in a buffer.
        """
        with self._lock:
            payload = asdict(config)
            text = json.dumps(payload, indent=1, ensure_ascii=False, sort_keys=True)
            tmp_path = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                # `delete=False` because the file has to outlive the handle in
                # order to be renamed into place.
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=str(self.path.parent),
                    prefix="config.", suffix=".tmp", delete=False,
                ) as handle:
                    tmp_path = Path(handle.name)
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, self.path)
                tmp_path = None
                self._fsync_directory()
            except OSError as exc:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                raise ConfigWriteFailed(f"could not write {self.path}: {exc}") from exc

            # Read back and compare. A write that succeeded at the syscall level
            # but produced different bytes (a filter driver, a full disk, a
            # sync client rewriting the file) is still a failure.
            try:
                written = json.loads(self.path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise ConfigWriteFailed(
                    f"settings were written but could not be read back: {exc}") from exc
            if not isinstance(written, dict):
                raise ConfigWriteFailed("settings did not survive the write")
            if written != payload:
                differing = sorted(k for k in set(written) | set(payload)
                                   if written.get(k) != payload.get(k))
                raise ConfigWriteFailed(
                    "settings did not survive the write: " + ", ".join(differing))

    def _fsync_directory(self) -> None:
        """Persist the rename itself.

        Not available on Windows — opening a directory handle with `os.open`
        fails there — so it is best-effort. On Windows `os.replace` is already
        backed by `MoveFileEx(MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)`
        semantics for the metadata, so the gap this closes is a POSIX one.
        """
        try:
            fd = os.open(str(self.path.parent), os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def update(self, mutate) -> object:
        """Read-modify-write under the lock.

        The whole point: a tray toggle and a Settings save both go through here,
        so neither can overwrite the other's field with a stale copy of the
        object.
        """
        with self._lock:
            try:
                current = self.load()
            except ConfigUnreadable as exc:
                kept = f" The damaged file was kept at {exc.backup}." if exc.backup else ""
                raise ConfigWriteFailed(
                    "settings could not be updated because the existing file "
                    f"could not be read.{kept}") from exc
            mutate(current)
            self.save(current)
            return current


# ---- field validation ----------------------------------------------------

class FieldError(Exception):
    """One field failed validation. Carries the field name so the UI can point at it."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def _bounded_int(field: str, raw, low: int, high: int | None, label: str) -> int:
    text = str(raw).strip().replace(",", "").replace("_", "")
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise FieldError(field, f"{label} must be a whole number.") from None
    if value < low:
        raise FieldError(field, f"{label} must be at least {low}.")
    if high is not None and value > high:
        raise FieldError(field, f"{label} must be at most {high}.")
    return value


def validate_settings(raw: dict, parse_anchor, parse_week_anchor) -> tuple[dict, dict]:
    """Validate every field independently.

    Returns `(clean_values, errors_by_field)`. Both are always returned in full:
    the caller applies everything that validated and reports what did not, so one
    malformed anchor no longer throws away the four number fields the user
    changed at the same time.
    """
    clean: dict = {}
    errors: dict = {}

    numbers = [
        ("refresh_minutes", 1, 60, "Refresh interval"),
        ("block_limit_tokens", 1, None, "Session token budget"),
        ("weekly_limit_tokens", 1, None, "Weekly token budget"),
        ("pet_size", 48, 192, "Pet size"),
    ]
    for field, low, high, label in numbers:
        if field not in raw:
            continue
        try:
            clean[field] = _bounded_int(field, raw[field], low, high, label)
        except FieldError as exc:
            errors[field] = exc.message

    if "block_anchor" in raw:
        text = str(raw["block_anchor"]).strip()
        if text and parse_anchor(text) is None:
            errors["block_anchor"] = 'Session reset must look like "04:00", or be empty.'
        else:
            clean["block_anchor"] = text

    if "week_anchor" in raw:
        text = str(raw["week_anchor"]).strip()
        if text and parse_week_anchor(text) is None:
            errors["week_anchor"] = 'Weekly reset must look like "Thu 04:00", or be empty.'
        else:
            clean["week_anchor"] = text

    if "language" in raw:
        text = str(raw["language"]).strip()
        if text not in ("ko", "en", "es"):
            errors["language"] = "Language must be Korean, English or Spanish."
        else:
            clean["language"] = text

    for field in ("show_cost", "show_percent", "floating_pet", "animate_tray",
                  "auto_local_sync", "check_updates"):
        if field in raw:
            clean[field] = bool(raw[field])

    if "trainer_name" in raw:
        name = " ".join(str(raw["trainer_name"]).split())[:48]
        if not name:
            errors["trainer_name"] = "Trainer name cannot be empty."
        else:
            clean["trainer_name"] = name

    if "pinned_species" in raw:
        try:
            clean["pinned_species"] = _bounded_int("pinned_species", raw["pinned_species"],
                                                   0, 100_000, "Pinned species")
        except FieldError as exc:
            errors["pinned_species"] = exc.message

    return clean, errors
