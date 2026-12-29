"""Abstract base class for all book format readers."""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional, Union

from PIL import Image

import config
from storage import struct_cache
from .paginator import paginate

log = logging.getLogger(__name__)


@dataclass
class BookMeta:
    """Metadata for one book, filled in by load()."""

    title: str = "Unknown Title"
    author: str = "Unknown Author"
    format: str = ""
    cover: Optional[Image.Image] = None
    toc: list[dict[str, Any]] = field(default_factory=list)  # [{"title": str, "page": int}]


class BookReader(ABC):
    """Base class for ebook format readers.

    Readers work in two modes:
    - Text mode: get_page() returns a list of paragraph strings.
    - Image mode: get_page() returns a PIL Image (comics/image-based PDFs).
    """

    def __init__(self, path: str) -> None:
        """Store the file path; subclasses defer all parsing to their load() implementation."""
        self.path = path
        self._loaded = False

    @abstractmethod
    def load(self, book_id: int = 0) -> BookMeta:
        """Parse the book and return metadata. Must be called before get_page().

        If book_id > 0 and a matching struct cache entry exists, returns immediately
        without re-parsing or re-paginating the file.
        """

    @abstractmethod
    def page_count(self) -> int:
        """Return total number of display pages."""

    @abstractmethod
    def get_page(self, page_index: int) -> Union[list[str], Image.Image]:
        """Return page content.

        Returns either:
        - list[str]: Paragraphs for text-based pages.
        - PIL Image: For image-based pages (comics, scanned PDFs).
        """

    @property
    def is_image_based(self) -> bool:
        """True if this reader returns PIL Images from get_page()."""
        return False

    def close(self) -> None:
        """Release any open file handles."""


class TextBookReader(BookReader):
    """Base for readers that turn a file into a paginated paragraph list.

    Subclasses implement _parse(); caching, pagination, and page access are shared.
    """

    def __init__(self, path: str) -> None:
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._meta = BookMeta()
        self._pages: list[list[str]] = []  # one paragraph list per display page
        self._raw_paragraphs: list[str] = []

    @property
    def pages(self) -> list[list[str]]:
        """Every display page, for the struct cache. Empty for image-based books."""
        return self._pages

    @property
    def raw_paragraphs(self) -> list[str]:
        """The paragraphs before pagination, for pre-paginating other fonts.

        Empty for image-based books, and when load() was served from the struct cache.
        """
        return self._raw_paragraphs

    def load(self, book_id: int = 0) -> BookMeta:
        """Load from the struct cache if possible, otherwise parse and paginate the file."""
        if not self._restore(book_id):
            self._paginate(book_id, self._parse())
            log.info("%s loaded: %s — %d pages", self._meta.format, self._meta.title, len(self._pages))
        return self._meta

    @abstractmethod
    def _parse(self) -> list[str]:
        """Read the file, fill in self._meta, and return its paragraphs."""

    def _restore(self, book_id: int) -> bool:
        """Restore pages and metadata from the struct cache. Returns False on a miss."""
        if book_id <= 0:
            return False
        font_size, font_family = _current_font()
        cached = struct_cache.get(book_id, font_size, font_family)
        if not cached:
            return False
        self._meta.title = cached["title"]
        self._meta.author = cached["author"]
        self._meta.format = cached["format"]
        self._pages = cached["pages"]
        self._loaded = True
        log.debug("Struct cache hit: %s (%d pages, %dpt %s)",
                  self._meta.title, len(self._pages), font_size, font_family)
        return True

    def _paginate(self, book_id: int, paragraphs: list[str]) -> None:
        """Paginate at the current font, and store the result if the book has an ID."""
        font_size, font_family = _current_font()
        self._raw_paragraphs = paragraphs
        self._pages = paginate(paragraphs, font_size=font_size, font_family=font_family)
        self._loaded = True
        if book_id > 0:
            struct_cache.put(book_id, font_size, font_family,
                             {"title": self._meta.title, "author": self._meta.author,
                              "format": self._meta.format},
                             self._pages)

    def page_count(self) -> int:
        """Return the number of display pages produced by load()."""
        return len(self._pages)

    def get_page(self, page_index: int) -> Union[list[str], Image.Image]:
        """Return the paragraph list for a display page (clamped to valid range)."""
        if not self._loaded:
            raise RuntimeError("Call load() first.")
        return self._pages[max(0, min(page_index, len(self._pages) - 1))]


def _current_font() -> tuple[int, str]:
    """Return the configured (font_size, font_family)."""
    return config.get("reader", "font_size", 20), config.get("reader", "font_family", "serif")
