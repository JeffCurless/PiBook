# PiBook — Open Source ePaper eReader

> A full-featured, open source eReader built on a Raspberry Pi Zero 2 W and an Adafruit 6396 7.5" monochrome eInk display (UC8179). Designed as a community alternative to proprietary devices like the Kindle — hackable, extensible, and free.

---

## Table of Contents

1. [Project Goals](#1-project-goals)
2. [Hardware Design](#2-hardware-design)
   - 2.1 [Component Selection Rationale](#21-component-selection-rationale)
   - 2.2 [Bill of Materials](#22-bill-of-materials)
   - 2.3 [GPIO Pinout and Button Wiring](#23-gpio-pinout-and-button-wiring)
   - 2.4 [Power System](#24-power-system)
3. [Software Architecture](#3-software-architecture)
   - 3.1 [System Overview](#31-system-overview)
   - 3.2 [Module Map](#32-module-map)
   - 3.3 [Threading Model](#33-threading-model)
4. [Display System](#4-display-system)
   - 4.1 [The ePaper Constraint](#41-the-epaper-constraint)
   - 4.2 [Display Pipeline](#42-display-pipeline)
   - 4.3 [Renderer Design](#43-renderer-design)
   - 4.4 [Page Cache](#44-page-cache)
5. [Ebook Format Support](#5-ebook-format-support)
   - 5.1 [Format Reader Architecture](#51-format-reader-architecture)
   - 5.2 [Supported Formats](#52-supported-formats)
   - 5.3 [Text Pagination Algorithm](#53-text-pagination-algorithm)
   - 5.4 [Image-Based Content](#54-image-based-content)
6. [User Interface](#6-user-interface)
   - 6.1 [State Machine](#61-state-machine)
   - 6.2 [Screen Designs](#62-screen-designs)
   - 6.3 [Button Behavior](#63-button-behavior)
7. [Storage and Library Management](#7-storage-and-library-management)
   - 7.1 [Database Schema](#71-database-schema)
   - 7.2 [Library Scanning](#72-library-scanning)
   - 7.3 [Reading Position Persistence](#73-reading-position-persistence)
8. [File Transfer](#8-file-transfer)
   - 8.1 [WiFi Web UI](#81-wifi-web-ui)
   - 8.2 [USB Mass Storage](#82-usb-mass-storage)
9. [Power Management](#9-power-management)
10. [Configuration Reference](#10-configuration-reference)
11. [Setup and Installation](#11-setup-and-installation)
    - 11.1 [Prerequisites](#111-prerequisites)
    - 11.2 [Installation Steps](#112-installation-steps)
    - 11.3 [What setup.sh Does](#113-what-setupsh-does)
12. [Development Without Hardware](#12-development-without-hardware)
13. [Project Structure](#13-project-structure)
14. [Dependencies](#14-dependencies)
15. [Extending PiBook](#15-extending-pibook)
16. [Known Limitations and Future Work](#16-known-limitations-and-future-work)
17. [License](#17-license)

---

## 1. Project Goals

PiBook exists to answer a simple question: why should a device that reads text files cost $100 and be controlled by a corporation's ecosystem? An ePaper display, a $15 computer, and open source software can do everything a Kindle does — and more.

**Core design principles:**

- **Open at every layer.** OS, firmware, application, and file formats are all open. No DRM, no accounts, no cloud dependency.
- **Format agnosticism.** Support as many ebook and document formats as practically possible, without requiring the user to convert files first.
- **Minimal hardware, maximal capability.** A 5-button interface is sufficient for a complete eReader experience; every button press should feel purposeful.
- **Hackable by design.** Clean module boundaries, a readable state machine, and a YAML config file mean that a competent Python programmer can meaningfully extend this project in an afternoon.
- **Hardware-independent development.** The entire application runs and is testable on any Linux or macOS machine without an ePaper display or GPIO hardware.

---

## 2. Hardware Design

### 2.1 Component Selection Rationale

**Why Raspberry Pi Zero 2 W and not the Pico?**

The Raspberry Pi Pico is a microcontroller with 264 KB of RAM and a MicroPython runtime. While it can drive an ePaper display, it cannot:

- Run a full Linux OS
- Parse EPUB, PDF, or MOBI files (which require megabytes of RAM and complex libraries)
- Run a WiFi web server
- Execute USB gadget mode via the Linux kernel

The Raspberry Pi Zero 2 W runs a full 64-bit ARM Linux OS with 512 MB of RAM, built-in 802.11n WiFi, and a USB OTG port. It is the minimum viable platform for a feature-complete eReader.

### 2.2 Bill of Materials

*(To be documented)*

### 2.3 GPIO Pinout and Button Wiring

**Button assignments:**

| Button | BCM GPIO | Physical Pin | Connect to GND at |
|--------|----------|--------------|-------------------|
| PREV   | GPIO 5   | Pin 29       | Pin 30            |
| NEXT   | GPIO 6   | Pin 31       | Pin 34            |
| SELECT | GPIO 16  | Pin 36       | Pin 34            |
| BACK   | GPIO 24  | Pin 18       | Pin 25            |
| POWER  | GPIO 26  | Pin 37       | Pin 39            |

All pin assignments are overridable via `config/settings.yaml`.

### 2.4 Power System

The **Adafruit PowerBoost 1000C** sits between the battery and the Pi's 5V rail. It uses a TPS61090 synchronous boost converter (up to 1A output) to step a 3.7V LiPo cell up to the 5V the Pi requires, and includes an on-board LiPo charging circuit (micro-USB input) with load-sharing, so the Pi can run from USB power while the battery charges simultaneously.

The board also breaks out an `EN` pin (pull low to disable the 5V output) and an `LBO` (Low Battery Output, active-low, open-drain) pin, either of which could optionally be wired to a Pi GPIO — neither is currently read or driven by any software.

For a solution with I2C battery-level telemetry and wake-on-alarm, the **PiJuice HAT** from Pi Supply is a direct alternative that adds:
- Battery level monitoring via I2C Python API
- Configurable wake-on-alarm (scheduled power-on)
- Hardware watchdog and auto-shutdown on low battery

The software is structured so that battery monitoring can be added to `src/ui/app.py` without changing any other module.

**Power button behavior:**

| Press duration | Action |
|---------------|--------|
| < 3 seconds   | Toggle sleep / wake |
| ≥ 3 seconds   | Safe system shutdown (`sudo shutdown -h now`) |

---

## 3. Software Architecture

### 3.1 System Overview

PiBook is a single Python application composed of six subsystems that communicate through direct function calls and a shared application state object. There is no message bus, no IPC, and no network protocol between internal components — keeping complexity low and the code readable.

```
┌─────────────────────────────────────────────────────────────┐
│                        main.py                              │
│  (entry point — wires all subsystems, starts threads)       │
└──────┬───────────┬──────────────┬──────────────┬────────────┘
       │           │              │              │
       ▼           ▼              ▼              ▼
  ┌─────────┐ ┌─────────┐ ┌──────────────┐ ┌──────────────┐
  │  ui/    │ │ input/  │ │  transfer/   │ │   storage/   │
  │  app.py │ │buttons  │ │  web_server  │ │  library_db  │
  │(state   │ │(gpiozero│ │  usb_gadget  │ │  page_cache  │
  │machine) │ │/keyboard│ │  wifi_manager│ │              │
  └──┬──────┘ └─────────┘ └──────────────┘ └──────────────┘
     │
     ├── ┌──────────────────────────────────────────┐
     │   │            display/                      │
     │   │  uc8179_driver.py  ←──→  renderer.py       │
     │   │  (hardware I/O)         (PIL composition) │
     │   └──────────────────────────────────────────┘
     │
     └── ┌──────────────────────────────────────────┐
         │             formats/                     │
         │  EPUBReader  PyMuPDFReader  TXTReader     │
         │  RTFReader   MDReader                    │
         │  (+ factory __init__.py)                 │
         └──────────────────────────────────────────┘
```

### 3.2 Module Map

```
src/
├── main.py                 Application entry point
├── config.py               Settings loader and constant exports
│
├── display/
│   ├── uc8179_driver.py      UC8179 eInk display driver (mock-safe)
│   └── renderer.py         Pure PIL rendering functions (no hardware dep.)
│
├── formats/
│   ├── __init__.py         get_reader() factory, SUPPORTED_EXTENSIONS set
│   ├── base.py             BookReader abstract base class + BookMeta dataclass
│   ├── epub_reader.py      EPUB 2/3 reader (ebooklib + BeautifulSoup4)
│   ├── pymupdf_reader.py   Multi-format reader (PDF/MOBI/FB2/CBZ/CBR/XPS)
│   ├── txt_reader.py       Plain text and HTML reader
│   ├── rtf_reader.py       Rich Text Format reader (striprtf)
│   └── md_reader.py        Markdown reader (markdown-it-py)
│
├── storage/
│   ├── library_db.py       SQLite-backed book library and reading state
│   ├── page_cache.py       Disk-backed rendered page cache
│   └── struct_cache.py     Disk-backed parsed/paginated book structure cache
│
├── input/
│   └── buttons.py          GPIO button handler (gpiozero) with keyboard mock
│
├── transfer/
│   ├── web_server.py       Flask web UI for WiFi book transfer
│   ├── usb_gadget.py       USB mass storage gadget management
│   └── wifi_manager.py     NetworkManager wrapper for WiFi and hotspot control
│
└── ui/
    ├── app.py              Main application state machine (App class)
    └── screens/
        └── __init__.py     Empty — reserved, not yet used
```

**Import convention:** `src/` is added to `sys.path` by `main.py`, so all imports are flat (e.g., `import config`, `from display import renderer`). Sub-packages use relative imports internally.

### 3.3 Threading Model

PiBook runs four concurrent threads plus the main thread:

| Thread | Name | Responsibility |
|--------|------|---------------|
| Main | `MainThread` | Blocks on `threading.Event().wait()` after startup |
| Display worker | `display` | Dequeues prepared images and drives the UC8179 hardware (~6.4s full / ~3.7s fast / ~1s partial refresh) |
| Web server | `web-server` | Flask development server on port 8080 |
| Sleep watchdog | `sleep-watchdog` | Polls for inactivity, triggers auto-sleep |
| GPIO (gpiozero) | internal | gpiozero manages its own event threads per button |

`on_prev`/`on_next`/`on_select`/`on_back`/`on_power_short` all acquire `App._lock` (a `threading.Lock`) before modifying application state or triggering a display refresh, preventing race conditions between simultaneous button presses and the sleep watchdog. `on_power_long` (shutdown) is the one exception — it calls `_shutdown()` directly without acquiring the lock, since shutdown must proceed unconditionally regardless of what else is in progress.

The display hardware push takes ~6.4s for a full refresh (~3.7s fast, ~1s partial). `uc8179_driver.async_show()` hands the prepared image off to a background `display` worker thread via a single-slot queue and returns immediately, so button callbacks are never blocked waiting for the ePaper panel to finish refreshing. If a new frame arrives before the previous one completes, the stale pending frame is silently dropped and replaced — only the most recent frame is ever shown.

---

## 4. Display System

### 4.1 The ePaper Constraint

ePaper displays are fundamentally different from LCD or OLED screens. Understanding this shapes every design decision in the display system:

- **1-bit monochrome.** The UC8179 is driven in black/white mode. The renderer produces RGB images using four color constants (BLACK, DARK_GRAY, LIGHT_GRAY, WHITE), which `uc8179_driver` converts to 1-bit via a grayscale threshold at 180: values ≥ 180 become white, values < 180 become black. DARK_GRAY (80) → black; LIGHT_GRAY (200) → white.
- **Refresh modes.** Full refresh (~6.4s) redraws the whole panel via the OTP LUT waveform. Fast (~3.7s) and partial (~1s) modes use a custom 2-phase register LUT for quicker updates; page turns use `fast` and list cursor moves use `partial` automatically, regardless of the `refresh_mode` config default. `auto_full` forces a full refresh after a configurable number of consecutive fast/partial refreshes to prevent ghosting buildup.
- **Persistent display.** The image remains visible indefinitely with zero power draw. This makes ePaper ideal for a device that shows the same page for minutes at a time.
- **Temperature sensitivity.** Refresh times are rated at 25°C. Expect slower refreshes in cold environments.

**Design consequence:** PiBook renders pages eagerly (not lazily) and caches the result to disk. A second button press that would re-request the same page always hits the cache, never the display hardware again.

### 4.2 Display Pipeline

Every screen update follows this pipeline:

```
Button pressed
      │
      ▼
App._handle_*()                    (state machine decides what to show)
      │
      ▼
App._render_current_state()        (selects the right renderer function)
      │
      ├── page_cache.get()          (check disk cache first — ~3ms PNG decode)
      │        │ hit
      │        └───────────────────────────────────────────────┐
      │                                                        │
      │         miss                                           │
      ▼                                                        │
BookReader.get_page(n)             (extract content)           │
      │                                                        │
      ▼                                                        │
renderer.render_text_page()        (compose 480×800 PIL Image) │
   or renderer.render_image_page()                             │
      │                                                        │
      ▼                                                        │
page_cache.put()                   (save PNG to disk)          │
      │                                                        │
      └──────────────── PIL Image ◄─────────────────────────────┘
                             │
                             ▼
                    uc8179_driver.async_show()
                             │
                      rotate + convert + resize
                      (~10-50ms on calling thread)
                             │
                             ▼ enqueue (non-blocking)
                    ┌── display worker thread ──┐
                    │  write DTM1/DTM2 buffers  │
                    │  _epd.update()            │  (~6.4s full / ~3.7s fast / ~1s partial)
                    └───────────────────────────┘

                    Meanwhile, App._start_prerender()
                    renders page N+1 into cache on a
                    daemon thread, ready for the next NEXT press.
```

### 4.3 Renderer Design

`src/display/renderer.py` contains only pure functions — it has no internal state, no hardware dependency, and no side effects beyond returning a PIL Image. This makes it trivially testable and runnable on any machine.

**Render functions:**

| Function | Used for |
|----------|---------|
| `render_text_page(paragraphs, ...)` | Text-based books (EPUB, PDF text, TXT, RTF, MD) |
| `render_image_page(pil_image, ...)` | Comics, scanned PDFs, image-based content |
| `render_list_screen(items, ...)` | Library list, Settings screen |
| `render_home_screen(...)` | Home/splash screen |
| `render_sleep_screen()` | Sleep state display |
| `render_font_preview(font_size, font_family)` | Font preview screen |
| `render_wifi_setup(mode, ...)` | WiFi configuration screen |

**Text layout algorithm** (`render_text_page`):

1. Load TrueType font at the requested size via `PIL.ImageFont.truetype()`
2. For each paragraph, call `_wrap_text()` to measure and word-wrap lines using `font.getlength()` (pixel-accurate, not character-count)
3. Advance `y` by `font_size × line_spacing` per line, plus 40% of line height as a paragraph gap
4. Stop when `y` would exceed `display_height − margin_bottom`
5. Draw the status bar (book title left, page number right) and progress bar (filled black strip at bottom)

**Color palette** — the renderer uses four RGB values. `uc8179_driver` converts the final image to 1-bit via threshold at 180, so the effective display mapping is:

```python
BLACK      = (0,   0,   0)    # body text, headers, progress bar fill → black
WHITE      = (255, 255, 255)  # page background → white
DARK_GRAY  = (80,  80,  80)   # secondary text, separator lines → black (below threshold)
LIGHT_GRAY = (200, 200, 200)  # list selection highlight, progress bar bg → white (above threshold)
```

**Font resolution** — `config.resolve_font()` searches for TrueType fonts in this order:
1. Bundled fonts in `assets/fonts/` (if present)
2. Liberation Serif/Sans from the system font directories
3. FreeSerif/FreeSans
4. DejaVu Serif/Sans
5. Pillow's built-in bitmap default (fallback, no TrueType required)

### 4.4 Page Cache

`src/storage/page_cache.py` stores rendered PIL Images as PNG files on the microSD card, keyed by a 12-character MD5 hash of `"{book_id}_{page_index}_{font_size}_{font_family}_{WIDTHxHEIGHT}"`. Including the display dimensions in the key means the cache auto-invalidates if the display is rotated or resized; including `font_family` means switching between serif and sans always produces a fresh render.

**Why a disk cache rather than a memory cache?**

The Raspberry Pi Zero 2 W has 512 MB of RAM shared between the OS, Python runtime, all loaded libraries, and the running application. A single 480×800 RGB image is 1.15 MB uncompressed. Caching even 20 pages would consume ~23 MB — acceptable, but unnecessary when the microSD card is 1000× cheaper than RAM and the bottleneck is always the ePaper refresh (~6.4s full, ~3.7s fast), not the PNG decode (~3 ms).

The cache is invalidated (cleared entirely) when the font size or family changes. Per-book font settings are remembered in the database, so the correct cache entries are used automatically on re-open.

**Look-ahead pre-rendering:** After every page display, `App._start_prerender()` spawns a daemon thread that renders page N+1 into the cache while the display hardware is busy with the current update (~1-6.4s depending on refresh mode). The next NEXT press is then always a cache hit (~3ms instead of ~50ms).

---

## 5. Ebook Format Support

### 5.1 Format Reader Architecture

All format readers implement the `BookReader` abstract base class from `src/formats/base.py`:

```python
class BookReader(ABC):

    def load(self, book_id: int = 0) -> BookMeta:
        """Parse the book. Must be called before get_page().

        If book_id > 0 and a matching struct_cache entry exists for the
        current font size/family, returns immediately without re-parsing
        or re-paginating the file.
        """

    def page_count(self) -> int:
        """Total display pages after pagination."""

    def get_page(self, page_index: int) -> list[str] | Image.Image:
        """Return paragraphs (text mode) or PIL Image (image mode)."""

    @property
    def is_image_based(self) -> bool:
        """True for comics and scanned PDFs."""

    def close(self) -> None:
        """Release file handles."""
```

`BookMeta` is a dataclass holding `title`, `author`, `format`, `cover` (optional PIL Image), and `toc` (list of `{"title": str, "page": int}` dicts).

**Struct cache:** `src/storage/struct_cache.py` persists each book's parsed/paginated paragraph structure to disk (keyed by book, font size, and font family) under `~/.pibook/cache/struct/`. Every format reader's `load()` checks this cache first — a previously-opened book (or one already pre-paginated in the background, see below) opens in well under a second instead of re-parsing the file. After `library_db.scan_books()` finds new books, a background thread pre-paginates the remaining 11 font/size combinations for each one (the 12th was already cached by the initial synchronous open), so switching font size or family later is also instant.

The `get_reader(path)` factory in `src/formats/__init__.py` maps file extensions to reader classes using lazy `importlib.import_module()` calls — format-specific dependencies (PyMuPDF, ebooklib, etc.) are only imported when actually needed, keeping startup time fast.

### 5.2 Supported Formats

| Format | Extension(s) | Reader Class | Library |
|--------|-------------|--------------|---------|
| EPUB 2 & 3 | `.epub` | `EPUBReader` | `ebooklib` + `beautifulsoup4` |
| PDF | `.pdf` | `PyMuPDFReader` | `PyMuPDF` (fitz) |
| MOBI / AZW / AZW3 | `.mobi`, `.azw`, `.azw3` | `PyMuPDFReader` | `PyMuPDF` |
| FictionBook 2 | `.fb2` | `PyMuPDFReader` | `PyMuPDF` |
| Comic Book ZIP | `.cbz` | `PyMuPDFReader` | `PyMuPDF` |
| Comic Book RAR | `.cbr` | `PyMuPDFReader` | `PyMuPDF` |
| XPS / OpenXPS | `.xps` | `PyMuPDFReader` | `PyMuPDF` |
| Plain Text | `.txt` | `TXTReader` | built-in |
| HTML (single file) | `.html`, `.htm` | `TXTReader` | `beautifulsoup4` |
| Rich Text Format | `.rtf` | `RTFReader` | `striprtf` |
| Markdown | `.md`, `.markdown`, `.mdown`, `.mkd` | `MDReader` | `markdown-it-py` |

**MOBI/AZW note:** PyMuPDF can open unencrypted MOBI and AZW files purchased DRM-free or side-loaded. Files protected by Amazon's DRM cannot be opened and will produce an error.

**EPUB vs PyMuPDF:** EPUBReader uses `ebooklib` natively rather than PyMuPDF's EPUB support because `ebooklib` provides richer chapter-level metadata, table of contents extraction, and cover image access. PyMuPDF is used as a fallback for all other formats due to its exceptional breadth of support.

**Markdown features:** `MDReader` supports headings (h1–h4 with page breaks on h1/h2), tables (rendered as monospaced grids), GitHub-flavored alert callouts (`> [!NOTE]`, `> [!WARNING]`, etc.), code blocks, ordered and unordered lists, blockquotes, and horizontal rules (page breaks).

### 5.3 Text Pagination Algorithm

Text pagination happens at `load()` time, not at render time, so that `page_count()` is immediately available for the progress bar. The algorithm lives in `epub_reader._paginate_paragraphs()` and is shared by all text-based readers.

**Algorithm:**

1. Read all configured layout parameters from `config/settings.yaml` (font size, line spacing, margins)
2. Load the TrueType font at the configured size for pixel-accurate measurement
3. For each paragraph, count wrapped lines using `_count_wrapped_lines()` — this uses `font.getlength()` word-by-word with a shared word-width cache so each unique word is measured only once across the entire book (common words like "the" may appear thousands of times)
4. Track height consumed on the current page in pixels (matching the renderer exactly: `n_lines × line_h + gap_h` per paragraph, `blank_h` for empty separators)
5. When a paragraph would overflow the current page, split it at the exact line boundary that fits using `_split_paragraph()` — the first portion goes on the current page, the remainder is re-queued for the next page (implemented with a `deque` for O(1) re-insertion)
6. Headings (`h1`, `h2`) always begin a fresh page regardless of available space; table blocks and alert callouts are never split across pages

**Special block types:**
- **Heading paragraphs** are prefixed with a NUL-byte sentinel (`\x00H1\x00`, etc.) so both the paginator and renderer know to use a bold, larger font. Font-size deltas: H1=+8pt, H2=+5pt, H3=+3pt, H4=+1pt.
- **Tables** are serialized as a single `\x00TABLE\x00` + JSON paragraph and treated as atomic (never split). The paginator estimates table height from the row count and font metrics.
- **Alert callouts** (`\x00ALERT\x00` + JSON) are also atomic. The renderer draws them as a styled box with a colored left border and bold title.

**Pixel-accurate measurement:** Both the paginator and the renderer use the same word-wrapping algorithm — summing individual word widths (`word_w + space_w`) rather than measuring the full growing line string. This avoids inter-word kerning discrepancies and ensures the renderer wraps lines at exactly the same points the paginator expected. Pages are consistently 95–100% full with no content ever clipped or skipped.

**Word cache performance:** For a 231-page MOBI, the word cache reduces font measurement calls by ~95%. Pagination of the full book completes in under 10 seconds on a Zero 2 W.

### 5.4 Image-Based Content

**PyMuPDFReader** auto-detects whether a document is text-based or image-based:

```python
def _is_scanned(self) -> bool:
    """If fewer than half of the first 5 pages have meaningful text, treat as scanned."""
    sample = min(5, self._doc.page_count)
    text_pages = sum(1 for i in range(sample)
                     if len(self._doc[i].get_text().strip()) >= 50)
    return text_pages < sample // 2
```

Comic book formats (`.cbz`, `.cbr`) always use image mode. Scanned PDFs auto-detect to image mode.

In image mode, `get_page()` renders the document page to a PIL Image using PyMuPDF's `page.get_pixmap()`, scaled so the page fits within the display bounds. `renderer.render_image_page()` then centers it horizontally on a white canvas and adds the status bar.

---

## 6. User Interface

### 6.1 State Machine

The application is modeled as an explicit finite state machine in `src/ui/app.py`. The `State` enum has seven values:

```
                    ┌─────────┐
              ┌────►│  HOME   │◄────┐
              │     └────┬────┘     │
         BACK │     SELECT│    BACK │
              │          ▼          │
              │     ┌─────────┐     │
              │     │ LIBRARY │─────┤
              │     └────┬────┘     │
              │     SELECT│         │
              │          ▼          │
              │     ┌─────────┐     │
              └─────│ READER  │     │
                    └─────────┘     │
                                    │
         BACK from HOME:            │
              ┌──────────┐          │
              │ SETTINGS │──────────┘
              └────┬─────┘
                   │ SELECT on Font item
                   ▼
            ┌──────────────┐
            │ FONT_PREVIEW │ ──BACK──► SETTINGS (applies change)
            └──────────────┘

                   │ SELECT on WiFi item
                   ▼
            ┌────────────┐
            │ WIFI_SETUP │ ──BACK──► SETTINGS
            └────────────┘

    From any non-SLEEP state:
         POWER short ──► SLEEP ──► (previous state) via any button press

    From any state, including SLEEP:
         POWER long  ──► SHUTDOWN
```

**State data:**

Each state owns a slice of the App's instance state:

| State | Relevant fields |
|-------|----------------|
| LIBRARY | `_books` (list), `_lib_cursor` (int) |
| READER | `_reader`, `_meta`, `_page_index`, `_total_pages`, `_current_book_id` |
| SETTINGS | `_settings_cursor`, `_font_size`, `_font_family`, `_usb_mode`, `_web_ip` |
| FONT_PREVIEW | `_preview_font_size`, `_preview_font_family` |
| WIFI_SETUP | `_wifi_mode`, `_wifi_ssid`, `_wifi_ip`, `_wifi_password` |
| SLEEP | `_prev_state` (to restore on wake) |

**Thread safety:** Every public button callback (`on_prev`, `on_next`, `on_select`, `on_back`) acquires `self._lock` before calling the private `_handle_*` method, as does `on_power_short`. This makes the state machine safe to call from gpiozero's internal event threads. `on_power_long` is the exception — it calls `_shutdown()` directly without acquiring the lock, since shutdown must proceed unconditionally.

### 6.2 Screen Designs

**Home Screen**

```
┌──────────────────────────────────────────────────────────────┐
│                                                              │
│                                                              │
│               images/pibook.jpg                              │
│            (scaled to display width,                         │
│             top 580px / ~72% of screen)                      │
│                                                              │
│                                                              │
│                                                              │
├──────────────────────────────────────────────────────────────┤  ← separator at y=580
│ Continue reading:              http://10.0.0.5:8080          │
│ The Great Gatsby                                             │
│ NEXT  →  resume                                              │
│ SELECT →  Library                                            │
│ BACK   →  Settings                                           │
└──────────────────────────────────────────────────────────────┘
```

**Splash image:** The home screen image is configured via `images.splash` in `settings.yaml` (default: `images/pibook.jpg`). It is scaled to the full display width (480 px) while preserving its aspect ratio, and the top portion is shown — the image is cropped at 580 px (display height 800 − text strip 220). The bottom 220 px are reserved for the text strip. The ideal splash image size is **480 × 580 px**. If the file is missing the text strip still renders on a white background.

**Sleep image:** The sleep screen image is configured via `images.sleep` in `settings.yaml` (default: `images/sleep.jpg`). It is scaled to fill the entire display (center-cropped to fit). If the file is missing the screen shows solid black.

All images (except book thumbnails) are stored in the `images/` directory at the project root. Paths in `settings.yaml` may be relative to the project root or absolute.

**Bottom text strip layout (580–800 px):**

| Element | Condition |
|---------|-----------|
| "Continue reading:" label | Only when a book has been opened before |
| Book title (up to 45 chars) | Only when a book has been opened before |
| "NEXT → resume" hint | Only when a book has been opened before |
| "SELECT → Library" | Always |
| "BACK → Settings" | Always |
| WiFi URL (right-aligned) | When device has a non-loopback network address |
| "USB: active" (right-aligned) | When USB mass storage mode is on |

**Library Screen**

```
┌──────────────────────────────────────────────────────────────┐
│ Library                                                      │  ← black header bar
├──────────────────────────────────────────────────────────────┤
│ ┌──────────────────────────────────────────────────────────┐ │  ← selected (highlighted)
│ │ The Great Gatsby                                         │ │
│ │ F. Scott Fitzgerald                                      │ │
│ └──────────────────────────────────────────────────────────┘ │
│   Dune                                                       │
│   Frank Herbert                                              │
│                                                              │
│   Moby Dick                                                  │
│   Herman Melville                                            │
│                                                              │
│   Batman Vol. 1 (CBZ)                                        │
│   DC Comics                                                  │
└──────────────────────────────────────────────────────────────┘
```

Up to 8 items are shown at a time. A sliding window keeps the selected item visible as the cursor moves.

**Reader Screen**

```
┌──────────────────────────────────────────────────────────────┐
│  In my younger and more vulnerable years my father           │
│  gave me some advice that I've been turning over in          │
│  my mind ever since.                                         │
│                                                              │
│  "Whenever you feel like criticizing anyone," he told        │
│  me, "just remember that all the people in this world        │
│  haven't had the advantages that you've had."                │
│                                                              │
│  He didn't say any more, but we've always been               │
│  unusually communicative in a reserved way, and I            │
│  understood that he meant a great deal more than that.       │
│                                                              │
│  In consequence, I'm inclined to reserve all judgments,      │
│  a habit that has opened up many curious natures to me       │
│  and also made me the victim of not a few veteran bores.     │
├──────────────────────────────────────────────────────────────┤
│ The Great Gatsby                                    3/187    │  ← status bar
│▓▓░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░│  ← progress bar
└──────────────────────────────────────────────────────────────┘
```

**Settings Screen**

```
┌──────────────────────────────────────────────────────────────┐
│ Settings                                                     │
├──────────────────────────────────────────────────────────────┤
│ ┌──────────────────────────────────────────────────────────┐ │
│ │ Font: 18pt • Serif                                       │ │
│ │ SELECT to preview/change                                 │ │
│ └──────────────────────────────────────────────────────────┘ │
│   USB Mode: OFF                                              │
│   SELECT to toggle                                           │
│                                                              │
│   WiFi: 10.0.0.5                                             │
│   SELECT to configure                                        │
│                                                              │
│   Rescan Library                                             │
│   Find new books                                             │
└──────────────────────────────────────────────────────────────┘
```

**Font Preview Screen**

Accessed by selecting the Font item in Settings. Changes are applied when the user presses BACK.

```
┌──────────────────────────────────────────────────────────────┐
│ Font Preview                              Serif  20pt        │  ← black header
│ PREV: smaller  NEXT: larger  SELECT: serif/sans  BACK: apply │  ← hint bar
├──────────────────────────────────────────────────────────────┤
│  PiBook                                                      │  ← heading (bold, larger)
│                                                              │
│  A full-featured, open source eReader built on a Raspberry   │
│  Pi Zero 2 W and an Adafruit 6396 7.5" monochrome eInk      │
│  display. Designed as a community alternative to             │
│  proprietary devices like the Kindle — hackable,             │
│  extensible, and free.                                       │
│                                                              │
│  A comfortable font makes long reading sessions effortless.  │
│  …                                                           │
└──────────────────────────────────────────────────────────────┘
```

**WiFi Setup Screen**

Accessed by selecting the WiFi item in Settings. Two modes:

*Online mode* (device already connected to a network):

```
┌──────────────────────────────────────────────────────────────┐
│ WiFi Setup                                           Online  │  ← black header
├──────────────────────────────────────────────────────────────┤
│  Connected: MyNetwork                                        │
│  http://10.0.0.5:8080/wifi                                   │
│                                                              │
│  Visit the URL above on your phone or laptop                 │
│  to change networks.                                         │
│                                                              │
│  ┌────────────────────┐                                      │
│  │   [QR code image]  │  ← 256×256 QR code                  │
│  └────────────────────┘                                      │
│                                                              │
│  BACK → return to Settings                                   │
└──────────────────────────────────────────────────────────────┘
```

*Hotspot mode* (device not connected; Pi broadcasts "PiBook-Setup"):

```
┌──────────────────────────────────────────────────────────────┐
│ WiFi Setup                                          Hotspot  │  ← black header
├──────────────────────────────────────────────────────────────┤
│  Hotspot active: PiBook-Setup                                │
│  Password: pibook123                                         │
│                                                              │
│  1. Connect your phone to 'PiBook-Setup'                     │
│     Password: pibook123                                      │
│  2. Visit: http://10.42.0.1:8080/wifi                        │
│                                                              │
│  ┌────────────────────┐                                      │
│  │   [QR code image]  │  ← QR code for http://10.42.0.1:... │
│  └────────────────────┘                                      │
│                                                              │
│  SELECT → stop hotspot                                       │
│  BACK → stop hotspot and return to Settings                  │
└──────────────────────────────────────────────────────────────┘
```

The web page at `/wifi` lets the user connect to a new network by typing an SSID and password, or reconnect to a previously used network from the saved profiles dropdown. NetworkManager persists the credentials so the device reconnects automatically after reboot. Once connected the hotspot is torn down automatically.

### 6.3 Button Behavior

| Button | HOME | LIBRARY | READER | SETTINGS | FONT_PREVIEW | WIFI_SETUP | SLEEP |
|--------|------|---------|--------|----------|--------------|------------|-------|
| PREV | — | Scroll up | Previous page | Scroll up | Decrease font size | — | Wake |
| NEXT | Open last-read book | Scroll down | Next page | Scroll down | Increase font size | — | Wake |
| SELECT | Open library | Open book | Cycle font size | Execute action | Toggle Serif/Sans | Stop hotspot (hotspot mode only) | Wake |
| BACK | Open settings | Return to home | Return to library | Return to home | Apply & return to Settings | Stop hotspot & return to Settings | Wake |
| POWER (short) | Sleep | Sleep | Sleep | Sleep | Sleep | Sleep | Wake |
| POWER (long) | Shutdown | Shutdown | Shutdown | Shutdown | Shutdown | Shutdown | Shutdown |

**Wake from sleep:** Any button press wakes the device and resumes the previous state. The button's normal action is not performed on the wake press — it is consumed solely to wake.

**Font preview:** Selecting the Font item in Settings opens a live preview screen. PREV/NEXT cycle through font sizes `[16, 18, 20, 22, 24, 28]` pt; SELECT toggles between Serif and Sans families. Changes are not applied until BACK is pressed, at which point the book is immediately re-paginated at the new settings, the page cache is cleared, and both the font size and font family are saved persistently.

**Per-book font preferences:** Each book independently remembers the font size and font family it was last read at. Opening a book restores its saved preferences automatically, repaginating if they differ from the current global settings.

---

## 7. Storage and Library Management

### 7.1 Database Schema

PiBook uses a SQLite database stored at `~/.pibook/library.db`. The schema is minimal and deliberately stable — adding new fields in the future should be done with `ALTER TABLE`, not a schema replacement.

```sql
CREATE TABLE books (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path        TEXT    UNIQUE NOT NULL,   -- absolute path to file on disk
    title       TEXT    NOT NULL DEFAULT 'Unknown Title',
    author      TEXT    NOT NULL DEFAULT 'Unknown Author',
    format      TEXT    NOT NULL DEFAULT '',   -- e.g. 'EPUB', 'PDF'
    total_pages INTEGER NOT NULL DEFAULT 0,    -- display pages after pagination
    file_sig    TEXT    NOT NULL DEFAULT '',   -- "{mtime_ns}:{size}" for change detection
    added_at    TEXT    NOT NULL               -- ISO 8601 UTC timestamp
);

CREATE TABLE reading_state (
    book_id     INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    page_index  INTEGER NOT NULL DEFAULT 0,    -- 0-based display page index
    font_size   INTEGER NOT NULL DEFAULT 0,    -- last-used font size (0 = use config default)
    font_family TEXT    NOT NULL DEFAULT '',   -- last-used font family ("serif"/"sans"; "" = use config default)
    last_read   TEXT    NOT NULL               -- ISO 8601 UTC timestamp
);
```

`reading_state` uses `ON DELETE CASCADE` so that removing a book from the library also removes its reading position. The `last_read` timestamp drives the "Continue reading" feature on the home screen (most recently read book via a JOIN sorted by `last_read DESC`).

`file_sig` stores `"{mtime_ns}:{file_size}"` — two values from a single `os.stat()` call — used by the library scanner to skip re-parsing unchanged files. A stat call takes ~10 µs vs ~200 ms to fully parse an EPUB, so a 100-book library rescans in milliseconds after the first run.

New columns are added via `ALTER TABLE` in `library_db.init()`, so existing databases are automatically migrated on first startup after an update.

### 7.2 Library Scanning

`library_db.scan_books()` walks `~/Books/` recursively and synchronises the database with the filesystem.

For each file found:
- **Unchanged** (path in DB and `file_sig` matches `stat()` result) — skipped entirely. No file I/O beyond the stat call.
- **Changed** (path in DB but sig differs) — re-parsed to update metadata and page count.
- **New** (path not in DB) — parsed, inserted with sig.
- **Missing** (in DB but file deleted) — record removed.

Scanning is triggered at three points:
1. Application startup
2. After a file is uploaded via the web UI
3. When "Rescan Library" is selected in Settings

**Performance:** On first run after setup all books are parsed once (populating `file_sig`). Subsequent startups — including after adding books via USB — complete in under 1 second for any library size, since only new or changed files are parsed.

### 7.3 Reading Position Persistence

Reading position and font settings are saved together in `reading_state`:

- Saved on **every page turn** (forward or backward)
- Saved when **closing a book** (navigating back to library)
- Saved on **shutdown** (via the shutdown handler)
- Saved when **font size changes** (before re-paginating)

On book open, `get_reading_state(book_id)` returns `page_index`, `font_size`, and `font_family`. If non-zero/non-empty values are stored, they override the global defaults and the book is re-paginated at those settings before displaying. This means each book can be read at a different size and family, and the preferences are remembered indefinitely.

---

## 8. File Transfer

### 8.1 WiFi Web UI

`src/transfer/web_server.py` runs a Flask application in a background daemon thread on port 8080. It starts automatically with the application and requires no user configuration beyond being connected to WiFi.

**API endpoints — library management:**

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | HTML management page (browser-facing) |
| `GET` | `/api/books` | JSON array of all books in the library |
| `POST` | `/api/upload` | Upload a book file (multipart/form-data) |
| `GET` | `/api/download/<id>` | Download a book by ID |
| `DELETE` | `/api/books/<id>` | Delete a book and remove its file |

**API endpoints — WiFi configuration (`/wifi`):**

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/wifi` | HTML WiFi setup page (browser-facing) |
| `GET` | `/wifi/current` | JSON current connection status `{connected, ssid, ip, hotspot}` |
| `GET` | `/wifi/profiles` | JSON array of saved NetworkManager profile names |
| `GET` | `/wifi/scan` | JSON array of nearby networks `[{ssid, signal, security, connected}]` |
| `GET` | `/wifi/status` | JSON status of the latest connection attempt |
| `POST` | `/wifi/connect` | `{ssid, password}` — connect to a network (async; poll `/wifi/status`) |
| `POST` | `/wifi/connect-saved` | `{profile}` — activate a saved NM profile using stored credentials |
| `POST` | `/wifi/hotspot/start` | Start the "PiBook-Setup" hotspot AP |
| `POST` | `/wifi/hotspot/stop` | Stop the hotspot |

All `/wifi` routes return HTTP 503 if NetworkManager (`nmcli`) is not available on the system.

The WiFi page loads the current connection status and any saved NetworkManager profiles on page load. The user types an SSID directly or selects from the saved profiles dropdown, then enters a password and clicks Connect. The page polls `/wifi/status` every 2 seconds after a connect attempt. On success the hotspot is torn down automatically and the new device IP is displayed.

The HTML pages are rendered from inline template strings (no external template files needed) and include a JavaScript client that uses `fetch()` to call the JSON API. This avoids a full page reload on upload or delete.

**Device IP discovery:** The web server detects its own IP by connecting a UDP socket to `8.8.8.8` and reading the local address — this trick works without actually sending any data and works correctly when multiple network interfaces are present.

**Upload size limit:** Flask `MAX_CONTENT_LENGTH` is set to 256 MB, sufficient for any practical ebook file.

**File name collision handling:** If a file with the same name already exists in `~/Books/`, the uploader appends `_1`, `_2`, etc. to the stem before saving.

### 8.2 USB Mass Storage

USB mass storage mode makes the Pi appear as a USB flash drive when connected to a host PC via the OTG USB port.

**How it works:**

1. `setup.sh` creates a 4 GB sparse FAT32 image file at `/data/pibook.img`
2. `setup.sh` adds `dtoverlay=dwc2` to `/boot/firmware/config.txt` and `dwc2` to `/etc/modules` to enable the OTG controller
3. When the user enables USB mode from Settings, `usb_gadget.enable()` runs `sudo modprobe g_mass_storage file=/data/pibook.img stall=0 ro=0`
4. The host PC sees a new removable drive named **PIBOOK**
5. The user copies ebook files onto the drive and safely ejects it
6. The user toggles USB mode **OFF** in Settings — `disable()` unloads the kernel module (releasing the exclusive file lock on the image), then `import_books()` loop-mounts the image read-only, copies any new supported files into `~/Books/`, and unmounts. The library is rescanned automatically — new books appear immediately with no further action required.

**Important:** Do not use the USB cable connected to the PWR IN port for OTG. Only the port labeled **USB** supports OTG mode. Use a data-capable cable — charge-only cables will not work.

The `stall=0` parameter prevents USB protocol stalls that confuse some host operating systems. `ro=0` enables read-write access so the host can write files to the image.

---

## 9. Power Management

PiBook has two levels of power management:

**Software sleep** (POWER short press):
- The application moves to `State.SLEEP` and queues the sleep image to the display asynchronously (non-blocking)
- Button polling continues — **any button press wakes the device**; the wake press is consumed and does not perform its normal action
- The Pi CPU remains fully active; this is application-level sleep only, not a hardware suspend
- A sleep watchdog thread monitors inactivity and triggers sleep automatically after `sleep_timeout` seconds (**default: 300**, now that the POWER button is wired; set to 0 in `settings.yaml` to disable)

**Full shutdown** (POWER long press ≥ 3 seconds):
- Reading position is saved
- Open file handles are closed
- If `images.offscreen` (`images/poweroff.jpg` by default) exists, it's rendered to the display first
- `sudo shutdown -h now` is called — the Pi halts cleanly. The PowerBoost 1000C's 5V output does not automatically switch off; it keeps supplying power until its `EN` pin is pulled low or its physical switch is turned off (not currently automated in software)

**Auto-sleep watchdog** runs in a daemon thread, waking every 10 seconds to check `time.monotonic() - last_activity`. Any button press resets `last_activity`. The watchdog does not fire while already in `State.SLEEP`.

**Boot-time power saving:** `systemd/pibook-power.service` runs `scripts/power_save.sh` (installed and enabled by `setup.sh`) before `pibook.service` starts, disabling HDMI output, disabling Bluetooth, setting the CPU governor to `powersave`, and turning off the activity LED — none of which are things the Python application itself controls.

---

## 10. Configuration Reference

All configurable values live in `config/settings.yaml`. Changes take effect on the next application start (no hot-reload). A runtime overlay at `~/.pibook/prefs.yaml` stores per-book font preferences written by `config.set(..., persist=True)` and is merged on top of `settings.yaml` at startup.

```yaml
display:
  width: 480          # Logical render width in pixels (portrait canvas)
  height: 800         # Logical render height in pixels (portrait canvas)
  rotation: -90       # Degrees: -90 rotates portrait render to landscape hardware
  cs_pin: 8           # BCM GPIO for SPI CS (Bonnet fixed — GPIO8/RPi pin 24); documented only, not actually read by uc8179_driver.py (CS is hardwired to board.CE0)
  dc_pin: 22          # BCM GPIO for D/C        (Bonnet fixed — GPIO22 / RPi pin 15)
  reset_pin: 27       # BCM GPIO for RST        (Bonnet fixed — GPIO27 / RPi pin 13)
  busy_pin: 17        # BCM GPIO for BUSY       (Bonnet fixed — GPIO17 / RPi pin 11)
  refresh_mode: full  # "full" (~6.4s) | "fast" (~3.7s) | "partial" (~1s) — page turns use "fast" and cursor moves use "partial" automatically, regardless of this default
  auto_full: 5        # Force a full refresh after this many consecutive fast/partial refreshes, to prevent ghosting buildup (0 = disable)

reader:
  font_size: 18       # Default body font size in points
  font_family: serif  # Font family: "serif" or "sans"
  line_spacing: 1.4   # Line height multiplier (1.0 = no extra spacing)
  margin_x: 30        # Left and right text margin in pixels
  margin_top: 25      # Top text margin in pixels
  margin_bottom: 40   # Bottom margin (reserved for status bar)

buttons:
  prev: 5             # BCM GPIO pin for PREV button
  next: 6             # BCM GPIO pin for NEXT button
  select: 16          # BCM GPIO pin for SELECT button
  back: 24            # BCM GPIO pin for BACK button
  power: 26           # BCM GPIO pin for POWER button
  debounce: 0.05      # Debounce time in seconds
  hold_time: 3.0      # Hold duration in seconds to trigger long-press

storage:
  books_dir: ~/Books              # Where book files are stored
  cache_dir: ~/.pibook/cache      # Rendered page PNG cache
  db_path: ~/.pibook/library.db   # SQLite database location

transfer:
  web_port: 8080                  # Flask web server port
  usb_image: /data/pibook.img     # USB mass storage image file path
  # USB image size is fixed at 4 GB by setup.sh and is not runtime-configurable

power:
  sleep_timeout: 300  # Auto-sleep after N seconds of inactivity (0 = disabled)

images:
  splash: images/pibook.jpg     # Home screen image (480×580 px recommended)
  sleep: images/sleeping.jpg    # Sleep screen image (scaled to fill display)
  offscreen: images/poweroff.jpg  # Shown just before shutdown; leave blank to keep current display as-is

logging:
  debug: true         # Set false to log at INFO level only (default ships as true)
```

**Portrait mode:** The Adafruit 6396 hardware panel is landscape (800×480). PiBook renders pages at 480×800 (portrait), then rotates the image −90° inside `uc8179_driver` before sending it to the hardware. The `display.width`/`height` settings reflect the logical render canvas, not the physical panel dimensions.

**`refresh_mode`:** `fast` and `partial` modes use a custom 2-phase register LUT waveform and are hardware-validated (see `ISSUES.md` [019], fixed) — `App` already selects `fast` for page turns and `partial` for list cursor moves automatically, regardless of this config default. `refresh_mode` here only sets the mode used for full-state transitions (e.g. opening a book, changing screens).

---

## 11. Setup and Installation

### 11.1 Prerequisites

- Raspberry Pi Zero 2 W
- Adafruit 6396 7.5" eInk display + Adafruit E-Ink Bonnet 6418
- microSD card (16 GB+ recommended)
- Raspberry Pi OS Lite 64-bit, freshly flashed and booted
- Network access (WiFi configured in Pi Imager advanced settings)

### 11.2 Installation Steps

**On your PC**, flash the SD card with Raspberry Pi Imager. In the advanced settings:
- Set hostname: `pibook`
- Enable SSH, set username and password
- Configure your WiFi credentials

**Boot the Pi**, then SSH in:

```bash
ssh pi@pibook.local
```

**Clone and run setup:**

```bash
git clone <repo-url> ~/workspace/PiBook
cd ~/workspace/PiBook
bash setup.sh
sudo reboot
```

PiBook starts automatically after reboot. The web UI is available at `http://pibook.local:8080`.

### 11.3 What setup.sh Does

`setup.sh` runs the following 9 steps in order:

1. **System packages** — installs `python3-pip`, `python3-venv`, `python3-dev`, `libopenjp2-7`, `libopenblas-dev`, `fonts-liberation`, `dosfstools`, `swig`, `liblgpio-dev` via `apt`
2. **Enable SPI and I2C** — runs `raspi-config nonint do_spi 0` and `do_i2c 0` (SPI required for UC8179 display; I2C available on the Bonnet STEMMA QT port)
3. **Python venv** — creates `.venv/` at the project root and upgrades pip
4. **Python packages** — installs all packages from `requirements.txt`
5. **Books directory** — creates `~/Books/`
6. **Boot config and kernel modules** — appends `dtoverlay=dwc2` (USB OTG) and `dtoverlay=spi0-0cs` (releases GPIO8/SPI CE0 from hardware control so `adafruit_epd` can manage it) to `/boot/firmware/config.txt`, plus three power-saving overlays: `dtoverlay=disable-bt`, `hdmi_blanking=2`, and `camera_auto_detect=0`; adds `dwc2` and `g_mass_storage` to `/etc/modules`
7. **USB image** — creates `/data/pibook.img` (4 GB, FAT32, labeled PIBOOK) using `dd` + `mkdosfs`
8. **Systemd services** — writes and enables two units: `pibook-power.service` (runs `scripts/power_save.sh` before PiBook starts) and `/etc/systemd/system/pibook.service` (the main app, with correct paths for the current user)
9. **Sudo permissions** — writes `/etc/sudoers.d/pibook` allowing passwordless `shutdown`, `modprobe`, `rmmod`, `mount`, `umount`, and `nmcli` for the current user

**Service management:**

```bash
sudo systemctl start pibook       # Start manually
sudo systemctl stop pibook        # Stop
sudo systemctl restart pibook     # Restart after code changes
journalctl -u pibook -f           # Live log stream
journalctl -u pibook -n 100       # Last 100 log lines
```

---

## 12. Development Without Hardware

The entire application is designed to run on any Linux or macOS machine without an ePaper display or GPIO hardware.

```bash
git clone <repo-url> pibook
cd pibook
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd src
python main.py
```

**Mock display:** When UC8179 hardware is not detected, `uc8179_driver.show()` saves the rendered PIL Image to `/tmp/pibook_screen.png`. Open this file in any image viewer to inspect the rendered output. On systems with a live image viewer (e.g., `eog`, `feh --auto-reload`), you can watch the display update in real time.

**Mock buttons:** When `gpiozero` detects no GPIO hardware, `buttons.py` falls back to a raw keyboard reader:

| Key | Button |
|-----|--------|
| `q` | PREV   |
| `e` | NEXT   |
| `s` | SELECT |
| `a` | BACK   |
| `p` | POWER (short) |
| `x` | POWER (long) |

The keyboard reader uses `tty.setraw()` for single-keypress input without Enter. Press `Ctrl+C` to exit.

**Testing a format reader in isolation:**

```python
from formats import get_reader

reader = get_reader("my_book.epub")
meta = reader.load()
print(meta.title, meta.author, reader.page_count())
page = reader.get_page(0)
print(page)  # list of paragraph strings
reader.close()
```

**Testing the renderer in isolation:**

```python
from display.renderer import render_text_page
img = render_text_page(
    ["This is paragraph one.", "This is paragraph two."],
    page_num=1, total_pages=42, title="Test Book"
)
img.save("/tmp/test_page.png")
```

---

## 13. Project Structure

```
PiBook/
├── README.md                       This file
├── ISSUES.md                       Open and resolved bug/limitation tracker
├── requirements.txt                Python package dependencies
├── setup.sh                        One-time system setup script
│
├── images/                         Display images (splash, sleep, poweroff)
│   ├── pibook.jpg                  Home screen splash image (480×580 px ideal)
│   ├── sleeping.jpg                Sleep screen image (scaled to fill display)
│   └── poweroff.jpg                Shown just before shutdown (optional)
│
├── config/
│   └── settings.yaml               User-editable configuration
│
├── systemd/                        Reference unit files — setup.sh generates the actually-installed units itself
│   ├── pibook.service              Main app service (setup.sh regenerates with the real install paths/user)
│   └── pibook-power.service        Runs scripts/power_save.sh before pibook.service starts
│
├── scripts/
│   └── power_save.sh               Disables HDMI/Bluetooth, sets CPU governor to powersave
│
├── docs/
│   ├── hardware_wiring.md          GPIO pinout, button wiring, assembly notes
│   └── setup_guide.md              Step-by-step Pi OS and software setup
│
├── tests/
│   ├── test_renderer_mock.py       Off-hardware renderer tests
│   └── test_eink_bonnet.py         Hardware-only display tests (Pi only)
│
└── src/
    ├── main.py                     Entry point — wires subsystems, starts threads
    ├── config.py                   Settings loader, path constants, font resolver
    │
    ├── display/
    │   ├── __init__.py
    │   ├── uc8179_driver.py        UC8179 eInk display driver (mock-safe)
    │   └── renderer.py             Pure PIL page composition functions
    │
    ├── formats/
    │   ├── __init__.py             get_reader() factory, SUPPORTED_EXTENSIONS
    │   ├── base.py                 BookReader ABC, BookMeta dataclass
    │   ├── epub_reader.py          EPUB 2/3 (ebooklib + BeautifulSoup4)
    │   ├── pymupdf_reader.py       PDF, MOBI, AZW, AZW3, FB2, CBZ, CBR, XPS (PyMuPDF)
    │   ├── txt_reader.py           Plain text and HTML
    │   ├── rtf_reader.py           RTF (striprtf)
    │   └── md_reader.py            Markdown (markdown-it-py)
    │
    ├── storage/
    │   ├── __init__.py
    │   ├── library_db.py           SQLite library, book metadata, reading state
    │   ├── page_cache.py           Disk PNG cache for rendered pages
    │   └── struct_cache.py         Disk cache for parsed/paginated book structure
    │
    ├── input/
    │   ├── __init__.py
    │   └── buttons.py              gpiozero ButtonHandler + keyboard mock
    │
    ├── transfer/
    │   ├── __init__.py
    │   ├── web_server.py           Flask web UI on port 8080
    │   ├── usb_gadget.py           g_mass_storage enable/disable
    │   └── wifi_manager.py         NetworkManager wrapper (nmcli)
    │
    └── ui/
        ├── __init__.py
        ├── app.py                  App state machine, screen routing
        └── screens/
            └── __init__.py         Empty — reserved, not yet used
```

---

## 14. Dependencies

All dependencies are listed in `requirements.txt`. The table below explains why each package was chosen.

| Package | Version | Purpose | Rationale |
|---------|---------|---------|-----------|
| `adafruit-blinka` | latest | Hardware abstraction layer for CircuitPython libraries on Linux | Required by `adafruit-circuitpython-epd` to access SPI/GPIO on Raspberry Pi |
| `adafruit-circuitpython-epd` | latest | ePaper display driver for the UC8179 controller | Official Adafruit CircuitPython EPD library; `power_up()` / `write_ram()` / `update()` are the only sequence confirmed to drive this panel |
| `lgpio` | ≥ 0.2 | GPIO backend for gpiozero on Bookworm | Replaces the deprecated `RPi.GPIO` on 64-bit Pi OS; requires `liblgpio-dev` and `swig` to build |
| `pillow` | ≥ 10.0.0 | Image composition and font rendering | Industry standard PIL fork; used for all screen rendering |
| `ebooklib` | ≥ 0.18 | EPUB 2/3 parsing | Most complete Python EPUB library; handles spine, TOC, and metadata |
| `beautifulsoup4` | ≥ 4.12 | HTML parsing within EPUB chapters | Required by ebooklib for XHTML content extraction |
| `PyMuPDF` | ≥ 1.24.0 | PDF, MOBI, AZW, AZW3, FB2, CBZ, CBR, XPS | Single library supporting 8 formats; renders to PIL Image natively |
| `striprtf` | ≥ 0.0.26 | RTF to plain text conversion | Lightweight; no native Python RTF library with better support exists |
| `markdown-it-py` | ≥ 3.0 | Markdown parsing | Spec-compliant CommonMark parser with table extension; produces a token stream that MDReader walks to emit sentinel-tagged paragraphs |
| `gpiozero` | ≥ 2.0 | GPIO button handling | Official Raspberry Pi recommended library; Pythonic API, no cleanup needed |
| `flask` | ≥ 3.0 | WiFi web server | Lightweight WSGI framework; ideal for embedded single-user web UIs |
| `pyyaml` | ≥ 6.0 | Configuration file parsing | Standard YAML library; `config/settings.yaml` is human-editable |
| `lxml` | ≥ 5.0 | Fast XML/HTML parser backend | Used by BeautifulSoup4 for EPUB HTML parsing; significantly faster than html.parser |
| `qrcode` | ≥ 7.4 | QR code generation | Optional — for displaying the web UI URL as a QR code on the WiFi Setup screen |

---

## 15. Extending PiBook

The modular architecture is designed to make common extensions straightforward.

**Adding a new ebook format:**

1. Create `src/formats/myformat_reader.py` inheriting from `BookReader`
2. Implement `load(book_id=0)`, `page_count()`, and `get_page()` — have `load()` check `struct_cache` for an existing entry keyed on `book_id`/font size/font family before parsing, and save a fresh entry after pagination, so re-opens and font switches are instant
3. Add the file extension mapping to `_FORMAT_MAP` in `src/formats/__init__.py`

That's it — the factory, library scanner, web uploader, and USB importer all use `SUPPORTED_EXTENSIONS` automatically.

**Adding a new UI screen:**

1. Add a new value to the `State` enum in `src/ui/app.py`
2. Add transition logic to the relevant `_handle_*` methods
3. Add a render branch to `_render_current_state()`
4. Add a render function to `src/display/renderer.py` if a new layout is needed

**Adding battery level display:**

If using PiJuice, install `pijuice-base` and call the Python API:
```python
from pijuice import PiJuice
pj = PiJuice(1, 0x14)
level = pj.status.GetChargeLevel()['data']
```
Add this reading to the home or settings screen render functions.

**Changing button layout:**

Edit the BCM pin numbers in `config/settings.yaml`. No code changes required.

**Running the web UI on a different port:**

Change `transfer.web_port` in `config/settings.yaml`.

**Disabling auto-sleep:**

Set `power.sleep_timeout: 0` in `config/settings.yaml`.

---

## 16. Known Limitations and Future Work

**Current limitations:**

- **Font anti-aliasing threshold.** The 1-bit conversion threshold (180) makes curved/diagonal-stroke letters appear slightly heavier than straight-stroke ones; not yet exposed as a config setting. See `ISSUES.md` [018].
- **Temperature sensitivity.** UC8179 refresh times are rated at 25°C. In cold environments (below ~10°C) refreshes may take significantly longer.
- **MOBI/AZW DRM.** Files purchased from Amazon with DRM enabled cannot be opened. Only DRM-free MOBI/AZW files are supported.
- **Book loading time.** Opening a book for the first time requires paginating the full text, which takes 5–10 seconds on a Zero 2 W. Subsequent opens (and any font-size/family switch after the background pre-pagination pass completes) hit the struct cache and take well under a second — see 5.1's "Struct cache" note.
- **No font bundling.** The repo does not include font files. If system Liberation fonts are not installed, Pillow's bitmap fallback is used (no TrueType quality). Install with `sudo apt install fonts-liberation`.
- **USB and power share one port.** The OTG USB port cannot simultaneously transfer data and charge the battery. A powered USB hub with OTG passthrough would be needed for simultaneous operation.

**Planned improvements:**

- **Book covers** in the library view (extracted cover images displayed as thumbnails)
- **Table of contents navigation** (jump-to-chapter menu in reader via SELECT long press)
- **Bookmarks** (mark pages and jump between them)
- **Search** within a book (text search with page jump)
- **Battery level indicator** on the home and settings screens (requires PiJuice or similar)
- **Multiple font options** (allow choosing between bundled fonts)
- **OPDS catalog server** (expose the library as a standard OPDS feed for Calibre and other clients)

---

## 17. License

MIT License.

Copyright (c) 2026 PiBook contributors.

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

---

*PiBook is an independent open source project and is not affiliated with Adafruit, the Raspberry Pi Foundation, or Amazon.*
