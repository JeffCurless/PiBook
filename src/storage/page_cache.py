"""Disk-backed page cache for rendered PIL Images.

Avoids re-rendering pages when navigating backwards or returning to a book.
Keys: (book_id, page_index, font_size) → PNG file on disk.
"""

import hashlib
import logging
from pathlib import Path
from PIL import Image

import config

log = logging.getLogger(__name__)


def _cache_path(book_id: int, page_index: int, font_size: int) -> Path:
    key = (f"{book_id}_{page_index}_{font_size}"
           f"_{config.DISPLAY_WIDTH}x{config.DISPLAY_HEIGHT}")
    h = hashlib.md5(key.encode()).hexdigest()[:12]
    return config.CACHE_DIR / f"{h}.png"


def get(book_id: int, page_index: int, font_size: int) -> "Image.Image | None":
    path = _cache_path(book_id, page_index, font_size)
    if path.exists():
        try:
            return Image.open(path)
        except Exception as e:
            log.warning("Cache read error for %s: %s", path, e)
            path.unlink(missing_ok=True)
    return None


def put(book_id: int, page_index: int, font_size: int, image: Image.Image) -> None:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(book_id, page_index, font_size)
    try:
        image.save(str(path), "PNG")
    except Exception as e:
        log.warning("Cache write error for %s: %s", path, e)


def invalidate_book(book_id: int) -> None:
    """Intended to remove cached pages for a single book.

    Currently not implemented: the cache key is an MD5 hash of
    (book_id, page_index, font_size, dimensions) so individual book entries
    cannot be enumerated without a reverse-lookup index. Use clear_all()
    to purge the entire cache (e.g., after a font size change).
    """
    pass


def clear_all() -> None:
    if config.CACHE_DIR.exists():
        for f in config.CACHE_DIR.glob("*.png"):
            f.unlink(missing_ok=True)
