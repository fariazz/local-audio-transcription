"""The on-screen status overlay.

A small, borderless, always-on-top window built with tkinter (no extra GUI
dependency). It shows the current state — Listening / Transcribing / Copied /
Loading — plus a live microphone level bar while recording.

THREADING: every method here touches tkinter widgets and therefore must be
called on the main (tk) thread. ``app.py`` guarantees this by routing all
cross-thread calls through a queue that is drained on the main thread.
"""

import logging
import sys
import tkinter as tk

log = logging.getLogger(__name__)

# Colors for the status dot in each state.
_COLOR_RECORDING = "#ff5252"   # red
_COLOR_BUSY = "#ffb300"        # amber (transcribing / loading)
_COLOR_DONE = "#4caf50"        # green
_COLOR_ERROR = "#ff1744"       # bright red

_BG = "#1e1e1e"
_FG = "#f5f5f5"
_FG_DIM = "#9e9e9e"
_BAR_W = 300
_BAR_H = 6


class Overlay:
    """A reusable status window. Created hidden; shown/updated per interaction."""

    def __init__(self, root: tk.Tk):
        self.root = root

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)          # no title bar / borders
        self.win.attributes("-topmost", True)    # stay above other windows
        self.win.attributes("-alpha", 0.93)      # slight transparency
        self.win.configure(bg=_BG)
        self.win.configure(takefocus=False)
        # X11 can reset the initial geometry while mapping a new window. Place
        # it again after that event, once the window has its final dimensions.
        self.win.bind("<Map>", lambda event: self.win.after_idle(self._center_bottom)
                      if event.widget is self.win else None)
        if sys.platform.startswith("linux"):
            # Cinnamon treats notification windows as passive, without adding
            # them to the taskbar or activating them when they are mapped.
            self.win.attributes("-type", "notification")

        pad = tk.Frame(self.win, bg=_BG, padx=18, pady=14)
        pad.pack()

        top = tk.Frame(pad, bg=_BG)
        top.pack(fill="x")
        # Status dot (a filled circle drawn on a tiny canvas).
        self._dot = tk.Canvas(top, width=14, height=14, bg=_BG, highlightthickness=0)
        self._dot_id = self._dot.create_oval(2, 2, 12, 12, fill=_COLOR_RECORDING, outline="")
        self._dot.pack(side="left", padx=(0, 10))
        self._status = tk.Label(top, text="", bg=_BG, fg=_FG,
                                font=("DejaVu Sans" if sys.platform.startswith("linux") else "Segoe UI", 14, "bold"))
        self._status.pack(side="left")

        # Live microphone level bar (only meaningful while recording).
        self._bar = tk.Canvas(pad, width=_BAR_W, height=_BAR_H, bg="#333333",
                              highlightthickness=0)
        self._bar_fill = self._bar.create_rectangle(0, 0, 0, _BAR_H,
                                                     fill=_COLOR_RECORDING, outline="")
        self._bar.pack(pady=(12, 6))

        # Hint / preview line under the bar.
        self._hint = tk.Label(pad, text="", bg=_BG, fg=_FG_DIM,
                              font=("DejaVu Sans" if sys.platform.startswith("linux") else "Segoe UI", 9))
        self._hint.pack()

        # The overlay must NEVER take keyboard focus: the user keeps working in
        # whatever app they were in (browsing docs, etc.) while dictating, and a
        # focus-stealing overlay would (a) interrupt them and (b) leak Enter/Esc
        # into the previous app. Start/stop is driven entirely by global
        # hotkeys (see app.py), not by this window. On Windows we additionally
        # mark the window WS_EX_NOACTIVATE so showing it can't steal focus.
        self._make_noactivate()

    def _make_noactivate(self) -> None:
        """Tell the window manager that this window never accepts focus."""
        try:
            if sys.platform.startswith("linux"):
                from Xlib import Xutil, display

                self.win.update_idletasks()
                connection = display.Display()
                try:
                    window = connection.create_resource_object("window", self.win.winfo_id())
                    window.query_tree().parent.set_wm_hints(flags=Xutil.InputHint, input=0)
                    connection.sync()
                finally:
                    connection.close()
                return
            if sys.platform != "win32":
                return
            import ctypes

            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080  # also hides it from Alt+Tab
            self.win.update_idletasks()
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                  style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception:  # noqa: BLE001 - cosmetic; never block startup
            log.debug("could not set no-activate style", exc_info=True)

    # ----- positioning -------------------------------------------------------
    def _center_bottom(self) -> None:
        """Place the window centered horizontally, low on the primary screen."""
        self.win.update_idletasks()
        w = self.win.winfo_width()
        h = self.win.winfo_height()
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        x = (sw - w) // 2
        y = int(sh * 0.78)
        self.win.geometry(f"+{x}+{y}")

    def _show(self) -> None:
        # Deliberately no focus_force(): showing the overlay must not pull focus
        # away from the user's current app (see __init__).
        self.win.deiconify()
        self.win.lift()
        self._center_bottom()

    # ----- states ------------------------------------------------------------
    def show_recording(self, hint: str = "") -> None:
        self._dot.itemconfig(self._dot_id, fill=_COLOR_RECORDING)
        self._status.config(text="Listening…")
        self._hint.config(text=hint or "press the hotkey again to finish")
        self._bar.pack(pady=(12, 6))
        self.set_level(0.0)
        self._show()

    def show_transcribing(self) -> None:
        self._dot.itemconfig(self._dot_id, fill=_COLOR_BUSY)
        self._status.config(text="Transcribing…")
        self._hint.config(text="transcribing locally on this computer")
        self._bar.pack_forget()
        self._show()

    def show_loading(self, model: str) -> None:
        self._dot.itemconfig(self._dot_id, fill=_COLOR_BUSY)
        self._status.config(text=f"Loading {model}…")
        self._hint.config(text="first use of a model downloads it")
        self._bar.pack_forget()
        self._show()

    def show_copied(self, preview: str) -> None:
        self._dot.itemconfig(self._dot_id, fill=_COLOR_DONE)
        self._status.config(text="✓ Copied to clipboard")
        self._hint.config(text=preview)
        self._bar.pack_forget()
        self._show()

    def show_error(self, message: str) -> None:
        self._dot.itemconfig(self._dot_id, fill=_COLOR_ERROR)
        self._status.config(text="Error")
        self._hint.config(text=message)
        self._bar.pack_forget()
        self._show()

    def set_level(self, level: float) -> None:
        """Update the level bar from an RMS amplitude (~0.0 .. 0.1 for speech)."""
        # Scale so normal speech roughly fills the bar; clamp to [0, 1].
        frac = max(0.0, min(1.0, level * 12.0))
        self._bar.coords(self._bar_fill, 0, 0, int(_BAR_W * frac), _BAR_H)

    def hide(self) -> None:
        self.win.withdraw()
