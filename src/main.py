#!/usr/bin/env python3
"""PiBook — ePaper eReader entry point.

Starts:
  1. Library database (SQLite)
  2. WiFi web server (Flask, background thread)
  3. Button handler (gpiozero or keyboard mock)
  4. Sleep watchdog (background thread)
  5. Main UI application loop
"""

import logging
import sys
import threading
from pathlib import Path

# Ensure src/ is on the path when run directly
sys.path.insert(0, str(Path(__file__).parent))

import config  # noqa: E402  pylint: disable=wrong-import-position

_log_level = logging.DEBUG if config.get("logging", "debug", False) else logging.INFO
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("pibook")


def main() -> None:
    """Bootstrap PiBook: start library DB, web server, buttons, sleep watchdog, then UI."""
    # Imported here so logging is configured before the display driver starts
    # pylint: disable=import-outside-toplevel
    from ui.app import App
    from input.buttons import ButtonHandler
    from transfer.web_server import WebServer
    from transfer import wifi_manager

    log.info("PiBook starting...")

    app = App()

    # Start web server
    web = WebServer(
        on_library_changed=app.on_library_changed,
        wifi_mgr=wifi_manager,
        on_wifi_connected=app.on_wifi_connected,
    )
    ip = web.start()
    app.set_web_ip(ip)

    # Wire buttons
    buttons = ButtonHandler()
    buttons.on_prev = app.on_prev
    buttons.on_next = app.on_next
    buttons.on_select = app.on_select
    buttons.on_back = app.on_back
    buttons.on_power_long = app.on_power_long
    buttons.start()

    # Sleep watchdog
    watchdog = threading.Thread(
        target=app.run_sleep_watchdog, daemon=True, name="sleep-watchdog"
    )
    watchdog.start()

    # Initialize and show first screen
    app.start()

    log.info("PiBook ready. Web UI: http://%s:%d", ip, config.WEB_PORT)

    # Block main thread — gpiozero and Flask run on their own threads
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        log.info("Shutting down...")


if __name__ == "__main__":
    main()
