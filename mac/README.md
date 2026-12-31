<img src="assets/icon.png" width="128" alt="PokeTokenBar icon">

# PokeTokenBar Multiplayer for macOS

Multiplayer edition by [Capoeira do code](https://github.com/Capoeira-do-code), based on [chattymin/PokeTokenBar v2.5.8](https://github.com/chattymin/PokeTokenBar/releases/tag/v2.5.8).

[Guía de inicio en español](../docs/inicio.md) · [Multiplayer build and screenshots](../README.md)

## Install

On macOS 14 or later with Xcode and Swift 6, run the following from the repository root.

```sh
cd mac
./scripts/build-app.sh --no-install
open build/PokeTokenBar.app
```

This creates a universal app for Apple silicon and Intel and a verified ZIP under `mac/build`. [Build options, tests and packaging](../docs/README.en.md#macos).

## Cross-platform saves

**Settings → Saves** exports the canonical `.ptbsave` format shared with
Windows and Linux. Import accepts that format, the previous Mac export envelope, a raw
Mac state, or a Windows `save.json`. The app shows a concrete replacement
preview, creates a timestamped pre-import backup, preserves Mac-local language
and usage baselines, then writes atomically. Active and graduated Pokemon carry
immutable ownership UUIDs across platforms.

Portable saves include game state, trainer and device identifiers, names, trade history and the event ledger. They
never contain OAuth/API credentials, prompts, responses, project paths, or raw
coding logs. PokeTokenBar game tokens are not Claude/OpenAI/Anthropic account
credits.

## Trading and device sync

Open the menu-bar popover and select **Trade** to open a persistent,
standalone trade window. Select **Devices** at the bottom of the popover
to manage synchronization. All three platforms use the same `PTB1` trade
and `PTBSYNC1` synchronization codes. LAN works directly. Internet hosting launches
a loopback-only Cloudflare Quick Tunnel. If necessary, the app downloads a
pinned official `cloudflared` archive into Application Support and verifies its
SHA-256 before execution; no Homebrew or administrator access is required.

No Cloudflare account is required. Codes expire after roughly ten minutes and
are burned on connection. Application messages remain end-to-end encrypted
with X25519, HKDF-SHA256 and ChaCha20-Poly1305 beneath transport TLS.

Open the trainer card in the dashboard to edit your trainer name. Every trade
still gets a new one-time session ID, so the same trainers can trade again.

A trade supports Pokémon, PokeTokenBar game currency, Rare Candy, Mints and
Shiny Charms in any combination. Each side edits, locks, reviews the final
summary and confirms; durable reservations and a
certificate-backed journal make replay/restart application idempotent. The
local history never stores a tunnel URL.

Device sync exchanges missing immutable events, independently reconciles them,
compares the same canonical state hash, then shows a preview before either side
commits. Committed trades beat stale ownership; legitimate stale progression is
recovered onto a valid companion, duplicate usage contribution IDs count once,
and conflicting local purchases are visibly reverted instead of making the
wallet negative. Normal offline play never depends on sync.

The first LAN sync uses a `PTBSYNC1` code and pins each device's public identity
key. Afterwards a reachable paired device has a **Sync** button and can use
mutually authenticated code-less LAN sync. Optional automatic local sync runs
at most every five minutes and defaults to off. Revoking a device disables this
path; Internet sync always needs a new code and never grants standing access.

## Usage and permissions

The [v2.5.8 project guide](https://github.com/chattymin/PokeTokenBar/blob/v2.5.8/README.md) describes the original usage readers, optional account integrations, menu bar, companion growth and collection. Use the build instructions here to install Multiplayer. The upstream release and Homebrew cask contain the original app.

The app reads local activity logs. External requests can include species data from [PokéAPI](https://pokeapi.co), artwork, GitHub Releases, the Models.dev pricing catalog, provider status or account limits, depending on settings. Multiplayer sessions also communicate with your peer. Only share a code privately. The other trainer can see your trainer name, collection, game wallet and items.

The v1 portable format carries shared fields. Keep native backups for individual battle profiles, forms and egg prayers. A local trade preserves these details for the Pokémon that stay in your collection.

## Credits

Find the links under [Settings → Credits](../docs/screenshots/credits.png). The Multiplayer edition builds on the work of [chattymin and contributors](https://github.com/chattymin/PokeTokenBar/graphs/contributors) and the [Windows port by NMHK-134711](https://github.com/NMHK-134711/PokeTokenBar-for-Windows).

## License & disclaimer

**MIT** — see [LICENSE](LICENSE). The MIT license covers this project's original source code only; it grants no rights to any third-party trademarks, artwork, or data accessed through the app.

PokeTokenBar is an **unofficial, non-commercial fan project**. It is **not affiliated with, endorsed, sponsored, or approved by Nintendo, Game Freak, Creatures Inc., or The Pokémon Company.** "Pokémon" and all related names, characters, and imagery are trademarks and copyrights of their respective owners. This project claims no ownership of, and asserts no rights over, any Pokémon intellectual property.

- **The app binary and its release artifacts bundle no Pokémon assets.** Pokémon species data and sprites are fetched **at runtime** from the public [PokéAPI](https://pokeapi.co) and cached locally on the user's own device; sprite images served via PokéAPI remain the property of their respective owners.
- Any Pokémon imagery in this repository's documentation (screenshots/GIFs) is shown solely to illustrate the app's functionality.
- The app is provided free of charge for **personal, non-commercial use only.**
- If you are a rights holder with any concern about this project, please open an issue or contact the maintainer, and we will respond promptly.

*Provided "as is", without warranty of any kind. This notice is not legal advice.*
