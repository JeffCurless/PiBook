"""Multi-format reader using PyMuPDF (fitz).

Supports: PDF, MOBI, AZW, FB2, CBZ, CBR, XPS.

For text-based formats, text is extracted from all document pages into a
flat paragraph list, then paginated into display pages by _paginate_paragraphs.
For image-based formats (CBZ, CBR, scanned PDFs), PIL Images are returned
one per document page.
"""

import logging
import io
from typing import Optional, Union

import fitz  # PyMuPDF
from PIL import Image

from .base import BookReader, BookMeta
import config
from formats.epub_reader import _paginate_paragraphs

log = logging.getLogger(__name__)

# Formats that are natively image-per-page (comics)
_IMAGE_FORMATS = {".cbz", ".cbr"}

# Minimum text chars on a PDF page to treat it as text (vs scanned image)
_MIN_TEXT_CHARS = 50


class PyMuPDFReader(BookReader):

    def __init__(self, path: str):
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._doc: Optional[fitz.Document] = None
        self._meta = BookMeta()
        self._pages: list = []           # list[list[str]] or list[int] (doc page indices for images)
        self._raw_paragraphs: list = []  # flat paragraph list before pagination (text books only)
        self._image_based = False

    def load(self, book_id: int = 0) -> BookMeta:
        """Open the document, extract metadata/cover/TOC, and build the page list.

        If book_id > 0 and a matching struct cache entry exists, restores pages from
        the cache and skips all file parsing — reducing open time to < 0.5s.
        For image-based formats (CBZ, CBR, scanned PDF), self._pages holds document
        page indices.  For text formats, self._pages holds paginated paragraph lists.
        Sets self._loaded = True and returns BookMeta.
        """
        import time

        # Fast path: struct cache hit skips fitz.open + text extraction + pagination.
        # Image-based books always fall through (they need self._doc for rendering).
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
                self._image_based = False
                self._loaded = True
                log.debug("Struct cache hit: %s (%d pages, %dpt %s)",
                          self._meta.title, len(self._pages), font_size, font_family)
                return self._meta

        t0 = time.monotonic()

        self._doc = fitz.open(self.path)
        t_open = time.monotonic()
        log.debug("LOAD fitz.open: %.1fs  (%s)", t_open - t0, self.path)

        ext = self.path.rsplit(".", 1)[-1].lower()
        self._meta.format = ext.upper()

        # Metadata
        meta = self._doc.metadata
        self._meta.title = meta.get("title") or _stem(self.path)
        self._meta.author = meta.get("author") or "Unknown Author"

        # Cover
        self._meta.cover = self._extract_cover()

        # TOC
        self._meta.toc = [
            {"title": entry[1], "page": entry[2]}
            for entry in self._doc.get_toc()
        ]
        t_meta = time.monotonic()
        log.debug("LOAD metadata+cover+TOC: %.1fs", t_meta - t_open)

        # Detect if image-based
        self._image_based = f".{ext}" in _IMAGE_FORMATS or self._is_scanned()
        if self._image_based:
            # One display page per document page — no struct cache for image books
            self._pages = list(range(self._doc.page_count))
        else:
            font_size   = config.get("reader", "font_size",   20)
            font_family = config.get("reader", "font_family", "serif")
            all_paragraphs = self._extract_all_text()
            t_extract = time.monotonic()
            log.debug("LOAD _extract_all_text: %.1fs  (%d paragraphs)", t_extract - t_meta, len(all_paragraphs))
            self._raw_paragraphs = all_paragraphs  # expose for background pre-pagination
            self._pages = _paginate_paragraphs(all_paragraphs, font_size=font_size, font_family=font_family)
            t_paginate = time.monotonic()
            log.debug("LOAD _paginate_paragraphs: %.1fs  (%d pages)", t_paginate - t_extract, len(self._pages))

            if book_id > 0:
                from storage import struct_cache
                struct_cache.put(book_id, font_size, font_family,
                                 {"title": self._meta.title, "author": self._meta.author,
                                  "format": self._meta.format},
                                 self._pages)

        self._loaded = True
        log.info("%s loaded: %s — %d pages (image=%s)  total=%.1fs",
                 self._meta.format, self._meta.title, len(self._pages),
                 self._image_based, time.monotonic() - t0)
        return self._meta

    def page_count(self) -> int:
        """Return the number of display pages produced by load()."""
        return len(self._pages)

    @property
    def is_image_based(self) -> bool:
        """True if this document was detected as image-based (comics, scanned PDF)."""
        return self._image_based

    def get_page(self, page_index: int) -> "list[str] | Image.Image":
        """Return page content: paragraph list for text formats, PIL Image for image formats."""
        if not self._loaded:
            raise RuntimeError("Call load() first.")
        idx = max(0, min(page_index, len(self._pages) - 1))

        if self._image_based:
            doc_page_idx = self._pages[idx]
            return self._render_doc_page(doc_page_idx)
        else:
            return self._pages[idx]

    def close(self) -> None:
        """Close the PyMuPDF document and release its file handle."""
        if self._doc:
            self._doc.close()
            self._doc = None

    # ------------------------------------------------------------------ helpers

    def _extract_cover(self) -> Optional[Image.Image]:
        """Return the first embedded image on page 0 as cover art, or None if unavailable."""
        # Try embedded image list on first page
        if self._doc.page_count == 0:
            return None
        page = self._doc[0]
        images = page.get_images(full=True)
        if images:
            xref = images[0][0]
            try:
                pix = fitz.Pixmap(self._doc, xref)
                if pix.colorspace:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            except Exception:
                pass
        return None

    def _is_scanned(self) -> bool:
        """Heuristic: if most pages have very little text, assume scanned."""
        if self._doc.page_count == 0:
            return False
        sample_pages = min(5, self._doc.page_count)
        text_pages = sum(
            1 for i in range(sample_pages)
            if len(self._doc[i].get_text().strip()) >= _MIN_TEXT_CHARS
        )
        return text_pages < sample_pages // 2

    def _extract_all_text(self) -> list[str]:
        """Extract all text from the document as a flat paragraph list.

        Joins lines within each text block, then merges blocks that end mid-sentence
        (no terminal punctuation) to avoid stray short-phrase orphan paragraphs.
        """
        paragraphs = []
        pending = ""
        for page in self._doc:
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
        page = self._doc[doc_page_idx]
        # Scale to fit the logical display canvas (portrait 480×800)
        page_rect = page.rect
        scale_x = config.DISPLAY_WIDTH / page_rect.width
        scale_y = config.DISPLAY_HEIGHT / page_rect.height
        scale = min(scale_x, scale_y)
        mat = fitz.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
        return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)


def _stem(path: str) -> str:
    """Return the filename stem (no extension) of path, used as a fallback book title."""
    from pathlib import Path
    return Path(path).stem
