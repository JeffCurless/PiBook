"""GPIO button handler using gpiozero.

Registers callbacks for all 5 physical buttons. The POWER button supports
both short press (sleep/wake) and long press (shutdown).

On non-Pi systems, falls back to a keyboard emulation mode for testing.
"""

import logging
import threading
import time

import config

log = logging.getLogger(__name__)

_MOCK = False
_buttons = {}


class _MockButton:
    """Keyboard-driven mock button for desktop development."""

    def __init__(self, pin: int, name: str):
        """Create an inert mock button with the same attribute interface as gpiozero.Button."""
        self.pin = pin
        self.name = name
        self.when_pressed = None
        self.when_released = None
        self.when_held = None
        self.hold_time = 3.0
        self.is_pressed = False


class ButtonHandler:
    """Central button event dispatcher.

    Usage:
        handler = ButtonHandler()
        handler.on_next = lambda: app.next_page()
        handler.on_prev = lambda: app.prev_page()
        handler.start()
    """

    def __init__(self):
        """Initialize all callback slots to None; call start() to bind hardware or keyboard mock."""
        self.on_prev = None
        self.on_next = None
        self.on_select = None
        self.on_back = None
        self.on_power_short = None  # short press: sleep/wake
        self.on_power_long = None   # long press: shutdown
        self._running = False
        self._thread = None

    def start(self) -> None:
        """Initialize hardware buttons (or mock) and begin listening."""
        global _MOCK
        try:
            from gpiozero import Button
            debounce = config.BTN_DEBOUNCE

            prev_btn = Button(config.BTN_PREV, bounce_time=debounce)
            next_btn = Button(config.BTN_NEXT, bounce_time=debounce)
            sel_btn = Button(config.BTN_SELECT, bounce_time=debounce)
            back_btn = Button(config.BTN_BACK, bounce_time=debounce)
            pwr_btn = Button(config.BTN_POWER, bounce_time=debounce,
                             hold_time=config.BTN_HOLD_TIME)

            prev_btn.when_pressed = self._fire(self.on_prev, "PREV")
            next_btn.when_pressed = self._fire(self.on_next, "NEXT")
            sel_btn.when_pressed = self._fire(self.on_select, "SELECT")
            back_btn.when_pressed = self._fire(self.on_back, "BACK")
            pwr_btn.when_pressed = self._fire(self.on_power_short, "POWER short")
            pwr_btn.when_held = self._fire(self.on_power_long, "POWER long")

            # Keep references so GC doesn't collect them
            self._hw_buttons = [prev_btn, next_btn, sel_btn, back_btn, pwr_btn]
            log.info("GPIO buttons initialized on pins %d/%d/%d/%d/%d",
                     config.BTN_PREV, config.BTN_NEXT, config.BTN_SELECT,
                     config.BTN_BACK, config.BTN_POWER)

        except Exception as e:
            log.warning("GPIO not available (%s). Using keyboard mock.", e)
            _MOCK = True
            self._thread = threading.Thread(target=self._keyboard_loop, daemon=True)
            self._running = True
            self._thread.start()

    def stop(self) -> None:
        """Signal the keyboard mock loop to exit on next iteration (no-op in GPIO mode)."""
        self._running = False

    # ---------------------------------------------------------------- helpers

    def _fire(self, callback, name: str):
        """Return a gpiozero-compatible handler that logs the button name and invokes callback()."""
        def handler():
            """Log the button event and invoke the registered callback, catching any errors."""
            log.debug("Button: %s", name)
            if callback:
                try:
                    callback()
                except Exception as e:
                    log.error("Button callback error (%s): %s", name, e)
        return handler

    def _keyboard_loop(self) -> None:
        """Read single-key input for mock testing without GPIO."""
        import sys
        import tty
        import termios
        print("\n[Mock buttons] q=PREV e=NEXT s=SELECT a=BACK p=POWER x=LONG-POWER\n")
        fd = sys.stdin.fileno()
        try:
            old = termios.tcgetattr(fd)
        except termios.error:
            log.warning("No TTY available — keyboard mock disabled (running as service?).")
            return
        try:
            tty.setraw(fd)
            keymap = {
                "q": self.on_prev,
                "e": self.on_next,
                "s": self.on_select,
                "a": self.on_back,
                "p": self.on_power_short,
                "x": self.on_power_long,
            }
            while self._running:
                ch = sys.stdin.read(1)
                cb = keymap.get(ch)
                if cb:
                    try:
                        cb()
                    except Exception as ex:
                        log.error("Mock key callback error: %s", ex)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
