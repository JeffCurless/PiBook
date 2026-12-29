#!/usr/bin/env python3
"""Renderer tests that run without any display hardware (mock mode).

Run on any machine:
    python tests/test_renderer_mock.py

Produces PNG files in /tmp/ for visual inspection. Tests that the renderer
produces correctly-sized images for the 6396 panel (480x800 portrait, which
uc8179_driver rotates to 800x480 for the physical panel), and that the paginator
and renderer agree on what fits on a page.
"""

import json
import math
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont

import config
import text_style
from display import renderer
from formats.paginator import ALERT_BLOCK, H2, H3, PAGE_BREAK, TABLE_BLOCK, paginate

# pylint: disable=missing-function-docstring,protected-access

SIZES = renderer.FONT_SIZES


def _save(img: Image.Image, name: str) -> None:
    """Check the canvas size and save the image for visual inspection."""
    assert img.size == (480, 800)
    img.save(f"/tmp/pibook_test_{name}.png")


def _differ(a: Image.Image, b: Image.Image) -> bool:
    return ImageChops.difference(a, b).getbbox() is not None


def _record_text(render: Any, *args: Any, **kwargs: Any) -> list[tuple[float, float, str, float]]:
    """Call a render function and return its (x, y, text, right_edge) draw calls."""
    calls: list[tuple[float, float, str, float]] = []
    original = ImageDraw.ImageDraw.text

    def spy(self: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, **kw: Any) -> None:
        calls.append((xy[0], xy[1], text, xy[0] + kw["font"].getlength(text)))
        original(self, xy, text, **kw)

    with patch.object(ImageDraw.ImageDraw, "text", spy):
        render(*args, **kwargs)
    return calls


def _record_page(paragraphs: list[str], font_size: int,
                 font_family: str = "serif") -> list[tuple[float, float, str, float]]:
    """Return a text page's draw calls above the status bar."""
    calls = _record_text(renderer.render_text_page, paragraphs, 1, 1, "",
                         font_size=font_size, font_family=font_family)
    return [call for call in calls if call[1] < 760]


def _words(render: Any, *args: Any, **kwargs: Any) -> str:
    return " | ".join(call[2] for call in _record_text(render, *args, **kwargs))


def test_text_page() -> None:
    img = renderer.render_text_page(
        ["The quick brown fox jumps over the lazy dog.", "", "A second paragraph."],
        page_num=3, total_pages=10, title="Test Book", font_size=16, font_family="sans")
    _save(img, "text")


def test_status_bar() -> None:
    words = _words(renderer.render_text_page, [], 3, 10, "T" * 60)
    assert "3/10" in words
    assert "T" * 50 + "…" in words and "T" * 51 not in words
    renderer.render_text_page([], 0, 0)  # an empty book must not divide by zero


def test_table_and_alert() -> None:
    table = TABLE_BLOCK + json.dumps({"headers": ["Name", "Qty"], "rows": [["Apple", "3"], ["Short"]]})
    alert = ALERT_BLOCK + json.dumps({"type": "WARNING", "body": "Mind the gap. " * 12})
    words = " ".join(call[2] for call in _record_page([table, alert], 20))
    for expected in ("Name", "Qty", "Apple", "3", "Short", "Warning", "Mind the gap."):
        assert expected in words
    _save(renderer.render_text_page([table, alert], 1, 1), "blocks")


@pytest.mark.parametrize("block", [TABLE_BLOCK + "{}", TABLE_BLOCK + "bad", ALERT_BLOCK + "bad"])
def test_damaged_blocks_do_not_break_the_page(block: str) -> None:
    assert "after" in " ".join(call[2] for call in _record_page([block, "after"], 20))


def test_table_column_widths() -> None:
    font = renderer._load_font(16, "mono")
    narrow = renderer._table_column_widths([["a", "b"], ["ccc"]], font, 7, 400)
    assert narrow == [math.ceil(font.getlength("ccc")) + 14, math.ceil(font.getlength("b")) + 14]
    wide = renderer._table_column_widths([["x" * 100, "y" * 100]], font, 7, 400)
    assert sum(wide) <= 400 and wide[0] == wide[1]


@pytest.mark.parametrize("size", [(100, 400), (1200, 300), (480, 800)])
def test_image_page_fits_above_status_bar(size: tuple[int, int]) -> None:
    img = renderer.render_image_page(Image.new("RGB", size, (0, 0, 0)), 1, 5, "Comic")
    _save(img, "image")
    assert img.getpixel((240, 5)) == (0, 0, 0)
    assert img.getpixel((240, 772)) == (255, 255, 255)


def test_list_screen() -> None:
    items = [{"title": f"Item {i}", "subtitle": "about"} for i in range(5)]
    img = renderer.render_list_screen(items, selected=2, title="Library", font_size=16)
    _save(img, "list")
    assert _differ(img, renderer.render_list_screen(items, -1, "Library", font_size=16))
    many = _words(renderer.render_list_screen, items * 10, 0, "Library")
    assert many.count("Item") < 50  # stops at the bottom of the screen


def test_home_screen() -> None:
    _save(renderer.render_home_screen(recent_title="The Great Gatsby", web_ip="192.168.1.100"), "home")
    words = _words(renderer.render_home_screen, "The Great Gatsby", "192.168.1.100", "1.2.3")
    for expected in ("The Great Gatsby", "http://192.168.1.100:8080", "v1.2.3"):
        assert expected in words
    assert "Continue" not in _words(renderer.render_home_screen)


def test_sleep_screen(tmp_path: Path) -> None:
    picture = tmp_path / "p.png"
    Image.new("RGB", (900, 300), (255, 0, 0)).save(picture)
    config.set("images", "sleep", str(picture))
    img = renderer.render_sleep_screen()
    _save(img, "sleep")
    assert img.getpixel((0, 0)) == img.getpixel((479, 799)) == (255, 0, 0)  # fills the screen


@pytest.mark.parametrize("content", [None, b"not an image"])
def test_unusable_pictures_are_skipped(tmp_path: Path, content: "bytes | None") -> None:
    picture = tmp_path / "bad.png"
    if content:
        picture.write_bytes(content)
    config.set("images", "sleep", str(picture))
    config.set("images", "splash", str(picture))
    assert renderer.render_sleep_screen().getextrema() == ((0, 0), (0, 0), (0, 0))
    assert renderer.render_home_screen().size == (480, 800)


def test_font_preview() -> None:
    _save(renderer.render_font_preview(20, "serif"), "preview")
    assert "28pt \u2022 Sans" in _words(renderer.render_font_preview, 28, "sans")


@pytest.mark.parametrize("mode, expected", [
    ("online", ["Online", "Connected: Net", "http://10.0.0.5:8080/wifi"]),
    ("hotspot", ["Hotspot", "Password: pw", "stop hotspot"]),
    ("no_nmcli", ["Unavailable", "NetworkManager not available"]),
])
def test_wifi_setup(mode: str, expected: list[str]) -> None:
    _save(renderer.render_wifi_setup(mode, "Net", "10.0.0.5", "pw"), f"wifi_{mode}")
    words = _words(renderer.render_wifi_setup, mode, "Net", "10.0.0.5", "pw")
    assert all(text in words for text in expected)
    assert "QR unavailable" not in words


def test_wifi_setup_without_qr_library(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "qrcode", None)
    assert "QR unavailable" in _words(renderer.render_wifi_setup, "online", "Net", "10.0.0.5")


def test_missing_font_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "resolve_font", lambda *a, **k: "/none.ttf")
    renderer._load_font.cache_clear()
    try:
        assert isinstance(renderer._load_font(20), ImageFont.FreeTypeFont)
        _save(renderer.render_text_page(["text"], 1, 1), "fallback")
    finally:
        renderer._load_font.cache_clear()


def test_book_typography() -> None:
    """Headings centered, paragraphs indented and justified, lists untouched."""
    body = "Opening words. " + "It was a bright cold day in April and the clocks were striking thirteen again. " * 3
    pages = paginate([H2 + "Chapter I", body, body, "* * *", body, text_style.LEFT + "List item"],
                     font_size=20, font_family="serif")
    rows: dict[float, tuple[float, float, str]] = {}
    for x, y, text, right in _record_page(pages[0], 20):
        left, _, words = rows.get(y, (x, 0, ""))
        rows[y] = (min(left, x), right, (words + " " + text).strip())
    lines = [rows[y] for y in sorted(rows)]

    left, right, _ = lines[0]
    assert abs((left - 30) - (450 - right)) <= 2, "heading is not centered"
    starts = [ln for ln in lines if ln[2].startswith("Opening")]
    assert [ln[0] for ln in starts] == [30, 58, 30], f"wrong first-line indents: {starts}"
    assert all(abs(ln[1] - 450) <= 2 for ln in starts), "body lines are not justified"
    scene = next(ln for ln in lines if ln[2] == "* * *")
    assert abs((scene[0] - 30) - (450 - scene[1])) <= 2, "scene break is not centered"
    assert next(ln for ln in lines if ln[2] == "List item")[0] == 30, "list item is indented"


@pytest.mark.parametrize("family", ["serif", "sans"])
@pytest.mark.parametrize("size", SIZES)
def test_no_text_lost(size: int, family: str) -> None:
    """Paginator and renderer agree: every word is drawn once, in order."""
    source = []
    for ch in range(6):
        source += [PAGE_BREAK, H2 + f"Chapter {ch}",
                   H3 + "A Rather Long Chapter Title That Wraps Onto Several Lines"]
        source += [" ".join(f"word{ch}x{n}x{i}" if i % 7 == 0 else "and then some"
                            for i in range(5 + n * 9)) for n in range(12)]
    source.append(" ".join(f"long{i}" for i in range(900)))  # taller than a whole page
    expected = " ".join(p.split("\x00")[-1] for p in source if p != PAGE_BREAK).split()
    drawn: list[str] = []
    for page in paginate(source, font_size=size, font_family=family):
        drawn += " ".join(call[2] for call in _record_page(page, size, family)).split()
    assert drawn == expected


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
