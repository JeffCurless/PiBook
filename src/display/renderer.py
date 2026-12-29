"""PIL-based page renderer for PiBook.

Converts book content (text strings or images) into 480×800 PIL Images
(portrait canvas).  uc8179_driver rotates each image −90° to 800×480 for the
physical UC8179 panel before writing to hardware.
"""

import functools
import json
import logging
from PIL import Image, ImageDraw, ImageFont

import config
import text_style

log = logging.getLogger(__name__)

# UI color palette. Renderer produces RGB images; uc8179_driver converts to 1-bit monochrome.
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
DARK_GRAY = (80, 80, 80)
LIGHT_GRAY = (200, 200, 200)

# UI metrics
PROGRESS_BAR_H = 6
STATUS_H = 22   # height of the status line at bottom


# Heading sentinel prefixes emitted by epub_reader._paginate_paragraphs().
# Font-size delta (points above body size) for each heading level.
_HEADING_DELTAS = {"\x00H1\x00": 8, "\x00H2\x00": 5, "\x00H3\x00": 3, "\x00H4\x00": 1}

# Table sentinel and layout constants — must match epub_reader._TABLE_* values
# so the paginator's row-height estimate agrees with what _draw_table draws.
_TABLE_BLOCK = "\x00TABLE\x00"
_TABLE_FONT_SCALE = 0.80   # monospace pt = body_size * this
_TABLE_CELL_PAD_Y = 5      # vertical padding inside each cell (pixels)

# Alert callout sentinel — must match epub_reader._ALERT_* values.
_ALERT_BLOCK = "\x00ALERT\x00"
_ALERT_PAD_Y = 8    # vertical padding inside box (top and bottom)
_ALERT_PAD_X = 10   # horizontal padding after the left border
_ALERT_BORDER_W = 4  # left colored border width

# Alert type → (border/title RGB color, display label).
# Colors are thresholded to black/white by uc8179_driver for the 1-bit UC8179 panel.
_ALERT_STYLES: dict[str, tuple[tuple[int, int, int], str]] = {
    "NOTE":      ((30,  90, 210), "Note"),
    "TIP":       ((30, 150,  60), "Tip"),
    "IMPORTANT": ((180,  80,   0), "Important"),
    "WARNING":   ((190, 140,   0), "Warning"),
    "CAUTION":   ((200,  30,  30), "Caution"),
}


@functools.lru_cache(maxsize=32)
def _load_font(size: int, family: str = "serif", bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load a TrueType font at size pt for the given family/weight; falls back to PIL default on failure."""
    try:
        path = config.resolve_font(family, bold=bold)
        return ImageFont.truetype(path, size)
    except Exception as e:
        log.warning("TrueType font unavailable (%s), using default.", e)
        return ImageFont.load_default()


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int,
               first_indent: int = 0) -> list[str]:
    """Word-wrap text to fit within max_width pixels (first line shorter by first_indent).

    Uses per-word width summation (word_w + space_w + next_word_w) to match
    the paginator's algorithm exactly, so line breaks are identical at both
    stages and the rendered output matches what was paginated.
    """
    words = text.split()
    if not words:
        return [""]
    space_w = font.getlength(" ")
    lines = []
    current_words: list[str] = []
    current_w = 0.0
    for word in words:
        w = font.getlength(word)
        if not current_words:
            current_words = [word]
            current_w = first_indent + w
        elif current_w + space_w + w <= max_width:
            current_words.append(word)
            current_w += space_w + w
        else:
            lines.append(" ".join(current_words))
            current_words = [word]
            current_w = w
    if current_words:
        lines.append(" ".join(current_words))
    return lines or [""]


# Widest word gap justification may produce, in ems. Lines needing more (few
# long words) are left ragged rather than drawn with holes in them.
_MAX_JUSTIFIED_GAP_EM = 1.2


def _draw_justified(draw: ImageDraw.ImageDraw, x: int, y: int, line: str,
                    font: ImageFont.FreeTypeFont, width: int) -> None:
    """Draw line stretched to exactly width pixels by widening its word gaps."""
    words = line.split()
    widths = [font.getlength(w) for w in words]
    gap = (width - sum(widths)) / (len(words) - 1) if len(words) > 1 else 0
    if not 0 < gap <= font.size * _MAX_JUSTIFIED_GAP_EM:
        draw.text((x, y), line, font=font, fill=BLACK)
        return
    pos = float(x)
    for word, w in zip(words, widths):
        draw.text((round(pos), y), word, font=font, fill=BLACK)
        pos += w + gap


def _draw_centered(draw: ImageDraw.ImageDraw, x: int, y: int, line: str,
                   font: ImageFont.FreeTypeFont, width: int) -> None:
    """Draw line centered within width pixels."""
    offset = max(0, round((width - font.getlength(line)) / 2))
    draw.text((x + offset, y), line, font=font, fill=BLACK)


def _draw_paragraph(draw: ImageDraw.ImageDraw, para: str, font: ImageFont.FreeTypeFont,
                    font_size: int, x: int, y: int, width: int, line_h: int,
                    max_y: int) -> tuple[int, int, bool]:
    """Draw a body paragraph in its text_style. Returns (y, lines drawn, clipped)."""
    flags, text = text_style.parse(para)
    indent = text_style.first_line_indent(flags, font_size)
    lines = _wrap_text(text, font, width, indent)
    for i, line in enumerate(lines):
        if y + line_h > max_y:
            return y, i, True
        dx = indent if i == 0 else 0
        is_last = i == len(lines) - 1
        if "c" in flags:
            _draw_centered(draw, x, y, line, font, width)
        elif "l" in flags or (is_last and "j" not in flags):
            draw.text((x + dx, y), line, font=font, fill=BLACK)
        else:
            _draw_justified(draw, x + dx, y, line, font, width - dx)
        y += line_h
    return y, len(lines), False



def _draw_table(
    draw: ImageDraw.ImageDraw,
    data: dict,
    mono_font: ImageFont.FreeTypeFont,
    mx: int,
    y: int,
    text_w: int,
    max_y: int,
) -> int:
    """Draw a table grid. Returns y after the table (including a small gap)."""
    CELL_PAD_X = 7
    CELL_PAD_Y = _TABLE_CELL_PAD_Y

    headers = data.get("headers", [])
    rows = data.get("rows", [])
    all_rows: list[tuple[bool, list[str]]] = (
        ([(True, headers)] if headers else []) + [(False, r) for r in rows]
    )
    if not all_rows:
        return y

    n_cols = max(len(r) for _, r in all_rows)

    # Measure row height from font metrics
    bbox = mono_font.getbbox("Ay")
    char_h = bbox[3] - bbox[1]
    row_h = char_h + 2 * CELL_PAD_Y

    # Determine column widths: widest content in each column
    col_widths = []
    for c in range(n_cols):
        max_w = 0
        for _, row in all_rows:
            cell = row[c] if c < len(row) else ""
            w = mono_font.getlength(cell)
            if w > max_w:
                max_w = w
        col_widths.append(int(max_w) + 2 * CELL_PAD_X)

    # Scale down proportionally if wider than available text area
    total_w = sum(col_widths)
    if total_w > text_w:
        scale = text_w / total_w
        col_widths = [max(12, int(w * scale)) for w in col_widths]

    for is_header, row in all_rows:
        if y + row_h > max_y:
            break

        bg = BLACK if is_header else WHITE
        fg = WHITE if is_header else BLACK

        x = mx
        for c, col_w in enumerate(col_widths):
            cell = row[c] if c < len(row) else ""
            # Cell background + border
            draw.rectangle([x, y, x + col_w, y + row_h], fill=bg, outline=BLACK)
            # Clip cell text to fit within the column
            while cell and mono_font.getlength(cell) > col_w - 2 * CELL_PAD_X:
                cell = cell[:-1]
            draw.text((x + CELL_PAD_X, y + CELL_PAD_Y), cell, font=mono_font, fill=fg)
            x += col_w

        y += row_h

    return y + 4  # small gap after table


def _draw_alert(
    draw: ImageDraw.ImageDraw,
    data: dict,
    body_font: ImageFont.FreeTypeFont,
    bold_font: ImageFont.FreeTypeFont,
    mx: int,
    y: int,
    text_w: int,
    max_y: int,
    line_h: int,
    gap_h: int,
) -> int:
    """Draw a GitHub-style alert callout box. Returns y after the box + gap."""
    alert_type = data.get("type", "NOTE").upper()
    body = data.get("body", "")
    color, label = _ALERT_STYLES.get(alert_type, (BLACK, alert_type.capitalize()))

    inner_w = text_w - _ALERT_BORDER_W - _ALERT_PAD_X
    body_lines = _wrap_text(body, body_font, inner_w) if body else []

    total_h = _ALERT_PAD_Y + line_h + (len(body_lines) * line_h if body_lines else 0) + _ALERT_PAD_Y

    if y + total_h > max_y:
        return y  # not enough room on this page — skip

    # Background box with light border
    draw.rectangle([mx, y, mx + text_w, y + total_h], fill=WHITE, outline=LIGHT_GRAY)
    # Left colored accent bar
    draw.rectangle([mx, y, mx + _ALERT_BORDER_W, y + total_h], fill=color)

    title_x = mx + _ALERT_BORDER_W + _ALERT_PAD_X
    # Title in bold, colored to match the accent bar
    draw.text((title_x, y + _ALERT_PAD_Y), label, font=bold_font, fill=color)

    # Body text below the title
    by = y + _ALERT_PAD_Y + line_h
    for line in body_lines:
        if by + line_h > y + total_h:
            break
        draw.text((title_x, by), line, font=body_font, fill=BLACK)
        by += line_h

    return y + total_h + gap_h


def render_text_page(
    paragraphs: list[str],
    page_num: int,
    total_pages: int,
    title: str = "",
    font_size: int = None,
    font_family: str = None,
) -> Image.Image:
    """Render a list of paragraph strings onto a 480×800 image.

    Args:
        paragraphs: Pre-split paragraphs for this page.
        page_num: Current page number (1-based).
        total_pages: Total pages in the book.
        title: Book title (shown in status bar).
        font_size: Override font size from config.
        font_family: Override font family from config.

    Returns:
        480×800 RGB PIL Image (portrait canvas; uc8179_driver rotates to hardware orientation).
    """
    if font_size is None:
        font_size = config.get("reader", "font_size", 20)
    if font_family is None:
        font_family = config.get("reader", "font_family", "serif")

    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT
    mx = config.get("reader", "margin_x", 30)
    mt = config.get("reader", "margin_top", 25)
    mb = config.get("reader", "margin_bottom", 40)
    line_spacing = config.get("reader", "line_spacing", 1.4)

    img = Image.new("RGB", (W, H), WHITE)
    draw = ImageDraw.Draw(img)

    body_font = _load_font(font_size, font_family)
    status_font = _load_font(15, "sans")

    text_w = W - 2 * mx
    line_h = int(font_size * line_spacing)
    y = mt

    paras_drawn = 0
    lines_drawn = 0
    paras_clipped = 0
    _hfont_cache: dict = {}  # heading font objects, keyed by pt size (loaded lazily)
    _mono_font: ImageFont.FreeTypeFont | None = None   # loaded on first table block
    _alert_bold_font: ImageFont.FreeTypeFont | None = None  # loaded on first alert

    for para in paragraphs:
        # Detect and strip heading/table/alert sentinels (all begin with NUL)
        heading_delta = None
        is_table_block = False
        is_alert_block = False
        if para and para[0] == "\x00":
            for sentinel, delta in _HEADING_DELTAS.items():
                if para.startswith(sentinel):
                    para = para[len(sentinel):]
                    heading_delta = delta
                    break
            else:
                if para.startswith(_TABLE_BLOCK):
                    is_table_block = True
                elif para.startswith(_ALERT_BLOCK):
                    is_alert_block = True

        # ── Alert callout block ───────────────────────────────────────────
        if is_alert_block:
            if _alert_bold_font is None:
                _alert_bold_font = _load_font(font_size, font_family, bold=True)
            try:
                adata = json.loads(para[len(_ALERT_BLOCK):])
            except Exception:
                adata = {}
            gap_h = int(line_h * 0.2)
            y = _draw_alert(draw, adata, body_font, _alert_bold_font,
                            mx, y, text_w, H - mb, line_h, gap_h)
            paras_drawn += 1
            continue

        # ── Table block ───────────────────────────────────────────────────
        if is_table_block:
            if _mono_font is None:
                mono_pt = max(8, int(font_size * _TABLE_FONT_SCALE))
                _mono_font = _load_font(mono_pt, "mono")
            try:
                tdata = json.loads(para[len(_TABLE_BLOCK):])
            except Exception:
                tdata = {}
            y = _draw_table(draw, tdata, _mono_font, mx, y, text_w, H - mb)
            paras_drawn += 1
            continue

        if heading_delta is not None:
            h_size = font_size + heading_delta
            h_line_h = int(h_size * line_spacing)
            if y + h_line_h > H - mb:
                break
            h_font = _hfont_cache.get(h_size)
            if h_font is None:
                h_font = _load_font(h_size, font_family, bold=True)
                _hfont_cache[h_size] = h_font
            lines = _wrap_text(para, h_font, text_w)
            for line in lines:
                if y + h_line_h > H - mb:
                    paras_clipped += 1
                    break
                _draw_centered(draw, mx, y, line, h_font, text_w)
                y += h_line_h
                lines_drawn += 1
            y += int(h_line_h * 0.3)  # slightly wider gap after heading
            paras_drawn += 1
            continue

        if y + line_h > H - mb:
            break
        if not para.strip():
            y += int(line_h * 0.5)
            continue
        y, n_drawn, clipped = _draw_paragraph(
            draw, para, body_font, font_size, mx, y, text_w, line_h, H - mb)
        lines_drawn += n_drawn
        paras_clipped += clipped  # rare: paragraph taller than the paginator expected
        y += int(line_h * 0.2)  # paragraph gap
        paras_drawn += 1

    log.debug(
        "RENDERER: canvas=%dx%d font=%dpt line_h=%d text_w=%d usable_h=%d "
        "paras_in=%d paras_drawn=%d paras_clipped=%d lines_drawn=%d y_final=%d",
        W, H, font_size, line_h, text_w, H - mt - mb,
        len(paragraphs), paras_drawn, paras_clipped, lines_drawn, y,
    )

    _draw_status_bar(draw, W, H, title, page_num, total_pages, status_font)
    return img


def render_image_page(
    page_image: Image.Image,
    page_num: int,
    total_pages: int,
    title: str = "",
) -> Image.Image:
    """Render a comic/image page scaled to fit the display."""
    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT
    status_font = _load_font(15, "sans")

    canvas = Image.new("RGB", (W, H), WHITE)
    available_h = H - STATUS_H - PROGRESS_BAR_H - 4

    # Scale maintaining aspect ratio
    src_w, src_h = page_image.size
    scale = min(W / src_w, available_h / src_h)
    new_w = int(src_w * scale)
    new_h = int(src_h * scale)
    scaled = page_image.convert("L").convert("RGB").resize((new_w, new_h), Image.LANCZOS)

    # Center horizontally, top-align vertically
    x = (W - new_w) // 2
    canvas.paste(scaled, (x, 0))

    draw = ImageDraw.Draw(canvas)
    _draw_status_bar(draw, W, H, title, page_num, total_pages, status_font)
    return canvas


def render_list_screen(
    items: list[dict],
    selected: int,
    title: str,
    font_size: int = 18,
) -> Image.Image:
    """Render a scrollable list screen (library, TOC, settings).

    Args:
        items: List of dicts with 'title' and optional 'subtitle'.
        selected: Index of the currently highlighted item.
        title: Screen title shown at top.
        font_size: Body font size.
    """
    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT
    img = Image.new("RGB", (W, H), WHITE)
    draw = ImageDraw.Draw(img)

    header_font = _load_font(font_size + 4, "sans", bold=True)
    item_font = _load_font(font_size, "sans")
    sub_font = _load_font(font_size - 4, "sans")

    # Header
    header_h = font_size + 12
    draw.rectangle([0, 0, W, header_h], fill=BLACK)
    draw.text((16, 6), title, font=header_font, fill=WHITE)

    item_h = font_size + (font_size - 4) + 14  # title + subtitle + padding
    y = header_h + 4

    for i, item in enumerate(items):
        if y + item_h > H - 2:
            break
        if i == selected:
            draw.rectangle([4, y, W - 4, y + item_h], fill=LIGHT_GRAY, outline=DARK_GRAY)
        draw.text((16, y + 4), item.get("title", ""), font=item_font, fill=BLACK)
        if "subtitle" in item:
            draw.text((16, y + 4 + font_size + 2), item["subtitle"], font=sub_font, fill=DARK_GRAY)
        y += item_h + 2

    return img


def render_sleep_screen() -> Image.Image:
    """Render the sleep screen.

    Displays the configured sleep image scaled to fill the entire display.
    If the file is missing or unreadable the screen is filled solid black.
    """
    W, H = config.DISPLAY_WIDTH, config.DISPLAY_HEIGHT
    canvas = Image.new("RGB", (W, H), BLACK)

    sleep_path = config.resolve_image_path("sleep")
    if sleep_path.exists():
        try:
            img = Image.open(str(sleep_path)).convert("RGB")
            # Scale to fill the display, preserving aspect ratio (crop if needed)
            scale = max(W / img.width, H / img.height)
            new_w = int(img.width * scale)
            new_h = int(img.height * scale)
            img = img.resize((new_w, new_h), Image.LANCZOS)
            # Center-crop to exact display size
            x_off = (new_w - W) // 2
            y_off = (new_h - H) // 2
            img = img.crop((x_off, y_off, x_off + W, y_off + H))
            canvas.paste(img, (0, 0))
        except Exception as e:
            log.warning("Could not load sleep image: %s", e)

    return canvas


def render_home_screen(
    recent_title: str = "",
    web_ip: str = "",
    version: str = "",
) -> Image.Image:
    """Render the home/splash screen.

    Top portion: configured splash image scaled to display width (cropped to fit).
    Bottom strip (~220px): continue-reading hint, button guide, WiFi info.
    """
    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT
    TEXT_STRIP = 220          # pixels reserved at the bottom for text
    IMAGE_H = H - TEXT_STRIP  # image occupies the top portion

    canvas = Image.new("RGB", (W, H), WHITE)
    draw = ImageDraw.Draw(canvas)

    sub_font = _load_font(18, "sans")
    hint_font = _load_font(16, "sans")

    # ── Splash image ─────────────────────────────────────────────────────────
    splash_path = config.resolve_image_path("splash")
    if splash_path.exists():
        try:
            splash = Image.open(str(splash_path)).convert("RGB")
            # Scale to full display width, preserve aspect ratio
            scale = W / splash.width
            scaled_h = int(splash.height * scale)
            splash = splash.resize((W, scaled_h), Image.LANCZOS)
            # Crop to IMAGE_H (show top of image)
            splash = splash.crop((0, 0, W, min(IMAGE_H, scaled_h)))
            canvas.paste(splash, (0, 0))
        except Exception as e:
            log.warning("Could not load splash image: %s", e)

    # ── Separator ─────────────────────────────────────────────────────────────
    sep_y = IMAGE_H
    draw.line([0, sep_y, W, sep_y], fill=DARK_GRAY, width=1)

    # ── Bottom text strip ─────────────────────────────────────────────────────
    y = sep_y + 10

    if recent_title:
        draw.text((16, y), "Continue reading:", font=hint_font, fill=BLACK)
        y += 18
        draw.text((16, y), recent_title[:45], font=sub_font, fill=BLACK)
        y += 26
        draw.text((16, y), "NEXT  →  resume", font=hint_font, fill=BLACK)
        y += 22
    else:
        y += 4

    draw.text((16, y), "SELECT  →  Library", font=hint_font, fill=BLACK)
    y += 20
    draw.text((16, y), "BACK    →  Settings", font=hint_font, fill=BLACK)

    # WiFi info — right-aligned in the bottom strip
    if web_ip:
        wifi_text = f"http://{web_ip}:{config.WEB_PORT}"
        tw = hint_font.getlength(wifi_text)
        draw.text((W - tw - 12, sep_y + 10), wifi_text, font=hint_font, fill=BLACK)

    if version:
        ver_font = _load_font(12, "sans")
        ver_text = f"v{version}"
        tw = ver_font.getlength(ver_text)
        draw.text((W - tw - 12, H - 16), ver_text, font=ver_font, fill=DARK_GRAY)

    return canvas


_PREVIEW_HEADING = "PiBook"
_PREVIEW_BODY = [
    "A full-featured, open source eReader built on a Raspberry Pi Zero 2 W and an Adafruit 6396 7.5\u201d monochrome eInk display (UC8179). Designed as a community alternative to proprietary devices like the Kindle \u2014 hackable, extensible, and free.",
    "A comfortable font makes long reading sessions effortless. Choose the size and family that works best for your eyes.",
]
FONT_SIZES = [16, 18, 20, 22, 24, 28]


def render_font_preview(font_size: int, font_family: str) -> Image.Image:
    """Render a font preview screen with a sample heading and body text in the given font settings.

    Shows the font size and family label in the header bar, navigation hints below,
    and sample PiBook description text so the user can judge readability before applying.
    """
    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT
    mx = config.get("reader", "margin_x", 30)
    line_spacing = config.get("reader", "line_spacing", 1.4)

    img = Image.new("RGB", (W, H), WHITE)
    draw = ImageDraw.Draw(img)

    ui_font = _load_font(15, "sans")
    hint_font = _load_font(13, "sans")
    body_font = _load_font(font_size, font_family)
    heading_font = _load_font(font_size + 5, font_family, bold=True)

    # ── Header bar ─────────────────────────────────────────────────────────
    header_h = 28
    draw.rectangle([0, 0, W, header_h], fill=BLACK)
    draw.text((16, 6), "Font Preview", font=ui_font, fill=WHITE)
    label = f"{font_size}pt \u2022 {font_family.title()}"
    lw = ui_font.getlength(label)
    draw.text((W - lw - 16, 6), label, font=ui_font, fill=WHITE)

    # ── Navigation hints ────────────────────────────────────────────────────
    hint_y = header_h + 5
    hints = "PREV: smaller   NEXT: larger   SELECT: serif/sans   BACK: apply"
    draw.text((mx, hint_y), hints, font=hint_font, fill=DARK_GRAY)

    sep_y = hint_y + 18
    draw.line([0, sep_y, W, sep_y], fill=LIGHT_GRAY, width=1)

    # ── Sample text ─────────────────────────────────────────────────────────
    text_w = W - 2 * mx
    line_h = int(font_size * line_spacing)
    heading_line_h = int((font_size + 5) * line_spacing)
    y = sep_y + 12

    # Heading (bold)
    if y + heading_line_h <= H - 10:
        _draw_centered(draw, mx, y, _PREVIEW_HEADING, heading_font, text_w)
        y += heading_line_h + int(line_h * 0.4)

    # Body paragraphs
    for i, para in enumerate(_PREVIEW_BODY):
        if y + line_h > H - 10:
            break
        para = text_style.styled(para, "n" if i == 0 else "")
        y, _, _ = _draw_paragraph(
            draw, para, body_font, font_size, mx, y, text_w, line_h, H - 10)
        y += int(line_h * 0.3)

    return img


def _render_qr(url: str, size: int) -> "Optional[Image.Image]":
    """Render a QR code for url at the given pixel size, or None on failure."""
    try:
        import qrcode  # type: ignore
        qr = qrcode.make(url)
        return qr.resize((size, size), Image.NEAREST).convert("RGB")
    except Exception:
        return None


def render_wifi_setup(
    mode: str,
    ssid: str = "",
    ip: str = "",
    password: str = "",
    web_port: int = 8080,
) -> Image.Image:
    """Render the WiFi configuration screen.

    Args:
        mode: "online" | "hotspot" | "no_nmcli"
        ssid:     Current or hotspot SSID.
        ip:       Device IP (online) or hotspot IP (hotspot).
        password: Hotspot password (hotspot mode only).
        web_port: Flask web server port.
    """
    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT

    img = Image.new("RGB", (W, H), WHITE)
    draw = ImageDraw.Draw(img)

    font = _load_font(16, "sans")
    line_h = 22  # 16pt at standard spacing

    # ── Header bar ─────────────────────────────────────────────────────────
    header_h = 28
    draw.rectangle([0, 0, W, header_h], fill=BLACK)
    draw.text((16, 6), "WiFi Setup", font=font, fill=WHITE)
    mode_label = {"online": "Online", "hotspot": "Hotspot", "no_nmcli": "Unavailable"}.get(mode, mode)
    mw = font.getlength(mode_label)
    draw.text((W - mw - 16, 6), mode_label, font=font, fill=WHITE)

    y = header_h + 14

    # ── Status block ────────────────────────────────────────────────────────
    if mode == "online":
        draw.text((16, y), f"Connected: {ssid}", font=font, fill=BLACK)
        y += line_h
        url = f"http://{ip}:{web_port}/wifi"
        draw.text((16, y), url, font=font, fill=BLACK)
        y += line_h + 8
    elif mode == "hotspot":
        draw.text((16, y), f"Hotspot active: {ssid}", font=font, fill=BLACK)
        y += line_h
        draw.text((16, y), f"Password: {password}", font=font, fill=BLACK)
        y += line_h + 8
        url = f"http://{ip}:{web_port}/wifi"
    else:  # no_nmcli
        draw.text((16, y), "NetworkManager not available", font=font, fill=BLACK)
        y += line_h
        url = ""

    # ── Instructions ────────────────────────────────────────────────────────
    draw.line([0, y, W, y], fill=LIGHT_GRAY, width=1)
    y += 10

    if mode == "online":
        draw.text((16, y), "Visit the URL above on your phone or laptop", font=font, fill=BLACK)
        y += line_h
        draw.text((16, y), "to scan for networks and change your connection.", font=font, fill=BLACK)
        y += line_h + 8
    elif mode == "hotspot":
        draw.text((16, y), f"1. Connect your phone to \"{ssid}\"", font=font, fill=BLACK)
        y += line_h
        draw.text((16, y), f"   Password: {password}", font=font, fill=BLACK)
        y += line_h
        draw.text((16, y), f"2. Visit:  http://{ip}:{web_port}/wifi", font=font, fill=BLACK)
        y += line_h + 8
    else:
        draw.text((16, y), "Install NetworkManager to enable WiFi", font=font, fill=BLACK)
        y += line_h
        draw.text((16, y), "configuration from this menu.", font=font, fill=BLACK)
        y += line_h + 8

    # ── QR code ─────────────────────────────────────────────────────────────
    if url:
        qr_size = 256
        qr = _render_qr(url, qr_size)
        qr_x = (W - qr_size) // 2
        if qr:
            img.paste(qr, (qr_x, y))
        else:
            draw.rectangle([qr_x, y, qr_x + qr_size, y + qr_size], fill=LIGHT_GRAY)
            draw.text((qr_x + 20, y + qr_size // 2 - 8), "QR unavailable", font=font, fill=BLACK)
        y += qr_size + 14

    # ── Button hints ─────────────────────────────────────────────────────────
    if mode == "hotspot":
        draw.text((16, y), "SELECT \u2192 stop hotspot", font=font, fill=BLACK)
        y += line_h
    draw.text((16, y), "BACK \u2192 return to Settings", font=font, fill=BLACK)

    return img


def _draw_status_bar(
    draw: ImageDraw.ImageDraw,
    W: int,
    H: int,
    title: str,
    page_num: int,
    total_pages: int,
    font: ImageFont.FreeTypeFont,
) -> None:
    """Draw the bottom status bar with title, page number, and progress bar."""
    bar_y = H - STATUS_H - PROGRESS_BAR_H - 2

    # Separator line
    draw.line([0, bar_y, W, bar_y], fill=LIGHT_GRAY, width=1)

    # Title (truncated)
    max_title = 50
    display_title = title[:max_title] + "…" if len(title) > max_title else title
    draw.text((8, bar_y + 2), display_title, font=font, fill=BLACK)

    # Page number
    page_str = f"{page_num}/{total_pages}"
    pw = font.getlength(page_str)
    draw.text((W - pw - 8, bar_y + 2), page_str, font=font, fill=BLACK)

    # Progress bar
    if total_pages > 0:
        prog_y = H - PROGRESS_BAR_H - 1
        draw.rectangle([0, prog_y, W, H], fill=LIGHT_GRAY)
        filled = int(W * page_num / total_pages)
        draw.rectangle([0, prog_y, filled, H], fill=BLACK)
