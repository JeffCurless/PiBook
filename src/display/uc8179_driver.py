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
import time
from typing import Optional, Union

from PIL import Image

import config

log = logging.getLogger(__name__)

# A prepared PIL Image, or a packed 1-bit buffer from pack_image()
Frame = Union[Image.Image, bytes]

_MOCK = False
_display: "Optional[_UC8179]" = None  # pylint: disable=invalid-name

_show_queue: "queue.Queue[tuple[Frame, Optional[str], Optional[threading.Event]]]" = queue.Queue(maxsize=1)

# Longest show() waits for the display thread, in seconds. Covers an in-progress
# full refresh plus its own (~6.4 s each).
_SHOW_TIMEOUT = 30

_MOCK_PATH = "/tmp/pibook_screen.png"

# 1-bit conversion threshold (see [018]): PIL TrueType anti-aliasing produces
# gray halos (~40-120) around strokes; 128 makes those halos black (too thick).
# 180 discards the light fringe for more uniform stroke weights.
_THRESHOLD = 180
_THRESHOLD_LUT = [0] * _THRESHOLD + [255] * (256 - _THRESHOLD)


# ---------------------------------------------------------------------------
# UC8179 hardware driver — hybrid adafruit_epd + direct image write
# ---------------------------------------------------------------------------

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
    confirmed to make the display respond.  display_packed() calls:
      1. [if not powered] _epd.power_up() — hardware reset + full UC8179 init (OTP LUT)
      2. [fast mode, if fast LUT not loaded] _load_fast_lut() — override OTP with 2-phase register LUT
      3. _epd.write_ram(0)      — sends DTM1 (0x10) command
      4. direct spi_device.write(buf) — our correctly-bit-ordered image data
      5. _epd.write_ram(1)      — sends DTM2 (0x13) command
      6. direct spi_device.write(buf_inv) — inverse or previous-frame bytes
      7. _epd.update()          — sends DRF (0x12)
      8. _epd.busy_wait()       — polls BUSY pin (with 0x71 GET_STATUS)

    The panel is left powered after a refresh so consecutive page turns skip
    the expensive power_up/init/LUT-load sequence.  The display worker thread
    calls power_down_if_idle() after config.DISPLAY_IDLE_POWERDOWN seconds
    with no new frames.  All panel access happens on the display worker
    thread, including frames from the synchronous show().
    """

    WIDTH  = 800
    HEIGHT = 480

    def __init__(self, dc_pin: int, rst_pin: int, busy_pin: int) -> None:
        """Initialize SPI bus, GPIO pins, and the Adafruit_UC8179 controller instance.

        Also initializes _last_buf (previous-frame bytes used in partial mode),
        _powered (panel drive rails on), and _lut_mode (which LUT is loaded).
        """
        # Only installed on the reader; board picks its pins at import, so pylint cannot see them
        # pylint: disable=import-outside-toplevel,import-error,no-member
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
        self._last_buf: Optional[bytes] = None
        self._powered: bool = False
        self._lut_mode: Optional[str] = None   # "otp" | "fast" | None (powered off)
        self._spi_baudrate: int = config.DISPLAY_SPI_BAUDRATE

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

    def display(self, image: Image.Image, *, mode: Optional[str] = None) -> None:
        """Send an 800×480 landscape PIL Image to the panel and refresh.

        Image must already be 800×480 (landscape, post-rotation).
        Converts to display-ready packed 1-bit bytes, then delegates to
        display_packed().  mode overrides config.DISPLAY_REFRESH_MODE.
        """
        self.display_packed(_pack_prepared(image), mode=mode)

    def display_packed(self, buf: bytes, *, mode: Optional[str] = None) -> None:
        """Send a packed 1-bit 800×480 DTM buffer (48,000 bytes) to the panel and refresh.

        buf must come from _pack_prepared() / pack_image() — MSB-first,
        1=white / 0=black, matching the UC8179 DTM1 bit convention.

        mode overrides config.DISPLAY_REFRESH_MODE for this single call.
        The panel is left powered afterwards; the display worker powers it
        down via power_down_if_idle() once no frames arrive for a while.
        """
        mode = mode if mode is not None else config.DISPLAY_REFRESH_MODE
        t_start = time.monotonic()

        # DTM1 (0x10) = new target frame.  DTM2 (0x13) = reference/previous frame.
        # The UC8179 register LUT compares DTM1 vs DTM2 per pixel; LUTKW fires where
        # old=black/new=white and LUTWK fires where old=white/new=black.  Both DTM
        # buffers use PIL bit convention (1=white, 0=black).
        #
        # Full/OTP mode: DTM2 = ~DTM1 so every pixel appears changed → OTP LUT drives all.
        # Fast/partial mode: DTM2 = _last_buf (actual previous frame) → only changed pixels driven.
        # First fast/partial call (no _last_buf yet) falls back to full-mode layout.
        if mode in ("fast", "partial") and self._last_buf is not None:
            dtm1 = buf
            dtm2 = self._last_buf
        else:
            dtm1 = buf
            dtm2 = bytes(b ^ 0xFF for b in buf)

        self._last_buf = buf

        # 1+2. Panel power/LUT state.  power_up() hardware-resets the chip and
        # re-inits with the OTP LUT, so it is skipped when the panel is already
        # powered — that reset+init is most of the fast-refresh cycle time.
        # The fast register LUT survives across refreshes while powered, so it
        # is only reloaded after a power_up.  Full refreshes replicate the
        # hardware-validated cold sequence (POF → reset → OTP init).
        if mode in ("fast", "partial"):
            if not self._powered:
                self._epd.power_up()
                self._powered = True
                self._lut_mode = "otp"
            if self._lut_mode != "fast":
                self._load_fast_lut()
                self._lut_mode = "fast"
        else:
            if self._powered:
                self._epd.power_down()
            self._epd.power_up()
            self._powered = True
            self._lut_mode = "otp"

        t_init = time.monotonic()

        # 3+4. DTM1 — new target frame.  adafruit_epd configures the bus at
        # 1 MHz (~0.4 s per 48 KB buffer); reconfigure to the faster rate for
        # the bulk writes while we hold the lock.  Chunks stay at 4096 bytes —
        # the Pi spidev transfer buffer default.
        self._epd.write_ram(0)
        while not self._epd.spi_device.try_lock():
            time.sleep(0.01)
        self._epd.spi_device.configure(baudrate=self._spi_baudrate, polarity=0, phase=0)
        self._epd._dc.value = True  # pylint: disable=protected-access
        mv = memoryview(dtm1)
        for i in range(0, len(dtm1), 4096):
            self._epd.spi_device.write(mv[i:i + 4096])
        self._epd._cs.value = True  # pylint: disable=protected-access
        self._epd.spi_device.unlock()

        # 5+6. DTM2 — previous frame (or ~DTM1 to mark all pixels changed for full/OTP mode)
        self._epd.write_ram(1)
        while not self._epd.spi_device.try_lock():
            time.sleep(0.01)
        self._epd.spi_device.configure(baudrate=self._spi_baudrate, polarity=0, phase=0)
        self._epd._dc.value = True  # pylint: disable=protected-access
        mv2 = memoryview(dtm2)
        for i in range(0, len(dtm2), 4096):
            self._epd.spi_device.write(mv2[i:i + 4096])
        self._epd._cs.value = True  # pylint: disable=protected-access
        self._epd.spi_device.unlock()

        t_write = time.monotonic()

        # 7+8. DRF + BUSY wait.  Not _epd.update()/busy_wait(): update() sleeps
        # a fixed 0.1 s before waiting, busy_wait() polls at 0.1 s granularity
        # and always sleeps another 0.2 s after BUSY clears — ~0.5 s of slop
        # around the actual fast waveform (measured ~880 ms, see [032]), and
        # calling both waited twice.
        # No power_down here — the panel stays powered so the next page turn
        # skips power_up/init.
        self._refresh_and_wait()

        log.debug("Refresh phases: init %.0fms, DTM write %.0fms, waveform %.0fms (mode=%s)",
                  (t_init - t_start) * 1000, (t_write - t_init) * 1000,
                  (time.monotonic() - t_write) * 1000, mode)

    def _refresh_and_wait(self) -> None:
        """Send DRF (0x12) and poll BUSY at 10 ms granularity until the refresh completes.

        BUSY is active-low: it drops when the waveform starts and rises when
        done.  GET_STATUS (0x71) is sent before each poll — the UC8179 updates
        its busy flag in response, matching adafruit_epd's busy_wait().  The
        assert-wait loop is bounded so a missed BUSY assertion cannot hang or
        exit early.
        """
        # pylint: disable=protected-access
        self._epd.command(0x12)  # DRF
        deadline = time.monotonic() + 0.5
        while self._epd._busy.value and time.monotonic() < deadline:
            time.sleep(0.005)    # wait for BUSY to assert (go low)
        while not self._epd._busy.value:
            self._epd.command(0x71)  # GET_STATUS
            time.sleep(0.01)

    def power_down_if_idle(self) -> None:
        """Power off the panel drive rails (POF) if currently powered. Idempotent.

        Called by the display worker after the idle timeout, and after a
        synchronous show() so the panel is off before system shutdown.
        """
        if self._powered:
            self._epd.power_down()
            self._powered = False
            self._lut_mode = None
            log.debug("Panel powered down (idle).")

    def forget_state(self) -> None:
        """Assume nothing about the panel after a failed refresh.

        The next frame then does a full power_up() and drives every pixel.
        """
        self._powered = False
        self._lut_mode = None
        self._last_buf = None

    def close(self) -> None:
        """Power down the panel if it is still on."""
        self.power_down_if_idle()


# ---------------------------------------------------------------------------
# PiBook driver interface
# ---------------------------------------------------------------------------

def _pack_prepared(image: Image.Image) -> bytes:
    """Convert an 800×480 landscape PIL Image to packed 1-bit DTM bytes.

    Grayscale → threshold at _THRESHOLD (table lookup runs in C) → 1-bit pack.
    PIL "1" tobytes() MSB-first, 1=white / 0=black matches UC8179 DTM1 directly.
    """
    img_thresh = image.convert("L").point(_THRESHOLD_LUT)
    return img_thresh.convert("1", dither=Image.Dither.NONE).tobytes()


def pack_image(image: Image.Image) -> bytes:
    """Convert a portrait (480×800) render into the display-ready packed DTM buffer.

    Rotation, threshold, and 1-bit packing all happen here, so callers can
    precompute and cache the exact bytes the display thread hands to SPI.
    Pure PIL — works identically in mock mode.
    """
    return _pack_prepared(_prepare_image(image))


def _unpack_to_portrait(buf: bytes) -> Image.Image:
    """Reconstruct a portrait grayscale image from a packed DTM buffer (mock display)."""
    frame = Image.frombytes("1", (_UC8179.WIDTH, _UC8179.HEIGHT), buf).convert("L")
    rotation = config.DISPLAY_ROTATION
    if rotation:
        frame = frame.rotate(-rotation, expand=True)
    return frame


def _draw_frame(frame: Frame, mode: Optional[str], power_down: bool) -> None:
    """Refresh the panel with one frame, or save it as a PNG in mock mode."""
    packed = isinstance(frame, bytes)
    if _display is None:
        img = _unpack_to_portrait(frame) if isinstance(frame, bytes) else frame
        img.save(_MOCK_PATH)
        log.info("Mock display: saved to %s", _MOCK_PATH)
        return
    log.debug("Display worker starting hardware update (%s, mode=%s).",
              "packed" if packed else "image", mode or "config")
    t0 = time.monotonic()
    if isinstance(frame, bytes):
        _display.display_packed(frame, mode=mode)
    else:
        _display.display(frame, mode=mode)
    if power_down:
        _display.power_down_if_idle()
    log.debug("Display worker finished in %.1fs.", time.monotonic() - t0)


def _show_worker() -> None:
    """Background display thread target.

    Dequeues (frame, mode, done) from _show_queue and refreshes the panel.  done is
    None, or an Event from show(): the panel is then powered down and the Event set.
    When no frame arrives for config.DISPLAY_IDLE_POWERDOWN seconds, the panel is
    powered down; 0 powers down immediately after every refresh.  A failed refresh
    is logged and the worker carries on, so one error can't freeze the display.
    """
    idle_timeout = config.DISPLAY_IDLE_POWERDOWN
    while True:
        done: Optional[threading.Event] = None
        try:
            if _display is None or idle_timeout <= 0:
                frame, mode, done = _show_queue.get()
            else:
                frame, mode, done = _show_queue.get(timeout=idle_timeout)
            _draw_frame(frame, mode, power_down=idle_timeout <= 0 or done is not None)
        except queue.Empty:
            _power_down_idle()
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("Display refresh failed")
            if _display is not None:
                _display.forget_state()
        finally:
            if done is not None:
                done.set()


def _power_down_idle() -> None:
    """Power down the panel after the idle timeout, logging rather than raising on failure."""
    try:
        if _display is not None:
            _display.power_down_if_idle()
    except Exception:  # pylint: disable=broad-exception-caught
        log.exception("Panel power-down failed")


def _init_display() -> None:
    """Create the _UC8179 hardware driver, falling back to mock (PNG) mode on failure.

    Mutates module globals _display and _MOCK, then starts the display worker thread.
    Called once at module import time.
    """
    global _display, _MOCK  # pylint: disable=global-statement
    try:
        _display = _UC8179(
            dc_pin=config.DISPLAY_DC_PIN,
            rst_pin=config.DISPLAY_RESET_PIN,
            busy_pin=config.DISPLAY_BUSY_PIN,
        )
        log.info("UC8179 display ready (800×480 monochrome)")
    except Exception as e:  # pylint: disable=broad-exception-caught  # any failure → mock
        log.warning("Display hardware not available (%s). Using mock display.", e)
        _MOCK = True
    threading.Thread(target=_show_worker, daemon=True, name="display").start()


_init_display()


def is_mock() -> bool:
    """Return True if no real UC8179 panel was detected at startup (running off-hardware)."""
    return _MOCK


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
    target = (_UC8179.WIDTH, _UC8179.HEIGHT)
    if image.size != target:
        image = image.resize(target, Image.Resampling.LANCZOS)
    return image


def show(image: Image.Image, *, mode: Optional[str] = None, mock_path: str = _MOCK_PATH) -> None:
    """Push a PIL Image to the display (blocking). mode overrides config.DISPLAY_REFRESH_MODE.

    Powers the panel down afterwards — this synchronous path is only used for
    shutdown/reboot/clear, where the panel must not be left driven.  The refresh
    runs on the display thread, after any refresh already in progress, so two
    threads never drive the panel at once (see ISSUES.md [036]).
    """
    if _MOCK:
        image.save(mock_path)
        log.info("Mock display: saved to %s", mock_path)
        return
    done = threading.Event()
    _enqueue(_prepare_image(image), mode, done)
    if done.wait(_SHOW_TIMEOUT):
        log.debug("Display updated.")
    else:
        # Give up rather than let a stuck panel block the system shutdown
        log.error("Display did not finish refreshing within %ds.", _SHOW_TIMEOUT)


def _enqueue(frame: Frame, mode: Optional[str], done: Optional[threading.Event] = None) -> None:
    """Hand a prepared frame to the display thread, dropping any unshown pending frame."""
    try:
        _show_queue.get_nowait()
    except queue.Empty:
        pass
    _show_queue.put((frame, mode, done))


def async_show(frame: Frame, *, mode: Optional[str] = None) -> None:
    """Queue a frame for display, dropping any unshown pending frame.

    frame is either a portrait PIL Image (prepared here) or a packed DTM
    buffer from pack_image() (handed to the display thread as-is).
    mode overrides config.DISPLAY_REFRESH_MODE for this update.
    """
    if not _MOCK and isinstance(frame, Image.Image):
        t0 = time.monotonic()
        frame = _prepare_image(frame)
        log.debug("Image prepared in %.1fms (now %dx%d).",
                  (time.monotonic() - t0) * 1000, frame.width, frame.height)
    _enqueue(frame, mode)


def clear(color: tuple[int, int, int] = (255, 255, 255)) -> None:
    """Fill the display with a solid color (default white)."""
    img = Image.new("RGB", (width(), height()), color)
    show(img)
