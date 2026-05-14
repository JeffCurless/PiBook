"""RTF (Rich Text Format) reader using striprtf."""

import logging
from pathlib import Path

from .base import BookReader, BookMeta
from .epub_reader import _paginate_paragraphs

log = logging.getLogger(__name__)


class RTFReader(BookReader):

    def __init__(self, path: str):
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._pages: list[list[str]] = []
        self._meta = BookMeta(format="RTF")

    def load(self) -> BookMeta:
        """Strip RTF markup, split into paragraphs, and paginate.

        Sets self._loaded = True and returns BookMeta with title derived from the filename stem.
        """
        from striprtf.striprtf import rtf_to_text
        p = Path(self.path)
        self._meta.title = p.stem

        raw = p.read_text(encoding="utf-8", errors="replace")
        plain = rtf_to_text(raw)

        paragraphs = []
        current: list[str] = []
        for line in plain.splitlines():
            stripped = line.strip()
            if stripped:
                current.append(stripped)
            elif current:
                paragraphs.append(" ".join(current))
                current = []
        if current:
            paragraphs.append(" ".join(current))

        self._pages = _paginate_paragraphs(paragraphs)
        self._loaded = True
        log.info("RTF loaded: %s — %d pages", self._meta.title, len(self._pages))
        return self._meta

    def page_count(self) -> int:
        """Return the number of display pages produced by load()."""
        return len(self._pages)

    def get_page(self, page_index: int) -> list[str]:
        """Return the paragraph list for a display page (clamped to valid range)."""
        if not self._loaded:
            raise RuntimeError("Call load() first.")
        idx = max(0, min(page_index, len(self._pages) - 1))
        return self._pages[idx]
