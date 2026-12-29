"""Detection of copy-protected Kindle/Mobipocket files, which no reader here can open."""

from pathlib import Path

DRM_MESSAGE = "Protected by DRM, cannot be opened"

_KINDLE_FORMATS = {".mobi", ".azw", ".azw3"}

# Offsets fixed by the Palm database format that MOBI files are stored in
_TYPE_OFFSET = 60           # 8 bytes: b"BOOKMOBI"
_FIRST_RECORD_OFFSET = 78   # 4 bytes: where record 0, the book header, starts
_ENCRYPTION_OFFSET = 12     # 2 bytes within record 0: 0 means not encrypted


class ProtectedBookError(Exception):
    """Raised when a book is encrypted. The message is suitable for showing to the user."""

    def __init__(self) -> None:
        """Use the standard message."""
        super().__init__(DRM_MESSAGE)


def is_protected(path: str) -> bool:
    """Return True if this is a Kindle/Mobipocket file whose text is encrypted."""
    if Path(path).suffix.lower() not in _KINDLE_FORMATS:
        return False
    with open(path, "rb") as f:
        header = f.read(_FIRST_RECORD_OFFSET + 4)
        if header[_TYPE_OFFSET:_TYPE_OFFSET + 8] != b"BOOKMOBI":
            return False
        f.seek(int.from_bytes(header[_FIRST_RECORD_OFFSET:], "big") + _ENCRYPTION_OFFSET)
        return int.from_bytes(f.read(2), "big") != 0
