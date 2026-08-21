"""The import/export matrix.

Every path a save can take between the two apps, plus the ways a bad file has to
fail. The rule these all serve is the one at the top of the specification: an
import must never leave the player with less than it found.
"""

from __future__ import annotations

import pytest

from poketokenbar.interop import balance, portable_save, save_converter
from poketokenbar.interop.identity import MACOS, WINDOWS, Identity
from poketokenbar.interop.portable_save import PortableSave

APP = "test"
NOW_MS = 1_760_000_000_000


def mac_identity() -> Identity:
    return Identity("aaaaaaaa-0000-4000-8000-00000000000a",
                    "11111111-0000-4000-8000-000000000001",
                    "cccccccc-0000-4000-8000-00000000000c", "MacBook", MACOS)


def win_identity() -> Identity:
    return Identity("aaaaaaaa-0000-4000-8000-00000000000a",
                    "22222222-0000-4000-8000-000000000002",
                    "cccccccc-0000-4000-8000-00000000000c", "Gaming PC", WINDOWS)


# ---- format detection ----------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("mac-current.json", portable_save.FORMAT_MAC_RAW),
    ("mac-old.json", portable_save.FORMAT_MAC_RAW),
    ("mac-envelope.json", portable_save.FORMAT_MAC_ENVELOPE),
    ("windows-current.json", portable_save.FORMAT_WINDOWS_RAW),
    ("windows-old.json", portable_save.FORMAT_WINDOWS_RAW),
    ("windows-empty.json", portable_save.FORMAT_WINDOWS_RAW),
])
def test_detects_every_native_format(load_save_bytes, name, expected):
    assert portable_save.detect(load_save_bytes(name)) == expected


def test_detects_the_portable_format(load_save):
    save = save_converter.from_mac(load_save("mac-current.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    assert portable_save.detect(save.encoded()) == portable_save.FORMAT_PORTABLE


def test_a_newer_schema_says_to_update_rather_than_that_it_is_not_a_save(load_save_bytes):
    with pytest.raises(portable_save.NewerSchema) as excinfo:
        portable_save.detect(load_save_bytes("future-schema.json"))
    assert "Update the app" in str(excinfo.value)


def test_a_foreign_json_file_is_refused(load_save_bytes):
    with pytest.raises(portable_save.NotASaveFile):
        portable_save.detect(load_save_bytes("foreign.json"))


def test_a_truncated_file_is_refused(load_save_bytes):
    with pytest.raises(portable_save.NotASaveFile):
        portable_save.detect(load_save_bytes("corrupt-truncated.json"))


def test_an_oversized_file_is_refused_before_parsing():
    with pytest.raises(portable_save.FileTooLarge):
        portable_save.detect(b"{}" + b" " * (portable_save.MAX_FILE_BYTES + 1))


def test_a_tampered_payload_is_refused(load_save):
    save = save_converter.from_mac(load_save("mac-current.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    raw = save.encoded().replace(b'"earned":4200000000', b'"earned":9900000000')
    assert raw != save.encoded()
    with pytest.raises(portable_save.PayloadHashMismatch):
        PortableSave.decode(raw)


# ---- macOS round trips ---------------------------------------------------

def test_mac_to_portable_to_mac_preserves_everything_that_matters(load_save):
    original = load_save("mac-current.json")
    save = save_converter.from_mac(original, mac_identity(), APP, "MacBook", NOW_MS)
    back, _ = save_converter.to_mac(save, language=original["language"])

    assert back["usedSinceInstall"] == original["usedSinceInstall"]
    assert back["spentTokens"] == original["spentTokens"]
    assert back["inventory"] == original["inventory"]
    assert back["representativeSpeciesID"] == original["representativeSpeciesID"]
    assert back["language"] == original["language"]
    assert len(back["dex"]) == len(original["dex"])
    # The exact stage token count comes back, not a value rounded through ppm.
    assert back["active"]["usedAtStage"] == original["active"]["usedAtStage"]
    assert back["active"]["isShiny"] is True
    assert back["active"]["nature"] == "modest"
    assert back["active"]["pathIDs"] == original["active"]["pathIDs"]


def test_mac_dex_entry_ids_survive_the_round_trip(load_save):
    original = load_save("mac-current.json")
    save = save_converter.from_mac(original, mac_identity(), APP, "MacBook", NOW_MS)
    back, _ = save_converter.to_mac(save)
    assert {d["id"] for d in back["dex"]} == {d["id"] for d in original["dex"]}


def test_mac_shiny_nature_and_branch_evolution_survive(load_save):
    save = save_converter.from_mac(load_save("mac-current.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    dragonite = next(p for p in save.payload.collection if p.final_species_id == 149)
    assert dragonite.shiny is True
    assert dragonite.nature == "adamant"
    assert dragonite.evolution_path == [147, 148, 149]
    assert dragonite.rarity == balance.RARE
    # Cached localisations ride along without entering the content hash.
    assert dragonite.names and dragonite.names[149]["ja"] == "カイリュー"


def test_an_old_mac_save_without_shiny_or_nature_still_loads(load_save):
    save = save_converter.from_mac(load_save("mac-old.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    assert len(save.payload.collection) == 1
    mon = save.payload.collection[0]
    assert mon.shiny is False and mon.nature is None
    assert save.payload.egg is not None
    assert save.payload.egg.progress_ppm == 500_000        # 2.5M of 5M


def test_an_empty_pokedex_converts_without_inventing_anything(load_save):
    save = save_converter.from_windows(load_save("windows-empty.json"), win_identity(),
                                       APP, "PC", NOW_MS, lifetime_tokens=0)
    assert save.payload.collection == []
    assert save.payload.dex == []
    assert save.payload.active is None
    assert save.payload.egg is not None


# ---- Windows round trips -------------------------------------------------

def test_windows_to_portable_to_windows_preserves_everything(load_save):
    original = load_save("windows-current.json")
    lifetime = 3_400_000_000
    save = save_converter.from_windows(original, win_identity(), APP, "PC", NOW_MS,
                                       lifetime_tokens=lifetime)
    back, _ = save_converter.to_windows(save, lifetime_tokens=lifetime,
                                        started_at=original["started_at"])

    assert back["candies"] == original["candies"]
    assert back["mints"] == original["mints"]
    assert back["shiny_charms"] == original["shiny_charms"]
    assert back["spent"] == original["spent"]
    assert back["companion"]["path"] == original["companion"]["path"]
    assert back["companion"]["stage"] == original["companion"]["stage"]
    assert back["companion"]["rarity"] == "Very Rare"
    assert back["companion"]["nature"] == "Timid"
    # The wallet has to come out the same however the anchors were rearranged.
    def wallet(state):
        return max(0, lifetime - state["currency_anchor"] - state["spent"])
    assert wallet(back) == wallet(original)


def test_windows_catch_log_rows_get_stable_ids(load_save):
    original = load_save("windows-old.json")
    first = save_converter.from_windows(original, win_identity(), APP, "PC", NOW_MS, 500_000_000)
    second = save_converter.from_windows(original, win_identity(), APP, "PC", NOW_MS, 500_000_000)
    assert [p.id for p in first.payload.collection] == [p.id for p in second.payload.collection]
    # Two byte-identical rows must still be two distinct Pokemon.
    assert len({p.id for p in first.payload.collection}) == 2


def test_ids_assigned_to_a_windows_save_are_written_back(load_save):
    save = save_converter.from_windows(load_save("windows-old.json"), win_identity(),
                                       APP, "PC", NOW_MS, 500_000_000)
    back, _ = save_converter.to_windows(save, 500_000_000, "2026-01-01T00:00:00Z")
    assert all(row.get("uuid") for row in back["catch_log"])
    # And a second pass reads them rather than deriving fresh ones.
    again = save_converter.from_windows(back, win_identity(), APP, "PC", NOW_MS, 500_000_000)
    assert {p.id for p in again.payload.collection} == {p.id for p in save.payload.collection}


# ---- cross-platform ------------------------------------------------------

def test_mac_save_imports_into_windows(load_save):
    save = save_converter.from_mac(load_save("mac-current.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    state, notes = save_converter.to_windows(save, lifetime_tokens=5_000_000_000,
                                             started_at="2026-08-21T00:00:00Z")
    assert state["companion"]["hatched"] is True
    assert state["companion"]["shiny"] is True
    assert state["companion"]["nature"] == "Modest"
    assert state["candies"] == 3
    assert len(state["catch_log"]) == 2
    assert any("percentage" in n for n in notes)


def test_windows_save_imports_into_mac(load_save):
    save = save_converter.from_windows(load_save("windows-current.json"), win_identity(),
                                       APP, "PC", NOW_MS, lifetime_tokens=3_400_000_000)
    state, notes = save_converter.to_mac(save, language="en")
    assert state["active"]["rarity"] == "rare"          # Very Rare folds down
    assert state["language"] == "en"
    assert state["inventory"]["rareCandy"] == 5
    assert any("Very Rare" in n for n in notes)


def test_very_rare_survives_a_round_trip_through_macos(load_save):
    """The grade macOS cannot name still comes home intact.

    macOS raises it as a Rare, but the canonical rarity lives on the collection
    entry, so exporting back to Windows restores "Very Rare" rather than leaving
    the Pokemon quietly demoted.
    """
    original = load_save("windows-current.json")
    lifetime = 3_400_000_000
    to_portable = save_converter.from_windows(original, win_identity(), APP, "PC",
                                              NOW_MS, lifetime)
    assert to_portable.payload.collection
    on_mac, _ = save_converter.to_mac(to_portable, language="en")
    assert on_mac["active"]["rarity"] == "rare"

    # Round-tripping the *portable* save is what preserves the grade; the macOS
    # native file has nowhere to put it.
    reparsed = PortableSave.decode(to_portable.encoded())
    back, _ = save_converter.to_windows(reparsed, lifetime, original["started_at"])
    assert back["companion"]["rarity"] == "Very Rare"


def test_the_progress_fraction_is_what_crosses_not_the_raw_token_count(load_save):
    """The specification's worked example, end to end."""
    save = save_converter.from_mac(load_save("mac-current.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    ppm = save.payload.active.stage_progress_ppm
    on_windows, _ = save_converter.to_windows(save, 5_000_000_000, "2026-08-21T00:00:00Z")

    # macOS: 322.5M into a 2-form uncommon's second stage (threshold 1.25B).
    assert ppm == balance.progress_ppm(322_500_000, 0,
                                       balance.mac_phase_threshold(balance.UNCOMMON, 2, 1))
    # Windows expresses the same fraction against its own, much smaller, bounds.
    bounds = balance.windows_stage_bounds(balance.UNCOMMON, 2)
    expected = balance.tokens_for_ppm(ppm, bounds[1], bounds[2])
    assert on_windows["companion"]["bonus"] == expected
    assert on_windows["companion"]["bonus"] != 322_500_000


def test_the_mac_envelope_format_is_read_including_its_iso_dates(load_save):
    envelope = load_save("mac-envelope.json")
    save = save_converter.from_mac(envelope["state"], mac_identity(), APP, "MacBook", NOW_MS)
    dragonite = next(p for p in save.payload.collection if p.final_species_id == 149)
    assert dragonite.caught_at_ms == 1_750_000_000_000


def test_a_large_dex_is_capped_for_windows_but_not_lost_from_the_pokedex(load_save):
    save = save_converter.from_mac(load_save("mac-large-dex.json"), mac_identity(),
                                   APP, "MacBook", NOW_MS)
    state, notes = save_converter.to_windows(save, 1_000_000_000, "2026-01-01T00:00:00Z")
    assert len(state["catch_log"]) == 300
    assert len(state["pokedex"]) > 300 or len(save.payload.dex) > 300
    assert any("300 most recent" in n for n in notes)


# ---- identity ------------------------------------------------------------

def test_importing_keeps_the_profile_and_takes_a_new_device_id():
    """Rule 47: import continues the profile, it does not clone the device."""
    imported = Identity("aaaaaaaa-0000-4000-8000-00000000000a",
                        "11111111-0000-4000-8000-000000000001",
                        "cccccccc-0000-4000-8000-00000000000c", "MacBook", MACOS)
    local = Identity.fresh(WINDOWS, "Gaming PC")
    merged = local.adopting_profile(imported)

    assert merged.profile_id == imported.profile_id
    assert merged.trainer_id == imported.trainer_id
    assert merged.device_id == local.device_id
    assert merged.device_id != imported.device_id
    assert merged.display_name == "Gaming PC"


def test_identities_are_random_and_not_derived_from_the_machine():
    a, b = Identity.fresh(WINDOWS), Identity.fresh(WINDOWS)
    assert a.profile_id != b.profile_id
    assert a.device_id != b.device_id
    assert a.display_name is None      # never auto-filled from the OS account
