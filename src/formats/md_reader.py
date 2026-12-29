"""Markdown reader for PiBook.

Converts Markdown into the same sentinel-tagged paragraph list that
epub_reader/txt_reader produce, so the shared paginator and renderer work
unchanged.  Regular paragraphs and headings become plain strings; tables
become a single _TABLE_BLOCK+JSON paragraph; horizontal rules become
_PAGE_BREAK sentinels.  Requires markdown-it-py (pip install markdown-it-py).
"""

import json
import logging
import re
from pathlib import Path

from .base import BookReader, BookMeta
from text_style import LEFT
from .epub_reader import (
    _paginate_paragraphs,
    _PAGE_BREAK,
    _H1, _H2, _H3, _H4,
    _TABLE_BLOCK,
    _ALERT_BLOCK,
)

log = logging.getLogger(__name__)

# GitHub-flavored Markdown alert types (> [!TYPE] callouts).
# Rendered as "[! Label]" header + blockquote-indented body.
_ALERT_META: dict[str, str] = {
    "NOTE":      "Note",
    "TIP":       "Tip",
    "IMPORTANT": "Important",
    "WARNING":   "Warning",
    "CAUTION":   "Caution",
}
_ALERT_RE = re.compile(
    r"^\[!(" + "|".join(_ALERT_META) + r")\]\s*",
    re.IGNORECASE,
)

# Heading tag → sentinel + whether to insert a page break before it
_HEADING_SENTINEL = {
    "h1": (_H1, True),
    "h2": (_H2, True),
    "h3": (_H3, False),
    "h4": (_H4, False),
    # h5/h6: no sentinel, rendered as plain body text
}


class MDReader(BookReader):

    def __init__(self, path: str):
        """Store file path; defer all parsing to load()."""
        super().__init__(path)
        self._pages: list[list[str]] = []
        self._raw_paragraphs: list[str] = []
        self._meta = BookMeta()

    def load(self, book_id: int = 0) -> BookMeta:
        """Parse the Markdown file into a sentinel-tagged paragraph list and paginate.

        If book_id > 0 and a matching struct cache entry exists, restores pages from
        the cache and skips all file parsing.
        Sets self._loaded = True and returns BookMeta with title derived from the filename stem.
        """
        if book_id > 0:
            from storage import struct_cache
            import config
            font_size   = config.get("reader", "font_size",   20)
            font_family = config.get("reader", "font_family", "serif")
            cached = struct_cache.get(book_id, font_size, font_family)
            if cached:
                self._meta.title  = cached["title"]
                self._meta.author = cached["author"]
                self._meta.format = cached["format"]
                self._pages       = cached["pages"]
                self._loaded = True
                log.debug("Struct cache hit: %s (%d pages, %dpt %s)",
                          self._meta.title, len(self._pages), font_size, font_family)
                return self._meta

        import config
        p = Path(self.path)
        # Derive a readable title from the filename
        title = p.stem.replace("-", " ").replace("_", " ")
        self._meta.title = title[:1].upper() + title[1:] if title else p.name
        self._meta.format = "MD"

        raw = p.read_text(encoding="utf-8-sig", errors="replace")
        paragraphs = _md_to_paragraphs(raw)
        font_size   = config.get("reader", "font_size",   20)
        font_family = config.get("reader", "font_family", "serif")
        self._raw_paragraphs = paragraphs
        self._pages = _paginate_paragraphs(paragraphs, font_size=font_size, font_family=font_family)
        self._loaded = True
        log.info("MD loaded: %s — %d pages", self._meta.title, len(self._pages))

        if book_id > 0:
            from storage import struct_cache
            struct_cache.put(book_id, font_size, font_family,
                             {"title": self._meta.title, "author": self._meta.author,
                              "format": self._meta.format},
                             self._pages)
        return self._meta

    def page_count(self) -> int:
        """Return the number of display pages produced by load()."""
        return len(self._pages)

    def get_page(self, page_index: int) -> list[str]:
        """Return the paragraph list for a display page (clamped to valid range)."""
        if not self._loaded:
            raise RuntimeError("Call load() first.")
        idx = max(0, min(page_index, len(self._pages) - 1))
        return self._pages[idx]


# ---------------------------------------------------------------------------
# Markdown → paragraph list
# ---------------------------------------------------------------------------

def _md_to_paragraphs(text: str) -> list[str]:
    """Parse *text* as Markdown and return a flat paragraph list.

    Output uses the same sentinel conventions as epub_reader:
      - Headings: _H1…_H4 prefix + text (with _PAGE_BREAK before h1/h2)
      - Tables: single _TABLE_BLOCK + JSON string (atomic, never split)
      - Horizontal rules: _PAGE_BREAK
      - Everything else: plain strings
    """
    try:
        from markdown_it import MarkdownIt
    except ImportError as exc:
        raise ImportError(
            "markdown-it-py is required for .md files: pip install markdown-it-py"
        ) from exc

    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(text)
    return _walk_tokens(tokens)


def _inline_text(children) -> str:
    """Extract plain text from a list of markdown-it inline child tokens."""
    parts = []
    for tok in (children or []):
        if tok.type in ("text", "code_inline"):
            parts.append(tok.content)
        elif tok.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        # open/close markers (strong, em, link, etc.) are skipped;
        # their text content arrives as 'text' children
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def _walk_tokens(tokens) -> list[str]:
    """Walk the flat markdown-it token stream and build a paragraph list."""
    paragraphs: list[str] = []

    # Ordered-list counter stack: each entry is (kind, counter)
    # kind is "bullet" or "ordered"
    list_stack: list[tuple[str, int]] = []
    next_item_prefix = ""   # bullet/number prefix for next list paragraph
    blockquote_depth = 0    # nesting level inside blockquotes

    i = 0
    while i < len(tokens):
        tok = tokens[i]

        # ── Skip YAML front matter ────────────────────────────────────────
        if tok.type == "front_matter":
            i += 1
            continue

        # ── Headings ─────────────────────────────────────────────────────
        if tok.type == "heading_open":
            tag = tok.tag  # "h1", "h2", …
            # The next token is always 'inline', followed by 'heading_close'
            inline = tokens[i + 1] if i + 1 < len(tokens) else None
            text = _inline_text(inline.children) if (inline and inline.type == "inline") else ""
            if text:
                sentinel, breaks = _HEADING_SENTINEL.get(tag, (None, False))
                if breaks and paragraphs:
                    paragraphs.append(_PAGE_BREAK)
                if sentinel:
                    paragraphs.append(sentinel + text)
                else:
                    # h5/h6: plain text, no visual distinction
                    paragraphs.append(LEFT + text)
            i += 3  # heading_open, inline, heading_close
            continue

        # ── Paragraphs ───────────────────────────────────────────────────
        if tok.type == "paragraph_open":
            inline = tokens[i + 1] if i + 1 < len(tokens) else None
            text = _inline_text(inline.children) if (inline and inline.type == "inline") else ""
            if text:
                in_list = bool(list_stack)
                if next_item_prefix:
                    text = next_item_prefix + text
                    next_item_prefix = ""
                elif blockquote_depth:
                    # GitHub-style alert callout: > [!TYPE]\n> body text.
                    # markdown-it-py joins the type line and body line with a
                    # softbreak (→ space), so text starts with "[!TYPE] body".
                    m = _ALERT_RE.match(text)
                    if m:
                        key = m.group(1).upper()
                        body = text[m.end():].strip()
                        # Emit a single atomic alert sentinel so the renderer
                        # can draw it as a styled callout box.
                        paragraphs.append(
                            _ALERT_BLOCK + json.dumps({"type": key, "body": body})
                        )
                        i += 3
                        continue
                    text = "\u201c" + text  # plain blockquote visual indent
                paragraphs.append(LEFT + text if in_list else text)
            i += 3  # paragraph_open, inline, paragraph_close
            continue

        # ── Fenced / indented code blocks ────────────────────────────────
        if tok.type in ("fence", "code_block"):
            lang = (tok.info or "").strip()
            # rstrip() strips the trailing \n that markdown-it-py always appends
            # to token.content; splitlines() then has no spurious trailing entry.
            lines = tok.content.rstrip().splitlines()
            # Drop any remaining trailing blank lines (belt-and-suspenders).
            while lines and not lines[-1].strip():
                lines.pop()
            if lines:
                header = f"[{lang}]" if lang else "[code]"
                paragraphs.append(LEFT + header)
                for line in lines:
                    line = line.rstrip()
                    # Preserve intentional blank lines within the block.
                    # U+200C (zero-width non-joiner) is not whitespace per
                    # Python str.strip(), so it survives the final filter and
                    # renders invisibly — producing a blank line height gap.
                    paragraphs.append(LEFT + ("  " + line if line else "\u200c"))
            i += 1
            continue

        # ── Horizontal rule → page break ─────────────────────────────────
        if tok.type == "hr":
            paragraphs.append(_PAGE_BREAK)
            i += 1
            continue

        # ── Lists ────────────────────────────────────────────────────────
        if tok.type == "bullet_list_open":
            list_stack.append(("bullet", 0))
            i += 1
            continue

        if tok.type == "ordered_list_open":
            list_stack.append(("ordered", 0))
            i += 1
            continue

        if tok.type in ("bullet_list_close", "ordered_list_close"):
            if list_stack:
                list_stack.pop()
            i += 1
            continue

        if tok.type == "list_item_open":
            if list_stack:
                kind, counter = list_stack[-1]
                if kind == "ordered":
                    counter += 1
                    list_stack[-1] = (kind, counter)
                    next_item_prefix = f"{counter}. "
                else:
                    next_item_prefix = "\u2022 "
            i += 1
            continue

        if tok.type == "list_item_close":
            # Prefix consumed when first paragraph inside item was processed;
            # reset in case the item had no paragraph (e.g. tight list).
            next_item_prefix = ""
            i += 1
            continue

        # ── Blockquotes ──────────────────────────────────────────────────
        if tok.type == "blockquote_open":
            blockquote_depth += 1
            i += 1
            continue

        if tok.type == "blockquote_close":
            blockquote_depth = max(0, blockquote_depth - 1)
            i += 1
            continue

        # ── Tables ───────────────────────────────────────────────────────
        if tok.type == "table_open":
            rows: list[tuple[bool, list[str]]] = []
            current_row: list[str] = []
            in_header = False
            j = i + 1
            while j < len(tokens) and tokens[j].type != "table_close":
                t = tokens[j]
                if t.type == "thead_open":
                    in_header = True
                elif t.type == "tbody_open":
                    in_header = False
                elif t.type == "tr_open":
                    current_row = []
                elif t.type == "tr_close":
                    if current_row:
                        rows.append((in_header, current_row[:]))
                elif t.type in ("th_open", "td_open"):
                    # The inline token with cell content immediately follows
                    if j + 1 < len(tokens) and tokens[j + 1].type == "inline":
                        current_row.append(_inline_text(tokens[j + 1].children))
                        j += 1  # consumed the inline; th/td_close is next
                j += 1
            # Serialize the whole table as a single JSON block paragraph
            headers: list[str] = []
            body: list[list[str]] = []
            for is_header, cells in rows:
                if is_header:
                    headers = cells
                else:
                    body.append(cells)
            paragraphs.append(_TABLE_BLOCK + json.dumps({"headers": headers, "rows": body}))
            i = j + 1  # resume after table_close
            continue

        # ── HTML blocks (strip tags, keep text) ──────────────────────────
        if tok.type == "html_block":
            text = re.sub(r"<[^>]+>", " ", tok.content)
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                paragraphs.append(text)
            i += 1
            continue

        i += 1

    # Drop blank strings; keep _PAGE_BREAK sentinels
    return [p for p in paragraphs if p == _PAGE_BREAK or p.strip()]
