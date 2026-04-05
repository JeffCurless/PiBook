"""PIL-based page renderer for PiBook.

Converts book content (text strings or images) into 800×480 PIL Images
ready to be pushed to the Inky Impression display.
"""

import textwrap
import logging
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

import config

log = logging.getLogger(__name__)

# Palette — Inky Impression 7-color ACeP
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
DARK_GRAY = (80, 80, 80)
LIGHT_GRAY = (200, 200, 200)

# UI metrics
PROGRESS_BAR_H = 6
STATUS_H = 22   # height of the status line at bottom


def _load_font(size: int, family: str = "serif", bold: bool = False) -> ImageFont.FreeTypeFont:
    try:
        path = config.resolve_font(family)
        return ImageFont.truetype(path, size)
    except Exception as e:
        log.warning("TrueType font unavailable (%s), using default.", e)
        return ImageFont.load_default()


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Word-wrap text to fit within max_width pixels.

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
            current_w = w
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


def render_text_page(
    paragraphs: list[str],
    page_num: int,
    total_pages: int,
    title: str = "",
    font_size: int = None,
    font_family: str = None,
) -> Image.Image:
    """Render a list of paragraph strings onto an 800×480 image.

    Args:
        paragraphs: Pre-split paragraphs for this page.
        page_num: Current page number (1-based).
        total_pages: Total pages in the book.
        title: Book title (shown in status bar).
        font_size: Override font size from config.
        font_family: Override font family from config.

    Returns:
        480×800 RGB PIL Image (portrait canvas; inky_driver rotates to hardware orientation).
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
    for para in paragraphs:
        if y + line_h > H - mb:
            break
        if not para.strip():
            y += int(line_h * 0.5)
            continue
        lines = _wrap_text(para, body_font, text_w)
        for line in lines:
            if y + line_h > H - mb:
                paras_clipped += 1  # rare: rounding made paragraph slightly taller than expected
                break
            draw.text((mx, y), line, font=body_font, fill=BLACK)
            y += line_h
            lines_drawn += 1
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


def render_home_screen(
    recent_title: str = "",
    web_ip: str = "",
    usb_mode: bool = False,
) -> Image.Image:
    """Render the home/splash screen.

    Top portion: pibook.jpg scaled to display width (cropped to fit).
    Bottom strip (~220px): continue-reading hint, button guide, WiFi info.
    """
    import os
    W = config.DISPLAY_WIDTH
    H = config.DISPLAY_HEIGHT
    TEXT_STRIP = 220          # pixels reserved at the bottom for text
    IMAGE_H = H - TEXT_STRIP  # image occupies the top portion

    canvas = Image.new("RGB", (W, H), WHITE)
    draw = ImageDraw.Draw(canvas)

    sub_font = _load_font(18, "sans")
    hint_font = _load_font(14, "sans")

    # ── Splash image ─────────────────────────────────────────────────────────
    splash_path = str(config.PROJECT_ROOT / "pibook.jpg")
    if os.path.exists(splash_path):
        try:
            splash = Image.open(splash_path).convert("RGB")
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

    # WiFi / USB info — right-aligned in the bottom strip
    if web_ip:
        wifi_text = f"http://{web_ip}:{config.WEB_PORT}"
        tw = hint_font.getlength(wifi_text)
        draw.text((W - tw - 12, sep_y + 10), wifi_text, font=hint_font, fill=BLACK)
    if usb_mode:
        usb_text = "USB: active"
        tw = hint_font.getlength(usb_text)
        draw.text((W - tw - 12, sep_y + 30), usb_text, font=hint_font, fill=BLACK)

    return canvas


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
