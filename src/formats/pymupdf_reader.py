"""Multi-format reader using PyMuPDF.

Supports: PDF, MOBI, AZW, FB2, CBZ, CBR, XPS.

For text-based formats, text is extracted from all document pages into a
flat paragraph list, then paginated into display pages by paginator.paginate().
For image-based formats (CBZ, CBR, scanned PDFs), PIL Images are returned
one per document page.
"""

import logging
import time
from pathlib import Path
from typing import Any, Optional, Union

import pymupdf
from PIL import Image

import config
from .base import BookMeta, TextBookReader
from .drm import ProtectedBookError, is_protected

log = logging.getLogger(__name__)

# Formats that are natively image-per-page (comics)
_IMAGE_FORMATS = {".cbz", ".cbr"}

# Minimum text chars on a PDF page to treat it as text (vs scanned image)
_MIN_TEXT_CHARS = 50


class PyMuPDFReader(TextBookReader):
    """Reader for every format PyMuPDF can open."""

    def __init__(self, path: str) -> None:
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._doc: Optional[pymupdf.Document] = None
        self._image_based = False

    @property
    def _document(self) -> pymupdf.Document:
        """The open document; raises if load() has not opened it."""
        if self._doc is None:
            raise RuntimeError("Document is not open.")
        return self._doc

    def load(self, book_id: int = 0) -> BookMeta:
        """Open the document, extract metadata/cover/TOC, and build the page list.

        A struct cache hit skips opening the file.  Image-based books are never in
        that cache, because their pages are rendered from the open document.
        """
        if self._restore(book_id):
            return self._meta

        t0 = time.monotonic()
        paragraphs = self._parse()
        t_parse = time.monotonic()
        if self._image_based:
            self._loaded = True
        else:
            self._paginate(book_id, paragraphs)
        log.info("%s loaded: %s — %d pages (image=%s)  parse=%.1fs paginate=%.1fs",
                 self._meta.format, self._meta.title, self.page_count(),
                 self._image_based, t_parse - t0, time.monotonic() - t_parse)
        return self._meta

    def _parse(self) -> list[str]:
        """Open the document and read its metadata; return its text unless it is image-based."""
        if is_protected(self.path):
            raise ProtectedBookError()
        self._doc = pymupdf.open(self.path)
        ext = Path(self.path).suffix.lower()
        meta: dict[str, Any] = self._doc.metadata or {}  # pylint: disable=no-member
        self._meta.format = ext.lstrip(".").upper()
        self._meta.title = meta.get("title") or Path(self.path).stem
        self._meta.author = meta.get("author") or "Unknown Author"
        self._meta.cover = self._extract_cover()
        self._meta.toc = [{"title": entry[1], "page": entry[2]} for entry in self._doc.get_toc()]
        self._image_based = ext in _IMAGE_FORMATS or self._is_scanned()
        return [] if self._image_based else self._extract_all_text()

    def page_count(self) -> int:
        """Return the number of display pages (document pages, for image-based books)."""
        return self._document.page_count if self._image_based else super().page_count()

    @property
    def is_image_based(self) -> bool:
        """True if this document was detected as image-based (comics, scanned PDF)."""
        return self._image_based

    def get_page(self, page_index: int) -> Union[list[str], Image.Image]:
        """Return page content: paragraph list for text formats, PIL Image for image formats."""
        if self._image_based:
            return self._render_doc_page(max(0, min(page_index, self.page_count() - 1)))
        return super().get_page(page_index)

    def close(self) -> None:
        """Close the PyMuPDF document and release its file handle."""
        if self._doc:
            self._doc.close()
            self._doc = None

    # ------------------------------------------------------------------ helpers

    def _extract_cover(self) -> Optional[Image.Image]:
        """Return the first embedded image on page 0 as cover art, or None if unavailable."""
        # Try embedded image list on first page
        doc = self._document
        if doc.page_count == 0:
            return None
        images = doc[0].get_images(full=True)
        if images:
            xref = images[0][0]
            try:
                pix = pymupdf.Pixmap(doc, xref)
                if pix.colorspace:
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            except (RuntimeError, ValueError) as e:  # MuPDF errors are RuntimeErrors
                log.debug("Unreadable cover image: %s", e)
        return None

    def _is_scanned(self) -> bool:
        """Heuristic: if most of the first few pages have very little text, assume scanned."""
        doc = self._document
        if doc.page_count == 0:
            return False
        sample_pages = min(5, doc.page_count)
        text_pages = sum(
            1 for i in range(sample_pages)
            if len(doc[i].get_text().strip()) >= _MIN_TEXT_CHARS
        )
        return text_pages < max(1, sample_pages // 2)

    def _extract_all_text(self) -> list[str]:
        """Extract all text from the document as a flat paragraph list.

        Joins lines within each text block, then merges blocks that end mid-sentence
        (no terminal punctuation) to avoid stray short-phrase orphan paragraphs.
        """
        paragraphs: list[str] = []
        pending = ""
        for page in self._document:
            blocks = page.get_text("blocks")  # [(x0,y0,x1,y1,text,block_no,block_type)]
            for block in blocks:
                if block[6] != 0:  # image block — flush any pending text
                    if pending:
                        paragraphs.append(pending)
                        pending = ""
                    continue
                text = block[4].strip()
                if not text:
                    continue
                para = " ".join(
                    line.strip() for line in text.splitlines() if line.strip()
                )
                if not para:
                    continue
                if pending:
                    pending = pending + " " + para
                else:
                    pending = para
                # Flush when the block ends a sentence.  Blocks that end
                # mid-sentence (no terminal punctuation) are continuations —
                # merging them avoids stray short lines like "but it" standing
                # alone when the source format had a soft line-break mid-sentence.
                if para[-1] in '.!?"\'\u2019\u201d\u2026)':
                    paragraphs.append(pending)
                    pending = ""
        if pending:
            paragraphs.append(pending)
        return paragraphs

    def _render_doc_page(self, doc_page_idx: int) -> Image.Image:
        """Render a document page to a PIL Image at display resolution."""
        page = self._document[doc_page_idx]
        # Scale to fit the logical display canvas (portrait 480×800)
        page_rect = page.rect
        scale_x = config.DISPLAY_WIDTH / page_rect.width
        scale_y = config.DISPLAY_HEIGHT / page_rect.height
        scale = min(scale_x, scale_y)
        mat = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
