r"""Application entry point: tray icon + global hotkey + overlay state machine.

THREADING MODEL (the important part)
------------------------------------
Several libraries each want their own thread, but tkinter must own the main
thread. We therefore use a single rule: **only the main thread touches tkinter**.

* Main thread       : tkinter ``root`` + ``mainloop``; the overlay lives here.
* Hotkey thread     : ``pynput.GlobalHotKeys`` listens system-wide.
* Tray thread       : ``pystray`` icon + menu.
* Worker threads    : model loading / transcription (so the UI never blocks).

Any non-main thread that needs to change the UI calls :meth:`App._post`, which
enqueues a callable. :meth:`App._drain_ui_queue` runs on the main thread (via
``root.after``) and executes those callables. This avoids cross-thread tkinter
calls entirely.

STATE MACHINE (toggle recording)
--------------------------------
    IDLE --hotkey--> RECORDING --Enter/hotkey--> TRANSCRIBING --done--> IDLE
                         \--Esc--> IDLE (cancelled)
"""

import logging
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path

import pyperclip
import pystray
from PIL import Image, ImageDraw
from pynput import keyboard

from .config import CONFIG_PATH, load_config, save_config
from .history import History
from .overlay import Overlay
from .recorder import Recorder
from .transcriber import AVAILABLE_MODELS, DEFAULT_MODEL, Transcriber, model_label

log = logging.getLogger(__name__)

# Application states.
IDLE, RECORDING, TRANSCRIBING, LOADING = "IDLE", "RECORDING", "TRANSCRIBING", "LOADING"

LOG_PATH = Path(__file__).resolve().parents[1] / "dictation.log"


def _setup_logging() -> None:
    """Log to a file (pythonw has no console) and to stderr when present."""
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if sys.stderr is not None:  # stderr is None under pythonw
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


class App:
    """Owns all components and the interaction state machine."""

    def __init__(self):
        self.config = load_config()
        self.state = IDLE

        # tkinter root stays hidden; only the overlay Toplevel is shown.
        self.root = tk.Tk()
        self.root.withdraw()

        self.overlay = Overlay(self.root)

        self.recorder = Recorder(device=self.config.get("input_device"))
        self.transcriber = Transcriber(
            model_name=self.config.get("model", DEFAULT_MODEL),
            language=self.config.get("language", "en"),
            initial_prompt=self.config.get("initial_prompt", ""),
        )

        # Rolling store of recent transcripts, re-copyable from the tray menu.
        self.history = History(size=self.config.get("history_size", 3))

        # Human-readable hotkey hint shown on the recording overlay.
        self._recording_hint = self._build_hint()

        # Cross-thread -> main-thread callable queue (see module docstring).
        # Holds zero-arg callables to be executed on the tk thread.
        self._ui_queue = queue.Queue()

        self.icon = self._build_tray_icon()
        self.hotkey_listener: keyboard.GlobalHotKeys | None = None

    # ----- hotkey hint formatting -------------------------------------------
    @staticmethod
    def _fmt_hotkey(hk: str) -> str:
        """'<ctrl>+<alt>+<space>' -> 'Ctrl+Alt+Space' for display."""
        return "+".join(part.strip("<>").title() for part in hk.split("+"))

    def _build_hint(self) -> str:
        stop = self._fmt_hotkey(self.config.get("hotkey", "<ctrl>+<alt>+<space>"))
        cancel = self.config.get("cancel_hotkey", "")
        if cancel:
            return f"{stop} again = finish     •     {self._fmt_hotkey(cancel)} = cancel"
        return f"press {stop} again to finish"

    # ----- cross-thread UI marshaling ---------------------------------------
    def _post(self, fn) -> None:
        """Schedule *fn* to run on the main (tk) thread."""
        self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        """Run queued callables; rescheduled on the main thread every 20 ms."""
        try:
            while True:
                self._ui_queue.get_nowait()()
        except queue.Empty:
            pass
        except Exception:  # noqa: BLE001 - a bad callback must not kill the loop
            log.exception("error in UI callback")
        self.root.after(20, self._drain_ui_queue)

    # ----- state machine -----------------------------------------------------
    def toggle(self) -> None:
        """Hotkey action: start recording, or stop+transcribe if recording."""
        if self.state == IDLE:
            self.start_recording()
        elif self.state == RECORDING:
            self.stop_and_transcribe()
        # In TRANSCRIBING / LOADING the hotkey is intentionally ignored.

    def start_recording(self) -> None:
        self.state = RECORDING
        try:
            self.recorder.start()
        except Exception as exc:  # noqa: BLE001 - e.g. no microphone
            log.exception("could not start recording")
            self.state = IDLE
            self.overlay.show_error(f"Mic error: {exc}")
            self.root.after(self.config["auto_hide_ms"], self.overlay.hide)
            return
        self.overlay.show_recording(self._recording_hint)
        self._pump_level()

    def _pump_level(self) -> None:
        """While recording, feed the mic level to the overlay bar (~20 fps)."""
        if self.state != RECORDING:
            return
        self.overlay.set_level(self.recorder.level)
        self.root.after(50, self._pump_level)

    def stop_and_transcribe(self) -> None:
        if self.state != RECORDING:
            return
        self.state = TRANSCRIBING
        audio = self.recorder.stop()
        self.overlay.show_transcribing()

        def work():
            try:
                text = self.transcriber.transcribe(audio)
            except Exception as exc:  # noqa: BLE001
                log.exception("transcription failed")
                self._post(lambda: self._finish_error(f"Transcription failed: {exc}"))
                return
            self._post(lambda: self._finish_transcription(text))

        threading.Thread(target=work, daemon=True, name="transcribe").start()

    def _finish_transcription(self, text: str) -> None:
        if text:
            pyperclip.copy(text)
            self.history.add(text)
            self.icon.update_menu()  # refresh the "Recent" submenu
            preview = text if len(text) <= 60 else text[:57] + "…"
            self.overlay.show_copied(preview)
            log.info("copied %d chars to clipboard", len(text))
        else:
            self.overlay.show_copied("(no speech detected)")
        self.state = IDLE
        self.root.after(self.config["auto_hide_ms"], self.overlay.hide)

    def _finish_error(self, message: str) -> None:
        self.overlay.show_error(message)
        self.state = IDLE
        self.root.after(max(self.config["auto_hide_ms"], 3000), self.overlay.hide)

    def cancel(self) -> None:
        """Esc while recording: stop and discard, copy nothing."""
        if self.state != RECORDING:
            return
        self.recorder.stop()
        self.state = IDLE
        self.overlay.hide()
        log.info("recording cancelled")

    # ----- model switching ---------------------------------------------------
    def switch_model(self, name: str) -> None:
        """Tray-menu action: load a different model in the background."""
        if name == self.transcriber.model_name or self.state in (RECORDING, TRANSCRIBING, LOADING):
            return
        self.state = LOADING
        self._post(lambda: self.overlay.show_loading(name))

        def work():
            try:
                self.transcriber.switch_model(name)
                self.config["model"] = name
                save_config(self.config)
            except Exception as exc:  # noqa: BLE001
                log.exception("model switch failed")
                self._post(lambda: self._finish_error(f"Could not load {name}: {exc}"))
                self.state = IDLE
                return
            self.state = IDLE
            self._post(self.overlay.hide)
            self.icon.update_menu()  # refresh the radio check-mark

        threading.Thread(target=work, daemon=True, name="switch-model").start()

    # ----- tray icon ---------------------------------------------------------
    def _build_tray_icon(self) -> pystray.Icon:
        image = self._make_icon_image()

        def model_item(mid: str, label: str) -> pystray.MenuItem:
            return pystray.MenuItem(
                label,
                lambda icon, item: self.switch_model(mid),
                checked=lambda item, m=mid: self.transcriber.model_name == m,
                radio=True,
            )

        items = [
            pystray.MenuItem(lambda item: f"Model: {model_label(self.transcriber.model_name)}",
                             None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Model", pystray.Menu(*[model_item(mid, label)
                                                     for mid, label in AVAILABLE_MODELS])),
        ]
        if self.history.size > 0:
            items.append(pystray.MenuItem("Recent (click to re-copy)",
                                          self._build_recent_menu()))
        items += [
            pystray.MenuItem("Open config.json", lambda icon, item: self._open_config()),
            pystray.MenuItem("Open log", lambda icon, item: self._open_log()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda icon, item: self.quit()),
        ]
        return pystray.Icon("local-dictation", image, "Local Dictation", pystray.Menu(*items))

    # ----- recent transcripts -----------------------------------------------
    def _build_recent_menu(self) -> pystray.Menu:
        """Fixed slots whose text/visibility track ``self.history`` live.

        pystray re-reads item ``text``/``visible`` callables on ``update_menu()``,
        so we never rebuild the Menu object — one slot per history position, each
        hidden until that position is filled.
        """
        def slot(i: int) -> pystray.MenuItem:
            # Each call to slot() binds its own ``i`` via closure, so the lambdas
            # need no default-arg trick — and pystray rejects action callables
            # whose arg count (including defaults) exceeds 2.
            return pystray.MenuItem(
                lambda item: self._recent_label(i),
                lambda icon, item: self._copy_recent(i),
                visible=lambda item: i < len(self.history.items()),
            )

        empty = pystray.MenuItem("(none yet)", None, enabled=False,
                                 visible=lambda item: not self.history.items())
        return pystray.Menu(empty, *[slot(i) for i in range(self.history.size)])

    def _recent_label(self, i: int) -> str:
        items = self.history.items()
        if i >= len(items):
            return ""
        text = " ".join(items[i].split())  # collapse newlines for a one-line label
        preview = text if len(text) <= 50 else text[:47] + "…"
        return f"{i + 1}. {preview}"

    def _copy_recent(self, i: int) -> None:
        items = self.history.items()
        if i < len(items):
            pyperclip.copy(items[i])
            log.info("re-copied recent transcript #%d to clipboard", i + 1)

    @staticmethod
    def _make_icon_image() -> Image.Image:
        """Draw a simple microphone glyph for the tray icon."""
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((26, 12, 38, 38), radius=6, fill=(76, 175, 80, 255))  # capsule
        d.arc((20, 26, 44, 48), start=0, end=180, fill=(76, 175, 80, 255), width=3)  # cradle
        d.line((32, 48, 32, 54), fill=(76, 175, 80, 255), width=3)  # stem
        d.line((24, 54, 40, 54), fill=(76, 175, 80, 255), width=3)  # base
        return img

    def _open_config(self) -> None:
        os.startfile(CONFIG_PATH)  # type: ignore[attr-defined]  # Windows-only

    def _open_log(self) -> None:
        os.startfile(LOG_PATH)  # type: ignore[attr-defined]  # Windows-only

    # ----- lifecycle ---------------------------------------------------------
    def quit(self) -> None:
        log.info("quitting")
        try:
            if self.hotkey_listener:
                self.hotkey_listener.stop()
        finally:
            self.icon.stop()
            self._post(self.root.destroy)

    def run(self) -> None:
        # Global hotkey listener (its own thread). Marshals to the main thread.
        hotkey = self.config.get("hotkey", "<ctrl>+<alt>+<space>")
        cancel_hotkey = self.config.get("cancel_hotkey", "")
        bindings = {hotkey: lambda: self._post(self.toggle)}
        if cancel_hotkey:
            bindings[cancel_hotkey] = lambda: self._post(self.cancel)
        self.hotkey_listener = keyboard.GlobalHotKeys(bindings)
        self.hotkey_listener.start()
        log.info("hotkeys registered: toggle=%s cancel=%s", hotkey, cancel_hotkey or "(none)")

        # Tray icon (its own thread).
        threading.Thread(target=self.icon.run, daemon=True, name="tray").start()

        # Pre-warm the model so the first transcription is fast.
        threading.Thread(target=self.transcriber.prewarm, daemon=True, name="prewarm").start()

        # Start the UI-queue drainer, then enter the tk event loop.
        self.root.after(20, self._drain_ui_queue)
        log.info("ready — press %s to dictate", hotkey)
        self.root.mainloop()


def main() -> None:
    _setup_logging()
    log.info("=== Local Dictation starting (v%s) ===", __import__("dictation").__version__)
    try:
        App().run()
    except Exception:  # noqa: BLE001 - log fatal startup errors to the file
        log.exception("fatal error")
        raise


if __name__ == "__main__":
    main()
