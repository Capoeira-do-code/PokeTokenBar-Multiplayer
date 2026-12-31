<p align="center">
  <img src="mac/assets/icon.png" width="88" alt="">
</p>
<h1 align="center">PokeTokenBar Multiplayer</h1>
<p align="center">
  <strong>Hatch a Pokémon while you code.</strong><br>
  Track AI coding usage, grow your collection and trade with friends on macOS, Windows and Linux.
</p>
<p align="center">
  <a href="#installation"><strong>Download</strong></a> ·
  <a href="#estimated-cost">Estimated cost</a> ·
  <a href="docs/trading.md">Trade walkthrough</a> ·
  <a href="#take-your-save-with-you">Move your save</a> ·
  <a href="docs/README.en.md">Build and test</a> ·
  <a href="docs/README.es.md">Español</a>
</p>
<p align="center">
  Multiplayer edition by <a href="https://github.com/Capoeira-do-code"><strong>Capoeira do code</strong></a><br>
  Based on the original <a href="https://github.com/chattymin/PokeTokenBar">PokeTokenBar by chattymin</a>
</p>

<table>
  <tr>
    <td width="36%" align="center"><img src="docs/screenshots/macos-en.png" alt="Mac menu bar showing a nearly hatched egg, Codex token breakdown and usage limits"></td>
    <td width="64%" align="center"><img src="docs/screenshots/desktop-en.png" alt="Desktop dashboard showing egg progress, daily usage, estimated cost and personal budget"></td>
  </tr>
  <tr>
    <td align="center"><strong>macOS</strong><br>Menu bar</td>
    <td align="center"><strong>Windows and Linux</strong><br>Desktop app</td>
  </tr>
</table>

## From your first session to your first hatch

Start with an egg. Use Codex or Claude Code on your computer, then refresh PokeTokenBar. The app reads your local session logs and turns new activity into progress. Once your egg hatches, you can level up your companion, discover its evolutions and fill your Pokédex.

| Open | What you can do |
| --- | --- |
| **Home** | Check today’s usage, compare the past week and month, filter by tool and see estimated costs and available limits. |
| **Collection** | Browse your Pokédex, revisit past catches and look for shiny variants. |
| **Shop and Bag** | Spend game tokens on eggs and items. Use Rare Candies to gain experience or a Mint to change a Pokémon’s nature. |
| **Trade** | Exchange Pokémon, items and game tokens. Each trainer reviews the deal before it goes through. |
| **Saves and devices** | Back up a save, move to another platform or sync the same trainer across your computers. |

**Game tokens** belong to your save. Spending or trading them leaves your API balance, subscription and usage limits untouched. Cost estimates use API pricing and can differ from your bill.

[Shop](docs/screenshots/shop-en.png) · [Pokédex](docs/screenshots/grid.png) · [Bag](docs/screenshots/bag.png) · [Collection](docs/screenshots/collection.png)

## Estimated cost

Click the **ⓘ** beside **Estimated cost** on Home. Choose a period to see the total in USD and each model’s share. Check the tool, input, output, cache reads and writes for each model. On Mac, expand **Token breakdown**. On the desktop client, the report follows the selected tool and includes an **All time** view.

The app downloads the [Models.dev price catalog](https://models.dev/) once a day. You can refresh prices manually. Calculations run locally and reuse the last valid rates offline, with built-in prices as a fallback. Prices apply to the selected activity at current rates. Where available, the Mac client uses costs recorded by the tool. Missing prices or incomplete token counts can produce a partial total.

Codex activity is valued at the equivalent API price. The app does not import your ChatGPT web history or subscription bill. [OpenAI pricing](https://developers.openai.com/api/docs/pricing/) · [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing)

## Trade with a friend

**One code connects both trainers.** Open **Trade** on each computer. You can use different operating systems.

| Hosting a trade | Joining a trade |
| :--- | :--- |
| Leave **Internet** selected. Click **Generate code**, then **Copy code**. Send it privately and keep the window open. | Copy the whole invitation, including `PTB1-`. Under **I have a code**, click **Paste** and then **Join**. |
| ![Alex can copy a one-use invitation to send to Mira](docs/screenshots/trade-demo/03-share.png) | ![Mira has pasted the invitation and can click Join](docs/screenshots/trade-demo/04-join.png) |

In this demo, **Alex offers Pikachu, one Rare Candy and 250 game tokens. Mira offers Eevee and one Mint.** Both trainers see each change as it happens.

<p align="center">
  <a href="docs/trading.md#3-choose-what-to-give"><img src="docs/screenshots/trade-demo/05-offer.png" width="680" alt="Alex’s trade window with Pikachu selected on the left, Eevee highlighted on the right and both offers below"></a>
</p>

1. Choose what to give and click **I’m ready**.
2. Check **You give** and **You receive**. If the offer changes, both trainers need to mark themselves ready again.
3. Click **Confirm trade** on both computers. Check **Trade History** for the receipt.

**[Follow Alex and Mira through all 11 screenshots →](docs/trading.md)**

The invitation works once and expires in ten minutes. Internet trades use a temporary Cloudflare tunnel. You don’t need an account or port forwarding. On a shared network you can choose **Local only** before generating the code.

## Installation

Get the [latest stable release](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/releases/latest). Choose the file for your computer.

| System | Download | First launch |
| --- | --- | --- |
| macOS 14+ · Apple silicon or Intel | [PokeTokenBar-macOS.zip](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/releases/latest/download/PokeTokenBar-macOS.zip) | Unzip, move the app to Applications and open it. Look in the menu bar. |
| Windows x64 | [PokeTokenBar.exe](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/releases/latest/download/PokeTokenBar.exe) | Save the executable in a writable folder and open it. |
| Linux x86_64 | [PokeTokenBar-Linux-x86_64.tar.gz](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/releases/latest/download/PokeTokenBar-Linux-x86_64.tar.gz) | Extract the archive and run `./PokeTokenBar` under X11 or XWayland. |

### In-app updates

Starting with **v2.6.0**, packaged apps check GitHub Releases automatically. You can turn this off or check manually in **Settings**. Select **Download**, then **Install and restart** after verification. Finish open trades and sync sessions first. Installation requires a writable app folder. The updater checks the platform, version, file size and GitHub's SHA-256 digest. It replaces the app and leaves your separate save folder in place.

If you have an older version, install the new package once. Source runs link to the release without changing the checkout. To build it yourself, [download the source](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/archive/refs/heads/main.zip) and follow the instructions below.

### macOS

Use macOS 14 or later. To build from source, install Xcode with Swift 6 and run these commands from the project folder.

```sh
cd mac
./scripts/build-app.sh --no-install
open build/PokeTokenBar.app
```

Look for the icon in the menu bar. The app supports Apple silicon and Intel. To launch at login, copy `PokeTokenBar.app` to **Applications** and enable the option in **Settings**.

### Windows

Open `PokeTokenBar.exe` from the Windows build. To run from source, install Python 3.11 or later with Tcl/Tk and double-click [`win/Iniciar.cmd`](win/Iniciar.cmd). The first launch installs dependencies in the app folder.

### Linux

Extract the Linux x86_64 build and run `./PokeTokenBar`. To run from source, use an X11 or XWayland desktop and Python 3.11 or later. On Debian or Ubuntu, start in the project folder and run the following.

```sh
sudo apt install python3-tk python3-venv
cd win
python3 start.py
```

## Take your save with you

| Goal | Use | How it works |
| --- | --- | --- |
| Switch computers | **Saves** or **Save transfer** · `.ptbsave` | Export on the first computer, import on the second and review the preview. Back up the destination save before replacing it. |
| Keep one trainer on two devices | **Devices & Sync** · `PTBSYNC1` | Start with the same save on both devices. Pair them, review changes and approve on both. |
| Give something to a friend | **Trade** · `PTB1` | Keep separate trainers and share only the one-use trade code. |

After the first local pairing, trusted devices can sync again on the same network. Automatic local sync is optional. Internet sync requires a new code each time.

The clients use different growth thresholds. If both devices have eggs, sync keeps local incubation progress. To move the egg and its progress, transfer the save file. Keep a native Mac backup for details outside the shared format, including forms, battle profiles and egg prayers.

## Supported tools

- **All platforms** read local Claude Code and Codex sessions. Web conversations in ChatGPT aren’t imported automatically.
- **macOS** also supports Gemini, Antigravity, OpenCode, Hermes Agent, Cursor, Grok, Copilot, Kiro, Pi, omp, omo, Aside, Kimi Code and Devin. The Mac app includes activity history, provider filters and adjustable difficulty.

Available metrics depend on the provider. On Mac, right-click a total to copy its exact count. On Windows and Linux, hover over a bar in the chart for that day’s usage.

## Privacy and connections

The app reads usage on your computer. Portable saves include trainer and device names, identifiers, history and game data. They exclude conversations, credentials and source files. During a trade, the other trainer can see your trainer name, collection, items and game balance.

PokeTokenBar can contact PokéAPI for data and images, GitHub for updates and providers for enabled integrations. On supported systems, hosting an Internet session downloads and verifies `cloudflared` if needed. Joining and local trades work without that download. [Hosting requirements](docs/README.en.md#internet-hosting) · [Connection help](docs/trading.md#if-you-cant-connect)

## Credits

**Multiplayer edition by [Capoeira do code](https://github.com/Capoeira-do-code).** Find the project links in **Settings → Credits** on [macOS](docs/screenshots/credits.png) and [Windows and Linux](docs/screenshots/desktop-credits-en.png).

| Project | Created by | Base version |
| --- | --- | --- |
| [PokeTokenBar · original project](https://github.com/chattymin/PokeTokenBar) | chattymin and contributors | [v2.5.8 · `b64f3ed`](https://github.com/chattymin/PokeTokenBar/commit/b64f3ed49cf6ca857b029699c906d96fdaaf7c89) |
| [PokeTokenBar for Windows](https://github.com/NMHK-134711/PokeTokenBar-for-Windows) | NMHK-134711 | [v0.2.0 · `3b528af`](https://github.com/NMHK-134711/PokeTokenBar-for-Windows/commit/3b528af474e2fc0984ca7222fc5c834e6917e155) |

[PokéAPI data and images](https://pokeapi.co/) · [Multiplayer license](LICENSE) · [macOS license](mac/LICENSE) · [Windows license](win/LICENSE)

This independent fan project has no affiliation with Nintendo, Game Freak, Creatures or The Pokémon Company. Pokémon names and images belong to their respective owners. Screenshots use sample saves. The Windows and Linux client was captured on a Mac using Tk.

---

[Build and test](docs/README.en.md) · [Portable saves](docs/portable-save.md) · [Trade protocol](docs/trade-protocol-v1.md) · [Device sync](docs/sync-protocol-v1.md)
