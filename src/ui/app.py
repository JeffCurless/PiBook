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
import subprocess
import threading
import time
from enum import Enum, auto
from typing import Optional

from display import uc8179_driver, renderer
from storage import library_db, page_cache
from formats import get_reader
from formats.base import BookReader, BookMeta
import config

log = logging.getLogger(__name__)


class State(Enum):
    HOME = auto()
    LIBRARY = auto()
    READER = auto()
    SETTINGS = auto()
    FONT_PREVIEW = auto()
    WIFI_SETUP = auto()
    NETWORK_TEST = auto()
    SLEEP = auto()


class App:
    """Main PiBook application state machine."""

    def __init__(self):
        """Initialize all state machine fields to HOME-screen defaults.

        Does not scan the library or draw anything; call start() to do that.
        """
        self._state = State.HOME
        self._prev_state = State.HOME
        self._lock = threading.Lock()

        # Library state
        self._books = []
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
        self._network_results: Optional[list[dict]] = None   # None while the test is running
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
        """Handle PREV button press: wake from sleep if sleeping, otherwise dispatch to _handle_prev()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_prev()

    def on_next(self) -> None:
        """Handle NEXT button press: wake from sleep if sleeping, otherwise dispatch to _handle_next()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_next()

    def on_select(self) -> None:
        """Handle SELECT button press: wake from sleep if sleeping, otherwise dispatch to _handle_select()."""
        self._bump_activity()
        with self._lock:
            if self._wake_if_sleeping():
                return
            self._handle_select()

    def on_back(self) -> None:
        """Handle BACK button press: wake from sleep if sleeping, otherwise dispatch to _handle_back()."""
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
        """PREV action: scroll list cursor up, go to previous reader page, or decrease font size preview."""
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
            sizes = renderer.FONT_SIZES
            try:
                idx = sizes.index(self._preview_font_size)
            except ValueError:
                idx = 2
            if idx > 0:
                self._preview_font_size = sizes[idx - 1]
                self._refresh_display(refresh_mode="fast")

    def _handle_next(self) -> None:
        """NEXT action: resume last book (HOME), advance list/page, or increase font size preview."""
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
            sizes = renderer.FONT_SIZES
            try:
                idx = sizes.index(self._preview_font_size)
            except ValueError:
                idx = 2
            if idx < len(sizes) - 1:
                self._preview_font_size = sizes[idx + 1]
                self._refresh_display(refresh_mode="fast")

    def _handle_select(self) -> None:
        """SELECT action: open library (HOME), open book, cycle font size, or invoke settings item."""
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
            if self._wifi_mode == "hotspot":
                from transfer import wifi_manager
                threading.Thread(target=wifi_manager.stop_hotspot,
                                 daemon=True, name="hotspot-stop").start()
            self._goto_settings()

        elif self._state == State.NETWORK_TEST:
            if self._network_results is not None:
                self._start_network_test()

    def _handle_back(self) -> None:
        """BACK action: open settings (HOME), go home, close book, apply font preview, or exit WiFi."""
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
        """Reload the book list from DB, reset the list cursor, transition to LIBRARY, and refresh."""
        self._books = [dict(row) for row in library_db.list_books()]
        self._lib_cursor = 0
        self._state = State.LIBRARY
        self._refresh_display()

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
        from transfer import wifi_manager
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
            from transfer import wifi_manager
            threading.Thread(target=wifi_manager.stop_hotspot,
                             daemon=True, name="hotspot-stop").start()
        self._goto_settings()

    def _start_network_test(self) -> None:
        """Show the network test screen and ping in the background; results appear when ready."""
        from transfer import network_test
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
        if self._reader:
            self._reader.close()
            self._reader = None

        t0 = time.monotonic()
        try:
            self._reader = get_reader(row["path"])
            self._meta = self._reader.load(book_id)
        except Exception as e:
            log.error("Failed to open book id=%d: %s", book_id, e)
            # load() may have opened a file/zip handle before failing — release it
            # rather than leaving it referenced (and open) until the next book opens.
            if self._reader:
                self._reader.close()
                self._reader = None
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

    def _close_book(self) -> None:
        """Save reading state, close the reader, and return to the LIBRARY screen."""
        if self._reader:
            library_db.save_reading_state(self._current_book_id, self._page_index, self._font_size, self._font_family)
            self._reader.close()
            self._reader = None
        self._goto_library()

    def _sleep(self) -> None:
        """Transition to SLEEP state and asynchronously push the sleep image to the display.

        Saves the previous state in _prev_state so _wake() can restore it.
        Reading position is persisted here — page turns no longer write to
        SQLite ([024]); sleep, close, repaginate, and shutdown are the
        durability points.
        """
        if self._reader and self._current_book_id is not None:
            library_db.save_reading_state(self._current_book_id, self._page_index, self._font_size, self._font_family)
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
        if self._reader:
            library_db.save_reading_state(self._current_book_id, self._page_index, self._font_size, self._font_family)
            self._reader.close()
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
            subprocess.run(command)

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
        sizes = [16, 18, 20, 22, 24, 28]
        try:
            idx = sizes.index(self._font_size)
        except ValueError:
            idx = 2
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

    def _get_settings_items(self) -> list[dict]:
        """Build and return the settings menu item list with current state labels and action callbacks."""
        def rescan():
            """Rescan the books directory for new or changed files and refresh the settings display."""
            library_db.scan_books()
            self._refresh_display()

        return [
            {"title": f"Font: {self._font_size}pt \u2022 {self._font_family.title()}", "subtitle": "SELECT to preview/change", "action": self._goto_font_preview},
            {"title": f"WiFi: {self._web_ip if self._web_ip not in ('', '127.0.0.1') else 'Not connected'}", "subtitle": "SELECT to configure", "action": self._goto_wifi_setup},
            {"title": "Rescan Library", "subtitle": "Find new books", "action": rescan},
            {"title": "Ping Test", "subtitle": "Check the DHCP server and internet connection", "action": self._start_network_test},
            {"title": "Reboot", "subtitle": "Press SELECT again to confirm" if self._reboot_armed else "Restart the device", "action": self._confirm_reboot},
        ]

    def _repaginate_current_book(self) -> None:
        """Re-load and re-paginate the current book after a font-size change.

        Saves the current page position, re-opens the reader (which re-runs
        _paginate_paragraphs with the new font_size from config), then restores
        the position (clamped to the new page count).
        """
        if self._reader is None or self._current_book_id is None:
            return
        row = library_db.get_book(self._current_book_id)
        if not row:
            return
        library_db.save_reading_state(self._current_book_id, self._page_index, self._font_size, self._font_family)
        self._reader.close()
        self._reader = None
        try:
            self._reader = get_reader(row["path"])
            self._meta = self._reader.load(self._current_book_id)
            self._total_pages = self._reader.page_count()
            saved = library_db.get_reading_state(self._current_book_id)
            self._page_index = min(saved["page_index"], max(0, self._total_pages - 1))
            log.info(
                "Re-paginated at font_size=%d family=%s: %d pages, restored to page %d",
                self._font_size, self._font_family, self._total_pages, self._page_index,
            )
        except Exception as e:
            log.error("Failed to re-paginate book: %s", e)
            # load() may have opened a file/zip handle before failing — close it
            # explicitly rather than just dropping the reference.
            if self._reader:
                self._reader.close()
            self._reader = None

    # ------------------------------------------------------------------ display

    def _refresh_display(self, *, refresh_mode: str | None = None) -> None:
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
        except Exception as e:
            log.error("Display refresh error: %s", e)

    def _render_current_state(self):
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

        elif self._state == State.LIBRARY:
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

        elif self._state == State.READER and self._reader:
            # Memory layer first: display-ready packed bytes, nothing left to do.
            packed = page_cache.get_packed(
                self._current_book_id, self._page_index, self._font_size, self._font_family
            )
            if packed:
                return packed

            img = page_cache.get(
                self._current_book_id, self._page_index, self._font_size, self._font_family
            )
            if img is None:
                page_content = self._reader.get_page(self._page_index)
                book_title = self._meta.title if self._meta else ""

                if self._reader.is_image_based:
                    img = renderer.render_image_page(
                        page_content,
                        self._page_index + 1,
                        self._total_pages,
                        book_title,
                    )
                else:
                    img = renderer.render_text_page(
                        page_content,
                        self._page_index + 1,
                        self._total_pages,
                        book_title,
                        font_size=self._font_size,
                        font_family=self._font_family,
                    )
                page_cache.put(self._current_book_id, self._page_index, self._font_size, self._font_family, img)

            packed = uc8179_driver.pack_image(img)
            page_cache.put_packed(self._current_book_id, self._page_index, self._font_size, self._font_family, packed)
            return packed

        elif self._state == State.SETTINGS:
            items = self._get_settings_items()
            visible = self._visible_items(items, self._settings_cursor)
            return renderer.render_list_screen(
                visible["items"],
                visible["selected"],
                "Settings",
            )

        elif self._state == State.FONT_PREVIEW:
            return renderer.render_font_preview(
                self._preview_font_size, self._preview_font_family
            )

        elif self._state == State.WIFI_SETUP:
            return renderer.render_wifi_setup(
                mode=self._wifi_mode,
                ssid=self._wifi_ssid,
                ip=self._wifi_ip,
                password=self._wifi_password,
                web_port=config.WEB_PORT,
            )

        elif self._state == State.NETWORK_TEST:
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
        if self._state != State.READER or self._reader is None:
            return

        # Snapshot state values — no shared mutable access inside the thread
        book_id = self._current_book_id
        page_index = self._page_index
        total_pages = self._total_pages
        font_size = self._font_size
        font_family = self._font_family

        def _worker() -> None:
            """Render and cache adjacent pages while the display is busy refreshing page N."""
            for candidate in (page_index + 1, page_index - 1):
                if candidate < 0 or candidate >= total_pages:
                    continue
                if page_cache.get_packed(book_id, candidate, font_size, font_family) is not None:
                    continue  # display-ready buffer already cached, skip

                img = page_cache.get(book_id, candidate, font_size, font_family)
                if img is None:
                    # Acquire lock briefly to call get_page() safely
                    with self._lock:
                        if self._current_book_id != book_id or self._reader is None:
                            return  # user changed books — abort
                        try:
                            page_content = self._reader.get_page(candidate)
                            title = self._meta.title if self._meta else ""
                            is_image = self._reader.is_image_based
                        except Exception as e:
                            log.debug("Pre-render page %d/%d get_page failed: %s", candidate + 1, total_pages, e)
                            return

                    # PIL rendering is pure-Python — safe outside the lock
                    try:
                        if is_image:
                            img = renderer.render_image_page(
                                page_content, candidate + 1, total_pages, title
                            )
                        else:
                            img = renderer.render_text_page(
                                page_content, candidate + 1, total_pages, title,
                                font_size=font_size,
                                font_family=font_family,
                            )
                        page_cache.put(book_id, candidate, font_size, font_family, img)
                    except Exception as e:
                        log.debug("Pre-render page %d/%d render failed: %s", candidate + 1, total_pages, e)
                        continue

                try:
                    packed = uc8179_driver.pack_image(img)
                    page_cache.put_packed(book_id, candidate, font_size, font_family, packed)
                    log.debug("Pre-rendered page %d/%d (book_id=%d)", candidate + 1, total_pages, book_id)
                except Exception as e:
                    log.debug("Pre-render page %d/%d pack failed: %s", candidate + 1, total_pages, e)

        threading.Thread(target=_worker, daemon=True, name="prerender").start()

    def _visible_items(self, items: list, cursor: int, page_size: int = 8) -> dict:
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
            if self._state not in (State.SLEEP,):
                idle = time.monotonic() - self._last_activity
                if idle >= self._sleep_timeout:
                    with self._lock:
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
        that no longer exists on disk.
        """
        with self._lock:
            if self._state == State.READER and self._current_book_id is not None:
                from storage import library_db as _ldb
                if not _ldb.get_book(self._current_book_id):
                    log.info("Currently open book was deleted — closing reader.")
                    if self._reader:
                        self._reader.close()
                        self._reader = None
                    self._current_book_id = None
                    self._goto_library()
