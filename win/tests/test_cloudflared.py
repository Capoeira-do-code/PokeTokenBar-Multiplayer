from __future__ import annotations

import io
import threading

import pytest

from poketokenbar.interop import cloudflared


class _FakeProcess:
    def __init__(self, command):
        self.command = command
        self.stdout = iter([
            "2026-01-01 INF contacting https://api.trycloudflare.com/tunnel\n",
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


def test_rate_limit_on_exit_does_not_publish_an_api_url(monkeypatch, tmp_path):
    process = _FakeProcess([])
    process.stdout = iter(["contacting https://api.trycloudflare.com/tunnel\n",
                           "HTTP status: 429 Too Many Requests\n"])
    process.stopped = True
    monkeypatch.setattr(cloudflared, "find_executable", lambda _: tmp_path / "cloudflared")
    monkeypatch.setattr(cloudflared, "version", lambda _: "test")
    monkeypatch.setattr(cloudflared.subprocess, "Popen", lambda *args, **kwargs: process)
    manager = cloudflared.CloudflaredManager()
    with pytest.raises(cloudflared.CloudflaredError, match="temporarily limited"):
        manager.start(43123, timeout=1)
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
    monkeypatch.setattr(cloudflared, "_MANAGED_SUPPORTED", True)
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
    monkeypatch.setattr(cloudflared, "_MANAGED_SUPPORTED", True)
    monkeypatch.setattr(cloudflared, "managed_directory", lambda: tmp_path)
    monkeypatch.setattr(cloudflared, "MANAGED_SHA256", "0" * 64)
    monkeypatch.setattr(cloudflared, "urlopen",
                        lambda *_args, **_kwargs: _Response(b"tampered"))

    with pytest.raises(cloudflared.CloudflaredError, match="SHA-256"):
        cloudflared.install_managed()

    assert not cloudflared.managed_executable().exists()
    assert not list(tmp_path.glob("*.download"))


def test_tampered_managed_binary_is_replaced_before_use(monkeypatch, tmp_path):
    monkeypatch.setattr(cloudflared, "_MANAGED_SUPPORTED", True)
    payload = b"verified cloudflared executable"
    target = tmp_path / cloudflared.managed_executable().name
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


def test_unsupported_platform_requires_system_binary_without_downloading(monkeypatch):
    monkeypatch.setattr(cloudflared, "_MANAGED_SUPPORTED", False)
    monkeypatch.setattr(cloudflared, "_COMMON_LOCATIONS", [])
    monkeypatch.setattr(cloudflared.shutil, "which", lambda _: None)
    monkeypatch.setattr(cloudflared, "urlopen", lambda *_a, **_kw: pytest.fail("download"))
    with pytest.raises(cloudflared.CloudflaredError, match="PATH"):
        cloudflared.CloudflaredManager().start(43123)


def test_linux_accepts_system_cloudflared(monkeypatch, tmp_path):
    executable = tmp_path / "cloudflared"
    executable.write_text("test", encoding="utf-8")
    executable.chmod(0o700)
    monkeypatch.setattr(cloudflared, "_MANAGED_SUPPORTED", False)
    monkeypatch.setattr(cloudflared.shutil, "which", lambda _: str(executable))
    assert cloudflared.find_executable() == executable


def test_cancel_during_binary_probe_never_opens_a_tunnel(monkeypatch, tmp_path):
    manager = cloudflared.CloudflaredManager()
    monkeypatch.setattr(cloudflared, "find_executable", lambda _: tmp_path / "cloudflared")

    def version(_executable):
        manager.stop()
        return "test"

    monkeypatch.setattr(cloudflared, "version", version)
    monkeypatch.setattr(cloudflared.subprocess, "Popen",
                        lambda *_a, **_kw: pytest.fail("launched after cancellation"))
    with pytest.raises(cloudflared.CloudflaredError, match="cancelled"):
        manager.start(43123)
    assert manager.tunnel is None


def test_output_reader_drains_after_first_tunnel_url(monkeypatch, tmp_path):
    drained = threading.Event()

    def lines():
        yield "│ https://first.trycloudflare.com │\n"
        for _ in range(50):
            yield "running https://second.trycloudflare.com\n"
        drained.set()

    process = _FakeProcess([])
    process.stdout = lines()
    monkeypatch.setattr(cloudflared, "find_executable", lambda _: tmp_path / "cloudflared")
    monkeypatch.setattr(cloudflared, "version", lambda _: "test")
    monkeypatch.setattr(cloudflared.subprocess, "Popen", lambda *_a, **_kw: process)

    with cloudflared.CloudflaredManager() as manager:
        assert manager.start(43123).url == "https://first.trycloudflare.com"
        assert drained.wait(timeout=2)

@pytest.mark.parametrize("system,machine,asset", [
    ("win32", "AMD64", "cloudflared-windows-amd64.exe"),
    ("linux", "x86_64", "cloudflared-linux-amd64"),
    ("linux", "aarch64", "cloudflared-linux-arm64"),
    ("linux", "armv7l", ""),
])
def test_installer_picks_native_asset(system, machine, asset):
    name, digest = cloudflared._asset(system, machine)
    assert name == asset
    assert len(digest) == (64 if name else 0)
