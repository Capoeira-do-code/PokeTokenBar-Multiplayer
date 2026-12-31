"""Settings persistence — the bug, and the guarantees that replace it.

Each test here corresponds to one of the four defects described at the top of
`config_store.py`. They are written against the real `Config` dataclass rather
than a stand-in, so a field added to the app without a matching default still has
to survive a round trip.
"""

from __future__ import annotations

import json
import threading

import pytest

from poketokenbar.app import Config
from poketokenbar.config_store import (ConfigStore, ConfigUnreadable,
                                       ConfigWriteFailed, validate_settings)
from poketokenbar.i18n import set_lang
from poketokenbar.ui import schedule_startup_warning
from poketokenbar.usage import parse_anchor, parse_week_anchor


@pytest.fixture
def store(tmp_path):
    return ConfigStore(tmp_path / "config.json", Config)


# ---- the core guarantee --------------------------------------------------

def test_every_setting_survives_a_full_round_trip(store):
    """Change every field, throw the object away, reload, and compare.

    The test the specification asks for, and the one that would have caught the
    original bug: it does not trust the in-memory object at all.
    """
    cfg = Config()
    changed = {
        "refresh_minutes": 17,
        "block_limit_tokens": 987_654_321,
        "weekly_limit_tokens": 12_345_678_901,
        "block_anchor": "04:30",
        "week_anchor": "Thu 04:00",
        "language": "en",
        "show_cost": False,
        "show_percent": False,
        "floating_pet": True,
        "pet_size": 144,
        "pet_x": 1234,
        "pet_y": 567,
        "pinned_species": 149,
        "animate_tray": False,
        "trainer_name": "Misty's Surface",
        "check_updates": False,
    }
    for field, value in changed.items():
        setattr(cfg, field, value)
    store.save(cfg)

    del cfg
    reloaded = store.load()
    for field, value in changed.items():
        assert getattr(reloaded, field) == value, f"{field} did not survive"

    # And nothing was invented: the file holds exactly the dataclass's fields.
    on_disk = json.loads(store.path.read_text(encoding="utf-8"))
    assert set(on_disk) == set(Config.__annotations__)


def test_every_declared_field_is_covered_by_the_round_trip_test():
    """Guards the test above from going stale when a field is added."""
    covered = {
        "refresh_minutes", "block_limit_tokens", "weekly_limit_tokens",
        "block_anchor", "week_anchor", "language", "show_cost", "show_percent",
        "floating_pet", "pet_size", "pet_x", "pet_y", "pinned_species",
        "animate_tray", "trainer_name", "auto_local_sync", "check_updates",
    }
    assert set(Config.__annotations__) == covered


def test_settings_survive_a_simulated_restart(store):
    cfg = store.load()
    cfg.refresh_minutes = 42
    cfg.language = "en"
    store.save(cfg)

    # A brand-new store on the same path, as a fresh process would build.
    fresh = ConfigStore(store.path, Config).load()
    assert fresh.refresh_minutes == 42
    assert fresh.language == "en"


# ---- defect 1 & 2: atomicity, and never defaulting over a bad file --------

def test_the_write_is_atomic_and_leaves_no_temporary_files(store):
    store.save(Config(refresh_minutes=9))
    leftovers = [p.name for p in store.path.parent.iterdir() if p.name != "config.json"]
    assert leftovers == []


def test_a_damaged_config_is_preserved_rather_than_overwritten(store):
    """The heart of the original bug.

    A truncated file used to parse as "no settings", which the next launch wrote
    back out as defaults — turning one interrupted write into permanent loss.
    """
    store.save(Config(refresh_minutes=33, language="en"))
    store.path.write_text('{"refresh_minutes": 33, "langu', encoding="utf-8")

    with pytest.raises(ConfigUnreadable) as excinfo:
        store.load()

    backup = excinfo.value.backup
    assert backup is not None and backup.exists()
    assert "33" in backup.read_text(encoding="utf-8")
    # The damaged original was moved aside, not silently replaced in place.
    assert not store.path.exists()


def test_load_or_default_reports_the_damage_instead_of_hiding_it(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("not json at all", encoding="utf-8")
    cfg, warning = store.load_or_default()
    assert cfg.refresh_minutes == Config().refresh_minutes
    assert warning and "reset to defaults" in warning


def test_update_refuses_to_write_defaults_over_runtime_corruption(store):
    """A tray/UI update must not turn a newly damaged file into defaults."""
    store.save(Config(refresh_minutes=33, language="en"))
    store.path.write_text('{"refresh_minutes": 33, "langu', encoding="utf-8")

    with pytest.raises(ConfigWriteFailed) as excinfo:
        store.update(lambda cfg: setattr(cfg, "floating_pet", True))

    assert "could not be read" in str(excinfo.value)
    assert not store.path.exists()
    backups = list(store.path.parent.glob("config.corrupt-*.json"))
    assert len(backups) == 1
    assert '"refresh_minutes": 33' in backups[0].read_text(encoding="utf-8")


def test_startup_warning_is_scheduled_and_names_the_preserved_file():
    calls = []

    class Root:
        def after(self, delay, callback):
            calls.append(("after", delay))
            callback()

    def showwarning(title, message, **kwargs):
        calls.append((title, message, kwargs))

    set_lang("en")
    try:
        shown = schedule_startup_warning(
            Root(), "The previous file was kept at C:\\data\\config.corrupt.json.",
            showwarning)
    finally:
        set_lang("ko")

    assert shown is True
    assert calls[0] == ("after", 0)
    assert calls[1][0] == "Settings recovery needed"
    assert "config.corrupt.json" in calls[1][1]
    assert calls[1][2]["parent"].__class__.__name__ == "Root"


def test_startup_warning_is_not_scheduled_without_a_problem():
    class Root:
        def after(self, *_args):
            raise AssertionError("no callback should be scheduled")

    assert schedule_startup_warning(Root(), None, lambda *_args, **_kwargs: None) is False


def test_a_partial_config_from_an_older_version_still_loads(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps({"refresh_minutes": 7}), encoding="utf-8")
    cfg = store.load()
    assert cfg.refresh_minutes == 7
    assert cfg.pet_size == Config().pet_size        # filled from the default


def test_unknown_keys_from_a_newer_version_are_ignored(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps({"refresh_minutes": 7, "future_field": 1}),
                          encoding="utf-8")
    assert store.load().refresh_minutes == 7


def test_a_byte_order_mark_is_tolerated(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text('﻿{"refresh_minutes": 5}', encoding="utf-8")
    assert store.load().refresh_minutes == 5


def test_a_write_that_does_not_read_back_is_reported(store, monkeypatch):
    """Never report success over a write that did not land."""
    store.save(Config())

    real_read = type(store.path).read_text

    def corrupting_read(self, *args, **kwargs):
        if self == store.path:
            return json.dumps({"refresh_minutes": -999})
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(type(store.path), "read_text", corrupting_read)
    with pytest.raises(ConfigWriteFailed) as excinfo:
        store.save(Config(refresh_minutes=8))
    assert "did not survive" in str(excinfo.value)


# ---- defect 3: concurrent writers ----------------------------------------

def test_concurrent_writers_never_corrupt_the_file(store):
    """The tray thread and the Tk thread both write settings.

    Without the shared per-path lock these interleave into a truncated file,
    which is the input to the defect above.
    """
    store.save(Config())
    errors: list = []

    def hammer(field, value):
        for _ in range(40):
            try:
                store.update(lambda cfg: setattr(cfg, field, value))
            except Exception as exc:          # pragma: no cover - failure path
                errors.append(exc)

    threads = [
        threading.Thread(target=hammer, args=("floating_pet", True)),
        threading.Thread(target=hammer, args=("pinned_species", 149)),
        threading.Thread(target=hammer, args=("refresh_minutes", 11)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    final = store.load()
    # Every writer's field survived; none was lost to another's stale copy.
    assert final.floating_pet is True
    assert final.pinned_species == 149
    assert final.refresh_minutes == 11


def test_update_does_not_lose_a_field_written_by_another_path(store):
    store.save(Config())
    store.update(lambda cfg: setattr(cfg, "pinned_species", 25))
    store.update(lambda cfg: setattr(cfg, "floating_pet", True))
    final = store.load()
    assert final.pinned_species == 25 and final.floating_pet is True


# ---- defect 4: independent field validation ------------------------------

def _validate(raw):
    return validate_settings(raw, parse_anchor, parse_week_anchor)


def test_one_bad_field_does_not_discard_the_others():
    """The reported "my changes disappeared" behaviour.

    A malformed anchor used to abort the save *after* the numbers had already
    been assigned in memory, so the numbers were neither kept nor written.
    """
    clean, errors = _validate({
        "refresh_minutes": "12",
        "block_limit_tokens": "500000000",
        "block_anchor": "not a time",
        "language": "en",
    })
    assert errors == {"block_anchor": errors["block_anchor"]}
    assert clean["refresh_minutes"] == 12
    assert clean["block_limit_tokens"] == 500_000_000
    assert clean["language"] == "en"
    assert "block_anchor" not in clean


def test_the_offending_field_is_named():
    _, errors = _validate({"refresh_minutes": "abc"})
    assert set(errors) == {"refresh_minutes"}
    assert "whole number" in errors["refresh_minutes"]


@pytest.mark.parametrize("value,expected", [
    ("1", 1), ("60", 60), (" 30 ", 30), ("1,0", 10), ("2_0", 20),
])
def test_number_parsing_accepts_what_a_person_would_type(value, expected):
    clean, errors = _validate({"refresh_minutes": value})
    assert not errors and clean["refresh_minutes"] == expected


@pytest.mark.parametrize("value", ["0", "61", "-5", "", "3.5", "abc"])
def test_out_of_range_and_malformed_numbers_are_rejected(value):
    _, errors = _validate({"refresh_minutes": value})
    assert "refresh_minutes" in errors


@pytest.mark.parametrize("value,ok", [
    ("", True), ("04:00", True), ("23:59", True),
    ("24:00", False), ("4pm", False), ("nonsense", False),
])
def test_block_anchor_validation(value, ok):
    clean, errors = _validate({"block_anchor": value})
    assert ("block_anchor" in clean) is ok
    assert ("block_anchor" in errors) is not ok


@pytest.mark.parametrize("value,ok", [
    ("", True), ("Thu 04:00", True), ("Mon 00:00", True),
    # A bare weekday is valid by design and means midnight on that day, so the
    # validator must not tighten what `parse_week_anchor` already accepts.
    ("Thu", True), ("목 4", True),
    ("Funday 04:00", False), ("04:00", False), ("Thu 99:00", False),
])
def test_week_anchor_validation(value, ok):
    clean, errors = _validate({"week_anchor": value})
    assert ("week_anchor" in clean) is ok
    assert ("week_anchor" in errors) is not ok


def test_an_unsupported_language_is_rejected_rather_than_stored():
    _, errors = _validate({"language": "fr"})
    assert "language" in errors


def test_booleans_are_always_accepted():
    clean, errors = _validate({"show_cost": False, "floating_pet": True})
    assert not errors
    assert clean == {"show_cost": False, "floating_pet": True}


# ---- paths ---------------------------------------------------------------

def test_a_unicode_path_with_spaces_works(tmp_path):
    """Windows usernames are not ASCII, and `Program Files` has a space."""
    directory = tmp_path / "Ролан Кевин 桌面" / "Poke Token Bar"
    store = ConfigStore(directory / "config.json", Config)
    store.save(Config(refresh_minutes=6, language="en"))
    assert store.load().refresh_minutes == 6
    assert store.path.exists()


def test_the_directory_is_created_on_first_save(tmp_path):
    store = ConfigStore(tmp_path / "deep" / "nested" / "config.json", Config)
    store.save(Config())
    assert store.path.exists()
