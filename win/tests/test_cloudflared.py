from __future__ import annotations

import io

import pytest

from poketokenbar.interop import cloudflared


class _FakeProcess:
    def __init__(self, command):
        self.command = command
        self.stdout = iter([
            "2026-01-01 INF starting connector\n",
            "│ https://random-layout.trycloudflare.com │\n",
        ])
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    def kill(self):
        self.stopped = True

    def wait(self, timeout=None):
        self.stopped = True
        return 0


def test_manager_parses_url_owns_child_and_stops_it(monkeypatch, tmp_path):
    executable = tmp_path / "cloudflared"
    executable.write_text("fake", encoding="utf-8")
    processes = []

    monkeypatch.setattr(cloudflared, "find_executable", lambda _=None: executable)
    monkeypatch.setattr(cloudflared, "version", lambda _: "cloudflared test")

    def popen(command, **_kwargs):
        process = _FakeProcess(command)
        processes.append(process)
        return process

    monkeypatch.setattr(cloudflared.subprocess, "Popen", popen)
    manager = cloudflared.CloudflaredManager()
    tunnel = manager.start(43123, timeout=1)

    assert tunnel.url == "https://random-layout.trycloudflare.com"
    assert tunnel.is_running
    assert "http://127.0.0.1:43123" in processes[0].command
    assert "--no-autoupdate" in processes[0].command

    manager.stop()
    assert processes[0].stopped
    assert manager.tunnel is None


def test_missing_binary_is_installed_automatically(monkeypatch, tmp_path):
    executable = tmp_path / "managed-cloudflared.exe"
    executable.write_bytes(b"managed")
    monkeypatch.setattr(cloudflared, "find_executable", lambda _=None: None)
    monkeypatch.setattr(cloudflared, "install_managed", lambda: executable)
    monkeypatch.setattr(cloudflared, "version", lambda _: "cloudflared test")
    monkeypatch.setattr(
        cloudflared.subprocess, "Popen", lambda command, **_kwargs: _FakeProcess(command))

    tunnel = cloudflared.CloudflaredManager().start(12345, timeout=1)
    assert tunnel.url.endswith(".trycloudflare.com")
    assert tunnel.process.command[0] == str(executable)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def test_managed_install_verifies_hash_and_publishes_atomically(monkeypatch, tmp_path):
    payload = b"official pinned cloudflared bytes"
    monkeypatch.setattr(cloudflared, "managed_directory", lambda: tmp_path)
    monkeypatch.setattr(cloudflared, "MANAGED_SHA256",
                        cloudflared.hashlib.sha256(payload).hexdigest())
    monkeypatch.setattr(cloudflared, "urlopen",
                        lambda *_args, **_kwargs: _Response(payload))

    installed = cloudflared.install_managed()

    assert installed.read_bytes() == payload
    assert not list(tmp_path.glob("*.download"))


def test_managed_install_rejects_hash_mismatch_without_leaving_binary(
        monkeypatch, tmp_path):
    monkeypatch.setattr(cloudflared, "managed_directory", lambda: tmp_path)
    monkeypatch.setattr(cloudflared, "MANAGED_SHA256", "0" * 64)
    monkeypatch.setattr(cloudflared, "urlopen",
                        lambda *_args, **_kwargs: _Response(b"tampered"))

    with pytest.raises(cloudflared.CloudflaredError, match="SHA-256"):
        cloudflared.install_managed()

    assert not cloudflared.managed_executable().exists()
    assert not list(tmp_path.glob("*.download"))


def test_tampered_managed_binary_is_replaced_before_use(monkeypatch, tmp_path):
    payload = b"verified cloudflared executable"
    target = tmp_path / f"cloudflared-{cloudflared.MANAGED_VERSION}.exe"
    target.write_bytes(b"tampered")
    monkeypatch.setattr(cloudflared, "managed_directory", lambda: tmp_path)
    monkeypatch.setattr(cloudflared, "_COMMON_LOCATIONS", [])
    monkeypatch.setattr(cloudflared.shutil, "which", lambda _name: str(target))
    monkeypatch.setattr(cloudflared, "MANAGED_SHA256",
                        cloudflared.hashlib.sha256(payload).hexdigest())
    monkeypatch.setattr(cloudflared, "urlopen",
                        lambda *_args, **_kwargs: _Response(payload))

    assert cloudflared.find_executable() is None
    assert cloudflared.install_managed() == target
    assert target.read_bytes() == payload
