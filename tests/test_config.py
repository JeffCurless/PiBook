"""Tests for config: preferences, fonts, and image paths."""

from pathlib import Path

import pytest

import config

# pylint: disable=missing-function-docstring,protected-access


def test_get_returns_default_for_missing_key() -> None:
    assert config.get("reader", "font_size") > 0
    assert config.get("no-section", "x", 7) == 7


def test_set_persists_and_overlays_settings() -> None:
    config.set("reader", "font_size", 28, persist=True)
    config.set("reader", "font_family", "sans", persist=True)
    config.set("reader", "margin_x", 99)  # not persisted
    loaded = config._load_settings()["reader"]
    assert (loaded["font_size"], loaded["font_family"]) == (28, "sans")
    assert loaded["margin_x"] != 99
    assert config.get("reader", "margin_x") == 99


@pytest.mark.parametrize("damaged", ["reader: {font", "just text", "reader:\n", "\x00\x00"])
def test_damaged_prefs_do_not_stop_startup(damaged: str) -> None:
    config.PREFS_PATH.write_text(damaged, encoding="utf-8")
    assert config._load_settings()["reader"]["font_size"] > 0
    config.set("reader", "font_size", 22, persist=True)
    assert config._load_prefs() == {"reader": {"font_size": 22}}


@pytest.mark.parametrize("family", ["serif", "sans", "mono"])
def test_resolve_font_finds_a_file(family: str) -> None:
    assert Path(config.resolve_font(family)).exists()
    assert Path(config.resolve_font(family, bold=True)).exists()


def test_resolve_font_reports_missing_fonts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "FONT_SERIF", Path("/none"))
    monkeypatch.setattr(config, "SYSTEM_FONTS", [])
    with pytest.raises(RuntimeError, match="fonts-liberation"):
        config.resolve_font("serif")


def test_resolve_image_path() -> None:
    config.set("images", "sleep", "images/a.jpg")
    assert config.resolve_image_path("sleep") == config.PROJECT_ROOT / "images/a.jpg"
    config.set("images", "sleep", "/abs/b.jpg")
    assert config.resolve_image_path("sleep") == Path("/abs/b.jpg")
    config.set("images", "sleep", "")
    assert config.resolve_image_path("sleep") == config.IMAGES_DIR / "sleep.jpg"
