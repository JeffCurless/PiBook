"""Central configuration and constants for PiBook."""

import os
import yaml
from pathlib import Path

VERSION = "0.3.0"

PROJECT_ROOT = Path(__file__).parent.parent
# Part of every page/struct cache key. Bump when pagination or page rendering
# changes, so pages laid out by an older version are not reused.
LAYOUT_VERSION = 2

CONFIG_FILE = PROJECT_ROOT / "config" / "settings.yaml"
ASSETS_DIR = PROJECT_ROOT / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
IMAGES_DIR = PROJECT_ROOT / "images"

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

SYSTEM_FONTS_BOLD = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
]

SYSTEM_FONTS_SANS_BOLD = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]

FONT_MONO = FONTS_DIR / "LiberationMono-Regular.ttf"
SYSTEM_FONTS_MONO = [
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/courier-prime/CourierPrime-Regular.ttf",
]


# User preference overrides — written at runtime, overlay settings.yaml on startup
PREFS_PATH = Path(os.path.expanduser("~/.pibook/prefs.yaml"))


def _load_settings():
    """Load settings.yaml then overlay ~/.pibook/prefs.yaml on top.

    Reads config/settings.yaml as the base config, then merges any saved user
    preferences from prefs.yaml section-by-section.  Called once at import time;
    result stored in the module-level _settings dict used by get() and set().
    """
    base: dict = {}
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE) as f:
            base = yaml.safe_load(f) or {}
    # User prefs overlay the base config (persisted across restarts)
    if PREFS_PATH.exists():
        with open(PREFS_PATH) as f:
            prefs = yaml.safe_load(f) or {}
        for section, values in prefs.items():
            if section not in base:
                base[section] = {}
            base[section].update(values)
    return base


_settings = _load_settings()


def get(section: str, key: str, default=None):
    """Return a value from the in-memory settings dict, or default if not found."""
    return _settings.get(section, {}).get(key, default)


def set(section: str, key: str, value, persist: bool = False) -> None:
    """Update a setting in memory; write to prefs.yaml if persist=True."""
    if section not in _settings:
        _settings[section] = {}
    _settings[section][key] = value
    if persist:
        PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        prefs: dict = {}
        if PREFS_PATH.exists():
            with open(PREFS_PATH) as f:
                prefs = yaml.safe_load(f) or {}
        if section not in prefs:
            prefs[section] = {}
        prefs[section][key] = value
        with open(PREFS_PATH, "w") as f:
            yaml.dump(prefs, f, default_flow_style=False)


def resolve_font(family: str = "serif", bold: bool = False) -> str:
    """Return path to a usable font file for the given family and weight."""
    if family == "mono":
        bundled = FONT_MONO
        candidates = SYSTEM_FONTS_MONO
    elif bold:
        candidates = SYSTEM_FONTS_BOLD if family == "serif" else SYSTEM_FONTS_SANS_BOLD
        bundled = FONT_SERIF_BOLD if family == "serif" else FONT_SANS_BOLD
    else:
        candidates = SYSTEM_FONTS if family == "serif" else SYSTEM_FONTS_SANS
        bundled = FONT_SERIF if family == "serif" else FONT_SANS
    if bundled.exists():
        return str(bundled)
    for path in candidates:
        if os.path.exists(path):
            return path
    raise RuntimeError("No suitable font found. Install fonts-liberation: sudo apt install fonts-liberation")


def resolve_image_path(key: str) -> Path:
    """Return an absolute Path for a configured image file.

    The value in settings.yaml may be:
      - A relative path (e.g. "images/sleep.jpg") — resolved from the project root
      - An absolute path (e.g. "/home/pi/custom.jpg") — used as-is

    If the key is not configured, defaults to IMAGES_DIR/<key>.jpg.
    """
    value = get("images", key, "")
    if not value:
        return IMAGES_DIR / f"{key}.jpg"
    p = Path(value)
    return p if p.is_absolute() else PROJECT_ROOT / p


# Shortcuts for commonly used values
DISPLAY_WIDTH = get("display", "width", 800)
DISPLAY_HEIGHT = get("display", "height", 480)
DISPLAY_ROTATION = get("display", "rotation", 0)
DISPLAY_CS_PIN      = get("display", "cs_pin", 8)
DISPLAY_DC_PIN      = get("display", "dc_pin", 22)
DISPLAY_RESET_PIN   = get("display", "reset_pin", 27)
DISPLAY_BUSY_PIN    = get("display", "busy_pin", 17)
DISPLAY_REFRESH_MODE = get("display", "refresh_mode", "full")
DISPLAY_IDLE_POWERDOWN = get("display", "idle_powerdown", 60)  # seconds; 0 = power down after every refresh
DISPLAY_SPI_BAUDRATE = get("display", "spi_baudrate", 8_000_000)  # Hz for bulk DTM writes (adafruit_epd inits the bus at 1 MHz)

BOOKS_DIR = Path(os.path.expanduser(get("storage", "books_dir", "~/Books")))
CACHE_DIR = Path(os.path.expanduser(get("storage", "cache_dir", "~/.pibook/cache")))
DB_PATH = Path(os.path.expanduser(get("storage", "db_path", "~/.pibook/library.db")))

WEB_PORT = get("transfer", "web_port", 8080)

BTN_PREV = get("buttons", "prev", 5)
BTN_NEXT = get("buttons", "next", 6)
BTN_SELECT = get("buttons", "select", 16)
BTN_BACK = get("buttons", "back", 24)
BTN_POWER = get("buttons", "power", 15)
BTN_DEBOUNCE = get("buttons", "debounce", 0.05)
BTN_HOLD_TIME = get("buttons", "hold_time", 3.0)
