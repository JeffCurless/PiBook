"""Pagination shared by all text formats.

Defines the sentinel-tagged paragraph format the readers produce, and splits such
paragraph lists into display pages.  The renderer imports the same sentinels and
layout constants, so page breaks decided here match what it draws.
"""

import json
import logging
import math
import re
from collections import deque
from typing import Optional

from PIL import ImageFont

import config
import text_style

log = logging.getLogger(__name__)

# Sentinel to force a page break at this position (used before major headings)
PAGE_BREAK = "\x00PAGEBREAK\x00"

# Heading sentinels — prefix appended to heading text so both the paginator and
# the renderer know to use a bold, larger font for that paragraph.
H1 = "\x00H1\x00"
H2 = "\x00H2\x00"
H3 = "\x00H3\x00"
H4 = "\x00H4\x00"
HEADING_TAGS = {"h1": H1, "h2": H2, "h3": H3, "h4": H4}
# Font-size delta (points) per heading level
HEADING_DELTAS = {H1: 8, H2: 5, H3: 3, H4: 1}

# Table block sentinel — the entire table is serialized as a single JSON
# paragraph so the paginator and renderer treat it as an atomic unit.
# Format: TABLE_BLOCK + json.dumps({"headers": [...], "rows": [[...], ...]})
TABLE_BLOCK = "\x00TABLE\x00"

# Table layout constants — shared between paginator (height estimation) and
# renderer (drawing), so page-break decisions match what actually gets drawn.
TABLE_FONT_SCALE = 0.80   # monospace pt = body_size * this
TABLE_CELL_PAD_Y = 5      # vertical padding inside each cell (pixels)

# Alert callout sentinel — GFM > [!TYPE] blocks (from md_reader).
# Format: ALERT_BLOCK + json.dumps({"type": "NOTE", "body": "..."})
# Treated as atomic (never split across pages), like a table block.
ALERT_BLOCK = "\x00ALERT\x00"
ALERT_PAD_Y = 8     # vertical padding inside alert box (top and bottom)
ALERT_PAD_X = 10    # horizontal padding after the left border
ALERT_BORDER_W = 4  # left accent bar width

# A paragraph made only of ornament characters ("* * *", "---") is a scene break.
_SCENE_BREAK = re.compile(r"[\s*#~\u2022\u00b7\u2014\u2013-]{1,15}")


def _load_metrics_font(
    font_size: int, family: str = "serif", bold: bool = False
) -> Optional[ImageFont.FreeTypeFont]:
    """Load a font at font_size for line-count measurement, or None on failure."""
    try:
        return ImageFont.truetype(config.resolve_font(family, bold=bold), font_size)
    except (OSError, RuntimeError):
        return None


def _split_paragraph(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int,
                     word_cache: dict[str, float], first_indent: int = 0) -> tuple[str, str]:
    """Split text after at most max_lines of word-wrapped content.

    Returns (first_part, remainder).  If all text fits within max_lines the
    remainder is an empty string.  Uses the same word_cache as the other
    helpers so no extra font measurements are needed.
    """
    words = text.split()
    if not words:
        return ("", "")

    space_w = word_cache.get("\x00space\x00")
    if space_w is None:
        space_w = font.getlength(" ")
        word_cache["\x00space\x00"] = space_w

    completed_lines = 0
    current_w = 0.0
    started = False

    for i, word in enumerate(words):
        w = word_cache.get(word)
        if w is None:
            w = font.getlength(word)
            word_cache[word] = w

        if not started:
            current_w = first_indent + w
            started = True
        elif current_w + space_w + w <= max_width:
            current_w += space_w + w
        else:
            completed_lines += 1
            if completed_lines >= max_lines:
                return (" ".join(words[:i]), " ".join(words[i:]))
            current_w = w

    return (text, "")  # everything fits


def _count_wrapped_lines(text: str, font: ImageFont.FreeTypeFont, max_width: int,
                         word_cache: dict[str, float], first_indent: int = 0) -> int:
    """Count how many display lines text occupies after word-wrapping.

    Uses a shared word_cache dict to avoid re-measuring the same words across
    thousands of paragraphs — common words like 'the' only get measured once.
    Uses the same per-word summation as renderer._wrap_text so wrap points
    are identical at both stages.
    """
    words = text.split()
    if not words:
        return 1

    space_w = word_cache.get("\x00space\x00")
    if space_w is None:
        space_w = font.getlength(" ")
        word_cache["\x00space\x00"] = space_w

    lines = 0
    current_w = 0.0
    started = False

    for word in words:
        w = word_cache.get(word)
        if w is None:
            w = font.getlength(word)
            word_cache[word] = w
        if not started:
            current_w = first_indent + w
            started = True
        elif current_w + space_w + w <= max_width:
            current_w += space_w + w
        else:
            lines += 1
            current_w = w

    lines += 1  # final line
    return max(1, lines)


def paginate(  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    paragraphs: list[str],
    *,
    font_size: Optional[int] = None,
    font_family: Optional[str] = None,
) -> list[list[str]]:
    """Split a flat list of paragraphs into display-page-sized chunks.

    Uses pixel-accurate word-wrap (same algorithm as renderer._wrap_text) so
    that the page boundaries here match what the renderer actually draws.

    font_size and font_family default to the current config values if not given;
    background pre-pagination passes explicit values.

    Also settles each paragraph's style (see text_style): scene breaks are centered,
    and the first paragraph after a heading or break loses its indent.
    """
    if font_size is None:
        font_size = config.get("reader", "font_size", 20)
    if font_family is None:
        font_family = config.get("reader", "font_family", "serif")
    line_spacing = config.get("reader", "line_spacing", 1.4)
    margin_top = config.get("reader", "margin_top", 25)
    margin_bottom = config.get("reader", "margin_bottom", 40)
    margin_x = config.get("reader", "margin_x", 30)

    usable_h = config.DISPLAY_HEIGHT - margin_top - margin_bottom
    usable_w = config.DISPLAY_WIDTH - 2 * margin_x
    line_h = int(font_size * line_spacing)
    gap_h = int(line_h * 0.2)    # matches renderer paragraph gap
    blank_h = int(line_h * 0.5)  # matches renderer blank-paragraph gap

    font = _load_metrics_font(font_size, font_family)

    log.debug(
        "PAGINATOR: display=%dx%d font=%dpt family=%s line_h=%d usable=%dx%d "
        "gap_h=%d blank_h=%d font_loaded=%s",
        config.DISPLAY_WIDTH, config.DISPLAY_HEIGHT,
        font_size, font_family, line_h, usable_w, usable_h,
        gap_h, blank_h, font is not None,
    )

    word_cache: dict[str, float] = {}  # shared across all paragraphs — avoids re-measuring repeated words
    # heading pt size → (bold font, word cache)
    heading_metrics: dict[int, tuple[ImageFont.FreeTypeFont, dict[str, float]]] = {}
    after_break = True  # next body paragraph opens a section, so it is not indented

    queue: deque[str] = deque(paragraphs)
    pages: list[list[str]] = []
    current_page: list[str] = []
    current_h = 0  # tracked in pixels

    while queue:
        original = queue.popleft()

        # Detect heading / table / alert sentinels (all start with NUL byte)
        heading_delta = None
        is_table_block = False
        is_alert_block = False
        flags, para = text_style.parse(original)
        if original and original[0] == "\x00":
            for sentinel, delta in HEADING_DELTAS.items():
                if original.startswith(sentinel):
                    para = original[len(sentinel):]
                    heading_delta = delta
                    break
            else:
                if original.startswith(TABLE_BLOCK):
                    is_table_block = True
                elif original.startswith(ALERT_BLOCK):
                    is_alert_block = True

        if para == PAGE_BREAK:
            if current_page:
                pages.append(current_page)
                current_page = []
                current_h = 0
            after_break = True
            continue

        is_body = not (heading_delta is not None or is_table_block or is_alert_block)
        if is_body and not flags and para.strip():
            if _SCENE_BREAK.fullmatch(para):
                flags = "c"
            elif after_break:
                flags = "n"
            original = text_style.styled(para, flags)
        indent = text_style.first_line_indent(flags, font_size) if is_body else 0

        if is_table_block:
            # Estimate table height: (header + data rows) × row_h.
            # Uses the same constants as renderer._draw_table for accuracy.
            try:
                tdata = json.loads(original[len(TABLE_BLOCK):])
                n_rows = len(tdata.get("rows", [])) + (1 if tdata.get("headers") else 0)
            except (ValueError, AttributeError):
                n_rows = 3
            mono_pt = max(8, int(font_size * TABLE_FONT_SCALE))
            row_h = int(mono_pt * line_spacing) + 2 * TABLE_CELL_PAD_Y
            para_h = n_rows * row_h + gap_h
        elif is_alert_block:
            # Estimate alert height: title line + body lines + top/bottom padding.
            # Body wraps in text_w minus border (4px) minus inner padding (10px).
            try:
                adata = json.loads(original[len(ALERT_BLOCK):])
                body = adata.get("body", "")
            except (ValueError, AttributeError):
                body = ""
            inner_w = usable_w - ALERT_BORDER_W - ALERT_PAD_X
            if font and body:
                n_body = _count_wrapped_lines(body, font, inner_w, word_cache)
            elif body:
                avg_cw = font_size * 0.6
                n_body = max(1, math.ceil(len(body) / max(1, int(inner_w / avg_cw))))
            else:
                n_body = 0
            para_h = 2 * ALERT_PAD_Y + line_h + n_body * line_h + gap_h
        elif not para.strip():
            para_h = blank_h
        elif font is not None:
            if heading_delta is not None:
                # Measured in bold with the renderer's heading gap, so the text
                # below a heading is not pushed past the bottom margin.
                h_size = font_size + heading_delta
                if h_size not in heading_metrics:
                    heading_metrics[h_size] = (
                        _load_metrics_font(h_size, font_family, bold=True) or font, {})
                h_font, h_cache = heading_metrics[h_size]
                h_line_h = int(h_size * line_spacing)
                n_lines = _count_wrapped_lines(para, h_font, usable_w, h_cache)
                para_h = n_lines * h_line_h + int(h_line_h * 0.3)
            else:
                n_lines = _count_wrapped_lines(para, font, usable_w, word_cache, indent)
                para_h = n_lines * line_h + gap_h
        else:
            avg_char_w = font_size * 0.6
            chars_per_line = max(10, int(usable_w / avg_char_w))
            n_lines = max(1, math.ceil(len(para) / chars_per_line))
            para_h = n_lines * line_h + gap_h

        fits = current_h + para_h <= usable_h
        can_split = is_body and bool(para.strip())

        if fits or (not current_page and not (can_split and font)):
            # Fits on current page (or page is empty and it can't be split — must take it).
            # Text taller than a whole page is split below, or its tail would never be drawn.
            current_page.append(original)  # preserve sentinel prefix for renderer
            current_h += para_h
            after_break = heading_delta is not None or "c" in flags
        elif heading_delta is not None or is_table_block or is_alert_block:
            # Don't split headings, table blocks, or alert callouts across pages — flush and retry
            pages.append(current_page)
            current_page = []
            current_h = 0
            queue.appendleft(original)  # push back with sentinel intact
        elif can_split and font:
            # Doesn't fit — split: fill remaining lines on this page, rest on next
            remaining_h = usable_h - current_h
            lines_fit = max(0 if current_page else 1, (remaining_h - gap_h) // line_h)
            if lines_fit > 0:
                first, rest = _split_paragraph(para, font, usable_w, lines_fit, word_cache, indent)
                if first:
                    current_page.append(text_style.styled(first, flags + "j" if rest else flags))
                after_break = "c" in flags
                pages.append(current_page)
                current_page = []
                current_h = 0
                if rest:
                    # Continuation lines are flush left, not indented like a new paragraph
                    if not set(flags) & set("lcn"):
                        flags += "n"
                    # Re-process the remainder at the top of the next page
                    queue.appendleft(text_style.styled(rest, flags))
            else:
                # No room for even one line — flush and retry on fresh page
                pages.append(current_page)
                current_page = []
                current_h = 0
                queue.appendleft(original)
        else:
            # Blank paragraph overflow or no font — flush and carry over
            pages.append(current_page)
            current_page = [original]
            current_h = para_h

    if current_page:
        pages.append(current_page)

    return pages if pages else [[]]
