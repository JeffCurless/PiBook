"""SQLite-backed library database.

Stores book metadata, reading positions, and supports scanning the books
directory for new/removed files.
"""

import contextlib
import sqlite3
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import config
from formats import SUPPORTED_EXTENSIONS, get_reader

# Font combinations pre-paginated in the background after each import.
# Mirrors the sizes cycled by SELECT in the reader UI.
_FONT_SIZES    = [16, 18, 20, 22, 24, 28]
_FONT_FAMILIES = ["serif", "sans"]

log = logging.getLogger(__name__)


def _conn() -> sqlite3.Connection:
    """Open a new SQLite connection to the library DB (creates parent dirs if needed).

    Returns a connection with row_factory=sqlite3.Row and foreign keys enabled.
    Callers should open it via `with contextlib.closing(_conn()) as c, c:` — the
    Connection context manager only commits/rolls back the transaction, it does
    not close the connection itself.
    """
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(config.DB_PATH))
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


def init() -> None:
    """Create tables if they don't exist, and run any pending migrations."""
    with contextlib.closing(_conn()) as c, c:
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
            except Exception:
                pass


def _file_sig(path: str) -> str:
    """Change-detection signature: mtime (nanoseconds) + file size.

    A stat() call takes ~10µs vs ~200ms to fully parse an EPUB, so this lets
    scan_books() skip unchanged files without reading them at all.
    Empty string ('') means "not yet computed" — always triggers a parse.
    """
    s = os.stat(path)
    return f"{s.st_mtime_ns}:{s.st_size}"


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
    prepaginate_tasks = []  # (book_id, raw_paragraphs, meta_dict, font_size, font_family)
    default_font_size   = config.get("reader", "font_size",   20)
    default_font_family = config.get("reader", "font_family", "serif")

    with contextlib.closing(_conn()) as c, c:
        # Map path → (id, stored_sig) for quick lookup
        existing: dict[str, tuple[int, str]] = {
            row["path"]: (row["id"], row["file_sig"])
            for row in c.execute("SELECT id, path, file_sig FROM books")
        }

        for root, _, files in os.walk(config.BOOKS_DIR):
            for fname in sorted(files):
                ext = Path(fname).suffix.lower()
                if ext not in SUPPORTED_EXTENSIONS:
                    continue
                full_path = str(Path(root) / fname)
                sig = _file_sig(full_path)

                if full_path in existing:
                    stored_id, stored_sig = existing[full_path]
                    if stored_sig == sig:
                        skipped += 1
                        continue  # file unchanged — skip expensive parse
                else:
                    stored_id = None

                # Parse metadata (new file or file has changed)
                current_pages = []
                raw_paragraphs = None
                try:
                    reader = get_reader(full_path)
                    meta = reader.load()
                    total = reader.page_count()
                    # Capture before close — close() releases file handles but leaves _pages intact
                    current_pages  = list(getattr(reader, '_pages',          []))
                    raw_paragraphs = list(getattr(reader, '_raw_paragraphs', []) or []) or None
                    reader.close()
                except Exception as e:
                    log.warning("Failed to load %s: %s", full_path, e)
                    meta = type("M", (), {
                        "title": Path(fname).stem,
                        "author": "Unknown Author",
                        "format": ext.lstrip("."),
                    })()
                    total = 0

                book_id = None
                if stored_id is not None:
                    c.execute(
                        "UPDATE books SET title=?, author=?, format=?, total_pages=?, file_sig=? WHERE id=?",
                        (meta.title, meta.author, meta.format, total, sig, stored_id),
                    )
                    book_id = stored_id
                    updated += 1
                    log.info("Updated: %s", meta.title)
                else:
                    cursor = c.execute(
                        "INSERT OR IGNORE INTO books "
                        "(path, title, author, format, total_pages, file_sig, added_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (full_path, meta.title, meta.author, meta.format, total, sig, _now()),
                    )
                    book_id = cursor.lastrowid
                    added += 1
                    log.info("Added: %s", meta.title)

                # Save default-font struct cache immediately; schedule remaining fonts in background
                if book_id and current_pages and raw_paragraphs is not None:
                    from storage import struct_cache
                    meta_dict = {"title": meta.title, "author": meta.author, "format": meta.format}
                    struct_cache.put(book_id, default_font_size, default_font_family, meta_dict, current_pages)
                    prepaginate_tasks.append(
                        (book_id, raw_paragraphs, meta_dict, default_font_size, default_font_family)
                    )

    # Remove records for deleted files
    with contextlib.closing(_conn()) as c, c:
        for row in c.execute("SELECT id, path FROM books"):
            if not Path(row["path"]).exists():
                c.execute("DELETE FROM books WHERE id = ?", (row["id"],))
                log.info("Removed missing book id=%d", row["id"])

    log.info("Library scan complete: %d added, %d updated, %d unchanged", added, updated, skipped)

    # Spawn daemon thread to pre-paginate remaining 11 font/size combos per book
    if prepaginate_tasks:
        threading.Thread(
            target=_prepaginate_bg,
            args=(prepaginate_tasks,),
            daemon=True,
            name="prepaginate",
        ).start()
        log.info("Background pre-pagination started for %d book(s)", len(prepaginate_tasks))

    return added


def _prepaginate_bg(tasks: list) -> None:
    """Background worker: paginate all font/size combinations for imported books.

    Runs after scan_books() so upload responds immediately while the Pi Zero
    paginates all 12 font combos (~60-90s total). Each result is saved to
    struct_cache so future opens at any font are instant.
    """
    from formats.epub_reader import _paginate_paragraphs
    from storage import struct_cache
    for book_id, raw_paragraphs, meta_dict, skip_size, skip_family in tasks:
        for size in _FONT_SIZES:
            for family in _FONT_FAMILIES:
                if size == skip_size and family == skip_family:
                    continue  # already saved in main thread
                if struct_cache.get(book_id, size, family):
                    continue  # already cached from a previous scan
                try:
                    pages = _paginate_paragraphs(raw_paragraphs, font_size=size, font_family=family)
                    struct_cache.put(book_id, size, family, meta_dict, pages)
                    log.debug("Pre-paginated book_id=%d %dpt %s → %d pages",
                              book_id, size, family, len(pages))
                except Exception as e:
                    log.warning("Pre-pagination failed book_id=%d %dpt %s: %s",
                                book_id, size, family, e)
    log.info("Background pre-pagination complete for %d book(s)", len(tasks))


def list_books(sort_by: str = "title") -> list[sqlite3.Row]:
    """Return all books, sorted by 'title', 'author', or 'added_at'."""
    allowed = {"title", "author", "added_at"}
    col = sort_by if sort_by in allowed else "title"
    with contextlib.closing(_conn()) as c, c:
        return c.execute(f"SELECT * FROM books ORDER BY {col} COLLATE NOCASE").fetchall()


def get_book(book_id: int) -> Optional[sqlite3.Row]:
    """Return the books row for book_id, or None if it does not exist."""
    with contextlib.closing(_conn()) as c, c:
        return c.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()


def delete_book(book_id: int) -> bool:
    """Remove a book from the DB, delete its file, and purge its page cache.

    The reading_state row is removed automatically via ON DELETE CASCADE.
    """
    with contextlib.closing(_conn()) as c, c:
        row = c.execute("SELECT path FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return False
        path = Path(row["path"])
        if path.exists():
            path.unlink()
        c.execute("DELETE FROM books WHERE id = ?", (book_id,))
    from storage import page_cache, struct_cache
    page_cache.invalidate_book(book_id)
    struct_cache.invalidate(book_id)
    return True


def get_reading_state(book_id: int) -> dict:
    """Return saved reading position and font settings for book_id.

    Returns {"page_index": int, "font_size": int, "font_family": str}.
    Defaults to page 0, font_size 0, and empty family if no state has been saved.
    """
    with contextlib.closing(_conn()) as c, c:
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
    with contextlib.closing(_conn()) as c, c:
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
    with contextlib.closing(_conn()) as c, c:
        return c.execute(
            "SELECT b.* FROM books b "
            "JOIN reading_state r ON b.id = r.book_id "
            "ORDER BY r.last_read DESC LIMIT 1"
        ).fetchone()


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string for use as a DB timestamp."""
    return datetime.utcnow().isoformat()
