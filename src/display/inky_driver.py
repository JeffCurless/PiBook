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
    import time
    while True:
        img = _show_queue.get()
        # Image is already prepared by async_show() — go straight to hardware
        log.debug("Display worker starting hardware update (%dx%d).", img.width, img.height)
        t0 = time.monotonic()
        log.debug( "calling _display.set_image" )
        _display.set_image(img)
        log.debug( "calling _display.show" )
        _display.show()
        log.debug("Display worker finished in %.1fs.", time.monotonic() - t0)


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


def _prepare_image(image: Image.Image) -> Image.Image:
    """Convert mode, rotate, and resize the image for the hardware.

    Separated from show() so async_show() can do this work on the calling
    thread (while the display is busy with the previous update) rather than
    inside the display worker where it would delay the hardware call.
    """
    if image.mode != "RGB":
        image = image.convert("RGB")
    rotation = config.DISPLAY_ROTATION
    if rotation:
        image = image.rotate(rotation, expand=True)
    target_size = (_display.width, _display.height)
    if image.size != target_size:
        image = image.resize(target_size, Image.LANCZOS)
    return image


def show(image: Image.Image, *, mock_path: str = "/tmp/pibook_screen.png") -> None:
    """Push a PIL Image to the Inky display (blocking).

    Used for direct calls such as clear(). For all normal display updates
    (page turns, sleep screen, etc.) use async_show() which prepares the
    image on the calling thread and returns immediately.
    """
    if _MOCK:
        image.save(mock_path)
        log.info("Mock display: saved to %s", mock_path)
        return
    image = _prepare_image(image)
    _display.set_image(image)
    _display.show()
    log.debug("Display updated.")


def async_show(image: Image.Image) -> None:
    """Prepare and queue an image for display, dropping any unshown pending frame.

    Preparation (rotation, RGB conversion, resize) happens here on the calling
    thread — fast, ~10–50 ms — so the display worker can start the 27-second
    hardware update the instant it dequeues the frame.
    """
    import time
    if not _MOCK:
        t0 = time.monotonic()
        image = _prepare_image(image)
        log.debug("Image prepared in %.1fms (now %dx%d).", (time.monotonic() - t0) * 1000, image.width, image.height)
    try:
        _show_queue.get_nowait()  # drop stale pending frame
    except queue.Empty:
        pass
    _show_queue.put(image)


def clear(color=(255, 255, 255)) -> None:
    """Fill the display with a solid color (default white)."""
    img = Image.new("RGB", (width(), height()), color)
    show(img)
