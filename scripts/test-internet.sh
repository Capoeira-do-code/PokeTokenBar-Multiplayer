#!/bin/bash
# Opt-in only. Mac and desktop use a temporary public tunnel. Loopback stays offline.
set -euo pipefail
cd "$(dirname "$0")/.."
export PTB_PYTHON="${PTB_PYTHON:-$PWD/win/.venv/bin/python}"
export PTB_PEER_SCRIPT="$PWD/win/tools/internet_trade.py"
[[ -x "$PTB_PYTHON" ]] || { echo "Set PTB_PYTHON to the desktop client's Python interpreter."; exit 1; }
cd mac
export PTB_STATE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ptb-internet.XXXXXX")"
trap 'rm -rf "$PTB_STATE_DIR"' EXIT
export PTB_INTERNET_TEST="${1:-mac}"
case "$PTB_INTERNET_TEST" in
    mac|desktop|loopback) ;;
    *) echo "Use test-internet.sh mac, desktop or loopback"; exit 1 ;;
esac
swift test --filter InternetTradeTests.testLiveTrade
