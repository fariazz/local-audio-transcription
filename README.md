# Local Dictation

Background **toggle-to-record dictation** for Linux Mint (Cinnamon/X11) and Windows. Press a global hotkey, talk,
and the transcript lands on your clipboard — ready to paste anywhere. Everything
runs **locally**; your
audio never leaves the machine.

## How it works

1. The app runs in the background with a **microphone icon in the system tray**.
2. Press **Ctrl+Alt+Space** (configurable) anywhere → a small overlay appears and
   recording starts. The overlay **does not steal focus**, so you can keep
   reading / scrolling / browsing while you talk.
3. Press **Ctrl+Alt+Space** again to finish and transcribe. Press **Ctrl+Alt+X**
   to cancel.
4. The overlay shows **"Transcribing…"**, then **"✓ Copied to clipboard."**
5. Paste with **Ctrl+V** anywhere.

> Why a hotkey to stop instead of Enter? An always-on-top overlay can't reliably
> hold keyboard focus on Windows, so an Enter binding leaks a newline into the
> app underneath. Using the global hotkey to stop also lets you keep working in
> other windows while dictating.

The model is loaded once into GPU memory and kept warm, so short clips transcribe
almost instantly.

### Recover a lost transcript

Forgot to paste, or copied something else first? The last few transcripts are
kept as a safety net. Open **Tray → Recent (click to re-copy)** and click one to
put it back on the clipboard. It keeps the **3 most recent** by default (change
with `history_size` in `config.json`; set to `0` to disable). They're held in
memory only — nothing is written to disk, so they clear when you quit the app.

**Default model: NVIDIA Parakeet v3** (`nvidia/parakeet-tdt-0.6b-v3`) — at/near the
top of Hugging Face's Open ASR Leaderboard (2026): more accurate than Whisper
large-v3, much faster, multilingual (25 languages, auto-detected), with
punctuation and capitalization built in. OpenAI Whisper is kept as a selectable
fallback. The backend is chosen automatically from the model name (any name
containing "parakeet" → Parakeet; otherwise → Whisper).

## Linux Mint setup (this computer)

The Linux launcher uses an isolated `.venv`, the NVIDIA RTX 4090 via CUDA,
and Cinnamon's AppIndicator tray menu. The shortcuts are unchanged:
**Ctrl+Alt+Space** starts/finishes; **Ctrl+Alt+X** cancels; **Ctrl+V** pastes.
The default microphone follows the system sound settings (currently the
Audio-Technica USB headset).

```bash
./setup-linux.sh
python3 install-startup.py
```

`setup-linux.sh` targets Linux Mint 22 / Ubuntu 24.04 with Python 3.12. It creates
a virtual environment, installs CUDA-enabled PyTorch and the Python dependencies,
and downloads/warms the configured model. Missing Tk, xclip, and evdev packages are
verified against APT's package checksums and extracted into `.linux/local`;
no administrator password or system Python changes are needed. The existing
system GTK, Ayatana AppIndicator, and PortAudio libraries are used.

The installer adds **Local Dictation** to the application menu, enables it at
login, and starts it immediately. A microphone appears in the panel's tray;
click/right-click it for recording controls, models, recent transcripts, config,
log, and Quit. The loading overlay disappears when the model is ready. Opening
the launcher again is safe: only one instance runs per user.

To run manually with live logs:

```bash
./run-linux.sh
```

To remove login autostart (then use **Tray → Quit** to stop the current app):

```bash
python3 install-startup.py --remove
```

Use a **Cinnamon X11** session. Wayland global shortcuts are not supported by
this listener. Model files are cached in `~/.cache/huggingface/hub` (Parakeet)
or `~/.cache/whisper` (Whisper); after the initial download, inference is local.
The fallback Whisper models download only when selected.

## Windows requirements

- Windows, Python 3.12 on PATH.
- [ffmpeg](https://ffmpeg.org/) on PATH (Whisper uses it).
- A CUDA GPU is used automatically if available (falls back to CPU otherwise).

## Windows install

```powershell
cd C:\projects\zva-local-dictation
pip install -r requirements.txt
```

> For GPU acceleration on a **fresh** machine, install a CUDA build of `torch`
> *before* the line above — see the note at the top of `requirements.txt`.

## Windows run

Development (keeps a console with live logs):

```powershell
python -m dictation.app
```

Normal use (no console window):

```powershell
pythonw run.pyw
```

## Windows login startup

```powershell
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
```

This creates a shortcut in your Startup folder and launches the app immediately.
To remove it (and stop the running instance):

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall-startup.ps1
```

## Change the model

Two ways:

- **Tray icon → Model →** pick **Parakeet v3** (default) or a Whisper model. It
  switches live (first use downloads the model once) and remembers your choice.
- Or edit `"model"` in **`config.json`** and restart.

Guide:

- **`nvidia/parakeet-tdt-0.6b-v3`** (default) — best overall: most accurate +
  fastest, punctuation/caps built in, multilingual. Runs via `transformers`.
- **Whisper** (`large-v3`, `medium`, `small.en`, `base.en`) — fallback engine.
  Whisper honors `language` and `initial_prompt` (Parakeet ignores them).

**Why not just the newest Whisper?** Whisper large-v3 is from **Nov 2023**;
Parakeet v3 is newer and beats it on the leaderboard, which is why it's the
default. The pure-accuracy leaders (LLM-decoder models like Canary-Qwen-2.5B) are
10–100× slower — not worth it for instant dictation. For niche proper nouns on
the *Whisper* backend, set `initial_prompt` in `config.json`; Parakeet generally
doesn't need it.

## Configuration (`config.json`)

| Key            | Meaning                                                        |
|----------------|----------------------------------------------------------------|
| `model`          | Parakeet model ID or Whisper model name (see above).                                |
| `hotkey`         | Start/stop hotkey, pynput syntax, e.g. `<ctrl>+<alt>+<space>`.  |
| `cancel_hotkey`  | Cancel-recording hotkey; `""` to disable.                      |
| `language`       | Whisper language (`"en"`); `null` = auto-detect. Parakeet auto-detects. |
| `input_device`   | Mic: `null` = default, or an index/name substring.             |
| `auto_hide_ms`   | How long the "Copied" overlay stays up.                        |
| `initial_prompt` | Words to bias toward (proper nouns/jargon); `""` to disable.   |
| `history_size`   | Recent transcripts kept for re-copying; `0` disables.          |

Created automatically on first run. Open it quickly from **Tray → Open config.json**.

## Troubleshooting

- **Logs:** `dictation.log` in this folder (Tray → Open log). Useful because
  `pythonw` has no console. `dictation.out.log` mirrors raw output and
  `dictation.crash.log` captures fatal startup errors if the app fails to start.
- **Hotkey does nothing:** another app may own the combo — change `hotkey` in
  `config.json`. Confirm the tray icon is present.
- **Mic error:** on Linux, check Sound → Input, the selected microphone, and mute.
  On Windows, check microphone privacy settings. Set `input_device` explicitly
  if needed; on Linux, `"pulse"` follows the PipeWire/PulseAudio default input.
- **No tray menu on Linux:** start with `./run-linux.sh`; it selects the
  AppIndicator backend and exposes the system GTK bindings to the virtualenv.
- **Clipboard on Linux:** the launcher adds the privately installed `xclip` to
  PATH. If a copy fails, the transcript remains available in Recent.

See `CLAUDE.md` for architecture, design assumptions, and how to extend the code.
