"""RTF (Rich Text Format) reader using striprtf."""

from pathlib import Path

from striprtf.striprtf import rtf_to_text

from .base import TextBookReader
from .txt_reader import txt_to_paragraphs


class RTFReader(TextBookReader):
    """Reader for RTF files."""

    def _parse(self) -> list[str]:
        """Strip RTF markup and split into paragraphs. The title is the filename stem."""
        p = Path(self.path)
        self._meta.title = p.stem
        self._meta.format = "RTF"
        return txt_to_paragraphs(rtf_to_text(p.read_text(encoding="utf-8", errors="replace")))
