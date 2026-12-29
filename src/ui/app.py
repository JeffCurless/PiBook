"""PiBook application — main state machine.

States:
  HOME → LIBRARY → READER
  HOME → SETTINGS → FONT_PREVIEW
  HOME → SETTINGS → WIFI_SETUP
  HOME → SETTINGS → NETWORK_TEST
  READER → LIBRARY (back)
  Any → SLEEP (watchdog if sleep_timeout > 0)
  SLEEP → prev state (any non-POWER button press)
  Any → SHUTDOWN (power)
  SETTINGS → REBOOT (SELECT twice)
"""

import logging
import sqlite3
import subprocess
import threading
import time
from enum import Enum, auto
from typing import Any, NamedTuple, Optional, Union

from PIL import Image

import config
from display import renderer, uc8179_driver
from formats import get_reader
from formats.base import BookMeta, BookReader
from formats.drm import ProtectedBookError
from storage import library_db, page_cache
from transfer import network_test, wifi_manager

log = logging.getLogger(__name__)


class State(Enum):
    """Every screen the app can be showing."""

    HOME = auto()
    LIBRARY = auto()
    READER = auto()
    SETTINGS = auto()
    FONT_PREVIEW = auto()
    WIFI_SETUP = auto()
    NETWORK_TEST = auto()
    SLEEP = auto()


class _PageKey(NamedTuple):
    """Identifies one rendered page: the arguments of every page_cache lookup."""

    book_id: int
    page_index: int
    font_size: int
    font_family: str


def _render_page(key: _PageKey, content: Union[list[str], Image.Image], total_pages: int,
                 title: str) -> Image.Image:
    """Render a book page (text or image) and store it in the disk cache."""
    if isinstance(content, Image.Image):
        img = renderer.render_image_page(content, key.page_index + 1, total_pages, title)
    else:
        img = renderer.render_text_page(content, key.page_index + 1, total_pages, title,
                                        font_size=key.font_size, font_family=key.font_family)
    page_cache.put(*key, img)
    return img


def _pack_page(key: _PageKey, img: Image.Image) -> bytes:
    """Convert a page to its display buffer and store that in the memory cache."""
    packed = uc8179_driver.pack_image(img)
    page_cache.put_packed(*key, packed)
    return packed


class App:  # pylint: disable=too-many-instance-attributes
    """Main PiBook application state machine."""

    def __init__(self) -> None:
        """Initialize all state machine fields to HOME-screen defaults.

        Does not scan the library or draw anything; call start() to do that.
        """
        self._state = State.HOME
        self._prev_state = State.HOME
        self._lock = threading.Lock()

        # Library state
        self._books: list[dict[str, Any]] = []
        self._lib_cursor = 0          # selected book index

        # Reader state
        self._current_book_id: Optional[int] = None
        self._reader: Optional[BookReader] = None
        self._meta: Optional[BookMeta] = None
        self._page_index = 0
        self._total_pages = 0

        # Settings state
        self._settings_cursor = 0
        self._reboot_armed = False    # True after the first SELECT on Reboot
        self._font_size: int = config.get("reader", "font_size", 20)
        self._font_family: str = config.get("reader", "font_family", "serif")

        # Font preview state (independent of applied settings until confirmed)
        self._preview_font_size: int = self._font_size
        self._preview_font_family: str = self._font_family

        # WiFi setup state
        self._wifi_mode: str = "online"   # "online" | "hotspot" | "no_nmcli"
        self._wifi_ssid: str = ""
        self._wifi_ip: str = ""
        self._wifi_password: str = ""

        # Network test state
        self._network_results: Optional[list[dict[str, str]]] = None   # None while the test is running
        self._network_run = 0         # identifies the latest test; older ones are ignored

        # Transfer
        self._web_ip = ""

        # Activity timer for auto-sleep
        self._last_activity = time.monotonic()
        self._sleep_timeout: int = config.get("power", "sleep_timeout", 300)

    # ------------------------------------------------------------------ boot

    def start(self) -> None:
        """Initialize DB, scan library, and show the home screen."""
        library_db.init()
        library_db.scan_books()
        self._refresh_display()

    # ------------------------------------------------------------------ button callbacks (thread-safe)

    def on_prev(self) -> None:
        """PREV button: wake if sleeping, otherwise run _handle_prev()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_prev()

    def on_next(self) -> None:
        """NEXT button: wake if sleeping, otherwise run _handle_next()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_next()

    def on_select(self) -> None:
        """SELECT button: wake if sleeping, otherwise run _handle_select()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_select()

    def on_back(self) -> None:
        """BACK button: wake if sleeping, otherwise run _handle_back()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_back()

    def on_power_long(self) -> None:
        """Handle POWER hold (≥ hold_time): initiate an immediate system shutdown.

        There is no short-press action on POWER — a physical EN/GND switch now
        cuts power after the orderly shutdown completes, so a manual sleep
        trigger isn't needed. (The auto-sleep watchdog still uses _sleep()/_wake()
        after inactivity; any of the other four buttons wakes the device.)
        """
        with self._lock:
            self._shutdown()

    # ------------------------------------------------------------------ state handlers

    def _handle_prev(self) -> None:
        """PREV action: move the list cursor up, turn back a page, or shrink the font preview."""
        if self._state == State.LIBRARY:
            if self._lib_cursor > 0:
                self._lib_cursor -= 1
                self._refresh_display(refresh_mode="partial")

        elif self._state == State.READER:
            if self._page_index > 0:
                self._page_index -= 1
                self._refresh_display(refresh_mode="fast")

        elif self._state == State.SETTINGS:
            self._move_settings_cursor(-1)

        elif self._state == State.FONT_PREVIEW:
            self._step_preview_size(-1)

    def _handle_next(self) -> None:
        """NEXT action: resume last book (HOME), advance list/page, or enlarge the font preview."""
        if self._state == State.HOME:
            last = library_db.get_last_read_book()
            if last:
                self._open_book(last["id"])
            return

        if self._state == State.LIBRARY:
            if self._lib_cursor < len(self._books) - 1:
                self._lib_cursor += 1
                self._refresh_display(refresh_mode="partial")

        elif self._state == State.READER:
            if self._page_index < self._total_pages - 1:
                self._page_index += 1
                self._refresh_display(refresh_mode="fast")

        elif self._state == State.SETTINGS:
            self._move_settings_cursor(1)

        elif self._state == State.FONT_PREVIEW:
            self._step_preview_size(1)

    def _handle_select(self) -> None:
        """SELECT action: open library or book, cycle fonts, or run the current screen's action."""
        if self._state == State.HOME:
            self._goto_library()

        elif self._state == State.LIBRARY:
            if self._books:
                self._open_book(self._books[self._lib_cursor]["id"])

        elif self._state == State.READER:
            self._show_reader_menu()

        elif self._state == State.SETTINGS:
            self._settings_action(self._settings_cursor)

        elif self._state == State.FONT_PREVIEW:
            self._preview_font_family = "sans" if self._preview_font_family == "serif" else "serif"
            self._refresh_display()

        elif self._state == State.WIFI_SETUP:
            self._exit_wifi_setup()

        elif self._state == State.NETWORK_TEST:
            if self._network_results is not None:
                self._start_network_test()

    def _handle_back(self) -> None:
        """BACK action: open settings (HOME), or leave the current screen."""
        if self._state == State.HOME:
            self._goto_settings()
        elif self._state == State.LIBRARY:
            self._goto_home()
        elif self._state == State.READER:
            self._close_book()
        elif self._state == State.SETTINGS:
            self._goto_home()
        elif self._state == State.FONT_PREVIEW:
            self._apply_font_preview()

        elif self._state == State.WIFI_SETUP:
            self._exit_wifi_setup()

        elif self._state == State.NETWORK_TEST:
            self._goto_settings()

    # ------------------------------------------------------------------ transitions

    def _goto_home(self) -> None:
        """Transition to HOME state and refresh the display."""
        self._state = State.HOME
        self._refresh_display()

    def _goto_library(self) -> None:
        """Show the library with a freshly loaded book list."""
        self._load_library()
        self._state = State.LIBRARY
        self._refresh_display()

    def _load_library(self) -> None:
        """Reload the book list from the DB and move the cursor to the top."""
        self._books = [dict(row) for row in library_db.list_books()]
        self._lib_cursor = 0

    def _goto_settings(self) -> None:
        """Reset the settings cursor, transition to SETTINGS, and refresh the display."""
        self._settings_cursor = 0
        self._reboot_armed = False
        self._state = State.SETTINGS
        self._refresh_display()

    def _move_settings_cursor(self, delta: int) -> None:
        """Move the settings cursor within the menu, cancelling any pending reboot confirmation."""
        last = len(self._get_settings_items()) - 1
        cursor = max(0, min(self._settings_cursor + delta, last))
        if cursor != self._settings_cursor or self._reboot_armed:
            self._settings_cursor = cursor
            self._reboot_armed = False
            self._refresh_display(refresh_mode="partial")

    def _step_preview_size(self, delta: int) -> None:
        """Change the previewed font size to the next larger or smaller one, if there is one."""
        sizes = renderer.FONT_SIZES
        current = self._preview_font_size
        idx = (sizes.index(current) if current in sizes else 2) + delta
        if 0 <= idx < len(sizes):
            self._preview_font_size = sizes[idx]
            self._refresh_display(refresh_mode="fast")

    def _goto_font_preview(self) -> None:
        """Enter font preview screen, initialised with the currently applied settings."""
        self._preview_font_size = self._font_size
        self._preview_font_family = self._font_family
        self._state = State.FONT_PREVIEW
        self._refresh_display()

    def _apply_font_preview(self) -> None:
        """Apply previewed font settings (repaginate if changed) and return to Settings."""
        changed = (self._preview_font_size != self._font_size or
                   self._preview_font_family != self._font_family)
        if changed:
            self._font_size = self._preview_font_size
            self._font_family = self._preview_font_family
            config.set("reader", "font_size", self._font_size, persist=True)
            config.set("reader", "font_family", self._font_family, persist=True)
            page_cache.clear_all()
            self._repaginate_current_book()
        self._goto_settings()

    def _goto_wifi_setup(self) -> None:
        """Enter WiFi setup screen; starts hotspot if not reachable on the network.

        "Connected" means NM has an active association AND the device has a
        routable IP (not loopback).  If either is missing we start hotspot mode
        so the user can reach the web setup page from their phone.
        """
        if not wifi_manager.is_available():
            self._wifi_mode = "no_nmcli"
            self._wifi_ssid = ""
            self._wifi_ip = ""
            self._wifi_password = ""
        else:
            status = wifi_manager.get_status()
            has_real_ip = status["ip"] not in ("", "127.0.0.1")
            truly_online = status["connected"] and has_real_ip and not status["hotspot"]
            if truly_online:
                self._wifi_mode = "online"
                self._wifi_ssid = status["ssid"]
                self._wifi_ip = status["ip"]
                self._wifi_password = ""
            else:
                ok = wifi_manager.start_hotspot()
                self._wifi_mode = "hotspot" if ok else "no_nmcli"
                self._wifi_ssid = wifi_manager.HOTSPOT_SSID
                self._wifi_ip = wifi_manager.HOTSPOT_IP
                self._wifi_password = wifi_manager.HOTSPOT_PASSWORD
        self._state = State.WIFI_SETUP
        self._refresh_display()

    def _exit_wifi_setup(self) -> None:
        """Leave WiFi setup screen; tears down hotspot in background if active."""
        if self._wifi_mode == "hotspot":
            threading.Thread(target=wifi_manager.stop_hotspot,
                             daemon=True, name="hotspot-stop").start()
        self._goto_settings()

    def _start_network_test(self) -> None:
        """Show the network test screen and ping in the background; results appear when ready."""
        self._network_run += 1
        run_id = self._network_run
        self._network_results = None
        self._state = State.NETWORK_TEST
        self._refresh_display()

        def _worker() -> None:
            """Run the pings without holding the lock, then publish the results."""
            results = network_test.run()
            with self._lock:
                if run_id != self._network_run:
                    return  # a newer test has started
                self._network_results = results
                if self._state == State.NETWORK_TEST:
                    self._refresh_display(refresh_mode="fast")

        threading.Thread(target=_worker, daemon=True, name="network-test").start()

    def _open_book(self, book_id: int) -> None:
        """Open a book by ID: load+paginate at the current font, enter READER state."""
        row = library_db.get_book(book_id)
        if not row:
            return

        # Font size/family are app-wide settings (persisted to prefs.yaml whenever
        # changed via Settings or the in-reader SELECT cycle) — every book opens at
        # the current font, not whatever font happened to be active when this
        # particular book was last closed. Only the page position is per-book.
        saved = library_db.get_reading_state(book_id)

        # Close any currently open book
        self._release_reader()

        t0 = time.monotonic()
        try:
            self._reader = get_reader(row["path"])
            self._meta = self._reader.load(book_id)
        except Exception as e:  # pylint: disable=broad-exception-caught  # parsers raise anything
            log.error("Failed to open book id=%d: %s", book_id, e)
            # load() may have opened a file/zip handle before failing — release it
            # rather than leaving it referenced (and open) until the next book opens.
            self._release_reader()
            self._show_open_error(book_id, str(e) if isinstance(e, ProtectedBookError)
                                  else "This file cannot be opened")
            return

        self._current_book_id = book_id
        self._total_pages = self._reader.page_count()
        self._page_index = min(saved["page_index"], max(0, self._total_pages - 1))
        log.info("Book opened in %.1fs: %s (%d pages, font=%dpt %s)",
                 time.monotonic() - t0,
                 self._meta.title, self._total_pages,
                 self._font_size, self._font_family)
        self._state = State.READER
        self._refresh_display()

    def _show_open_error(self, book_id: int, message: str) -> None:
        """Show why a book did not open, in place of its author, until the library is reloaded."""
        if self._state != State.LIBRARY:
            return
        for book in self._books:
            if book["id"] == book_id:
                book["author"] = message
        self._refresh_display(refresh_mode="partial")

    def _close_book(self) -> None:
        """Save reading state, close the reader, and return to the LIBRARY screen."""
        self._save_position()
        self._release_reader()
        self._goto_library()

    def _save_position(self) -> None:
        """Save the open book's page and font. A database error is logged, not raised.

        Losing a position must never keep the reader from closing, sleeping, or shutting down.
        """
        if self._reader is None or self._current_book_id is None:
            return
        try:
            library_db.save_reading_state(
                self._current_book_id, self._page_index, self._font_size, self._font_family)
        except sqlite3.Error as e:
            log.error("Could not save position in book id=%d: %s", self._current_book_id, e)

    def _release_reader(self) -> None:
        """Close the open reader, if any, releasing its file handles."""
        if self._reader:
            self._reader.close()
            self._reader = None

    def _sleep(self) -> None:
        """Transition to SLEEP state and asynchronously push the sleep image to the display.

        Saves the previous state in _prev_state so _wake() can restore it.
        Reading position is persisted here — page turns no longer write to
        SQLite ([024]); sleep, close, repaginate, and shutdown are the
        durability points.
        """
        self._save_position()
        self._prev_state = self._state
        self._state = State.SLEEP
        log.info("Entering sleep")
        uc8179_driver.async_show(renderer.render_sleep_screen())

    def _wake(self) -> None:
        """Restore the state saved by _sleep() and refresh the display."""
        self._state = self._prev_state
        log.info("Waking from sleep")
        self._refresh_display()

    def _wake_if_sleeping(self) -> bool:
        """Wake if currently sleeping. Returns True if the caller should skip its normal action."""
        if self._state == State.SLEEP:
            self._wake()
            return True
        return False

    def _shutdown(self, reboot: bool = False) -> None:
        """Save reading state, close the reader, paint the startup screen, then invoke an orderly OS
        shutdown (or restart, if reboot is True).

        Renders the same image `_render_current_state()` would show for HOME so the
        panel already displays the startup screen while powered off — no separate
        "poweroff" image, and no extra refresh needed on next boot. Battery power
        itself is cut manually via the PowerBoost 1000C's EN-GND switch (see
        docs/hardware_wiring.md); nothing here drives that pin.

        The actual `sudo shutdown` only runs if `uc8179_driver` detected a real
        UC8179 panel at startup — otherwise this is a dev/mock run (possibly on a
        machine that is itself some other Raspberry Pi, not the reader hardware) and
        the OS-level shutdown is skipped so it doesn't power off or restart the wrong machine.
        """
        log.info("Rebooting..." if reboot else "Shutting down...")
        command = ["sudo", "shutdown", "-r" if reboot else "-h", "now"]
        self._save_position()
        self._release_reader()
        last = library_db.get_last_read_book()
        img = renderer.render_home_screen(
            recent_title=last["title"] if last else "",
            web_ip=self._web_ip,
            version=config.VERSION,
        )
        uc8179_driver.show(img)
        if uc8179_driver.is_mock():
            log.warning("No eInk panel detected (mock display) — skipping '%s' "
                        "so this machine isn't powered off or restarted for real.", " ".join(command))
        else:
            subprocess.run(command, check=False)

    def _confirm_reboot(self) -> None:
        """Reboot on the second consecutive SELECT; the first only asks for confirmation."""
        if not self._reboot_armed:
            self._reboot_armed = True
            self._refresh_display(refresh_mode="partial")
            return
        self._reboot_armed = False
        self._state = State.HOME   # matches the screen _shutdown() paints
        self._shutdown(reboot=True)

    def _show_reader_menu(self) -> None:
        """Cycle font sizes (SELECT in reader) and re-paginate the current book."""
        sizes = renderer.FONT_SIZES
        idx = sizes.index(self._font_size) if self._font_size in sizes else 2
        self._font_size = sizes[(idx + 1) % len(sizes)]
        config.set("reader", "font_size", self._font_size, persist=True)
        page_cache.clear_all()
        self._repaginate_current_book()
        self._refresh_display()

    def _settings_action(self, cursor: int) -> None:
        """Invoke the action callback for the settings menu item at the given cursor position."""
        settings = self._get_settings_items()
        if cursor < len(settings):
            action = settings[cursor].get("action")
            if action:
                action()

    def _get_settings_items(self) -> list[dict[str, Any]]:
        """Return the settings menu items: current labels plus an action callback for each."""
        def rescan() -> None:
            """Rescan the books directory for new or changed files and refresh the screen."""
            library_db.scan_books()
            self._refresh_display()

        ip = self._web_ip if self._web_ip not in ("", "127.0.0.1") else "Not connected"
        return [
            {"title": f"Font: {self._font_size}pt \u2022 {self._font_family.title()}",
             "subtitle": "SELECT to preview/change",
             "action": self._goto_font_preview},
            {"title": f"WiFi: {ip}",
             "subtitle": "SELECT to configure",
             "action": self._goto_wifi_setup},
            {"title": "Rescan Library",
             "subtitle": "Find new books",
             "action": rescan},
            {"title": "Ping Test",
             "subtitle": "Check the DHCP server and internet connection",
             "action": self._start_network_test},
            {"title": "Reboot",
             "subtitle": "Press SELECT again to confirm" if self._reboot_armed else "Restart the device",
             "action": self._confirm_reboot},
        ]

    def _repaginate_current_book(self) -> None:
        """Re-load and re-paginate the current book after a font-size change.

        Saves the current page position, re-opens the reader (which re-runs
        the paginator with the new font_size from config), then restores
        the position (clamped to the new page count).
        """
        if self._reader is None or self._current_book_id is None:
            return
        row = library_db.get_book(self._current_book_id)
        if not row:
            return
        self._save_position()
        self._release_reader()
        try:
            self._reader = get_reader(row["path"])
            self._meta = self._reader.load(self._current_book_id)
            self._total_pages = self._reader.page_count()
            self._page_index = min(self._page_index, max(0, self._total_pages - 1))
            log.info(
                "Re-paginated at font_size=%d family=%s: %d pages, restored to page %d",
                self._font_size, self._font_family, self._total_pages, self._page_index,
            )
        except Exception as e:  # pylint: disable=broad-exception-caught  # parsers raise anything
            log.error("Failed to re-paginate book: %s", e)
            self._release_reader()

    # ------------------------------------------------------------------ display

    def _refresh_display(self, *, refresh_mode: Optional[str] = None) -> None:
        """Render current state and queue it for display.

        Rendering (PIL) happens here under the lock — it's fast (milliseconds).
        Reader pages come back as packed display buffers (bytes) when cached;
        other screens as PIL Images.  The slow hardware update runs on the
        display thread so the lock is released immediately and button presses
        are never blocked.  After queuing the current page, pages N±1 are
        pre-rendered in the background so the next press is a memory hit.

        refresh_mode overrides config.DISPLAY_REFRESH_MODE for this update:
          "partial" — only changed pixels driven (cursor moves, small UI changes)
          "fast"    — full frame with short LUT waveforms (~1.1 s, for page turns)
          None      — use config default (full refresh)
        """
        try:
            t0 = time.monotonic()
            img = self._render_current_state()
            if img:
                log.debug("Frame ready in %.1fms — queuing for display (mode=%s)",
                          (time.monotonic() - t0) * 1000, refresh_mode or "config")
                uc8179_driver.async_show(img, mode=refresh_mode)
                self._start_prerender()
        except Exception as e:  # pylint: disable=broad-exception-caught  # keep buttons working
            log.error("Display refresh error: %s", e)

    def _render_current_state(  # pylint: disable=too-many-return-statements
        self,
    ) -> Union[Image.Image, bytes, None]:
        """Render the current FSM state and return a PIL Image, a packed display
        buffer (bytes, READER only), or None if no render is needed."""
        if self._state == State.HOME:
            last = library_db.get_last_read_book()
            title = last["title"] if last else ""
            return renderer.render_home_screen(
                recent_title=title,
                web_ip=self._web_ip,
                version=config.VERSION,
            )

        if self._state == State.LIBRARY:
            items = [
                {"title": b["title"], "subtitle": b["author"]}
                for b in self._books
            ]
            if not items:
                items = [{"title": "No books found", "subtitle": "Add books via WiFi"}]
            # Calculate visible window around cursor
            visible = self._visible_items(items, self._lib_cursor)
            return renderer.render_list_screen(
                visible["items"],
                visible["selected"],
                "Library",
            )

        if self._state == State.READER:
            if self._reader is None or self._current_book_id is None:
                return None
            key = _PageKey(self._current_book_id, self._page_index,
                           self._font_size, self._font_family)
            # Memory layer first: display-ready packed bytes, nothing left to do.
            packed = page_cache.get_packed(*key)
            if packed:
                return packed
            img = page_cache.get(*key)
            if img is None:
                title = self._meta.title if self._meta else ""
                img = _render_page(key, self._reader.get_page(self._page_index),
                                   self._total_pages, title)
            return _pack_page(key, img)

        if self._state == State.SETTINGS:
            items = self._get_settings_items()
            visible = self._visible_items(items, self._settings_cursor)
            return renderer.render_list_screen(
                visible["items"],
                visible["selected"],
                "Settings",
            )

        if self._state == State.FONT_PREVIEW:
            return renderer.render_font_preview(
                self._preview_font_size, self._preview_font_family
            )

        if self._state == State.WIFI_SETUP:
            return renderer.render_wifi_setup(
                mode=self._wifi_mode,
                ssid=self._wifi_ssid,
                ip=self._wifi_ip,
                password=self._wifi_password,
                web_port=config.WEB_PORT,
            )

        if self._state == State.NETWORK_TEST:
            if self._network_results is None:
                items = [{"title": "Testing...", "subtitle": "This takes a few seconds"}]
            else:
                items = self._network_results + [
                    {"title": "SELECT \u2192 test again", "subtitle": "BACK \u2192 return to Settings"}]
            return renderer.render_list_screen(items, -1, "Ping Test")   # -1: nothing highlighted

        return None

    def _start_prerender(self) -> None:
        """Pre-render pages N+1 and N−1 into the caches on a daemon thread.

        Called right after the current page is queued for display, so the
        hardware refresh window is used for rendering rather than wasted.
        Produces both the disk PNG and the packed display buffer, so the
        next NEXT or PREV press is a memory hit handing ready bytes to the
        display thread.  The lock is held only during get_page()
        (microseconds for text books), then released before the PIL work.
        """
        if self._state != State.READER or self._reader is None or self._current_book_id is None:
            return

        # Snapshot state values — no shared mutable access inside the thread
        current = _PageKey(self._current_book_id, self._page_index,
                           self._font_size, self._font_family)
        total_pages = self._total_pages

        def _worker() -> None:
            """Cache the adjacent pages while the display is busy refreshing the current one."""
            for page_index in (current.page_index + 1, current.page_index - 1):
                if not 0 <= page_index < total_pages:
                    continue
                try:
                    self._prerender_page(current._replace(page_index=page_index), total_pages)
                except Exception as e:  # pylint: disable=broad-exception-caught  # only an optimization
                    log.debug("Pre-render of page %d/%d failed: %s", page_index + 1, total_pages, e)

        threading.Thread(target=_worker, daemon=True, name="prerender").start()

    def _prerender_page(self, key: _PageKey, total_pages: int) -> None:
        """Fill both cache layers for one page, unless they already hold it."""
        if page_cache.get_packed(*key) is not None:
            return
        img = page_cache.get(*key)
        if img is None:
            # Hold the lock only to fetch the page: PIL rendering is safe outside it
            with self._lock:
                if (self._reader is None or self._current_book_id != key.book_id
                        or (self._font_size, self._font_family) != (key.font_size, key.font_family)):
                    return  # the user changed book or font — this page is no longer wanted
                content = self._reader.get_page(key.page_index)
                title = self._meta.title if self._meta else ""
            img = _render_page(key, content, total_pages, title)
        _pack_page(key, img)

    def _visible_items(self, items: list[dict[str, Any]], cursor: int,
                       page_size: int = 8) -> dict[str, Any]:
        """Return a windowed slice of items around cursor for list screens."""
        start = max(0, cursor - page_size + 1)
        end = start + page_size
        if end > len(items):
            end = len(items)
            start = max(0, end - page_size)
        return {
            "items": items[start:end],
            "selected": cursor - start,
        }

    # ------------------------------------------------------------------ activity / auto-sleep

    def _bump_activity(self) -> None:
        """Reset the inactivity timer used by the sleep watchdog."""
        self._last_activity = time.monotonic()

    def run_sleep_watchdog(self) -> None:
        """Call from a background thread to auto-sleep after inactivity."""
        if self._sleep_timeout <= 0:
            return
        while True:
            time.sleep(10)
            self._sleep_if_idle()

    def _sleep_if_idle(self) -> None:
        """Go to sleep if the inactivity timeout has passed.

        The state is checked under the lock: sleeping twice would make SLEEP its own
        previous state, and no button could wake the device.
        """
        with self._lock:
            idle = time.monotonic() - self._last_activity
            if self._state != State.SLEEP and idle >= self._sleep_timeout:
                self._sleep()

    def set_web_ip(self, ip: str) -> None:
        """Store the web server's IP address for display on the home and settings screens."""
        self._web_ip = ip

    def on_wifi_connected(self, new_ip: str) -> None:
        """Called by the web server after a successful WiFi connection.

        Updates the displayed IP and refreshes the WiFi setup screen if visible.
        """
        with self._lock:
            self._web_ip = new_ip
            if self._state == State.WIFI_SETUP:
                self._wifi_mode = "online"
                self._wifi_ip = new_ip
                self._refresh_display()

    def on_library_changed(self) -> None:
        """Called by the web server after an upload or delete.

        If the currently-open book was deleted, close it and return to the
        library screen.  Otherwise the reader would be pointing at a file
        that no longer exists on disk.  If the device is asleep it stays
        asleep, and wakes to the library.
        """
        with self._lock:
            if self._reader is None or self._current_book_id is None:
                return
            if library_db.get_book(self._current_book_id):
                return
            log.info("Currently open book was deleted — closing reader.")
            self._release_reader()
            self._current_book_id = None
            if self._state == State.SLEEP:
                self._load_library()
                self._prev_state = State.LIBRARY
            else:
                self._goto_library()
