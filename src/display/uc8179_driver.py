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

_MAX_FAST_REFRESHES = 5  # fallback used only if config.DISPLAY_AUTO_FULL is unavailable

# Fast-mode LUT tables for GDEW075T7 (Adafruit 6396 OEM panel).
# Each 42-byte table: [waveform_byte, T1, T2, T3, T4, repeat, zero×36]
# Waveform byte bits 7-6 / 5-4 / 3-2 / 1-0 = Phase A / B / C / D voltage level:
#   00=0V  01=VSL(negative/erase→white)  10=VSH(positive/write→black)
# T1..T4 are the duration of Phase A..D in waveform clock units (~10 ms each).
# T3=T4=0 means phases C and D are skipped entirely.
# Previously T3=30, T4=5 were non-zero, causing phases C and D to reverse the
# transitions made by A and B — new page appeared then immediately reverted.
# UC8179 register commands 0x20–0x25 (LUTC, LUTWW, LUTKW, LUTWK, LUTKK, LUTBD).
_LUT_FAST: dict[int, bytes] = {
    0x20: bytes([0x00, 30, 5, 0, 0, 1] + [0x00] * 36),  # LUTC  (VCOM)
    0x21: bytes([0x00, 30, 5, 0, 0, 1] + [0x00] * 36),  # LUTWW (white→white, no drive)
    0x22: bytes([0x5A, 30, 5, 0, 0, 1] + [0x00] * 36),  # LUTKW (black→white, VSL phases A+B)
    0x23: bytes([0x84, 30, 5, 0, 0, 1] + [0x00] * 36),  # LUTWK (white→black, VSH phase A)
    0x24: bytes([0x00, 30, 5, 0, 0, 1] + [0x00] * 36),  # LUTKK (black→black, no drive)
    0x25: bytes([0x00, 30, 5, 0, 0, 1] + [0x00] * 36),  # LUTBD
}


class _UC8179:
    """UC8179 driver using adafruit_epd for hardware control.

    adafruit_epd.uc8179.Adafruit_UC8179.power_up() is the only sequence
    confirmed to make the display respond.  display() calls:
      1. _epd.power_up()        — hardware reset + full UC8179 init (OTP LUT)
      2. [fast/partial mode] _load_fast_lut() — override OTP with 2-phase register LUT
      3. _epd.write_ram(0)      — sends DTM1 (0x10) command
      4. direct spi_device.write(buf) — our correctly-bit-ordered image data
      5. _epd.write_ram(1)      — sends DTM2 (0x13) command
      6. direct spi_device.write(buf_inv) — inverse or previous-frame bytes
      7. _epd.update()          — sends DRF (0x12)
      8. _epd.busy_wait()       — polls BUSY pin (with 0x71 GET_STATUS)
      9. _epd.power_down()      — sends POF (0x02)
    """

    WIDTH  = 800
    HEIGHT = 480

    def __init__(self, dc_pin: int, rst_pin: int, busy_pin: int):
        """Initialize SPI bus, GPIO pins, and the Adafruit_UC8179 controller instance.

        Also initializes _last_buf (previous-frame bytes used in partial mode) and
        _fast_count (consecutive fast-refresh counter for auto full-refresh promotion).
        """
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
        self._last_buf: bytes | None = None
        self._fast_count: int = 0

    @property
    def width(self) -> int:
        """Return the hardware panel width in pixels (landscape orientation)."""
        return self.WIDTH

    @property
    def height(self) -> int:
        """Return the hardware panel height in pixels (landscape orientation)."""
        return self.HEIGHT

    def _load_fast_lut(self) -> None:
        """Override OTP waveform LUT with 2-phase fast waveforms via register LUT.

        Must be called after power_up() (which inits the panel using OTP LUT)
        but before DTM1/DTM2 writes.  Switches PANELSETTING to Register LUT
        mode (bit 5 = 1) so the UC8179 uses the short waveform tables loaded
        here instead of the chip's built-in full-refresh OTP waveforms.
        """
        self._epd.command(0x00, bytearray([0x3F]))       # PANELSETTING: BW + Register LUT
        self._epd.command(0x82, bytearray([0x26]))       # VCOM_DC: −2.0 V
        self._epd.command(0x50, bytearray([0x39, 0x07])) # VCOM/data interval
        for cmd, lut in _LUT_FAST.items():
            self._epd.command(cmd, bytearray(lut))

    def display(self, image: Image.Image, *, mode: str | None = None) -> None:
        """Send an 800×480 landscape PIL Image to the panel and refresh.

        Image must already be 800×480 (landscape, post-rotation).
        Converts to 1-bit via grayscale threshold at 180 (see comment below).
        PIL "1" tobytes() MSB-first packing matches UC8179 DTM1 directly.

        mode overrides config.DISPLAY_REFRESH_MODE for this single call.
        """
        import time

        mode = mode if mode is not None else config.DISPLAY_REFRESH_MODE
        # Auto-promote to full after N consecutive fast/partial refreshes to prevent
        # cumulative ghosting.  Threshold comes from config display.auto_full (0 = disabled).
        if mode in ("fast", "partial"):
            auto_full = getattr(config, "DISPLAY_AUTO_FULL", _MAX_FAST_REFRESHES)
            self._fast_count += 1
            if auto_full > 0 and self._fast_count >= auto_full:
                log.debug("Auto-promoting to full refresh after %d consecutive fast/partial updates.", auto_full)
                mode = "full"
                self._fast_count = 0
        else:
            self._fast_count = 0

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

        # DTM1 (0x10) = new target frame.  DTM2 (0x13) = reference/previous frame.
        # The UC8179 register LUT compares DTM1 vs DTM2 per pixel; LUTKW fires where
        # old=black/new=white and LUTWK fires where old=white/new=black.  Both DTM
        # buffers use PIL bit convention (1=white, 0=black).
        #
        # Full/OTP mode: DTM2 = ~DTM1 so every pixel appears changed → OTP LUT drives all.
        # Fast/partial mode: DTM2 = _last_buf (actual previous frame) → only changed pixels driven.
        # First fast/partial call (no _last_buf yet) falls back to full-mode layout.
        buf_neg = bytes(b ^ 0xFF for b in buf)
        if mode in ("fast", "partial") and self._last_buf is not None:
            dtm1 = buf
            dtm2 = self._last_buf
        else:
            dtm1 = buf
            dtm2 = buf_neg

        self._last_buf = buf

        # 1. power_up(): hardware reset + init using OTP LUT
        self._epd.power_up()

        # 2. [fast/partial] Override OTP LUT with short register LUT waveforms
        if mode in ("fast", "partial"):
            self._load_fast_lut()

        # 3+4. DTM1 — new target frame
        self._epd.write_ram(0)
        while not self._epd.spi_device.try_lock():
            time.sleep(0.01)
        self._epd._dc.value = True
        mv = memoryview(dtm1)
        for i in range(0, len(dtm1), 4096):
            self._epd.spi_device.write(mv[i:i + 4096])
        self._epd._cs.value = True
        self._epd.spi_device.unlock()

        # 5+6. DTM2 — previous frame (or ~DTM1 to mark all pixels changed for full/OTP mode)
        self._epd.write_ram(1)
        while not self._epd.spi_device.try_lock():
            time.sleep(0.01)
        self._epd._dc.value = True
        mv2 = memoryview(dtm2)
        for i in range(0, len(dtm2), 4096):
            self._epd.spi_device.write(mv2[i:i + 4096])
        self._epd._cs.value = True
        self._epd.spi_device.unlock()

        # 7-9. update() → DRF, busy_wait() → 0x71 polling, power_down()
        self._epd.update()
        self._epd.busy_wait()
        self._epd.power_down()

    def close(self) -> None:
        """No-op. Hardware teardown is handled by power_down() at the end of each display() call."""
        pass


# ---------------------------------------------------------------------------
# PiBook driver interface
# ---------------------------------------------------------------------------

def _show_worker() -> None:
    """Background display thread target. Dequeues (image, mode) pairs from _show_queue and calls
    _display.display() (blocking, ~3 s full refresh). In mock mode, saves as PNG instead."""
    import time
    while True:
        img, mode = _show_queue.get()
        if _MOCK:
            img.save("/tmp/pibook_screen.png")
            log.info("Mock display: saved to /tmp/pibook_screen.png")
            continue
        log.debug("Display worker starting hardware update (%dx%d, mode=%s).", img.width, img.height, mode or "config")
        t0 = time.monotonic()
        _display.display(img, mode=mode)
        log.debug("Display worker finished in %.1fs.", time.monotonic() - t0)


def _init_display() -> None:
    """Create the _UC8179 hardware driver, falling back to mock (PNG) mode on failure.

    Mutates module globals _display and _MOCK, then starts the display worker thread.
    Called once at module import time.
    """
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
    """Return the configured display canvas width in pixels (portrait orientation)."""
    return config.DISPLAY_WIDTH


def height() -> int:
    """Return the configured display canvas height in pixels (portrait orientation)."""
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


def show(image: Image.Image, *, mode: str | None = None, mock_path: str = "/tmp/pibook_screen.png") -> None:
    """Push a PIL Image to the display (blocking). mode overrides config.DISPLAY_REFRESH_MODE."""
    if _MOCK:
        image.save(mock_path)
        log.info("Mock display: saved to %s", mock_path)
        return
    image = _prepare_image(image)
    _display.display(image, mode=mode)
    log.debug("Display updated.")


def async_show(image: Image.Image, *, mode: str | None = None) -> None:
    """Prepare and queue an image, dropping any unshown pending frame.

    mode overrides config.DISPLAY_REFRESH_MODE for this update.
    """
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
    _show_queue.put((image, mode))


def clear(color=(255, 255, 255)) -> None:
    """Fill the display with a solid color (default white)."""
    img = Image.new("RGB", (width(), height()), color)
    show(img)
