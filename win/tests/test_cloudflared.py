from __future__ import annotations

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


def test_missing_binary_gives_platform_install_command(monkeypatch):
    monkeypatch.setattr(cloudflared, "find_executable", lambda _=None: None)
    with pytest.raises(cloudflared.CloudflaredNotFound) as error:
        cloudflared.CloudflaredManager().start(12345)
    assert cloudflared.install_hint() in str(error.value)
