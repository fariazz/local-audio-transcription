"""Configuration loading and saving.

The config lives in ``config.json`` in the project root (next to ``run.pyw``),
so it is easy to find and edit by hand. On first run the file is created from
:data:`DEFAULTS`. Any keys missing from an existing file are filled in from the
defaults, so upgrades that add new settings keep working.

Settings
--------
model        : Model ID. Default ``"nvidia/parakeet-tdt-0.6b-v3"``. Fallbacks:
               ``"small.en"``, ``"medium"``, ``"large-v3"``. ``*.en`` models are
               English-only and faster; the others are multilingual.
hotkey       : Global hotkey to start/stop recording (pynput notation), e.g.
               ``"<ctrl>+<alt>+<space>"``. Pressing it again stops + transcribes.
cancel_hotkey: Global hotkey to cancel the current recording. ``""`` disables it.
language     : Forced transcription language (``"en"``). Set to ``null`` to let
               Whisper auto-detect (only meaningful for multilingual models).
input_device : Microphone. ``null`` = system default. May be an integer device
               index or a partial device-name string (see ``sounddevice``).
auto_hide_ms : How long the "Copied" overlay stays visible before hiding.
initial_prompt: Words/phrases to bias transcription toward — great for proper
               nouns and jargon Whisper's 2022-era training never saw (e.g.
               ``"Zenva, Claude Code, Anthropic"``). ``""`` disables it.
history_size : How many recent transcripts to keep for re-copying from the tray
               "Recent" menu. Default ``3``. Set to ``0`` to disable history.
"""

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

# config.json sits in the project root: <root>/dictation/config.py -> parents[1]
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"

DEFAULTS = {
    # Default engine = NVIDIA Parakeet v3 (top of the Open ASR Leaderboard).
    # Any name containing "parakeet" uses the transformers backend; other names
    # (e.g. "base.en", "medium", "large-v3") use the Whisper backend.
    "model": "nvidia/parakeet-tdt-0.6b-v3",
    "hotkey": "<ctrl>+<alt>+<space>",
    "cancel_hotkey": "<ctrl>+<alt>+x",
    "language": "en",
    "input_device": None,
    "auto_hide_ms": 1500,
    "initial_prompt": "",
    "history_size": 3,
}


def load_config() -> dict:
    """Return the config dict, creating/patching ``config.json`` as needed."""
    config = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                config.update(json.load(fh))
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Could not read %s (%s); using defaults.", CONFIG_PATH, exc)
    else:
        log.info("No config found; writing defaults to %s", CONFIG_PATH)
    # Persist so that any newly-added default keys end up in the file on disk.
    save_config(config)
    return config


def save_config(config: dict) -> None:
    """Write *config* to ``config.json`` (pretty-printed, UTF-8)."""
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2)
            fh.write("\n")
    except OSError as exc:
        log.error("Could not write %s: %s", CONFIG_PATH, exc)
