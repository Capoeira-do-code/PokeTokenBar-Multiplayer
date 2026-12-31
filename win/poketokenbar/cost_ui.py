"""Drill down from Home without replacing the active agent or its token view."""
from __future__ import annotations

import tkinter as tk

from .desktop_theme import (ACCENT, EDGE, FG, GROUP, PANEL, FONT, MUTED, action_button,
                            inset_group, text_block)
from .i18n import t
from .usage import CostReport


def money(amount: float, report=None, known=True):
    if (report and report.unknown and not report.known) or (report is None and not known):
        return t("home.no_estimate")
    label = "< $0.01" if 0 < amount < .01 else f"${amount:,.2f}"
    return label + (" *" if report and report.unknown else "")


class CostPanel(tk.Frame):
    def __init__(self, owner):
        super().__init__(owner.home, bg=PANEL)
        self.owner = owner
        self.period = "today"
        self.last = None
        header = tk.Frame(self, bg=PANEL)
        header.pack(fill="x", padx=18, pady=(13, 0))
        action_button(header, "‹  " + t("tab.home"), owner.close_costs, secondary=True).pack(side="left")
        self.reload = action_button(header, t("cost.refresh"), self.refresh, secondary=True)
        self.reload.pack(side="right")
        text_block(header, t("cost.title"), color=FG, size=12, bold=True).pack(
            side="left", fill="x", expand=True, padx=14)
        tabs = tk.Frame(self, bg=PANEL)
        tabs.pack(fill="x", padx=18, pady=(12, 0))
        self.buttons = {}
        for i, (key, text) in enumerate((("today", "home.today_label"), ("week", "meter.week"),
                                        ("month", "home.month"), ("lifetime", "home.lifetime"))):
            tabs.columnconfigure(i, weight=1, uniform="period")
            button = action_button(tabs, t(text), lambda k=key: self.select(k), secondary=True)
            button.grid(row=0, column=i, padx=2, sticky="ew")
            self.buttons[key] = button
        self.body = owner._page(self)

    def refresh(self):
        self.owner.app.refresh_prices()
        self.reload.configure(text=t("common.loading"))

    def select(self, period):
        self.period = period
        self.body.viewport.yview_moveto(0)
        self.render()

    def render(self):
        app = self.owner.app
        snap = app.snapshot
        stats = snap.scope(self.owner._scope)
        feed = app.prices
        signature = (snap.refreshed_at, self.owner._scope, self.period, feed.date, feed.offline, feed.fetching)
        self.reload.configure(text=t("common.loading" if feed.fetching else "cost.refresh"))
        if self.last == signature:
            return
        self.last = signature
        for key, button in self.buttons.items():
            button.configure(style="GroupScopeActive.TButton" if self.period == key else "GroupScope.TButton")
        self.buttons["week"].configure(text=t("meter.week.anchored" if stats.week_anchored else "meter.week"))
        self.owner._clear(self.body)
        report = stats.reports.get(self.period, CostReport())
        group = inset_group(self.body, padx=15, pady=12)
        top = tk.Frame(group, bg=GROUP)
        top.pack(fill="x")
        source = dict(snap.providers).get(self.owner._scope, t("scope.all"))
        title = t("cost.partial" if report.unknown and report.known else "cost.total")
        tk.Label(top, text=f"{report.tokens:,} tokens", font=(FONT, 9), fg=MUTED, bg=GROUP,
                 bd=0, padx=0, pady=0).pack(side="right")
        text_block(top, title + " · " + source, bold=True).pack(side="left", fill="x", expand=True)
        text_block(group, money(report.cost, report), color=FG, size=23, bold=True).pack(fill="x")
        text_block(group, t("home.cost_note"), size=9).pack(fill="x", pady=(3, 0))
        if report.unknown:
            text_block(group, t("cost.missing")).pack(fill="x", pady=(4, 0))
        if report.models:
            text_block(self.body, t("cost.models"), color=FG, size=11, bold=True).pack(
                fill="x", pady=(14, 5))
            group = inset_group(self.body, padx=15, pady=5)
            ordered = sorted(report.models.items(), key=lambda item: (-item[1].cost, -item[1].tokens, item[0]))
            for n, ((provider, model), row) in enumerate(ordered):
                if n:
                    tk.Frame(group, height=1, bg=EDGE).pack(fill="x")
                line = tk.Frame(group, bg=GROUP)
                line.pack(fill="x", pady=(10, 0))
                tk.Label(line, text=money(row.cost, row), font=(FONT, 11, "bold"), fg=FG, bg=GROUP,
                         bd=0, padx=0, pady=0).pack(side="right")
                text_block(line, model or t("cost.unknown"), color=FG, size=11, bold=True).pack(
                    side="left", fill="x", expand=True, padx=(0, 10))
                agent = dict(snap.providers).get(provider, provider)
                text_block(group, f"{agent}   ·   {row.tokens:,} tokens").pack(fill="x", pady=(1, 5))
                if report.cost and row.known:
                    bar = tk.Frame(group, height=4, bg=EDGE)
                    bar.pack(fill="x", pady=(0, 5))
                    tk.Frame(bar, bg=ACCENT).place(x=0, y=0, relwidth=row.cost / report.cost, relheight=1)
                text_block(group, t("cost.buckets", inp=f"{row.inp:,}", out=f"{row.out:,}",
                                    read=f"{row.read:,}", write=f"{row.write:,}")).pack(fill="x", pady=(0, 10))
        status = "Models.dev · " + feed.date.strftime("%Y-%m-%d %H:%M") if feed.date else t("cost.local")
        if feed.offline:
            status = t("cost.offline") + " · " + status
        text_block(self.body, status).pack(fill="x", pady=(12, 0))
