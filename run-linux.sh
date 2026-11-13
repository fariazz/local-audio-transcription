#!/usr/bin/env bash
set -euo pipefail
DICTATION_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$DICTATION_ROOT"

if [[ "${XDG_SESSION_TYPE:-x11}" == "wayland" ]]; then
    printf '%s\n' 'Local Dictation needs an X11 desktop session for global hotkeys.' >&2
    exit 1
fi

# setup-linux.sh can supply missing desktop packages without administrator access.
DICTATION_LOCAL="$DICTATION_ROOT/.linux/local/usr"
export PATH="$DICTATION_LOCAL/bin:$PATH"
export LD_LIBRARY_PATH="$DICTATION_LOCAL/lib:$DICTATION_LOCAL/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONPATH="$DICTATION_LOCAL/lib/python3/dist-packages:$DICTATION_LOCAL/lib/python3.12:$DICTATION_LOCAL/lib/python3.12/lib-dynload${PYTHONPATH:+:$PYTHONPATH}"
if [[ -d "$DICTATION_LOCAL/share/tcltk/tk8.6" ]]; then
    export TK_LIBRARY="$DICTATION_LOCAL/share/tcltk/tk8.6"
fi
export PYSTRAY_BACKEND=appindicator
export HF_HUB_DISABLE_TELEMETRY=1
export TOKENIZERS_PARALLELISM=false
exec "$DICTATION_ROOT/.venv/bin/python" -m dictation.app "$@"
