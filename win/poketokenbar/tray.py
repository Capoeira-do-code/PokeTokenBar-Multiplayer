"""System-tray icon: the animated companion, plus a right-click menu.

The Windows tray shows an icon and a tooltip but no adjacent text, so the
compact "200.7M" readout the macOS menu bar carries lives in the tooltip here
(and in the floating pet, if enabled).
"""

from __future__ import annotations

import threading

from PIL import Image

from .app import _draw_egg
from .i18n import t

ICON_SIZE = 64
FRAME_MS = 200


def _tooltip(text: str) -> str:
    """Reserve the terminator in the 128-WCHAR Windows tooltip buffer."""
    return text.encode("utf-16-le", errors="replace")[:254].decode(
        "utf-16-le", errors="ignore")


class Tray:
    def __init__(self, app, on_open, on_toggle_pet, on_quit) -> None:
        # Importing pystray probes the desktop immediately. Linux uses a
        # normal window and does not require a notification area or GTK.
        import pystray

        self.app = app
        self._frames: list[Image.Image] = []
        self._index = 0
        self._key = None
        self._menu_key = (app.config.language, app.config.floating_pet)
        self._frame_lock = threading.Lock()
        self._stop = threading.Event()

        # Labels are callables so switching language relabels the menu without
        # rebuilding the icon.
        menu = pystray.Menu(
            pystray.MenuItem(lambda _: t("tray.open"), lambda *_: on_open(),
                             default=True),
            pystray.MenuItem(lambda _: t("tray.refresh"),
                             lambda *_: app.request_refresh()),
            pystray.MenuItem(lambda _: t("tray.pet"), lambda *_: on_toggle_pet(),
                             checked=lambda _: app.config.floating_pet),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _: t("tray.quit"), lambda *_: on_quit()),
        )
        self.icon = pystray.Icon(
            "poketokenbar", self._placeholder(), t("app.title"), menu
        )

    @staticmethod
    def _placeholder() -> Image.Image:
        # The app still needs a visible icon before the first successful load.
        return _draw_egg(ICON_SIZE)

    def start(self, on_failure) -> None:
        def setup(icon):
            try:
                icon.visible = True
            except Exception:
                # setup runs on a separate thread. End the loop so run()
                # can notify Tk even if the native icon failed to appear.
                icon.stop()

        def run():
            try:
                self.icon.run(setup)
            finally:
                if not self._stop.is_set():
                    self._stop.set()
                    on_failure()

        threading.Thread(target=run, name="poke-tray", daemon=True).start()
        threading.Thread(target=self._animate, name="poke-tray-anim", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self.icon.stop()
        except Exception:
            pass

    def refresh(self) -> None:
        """Pull the current companion and usage into the icon and tooltip."""
        app = self.app
        menu_key = (app.config.language, app.config.floating_pet)
        if self._menu_key != menu_key:
            self.icon.update_menu()
            self._menu_key = menu_key
        if app.error:
            self.icon.title = _tooltip(t("tray.error", err=app.error))
            return
        if not app.ready:
            return

        species_id, shiny = app.display_sprite()
        key = (species_id, shiny)
        if key != self._key:
            frames = (
                app.frames(species_id, shiny, ICON_SIZE)
                if species_id is not None
                else app.egg_frames(ICON_SIZE)
            )
            with self._frame_lock:
                # The native backend replaces and destroys a Windows icon
                # handle. Never race that operation against an animation tick.
                self._frames = frames or [self._placeholder()]
                self._index = 0
                self.icon.icon = self._frames[0]
                self._key = key if frames else None

        snap = app.snapshot
        name = t("egg.name")
        if species_id is not None:
            species = app.dex.species.get(species_id)
            if species:
                name = species.name(app.config.language) + (" ✨" if shiny else "")
        self.icon.title = _tooltip(f"{name}\n{snap.menu_text(app.config)}")

    def _animate(self) -> None:
        while not self._stop.wait(FRAME_MS / 1000):
            with self._frame_lock:
                if not self.app.config.animate_tray or len(self._frames) < 2:
                    continue
                self._index = (self._index + 1) % len(self._frames)
                try:
                    self.icon.icon = self._frames[self._index]
                except Exception:
                    pass
