"""Tkinter surfaces: the main window, and the floating desktop pet.

Windows has no menu-bar text the way macOS does, so the glanceable readout the
original puts in the menu bar lives in two places here: the tray tooltip, and
an optional always-on-top floating pet that shows the sprite plus today's count.
"""

from __future__ import annotations

import tkinter as tk
import threading
from datetime import datetime, timezone
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import ImageTk

from .app import ALL
from .config_store import ConfigWriteFailed, validate_settings
from .game import EGG_FLOORS, RARITY_ORDER, SHOP_PRICES
from .i18n import nature as tr_nature, rarity as tr_rarity, set_lang, t
from .usage import compact, parse_anchor, parse_week_anchor

BG = "#16171d"
PANEL = "#1e2028"
FG = "#e8e8ef"
MUTED = "#9aa0b0"
ACCENT = "#f2b544"
GOOD = "#5ad18b"

RARITY_COLOR = {
    "Common": "#8d93a3",
    "Uncommon": "#5ad18b",
    "Rare": "#6aa8f0",
    "Very Rare": "#b98cf0",
    "Legendary": "#f2b544",
}

DEX_COLS, DEX_ROWS = 4, 6
DEX_PER_PAGE = DEX_COLS * DEX_ROWS      # 24, matching the original
DEX_SPRITE = 52
LOG_SPRITE = 44
ITEM_ICON = 34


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

    def show(self, species_id: int | None, shiny: bool) -> None:
        key = (species_id, shiny, self.size)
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
            self.configure(image=self._frames[0])
            if len(self._frames) > 1:
                self._tick()

    def _tick(self) -> None:
        self._index = (self._index + 1) % len(self._frames)
        self.configure(image=self._frames[self._index])
        self._job = self.after(110, self._tick)

    def stop(self) -> None:
        if self._job:
            self.after_cancel(self._job)
            self._job = None


def action_button_options(enabled: bool) -> dict:
    """Return the shared action-button styling without constraining its text.

    The old helper forced every action to five characters wide.  That happened
    to suit the pager arrows, but clipped labels such as "Export portable save"
    and "Approve preview".  Internal padding gives both short and translated
    labels a proper hit target while letting Tk request the width they need.
    """
    return {
        "relief": "flat",
        "cursor": "hand2" if enabled else "arrow",
        "font": ("Segoe UI", 9, "bold"),
        "padx": 12,
        "pady": 6,
        "bg": ACCENT if enabled else "#33363f",
        "fg": "#1a1a1a" if enabled else MUTED,
        "disabledforeground": MUTED,
        "state": "normal" if enabled else "disabled",
        "takefocus": True,
    }


def _action(parent, text: str, command, enabled: bool) -> tk.Button:
    """An accent button sized from its complete, localized label."""
    return tk.Button(
        parent, text=text, command=command, **action_button_options(enabled))


def _meter(parent, label: str):
    row = tk.Frame(parent, bg=PANEL)
    head = tk.Frame(row, bg=PANEL)
    head.pack(fill="x")
    caption = tk.Label(head, text=label, bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
    caption.pack(side="left")
    value = tk.Label(head, text="-", bg=PANEL, fg=FG, font=("Segoe UI", 9, "bold"))
    value.pack(side="right")
    bar = ttk.Progressbar(row, maximum=100, style="Poke.Horizontal.TProgressbar")
    bar.pack(fill="x", pady=(3, 0))
    return row, bar, value, caption


class MainWindow(tk.Toplevel):
    def __init__(self, master, app) -> None:
        super().__init__(master)
        self.app = app
        self._images: list = []          # keeps PhotoImages alive
        self._trade_owned_images: list = []
        self._trade_peer_images: list = []
        self._trade_sprite_requested: set[tuple[int, bool]] = set()
        self._trade_sprite_refresh_pending = False
        self._dex_view = "dex"
        self._dex_page = 0
        self._scope = ALL
        self.title(t("app.title"))
        self.configure(bg=BG)
        self.geometry("920x720")
        self.minsize(720, 600)
        self.protocol("WM_DELETE_WINDOW", self.hide)

        self._style()
        shell = tk.Frame(self, bg=BG)
        shell.pack(fill="both", expand=True, padx=10, pady=10)

        # Horizontal notebook tabs no longer fit once the multiplayer
        # areas are present (and translated labels make it worse).  A stable
        # navigation rail gives every destination its own full-width row and
        # leaves the content area free to resize independently.
        self.nav = tk.Frame(shell, bg="#121319", width=168)
        self.nav.pack(side="left", fill="y", padx=(0, 10))
        self.nav.pack_propagate(False)
        tk.Label(
            self.nav, text="POKÉTOKENBAR", bg="#121319", fg=ACCENT,
            font=("Segoe UI", 11, "bold"), anchor="w", padx=14, pady=14,
        ).pack(fill="x")
        tk.Frame(self.nav, bg="#2a2d38", height=1).pack(fill="x", padx=12,
                                                         pady=(0, 8))

        self.content = tk.Frame(shell, bg=PANEL)
        self.content.pack(side="left", fill="both", expand=True)

        self.home = tk.Frame(self.content, bg=PANEL)
        self.dex_tab = tk.Frame(self.content, bg=PANEL)
        self.bag_tab = tk.Frame(self.content, bg=PANEL)
        self.shop_tab = tk.Frame(self.content, bg=PANEL)
        self.transfer_tab = tk.Frame(self.content, bg=PANEL)
        self.trade_tab = tk.Frame(self.content, bg=PANEL)
        self.settings_tab = tk.Frame(self.content, bg=PANEL)
        self._tabs = (
            (self.home, "tab.home"), (self.dex_tab, "tab.pokedex"),
            (self.bag_tab, "tab.bag"), (self.shop_tab, "tab.shop"),
            (self.transfer_tab, "tab.transfer"),
            (self.trade_tab, "tab.trade"),
            (self.settings_tab, "tab.settings"),
        )
        self._nav_buttons: list[tk.Button] = []
        for index, (frame, key) in enumerate(self._tabs):
            frame.place(x=0, y=0, relwidth=1, relheight=1)
            button = tk.Button(
                self.nav, text=t(key), command=lambda i=index: self._select_tab(i),
                bg="#121319", fg=MUTED, activebackground="#252832",
                activeforeground=FG, relief="flat", bd=0, anchor="w",
                padx=16, pady=9, cursor="hand2", takefocus=True,
                font=("Segoe UI", 9, "bold"),
            )
            button.pack(fill="x", padx=6, pady=1)
            self._nav_buttons.append(button)

        self._build_home()
        self._build_transfer()
        self._build_trade()
        self._build_settings()
        self._build_sync()
        self._select_tab(0)
        self.withdraw()
        self._tick_countdown()

    def _select_tab(self, index: int) -> None:
        """Raise one content panel and keep the navigation state obvious."""
        if not 0 <= index < len(self._tabs):
            return
        self._tabs[index][0].tkraise()
        for position, button in enumerate(self._nav_buttons):
            selected = position == index
            button.configure(
                bg="#2a2d38" if selected else "#121319",
                fg=ACCENT if selected else MUTED,
            )

    # ---- save transfer / multiplayer --------------------------------

    def _build_transfer(self) -> None:
        wrap = tk.Frame(self.transfer_tab, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=18, pady=18)
        tk.Label(wrap, text=t("transfer.title"), bg=PANEL, fg=FG,
                 font=("Segoe UI", 14, "bold"), anchor="w").pack(fill="x")
        tk.Label(wrap, text=t("transfer.help"), bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), justify="left", wraplength=680,
                 anchor="w").pack(fill="x", pady=(5, 16))
        buttons = tk.Frame(wrap, bg=PANEL)
        buttons.pack(fill="x")
        _action(buttons, t("transfer.export"), self._export_save, True).pack(
            side="left", padx=(0, 8))
        _action(buttons, t("transfer.import"), self._import_save, True).pack(
            side="left")
        self.transfer_msg = tk.Label(wrap, text="", bg=PANEL, fg=GOOD,
                                     font=("Segoe UI", 9), justify="left",
                                     anchor="w", wraplength=680)
        self.transfer_msg.pack(fill="x", pady=(14, 0))
        tk.Label(wrap, text=t("transfer.privacy"), bg="#252832", fg=MUTED,
                 font=("Segoe UI", 9), justify="left", wraplength=650,
                 anchor="w", padx=12, pady=10).pack(fill="x", pady=(22, 0))

    def _export_save(self) -> None:
        store = self.app.multiplayer
        if store is None:
            self.transfer_msg.configure(
                text=self.app.multiplayer_error or t("mp.unavailable"), fg="#e0665f")
            return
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
            self.transfer_msg.configure(text=str(exc), fg="#e0665f")

    def _import_save(self) -> None:
        store = self.app.multiplayer
        if store is None:
            self.transfer_msg.configure(
                text=self.app.multiplayer_error or t("mp.unavailable"), fg="#e0665f")
            return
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
            store.apply_import(plan, self.app.snapshot.lifetime_tokens)
            self.app.request_refresh()
            self.render([])
            self.transfer_msg.configure(text=t("transfer.imported"), fg=GOOD)
        except Exception as exc:
            messagebox.showerror(t("transfer.failed"), str(exc), parent=self)
            self.transfer_msg.configure(text=str(exc), fg="#e0665f")

    def _build_trade(self) -> None:
        wrap = tk.Frame(self.trade_tab, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=14, pady=14)
        tk.Label(wrap, text=t("trade.title"), bg=PANEL, fg=FG,
                 font=("Segoe UI", 14, "bold"), anchor="w").pack(fill="x")
        tk.Label(wrap, text=t("trade.help"), bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8), anchor="w", justify="left",
                 wraplength=700).pack(fill="x", pady=(3, 8))
        connect = tk.Frame(wrap, bg=PANEL)
        connect.pack(fill="x")
        _action(connect, t("trade.host"), self._host_trade, True).grid(
            row=0, column=0, sticky="w")
        _action(connect, t("trade.host_remote"), self._host_remote_trade, True).grid(
            row=0, column=1, sticky="w", padx=(8, 0))
        _action(connect, t("trade.cancel"), self._cancel_trade, True).grid(
            row=0, column=2, sticky="w", padx=(8, 0))
        _action(connect, t("trade.new"), self._new_trade, True).grid(
            row=0, column=3, sticky="w", padx=(8, 0))
        self.trade_code = tk.StringVar()
        entry = tk.Entry(connect, textvariable=self.trade_code, bg="#2a2d38",
                         fg=FG, insertbackground=FG, relief="flat")
        entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0),
                   ipady=4)
        _action(connect, t("trade.join"), self._join_trade, True).grid(
            row=1, column=2, sticky="w", padx=(8, 0), pady=(8, 0))
        _action(connect, t("trade.copy"), self._copy_trade_code, True).grid(
            row=1, column=3, sticky="w", padx=(8, 0), pady=(8, 0))
        connect.columnconfigure(1, weight=1)
        self.trade_status = tk.Label(wrap, text="", bg=PANEL, fg=GOOD,
                                     font=("Segoe UI", 9), anchor="w")
        self.trade_status.pack(fill="x", pady=(8, 6))
        self.trade_wallet = tk.Label(
            wrap, text="", bg="#252832", fg=ACCENT, anchor="w",
            font=("Segoe UI", 9, "bold"), padx=9, pady=5)
        self.trade_wallet.pack(fill="x", pady=(0, 7))

        columns = tk.Frame(wrap, bg=PANEL)
        columns.pack(fill="both", expand=True)
        left = tk.Frame(columns, bg="#252832")
        right = tk.Frame(columns, bg="#252832")
        left.pack(side="left", fill="both", expand=True, padx=(0, 5))
        right.pack(side="left", fill="both", expand=True, padx=(5, 0))
        tk.Label(left, text=t("trade.yours"), bg="#252832", fg=FG,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=8, pady=(7, 2))
        tk.Label(left, text=t("trade.select_hint"), bg="#252832", fg=MUTED,
                 font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=8)
        self.trade_search = tk.StringVar()
        tk.Entry(left, textvariable=self.trade_search, bg="#20222b", fg=FG,
                 insertbackground=FG, relief="flat").pack(fill="x", padx=8,
                                                            pady=(0, 5), ipady=3)
        owned_scroll = tk.Frame(left, bg="#20222b")
        owned_scroll.pack(fill="both", expand=True, padx=8, pady=(0, 5))
        self.trade_owned = self._scrollable(owned_scroll)
        self.trade_selected_label = tk.Label(
            left, text="", bg="#252832", fg=ACCENT, anchor="w",
            font=("Segoe UI", 8, "bold"))
        self.trade_selected_label.pack(fill="x", padx=8, pady=(0, 6))
        tk.Label(right, text=t("trade.theirs"), bg="#252832", fg=FG,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=8, pady=(7, 2))
        tk.Label(right, text=t("trade.live_hint"), bg="#252832", fg=MUTED,
                 font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=8)
        tk.Label(right, text=t("trade.live"), bg="#20222b", fg=GOOD,
                 font=("Segoe UI", 8, "bold"), anchor="w", padx=7).pack(
                     fill="x", padx=8, pady=(0, 5), ipady=3)
        peer_scroll = tk.Frame(right, bg="#20222b")
        peer_scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.trade_peer = self._scrollable(peer_scroll)

        item_offer = tk.Frame(wrap, bg="#252832", padx=8, pady=6)
        item_offer.pack(fill="x", pady=(8, 0))
        tk.Label(item_offer, text=t("trade.items"), bg="#252832", fg=FG,
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 8))
        self._trade_item_vars = {}
        self._trade_item_controls = {}
        for key in ("rare_candy", "mint", "shiny_charm"):
            card = tk.Frame(item_offer, bg="#20222b", padx=5, pady=3)
            card.pack(side="left", padx=4)
            self._icon_label(card, key, 24, "#20222b").pack(side="left", padx=(0, 4))
            tk.Label(card, text=t(f"item.{key}"), bg="#20222b", fg=FG,
                     font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 3))
            value = tk.StringVar(value="0")
            control = tk.Spinbox(
                card, from_=0, to=0, textvariable=value, width=3,
                bg="#20222b", fg=FG, insertbackground=FG, relief="flat",
                buttonbackground="#33363f", disabledbackground="#252832",
                disabledforeground=MUTED)
            control.pack(side="left")
            self._trade_item_vars[key] = value
            self._trade_item_controls[key] = control
        self.trade_peer_items = tk.Label(
            wrap, text="", bg=PANEL, fg=MUTED, anchor="w", font=("Segoe UI", 8))
        self.trade_peer_items.pack(fill="x", pady=(4, 0))

        offer = tk.Frame(wrap, bg=PANEL)
        offer.pack(fill="x", pady=(8, 0))
        tk.Label(offer, text=t("trade.tokens"), bg=PANEL, fg=FG).pack(side="left")
        self.trade_tokens = tk.StringVar(value="0")
        tk.Entry(offer, textvariable=self.trade_tokens, width=14, bg="#2a2d38",
                 fg=FG, insertbackground=FG, relief="flat").pack(side="left", padx=7, ipady=3)
        self.trade_offer_button = _action(offer, t("trade.offer"), self._send_offer, True)
        self.trade_offer_button.pack(side="left")
        tk.Label(offer, text=t("trade.live"), bg=PANEL, fg=GOOD,
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=(7, 0))
        self.trade_lock_button = _action(offer, t("trade.lock"), self._lock_trade, True)
        self.trade_lock_button.pack(side="left", padx=7)
        self.trade_unlock_button = _action(offer, t("trade.unlock"), self._unlock_trade, True)
        self.trade_unlock_button.pack(side="left")
        self.trade_confirm_button = _action(
            offer, t("trade.confirm"), self._confirm_trade, True)
        self.trade_confirm_button.pack(side="right")
        self.trade_steps = tk.Label(
            wrap, text=t("trade.steps"), bg=PANEL, fg=MUTED,
            anchor="w", font=("Segoe UI", 8, "bold"))
        self.trade_steps.pack(fill="x", pady=(6, 0))
        offer_cards = tk.Frame(wrap, bg=PANEL)
        offer_cards.pack(fill="x", pady=(7, 0))
        give_card = tk.Frame(offer_cards, bg="#252832", padx=10, pady=7)
        receive_card = tk.Frame(offer_cards, bg="#252832", padx=10, pady=7)
        give_card.pack(side="left", fill="both", expand=True, padx=(0, 4))
        receive_card.pack(side="left", fill="both", expand=True, padx=(4, 0))
        tk.Label(give_card, text=t("trade.you_give"), bg="#252832", fg=MUTED,
                 font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
        tk.Label(receive_card, text=t("trade.you_receive"), bg="#252832", fg=MUTED,
                 font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
        self.trade_self_offer = tk.Label(
            give_card, text="", bg="#252832", fg=FG, anchor="w", justify="left",
            wraplength=300, font=("Segoe UI", 8))
        self.trade_self_offer.pack(fill="x", pady=(3, 0))
        self.trade_peer_offer = tk.Label(
            receive_card, text="", bg="#252832", fg=FG, anchor="w", justify="left",
            wraplength=300, font=("Segoe UI", 8))
        self.trade_peer_offer.pack(fill="x", pady=(3, 0))
        self.trade_final = tk.Label(
            wrap, text="", bg="#252832", fg=FG, anchor="w", justify="left",
            wraplength=650, padx=10, pady=8)
        self.trade_final.pack(fill="x", pady=(6, 0))
        self.trade_history = tk.Label(wrap, text="", bg=PANEL, fg=MUTED,
                                      anchor="w", justify="left",
                                      wraplength=650, font=("Segoe UI", 8))
        self.trade_history.pack(fill="x", pady=(5, 0))
        self._trade_selected_ids: set[str] = set()
        self._trade_owned_signature = None
        self._trade_peer_signature = None
        self._trade_commit_seen = False
        self._trade_live_job = None
        self._trade_connected_seen = False
        self._trade_last_draft = None
        self.trade_tokens.trace_add("write", self._schedule_trade_offer)
        for value in self._trade_item_vars.values():
            value.trace_add("write", self._schedule_trade_offer)
        self.after(500, self._poll_trade)

    def _host_trade(self) -> None:
        try:
            self.trade_code.set("")
            self.trade_code.set(self.app.trade.host_lan())
        except Exception as exc:
            self.trade_status.configure(text=str(exc), fg="#e0665f")

    def _host_remote_trade(self) -> None:
        self.trade_code.set("")
        self.app.trade.host_remote_async()

    def _cancel_trade(self) -> None:
        if not self._confirm_trade_exit():
            return
        self.app.trade.cancel()
        self.trade_code.set("")

    def _new_trade(self) -> None:
        """Reset only the transient session; persistent trainer IDs stay put."""
        if not self._confirm_trade_exit():
            return
        self.app.trade.cancel()
        self.trade_code.set("")
        self.trade_tokens.set("0")
        for value in self._trade_item_vars.values():
            value.set("0")
        self._trade_selected_ids.clear()
        self._trade_owned_signature = None
        self._trade_peer_signature = None
        self._trade_commit_seen = False
        self._trade_connected_seen = False
        self._trade_last_draft = None

    def _trade_needs_exit_confirmation(self) -> bool:
        if self.app.trade is None:
            return False
        snap = self.app.trade.snapshot()
        return (not snap.committed and snap.status not in
                ("Idle", "Cancelled", "Failed"))

    def _confirm_trade_exit(self) -> bool:
        if not self._trade_needs_exit_confirmation():
            return True
        return messagebox.askyesno(
            t("trade.cancel_title"), t("trade.cancel_confirm"), parent=self)

    def _unlock_trade(self) -> None:
        try:
            self.app.trade.unlock_offer()
        except Exception as exc:
            self.trade_status.configure(text=str(exc), fg="#e0665f")

    def _join_trade(self) -> None:
        try:
            self.app.trade.join(self.trade_code.get())
        except Exception as exc:
            self.trade_status.configure(text=str(exc), fg="#e0665f")

    def _copy_trade_code(self) -> None:
        code = self.trade_code.get().strip()
        if code:
            self.clipboard_clear()
            self.clipboard_append(code)

    def _schedule_trade_offer(self, *_args) -> None:
        if self._trade_live_job is not None:
            self.after_cancel(self._trade_live_job)
        self._trade_live_job = self.after(180, lambda: self._send_offer(live=True))

    def _send_offer(self, live: bool = False) -> None:
        self._trade_live_job = None
        try:
            snap = self.app.trade.snapshot()
            if not snap.connected or snap.self_locked or snap.committed:
                return
            owned = set(self.app.multiplayer.owned_pokemon())
            ids = sorted(self._trade_selected_ids & owned)
            items = {
                "rareCandy": int(self._trade_item_vars["rare_candy"].get() or "0"),
                "mint": int(self._trade_item_vars["mint"].get() or "0"),
                "shinyCharm": int(self._trade_item_vars["shiny_charm"].get() or "0"),
            }
            tokens = int(self.trade_tokens.get().strip() or "0")
            draft = (tuple(ids), tokens, items["rareCandy"], items["mint"],
                     items["shinyCharm"])
            current = (snap.self_offer_pokemon, snap.self_offer_tokens,
                       snap.self_offer_items.rare_candy, snap.self_offer_items.mint,
                       snap.self_offer_items.shiny_charm)
            if draft == current or (live and draft == self._trade_last_draft):
                return
            if live:
                self.app.trade.queue_offer(ids, tokens, items)
            else:
                self.app.trade.set_offer(ids, tokens, items)
            self._trade_last_draft = draft
        except Exception as exc:
            if not live:
                self.trade_status.configure(text=str(exc), fg="#e0665f")

    def _lock_trade(self) -> None:
        try:
            self._send_offer()
            self.app.trade.lock_offer()
        except Exception as exc:
            self.trade_status.configure(text=str(exc), fg="#e0665f")

    def _confirm_trade(self) -> None:
        try:
            self.app.trade.confirm()
        except Exception as exc:
            self.trade_status.configure(text=str(exc), fg="#e0665f")

    def _poll_trade(self) -> None:
        try:
            self._render_trade()
        finally:
            self.after(500, self._poll_trade)

    def _render_trade(self) -> None:
        if self.app.trade is None:
            self.trade_status.configure(
                text=self.app.multiplayer_error or t("mp.unavailable"), fg="#e0665f")
            return
        snap = self.app.trade.snapshot()
        if snap.connected and not self._trade_connected_seen:
            self._trade_connected_seen = True
            self._trade_last_draft = None
            self._schedule_trade_offer()
        elif not snap.connected:
            self._trade_connected_seen = False
            self._trade_last_draft = None
        if snap.code and snap.code != self.trade_code.get():
            self.trade_code.set(snap.code)
        elif snap.connected and not snap.code and self.trade_code.get():
            self.trade_code.set("")
        status = snap.status
        if snap.peer_name:
            status += f" — {snap.peer_name} ({snap.peer_platform})"
        if snap.error:
            status += f": {snap.error}"
        self.trade_status.configure(text=status,
                                    fg="#e0665f" if snap.error else GOOD)
        all_owned = list(self.app.multiplayer.owned_pokemon().values())
        self._ensure_trade_sprites([*all_owned, *snap.peer_collection])
        if self._trade_sprite_refresh_pending:
            self._trade_sprite_refresh_pending = False
            self._trade_owned_signature = None
            self._trade_peer_signature = None
        query = self.trade_search.get().strip().casefold()
        owned = [mon for mon in all_owned if not query or query in
                 self._trade_mon_name(mon).casefold()]
        valid_owned = {mon.id for mon in all_owned}
        self._trade_selected_ids.intersection_update(valid_owned)
        self._render_trade_owned_cards(owned, snap.self_locked)
        self._render_trade_peer_cards(
            snap.peer_collection, set(snap.peer_offer_pokemon))
        self.trade_selected_label.configure(text=t(
            "trade.selected", count=len(self._trade_selected_ids)))
        wallet = self.app.multiplayer.game.currency(
            self.app.snapshot.lifetime_tokens)
        net = snap.peer_offer_tokens - snap.self_offer_tokens
        self.trade_wallet.configure(text=t(
            "trade.wallet", balance=compact(wallet), net=(f"{net:+,}" if net else "0")))
        available_items = self.app.multiplayer.tradeable_inventory()
        maxima = {
            "rare_candy": available_items.rare_candy,
            "mint": available_items.mint,
            "shiny_charm": available_items.shiny_charm,
        }
        for key, maximum in maxima.items():
            value = self._trade_item_vars[key]
            try:
                current = max(0, int(value.get() or "0"))
            except ValueError:
                current = 0
            if current > maximum:
                value.set(str(maximum))
            self._trade_item_controls[key].configure(
                to=maximum,
                state=("normal" if snap.peer_supports_items
                       and not snap.self_locked else "disabled"))
        self.trade_peer_items.configure(text=(
            t("trade.peer_items", items=self._trade_items_text(snap.peer_inventory))
            if snap.peer_supports_items else t("trade.items_unsupported")))
        peer_by_id = {mon.id: mon for mon in snap.peer_collection}
        own_by_id = {mon.id: mon for mon in all_owned}
        self_offered = ", ".join(
            self._trade_mon_title(own_by_id[x])
            for x in snap.self_offer_pokemon if x in own_by_id) or "—"
        offered = ", ".join(
            self._trade_mon_title(peer_by_id[x])
            for x in snap.peer_offer_pokemon if x in peer_by_id) or "—"
        self.trade_self_offer.configure(text=t(
            "trade.offer_card", pokemon=self_offered,
            items=self._trade_items_text(snap.self_offer_items),
            tokens=compact(snap.self_offer_tokens),
            locked="✓" if snap.self_locked else "—",
            confirmed="✓" if snap.self_confirmed else "—"))
        self.trade_peer_offer.configure(text=t(
            "trade.offer_card", pokemon=offered,
            items=self._trade_items_text(snap.peer_offer_items),
            tokens=compact(snap.peer_offer_tokens),
            locked="✓" if snap.peer_locked else "—",
            confirmed="✓" if snap.peer_confirmed else "—"))
        both_locked = snap.self_locked and snap.peer_locked
        self.trade_offer_button.configure(state="disabled" if snap.self_locked else "normal")
        self.trade_lock_button.configure(state="disabled" if snap.self_locked else "normal")
        self.trade_unlock_button.configure(state="normal" if snap.self_locked else "disabled")
        self.trade_confirm_button.configure(
            state="normal" if both_locked and not snap.self_confirmed else "disabled")
        if both_locked and not snap.self_confirmed:
            self.trade_confirm_button.configure(bg=GOOD, fg="#102018", cursor="hand2")
        else:
            self.trade_confirm_button.configure(
                bg="#33363f", fg=MUTED, disabledforeground=MUTED, cursor="arrow")
        if both_locked:
            gives = ", ".join(self._trade_mon_name(own_by_id[x])
                              for x in snap.self_offer_pokemon if x in own_by_id) or "—"
            receives = ", ".join(self._trade_mon_name(peer_by_id[x])
                                 for x in snap.peer_offer_pokemon if x in peer_by_id) or "—"
            self.trade_final.configure(text=t(
                "trade.final", gives=gives, sent=compact(snap.self_offer_tokens),
                sent_items=self._trade_items_text(snap.self_offer_items),
                receives=receives, received=compact(snap.peer_offer_tokens),
                received_items=self._trade_items_text(snap.peer_offer_items)))
        else:
            self.trade_final.configure(text=t("trade.final_waiting"))
        recent = sorted(self.app.multiplayer.trade_history,
                        key=lambda record: record.committed_at_ms, reverse=True)[:3]
        history = "\n".join(t(
            "trade.history_row", name=record.remote_display_name or "Trainer",
            sent=len(record.pokemon_sent), received=len(record.pokemon_received),
            items_sent=self._trade_items_text(record.items_sent),
            items_received=self._trade_items_text(record.items_received),
            tokens_sent=compact(record.tokens_sent),
            tokens_received=compact(record.tokens_received)) for record in recent)
        self.trade_history.configure(
            text=(t("trade.history") + "\n" + history) if history else "")
        if snap.committed and not self._trade_commit_seen:
            self._trade_commit_seen = True
            self._trade_selected_ids.clear()
            for value in self._trade_item_vars.values():
                value.set("0")
            self._trade_owned_signature = None
            self.trade_status.configure(text=t("trade.committed"), fg=GOOD)

    def _render_trade_owned_cards(self, owned, locked: bool) -> None:
        signature = (
            tuple(mon.id for mon in owned), tuple(sorted(self._trade_selected_ids)), locked)
        if signature == self._trade_owned_signature:
            return
        self._trade_owned_signature = signature
        self._clear(self.trade_owned)
        self._trade_owned_images.clear()
        if not owned:
            tk.Label(self.trade_owned, text=t("trade.none"), bg=PANEL, fg=MUTED,
                     anchor="w", padx=8, pady=8).pack(fill="x")
            return
        for mon in owned:
            card = tk.Frame(self.trade_owned, bg="#20222b", padx=5, pady=4)
            card.pack(fill="x", padx=3, pady=2)
            self._sprite_label(
                card, mon.current_species_id, mon.shiny, 46, "#20222b",
                self._trade_owned_images, cached_only=True).pack(
                    side="left", padx=(0, 6))
            selected = tk.BooleanVar(value=mon.id in self._trade_selected_ids)
            control = tk.Checkbutton(
                card, text=self._trade_mon_name(mon), variable=selected,
                command=lambda identifier=mon.id, value=selected:
                    self._set_trade_selected(identifier, value.get()),
                state="disabled" if locked else "normal",
                bg="#20222b", fg=FG, selectcolor="#20222b",
                activebackground="#20222b", activeforeground=FG,
                disabledforeground=MUTED, anchor="w", justify="left",
                wraplength=245, highlightthickness=0, bd=0,
                font=("Segoe UI", 8), padx=2, pady=2,
            )
            control.pack(side="left", fill="x", expand=True)

    def _render_trade_peer_cards(self, peer_collection, selected_ids=None) -> None:
        selected_ids = set(selected_ids or ())
        signature = (tuple(mon.id for mon in peer_collection),
                     tuple(sorted(selected_ids)))
        if signature == self._trade_peer_signature:
            return
        self._trade_peer_signature = signature
        self._clear(self.trade_peer)
        self._trade_peer_images.clear()
        if not peer_collection:
            tk.Label(self.trade_peer, text=t("trade.peer_waiting"), bg=PANEL,
                     fg=MUTED, anchor="w", padx=8, pady=8).pack(fill="x")
            return
        for mon in peer_collection:
            selected = mon.id in selected_ids
            card_bg = "#20372f" if selected else "#20222b"
            card = tk.Frame(self.trade_peer, bg=card_bg, padx=5, pady=4,
                            highlightthickness=1 if selected else 0,
                            highlightbackground=GOOD)
            card.pack(fill="x", padx=3, pady=2)
            self._sprite_label(
                card, mon.current_species_id, mon.shiny, 46, card_bg,
                self._trade_peer_images, cached_only=True).pack(
                    side="left", padx=(0, 6))
            text = self._trade_mon_name(mon)
            if selected:
                text = "✓ SELECTED LIVE\n" + text
            tk.Label(
                card, text=text, bg=card_bg, fg=GOOD if selected else FG,
                anchor="w", justify="left", wraplength=245,
                font=("Segoe UI", 8), padx=2, pady=2,
            ).pack(side="left", fill="x", expand=True)

    def _set_trade_selected(self, identifier: str, selected: bool) -> None:
        if selected:
            self._trade_selected_ids.add(identifier)
        else:
            self._trade_selected_ids.discard(identifier)
        self._trade_owned_signature = None
        self._schedule_trade_offer()

    def _ensure_trade_sprites(self, pokemon) -> None:
        wanted = {(mon.current_species_id, bool(mon.shiny)) for mon in pokemon}
        missing = wanted - self._trade_sprite_requested
        if not missing:
            return
        self._trade_sprite_requested.update(missing)

        def fetch() -> None:
            self.app.prefetch_sprites(sorted(missing))
            # A bool assignment is atomic under CPython. Tk observes and clears
            # it on its next poll; the worker never calls Tk from this thread.
            self._trade_sprite_refresh_pending = True

        threading.Thread(target=fetch, name="trade-sprite-prefetch",
                         daemon=True).start()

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
        parts = []
        if inventory.rare_candy:
            parts.append(f"{inventory.rare_candy} Rare Candy")
        if inventory.mint:
            parts.append(f"{inventory.mint} Mint")
        if inventory.shiny_charm:
            parts.append(f"{inventory.shiny_charm} Shiny Charm")
        return ", ".join(parts) or "no items"

    def _build_sync(self) -> None:
        # Device synchronization belongs to Settings; Trade stays a focused,
        # single-purpose destination in the main navigation.
        sync_scroll = tk.Frame(self.settings_sync, bg=PANEL)
        sync_scroll.pack(fill="both", expand=True, padx=18, pady=18)
        wrap = self._scrollable(sync_scroll)
        tk.Label(wrap, text=t("sync.title"), bg=PANEL, fg=FG,
                 font=("Segoe UI", 14, "bold"), anchor="w").pack(fill="x")
        tk.Label(wrap, text=t("sync.help"), bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=680, justify="left",
                 anchor="w").pack(fill="x", pady=(4, 12))
        tk.Label(wrap, text=t("sync.steps"), bg="#252832", fg=ACCENT,
                 font=("Segoe UI", 9, "bold"), anchor="w",
                 padx=10, pady=7).pack(fill="x", pady=(0, 10))
        row = tk.Frame(wrap, bg=PANEL)
        row.pack(fill="x")
        _action(row, t("sync.host"), self._host_sync, True).grid(
            row=0, column=0, sticky="w")
        _action(row, t("sync.host_remote"), self._host_remote_sync, True).grid(
            row=0, column=1, sticky="w", padx=(8, 0))
        _action(row, t("sync.cancel"), self._cancel_sync, True).grid(
            row=0, column=2, sticky="w", padx=(8, 0))
        self.sync_code = tk.StringVar()
        tk.Entry(row, textvariable=self.sync_code, bg="#2a2d38", fg=FG,
                 insertbackground=FG, relief="flat").grid(
                     row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0), ipady=4)
        _action(row, t("sync.join"), self._join_sync, True).grid(
            row=1, column=2, sticky="w", padx=(8, 0), pady=(8, 0))
        _action(row, t("sync.copy"), self._copy_sync_code, True).grid(
            row=1, column=3, sticky="w", padx=(8, 0), pady=(8, 0))
        row.columnconfigure(1, weight=1)
        self.sync_status = tk.Label(wrap, text="", bg=PANEL, fg=GOOD,
                                    font=("Segoe UI", 9), anchor="w")
        self.sync_status.pack(fill="x", pady=(10, 6))
        self.sync_preview = tk.Label(wrap, text=t("sync.waiting"), bg="#252832",
                                     fg=MUTED, font=("Segoe UI", 9), anchor="nw",
                                     justify="left", wraplength=650, padx=12, pady=12)
        self.sync_preview.pack(fill="both", expand=True)
        self.sync_approve_button = _action(
            wrap, t("sync.approve"), self._approve_sync, False)
        self.sync_approve_button.pack(anchor="e", pady=(10, 0))
        self.sync_approval_hint = tk.Label(
            wrap, text=t("sync.approve_hint"), bg=PANEL, fg=MUTED,
            font=("Segoe UI", 8), anchor="e")
        self.sync_approval_hint.pack(fill="x", pady=(3, 0))
        self.sync_profile = tk.Label(wrap, text="", bg=PANEL, fg=MUTED,
                                     font=("Segoe UI", 8), anchor="w")
        self.sync_profile.pack(fill="x", pady=(8, 2))
        self.sync_devices = ttk.Treeview(
            wrap, columns=("platform", "trust"), show="tree headings", height=3)
        self.sync_devices.heading("#0", text=t("sync.device"))
        self.sync_devices.heading("platform", text=t("sync.platform"))
        self.sync_devices.heading("trust", text=t("sync.trust"))
        self.sync_devices.column("#0", width=240)
        self.sync_devices.column("platform", width=100)
        self.sync_devices.column("trust", width=120)
        self.sync_devices.pack(fill="x")
        _action(wrap, t("sync.revoke"), self._revoke_sync_device, True).pack(
            anchor="e", pady=(5, 0))
        _action(wrap, t("sync.rename"), self._rename_sync_device, True).pack(
            anchor="e", pady=(5, 0))
        self.sync_selected_button = _action(
            wrap, t("sync.sync_selected"), self._sync_selected_device, False)
        self.sync_selected_button.pack(anchor="e", pady=(5, 0))
        self.after(500, self._poll_sync)

    def _host_sync(self) -> None:
        try:
            self.sync_code.set("")
            self.sync_code.set(self.app.sync.host_lan())
        except Exception as exc:
            self.sync_status.configure(text=str(exc), fg="#e0665f")

    def _host_remote_sync(self) -> None:
        self.sync_code.set("")
        self.app.sync.host_remote_async()

    def _cancel_sync(self) -> None:
        self.app.sync.close()
        self.sync_code.set("")

    def _copy_sync_code(self) -> None:
        code = self.sync_code.get().strip()
        if code:
            self.clipboard_clear()
            self.clipboard_append(code)

    def _join_sync(self) -> None:
        try:
            self.app.sync.join(self.sync_code.get())
        except Exception as exc:
            self.sync_status.configure(text=str(exc), fg="#e0665f")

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
                    self.app.sync.close()
                    self.sync_code.set("")
                    return
            self.app.sync.approve()
        except Exception as exc:
            self.sync_status.configure(text=str(exc), fg="#e0665f")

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
        except Exception as exc:
            self.sync_status.configure(text=str(exc), fg="#e0665f")

    def _poll_sync(self) -> None:
        try:
            if self.app.sync is None:
                self.sync_status.configure(
                    text=self.app.multiplayer_error or t("mp.unavailable"), fg="#e0665f")
                return
            snap = self.app.sync.snapshot()
            if snap.code and snap.code != self.sync_code.get():
                self.sync_code.set(snap.code)
            elif snap.connected and not snap.code and self.sync_code.get():
                self.sync_code.set("")
            status = snap.status + (f" — {snap.peer_name}" if snap.peer_name else "")
            if snap.error:
                status += f": {snap.error}"
            self.sync_status.configure(text=status,
                                       fg="#e0665f" if snap.error else GOOD)
            self.sync_approve_button.configure(
                state="normal" if snap.awaiting_approval else "disabled",
                cursor="hand2" if snap.awaiting_approval else "arrow")
            if snap.committed:
                approval = t("sync.done")
            elif snap.self_approved and not snap.peer_approved:
                approval = t("sync.wait_peer", name=snap.peer_name or "other device")
            elif snap.peer_approved and snap.awaiting_approval:
                approval = t("sync.peer_ready", name=snap.peer_name or "Other device")
            else:
                approval = t("sync.approve_hint")
            self.sync_approval_hint.configure(text=approval,
                                                fg=GOOD if snap.committed else MUTED)
            marker = "●" if snap.status not in ("Idle", "Sync committed") else (
                "✓" if snap.committed else "")
            self.settings_sync_button.configure(
                text=(t("tab.sync") + (f"  {marker}" if marker else "")))
            identity = self.app.multiplayer.identity
            self.sync_profile.configure(text=t(
                "sync.profile", profile=identity.profile_id[:8],
                device=self.app.multiplayer.display_name))
            selected = set(self.sync_devices.selection())
            reachable = {peer.device_id for peer in self.app.sync.trusted_visible()}
            children = self.sync_devices.get_children()
            if children:
                self.sync_devices.delete(*children)
            for device in sorted(self.app.multiplayer.device_records(),
                                 key=lambda item: item.display_name.casefold()):
                trust = t("sync.revoked") if device.revoked else (
                    ((t("sync.reachable") if device.device_id in reachable else
                      t("sync.trusted")) if device.trusted_local else t("sync.known")))
                self.sync_devices.insert("", "end", iid=device.device_id,
                                         text=device.display_name,
                                         values=(device.platform, trust))
                if device.device_id in selected:
                    self.sync_devices.selection_add(device.device_id)
            can_sync_selected = bool(selected & reachable)
            self.sync_selected_button.configure(
                state="normal" if can_sync_selected else "disabled",
                cursor="hand2" if can_sync_selected else "arrow")
            p = snap.preview
            if p is not None:
                notes = "\n".join("• " + str(n.message if hasattr(n, "message") else n)
                                  for n in p.notes)
                self.sync_preview.configure(text=t(
                    "sync.preview", incoming=p.incoming_event_count,
                    outgoing=p.outgoing_event_count,
                    progress=compact(p.progression_gained),
                    gained=p.pokemon_gained, removed=p.pokemon_removed,
                    trades=p.trades_gained, currency=compact(p.currency_delta),
                    recovery=compact(p.recovery_xp), notes=notes or "—"))
        finally:
            self.after(500, self._poll_sync)

    def _style(self) -> None:
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Poke.TNotebook", background=BG, borderwidth=0)
        st.configure("Poke.TNotebook.Tab", background=BG, foreground=MUTED,
                     padding=(12, 6), borderwidth=0)
        st.map("Poke.TNotebook.Tab", background=[("selected", PANEL)],
               foreground=[("selected", FG)])
        st.configure("Poke.Horizontal.TProgressbar", troughcolor="#2a2d38",
                     background=ACCENT, borderwidth=0, thickness=8)

    # ---- home ------------------------------------------------------

    def _build_home(self) -> None:
        pad = {"padx": 16}
        top = tk.Frame(self.home, bg=PANEL)
        top.pack(fill="x", pady=(16, 8), **pad)

        self.sprite = SpriteView(top, self.app, size=96)
        self.sprite.pack(side="left")

        info = tk.Frame(top, bg=PANEL)
        info.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self.name_lbl = tk.Label(info, text=t("common.loading"), bg=PANEL, fg=FG,
                                 font=("Segoe UI", 15, "bold"), anchor="w")
        self.name_lbl.pack(fill="x")
        self.sub_lbl = tk.Label(info, text="", bg=PANEL, fg=MUTED,
                                font=("Segoe UI", 9), anchor="w", justify="left")
        self.sub_lbl.pack(fill="x", pady=(2, 6))
        self.grow_bar = ttk.Progressbar(info, maximum=100,
                                        style="Poke.Horizontal.TProgressbar")
        self.grow_bar.pack(fill="x")
        self.grow_lbl = tk.Label(info, text="", bg=PANEL, fg=MUTED,
                                 font=("Segoe UI", 8), anchor="w")
        self.grow_lbl.pack(fill="x", pady=(3, 0))

        self.line_lbl = tk.Label(self.home, text="", bg=PANEL, fg=MUTED,
                                 font=("Segoe UI", 9), anchor="w")
        self.line_lbl.pack(fill="x", pady=(0, 10), **pad)

        tk.Frame(self.home, bg="#2a2d38", height=1).pack(fill="x", **pad)

        self.scope_row = tk.Frame(self.home, bg=PANEL)
        self.scope_row.pack(fill="x", pady=(10, 0), **pad)

        stats = tk.Frame(self.home, bg=PANEL)
        stats.pack(fill="x", pady=(8, 12), **pad)
        self.today_lbl = tk.Label(stats, text="-", bg=PANEL, fg=FG,
                                  font=("Segoe UI", 26, "bold"), anchor="w")
        self.today_lbl.pack(fill="x")
        self.today_sub = tk.Label(stats, text="", bg=PANEL, fg=MUTED,
                                  font=("Segoe UI", 9), anchor="w")
        self.today_sub.pack(fill="x")
        self.cost_note = tk.Label(
            stats, text=t("home.cost_note"), bg=PANEL, fg="#6f7686",
            font=("Segoe UI", 8), anchor="w", justify="left", wraplength=620)
        self.cost_note.pack(fill="x", pady=(2, 0))

        meters = tk.Frame(self.home, bg=PANEL)
        meters.pack(fill="x", **pad)
        row1, self.block_bar, self.block_val, _ = _meter(meters, t("meter.block"))
        row1.pack(fill="x", pady=(0, 10))
        row2, self.week_bar, self.week_val, self.week_cap = _meter(
            meters, t("meter.week"))
        row2.pack(fill="x", pady=(0, 10))

        self.meter_note = tk.Label(self.home, text="", bg=PANEL, fg="#6f7686",
                                   font=("Segoe UI", 8), anchor="w")
        self.meter_note.pack(fill="x", **pad)

        self.burn_lbl = tk.Label(self.home, text="", bg=PANEL, fg=MUTED,
                                 font=("Segoe UI", 9), anchor="w")
        self.burn_lbl.pack(fill="x", pady=(6, 0), **pad)

        self.totals_lbl = tk.Label(self.home, text="", bg=PANEL, fg=MUTED,
                                   font=("Segoe UI", 9), anchor="w", justify="left")
        self.totals_lbl.pack(fill="x", pady=(10, 0), **pad)

        self.event_lbl = tk.Label(self.home, text="", bg=PANEL, fg=GOOD,
                                  font=("Segoe UI", 9), anchor="w", wraplength=400,
                                  justify="left")
        self.event_lbl.pack(fill="x", pady=(10, 16), **pad)

    # ---- settings --------------------------------------------------

    def _build_settings(self) -> None:
        cfg = self.app.config
        section_bar = tk.Frame(self.settings_tab, bg="#181a21")
        section_bar.pack(fill="x", padx=16, pady=(14, 0))
        self.settings_general_button = tk.Button(
            section_bar, text=t("tab.settings"),
            command=lambda: self._select_settings_section("general"),
            bg="#2a2d38", fg=FG, activebackground="#30333e",
            activeforeground=FG, relief="flat", bd=0, padx=12, pady=6,
            cursor="hand2", font=("Segoe UI", 9, "bold"),
        )
        self.settings_general_button.pack(side="left")
        self.settings_sync_button = tk.Button(
            section_bar, text=t("tab.sync"),
            command=lambda: self._select_settings_section("sync"),
            bg="#181a21", fg=MUTED, activebackground="#30333e",
            activeforeground=FG, relief="flat", bd=0, padx=12, pady=6,
            cursor="hand2", font=("Segoe UI", 9, "bold"),
        )
        self.settings_sync_button.pack(side="left", padx=(6, 0))

        self.settings_body = tk.Frame(self.settings_tab, bg=PANEL)
        self.settings_body.pack(fill="both", expand=True)
        self.settings_general = tk.Frame(self.settings_body, bg=PANEL)
        self.settings_sync = tk.Frame(self.settings_body, bg=PANEL)
        for frame in (self.settings_general, self.settings_sync):
            frame.place(x=0, y=0, relwidth=1, relheight=1)

        general_scroll = tk.Frame(self.settings_general, bg=PANEL)
        general_scroll.pack(fill="both", expand=True, padx=16, pady=16)
        wrap = self._scrollable(general_scroll)

        self.vars = {
            "refresh_minutes": tk.StringVar(value=str(cfg.refresh_minutes)),
            "block_limit_tokens": tk.StringVar(value=str(cfg.block_limit_tokens)),
            "weekly_limit_tokens": tk.StringVar(value=str(cfg.weekly_limit_tokens)),
            "block_anchor": tk.StringVar(value=cfg.block_anchor),
            "week_anchor": tk.StringVar(value=cfg.week_anchor),
            "language": tk.StringVar(value=cfg.language),
            "show_cost": tk.BooleanVar(value=cfg.show_cost),
            "show_percent": tk.BooleanVar(value=cfg.show_percent),
            "floating_pet": tk.BooleanVar(value=cfg.floating_pet),
            "pet_size": tk.StringVar(value=str(cfg.pet_size)),
            "trainer_name": tk.StringVar(value=cfg.trainer_name),
            "auto_local_sync": tk.BooleanVar(value=cfg.auto_local_sync),
        }

        self._field_widgets: dict[str, tk.Entry] = {}

        def field(label: str, key: str, hint: str = "") -> None:
            tk.Label(wrap, text=label, bg=PANEL, fg=FG, anchor="w",
                     font=("Segoe UI", 9, "bold")).pack(fill="x", pady=(10, 2))
            entry = tk.Entry(wrap, textvariable=self.vars[key], bg="#2a2d38", fg=FG,
                             insertbackground=FG, relief="flat")
            entry.pack(fill="x", ipady=4)
            self._field_widgets[key] = entry
            if hint:
                tk.Label(wrap, text=hint, bg=PANEL, fg=MUTED, anchor="w",
                         font=("Segoe UI", 8), wraplength=400,
                         justify="left").pack(fill="x", pady=(2, 0))

        field(t("set.trainer"), "trainer_name")
        tk.Label(wrap, text=t("set.trainer_id"), bg=PANEL, fg=FG, anchor="w",
                 font=("Segoe UI", 9, "bold")).pack(fill="x", pady=(10, 2))
        identity_row = tk.Frame(wrap, bg=PANEL)
        identity_row.pack(fill="x")
        trainer_id = (self.app.multiplayer.identity.trainer_id
                      if self.app.multiplayer is not None else "—")
        trainer_box = tk.Entry(
            identity_row, bg="#23262f", fg=MUTED, relief="flat",
            font=("Consolas", 8))
        trainer_box.insert(0, trainer_id)
        trainer_box.configure(state="readonly", readonlybackground="#23262f")
        trainer_box.pack(side="left", fill="x", expand=True, ipady=3)
        _action(identity_row, t("trade.copy"),
                lambda value=trainer_id: self._copy_value(value), True).pack(
                    side="left", padx=(6, 0))
        tk.Label(wrap, text=t("set.trainer_id_hint"), bg=PANEL, fg=MUTED,
                 anchor="w", font=("Segoe UI", 8), wraplength=620,
                 justify="left").pack(fill="x", pady=(2, 0))
        field(t("set.refresh"), "refresh_minutes")
        field(t("set.block"), "block_limit_tokens", t("set.block.hint"))
        field(t("set.anchor"), "block_anchor", t("set.anchor.hint"))
        field(t("set.week"), "weekly_limit_tokens")
        field(t("set.weekreset"), "week_anchor", t("set.weekreset.hint"))
        field(t("set.petsize"), "pet_size")

        for key, text in (
            ("show_cost", t("set.show_cost")),
            ("show_percent", t("set.show_percent")),
            ("floating_pet", t("set.pet")),
            ("auto_local_sync", t("sync.auto")),
        ):
            tk.Checkbutton(
                wrap, text=text, variable=self.vars[key], bg=PANEL, fg=FG,
                selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
                anchor="w", font=("Segoe UI", 9), highlightthickness=0, bd=0,
            ).pack(fill="x", pady=(8, 0))

        tk.Label(wrap, text=t("set.language"), bg=PANEL, fg=FG, anchor="w",
                 font=("Segoe UI", 9, "bold")).pack(fill="x", pady=(12, 2))
        langs = tk.Frame(wrap, bg=PANEL)
        langs.pack(fill="x")
        for value, text in (("ko", "한국어"), ("en", "English")):
            tk.Radiobutton(
                langs, text=text, value=value, variable=self.vars["language"],
                bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL,
                activeforeground=FG, font=("Segoe UI", 9), highlightthickness=0, bd=0,
            ).pack(side="left", padx=(0, 12))

        # Showing the path makes it obvious which save is in play — sandboxed
        # launchers can silently redirect %LOCALAPPDATA% elsewhere.
        tk.Label(wrap, text=t("set.datadir"), bg=PANEL, fg=FG, anchor="w",
                 font=("Segoe UI", 9, "bold")).pack(fill="x", pady=(14, 2))
        path_box = tk.Entry(wrap, bg="#23262f", fg=MUTED, insertbackground=FG,
                            relief="flat", font=("Consolas", 8))
        path_box.insert(0, str(self.app.dir))
        path_box.configure(state="readonly", readonlybackground="#23262f")
        path_box.pack(fill="x", ipady=3)

        tk.Button(wrap, text=t("set.save"), command=self._save_settings, bg=ACCENT,
                  fg="#1a1a1a", relief="flat", font=("Segoe UI", 10, "bold"),
                  cursor="hand2").pack(fill="x", pady=(18, 0), ipady=6)
        self.settings_msg = tk.Label(wrap, text="", bg=PANEL, fg=GOOD,
                                     font=("Segoe UI", 9))
        self.settings_msg.pack(fill="x", pady=(8, 0))
        self._select_settings_section("general")

    def _select_settings_section(self, section: str) -> None:
        sync = section == "sync"
        (self.settings_sync if sync else self.settings_general).tkraise()
        self.settings_general_button.configure(
            bg="#181a21" if sync else "#2a2d38",
            fg=MUTED if sync else FG)
        self.settings_sync_button.configure(
            bg="#2a2d38" if sync else "#181a21",
            fg=FG if sync else MUTED)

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
            self.app.multiplayer.rename_this_device(updated.trainer_name)
        set_lang(updated.language)
        self._retitle()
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
                widget.configure(bg="#4a2b2b" if key in errors else "#2a2d38")
            except tk.TclError:
                pass

    def _settings_error(self, message: str) -> None:
        self.settings_msg.configure(text=message, fg="#e0665f")

    def _copy_value(self, value: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(value)

    def _retitle(self) -> None:
        """Re-label window chrome after a language change."""
        self.title(t("app.title"))
        for button, (_frame, key) in zip(self._nav_buttons, self._tabs):
            button.configure(text=t(key))
        self.cost_note.configure(text=t("home.cost_note"))
        self.settings_general_button.configure(text=t("tab.settings"))
        self.settings_sync_button.configure(text=t("tab.sync"))

    # ---- rendering -------------------------------------------------

    def show(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def hide(self) -> None:
        if self._trade_needs_exit_confirmation():
            if not self._confirm_trade_exit():
                return
            self.app.trade.cancel()
            self.trade_code.set("")
        self.withdraw()

    def render(self, events: list[str]) -> None:
        app, snap, game = self.app, self.app.snapshot, self.app.game
        lang = app.config.language

        if app.error:
            self.name_lbl.configure(text=t("common.problem"))
            self.sub_lbl.configure(text=app.error)
            return
        if not app.ready:
            return

        c = game.companion
        if c.hatched and c.species_id is not None:
            species = app.dex.species[c.species_id]
            self.sprite.show(c.species_id, c.shiny)
            star = " ✨" if c.shiny else ""
            self.name_lbl.configure(text=f"{species.name(lang)}{star}")
            self.sub_lbl.configure(text=t("home.subtitle", rarity=tr_rarity(c.rarity),
                                          nature=tr_nature(c.nature)))
            names = " → ".join(app.dex.species[s].name(lang) for s in c.path)
            self.line_lbl.configure(text=t("home.line", names=names))
        else:
            self.sprite.show(None, False)
            self.name_lbl.configure(text=t("egg.name"))
            self.sub_lbl.configure(text=t("egg.hint"))
            self.line_lbl.configure(text="")

        progress, goal = game.progress(snap.lifetime_tokens), game.goal()
        pct = min(progress / max(1, goal), 1.0)
        self.grow_bar["value"] = pct * 100
        step = t("step.hatch") if not c.hatched else (
            t("step.evolve") if c.stage < len(c.path) - 1 else t("step.graduate")
        )
        self.grow_lbl.configure(text=t(
            "home.progress", done=compact(progress), goal=compact(goal), step=step))

        self._render_scope_chips(snap)
        st = snap.scope(self._scope)

        self.today_lbl.configure(text=compact(st.today_tokens))
        self.today_sub.configure(
            text=t("home.today", cost=f"{st.today_cost:,.2f}") if st.priced
            else t("home.today.nocost"))

        self.block_bar["value"] = st.block_percent * 100
        self.week_bar["value"] = st.week_percent * 100
        self._paint_meters(st)
        # Say plainly whether the percentages are the agent's own numbers.
        self.meter_note.configure(
            text=t("meter.official") if st.official else t("meter.budget"))

        self.burn_lbl.configure(text=t(
            "home.burn", rate=compact(int(st.burn_per_hour)), eta=st.eta()))
        self.totals_lbl.configure(text=t(
            "home.totals",
            w=compact(st.week_tokens), wc=f"{st.week_cost:,.2f}",
            m=compact(st.month_tokens), mc=f"{st.month_cost:,.2f}",
            a=compact(st.lifetime_tokens), ac=f"{st.lifetime_cost:,.2f}"))
        if snap.no_logs:
            # Nothing to track yet — say why, or the egg looks broken.
            self.event_lbl.configure(text=t("hint.nologs"), fg=MUTED)
        elif events:
            self.event_lbl.configure(text="\n".join(events[-3:]), fg=GOOD)

        self._images.clear()
        self._render_pokedex()
        self._render_bag()
        self._render_shop()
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

        Hidden entirely when only one agent is present — there is nothing to
        switch between.
        """
        for child in self.scope_row.winfo_children():
            child.destroy()
        if len(snap.providers) < 2:
            return
        options = [(ALL, t("scope.all"))] + list(snap.providers)
        for name, label in options:
            selected = self._scope == name
            tk.Button(
                self.scope_row, text=label,
                command=lambda n=name: self._set_scope(n),
                bg=ACCENT if selected else "#2a2d38",
                fg="#1a1a1a" if selected else MUTED,
                relief="flat", cursor="hand2", font=("Segoe UI", 8, "bold"),
                padx=10, pady=2,
            ).pack(side="left", padx=(0, 5))

    def _set_scope(self, name: str) -> None:
        self._scope = name
        self.render([])

    # ---- pokedex / bag / shop --------------------------------------

    def _clear(self, frame: tk.Frame) -> None:
        for child in frame.winfo_children():
            child.destroy()

    def _sprite_label(self, parent, species_id, shiny, size, bg,
                      image_store=None, cached_only=False):
        """A static sprite, or a dim placeholder while it is still downloading."""
        img = (self.app.still_cached(species_id, shiny, size) if cached_only
               else self.app.still(species_id, shiny, size))
        if img is None:
            return tk.Frame(parent, width=size, height=size, bg=bg)
        photo = ImageTk.PhotoImage(img)
        (self._images if image_store is None else image_store).append(photo)
        # Tk does not own PhotoImage references, hence the dedicated stores.
        return tk.Label(parent, image=photo, bg=bg, bd=0, highlightthickness=0)

    def _icon_label(self, parent, item_key, size, bg):
        img = self.app.item_image(item_key, size)
        if img is None:
            return tk.Frame(parent, width=size, height=size, bg=bg)
        photo = ImageTk.PhotoImage(img)
        self._images.append(photo)
        return tk.Label(parent, image=photo, bg=bg, bd=0, highlightthickness=0)

    def _scrollable(self, parent):
        """A vertically scrollable panel; returns the frame to fill."""
        canvas = tk.Canvas(parent, bg=PANEL, highlightthickness=0, bd=0)
        bar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=PANEL)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def on_config(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(window, width=canvas.winfo_width())
            # Only show the scrollbar when there is something to scroll to.
            if inner.winfo_reqheight() > canvas.winfo_height():
                if not bar.winfo_ismapped():
                    bar.pack(side="right", fill="y")
            elif bar.winfo_ismapped():
                bar.pack_forget()

        inner.bind("<Configure>", on_config)
        canvas.bind("<Configure>", on_config)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)

        def wheel(event):
            canvas.yview_scroll(-1 * (event.delta // 120), "units")

        # Bind the wheel only while the pointer is over this panel. A global
        # bind_all would also fire for other panels — including destroyed ones
        # left over from a previous render.
        def grab_wheel(_e=None):
            canvas.bind_all("<MouseWheel>", wheel)

        def release_wheel(_e=None):
            canvas.unbind_all("<MouseWheel>")

        for w in (canvas, inner):
            w.bind("<Enter>", grab_wheel)
            w.bind("<Leave>", release_wheel)
        canvas.bind("<Destroy>", release_wheel)
        return inner

    def _rarity_chips(self, parent, counts) -> None:
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", pady=(6, 10))
        for key in reversed(RARITY_ORDER):
            tk.Label(row, text="\u25cf", bg=PANEL, fg=RARITY_COLOR[key],
                     font=("Segoe UI", 8)).pack(side="left")
            tk.Label(row, text=f"{tr_rarity(key)} {counts.get(key, 0)}", bg=PANEL,
                     fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=(2, 12))

    # ---- pokedex ---------------------------------------------------

    def _render_pokedex(self) -> None:
        self._clear(self.dex_tab)
        wrap = tk.Frame(self.dex_tab, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        switch = tk.Frame(wrap, bg=PANEL)
        switch.pack(fill="x")
        for view, key in (("dex", "dex.tab.dex"), ("log", "dex.tab.log")):
            selected = self._dex_view == view
            tk.Button(
                switch, text=t(key), command=lambda v=view: self._set_dex_view(v),
                bg=ACCENT if selected else "#2a2d38",
                fg="#1a1a1a" if selected else MUTED,
                relief="flat", cursor="hand2", font=("Segoe UI", 9, "bold"),
                padx=12, pady=3,
            ).pack(side="left", padx=(0, 6))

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
                 font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x")
        self._rarity_chips(parent, counts)

        if owned:
            bar = tk.Frame(parent, bg=PANEL)
            bar.pack(fill="x", pady=(0, 8))
            pinned = app.config.pinned_species
            sp = app.dex.species.get(pinned) if pinned else None
            if sp is not None:
                tk.Label(bar, text=t("dex.pin.current",
                                     name=sp.name(app.config.language)),
                         bg=PANEL, fg=ACCENT, font=("Segoe UI", 8, "bold"),
                         anchor="w").pack(side="left")
                tk.Button(bar, text=t("dex.pin.clear"),
                          command=lambda: self._toggle_pin(pinned),
                          bg="#2a2d38", fg=MUTED, relief="flat", cursor="hand2",
                          font=("Segoe UI", 8), padx=8).pack(side="right")
            else:
                tk.Label(bar, text=t("dex.pin.hint"), bg=PANEL, fg=MUTED,
                         font=("Segoe UI", 8), anchor="w").pack(side="left")

        if not owned:
            tk.Label(parent, text=t("dex.empty"), bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9), anchor="w").pack(fill="x")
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
                     fg=MUTED, font=("Segoe UI", 9), width=8).pack(side="left")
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
            bg = "#2c2a22" if is_pinned else "#23262f"
            cell = tk.Frame(grid, bg=bg, highlightthickness=2 if is_pinned else 1,
                            highlightbackground=ACCENT if is_pinned
                            else RARITY_COLOR.get(sp.rarity, MUTED))
            cell.grid(row=n // DEX_COLS, column=n % DEX_COLS, padx=3, pady=3, sticky="nsew")
            self._sprite_label(cell, sid, shiny, DEX_SPRITE, bg).pack(pady=(6, 0))
            tk.Label(cell, text=("\u2605 " if is_pinned else "") + f"#{sid}", bg=bg,
                     fg=ACCENT if is_pinned else MUTED,
                     font=("Segoe UI", 7)).pack()
            tk.Label(cell, text=sp.name(app.config.language) + (" \u2728" if shiny else ""),
                     bg=bg, fg=FG, font=("Segoe UI", 8), wraplength=88).pack(pady=(0, 6))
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

        self._persist_config(apply)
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
                 font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x")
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
                     font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=6)

    def _log_row(self, parent, line, upto, shiny, rarity, nature,
                 raising: bool = False, caught_at: str = "") -> None:
        app = self.app
        card = tk.Frame(parent, bg="#23262f")
        card.pack(fill="x", pady=3, padx=(0, 6))

        head = tk.Frame(card, bg="#23262f")
        head.pack(fill="x", padx=8, pady=(6, 0))
        tk.Label(head, text=tr_rarity(rarity), bg=RARITY_COLOR.get(rarity, MUTED),
                 fg="#1a1a1a", font=("Segoe UI", 7, "bold"), padx=5).pack(side="left")
        if raising:
            tk.Label(head, text=t("dex.raising"), bg=ACCENT, fg="#1a1a1a",
                     font=("Segoe UI", 7, "bold"), padx=5).pack(side="left", padx=(4, 0))
        tk.Label(head, text=tr_nature(nature), bg="#23262f", fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="right")

        strip = tk.Frame(card, bg="#23262f")
        strip.pack(fill="x", padx=8, pady=(4, 6))
        for idx, sid in enumerate(line):
            sp = app.dex.species.get(sid)
            if not sp:
                continue
            if idx:
                tk.Label(strip, text="\u2192", bg="#23262f", fg=MUTED,
                         font=("Segoe UI", 9)).pack(side="left", padx=2)
            col = tk.Frame(strip, bg="#23262f")
            col.pack(side="left")
            # Stages not yet reached are shown, but dimmed by the name colour.
            reached = idx <= upto
            self._sprite_label(col, sid, shiny and reached, LOG_SPRITE, "#23262f").pack()
            tk.Label(col, text=sp.name(app.config.language), bg="#23262f",
                     fg=FG if reached else "#555a68", font=("Segoe UI", 7)).pack()
        if caught_at:
            tk.Label(strip, text=caught_at[:10], bg="#23262f", fg="#555a68",
                     font=("Segoe UI", 7)).pack(side="right")

    # ---- bag -------------------------------------------------------

    def _render_bag(self) -> None:
        game = self.app.game
        self._clear(self.bag_tab)
        wrap = tk.Frame(self.bag_tab, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(wrap, text=t("bag.title"), bg=PANEL, fg=FG,
                 font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x", pady=(0, 10))
        self.bag_msg = tk.Label(wrap, text="", bg=PANEL, fg=GOOD,
                                font=("Segoe UI", 9), anchor="w", wraplength=380,
                                justify="left")

        def use(fn):
            def handler():
                msg = fn() or t("bag.none")
                # render() rebuilds this tab, so set the message on the new
                # label afterwards rather than on the one about to be destroyed.
                self.render([])
                self.bag_msg.configure(text=msg)
            return handler

        for key, count, desc, fn in (
            ("rare_candy", game.candies, t("item.rare_candy.desc"),
             lambda: (self.app.multiplayer.use_item(
                 "rare_candy", self.app.snapshot.lifetime_tokens)
                 if self.app.multiplayer else game.use_candy())),
            ("mint", game.mints, t("item.mint.desc"),
             lambda: (self.app.multiplayer.use_item(
                 "mint", self.app.snapshot.lifetime_tokens)
                 if self.app.multiplayer else game.use_mint())),
        ):
            row = tk.Frame(wrap, bg="#2a2d38")
            row.pack(fill="x", pady=4)
            self._icon_label(row, key, ITEM_ICON, "#2a2d38").pack(
                side="left", padx=(10, 8), pady=8)
            text = tk.Frame(row, bg="#2a2d38")
            text.pack(side="left", fill="x", expand=True)
            tk.Label(text, text=f"{t('item.' + key)}  \u00d7{count}", bg="#2a2d38",
                     fg=FG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(text, text=desc, bg="#2a2d38", fg=MUTED,
                     font=("Segoe UI", 8), anchor="w").pack(fill="x")
            _action(row, t("bag.use"), use(fn), enabled=bool(count)).pack(
                side="right", padx=10, pady=6)

        charm = tk.Frame(wrap, bg=PANEL)
        charm.pack(fill="x", pady=(12, 0))
        self._icon_label(charm, "shiny_charm", 24, PANEL).pack(side="left", padx=(0, 6))
        tk.Label(charm, text=t("bag.charms", n=game.shiny_charms,
                               odds=f"{game.shiny_odds():.0f}"),
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), anchor="w").pack(side="left")
        self.bag_msg.pack(fill="x", pady=(10, 0))

    # ---- shop ------------------------------------------------------

    def _render_shop(self) -> None:
        game, snap = self.app.game, self.app.snapshot
        self._clear(self.shop_tab)
        wrap = tk.Frame(self.shop_tab, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        balance = game.currency(snap.lifetime_tokens)
        tk.Label(wrap, text=t("shop.title", balance=compact(balance)),
                 bg=PANEL, fg=FG, font=("Segoe UI", 11, "bold"), anchor="w").pack(
            fill="x", pady=(0, 8))
        self.shop_msg = tk.Label(wrap, text="", bg=PANEL, fg=GOOD,
                                 font=("Segoe UI", 9), anchor="w", wraplength=380,
                                 justify="left")
        self.shop_msg.pack(fill="x", side="bottom", pady=(8, 0))

        inner = self._scrollable(wrap)

        def buy(item):
            def handler():
                msg = (self.app.multiplayer.buy(item, self.app.snapshot.lifetime_tokens)
                       if self.app.multiplayer else
                       game.buy(item, self.app.snapshot.lifetime_tokens))
                self.render([])
                self.shop_msg.configure(text=msg)
            return handler

        for item in ("rare_candy", "mint", "shiny_charm",
                     "egg_plain", "egg_uncommon", "egg_rare"):
            price = SHOP_PRICES[item]
            row = tk.Frame(inner, bg="#2a2d38")
            row.pack(fill="x", pady=3, padx=(0, 6))
            self._icon_label(row, item, ITEM_ICON, "#2a2d38").pack(
                side="left", padx=(10, 8), pady=8)
            text = tk.Frame(row, bg="#2a2d38")
            text.pack(side="left", fill="x", expand=True)
            title = tk.Frame(text, bg="#2a2d38")
            title.pack(fill="x")
            tk.Label(title, text=t(f"item.{item}"), bg="#2a2d38", fg=FG,
                     font=("Segoe UI", 10, "bold")).pack(side="left")
            floor = EGG_FLOORS.get(item)
            if floor:
                tk.Label(title, text=tr_rarity(floor[0]),
                         bg=RARITY_COLOR.get(floor[0], MUTED), fg="#1a1a1a",
                         font=("Segoe UI", 7, "bold"), padx=4).pack(side="left", padx=6)
            tk.Label(text, text=t("shop.price", desc=t(f"item.{item}.desc"),
                                  price=compact(price)),
                     bg="#2a2d38", fg=MUTED, font=("Segoe UI", 8), anchor="w",
                     wraplength=250, justify="left").pack(fill="x")
            _action(row, t("shop.buy"), buy(item), enabled=balance >= price).pack(
                side="right", padx=10, pady=8)


class _Bubble(tk.Toplevel):
    """A small popup anchored to the pet: hover details, or an alert."""

    def __init__(self, master, text: str, accent: bool = False) -> None:
        super().__init__(master)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        border = ACCENT if accent else "#3a3e4a"
        frame = tk.Frame(self, bg=border)
        frame.pack()
        tk.Label(
            frame, text=text, bg=BG, fg=ACCENT if accent else FG,
            font=("Segoe UI", 9, "bold" if accent else "normal"),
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
        self.configure(bg="#010101")
        self.attributes("-transparentcolor", "#010101")

        self.sprite = SpriteView(self, app, size=app.config.pet_size,
                                 matte=True, bg="#010101")
        self.sprite.pack()
        # The pet floats over arbitrary wallpaper and windows, so the caption
        # gets its own opaque chip rather than relying on the desktop behind it.
        self.caption = tk.Label(self, text="", bg=BG, fg=FG,
                                font=("Segoe UI", 9, "bold"), padx=8, pady=2)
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
                              activebackground=ACCENT, activeforeground="#1a1a1a",
                              bd=0, font=("Segoe UI", 9))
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
        self._close_hover()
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
