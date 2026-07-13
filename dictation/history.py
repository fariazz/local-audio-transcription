"""Rolling in-memory store of the most recent transcripts.

Every transcription is copied to the clipboard, but a transcript is easy to
lose: forget to paste it, or copy something else before you do. This keeps the
last *N* transcripts (default 3) so they can be re-copied from the tray menu.
When a new transcript arrives the oldest falls off — think of it as a tiny
safety net, not a searchable log.

Kept **in memory only**: transcripts are never written to disk, so they vanish
when the app exits (and don't survive a restart). Newest is first (index 0).
"""

import logging

log = logging.getLogger(__name__)


class History:
    """A capped, newest-first list of transcripts, held in memory only."""

    def __init__(self, size: int = 3):
        self.size = max(0, size)
        self._items: list[str] = []

    def add(self, text: str) -> None:
        """Prepend *text* and drop the oldest beyond ``size``."""
        text = text.strip()
        if not text or self.size == 0:
            return
        # Skip if it's identical to the current newest (double hotkey, retry…).
        if self._items and self._items[0] == text:
            return
        self._items.insert(0, text)
        del self._items[self.size :]

    def items(self) -> list[str]:
        """Return a copy of the transcripts, newest first."""
        return list(self._items)
