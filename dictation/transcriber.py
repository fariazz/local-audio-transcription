"""Speech-to-text engines and a unified front-end.

Two backends are supported, selected automatically by the model name:

* **Parakeet** (default) — ``nvidia/parakeet-tdt-0.6b-v3`` run via the
  ``transformers`` ASR pipeline. As of 2026 this is at/near the top of Hugging
  Face's Open ASR Leaderboard: more accurate than Whisper large-v3, far faster,
  multilingual (25 languages, auto-detected), with punctuation + capitalization
  built in. Any model name containing "parakeet" uses this backend.

* **Whisper** — OpenAI Whisper (``base.en``, ``small.en``, ``medium``,
  ``large-v3``, …) via the ``openai-whisper`` package. Kept as a fallback and
  for offline/no-transformers setups. Supports ``language`` and ``initial_prompt``.

The model is loaded once and kept resident in GPU memory (the big win over
shelling out per-utterance). All model access is serialized with a lock so a
runtime model switch can't race an in-flight transcription.
"""

import logging
import threading

import numpy as np

try:
    import torch
    _HAS_TORCH = True
except ImportError:  # torch is a dependency of both backends; should be present
    _HAS_TORCH = False

from .recorder import SAMPLE_RATE

log = logging.getLogger(__name__)

# Default = Parakeet v3 (newest, top of the Open ASR Leaderboard for our use).
DEFAULT_MODEL = "nvidia/parakeet-tdt-0.6b-v3"

# Models offered in the tray "Model" menu, with friendly labels.
AVAILABLE_MODELS = [
    ("nvidia/parakeet-tdt-0.6b-v3", "Parakeet v3 (recommended)"),
    ("large-v3", "Whisper large-v3"),
    ("medium", "Whisper medium"),
    ("small.en", "Whisper small.en"),
    ("base.en", "Whisper base.en"),
]


def model_label(name: str) -> str:
    """Friendly display name for a model id (falls back to the id itself)."""
    for mid, label in AVAILABLE_MODELS:
        if mid == name:
            return label
    return name


def _device() -> str:
    return "cuda" if (_HAS_TORCH and torch.cuda.is_available()) else "cpu"


def _is_parakeet(name: str) -> bool:
    return "parakeet" in name.lower()


class _ParakeetBackend:
    """NVIDIA Parakeet via the transformers ASR pipeline."""

    def __init__(self, model_name: str):
        from transformers import pipeline  # imported lazily; heavy

        self.model_name = model_name
        dev = _device()
        log.info("loading Parakeet %r on %s ...", model_name, dev)
        self._pipe = pipeline(
            "automatic-speech-recognition",
            model=model_name,
            device=0 if dev == "cuda" else -1,
        )
        log.info("Parakeet %r ready", model_name)

    def transcribe(self, audio: np.ndarray) -> str:
        # Parakeet wants 16 kHz mono float32 — exactly what Recorder produces.
        out = self._pipe({"raw": audio, "sampling_rate": SAMPLE_RATE})
        if isinstance(out, list):  # batched pipelines return a list
            out = out[0] if out else {}
        return (out.get("text") or "").strip()


class _WhisperBackend:
    """OpenAI Whisper via the openai-whisper package."""

    def __init__(self, model_name: str, language, initial_prompt: str):
        import whisper  # imported lazily

        self.model_name = model_name
        self.language = language
        self.initial_prompt = initial_prompt or None
        self.device = _device()
        log.info("loading Whisper %r on %s ...", model_name, self.device)
        self._model = whisper.load_model(model_name, device=self.device)
        log.info("Whisper %r ready", model_name)

    def transcribe(self, audio: np.ndarray) -> str:
        kwargs = {"fp16": self.device == "cuda"}
        if self.language:
            kwargs["language"] = self.language
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt
        result = self._model.transcribe(audio, **kwargs)
        return result.get("text", "").strip()


class Transcriber:
    """Unified front-end that owns the active backend and can switch it."""

    def __init__(self, model_name: str = DEFAULT_MODEL, language="en",
                 initial_prompt: str = ""):
        self.language = language
        self.initial_prompt = initial_prompt
        self.device = _device()
        self.model_name = model_name
        self._lock = threading.Lock()
        log.info("Transcriber using device=%s", self.device)
        self._backend = self._make_backend(model_name)

    def _make_backend(self, name: str):
        if _is_parakeet(name):
            return _ParakeetBackend(name)
        return _WhisperBackend(name, self.language, self.initial_prompt)

    def switch_model(self, name: str) -> None:
        """Load a different model/backend, replacing the current one."""
        if name == self.model_name:
            return
        with self._lock:
            self._backend = self._make_backend(name)
            self.model_name = name

    def transcribe(self, audio: np.ndarray) -> str:
        if audio is None or len(audio) == 0:
            return ""
        with self._lock:
            return self._backend.transcribe(audio)

    def prewarm(self) -> None:
        """One tiny silent transcription so model/CUDA kernels are compiled.

        Without this the first real transcription pays a one-off warm-up cost.
        Called from a background thread at startup.
        """
        log.info("pre-warming model ...")
        silent = np.zeros(SAMPLE_RATE // 2, dtype=np.float32)  # 0.5 s
        try:
            self.transcribe(silent)
            log.info("pre-warm complete")
        except Exception:  # noqa: BLE001 - warm-up must not crash startup
            log.exception("pre-warm failed (non-fatal)")
