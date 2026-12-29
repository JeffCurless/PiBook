"""Tests for the script that generates the README's screen images."""

import re
from pathlib import Path

from PIL import Image

import render_screens

# pylint: disable=missing-function-docstring


def test_every_readme_screen_is_generated(tmp_path: Path) -> None:
    written = render_screens.render_all(tmp_path / "out")
    for path in written:
        with Image.open(path) as img:
            assert img.size == (480 + 2 * render_screens.FRAME, 800 + 2 * render_screens.FRAME)
            assert img.getcolors(3) is not None  # black, white, and the frame
    readme = (render_screens.ROOT / "README.md").read_text(encoding="utf-8")
    assert set(re.findall(r"screen-[\w-]+\.png", readme)) == {path.name for path in written}


def test_readme_images_exist() -> None:
    readme = (render_screens.ROOT / "README.md").read_text(encoding="utf-8")
    images = re.findall(r"docs/images/[\w.-]+\.(?:png|svg)", readme)
    assert len(images) == 10
    assert all((render_screens.ROOT / image).exists() for image in images)
