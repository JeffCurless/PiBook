"""Text extraction from HTML, shared by the EPUB and HTML readers."""

from collections.abc import Iterator
from typing import NamedTuple

from bs4 import BeautifulSoup
from bs4.element import NavigableString, PreformattedString, Tag

# Elements that start a new paragraph
_BLOCK_TAGS = [
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "div", "blockquote", "pre", "center",
    "section", "article", "aside", "header", "footer", "figure", "figcaption",
    "ul", "ol", "dl", "dt", "dd", "table", "tr", "td", "th", "caption", "hr",
]
_HIDDEN_TAGS = ["nav", "script", "style", "head"]
_WHOLE_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6"}  # never split into smaller blocks


class Block(NamedTuple):
    """One paragraph of text and the element it came from."""

    elem: Tag
    text: str
    in_list: bool


def html_blocks(html: "str | bytes") -> list[Block]:
    """Return the paragraphs of an HTML document in reading order, each exactly once."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(_HIDDEN_TAGS):
        tag.decompose()
    return list(_walk(soup, False))


def _walk(container: Tag, in_list: bool) -> Iterator[Block]:
    """Yield container's own text as blocks, descending into nested block elements."""
    in_list = in_list or container.name == "li"
    inline: list[str] = []

    def flush() -> Iterator[Block]:
        """Yield the inline text collected since the last nested block, if any."""
        text = " ".join(inline)
        inline.clear()
        if text:
            yield Block(container, text, in_list)

    for child in container.children:
        if isinstance(child, Tag):
            is_block = child.name in _BLOCK_TAGS
            if child.name not in _WHOLE_TAGS and (is_block or child.find(_BLOCK_TAGS)):
                yield from flush()
                yield from _walk(child, in_list)
                continue
            text = child.get_text(separator=" ", strip=True)
            if is_block:
                yield from flush()
                if text:
                    yield Block(child, text, in_list)
                continue
        elif isinstance(child, NavigableString) and not isinstance(child, PreformattedString):
            text = child.strip()
        else:
            continue  # comments, doctype, processing instructions
        if text:
            inline.append(text)
    yield from flush()
