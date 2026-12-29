"""Shared test setup: no hardware, no real home directory, and no external commands."""

import copy
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest

# Everything below must happen before any PiBook module is imported.
# Blocking the GPIO libraries forces mock mode, even when run on the reader itself.
sys.modules["board"] = None  # type: ignore[assignment]
sys.modules["gpiozero"] = None  # type: ignore[assignment]
os.environ["HOME"] = tempfile.mkdtemp(prefix="pibook-test-home-")

# pylint: disable=wrong-import-position,protected-access
import config  # noqa: E402
from storage import library_db, page_cache, struct_cache  # noqa: E402

# Drives a real panel; run it by hand on the reader
collect_ignore = ["test_eink_bonnet.py"]


_start_prepagination = library_db._start_prepagination


def _mobi_header(encryption: int) -> bytes:
    """Return the start of a MOBI file, just enough to detect its encryption type."""
    record = 100
    header = bytes(60) + b"BOOKMOBI" + bytes(10) + record.to_bytes(4, "big")
    return header.ljust(record + 12, b"\0") + encryption.to_bytes(2, "big") + bytes(50)


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give each test its own storage and settings, and make running a command an error."""
    def no_commands(cmd: Any, *_args: Any, **_kwargs: Any) -> NoReturn:
        raise AssertionError(f"test tried to run {cmd}")

    monkeypatch.setattr(subprocess, "run", no_commands)
    monkeypatch.setattr(config, "BOOKS_DIR", tmp_path / "Books")
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "library.db")
    monkeypatch.setattr(config, "PREFS_PATH", tmp_path / "prefs.yaml")
    monkeypatch.setattr(config, "_settings", copy.deepcopy(config._settings))
    monkeypatch.setattr(struct_cache, "_STRUCT_DIR", tmp_path / "cache" / "struct")
    # The background thread would outlive the test; it is tested by calling it directly
    monkeypatch.setattr(library_db, "_start_prepagination", lambda tasks: None)
    page_cache.clear_all()
    yield
    page_cache.clear_all()


@pytest.fixture
def start_prepagination() -> Callable[[list[Any]], None]:
    """Return the real library_db._start_prepagination(), which isolated() replaces."""
    return _start_prepagination


@pytest.fixture
def mobi_header() -> Callable[[int], bytes]:
    """Return a function that builds a MOBI header with the given encryption type."""
    return _mobi_header


@pytest.fixture
def books(isolated: None) -> Path:  # pylint: disable=redefined-outer-name,unused-argument
    """Return an initialized library's empty books directory."""
    library_db.init()
    config.BOOKS_DIR.mkdir()
    return config.BOOKS_DIR
