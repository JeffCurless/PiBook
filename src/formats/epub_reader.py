"""EPUB 2/3 reader using ebooklib + BeautifulSoup4.

Handles chapter-level navigation, TOC extraction, and metadata.
Text is extracted per-chapter then paginated into display-sized pages.
"""

import logging
import io
from typing import Optional

import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup
from PIL import Image

from .base import BookReader, BookMeta
import config

log = logging.getLogger(__name__)

# Approx characters per display page — calculated at render time,
# but we pre-paginate by line count here using a rough estimate.
_CHARS_PER_LINE = 60
_LINES_PER_PAGE = 18  # conservative for font_size=20 on 800x480


class EPUBReader(BookReader):

    def __init__(self, path: str):
        super().__init__(path)
        self._book: Optional[epub.EpubBook] = None
        self._pages: list[list[str]] = []  # each element = list of paragraphs for one display page
        self._meta = BookMeta(format="EPUB")

    def load(self) -> BookMeta:
        self._book = epub.read_epub(self.path, options={"ignore_ncx": False})

        # Metadata
        titles = self._book.get_metadata("DC", "title")
        authors = self._book.get_metadata("DC", "creator")
        self._meta.title = titles[0][0] if titles else "Unknown Title"
        self._meta.author = authors[0][0] if authors else "Unknown Author"

        # Cover
        self._meta.cover = self._extract_cover()

        # TOC
        self._meta.toc = self._extract_toc()

        # Content → pages
        self._pages = self._build_pages()
        self._loaded = True
        log.info("EPUB loaded: %s — %d display pages", self._meta.title, len(self._pages))
        return self._meta

    def page_count(self) -> int:
        return len(self._pages)

    def get_page(self, page_index: int) -> list[str]:
        if not self._loaded:
            raise RuntimeError("Call load() first.")
        idx = max(0, min(page_index, len(self._pages) - 1))
        return self._pages[idx]

    def close(self) -> None:
        self._book = None

    # ------------------------------------------------------------------ helpers

    def _extract_cover(self) -> Optional[Image.Image]:
        for item in self._book.get_items():
            if item.get_type() == ebooklib.ITEM_COVER:
                try:
                    return Image.open(io.BytesIO(item.get_content()))
                except Exception:
                    pass
        # Fallback: look for item named "cover"
        for item in self._book.get_items_of_type(ebooklib.ITEM_IMAGE):
            name = item.get_name().lower()
            if "cover" in name:
                try:
                    return Image.open(io.BytesIO(item.get_content()))
                except Exception:
                    pass
        return None

    def _extract_toc(self) -> list[dict]:
        toc = []

        def walk(items, page_offset: int = 0):
            for item in items:
                if isinstance(item, tuple):
                    section, children = item
                    toc.append({"title": section.title, "page": page_offset})
                    walk(children, page_offset)
                elif hasattr(item, "title"):
                    toc.append({"title": item.title, "page": page_offset})

        walk(self._book.toc)
        return toc

    def _build_pages(self) -> list[list[str]]:
        """Extract all text from spine items and split into display pages."""
        all_paragraphs: list[str] = []

        for item in self._book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            soup = BeautifulSoup(item.get_content(), "lxml")
            # Remove nav/script/style
            for tag in soup(["nav", "script", "style", "head"]):
                tag.decompose()

            # Walk block-level elements preserving paragraph structure
            for elem in soup.find_all(["p", "h1", "h2", "h3", "h4", "li", "div"]):
                text = elem.get_text(separator=" ", strip=True)
                if text:
                    # Headings get a blank line before them
                    if elem.name in ("h1", "h2", "h3", "h4"):
                        all_paragraphs.append("")
                    all_paragraphs.append(text)

        return _paginate_paragraphs(all_paragraphs)


def _paginate_paragraphs(paragraphs: list[str]) -> list[list[str]]:
    """Split a flat list of paragraphs into display-page-sized chunks.

    Uses line-count estimation to avoid over-filling a page.
    The actual pixel-accurate wrap is done at render time; this is a
    conservative pre-split so that render_text_page() never overflows.
    """
    font_size = config.get("reader", "font_size", 20)
    line_spacing = config.get("reader", "line_spacing", 1.4)
    margin_top = config.get("reader", "margin_top", 25)
    margin_bottom = config.get("reader", "margin_bottom", 40)
    margin_x = config.get("reader", "margin_x", 30)

    usable_h = config.DISPLAY_HEIGHT - margin_top - margin_bottom
    line_h = int(font_size * line_spacing)
    lines_per_page = max(1, usable_h // line_h)

    # Rough chars per line at display width
    usable_w = config.DISPLAY_WIDTH - 2 * margin_x
    # ~0.55 * font_size px per char average for serif fonts
    chars_per_line = max(20, int(usable_w / (font_size * 0.55)))

    pages: list[list[str]] = []
    current_page: list[str] = []
    current_lines = 0

    for para in paragraphs:
        if not para:
            para_lines = 1  # blank separator
        else:
            # Estimate wrapped line count
            import math
            para_lines = max(1, math.ceil(len(para) / chars_per_line))
            para_lines += 1  # +1 for paragraph gap

        if current_lines + para_lines > lines_per_page and current_page:
            pages.append(current_page)
            current_page = []
            current_lines = 0

        current_page.append(para)
        current_lines += para_lines

    if current_page:
        pages.append(current_page)

    return pages if pages else [[]]
