#!/usr/bin/env python3
"""Regenerate the screen images used in README.md.

    python scripts/render_screens.py

Drives the real application with a small sample library, so the images always show what
the code draws.  Run it again after changing a screen.  Needs no hardware, and uses a
temporary home folder, so your own library and settings are not touched.
"""

import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "docs" / "images"
FRAME = 3  # pixels; without it a white screen has no visible edge on a white page

# Opening of The Great Gatsby (1925, public domain in the United States)
_GATSBY = [
    "In my younger and more vulnerable years my father gave me some advice that I\u2019ve been "
    "turning over in my mind ever since.",
    "\u201cWhenever you feel like criticizing anyone,\u201d he told me, \u201cjust remember that all the "
    "people in this world haven\u2019t had the advantages that you\u2019ve had.\u201d",
    "He didn\u2019t say any more, but we\u2019ve always been unusually communicative in a reserved way, "
    "and I understood that he meant a great deal more than that. In consequence, I\u2019m inclined to "
    "reserve all judgments, a habit that has opened up many curious natures to me and also made me "
    "the victim of not a few veteran bores.",
    "The abnormal mind is quick to detect and attach itself to this quality when it appears in a "
    "normal person, and so it came about that in college I was unjustly accused of being a "
    "politician, because I was privy to the secret griefs of wild, unknown men.",
]
_OTHER_BOOKS = [
    ("A Princess of Mars", "Edgar Rice Burroughs"),
    ("Frankenstein", "Mary Shelley"),
    ("Moby Dick", "Herman Melville"),
    ("Pride and Prejudice", "Jane Austen"),
]


def _write_book(path: Path, title: str, author: str, chapters: list[list[str]]) -> None:
    """Write a minimal EPUB."""
    from ebooklib import epub  # pylint: disable=import-outside-toplevel
    book = epub.EpubBook()
    book.set_title(title)
    book.add_author(author)
    for number, paragraphs in enumerate(chapters, start=1):
        body = "".join(f"<p>{text}</p>" for text in paragraphs)
        item = epub.EpubHtml(title=f"Chapter {number}", file_name=f"{number}.xhtml",
                             content=f"<html><body><h2>Chapter {number}</h2>{body}</body></html>")
        book.add_item(item)
        book.spine.append(item)
    book.add_item(epub.EpubNcx())
    epub.write_epub(str(path), book)


def render_all(output_dir: Path) -> list[Path]:
    """Render every screen to output_dir and return the files written.

    Uses whatever storage config points at, which must not be a real library.
    """
    # Imported late, so main() can set up the environment first
    # pylint: disable=import-outside-toplevel,protected-access
    from PIL import ImageOps
    import config
    from display import uc8179_driver
    from storage import library_db
    from transfer import wifi_manager
    from ui.app import App, State

    config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)
    # The later chapters are never shown; they only give the book a realistic length
    _write_book(config.BOOKS_DIR / "gatsby.epub", "The Great Gatsby", "F. Scott Fitzgerald",
                [_GATSBY] + [_GATSBY * 5] * 8)
    for title, author in _OTHER_BOOKS:
        _write_book(config.BOOKS_DIR / f"{title}.epub", title, author, [["Sample"]])
    library_db.init()
    library_db.scan_books()

    app = App()
    app.set_web_ip("10.0.0.5")
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    def save(name: str) -> None:
        """Save the current screen as the 1-bit panel would show it, in a thin gray frame."""
        frame = app._render_current_state()
        assert frame is not None
        packed = frame if isinstance(frame, bytes) else uc8179_driver.pack_image(frame)
        path = output_dir / f"screen-{name}.png"
        screen = uc8179_driver._unpack_to_portrait(packed)
        ImageOps.expand(screen, border=FRAME, fill=150).save(path, optimize=True)
        written.append(path)

    def wifi(mode: str, ssid: str, ip: str, password: str) -> None:
        """Show the WiFi screen as if the network were in the given state."""
        app._wifi_mode, app._wifi_ssid, app._wifi_ip, app._wifi_password = mode, ssid, ip, password
        app._state = State.WIFI_SETUP

    app._load_library()
    app._lib_cursor = [book["title"] for book in app._books].index("The Great Gatsby")
    gatsby = app._books[app._lib_cursor]["id"]
    library_db.save_reading_state(gatsby, 0)

    steps: list[tuple[str, Callable[[], None]]] = [
        ("home", lambda: setattr(app, "_state", State.HOME)),
        ("library", lambda: setattr(app, "_state", State.LIBRARY)),
        ("reader", lambda: app._open_book(gatsby)),
        ("settings", lambda: setattr(app, "_state", State.SETTINGS)),
        ("font-preview", lambda: setattr(app, "_state", State.FONT_PREVIEW)),
        ("wifi-online", lambda: wifi("online", "MyNetwork", "10.0.0.5", "")),
        ("wifi-hotspot", lambda: wifi("hotspot", wifi_manager.HOTSPOT_SSID, wifi_manager.HOTSPOT_IP,
                                      wifi_manager.HOTSPOT_PASSWORD)),
    ]
    for name, show in steps:
        show()
        save(name)
    app._release_reader()
    return written


def main() -> None:
    """Set up an isolated mock environment and write the images to docs/images/."""
    with tempfile.TemporaryDirectory(prefix="pibook-screens-", ignore_cleanup_errors=True) as home:
        os.environ["HOME"] = home
        sys.modules["board"] = None  # type: ignore[assignment]  # never drive a real panel
        sys.path.insert(0, str(ROOT / "src"))
        for path in render_all(OUTPUT_DIR):
            print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
