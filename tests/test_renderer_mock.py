#!/usr/bin/env python3
"""Renderer tests that run without any display hardware (mock mode).

Run on any machine:
    python tests/test_renderer_mock.py

Produces PNG files in /tmp/ for visual inspection. Tests that the renderer
produces correctly-sized images for the 6396 panel (480x800 portrait, which
uc8179_driver rotates to 800x480 for the physical panel).
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Force mock mode before importing uc8179_driver (no Blinka needed)
os.environ["BLINKA_MCP2221"] = ""  # doesn't matter; init will fail → mock


def _pass(msg):
    print(f"  PASS  {msg}")


def _fail(msg, exc=None):
    detail = f": {exc}" if exc else ""
    print(f"  FAIL  {msg}{detail}")


def test_renderer_text():
    print("\n[1] Renderer: text page")
    try:
        from display import renderer
        paragraphs = [
            "The quick brown fox jumps over the lazy dog.",
            "This paragraph tests line wrapping across the 480-pixel-wide canvas.",
            "A third paragraph follows to confirm paragraph spacing.",
        ]
        img = renderer.render_text_page(
            paragraphs, page_num=3, total_pages=10,
            title="Test Book", font_size=16, font_family="sans"
        )
        assert img.size == (480, 800), f"Expected 480x800, got {img.size}"
        out = "/tmp/pibook_test_text.png"
        img.save(out)
        _pass(f"480x800 PNG saved to {out}")
        return True
    except Exception as e:
        _fail("render_text_page", e)
        return False


def test_renderer_list():
    print("\n[2] Renderer: list screen")
    try:
        from display import renderer
        items = [
            {"title": "Item 1"},
            {"title": "Item 2"},
            {"title": "Item 3 (selected)", "subtitle": "selected item"},
            {"title": "Item 4"},
            {"title": "Item 5"},
        ]
        img = renderer.render_list_screen(
            items, selected=2, title="Library", font_size=16
        )
        assert img.size == (480, 800), f"Expected 480x800, got {img.size}"
        out = "/tmp/pibook_test_list.png"
        img.save(out)
        _pass(f"480x800 PNG saved to {out}")
        return True
    except Exception as e:
        _fail("render_list_screen", e)
        return False


def test_renderer_home():
    print("\n[3] Renderer: home screen")
    try:
        from display import renderer
        img = renderer.render_home_screen(
            recent_title="The Great Gatsby",
            web_ip="192.168.1.100",
        )
        assert img.size == (480, 800), f"Expected 480x800, got {img.size}"
        out = "/tmp/pibook_test_home.png"
        img.save(out)
        _pass(f"480x800 PNG saved to {out}")
        return True
    except Exception as e:
        _fail("render_home_screen", e)
        return False


def test_prepare_image_rotation():
    """Confirm _prepare_image rotates 480x800 → 800x480 for the physical panel."""
    print("\n[4] uc8179_driver._prepare_image rotation (mock mode)")
    try:
        from display import uc8179_driver
        assert uc8179_driver._MOCK, "Expected mock mode on a non-Pi machine"

        from PIL import Image
        portrait = Image.new("RGB", (480, 800), (200, 200, 200))

        # _prepare_image is only valid in non-mock mode (needs _display).
        # Instead, manually replicate the rotation logic here.
        import config
        img = portrait.copy()
        if config.DISPLAY_ROTATION:
            img = img.rotate(config.DISPLAY_ROTATION, expand=True)
        assert img.size == (800, 480), f"After rotation expected 800x480, got {img.size}"
        _pass("portrait 480x800 → landscape 800x480 after -90° rotation")
        return True
    except Exception as e:
        _fail("rotation check", e)
        return False


def _record_page(paragraphs, font_size, font_family="serif"):
    """Render a page and return its [(x, y, text, right_edge)] draw calls above the status bar."""
    from PIL import ImageDraw
    from display import renderer
    calls = []
    original = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *args, **kwargs):
        if xy[1] < 760:
            calls.append((xy[0], xy[1], text, xy[0] + kwargs["font"].getlength(text)))
        return original(self, xy, text, *args, **kwargs)

    ImageDraw.ImageDraw.text = spy
    try:
        renderer.render_text_page(paragraphs, 1, 1, "", font_size=font_size, font_family=font_family)
    finally:
        ImageDraw.ImageDraw.text = original
    return calls


def test_book_typography():
    print("\n[5] Book typography: centered headings, indents, justification")
    try:
        import text_style
        from formats.epub_reader import _paginate_paragraphs, _H2
        body = "Opening words. " + "It was a bright cold day in April and the clocks were striking thirteen again. " * 3
        pages = _paginate_paragraphs(
            [_H2 + "Chapter I", body, body, "* * *", body, text_style.LEFT + "List item"],
            font_size=20, font_family="serif")
        calls = _record_page(pages[0], 20)
        rows = {}
        for x, y, text, right in calls:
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
        _pass("headings centered, paragraphs indented and justified, lists untouched")
        return True
    except Exception as e:
        _fail("book typography", e)
        return False


def test_no_text_lost():
    print("\n[6] Paginator and renderer agree: every word is drawn once")
    try:
        from formats.epub_reader import _paginate_paragraphs, _PAGE_BREAK, _H2, _H3
        source = []
        for ch in range(6):
            source += [_PAGE_BREAK, _H2 + f"Chapter {ch}",
                       _H3 + "A Rather Long Chapter Title That Wraps Onto Several Lines"]
            source += [" ".join(f"word{ch}x{n}x{i}" if i % 7 == 0 else "and then some"
                                for i in range(5 + n * 9)) for n in range(12)]
        source.append(" ".join(f"long{i}" for i in range(900)))  # taller than a whole page
        expected = " ".join(p.split("\x00")[-1] for p in source if p != _PAGE_BREAK).split()
        for family in ("serif", "sans"):
            for size in (16, 18, 20, 22, 24, 28):
                drawn = []
                for page in _paginate_paragraphs(source, font_size=size, font_family=family):
                    drawn += " ".join(c[2] for c in _record_page(page, size, family)).split()
                assert drawn == expected, (
                    f"{size}pt {family}: drew {len(drawn)} of {len(expected)} words")
        _pass("all words drawn, in order, at every font size")
        return True
    except Exception as e:
        _fail("text completeness", e)
        return False


if __name__ == "__main__":
    print("=" * 60)
    print("PiBook Renderer Mock Tests (no hardware required)")
    print("=" * 60)

    results = [
        test_renderer_text(),
        test_renderer_list(),
        test_renderer_home(),
        test_prepare_image_rotation(),
        test_book_typography(),
        test_no_text_lost(),
    ]

    passed = sum(results)
    failed = len(results) - passed

    print("\n" + "=" * 60)
    print(f"Results: {passed} passed, {failed} failed")
    if passed:
        print("PNG files saved to /tmp/pibook_test_*.png for visual inspection.")
    print("=" * 60)
    sys.exit(0 if failed == 0 else 1)
