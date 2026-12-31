#!/usr/bin/env bash
# Render the real SwiftUI views with fixture usage, outside the player's save.
set -euo pipefail
cd "$(dirname "$0")/.."
PTB_STATE_DIR=$(mktemp -d "${TMPDIR:-/tmp}/ptb-render.XXXXXX")
trap 'rm -rf "$PTB_STATE_DIR"' EXIT
export PTB_STATE_DIR
export PTB_RENDER_DIR="$PWD/build/previews"
mkdir -p "$PTB_RENDER_DIR"
swift test --filter DashboardTests.testRenderPreviews
echo "Previews: $PTB_RENDER_DIR"
