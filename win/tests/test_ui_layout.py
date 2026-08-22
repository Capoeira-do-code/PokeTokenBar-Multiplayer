from __future__ import annotations

from types import SimpleNamespace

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
