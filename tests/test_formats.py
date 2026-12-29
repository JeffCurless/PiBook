"""Tests for the book readers and the paginator."""

import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from ebooklib import epub
from PIL import Image

import config
import text_style
from formats import SUPPORTED_EXTENSIONS, get_reader
from formats.base import TextBookReader
from formats.drm import is_protected
from formats.html_text import html_blocks
from formats.md_reader import _md_to_paragraphs
from formats.paginator import (
    ALERT_BLOCK, H1, H2, H3, PAGE_BREAK, TABLE_BLOCK, paginate,
)
from formats.txt_reader import txt_to_paragraphs

# pylint: disable=missing-function-docstring


def _text_reader(path: Path) -> TextBookReader:
    reader = get_reader(str(path))
    assert isinstance(reader, TextBookReader)
    return reader


def _texts(html: str) -> list[str]:
    return [block.text for block in html_blocks(html)]


# ── reader factory and shared behavior ───────────────────────────────────────

def test_every_supported_extension_has_a_reader() -> None:
    for ext in SUPPORTED_EXTENSIONS:
        reader = get_reader(f"/x/Book{ext.upper()}")
        assert reader.path.endswith(ext.upper())
        assert not reader.is_image_based
        reader.close()


def test_unsupported_extension_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported format"):
        get_reader("book.docx")


@pytest.mark.parametrize("name, encryption, expected", [
    ("a.azw", 2, True), ("a.MOBI", 1, True), ("a.azw3", 0, False), ("a.txt", 2, False)])
def test_drm_detection(
    tmp_path: Path, mobi_header: Callable[[int], bytes], name: str, encryption: int, expected: bool
) -> None:
    path = tmp_path / name
    path.write_bytes(mobi_header(encryption))
    assert is_protected(str(path)) is expected


@pytest.mark.parametrize("data", [b"", b"junk"])
def test_drm_detection_ignores_damaged_files(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "a.mobi"
    path.write_bytes(data)
    assert not is_protected(str(path))


def test_page_access(tmp_path: Path) -> None:
    path = tmp_path / "long.txt"
    path.write_text("\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(40)), encoding="utf-8")
    reader = _text_reader(path)
    with pytest.raises(RuntimeError):
        reader.get_page(0)
    reader.load()
    assert reader.page_count() == len(reader.pages) > 3
    assert reader.get_page(-5) == reader.pages[0]
    assert reader.get_page(10_000) == reader.pages[-1]


def test_struct_cache_skips_parsing(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    path.write_text("Hello there", encoding="utf-8")
    first = _text_reader(path)
    first.load(book_id=5)
    path.unlink()
    second = _text_reader(path)
    meta = second.load(book_id=5)
    assert (meta.title, meta.format) == ("a", "TXT")
    assert second.pages == first.pages
    config.set("reader", "font_size", 28)
    with pytest.raises(FileNotFoundError):  # other fonts are cached separately
        _text_reader(path).load(book_id=5)


# ── text, RTF, HTML ──────────────────────────────────────────────────────────

def test_txt_paragraphs() -> None:
    assert txt_to_paragraphs("a\nb\n\n\n c \n") == ["a b", "c"]
    assert not txt_to_paragraphs("\n \n")


def test_rtf_reader(tmp_path: Path) -> None:
    path = tmp_path / "Note.rtf"
    path.write_text(r"{\rtf1\ansi First {\b bold}.\par\par Second.\par}", encoding="utf-8")
    reader = _text_reader(path)
    meta = reader.load()
    assert (meta.title, meta.format) == ("Note", "RTF")
    assert reader.raw_paragraphs == ["First bold.", "Second."]


def test_html_reader(tmp_path: Path) -> None:
    path = tmp_path / "page.html"
    path.write_text("<head><title>no</title></head><h1>Top</h1><div><p>One</p><ul><li>Item</li></ul></div>",
                    encoding="utf-8")
    reader = _text_reader(path)
    assert reader.load().format == "HTML"
    assert reader.raw_paragraphs == ["Top", "One", text_style.LEFT + "Item"]


@pytest.mark.parametrize("html, expected", [
    ("<div><div><p>A</p><p>B</p></div></div>", ["A", "B"]),                  # nested: once each
    ("<div>before<p>mid</p>after <i>it</i></div>", ["before", "mid", "after it"]),
    ("<p>one <b>two</b><br/>three</p>", ["one two three"]),
    ("<section><span><p>in span</p></span></section>", ["in span"]),
    ("<body>loose <a>text</a></body>", ["loose text"]),
    ("<blockquote>quote</blockquote><table><tr><td>x</td><td>y</td></tr></table>", ["quote", "x", "y"]),
    ("<!-- note --><script>js</script><nav>menu</nav><p> </p>", []),
])
def test_html_blocks_yield_text_once_in_order(html: str, expected: list[str]) -> None:
    assert _texts(html) == expected


def test_html_blocks_mark_list_items() -> None:
    blocks = html_blocks("<ul><li>a<ul><li><p>b</p></li></ul></li></ul><p>c</p>")
    assert [(b.text, b.in_list) for b in blocks] == [("a", True), ("b", True), ("c", False)]


# ── EPUB ─────────────────────────────────────────────────────────────────────

def _write_epub(path: Path, chapters: dict[str, str], spine: list[str], cover: bool = False) -> None:
    book = epub.EpubBook()
    book.set_title("My Title")
    book.add_author("An Author")
    items = {name: epub.EpubHtml(title=name, file_name=f"{name}.xhtml", content=f"<html><body>{html}</body></html>")
             for name, html in chapters.items()}
    for item in items.values():
        book.add_item(item)
    if cover:
        data = io.BytesIO()
        Image.new("RGB", (30, 40)).save(data, "PNG")
        book.set_cover("cover.png", data.getvalue(), create_page=False)
    book.toc = [(epub.Section("Part"), [items[name]]) for name in spine]
    book.add_item(epub.EpubNcx())
    book.spine = [items[name] for name in spine]
    epub.write_epub(str(path), book)


def test_epub_reader(tmp_path: Path) -> None:
    path = tmp_path / "b.epub"
    _write_epub(path, {
        "second": "<h1>Two</h1><div><p>Nested once</p></div><ul><li>Item</li></ul>",
        "first": '<h3>Sub</h3><p style="text-align: center">Mid</p><div align="center"><p>Also</p></div>'
                 '<div align="center"><p align="left">Not</p></div>',
    }, spine=["first", "second"], cover=True)
    reader = _text_reader(path)
    meta = reader.load()
    assert (meta.title, meta.author, meta.format) == ("My Title", "An Author", "EPUB")
    assert meta.cover is not None and meta.cover.size == (30, 40)
    assert [entry["title"] for entry in meta.toc] == ["Part", "first", "Part", "second"]
    assert reader.raw_paragraphs == [
        H3 + "Sub", text_style.CENTER + "Mid", text_style.CENTER + "Also", "Not",
        PAGE_BREAK, H1 + "Two", "Nested once", text_style.LEFT + "Item",
    ]


# ── Markdown ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("source, expected", [
    ("# A\n\ntext *em* `code`\n\n## B", [H1 + "A", "text em code", PAGE_BREAK, H2 + "B"]),
    ("##### Five", [text_style.LEFT + "Five"]),
    ("- x\n- y", [text_style.LEFT + "\u2022 x", text_style.LEFT + "\u2022 y"]),
    ("1. x\n2. y", [text_style.LEFT + "1. x", text_style.LEFT + "2. y"]),
    ("a\n\n---\n\nb", ["a", PAGE_BREAK, "b"]),
    ("> said", ["\u201csaid"]),
    ("```py\na\n\nb\n```", [text_style.LEFT + "[py]", text_style.LEFT + "  a",
                            text_style.LEFT + "\u200c", text_style.LEFT + "  b"]),
])
def test_markdown_paragraphs(source: str, expected: list[str]) -> None:
    assert [p.replace("text  em  code", "text em code") for p in _md_to_paragraphs(source)] == expected


def test_markdown_table_and_alert() -> None:
    table, alert = _md_to_paragraphs("| H | I |\n|---|---|\n| 1 | 2 |\n\n> [!tip]\n> Do this")
    assert json.loads(table.removeprefix(TABLE_BLOCK)) == {"headers": ["H", "I"], "rows": [["1", "2"]]}
    assert json.loads(alert.removeprefix(ALERT_BLOCK)) == {"type": "TIP", "body": "Do this"}


def test_markdown_title_from_filename(tmp_path: Path) -> None:
    path = tmp_path / "my-great_notes.md"
    path.write_text("\ufeffHello", encoding="utf-8")
    reader = _text_reader(path)
    assert reader.load().title == "My great notes"
    assert reader.raw_paragraphs == ["Hello"]


# ── PyMuPDF ──────────────────────────────────────────────────────────────────

def _write_pdf(path: Path, pages: list[str], **metadata: str) -> None:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_textbox((50, 50, 500, 700), text)
        else:
            page.draw_rect((50, 50, 200, 200), fill=(0, 0, 0))
    doc.set_metadata(metadata)
    doc.save(str(path))
    doc.close()


def test_pdf_text(tmp_path: Path) -> None:
    path = tmp_path / "t.pdf"
    _write_pdf(path, ["This sentence carries on well past the end of the first page and then",
                      "finishes on the second page, which also has enough text to count."], title="PDF Title")
    reader = _text_reader(path)
    meta = reader.load(book_id=1)
    assert (meta.title, meta.author, meta.format) == ("PDF Title", "Unknown Author", "PDF")
    assert not reader.is_image_based
    assert len(reader.raw_paragraphs) == 1  # joined across the page break
    reader.close()
    cached = _text_reader(path)
    cached.load(book_id=1)
    assert cached.pages == reader.pages


@pytest.mark.parametrize("page_total", [1, 2, 6])
def test_scanned_pdf_is_shown_as_images(tmp_path: Path, page_total: int) -> None:
    path = tmp_path / "scan.pdf"
    _write_pdf(path, [""] * page_total)
    reader = _text_reader(path)
    assert reader.load().title == "scan"
    assert reader.is_image_based
    assert reader.page_count() == page_total
    page = reader.get_page(999)
    assert isinstance(page, Image.Image)
    assert page.width <= config.DISPLAY_WIDTH and page.height <= config.DISPLAY_HEIGHT
    reader.close()
    with pytest.raises(RuntimeError):
        reader.get_page(0)


# ── text style and paginator ─────────────────────────────────────────────────

def test_text_style_round_trip() -> None:
    assert text_style.parse(text_style.styled("hi", "nj")) == ("nj", "hi")
    assert text_style.styled("hi", "") == "hi"
    assert text_style.parse("hi") == ("", "hi")
    assert text_style.first_line_indent("", 20) == text_style.first_line_indent("j", 20) == 28
    assert text_style.first_line_indent("n", 20) == text_style.first_line_indent("c", 20) == 0


def test_paginate_breaks_and_styles() -> None:
    pages = paginate(["one", "two", "* * *", "three", PAGE_BREAK, PAGE_BREAK, H1 + "T", "four"])
    assert [[text_style.parse(p) for p in page] for page in pages] == [
        [("n", "one"), ("", "two"), ("c", "* * *"), ("n", "three")],
        [("", H1 + "T"), ("n", "four")],
    ]
    assert paginate([]) == [[]]


@pytest.mark.parametrize("block", [
    TABLE_BLOCK + json.dumps({"headers": ["h"], "rows": [["x"]] * 12}),
    ALERT_BLOCK + json.dumps({"type": "NOTE", "body": "word " * 120}),
    TABLE_BLOCK + "not json", ALERT_BLOCK + "[]",
])
def test_paginate_never_splits_or_loses_blocks(block: str) -> None:
    source: list[Any] = ["filler " * 250, block, "after"]
    flat = [p for page in paginate(source) for p in page]
    assert flat.count(block) == 1


def test_paginate_without_fonts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("formats.paginator._load_metrics_font", lambda *a, **k: None)
    source = ["word " * 80 for _ in range(30)] + [ALERT_BLOCK + json.dumps({"body": "b " * 90})]
    pages = paginate(source)
    assert len(pages) > 1
    assert sum(len(page) for page in pages) == len(source)
