"""Microphone capture.

Records mono audio at 16 kHz float32 — the exact format Whisper expects — into
an in-memory buffer. No temporary WAV file is written; :meth:`Recorder.stop`
returns a numpy array that is fed straight to ``model.transcribe``.

A running RMS *level* (0.0 .. ~1.0) is exposed for the overlay's level meter.
"""

import logging
import threading

import numpy as np
import sounddevice as sd

log = logging.getLogger(__name__)

# Whisper operates on 16 kHz mono audio; record natively at that rate so no
# resampling is needed.
SAMPLE_RATE = 16000
CHANNELS = 1


class Recorder:
    """Start/stop microphone capture into a numpy float32 buffer."""

    def __init__(self, device=None):
        # device: None (system default), an int index, or a name substring.
        self.device = device
        self._frames: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._lock = threading.Lock()
        self.level = 0.0  # most recent RMS amplitude, read by the overlay

    def _callback(self, indata, frames, time_info, status):
        """sounddevice audio-thread callback: buffer the block, update level."""
        if status:
            log.debug("audio status: %s", status)
        with self._lock:
            self._frames.append(indata.copy())
        # Root-mean-square amplitude of this block as a rough loudness signal.
        self.level = float(np.sqrt(np.mean(np.square(indata))))

    def start(self) -> None:
        """Begin recording. Safe to call only when not already recording."""
        with self._lock:
            self._frames = []
        self.level = 0.0
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            device=self.device,
            callback=self._callback,
        )
        try:
            self._stream.start()
        except Exception:
            self._stream.close()
            self._stream = None
            raise
        log.info("recording started (device=%s)", self.device)

    def stop(self) -> np.ndarray:
        """Stop recording and return the captured audio as a 1-D float32 array."""
        if self._stream is not None:
            stream, self._stream = self._stream, None
            try:
                stream.stop()
            finally:
                stream.close()
        self.level = 0.0
        with self._lock:
            if not self._frames:
                return np.zeros(0, dtype=np.float32)
            audio = np.concatenate(self._frames, axis=0).flatten()
            self._frames = []
        log.info("recording stopped (%.2f s captured)", len(audio) / SAMPLE_RATE)
        return audio
