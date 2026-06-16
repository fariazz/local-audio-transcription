"""Launcher used for normal/startup use.

Run with ``pythonw.exe`` (the windowless Python) so there is no console window:

    pythonw run.pyw

The ``.pyw`` extension is associated with ``pythonw`` by the standard Windows
Python installer, so double-clicking this file also works. The startup shortcut
created by ``install-startup.ps1`` invokes it the same way.

For development, prefer ``python -m dictation.app`` which keeps a console open so
you can see log output live.

IMPORTANT (pythonw quirk): ``pythonw`` has no console, so ``sys.stdout`` and
``sys.stderr`` are ``None``. Some libraries write to / inspect those streams at
import or runtime and raise ``AttributeError`` on ``None``. We therefore point
both streams at a file before importing anything heavy, and capture any crash
traceback to ``dictation.crash.log`` so failures are never silent.
"""

import os
import sys
import traceback

# Project root (this file's directory) must be importable regardless of the
# working directory the shortcut / Task Scheduler launches us from.
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

# Give stdout/stderr a real destination so no library chokes on a None stream.
try:
    _stream = open(os.path.join(ROOT, "dictation.out.log"), "a", buffering=1, encoding="utf-8")
    sys.stdout = _stream
    sys.stderr = _stream
except OSError:
    pass

try:
    from dictation.app import main
    main()
except Exception:
    # Last-resort crash log (logging may not be configured yet).
    try:
        with open(os.path.join(ROOT, "dictation.crash.log"), "a", encoding="utf-8") as fh:
            traceback.print_exc(file=fh)
    except OSError:
        pass
    raise
