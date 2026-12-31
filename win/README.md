# PokeTokenBar for Windows and Linux

Multiplayer edition by [Capoeira do code](https://github.com/Capoeira-do-code). [Getting started](../docs/inicio.md) · [Screenshots and installation](../README.md) · [Settings → Credits](../docs/screenshots/desktop-credits.png)

The shared Python desktop client tracks usage from local Claude Code and
Codex sessions. It builds on
[NMHK-134711's Windows client](https://github.com/NMHK-134711/PokeTokenBar-for-Windows)
and the original
[chattymin/PokeTokenBar](https://github.com/chattymin/PokeTokenBar).
Windows and Linux share the same interface, save format and multiplayer code.
The native macOS app lives in [../mac](../mac/).

On first launch the interface follows a supported system language
(English, Spanish or Korean). You can change it in Settings.

![New desktop dashboard with sample data](../docs/screenshots/desktop.png)

The screenshots below show the earlier Windows interface.

<table>
<tr>
<td width="50%"><img src="docs/home.png" alt="Home tab: a shiny Dragonair being raised, today's tokens and cost, the 5-hour window with a countdown"></td>
<td width="50%"><img src="docs/pokedex.png" alt="Pokedex: a grid of owned species with rarity-coloured borders and page navigation"></td>
</tr>
<tr>
<td align="center"><b>Home</b> — what you're raising, and what it cost</td>
<td align="center"><b>Pokédex</b> — 24 per page, rarity-coloured, click to pin</td>
</tr>
</table>

## Run from source

Use Python 3.11 or newer with Tk. Run these commands from the `win/`
directory on either platform.

The quick start option is `Iniciar.cmd` on Windows or `python3 start.py` on
Linux. This prepares a local virtual environment on the first launch.
Run `python build.py --source` to make the same starter available in
`dist/PokeTokenBar-Windows-Linux.zip`. For manual installation follow the
steps below.

### Windows

Use PowerShell with a Python installation that includes Tcl/Tk.

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m poketokenbar
```

Closing the window leaves the app in the system tray. Select **Quit** in
the tray menu to exit. If the icon is missing, check the taskbar overflow.
When the tray is unavailable, the window stays accessible and closing it
exits the app.

To start in the background, add `--tray` to a shortcut for the executable
or `run.pyw`. Place the shortcut in `shell:startup` to launch it at sign-in.

### Linux

Use an X11 or XWayland desktop. On Ubuntu or Debian, install `python3-venv`
and `python3-tk` first.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m poketokenbar
```

The main window opens directly and closing it exits the app. Minimize it to
keep the floating pet or usage monitor running. No system tray is required.
Data lives under `$XDG_DATA_HOME/poketokenbar`, which defaults to
`~/.local/share/poketokenbar`. The client uses the Windows save schema and
identifies as Windows in version 1 of the multiplayer protocol.

### Build a single-file executable

Build on the target operating system. On Windows run
`.venv\Scripts\python -m pip install -r requirements-dev.txt` followed by
`.venv\Scripts\python build.py`. Output lands in `dist/PokeTokenBar.exe`,
or `dist/PokeTokenBar-new.exe` if the original executable is locked.

On Linux run `.venv/bin/python -m pip install -r requirements-dev.txt`
followed by `.venv/bin/python build.py`. The executable is
`dist/PokeTokenBar`. CI archives it in a tarball to preserve executable
permissions. The Windows icon is drawn at build time. Neither package
includes downloaded artwork.

### Verify the desktop client

After installing the development dependencies, run `.venv/bin/python -m pytest -q`
on Linux or `.venv\Scripts\python -m pytest -q` on Windows. Set
`PTB_TEST_GUI=1` to include an isolated Tk launch and shutdown test.
On a headless Linux machine with Xvfb installed, use
`PTB_TEST_GUI=1 xvfb-run -a .venv/bin/python -m pytest -q`.

## What it does

Every token you spend in Claude Code incubates an egg. The egg hatches into a
Gen 1–5 Pokémon — one of **329 possible starting species**, weighted by the
official capture rate, so a legendary lands about **once in 136 hatches**. It
grows through its real evolution line, graduates into your Pokédex, and a fresh
egg arrives.

The dashboard tracks today's tokens and estimated API cost, the current
5-hour block, 7- and 30-day totals, and a burn-rate forecast.

| Surface | What's on it |
|---|---|
| **Tray icon (Windows)** | Animated Gen-V sprite; hover for today's tokens, cost, and window % |
| **Floating pet** | Optional always-on-top companion with the token count under it — drag anywhere, hover for detail, click to open the window, right-click for a menu, and it pipes up when something happens |
| **Home** | Companion, growth bar, today's spend, 5-hour and weekly meters, burn rate |
| **Pokédex** | Every species you've owned, plus a catch log of everything you've raised |
| **Pin a favourite** | Click any owned species to pin it to the tray icon and desktop pet |
| **Bag / Shop** | Rare Candy, Mints, Shiny Charms, and graded eggs, bought with tokens |
| **Save Transfer** | Atomic portable backup/import between Windows, Linux and macOS, with preview and pre-import backup |
| **Trade** | End-to-end encrypted, one-use-code LAN or Quick Tunnel trades of individual Pokemon, game tokens and bag items |
| **Devices & Sync** | Event-based LAN/Internet merge with a concrete preview and approval on both devices |

### Save transfer, trading and synchronization

Open **Save Transfer** to export a `.ptbsave`, or import a portable save, an
existing macOS export, a raw macOS state, or a Windows `save.json`. Import shows
the source, collection, current Pokemon, wallet and conversion notes before it
changes anything. The existing save is copied to a timestamped
`pre-import-*.json` backup, and the replacement is atomic.

Open **Trade** on both machines. You only need one code.

1. If you have the code, copy it and select **Paste** under **I have a code**, then **Join**.
2. If neither of you has a code, one trainer clicks **Generate code**, then **Copy code**. Internet is the default. Choose **Local only** before generating the code to use the same local network instead. Send the full `PTB1` code privately and keep this window open while the other trainer joins. Codes expire in ten minutes and work once.
3. Choose Pokémon, game tokens or items and click **I’m ready**. Once both trainers are ready, review what you give and receive. Select **Edit offer** to make changes. Both trainers must mark themselves ready again after any changes.
4. Both trainers must click **Confirm trade** to finish. All post-handshake messages are encrypted and authenticated end to end.

Pokemon ownership uses immutable UUIDs. A committed trade is journaled before
the live save changes; after a crash it either releases an uncommitted
reservation or finishes a certificate-backed commit exactly once.

**PokeTokenBar game tokens are not Claude/OpenAI/Anthropic account credits.**
They never alter usage logs, billing, rate limits, or Pokemon progression.

In **Devices & Sync**, one device hosts over LAN or Internet and sends its one-use `PTBSYNC1` code
to another installation of the same imported profile. Both sides exchange only
missing immutable events, independently derive and compare the canonical state
hash, and show incoming/outgoing counts, Pokemon changes, wallet delta,
conflict notes and recovery XP. Neither side writes until both select **Approve
preview**. A different profile is refused with an explicit Import Save hint.

That first successful LAN sync also pairs the devices' public identity keys.
Later, a reachable paired row can be synchronized directly with **Sync selected
device**, without copying another code; the fresh signed challenge still proves
both devices. **Automatically sync with trusted local devices** is off by
default and runs no more often than every five minutes. Revocation requires a
new pairing code. Internet sync deliberately never becomes trusted and always
requires a fresh code.

An Internet host checks the temporary Cloudflare connection before displaying
the invitation. This can take several seconds. Joining and hosting on LAN work
without a local helper. On Windows x64 and Linux x64 or ARM64, the app downloads
a pinned official `cloudflared` build into the current user's data directory
if needed. Other CPUs may need a compatible build on `PATH` to host online. It verifies SHA-256 before execution and needs neither Winget nor
administrator access. No Cloudflare account is required. The app binds the bridge to loopback,
validates Quick Tunnel endpoints, encrypts payloads end to end, and terminates
the child process on completion, cancellation, expiry or exit.

Shiny hatches (~1 in 256, better with Shiny Charms) keep their colours through
every evolution.

<table>
<tr>
<td width="50%"><img src="docs/catch-log.png" alt="Catch log: each Pokemon raised, shown as its full evolution line with rarity and nature"></td>
<td width="100%"><img src="docs/floating-pet.png" alt="The floating desktop pet with its hover readout"></td>
</tr>
<tr>
<td align="center"><b>Catch log</b> — every line you've raised</td>
<td align="center"><b>Desktop pet</b> — hover for the detail</td>
</tr>
<tr>
<td><img src="docs/shop.png" alt="Shop: Rare Candy, Mint, Shiny Charm and three grades of egg, priced in tokens"></td>
<td><img src="docs/settings.png" alt="Settings: refresh interval, budgets, window reset time, pet size, language and the data folder"></td>
</tr>
<tr>
<td align="center"><b>Shop</b> — your usage is the currency</td>
<td align="center"><b>Settings</b> — budgets, reset time, language</td>
</tr>
</table>

**The floating pet is interactive.** Hovering shows today's tokens and cost, the
5-hour window with its countdown, the weekly figure, and what you're raising.
Right-click for open / refresh / unpin / hide / quit. Hatches, evolutions, and a
filled 5-hour window arrive as a speech bubble above it.

**The weekly window resets** if you tell it when. Weekly limits roll over on a
fixed weekday and time, so put that into **Weekly reset day and time** in
Settings (`Thu 04:00`, `금 04:00`, `thu 4` all parse) and the meter counts from
the last reset and says *This week*. Left empty it totals a rolling 7 days,
which never resets — accurate, but it will not drop when your real limit does.

**Reset countdowns** sit in the meters — `100% (217.2M · 2h 9m left)`. For Codex
the reset instant is the one it reports itself; for Claude Code it is the end of
the current 5-hour block. The weekly figure for Claude Code is a rolling 7 days
with no reset instant, so it shows no countdown.

**Pinning.** Clicking a species in the Pokédex pins it to the tray icon and the
desktop pet, so those stop changing at every hatch and evolution. The companion
carries on being raised underneath — Home still shows it and its progress — and
clicking the pinned cell again, or the Unpin button, hands the icon back to it.
Only species you already own can be pinned.

## Agents it reads

| Agent | Logs | Cost | Limits |
|---|---|---|---|
| **Claude Code** | `~/.claude/projects/**/*.jsonl` | list price per model | your own budgets |
| **Codex** | `~/.codex/sessions/**/*.jsonl` | estimated by model | **official**, from the log |

Whichever agents are present are detected automatically. With two or more, chips
on the Home tab switch between each agent and a combined view; the companion is
always raised by the combined total, so every token counts whichever tool spent
it.

Codex records its own rate-limit utilisation (`rate_limits.primary` /
`secondary`, with reset timestamps) in its session log, so for Codex the app
shows the **real** 5-hour and weekly percentages rather than a budget you set.
Open **Estimated cost ⓘ** on Home for the per-model breakdown. The client
uses the model ID in local Codex sessions, including cache hits. ChatGPT web
messages and subscription charges are outside the scope of this estimate.

## Where the numbers come from

Usage is read directly from the local session logs the agents already write. No
external CLI, no account access, nothing uploaded.

- **Tokens (Claude Code)** = `input + output + cache creation + cache read`,
  deduplicated by `(message id, request id)`.
- **Tokens (Codex)** come from differencing the cumulative `total_token_usage`
  rather than summing the per-turn `last_token_usage`: Codex re-emits
  `token_count` without new work fairly often, and summing double-counts those
  (18% high on the log tested here). Differencing reproduces the session's own
  final total exactly. `cached_input_tokens` is already inside `input_tokens`,
  so it is not added twice.
- **Cost** uses a daily [Models.dev](https://models.dev/) catalog downloaded
  without uploading usage. Each request is priced before aggregation, including
  context tiers when available. Missing rates or incomplete data can produce a
  partial total. The last valid catalog and built-in rates work offline.
- **5-hour blocks** are derived from the log timestamps by default: a block
  opens on the hour of its first message and runs five hours; a gap of five
  hours also opens a new one. That mirrors the real limit, which starts its
  window when you send the first message after the previous one lapsed. If your
  windows sit on a schedule you already know, put one boundary (the reset time
  Claude Code's `/usage` shows you) into **5-hour window reset time** in
  Settings and the blocks line up with that clock instead.

Only two hosts are contacted, both for Pokémon data, never for your usage:
`raw.githubusercontent.com` (species tables and sprites) and nothing else.
Everything is cached under `%LOCALAPPDATA%\PokeTokenBarWin\`.

### One deliberate difference from the macOS original

The original shows Anthropic's **official** 5-hour and weekly limit percentages
by reading an OAuth token out of the macOS Keychain and calling an unofficial
`api.anthropic.com` endpoint. This version does not. Windows stores credentials
differently, and an undocumented endpoint is a fragile thing to depend on — so
the 5-hour and weekly meters run against **budgets you set yourself** in
Settings (defaults: 120M per window, 2B per week). Filling one still earns a
Rare Candy. Nothing here ever reads your credentials.

## Updates

The [packaged apps](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/releases/latest) check for stable releases on startup and every six hours. **Settings** lets you disable checks, check now or download a new version. The app checks the GitHub digest and runs the new executable with a temporary save before enabling **Install and restart**. Running from Python leaves your source files in place.

## Tuning

Settings lets you change the refresh interval, both budgets, the 5-hour and
weekly reset points, the floating pet and its size, tooltip contents, and the UI language
(한국어 / English / Español). Species names, natures, and rarities all follow the chosen
language — saves store the English keys, so switching language never invalidates
your Pokédex.

Settings also shows the data folder currently in use. That matters more than it
sounds: a sandboxed launcher can redirect `%LOCALAPPDATA%` elsewhere, so two
copies started different ways can quietly keep separate saves. If a companion
seems to have vanished, check this path first.

`%LOCALAPPDATA%\PokeTokenBarWin\config.json` holds the same settings if you
prefer editing them by hand; it is read as UTF-8 with or without a BOM, so
Notepad is safe.

Game constants live at the top of `poketokenbar/game.py` — `EGG_HATCH_TOKENS`,
`BASE_GRADUATE_TOKENS`, `RARITY_MULTIPLIER`, and `SHOP_PRICES`. The defaults are
calibrated so that at heavy use (~100M tokens/day) a Common graduates in about
three days and a Legendary in about twenty-four, matching the original's stated
pacing. Lower `BASE_GRADUATE_TOKENS` if you use Claude Code less than that.

## Layout

```
poketokenbar/
  providers.py one class per agent: where its logs are and how to read them
  entry.py     a single call's usage, and list-price costing
  usage.py     merges every agent, dedupes, builds 5-hour blocks and rollups
  pokedata.py  species table + evolution trees from PokeAPI, sprite cache
  game.py      egg → hatch → evolve → graduate, Pokédex, bag, shop
  app.py       config, background refresh, sprite frame loading
  ui.py        main window and floating pet (tkinter)
  tray.py      Windows system tray icon (pystray)
  i18n.py      interface strings in Korean, English and Spanish
build.py       draws the icon and runs PyInstaller
```

### Adding another agent

Subclass `Source` in `providers.py` with `files()` and `parse()`, add it to
`all_sources()`, and it appears in the UI automatically. If the agent reports
its own rate limits, override `limits()` and its meters become official too.

### Replacing an icon

Create `poketokenbar/assets/` and drop a transparent PNG in, named after the
item key — `rare_candy.png`, `mint.png`, `shiny_charm.png`, or `egg.png`. It
takes priority over the fetched sprite. Any size works; icons are scaled with
nearest-neighbour when enlarging so pixel art stays crisp. The folder is absent
by default, and anything you put there is yours, not part of this project.

## Licence & disclaimer

MIT for the code here. This is an unofficial, non-commercial fan project, **not
affiliated with, endorsed, or sponsored by Nintendo, Game Freak, Creatures Inc.,
or The Pokémon Company**. Pokémon and all related names and imagery are
trademarks of their respective owners. Provided as is, for personal use only.

**No Pokémon artwork is bundled into the program.** Species data, Pokémon
sprites, the egg, and every item icon are fetched at runtime from the public
[PokéAPI](https://pokeapi.co) and cached under the local data directory;
none of it is compiled into the executable or shipped as a source asset. The app
icon is a plain egg the program draws itself. PokéAPI has no mint sprite in any
flavour, so the Mint item borrows the Ability Urge icon — also fetched, not
shipped.

The screenshots under `docs/` are the exception: they necessarily contain
Pokémon imagery, and are included solely to illustrate what the application
does.
