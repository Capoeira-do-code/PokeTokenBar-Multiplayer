# PokeTokenBar Multiplayer

Track local coding usage, grow a companion, manage a collection and trade with other trainers. The native SwiftUI menu-bar app and the Python desktop client share a portable save format and a multiplayer protocol.

**[Guía de inicio en español](docs/inicio.md)** · [Build from source](#run-from-source) · [Test the clients](#verify-the-clients)

<table>
<tr>
<td width="31%"><img src="docs/screenshots/macos.png" alt="Mac menu-bar dashboard with incubation progress, token mix and usage limits"></td>
<td width="69%"><img src="docs/screenshots/desktop.png" alt="Windows and Linux desktop dashboard with seven days of activity and personal budgets"></td>
</tr>
<tr><td align="center">macOS</td><td align="center">Windows and Linux</td></tr>
</table>

The screenshots use sample data. The desktop client was captured on a Mac using Tk. Fonts and window controls vary by platform.

Click the egg or companion in the macOS popover to open your trainer card and check exact growth progress. On the Windows and Linux dashboard, hover over a day in the chart for exact usage. See the [light appearance](docs/screenshots/day.png), [shop](docs/screenshots/shop.png), [bag](docs/screenshots/bag.png), [collection](docs/screenshots/collection.png) and trade screens for [macOS](docs/screenshots/trade.png) and [Windows or Linux](docs/screenshots/desktop-trade.png).

## Play across devices

- **Move a save** with **Settings → Saves** on macOS or **Save transfer** on the desktop client. Export a `.ptbsave`, import it on the other device, then review the replacement before confirming. Back up both saves first if each has progress you want to keep.
- **Sync the same profile** from **Devices & Sync**. On the desktop client this lives in **Settings**. Host on LAN and enter the one-time `PTBSYNC1` code on the other device. Review both previews and approve. A successful LAN pairing allows direct sync with a reachable trusted device later. Optional automatic LAN sync starts disabled. Internet sync always needs a fresh code.
- **Trade with another trainer** from **Trade**. The host chooses LAN or Internet. Share the one-use `PTB1` code privately. Both trainers can review the available collections, inventories and game balances. Edit a live offer of Pokémon, game tokens, Rare Candy, Mints or Shiny Charms. Changes release both locks. Lock both offers, review the final exchange and confirm on both devices.

Version 1 keeps local incubation progress when both devices have eggs. A portable transfer carries the egg and its progress. The two clients use different growth thresholds.

Game tokens are local currency. Trading never changes provider accounts, billing, rate limits or coding history. Cost estimates use API list prices, including cached input where supported. ChatGPT/Codex subscription charges can differ.

## Run from source

For a shareable Windows and Linux source package, run `python3 win/build.py --source` from the repository root. Extract `win/dist/PokeTokenBar-Windows-Linux.zip` into a writable folder. With Python 3.11+ and Tk installed, open `Iniciar.cmd` on Windows or run `python3 start.py` on Linux. The first launch needs Internet access to install the dependencies in a private `.venv`.

### macOS

Use macOS 14 or newer and Xcode with Swift 6. Click the icon in the menu bar to open the dashboard.

```sh
cd mac
./scripts/build-app.sh --no-install
open build/PokeTokenBar.app
```

The command above also creates `build/PokeTokenBar-macOS.zip` and verifies the signature after extracting it. Omit `--no-install` to replace the copy in `/Applications` and stop an existing instance. The login agent launches the copy installed there. For development, `swift run PokeTokenBar` starts the raw executable.

### Windows

Use Python 3.11 or newer with Tcl/Tk. From PowerShell or Command Prompt run

```powershell
cd win
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m poketokenbar
```

The main window opens on startup. Closing it minimizes to the system tray when available. Add `--tray` to start minimized. To build `win\dist\PokeTokenBar.exe` run

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python build.py
```

If the existing executable is locked, the new file is named `PokeTokenBar-new.exe`.

### Linux

The same Python client runs on X11 or XWayland. Use Python 3.11+ with Tk and venv support. For Debian or Ubuntu the packages include `python3-tk` and `python3-venv`.

```sh
cd win
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m poketokenbar
```

Minimize to keep tracking. Closing the main window exits the app. User data lives in `$XDG_DATA_HOME/poketokenbar` or `~/.local/share/poketokenbar`. Linux uses the Windows platform identifier in v1 saves and sessions. Install `requirements-dev.txt` and run `.venv/bin/python build.py` on Linux to create `win/dist/PokeTokenBar`.

### Internet hosting

LAN and joining an existing session work without Cloudflare. Internet hosting uses a temporary Cloudflare Quick Tunnel. On macOS and Windows the app can install a pinned official `cloudflared` build and verify its SHA-256 if a system copy is unavailable. Linux hosts need `cloudflared` on PATH. The app closes the tunnel after the session.

## Verify the clients

From the repository root on macOS, use Python 3.11+ and Swift 6 for the cross-language checks. The native app tests and screenshot script also require Xcode.

```sh
python3 -m venv win/.venv
win/.venv/bin/python -m pip install -r win/requirements-dev.txt
scripts/test-interop.sh
mac/scripts/test-gate.sh
mac/scripts/capture-ui.sh
```

The interoperability gate runs Python tests, Swift fixture checks and real loopback TCP exchanges. Set `PTB_TEST_GUI=1` on a graphical desktop to include Tk tests. The screenshot script renders SwiftUI with isolated sample data in `mac/build/previews/`. CI has separate build jobs for the macOS app archive, Windows executable and Linux executable tarball. The Windows and Linux jobs open the packaged application with `--check-ui` using temporary data before uploading it.

## Repository layout

- `mac/` contains the SwiftUI app and `PokeTokenBarKit`.
- `win/` contains the Windows and Linux Tk client and `poketokenbar.interop`.
- `docs/` describes [portable saves](docs/portable-save.md), [trades](docs/trade-protocol-v1.md) and [device sync](docs/sync-protocol-v1.md).
- `scripts/test-interop.sh` exercises both implementations against the same protocol fixtures.

## Upstream projects

This work builds on:

- [PokeTokenBar for macOS](https://github.com/chattymin/PokeTokenBar), imported
  from commit `bd0bba9`.
- [PokeTokenBar for Windows](https://github.com/NMHK-134711/PokeTokenBar-for-Windows),
  imported from commit `3b528af` (`v0.2.0`).

See [`mac/README.md`](mac/README.md) and [`win/README.md`](win/README.md) for
platform-specific documentation.
