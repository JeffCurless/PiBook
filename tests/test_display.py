"""Tests for the UC8179 driver, using a stand-in for the adafruit_epd controller."""

import queue
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from PIL import Image

import config
from display import uc8179_driver as driver

# pylint: disable=missing-function-docstring,protected-access

WHITE = b"\xff" * 48_000
BLACK = b"\x00" * 48_000


class FakeEPD:
    """Records what the driver does to adafruit_epd's Adafruit_UC8179."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.ram: dict[int, bytes] = {}
        self._target = 0
        self._dc = SimpleNamespace(value=False)
        self._cs = SimpleNamespace(value=False)
        self._busy = SimpleNamespace(value=False)
        self.spi_device = SimpleNamespace(
            try_lock=lambda: True, unlock=lambda: None, configure=lambda **kw: None,
            write=self._write)

    def _write(self, chunk: memoryview) -> None:
        self.ram[self._target] += bytes(chunk)

    def power_up(self) -> None:
        """Record power-up."""
        self.events.append("up")

    def power_down(self) -> None:
        """Record power-down."""
        self.events.append("down")

    def write_ram(self, index: int) -> None:
        """Start a new image buffer: 0 = DTM1, 1 = DTM2."""
        self._target = index
        self.ram[index] = b""

    def command(self, cmd: int, data: Optional[bytearray] = None) -> None:
        """Record LUT loads and refreshes; finish the refresh when polled."""
        if cmd == 0x20:
            assert data is not None and len(data) == 42
            self.events.append("lut")
        elif cmd == 0x12:
            self.events.append("refresh")
        elif cmd == 0x71:
            self._busy.value = True


@pytest.fixture(name="epd")
def _epd() -> FakeEPD:
    return FakeEPD()


@pytest.fixture(name="panel")
def _panel(epd: FakeEPD) -> Any:
    """A driver object connected to the fake controller, skipping hardware setup."""
    panel = driver._UC8179.__new__(driver._UC8179)
    panel._epd = epd
    panel._last_buf = None
    panel._powered = False
    panel._lut_mode = None
    panel._spi_baudrate = 8_000_000
    return panel


def test_mock_mode_is_active_in_tests() -> None:
    assert driver.is_mock()
    assert (driver.width(), driver.height()) == (480, 800)


def test_full_refresh_drives_every_pixel(panel: Any, epd: FakeEPD) -> None:
    panel.display_packed(WHITE, mode="full")
    assert (epd.ram[0], epd.ram[1]) == (WHITE, BLACK)
    assert epd.events == ["up", "refresh"]
    panel.display_packed(WHITE, mode="full")
    assert epd.events[2:] == ["down", "up", "refresh"]


def test_fast_refresh_compares_with_previous_frame(panel: Any, epd: FakeEPD) -> None:
    panel.display_packed(WHITE, mode="fast")
    assert epd.ram[1] == BLACK  # no previous frame yet: drive everything
    panel.display_packed(BLACK, mode="partial")
    assert (epd.ram[0], epd.ram[1]) == (BLACK, WHITE)
    assert epd.events == ["up", "lut", "refresh", "refresh"]  # stays powered, LUT stays loaded


def test_display_packs_landscape_images(panel: Any, epd: FakeEPD) -> None:
    assert (panel.width, panel.height) == (800, 480)
    panel.display(Image.new("RGB", (800, 480)), mode="full")
    assert epd.ram[0] == BLACK


def test_power_down_is_idempotent_and_resets_lut(panel: Any, epd: FakeEPD) -> None:
    panel.display_packed(WHITE, mode="fast")
    panel.power_down_if_idle()
    panel.close()
    assert epd.events.count("down") == 1
    panel.display_packed(WHITE, mode="fast")
    assert epd.events[-3:] == ["up", "lut", "refresh"]


def test_forget_state_forces_a_complete_refresh(panel: Any, epd: FakeEPD) -> None:
    panel.display_packed(WHITE, mode="fast")
    panel.forget_state()
    panel.display_packed(WHITE, mode="fast")
    assert epd.ram[1] == BLACK
    assert epd.events[-3:] == ["up", "lut", "refresh"]


def test_pack_rotates_and_thresholds() -> None:
    img = Image.new("RGB", (480, 800), (179, 179, 179))
    assert driver.pack_image(img) == BLACK
    img.paste((180, 180, 180), (0, 0, 480, 800))
    assert driver.pack_image(img) == WHITE
    img.paste((0, 0, 0), (0, 0, 10, 10))
    restored = driver._unpack_to_portrait(driver.pack_image(img))
    assert restored.size == (480, 800)
    assert restored.getpixel((5, 5)) == 0 and restored.getpixel((470, 790)) == 255


def test_prepare_image() -> None:
    assert driver._prepare_image(Image.new("RGB", (480, 800))).size == (800, 480)
    assert driver._prepare_image(Image.new("L", (240, 400))).size == (800, 480)


# ── display thread ───────────────────────────────────────────────────────────

class FakePanel:
    """A panel that records frames and fails if two threads use it at once."""

    def __init__(self) -> None:
        self.log: list[Any] = []
        self.gate = threading.Event()
        self.gate.set()
        self.fail = False
        self._lock = threading.Lock()

    def display_packed(self, _frame: Any, *, mode: Optional[str] = None) -> None:
        """Record a refresh, waiting for the gate."""
        # pylint: disable-next=consider-using-with
        assert self._lock.acquire(blocking=False), "two threads drove the panel at once"
        try:
            self.log.append(mode)
            self.gate.wait(5)
            if self.fail:
                raise OSError("SPI error")
        finally:
            self._lock.release()

    display = display_packed

    def power_down_if_idle(self) -> None:
        """Record a power-down."""
        self.log.append("off")

    def forget_state(self) -> None:
        """Record a reset after an error."""
        self.log.append("forgot")


@pytest.fixture(name="live")
def _live(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakePanel]:
    """Run a display worker thread against a fake panel."""
    panel = FakePanel()
    monkeypatch.setattr(driver, "_MOCK", False)
    monkeypatch.setattr(driver, "_display", panel)
    monkeypatch.setattr(driver, "_show_queue", queue.Queue(maxsize=1))
    monkeypatch.setattr(config, "DISPLAY_IDLE_POWERDOWN", 60)
    threading.Thread(target=driver._show_worker, daemon=True).start()
    yield panel


def _wait_for(panel: FakePanel, *expected: Any) -> None:
    deadline = time.monotonic() + 5
    while panel.log != list(expected) and time.monotonic() < deadline:
        time.sleep(0.005)
    assert panel.log == list(expected)


def test_show_waits_its_turn_and_powers_down(live: FakePanel) -> None:
    live.gate.clear()
    driver.async_show(WHITE, mode="first")
    _wait_for(live, "first")
    driver.async_show(WHITE, mode="stale")
    shower = threading.Thread(target=driver.show, args=(Image.new("RGB", (480, 800)),),
                              kwargs={"mode": "final"})
    shower.start()
    time.sleep(0.05)
    assert live.log == ["first"]  # still waiting for the refresh in progress
    live.gate.set()
    shower.join(5)
    assert live.log == ["first", "final", "off"]


def test_worker_survives_a_failed_refresh(live: FakePanel) -> None:
    live.fail = True
    driver.show(Image.new("RGB", (480, 800)), mode="bad")  # returns despite the error
    live.fail = False
    driver.async_show(WHITE, mode="good")
    _wait_for(live, "bad", "forgot", "good")


def test_show_gives_up_on_a_stuck_panel(live: FakePanel, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver, "_SHOW_TIMEOUT", 0.05)
    live.gate.clear()
    driver.show(Image.new("RGB", (480, 800)), mode="stuck")
    assert live.log == ["stuck"]
    live.gate.set()


def test_worker_powers_down_when_idle(live: FakePanel, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "DISPLAY_IDLE_POWERDOWN", 0.05)
    monkeypatch.setattr(driver, "_show_queue", queue.Queue(maxsize=1))
    threading.Thread(target=driver._show_worker, daemon=True).start()
    time.sleep(0.2)
    assert "off" in live.log


def test_mock_show_and_clear(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "screen.png"
    driver.show(Image.new("RGB", (480, 800)), mock_path=str(target))
    assert Image.open(target).size == (480, 800)
    shown: list[Image.Image] = []
    monkeypatch.setattr(driver, "show", shown.append)
    driver.clear()
    assert shown[0].getpixel((0, 0)) == (255, 255, 255)


def test_mock_worker_saves_packed_frames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver, "_MOCK_PATH", str(tmp_path / "s.png"))
    driver._draw_frame(driver.pack_image(Image.new("RGB", (480, 800))), None, False)
    assert Image.open(tmp_path / "s.png").size == (480, 800)
