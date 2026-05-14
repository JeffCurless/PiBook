"""UC8179 e-ink display driver for Adafruit 6396 + E-Ink Bonnet 6418.

Uses adafruit_epd.uc8179.Adafruit_UC8179 for hardware control (power_up,
write_ram, update, busy_wait, power_down) — this is the only path confirmed
to reach the display hardware.  Image data is written directly over the
adafruit_epd SPI device, bypassing the broken non-SRAM framebuffer path in
adafruit_epd.display() / image().

PIL "1" mode tobytes() produces MSB-first 1=white / 0=black, matching the
UC8179 DTM1 bit convention exactly.

Bonnet 6418 fixed GPIO assignments (BCM):
  CS   = GPIO8  (SPI0 CE0)
  DC   = GPIO22
  RST  = GPIO27
  BUSY = GPIO17
"""

import logging
import queue
import threading
from PIL import Image

import config

log = logging.getLogger(__name__)

_MOCK = False
_display = None

_show_queue: queue.Queue = queue.Queue(maxsize=1)


# ---------------------------------------------------------------------------
# UC8179 hardware driver — hybrid adafruit_epd + direct image write
# ---------------------------------------------------------------------------

class _UC8179:
    """UC8179 driver using adafruit_epd for hardware control.

    adafruit_epd.uc8179.Adafruit_UC8179.power_up() is the only sequence
    confirmed to make the display respond.  display() calls:
      1. _epd.power_up()        — hardware reset + full UC8179 init
      2. _epd.write_ram(0)      — sends DTM1 (0x10) command
      3. direct spi_device.write(buf) — our correctly-bit-ordered image data
      4. _epd.update()          — sends DRF (0x12)
      5. _epd.busy_wait()       — polls BUSY pin (with 0x71 GET_STATUS)
      6. _epd.power_down()      — sends POF (0x02)
    """

    WIDTH  = 800
    HEIGHT = 480

    def __init__(self, dc_pin: int, rst_pin: int, busy_pin: int):
        import board
        import busio
        import digitalio
        from adafruit_epd.uc8179 import Adafruit_UC8179

        spi  = busio.SPI(board.SCK, MOSI=board.MOSI, MISO=board.MISO)
        cs   = digitalio.DigitalInOut(board.CE0)
        dc   = digitalio.DigitalInOut(getattr(board, f"D{dc_pin}"))
        rst  = digitalio.DigitalInOut(getattr(board, f"D{rst_pin}"))
        busy = digitalio.DigitalInOut(getattr(board, f"D{busy_pin}"))

        self._epd = Adafruit_UC8179(
            800, 480, spi,
            cs_pin=cs, dc_pin=dc, sramcs_pin=None,
            rst_pin=rst, busy_pin=busy,
        )

    @property
    def width(self)  -> int: return self.WIDTH
    @property
    def height(self) -> int: return self.HEIGHT

    def display(self, image: Image.Image) -> None:
        """Send an 800×480 landscape PIL Image to the panel and refresh.

        Image must already be 800×480 (landscape, post-rotation).
        Converts to 1-bit via grayscale threshold at 180 (see comment below).
        PIL "1" tobytes() MSB-first packing matches UC8179 DTM1 directly.
        """
        import time

        # Convert to 1-bit via grayscale with threshold at 180.
        # PIL renders TrueType fonts with sub-pixel anti-aliasing, producing
        # gray edge pixels (values ~40-120) around strokes. A hard threshold
        # at 128 converts that halo to black, making curved/diagonal strokes
        # (t, r, g, f, a) appear thicker and darker than straight strokes.
        # Threshold at 180 discards the lighter anti-aliasing fringe, keeping
        # only the core of each stroke and producing more uniform line weights.
        img_gray   = image.convert("L")
        img_thresh = img_gray.point(lambda x: 255 if x >= 180 else 0)
        buf        = bytes(img_thresh.convert("1", dither=Image.NONE).tobytes())
        # DTM2 = bitwise inverse of DTM1: every pixel appears to have changed
        # (old=opposite of new), so the UC8179 drives ALL pixels to the new
        # state instead of leaving "unchanged" pixels as ghost bits.
        buf_inv = bytes(b ^ 0xFF for b in buf)

        # 1. power_up(): hardware reset + init (confirmed to trigger display)
        self._epd.power_up()

        # 2+3. DTM1 — new image data
        self._epd.write_ram(0)
        while not self._epd.spi_device.try_lock():
            time.sleep(0.01)
        self._epd._dc.value = True
        mv = memoryview(buf)
        for i in range(0, len(buf), 4096):
            self._epd.spi_device.write(mv[i:i + 4096])
        self._epd._cs.value = True
        self._epd.spi_device.unlock()

        # 4+5. DTM2 — inverse image (forces all pixels to update)
        self._epd.write_ram(1)
        while not self._epd.spi_device.try_lock():
            time.sleep(0.01)
        self._epd._dc.value = True
        mv_inv = memoryview(buf_inv)
        for i in range(0, len(buf_inv), 4096):
            self._epd.spi_device.write(mv_inv[i:i + 4096])
        self._epd._cs.value = True
        self._epd.spi_device.unlock()

        # 6-8. update() → DRF, busy_wait() → 0x71 polling, power_down()
        self._epd.update()
        self._epd.busy_wait()
        self._epd.power_down()

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# PiBook driver interface
# ---------------------------------------------------------------------------

def _show_worker() -> None:
    import time
    while True:
        img = _show_queue.get()
        if _MOCK:
            img.save("/tmp/pibook_screen.png")
            log.info("Mock display: saved to /tmp/pibook_screen.png")
            continue
        log.debug("Display worker starting hardware update (%dx%d).", img.width, img.height)
        t0 = time.monotonic()
        _display.display(img)
        log.debug("Display worker finished in %.1fs.", time.monotonic() - t0)


def _init_display() -> None:
    global _display, _MOCK
    try:
        _display = _UC8179(
            dc_pin=config.DISPLAY_DC_PIN,
            rst_pin=config.DISPLAY_RESET_PIN,
            busy_pin=config.DISPLAY_BUSY_PIN,
        )
        log.info("UC8179 display ready (800×480 monochrome)")
    except Exception as e:
        log.warning("Display hardware not available (%s). Using mock display.", e)
        _MOCK = True
    threading.Thread(target=_show_worker, daemon=True, name="display").start()


_init_display()


def width() -> int:
    return config.DISPLAY_WIDTH


def height() -> int:
    return config.DISPLAY_HEIGHT


def _prepare_image(image: Image.Image) -> Image.Image:
    """Rotate portrait (480×800) → landscape (800×480) for the physical panel."""
    if image.mode != "RGB":
        image = image.convert("RGB")
    rotation = config.DISPLAY_ROTATION
    if rotation:
        image = image.rotate(rotation, expand=True)
    target = (_display.width, _display.height)
    if image.size != target:
        image = image.resize(target, Image.LANCZOS)
    return image


def show(image: Image.Image, *, mock_path: str = "/tmp/pibook_screen.png") -> None:
    """Push a PIL Image to the display (blocking)."""
    if _MOCK:
        image.save(mock_path)
        log.info("Mock display: saved to %s", mock_path)
        return
    image = _prepare_image(image)
    _display.display(image)
    log.debug("Display updated.")


def async_show(image: Image.Image) -> None:
    """Prepare and queue an image, dropping any unshown pending frame."""
    import time
    if not _MOCK:
        t0 = time.monotonic()
        image = _prepare_image(image)
        log.debug("Image prepared in %.1fms (now %dx%d).",
                  (time.monotonic() - t0) * 1000, image.width, image.height)
    try:
        _show_queue.get_nowait()
    except queue.Empty:
        pass
    _show_queue.put(image)


def clear(color=(255, 255, 255)) -> None:
    """Fill the display with a solid color (default white)."""
    img = Image.new("RGB", (width(), height()), color)
    show(img)
