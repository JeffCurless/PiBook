"""Plain text and single-file HTML reader."""

import logging
from pathlib import Path

from .base import BookReader, BookMeta
from text_style import LEFT
from .epub_reader import _paginate_paragraphs
import config

log = logging.getLogger(__name__)


class TXTReader(BookReader):

    def __init__(self, path: str):
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._pages: list[list[str]] = []
        self._raw_paragraphs: list[str] = []
        self._meta = BookMeta()

    def load(self, book_id: int = 0) -> BookMeta:
        """Read the file, convert to a paragraph list (HTML or plain text), and paginate.

        If book_id > 0 and a matching struct cache entry exists, restores pages from
        the cache and skips all file parsing.
        Sets self._loaded = True and returns BookMeta with title derived from the filename stem.
        """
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

        p = Path(self.path)
        ext = p.suffix.lower()
        self._meta.title = p.stem
        self._meta.format = ext.upper().lstrip(".")

        raw = p.read_text(encoding="utf-8", errors="replace")

        if ext in (".html", ".htm"):
            paragraphs = _html_to_paragraphs(raw)
        else:
            paragraphs = _txt_to_paragraphs(raw)

        font_size   = config.get("reader", "font_size",   20)
        font_family = config.get("reader", "font_family", "serif")
        self._raw_paragraphs = paragraphs
        self._pages = _paginate_paragraphs(paragraphs, font_size=font_size, font_family=font_family)
        self._loaded = True
        log.info("TXT/HTML loaded: %s — %d pages", self._meta.title, len(self._pages))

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


def _txt_to_paragraphs(raw: str) -> list[str]:
    """Split plain text into paragraphs (blank-line separated)."""
    paragraphs = []
    current: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped:
            current.append(stripped)
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def _html_to_paragraphs(raw: str) -> list[str]:
    """Extract paragraph text from raw HTML, stripping script/style/head tags.

    Falls back to _txt_to_paragraphs if BeautifulSoup is unavailable or parsing fails.
    """
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, "lxml")
        for tag in soup(["script", "style", "head"]):
            tag.decompose()
        paragraphs = []
        for elem in soup.find_all(["p", "h1", "h2", "h3", "h4", "li", "div", "br"]):
            text = elem.get_text(separator=" ", strip=True)
            if text:
                paragraphs.append(LEFT + text if elem.name == "li" else text)
        return paragraphs or _txt_to_paragraphs(soup.get_text())
    except Exception:
        return _txt_to_paragraphs(raw)
