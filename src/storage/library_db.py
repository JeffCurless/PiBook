"""SQLite-backed library database.

Stores book metadata, reading positions, and supports scanning the books
directory for new/removed files.
"""

import sqlite3
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

import config
from formats import SUPPORTED_EXTENSIONS, get_reader

log = logging.getLogger(__name__)


def _conn() -> sqlite3.Connection:
    """Open a new SQLite connection to the library DB (creates parent dirs if needed).

    Returns a connection with row_factory=sqlite3.Row and foreign keys enabled.
    """
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(config.DB_PATH))
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


def init() -> None:
    """Create tables if they don't exist, and run any pending migrations."""
    with _conn() as c:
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
    Returns the number of newly added books.
    """
    config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    added = skipped = updated = 0

    with _conn() as c:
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
                try:
                    reader = get_reader(full_path)
                    meta = reader.load()
                    total = reader.page_count()
                    reader.close()
                except Exception as e:
                    log.warning("Failed to load %s: %s", full_path, e)
                    meta = type("M", (), {
                        "title": Path(fname).stem,
                        "author": "Unknown Author",
                        "format": ext.lstrip("."),
                    })()
                    total = 0

                if stored_id is not None:
                    c.execute(
                        "UPDATE books SET title=?, author=?, format=?, total_pages=?, file_sig=? WHERE id=?",
                        (meta.title, meta.author, meta.format, total, sig, stored_id),
                    )
                    updated += 1
                    log.info("Updated: %s", meta.title)
                else:
                    c.execute(
                        "INSERT OR IGNORE INTO books "
                        "(path, title, author, format, total_pages, file_sig, added_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (full_path, meta.title, meta.author, meta.format, total, sig, _now()),
                    )
                    added += 1
                    log.info("Added: %s", meta.title)

    # Remove records for deleted files
    with _conn() as c:
        for row in c.execute("SELECT id, path FROM books"):
            if not Path(row["path"]).exists():
                c.execute("DELETE FROM books WHERE id = ?", (row["id"],))
                log.info("Removed missing book id=%d", row["id"])

    log.info("Library scan complete: %d added, %d updated, %d unchanged", added, updated, skipped)
    return added


def list_books(sort_by: str = "title") -> list[sqlite3.Row]:
    """Return all books, sorted by 'title', 'author', or 'added_at'."""
    allowed = {"title", "author", "added_at"}
    col = sort_by if sort_by in allowed else "title"
    with _conn() as c:
        return c.execute(f"SELECT * FROM books ORDER BY {col} COLLATE NOCASE").fetchall()


def get_book(book_id: int) -> Optional[sqlite3.Row]:
    """Return the books row for book_id, or None if it does not exist."""
    with _conn() as c:
        return c.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()


def delete_book(book_id: int) -> bool:
    """Remove a book from the DB, delete its file, and purge its page cache.

    The reading_state row is removed automatically via ON DELETE CASCADE.
    """
    with _conn() as c:
        row = c.execute("SELECT path FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return False
        path = Path(row["path"])
        if path.exists():
            path.unlink()
        c.execute("DELETE FROM books WHERE id = ?", (book_id,))
    from storage import page_cache
    page_cache.invalidate_book(book_id)
    return True


def get_reading_state(book_id: int) -> dict:
    """Return saved reading position and font settings for book_id.

    Returns {"page_index": int, "font_size": int, "font_family": str}.
    Defaults to page 0, font_size 0, and empty family if no state has been saved.
    """
    with _conn() as c:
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
    with _conn() as c:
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
    with _conn() as c:
        return c.execute(
            "SELECT b.* FROM books b "
            "JOIN reading_state r ON b.id = r.book_id "
            "ORDER BY r.last_read DESC LIMIT 1"
        ).fetchone()


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string for use as a DB timestamp."""
    return datetime.utcnow().isoformat()
