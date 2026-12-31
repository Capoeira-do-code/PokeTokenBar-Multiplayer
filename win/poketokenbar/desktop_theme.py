"""Small reusable drawing primitives for the native Tk desktop shell."""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from .i18n import t
from .usage import compact

FONT = {"win32": "Segoe UI", "darwin": "Helvetica"}.get(sys.platform, "Sans")
MONO = "Consolas" if sys.platform == "win32" else "Courier"


def _prefers_dark():
    """Read the desktop preference once at launch, without extra dependencies."""
    try:
        if sys.platform == "win32":
            import winreg
            path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return not winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
        if os.environ.get("GTK_THEME"):
            return "dark" in os.environ["GTK_THEME"].lower()
        if sys.platform.startswith("linux") and os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                timeout=.4, capture_output=True, check=False)
            return b"prefer-dark" in result.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return sys.platform == "darwin"


DARK = _prefers_dark()
PANEL = "#1f1f21" if DARK else "#f5f5f7"
GROUP = "#2c2c2e" if DARK else "#ffffff"
NAV = "#28282a" if DARK else "#eeeeef"
EDGE = "#464648" if DARK else "#dedee1"
FIELD = "#363638" if DARK else "#ffffff"
FG = "#f3f3f4" if DARK else "#1d1d1f"
MUTED = "#b1b1b5" if DARK else "#626268"
ACCENT = "#76b7ff" if DARK else "#0062cc"
BLUE = "#4599f8" if DARK else "#0875df"
GOOD = "#71cf88" if DARK else "#207a3b"
DANGER = "#ff978b" if DARK else "#ac2525"
INVALID = "#4a2b2b" if DARK else "#ffe2df"
INK = "#ffffff"
ACTIVE = "#49494e" if DARK else "#ffffff"
TRACK = "#505054" if DARK else "#d7d7da"


def button_theme(root, style):
    """Keep Tk's button focus, disabled state and keyboard handling."""
    if hasattr(root, "_button_backgrounds"):
        return
    root._button_backgrounds = {}

    def surface(color, outside, stroke):
        tile = Image.new("RGB", (72, 72), outside)
        ImageDraw.Draw(tile).rounded_rectangle((0, 0, 71, 71), radius=17,
                                                fill=color, outline=stroke, width=3)
        return ImageTk.PhotoImage(tile.resize((24, 24), Image.Resampling.LANCZOS))

    inset = surface(GROUP, PANEL, EDGE)
    root._button_backgrounds["Inset"] = inset
    style.element_create("Inset.surface", "image", inset, border=9, sticky="nswe")
    style.layout("Inset.TFrame", [("Inset.surface", {"sticky": "nswe", "children": [
        ("Frame.padding", {"sticky": "nswe"})]})])
    style.configure("Network.TMenubutton", foreground=FG, background=ACTIVE, borderwidth=0,
                    arrowcolor=FG, padding=(9, 4), font=(FONT, 9))
    style.map("Network.TMenubutton", background=[("active", EDGE)])
    style.configure("Trade.Horizontal.TProgressbar", troughcolor=TRACK, background=BLUE,
                    lightcolor=BLUE, darkcolor=BLUE, borderwidth=0, thickness=5)

    for role, bg, fg, hover in (
            ("Primary", "#086bd4", INK, "#0058b8"),
            ("Secondary", ACTIVE, FG, EDGE),
            ("Success", "#086bd4", INK, "#0058b8"),
            ("Scope", PANEL, MUTED, EDGE),
            ("ScopeActive", ACTIVE, ACCENT, ACTIVE),
            ("GroupScope", GROUP, MUTED, EDGE),
            ("GroupScopeActive", ACTIVE, ACCENT, ACTIVE),
            ("GroupPrimary", "#086bd4", INK, "#0058b8"),
            ("GroupSecondary", ACTIVE, FG, EDGE),
            ("GroupSuccess", "#086bd4", INK, "#0058b8"),
            ("Rail", NAV, FG, EDGE),
            ("RailActive", ACTIVE, ACCENT, ACTIVE),
            ("Icon", NAV, FG, EDGE),
            ("IconActive", ACTIVE, ACCENT, ACTIVE)):
        name = role + ".TButton"
        is_nav = role.startswith(("Rail", "Icon"))
        style.configure(name, background=bg, foreground=fg, anchor="center",
                        font=(FONT, 9), borderwidth=0,
                        padding=(5, 5) if is_nav else (10, 4), relief="flat",
                        focuscolor=BLUE, width=0)
        style.map(name, foreground=[("disabled", MUTED), ("active", fg)])
        outside = NAV if is_nav else GROUP if role.startswith("Group") else PANEL
        normal = surface(bg, outside, EDGE if role.endswith(("Secondary", "ScopeActive")) and not DARK else bg)
        over = surface(hover, outside, hover)
        disabled = surface(EDGE, outside, EDGE)
        root._button_backgrounds[role] = (normal, over, disabled)
        element = role + ".surface"
        style.element_create(element, "image", normal, ("disabled", disabled),
                             ("active", over), border=7, padding=0, sticky="nswe")
        style.layout(name, [(element, {"sticky": "nswe", "children": [
            ("Button.focus", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})]})])


def inset_group(parent, *, padx=12, pady=10, margin=0):
    """Themed nine-slice border. The inner frame still uses native layout."""
    surface = ttk.Frame(parent, style="Inset.TFrame", padding=(padx, pady))
    surface.pack(fill="x", pady=margin)
    content = tk.Frame(surface, bg=GROUP)
    content.pack(fill="x")
    return content


class ProgressRing(tk.Label):
    """A stable ring around a separate, independently animated sprite."""

    def __init__(self, parent, size=88):
        super().__init__(parent, bg=parent["bg"], bd=0, highlightthickness=0)
        self.size = size
        self.ratio = None
        self.set(0)

    def set(self, ratio):
        ratio = max(0, min(1, ratio))
        if self.ratio == ratio:
            return
        self.ratio = ratio
        scale = 4
        side = self.size * scale
        width = 4 * scale
        bounds = (3, 3, side - 4, side - 4)
        image = Image.new("RGB", (side, side), self["bg"])
        draw = ImageDraw.Draw(image)
        draw.ellipse(bounds, outline=TRACK, width=width)
        if ratio > 0:
            draw.arc(bounds, -90, ratio * 360 - 90, fill=BLUE, width=width)
        self.artwork = ImageTk.PhotoImage(image.resize((self.size, self.size), Image.Resampling.LANCZOS))
        self.configure(image=self.artwork)


def action_button_options(enabled: bool) -> dict:
    """Return the shared action-button styling without constraining its text.

    The old helper forced every action to five characters wide.  That happened
    to suit the pager arrows, but clipped labels such as "Export portable save"
    and "Approve preview".  Internal padding gives both short and translated
    labels a proper hit target while letting Tk request the width they need.
    """
    return {
        "padding": (11, 5),
        "cursor": "hand2" if enabled else "arrow",
        "state": "normal" if enabled else "disabled",
        "takefocus": True,
    }


def action_button(parent, text, command, enabled=True, *, secondary=False):
    group = "Group" if parent.cget("bg") == GROUP else ""
    role = "Secondary" if secondary else "Primary"
    return ttk.Button(parent, text=text, command=command,
                      style=group + role + ".TButton",
                      **action_button_options(enabled))


def enable_button(button, enabled, *, secondary=False, color=ACCENT):
    style = "Secondary" if secondary else ("Success" if color == GOOD else "Primary")
    if button.master.cget("bg") == GROUP:
        style = "Group" + style
    button.configure(state="normal" if enabled else "disabled",
                     cursor="hand2" if enabled else "arrow", style=style + ".TButton")


def text_block(parent, text="", *, color=MUTED, size=9, bold=False, **kw):
    """Wrap at the actual available width, including after a DPI change."""
    label = tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                     font=(FONT, size, "bold" if bold else "normal"),
                     anchor="w", justify="left", bd=0, padx=0, pady=0,
                     wraplength=460, **kw)

    def wrap(event):
        if event.width > 8 and int(label["wraplength"]) != event.width - 4:
            label.configure(wraplength=event.width - 4)

    label.bind("<Configure>", wrap)
    return label


class DailyChart(tk.Canvas):
    """Seven local days. Point to a bar or use arrow keys to inspect exact usage."""

    def __init__(self, parent):
        super().__init__(parent, bg=parent["bg"], bd=0, highlightthickness=1,
                         highlightbackground=parent["bg"], highlightcolor=BLUE,
                         height=107, width=1, takefocus=True)
        self._data = None
        self._selected = None
        self.bind("<Configure>", self._draw)
        self.bind("<Motion>", self._inspect)
        self.bind("<Leave>", self._clear)
        self.bind("<FocusOut>", self._clear)
        self.bind("<Escape>", self._clear)
        self.bind("<Right>", lambda _: self._shift(1))
        self.bind("<Left>", lambda _: self._shift(-1))
        self.bind("<Button-1>", self._focus_day)

    def _focus_day(self, event):
        self.focus_set()
        self._inspect(event)

    def show(self, tokens, weekday):
        data = (tuple(tokens), weekday, t("home.weekdays"))
        if data != self._data:
            self._data = data
            self._draw()

    def _inspect(self, event):
        position = min(6, max(0, int(7 * event.x / max(1, self.winfo_width()))))
        if self._selected != position:
            self._selected = position
            self._draw()

    def _clear(self, _event):
        self._selected = None
        self._draw()

    def _shift(self, delta):
        if self._selected is None:
            self._selected = 6 if delta < 0 else 0
        else:
            self._selected = (self._selected + delta) % 7
        self._draw()

    def _draw(self, _event=None):
        if self._data is None:
            return

        self.delete("all")
        amounts, today, labels = self._data
        weekdays = labels.split()
        ceiling = max(1, max(amounts))
        step = self.winfo_width() / 7
        floor = self.winfo_height() - 24
        self.create_line(0, floor, self.winfo_width(), floor, fill=EDGE)
        for line in (1, 2):
            y = floor - round((floor - 30) * line/2)
            self.create_line(0, y, self.winfo_width(), y, fill=EDGE, dash=(3, 5))
        for i, amount in enumerate(amounts):
            x = (i + 0.5) * step
            inspect_day = self._selected == i
            width = max(4, min(22, round(step * 0.38)))
            if amount:
                top = floor - max(1, round((floor - 30) * amount / ceiling))
                highlighted = inspect_day if self._selected is not None else i == 6
                tint = BLUE if highlighted else ("#6886a9" if DARK else "#9ebadd")
                left = round(x - width/2)
                right = left + width
                r = min(4, (floor - top) / 2)
                self.create_polygon(left, floor, left, floor, left, top + r, left, top,
                                    left + r, top, right - r, top, right, top, right, top + r,
                                    right, floor, right, floor, smooth=True, width=0,
                                    fill=tint, tags="daily_bar")
            if amount and self._selected is None:
                label = self.create_text(x, top - 12, text=compact(amount),
                                         font=(FONT, 9), fill=FG)
                # Keep the horizontal grid from running through the labels.
                x1, y1, x2, y2 = self.bbox(label)
                self.create_rectangle(x1-2, y1, x2+2, y2, width=0, fill=self["bg"])
                self.tag_raise(label)
            self.create_text(x, floor + 15, text=weekdays[(today + i - 6) % 7],
                             font=(FONT, 9),
                             fill=ACCENT if inspect_day or i == 6 else MUTED)
        if self._selected is not None:
            i = self._selected
            day = weekdays[(today + i - 6) % 7]
            self.create_text(self.winfo_width() / 2, 13, anchor="center",
                             text=t("home.day_detail", day=day, amount=f"{amounts[i]:,}"), fill=ACCENT,
                             font=(FONT, 10, "bold"), tags="exact")


class UsageMeter(tk.Canvas):
    """A thin track with rounded ends and a distinct empty state."""

    def __init__(self, parent, color):
        super().__init__(parent, bg=parent["bg"], width=1, height=7, bd=0,
                         highlightthickness=0)
        self.color = color
        self.value = 0
        self.bind("<Configure>", self._draw)

    def set(self, ratio):
        self.value = min(1.0, max(0.0, ratio))
        self._draw()

    def _draw(self, _event=None):
        self.delete("all")
        width = self.winfo_width() - 8
        self.create_line(4, 4, 4 + width, 4, fill=TRACK, width=6, capstyle="round")
        if self.value > 0:
            self.create_line(4, 4, 4 + round(width*self.value), 4, fill=self.color,
                             width=6, capstyle="round")


def glyph(key, color, size=19):
    """Draw the seven navigation symbols at high resolution for crisp edges."""
    scale = 4
    image = Image.new("RGBA", (24 * scale, 24 * scale))
    draw = ImageDraw.Draw(image)

    def line(*points):
        draw.line([p * scale for p in points], fill=color, width=7, joint="curve")

    def box(x, y, right, bottom):
        draw.rounded_rectangle((x*scale, y*scale, right*scale, bottom*scale),
                               radius=7, outline=color, width=7)

    if key == "header.info":
        draw.ellipse((2*scale, 2*scale, 22*scale, 22*scale), outline=color, width=7)
        line(12, 11, 12, 18)
        line(12, 6, 12, 9)
    elif key == "header.refresh":
        draw.arc((3*scale, 3*scale, 21*scale, 21*scale), 0, 305, fill=color, width=7)
        line(12, 5, 18, 5, 18, 0)
    elif key == "tab.home":
        line(2, 11, 12, 3, 22, 11)
        line(5, 9, 5, 21, 10, 21, 10, 14, 14, 14, 14, 21, 19, 21, 19, 9)
    elif key == "tab.pokedex":
        for x in (3, 14):
            for y in (3, 14):
                box(x, y, x + 7, y + 7)
    elif key == "tab.bag":
        box(4, 6, 20, 21)
        line(9, 6, 9, 3, 15, 3, 15, 6)
        box(7, 12, 17, 18)
    elif key == "tab.shop":
        line(2, 4, 5, 4, 8, 16, 19, 16, 22, 8, 6, 8)
        line(8, 20, 11, 20)
        line(16, 20, 19, 20)
    elif key == "tab.trade":
        line(3, 7, 21, 7)
        line(16, 2, 21, 7, 16, 12)
        line(21, 17, 3, 17)
        line(8, 12, 3, 17, 8, 22)
    elif key == "tab.transfer":
        box(4, 3, 20, 21)
        line(8, 4, 8, 10, 16, 10, 16, 4)
        line(8, 20, 8, 15, 16, 15, 16, 20)
    elif key == "tab.settings":
        for x, y in ((8, 6), (16, 12), (10, 18)):
            line(2, y, x-2, y)
            line(x+2, y, 22, y)
            box(x-2, y-2, x+2, y+2)
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS))
