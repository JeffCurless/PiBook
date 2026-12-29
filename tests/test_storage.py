"""Tests for the library database and both page caches."""

import os
import queue
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import config
from storage import library_db, page_cache, struct_cache

# pylint: disable=missing-function-docstring,protected-access


def _add(books: Path, name: str, text: str = "Some text") -> int:
    (books / name).write_text(text, encoding="utf-8")
    library_db.scan_books()
    return next(int(row["id"]) for row in library_db.list_books() if row["path"].endswith(name))


def test_init_twice_and_migrate_old_database() -> None:
    con = sqlite3.connect(config.DB_PATH)
    con.executescript("""
        CREATE TABLE books (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL, author TEXT NOT NULL, format TEXT NOT NULL,
            total_pages INTEGER NOT NULL, added_at TEXT NOT NULL);
        CREATE TABLE reading_state (book_id INTEGER PRIMARY KEY, page_index INTEGER NOT NULL,
            last_read TEXT NOT NULL);
        INSERT INTO books VALUES (1, '/x', 'T', 'A', 'TXT', 1, 'now');
        INSERT INTO reading_state VALUES (1, 9, 'now');
    """)
    con.close()
    library_db.init()
    library_db.init()
    assert library_db.get_reading_state(1) == {"page_index": 9, "font_size": 0, "font_family": ""}


def test_scan_adds_skips_updates_and_removes(books: Path) -> None:
    (books / "sub").mkdir()
    (books / "sub" / "b.txt").write_text("b", encoding="utf-8")
    (books / "ignored.docx").write_text("x", encoding="utf-8")
    (books / "a.txt").write_text("a", encoding="utf-8")
    assert library_db.scan_books() == 2
    assert library_db.scan_books() == 0
    (books / "a.txt").unlink()
    library_db.scan_books()
    assert [row["title"] for row in library_db.list_books()] == ["b"]


def test_changed_file_discards_cached_pages(books: Path) -> None:
    book_id = _add(books, "a.txt", "old text")
    struct_cache.put(book_id, 28, "sans", {}, [["old text"]])
    page_cache.put(book_id, 0, 20, "serif", Image.new("RGB", (4, 4)))
    page_cache.put_packed(book_id, 0, 20, "serif", b"old")
    assert _add(books, "a.txt", "entirely new text") == book_id
    assert struct_cache.get(book_id, 28, "sans") is None
    assert page_cache.get(book_id, 0, 20, "serif") is None
    assert page_cache.get_packed(book_id, 0, 20, "serif") is None
    size, family = config.get("reader", "font_size"), config.get("reader", "font_family")
    cached = struct_cache.get(book_id, size, family)
    assert cached is not None and "entirely new text" in cached["pages"][0][0]


def test_unreadable_book_is_listed_by_filename(books: Path) -> None:
    (books / "Broken Book.epub").write_bytes(b"not a zip")
    assert library_db.scan_books() == 1
    row = library_db.list_books()[0]
    assert (row["title"], row["author"], row["format"], row["total_pages"]) == (
        "Broken Book", "Unknown Author", "epub", 0)


def test_prepagination_covers_every_font(books: Path) -> None:
    book_id = _add(books, "a.txt")
    task = library_db._PrepaginateTask(book_id, ["words " * 50], {"title": "a"}, 20, "serif")
    struct_cache.invalidate(book_id)
    library_db._prepaginate_bg([task])
    for size in library_db._FONT_SIZES:
        for family in library_db._FONT_FAMILIES:
            done_by_scan = (size, family) == (20, "serif")
            assert (struct_cache.get(book_id, size, family) is None) == done_by_scan


def test_prepagination_runs_in_background(
    monkeypatch: pytest.MonkeyPatch, start_prepagination: Callable[[list[Any]], None]
) -> None:
    received: "queue.Queue[object]" = queue.Queue()
    monkeypatch.setattr(library_db, "_prepaginate_bg", received.put)
    start_prepagination([])
    assert received.get(timeout=5) == []


def test_list_books_sorting(books: Path) -> None:
    for name in ("b.txt", "A.txt", "c.txt"):
        (books / name).write_text(name, encoding="utf-8")
    library_db.scan_books()
    assert [r["title"] for r in library_db.list_books()] == ["A", "b", "c"]
    assert len(library_db.list_books("title; DROP TABLE books")) == 3


def test_reading_state_and_last_read(books: Path) -> None:
    first, second = _add(books, "a.txt"), _add(books, "b.txt")
    assert library_db.get_last_read_book() is None
    assert library_db.get_reading_state(first)["page_index"] == 0
    library_db.save_reading_state(first, 3, 24, "sans")
    library_db.save_reading_state(second, 1)
    library_db.save_reading_state(first, 4, 24, "sans")
    assert library_db.get_reading_state(first) == {"page_index": 4, "font_size": 24, "font_family": "sans"}
    last = library_db.get_last_read_book()
    assert last is not None and last["id"] == first


def test_delete_book(books: Path) -> None:
    book_id = _add(books, "a.txt")
    library_db.save_reading_state(book_id, 1)
    assert library_db.delete_book(book_id)
    assert not (books / "a.txt").exists()
    assert library_db.get_book(book_id) is None
    assert library_db.get_last_read_book() is None
    assert not library_db.delete_book(book_id)


def test_database_rolls_back_on_error(books: Path) -> None:
    book_id = _add(books, "a.txt")
    with pytest.raises(RuntimeError):
        with library_db._db() as c:
            c.execute("DELETE FROM books")
            raise RuntimeError
    assert library_db.get_book(book_id) is not None


# ── page cache ───────────────────────────────────────────────────────────────

def test_page_cache_round_trip_and_invalidation() -> None:
    page_cache.put(1, 0, 20, "serif", Image.new("RGB", (5, 6), (9, 9, 9)))
    page_cache.put(12, 0, 20, "serif", Image.new("RGB", (5, 6)))
    image = page_cache.get(1, 0, 20, "serif")
    assert image is not None and image.size == (5, 6)
    assert page_cache.get(1, 0, 22, "serif") is None
    page_cache.invalidate_book(1)
    assert page_cache.get(1, 0, 20, "serif") is None
    assert page_cache.get(12, 0, 20, "serif") is not None
    page_cache.clear_all()
    assert page_cache.get(12, 0, 20, "serif") is None


def test_truncated_page_image_is_a_miss() -> None:
    page_cache.put(1, 0, 20, "serif", Image.effect_noise((480, 800), 50))
    path = page_cache._cache_path(1, 0, 20, "serif")
    os.truncate(path, 5000)
    assert page_cache.get(1, 0, 20, "serif") is None
    assert not path.exists()


def test_packed_cache_evicts_least_recently_used() -> None:
    for page in range(page_cache._MEM_CAPACITY):
        page_cache.put_packed(1, page, 20, "serif", bytes([page]))
    assert page_cache.get_packed(1, 0, 20, "serif") == b"\x00"
    page_cache.put_packed(1, 99, 20, "serif", b"new")
    assert page_cache.get_packed(1, 0, 20, "serif") is not None
    assert page_cache.get_packed(1, 1, 20, "serif") is None


# ── struct cache ─────────────────────────────────────────────────────────────

def test_struct_cache_round_trip_and_damage(monkeypatch: pytest.MonkeyPatch) -> None:
    meta = {"title": "T", "author": "É", "format": "TXT"}
    struct_cache.put(1, 20, "serif", meta, [["a"], ["b"]])
    assert struct_cache.get(1, 20, "serif") == {**meta, "pages": [["a"], ["b"]]}
    path = struct_cache._cache_path(1, 20, "serif")
    os.truncate(path, 10)
    assert struct_cache.get(1, 20, "serif") is None
    assert not path.exists()
    struct_cache.put(1, 20, "serif", meta, [["a"]])
    monkeypatch.setattr(config, "LAYOUT_VERSION", config.LAYOUT_VERSION + 1)
    assert struct_cache.get(1, 20, "serif") is None  # laid out by an older version
    struct_cache.invalidate(1)
    assert not path.exists()
