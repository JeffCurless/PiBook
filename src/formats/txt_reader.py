"""Plain text and single-file HTML reader."""

import logging
from pathlib import Path

from .base import BookReader, BookMeta
from .epub_reader import _paginate_paragraphs

log = logging.getLogger(__name__)


class TXTReader(BookReader):

    def __init__(self, path: str):
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._pages: list[list[str]] = []
        self._meta = BookMeta()

    def load(self) -> BookMeta:
        """Read the file, convert to a paragraph list (HTML or plain text), and paginate.

        Sets self._loaded = True and returns BookMeta with title derived from the filename stem.
        """
        p = Path(self.path)
        ext = p.suffix.lower()
        self._meta.title = p.stem
        self._meta.format = ext.upper().lstrip(".")

        raw = p.read_text(encoding="utf-8", errors="replace")

        if ext in (".html", ".htm"):
            paragraphs = _html_to_paragraphs(raw)
        else:
            paragraphs = _txt_to_paragraphs(raw)

        self._pages = _paginate_paragraphs(paragraphs)
        self._loaded = True
        log.info("TXT/HTML loaded: %s — %d pages", self._meta.title, len(self._pages))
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
                paragraphs.append(text)
        return paragraphs or _txt_to_paragraphs(soup.get_text())
    except Exception:
        return _txt_to_paragraphs(raw)
