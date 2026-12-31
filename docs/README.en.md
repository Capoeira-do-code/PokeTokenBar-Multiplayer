# Build and test PokeTokenBar Multiplayer

Multiplayer edition by [Capoeira do code](https://github.com/Capoeira-do-code), based on [PokeTokenBar by chattymin](https://github.com/chattymin/PokeTokenBar) and the [Windows port by NMHK-134711](https://github.com/NMHK-134711/PokeTokenBar-for-Windows). See **Settings → Credits** in either client.

Track local coding usage, grow a companion, manage a collection and trade with other trainers. The native SwiftUI menu-bar app and the Python desktop client share a portable save format and a multiplayer protocol.

[Overview](../README.md) · [Trade walkthrough](trading.md) · [Español](README.es.md) · [Getting started in Spanish](inicio.md) · [Build from source](#run-from-source) · [Test the clients](#verify-the-clients)

<table>
<tr>
<td width="31%"><img src="screenshots/macos-en.png" alt="Mac menu-bar dashboard with incubation progress, token mix and usage limits"></td>
<td width="69%"><img src="screenshots/desktop-en.png" alt="Windows and Linux desktop dashboard with seven days of activity and personal budgets"></td>
</tr>
<tr><td align="center">macOS</td><td align="center">Windows and Linux</td></tr>
</table>

The screenshots use sample data. The desktop client was captured on a Mac using Tk. Fonts and window controls vary by platform.

Click the person icon by your companion on macOS to open your trainer card. Right-click a daily, weekly or monthly total to copy the exact token count. The provider selector changes the breakdown and limits while keeping overall usage visible. On the Windows and Linux dashboard, hover over a day in the chart for exact usage. See the [light appearance](screenshots/day.png), [shop](screenshots/shop-en.png), [bag](screenshots/bag.png), [collection](screenshots/collection.png) and trade screens for [macOS](screenshots/trade.png) and [Windows or Linux](screenshots/trade-demo/01-start.png).

## What can I track?

Windows and Linux read local Claude Code and Codex sessions. The Mac app also supports Gemini, Antigravity, OpenCode, Hermes Agent, Cursor, Grok, Copilot, Kiro, Pi, omp, omo, Aside, Kimi Code and Devin. It includes a history view, provider filters, adjustable difficulty, and quantity controls in the shop. The features and cost data available vary by provider.

## Play across devices

- **Move a save** with **Settings → Saves** on macOS or **Save transfer** on the desktop client. Export a `.ptbsave`, import it on the other device, then review the replacement before confirming. Back up both saves first if each has progress you want to keep.
- **Sync the same profile** from **Devices & Sync**. On the desktop client this lives in **Settings**. Host on LAN and enter the one-time `PTBSYNC1` code on the other device. Review both previews and approve. A successful LAN pairing allows direct sync with a reachable trusted device later. Optional automatic LAN sync starts disabled. Internet sync always needs a fresh code.
- **Trade with another trainer** from **Trade**. You only need one code. If you have it, use **Paste** and **Join**. Otherwise, select **Generate code** and then **Copy code**. Internet is selected by default. Choose **Local only** first if you both want to stay on the same local network. Send the one-use `PTB1` code privately and keep the window open. Both trainers can view collections, inventories and game balances. Choose what to offer, select **I’m ready**, then review and confirm on both devices. A change requires both players to mark themselves ready again.

Version 1 keeps local incubation progress when both devices have eggs. A portable transfer carries the egg and its progress. The two clients use different growth thresholds. Mac-specific forms, battle profiles and egg prayers are local details outside the shared v1 format. Keep a native backup before switching devices.

Game tokens are local currency. Trading never changes provider accounts, billing, rate limits or coding history. Cost estimates use API list prices, including cached input where supported. ChatGPT/Codex subscription charges can differ.

## Run from source

Run the commands for your platform from the root of your checkout.

For a shareable Windows and Linux source package, run `python3 win/build.py --source` from the repository root. Extract `win/dist/PokeTokenBar-Windows-Linux.zip` into a writable folder. With Python 3.11+ and Tk installed, open `Iniciar.cmd` on Windows or run `python3 start.py` on Linux. The first launch needs Internet access to install the dependencies in a private `.venv`.

### macOS

Use macOS 14 or newer and Xcode with Swift 6. Click the icon in the menu bar to open the dashboard.

```sh
cd mac
./scripts/build-app.sh --no-install
open build/PokeTokenBar.app
```

The command above also creates `build/PokeTokenBar-macOS.zip` and verifies the signature after extracting it. Omit `--no-install` to replace the copy in `/Applications` and stop an existing instance. For a faster development build, set `PTB_NATIVE_ARCH_ONLY=1` before the command to build for the current Mac only. The default build supports Apple silicon and Intel. For development, `swift run PokeTokenBar` starts the raw executable.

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

Internet hosting uses a temporary Cloudflare Quick Tunnel. The app checks that the public address reaches the session before showing the code. This can take several seconds. If Cloudflare limits new connections, wait before creating another code. There is no account or port forwarding to set up. On macOS, Windows x64 and Linux x64 or ARM64, the app downloads an official, versioned `cloudflared` build if needed and checks its SHA-256 before installation. Other architectures need a compatible `cloudflared` on PATH to host online. The tunnel closes with the session. Joining an existing session and using **Local only** require no helper.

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

Run `scripts/test-internet.sh loopback` for a complete trade over the local HTTP bridge using the two app controllers and temporary saves. It does not open a public tunnel.

To test a **live Internet trade** on a Mac, run the following separately in order. The first run hosts from Swift and prepares the Mac tunnel helper if needed. The second hosts from the Python client for Windows and Linux using the same helper. Each opens a temporary public tunnel with isolated sample saves, passes the one-use code through a private pipe, and checks both balances, inventories and trade IDs. These opt-in checks exercise the two clients on the same Mac.

```sh
scripts/test-internet.sh mac
scripts/test-internet.sh desktop
```

## Repository layout

- `mac/` contains the SwiftUI app and `PokeTokenBarKit`.
- `win/` contains the Windows and Linux Tk client and `poketokenbar.interop`.
- `docs/` describes [portable saves](portable-save.md), [trades](trade-protocol-v1.md) and [device sync](sync-protocol-v1.md).
- `scripts/test-interop.sh` exercises both implementations against the same protocol fixtures.
