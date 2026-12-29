"""SQLite-backed library database.

Stores book metadata, reading positions, and supports scanning the books
directory for new/removed files.
"""

import contextlib
import sqlite3
import logging
import os
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

import config
from formats import SUPPORTED_EXTENSIONS, get_reader
from formats.base import BookMeta, TextBookReader
from formats.paginator import paginate
from storage import page_cache, struct_cache

# Font combinations pre-paginated in the background after each import.
# Mirrors the sizes cycled by SELECT in the reader UI.
_FONT_SIZES    = [16, 18, 20, 22, 24, 28]
_FONT_FAMILIES = ["serif", "sans"]

log = logging.getLogger(__name__)


class _PrepaginateTask(NamedTuple):
    """A book whose remaining font combinations still have to be paginated."""

    book_id: int
    paragraphs: list[str]
    meta: dict[str, str]
    done_size: int
    done_family: str


@contextlib.contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    """Open the library DB (creating parent dirs), commit on success, and always close it.

    Rolls back if the block raises. Rows are sqlite3.Row and foreign keys are enabled.
    """
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(config.DB_PATH))
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        with c:
            yield c
    finally:
        c.close()


def init() -> None:
    """Create tables if they don't exist, and run any pending migrations."""
    with _db() as c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS books (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                path       TEXT    UNIQUE NOT NULL,
                title      TEXT    NOT NULL DEFAULT 'Unknown Title',
                author     TEXT    NOT NULL DEFAULT 'Unknown Author',
                format     TEXT    NOT NULL DEFAULT '',
                total_pages INTEGER NOT NULL DEFAULT 0,
                added_at   TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reading_state (
                book_id     INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
                page_index  INTEGER NOT NULL DEFAULT 0,
                last_read   TEXT    NOT NULL
            );
        """)
        # Migrations (no-op if column already present)
        for stmt in (
            "ALTER TABLE reading_state ADD COLUMN font_size INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE reading_state ADD COLUMN font_family TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE books ADD COLUMN file_sig TEXT NOT NULL DEFAULT ''",
        ):
            try:
                c.execute(stmt)
            except sqlite3.OperationalError:
                pass


def _file_sig(path: str) -> str:
    """Change-detection signature: mtime (nanoseconds) + file size.

    A stat() call takes ~10µs vs ~200ms to fully parse an EPUB, so this lets
    scan_books() skip unchanged files without reading them at all.
    Empty string ('') means "not yet computed" — always triggers a parse.
    """
    s = os.stat(path)
    return f"{s.st_mtime_ns}:{s.st_size}"


def _load_for_scan(path: Path) -> tuple[BookMeta, int, list[list[str]], list[str]]:
    """Parse a book and return (metadata, page count, pages, raw paragraphs).

    A file that can't be read is still listed under its filename, with no pages.
    """
    reader = None
    try:
        reader = get_reader(str(path))
        meta = reader.load()
        if isinstance(reader, TextBookReader):
            return meta, reader.page_count(), reader.pages, reader.raw_paragraphs
        return meta, reader.page_count(), [], []
    except Exception as e:  # pylint: disable=broad-exception-caught  # one bad book must not stop the scan
        log.warning("Failed to load %s: %s", path, e)
        return BookMeta(title=path.stem, format=path.suffix.lower().lstrip(".")), 0, [], []
    finally:
        if reader:
            reader.close()


def _store_book(
    c: sqlite3.Connection, path: str, sig: str, stored_id: Optional[int]
) -> Optional[_PrepaginateTask]:
    """Parse a new or changed file and write its row and default-font struct cache.

    Returns the pre-pagination still to do, or None if the book has no text to paginate.
    """
    meta, total, pages, paragraphs = _load_for_scan(Path(path))
    book_id = stored_id
    if stored_id is not None:
        c.execute(
            "UPDATE books SET title=?, author=?, format=?, total_pages=?, file_sig=? WHERE id=?",
            (meta.title, meta.author, meta.format, total, sig, stored_id),
        )
        # Pages cached from the previous contents of the file are wrong now
        page_cache.invalidate_book(stored_id)
        struct_cache.invalidate(stored_id)
        log.info("Updated: %s", meta.title)
    else:
        cursor = c.execute(
            "INSERT OR IGNORE INTO books "
            "(path, title, author, format, total_pages, file_sig, added_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (path, meta.title, meta.author, meta.format, total, sig, _now()),
        )
        if not cursor.rowcount:
            return None  # a concurrent scan has already added it
        book_id = cursor.lastrowid
        log.info("Added: %s", meta.title)

    if not book_id or not paragraphs:
        return None
    meta_dict = {"title": meta.title, "author": meta.author, "format": meta.format}
    font_size = config.get("reader", "font_size", 20)
    font_family = config.get("reader", "font_family", "serif")
    struct_cache.put(book_id, font_size, font_family, meta_dict, pages)
    return _PrepaginateTask(book_id, paragraphs, meta_dict, font_size, font_family)


def scan_books() -> int:
    """Scan BOOKS_DIR for supported files, adding or updating changed ones.

    Files whose mtime+size match the stored signature are skipped entirely.
    For new or changed text-based books, saves the default-font struct cache
    immediately and spawns a background thread to pre-paginate all remaining
    font combinations — so book-open time drops to < 0.5s.
    Returns the number of newly added books.
    """
    config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    added = skipped = updated = 0
    tasks: list[_PrepaginateTask] = []

    with _db() as c:
        # Map path → (id, stored_sig) for quick lookup
        existing: dict[str, tuple[int, str]] = {
            row["path"]: (row["id"], row["file_sig"])
            for row in c.execute("SELECT id, path, file_sig FROM books")
        }
        for root, _, files in os.walk(config.BOOKS_DIR):
            for fname in sorted(files):
                if Path(fname).suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                path = str(Path(root) / fname)
                sig = _file_sig(path)
                stored_id, stored_sig = existing.get(path, (None, ""))
                if stored_id is not None and stored_sig == sig:
                    skipped += 1
                    continue  # file unchanged — skip expensive parse
                task = _store_book(c, path, sig, stored_id)
                if task:
                    tasks.append(task)
                if stored_id is None:
                    added += 1
                else:
                    updated += 1

    # Remove records for deleted files
    with _db() as c:
        for row in c.execute("SELECT id, path FROM books").fetchall():
            if not Path(row["path"]).exists():
                c.execute("DELETE FROM books WHERE id = ?", (row["id"],))
                log.info("Removed missing book id=%d", row["id"])

    log.info("Library scan complete: %d added, %d updated, %d unchanged", added, updated, skipped)

    # Pre-paginate the remaining font/size combinations of each book in the background
    if tasks:
        _start_prepagination(tasks)

    return added


def _start_prepagination(tasks: list[_PrepaginateTask]) -> None:
    """Run _prepaginate_bg() on a daemon thread."""
    threading.Thread(target=_prepaginate_bg, args=(tasks,), daemon=True, name="prepaginate").start()
    log.info("Background pre-pagination started for %d book(s)", len(tasks))


def _prepaginate_bg(tasks: list[_PrepaginateTask]) -> None:
    """Background worker: paginate all font/size combinations for imported books.

    Runs after scan_books() so upload responds immediately while the Pi Zero
    paginates all 12 font combos (~60-90s total). Each result is saved to
    struct_cache so future opens at any font are instant.
    """
    for book_id, raw_paragraphs, meta_dict, skip_size, skip_family in tasks:
        for size in _FONT_SIZES:
            for family in _FONT_FAMILIES:
                if size == skip_size and family == skip_family:
                    continue  # already saved in main thread
                if struct_cache.get(book_id, size, family):
                    continue  # already cached from a previous scan
                try:
                    pages = paginate(raw_paragraphs, font_size=size, font_family=family)
                    struct_cache.put(book_id, size, family, meta_dict, pages)
                    log.debug("Pre-paginated book_id=%d %dpt %s → %d pages",
                              book_id, size, family, len(pages))
                except Exception as e:  # pylint: disable=broad-exception-caught  # carry on with the rest
                    log.warning("Pre-pagination failed book_id=%d %dpt %s: %s",
                                book_id, size, family, e)
    log.info("Background pre-pagination complete for %d book(s)", len(tasks))


def list_books(sort_by: str = "title") -> list[sqlite3.Row]:
    """Return all books, sorted by 'title', 'author', or 'added_at'."""
    allowed = {"title", "author", "added_at"}
    col = sort_by if sort_by in allowed else "title"
    with _db() as c:
        return c.execute(f"SELECT * FROM books ORDER BY {col} COLLATE NOCASE").fetchall()


def get_book(book_id: int) -> Optional[sqlite3.Row]:
    """Return the books row for book_id, or None if it does not exist."""
    with _db() as c:
        row: Optional[sqlite3.Row] = c.execute(
            "SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        return row


def delete_book(book_id: int) -> bool:
    """Remove a book from the DB, delete its file, and purge its page cache.

    The reading_state row is removed automatically via ON DELETE CASCADE.
    """
    with _db() as c:
        row = c.execute("SELECT path FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return False
        path = Path(row["path"])
        if path.exists():
            path.unlink()
        c.execute("DELETE FROM books WHERE id = ?", (book_id,))
    page_cache.invalidate_book(book_id)
    struct_cache.invalidate(book_id)
    return True


def get_reading_state(book_id: int) -> dict[str, Any]:
    """Return saved reading position and font settings for book_id.

    Returns {"page_index": int, "font_size": int, "font_family": str}.
    Defaults to page 0, font_size 0, and empty family if no state has been saved.
    """
    with _db() as c:
        row = c.execute(
            "SELECT page_index, font_size, font_family FROM reading_state WHERE book_id = ?",
            (book_id,),
        ).fetchone()
        if row:
            return {
                "page_index": row["page_index"],
                "font_size": row["font_size"],
                "font_family": row["font_family"] or "",
            }
        return {"page_index": 0, "font_size": 0, "font_family": ""}


def save_reading_state(
    book_id: int, page_index: int, font_size: int = 0, font_family: str = ""
) -> None:
    """Upsert the reading_state row for book_id with the current page, font size, and family."""
    with _db() as c:
        c.execute(
            "INSERT INTO reading_state (book_id, page_index, font_size, font_family, last_read) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(book_id) DO UPDATE SET "
            "page_index=excluded.page_index, font_size=excluded.font_size, "
            "font_family=excluded.font_family, last_read=excluded.last_read",
            (book_id, page_index, font_size, font_family, _now()),
        )


def get_last_read_book() -> Optional[sqlite3.Row]:
    """Return the most recently read book, or None."""
    with _db() as c:
        row: Optional[sqlite3.Row] = c.execute(
            "SELECT b.* FROM books b "
            "JOIN reading_state r ON b.id = r.book_id "
            "ORDER BY r.last_read DESC LIMIT 1"
        ).fetchone()
        return row


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string for use as a DB timestamp."""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
