"""Inky Impression 7.3" display driver wrapper.

Wraps the Pimoroni `inky` library. On non-Pi systems (dev/test), falls back
to saving the rendered image to a file instead of driving hardware.
"""

import sys
import logging
from PIL import Image

log = logging.getLogger(__name__)

_MOCK = False
_display = None


def _init_display():
    global _display, _MOCK
    try:
        from inky.auto import auto
        _display = auto(ask_user=False, verbose=False)
        log.info("Inky Impression detected: %s %dx%d", type(_display).__name__,
                 _display.width, _display.height)
    except Exception as e:
        log.warning("Inky hardware not available (%s). Using mock display.", e)
        _MOCK = True


_init_display()


def width() -> int:
    if _MOCK:
        import config
        return config.DISPLAY_WIDTH
    return _display.width


def height() -> int:
    if _MOCK:
        import config
        return config.DISPLAY_HEIGHT
    return _display.height


def show(image: Image.Image, *, mock_path: str = "/tmp/pibook_screen.png") -> None:
    """Push a PIL Image to the Inky display.

    Args:
        image: A PIL Image in any mode; will be converted as needed.
        mock_path: Where to save the image when running without hardware.
    """
    if _MOCK:
        image.save(mock_path)
        log.info("Mock display: saved to %s", mock_path)
        return

    # Inky Impression expects RGB or P mode
    if image.mode != "RGB":
        image = image.convert("RGB")

    # Resize if needed (e.g. rotated display)
    target_size = (_display.width, _display.height)
    if image.size != target_size:
        image = image.resize(target_size, Image.LANCZOS)

    _display.set_image(image)
    _display.show()
    log.debug("Display updated.")


def clear(color=(255, 255, 255)) -> None:
    """Fill the display with a solid color (default white)."""
    img = Image.new("RGB", (width(), height()), color)
    show(img)
