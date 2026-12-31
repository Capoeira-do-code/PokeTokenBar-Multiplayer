"""Prepare the desktop client in an isolated environment, then launch it."""

import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


def main() -> int:
    if sys.version_info < (3, 11):
        sys.exit("PokeTokenBar necesita Python 3.11 o posterior.")
    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.exit("Falta Tcl/Tk. En Debian o Ubuntu instala python3-tk.")

    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    requirements = ROOT / "requirements.txt"
    installed = env / "ptb-installed.txt"
    if not python.is_file():
        installed.unlink(missing_ok=True)
        venv.create(env, with_pip=True)
    if not installed.is_file() or installed.read_bytes() != requirements.read_bytes():
        print("Instalando las dependencias de PokeTokenBar en .venv…", flush=True)
        subprocess.run([python, "-m", "pip", "install", "-r", requirements],
                       check=True, cwd=ROOT)
        installed.write_bytes(requirements.read_bytes())

    args = ["-m", "poketokenbar", *sys.argv[1:]]
    if os.name == "nt" and "--check-ui" not in args:
        subprocess.Popen([python.with_name("pythonw.exe"), *args], cwd=ROOT)
        return 0
    return subprocess.call([python, *args], cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
