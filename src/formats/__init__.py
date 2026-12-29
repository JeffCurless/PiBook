"""Book format detection and reader factory."""

import importlib
from pathlib import Path

from .base import BookReader

# Extension → reader class (lazy imports to avoid loading all deps at startup)
_FORMAT_MAP = {
    ".epub": "epub_reader.EPUBReader",
    ".pdf":  "pymupdf_reader.PyMuPDFReader",
    ".mobi": "pymupdf_reader.PyMuPDFReader",
    ".azw":  "pymupdf_reader.PyMuPDFReader",
    ".azw3": "pymupdf_reader.PyMuPDFReader",
    ".fb2":  "pymupdf_reader.PyMuPDFReader",
    ".cbz":  "pymupdf_reader.PyMuPDFReader",
    ".cbr":  "pymupdf_reader.PyMuPDFReader",
    ".xps":  "pymupdf_reader.PyMuPDFReader",
    ".txt":  "txt_reader.TXTReader",
    ".html": "txt_reader.TXTReader",
    ".htm":  "txt_reader.TXTReader",
    ".rtf":  "rtf_reader.RTFReader",
    ".md":       "md_reader.MDReader",
    ".markdown": "md_reader.MDReader",
    ".mdown":    "md_reader.MDReader",
    ".mkd":      "md_reader.MDReader",
}

SUPPORTED_EXTENSIONS = set(_FORMAT_MAP.keys())


def get_reader(path: str) -> BookReader:
    """Return an appropriate BookReader for the given file path."""
    ext = Path(path).suffix.lower()
    if ext not in _FORMAT_MAP:
        raise ValueError(f"Unsupported format: {ext}")

    module_name, class_name = _FORMAT_MAP[ext].rsplit(".", 1)
    mod = importlib.import_module(f".{module_name}", package=__name__)
    reader: BookReader = getattr(mod, class_name)(path)
    return reader
