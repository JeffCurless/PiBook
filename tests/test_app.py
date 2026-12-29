"""Tests for the application state machine and startup."""

import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional
from unittest.mock import MagicMock

import pytest
from PIL import Image

import config
import main
from display import renderer, uc8179_driver
from storage import library_db, page_cache
from transfer import network_test, web_server, wifi_manager
from ui import app as app_module
from ui.app import App, State, _PageKey

# pylint: disable=missing-function-docstring,protected-access


class Harness:
    """An App plus everything it sent to the display."""

    def __init__(self) -> None:
        self.app = App()
        self.modes: list[Optional[str]] = []

    def state(self) -> State:
        """The app's current screen."""
        return self.app._state

    def press(self, buttons: str) -> None:
        """Press buttons in order: p(rev), n(ext), s(elect), b(ack)."""
        for button in buttons:
            {"p": self.app.on_prev, "n": self.app.on_next,
             "s": self.app.on_select, "b": self.app.on_back}[button]()

    def open_settings_item(self, title: str) -> None:
        """From the home screen, move to a settings item without selecting it."""
        self.press("b")
        titles = [item["title"] for item in self.app._get_settings_items()]
        self.press("n" * next(i for i, t in enumerate(titles) if t.startswith(title)))


@pytest.fixture(name="ui")
def _ui(books: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    """A started app with two books: one of many pages, one short."""
    (books / "long.txt").write_text(
        "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(60)), encoding="utf-8")
    (books / "short.txt").write_text("Tiny", encoding="utf-8")
    harness = Harness()
    monkeypatch.setattr(uc8179_driver, "async_show", lambda img, mode=None: harness.modes.append(mode))
    monkeypatch.setattr(uc8179_driver, "show", lambda img, **kw: harness.modes.append("sync"))
    monkeypatch.setattr(harness.app, "_start_prerender", lambda: None)
    harness.app.start()
    return harness


@pytest.fixture(name="commands")
def _commands(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Record OS commands instead of running them."""
    run = MagicMock()
    monkeypatch.setattr(subprocess, "run", run)
    return run


# ── navigation ───────────────────────────────────────────────────────────────

def test_navigation(ui: Harness) -> None:
    assert ui.state() == State.HOME
    ui.press("n")  # nothing read yet
    assert ui.state() == State.HOME
    ui.press("s")
    assert ui.state() == State.LIBRARY
    ui.press("ppnnn")
    assert ui.app._lib_cursor == 1
    ui.press("ps")
    assert ui.state() == State.READER
    ui.press("bbb")
    assert ui.state() == State.SETTINGS
    ui.press("b")
    assert ui.state() == State.HOME


def test_reading_position_is_saved(ui: Harness) -> None:
    ui.press("ss" + "p" + "nnnp")
    assert ui.app._page_index == 2
    assert ui.modes[-1] == "fast"
    ui.press("bb" + "n")  # library, home, resume
    assert (ui.state(), ui.app._page_index) == (State.READER, 2)
    ui.press("n" * 500)
    assert ui.app._page_index == ui.app._total_pages - 1


def test_empty_library(ui: Harness) -> None:
    for row in library_db.list_books():
        library_db.delete_book(row["id"])
    ui.press("sns")
    assert ui.state() == State.LIBRARY


def test_book_that_cannot_be_opened(ui: Harness, books: Path) -> None:
    (books / "bad.epub").write_bytes(b"junk")
    library_db.scan_books()
    ui.press("ss")
    assert ui.state() == State.LIBRARY
    assert ui.app._books[0]["author"] == "This file cannot be opened"
    assert ui.modes[-1] == "partial"
    ui.app._open_book(12345)
    assert ui.state() == State.LIBRARY


def test_protected_book_says_why(ui: Harness, books: Path, mobi_header: Callable[[int], bytes]) -> None:
    (books / "a.azw").write_bytes(mobi_header(2))
    library_db.scan_books()
    ui.press("ss")
    assert ui.state() == State.LIBRARY
    assert "DRM" in ui.app._books[0]["author"]


def test_resuming_a_broken_book_stays_home(ui: Harness, books: Path) -> None:
    (books / "bad.epub").write_bytes(b"junk")
    library_db.scan_books()
    bad = next(row["id"] for row in library_db.list_books() if row["title"] == "bad")
    library_db.save_reading_state(bad, 0)
    ui.press("n")
    assert ui.state() == State.HOME


def test_font_change_in_reader(ui: Harness) -> None:
    config.set("reader", "font_size", 28)
    ui.app._font_size = 28
    ui.press("ss" + "n" * 500)
    last_page = ui.app._page_index
    ui.press("s")  # 28 wraps around to 16, so there are fewer pages
    assert ui.app._font_size == config.get("reader", "font_size") == 16
    assert ui.app._page_index == ui.app._total_pages - 1 < last_page


def test_repaginate_survives_missing_file(ui: Harness, books: Path) -> None:
    ui.press("ss")
    (books / "long.txt").unlink()
    page_cache.clear_all()
    ui.press("s")
    assert ui.app._reader is None
    ui.press("b")
    assert ui.state() == State.LIBRARY


def test_visible_items_window(ui: Harness) -> None:
    items = [{"title": str(i)} for i in range(20)]
    for cursor in range(20):
        view = ui.app._visible_items(items, cursor)
        assert len(view["items"]) == 8
        assert view["items"][view["selected"]]["title"] == str(cursor)


# ── settings ─────────────────────────────────────────────────────────────────

def test_settings_cursor_stays_in_menu(ui: Harness) -> None:
    ui.press("b" + "p" + "n" * 20)
    assert ui.app._settings_cursor == len(ui.app._get_settings_items()) - 1


def test_font_preview(ui: Harness) -> None:
    ui.open_settings_item("Font")
    ui.press("s")
    assert ui.state() == State.FONT_PREVIEW
    ui.press("n" * 10 + "p" + "s" + "b")
    assert ui.state() == State.SETTINGS
    assert (ui.app._font_size, ui.app._font_family) == (24, "sans")
    assert config._load_prefs() == {"reader": {"font_size": 24, "font_family": "sans"}}
    ui.press("s" + "p" * 10)
    assert ui.app._preview_font_size == 16


def test_rescan(ui: Harness, books: Path) -> None:
    (books / "new.txt").write_text("new", encoding="utf-8")
    ui.open_settings_item("Rescan")
    ui.press("s")
    assert len(library_db.list_books()) == 3


@pytest.mark.parametrize("available, status, hotspot_ok, mode", [
    (False, {}, False, "no_nmcli"),
    (True, {"connected": True, "ip": "10.0.0.2", "ssid": "Home", "hotspot": False}, False, "online"),
    (True, {"connected": True, "ip": "127.0.0.1", "ssid": "Home", "hotspot": False}, True, "hotspot"),
    (True, {"connected": False, "ip": "", "ssid": "", "hotspot": False}, False, "no_nmcli"),
])
def test_wifi_setup(ui: Harness, monkeypatch: pytest.MonkeyPatch,  # pylint: disable=too-many-arguments
                    available: bool, status: dict[str, Any], hotspot_ok: bool, mode: str) -> None:
    stopped = threading.Event()
    monkeypatch.setattr(wifi_manager, "is_available", lambda: available)
    monkeypatch.setattr(wifi_manager, "get_status", lambda: status)
    monkeypatch.setattr(wifi_manager, "start_hotspot", lambda: hotspot_ok)
    monkeypatch.setattr(wifi_manager, "stop_hotspot", stopped.set)
    ui.open_settings_item("WiFi")
    ui.press("s")
    assert (ui.state(), ui.app._wifi_mode) == (State.WIFI_SETUP, mode)
    ui.press("s")
    assert ui.state() == State.SETTINGS
    assert stopped.wait(2 if mode == "hotspot" else 0) == (mode == "hotspot")


def test_wifi_connected_updates_screen(ui: Harness) -> None:
    ui.app._state = State.WIFI_SETUP
    ui.app.on_wifi_connected("10.1.1.1")
    assert (ui.app._wifi_mode, ui.app._web_ip) == ("online", "10.1.1.1")
    assert ui.app._get_settings_items()[1]["title"] == "WiFi: 10.1.1.1"


def test_network_test(ui: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    results = [{"title": "DHCP server: x", "subtitle": "OK"}]

    def run() -> list[dict[str, str]]:
        release.wait(5)
        return results

    monkeypatch.setattr(network_test, "run", run)
    ui.open_settings_item("Ping")
    ui.press("ss")  # the second press is ignored while the test runs
    assert (ui.state(), ui.app._network_run, ui.app._network_results) == (State.NETWORK_TEST, 1, None)
    release.set()
    deadline = time.monotonic() + 5
    while ui.app._network_results is None and time.monotonic() < deadline:
        time.sleep(0.005)
    assert ui.app._network_results == results
    ui.press("s")
    assert ui.app._network_run == 2
    ui.press("b")
    assert ui.state() == State.SETTINGS


# ── reboot and shutdown ──────────────────────────────────────────────────────

def test_reboot_needs_two_presses(ui: Harness, commands: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uc8179_driver, "is_mock", lambda: False)
    ui.open_settings_item("Reboot")
    ui.press("s" + "n" + "s" + "pn" + "s")  # NEXT and PREV each cancel
    commands.assert_not_called()
    ui.press("bb" + "nnnn" + "s")           # and so does leaving Settings
    commands.assert_not_called()
    ui.press("s")
    commands.assert_called_once_with(["sudo", "shutdown", "-r", "now"], check=False)
    assert ui.modes[-1] == "sync"           # the startup screen was painted first


def test_power_hold_shuts_down_and_saves(ui: Harness, commands: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uc8179_driver, "is_mock", lambda: False)
    ui.press("ssnn")
    book_id = ui.app._current_book_id
    assert book_id is not None
    ui.app.on_power_long()
    commands.assert_called_once_with(["sudo", "shutdown", "-h", "now"], check=False)
    assert library_db.get_reading_state(book_id)["page_index"] == 2


def test_mock_mode_never_touches_the_machine(ui: Harness, commands: MagicMock) -> None:
    ui.app.on_power_long()
    ui.app._shutdown(reboot=True)
    commands.assert_not_called()


def test_database_error_does_not_block_shutdown(ui: Harness, commands: MagicMock,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uc8179_driver, "is_mock", lambda: False)
    ui.press("ss")
    monkeypatch.setattr(library_db, "save_reading_state", MagicMock(side_effect=sqlite3.OperationalError("full")))
    ui.app.on_power_long()
    commands.assert_called_once()


# ── sleep ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("button", "pnsb")
def test_any_button_wakes_without_acting(ui: Harness, button: str) -> None:
    ui.press("ssn")
    ui.app._sleep()
    assert ui.state() == State.SLEEP
    ui.press(button)
    assert (ui.state(), ui.app._page_index) == (State.READER, 1)


def test_sleep_only_when_idle_and_only_once(ui: Harness) -> None:
    ui.app._sleep_if_idle()
    assert ui.state() == State.HOME
    ui.app._last_activity -= ui.app._sleep_timeout
    ui.app._sleep_if_idle()
    ui.app._sleep_if_idle()
    assert ui.state() == State.SLEEP
    ui.press("n")
    assert ui.state() == State.HOME


def test_sleep_can_be_disabled(ui: Harness) -> None:
    ui.app._sleep_timeout = 0
    ui.app.run_sleep_watchdog()  # returns instead of looping


# ── library changes from the web page ────────────────────────────────────────

def test_open_book_deleted(ui: Harness) -> None:
    ui.press("ss")
    ui.app.on_library_changed()
    assert ui.state() == State.READER
    assert ui.app._current_book_id is not None
    library_db.delete_book(ui.app._current_book_id)
    ui.app.on_library_changed()
    assert ui.state() == State.LIBRARY
    assert len(ui.app._books) == 1
    ui.app.on_library_changed()


def test_open_book_deleted_while_asleep(ui: Harness) -> None:
    ui.press("ss")
    assert ui.app._current_book_id is not None
    ui.app._sleep()
    library_db.delete_book(ui.app._current_book_id)
    ui.app.on_library_changed()
    assert ui.state() == State.SLEEP
    ui.press("n")
    assert ui.state() == State.LIBRARY


# ── rendering ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("state", list(State))
def test_every_state_renders(ui: Harness, state: State) -> None:
    ui.press("ss")
    ui.app._state = state
    frame = ui.app._render_current_state()
    if state == State.SLEEP:
        assert frame is None  # drawn by _sleep() itself
    elif state == State.READER:
        assert isinstance(frame, bytes) and len(frame) == 48_000
    else:
        assert isinstance(frame, Image.Image) and frame.size == (480, 800)


def test_reader_page_comes_from_cache(ui: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    ui.press("ss")
    first = ui.app._render_current_state()
    monkeypatch.setattr(renderer, "render_text_page", MagicMock(side_effect=AssertionError))
    assert ui.app._render_current_state() is first
    page_cache._mem.clear()
    assert ui.app._render_current_state() == first  # rebuilt from the PNG on disk


def test_image_page_renders() -> None:
    img = app_module._render_page(_PageKey(1, 0, 20, "serif"), Image.new("RGB", (50, 50)), 1, "Comic")
    assert img.size == (480, 800)


def test_prerender(ui: Harness) -> None:
    ui.press("ss")
    assert ui.app._current_book_id is not None
    key = _PageKey(ui.app._current_book_id, 1, ui.app._font_size, ui.app._font_family)
    stale = key._replace(font_size=key.font_size + 2)  # the font changed after this was requested
    ui.app._prerender_page(stale, 10)
    assert page_cache.get_packed(*stale) is None
    ui.app._prerender_page(key, 10)
    packed = page_cache.get_packed(*key)
    ui.press("n")
    assert packed is not None and ui.app._render_current_state() is packed


def test_prerender_thread_fills_neighbors(ui: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    ui.press("ssnn")
    done: list[int] = []
    monkeypatch.setattr(ui.app, "_prerender_page", lambda key, total: done.append(key.page_index))
    App._start_prerender(ui.app)
    deadline = time.monotonic() + 5
    while len(done) < 2 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert done == [3, 1]


def test_render_errors_do_not_break_buttons(ui: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(renderer, "render_list_screen", MagicMock(side_effect=ValueError))
    ui.press("s")
    assert ui.state() == State.LIBRARY


# ── startup ──────────────────────────────────────────────────────────────────

def test_main_wires_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    # pylint: disable=unnecessary-lambda,unbalanced-tuple-unpacking
    started: list[Any] = []
    monkeypatch.setattr(web_server.WebServer, "start", lambda self: "10.0.0.7")
    monkeypatch.setattr("input.buttons.ButtonHandler.start", lambda self: started.append(self))
    monkeypatch.setattr(App, "run_sleep_watchdog", lambda self: None)
    monkeypatch.setattr(App, "start", lambda self: started.append(self))
    monkeypatch.setattr(threading.Event, "wait", MagicMock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    main.main()
    handler, app = started
    assert app._web_ip == "10.0.0.7"
    assert handler.on_next == app.on_next and handler.on_power_long == app.on_power_long
