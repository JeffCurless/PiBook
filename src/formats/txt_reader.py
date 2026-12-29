"""Plain text and single-file HTML reader."""

from pathlib import Path

from text_style import LEFT
from .base import TextBookReader


class TXTReader(TextBookReader):
    """Reader for plain text and HTML files."""

    def _parse(self) -> list[str]:
        """Read the file as HTML or plain text. The title is the filename stem."""
        p = Path(self.path)
        ext = p.suffix.lower()
        self._meta.title = p.stem
        self._meta.format = ext.upper().lstrip(".")
        raw = p.read_text(encoding="utf-8", errors="replace")
        return _html_to_paragraphs(raw) if ext in (".html", ".htm") else txt_to_paragraphs(raw)


def txt_to_paragraphs(raw: str) -> list[str]:
    """Split plain text into paragraphs (blank-line separated)."""
    paragraphs: list[str] = []
    current: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped:
            current.append(stripped)
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def _html_to_paragraphs(raw: str) -> list[str]:
    """Extract paragraph text from raw HTML, stripping navigation, scripts, and styles."""
    # BeautifulSoup is slow to import, and plain text files don't need it
    from .html_text import html_blocks  # pylint: disable=import-outside-toplevel
    return [LEFT + block.text if block.in_list else block.text for block in html_blocks(raw)]
