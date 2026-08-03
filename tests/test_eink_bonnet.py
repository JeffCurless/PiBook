#!/usr/bin/env python3
"""Hardware tests for the Adafruit E-Ink Bonnet 6418 + 6396 7.5" monochrome display.

Run on the Raspberry Pi Zero 2 W with the bonnet installed:
    python tests/test_eink_bonnet.py

Requirements:
    pip install -r requirements.txt
    sudo raspi-config  # Interface Options -> SPI -> Enable

Pin assignments (bonnet 6418 fixed):
    CS   = GPIO8  (SPI0 CE0 — managed by hardware spidev)
    DC   = GPIO22
    RST  = GPIO27
    BUSY = GPIO17
"""

import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


def _pass(msg):
    print(f"  PASS  {msg}", flush=True)


def _fail(msg, exc=None):
    detail = f": {exc}" if exc else ""
    print(f"  FAIL  {msg}{detail}", flush=True)
    if exc:
        import traceback
        traceback.print_exc()


# ---------------------------------------------------------------------------
# Test 1 — Library imports
# ---------------------------------------------------------------------------
def test_imports():
    print("\n[1] Library imports")
    ok = True
    for mod in ("spidev", "lgpio", "PIL"):
        try:
            __import__(mod)
            _pass(f"import {mod}")
        except ImportError as e:
            _fail(f"import {mod}", e)
            ok = False
    return ok


# ---------------------------------------------------------------------------
# Test 2 — Display initialization
# ---------------------------------------------------------------------------
def test_init():
    print("\n[2] Display initialization (RST + UC8179 power-on sequence)")
    try:
        from display import uc8179_driver
        if uc8179_driver._MOCK:
            raise RuntimeError(
                "uc8179_driver is in mock mode — hardware init failed at import time"
            )
        display = uc8179_driver._display
        _pass(f"UC8179 initialized: {display.width}x{display.height}")
        return display
    except Exception as e:
        _fail("UC8179 initialization", e)
        print("\n  Check:")
        print("  - SPI is enabled: sudo raspi-config → Interface Options → SPI")
        print("  - /dev/spidev0.0 exists: ls /dev/spidev*")
        print("  - User is in gpio+spi groups: groups $USER")
        return None


# ---------------------------------------------------------------------------
# Test 3 — Clear to white
# ---------------------------------------------------------------------------
def test_clear_white(display):
    print("\n[3] Clear to white")
    print("  (expect: all-white screen after ~3s refresh)")
    try:
        from PIL import Image
        img = Image.new("RGB", (800, 480), (255, 255, 255))
        display.display(img)
        _pass("white screen displayed")
        return True
    except Exception as e:
        _fail("clear to white", e)
        return False


# ---------------------------------------------------------------------------
# Test 4 — Clear to black
# ---------------------------------------------------------------------------
def test_clear_black(display):
    print("\n[4] Clear to black")
    print("  (expect: all-BLACK screen — verifies bit polarity is correct)")
    try:
        from PIL import Image
        img = Image.new("RGB", (800, 480), (0, 0, 0))
        display.display(img)
        _pass("black screen displayed")
        return True
    except Exception as e:
        _fail("clear to black", e)
        return False


# ---------------------------------------------------------------------------
# Test 5 — Test pattern
# ---------------------------------------------------------------------------
def test_pattern(display):
    print("\n[5] Test pattern (checkerboard + text + gray gradient)")
    try:
        from PIL import Image, ImageDraw, ImageFont

        img  = Image.new("RGB", (800, 480), (255, 255, 255))
        draw = ImageDraw.Draw(img)

        # Checkerboard border
        sq = 20
        for x in range(0, 800, sq * 2):
            draw.rectangle([x, 0, x + sq - 1, sq - 1], fill=(0, 0, 0))
            draw.rectangle([x + sq, 460, x + sq * 2 - 1, 479], fill=(0, 0, 0))
        for y in range(0, 480, sq * 2):
            draw.rectangle([0, y, sq - 1, y + sq - 1], fill=(0, 0, 0))
            draw.rectangle([780, y + sq, 799, y + sq * 2 - 1], fill=(0, 0, 0))

        # Center cross
        draw.line([(400, 40), (400, 440)], fill=(0, 0, 0), width=2)
        draw.line([(40, 240), (760, 240)], fill=(0, 0, 0), width=2)

        # Gray gradient: black→white
        for i in range(256):
            x = 272 + i
            draw.line([(x, 200), (x, 280)], fill=(i, i, i))

        # Text
        try:
            font    = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 28)
            font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
        except OSError:
            font = font_sm = ImageFont.load_default()

        draw.text((400, 100), "Adafruit E-Ink Bonnet 6418", fill=(0, 0, 0),
                  font=font, anchor="mm")
        draw.text((400, 145), "7.5\"  800×480  Monochrome  UC8179  (6396)", fill=(0, 0, 0),
                  font=font_sm, anchor="mm")
        draw.text((400, 360), "PiBook display test — OK", fill=(0, 0, 0),
                  font=font_sm, anchor="mm")

        display.display(img)
        _pass("test pattern displayed")
        return True
    except Exception as e:
        _fail("test pattern", e)
        return False


# ---------------------------------------------------------------------------
# Test 6 — Renderer integration
# ---------------------------------------------------------------------------
def test_renderer(display):
    print("\n[6] Renderer integration (PiBook text rendering pipeline)")
    try:
        import config
        from display import renderer

        paragraphs = [
            "This text was rendered by PiBook's renderer module.",
            "If you can read this, the renderer → display pipeline is working correctly.",
            "Display: Adafruit 6396  |  Bonnet: Adafruit 6418  |  Controller: UC8179",
        ]
        img = renderer.render_text_page(
            paragraphs,
            page_num=1,
            total_pages=1,
            title="Display Test",
            font_size=config.get("reader", "font_size", 16),
            font_family=config.get("reader", "font_family", "sans"),
        )
        # img is 480×800 portrait — rotate to 800×480 landscape for hardware
        rotation = config.DISPLAY_ROTATION   # -90
        if rotation:
            img = img.rotate(rotation, expand=True)
        if img.size != (800, 480):
            img = img.resize((800, 480), img.LANCZOS)

        display.display(img)
        _pass("renderer page displayed")
        return True
    except Exception as e:
        _fail("renderer integration", e)
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("PiBook E-Ink Bonnet 6418 Hardware Tests")
    print("=" * 60)

    if not test_imports():
        print("\nAbort: missing libraries.")
        print("  pip install -r requirements.txt")
        sys.exit(1)

    # Show hardware/mock status immediately so we know where we stand
    from display import uc8179_driver as _drv
    print(f"\n  Mock mode : {_drv._MOCK}")
    print(f"  _display  : {_drv._display!r}")
    if _drv._MOCK:
        print("\n  ** Hardware init failed at import time.")
        print("     Re-run with: python -W all tests/test_eink_bonnet.py 2>&1")
        sys.exit(1)

    display = test_init()
    if display is None:
        sys.exit(1)

    print("\nEach test triggers a full refresh (~4 s with fixed wait). Watch the panel.\n")

    results = []
    for label, fn in [
        ("clear_white",  lambda: test_clear_white(display)),
        ("clear_black",  lambda: test_clear_black(display)),
        ("test_pattern", lambda: test_pattern(display)),
        ("renderer",     lambda: test_renderer(display)),
    ]:
        time.sleep(0.5)
        results.append(fn())

    passed = sum(results) + 2   # +2 for imports + init
    failed = len(results) - sum(results)

    print("\n" + "=" * 60)
    print(f"Results: {passed} passed, {failed} failed")
    print("Last test image remains on the display.")
    print("=" * 60)
    sys.exit(0 if failed == 0 else 1)
