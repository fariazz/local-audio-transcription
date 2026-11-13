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
    IDLE --hotkey--> RECORDING --hotkey--> TRANSCRIBING --done--> IDLE
                         \--cancel hotkey--> IDLE (cancelled)
"""

import logging
import os
import queue
import signal
import sys
import subprocess
import threading
import tkinter as tk
from pathlib import Path

import pyperclip
# The Xorg pystray fallback has no menus. Cinnamon supports AppIndicator,
# including the Ayatana implementation shipped by Linux Mint.
if sys.platform.startswith("linux"):
    os.environ.setdefault("PYSTRAY_BACKEND", "appindicator")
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
        self.state = LOADING
        self._closing = False
        self._hide_after = None

        # tkinter root stays hidden; only the overlay Toplevel is shown.
        self.root = tk.Tk()
        self.root.withdraw()

        self.overlay = Overlay(self.root)

        self.recorder = Recorder(device=self.config.get("input_device"))
        self.transcriber = None
        self._model_name = self.config.get("model", DEFAULT_MODEL)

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
        if not self._closing:
            self.root.after(20, self._drain_ui_queue)

    def _cancel_hide(self) -> None:
        if self._hide_after is not None:
            self.root.after_cancel(self._hide_after)
            self._hide_after = None

    def _schedule_hide(self, delay: int) -> None:
        self._cancel_hide()
        self._hide_after = self.root.after(delay, self._hide_overlay)

    def _hide_overlay(self) -> None:
        self._hide_after = None
        self.overlay.hide()

    # ----- state machine -----------------------------------------------------
    def toggle(self) -> None:
        """Hotkey action: start recording, or stop+transcribe if recording."""
        if self.state == IDLE:
            if self.transcriber is None:
                self.switch_model(self._model_name)
            else:
                self.start_recording()
        elif self.state == RECORDING:
            self.stop_and_transcribe()
        # In TRANSCRIBING / LOADING the hotkey is intentionally ignored.

    def start_recording(self) -> None:
        self._cancel_hide()
        self.state = RECORDING
        try:
            self.recorder.start()
        except Exception as exc:  # noqa: BLE001 - e.g. no microphone
            log.exception("could not start recording")
            self.state = IDLE
            self.overlay.show_error(f"Mic error: {exc}")
            self._schedule_hide(self.config["auto_hide_ms"])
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
        try:
            audio = self.recorder.stop()
        except Exception as exc:
            log.exception("could not stop recording")
            self._finish_error(f"Mic error: {exc}")
            return
        self.overlay.show_transcribing()

        def work():
            try:
                text = self.transcriber.transcribe(audio)
            except Exception as exc:  # noqa: BLE001
                log.exception("transcription failed")
                self._post(lambda error=str(exc): self._finish_error(f"Transcription failed: {error}"))
                return
            self._post(lambda: self._finish_transcription(text))

        threading.Thread(target=work, daemon=True, name="transcribe").start()

    def _finish_transcription(self, text: str) -> None:
        if text:
            self.history.add(text)
            self.icon.update_menu()  # refresh the "Recent" submenu
            try:
                pyperclip.copy(text)
            except Exception as exc:
                log.exception("clipboard copy failed")
                self._finish_error(f"Clipboard failed; recover text from Recent: {exc}")
                return
            preview = text if len(text) <= 60 else text[:57] + "…"
            self.overlay.show_copied(preview)
            log.info("copied %d chars to clipboard", len(text))
        else:
            self.overlay.show_copied("(no speech detected)")
        self.state = IDLE
        self._schedule_hide(self.config["auto_hide_ms"])

    def _finish_error(self, message: str) -> None:
        self.overlay.show_error(message)
        self.state = IDLE
        self._schedule_hide(max(self.config["auto_hide_ms"], 3000))

    def cancel(self) -> None:
        """Cancel hotkey: stop and discard, copy nothing."""
        if self.state != RECORDING:
            return
        try:
            self.recorder.stop()
        except Exception as exc:
            log.exception("could not cancel recording")
            self._finish_error(f"Mic error: {exc}")
            return
        self.state = IDLE
        self.overlay.hide()
        log.info("recording cancelled")

    # ----- model switching ---------------------------------------------------
    def switch_model(self, name: str) -> None:
        """Tray-menu action: load a different model in the background."""
        if name == self._model_name and self.transcriber is not None:
            return
        if self.state != IDLE:
            return
        self._cancel_hide()
        self.state = LOADING
        self.overlay.show_loading(model_label(name))

        def work():
            try:
                if self.transcriber is None:
                    self.transcriber = Transcriber(name, self.config.get("language"),
                                                   self.config.get("initial_prompt", ""))
                else:
                    self.transcriber.switch_model(name)
            except Exception as exc:  # noqa: BLE001
                log.exception("model switch failed")
                self._post(lambda error=str(exc): self._finish_error(f"Could not load {name}: {error}"))
                return
            self._post(lambda: self._model_ready(name))

        threading.Thread(target=work, daemon=True, name="switch-model").start()

    def _model_ready(self, name: str) -> None:
        self._model_name = name
        self.config["model"] = name
        save_config(self.config)
        self.state = IDLE
        self.overlay.hide()
        self.icon.update_menu()
        log.info("ready — press %s to dictate", self.config["hotkey"])

    def _load_initial_model(self) -> None:
        try:
            self.transcriber = Transcriber(self._model_name, self.config.get("language"),
                                           self.config.get("initial_prompt", ""))
            self.transcriber.prewarm()
        except Exception as exc:
            log.exception("model startup failed")
            self._post(lambda error=str(exc): self._finish_error(f"Model failed to load: {error}"))
            return
        self._post(lambda: self._model_ready(self._model_name))

    # ----- tray icon ---------------------------------------------------------
    def _build_tray_icon(self) -> pystray.Icon:
        image = self._make_icon_image()

        def model_item(mid: str, label: str) -> pystray.MenuItem:
            return pystray.MenuItem(
                label,
                lambda icon, item: self._post(lambda: self.switch_model(mid)),
                checked=lambda item, m=mid: self._model_name == m,
                radio=True,
            )

        items = [
            pystray.MenuItem(lambda item: f"Model: {model_label(self._model_name)}",
                             None, enabled=False),
            pystray.MenuItem("Start / finish dictation", lambda icon, item: self._post(self.toggle)),
            pystray.MenuItem("Cancel recording", lambda icon, item: self._post(self.cancel)),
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
            pystray.MenuItem("Quit", lambda icon, item: self._post(self.quit)),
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
                lambda icon, item: self._post(lambda: self._copy_recent(i)),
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
            try:
                pyperclip.copy(items[i])
            except Exception as exc:
                log.exception("clipboard re-copy failed")
                self._finish_error(f"Clipboard failed: {exc}")
                return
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
        self._open_file(CONFIG_PATH)

    def _open_log(self) -> None:
        self._open_file(LOG_PATH)

    @staticmethod
    def _open_file(path: Path) -> None:
        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", str(path)])

    # ----- lifecycle ---------------------------------------------------------
    def quit(self) -> None:
        if self._closing:
            return
        log.info("quitting")
        self._closing = True
        self._cancel_hide()
        try:
            if self.state == RECORDING:
                self.recorder.stop()
            if self.hotkey_listener:
                self.hotkey_listener.stop()
        finally:
            self.icon.stop()
            self.root.destroy()

    def run(self) -> None:
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, lambda *_: self._post(self.quit))
            signal.signal(signal.SIGINT, lambda *_: self._post(self.quit))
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
        self.overlay.show_loading(model_label(self._model_name))
        threading.Thread(target=self._load_initial_model, daemon=True, name="load-model").start()

        # Start the UI-queue drainer, then enter the tk event loop.
        self.root.after(20, self._drain_ui_queue)
        log.info("loading model; hotkeys registered")
        self.root.mainloop()


def main() -> None:
    # A desktop launcher and login autostart can run at the same time. Keep a
    # per-user lock open for the whole process to prevent duplicate listeners.
    instance_lock = None
    if sys.platform.startswith("linux"):
        import fcntl
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/local-dictation-{os.getuid()}"))
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        instance_lock = open(runtime / "local-dictation.lock", "a+")
        try:
            fcntl.flock(instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Local Dictation is already running.")
            return
        instance_lock.seek(0)
        instance_lock.truncate()
        instance_lock.write(str(os.getpid()))
        instance_lock.flush()
    _setup_logging()
    log.info("=== Local Dictation starting (v%s) ===", __import__("dictation").__version__)
    try:
        App().run()
    except Exception:  # noqa: BLE001 - log fatal startup errors to the file
        log.exception("fatal error")
        raise


if __name__ == "__main__":
    main()
