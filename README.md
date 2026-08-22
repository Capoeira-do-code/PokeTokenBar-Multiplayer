# PokeTokenBar Multiplayer

Cross-platform interoperability work for the macOS and Windows editions of
PokeTokenBar. This repository is a monorepo: both applications and the shared
protocol fixtures are committed as ordinary source files, not nested Git
repositories or submodules.

## Repository layout

- `mac/` — macOS app plus the Swift `PokeTokenBarKit` interoperability
  core.
- `win/` — Windows app plus the matching Python
  `poketokenbar.interop` implementation.
- `scripts/test-interop.sh` — runs the Windows tests and the cross-language
  Swift verification suite.

The two cores implement the same canonical save format, event ledger,
reconciliation rules, encrypted wire framing, invite codes, trade protocol and
sync protocol. Shared JSON fixtures and real TCP tests keep their byte-level
behaviour aligned.

## Current status

The interoperability core is implemented and verified across Swift and Python.
Both applications now use it for portable save import/export, real encrypted
LAN or Internet trades against the player's live collection, item inventory
and wallet, and
confirmed event-ledger sync with a preview on both devices. On macOS, **Trade**
opens a persistent standalone window; on both platforms, device synchronization
lives inside **Settings → Devices & Sync**. A successful coded LAN sync pairs device identity keys for later
one-click discovery; optional automatic local sync is off by default and never
opens Cloudflare. Internet sync always requires a fresh code. Cross-language
tests exercise real TCP trade and sync frames.

Open **Save Transfer** to move or back up progress, or **Trade** to host/join a
one-use `PTB1` session. Offers can contain Pokémon, PokeTokenBar game tokens,
Rare Candy, Mints and Shiny Charms. Both trainers review offers, lock them, then confirm. A
certificate-backed transaction journal makes restart recovery idempotent. See
the normative [trade protocol](docs/trade-protocol-v1.md),
[sync protocol](docs/sync-protocol-v1.md), and
[portable save](docs/portable-save.md) specifications.

PokeTokenBar game tokens are not Claude, OpenAI, or Anthropic account credits.
They are a local game balance only; trading never changes provider usage,
billing, rate limits, or coding history.

The usage screens estimate ChatGPT/Codex prompts at the corresponding public
API list price, including cached input. This is a comparison estimate; an
individual ChatGPT/Codex subscription can be billed differently.

## Set up and verify

Requirements:

- macOS 14 or newer with Swift 6 Command Line Tools
- Python 3.11 or newer

Create the Windows environment once:

```sh
cd win
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cd ..
```

Then run the complete interoperability gate from the repository root:

```sh
scripts/test-interop.sh
```

The normal macOS application test target additionally needs a full Xcode
installation because the app uses SwiftUI macros. The standalone
`PokeTokenBarKitCheck` target intentionally works with Command Line Tools.

## Run it from source

### macOS

```sh
cd mac
swift run PokeTokenBar
```

For the normal `.app` bundle (full Xcode required):

```sh
cd mac
./scripts/build-app.sh
open /Applications/PokeTokenBar.app
```

The script leaves a bundle at `mac/build/PokeTokenBar.app` and installs a copy
at `/Applications/PokeTokenBar.app`; its compiled executable is produced under
`mac/.build/release/`.

### Windows

Run in PowerShell or Command Prompt on Windows:

```powershell
cd win
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m poketokenbar
```

Build the standalone executable with:

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python build.py
```

The artifact is `win\dist\PokeTokenBar.exe` (or `PokeTokenBar-new.exe` if an
existing executable is running).

Internet hosting installs a pinned official `cloudflared` build automatically
inside the current user's application-data directory when no system copy is
available. Its SHA-256 is verified before execution; no administrator account
or package manager is required. LAN mode never launches Cloudflare. Quick
Tunnels require no account and are closed on commit, cancel, expiry, process
failure, or app exit.

## Upstream projects

This work builds on:

- [PokeTokenBar for macOS](https://github.com/chattymin/PokeTokenBar), imported
  from commit `bd0bba9`.
- [PokeTokenBar for Windows](https://github.com/NMHK-134711/PokeTokenBar-for-Windows),
  imported from commit `3b528af` (`v0.2.0`).

See [`mac/README.md`](mac/README.md) and [`win/README.md`](win/README.md) for
platform-specific documentation.
