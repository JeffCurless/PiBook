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
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(config.DB_PATH))
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    """Create tables if they don't exist."""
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


def scan_books() -> int:
    """Scan BOOKS_DIR for supported files and add new ones to the DB.

    Returns the number of newly added books.
    """
    config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    added = 0
    with _conn() as c:
        existing = {row["path"] for row in c.execute("SELECT path FROM books")}
        for root, _, files in os.walk(config.BOOKS_DIR):
            for fname in sorted(files):
                ext = Path(fname).suffix.lower()
                if ext not in SUPPORTED_EXTENSIONS:
                    continue
                full_path = str(Path(root) / fname)
                if full_path in existing:
                    continue
                # Quick metadata read
                try:
                    reader = get_reader(full_path)
                    meta = reader.load()
                    total = reader.page_count()
                    reader.close()
                except Exception as e:
                    log.warning("Failed to load %s: %s", full_path, e)
                    meta_title = Path(fname).stem
                    meta_author = "Unknown Author"
                    total = 0
                    meta = type("M", (), {"title": meta_title, "author": meta_author, "format": ext.lstrip(".")})()

                c.execute(
                    "INSERT OR IGNORE INTO books (path, title, author, format, total_pages, added_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (full_path, meta.title, meta.author, meta.format, total, _now()),
                )
                added += 1
                log.info("Added: %s", meta.title)

    # Remove records for deleted files
    with _conn() as c:
        for row in c.execute("SELECT id, path FROM books"):
            if not Path(row["path"]).exists():
                c.execute("DELETE FROM books WHERE id = ?", (row["id"],))
                log.info("Removed missing book id=%d", row["id"])

    return added


def list_books(sort_by: str = "title") -> list[sqlite3.Row]:
    """Return all books, sorted by 'title', 'author', or 'added_at'."""
    allowed = {"title", "author", "added_at"}
    col = sort_by if sort_by in allowed else "title"
    with _conn() as c:
        return c.execute(f"SELECT * FROM books ORDER BY {col} COLLATE NOCASE").fetchall()


def get_book(book_id: int) -> Optional[sqlite3.Row]:
    with _conn() as c:
        return c.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()


def delete_book(book_id: int) -> bool:
    """Remove a book from the DB and delete its file."""
    with _conn() as c:
        row = c.execute("SELECT path FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return False
        path = Path(row["path"])
        if path.exists():
            path.unlink()
        c.execute("DELETE FROM books WHERE id = ?", (book_id,))
    return True


def get_reading_state(book_id: int) -> dict:
    with _conn() as c:
        row = c.execute(
            "SELECT page_index FROM reading_state WHERE book_id = ?", (book_id,)
        ).fetchone()
        return {"page_index": row["page_index"] if row else 0}


def save_reading_state(book_id: int, page_index: int) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO reading_state (book_id, page_index, last_read) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(book_id) DO UPDATE SET page_index=excluded.page_index, last_read=excluded.last_read",
            (book_id, page_index, _now()),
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
    return datetime.utcnow().isoformat()
