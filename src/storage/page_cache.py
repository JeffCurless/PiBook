"""Disk-backed page cache for rendered PIL Images.

Avoids re-rendering pages when navigating backwards or returning to a book.
Keys: (book_id, page_index, font_size, font_family, display WxH) → PNG file on disk.
"""

import hashlib
import logging
from pathlib import Path
from PIL import Image

import config

log = logging.getLogger(__name__)


def _cache_path(book_id: int, page_index: int, font_size: int, font_family: str) -> Path:
    """Return the cache file Path for the given page/font combination.

    Filename is "{book_id}_{md5(key)}.png" so invalidate_book() can glob
    all entries for one book without iterating the whole cache directory.
    """
    key = (f"{book_id}_{page_index}_{font_size}_{font_family}"
           f"_{config.DISPLAY_WIDTH}x{config.DISPLAY_HEIGHT}")
    h = hashlib.md5(key.encode()).hexdigest()[:12]
    # Prefix with book_id so invalidate_book() can glob all entries for a book
    return config.CACHE_DIR / f"{book_id}_{h}.png"


def get(book_id: int, page_index: int, font_size: int, font_family: str) -> "Image.Image | None":
    """Return the cached PIL Image for this page/font combination, or None on miss or read error."""
    path = _cache_path(book_id, page_index, font_size, font_family)
    if path.exists():
        try:
            return Image.open(path)
        except Exception as e:
            log.warning("Cache read error for %s: %s", path, e)
            path.unlink(missing_ok=True)
    return None


def put(book_id: int, page_index: int, font_size: int, font_family: str, image: Image.Image) -> None:
    """Write image to the disk cache as a PNG. Logs a warning and returns silently on write error."""
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(book_id, page_index, font_size, font_family)
    try:
        image.save(str(path), "PNG")
    except Exception as e:
        log.warning("Cache write error for %s: %s", path, e)


def invalidate_book(book_id: int) -> None:
    """Remove all cached pages for a specific book."""
    if not config.CACHE_DIR.exists():
        return
    for f in config.CACHE_DIR.glob(f"{book_id}_*.png"):
        f.unlink(missing_ok=True)
    log.debug("Cache invalidated for book_id=%d", book_id)


def clear_all() -> None:
    """Delete every PNG in the cache directory (called after a global font settings change)."""
    if config.CACHE_DIR.exists():
        for f in config.CACHE_DIR.glob("*.png"):
            f.unlink(missing_ok=True)
