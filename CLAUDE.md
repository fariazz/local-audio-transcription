# CLAUDE.md — architecture, assumptions, and how to change things

This document is for whoever maintains/extends **Local Dictation** (human or AI).
For end-user install/run instructions see `README.md`.

## What this is

A single resident Linux (Cinnamon/X11) or Windows process that turns speech into clipboard text on
demand. Press a global hotkey → record mic → transcribe locally with Whisper →
copy to clipboard. Offline, GPU-accelerated when available.

## Project layout

```
zva-local-dictation/
├── dictation/
│   ├── __init__.py      # package docstring + __version__
│   ├── config.py        # load/save config.json (defaults, patching)
│   ├── recorder.py      # sounddevice mic capture -> numpy float32 @16kHz
│   ├── transcriber.py   # Whisper model load/switch/transcribe/prewarm
│   ├── overlay.py       # tkinter always-on-top status window
│   ├── history.py       # rolling in-memory store of the last N transcripts
│   └── app.py           # tray icon + hotkey + state machine (entry point)
├── run.pyw              # windowless launcher (pythonw); redirects streams; used at startup
├── requirements.txt
├── install-startup.ps1  # Startup-folder shortcut (+ launches app)
├── uninstall-startup.ps1
├── setup-linux.sh       # private Linux dependencies + CUDA + model download
├── run-linux.sh         # Linux environment + launcher
├── install-startup.py   # Linux application-menu and login-startup entries
├── config.json          # created on first run (gitignored)
├── dictation.log        # runtime log (logging module)
├── dictation.out.log    # raw stdout/stderr under pythonw (runtime)
├── dictation.crash.log  # fatal startup traceback, if any (runtime)
├── README.md
└── CLAUDE.md            # this file
```

## Runtime flow

1. `run.pyw` (or `python -m dictation.app`) calls `dictation.app.main()`.
2. `main()` sets up file logging, constructs `App`, and calls `App.run()`.
3. `App.run()` starts three background threads — hotkey listener, tray icon,
   model load/pre-warm — then enters the tkinter `mainloop()` on the main thread.
   Initial state is `LOADING`; the model becomes available in the worker, then
   `_model_ready` transitions to `IDLE` on the UI thread.
4. Hotkey toggles the state machine: `IDLE → RECORDING → TRANSCRIBING → IDLE`.
   `Ctrl+Alt+X` cancels from `RECORDING`. The tray "Model" menu drives a `LOADING`
   transition.

## Threading model (read before touching `app.py`)

tkinter requires that **all** widget calls happen on the main thread. Multiple
libraries each spawn their own thread, so the single invariant is:

> Only the main thread touches tkinter. Every other thread schedules UI work via
> `App._post(fn)`.

- `App._post(fn)` puts a zero-arg callable on `self._ui_queue`.
- `App._drain_ui_queue()` runs on the main thread (rescheduled every 20 ms by
  `root.after`) and executes those callables.
- Threads involved:
  - **main** — tkinter root + overlay (root is `withdraw()`n; only the overlay
    `Toplevel` is ever shown).
  - **hotkey** — `pynput.keyboard.GlobalHotKeys`; its callback only calls
    `_post(self.toggle)`.
  - **tray** — `pystray` icon/menu; callbacks queue state-changing actions with
    `_post` before calling `App` methods.
  - **worker** — short-lived threads for transcription and model switching, so
    the UI never blocks. Whisper releases the GIL during compute.

If you add UI updates from any non-main thread, route them through `_post`.

## Module responsibilities & key APIs

- **config.py** — `load_config()` returns a dict, creating/patching
  `config.json` (path = project root). `save_config(dict)` persists it.
  `DEFAULTS` is the source of truth for available settings.
- **recorder.py** — `Recorder(device).start()` / `.stop() -> np.ndarray`. Audio
  is **16 kHz mono float32** (Whisper's native format — no resampling, no temp
  WAV). `recorder.level` is a live RMS value for the overlay meter.
- **transcriber.py** — `Transcriber(model_name, language, initial_prompt)` is a
  facade over two backends, chosen by model name (`_is_parakeet`):
  `_ParakeetBackend` (transformers ASR pipeline, default) and `_WhisperBackend`
  (openai-whisper). Public API: `transcribe(np_audio) -> str`,
  `switch_model(name)` (rebuilds the backend), `prewarm()`. All access is under a
  lock so a switch can't race a transcription. `AVAILABLE_MODELS` is a list of
  `(model_id, label)` tuples shown in the tray menu; `model_label(id)` maps id →
  friendly label; `DEFAULT_MODEL` is the Parakeet id. Both backends consume the
  same 16 kHz mono float32 array from `recorder.py`.
- **history.py** — `History(size)` is a capped, newest-first list of transcripts
  held **in memory only** (never written to disk; lost on exit). `add(text)`
  prepends and drops the oldest beyond `size` (dedups an identical newest);
  `items()` returns a copy. A safety net for lost clipboard text, not a
  searchable log. `size=0` disables it.
- **overlay.py** — `Overlay(root)` makes a hidden borderless `Toplevel`. Methods
  `show_recording/show_transcribing/show_loading/show_copied/show_error/hide`
  and `set_level`. It never accepts focus or binds recording-control keys.
- **app.py** — `App` ties it together. State machine methods: `toggle`,
  `start_recording`, `stop_and_transcribe`, `cancel`, `switch_model`. Tray menu
  built in `_build_tray_icon`. Logging to `dictation.log` via `_setup_logging`.

## Design decisions & assumptions

- **Default engine = NVIDIA Parakeet v3**, not Whisper. `parakeet-tdt-0.6b-v3`
  (mid-2026) tops the HF Open ASR Leaderboard for this use case: beats Whisper
  large-v3 on accuracy, is far faster, multilingual, and emits punctuation +
  capitalization with no `initial_prompt` tricks. It runs via the `transformers`
  ASR pipeline (**requires `transformers >= 5` + `librosa`**). Whisper is kept as
  a fallback backend (and honors `language`/`initial_prompt`, which Parakeet
  ignores). The pure-accuracy leaders (Canary-Qwen-2.5B etc.) are LLM-decoder
  models 10–100× slower — rejected for an interactive dictation tool. To re-check
  the landscape, see Hugging Face's Open ASR Leaderboard.
- **Resident, model-in-memory.** The big win over shelling out per-utterance is
  loading the model once and keeping it warm. Parakeet loads in ~5–6 s at startup
  then transcribes a short clip in well under a second on CUDA.
- **Toggle, not push-to-talk.** The start/stop hotkey starts recording and
  pressing it again stops + transcribes. A separate `cancel_hotkey` cancels.
- **The overlay never takes focus.** No `focus_force`, and on Windows it is
  marked `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` (see `Overlay._make_noactivate`).
  Rationale: the user dictates *while* working in another window, and an
  always-on-top borderless window can't reliably hold keyboard focus anyway — an
  Enter-to-stop binding leaked newlines into the app underneath. So there are
  **no Enter/Esc bindings**; all control is via global hotkeys. Do not re-add
  `focus_force` or key bindings to the overlay.
- **`initial_prompt` for vocabulary.** Whisper models are 2022-2023 era and miss
  recent proper nouns/jargon. `config.json`'s `initial_prompt` biases the decoder
  toward a supplied word list; passed through in `Transcriber.transcribe`.
- **Default hotkey `Ctrl+Alt+Space`.** `Win+D` (the user's first idea) is taken
  by Windows; Win+<key> combos are largely reserved. The hotkey is configurable.
- **No temp files.** Audio goes straight from sounddevice to a numpy array to
  Whisper.
- **Language.** Default Parakeet v3 auto-detects language. `language="en"` only
  applies to the Whisper fallback; set it to `null` for Whisper auto-detection.
- **GUI is tkinter** (stdlib) to avoid a heavy Qt dependency for a tiny overlay.
- **Linux desktop integration:** `run-linux.sh` exposes private Tk/xclip packages
  from `.linux/local`, selects pystray's AppIndicator backend (the Xorg fallback
  has no menus), and uses `.venv` with system GTK bindings. `setup-linux.sh`
  bootstraps this without sudo. `install-startup.py` installs XDG menu/autostart
  entries. `main()` holds a per-user flock to prevent duplicate listeners and
  handles SIGTERM/SIGINT through the UI queue. X11 is required for pynput.
- **Linux overlay:** EWMH notification type plus X11 `WM_HINTS InputHint=False`
  keep the overlay passive. No focus calls or overlay keyboard bindings.
- **Platform-specific file opening:** `os.startfile` on Windows, `xdg-open` on
  Linux. Windows `pythonw` and PowerShell startup scripts remain available.
- **UI transitions:** tray actions queue model/recording/re-copy/quit work to the
  Tk thread. Model loading and switching run in workers, with completion posted
  back to Tk. Delayed overlay hides are cancelled when a new interaction starts.
  Capture exception text in lambda defaults: Python clears `except ... as exc`
  bindings before queued callbacks run. Clipboard failures preserve Recent history.
- **Pre-warm on startup** is intentional: without it the first real
  transcription pays a one-off CUDA warm-up (~1-2 s).
- **Recent-transcripts safety net.** Each successful transcript is pushed to
  `history.py` (default 3, `history_size` in config) and appears under the tray
  "Recent (click to re-copy)" submenu — for when you forget to paste or clobber
  the clipboard. The submenu uses fixed slots whose `text`/`visible` callables
  read `self.history` live; `App._finish_transcription` calls `icon.update_menu()`
  so it refreshes without rebuilding the `Menu`. In-memory only (nothing hits
  disk), and deliberately not a full log.

## Common changes

- **Add a config option:** add it to `DEFAULTS` in `config.py`, read it where
  needed (usually in `App.__init__`/`run`). Existing files auto-patch on load.
- **Change/add a model in the menu:** edit `AVAILABLE_MODELS` (list of
  `(model_id, label)` tuples) in `transcriber.py`. A name containing "parakeet"
  routes to the Parakeet backend; anything else to Whisper. To add a *third*
  engine, add a backend class and extend `Transcriber._make_backend`.
- **Change the hotkey default:** `DEFAULTS["hotkey"]` in `config.py` (pynput
  syntax, e.g. `<ctrl>+<shift>+d`). Users override via `config.json`.
- **Restyle the overlay:** colors/sizes are constants at the top of `overlay.py`.
- **Push-to-talk variant:** replace the `GlobalHotKeys` toggle with a
  `keyboard.Listener` tracking key down/up, calling `start_recording` on press
  and `stop_and_transcribe` on release. Keep all UI calls behind `_post`.
- **Auto-paste instead of clipboard:** after `pyperclip.copy`, send Ctrl+V via
  `pynput.keyboard.Controller`. (Left out by default — clipboard is safer and
  less surprising.)

## Testing

No automated tests yet (it's GUI + audio + global-hotkey heavy). Manual smoke
tests that don't need the GUI:

```powershell
$env:PYTHONPATH="C:\projects\zva-local-dictation"
# imports + config + tray image + audio device
python -c "import dictation.app, sounddevice as sd; print(sd.query_devices(kind='input')['name'])"
# model load + transcribe a synthetic array
python -c "import numpy as np; from dictation.transcriber import Transcriber; t=Transcriber('base.en','en'); print(repr(t.transcribe((np.random.randn(16000)*0.001).astype('float32'))))"
```

Full end-to-end requires a desktop session: launch, press Ctrl+Alt+Space,
speak, press Ctrl+Alt+Space again, paste. Ctrl+Alt+X cancels. Check `dictation.log` if anything misbehaves.

## Gotchas

- `pythonw` has **no console**, so `sys.stdout`/`sys.stderr` are `None`. Some
  libraries choke on that during import/startup, which silently kills the app
  before logging is configured. `run.pyw` works around this by redirecting both
  streams to `dictation.out.log` *before* importing the app, and writes any
  fatal traceback to `dictation.crash.log`. If the app won't start, read those
  two files first. (Do not "simplify" run.pyw by removing the redirect.)
- Always check `dictation.log` for normal runtime logging.
- A borderless (`overrideredirect`) window can miss keyboard focus; that's why
  the hotkey doubles as the stop action.
- Some other app grabbing the same global hotkey will silently win — change it.
- `fp16=True` is only passed on CUDA; CPU uses fp32 automatically.

## Linux validation

Validated on Linux Mint 22.3 Cinnamon/X11, Python 3.12.3, RTX 4090 Laptop GPU,
PyTorch 2.11.0+cu128, and transformers 5.22.2. A desktop smoke run covered offline
CUDA model loading, real microphone capture, both XTest-driven shortcuts,
focus/position, speech-fixture transcription to clipboard, history re-copy,
clipboard and worker failures, and stale overlay timers (13 checks passed).

Use `./run-linux.sh` for the live desktop process. Check `dictation.log` for the
selected CUDA device, successful model warm-up, recording, and clipboard events.
`python3 install-startup.py --no-launch` installs desktop entries without opening
another instance. Runtime artifacts (`.venv`, `.linux`, config and logs) are ignored.
