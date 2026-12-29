"""GPIO button handler using gpiozero.

Registers callbacks for all 5 physical buttons. The POWER button only fires
on a long hold (hold_time, default 3s) to trigger shutdown — there is no
short-press action, so nothing else touches the panel while a shutdown is
in flight. Power is then cut for real via a physical EN/GND switch.

On non-Pi systems, falls back to a keyboard emulation mode for testing.

Button wiring assumption: each button connects GPIO to GND when pressed
(pull_up=True, active-low). All button pins are verified clear of the
E-Ink Bonnet 6418 fixed pins (CS=8, DC=22, RST=27, BUSY=17, SPI=9/10/11).
"""

import logging
import os
import signal
import sys
import termios
import threading
import time
import tty
from typing import Any, Callable, Optional

import config

log = logging.getLogger(__name__)

Callback = Callable[[], None]

# Maps button name → BCM pin
_PIN_MAP = {
    "PREV":        config.BTN_PREV,
    "NEXT":        config.BTN_NEXT,
    "SELECT":      config.BTN_SELECT,
    "BACK":        config.BTN_BACK,
    "POWER-long":  config.BTN_POWER,
}

# E-Ink Bonnet 6418 fixed BCM pin assignments — buttons must not use these
_BONNET_PINS = frozenset({8, 9, 10, 11, 17, 22, 27})


def _check_pin_conflicts() -> None:
    """Warn if any button pin collides with the E-Ink Bonnet's fixed GPIO assignments."""
    seen: dict[int, str] = {}
    for name, pin in _PIN_MAP.items():
        if pin in _BONNET_PINS:
            log.error("PIN CONFLICT: button %s on GPIO%d is used by the E-Ink Bonnet!", name, pin)
        if pin in seen:
            log.warning("Shared pin: GPIO%d used by both %s and %s", pin, seen[pin], name)
        else:
            seen[pin] = name


_check_pin_conflicts()


class ButtonHandler:  # pylint: disable=too-many-instance-attributes
    """Central button event dispatcher.

    Usage:
        handler = ButtonHandler()
        handler.on_next = lambda: app.next_page()
        handler.on_prev = lambda: app.prev_page()
        handler.start()
    """

    def __init__(self) -> None:
        """Initialize all callback slots to None; call start() to bind hardware or keyboard mock."""
        self.on_prev: Optional[Callback] = None
        self.on_next: Optional[Callback] = None
        self.on_select: Optional[Callback] = None
        self.on_back: Optional[Callback] = None
        self.on_power_long: Optional[Callback] = None   # hold (≥ hold_time): shutdown
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._hw_buttons: list[Any] = []

    def start(self) -> None:
        """Initialize hardware buttons (or mock) and begin listening."""
        try:
            from gpiozero import Button  # pylint: disable=import-outside-toplevel,import-error
            debounce = config.BTN_DEBOUNCE

            # pull_up=True: GPIO pulled HIGH internally; button connects pin to GND when pressed.
            prev_btn = Button(config.BTN_PREV,   bounce_time=debounce, pull_up=True)
            next_btn = Button(config.BTN_NEXT,   bounce_time=debounce, pull_up=True)
            sel_btn  = Button(config.BTN_SELECT, bounce_time=debounce, pull_up=True)
            back_btn = Button(config.BTN_BACK,   bounce_time=debounce, pull_up=True)
            pwr_btn  = Button(config.BTN_POWER,  bounce_time=debounce, pull_up=True,
                              hold_time=config.BTN_HOLD_TIME)

            prev_btn.when_pressed = self._fire(self.on_prev,       "PREV",       config.BTN_PREV)
            next_btn.when_pressed = self._fire(self.on_next,       "NEXT",       config.BTN_NEXT)
            sel_btn.when_pressed  = self._fire(self.on_select,     "SELECT",     config.BTN_SELECT)
            back_btn.when_pressed = self._fire(self.on_back,       "BACK",       config.BTN_BACK)
            pwr_btn.when_held     = self._fire(self.on_power_long, "POWER-long", config.BTN_POWER)

            # Keep references so GC doesn't collect them
            self._hw_buttons = [prev_btn, next_btn, sel_btn, back_btn, pwr_btn]
            log.info(
                "GPIO buttons ready  PREV=GPIO%d  NEXT=GPIO%d  SELECT=GPIO%d  "
                "BACK=GPIO%d  POWER=GPIO%d  debounce=%.0fms  hold=%.1fs",
                config.BTN_PREV, config.BTN_NEXT, config.BTN_SELECT,
                config.BTN_BACK, config.BTN_POWER,
                config.BTN_DEBOUNCE * 1000, config.BTN_HOLD_TIME,
            )

        except Exception as e:  # pylint: disable=broad-exception-caught  # any failure → mock
            log.warning("GPIO not available (%s). Using keyboard mock.", e)
            self._thread = threading.Thread(target=self._keyboard_loop, daemon=True)
            self._running = True
            self._thread.start()

    def stop(self) -> None:
        """Signal the keyboard mock loop to exit on next iteration (no-op in GPIO mode)."""
        self._running = False

    # ---------------------------------------------------------------- helpers

    def _fire(self, callback: Optional[Callback], name: str, pin: int) -> Callback:
        """Return a gpiozero-compatible handler that times and logs the button event."""
        def handler() -> None:
            """Log the event, run the callback, and log how long it took."""
            t_press = time.monotonic()
            log.info("BTN %-12s GPIO%-2d  pressed", name, pin)
            if callback:
                try:
                    t_cb = time.monotonic()
                    callback()
                    t_done = time.monotonic()
                    log.debug(
                        "BTN %-12s dispatch=%.1fms  callback=%.1fms",
                        name,
                        (t_cb - t_press) * 1000,
                        (t_done - t_cb) * 1000,
                    )
                except Exception as e:  # pylint: disable=broad-exception-caught  # keep buttons alive
                    log.error("BTN %-12s callback error: %s", name, e)
            else:
                log.debug("BTN %-12s no callback registered", name)
        return handler

    def _keyboard_loop(self) -> None:
        """Read single-key input for mock testing without GPIO."""
        print("\n[Mock buttons] q=PREV e=NEXT s=SELECT a=BACK x=POWER (shutdown)\n")
        fd = sys.stdin.fileno()
        try:
            old = termios.tcgetattr(fd)
        except termios.error:
            log.warning("No TTY available — keyboard mock disabled (running as service?).")
            return
        try:
            tty.setraw(fd)
            keymap = {
                "q": self._fire(self.on_prev,       "PREV",       config.BTN_PREV),
                "e": self._fire(self.on_next,       "NEXT",       config.BTN_NEXT),
                "s": self._fire(self.on_select,     "SELECT",     config.BTN_SELECT),
                "a": self._fire(self.on_back,       "BACK",       config.BTN_BACK),
                "x": self._fire(self.on_power_long, "POWER-long", config.BTN_POWER),
            }
            interrupted = False
            while self._running and not interrupted:
                key = sys.stdin.read(1)
                interrupted = key == "\x03"  # raw mode delivers Ctrl+C as a character
                handler = keymap.get(key)
                if handler:
                    handler()
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        if interrupted:
            os.kill(os.getpid(), signal.SIGINT)  # now that the terminal is usable again
