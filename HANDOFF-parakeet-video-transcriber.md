# Handoff: port the video/audio transcriber from Whisper → NVIDIA Parakeet v3

**For:** the Claude Code agent in the WSL repo that owns `video_audio_transcriber.py`.
**Goal:** swap the transcription engine from OpenAI Whisper to **NVIDIA
`parakeet-tdt-0.6b-v3`** for much better accuracy + speed, while keeping the exact
same CLI (`text` / `srt` / `vtt`, thin ~6-word caption lines).

## Why Parakeet v3 (verified, June 2026)

On a sibling project we benchmarked this on the Windows side of the same machine:
Parakeet v3 is at/near the top of Hugging Face's **Open ASR Leaderboard** — more
accurate than Whisper large-v3, dramatically faster, multilingual (25 langs,
auto-detected), and emits **punctuation + capitalization** natively. On a real
test sentence it transcribed perfectly and capitalized proper nouns ("Parakeet",
"Nvidia") with no prompt hacks.

## Engine decision for THIS tool

You are on **Linux (WSL)**, where **NeMo installs cleanly** (on Windows it's
painful — that's why the sibling project used the `transformers` route instead).
NeMo is the better fit here because this is a *video* tool:

- **Native long-audio support** (local attention → multi-hour files) — important,
  videos are long; the plain `transformers` pipeline needs manual chunking.
- **Native word + segment timestamps** → clean `srt`/`vtt` generation, replacing
  Whisper's `get_writer`. So you can go **full Parakeet, including subtitles**.

> Lighter alternative (text-only, no NeMo): `pip install "transformers>=5" librosa`
> and `pipeline("automatic-speech-recognition", model="nvidia/parakeet-tdt-0.6b-v3")`.
> Good for the `text` format, but for `srt`/`vtt` you'd need `return_timestamps`
> (coarser) — NeMo is the recommended path for this subtitle-capable tool.

## 1. Environment setup (run inside WSL)

```bash
# System deps
sudo apt-get update && sudo apt-get install -y ffmpeg libsndfile1

# Use the repo's existing venv/python. Install CUDA-enabled torch FIRST so NeMo
# doesn't pull a CPU-only build. Match your CUDA — cu126 matches the Windows-side
# driver (R596) on this machine; WSL uses the Windows GPU driver automatically.
pip install torch --index-url https://download.pytorch.org/whl/cu126

# NeMo ASR (Linux-friendly). This is a large install.
pip install -U "nemo_toolkit[asr]"

# Sanity: confirm the GPU is visible from inside WSL
python -c "import torch; print('cuda:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')"
```

If `torch.cuda.is_available()` is `False`: ensure the Windows NVIDIA driver
supports WSL (it does on this machine) and that you installed a CUDA torch wheel,
not the default CPU wheel. Parakeet still runs on CPU, just slower.

## 2. Model download (separate from Windows)

The model is **NOT shared** with the Windows side — WSL has its own filesystem.
On first run NeMo downloads `nvidia/parakeet-tdt-0.6b-v3` (~2.4 GB) to
`~/.cache/huggingface/` inside WSL. That's expected; let it download once.

> Optional reuse of the Windows download (usually not worth it): set
> `export HF_HOME=/mnt/c/Users/pablo/.cache/huggingface`. Cross-filesystem I/O
> over `/mnt/c` is slow; a fresh native download in WSL is recommended.

## 3. Code: drop-in replacement for `video_audio_transcriber.py`

Keeps the same CLI. Adds `--engine {parakeet,whisper}` (default `parakeet`).
`-m/--model` now only applies when `--engine whisper`. Always extracts audio to a
temp 16 kHz mono WAV with ffmpeg first, so every input format (mp4, m4a, mp3,
wav, …) is handled uniformly.

```python
#!/usr/bin/env python3
"""
Transcribe video/audio files to text or subtitles.

Engines:
  parakeet (default)  NVIDIA parakeet-tdt-0.6b-v3 via NeMo — best accuracy/speed,
                      punctuation + capitalization, multilingual, long-audio.
  whisper             OpenAI Whisper (fallback); honors -m tiny|base|small|medium|large.

Usage (for agents):
    python video_audio_transcriber.py <input> -o <out> [-f text|srt|vtt] [--engine parakeet|whisper] [-m <whisper_size>]
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

# ---- shared helpers ---------------------------------------------------------

SAMPLE_RATE = 16000
MAX_WORDS_PER_CUE = 6  # matches the old thin-caption design (~6 words / line)


def extract_audio_16k_mono(input_path: Path) -> Path:
    """Decode any video/audio file to a temp 16 kHz mono WAV via ffmpeg."""
    tmp = Path(tempfile.mkstemp(suffix=".wav")[1])
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(input_path),
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-vn", str(tmp)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return tmp


def _fmt_ts(seconds: float, vtt: bool) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{'.' if vtt else ','}{ms:03d}"


def _cues_from_words(words, max_words=MAX_WORDS_PER_CUE):
    """Group word-timestamps into short cues: (start, end, text)."""
    cues = []
    for i in range(0, len(words), max_words):
        grp = words[i:i + max_words]
        text = " ".join(w["word"].strip() for w in grp).strip()
        if text:
            cues.append((grp[0]["start"], grp[-1]["end"], text))
    return cues


def write_subtitles(cues, output_path: Path, fmt: str):
    vtt = fmt == "vtt"
    lines = ["WEBVTT", ""] if vtt else []
    for idx, (start, end, text) in enumerate(cues, 1):
        if not vtt:
            lines.append(str(idx))
        lines.append(f"{_fmt_ts(start, vtt)} --> {_fmt_ts(end, vtt)}")
        lines.append(text)
        lines.append("")
    output_path.write_text("\n".join(lines), encoding="utf-8")


# ---- Parakeet (NeMo) engine -------------------------------------------------

_PARAKEET_MODEL = "nvidia/parakeet-tdt-0.6b-v3"
_nemo_model = None  # cached across calls in long-running processes


def _load_parakeet():
    global _nemo_model
    if _nemo_model is None:
        import nemo.collections.asr as nemo_asr
        print(f"Loading Parakeet model '{_PARAKEET_MODEL}' (first run downloads ~2.4GB)...")
        _nemo_model = nemo_asr.models.ASRModel.from_pretrained(_PARAKEET_MODEL)
    return _nemo_model


def _normalize_words(hyp):
    """Return [{'word','start','end'}] from a NeMo hypothesis.

    IMPORTANT: NeMo's timestamp schema has shifted across versions. Recent
    versions return seconds in 'start'/'end'; older ones use frame offsets
    ('start_offset') that must be multiplied by the model time stride. VERIFY by
    printing one entry the first time you run this, and adjust if needed.
    """
    ts = getattr(hyp, "timestamp", None) or {}
    raw = ts.get("word", [])
    words = []
    for w in raw:
        start = w.get("start", w.get("start_offset"))
        end = w.get("end", w.get("end_offset"))
        words.append({"word": w.get("word", w.get("char", "")), "start": float(start), "end": float(end)})
    return words


def transcribe_parakeet(wav: Path, need_timestamps: bool):
    model = _load_parakeet()
    out = model.transcribe([str(wav)], timestamps=need_timestamps)
    hyp = out[0]
    text = (getattr(hyp, "text", None) or str(hyp)).strip()
    words = _normalize_words(hyp) if need_timestamps else []
    return text, words


# ---- Whisper engine (fallback) ----------------------------------------------

def transcribe_whisper(input_path: Path, model_size: str, need_timestamps: bool):
    import whisper
    print(f"Loading whisper model '{model_size}'...")
    model = whisper.load_model(model_size)
    result = model.transcribe(str(input_path), verbose=False, word_timestamps=need_timestamps)
    text = str(result["text"]).strip()
    words = []
    if need_timestamps:
        for seg in result.get("segments", []):
            for w in seg.get("words", []):
                words.append({"word": w["word"], "start": float(w["start"]), "end": float(w["end"])})
    return text, words


# ---- main -------------------------------------------------------------------

def transcribe(input_file, output_dir, engine="parakeet", model_size="base", fmt="text"):
    input_path = Path(input_file)
    if not input_path.exists():
        print(f"Error: file not found: {input_path}", file=sys.stderr)
        sys.exit(1)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    need_timestamps = fmt in ("srt", "vtt")

    print(f"Transcribing ({engine}): {input_path}")
    if engine == "parakeet":
        wav = extract_audio_16k_mono(input_path)
        try:
            text, words = transcribe_parakeet(wav, need_timestamps)
        finally:
            wav.unlink(missing_ok=True)
    else:
        text, words = transcribe_whisper(input_path, model_size, need_timestamps)

    if fmt == "text":
        output_path = out_dir / (input_path.stem + ".md")
        output_path.write_text(text, encoding="utf-8")
    else:
        if not words:
            print("Error: engine returned no word timestamps; cannot build subtitles.", file=sys.stderr)
            sys.exit(1)
        output_path = out_dir / (input_path.stem + "." + fmt)
        write_subtitles(_cues_from_words(words), output_path, fmt)

    print(f"Saved transcription to: {output_path}")
    return output_path


def main():
    p = argparse.ArgumentParser(description="Transcribe video/audio to text or subtitles.")
    p.add_argument("input", help="Path to video or audio file (mp4, m4a, mp3, wav, ...)")
    p.add_argument("-o", "--output-dir", required=True, help="Output directory (required)")
    p.add_argument("-f", "--format", default="text", choices=["text", "srt", "vtt"],
                   help="text (.md), srt, or vtt (thin timed subtitles). Default: text")
    p.add_argument("--engine", default="parakeet", choices=["parakeet", "whisper"],
                   help="ASR engine. Default: parakeet (best). 'whisper' = fallback.")
    p.add_argument("-m", "--model", default="base",
                   choices=["tiny", "base", "small", "medium", "large"],
                   help="Whisper size (only used when --engine whisper). Default: base")
    a = p.parse_args()
    transcribe(a.input, a.output_dir, a.engine, a.model, a.format)


if __name__ == "__main__":
    main()
```

## 4. Verify (run all three formats on a real file)

```bash
python video_audio_transcriber.py /full/path/to/sample.mp4 -o ./out -f text
python video_audio_transcriber.py /full/path/to/sample.mp4 -o ./out -f srt
python video_audio_transcriber.py /full/path/to/sample.mp4 -o ./out -f vtt
# Old Whisper path still works:
python video_audio_transcriber.py /full/path/to/sample.mp4 -o ./out -f text --engine whisper -m small
```

Check: `text` `.md` reads cleanly with punctuation/caps; `srt`/`vtt` cues are
short (~6 words) and the timestamps line up with the audio.

## 5. Gotchas / verification notes

- **Timestamp schema:** the single most likely thing to need tweaking is
  `_normalize_words`. The FIRST time you run an `srt`/`vtt`, print a couple of raw
  entries (`print(hyp.timestamp['word'][:3])`) and confirm `start`/`end` are in
  **seconds**. If you see `start_offset`/`end_offset` (frame indices) instead,
  multiply by the model's time stride (≈ `0.08 s` per frame for this FastConformer
  config; verify) to get seconds.
- **NeMo first import is slow** (heavy package) and prints a lot of logging — fine.
- **`transcribe(..., timestamps=True)`** must be set to get word timestamps; for
  plain `text` we pass `False` (faster).
- **Long videos:** NeMo handles long audio; if you hit a memory limit on a very
  long file, transcribe in ffmpeg-split chunks and offset the timestamps, or use
  the model's long-form / local-attention setting.
- **Don't pass video straight to NeMo** — always go through
  `extract_audio_16k_mono` (ffmpeg), as the script does.
- This is **local/offline** after the one-time model download.
```
