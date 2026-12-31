from __future__ import annotations

import inspect
import time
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
from poketokenbar.interop import invite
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


def test_close_result_respects_the_active_trade_decision(window, monkeypatch):
    trade = window.app.trade
    cancel = Mock()
    monkeypatch.setattr(trade, "is_active", lambda: True)
    monkeypatch.setattr(trade, "cancel", cancel)
    monkeypatch.setattr(window, "_confirm_trade_exit", lambda: False)
    assert window.hide() is False
    assert window.winfo_ismapped()
    cancel.assert_not_called()
    monkeypatch.setattr(window, "_confirm_trade_exit", lambda: True)
    assert window.hide() is True
    window.update()
    assert not window.winfo_ismapped()
    cancel.assert_called_once_with()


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


def test_credits_link_the_edition_and_both_original_projects(window, monkeypatch):
    visit = Mock()
    monkeypatch.setattr("poketokenbar.ui.webbrowser.open", visit)
    window.geometry("535x435")
    window._select_tab(6)
    window.settings_credits_button.invoke()
    window.update()
    assert window.settings_credits.winfo_ismapped()
    assert not window.settings_sync.winfo_ismapped()
    assert not window.settings_general.winfo_ismapped()
    visit.assert_not_called()
    for button in window.credit_links:
        assert button.winfo_ismapped()
        button.invoke()
    assert [call.args[0] for call in visit.call_args_list] == [
        "https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer",
        "https://github.com/chattymin/PokeTokenBar",
        "https://github.com/NMHK-134711/PokeTokenBar-for-Windows",
    ]


def test_scope_navigation_keeps_buttons_and_updates_the_budget_context(window):
    snap = window.app.snapshot
    snap.providers = [("claude", "Claude Code"), ("codex", "Codex")]
    snap.scopes["codex"] = core.ScopeStats(official=True, priced=False)
    window.render([])
    window.update()
    initial = window._scope_buttons.copy()
    assert window._cycle_scope(-1) == "break"
    window.update()
    assert window._scope == "codex"
    assert window._scope_buttons == initial
    assert window.meter_note["text"] == "Límites oficiales"
    assert not window.cost_note.winfo_manager()
    assert [key for key, btn in initial.items() if "Active" in btn["style"]] == ["codex"]
    window._cycle_scope(1)
    window.update()
    assert window._scope == core.ALL
    assert window.meter_note["text"] == "Presupuesto personal"
    assert window.cost_note.winfo_manager() == "pack"
    window._set_scope("codex")
    snap.providers.pop()
    window.render([])
    assert window._scope == core.ALL
    assert "codex" not in window._scope_buttons


def test_chart_empty_days_have_no_fake_bars_and_can_be_inspected(window):
    chart = window.chart
    chart._clear(None)
    chart.show([0, 0, 0, 1_000_000, 0, 0, 15], 3)
    assert len(chart.find_withtag("daily_bar")) == 2
    chart._shift(1)
    assert "0 tokens" in chart.itemcget("exact", "text")
    chart.show([0] * 7, 3)
    assert not chart.find_withtag("daily_bar")


def _demo_code(kind=invite.KIND_TRADE, expired=False):
    return invite.encode(invite.InvitePayload(
        kind=kind, protocol_version=invite.PROTOCOL_VERSION, session_id=str(uuid4()),
        host_public_key=bytes([1]) * 32, invite_secret=bytes([2]) * 16,
        expires_at=1 if expired else invite.default_expiry(), endpoint="tcp://127.0.0.1:8800",
        profile_id=str(uuid4()) if kind == invite.KIND_SYNC else None))


def test_trade_join_pastes_without_connecting_and_rejects_bad_codes(window, monkeypatch):
    window.geometry("535x435")
    window._select_tab(4)
    window.update()
    panel = window.trade_panel
    join = Mock()
    monkeypatch.setattr(window.app.trade, "join", join)
    assert panel.entry.winfo_ismapped() and panel.generate.winfo_ismapped()
    assert not window.trade_wallet.winfo_ismapped()
    assert panel.submit.instate(["disabled"])
    for code, hint in [("", "portapapeles"), ("PTB1-bad", "completo"),
                       (_demo_code(invite.KIND_SYNC), "sincronización"),
                       (_demo_code(expired=True), "caducado"), ("a" * 1025, "completo")]:
        monkeypatch.setattr(panel, "clipboard_get", lambda: code)
        panel.paste.invoke()
        panel.submit.invoke()
        assert hint in panel.input_error["text"] and panel.input_error.winfo_manager()
        join.assert_not_called()
    full_code = _demo_code()
    monkeypatch.setattr(panel, "clipboard_get", lambda: "  " + full_code + "\n")
    panel.paste.invoke()
    join.assert_not_called()
    assert panel.code.get() == full_code
    assert not panel.input_error.winfo_manager()
    assert not panel.submit.instate(["disabled"])
    panel.submit.invoke()
    join.assert_called_once_with(full_code)
    assert panel.code.get() == ""


def test_trade_generates_online_in_one_click_unless_local_selected(window, monkeypatch):
    lan, remote = Mock(), Mock()
    monkeypatch.setattr(window.app.trade, "host_lan", lan)
    monkeypatch.setattr(window.app.trade, "host_remote_async", remote)
    window._select_tab(4)
    panel = window.trade_panel
    window.update()
    assert panel.network.get() == "remote"
    remote.assert_not_called()
    lan.assert_not_called()
    panel.generate.invoke()
    remote.assert_called_once_with()
    lan.assert_not_called()
    panel.network.set("lan")
    lan.assert_not_called()
    panel.generate.invoke()
    lan.assert_called_once_with()


def test_trade_shows_rate_limit_without_issuing_a_code(window, monkeypatch):
    window._select_tab(4)
    panel = window.trade_panel
    trade = window.app.trade
    snap = replace(trade.snapshot(), status="Failed", code="",
                   error="Cloudflare has temporarily limited new connections. Wait before generating another code.")
    monkeypatch.setattr(trade, "snapshot", lambda: snap)
    panel.render()
    window.update()
    assert "Cloudflare ha limitado" in panel.status["text"]
    assert panel.lobby.winfo_ismapped() and not panel.copy.winfo_ismapped()


def test_trade_host_copies_only_the_full_current_invitation(window, monkeypatch):
    window._select_tab(4)
    panel = window.trade_panel
    trade = window.app.trade
    code = _demo_code()
    snap = replace(trade.snapshot(), code=code, status="Waiting for the other trainer")
    monkeypatch.setattr(trade, "snapshot", lambda: snap)
    monkeypatch.setattr(trade, "is_active", lambda: True)
    clear, copy = Mock(), Mock()
    monkeypatch.setattr(panel, "clipboard_clear", clear)
    monkeypatch.setattr(panel, "clipboard_append", copy)
    panel.render()
    window.update()
    assert panel.copy.winfo_ismapped() and not panel.submit.winfo_ismapped()
    assert "Caduca" in panel.timer["text"]
    assert code not in panel.preview["text"] and not panel.code.get()
    panel.copy.invoke()
    assert panel.copy["text"] == "Copiado"
    snap = replace(snap, code="", status="Authenticating")
    panel.copy.invoke()  # A connection arrives between polls.
    clear.assert_called_once_with()
    copy.assert_called_once_with(code)
    window.update()
    assert not panel.copy.winfo_ismapped() and not panel._issued_code
    snap = replace(snap, code=_demo_code(expired=True))
    panel.render()
    assert panel.copy.instate(["disabled"])
    snap = replace(snap, code="", status="Failed", error="The one-time trade code expired.")
    monkeypatch.setattr(trade, "is_active", lambda: False)
    panel.render()
    window.update()
    assert "Genera uno nuevo" in panel.status["text"]
    assert panel.generate.winfo_ismapped()


def test_trade_through_both_windows_on_loopback(window, tmp_path, monkeypatch):
    """Use the real buttons, stores and connection without the system clipboard."""
    monkeypatch.setattr("poketokenbar.session_transport._lan_address", lambda: "127.0.0.1")
    other = core.App(directory=tmp_path / "second")
    other.reader = UsageReader([])
    monkeypatch.setattr(other.sync, "start_local_service", lambda: None)
    other.config.language = "es"
    set_lang("es")
    other.refresh()
    for app in (window.app, other):
        app.snapshot.combined.lifetime_tokens = 100
        app.multiplayer.capture_refresh(100)
    peer = MainWindow(window.master, other)
    peer.deiconify()
    clipboard = []
    monkeypatch.setattr(window.trade_panel, "clipboard_clear", clipboard.clear)
    monkeypatch.setattr(window.trade_panel, "clipboard_append", clipboard.append)
    monkeypatch.setattr(peer.trade_panel, "clipboard_get", lambda: clipboard[0])

    def wait_for(predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            # Give both clients a bounded turn in the shared event loop.
            window.after(50, window.quit)
            window.mainloop()
            if predicate():
                return
        statuses = [w.app.trade.snapshot().status for w in (window, peer)]
        pytest.fail(f"Trade did not progress, both clients reported {statuses!r}")

    try:
        for host in (window, peer):
            host._select_tab(4)
        window.trade_panel.network.set("lan")
        window.trade_panel.generate.invoke()
        window.trade_panel.copy.invoke()
        peer.trade_panel.paste.invoke()
        peer.trade_panel.submit.invoke()
        wait_for(lambda: all(w.trade_editor.winfo_ismapped() for w in (window, peer)))
        window.trade_tokens.set("25")
        peer.trade_tokens.set("10")
        wait_for(lambda: window.app.trade.snapshot().peer_offer_tokens == 10
                 and other.trade.snapshot().peer_offer_tokens == 25)
        for host in (window, peer):
            host.trade_lock_button.invoke()
        wait_for(lambda: all(w.trade_confirm_button.winfo_ismapped() for w in (window, peer)))
        window.trade_confirm_button.invoke()
        assert not window.app.multiplayer.trade_history and not other.multiplayer.trade_history
        peer.trade_confirm_button.invoke()
        wait_for(lambda: all(w.trade_panel.again.winfo_ismapped() for w in (window, peer)))
        for host, balance in ((window, 85), (peer, 115)):
            assert host.app.game.currency(100) == balance
            assert len(host.app.multiplayer.trade_history) == 1
            host.trade_panel.again.invoke()
            wait_for(host.trade_panel.lobby.winfo_ismapped)
            assert not host.trade_panel.code.get()
    finally:
        other.stop()
        peer.destroy()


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
    assert not window.trade_confirm_button.winfo_ismapped()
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
    window.update()
    assert not window.trade_confirm_button.instate(["disabled"])
    assert window.trade_confirm_button.winfo_ismapped()
    assert window.trade_amount["state"] == "disabled"
    assert not window.trade_selection.winfo_ismapped()
    assert window.trade_summaries[0].winfo_ismapped()
    assert all(state["text"] == "✓ Oferta lista" for state in window.trade_offer_states)
    snap = replace(snap, peer_confirmed=True)
    window._render_trade()
    assert window.trade_offer_states[1]["text"] == "✓ Intercambio confirmado"
    assert window.trade_confirm_button.winfo_ismapped()
    snap = replace(snap, self_locked=False, peer_locked=False, peer_confirmed=False)
    window._render_trade()
    window.update()
    assert window.trade_selection.winfo_ismapped() and not window.trade_confirm_button.winfo_ismapped()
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


def test_cost_info_and_periods_preserve_provider(window):
    app = window.app
    now = datetime.now(timezone.utc)
    app.reader.entries = [Entry(now, "gpt-5.4", 100, 30, 0, 0, 10, 0.35, "codex", True)]
    app.snapshot.providers = [("codex", "Codex")]
    app.snapshot.scopes["codex"] = app._scope_stats("codex", None, now)
    window._set_scope("codex")
    window.info_button.invoke()
    window.update()
    assert window.cost_panel.winfo_ismapped()
    assert not window.overview.winfo_ismapped()
    window.cost_panel.buttons["month"].invoke()
    window.update()
    assert window.cost_panel.period == "month"
    assert window._scope == "codex"
    window.close_costs()
    window.update()
    assert window.overview.winfo_ismapped()


def test_automatic_update_never_interrupts_active_trade(window, monkeypatch):
    from poketokenbar.updater import Release
    updater = window.app.updater
    updater.release = Release("2.7.0", "test", 42, "a" * 64)
    updater.state = "ready"
    install = Mock()
    monkeypatch.setattr(updater, "install", install)
    monkeypatch.setattr(window.app.trade, "is_active", lambda: True)
    window.render([])
    window.update()
    window.release_notice.invoke()
    window.update()
    window.update_button.invoke()
    assert window._active_tab == 6
    assert "intercambio" in window.update_status["text"]
    install.assert_not_called()
