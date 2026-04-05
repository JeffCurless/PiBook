"""Central configuration and constants for PiBook."""

import os
import yaml
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
CONFIG_FILE = PROJECT_ROOT / "config" / "settings.yaml"
ASSETS_DIR = PROJECT_ROOT / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"

# Font paths (Liberation fonts ship with most Debian/Ubuntu systems)
FONT_SERIF = FONTS_DIR / "LiberationSerif-Regular.ttf"
FONT_SERIF_BOLD = FONTS_DIR / "LiberationSerif-Bold.ttf"
FONT_SANS = FONTS_DIR / "LiberationSans-Regular.ttf"
FONT_SANS_BOLD = FONTS_DIR / "LiberationSans-Bold.ttf"

# Fallback system fonts
SYSTEM_FONTS = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
]

SYSTEM_FONTS_SANS = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _load_settings():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE) as f:
            return yaml.safe_load(f)
    return {}


_settings = _load_settings()


def get(section: str, key: str, default=None):
    return _settings.get(section, {}).get(key, default)


def set(section: str, key: str, value) -> None:
    """Update an in-memory setting (does not persist to disk)."""
    if section not in _settings:
        _settings[section] = {}
    _settings[section][key] = value


def resolve_font(family: str = "serif") -> str:
    """Return path to a usable font file."""
    candidates = SYSTEM_FONTS if family == "serif" else SYSTEM_FONTS_SANS
    # Check bundled fonts first
    bundled = FONT_SERIF if family == "serif" else FONT_SANS
    if bundled.exists():
        return str(bundled)
    for path in candidates:
        if os.path.exists(path):
            return path
    raise RuntimeError("No suitable font found. Install fonts-liberation: sudo apt install fonts-liberation")


# Shortcuts for commonly used values
DISPLAY_WIDTH = get("display", "width", 800)
DISPLAY_HEIGHT = get("display", "height", 480)
DISPLAY_ROTATION = get("display", "rotation", 0)

BOOKS_DIR = Path(os.path.expanduser(get("storage", "books_dir", "~/Books")))
CACHE_DIR = Path(os.path.expanduser(get("storage", "cache_dir", "~/.pibook/cache")))
DB_PATH = Path(os.path.expanduser(get("storage", "db_path", "~/.pibook/library.db")))

WEB_PORT = get("transfer", "web_port", 8080)
USB_IMAGE = get("transfer", "usb_image", "/data/pibook.img")

BTN_PREV = get("buttons", "prev", 5)
BTN_NEXT = get("buttons", "next", 6)
BTN_SELECT = get("buttons", "select", 16)
BTN_BACK = get("buttons", "back", 24)
BTN_POWER = get("buttons", "power", 26)
BTN_DEBOUNCE = get("buttons", "debounce", 0.05)
BTN_HOLD_TIME = get("buttons", "hold_time", 3.0)
