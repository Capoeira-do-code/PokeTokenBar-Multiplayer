"""Tkinter surfaces: the main window, and the floating desktop pet.

Windows has no menu-bar text the way macOS does, so the glanceable readout the
original puts in the menu bar lives in two places here: the tray tooltip, and
an optional always-on-top floating pet that shows the sprite plus today's count.
"""

from __future__ import annotations

import tkinter as tk
import threading
import webbrowser
from datetime import datetime, timezone
from tkinter import font as tkfont, filedialog, messagebox, simpledialog, ttk

from PIL import ImageTk

from . import __version__
from .updater import RELEASES
from .app import ALL
from .cost_ui import CostPanel, money
from .config_store import ConfigWriteFailed, validate_settings
from .desktop_theme import (ACCENT, ACTIVE, BLUE, DANGER, DARK, EDGE, FG, FIELD, FONT, GOOD,
                            INK, INVALID, MONO, MUTED, NAV, PANEL, GROUP, DailyChart, ProgressRing, UsageMeter,
                            action_button as _action, action_button_options, button_theme,
                            enable_button as _enable, glyph, inset_group, text_block)
from .game import EGG_FLOORS, RARITY_ORDER, SHOP_PRICES
from .i18n import lang, nature as tr_nature, rarity as tr_rarity, set_lang, t
from .trade_ui import TradePanel
from .usage import compact, parse_anchor, parse_week_anchor

BG = NAV

RARITY_COLOR = {
    "Common": MUTED,
    "Uncommon": GOOD,
    "Rare": ACCENT,
    "Very Rare": "#c7a6eb" if DARK else "#793f9b",
    "Legendary": "#edc16e" if DARK else "#995d08",
}

DEX_COLS, DEX_ROWS = 4, 6
DEX_PER_PAGE = DEX_COLS * DEX_ROWS      # 24, matching the original
DEX_SPRITE = 52
LOG_SPRITE = 44


def _left(until) -> str | None:
    """How long until `until`, as a short human string."""
    if until is None:
        return None
    secs = (until - datetime.now(timezone.utc)).total_seconds()
    if secs <= 0:
        return t("left.now")
    days, rem = divmod(int(secs), 86400)
    hours, mins = divmod(rem // 60, 60)
    if days:
        return t("left.d", d=days, h=hours)
    if hours:
        return t("left.hm", h=hours, m=mins)
    return t("left.m", m=max(1, mins))


def schedule_startup_warning(root, warning: str | None, showwarning) -> bool:
    """Schedule the settings-recovery warning once Tk's event loop starts.

    Kept independent from concrete Tk widgets so the exact startup branch can
    be regression-tested without opening a window.
    """
    if not warning:
        return False
    title = t("config.warning.title")
    message = t("config.warning", detail=warning)
    root.after(0, lambda: showwarning(title, message, parent=root))
    return True


def _matte(img, threshold: int = 128):
    """Force alpha to 0 or 255.

    A `-transparentcolor` window keys out exactly one colour. Anti-aliased edge
    pixels get blended with that key colour and land *near* it but not on it, so
    they survive as a dark halo around the sprite. Making the alpha binary means
    every pixel is either exactly the key colour or fully opaque, and the halo
    disappears. Only needed on the floating pet; normal windows composite fine.
    """
    alpha = img.getchannel("A").point(lambda v: 255 if v >= threshold else 0)
    out = img.copy()
    out.putalpha(alpha)
    return out


class SpriteView(tk.Label):
    """A label that plays an animated sprite."""

    def __init__(self, master, app, size: int = 96, matte: bool = False, **kw) -> None:
        super().__init__(master, bd=0, highlightthickness=0, bg=kw.pop("bg", PANEL), **kw)
        self.app = app
        self.size = size
        self.matte = matte
        self._frames: list[ImageTk.PhotoImage] = []
        self._index = 0
        self._job = None
        self._key = None
        self.bind("<Unmap>", lambda _: self.stop())
        self.bind("<Map>", self._resume)

    def _resume(self, _event):
        if self._job is None and len(self._frames) > 1:
            self._tick()

    def show(self, species_id: int | None, shiny: bool) -> None:
        key = (species_id, shiny, self.size, self.app.sprite_revision)
        if key == self._key:
            return
        self._key = key
        images = (
            self.app.frames(species_id, shiny, self.size)
            if species_id is not None
            else self.app.egg_frames(self.size)
        )
        if self.matte:
            images = [_matte(f) for f in images]
        self._frames = [ImageTk.PhotoImage(f) for f in images] or []
        self._index = 0
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        if self._frames:
            self.configure(image=self._frames[0], text="")
            if len(self._frames) > 1 and self.winfo_ismapped():
                self._tick()
        else:
            self.configure(image="", text=f"#{species_id}", fg=MUTED, font=(FONT, 13, "bold"))

    def destroy(self):
        self.stop()
        super().destroy()

    def _tick(self) -> None:
        self._index = (self._index + 1) % len(self._frames)
        self.configure(image=self._frames[self._index])
        self._job = self.after(110, self._tick)

    def stop(self) -> None:
        if self._job:
            self.after_cancel(self._job)
            self._job = None


def _meter(parent, label):
    row = tk.Frame(parent, bg=PANEL)
    head = tk.Frame(row, bg=PANEL)
    head.pack(fill="x")
    caption = tk.Label(head, text=label, bg=PANEL, fg=FG, font=(FONT, 10), bd=0, padx=0)
    caption.pack(side="left")
    value = text_block(head, "—")
    value.configure(anchor="e", justify="right")
    value.pack(side="right", fill="x", expand=True, padx=(8, 0))
    bar = UsageMeter(row, BLUE)
    bar.pack(fill="x", pady=(6, 0))
    return row, bar, value, caption


class SyncPanel(tk.Frame):

    def __init__(self, parent, app, cancel):
        super().__init__(parent, bg=PANEL)
        self.app = app
        self.controller = app.sync
        self.code = tk.StringVar()
        self.error = ""
        self._issued_code = ""
        self.lobby = tk.Frame(self, bg=PANEL)
        self.lobby.pack(fill="x")
        body = self.lobby
        text_block(body, t("sync.title"), color=FG, size=13, bold=True).pack(fill="x")
        text_block(body, t("sync.help")).pack(fill="x", pady=(5, 14))
        hosts = tk.Frame(body, bg=PANEL)
        hosts.pack(fill="x")
        self.lan = _action(hosts, t("sync.host"), lambda: self.start("lan"))
        self.lan.pack(side="left")
        self.remote = _action(hosts, t("sync.host_remote"),
                              lambda: self.start("remote"), secondary=True)
        self.remote.pack(side="left", padx=8)
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x", pady=(12, 0))
        self.submit = _action(row, t("sync.join"), self._submit, secondary=True)
        self.submit.pack(side="right", padx=(8, 0))
        tk.Label(row, text="PTBSYNC1", bg=PANEL, fg=BLUE,
                 font=(MONO, 9, "bold")).pack(side="left", padx=(0, 7))
        self.entry = tk.Entry(row, textvariable=self.code, bg=FIELD, fg=FG,
                              insertbackground=FG, font=(MONO, 10), relief="flat",
                              readonlybackground=FIELD, exportselection=False)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", lambda _: self.submit.invoke())
        self.entry.configure(highlightthickness=1, highlightbackground=EDGE, highlightcolor=BLUE)
        self.entry.bind("<KeyRelease>", lambda _: self.render())
        footer = tk.Frame(self, bg=PANEL)
        footer.pack(fill="x", pady=(6, 4))
        self.cancel = _action(footer, t("sync.cancel"), cancel, secondary=True)
        self.status = text_block(footer, color=GOOD, bold=True)
        self.status.pack(side="left", fill="x", expand=True)
        self.render()

    def start(self, mode):
        try:
            if mode == "lan":
                self.controller.host_lan()
            elif mode == "remote":
                self.controller.host_remote_async()
            else:
                self.controller.join(self.code.get().strip())
            self.code.set("")
            self.error = ""
        except Exception as exc:
            self.error = str(exc)
        self.render()

    def _submit(self):
        if self._issued_code:
            self.clipboard_clear()
            self.clipboard_append(self._issued_code)
            self.submit.configure(text=t("trade.copied"))
        else:
            self.start("join")

    def render(self, snap=None):
        available = self.controller is not None and self.app._multiplayer_initialized
        if not available:
            for button in (self.lan, self.remote, self.submit):
                _enable(button, False)
            problem = self.app.multiplayer_error or self.app.error
            self.status.configure(text=problem or t("common.loading"),
                                  fg=DANGER if problem else MUTED)
            return
        snap = snap or self.controller.snapshot()
        active = self.controller.is_active()
        if snap.code != self._issued_code:
            self._issued_code = snap.code
            self.code.set(snap.code)
            self.submit.configure(text=t("sync.copy" if snap.code else "sync.join"))
        self.entry.configure(state="readonly" if active else "normal")
        _enable(self.lan, not active)
        _enable(self.remote, not active, secondary=True)
        _enable(self.submit, bool(snap.code or (not active and self.code.get().strip())),
                secondary=not snap.code)
        if active and not snap.committed:
            self.cancel.pack(side="right")
        else:
            self.cancel.pack_forget()
        if snap.connected and active:
            self.lobby.pack_forget()
        elif not self.lobby.winfo_manager():
            self.lobby.pack(fill="x", before=self.status.master)
        status = "" if snap.status == "Idle" else t(snap.status)
        if snap.peer_name:
            status += "   ·   " + snap.peer_name
        if snap.committed:
            status = t("sync.done")
        error = self.error or snap.error
        self.status.configure(text=error or status, fg=DANGER if error else GOOD)


class MainWindow(tk.Toplevel):
    def __init__(self, master, app) -> None:
        super().__init__(master)
        self.app = app
        self._trade_sprite_requested = set()
        self._dex_view = "dex"
        self._dex_page = 0
        self._scope = ALL
        self._active_tab = 0
        self._trade_live_job = None
        self._trade_selected_ids = set()
        self._trade_connected_seen = False
        self._trade_error = ""
        self._item_feedback = {"bag": "", "shop": ""}
        self._compact = None

        self.title(t("app.title"))
        self.configure(bg=BG)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(625, sw - 30)}x{min(610, sh - 88)}")
        self.minsize(min(535, sw - 20), min(435, sh - 88))
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self._style()
        self.nav = tk.Frame(self, bg=NAV)
        self.nav.pack(fill="x", padx=9, pady=7)
        self.content = tk.Frame(self, bg=PANEL)
        self.content.pack(fill="both", expand=True)
        status = tk.Frame(self.content, bg=PANEL)
        status.pack(side="bottom", fill="x", padx=18, pady=(0, 9))
        tk.Frame(status, bg=EDGE, height=1).pack(fill="x", pady=(0, 7))
        self.refresh_button = _action(status, t("tray.refresh"), self._refresh, secondary=True)
        self.refresh_button.icon = glyph("header.refresh", ACCENT, 14)
        self.refresh_button.configure(image=self.refresh_button.icon, compound="left")
        self.refresh_button.pack(side="right")
        self.updated_label = tk.Label(status, bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.updated_label.pack(side="right", padx=9)
        self.wallet_label = tk.Label(status, bg=PANEL, fg=MUTED, font=(FONT, 9),
                                     text=t("home.wallet"), padx=0, bd=0)
        self.wallet_label.pack(side="left")
        self.balance = tk.Label(status, text="—", bg=PANEL, fg=FG, font=(FONT, 9))
        self.balance.pack(side="left")
        self.trainer_label = tk.Label(status, bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w")
        self.trainer_label.pack(side="left", fill="x", expand=True)
        self.release_notice = _action(self.content, "", self._open_updates, secondary=True)
        self.on_restart = None
        self.pages = tk.Frame(self.content, bg=PANEL)
        self.pages.pack(fill="both", expand=True)
        self.home, self.dex_tab, self.bag_tab, self.shop_tab, self.transfer_tab, \
            self.trade_tab, self.settings_tab = [tk.Frame(self.pages, bg=PANEL) for _ in range(7)]
        self._tabs = (
            (self.home, "tab.home"), (self.dex_tab, "tab.pokedex"),
            (self.bag_tab, "tab.bag"), (self.shop_tab, "tab.shop"),
            (self.trade_tab, "tab.trade"), (self.transfer_tab, "tab.transfer"),
            (self.settings_tab, "tab.settings"),
        )
        self._nav_buttons = []
        for index, (frame, key) in enumerate(self._tabs):
            button = ttk.Button(self.nav, command=lambda i=index: self._select_tab(i),
                                compound="top", cursor="hand2", takefocus=True)
            button.icons = (glyph(key, MUTED, 19), glyph(key, ACCENT, 19))
            self.nav.columnconfigure(index, weight=1)
            button.grid(row=0, column=index, sticky="ew", padx=1)
            self._nav_buttons.append(button)
            self.bind(f"<Control-Key-{index+1}>", lambda _e, i=index: self._focus_tab(i))
            button.bind("<Left>", lambda _e, i=index: self._focus_tab(i - 1))
            button.bind("<Right>", lambda _e, i=index: self._focus_tab(i + 1))
        self._nav_font = tkfont.Font(self, family=FONT, size=9)

        self._build_home()
        self._build_transfer()
        self._build_trade()
        self._build_settings()
        self._build_sync()
        self._select_tab(0)
        self.bind("<Configure>", self._resize_shell)
        self.bind("<Map>", self._resize_shell)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", self._wheel)
        self.bind("<Button-5>", self._wheel)
        self.bind("<FocusIn>", self._reveal_focus)
        self.bind("<F5>", lambda _: self._refresh())
        self.bind("<Control-Tab>", lambda _: self._cycle_tab(1))
        self.bind("<Control-Shift-Tab>", lambda _: self._cycle_tab(-1))
        self.withdraw()
        self._tick_countdown()
        self.after(500, self._poll_sync)
        self.after(500, self._poll_trade)

    def _refresh(self):
        self.updated_label.configure(text=t("common.loading"))
        self.app.request_refresh()

    def _resize_shell(self, event):
        if event.widget is not self:
            return
        if self._compact != (self.winfo_width() < self._nav_width):
            self._nav_labels()

    def _nav_labels(self):
        names = [t(key) for _, key in self._tabs]
        self._nav_width = 28 + sum(self._nav_font.measure(name) + 16 for name in names)
        self._compact = self.winfo_width() < self._nav_width
        for idx, (button, label) in enumerate(zip(self._nav_buttons, names)):
            selected = idx == self._active_tab
            icon = self._compact and not selected
            button.configure(text="" if icon else label,
                             image=button.icons[selected],
                             style=("Icon" if icon else "Rail")
                             + ("Active" if selected else "") + ".TButton")

    def _cycle_tab(self, step):
        return self._focus_tab(self._active_tab + step)

    def _focus_tab(self, index):
        destination = index % len(self._tabs)
        self._select_tab(destination)
        self._nav_buttons[destination].focus_set()
        return "break"

    def _select_tab(self, index):
        """Map one content panel so Tab can never focus hidden controls."""
        if not 0 <= index < len(self._tabs):
            return
        if self.cost_panel.winfo_manager():
            self.close_costs()
        self._active_tab = index
        frame, _ = self._tabs[index]
        self.page_title = self._nav_buttons[index]
        self._nav_labels()
        for other, _ in self._tabs:
            if other is frame:
                other.place(x=0, y=0, relwidth=1, relheight=1)
            else:
                other.place_forget()
        self.render([])

    # ---- save transfer / multiplayer --------------------------------

    def _build_transfer(self):
        wrap = self._page(self.transfer_tab)
        text_block(wrap, t("transfer.title"), color=FG, size=14, bold=True).pack(
            fill="x", pady=(6, 12))
        body = inset_group(wrap, padx=15, pady=14)
        text_block(body, t("transfer.help"), size=10).pack(fill="x")
        buttons = tk.Frame(body, bg=GROUP)
        buttons.pack(fill="x", pady=(14, 0))
        _action(buttons, t("transfer.export"), self._export_save).pack(side="left")
        _action(buttons, t("transfer.import"), self._import_save,
                secondary=True).pack(side="left", padx=8)
        text_block(wrap, t("transfer.privacy")).pack(fill="x", padx=5, pady=(12, 0))
        self.transfer_msg = text_block(wrap, color=GOOD, bold=True)
        self.transfer_msg.pack(fill="x", pady=12)

    def _can_transfer(self, *, importing=False):
        if not self.app._multiplayer_initialized:
            self.transfer_msg.configure(
                text=self.app.multiplayer_error or self.app.error or t("common.loading"), fg=DANGER)
            return False
        if importing and (self.app.trade.is_active() or self.app.sync.is_active()):
            self.transfer_msg.configure(text=t("transfer.busy"), fg=DANGER)
            return False
        return True

    def _export_save(self) -> None:
        if not self._can_transfer(importing=False):
            return
        store = self.app.multiplayer
        path = filedialog.asksaveasfilename(
            parent=self, title=t("transfer.export"),
            defaultextension=".ptbsave",
            initialfile="PokeTokenBar-Save.ptbsave",
            filetypes=(("PokeTokenBar portable save", "*.ptbsave"),
                       ("JSON", "*.json"), ("All files", "*.*")))
        if not path:
            return
        try:
            store.export_to(path, self.app.snapshot.lifetime_tokens,
                            self.app.config.pinned_species or None)
            self.transfer_msg.configure(text=t("transfer.exported", path=path), fg=GOOD)
        except Exception as exc:
            self.transfer_msg.configure(text=str(exc), fg=DANGER)

    def _import_save(self) -> None:
        if not self._can_transfer(importing=True):
            return
        store = self.app.multiplayer
        path = filedialog.askopenfilename(
            parent=self, title=t("transfer.import"),
            filetypes=(("PokeTokenBar saves", "*.ptbsave *.json"),
                       ("All files", "*.*")))
        if not path:
            return
        try:
            with open(path, "rb") as handle:
                plan = store.prepare_import(
                    handle.read(), self.app.snapshot.lifetime_tokens)
            p = plan.preview
            summary = t(
                "transfer.preview", platform=p["sourcePlatform"],
                device=p["sourceDevice"], pokemon=p["pokemonCount"],
                shiny=p["shinyCount"], current=p["currentPokemon"],
                tokens=compact(p["spendableTokens"]), trades=p["tradeCount"])
            if plan.notes:
                summary += "\n\n" + "\n".join("• " + note for note in plan.notes)
            if not messagebox.askyesno(t("transfer.confirm"), summary, parent=self):
                return
            # A trusted device may have connected while the native file
            # chooser or confirmation sheet was running its own event loop.
            if not self._can_transfer(importing=True):
                return
            self.app.sync.shutdown()
            service_warning = None
            try:
                store.apply_import(plan, self.app.snapshot.lifetime_tokens)
            finally:
                try:
                    self.app.sync.start_local_service()
                except OSError as exc:
                    # The save is already committed. A LAN error must not
                    # suggest that the user should repeat the import.
                    service_warning = str(exc)
            self.trainer_id.set(store.identity.trainer_id)
            self._clear_trade_draft()
            self.sync_panel.code.set("")
            self.app.request_refresh()
            self.render([])
            self.transfer_msg.configure(text=t("transfer.imported"), fg=GOOD)
            if service_warning:
                self.transfer_msg.configure(
                    text=t("transfer.imported") + "\n" + t("tab.sync") + " · " + service_warning,
                    fg=ACCENT)
        except Exception as exc:
            messagebox.showerror(t("transfer.failed"), str(exc), parent=self)
            self.transfer_msg.configure(text=str(exc), fg=DANGER)

    def _build_trade(self):
        self.trade_footer = tk.Frame(self.trade_tab, bg=PANEL)
        self.trade_page = self._page(self.trade_tab)
        wrap = self.trade_page
        self.trade_panel = TradePanel(wrap, self.app, self._cancel_trade)
        self.trade_panel.pack(fill="x")
        self.trade_wallet = text_block(wrap, color=FG)
        self.trade_editor = tk.Frame(wrap, bg=PANEL)
        self.trade_history = text_block(wrap)
        self.trade_history.pack(fill="x", pady=(8, 0))

        self.trade_selection = tk.Frame(self.trade_editor, bg=PANEL)
        self.trade_selection.pack(fill="x")
        columns = tk.Frame(self.trade_selection, bg=PANEL)
        columns.pack(fill="x")
        for idx in range(2):
            columns.columnconfigure(idx, weight=1, uniform="offers")
        left = tk.Frame(columns, bg=PANEL, padx=10, pady=10)
        right = tk.Frame(columns, bg=PANEL, padx=10, pady=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        for card, side, hint in ((left, "yours", "select_hint"), (right, "theirs", "live_hint")):
            text_block(card, t("trade." + side), color=FG, bold=True, size=11).pack(fill="x")
            text_block(card, t("trade." + hint), size=8).pack(fill="x", pady=(2, 4))
        self.trade_search = tk.StringVar()
        tk.Entry(left, textvariable=self.trade_search, bg=FIELD, fg=FG,
                 highlightthickness=1, highlightbackground=EDGE, highlightcolor=BLUE,
                 relief="flat", insertbackground=FG, font=(FONT, 9)).pack(fill="x", ipady=5)
        tk.Label(right, text=t("trade.live"), fg=GOOD, bg=FIELD,
                 font=(FONT, 9, "bold"), anchor="w", padx=7).pack(fill="x", ipady=4)
        owned_view = tk.Frame(left, bg=PANEL)
        peer_view = tk.Frame(right, bg=PANEL)
        for view in (owned_view, peer_view):
            view.pack(fill="both", expand=True)
        self.trade_owned = self._scrollable(owned_view, height=145)
        self.trade_peer = self._scrollable(peer_view, height=145)
        self.trade_selected_label = text_block(left, color=ACCENT, bold=True)
        self.trade_selected_label.pack(fill="x", pady=(4, 0))
        self.trade_peer_items = text_block(right, size=8)
        self.trade_peer_items.pack(fill="x", pady=(4, 0))

        items = tk.Frame(self.trade_selection, bg=PANEL, padx=10, pady=10)
        items.pack(fill="x", pady=9)
        self._trade_item_vars = {}
        self._trade_item_controls = {}
        for idx, key in enumerate(("rare_candy", "mint", "shiny_charm")):
            items.columnconfigure(idx, weight=1, uniform="items")
            card = tk.Frame(items, bg=PANEL)
            card.grid(row=0, column=idx, sticky="ew", padx=3)
            self._icon_label(card, key, 25, PANEL).pack(side="left", padx=(0, 4))
            value = tk.StringVar(value="0")
            control = tk.Spinbox(
                card, from_=0, to=0, textvariable=value, width=4,
                bg=FIELD, fg=FG, insertbackground=FG, relief="flat",
                font=(FONT, 10), buttonbackground=EDGE, disabledbackground=FIELD,
                disabledforeground=MUTED)
            control.pack(side="right", ipady=4)
            text_block(card, t(f"item.{key}"), color=FG, size=8, bold=True).pack(
                side="left", fill="x", expand=True)
            self._trade_item_vars[key] = value
            self._trade_item_controls[key] = control

        offer = tk.Frame(items, bg=PANEL)
        offer.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        tk.Label(offer, text=t("trade.tokens"), bg=PANEL, fg=FG,
                 font=(FONT, 9, "bold")).pack(side="left")
        self.trade_tokens = tk.StringVar(value="0")
        self.trade_amount = tk.Entry(offer, textvariable=self.trade_tokens, width=16,
                                     highlightthickness=1, highlightbackground=EDGE, highlightcolor=BLUE,
                                     bg=FIELD, fg=FG, insertbackground=FG, relief="flat",
                                     disabledforeground=MUTED, disabledbackground=FIELD)
        self.trade_amount.pack(side="left", padx=10, ipady=4)
        text_block(offer, t("trade.live_change"), size=8).pack(side="right", fill="x", expand=True)
        buttons = tk.Frame(self.trade_footer, bg=PANEL)
        buttons.pack(side="right")
        self.trade_feedback = text_block(self.trade_footer, color=DANGER, bold=True)
        self.trade_confirm_button = _action(buttons, t("trade.confirm"), self._confirm_trade, False)
        self.trade_lock_button = _action(buttons, t("trade.ready"), self._lock_trade)
        self.trade_unlock_button = _action(buttons, t("trade.edit"),
                                           self._unlock_trade, secondary=True)
        self.trade_feedback.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self.trade_final = text_block(self.trade_editor, color=FG, size=11, bold=True)
        self.trade_final.pack(fill="x", pady=(8, 0))
        summary = inset_group(self.trade_editor, pady=14, margin=(10, 0))
        self.trade_summaries = []
        self.trade_offer_states = []
        tk.Frame(summary, bg=EDGE, width=1).grid(row=0, column=1, sticky="ns")
        for idx, key in enumerate(("trade.you_give", "trade.you_receive")):
            summary.columnconfigure(idx * 2, weight=1, uniform="offers")
            card = tk.Frame(summary, bg=GROUP)
            card.grid(row=0, column=idx * 2, sticky="nsew", padx=(12, 4) if idx else (4, 12))
            text_block(card, t(key), color=GOOD if idx else ACCENT, size=12, bold=True).pack(fill="x")
            state = text_block(card)
            state.pack(side="bottom", fill="x", pady=(10, 0))
            label = text_block(card, color=FG, size=10)
            label.pack(fill="x", pady=(8, 0))
            self.trade_summaries.append(label)
            self.trade_offer_states.append(state)
        self._trade_owned_signature = self._trade_peer_signature = None
        self._trade_mon_cache = {}
        self.trade_tokens.trace_add("write", self._schedule_trade_offer)
        for value in self._trade_item_vars.values():
            value.trace_add("write", self._schedule_trade_offer)

    def _cancel_trade(self):
        if self._confirm_trade_exit():
            self.app.trade.cancel()
            self._clear_trade_draft()
            self._render_trade()

    def _clear_trade_draft(self):
        self._trade_selected_ids.clear()
        self.trade_search.set("")
        self.trade_panel.code.set("")
        self.trade_panel.error = ""
        self.trade_tokens.set("0")
        for value in self._trade_item_vars.values():
            value.set("0")
        if self._trade_live_job is not None:
            self.after_cancel(self._trade_live_job)
            self._trade_live_job = None
        self._trade_connected_seen = False
        self._trade_error = ""
        self._trade_mon_cache.clear()

    def _trade_needs_exit_confirmation(self):
        return bool(self.app.trade and self.app.trade.is_active()
                    and not self.app.trade.snapshot().committed)

    def _confirm_trade_exit(self):
        return not self._trade_needs_exit_confirmation() or messagebox.askyesno(
            t("trade.cancel_title"), t("trade.cancel_confirm"), parent=self)

    def _unlock_trade(self):
        try:
            self.app.trade.unlock_offer()
            self._trade_error = ""
        except Exception as exc:
            self._trade_error = str(exc)
        self._render_trade()

    def _schedule_trade_offer(self, *_args):
        if self._trade_live_job is not None:
            self.after_cancel(self._trade_live_job)
        self._trade_live_job = self.after(180, self._send_offer)

    def _send_offer(self, *, lock=False):
        if self._trade_live_job is not None:
            self.after_cancel(self._trade_live_job)
            self._trade_live_job = None
        try:
            snap = self.app.trade.snapshot()
            if not snap.connected or snap.status != "Connected" or snap.self_locked or snap.committed:
                return
            ids = sorted(self._trade_selected_ids)
            if set(ids) - self.app.multiplayer.owned_pokemon().keys():
                raise ValueError(t("trade.invalid_selection"))

            def quantity(var, maximum):
                raw = var.get().strip() or "0"
                if not raw.isdecimal() or len(raw) > 20 or int(raw) > maximum:
                    raise ValueError(t("trade.invalid_amount"))
                return int(raw)

            stock = self.app.multiplayer.tradeable_inventory()
            items = {
                "rareCandy": quantity(self._trade_item_vars["rare_candy"], stock.rare_candy),
                "mint": quantity(self._trade_item_vars["mint"], stock.mint),
                "shinyCharm": quantity(self._trade_item_vars["shiny_charm"], stock.shiny_charm),
            }
            tokens = quantity(self.trade_tokens, self.app.game.currency(
                self.app.snapshot.lifetime_tokens))
            if lock:
                # Validation and publishing the exact draft must both succeed.
                # Never fall through to locking an older or queued offer.
                if not (ids or tokens or any(items.values())):
                    raise ValueError(t("trade.empty_offer"))
                self.app.trade.lock_offer(ids, tokens, items)
            else:
                self.app.trade.queue_offer(ids, tokens, items)
            self._trade_error = ""
        except Exception as exc:
            self._trade_error = str(exc)
        self._render_trade()

    def _lock_trade(self):
        self._send_offer(lock=True)

    def _confirm_trade(self):
        try:
            self.app.trade.confirm()
            self._trade_error = ""
        except Exception as exc:
            self._trade_error = str(exc)
        self._render_trade()

    def _poll_trade(self):
        try:
            if self._tabs[self._active_tab][0] is self.trade_tab or self._trade_connected_seen:
                self._render_trade()
        finally:
            self.after(500, self._poll_trade)

    def _render_trade(self):
        if self.app.trade is None or not self.app._multiplayer_initialized:
            self.trade_panel.render()
            return
        snap = self.app.trade.snapshot()
        editing = snap.connected and snap.status == "Connected" and not snap.committed
        if editing and not self._trade_connected_seen:
            self._trade_connected_seen = True
            self.trade_wallet.pack(fill="x", pady=(2, 8), before=self.trade_history)
            self.trade_editor.pack(fill="x", before=self.trade_history)
            self.trade_footer.pack(side="bottom", fill="x", padx=20, pady=(0, 12),
                                   before=self.trade_page.viewport.master)
            self.trade_page.viewport.yview_moveto(0)
        elif not editing and self._trade_connected_seen:
            self._clear_trade_draft()
        self.trade_panel.render(snap)
        store = self.app.multiplayer
        wallet = store.game.currency(self.app.snapshot.lifetime_tokens)
        net = snap.peer_offer_tokens - snap.self_offer_tokens if editing else 0
        self.trade_wallet.configure(text=t("trade.wallet", balance=f"{wallet:,}",
                                          net=f"{net:+,}" if net else "0"))
        recent = sorted(store.trade_history, key=lambda r: r.committed_at_ms, reverse=True)[:3]
        history = "\n".join(t(
            "trade.history_row", name=r.remote_display_name or "Trainer",
            sent=len(r.pokemon_sent), received=len(r.pokemon_received),
            items_sent=self._trade_items_text(r.items_sent),
            items_received=self._trade_items_text(r.items_received),
            tokens_sent=f"{r.tokens_sent:,}", tokens_received=f"{r.tokens_received:,}") for r in recent)
        self.trade_history.configure(text=(t("trade.history") + "\n" + history)
                                     if history and not self.app.trade.is_active() else "")
        if not editing:
            self.trade_wallet.pack_forget()
            self.trade_editor.pack_forget()
            self.trade_footer.pack_forget()
            return

        all_owned = store.owned_pokemon()
        self._trade_mon_cache.update(all_owned)
        self._ensure_trade_sprites([*all_owned.values(), *snap.peer_collection])
        query = self.trade_search.get().strip().casefold()
        owned = [mon for mon in all_owned.values()
                 if not query or query in self._trade_mon_name(mon).casefold()]
        self._render_trade_owned_cards(owned, snap.self_locked)
        self._render_trade_peer_cards(snap.peer_collection, set(snap.peer_offer_pokemon))
        self.trade_selected_label.configure(text=t(
            "trade.selected", count=len(self._trade_selected_ids)))
        available = store.tradeable_inventory()
        for key, control in self._trade_item_controls.items():
            state = "normal" if snap.peer_supports_items and not snap.self_locked else "disabled"
            maximum = getattr(available, key)
            if int(float(control["to"])) != maximum or control["state"] != state:
                control.configure(to=maximum, state=state)
        self.trade_amount.configure(state="disabled" if snap.self_locked else "normal")
        self.trade_peer_items.configure(text=(
            t("trade.peer_items", items=self._trade_items_text(snap.peer_inventory))
            if snap.peer_supports_items else t("trade.items_unsupported")))

        def names(ids, index):
            return ", ".join(self._trade_mon_title(index[i]) + " · " + i[:8]
                             if i in index else i[:8] for i in ids) or "—"

        gives = names(snap.self_offer_pokemon, self._trade_mon_cache)
        receives = names(snap.peer_offer_pokemon, {mon.id: mon for mon in snap.peer_collection})
        for idx, (who, mons) in enumerate((("self", gives), ("peer", receives))):
            self.trade_summaries[idx].configure(text=t(
                "trade.offer_card", pokemon=mons,
                items=self._trade_items_text(getattr(snap, who + "_offer_items")),
                tokens=f"{getattr(snap, who + '_offer_tokens'):,}"))
            confirmed = getattr(snap, who + "_confirmed")
            locked = getattr(snap, who + "_locked")
            stage = "confirmed" if confirmed else "locked" if locked else "editing"
            self.trade_offer_states[idx].configure(
                text=t("trade.offer_" + stage), fg=GOOD if confirmed else MUTED)
        both_locked = snap.self_locked and snap.peer_locked
        if both_locked and self.trade_selection.winfo_manager():
            self.trade_selection.pack_forget()
            self.trade_page.viewport.yview_moveto(0)
        elif not both_locked and not self.trade_selection.winfo_manager():
            self.trade_selection.pack(fill="x", before=self.trade_final)
            self.trade_page.viewport.yview_moveto(0)
        self.trade_final.configure(text=t("trade.review") if both_locked else "")
        # Keep the confirmation action out of the editor until both offers are fixed.
        for button, visible in (
                (self.trade_lock_button, not snap.self_locked),
                (self.trade_confirm_button, both_locked and not snap.self_confirmed),
                (self.trade_unlock_button, snap.self_locked and not snap.self_confirmed)):
            if visible:
                button.pack(side="right", padx=(6, 0))
            else:
                button.pack_forget()
        has_offer = bool(self._trade_selected_ids or any(
            v.get().strip().lstrip("0") for v in [self.trade_tokens, *self._trade_item_vars.values()]))
        _enable(self.trade_lock_button, has_offer and not snap.self_locked)
        _enable(self.trade_confirm_button, both_locked and not snap.self_confirmed, color=GOOD)
        if snap.self_confirmed:
            tip = t("trade.confirm_wait")
        elif snap.self_locked:
            tip = "" if both_locked else t("trade.ready_wait")
        else:
            tip = t("trade.final_waiting" if has_offer else "trade.empty_offer")
        error = self._trade_error or snap.error
        self.trade_feedback.configure(text=error or tip, fg=DANGER if error else MUTED)

    def _render_trade_owned_cards(self, owned, locked: bool) -> None:
        signature = (
            tuple((mon.id, self._trade_mon_name(mon)) for mon in owned),
            locked, self.app.sprite_revision, self.trade_search.get())
        if signature == self._trade_owned_signature:
            return
        self._trade_owned_signature = signature
        self._clear(self.trade_owned)
        if not owned:
            key = "trade.none" if self.trade_search.get() else "trade.empty"
            text_block(self.trade_owned, t(key)).pack(fill="x", padx=8, pady=8)
            return
        for mon in owned:
            card = tk.Frame(self.trade_owned, bg=NAV, padx=5, pady=4)
            card.pack(fill="x", padx=3, pady=2)
            self._sprite_label(
                card, mon.current_species_id, mon.shiny, 46, NAV,
                cached_only=True).pack(
                    side="left", padx=(0, 6))
            selected = tk.BooleanVar(value=mon.id in self._trade_selected_ids)
            control = tk.Checkbutton(
                card, text=self._trade_mon_name(mon), variable=selected,
                command=lambda identifier=mon.id, value=selected:
                    self._set_trade_selected(identifier, value.get()),
                state="disabled" if locked else "normal",
                bg=NAV, fg=FG, selectcolor=NAV,
                activebackground=NAV, activeforeground=FG,
                disabledforeground=MUTED, anchor="w", justify="left",
                wraplength=245, highlightthickness=0, bd=0,
                font=(FONT, 8), padx=2, pady=2,
            )
            control.pack(side="left", fill="x", expand=True)
            control.bind("<Configure>", lambda event, w=control:
                         w.configure(wraplength=max(50, event.width - 30)))

    def _render_trade_peer_cards(self, peer_collection, selected_ids=None) -> None:
        selected_ids = set(selected_ids or ())
        signature = (tuple(mon.id for mon in peer_collection),
                     tuple(sorted(selected_ids)), self.app.sprite_revision)
        if signature == self._trade_peer_signature:
            return
        self._trade_peer_signature = signature
        self._clear(self.trade_peer)
        if not peer_collection:
            text_block(self.trade_peer, t("trade.peer_empty")).pack(fill="x", padx=8, pady=8)
            return
        for mon in peer_collection:
            selected = mon.id in selected_ids
            card_bg = ACTIVE if selected else NAV
            card = tk.Frame(self.trade_peer, bg=card_bg, padx=5, pady=4,
                            highlightthickness=1 if selected else 0,
                            highlightbackground=GOOD)
            card.pack(fill="x", padx=3, pady=2)
            self._sprite_label(
                card, mon.current_species_id, mon.shiny, 46, card_bg,
                cached_only=True).pack(
                    side="left", padx=(0, 6))
            text = self._trade_mon_name(mon)
            if selected:
                text = t("trade.selected_live") + "\n" + text
            text_block(card, text, color=GOOD if selected else FG, size=8).pack(
                side="left", fill="x", expand=True)

    def _set_trade_selected(self, identifier: str, selected: bool) -> None:
        if selected:
            self._trade_selected_ids.add(identifier)
        else:
            self._trade_selected_ids.discard(identifier)
        self._schedule_trade_offer()

    def _ensure_trade_sprites(self, pokemon) -> None:
        wanted = {(mon.current_species_id, bool(mon.shiny)) for mon in pokemon}
        missing = wanted - self._trade_sprite_requested
        if not missing:
            return
        self._trade_sprite_requested.update(missing)

        self.app.prefetch_sprites(sorted(missing))

    def _trade_mon_title(self, mon) -> str:
        species = self.app.dex.species.get(mon.current_species_id)
        name = species.name(self.app.config.language) if species else f"#{mon.current_species_id}"
        return name + (" ✨" if mon.shiny else "")

    def _trade_mon_name(self, mon) -> str:
        name = self._trade_mon_title(mon)
        final = self.app.dex.species.get(mon.final_species_id)
        final_name = final.name(self.app.config.language) if final else f"#{mon.final_species_id}"
        trainer = (mon.original_trainer_id or "—")[:8]
        return (f"{name} · "
                f"{tr_nature(mon.nature or '—')} · {tr_rarity(mon.rarity)} · "
                f"→ {final_name} · OT {trainer} · ID {mon.id[:8]}")

    @staticmethod
    def _trade_items_text(inventory) -> str:
        parts = [f"{getattr(inventory, key)} × {t('item.' + key)}"
                 for key in ("rare_candy", "mint", "shiny_charm") if getattr(inventory, key)]
        return ", ".join(parts) or t("trade.no_items")

    def _build_sync(self) -> None:
        wrap = self._page(self.settings_sync)
        self.sync_panel = SyncPanel(wrap, self.app, self._cancel_sync)
        self.sync_panel.pack(fill="x")
        text_block(wrap, t("sync.steps"), color=ACCENT, bold=True).pack(fill="x", pady=(2, 10))
        preview = tk.Frame(wrap, bg=PANEL, padx=12, pady=12)
        preview.pack(fill="x")
        self.sync_preview = text_block(preview, t("sync.waiting"), color=FG)
        self.sync_preview.pack(fill="x")
        self.sync_approve_button = _action(
            preview, t("sync.approve"), self._approve_sync, False)
        self.sync_approve_button.pack(anchor="e", pady=(8, 0))
        self.sync_approval_hint = text_block(preview, t("sync.approve_hint"), size=8)
        self.sync_approval_hint.pack(fill="x", pady=(4, 0))

        self.sync_profile = text_block(wrap, color=FG, bold=True)
        self.sync_profile.pack(fill="x", pady=(16, 5))
        table = tk.Frame(wrap, bg=PANEL)
        table.pack(fill="x")
        self.sync_devices = ttk.Treeview(table, columns=("platform", "trust"),
                                         show="tree headings", height=3, selectmode="browse")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.sync_devices.yview)
        scroll.pack(side="right", fill="y")
        self.sync_devices.configure(yscrollcommand=scroll.set)
        for key, title, size in (("#0", "device", 200), ("platform", "platform", 90),
                                  ("trust", "trust", 125)):
            self.sync_devices.heading(key, text=t("sync." + title))
            self.sync_devices.column(key, width=size)
        self.sync_devices.pack(fill="x")
        self._device_signature = None
        actions = tk.Frame(wrap, bg=PANEL)
        actions.pack(fill="x", pady=8)
        self.sync_revoke = _action(actions, t("sync.revoke"), self._revoke_sync_device, False)
        self.sync_revoke.pack(side="left")
        self.sync_rename = _action(actions, t("sync.rename"), self._rename_sync_device, False)
        self.sync_rename.pack(side="left", padx=8)
        self.sync_selected_button = _action(
            actions, t("sync.sync_selected"), self._sync_selected_device, False)
        self.sync_selected_button.pack(side="right")

    def _cancel_sync(self):
        self.app.sync.close()
        self.sync_panel.error = ""
        self.sync_panel.code.set("")
        self._render_sync()

    def _approve_sync(self) -> None:
        try:
            snap = self.app.sync.snapshot()
            preview = snap.preview
            if preview is not None and not preview.is_trivial:
                choice = messagebox.askyesnocancel(
                    t("sync.conflict_title"), t("sync.conflict_choice"), parent=self)
                if choice is None:
                    return
                if choice is False:
                    self._cancel_sync()
                    return
            self.app.sync.approve()
        except Exception as exc:
            self.sync_panel.error = str(exc)

    def _revoke_sync_device(self) -> None:
        selected = self.sync_devices.selection()
        if not selected:
            return
        device_id = selected[0]
        if device_id == self.app.multiplayer.identity.device_id:
            return
        if messagebox.askyesno(t("sync.revoke"), t("sync.revoke_confirm"), parent=self):
            self.app.multiplayer.revoke(device_id)

    def _rename_sync_device(self) -> None:
        selected = self.sync_devices.selection()
        if not selected:
            return
        device_id = selected[0]
        if device_id == self.app.multiplayer.identity.device_id:
            return
        current = self.sync_devices.item(device_id, "text")
        value = simpledialog.askstring(
            t("sync.rename"), t("sync.rename_prompt"),
            initialvalue=current, parent=self)
        if value is not None:
            self.app.multiplayer.rename_peer(device_id, value)

    def _sync_selected_device(self) -> None:
        selected = self.sync_devices.selection()
        if not selected:
            return
        try:
            self.app.sync.sync_trusted(selected[0])
            self.sync_panel.error = ""
        except Exception as exc:
            self.sync_panel.error = str(exc)

    def _poll_sync(self):
        try:
            self._render_sync()
        finally:
            self.after(500, self._poll_sync)

    def _render_sync(self):
        if self.app.sync is None or not self.app._multiplayer_initialized:
            self.sync_panel.render()
            return
        snap = self.app.sync.snapshot()
        active = self.app.sync.is_active()
        marker = "  ✓" if snap.committed else ("  ●" if active else "")
        self.settings_sync_button.configure(text=t("tab.sync") + marker)
        if not self.settings_sync.winfo_ismapped():
            return
        self.sync_panel.render(snap)
        _enable(self.sync_approve_button, snap.awaiting_approval and snap.connected)
        if snap.committed:
            approval = t("sync.done")
        elif snap.self_approved and not snap.peer_approved and active:
            approval = t("sync.wait_peer", name=snap.peer_name)
        elif snap.peer_approved and snap.awaiting_approval:
            approval = t("sync.peer_ready", name=snap.peer_name)
        else:
            approval = t("sync.approve_hint")
        self.sync_approval_hint.configure(text=approval, fg=GOOD if snap.committed else MUTED)
        identity = self.app.multiplayer.identity
        self.sync_profile.configure(text=t("sync.profile", profile=identity.profile_id[:8],
                                           device=self.app.multiplayer.display_name))
        selection = self.sync_devices.selection()
        selected = selection[0] if selection else None
        reachable = {peer.device_id for peer in self.app.sync.trusted_visible()}
        devices = sorted(self.app.multiplayer.device_records(),
                         key=lambda item: item.display_name.casefold())
        signature = tuple((d.device_id, d.display_name, d.platform, d.revoked,
                           d.trusted_local, d.device_id in reachable) for d in devices)
        if signature != self._device_signature:
            self._device_signature = signature
            self.sync_devices.delete(*self.sync_devices.get_children())
            for device in devices:
                if device.revoked:
                    trust = "revoked"
                elif device.trusted_local:
                    trust = "reachable" if device.device_id in reachable else "trusted"
                else:
                    trust = "known"
                self.sync_devices.insert("", "end", iid=device.device_id,
                                         text=device.display_name,
                                         values=(device.platform, t("sync." + trust)))
                if device.device_id == selected:
                    self.sync_devices.selection_set(selected)
        peer = next((d for d in devices if d.device_id == selected), None)
        editable = peer is not None and selected != identity.device_id and not active
        _enable(self.sync_revoke, editable and not peer.revoked, secondary=True)
        _enable(self.sync_rename, editable, secondary=True)
        _enable(self.sync_selected_button, editable and selected in reachable)
        p = snap.preview
        if p is not None and (active or snap.committed):
            notes = "\n".join("• " + str(getattr(n, "message", n)) for n in p.notes)
            self.sync_preview.configure(text=t(
                "sync.preview", incoming=p.incoming_event_count, outgoing=p.outgoing_event_count,
                progress=f"{p.progression_gained:,}", gained=p.pokemon_gained,
                removed=p.pokemon_removed, trades=p.trades_gained, currency=f"{p.currency_delta:,}",
                recovery=f"{p.recovery_xp:,}", notes=notes or "—"))
        else:
            self.sync_preview.configure(text=t("sync.waiting"))

    def _style(self) -> None:
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        button_theme(self._root(), st)
        st.configure("Vertical.TScrollbar", background=EDGE, bordercolor=PANEL,
                     troughcolor=PANEL, arrowcolor=MUTED, width=13, arrowsize=12)
        st.map("Vertical.TScrollbar", background=[("active", MUTED)])
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                     foreground=FG, borderwidth=0, rowheight=27, font=(FONT, 9))
        st.map("Treeview", background=[("selected", ACTIVE)],
               foreground=[("selected", FG)])
        st.configure("Treeview.Heading", foreground=FG, background=EDGE,
                     relief="flat", font=(FONT, 9, "bold"))
        st.map("Treeview.Heading", background=[("active", NAV)])

    def _page(self, parent):
        frame = tk.Frame(parent, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=18, pady=13)
        return self._scrollable(frame)

    # ---- home ------------------------------------------------------

    def open_costs(self):
        self.overview.pack_forget()
        self.cost_panel.pack(fill="both", expand=True)
        self.cost_panel.render()
        self.cost_panel.buttons[self.cost_panel.period].focus_set()

    def close_costs(self):
        self.cost_panel.pack_forget()
        self.overview.pack(fill="both", expand=True)
        self.info_button.focus_set()

    def _build_home(self):
        self.cost_panel = CostPanel(self)
        self.overview = tk.Frame(self.home, bg=PANEL)
        self.overview.pack(fill="both", expand=True)
        wrap = self._page(self.overview)
        companion = tk.Frame(wrap, bg=PANEL)
        companion.pack(fill="x")
        self.companion_meter = ProgressRing(companion)
        self.companion_meter.pack(side="left", padx=(0, 15))
        self.sprite = SpriteView(self.companion_meter, self.app, size=54)
        self.sprite.place(relx=.5, rely=.5, anchor="center")
        description = tk.Frame(companion, bg=PANEL)
        description.pack(side="left", fill="x", expand=True)
        self.companion_name = text_block(description, color=FG, size=15, bold=True)
        self.companion_name.pack(fill="x")
        detail = tk.Frame(description, bg=PANEL)
        detail.pack(fill="x", pady=(3, 5))
        self.percent = tk.Label(detail, bg=PANEL, fg=ACCENT, font=(FONT, 10, "bold"), bd=0, padx=0)
        self.percent.pack(side="right")
        self.companion_detail = text_block(detail, size=10)
        self.companion_detail.pack(side="left", fill="x", expand=True)
        self.progress = text_block(description, color=FG, size=10)
        self.progress.pack(fill="x")
        self.line = text_block(wrap, size=9)
        self.event_lbl = text_block(wrap, color=GOOD)

        self.usage = tk.Frame(wrap, bg=PANEL)
        self.usage.pack(fill="x", pady=(12, 0))
        overview = inset_group(self.usage)
        tabs = tk.Frame(overview, bg=GROUP)
        tabs.pack(fill="x")
        self.scope_row = tk.Frame(tabs, bg=GROUP)
        self.scope_row.pack(side="right")
        text_block(tabs, t("home.today_tokens"), color=FG, size=10, bold=True).pack(
            side="left", fill="x", expand=True)
        self._scope_signature = None
        total = tk.Frame(overview, bg=GROUP)
        total.pack(fill="x", pady=(1, 7))
        self.today = tk.Label(total, text="—", font=(FONT, 25, "bold"), fg=FG, bg=GROUP,
                              bd=0, padx=0)
        self.today.pack(side="left")
        box = tk.Frame(total, bg=GROUP)
        box.pack(side="right")
        self.info_button = ttk.Button(box, text=t("cost.title") + " ", style="GroupScope.TButton",
                                      cursor="hand2", command=self.open_costs, compound="right")
        self.info_button.icon = glyph("header.info", ACCENT, 16)
        self.info_button.configure(image=self.info_button.icon)
        self.info_button.pack(anchor="e")
        self.today_cost = tk.Label(box, text="", font=(FONT, 15, "bold"), fg=FG, bg=GROUP,
                                   bd=0, padx=0)
        self.today_cost.pack(anchor="e")
        self.today_cost.configure(cursor="hand2")
        self.today_cost.bind("<Button-1>", lambda _: self.open_costs())
        tk.Frame(overview, height=1, bg=EDGE).pack(fill="x", pady=(1, 5))
        summary = tk.Frame(overview, bg=GROUP)
        summary.pack(fill="x", pady=(3, 0))
        self.figures = []
        for i, key in enumerate(("meter.week", "home.month", "home.lifetime")):
            summary.columnconfigure(i, weight=1, uniform="stats")
            metric = tk.Frame(summary, bg=GROUP)
            metric.grid(row=0, column=i, sticky="nsew", padx=(0, 8))
            caption = text_block(metric, t(key))
            caption.pack(fill="x")
            number = tk.Label(metric, bg=GROUP, fg=FG, text="—", font=(FONT, 11, "bold"),
                              bd=0, padx=0)
            number.pack(side="left", pady=(2, 0))
            cost = tk.Label(metric, bg=GROUP, fg=MUTED, text="", font=(FONT, 9), bd=0, padx=0)
            cost.pack(side="left", padx=(6, 0), pady=(4, 0))
            self.figures.append((caption, number, cost))

        self.chart = DailyChart(wrap)
        self.chart.pack(fill="x", pady=(5, 6))
        tk.Frame(wrap, height=1, bg=EDGE).pack(fill="x", pady=(4, 12))
        limits = tk.Frame(wrap, bg=PANEL)
        limits.pack(fill="x", pady=(0, 7))
        self.meter_note = tk.Label(limits, bg=PANEL, fg=FG, font=(FONT, 10, "bold"),
                                   bd=0, padx=0)
        self.meter_note.pack(side="left")
        self.burn_lbl = text_block(limits)
        self.burn_lbl.configure(anchor="e", justify="right")
        self.burn_lbl.pack(side="right", fill="x", expand=True, padx=(10, 0))
        row1, self.block_bar, self.block_val, _ = _meter(wrap, t("meter.block"))
        row1.pack(fill="x", pady=(2, 10))
        row2, self.week_bar, self.week_val, self.week_cap = _meter(wrap, t("meter.week"))
        row2.pack(fill="x")
        self.cost_note = text_block(wrap, t("home.cost_note"))

    # ---- settings --------------------------------------------------

    def _open_updates(self):
        self._select_tab(6)
        self._select_settings_section("general")
        self.update_idletasks()
        self.update_button.focus_set()
        self._general_viewport.yview_moveto(0)

    def _update_action(self):
        updater = self.app.updater
        if updater.busy:
            return
        if updater.state == "source":
            webbrowser.open(RELEASES + "/latest")
        elif updater.state == "ready":
            if any(controller and controller.is_active() for controller in (self.app.trade, self.app.sync)):
                self.update_status.configure(text=t("update.busy"), fg=DANGER)
                return
            if self.on_restart and updater.install():
                self.on_restart()
            else:
                self._render_update()
        else:
            method = updater.prepare if updater.state in {"available", "failed"} else updater.check
            _enable(self.update_button, False, secondary=True)
            threading.Thread(target=method, name="poke-update", daemon=True).start()

    def _render_update(self):
        updater = self.app.updater
        version = updater.release.version if updater.release else ""
        label = {"available": "download", "failed": "download", "source": "open",
                 "ready": "install"}.get(updater.state, "check")
        self.update_button.configure(text=t("update." + label))
        _enable(self.update_button, not updater.busy, secondary=label == "check")
        self.update_status.configure(text=t("update." + updater.state, version=version),
                                     fg=DANGER if updater.state in {"error", "failed"} else MUTED)
        if version and self.app.config.check_updates and self._active_tab == 0:
            self.release_notice.configure(text=t("update.available", version=version))
            if not self.release_notice.winfo_manager():
                self.release_notice.pack(fill="x", before=self.pages, padx=18, pady=(8, 0))
        else:
            self.release_notice.pack_forget()

    def _build_settings(self) -> None:
        cfg = self.app.config
        section_bar = tk.Frame(self.settings_tab, bg=PANEL)
        section_bar.pack(fill="x", padx=16, pady=(14, 0))
        self.settings_general_button = _action(
            section_bar, t("tab.settings"), lambda: self._select_settings_section("general"))
        self.settings_general_button.pack(side="left")
        self.settings_sync_button = _action(
            section_bar, t("tab.sync"), lambda: self._select_settings_section("sync"))
        self.settings_sync_button.pack(side="left", padx=(6, 0))
        self.settings_credits_button = _action(
            section_bar, t("set.credits"), lambda: self._select_settings_section("credits"))
        self.settings_credits_button.pack(side="left", padx=(6, 0))

        self.settings_body = tk.Frame(self.settings_tab, bg=PANEL)
        self.settings_body.pack(fill="both", expand=True)
        self.settings_general = tk.Frame(self.settings_body, bg=PANEL)
        self.settings_sync = tk.Frame(self.settings_body, bg=PANEL)
        self.settings_credits = tk.Frame(self.settings_body, bg=PANEL)
        self._build_credits()
        footer = tk.Frame(self.settings_general, bg=PANEL)
        footer.pack(side="bottom", fill="x", padx=20, pady=(0, 14))
        _action(footer, t("set.save"), self._save_settings).pack(side="right")
        self.settings_msg = text_block(footer, color=GOOD)
        self.settings_msg.pack(side="left", fill="x", expand=True, padx=(0, 10))
        wrap = self._page(self.settings_general)
        self._general_viewport = wrap.viewport

        self.vars = {
            "refresh_minutes": tk.StringVar(value=str(cfg.refresh_minutes)),
            "block_limit_tokens": tk.StringVar(value=str(cfg.block_limit_tokens)),
            "weekly_limit_tokens": tk.StringVar(value=str(cfg.weekly_limit_tokens)),
            "block_anchor": tk.StringVar(value=cfg.block_anchor),
            "week_anchor": tk.StringVar(value=cfg.week_anchor),
            "language": tk.StringVar(value=cfg.language),
            "animate_tray": tk.BooleanVar(value=cfg.animate_tray),
            "show_cost": tk.BooleanVar(value=cfg.show_cost),
            "check_updates": tk.BooleanVar(value=cfg.check_updates),
            "show_percent": tk.BooleanVar(value=cfg.show_percent),
            "floating_pet": tk.BooleanVar(value=cfg.floating_pet),
            "pet_size": tk.StringVar(value=str(cfg.pet_size)),
            "trainer_name": tk.StringVar(value=cfg.trainer_name),
            "auto_local_sync": tk.BooleanVar(value=cfg.auto_local_sync),
        }

        self._field_widgets: dict[str, tk.Entry] = {}

        def heading(key):
            if key != "set.language":
                tk.Frame(wrap, height=1, bg=EDGE).pack(fill="x", pady=(12, 8))
            text_block(wrap, t(key), color=FG, size=11, bold=True).pack(fill="x", pady=(0, 4))

        def field(label, key, hint=""):
            row = tk.Frame(wrap, bg=PANEL)
            row.pack(fill="x", pady=(5, 0))
            entry = tk.Entry(row, textvariable=self.vars[key], bg=FIELD, fg=FG,
                             insertbackground=FG, relief="flat", font=(FONT, 10),
                             width=23, highlightthickness=1,
                             highlightcolor=BLUE, highlightbackground=EDGE)
            entry.pack(side="right", ipady=4)
            text_block(row, t(label), color=FG).pack(side="left", fill="x", expand=True,
                                                      padx=(0, 12))
            self._field_widgets[key] = entry
            if hint:
                text_block(wrap, t(hint), size=8).pack(fill="x", pady=(3, 0))

        update_box = inset_group(wrap, margin=6)
        top = tk.Frame(update_box, bg=GROUP)
        top.pack(fill="x")
        self.update_button = _action(top, t("update.check"), self._update_action, secondary=True)
        self.update_button.pack(side="right")
        text_block(top, t("update.title") + "  ·  v" + __version__, color=FG, size=11, bold=True).pack(
            side="left", fill="x", expand=True)
        self.update_status = text_block(update_box, "GitHub Releases")
        self.update_status.pack(fill="x", pady=(3, 5))
        tk.Checkbutton(update_box, text=t("update.auto"), variable=self.vars["check_updates"],
                       bg=GROUP, fg=FG, activebackground=GROUP, activeforeground=FG,
                       selectcolor=GROUP, font=(FONT, 9), bd=0, highlightthickness=0).pack(anchor="w")
        heading("set.language")
        langs = tk.Frame(wrap, bg=PANEL)
        langs.pack(fill="x")
        for value, text in (("en", "English"), ("es", "Español"), ("ko", "한국어")):
            tk.Radiobutton(langs, text=text, value=value, variable=self.vars["language"],
                           bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL,
                           activeforeground=FG, font=(FONT, 9), highlightthickness=0, bd=0
                           ).pack(side="left", padx=(0, 12))

        field("set.trainer", "trainer_name")
        text_block(wrap, t("set.trainer_id"), color=FG).pack(fill="x", pady=(10, 2))
        identity = tk.Frame(wrap, bg=PANEL)
        identity.pack(fill="x")
        self.trainer_id = tk.StringVar(value=self.app.multiplayer.identity.trainer_id
                                       if self.app.multiplayer is not None else "—")
        _action(identity, t("set.copy_id"), lambda: self._copy_value(self.trainer_id.get()),
                secondary=True).pack(side="right", padx=(6, 0))
        tk.Entry(identity, readonlybackground=PANEL, highlightthickness=0, fg=MUTED,
                 relief="flat", state="readonly",
                 textvariable=self.trainer_id, font=(MONO, 9)).pack(
                     side="left", fill="x", expand=True, ipady=5)
        text_block(wrap, t("set.trainer_id_hint"), size=8).pack(fill="x", pady=(2, 0))
        heading("home.limits")
        field("set.refresh", "refresh_minutes")
        field("set.block", "block_limit_tokens", "set.block.hint")
        field("set.anchor", "block_anchor", "set.anchor.hint")
        field("set.week", "weekly_limit_tokens")
        field("set.weekreset", "week_anchor", "set.weekreset.hint")
        heading("set.appearance")
        field("set.petsize", "pet_size")
        for key, label in (
            ("floating_pet", "set.pet"), ("auto_local_sync", "sync.auto"),
            ("show_cost", "set.show_cost"), ("show_percent", "set.show_percent"),
            ("animate_tray", "set.animate"),
        ):
            if self.tk.call("tk", "windowingsystem") != "win32" and key in (
                    "show_cost", "show_percent", "animate_tray"):
                continue
            tk.Checkbutton(
                wrap, text=t(label), variable=self.vars[key], bg=PANEL, fg=FG,
                selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
                anchor="w", font=(FONT, 9), highlightthickness=0, bd=0,
            ).pack(fill="x", pady=(8, 0))
        text_block(wrap, t("set.datadir"), color=FG, bold=True).pack(fill="x", pady=(14, 3))
        path_box = tk.Entry(wrap, fg=MUTED, relief="flat", font=(MONO, 9), highlightthickness=0)
        path_box.insert(0, str(self.app.dir))
        path_box.configure(state="readonly", readonlybackground=PANEL)
        path_box.pack(fill="x", ipady=4)
        self._last_floating_pet = cfg.floating_pet
        self._select_settings_section("general")

    def _build_credits(self):
        wrap = self._page(self.settings_credits)
        text_block(wrap, "PokeTokenBar Multiplayer", size=15, color=FG, bold=True).pack(
            fill="x", pady=(8, 15))
        body = inset_group(wrap, padx=14, pady=14)
        projects = (
            ("set.edition", "Capoeira do code", "Capoeira-do-code/PokeTokenBar-Multiplayer"),
            ("set.original", "PokeTokenBar · chattymin", "chattymin/PokeTokenBar"),
            ("set.windows_port", "PokeTokenBar for Windows · NMHK-134711",
             "NMHK-134711/PokeTokenBar-for-Windows"),
        )
        self.credit_links = []
        for index, (role, author, slug) in enumerate(projects):
            if index:
                tk.Frame(body, bg=EDGE, height=1).pack(fill="x", pady=12)
            row = tk.Frame(body, bg=GROUP)
            row.pack(fill="x")
            link = _action(row, "GitHub ↗", lambda repo=slug: webbrowser.open(
                "https://github.com/" + repo), secondary=True)
            link.pack(side="right", padx=(10, 0))
            self.credit_links.append(link)
            text_block(row, t(role)).pack(fill="x")
            text_block(row, author, size=11, color=FG, bold=True).pack(fill="x", pady=(3, 0))

    def _select_settings_section(self, section: str) -> None:
        for key, frame, button in (
                ("general", self.settings_general, self.settings_general_button),
                ("sync", self.settings_sync, self.settings_sync_button),
                ("credits", self.settings_credits, self.settings_credits_button)):
            if key == section:
                frame.place(x=0, y=0, relwidth=1, relheight=1)
            else:
                frame.place_forget()
            button.configure(style="ScopeActive.TButton" if key == section else "Scope.TButton")
        if section == "sync":
            self.after_idle(self._render_sync)

    def _save_settings(self) -> None:
        """Validate every field, apply what is valid, and prove the write landed.

        The previous version assigned the four numeric fields first and only then
        validated the two anchors, returning early on a bad one. That left the
        numbers applied in memory but never written — so the runtime and the file
        disagreed and the edit vanished at the next restart — and it discarded
        every other valid change on the form along with the bad field.

        Now the whole form is validated up front, offending fields are marked
        individually, and the rest is still saved.
        """
        raw = {key: var.get() for key, var in self.vars.items()}
        clean, errors = validate_settings(raw, parse_anchor, parse_week_anchor)

        self._mark_invalid_fields(errors)

        if not clean:
            self._settings_error("; ".join(errors.values()) or t("set.numbers"))
            return

        try:
            # Read-modify-write under the store's lock, so a tray-thread toggle
            # of the floating pet cannot be lost to this save (or vice versa).
            def apply(cfg):
                for field, value in clean.items():
                    setattr(cfg, field, value)

            updated = self.app.config_store.update(apply)
        except ConfigWriteFailed as exc:
            # Never report success over a failed write.
            self._settings_error(t("set.writefail", err=str(exc)))
            return

        # Only touch the running app once the bytes are known to be on disk.
        self.app.config = updated
        if self.app.multiplayer is not None:
            try:
                self.app.multiplayer.rename_this_device(updated.trainer_name)
            except OSError as exc:
                errors[t("set.trainer")] = str(exc)
        if lang() != updated.language:
            set_lang(updated.language)
            self._retitle()
            for key in errors.keys() & raw.keys():
                self.vars[key].set(raw[key])
            self._mark_invalid_fields(errors)
        self.app.request_refresh()
        self.event_generate("<<SettingsChanged>>")

        if errors:
            self._settings_error(t("set.partial", fields=", ".join(sorted(errors))))
        else:
            self.settings_msg.configure(text=t("set.saved"), fg=GOOD)

    def _mark_invalid_fields(self, errors: dict) -> None:
        """Tint the entries that failed, so "which field?" is not a guessing game."""
        for key, widget in getattr(self, "_field_widgets", {}).items():
            try:
                widget.configure(bg=INVALID if key in errors else FIELD)
            except tk.TclError:
                pass

    def _settings_error(self, message: str) -> None:
        self.settings_msg.configure(text=message, fg=DANGER)

    def _copy_value(self, value: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(value)

    def _retitle(self) -> None:
        """Rebuild translated surfaces without changing active sessions or drafts."""
        self.title(t("app.title"))
        self.wallet_label.configure(text=t("home.wallet"))
        trade_code, sync_code = self.trade_panel.code.get(), self.sync_panel.code.get()
        network = self.trade_panel.network.get()
        search, amount = self.trade_search.get(), self.trade_tokens.get()
        items = {k: var.get() for k, var in self._trade_item_vars.items()}
        had_pending_offer = self._trade_live_job is not None
        for frame, _ in self._tabs:
            self._clear(frame)
        self._trade_connected_seen = False
        self._item_feedback = {"bag": "", "shop": ""}
        self._build_home()
        self._build_transfer()
        self._build_trade()
        self._build_settings()
        self._build_sync()
        self.trade_panel.network.set(network)
        self.trade_panel.code.set(trade_code)
        self.sync_panel.code.set(sync_code)
        self.trade_search.set(search)
        self.trade_tokens.set(amount)
        for key, value in items.items():
            self._trade_item_vars[key].set(value)
        if self._trade_live_job is not None and not had_pending_offer:
            self.after_cancel(self._trade_live_job)
            self._trade_live_job = None
        self._select_tab(self._active_tab)

    # ---- rendering -------------------------------------------------

    def show(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def hide(self) -> bool:
        """Return whether the user accepted closing this window."""
        if self._trade_needs_exit_confirmation():
            if not self._confirm_trade_exit():
                return False
            self.app.trade.cancel()
            self._clear_trade_draft()
        self.withdraw()
        return True

    def render(self, events: list[str]) -> None:
        app, snap, game = self.app, self.app.snapshot, self.app.game
        lang = app.config.language
        self._render_update()

        if self._last_floating_pet != app.config.floating_pet:
            self._last_floating_pet = app.config.floating_pet
            self.vars["floating_pet"].set(app.config.floating_pet)
        self.trainer_label.configure(text="   ·   " + app.config.trainer_name if app.config.trainer_name else "")
        if snap.refreshed_at:
            self.updated_label.configure(text=t(
                "home.updated", time=snap.refreshed_at.astimezone().strftime("%H:%M")))
        if app.error:
            self.updated_label.configure(text=t("common.problem"), fg=DANGER)
            self.companion_name.configure(text=t("common.problem"))
            self.companion_detail.configure(text=app.error, fg=DANGER)
            self.refresh_button.configure(text="  " + t("home.retry"))
            return
        self.refresh_button.configure(text="  " + t("tray.refresh"))
        self.updated_label.configure(fg=MUTED)
        if not app.ready:
            return

        self.balance.configure(text="  " + compact(game.currency(snap.lifetime_tokens)))
        c = game.companion
        line = ""
        if c.hatched and c.species_id is not None:
            species = app.dex.species.get(c.species_id)
            title = species.name(lang) if species else f"#{c.species_id}"
            if c.shiny:
                title += " ✦"
            detail = t("home.subtitle", rarity=tr_rarity(c.rarity), nature=tr_nature(c.nature))
            names = " → ".join(app.dex.species[s].name(lang) if s in app.dex.species
                               else f"#{s}" for s in c.path)
            line = t("home.line", names=names)
        else:
            title, detail = t("egg.name"), t("egg.hint")

        progress, goal = game.progress(snap.lifetime_tokens), game.goal()
        pct = min(progress / max(1, goal), 1.0)
        step = t("step.hatch") if not c.hatched else (
            t("step.evolve") if c.stage < len(c.path) - 1 else t("step.graduate")
        )
        self.sprite.show(c.species_id if c.hatched else None, c.shiny)
        self.companion_name.configure(text=title)
        self.companion_detail.configure(text=detail, fg=MUTED)
        self.companion_meter.set(pct)
        self.percent.configure(text=f"{pct:.0%}")
        self.progress.configure(text=t("home.progress", done=compact(progress),
                                       goal=compact(goal), step=step))
        self.line.configure(text=line)
        if line:
            self.line.pack(fill="x", pady=(7, 0), before=self.usage)
        else:
            self.line.pack_forget()

        self._render_scope_chips(snap)
        st = snap.scope(self._scope)

        exact = f"{st.today_tokens:,}"
        self.today.configure(text=exact.replace(",", ".") if lang == "es" else exact,
                             font=(FONT, 24 if len(exact) <= 12 else 18, "bold"))
        self.today_cost.configure(text=money(st.today_cost, st.reports.get("today"), st.priced))
        if self.cost_panel.winfo_manager():
            self.cost_panel.render()
        self.figures[0][0].configure(text=t("meter.week.anchored" if st.week_anchored else "meter.week"))
        for (_, number, cost), period in zip(self.figures, ("week", "month", "lifetime")):
            number.configure(text=compact(getattr(st, period + "_tokens")))
            amount = getattr(st, period + "_cost")
            report = st.reports.get(period)
            cost.configure(text=money(amount, report) if (report and (report.known or not report.unknown))
                           or (not report and st.priced) else "—")
        date = snap.refreshed_at or datetime.now()
        self.chart.show(st.daily_tokens, date.astimezone().weekday())
        self.block_bar.set(st.block_percent)
        self.week_bar.set(st.week_percent)
        self._paint_meters(st)
        # Say plainly whether the percentages are the agent's own numbers.
        self.meter_note.configure(text=t("meter.official" if st.official else "meter.budget"))
        if st.priced:
            self.cost_note.pack(fill="x", pady=(14, 0))
        else:
            self.cost_note.pack_forget()

        self.burn_lbl.configure(text=t(
            "home.burn", rate=compact(int(st.burn_per_hour)), eta=st.eta()))
        self.event_lbl.configure(
            text=t("hint.nologs") if snap.no_logs else "\n".join((events or app.events)[-2:]),
            fg=MUTED if snap.no_logs else GOOD)

        if self.event_lbl["text"]:
            self.event_lbl.pack(fill="x", pady=(8, 0), before=self.usage)
        else:
            self.event_lbl.pack_forget()

        # Do not destroy off-screen widgets on a heartbeat or an offer edit.
        # Build expensive collection views only when they are actually needed.
        frame = self._tabs[self._active_tab][0]
        if frame is self.dex_tab:
            self._render_pokedex()
        elif frame is self.bag_tab:
            self._render_bag()
        elif frame is self.shop_tab:
            self._render_shop()
        elif frame is self.trade_tab:
            self._render_trade()

    def _paint_meters(self, st) -> None:
        """Meter captions, including a live countdown to the next reset."""
        self.week_cap.configure(
            text=t("meter.week.anchored") if st.week_anchored else t("meter.week"))
        for value, pct, tokens, until in (
            (self.block_val, st.block_percent, st.block_tokens, st.block_ends),
            (self.week_val, st.week_percent, st.week_tokens, st.week_ends),
        ):
            left = _left(until)
            key = "meter.block.val2" if left else "meter.week.val"
            value.configure(text=t(key, pct=f"{pct * 100:.0f}",
                                   tokens=compact(tokens), left=left or ""))

    def _tick_countdown(self) -> None:
        """Keep the countdowns honest between the 3-minute data refreshes."""
        if self.app.ready and not self.app.error:
            try:
                self._paint_meters(self.app.snapshot.scope(self._scope))
            except Exception:
                pass
        self.after(20_000, self._tick_countdown)

    def _render_scope_chips(self, snap) -> None:
        """One chip per detected agent, plus a combined view.

        A single provider can still report usage limits that are distinct
        from the aggregate budget.
        """
        if self._scope != ALL and self._scope not in dict(snap.providers):
            self._scope = ALL
        # Replacing a button on selection used to discard keyboard focus.
        signature = (tuple(snap.providers), lang())
        if self._scope_signature != signature:
            self._scope_signature = signature
            self._clear(self.scope_row)
            self._scope_buttons = {}
            options = [(ALL, t("scope.all")), *snap.providers] if snap.providers else []
            for name, label in options:
                button = ttk.Button(self.scope_row, text=label,
                                    command=lambda n=name: self._set_scope(n), cursor="hand2")
                button.pack(side="left", padx=(3, 0))
                button.bind("<Left>", lambda _e: self._cycle_scope(-1))
                button.bind("<Right>", lambda _e: self._cycle_scope(1))
                self._scope_buttons[name] = button
        for name, button in self._scope_buttons.items():
            active = self._scope == name
            button.configure(style="GroupScopeActive.TButton" if active else "GroupScope.TButton",
                             takefocus=active)

    def _cycle_scope(self, step):
        names = list(self._scope_buttons)
        target = names[(names.index(self._scope) + step) % len(names)]
        self._set_scope(target)
        self._scope_buttons[target].focus_set()
        return "break"

    def _set_scope(self, name: str) -> None:
        self._scope = name
        self.render([])

    # ---- pokedex / bag / shop --------------------------------------

    def _clear(self, frame: tk.Frame) -> None:
        for child in frame.winfo_children():
            child.destroy()

    @staticmethod
    def _image_label(parent, img, size, bg):
        if img is None:
            return tk.Frame(parent, width=size, height=size, bg=bg)
        photo = ImageTk.PhotoImage(img)
        label = tk.Label(parent, image=photo, bg=bg, bd=0, highlightthickness=0)
        # Match image lifetime to its widget, including static trade icons.
        label.photo = photo
        return label

    def _sprite_label(self, parent, species_id, shiny, size, bg, *, cached_only=True):
        image = (self.app.still_cached(species_id, shiny, size) if cached_only
                 else self.app.still(species_id, shiny, size))
        return self._image_label(parent, image, size, bg)

    def _icon_label(self, parent, item_key, size, bg):
        icon = self.app.item_image(item_key, size)
        return self._image_label(parent, icon, size, bg)

    def _scrollable(self, parent, *, height=1):
        """A viewport that can shrink below the requested size of any child."""
        canvas = tk.Canvas(parent, bg=parent["bg"], highlightthickness=0, bd=0,
                           width=1, height=height, yscrollincrement=18)
        bar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=parent["bg"])
        inner.viewport = canvas
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def on_config(_event):
            width = canvas.winfo_width()
            if width <= 1:
                return
            canvas.itemconfigure(window, width=width)
            content = inner.winfo_reqheight()
            viewport = canvas.winfo_height()
            # Round up to a full wheel step so the last controls are reachable.
            bottom = max(viewport, content + (-max(0, content - viewport)) % 18)
            canvas.configure(scrollregion=(0, 0, width, bottom))
            if content > viewport:
                if not bar.winfo_manager():
                    bar.pack(side="right", fill="y", before=canvas)
            elif bar.winfo_manager():
                bar.pack_forget()

        inner.bind("<Configure>", on_config)
        canvas.bind("<Configure>", on_config)
        # A remapped canvas can keep its embedded frame hidden when the
        # dimensions are unchanged and Tk skips the configure event.
        canvas.bind("<Map>", on_config)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        return inner

    def _wheel(self, event):
        # Windows sends wheel events to the focus widget. X11 sends button
        # 4/5 to the pointer. In either case route to the innermost viewport
        # and pass through at the edge, never replacing global Tk bindings.
        widget = self.winfo_containing(event.x_root, event.y_root)
        steps = (1 if event.num == 5 else -1) if event.num in (4, 5) else (
            -max(1, abs(event.delta) // 120) if event.delta > 0 else
            max(1, abs(event.delta) // 120))
        while widget and widget != self:
            if isinstance(widget, tk.Canvas) and widget.cget("yscrollcommand"):
                first, last = widget.yview()
                if (steps < 0 and first > 0) or (steps > 0 and last < 1):
                    widget.yview_scroll(steps * 2, "units")
                    return "break"
            widget = widget.master

    def _reveal_focus(self, event):
        widget = child = event.widget
        while child and child != self:
            canvas = getattr(child, "viewport", None)
            if canvas:
                # A child focus change also sends FocusIn to its ancestors.
                # Scrolling to fit the entire document would hide the focused row.
                if widget == child or widget.winfo_height() > canvas.winfo_height():
                    return
                top = widget.winfo_rooty() - canvas.winfo_rooty()
                bottom = top + widget.winfo_height() - canvas.winfo_height()
                if top < 0 or bottom > 0:
                    canvas.yview_scroll(top // 18 if top < 0 else (bottom + 17) // 18, "units")
            child = child.master

    def _rarity_chips(self, parent, counts) -> None:
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", pady=(6, 10))
        for idx, key in enumerate(reversed(RARITY_ORDER)):
            row.columnconfigure(idx, weight=1, uniform="rarity")
            text_block(row, f"● {tr_rarity(key)}  {counts.get(key, 0)}",
                       color=RARITY_COLOR[key], size=8).grid(
                row=0, column=idx, sticky="ew", padx=(0, 4))

    # ---- pokedex ---------------------------------------------------

    def _render_pokedex(self) -> None:
        self._clear(self.dex_tab)
        wrap = tk.Frame(self.dex_tab, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        switch = tk.Frame(wrap, bg=PANEL)
        switch.pack(fill="x")
        for view, key in (("dex", "dex.tab.dex"), ("log", "dex.tab.log")):
            selected = self._dex_view == view
            button = _action(switch, t(key), lambda v=view: self._set_dex_view(v))
            button.configure(style="ScopeActive.TButton" if selected else "Scope.TButton")
            button.pack(side="left", padx=(0, 5))

        body = tk.Frame(wrap, bg=PANEL)
        body.pack(fill="both", expand=True, pady=(10, 0))
        if self._dex_view == "dex":
            self._render_dex_grid(body)
        else:
            self._render_catch_log(body)

    def _set_dex_view(self, view: str) -> None:
        self._dex_view = view
        self._render_pokedex()

    def _render_dex_grid(self, parent) -> None:
        app, game = self.app, self.app.game
        owned = sorted(game.pokedex)

        counts = {}
        for sid in owned:
            sp = app.dex.species.get(sid)
            if sp:
                counts[sp.rarity] = counts.get(sp.rarity, 0) + 1

        tk.Label(parent, text=t("dex.title", n=len(owned)), bg=PANEL, fg=FG,
                 font=(FONT, 11, "bold"), anchor="w").pack(fill="x")
        if owned:
            self._rarity_chips(parent, counts)
            bar = tk.Frame(parent, bg=PANEL)
            bar.pack(fill="x", pady=(0, 8))
            pinned = app.config.pinned_species
            sp = app.dex.species.get(pinned) if pinned else None
            if sp is not None:
                tk.Label(bar, text=t("dex.pin.current",
                                     name=sp.name(app.config.language)),
                         bg=PANEL, fg=ACCENT, font=(FONT, 8, "bold"),
                         anchor="w").pack(side="left")
                _action(bar, t("dex.pin.clear"), lambda: self._toggle_pin(pinned),
                        secondary=True).pack(side="right")
            else:
                tk.Label(bar, text=t("dex.pin.hint"), bg=PANEL, fg=MUTED,
                         font=(FONT, 8), anchor="w").pack(side="left")

        if not owned:
            empty = tk.Frame(parent, bg=PANEL)
            empty.pack(expand=True)
            ring = ProgressRing(empty)
            ring.set(game.progress(app.snapshot.lifetime_tokens) / max(1, game.goal()))
            ring.pack(pady=(0, 12))
            sprite = SpriteView(ring, app, size=54)
            sprite.place(relx=.5, rely=.5, anchor="center")
            sprite.show(game.companion.species_id if game.companion.hatched else None,
                        game.companion.shiny)
            tk.Label(empty, text=t("dex.first"), font=(FONT, 12, "bold"), bg=PANEL, fg=FG).pack()
            tk.Label(empty, text=t("dex.empty"), font=(FONT, 10), bg=PANEL, fg=MUTED,
                     wraplength=310).pack(pady=(4, 9))
            _action(empty, t("dex.grow"), lambda: self._select_tab(0), secondary=True).pack()
            return

        pages = max(1, (len(owned) + DEX_PER_PAGE - 1) // DEX_PER_PAGE)
        self._dex_page = max(0, min(self._dex_page, pages - 1))
        page = owned[self._dex_page * DEX_PER_PAGE:(self._dex_page + 1) * DEX_PER_PAGE]

        # Pager first and anchored to the bottom, so a short window can never
        # push it out of reach; the grid then scrolls in whatever space is left.
        if pages > 1:
            nav = tk.Frame(parent, bg=PANEL)
            nav.pack(fill="x", side="bottom", pady=(8, 0))
            pager = tk.Frame(nav, bg=PANEL)
            pager.pack(anchor="center")
            _action(pager, "‹", lambda: self._turn_page(-1),
                    enabled=self._dex_page > 0).pack(side="left")
            tk.Label(pager, text=f"{self._dex_page + 1} / {pages}", bg=PANEL,
                     fg=MUTED, font=(FONT, 9), width=8).pack(side="left")
            _action(pager, "›", lambda: self._turn_page(1),
                    enabled=self._dex_page < pages - 1).pack(side="left")

        holder = tk.Frame(parent, bg=PANEL)
        holder.pack(fill="both", expand=True)
        grid = self._scrollable(holder)
        for c in range(DEX_COLS):
            grid.columnconfigure(c, weight=1, uniform="dex")

        pinned = app.config.pinned_species
        for n, sid in enumerate(page):
            sp = app.dex.species.get(sid)
            if not sp:
                continue
            rec = game.pokedex[sid]
            shiny = bool(rec.get("shiny"))
            is_pinned = sid == pinned
            bg = ACTIVE if is_pinned else NAV
            cell = tk.Frame(grid, bg=bg, highlightthickness=2 if is_pinned else 1,
                            highlightbackground=ACCENT if is_pinned
                            else RARITY_COLOR.get(sp.rarity, MUTED))
            cell.grid(row=n // DEX_COLS, column=n % DEX_COLS, padx=3, pady=3, sticky="nsew")
            self._sprite_label(cell, sid, shiny, DEX_SPRITE, bg).pack(pady=(6, 0))
            tk.Label(cell, text=("\u2605 " if is_pinned else "") + f"#{sid}", bg=bg,
                     fg=ACCENT if is_pinned else MUTED,
                     font=(FONT, 7)).pack()
            tk.Label(cell, text=sp.name(app.config.language) + (" \u2728" if shiny else ""),
                     bg=bg, fg=FG, font=(FONT, 8), wraplength=88).pack(pady=(0, 6))
            cell.configure(takefocus=True, highlightcolor=BLUE)
            for key in ("<Return>", "<space>"):
                cell.bind(key, lambda _e, i=sid: self._toggle_pin(i))
            # The whole cell is the hit target, children included.
            for w in (cell, *cell.winfo_children()):
                w.bind("<Button-1>", lambda _e, i=sid: self._toggle_pin(i))
                w.configure(cursor="hand2")

    def _persist_config(self, mutate) -> bool:
        """Apply a config change through the store.

        Everything that writes settings goes through here so no path bypasses
        the lock or the verified write. Returns False if the write failed, so
        callers can avoid acting on a change that is not actually on disk.
        """
        try:
            self.app.config = self.app.config_store.update(mutate)
            return True
        except ConfigWriteFailed:
            return False

    def _toggle_pin(self, species_id: int) -> None:
        """Pin this species to the tray/pet, or unpin it if already pinned."""
        def apply(cfg):
            cfg.pinned_species = 0 if cfg.pinned_species == species_id else species_id

        if not self._persist_config(apply):
            messagebox.showerror(t("app.title"), t("set.writefail", err=str(self.app.dir)), parent=self)
            return
        self.render([])
        self.event_generate("<<PinChanged>>")

    def _turn_page(self, delta: int) -> None:
        self._dex_page += delta
        self._render_pokedex()

    # ---- catch log -------------------------------------------------

    def _render_catch_log(self, parent) -> None:
        app, game = self.app, self.app.game
        log = game.catch_log

        counts = {}
        for rec in log:
            r = rec.get("rarity", "Common")
            counts[r] = counts.get(r, 0) + 1
        tk.Label(parent, text=t("dex.log.title", n=len(log)), bg=PANEL, fg=FG,
                 font=(FONT, 11, "bold"), anchor="w").pack(fill="x")
        self._rarity_chips(parent, counts)

        holder = tk.Frame(parent, bg=PANEL)
        holder.pack(fill="both", expand=True)
        inner = self._scrollable(holder)

        c = game.companion
        if c.hatched and c.path:
            self._log_row(inner, c.path, c.stage, c.shiny, c.rarity, c.nature,
                          raising=True)
        for rec in log[:60]:
            self._log_row(inner, rec.get("line", []), len(rec.get("line", [])) - 1,
                          bool(rec.get("shiny")), rec.get("rarity", "Common"),
                          rec.get("nature", ""), caught_at=rec.get("caught_at", ""))
        if not log and not (c.hatched and c.path):
            tk.Label(inner, text=t("dex.log.empty"), bg=PANEL, fg=MUTED,
                     font=(FONT, 9), anchor="w").pack(fill="x", pady=6)

    def _log_row(self, parent, line, upto, shiny, rarity, nature,
                 raising: bool = False, caught_at: str = "") -> None:
        app = self.app
        card = tk.Frame(parent, bg=NAV)
        card.pack(fill="x", pady=3, padx=(0, 6))

        head = tk.Frame(card, bg=NAV)
        head.pack(fill="x", padx=8, pady=(6, 0))
        tk.Label(head, text=tr_rarity(rarity), bg=RARITY_COLOR.get(rarity, MUTED),
                 fg=INK, font=(FONT, 7, "bold"), padx=5).pack(side="left")
        if raising:
            tk.Label(head, text=t("dex.raising"), bg=ACCENT, fg=INK,
                     font=(FONT, 7, "bold"), padx=5).pack(side="left", padx=(4, 0))
        tk.Label(head, text=tr_nature(nature), bg=NAV, fg=MUTED,
                 font=(FONT, 8)).pack(side="right")

        strip = tk.Frame(card, bg=NAV)
        strip.pack(fill="x", padx=8, pady=(4, 6))
        for idx, sid in enumerate(line):
            sp = app.dex.species.get(sid)
            if not sp:
                continue
            if idx:
                tk.Label(strip, text="\u2192", bg=NAV, fg=MUTED,
                         font=(FONT, 9)).pack(side="left", padx=2)
            col = tk.Frame(strip, bg=NAV)
            col.pack(side="left")
            # Stages not yet reached are shown, but dimmed by the name colour.
            reached = idx <= upto
            self._sprite_label(col, sid, shiny and reached, LOG_SPRITE, NAV).pack()
            tk.Label(col, text=sp.name(app.config.language), bg=NAV,
                     fg=FG if reached else MUTED, font=(FONT, 7)).pack()
        if caught_at:
            tk.Label(strip, text=caught_at[:10], bg=NAV, fg=MUTED,
                     font=(FONT, 7)).pack(side="right")

    # ---- bag -------------------------------------------------------

    def _render_bag(self):
        self._render_items("bag")

    def _render_shop(self):
        self._render_items("shop")

    def _render_items(self, mode):
        game = self.app.game
        shopping = mode == "shop"
        parent = self.shop_tab if shopping else self.bag_tab
        self._clear(parent)
        balance = game.currency(self.app.snapshot.lifetime_tokens)
        stock = {"rare_candy": game.candies, "mint": game.mints, "shiny_charm": game.shiny_charms}
        if self._item_feedback[mode]:
            text_block(parent, self._item_feedback[mode], color=GOOD, bold=True).pack(
                fill="x", side="bottom", padx=20, pady=(0, 10))
        wrap = self._page(parent)
        if shopping:
            heading = f"{compact(balance)}   {t('home.wallet')}"
            hint = t("shop.hint")
        else:
            heading = t("bag.count", n=sum(stock.values()))
            hint = t("bag.charms", n=game.shiny_charms, odds=f"{game.shiny_odds():.0f}")
        titlebar = tk.Frame(wrap, bg=PANEL)
        titlebar.pack(fill="x", pady=(3, 14))
        destination = 2 if shopping else 3
        _action(titlebar, t("tab.bag" if shopping else "tab.shop"),
                lambda: self._select_tab(destination), secondary=True).pack(side="right")
        text_block(titlebar, heading, size=14, color=FG, bold=True).pack(fill="x")
        text_block(titlebar, hint).pack(fill="x", pady=(4, 0))
        items = inset_group(wrap, pady=12)
        for idx, key in enumerate(SHOP_PRICES if shopping else stock):
            if idx:
                tk.Frame(items, height=1, bg=EDGE).pack(
                    fill="x", padx=(60, 0), pady=11)
            row = tk.Frame(items, bg=GROUP)
            row.pack(fill="x")
            self._icon_label(row, key, 37, GROUP).pack(side="left", padx=(0, 14))
            if shopping:
                price = SHOP_PRICES[key]
                _action(row, t("shop.buy"), lambda item=key: self._item_action(item, "shop"),
                        enabled=balance >= price).pack(side="right")
                cost = tk.Label(row, text="  " + compact(price), compound="left",
                                fg=ACCENT if balance >= price else MUTED, bg=GROUP,
                                font=(FONT, 10))
                cost.pack(side="right", padx=13)
            elif key != "shiny_charm":
                _action(row, t("bag.use"), lambda item=key: self._item_action(item, "bag"),
                        enabled=game.companion.hatched and stock[key] > game.reserved_items[key]).pack(side="right")
            detail = tk.Frame(row, bg=GROUP)
            detail.pack(side="left", fill="x", expand=True, padx=(0, 8))
            title = tk.Frame(detail, bg=GROUP)
            title.pack(fill="x")
            tk.Label(title, text=t("item." + key), font=(FONT, 10, "bold"),
                     bg=GROUP, fg=FG).pack(side="left")
            if key in stock:
                tk.Label(title, text=f"×{stock[key]}", font=(FONT, 9, "bold"),
                         padx=5, bg=GROUP, fg=MUTED).pack(side="left", padx=8)
            text_block(detail, t("item." + key + ".desc")).pack(fill="x", pady=(3, 0))

        if not shopping and not game.companion.hatched:
            text_block(wrap, t("bag.hatch")).pack(fill="x", padx=5, pady=(12, 0))

    def _item_action(self, item, mode):
        game = self.app.game
        store = self.app.multiplayer if self.app._multiplayer_initialized else None
        try:
            if mode == "shop":
                if item in EGG_FLOORS and not messagebox.askyesno(
                        t("item." + item), t("shop.confirm_egg"), parent=self):
                    return
                message = (store or game).buy(item, self.app.snapshot.lifetime_tokens)
            elif store:
                message = store.use_item(item, self.app.snapshot.lifetime_tokens)
            else:
                message = game.use_candy() if item == "rare_candy" else game.use_mint()
        except (ValueError, RuntimeError, OSError) as exc:
            messagebox.showerror(t("app.title"), str(exc), parent=self)
            return
        self._item_feedback[mode] = message or t("bag.none")
        self.render([])


class _Bubble(tk.Toplevel):
    """A small popup anchored to the pet: hover details, or an alert."""

    def __init__(self, master, text: str, accent: bool = False) -> None:
        super().__init__(master)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        border = ACCENT if accent else EDGE
        frame = tk.Frame(self, bg=border)
        frame.pack()
        tk.Label(
            frame, text=text, bg=BG, fg=ACCENT if accent else FG,
            font=(FONT, 9, "bold" if accent else "normal"),
            justify="left", anchor="w", padx=10, pady=6,
        ).pack(padx=1, pady=1)

    def place_above(self, widget) -> None:
        """Sit just above the pet, nudged on screen if it would overflow."""
        self.update_idletasks()
        x = widget.winfo_rootx() + (widget.winfo_width() - self.winfo_reqwidth()) // 2
        y = widget.winfo_rooty() - self.winfo_reqheight() - 6
        if y < 0:                       # no room above: drop below instead
            y = widget.winfo_rooty() + widget.winfo_height() + 6
        x = max(0, min(x, self.winfo_screenwidth() - self.winfo_reqwidth()))
        self.geometry(f"+{x}+{y}")


class FloatingPet(tk.Toplevel):
    """Frameless always-on-top companion with today's count underneath."""

    def __init__(self, master, app, on_click, on_open_settings=None,
                 on_quit=None) -> None:
        super().__init__(master)
        self.app = app
        self.on_click = on_click
        self.on_open_settings = on_open_settings
        self.on_quit = on_quit
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.attributes("-transparentcolor", "#010101")
            backdrop = "#010101"
        except tk.TclError:  # Linux Tk has no transparent colour key.
            backdrop = BG
        self.configure(bg=backdrop)
        self.sprite = SpriteView(self, app, size=app.config.pet_size,
                                 matte=backdrop != BG, bg=backdrop)
        self.sprite.pack()
        # The pet floats over arbitrary wallpaper and windows, so the caption
        # gets its own opaque chip rather than relying on the desktop behind it.
        self.caption = tk.Label(self, text="", bg=BG, fg=FG,
                                font=(FONT, 9, "bold"), padx=8, pady=2)
        self.caption.pack()

        self._drag = (0, 0)
        self._moved = False
        self._hover: _Bubble | None = None
        self._alert: _Bubble | None = None
        self._alert_job = None
        self._hover_job = None

        for widget in (self, self.sprite, self.caption):
            widget.bind("<Button-1>", self._press)
            widget.bind("<B1-Motion>", self._move)
            widget.bind("<ButtonRelease-1>", self._release)
            widget.bind("<Button-3>", self._menu)
            widget.bind("<Enter>", self._hover_in)
            widget.bind("<Leave>", self._hover_out)

        self._build_menu()
        self.update_idletasks()
        self._restore_position()

    # ---- placement -------------------------------------------------

    def _restore_position(self) -> None:
        """Put the pet back where it was dragged, or in a default corner."""
        cfg = self.app.config
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = max(self.winfo_reqwidth(), cfg.pet_size)
        h = max(self.winfo_reqheight(), cfg.pet_size)
        if cfg.pet_x >= 0 and cfg.pet_y >= 0:
            x, y = cfg.pet_x, cfg.pet_y
        else:
            x, y = sw - cfg.pet_size - 60, 80
        # Keep it reachable if the display layout changed since it was saved.
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h))
        self.geometry(f"+{x}+{y}")

    # ---- pointer ---------------------------------------------------

    def _press(self, event) -> None:
        self._drag = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())
        self._moved = False
        self._close_hover()

    def _move(self, event) -> None:
        self._moved = True
        x = event.x_root - self._drag[0]
        y = event.y_root - self._drag[1]
        self.geometry(f"+{x}+{y}")
        if self._alert is not None:
            self._alert.place_above(self)

    def _release(self, event) -> None:
        if not self._moved:
            self.on_click()
            return
        x, y = self.winfo_x(), self.winfo_y()

        def apply(cfg):
            cfg.pet_x, cfg.pet_y = x, y

        # A dropped pet that fails to save is not worth interrupting the user
        # over; it simply reappears where it last persisted.
        try:
            self.app.config = self.app.config_store.update(apply)
        except ConfigWriteFailed:
            pass

    # ---- hover readout ---------------------------------------------

    def _hover_in(self, _event=None) -> None:
        if self._hover_job:
            self.after_cancel(self._hover_job)
        self._hover_job = self.after(350, self._show_hover)

    def _hover_out(self, _event=None) -> None:
        if self._hover_job:
            self.after_cancel(self._hover_job)
            self._hover_job = None
        self._close_hover()

    def _show_hover(self) -> None:
        self._hover_job = None
        self._close_hover()
        if not self.app.ready:
            return
        try:
            self._hover = _Bubble(self, self._hover_text())
            self._hover.place_above(self)
        except tk.TclError:
            self._hover = None

    def _hover_text(self) -> str:
        app = self.app
        st = app.snapshot.combined
        lines = [t("pet.today", tokens=compact(st.today_tokens),
                   cost=f"{st.today_cost:,.2f}")]
        lines.append(t("pet.block", pct=f"{st.block_percent * 100:.0f}",
                       left=_left(st.block_ends) or "-"))
        lines.append(t("pet.week", pct=f"{st.week_percent * 100:.0f}"))

        species_id, shiny = app.display_sprite()
        c = app.game.companion
        if species_id is None:
            who = t("egg.name")
        else:
            sp = app.dex.species.get(species_id)
            who = (sp.name(app.config.language) if sp else "?") + (" ✨" if shiny else "")
        if app.config.pinned_species:
            who += t("pet.pinned")
        progress, goal = app.game.progress(st.lifetime_tokens), app.game.goal()
        lines.append(t("pet.companion", who=who, done=compact(progress),
                       goal=compact(goal)))
        return "\n".join(lines)

    def _close_hover(self) -> None:
        if self._hover is not None:
            try:
                self._hover.destroy()
            except tk.TclError:
                pass
            self._hover = None

    # ---- right-click menu ------------------------------------------

    def _build_menu(self) -> None:
        self._popup = tk.Menu(self, tearoff=0, bg=PANEL, fg=FG,
                              activebackground=ACCENT, activeforeground=INK,
                              bd=0, font=(FONT, 9))
        self._popup.add_command(label=t("tray.open"), command=self.on_click)
        self._popup.add_command(label=t("tray.refresh"),
                                command=self.app.request_refresh)
        self._popup.add_command(label=t("pet.unpin"), command=self._unpin)
        self._popup.add_separator()
        self._popup.add_command(label=t("pet.hide"), command=self._hide_pet)
        if self.on_quit is not None:
            self._popup.add_command(label=t("tray.quit"), command=self.on_quit)

    def _menu(self, event) -> None:
        self._close_hover()
        # Only offer "unpin" when something is actually pinned.
        state = "normal" if self.app.config.pinned_species else "disabled"
        try:
            self._popup.entryconfigure(2, state=state)
            self._popup.tk_popup(event.x_root, event.y_root)
        finally:
            self._popup.grab_release()

    def _unpin(self) -> None:
        def apply(cfg):
            cfg.pinned_species = 0

        try:
            self.app.config = self.app.config_store.update(apply)
        except ConfigWriteFailed:
            pass
        self.render()

    def _hide_pet(self) -> None:
        def apply(cfg):
            cfg.floating_pet = False

        try:
            self.app.config = self.app.config_store.update(apply)
        except ConfigWriteFailed:
            pass
        if self.on_open_settings is not None:
            self.on_open_settings()

    # ---- alerts ----------------------------------------------------

    def say(self, text: str, seconds: int = 8) -> None:
        """Show a speech bubble above the pet for a while."""
        self._clear_alert()
        try:
            self._alert = _Bubble(self, text, accent=True)
            self._alert.place_above(self)
        except tk.TclError:
            self._alert = None
            return
        self._alert_job = self.after(seconds * 1000, self._clear_alert)

    def _clear_alert(self) -> None:
        if self._alert_job:
            self.after_cancel(self._alert_job)
            self._alert_job = None
        if self._alert is not None:
            try:
                self._alert.destroy()
            except tk.TclError:
                pass
            self._alert = None

    def destroy(self) -> None:
        self._hover_out()
        self._clear_alert()
        super().destroy()

    # ---- render ----------------------------------------------------

    def render(self) -> None:
        size = self.app.config.pet_size
        if self.sprite.size != size:
            self.sprite.size = size
            self.sprite._key = None
        self.sprite.show(*self.app.display_sprite())
        # Always the combined figure: the pet is a glance, not a per-agent view.
        self.caption.configure(text=compact(self.app.snapshot.combined.today_tokens))
        if self._alert is not None:
            self._alert.place_above(self)
