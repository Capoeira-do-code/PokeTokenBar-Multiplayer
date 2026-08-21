"""Finding, starting and reliably stopping a Cloudflare Quick Tunnel.

A Quick Tunnel is temporary transport and nothing more. It needs no Cloudflare
account, it is torn down the moment the session it was opened for ends, and its
URL is never shown to the user or written to disk - the invite code carries it
inside a checksummed payload instead.

`cloudflared` is *detected*, never bundled. Shipping someone else's binary inside
this app would mean inheriting its update story and its licensing, and a stale
copy of a network tool is worse than no copy.

Nothing here disables SmartScreen, Defender, Gatekeeper or any other OS control.
If the executable is missing, the honest answer is an install instruction.

The Swift counterpart is `Sources/PokeTokenBarKit/Transport/CloudflaredManager.swift`.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# The hostname Quick Tunnels are always issued under.
QUICK_TUNNEL_HOST = "trycloudflare.com"

# Matched against cloudflared's own log lines, which it writes to stderr and
# decorates with a box drawing. Anchored on the scheme and the fixed hostname so
# a URL mentioned in unrelated output cannot be mistaken for the tunnel.
_URL = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com", re.IGNORECASE)

# Where Windows and macOS package managers put it. PATH is checked first; these
# are the fallbacks for a machine where the installer did not update PATH for
# the current session.
_COMMON_LOCATIONS = [
    # winget / Cloudflare's own MSI
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    r"C:\Program Files\cloudflared\cloudflared.exe",
    r"C:\ProgramData\chocolatey\bin\cloudflared.exe",
    # Homebrew on Apple silicon and Intel
    "/opt/homebrew/bin/cloudflared",
    "/usr/local/bin/cloudflared",
    "/usr/bin/cloudflared",
]

INSTALL_HINT_WINDOWS = "winget install --id Cloudflare.cloudflared"
INSTALL_HINT_MACOS = "brew install cloudflared"


def install_hint() -> str:
    return INSTALL_HINT_WINDOWS if os.name == "nt" else INSTALL_HINT_MACOS


class CloudflaredError(Exception):
    pass


class CloudflaredNotFound(CloudflaredError):
    def __init__(self) -> None:
        super().__init__(
            "cloudflared is not installed. Internet trading and syncing need it "
            f"to open a temporary tunnel.\n\nInstall it with:\n    {install_hint()}\n\n"
            "Local network syncing works without it.")


def find_executable(extra: str | None = None) -> Path | None:
    """Locate cloudflared, preferring PATH.

    `extra` lets a user point at a copy the search would not find; it is checked
    first and still has to pass the same executable test as everything else.
    """
    candidates = []
    if extra:
        candidates.append(Path(extra))
    found = shutil.which("cloudflared")
    if found:
        candidates.append(Path(found))
    candidates.extend(Path(p) for p in _COMMON_LOCATIONS)

    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        except OSError:
            continue
    return None


def is_available(extra: str | None = None) -> bool:
    return find_executable(extra) is not None


def version(executable: Path, timeout: float = 5.0) -> str | None:
    """Confirm the binary actually runs, rather than merely existing.

    A file on PATH can be a stub, a wrapper that fails, or the wrong
    architecture; running it once is the only way to know before a user is
    waiting on a tunnel.
    """
    try:
        result = subprocess.run([str(executable), "--version"], capture_output=True,
                                text=True, timeout=timeout,
                                creationflags=_no_window_flags())
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return (result.stdout or result.stderr).strip().splitlines()[0] if (
        result.stdout or result.stderr) else "cloudflared"


def _no_window_flags() -> int:
    """Keep a console window from flashing up on Windows.

    The app is windowless (pythonw), so an inherited console would appear as a
    black rectangle for the life of the tunnel.
    """
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


@dataclass
class Tunnel:
    """A running Quick Tunnel."""

    url: str
    process: subprocess.Popen
    local_port: int

    @property
    def is_running(self) -> bool:
        return self.process.poll() is None


class CloudflaredManager:
    """Owns at most one tunnel, and guarantees it is stopped.

    Every path that ends a session - finished, cancelled, expired, app quitting -
    goes through `stop`, and `stop` escalates to a kill if the process ignores
    the polite request. An orphaned tunnel would keep a local port exposed to the
    internet after the user believes they closed it.
    """

    def __init__(self, executable_override: str | None = None) -> None:
        self.executable_override = executable_override
        self._tunnel: Tunnel | None = None
        self._lock = threading.RLock()

    @property
    def tunnel(self) -> Tunnel | None:
        return self._tunnel

    def start(self, local_port: int, timeout: float = 30.0) -> Tunnel:
        """Open a tunnel to `127.0.0.1:local_port` and return once it has a URL."""
        with self._lock:
            self.stop()                       # never run two at once
            executable = find_executable(self.executable_override)
            if executable is None:
                raise CloudflaredNotFound()

            process = subprocess.Popen(
                [str(executable), "tunnel",
                 "--url", f"http://127.0.0.1:{local_port}",
                 "--no-autoupdate"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, creationflags=_no_window_flags())

            url = self._await_url(process, timeout)
            if url is None:
                self._terminate(process)
                raise CloudflaredError(
                    "cloudflared started but did not report a tunnel URL within "
                    f"{timeout:.0f}s. Check your internet connection and try again.")
            self._tunnel = Tunnel(url=url, process=process, local_port=local_port)
            return self._tunnel

    def _await_url(self, process: subprocess.Popen, timeout: float) -> str | None:
        """Read cloudflared's output until it prints the assigned hostname.

        Matched with a regex against the whole line rather than by position:
        cloudflared draws the URL inside a box whose layout has changed between
        releases, and depending on that layout is how this breaks silently on an
        upgrade.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            if process.poll() is not None:
                return None
            line = process.stdout.readline() if process.stdout else ""
            if not line:
                time.sleep(0.05)
                continue
            match = _URL.search(line)
            if match:
                url = match.group(0)
                # Keep draining the pipe, or cloudflared blocks once the OS
                # buffer fills and the tunnel dies mid-session.
                threading.Thread(target=self._drain, args=(process,),
                                 name="cloudflared-drain", daemon=True).start()
                return url
        return None

    @staticmethod
    def _drain(process: subprocess.Popen) -> None:
        try:
            if process.stdout is None:
                return
            for _ in process.stdout:
                pass
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        """Stop the tunnel, escalating to a kill if it does not go quietly."""
        with self._lock:
            tunnel = self._tunnel
            self._tunnel = None
            if tunnel is not None:
                self._terminate(tunnel.process)

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            try:
                process.kill()
                process.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass

    # Usable as a context manager so an exception cannot leak a tunnel.
    def __enter__(self) -> "CloudflaredManager":
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
