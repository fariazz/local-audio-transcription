#!/usr/bin/env bash
# Linux Mint 22 / Ubuntu 24.04, Python 3.12, NVIDIA GPU.
set -euo pipefail
DICTATION_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$DICTATION_ROOT"
python3 -c 'import sys; assert sys.version_info[:2] == (3, 12), "This setup targets Python 3.12 on Linux Mint 22 / Ubuntu 24.04"'
mkdir -p .linux/downloads

if ! [[ -x .venv/bin/python ]]; then
    python3 -m venv --without-pip --system-site-packages .venv
fi
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    curl -fL --retry 3 https://bootstrap.pypa.io/pip/pip.pyz -o .linux/pip.pyz
    .venv/bin/python .linux/pip.pyz install pip
fi

# Use the distro's GTK/AppIndicator through --system-site-packages. Missing
# Tk/clipboard packages are extracted privately, without altering the OS.
python3 - <<'PY'
import hashlib
import pathlib
import shlex
import subprocess
import urllib.request

root = pathlib.Path('.linux')
packages = ['python3-tk', 'libtk8.6', 'tk8.6-blt2.5', 'xclip', 'python3-evdev']
metadata = subprocess.check_output(['apt-get', '--print-uris', 'download', *packages], text=True)
for line in metadata.splitlines():
    url, filename, size, checksum = shlex.split(line)
    # Use the official archive if a configured regional mirror is unavailable.
    url = 'https://archive.ubuntu.com/ubuntu/pool/' + url.split('/pool/', 1)[1]
    target = root / 'downloads' / filename
    algorithm, expected = checksum.split(':', 1)
    def valid():
        return (target.exists() and target.stat().st_size == int(size)
                and hashlib.new(algorithm.lower(), target.read_bytes()).hexdigest() == expected)
    if not valid():
        print(f'Downloading {filename}', flush=True)
        urllib.request.urlretrieve(url, target)
    if not valid():
        raise SystemExit(f'Package checksum failed: {target}')
    subprocess.run(['dpkg-deb', '-x', str(target), str(root / 'local')], check=True)
PY

export PYTHONPATH="$DICTATION_ROOT/.linux/local/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}"
.venv/bin/python -m pip install torch --index-url https://download.pytorch.org/whl/cu128
.venv/bin/python -m pip install -r requirements.txt

# A speech sample is not needed to download and warm the configured model.
.venv/bin/python - <<'PY'
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('AyatanaAppIndicator3', '0.1')
from dictation.config import load_config
from dictation.transcriber import Transcriber
config = load_config()
model = Transcriber(config['model'], config['language'], config['initial_prompt'])
model.prewarm()
print(f'Model downloaded and ready on {model.device}.')
PY
printf '%s\n' 'Setup complete. Run: python3 install-startup.py'
