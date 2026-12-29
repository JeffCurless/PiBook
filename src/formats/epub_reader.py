"""EPUB 2/3 reader using ebooklib + BeautifulSoup4.

Handles chapter-level navigation, TOC extraction, and metadata.
Text is extracted per-chapter, in reading order, then paginated into display-sized pages.
"""

import io
import logging
import re
from collections.abc import Iterable
from typing import Any, Optional

import ebooklib
from bs4.element import Tag
from ebooklib import epub
from PIL import Image

import text_style
from .base import TextBookReader
from .html_text import html_blocks
from .paginator import HEADING_TAGS, PAGE_BREAK

log = logging.getLogger(__name__)

# epub:type values whose text is centered in printed books
_CENTERED_SECTIONS = {"titlepage", "halftitlepage", "dedication", "epigraph"}


class EPUBReader(TextBookReader):
    """Reader for EPUB files."""

    def _parse(self) -> list[str]:
        """Extract metadata, cover, TOC, and the text of every spine item."""
        book = epub.read_epub(self.path, options={"ignore_ncx": False})
        titles = book.get_metadata("DC", "title")
        authors = book.get_metadata("DC", "creator")
        self._meta.title = titles[0][0] if titles else "Unknown Title"
        self._meta.author = authors[0][0] if authors else "Unknown Author"
        self._meta.format = "EPUB"
        self._meta.cover = _extract_cover(book)
        self._meta.toc = _extract_toc(book)
        return _collect_paragraphs(book)


def _extract_cover(book: epub.EpubBook) -> Optional[Image.Image]:
    """Return the cover image from the EPUB, or None if not found.

    Tries ITEM_COVER items first, then falls back to any image with 'cover' in its name.
    """
    covers = list(book.get_items_of_type(ebooklib.ITEM_COVER))
    covers += [item for item in book.get_items_of_type(ebooklib.ITEM_IMAGE)
               if "cover" in item.get_name().lower()]
    for item in covers:
        try:
            content = item.get_content()
            return Image.open(io.BytesIO(content if isinstance(content, bytes) else content.encode()))
        except (OSError, ValueError, TypeError) as e:
            log.debug("Unreadable cover image %s: %s", item.get_name(), e)
    return None


def _extract_toc(book: epub.EpubBook) -> list[dict[str, Any]]:
    """Return the EPUB TOC tree as a flat list of {title, page} dicts.

    Display pages are not known at this point, so page is always 0.
    """
    toc: list[dict[str, Any]] = []

    def walk(items: Iterable[Any]) -> None:
        """Recursively flatten EPUB TOC sections into the outer toc list."""
        for item in items:
            section, children = item if isinstance(item, tuple) else (item, ())
            if hasattr(section, "title"):
                toc.append({"title": section.title, "page": 0})
            walk(children)

    walk(book.toc)
    return toc


def _documents(book: epub.EpubBook) -> list[Any]:
    """Return the book's documents in reading (spine) order.

    Falls back to every document in the manifest if the spine names none.
    """
    items = [book.get_item_with_id(entry[0] if isinstance(entry, tuple) else entry)
             for entry in book.spine]
    documents = [item for item in items
                 if item is not None and item.get_type() == ebooklib.ITEM_DOCUMENT]
    return documents or list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))


def _collect_paragraphs(book: epub.EpubBook) -> list[str]:
    """Extract all text from spine items into a flat paragraph list (no pagination)."""
    paragraphs: list[str] = []
    for item in _documents(book):
        for elem, text, in_list in html_blocks(item.get_content()):
            if elem.name in HEADING_TAGS:
                if elem.name in ("h1", "h2"):
                    paragraphs.append(PAGE_BREAK)  # chapter titles start a fresh page
                paragraphs.append(HEADING_TAGS[elem.name] + text)
            elif in_list:
                paragraphs.append(text_style.LEFT + text)
            elif _is_centered(elem):
                paragraphs.append(text_style.CENTER + text)
            else:
                paragraphs.append(text)
    return paragraphs


def _is_centered(elem: Tag) -> bool:
    """True if elem or its nearest aligned ancestor is centered by markup or inline style."""
    for node in (elem, *elem.parents):
        if _CENTERED_SECTIONS & set(str(node.get("epub:type") or "").split()):
            return True
        m = re.search(r"text-align:\s*(\w+)", str(node.get("style") or ""))
        align = m.group(1) if m else str(node.get("align") or "")
        if align:
            return align.lower() == "center"
        if node.name == "center":
            return True
    return False
