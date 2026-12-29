"""Tests for the button handler, with GPIO and with the keyboard mock."""

import io
import logging
import os
import signal
import sys
import termios
import tty
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

import config
from input import buttons

# pylint: disable=missing-function-docstring,protected-access

_CALLBACKS = ["on_prev", "on_next", "on_select", "on_back", "on_power_long"]


def _handler() -> tuple[buttons.ButtonHandler, dict[str, MagicMock]]:
    handler = buttons.ButtonHandler()
    mocks = {name: MagicMock() for name in _CALLBACKS}
    for name, mock in mocks.items():
        setattr(handler, name, mock)
    return handler, mocks


def test_gpio_buttons_are_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    created: dict[int, Any] = {}

    def button(pin: int, **_kwargs: Any) -> Any:
        created[pin] = SimpleNamespace(when_pressed=None, when_held=None)
        return created[pin]

    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=button))
    handler, mocks = _handler()
    handler.start()
    for pin, name in ((config.BTN_PREV, "on_prev"), (config.BTN_NEXT, "on_next"),
                      (config.BTN_SELECT, "on_select"), (config.BTN_BACK, "on_back")):
        created[pin].when_pressed()
        mocks[name].assert_called_once()
    power = created[config.BTN_POWER]
    assert power.when_pressed is None  # a short press must do nothing
    power.when_held()
    mocks["on_power_long"].assert_called_once()


def test_callback_errors_are_contained() -> None:
    handler = buttons.ButtonHandler()
    handler._fire(MagicMock(side_effect=RuntimeError("boom")), "NEXT", 6)()
    handler._fire(None, "NEXT", 6)()


def test_keyboard_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    handler, mocks = _handler()

    class Keys(io.StringIO):
        """Typed keys; stops the loop when they run out."""

        def fileno(self) -> int:
            return 0

        def read(self, size: "int | None" = -1, /) -> str:
            key = super().read(size)
            if not key:
                handler.stop()
            return key

    monkeypatch.setattr(sys, "stdin", Keys("qez?eax"))
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: [])
    restored = MagicMock()
    monkeypatch.setattr(termios, "tcsetattr", restored)
    monkeypatch.setattr(tty, "setraw", lambda fd: None)
    handler._running = True
    handler._keyboard_loop()
    assert [mocks[name].call_count for name in _CALLBACKS] == [1, 2, 0, 1, 1]
    restored.assert_called_once()

    interrupt = MagicMock()
    monkeypatch.setattr(os, "kill", interrupt)
    monkeypatch.setattr(sys, "stdin", Keys("\x03e"))
    handler._running = True
    handler._keyboard_loop()
    interrupt.assert_called_once_with(os.getpid(), signal.SIGINT)
    assert mocks["on_next"].call_count == 2  # nothing after Ctrl+C is read


def test_keyboard_mock_starts_without_gpio(monkeypatch: pytest.MonkeyPatch) -> None:
    handler, _ = _handler()
    looped = MagicMock()
    monkeypatch.setattr(handler, "_keyboard_loop", looped)
    handler.start()
    assert handler._thread is not None
    handler._thread.join(5)
    looped.assert_called_once()


def test_keyboard_mock_without_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(fileno=lambda: 0))
    monkeypatch.setattr(termios, "tcgetattr", MagicMock(side_effect=termios.error))
    buttons.ButtonHandler()._keyboard_loop()  # returns instead of raising


def test_pin_conflicts_are_reported(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    buttons._check_pin_conflicts()
    assert not caplog.records
    monkeypatch.setattr(buttons, "_PIN_MAP", {"PREV": 8, "NEXT": 5, "BACK": 5})
    with caplog.at_level(logging.WARNING):
        buttons._check_pin_conflicts()
    assert ["PIN CONFLICT" in r.message or "Shared pin" in r.message for r in caplog.records] == [True, True]
