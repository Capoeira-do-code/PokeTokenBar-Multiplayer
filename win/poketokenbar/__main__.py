"""Entry point.

Tk owns the main thread. The tray, session and usage workers enqueue updates
without calling Tcl or waiting for the UI to acquire a session lock.
"""

from __future__ import annotations

import errno
import os
import queue
import sys
import tempfile
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import messagebox

from .app import App, data_dir
from .config_store import ConfigWriteFailed
from .i18n import t
from .tray import Tray
from .updater import RESTART, relaunch
from .ui import FloatingPet, MainWindow, schedule_startup_warning


def _claim_single_instance():
    """Return a lock handle if we are the only instance, else None.

    Two copies both own the save file and will overwrite each other's progress,
    so a second launch bows out. The lock is a file in the data directory rather
    than a named mutex: the data directory is the thing actually being guarded,
    and a file lock still works when the two processes sit on opposite sides of
    a sandbox boundary. Both systems release the lock on process exit.
    """
    path = data_dir() / "instance.lock"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return handle


def _check_ui() -> int:
    """Verify a packaged app without opening a real save or starting workers."""
    if sys.platform == "win32":
        import pystray  # noqa: F401 - also check PyInstaller's dynamic backend
    with tempfile.TemporaryDirectory(prefix="ptb-check-") as directory:
        app = App(directory=Path(directory))
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _cls, exc, _tb: errors.append(exc)
        try:
            if app.multiplayer_error or app.config_warning:
                raise RuntimeError(app.multiplayer_error or app.config_warning)
            window = MainWindow(root, app)
            app.ready = True
            window.render([])
            window.deiconify()
            root.update()
            if errors:
                raise errors[0]
            return 0 if window.winfo_width() > 1 else 1
        finally:
            app.stop()
            root.destroy()


def main() -> int:
    if "--check-ui" in sys.argv[1:]:
        return _check_ui()
    try:
        lock = _claim_single_instance()
    except OSError as exc:
        messagebox.showerror("PokeTokenBar", f"{data_dir()}\n\n{exc}")
        return 1
    if lock is None:
        return 0

    with lock:
        result = _run("--tray" in sys.argv[1:])
    if result == RESTART:
        relaunch(Path(sys.executable))
        return 0
    return result


def _run(start_in_tray: bool) -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if sys.stderr is not None:
            print(f"PokeTokenBar needs a graphical desktop with Tk. {exc}", file=sys.stderr)
        return 1
    root.withdraw()
    try:
        app = App()
    except OSError as exc:
        messagebox.showerror("PokeTokenBar", str(exc), parent=root)
        root.destroy()
        return 1

    window = MainWindow(root, app)
    tray = None
    commands = queue.SimpleQueue()
    updates = queue.SimpleQueue()
    schedule_startup_warning(window, app.config_warning, messagebox.showwarning)
    state = {"pet": None, "quitting": False}

    def _window_just_filled() -> bool:
        """True on the refresh where the 5-hour budget first reaches 100%."""
        full = app.snapshot.combined.block_percent >= 1.0
        was, state["block_full"] = state.get("block_full", full), full
        return full and not was

    def sync_pet() -> None:
        if app.config.floating_pet and state["pet"] is None:
            state["pet"] = FloatingPet(
                root, app, on_click=window.show,
                on_open_settings=lambda: apply([]), on_quit=quit_app,
            )
        elif not app.config.floating_pet and state["pet"] is not None:
            state["pet"].destroy()
            state["pet"] = None

    def apply(events: list[str]) -> None:
        if state["quitting"]:
            return

        # Each surface is refreshed independently. One of them raising must not
        # take the others down with it — a broken floating pet used to stop the
        # tray tooltip updating too, which made the cause hard to spot.
        def surface(name, fn):
            try:
                fn()
            except Exception:
                traceback.print_exc()
                print(f"[poketokenbar] {name} failed to render", file=sys.stderr)

        surface("window", lambda: window.render(events))
        surface("pet", sync_pet)
        pet = state["pet"]
        if pet is not None:
            surface("pet", pet.render)
            # Hatches, evolutions and a filled window are worth interrupting for.
            note = events[-1] if events else None
            if note is None and _window_just_filled():
                note = t("alert.block_full")
            if note:
                surface("pet", lambda n=note: pet.say(n))
        if tray is not None:
            surface("tray", tray.refresh)

    def process_pending() -> None:
        # Calling even root.after() from a worker can block on Tk while
        # holding a lock that the UI needs to render a trade. Only the Tk
        # thread drains these queues. Coalesce bursts into one render.
        try:
            while not commands.empty() and not state["quitting"]:
                commands.get_nowait()()
            if not updates.empty() and not state["quitting"]:
                events = []
                while not updates.empty():
                    events.extend(updates.get_nowait())
                apply(events)
        finally:
            if not state["quitting"]:
                root.after(100, process_pending)

    def toggle_pet() -> None:
        def flip(cfg):
            cfg.floating_pet = not cfg.floating_pet

        try:
            app.config = app.config_store.update(flip)
        except ConfigWriteFailed as exc:
            messagebox.showerror(t("app.title"), str(exc), parent=window)
            return
        apply([])

    def quit_app() -> None:
        if state["quitting"]:
            return
        # Windows can still report "normal" until its next window message.
        # Only a declined trade cancellation should veto quitting.
        if not window.hide():
            return
        state["quitting"] = True
        root.quit()

    def tray_failed() -> None:
        # A failed icon must never strand a live process with no way back in.
        nonlocal tray
        tray = None
        window.show()

    def close_window() -> None:
        if tray is None:
            quit_app()
        else:
            window.hide()

    def restart():
        state["quitting"] = True
        state["restart"] = True
        root.quit()

    window.on_restart = restart
    app.subscribe(updates.put)
    window.protocol("WM_DELETE_WINDOW", close_window)
    window.bind("<<SettingsChanged>>", lambda _e: apply([]))
    window.bind("<<PinChanged>>", lambda _e: apply([]))

    try:
        if sys.platform == "win32":
            try:
                tray = Tray(app, on_open=lambda: commands.put(window.show),
                            on_toggle_pet=lambda: commands.put(toggle_pet),
                            on_quit=lambda: commands.put(quit_app))
                tray.start(on_failure=lambda: commands.put(tray_failed))
            except Exception:
                traceback.print_exc()
                tray = None
        if tray is None or not start_in_tray or app.config_warning:
            window.show()
        app.start()
        root.after(0, process_pending)
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        state["quitting"] = True
        if tray is not None:
            tray.stop()
        app.stop()
        root.destroy()
    return RESTART if state.get("restart") else 0


if __name__ == "__main__":
    sys.exit(main())
