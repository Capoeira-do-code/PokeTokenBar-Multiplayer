"""One shared invitation per trade. Only the creator chooses the network."""

import time
import tkinter as tk
from tkinter import ttk

from .desktop_theme import (ACCENT, BLUE, DANGER, EDGE, FG, FIELD, FONT, GOOD, MONO,
                            GROUP, MUTED, PANEL, action_button, enable_button, glyph,
                            inset_group, text_block)
from .i18n import t


def code_problem(code):
    # Multiplayer is optional. Only load its dependencies when it is available.
    from .interop import invite

    if len(code) > 1024:
        return "trade.invalid_code"
    try:
        payload = invite.decode(code)
    except ValueError:
        return "trade.invalid_code"
    if payload.kind != invite.KIND_TRADE:
        return "trade.sync_code"
    if payload.protocol_version != invite.PROTOCOL_VERSION:
        return "trade.invalid_code"
    if payload.is_expired():
        return "trade.expired"
    return None


class TradePanel(tk.Frame):
    def __init__(self, parent, app, cancel):
        super().__init__(parent, bg=PANEL)
        self.app = app
        self.code = tk.StringVar()
        self.network = tk.StringVar(value="remote")
        self.error = ""
        self._issued_code = ""
        self._expires = 0
        self._copied_until = 0
        self._visible = None
        self.lobby = self._page("title", "help")
        self.preparing = self._page("preparing", "preparing_hint")
        self.share = self._page("share", "share_help")
        self._build_lobby()
        self.progress = ttk.Progressbar(self.preparing, mode="indeterminate", style="Trade.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 20))
        self._build_share()

        self.footer = tk.Frame(self, bg=PANEL)
        self.footer.pack(fill="x", pady=(6, 4))
        self.cancel = action_button(self.footer, t("trade.cancel"), cancel, secondary=True)
        self.again = action_button(self.footer, t("trade.new"), self._again)
        self.status = text_block(self.footer, color=GOOD, bold=True)
        self.status.pack(side="left", fill="x", expand=True)
        self.render()

    def _page(self, title, detail):
        page = tk.Frame(self, bg=PANEL)
        row = tk.Frame(page, bg=PANEL)
        row.pack(fill="x", pady=(5, 16))
        icon = tk.Label(row, bg=PANEL)
        icon.image = glyph("tab.trade", ACCENT, 32)
        icon.configure(image=icon.image)
        icon.pack(side="left", padx=(0, 12))
        copy = tk.Frame(row, bg=PANEL)
        copy.pack(side="left", fill="x", expand=True)
        text_block(copy, t("trade." + title), color=FG, size=14, bold=True).pack(fill="x")
        text_block(copy, t("trade." + detail), size=10).pack(fill="x", pady=(4, 0))
        return page

    def _build_lobby(self):
        body = inset_group(self.lobby, padx=15, pady=14)
        text_block(body, t("trade.have"), color=FG, size=11, bold=True).pack(fill="x")
        text_block(body, t("trade.paste_hint")).pack(fill="x", pady=(4, 8))
        row = tk.Frame(body, bg=GROUP)
        row.pack(fill="x")
        self.entry = tk.Entry(row, textvariable=self.code, bg=FIELD, fg=FG, width=8,
                              insertbackground=FG, font=(MONO, 10), relief="flat",
                              highlightthickness=1, highlightbackground=EDGE, highlightcolor=BLUE,
                              exportselection=False)
        self.entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.paste = action_button(row, t("trade.paste"), self._paste, secondary=True)
        self.paste.pack(side="left", padx=8)
        self.submit = action_button(row, t("trade.join"), lambda: self.start("join"), False)
        self.submit.pack(side="left")
        self.entry.bind("<Return>", lambda _: self.submit.invoke())
        self.code.trace_add("write", self._edited)
        self.input_error = text_block(body, color=DANGER)
        self.input_row = row
        tk.Frame(body, bg=EDGE, height=1).pack(fill="x", pady=16)
        row = tk.Frame(body, bg=GROUP)
        row.pack(fill="x")
        self.generate = action_button(row, t("trade.generate"), lambda: self.start(self.network.get()))
        self.generate.pack(side="right", padx=(8, 0))
        self.options = ttk.Menubutton(row, takefocus=True, style="Network.TMenubutton")
        choices = tk.Menu(self.options, tearoff=False)
        for option in ("remote", "lan"):
            choices.add_radiobutton(label=t("trade." + option), variable=self.network, value=option)
        self.options.configure(menu=choices)
        self.options.pack(side="right")
        text_block(row, t("trade.need"), color=FG, size=11, bold=True).pack(
            side="left", fill="x", expand=True)
        self.network_hint = text_block(body)
        self.network_hint.pack(fill="x", pady=(7, 0))
        self.network.trace_add("write", self._network_changed)
        self._network_changed()
        text_block(self.lobby, t("trade.visibility")).pack(fill="x", pady=(20, 0))

    def _network_changed(self, *_):
        key = "trade." + self.network.get()
        self.options.configure(text=t(key))
        self.network_hint.configure(text=t(key + "_hint"))

    def _build_share(self):
        row = inset_group(self.share, padx=15, pady=14)
        self.copy = action_button(row, t("trade.copy"), self._copy)
        self.copy.pack(side="right", padx=(8, 0))
        self.preview = text_block(row, color=FG)
        self.preview.configure(font=(MONO, 11))
        self.preview.pack(fill="x")
        self.timer = text_block(row)
        self.timer.pack(fill="x", pady=(6, 0))
        text_block(self.share, t("trade.instructions"), color=FG, size=10).pack(fill="x", pady=18)
        tk.Frame(self.share, bg=EDGE, height=1).pack(fill="x", pady=(0, 6))

    def _edited(self, *_):
        self.input_error.pack_forget()
        self.error = ""
        enable_button(self.submit, bool(self.code.get().strip()))
        if self._visible is self.lobby:
            self.status.configure(text="")

    def _input_problem(self, reason):
        self.input_error.configure(text=t(reason))
        self.input_error.pack(fill="x", after=self.input_row, pady=(5, 0))
        self.entry.focus_set()

    def _paste(self):
        try:
            code = self.clipboard_get().strip()
        except tk.TclError:
            code = ""
        if code:
            self.code.set(code)
            self.entry.xview_moveto(0)
        else:
            self._input_problem("trade.clipboard_empty")
            return
        self.entry.focus_set()
        self.render()

    def _copy(self):
        # The other trainer may have joined between two UI refreshes.
        if (self._issued_code and self.app.trade.snapshot().code == self._issued_code
                and self._expires > time.time()):
            self.clipboard_clear()
            self.clipboard_append(self._issued_code)
            self._copied_until = time.monotonic() + 2
        self.render()

    def _again(self):
        if not self.app.trade.is_active():
            self.app.trade.close()
            self.error = ""
            self.render()

    def start(self, mode):
        if self.app.trade.is_active() or (self.app.sync and self.app.sync.is_active()):
            self.render()
            return
        try:
            if mode == "lan":
                self.app.trade.host_lan()
            elif mode == "remote":
                self.app.trade.host_remote_async()
            else:
                code = self.code.get().strip()
                problem = code_problem(code)
                if problem:
                    self._input_problem(problem)
                    return
                self.app.trade.join(code)
            self.code.set("")
        except Exception as exc:
            self.error = str(exc)
        self.render()

    def _show(self, page, message="", color=MUTED, *, cancel=False, again=False):
        if self._visible is not page:
            if self._visible is self.preparing:
                self.progress.stop()
            if page is self.preparing:
                self.progress.start(30)
            if self._visible is not None:
                self._visible.pack_forget()
            if page is not None:
                page.pack(fill="x", before=self.footer)
            self._visible = page
            self.master.viewport.yview_moveto(0)
        for button, visible in ((self.cancel, cancel), (self.again, again)):
            if visible:
                button.pack(side="right", before=self.status, padx=(8, 0))
            else:
                button.pack_forget()
        self.status.configure(text=message, fg=color)

    def render(self, snap=None):
        if self.app.trade is None or not self.app._multiplayer_initialized:
            problem = self.app.multiplayer_error or self.app.error
            self._show(None, problem or t("common.loading"), DANGER if problem else MUTED)
            return
        snap = snap or self.app.trade.snapshot()
        active = self.app.trade.is_active()
        if snap.code != self._issued_code:
            from .interop import invite
            self._issued_code = snap.code
            self._copied_until = 0
            self._expires = invite.decode(snap.code).expires_at if snap.code else 0
            self.preview.configure(text=snap.code[:17] + "…" + snap.code[-9:] if snap.code else "")
        if snap.committed:
            self._show(None, t("trade.committed"), GOOD, again=not active)
        elif active and snap.code:
            secs = max(0, self._expires - int(time.time()))
            self.timer.configure(text=t("trade.expires", remaining=f"{secs//60}:{secs%60:02}"))
            self.copy.configure(text=t("trade.copied" if time.monotonic() < self._copied_until else "trade.copy"))
            enable_button(self.copy, secs > 0)
            self._show(self.share, t("trade.wait"), cancel=True)
        elif active and snap.status in ("Starting cloudflared Quick Tunnel", "Checking public connection…"):
            self._show(self.preparing, t(snap.status), cancel=True)
        elif active:
            connected = snap.connected and snap.status == "Connected"
            message = t("Connected") + "  ·  " + snap.peer_name if connected else t(snap.status)
            self._show(None, message, GOOD if connected else MUTED, cancel=not snap.self_confirmed)
        elif self.app.sync and self.app.sync.is_active():
            self._show(None, t("trade.sync_busy"))
        else:
            error = self.error or snap.error
            if error == "The one-time trade code expired.":
                error = t("trade.regenerate")
            if error == "Cloudflare has temporarily limited new connections. Wait before generating another code.":
                error = t("trade.rate_limited")
            if error == "The public connection is not ready. Generate a new code.":
                error = t("trade.unreachable")
            notice = t(snap.status) if snap.status == "Cancelled by the other trainer" else ""
            self._show(self.lobby, error or notice, DANGER if error else MUTED)
