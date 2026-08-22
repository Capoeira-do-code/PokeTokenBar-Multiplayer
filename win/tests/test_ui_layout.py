from __future__ import annotations

import inspect
from types import SimpleNamespace

from poketokenbar.app import _draw_item_icon
from poketokenbar.ui import MainWindow, action_button_options


def test_action_buttons_size_to_their_localized_label():
    options = action_button_options(True)

    # A fixed character width caused the original Windows clipping defect.
    assert "width" not in options
    assert options["padx"] >= 10
    assert options["pady"] >= 4
    assert options["state"] == "normal"
    assert options["takefocus"] is True


def test_disabled_action_is_visibly_and_semantically_disabled():
    options = action_button_options(False)

    assert options["state"] == "disabled"
    assert options["cursor"] == "arrow"


def test_navigation_raises_exactly_one_panel_and_marks_one_destination():
    class Frame:
        raised = False

        def tkraise(self):
            self.raised = True

    class Button:
        def __init__(self):
            self.options = {}

        def configure(self, **options):
            self.options.update(options)

    frames = [Frame(), Frame(), Frame()]
    buttons = [Button(), Button(), Button()]
    window = SimpleNamespace(
        _tabs=[(frame, f"tab.{i}") for i, frame in enumerate(frames)],
        _nav_buttons=buttons,
    )

    MainWindow._select_tab(window, 1)

    assert [frame.raised for frame in frames] == [False, True, False]
    assert [button.options["fg"] for button in buttons].count("#f2b544") == 1
    assert buttons[1].options["bg"] == "#2a2d38"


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
    assert "selected_ids" in peer and "SELECTED LIVE" in peer
    assert "_send_offer" in lock


def test_every_traded_item_has_a_visible_offline_fallback_icon():
    for key in ("rare_candy", "mint", "shiny_charm"):
        icon = _draw_item_icon(key, 24)
        assert icon.size == (24, 24)
        assert icon.getbbox() is not None
