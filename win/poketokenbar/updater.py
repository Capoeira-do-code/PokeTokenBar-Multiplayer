"""Install only checksum-verified stable GitHub Releases of this edition."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import requests

from . import __version__

REPOSITORY = "Capoeira-do-code/PokeTokenBar-Multiplayer"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSETS = {"win32": "PokeTokenBar.exe", "linux": "PokeTokenBar-Linux-x86_64.tar.gz"}
MAX_SIZE = 256 * 1024 * 1024
RESTART = 76


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    digest: str


def _version(label: str) -> tuple[int, ...]:
    if not isinstance(label, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", label):
        raise ValueError("Invalid version")
    return tuple(map(int, label.split(".")))


def parse_release(data, current: str, system: str) -> Release | None:
    if data["draft"] is not False or data["prerelease"] is not False or not data["tag_name"].startswith("v"):
        raise ValueError("Expected a published stable release")
    version = data["tag_name"][1:]
    if _version(version) <= _version(current):
        return None
    name = ASSETS[system]
    url = f"{RELEASES}/download/v{version}/{name}"
    for asset in data["assets"]:
        if asset["name"] != name:
            continue
        size, digest = asset["size"], asset.get("digest")
        if (type(size) is not int or not 0 < size <= MAX_SIZE or asset["browser_download_url"] != url
                or not isinstance(digest, str) or not re.fullmatch("sha256:[0-9a-f]{64}", digest)):
            raise ValueError("Missing or invalid asset metadata")
        return Release(version, url, size, digest[7:])
    raise ValueError("No matching binary")


def latest() -> Release | None:
    response = requests.get(LATEST, headers={"Accept": "application/vnd.github+json"},
                            timeout=(6, 15), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError("Could not check for releases")
    return parse_release(response.json(), __version__, sys.platform)


def verify(path: Path, release: Release) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != release.size:
        raise ValueError("Invalid download")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != release.digest:
            raise ValueError("Digest mismatch")


def download(release: Release, destination: Path):
    with requests.get(release.url, timeout=(8, 60), stream=True) as response:
        if response.status_code != 200 or not response.url.startswith("https://"):
            raise ValueError("Failed to download the update")
        with destination.open("xb") as f:
            for chunk in response.iter_content(128 * 1024):
                if f.tell() + len(chunk) > release.size:
                    raise ValueError("Download too large")
                f.write(chunk)
    verify(destination, release)


def unpack(release: Release, source: Path, candidate: Path, system: str):
    verify(source, release)
    if system == "win32":
        shutil.copyfile(source, candidate)
        verify(candidate, release)
        signature = b"MZ"
    elif system == "linux":
        with tarfile.open(source, "r:gz") as archive:
            item = archive.next()
            if not item or not item.isfile() or item.name != "PokeTokenBar" or not 0 < item.size <= MAX_SIZE:
                raise ValueError("Unexpected Linux executable")
            with archive.extractfile(item) as f, candidate.open("xb") as out:
                shutil.copyfileobj(f, out)
            if candidate.stat().st_size != item.size or archive.next() is not None:
                raise ValueError("Unexpected archive contents")
        signature = b"\x7fELF"
    else:
        raise ValueError("Unsupported operating system")
    with candidate.open("rb") as f:
        if f.read(len(signature)) != signature:
            raise ValueError("Unexpected file type")
    candidate.chmod(0o755)


def previous(target: Path) -> Path:
    return target.with_name("." + target.name + ".ptb-previous")


def replace_binary(target: Path, staged: Path):
    if target.is_symlink() or not stat.S_ISREG(target.stat().st_mode):
        raise ValueError("Expected a regular executable")
    backup = previous(target)
    # The Windows loader permits renaming a running executable, but will not
    # overwrite it. Keep the previous binary available for a failed restart.
    os.replace(target, backup)
    try:
        os.replace(staged, target)
    except OSError:
        os.replace(backup, target)
        raise


def relaunch(target: Path) -> None:
    # A PyInstaller one-file child must not reuse the old extraction directory.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        subprocess.Popen([str(target)], env=env, close_fds=True)
    except OSError:
        os.replace(previous(target), target)
        subprocess.Popen([str(target)], env=env, close_fds=True)


class Updater:
    def __init__(self, notify):
        self.notify = notify
        self.release: Release | None = None
        self.state = "idle"
        self.staging = None
        self.lock = threading.Lock()
        self.supported = sys.platform in ASSETS and platform.machine().lower() in {"x86_64", "amd64"}
        self.packaged = self.supported and getattr(sys, "frozen", False)

    @property
    def busy(self):
        return self.state in ("checking", "downloading", "preparing")

    def check(self, automatic=False):
        if not self.supported:
            self.state = "source"
            self.notify()
            return
        if not self.lock.acquire(blocking=False):
            return
        try:
            if self.staging:
                return
            self.state = "checking"
            self.notify()
            try:
                self.release = latest()
                self.state = ("available" if self.packaged else "source") if self.release else "current"
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.state = "idle" if automatic else "error"
        finally:
            self.lock.release()
            self.notify()

    def prepare(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            if not self.packaged or not self.release or self.staging:
                return
            self.state = "downloading"
            self.notify()
            folder = None
            try:
                folder = tempfile.TemporaryDirectory(prefix=".ptb-update-", dir=Path(sys.executable).parent, ignore_cleanup_errors=True)
                archive = Path(folder.name) / "download"
                download(self.release, archive)
                binary = Path(folder.name) / ("PokeTokenBar.exe" if sys.platform == "win32" else "PokeTokenBar")
                unpack(self.release, archive, binary, sys.platform)
                # Run the same temporary-save smoke test as CI before replacing anything.
                self.state = "preparing"
                self.notify()
                subprocess.run([str(binary), "--check-ui"], check=True, timeout=100,
                               env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
                self.staging = folder
                self.state = "ready"
            except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError, EOFError):
                if folder:
                    folder.cleanup()
                self.state = "failed"
        finally:
            self.lock.release()
            self.notify()

    def install(self):
        with self.lock:
            if not self.packaged or not self.staging or not self.release:
                return False
            root = Path(self.staging.name)
            target = Path(sys.executable)
            try:
                # Re-verify the archive after the confirmation wait, even if the
                # temporary executable was replaced in the meantime.
                binary = root / "install"
                unpack(self.release, root / "download", binary, sys.platform)
                replace_binary(target, binary)
                self.state = "restarting"
                return True
            except (OSError, ValueError, tarfile.TarError, EOFError):
                self.state = "failed"
                return False
            finally:
                self.staging.cleanup()
                self.staging = None
