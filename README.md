# PokeTokenBar Multiplayer

Cross-platform interoperability work for the macOS and Windows editions of
PokeTokenBar. This repository is a monorepo: both applications and the shared
protocol fixtures are committed as ordinary source files, not nested Git
repositories or submodules.

## Repository layout

- `PokeTokenBar/` — macOS app plus the Swift `PokeTokenBarKit` interoperability
  core.
- `PokeTokenBar-for-Windows/` — Windows app plus the matching Python
  `poketokenbar.interop` implementation.
- `scripts/test-interop.sh` — runs the Windows tests and the cross-language
  Swift verification suite.

The two cores implement the same canonical save format, event ledger,
reconciliation rules, encrypted wire framing, invite codes, trade protocol and
sync protocol. Shared JSON fixtures and real TCP tests keep their byte-level
behaviour aligned.

## Current status

The interoperability core is implemented and verified across Swift and Python.
The TCP checks exercise a complete trade and a complete ledger sync between the
two implementations.

This is not yet a user-facing multiplayer release. The macOS and Windows app
screens do not currently expose hosting, joining, trade selection or sync
confirmation. The scripts under `PokeTokenBar-for-Windows/tools/` are test
harnesses with deterministic sample data, not production commands for editing a
player's real save.

## Set up and verify

Requirements:

- macOS 14 or newer with Swift 6 Command Line Tools
- Python 3.11 or newer

Create the Windows environment once:

```sh
cd PokeTokenBar-for-Windows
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

## Upstream projects

This work builds on:

- [PokeTokenBar for macOS](https://github.com/chattymin/PokeTokenBar), imported
  from commit `bd0bba9`.
- [PokeTokenBar for Windows](https://github.com/NMHK-134711/PokeTokenBar-for-Windows),
  imported from commit `3b528af` (`v0.2.0`).

See each application directory for its platform-specific documentation.
