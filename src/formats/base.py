"""Abstract base class for all book format readers."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional
from PIL import Image


@dataclass
class BookMeta:
    title: str = "Unknown Title"
    author: str = "Unknown Author"
    format: str = ""
    cover: Optional[Image.Image] = None
    toc: list[dict] = field(default_factory=list)  # [{"title": str, "page": int}]


class BookReader(ABC):
    """Base class for ebook format readers.

    Readers work in two modes:
    - Text mode: get_page() returns a list of paragraph strings.
    - Image mode: get_page() returns a PIL Image (comics/image-based PDFs).
    """

    def __init__(self, path: str):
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
    def get_page(self, page_index: int) -> "list[str] | Image.Image":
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
