"""Inky Impression 7.3" display driver wrapper.

Wraps the Pimoroni `inky` library. On non-Pi systems (dev/test), falls back
to saving the rendered image to a file instead of driving hardware.
"""

import logging
import queue
import threading
from PIL import Image

import config

log = logging.getLogger(__name__)

_MOCK = False
_display = None

# Background display thread — holds the slow hardware update off the main lock
_show_queue: queue.Queue = queue.Queue(maxsize=1)


def _show_worker() -> None:
    while True:
        img = _show_queue.get()
        show(img)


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
    threading.Thread(target=_show_worker, daemon=True, name="display").start()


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

    # Apply rotation (portrait mode: render at 480×800, rotate to 800×480 for hardware)
    rotation = config.DISPLAY_ROTATION
    if rotation:
        image = image.rotate(rotation, expand=True)

    # Resize if needed
    target_size = (_display.width, _display.height)
    if image.size != target_size:
        image = image.resize(target_size, Image.LANCZOS)

    _display.set_image(image)
    _display.show()
    log.debug("Display updated.")


def async_show(image: Image.Image) -> None:
    """Queue an image for display, dropping any pending frame not yet sent.

    Returns immediately — the hardware update runs on the display thread.
    Only the most recent frame is shown; intermediate frames are skipped if
    the display is still busy with the previous update.
    """
    try:
        _show_queue.get_nowait()  # drop stale pending frame
    except queue.Empty:
        pass
    _show_queue.put(image)


def clear(color=(255, 255, 255)) -> None:
    """Fill the display with a solid color (default white)."""
    img = Image.new("RGB", (width(), height()), color)
    show(img)
