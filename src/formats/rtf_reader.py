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
        self._raw_paragraphs: list[str] = []
        self._meta = BookMeta(format="RTF")

    def load(self, book_id: int = 0) -> BookMeta:
        """Strip RTF markup, split into paragraphs, and paginate.

        If book_id > 0 and a matching struct cache entry exists, restores pages from
        the cache and skips all file parsing.
        Sets self._loaded = True and returns BookMeta with title derived from the filename stem.
        """
        import config
        if book_id > 0:
            from storage import struct_cache
            font_size   = config.get("reader", "font_size",   20)
            font_family = config.get("reader", "font_family", "serif")
            cached = struct_cache.get(book_id, font_size, font_family)
            if cached:
                self._meta.title  = cached["title"]
                self._meta.author = cached["author"]
                self._meta.format = cached["format"]
                self._pages       = cached["pages"]
                self._loaded = True
                log.debug("Struct cache hit: %s (%d pages, %dpt %s)",
                          self._meta.title, len(self._pages), font_size, font_family)
                return self._meta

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

        font_size   = config.get("reader", "font_size",   20)
        font_family = config.get("reader", "font_family", "serif")
        self._raw_paragraphs = paragraphs
        self._pages = _paginate_paragraphs(paragraphs, font_size=font_size, font_family=font_family)
        self._loaded = True
        log.info("RTF loaded: %s — %d pages", self._meta.title, len(self._pages))

        if book_id > 0:
            from storage import struct_cache
            struct_cache.put(book_id, font_size, font_family,
                             {"title": self._meta.title, "author": self._meta.author,
                              "format": self._meta.format},
                             self._pages)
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
