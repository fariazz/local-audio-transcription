"""Local Dictation — background speech-to-clipboard with Parakeet or Whisper.

This package runs as a single resident process on Linux (X11) or Windows. A global hotkey
(default Ctrl+Alt+Space) toggles microphone recording; when you stop, the audio
is transcribed locally (on the GPU if available) and the resulting
text is copied to the clipboard.

Modules
-------
config       : load/save the JSON config (model, hotkey, language, ...).
recorder     : capture microphone audio into a numpy array via sounddevice.
transcriber  : load/keep-warm a Parakeet or Whisper model and transcribe audio.
overlay      : the small always-on-top status window (tkinter).
history      : rolling store of the last N transcripts (re-copy from the tray).
app          : wires everything together (tray icon, hotkey, state machine).

Entry point
-----------
``python -m dictation.app``  (visible console, for development)
``pythonw run.pyw``          (no console, used for normal/startup use)
``./run-linux.sh``           (Linux virtual environment and desktop integration)
"""

__version__ = "1.0.0"
