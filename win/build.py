"""Build a native PokeTokenBar executable with PyInstaller.

    python build.py

Run on the target OS. Output is `dist/PokeTokenBar.exe` on Windows and
`dist/PokeTokenBar` on Linux. Only the Windows executable embeds an icon,
drawn by the app. No downloaded sprites or local overrides are packaged.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
ICON = BUILD / "egg.ico"


def build_source() -> Path:
    """Make the same Python starter kit on any host, excluding local data."""
    output = ROOT / "dist" / "PokeTokenBar-Windows-Linux.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        prefix = "PokeTokenBar/"
        for name in ("start.py", "requirements.txt", "LICENSE", "LEEME.txt"):
            archive.write(ROOT / name, prefix + name)
        archive.write(ROOT.parent / "LICENSE", prefix + "LICENSE-Multiplayer")
        cmd = (ROOT / "Iniciar.cmd").read_text(encoding="ascii")
        archive.writestr(prefix + "Iniciar.cmd", cmd.replace("\n", "\r\n"))
        for directory in ("poketokenbar", "poketokenbar/interop"):
            for path in sorted((ROOT / directory).glob("*.py")):
                archive.write(path, prefix + path.relative_to(ROOT).as_posix())
    return output


def make_icon() -> Path:
    """Build a multi-resolution .ico from the egg asset."""
    from poketokenbar.app import _draw_egg

    # Deliberately the drawn egg, not the PokeAPI sprite: the icon is compiled
    # into the binary, and no Pokemon artwork should be.
    BUILD.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    _draw_egg(256).save(ICON, format="ICO", sizes=[(s, s) for s in sizes])
    print(f"icon      -> {ICON}")
    return ICON


def is_locked(path: Path) -> bool:
    """True if `path` exists but cannot be replaced (the app is running).

    Tested with an exclusive open rather than a rename: Windows lets you rename
    a running executable but not overwrite or delete it, so a rename probe
    reports "free" and the build then fails anyway.
    """
    if not path.exists():
        return False
    try:
        with open(path, "r+b"):
            pass
    except OSError:
        return True
    return False


def main() -> int:
    windows = sys.platform == "win32"
    if not windows and sys.platform != "linux":
        print("Build this client on Windows or Linux. For macOS, use ../mac/.",
              file=sys.stderr)
        return 2

    # Rebuilding while the app runs fails on Windows because the exe is locked.
    # Rather than demand it be closed (or kill it), write beside it.
    name = "PokeTokenBar"
    target = ROOT / "dist" / "PokeTokenBar.exe"
    if windows and is_locked(target):
        name = "PokeTokenBar-new"
        print("note      -> PokeTokenBar.exe is running and locked;\n"
              "             building as PokeTokenBar-new.exe instead.")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name", name,
        # Pillow picks its Tk backend at runtime.
        "--hidden-import", "PIL._tkinter_finder",
        # Nothing here needs numpy/scipy/matplotlib; excluding them keeps the
        # binary from ballooning if they happen to be installed.
        "--exclude-module", "numpy",
        "--exclude-module", "scipy",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pandas",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
    ]
    if windows:
        # pystray imports the native backend dynamically.
        cmd += ["--windowed", "--icon", str(make_icon()),
                "--hidden-import", "pystray._win32"]
    else:
        cmd += ["--exclude-module", "pystray"]
    cmd.append(str(ROOT / "run.pyw"))
    print("running   -> PyInstaller")
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        return result.returncode

    exe = ROOT / "dist" / (f"{name}.exe" if windows else name)
    if not exe.is_file():
        print(f"Missing build output: {exe}", file=sys.stderr)
        return 1
    print(f"\nbuilt     -> {exe}  ({exe.stat().st_size / 1_048_576:.1f} MB)")
    if name != "PokeTokenBar":
        print("             close the running app, then replace "
              "PokeTokenBar.exe with this file.")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--source"]:
        print(build_source())
    else:
        sys.exit(main())
