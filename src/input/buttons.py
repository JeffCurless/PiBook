"""GPIO button handler using gpiozero.

Registers callbacks for all 5 physical buttons. The POWER button supports
both short press (sleep/wake) and long press (shutdown).

On non-Pi systems, falls back to a keyboard emulation mode for testing.

Button wiring assumption: each button connects GPIO to GND when pressed
(pull_up=True, active-low). All button pins are verified clear of the
E-Ink Bonnet 6418 fixed pins (CS=8, DC=22, RST=27, BUSY=17, SPI=9/10/11).
"""

import logging
import threading
import time

import config

log = logging.getLogger(__name__)

_MOCK = False
_buttons = {}

# Maps button name → (BCM pin, gpiozero Button reference)
_PIN_MAP = {
    "PREV":        config.BTN_PREV,
    "NEXT":        config.BTN_NEXT,
    "SELECT":      config.BTN_SELECT,
    "BACK":        config.BTN_BACK,
    "POWER-short": config.BTN_POWER,
    "POWER-long":  config.BTN_POWER,
}

# E-Ink Bonnet 6418 fixed BCM pin assignments — buttons must not use these
_BONNET_PINS = frozenset({8, 9, 10, 11, 17, 22, 27})


def _check_pin_conflicts() -> None:
    """Warn if any button pin collides with the E-Ink Bonnet's fixed GPIO assignments."""
    seen = {}
    for name, pin in _PIN_MAP.items():
        if pin in _BONNET_PINS:
            log.error("PIN CONFLICT: button %s on GPIO%d is used by the E-Ink Bonnet!", name, pin)
        if pin in seen:
            log.warning("Shared pin: GPIO%d used by both %s and %s", pin, seen[pin], name)
        else:
            seen[pin] = name


_check_pin_conflicts()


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

            # pull_up=True: GPIO pulled HIGH internally; button connects pin to GND when pressed.
            prev_btn = Button(config.BTN_PREV,   bounce_time=debounce, pull_up=True)
            next_btn = Button(config.BTN_NEXT,   bounce_time=debounce, pull_up=True)
            sel_btn  = Button(config.BTN_SELECT, bounce_time=debounce, pull_up=True)
            back_btn = Button(config.BTN_BACK,   bounce_time=debounce, pull_up=True)
            pwr_btn  = Button(config.BTN_POWER,  bounce_time=debounce, pull_up=True,
                              hold_time=config.BTN_HOLD_TIME)

            prev_btn.when_pressed = self._fire(self.on_prev,         "PREV",        config.BTN_PREV)
            next_btn.when_pressed = self._fire(self.on_next,         "NEXT",        config.BTN_NEXT)
            sel_btn.when_pressed  = self._fire(self.on_select,       "SELECT",      config.BTN_SELECT)
            back_btn.when_pressed = self._fire(self.on_back,         "BACK",        config.BTN_BACK)
            pwr_btn.when_pressed  = self._fire(self.on_power_short,  "POWER-short", config.BTN_POWER)
            pwr_btn.when_held     = self._fire(self.on_power_long,   "POWER-long",  config.BTN_POWER)

            # Keep references so GC doesn't collect them
            self._hw_buttons = [prev_btn, next_btn, sel_btn, back_btn, pwr_btn]
            log.info(
                "GPIO buttons ready  PREV=GPIO%d  NEXT=GPIO%d  SELECT=GPIO%d  "
                "BACK=GPIO%d  POWER=GPIO%d  debounce=%.0fms  hold=%.1fs",
                config.BTN_PREV, config.BTN_NEXT, config.BTN_SELECT,
                config.BTN_BACK, config.BTN_POWER,
                config.BTN_DEBOUNCE * 1000, config.BTN_HOLD_TIME,
            )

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

    def _fire(self, callback, name: str, pin: int):
        """Return a gpiozero-compatible handler that times and logs the button event."""
        def handler():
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
                except Exception as e:
                    log.error("BTN %-12s callback error: %s", name, e)
            else:
                log.debug("BTN %-12s no callback registered", name)
        return handler

    def _keyboard_loop(self) -> None:
        """Read single-key input for mock testing without GPIO."""
        import sys
        import tty
        import termios
        print("\n[Mock buttons] q=PREV e=NEXT s=SELECT a=BACK p=POWER-short x=POWER-long\n")
        fd = sys.stdin.fileno()
        try:
            old = termios.tcgetattr(fd)
        except termios.error:
            log.warning("No TTY available — keyboard mock disabled (running as service?).")
            return
        try:
            tty.setraw(fd)
            # Each entry: key → (callback_attr, button_name, mock_pin)
            keymap = {
                "q": (lambda: self.on_prev,        "PREV",        config.BTN_PREV),
                "e": (lambda: self.on_next,        "NEXT",        config.BTN_NEXT),
                "s": (lambda: self.on_select,      "SELECT",      config.BTN_SELECT),
                "a": (lambda: self.on_back,        "BACK",        config.BTN_BACK),
                "p": (lambda: self.on_power_short, "POWER-short", config.BTN_POWER),
                "x": (lambda: self.on_power_long,  "POWER-long",  config.BTN_POWER),
            }
            while self._running:
                ch = sys.stdin.read(1)
                entry = keymap.get(ch)
                if entry:
                    get_cb, name, pin = entry
                    cb = get_cb()
                    t_press = time.monotonic()
                    log.info("BTN %-12s GPIO%-2d  pressed (mock key '%s')", name, pin, ch)
                    if cb:
                        try:
                            t_cb = time.monotonic()
                            cb()
                            t_done = time.monotonic()
                            log.debug(
                                "BTN %-12s dispatch=%.1fms  callback=%.1fms",
                                name,
                                (t_cb - t_press) * 1000,
                                (t_done - t_cb) * 1000,
                            )
                        except Exception as ex:
                            log.error("BTN %-12s callback error: %s", name, ex)
                    else:
                        log.debug("BTN %-12s no callback registered", name)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
