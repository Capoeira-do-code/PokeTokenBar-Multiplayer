"""Finding, starting and reliably stopping a Cloudflare Quick Tunnel.

A Quick Tunnel is temporary transport and nothing more. It needs no Cloudflare
account, it is torn down the moment the session it was opened for ends, and its
URL is never shown to the user or written to disk - the invite code carries it
inside a checksummed payload instead.

On supported platforms, if no system installation exists, the app downloads a pinned build
into its private data directory. The SHA-256 digest is checked before the file
is published or executed. This needs neither an administrator account nor a
package manager, and replacing the app cannot strand a public tunnel process.

Nothing here disables SmartScreen, Defender, Gatekeeper or any other OS control.

The Swift counterpart is `Sources/PokeTokenBarKit/Transport/CloudflaredManager.swift`.
"""

from __future__ import annotations

import hashlib
import os
import platform
import queue
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

import certifi

# The hostname Quick Tunnels are always issued under.
QUICK_TUNNEL_HOST = "trycloudflare.com"

MANAGED_VERSION = "2026.8.2"


def _asset(system: str, machine: str):
    machine = machine.lower()
    if system == "win32" and machine in ("amd64", "x86_64", "arm64", "aarch64"):
        return ("cloudflared-windows-amd64.exe",
                "c29eee2b121f5436a642eed69fd9767da7e7b8c510fa50aaa130337f931357b5")
    if system.startswith("linux"):
        if machine in ("amd64", "x86_64"):
            return ("cloudflared-linux-amd64",
                    "fcfb02b575a52ca1af2e3267af4e1517bcdeb30ac48c834c69abaed3c0576ad2")
        if machine in ("arm64", "aarch64"):
            return ("cloudflared-linux-arm64",
                    "7747d94570fb390cf47dcb4f9555c193c6355cda9793f0d878d9049e5d6a7790")
    return ("", "")


MANAGED_NAME, MANAGED_SHA256 = _asset(sys.platform, platform.machine())
MANAGED_URL = f"https://github.com/cloudflare/cloudflared/releases/download/{MANAGED_VERSION}/{MANAGED_NAME}"
_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
_INSTALL_LOCK = threading.Lock()
_MANAGED_SUPPORTED = bool(MANAGED_NAME)

# Matched against cloudflared's own log lines, which it writes to stderr and
# decorates with a box drawing. Anchored on the scheme and the fixed hostname so
# a URL mentioned in unrelated output cannot be mistaken for the tunnel.
_URL = re.compile(r"https://(?!api\.)[a-z0-9][a-z0-9-]*\.trycloudflare\.com", re.IGNORECASE)

# Where package managers put it. PATH is checked first; these
# are the fallbacks for a machine where the installer did not update PATH for
# the current session.
_COMMON_LOCATIONS = [
    # winget / Cloudflare's own MSI
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    r"C:\Program Files\cloudflared\cloudflared.exe",
    r"C:\ProgramData\chocolatey\bin\cloudflared.exe",
] if os.name == "nt" else [
    "/opt/homebrew/bin/cloudflared",
    "/usr/local/bin/cloudflared",
    "/usr/bin/cloudflared",
]

class CloudflaredError(Exception):
    pass


def managed_directory() -> Path:
    """User-local path for the verified executable. No system-wide install."""
    if sys.platform.startswith("linux"):
        data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
        return Path(data) / "poketokenbar" / "bin"
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "PokeTokenBar" / "bin"
    return Path.home() / "AppData" / "Local" / "PokeTokenBar" / "bin"


def managed_executable() -> Path:
    suffix = "-" + MANAGED_NAME if sys.platform.startswith("linux") else ".exe"
    return managed_directory() / f"cloudflared-{MANAGED_VERSION}{suffix}"


def _has_managed_hash(path: Path) -> bool:
    """Reject a partial, corrupt or replaced managed binary before execution."""
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest().lower() == MANAGED_SHA256
    except OSError:
        return False


def install_managed() -> Path:
    """Download, verify and atomically publish the pinned official executable."""
    if not _MANAGED_SUPPORTED:
        raise CloudflaredError(
            "Install cloudflared on PATH to host over the Internet, or use LAN.")
    target = managed_executable()
    with _INSTALL_LOCK:
        if target.is_file() and _has_managed_hash(target):
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=target.parent, prefix="cloudflared.", suffix=".download",
                delete=False,
            ) as output:
                temporary = Path(output.name)
                digest = hashlib.sha256()
                total = 0
                # Standalone Python runtimes may ship without a CA store.
                context = ssl.create_default_context()
                context.load_verify_locations(cafile=certifi.where())
                with urlopen(MANAGED_URL, timeout=60, context=context) as response:
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > _MAX_DOWNLOAD_BYTES:
                            raise CloudflaredError(
                                "The cloudflared download exceeded the safety limit.")
                        digest.update(chunk)
                        output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if digest.hexdigest().lower() != MANAGED_SHA256:
                raise CloudflaredError(
                    "The automatic cloudflared download failed its SHA-256 check. "
                    "Nothing was installed.")
            os.chmod(temporary, 0o700)
            os.replace(temporary, target)
            temporary = None
            return target
        except CloudflaredError:
            raise
        except Exception as exc:
            raise CloudflaredError(
                f"cloudflared could not be installed automatically: {exc}") from exc
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except OSError:
                    pass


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
    managed = managed_executable() if _MANAGED_SUPPORTED else None
    if managed is not None and _has_managed_hash(managed):
        candidates.append(managed)
    candidates.extend(Path(p) for p in _COMMON_LOCATIONS)

    for candidate in candidates:
        try:
            if (managed is not None
                    and os.path.normcase(os.path.abspath(candidate))
                    == os.path.normcase(os.path.abspath(managed))
                    and not _has_managed_hash(candidate)):
                continue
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
                                text=True, encoding="utf-8", errors="replace", timeout=timeout,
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
        self._starting_process: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._generation = 0

    @property
    def tunnel(self) -> Tunnel | None:
        return self._tunnel

    def start(self, local_port: int, timeout: float = 30.0) -> Tunnel:
        """Open a tunnel to `127.0.0.1:local_port` and return once it has a URL."""
        with self._lock:
            self.stop()
            generation = self._generation
        executable = find_executable(self.executable_override)
        if executable is None:
            executable = install_managed()
        if version(executable) is None:
            raise CloudflaredError(
                "cloudflared was found but could not run. Reinstall it and try again.")

        with self._lock:
            # Cancel may have happened during installation or the version
            # probe. Never spawn a tunnel for an already-closed session.
            if generation != self._generation:
                raise CloudflaredError("Quick Tunnel startup was cancelled.")
            process = subprocess.Popen(
                [str(executable), "tunnel",
                 "--url", f"http://127.0.0.1:{local_port}",
                 "--no-autoupdate"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                bufsize=1, creationflags=_no_window_flags())
            self._starting_process = process

        result = self._await_url(process, timeout)
        with self._lock:
            still_owned = self._starting_process is process
            if still_owned:
                self._starting_process = None
                if isinstance(result, str) and process.poll() is None:
                    self._tunnel = Tunnel(
                        url=result, process=process, local_port=local_port)
                    return self._tunnel
        if not still_owned:
            self._terminate(process)
            raise CloudflaredError("Quick Tunnel startup was cancelled.")
        self._terminate(process)
        if isinstance(result, CloudflaredError):
            raise result
        raise CloudflaredError("The public connection is not ready. Generate a new code.")

    def _await_url(self, process: subprocess.Popen, timeout: float) -> str | CloudflaredError | None:
        """Read cloudflared's output until it prints the assigned hostname.

        Matched with a regex against the whole line rather than by position:
        cloudflared draws the URL inside a box whose layout has changed between
        releases, and depending on that layout is how this breaks silently on an
        upgrade.
        """
        result: queue.Queue[str | CloudflaredError | None] = queue.Queue(maxsize=1)

        def read_output() -> None:
            reported = False
            try:
                if process.stdout is not None:
                    for line in process.stdout:
                        # Continue draining the pipe after startup without
                        # retaining every subsequent log line in memory.
                        if reported:
                            continue
                        if re.search(r"too many requests|(?:status|error|code)[ :=]+429\b", line, re.I):
                            result.put(CloudflaredError(
                                "Cloudflare has temporarily limited new connections. Wait before generating another code."))
                            reported = True
                        elif match := _URL.search(line):
                            result.put(match.group(0))
                            reported = True
            except (OSError, ValueError):
                pass
            finally:
                if not reported:
                    result.put(None)

        # A direct readline can block forever when cloudflared is alive but
        # silent, defeating both the timeout and Cancel.  One dedicated reader
        # owns the pipe and this method waits on a bounded queue instead.
        threading.Thread(target=read_output, name="cloudflared-output",
                         daemon=True).start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            # Read to EOF even if the child has just exited. Its final line
            # can distinguish a rate limit from a network failure.
            with self._lock:
                if self._starting_process is not process:
                    return None
            try:
                return result.get(timeout=0.1)
            except queue.Empty:
                continue
        return None

    def stop(self) -> None:
        """Stop the tunnel, escalating to a kill if it does not go quietly."""
        with self._lock:
            self._generation += 1
            tunnel = self._tunnel
            starting = self._starting_process
            self._tunnel = None
            self._starting_process = None
        if starting is not None:
            self._terminate(starting)
        if tunnel is not None and (starting is None or tunnel.process is not starting):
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
