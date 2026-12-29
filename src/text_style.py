"""Paragraph style markers shared by the paginator and the renderer.

A paragraph is normally a plain string: body text, justified, with a first-line
indent.  Anything else carries a NUL-delimited prefix, "\\x00@<flags>\\x00".

    l   left-aligned, no indent (list items, code lines)
    c   centered (title pages, scene breaks)
    n   no first-line indent (opening paragraphs, continuations across pages)
    j   justify the last line too (paragraph continues on the next page)

Readers emit "l" and "c"; the paginator adds "n" and "j".
"""

_PREFIX = "\x00@"  # must not start any other sentinel (PAGEBREAK, H1, TABLE, ...)

LEFT = _PREFIX + "l\x00"
CENTER = _PREFIX + "c\x00"

_INDENT_EM = 1.4


def styled(text: str, flags: str) -> str:
    """Prefix text with a style marker (or return it unchanged for no flags)."""
    return f"{_PREFIX}{flags}\x00{text}" if flags else text


def parse(para: str) -> tuple[str, str]:
    """Split a paragraph into (flags, text); flags is "" for plain body text."""
    if not para.startswith(_PREFIX):
        return "", para
    flags, _, text = para[len(_PREFIX):].partition("\x00")
    return flags, text


def first_line_indent(flags: str, font_size: int) -> int:
    """Pixels to indent the first line of a paragraph with these flags."""
    return 0 if set(flags) & set("lcn") else int(font_size * _INDENT_EM)
