#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
windows_root="$repo_root/PokeTokenBar-for-Windows"
macos_root="$repo_root/PokeTokenBar"
python_bin=${PTB_PYTHON:-"$windows_root/.venv/bin/python"}

if [[ ! -x "$python_bin" ]]; then
    echo "Python environment not found at: $python_bin" >&2
    echo "Create it and install PokeTokenBar-for-Windows/requirements-dev.txt first." >&2
    exit 2
fi

"$python_bin" -m pytest -q "$windows_root/tests"
PTB_PYTHON="$python_bin" swift run --package-path "$macos_root" PokeTokenBarKitCheck
