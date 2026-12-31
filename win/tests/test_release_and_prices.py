import hashlib
import io
import json
import os
import time
import tarfile
from datetime import datetime, timedelta, timezone

import pytest

from poketokenbar import updater
from poketokenbar.entry import Entry
from poketokenbar.pricing import PriceBook, estimate, parse_prices
from poketokenbar.usage import UsageReader

NOW = datetime.now(timezone.utc)
DATA = json.dumps({
    "openai": {"models": {"gpt-demo": {"cost": {
        "input": 1, "output": 5, "cache_read": 0.1, "tiers": [
            {"tier": {"type": "context", "size": 1000}, "input": 2, "output": 10, "cache_read": 0.2}
        ]}}}},
    "anthropic": {"models": {"claude-demo": {"cost": {
        "input": 2, "output": 10, "cache_read": .2, "cache_write": 2.5}}}},
    "google": {"models": {"invalid": {"cost": {"input": True, "output": 8}}}}
}).encode()


def test_online_cache_and_exact_tier():
    index = parse_prices(DATA)
    assert "invalid" not in index
    entry = Entry(NOW, "openai/gpt-demo", 500, 300, 0, 0, 500, 0, "codex")
    assert estimate(entry, index) == pytest.approx(.00205)
    entry.cache_r += 1
    assert estimate(entry, index) == pytest.approx(.0041002)
    entry.model = "not-a-gpt-demo"
    assert estimate(entry, index) is None
    entry = Entry(NOW, "claude-demo", 0, 0, 200, 300, 0, 0)
    assert estimate(entry, index) == pytest.approx(.0017)


def test_refresh_and_offline_cache(tmp_path):
    book = PriceBook(tmp_path)
    book.refresh(lambda: None, fetch=lambda: DATA)
    assert book.rates and book.date
    old = book.rates
    assert book.path.read_bytes() == DATA
    ahead = time.time() + 1
    os.utime(book.path, (ahead, ahead))
    offline = PriceBook(tmp_path)
    offline.refresh(lambda: None, fetch=lambda: pytest.fail("fresh cache should be enough"))
    assert not offline.offline and offline.rates == old
    offline.refresh(lambda: None, force=True, fetch=lambda: b"{}")
    assert offline.offline and offline.rates == old and book.path.read_bytes() == DATA


def test_reprice_without_rereading_logs(tmp_path):
    path = tmp_path / "log"
    path.touch()
    class Logs:
        name = "codex"
        reads = 0

        def available(self):
            return True

        def files(self):
            return [path]

        def parse(self, _):
            self.reads += 1
            return [(("a",), Entry(NOW, "gpt-demo", 500, 300, 0, 0, 500, 0, "codex")),
                    (("b",), Entry(NOW - timedelta(days=40), "unknown", 10, 0, 0, 0, 0, 0, "codex"))]

    source = Logs()
    reader = UsageReader([source])
    reader.refresh()
    assert reader.lifetime()[1] == 0
    reader.prices = parse_prices(DATA)
    reader.refresh()
    assert source.reads == 1
    report = reader.reports(None, NOW, NOW - timedelta(days=7))
    assert report["today"].known and not report["today"].unknown
    assert report["lifetime"].known and report["lifetime"].unknown
    assert report["lifetime"].tokens == 1310
    assert report["today"].models["codex", "gpt-demo"].cost == pytest.approx(.00205)
    assert report["today"].cost == reader.today()[1]


def fixture(version="2.10.0"):
    name = updater.ASSETS["win32"]
    return {"draft": False, "prerelease": False, "tag_name": "v" + version,
            "assets": [{"name": name, "size": 3, "digest": "sha256:" + "a" * 64,
                        "browser_download_url": f"{updater.RELEASES}/download/v{version}/{name}"}]}


def test_only_newer_stable_versions_from_this_repository():
    assert updater.parse_release(fixture(), "2.9.9", "win32").version == "2.10.0"
    assert updater.parse_release(fixture(), "2.10.0", "win32") is None
    assert updater.parse_release(fixture(), "3.0.0", "win32") is None
    for changes in ({"draft": True}, {"prerelease": True}, {"tag_name": "v../2"}, {"assets": []}):
        with pytest.raises(ValueError):
            updater.parse_release(fixture() | changes, "1.0.0", "win32")
    for changes in ({"digest": ""}, {"size": 0}, {"browser_download_url": "https://github.com/other"}):
        data = fixture()
        data["assets"][0].update(changes)
        with pytest.raises(ValueError):
            updater.parse_release(data, "1.0.0", "win32")


def metadata(data):
    return updater.Release("2.7.0", "test", len(data), hashlib.sha256(data).hexdigest())


def test_windows_binary_hash_checks_and_rollback(tmp_path):
    source, target, candidate = [tmp_path / f for f in ("download", "app.exe", "staged")]
    source.write_bytes(b"MZabc")
    target.write_bytes(b"old")
    release = metadata(source.read_bytes())
    updater.unpack(release, source, candidate, "win32")
    updater.replace_binary(target, candidate)
    assert target.read_bytes() == b"MZabc" and updater.previous(target).read_bytes() == b"old"
    for damaged in (b"MZdef", b"MZ"):
        source.write_bytes(damaged)
        with pytest.raises(ValueError):
            updater.unpack(release, source, candidate, "win32")
    with pytest.raises(OSError):
        updater.replace_binary(target, tmp_path / "missing")
    assert target.read_bytes() == b"MZabc"


def test_linux_only_extracts_expected_binary(tmp_path):
    source = tmp_path / "download"
    binary = b"\x7fELFcontents"
    for name in ("../escape", "/absolute", "PokeTokenBar"):
        with tarfile.open(source, "w:gz") as archive:
            item = tarfile.TarInfo(name)
            item.size = len(binary)
            archive.addfile(item, io.BytesIO(binary))
        release = metadata(source.read_bytes())
        target = tmp_path / "candidate"
        if name == "PokeTokenBar":
            updater.unpack(release, source, target, "linux")
            assert target.read_bytes() == binary
        else:
            with pytest.raises(ValueError):
                updater.unpack(release, source, target, "linux")
