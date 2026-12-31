from __future__ import annotations

import inspect
import tkinter as tk
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from string import Formatter
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from poketokenbar import app as core
from poketokenbar.app import _draw_item_icon
from poketokenbar.desktop_theme import ACCENT, ACTIVE, INVALID
from poketokenbar.i18n import STRINGS, default_language, lang, set_lang
from poketokenbar.interop.model import TradePokemon
from poketokenbar.ui import FloatingPet, MainWindow, action_button_options
from poketokenbar.usage import Entry, UsageReader, parse_week_anchor


def test_action_buttons_size_to_their_localized_label():
    options = action_button_options(True)

    # A fixed character width caused the original Windows clipping defect.
    assert "width" not in options
    assert options["padding"][0] >= 10
    assert options["padding"][1] >= 4
    assert options["state"] == "normal"
    assert options["takefocus"] is True


def test_disabled_action_is_visibly_and_semantically_disabled():
    options = action_button_options(False)

    assert options["state"] == "disabled"
    assert options["cursor"] == "arrow"


@pytest.fixture
def offline_app(tmp_path, monkeypatch):
    previous = lang()
    monkeypatch.setattr(core, "data_dir", lambda: tmp_path)
    app = core.App()
    app.reader = UsageReader([])
    monkeypatch.setattr(app.sync, "start_local_service", lambda: None)
    monkeypatch.setattr("requests.get", lambda *_a, **_kw: pytest.fail("unexpected network call"))
    app.config.language = "es"
    set_lang("es")
    app.refresh()
    assert app.ready and app._multiplayer_initialized
    try:
        yield app
    finally:
        app.stop()
        set_lang(previous)


@pytest.fixture
def window(offline_app):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display not available: {exc}")
    root.withdraw()
    errors = []
    root.report_callback_exception = lambda _typ, exc, _tb: errors.append(exc)
    try:
        window = MainWindow(root, offline_app)
        window.geometry("720x515")
        window.deiconify()
        root.update()
        yield window
        assert errors == []
    finally:
        root.destroy()


def test_navigation_raises_exactly_one_panel_and_marks_one_destination(window):
    window.geometry("535x435")
    window.update()
    assert all(button.winfo_ismapped() for button in window._nav_buttons)
    assert window._nav_buttons[-1].winfo_x() < window.nav.winfo_width()
    assert window._cycle_tab(-1) == "break"
    window.update()
    assert window._active_tab == 6
    window._cycle_tab(1)
    window.update()
    assert window.sprite.winfo_ismapped() and window.sprite["image"]
    assert window.companion_detail["text"] == "Incubando"
    window.chart.show([0, 0, 0, 0, 0, 0, 12_345_678], 1)
    window.chart._shift(-1)
    assert "12,345,678" in window.chart.itemcget("exact", "text")
    window.chart._clear(None)
    assert not window.chart.find_withtag("exact")
    for i, (frame, _label) in enumerate(window._tabs):
        window._nav_buttons[i].invoke()
        window.update()
        assert [f for f, _ in window._tabs if f.winfo_ismapped()] == [frame]
        active = [b for b in window._nav_buttons if "Active" in b["style"]]
        assert active == [window._nav_buttons[i]]
        style = ttk.Style(window)
        assert style.lookup(active[0]["style"], "foreground") == ACCENT
        assert style.lookup(active[0]["style"], "background") == ACTIVE
    window._select_settings_section("sync")
    window.update()
    assert window.settings_sync.winfo_ismapped()
    assert not window.settings_general.winfo_ismapped()
    window._render_sync()
    assert window.sync_devices.get_children()


def test_live_offer_lock_validates_exact_amount_and_visible_summary(window, monkeypatch):
    app = window.app
    app.game.mints = 5
    app.snapshot.combined.lifetime_tokens = 20_000_000
    mon = TradePokemon(str(uuid4()), 99, 99, 99)
    snap = replace(app.trade.snapshot(), status="Connected", connected=True,
                   peer_name="Test", peer_collection=(mon,), peer_supports_items=True,
                   peer_offer_pokemon=(mon.id,), peer_offer_tokens=1_234_567)
    monkeypatch.setattr(app.trade, "snapshot", lambda: snap)
    monkeypatch.setattr(app.trade, "is_active", lambda: True)
    lock = Mock()
    monkeypatch.setattr(app.trade, "lock_offer", lock)
    monkeypatch.setattr(app.multiplayer, "owned_pokemon", lambda: {mon.id: mon})
    window._select_tab(4)
    window.update()
    assert window.trade_editor.winfo_ismapped()
    assert window.trade_selected_label.winfo_width() > 100
    assert window.trade_lock_button.winfo_ismapped()
    assert "1,234,567" in window.trade_summaries[1]["text"]
    assert window.trade_page.viewport.yview()[1] < 1
    assert not window._can_transfer(importing=True)
    for invalid in ("-1", "3.5", "bad", "20000001"):
        window.trade_tokens.set(invalid)
        window._lock_trade()
        lock.assert_not_called()
        assert window.trade_feedback["text"]
    window.trade_tokens.set("234")
    window._trade_item_vars["mint"].set("4")
    window._set_trade_selected(mon.id, True)
    window._lock_trade()
    lock.assert_called_once_with([mon.id], 234, {"rareCandy": 0, "mint": 4, "shinyCharm": 0})
    assert window._trade_live_job is None
    snap = replace(snap, self_locked=True, peer_locked=True)
    window._render_trade()
    assert not window.trade_confirm_button.instate(["disabled"])
    assert window.trade_amount["state"] == "disabled"
    snap = replace(snap, connected=False, committed=True, status="Trade committed")
    window._render_trade()
    window.update()
    assert window.trade_tokens.get() == "0"
    assert not window.trade_editor.winfo_ismapped()
    assert not window.trade_footer.winfo_ismapped()


def test_language_switch_preserves_invitation_and_invalid_fields(window):
    window._select_tab(6)
    window.trade_panel.code.set("PTB1-draft")
    window.vars["language"].set("en")
    window.vars["refresh_minutes"].set("invalid")
    window._save_settings()
    window.update()
    assert window.page_title["text"] == "Settings"
    assert window.trade_panel.code.get() == "PTB1-draft"
    assert window.vars["refresh_minutes"].get() == "invalid"
    assert window._field_widgets["refresh_minutes"]["bg"] == INVALID
    assert window.app.config_store.load().language == "en"
    pet = FloatingPet(window.master, window.app, window.show)
    pet.render()
    pet.destroy()


def test_daily_histogram_is_local_scoped_and_includes_empty_days(offline_app, monkeypatch):
    app = offline_app
    now = datetime.now(timezone.utc)
    entries = [Entry(now - timedelta(days=age), "model", amount, 0, 0, 0, 0, 0.0, provider)
               for age, amount, provider in [(8, 41, "codex"), (4, 17, "claude"),
                                              (0, 23, "codex"), (0, 11, "claude")]]
    monkeypatch.setattr(app.reader, "refresh", lambda: None)
    app.reader.entries = entries
    monkeypatch.setattr(app.reader, "detected", lambda: [
        SimpleNamespace(name=p, label=p) for p in ("codex", "claude")])
    app.refresh()
    assert app.snapshot.combined.daily_tokens == [0, 0, 17, 0, 0, 0, 34]
    assert app.snapshot.scope("codex").daily_tokens == [0, 0, 0, 0, 0, 0, 23]


def test_spanish_default_and_placeholders(monkeypatch):
    def fields(value):
        return {key for _, key, _, _ in Formatter().parse(value) if key}

    for name in ("es_ES", "Spanish_Spain"):
        monkeypatch.setattr("locale.getlocale", lambda: (name, "UTF-8"))
        assert default_language() == "es"
    assert parse_week_anchor("Jue 04:00") == (3, 4, 0)
    for key, texts in STRINGS.items():
        assert fields(texts["en"]) == fields(texts["es"]), key


def test_terminal_multiplayer_polling_never_rescans_usage_logs_forever():
    """Committed is a durable state, not a 500 ms refresh event."""
    assert "request_refresh" not in inspect.getsource(MainWindow._render_trade)
    assert "request_refresh" not in inspect.getsource(MainWindow._poll_sync)


def test_trade_is_primary_but_sync_is_nested_in_settings():
    shell = inspect.getsource(MainWindow.__init__)
    sync = inspect.getsource(MainWindow._build_sync)
    assert "self.trade_tab" in shell
    assert "self.sync_tab" not in shell
    assert "self.settings_sync" in sync


def test_trade_previews_only_read_cached_sprites_on_the_tk_thread():
    owned = inspect.getsource(MainWindow._render_trade_owned_cards)
    peer = inspect.getsource(MainWindow._render_trade_peer_cards)
    assert "cached_only=True" in owned
    assert "cached_only=True" in peer


def test_trade_item_controls_show_quantities_and_follow_peer_capability():
    build = inspect.getsource(MainWindow._build_trade)
    render = inspect.getsource(MainWindow._render_trade)
    send = inspect.getsource(MainWindow._send_offer)

    assert "tk.Spinbox" in build
    assert "rare_candy" in build and "mint" in build and "shiny_charm" in build
    assert "peer_supports_items" in render
    assert '"rareCandy"' in send and '"shinyCharm"' in send


def test_trade_offer_is_live_and_peer_cards_include_live_selection_state():
    build = inspect.getsource(MainWindow._build_trade)
    select = inspect.getsource(MainWindow._set_trade_selected)
    peer = inspect.getsource(MainWindow._render_trade_peer_cards)
    lock = inspect.getsource(MainWindow._lock_trade)

    assert "trace_add" in build
    assert "_schedule_trade_offer" in select
    assert "selected_ids" in peer and "trade.selected_live" in peer
    assert "_send_offer" in lock


def test_every_traded_item_has_a_visible_offline_fallback_icon():
    for key in ("rare_candy", "mint", "shiny_charm"):
        icon = _draw_item_icon(key, 24)
        assert icon.size == (24, 24)
        assert icon.getbbox() is not None
