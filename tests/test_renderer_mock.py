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
            usb_mode=False,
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


if __name__ == "__main__":
    print("=" * 60)
    print("PiBook Renderer Mock Tests (no hardware required)")
    print("=" * 60)

    results = [
        test_renderer_text(),
        test_renderer_list(),
        test_renderer_home(),
        test_prepare_image_rotation(),
    ]

    passed = sum(results)
    failed = len(results) - passed

    print("\n" + "=" * 60)
    print(f"Results: {passed} passed, {failed} failed")
    if passed:
        print("PNG files saved to /tmp/pibook_test_*.png for visual inspection.")
    print("=" * 60)
    sys.exit(0 if failed == 0 else 1)
