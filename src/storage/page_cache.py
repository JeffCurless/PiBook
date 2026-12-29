"""Two-layer page cache for rendered pages.

Disk layer: (book_id, page_index, font_size, font_family) → PNG file.
Survives restarts; avoids re-rendering pages when returning to a book.

Memory layer: same key → packed 1-bit DTM buffer (48 KB) from
uc8179_driver.pack_image().  A memory hit hands display-ready bytes straight
to the display thread — no SD read, PNG decode, rotation, or threshold.
"""

import hashlib
import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from PIL import Image

import config

log = logging.getLogger(__name__)

# LRU of packed display buffers. 48 KB each; 16 entries ≈ 0.75 MB.
_MEM_CAPACITY = 16
_mem: "OrderedDict[tuple[int, int, int, str], bytes]" = OrderedDict()
_mem_lock = threading.Lock()


def _cache_path(book_id: int, page_index: int, font_size: int, font_family: str) -> Path:
    """Return the cache file Path for the given page/font combination.

    Filename is "{book_id}_{md5(key)}.png" so invalidate_book() can glob
    all entries for one book without iterating the whole cache directory.
    """
    key = (f"{book_id}_{page_index}_{font_size}_{font_family}"
           f"_{config.DISPLAY_WIDTH}x{config.DISPLAY_HEIGHT}_v{config.LAYOUT_VERSION}")
    h = hashlib.md5(key.encode()).hexdigest()[:12]
    # Prefix with book_id so invalidate_book() can glob all entries for a book
    return config.CACHE_DIR / f"{book_id}_{h}.png"


def get(book_id: int, page_index: int, font_size: int, font_family: str) -> Optional[Image.Image]:
    """Return the cached PIL Image for this page/font combination, or None on miss or read error.

    The image is fully decoded here, so a damaged file is a miss rather than a failure later.
    """
    path = _cache_path(book_id, page_index, font_size, font_family)
    if path.exists():
        try:
            with Image.open(path) as img:
                return img.copy()
        except (OSError, ValueError, SyntaxError) as e:  # PIL raises SyntaxError for bad PNGs
            log.warning("Cache read error for %s: %s", path, e)
            path.unlink(missing_ok=True)
    return None


def put(book_id: int, page_index: int, font_size: int, font_family: str,
        image: Image.Image) -> None:
    """Write image to the disk cache as a PNG. Logs a warning on write error."""
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(book_id, page_index, font_size, font_family)
    try:
        image.save(str(path), "PNG")
    except (OSError, ValueError) as e:
        log.warning("Cache write error for %s: %s", path, e)


def get_packed(book_id: int, page_index: int, font_size: int, font_family: str) -> Optional[bytes]:
    """Return the in-memory packed display buffer for this page, or None on miss."""
    key = (book_id, page_index, font_size, font_family)
    with _mem_lock:
        buf = _mem.get(key)
        if buf is not None:
            _mem.move_to_end(key)
        return buf


def put_packed(book_id: int, page_index: int, font_size: int, font_family: str,
               buf: bytes) -> None:
    """Store a packed display buffer in the memory layer, evicting the least recently used."""
    key = (book_id, page_index, font_size, font_family)
    with _mem_lock:
        _mem[key] = buf
        _mem.move_to_end(key)
        while len(_mem) > _MEM_CAPACITY:
            _mem.popitem(last=False)


def invalidate_book(book_id: int) -> None:
    """Remove all cached pages (disk and memory) for a specific book."""
    with _mem_lock:
        for key in [k for k in _mem if k[0] == book_id]:
            del _mem[key]
    if not config.CACHE_DIR.exists():
        return
    for f in config.CACHE_DIR.glob(f"{book_id}_*.png"):
        f.unlink(missing_ok=True)
    log.debug("Cache invalidated for book_id=%d", book_id)


def clear_all() -> None:
    """Empty both cache layers (called after a global font settings change)."""
    with _mem_lock:
        _mem.clear()
    if config.CACHE_DIR.exists():
        for f in config.CACHE_DIR.glob("*.png"):
            f.unlink(missing_ok=True)
