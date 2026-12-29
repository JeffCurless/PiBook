"""Structural page cache for text-based books.

Stores the output of paginator.paginate() (list[list[str]]) alongside basic
metadata (title, author, format) as a JSON file keyed by
(book_id, font_size, font_family, display dimensions, layout version).

A cache hit in load() lets a reader skip file parsing and pagination entirely — reducing ~14s book-open time to < 0.5s.

Cache location: ~/.pibook/cache/struct/
"""

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Optional

import config

log = logging.getLogger(__name__)

_STRUCT_DIR = Path(config.CACHE_DIR) / "struct"


def _cache_path(book_id: int, font_size: int, font_family: str) -> Path:
    """Return the cache file Path for the given book/font combination."""
    key = (f"{book_id}_{font_size}_{font_family}"
           f"_{config.DISPLAY_WIDTH}x{config.DISPLAY_HEIGHT}_v{config.LAYOUT_VERSION}")
    h = hashlib.md5(key.encode()).hexdigest()[:12]
    return _STRUCT_DIR / f"{book_id}_{h}.json"


def get(book_id: int, font_size: int, font_family: str) -> Optional[dict[str, Any]]:
    """Return cached struct dict or None on miss/corruption."""
    p = _cache_path(book_id, font_size, font_family)
    if not p.exists():
        return None
    try:
        data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
        return data
    except (OSError, ValueError):
        p.unlink(missing_ok=True)
        return None


def put(book_id: int, font_size: int, font_family: str, meta: dict[str, str],
        pages: list[list[str]]) -> None:
    """Write paginated pages + metadata to the struct cache."""
    _STRUCT_DIR.mkdir(parents=True, exist_ok=True)
    p = _cache_path(book_id, font_size, font_family)
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "title":  meta.get("title", ""),
                    "author": meta.get("author", ""),
                    "format": meta.get("format", ""),
                    "pages":  pages,
                },
                f,
                ensure_ascii=False,
            )
    except (OSError, ValueError, TypeError) as e:
        log.warning("struct_cache write failed book_id=%d %dpt %s: %s",
                    book_id, font_size, font_family, e)
        p.unlink(missing_ok=True)


def invalidate(book_id: int) -> None:
    """Delete all struct cache entries for book_id."""
    if not _STRUCT_DIR.exists():
        return
    count = 0
    for p in _STRUCT_DIR.glob(f"{book_id}_*.json"):
        p.unlink(missing_ok=True)
        count += 1
    if count:
        log.debug("struct_cache: invalidated %d entries for book_id=%d", count, book_id)
