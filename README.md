# Local Dictation

Background **push-to-talk dictation** for Windows. Press a global hotkey, talk,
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

## Requirements

- Windows, Python 3.12 on PATH.
- [ffmpeg](https://ffmpeg.org/) on PATH (Whisper uses it).
- A CUDA GPU is used automatically if available (falls back to CPU otherwise).

## Install

```powershell
cd C:\projects\zva-local-dictation
pip install -r requirements.txt
```

> For GPU acceleration on a **fresh** machine, install a CUDA build of `torch`
> *before* the line above — see the note at the top of `requirements.txt`.

## Run

Development (keeps a console with live logs):

```powershell
python -m dictation.app
```

Normal use (no console window):

```powershell
pythonw run.pyw
```

## Run automatically at startup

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
| `model`          | Whisper model name (see above).                                |
| `hotkey`         | Start/stop hotkey, pynput syntax, e.g. `<ctrl>+<alt>+<space>`.  |
| `cancel_hotkey`  | Cancel-recording hotkey; `""` to disable.                      |
| `language`       | Forced language (`"en"`); `null` = auto-detect (multilingual). |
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
- **Mic error:** check Windows microphone privacy settings and that a default
  input device exists; set `input_device` explicitly if needed.

See `CLAUDE.md` for architecture, design assumptions, and how to extend the code.
