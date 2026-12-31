"""Desktop startup, packaging and tray behavior without private logs or artwork."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

import build
from poketokenbar import __main__ as desktop, app
from poketokenbar.config_store import ConfigStore, ConfigWriteFailed, validate_settings
from poketokenbar.tray import Tray, _tooltip


def test_platform_data_locations(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Windows data"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "Linux data"))
    monkeypatch.setattr(app, "sys", SimpleNamespace(platform="win32"))
    assert app.data_dir() == tmp_path / "Windows data" / "PokeTokenBarWin"
    monkeypatch.delenv("LOCALAPPDATA")
    assert app.data_dir() == tmp_path / "AppData" / "Local" / "PokeTokenBarWin"

    monkeypatch.setattr(app, "sys", SimpleNamespace(platform="linux"))
    assert app.data_dir() == tmp_path / "Linux data" / "poketokenbar"
    for value in ("", "relative/path"):
        monkeypatch.setenv("XDG_DATA_HOME", value)
        assert app.data_dir() == tmp_path / ".local" / "share" / "poketokenbar"


def test_lock_guards_one_data_directory_and_releases_on_exit(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, "data_dir", lambda: tmp_path)
    program = """
from pathlib import Path
import sys
from poketokenbar import __main__ as desktop
desktop.data_dir = lambda: Path(sys.argv[1])
sys.exit(1 if desktop._claim_single_instance() is None else 0)
"""

    def launch(directory):
        return subprocess.run(
            [sys.executable, "-c", program, str(directory)],
            cwd=Path(__file__).resolve().parents[1], timeout=15).returncode

    with desktop._claim_single_instance():
        assert launch(tmp_path) == 1
        assert launch(tmp_path / "other") == 0
    assert launch(tmp_path) == 0


def test_storage_error_is_not_mistaken_for_a_second_instance(monkeypatch, tmp_path):
    occupied = tmp_path / "occupied"
    occupied.touch()
    monkeypatch.setattr(desktop, "data_dir", lambda: occupied)
    with pytest.raises(OSError):
        desktop._claim_single_instance()
    with pytest.raises(ConfigWriteFailed):
        ConfigStore(occupied / "config.json", app.Config).save(app.Config())


@pytest.mark.parametrize("bad", [
    {"refresh_minutes": None}, {"pet_size": 999999},
    {"language": []}, {"auto_local_sync": "false"},
])
def test_unusable_settings_are_preserved_with_warning(tmp_path, bad):
    bad["trainer_name"] = "Valid name"
    path = tmp_path / "config.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    config, warning = ConfigStore(path, app.Config).load_or_default()
    backup, = tmp_path.glob("config.corrupt-*.json")
    assert json.loads(backup.read_text(encoding="utf-8")) == bad
    assert str(backup) in warning
    assert config == app.Config(trainer_name="Valid name")


def test_spanish_settings_survive_restart(tmp_path):
    clean, errors = validate_settings({"language": "es"}, None, None)
    assert not errors
    store = ConfigStore(tmp_path / "config.json", app.Config)
    store.save(app.Config(**clean))
    assert store.load().language == "es"


def test_tray_placeholder_and_tooltip_remain_usable_after_failure():
    assert Tray._placeholder().getbbox()
    assert _tooltip("x" * 126 + "🌍") == "x" * 126
    assert len(_tooltip("x" * 160)) == 127


def _tray_without_backend(monkeypatch, icon):
    class Menu:
        SEPARATOR = None

        def __init__(self, *_items):
            pass

    backend = SimpleNamespace(Menu=Menu, MenuItem=lambda *_a, **_kw: None,
                              Icon=lambda *_a: icon)
    monkeypatch.setitem(sys.modules, "pystray", backend)
    client = SimpleNamespace(config=app.Config(), error=None, ready=True)
    return Tray(client, None, None, None)


def test_tray_retries_after_background_cache_fill(monkeypatch):
    icon = SimpleNamespace()
    tray = _tray_without_backend(monkeypatch, icon)
    tray.app.display_sprite = lambda: (1, False)
    tray.app.snapshot = app.Snapshot()
    tray.app.dex = SimpleNamespace(species={})
    frame = Tray._placeholder()
    successive_results = iter([[], [frame]])
    tray.app.frames = lambda *_args: next(successive_results)
    tray.refresh()
    assert icon.icon is not frame
    tray.refresh()
    assert icon.icon is frame
    tray.refresh()  # No third lookup once the frame is available.


def test_failed_native_tray_setup_calls_fallback(monkeypatch):
    class BrokenIcon:
        def __init__(self):
            self.stopped = False

        def run(self, setup):
            setup(self)

        def stop(self):
            self.stopped = True

        @property
        def visible(self):
            return False

        @visible.setter
        def visible(self, value):
            raise OSError("no notification area")

    tray = _tray_without_backend(monkeypatch, BrokenIcon())
    fallback = threading.Event()
    tray.start(on_failure=fallback.set)
    assert fallback.wait(timeout=3)
    assert tray.icon.stopped


@pytest.mark.parametrize("platform,artifact", [
    ("linux", "PokeTokenBar"), ("win32", "PokeTokenBar.exe"),
])
def test_native_packaging_targets(monkeypatch, tmp_path, platform, artifact):
    commands = []

    def build_binary(cmd, cwd):
        commands.append(cmd)
        (cwd / "dist").mkdir()
        (cwd / "dist" / artifact).touch()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(build, "sys", SimpleNamespace(platform=platform, executable=sys.executable))
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "make_icon", lambda: tmp_path / "egg.ico")
    monkeypatch.setattr(build.subprocess, "run", build_binary)
    assert build.main() == 0
    cmd, = commands
    assert ("pystray._win32" in cmd) == (platform == "win32")
    assert ("--icon" in cmd) == (platform == "win32")
    assert "PIL._tkinter_finder" in cmd


def test_portable_source_archive_contains_launchers_and_no_local_data(tmp_path, monkeypatch):
    root = tmp_path / "win"
    (root / "poketokenbar/interop").mkdir(parents=True)
    for name in ("LICENSE", "start.py", "requirements.txt", "LEEME.txt", "Iniciar.cmd",
                 "poketokenbar/__main__.py", "poketokenbar/interop/wire.py",
                 "poketokenbar/save.json", "poketokenbar/interop/key.bin", "config.json"):
        (root / name).write_bytes(b"fixture\n")
    (tmp_path / "LICENSE").write_bytes(b"LICENSE")
    monkeypatch.setattr(build, "ROOT", root)
    with ZipFile(build.build_source()) as archive:
        assert archive.read("PokeTokenBar/Iniciar.cmd") == b"fixture\r\n"
        assert "PokeTokenBar/poketokenbar/interop/wire.py" in archive.namelist()
        assert "PokeTokenBar/poketokenbar/__main__.py" in archive.namelist()
        assert "PokeTokenBar/start.py" in archive.namelist()
        assert not any(name.endswith((".json", ".bin")) for name in archive.namelist())


@pytest.mark.skipif(os.environ.get("PTB_TEST_GUI") != "1", reason="needs a graphical session")
def test_real_tk_launch_and_close_without_a_tray(monkeypatch, tmp_path):
    """Exercise the actual WM_DELETE_WINDOW callback. Never read or fetch data."""
    events = []
    monkeypatch.setattr(app, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(desktop, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["poketokenbar", "--tray"])

    def no_tray(*_args, **_kwargs):
        raise ImportError("no notification area")

    monkeypatch.setattr(desktop, "Tray", no_tray)
    original_window = desktop.MainWindow

    def build_window(root, client):
        window = original_window(root, client)

        def render(messages):
            events.append(messages)
            root.after(100, inspect)

        def inspect():
            # A slow first paint on a Windows runner must not consume the
            # shutdown budget. Keep a separate deadline for each phase.
            root.after_cancel(startup_timeout)
            root.after(4000, timeout)
            events.append(window.state())
            window.tk.call(window.protocol("WM_DELETE_WINDOW"))

        def timeout():
            events.append("timeout")
            root.quit()

        window.render = render
        startup_timeout = root.after(20000, timeout)
        return window

    def start(self):
        events.append("start")

        def publish():
            self._notify(["first"])
            self._notify(["second"])

        # A session worker must be able to publish even while Tk is busy.
        worker = threading.Thread(target=publish)
        worker.start()
        worker.join(timeout=1)
        assert not worker.is_alive()

    monkeypatch.setattr(desktop, "MainWindow", build_window)
    monkeypatch.setattr(app.App, "start", start)
    original_stop = app.App.stop

    def stop(self):
        original_stop(self)
        events.append("stop")

    monkeypatch.setattr(app.App, "stop", stop)
    assert desktop.main() == 0
    assert events == ["start", ["first", "second"], "normal", "stop"]
    assert (tmp_path / "config.json").is_file()
