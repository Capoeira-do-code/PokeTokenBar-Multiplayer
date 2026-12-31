"""Application core: config, the refresh loop, and sprite frame loading."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path

from PIL import Image

from .config_store import ConfigStore, ConfigWriteFailed
from .game import Game, SaveUnreadable
from .i18n import default_language, set_lang, t
from .pokedata import Pokedex
from .pricing import PriceBook
from .updater import Updater
from .usage import (UsageReader, CostReport, compact, parse_anchor,
                    parse_week_anchor, week_window)

ALL = "all"          # scope key for the combined view


# Item key -> PokeAPI item sprite name. PokeAPI has no mint sprite of any
# flavour, so the Mint borrows Ability Urge, which reads as a small lozenge.
ITEM_SPRITES = {
    "rare_candy": "rare-candy",
    "shiny_charm": "shiny-charm",
    "mint": "ability-urge",
}


def _fit(src: Image.Image, size: int) -> Image.Image:
    """Letterbox an image into a size x size box. Never crops.

    Gen-V sprite canvases range from about 36px to 110px, so a fixed cell has to
    shrink the big ones; anything else clips Rayquaza's head off. Scaling policy
    keeps pixel art readable: integer factors with nearest-neighbour when
    enlarging, a smooth filter only when shrinking, and native size in between
    rather than a blurry 1.3x.
    """
    scale = min(size / src.width, size / src.height)
    if scale >= 2:
        factor = int(scale)                      # crisp doubling / tripling
        w, h, resample = src.width * factor, src.height * factor, Image.NEAREST
    elif scale >= 1:
        w, h, resample = src.width, src.height, Image.NEAREST   # leave it alone
    else:
        w = max(1, round(src.width * scale))
        h = max(1, round(src.height * scale))
        resample = Image.LANCZOS
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    resized = src.resize((w, h), resample) if (w, h) != src.size else src
    out.paste(resized, ((size - w) // 2, (size - h) // 2), resized)
    return out


def _brief(exc: BaseException, limit: int = 140) -> str:
    """Exception text short enough for a label; network errors are enormous."""
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= limit else text[: limit - 1] + "…"


def asset_dir() -> Path:
    """Where bundled images live, in a source checkout or inside the exe.

    PyInstaller's one-file build unpacks data files to a temp dir it points at
    with sys._MEIPASS, so the packaged path is not next to this module.
    """
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "assets" if base else Path(__file__).resolve().parent / "assets"


_EGG_CACHE: dict[int, Image.Image] = {}


def egg_image(size: int, dex=None) -> Image.Image:
    """The egg shown before a companion hatches, scaled to `size`.

    Resolved in order: a PNG the user dropped into `assets/`, then the PokeAPI
    egg sprite fetched and cached at runtime, then a drawing of our own. Nothing
    Pokemon-derived is bundled, which keeps the binary free of game artwork.
    """
    if size in _EGG_CACHE:
        return _EGG_CACHE[size]

    src: Image.Image | None = None
    override = asset_dir() / "egg.png"
    if override.exists():
        try:
            src = Image.open(override).convert("RGBA")
        except OSError:
            src = None
    if src is None and dex is not None:
        path = dex.cached_item_sprite_path("egg")
        if path is not None:
            try:
                src = Image.open(path).convert("RGBA")
            except OSError:
                src = None

    if src is None:
        return _draw_egg(size)
    box = src.getbbox()            # the sprite sits in a lot of empty space
    img = _fit(src.crop(box) if box else src, size)
    _EGG_CACHE[size] = img
    return img


def _draw_egg(size: int) -> Image.Image:
    """Vector-ish fallback egg, used only if the asset cannot be loaded."""
    from PIL import ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = size // 6
    d.ellipse(
        [pad, pad // 2, size - pad, size - pad // 2],
        fill=(246, 238, 217, 255), outline=(180, 160, 120, 255),
        width=max(2, size // 32),
    )
    for i in range(3):
        y = size // 2 + i * size // 8
        d.arc([pad + size // 12, y - size // 10, size - pad - size // 12, y + size // 10],
              200, 340, fill=(210, 188, 140, 255), width=max(2, size // 40))
    return img


def _draw_item_icon(item_key: str, size: int) -> Image.Image:
    """Built-in item art, so Windows never shows an empty icon offline."""
    from PIL import ImageDraw

    scale = 4
    side = max(16, size) * scale
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cx, cy = side // 2, side // 2
    line = max(3, side // 18)
    if item_key == "rare_candy":
        radius = side // 5
        draw.polygon([(cx - radius, cy), (side // 10, side // 4),
                      (side // 8, side * 3 // 4)], fill="#64d7e7", outline="#17394a")
        draw.polygon([(cx + radius, cy), (side * 9 // 10, side // 4),
                      (side * 7 // 8, side * 3 // 4)], fill="#64d7e7", outline="#17394a")
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                     fill="#f18ab7", outline="#fff2d0", width=line)
        draw.ellipse((cx - radius // 3, cy - radius // 2,
                      cx + radius // 5, cy - radius // 8), fill="#ffffff")
    elif item_key == "mint":
        draw.ellipse((side // 5, side // 8, side * 4 // 5, side * 7 // 8),
                     fill="#75d48b", outline="#174f35", width=line)
        draw.line((side // 3, side * 3 // 4, side * 2 // 3, side // 4),
                  fill="#ecffe9", width=line)
        draw.line((cx, cy, side * 2 // 3, cy), fill="#ecffe9", width=line)
    elif item_key == "shiny_charm":
        draw.ellipse((side // 9, side // 9, side * 8 // 9, side * 8 // 9),
                     fill="#f2c84b", outline="#6e4b14", width=line)
        draw.polygon([(cx, side // 4), (side * 3 // 4, cy),
                      (cx, side * 3 // 4), (side // 4, cy)],
                     fill="#fff4a6", outline="#a66c18")
        draw.ellipse((cx - line, side // 16, cx + line, side // 6), fill="#6e4b14")
    else:
        draw.ellipse((side // 5, side // 5, side * 4 // 5, side * 4 // 5),
                     fill="#7d8496", outline="#303440", width=line)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def data_dir() -> Path:
    """Keep the original Windows save location and honour XDG on Linux."""
    if sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(root) / "PokeTokenBarWin"
    root = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".local" / "share"
    return root / "poketokenbar"


@dataclass
class Config:
    refresh_minutes: int = 3
    # There is no supported API for the real 5-hour / weekly caps, so these are
    # user-set token budgets. Filling one earns a Rare Candy.
    block_limit_tokens: int = 120_000_000
    weekly_limit_tokens: int = 2_000_000_000
    # One boundary of your real 5-hour window as "HH:MM" (read it off
    # `/usage`). Empty means derive the windows from activity instead.
    block_anchor: str = ""
    # Weekday and time the weekly limit resets, e.g. "Thu 04:00". Empty counts a
    # rolling 7 days instead, which never resets.
    week_anchor: str = ""
    language: str = field(default_factory=default_language)
    show_cost: bool = True
    check_updates: bool = True
    show_percent: bool = True
    floating_pet: bool = False
    pet_size: int = 96
    # Where the user dragged the pet. -1 means "pick a default corner"; storing
    # it keeps the pet put across restarts and sidesteps display-scaling maths.
    pet_x: int = -1
    pet_y: int = -1
    # Pin a Pokedex species to the tray icon and floating pet, independently of
    # the companion being raised. 0 follows the companion.
    pinned_species: int = 0
    animate_tray: bool = True
    trainer_name: str = "Trainer"
    auto_local_sync: bool = False

    @classmethod
    def load(cls, path: Path) -> "Config":
        """Read the config, tolerating a BOM, unknown keys, and missing keys.

        A file written by an older version simply lacks the newer fields; the
        dataclass defaults fill them in, and App.__init__ writes the file back
        complete, so upgrading never strands a half-populated config.
        """
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                known = {k: v for k, v in raw.items() if k in cls.__annotations__}
                return cls(**known)
            except (OSError, ValueError, TypeError):
                pass
        return cls()

    def matches_file(self, path: Path) -> bool:
        """True if `path` already holds exactly these settings."""
        try:
            return json.loads(path.read_text(encoding="utf-8-sig")) == asdict(self)
        except (OSError, ValueError):
            return False

    def save(self, path: Path) -> None:
        """Durable write. See `config_store.ConfigStore` for why this is not a
        plain `write_text` — an interrupted truncate-and-write used to leave a
        file that parsed as "no settings at all", which the next launch then
        wrote back out as defaults.

        Kept as a method so existing call sites keep working; the store is where
        the actual guarantees live.
        """
        from .config_store import ConfigStore

        ConfigStore(path, type(self)).save(self)


@dataclass
class ScopeStats:
    """Usage figures for one agent, or for all of them combined."""

    today_tokens: int = 0
    today_cost: float = 0.0
    daily_tokens: list[int] = field(default_factory=lambda: [0] * 7)
    week_tokens: int = 0
    week_cost: float = 0.0
    month_tokens: int = 0
    month_cost: float = 0.0
    lifetime_tokens: int = 0
    lifetime_cost: float = 0.0
    block_tokens: int = 0
    block_cost: float = 0.0
    block_ends: datetime | None = None
    week_ends: datetime | None = None
    block_percent: float = 0.0
    week_percent: float = 0.0
    burn_per_hour: float = 0.0
    eta_key: str = "eta.none"          # i18n key, resolved at render time
    eta_time: str = ""
    # True when the percentages come from the agent's own reported limits
    # rather than a budget the user typed in.
    official: bool = False
    week_anchored: bool = False        # weekly figure resets, rather than rolls
    reports: dict[str, CostReport] = field(default_factory=dict)
    priced: bool = True                # False when cost is not estimated

    def eta(self) -> str:
        return t(self.eta_key, time=self.eta_time) if self.eta_time else t(self.eta_key)


@dataclass
class Snapshot:
    """Everything the UI needs for one render pass."""

    scopes: dict[str, ScopeStats] = field(default_factory=dict)
    providers: list[tuple[str, str]] = field(default_factory=list)  # (name, label)
    no_logs: bool = False
    refreshed_at: datetime | None = None

    def scope(self, name: str) -> ScopeStats:
        return self.scopes.get(name) or self.scopes.get(ALL) or ScopeStats()

    @property
    def combined(self) -> ScopeStats:
        return self.scope(ALL)

    # The companion is raised by everything you burn, whichever agent it was.
    @property
    def lifetime_tokens(self) -> int:
        return self.combined.lifetime_tokens

    def menu_text(self, cfg: Config) -> str:
        c = self.combined
        bits = [compact(c.today_tokens)]
        if cfg.show_cost and c.today_cost:
            bits.append(f"${c.today_cost:,.2f}")
        if cfg.show_percent:
            bits.append(f"{c.block_percent * 100:.0f}%")
        return "  ".join(bits)


class App:
    """Owns the data, the game, and the background refresh."""

    def __init__(self, *, directory: Path | None = None) -> None:
        self.dir = directory if directory is not None else data_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.dir / "config.json"

        # Every read and write of the config goes through the store, which holds
        # a lock across read-modify-write. Two threads write settings — the Tk
        # thread from the Settings tab and the pystray thread from the tray's
        # "Floating pet" toggle — and unsynchronised whole-file rewrites are what
        # produced the truncated config that used to reset everything.
        self.config_store = ConfigStore(self.config_path, Config)
        self.config, self.config_warning = self.config_store.load_or_default()
        if (not self.config.matches_file(self.config_path)
                and not (self.config_warning and self.config_path.exists())):
            # First run, or a file from an older version missing newer keys.
            # A failure here is reported rather than ignored: if settings cannot
            # be written at all, the user needs to know before they change any.
            try:
                self.config_store.save(self.config)
            except ConfigWriteFailed as exc:
                self.config_warning = str(exc)
        set_lang(self.config.language)

        self.reader = UsageReader()
        self.prices = PriceBook(self.dir)
        self.dex = Pokedex(self.dir / "cache")
        self.game = Game(self.dex, self.dir / "save.json")
        self.multiplayer = None
        self.multiplayer_error: str | None = None
        self.trade = None
        self.sync = None
        self._multiplayer_initialized = False
        try:
            from .multiplayer_store import MultiplayerStore
            from .trade_controller import TradeController
            from .sync_controller import SyncController

            self.multiplayer = MultiplayerStore(
                self.dir, self.game, self.config.trainer_name)
            self.trade = TradeController(
                self.multiplayer, lambda: self.snapshot.lifetime_tokens,
                self._notify)
            self.sync = SyncController(
                self.multiplayer, lambda: self.snapshot.lifetime_tokens,
                self._notify)
            self.sync.configure_auto_sync(lambda: self.config.auto_local_sync)
            self.trade.configure_session_guard(lambda: not self.sync.is_active())
            self.sync.configure_session_guard(lambda: not self.trade.is_active())
        except Exception as exc:
            # A damaged multiplayer journal must not prevent the offline game
            # from opening, and must never be silently overwritten.
            self.multiplayer_error = _brief(exc)

        self.snapshot = Snapshot()
        self.events: list[str] = []
        self.ready = False
        self.error: str | None = None
        self.listeners: list = []
        self.updater = Updater(self._notify)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._sprite_wake = threading.Event()
        self._sprite_requests: set[tuple[int, bool]] = set()
        self._request_items = False
        self.sprite_revision = 0
        self._frame_cache: dict[tuple[int, bool], list[Image.Image]] = {}
        self._still_cache: dict[tuple[int, bool, int], Image.Image] = {}
        self._item_cache: dict[tuple[str, int], Image.Image] = {}

    # ---- lifecycle -------------------------------------------------

    def _update_loop(self):
        while not self._stop.is_set():
            if self.config.check_updates and self.updater.supported:
                self.updater.check(automatic=True)
            self._stop.wait(6 * 3600)

    def _price_loop(self):
        while not self._stop.is_set():
            self.prices.refresh(self.request_refresh)
            self._stop.wait(3600)

    def refresh_prices(self):
        threading.Thread(target=self.prices.refresh, args=(self.request_refresh,),
                         kwargs={"force": True}, daemon=True).start()

    def start(self) -> None:
        threading.Thread(target=self._update_loop, name="poke-releases", daemon=True).start()
        threading.Thread(target=self._price_loop, name="poke-prices", daemon=True).start()
        threading.Thread(target=self._sprite_loop, name="poke-assets", daemon=True).start()
        threading.Thread(target=self._loop, name="poke-refresh", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._sprite_wake.set()
        if self.trade is not None:
            self.trade.close()
        if self.sync is not None:
            self.sync.shutdown()

    def request_refresh(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.dex.load()
            except Exception as exc:
                self.error = t("err.dexload", err=_brief(exc))
                self._notify()
            else:
                try:
                    self.refresh()
                except Exception as exc:
                    self.error = t("err.refresh", err=_brief(exc))
                    self._notify()
            interval = max(1, self.config.refresh_minutes) * 60
            self._wake.wait(interval)
            self._wake.clear()

    def refresh(self) -> None:
        self.reader.prices = self.prices.rates
        self.reader.refresh()
        anchor = parse_anchor(self.config.block_anchor)
        now = datetime.now(timezone.utc)

        detected = self.reader.detected()
        snap = Snapshot(providers=[(s.name, s.label) for s in detected], refreshed_at=now)
        snap.no_logs = not self.reader.entries

        names = [ALL] + [s.name for s in detected]
        for name in names:
            provider = None if name == ALL else name
            snap.scopes[name] = self._scope_stats(provider, anchor, now)

        # The chart is seven local calendar days. Include empty days, and
        # exclude future dates rather than mislabelling a rolling 168h sum.
        today = now.astimezone().date()
        for entry in reversed(self.reader.entries):
            age = (today - entry.ts.astimezone().date()).days
            if age > 6:
                break
            if age >= 0:
                snap.combined.daily_tokens[6 - age] += entry.total
                if entry.provider in snap.scopes and entry.provider != ALL:
                    snap.scopes[entry.provider].daily_tokens[6 - age] += entry.total

        if not self.game.initialized:
            try:
                self.game.load(snap.lifetime_tokens)
            except SaveUnreadable as exc:
                # Stop here: refusing to run beats overwriting a damaged save.
                self.error = t("err.save", err=_brief(exc))
                self.ready = False
                self._notify()
                return

        if self.multiplayer is not None and not self._multiplayer_initialized:
            try:
                self.multiplayer.initialize_game(snap.lifetime_tokens)
                self._multiplayer_initialized = True
                self.sync.start_local_service()
            except Exception as exc:
                self.multiplayer_error = _brief(exc)

        # Rare Candy is earned on the combined 5-hour window, so any agent's
        # work can fill it.
        limit = max(1, self.config.block_limit_tokens)
        filled = [
            b for b in self.reader.blocks(anchor)
            if not b.is_active(now) and b.tokens >= limit
        ]
        store = self.multiplayer if self._multiplayer_initialized else None
        with store.game_transaction() if store else nullcontext():
            new_events = self.game.update(snap.lifetime_tokens, filled)
            if store:
                try:
                    store.capture_refresh(snap.lifetime_tokens)
                except Exception as exc:
                    self.multiplayer_error = _brief(exc)

            with self._lock:
                self.snapshot = snap
                self.events.extend(new_events)
                self.events = self.events[-50:]
                self.ready = True
                self.error = None
        self._notify(new_events)
        # Downloading an imported collection can take minutes. Never hold
        # back a new snapshot, manual refresh, or the Tk thread for artwork.
        wanted = {(sid, bool(rec.get("shiny"))) for sid, rec in self.game.pokedex.items()}
        for rec in self.game.catch_log[:60]:
            wanted.update((sid, bool(rec.get("shiny"))) for sid in rec.get("line", []))
        companion = self.game.companion
        wanted.update((sid, companion.shiny and i <= companion.stage)
                      for i, sid in enumerate(companion.path))
        self.prefetch_sprites(wanted, items=True)

    def _scope_stats(self, provider: str | None, anchor, now) -> ScopeStats:
        r = self.reader
        st = ScopeStats()
        week_at = parse_week_anchor(self.config.week_anchor)
        if week_at:
            start, st.week_ends = week_window(week_at, now)
            st.week_anchored = True
        else:
            start = now - timedelta(days=7)
        st.reports = r.reports(provider, now, start)
        for period, report in st.reports.items():
            setattr(st, period + "_tokens", report.tokens)
            setattr(st, period + "_cost", report.cost)
        st.priced = not st.reports["today"].unknown or st.reports["today"].known

        active = r.active_block(anchor, provider)
        if active:
            st.block_tokens, st.block_cost = active.tokens, active.cost
            st.block_ends = active.end
            elapsed_h = max((now - active.entries[0].ts).total_seconds() / 3600, 1 / 60)
            st.burn_per_hour = active.tokens / elapsed_h

        primary, secondary = r.limits(provider) if provider else (None, None)
        if primary or secondary:
            # The agent tells us its real utilisation; prefer that to a guess.
            st.official = True
            if primary:
                st.block_percent = min(primary.used_percent / 100, 1.0)
                st.block_ends = primary.resets_at or st.block_ends
            if secondary:
                st.week_percent = min(secondary.used_percent / 100, 1.0)
                st.week_ends = secondary.resets_at
            st.eta_key = "eta.official"
            return st

        limit = max(1, self.config.block_limit_tokens)
        st.block_percent = min(st.block_tokens / limit, 1.0)
        st.week_percent = min(
            st.week_tokens / max(1, self.config.weekly_limit_tokens), 1.0
        )
        if st.block_tokens >= limit:
            st.eta_key = "eta.reached"
        elif active and st.burn_per_hour > 0:
            hours_left = (limit - st.block_tokens) / st.burn_per_hour
            eta_dt = datetime.fromtimestamp(
                now.timestamp() + hours_left * 3600
            ).astimezone()
            if eta_dt < active.end.astimezone():
                st.eta_key, st.eta_time = "eta.at", f"{eta_dt:%H:%M}"
            else:
                st.eta_key = "eta.never"
        return st

    # ---- observers -------------------------------------------------

    def subscribe(self, fn) -> None:
        self.listeners.append(fn)

    def _notify(self, events: list[str] | None = None) -> None:
        for fn in list(self.listeners):
            try:
                fn(events or [])
            except Exception:
                pass

    def display_sprite(self) -> tuple[int | None, bool]:
        """What the tray icon and floating pet should show.

        A pinned species wins over the companion, so the glanceable surfaces
        stop changing at every hatch and evolution. Home still shows the real
        companion and its progress.
        """
        pinned = self.config.pinned_species
        if pinned:
            rec = self.game.pokedex.get(pinned)
            if rec:
                return pinned, bool(rec.get("shiny"))
        c = self.game.companion
        return c.species_id, c.shiny

    # ---- sprites ---------------------------------------------------

    def frames(self, species_id: int, shiny: bool, size: int) -> list[Image.Image]:
        """Animated sprite frames, scaled with nearest-neighbour to stay crisp."""
        key = (species_id, shiny)
        if key not in self._frame_cache:
            path = self.dex.cached_sprite_path(species_id, shiny)
            if path is None:
                return []
            try:
                img = Image.open(path)
            except OSError:
                return []
            frames = []
            try:
                while True:
                    frames.append(img.convert("RGBA"))
                    img.seek(img.tell() + 1)
            except EOFError:
                pass
            except OSError:
                return []
            finally:
                img.close()
            # Trim the margin the whole animation shares, so a small sprite is
            # not left rattling around inside a mostly-empty canvas. Using one
            # box for every frame keeps the animation from jittering.
            box = None
            for f in frames:
                b = f.getbbox()
                if b is None:
                    continue
                box = b if box is None else (
                    min(box[0], b[0]), min(box[1], b[1]),
                    max(box[2], b[2]), max(box[3], b[3]),
                )
            if box:
                frames = [f.crop(box) for f in frames]
            self._frame_cache[key] = frames
        raw = self._frame_cache[key]
        if not raw:
            return []
        return [_fit(f, size) for f in raw]

    def egg_frames(self, size: int) -> list[Image.Image]:
        """A simple drawn egg, used before the companion hatches."""
        return [egg_image(size, self.dex)]

    def still(self, species_id: int, shiny: bool, size: int) -> Image.Image | None:
        """One static frame, for grids where 24 animations would be wasteful."""
        key = (species_id, shiny, size)
        if key in self._still_cache:
            return self._still_cache[key]
        frames = self.frames(species_id, shiny, size)
        img = frames[0] if frames else None
        if img is not None:
            self._still_cache[key] = img
        return img

    def still_cached(self, species_id: int, shiny: bool,
                     size: int) -> Image.Image | None:
        """Static sprite lookup that can never block Tk on a download."""
        key = (species_id, shiny, size)
        if key in self._still_cache:
            return self._still_cache[key]
        path = self.dex.cached_sprite_path(species_id, shiny)
        if path is None:
            return None
        try:
            source = Image.open(path).convert("RGBA")
        except OSError:
            return None
        box = source.getbbox()
        img = _fit(source.crop(box) if box else source, size)
        self._still_cache[key] = img
        return img

    def prefetch_sprites(self, sprites, *, items=False) -> None:
        """Schedule downloads for a single background worker."""
        with self._lock:
            self._sprite_requests.update(sprites)
            self._request_items |= items
        self._sprite_wake.set()

    def item_image(self, item_key: str, size: int) -> Image.Image | None:
        """Icon for a bag/shop item.

        A PNG dropped into `assets/<item_key>.png` wins, so icons can be
        replaced without touching code. Otherwise fall back to the PokeAPI item
        sprite; the three egg grades all reuse the app's own egg.
        """
        cache_key = (item_key, size)
        if cache_key in self._item_cache:
            return self._item_cache[cache_key]

        img: Image.Image | None = None
        override = asset_dir() / f"{item_key}.png"
        src: Image.Image | None = None
        if override.exists():
            try:
                src = Image.open(override).convert("RGBA")
            except OSError:
                src = None
        if src is None and item_key.startswith("egg_"):
            src = egg_image(size, self.dex)
        if src is None:
            name = ITEM_SPRITES.get(item_key)
            path = self.dex.cached_item_sprite_path(name) if name else None
            if path is not None:
                try:
                    src = Image.open(path).convert("RGBA")
                except OSError:
                    src = None
        if src is not None:
            img = _fit(src, size)
        else:
            img = _draw_item_icon(item_key, size)
        if src is not None and not item_key.startswith("egg_"):
            self._item_cache[cache_key] = img
        return img

    def _sprite_loop(self) -> None:
        """Coalesce requests and refresh visible surfaces as files arrive."""
        while not self._stop.is_set():
            self._sprite_wake.wait()
            self._sprite_wake.clear()
            with self._lock:
                sprites, self._sprite_requests = self._sprite_requests, set()
                items, self._request_items = self._request_items, False
            requests = []
            if items:
                requests.append(("egg", self.dex.egg_sprite_path, ()))
                requests.extend((name, self.dex.item_sprite_path, (name,))
                                for name in ITEM_SPRITES.values())
            current = self.display_sprite()
            requests.extend((None, self.dex.sprite_path, pair)
                            for pair in sorted(sprites, key=lambda pair: pair != current))
            changed, published = False, 0.0
            for name, load, args in requests:
                if self._stop.is_set():
                    return
                cached = (self.dex.cached_item_sprite_path(name) if name else
                          self.dex.cached_sprite_path(*args))
                if cached:
                    continue
                try:
                    changed |= load(*args) is not None
                except OSError:
                    continue  # Disk cache failures must not stop later downloads.
                if changed and time.monotonic() - published >= 1:
                    self.sprite_revision += 1
                    self._notify()
                    changed, published = False, time.monotonic()
            if changed:
                self.sprite_revision += 1
                self._notify()
