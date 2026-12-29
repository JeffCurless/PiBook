# PiBook — Open Source ePaper eReader

> A full-featured, open source eReader built on a Raspberry Pi Zero 2 W and an Adafruit 6396 7.5" monochrome eInk display (UC8179). Designed as a community alternative to proprietary devices like the Kindle — hackable, extensible, and free.

---

## Table of Contents

1. [Project Goals](#1-project-goals)
2. [Hardware Design](#2-hardware-design)
   - 2.1 [Bill of Materials](#21-bill-of-materials)
   - 2.2 [GPIO Pinout and Button Wiring](#22-gpio-pinout-and-button-wiring)
   - 2.3 [Power System](#23-power-system)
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
9. [Power Management](#9-power-management)
10. [Configuration Reference](#10-configuration-reference)
11. [Setup and Installation](#11-setup-and-installation)
    - 11.1 [Prerequisites](#111-prerequisites)
    - 11.2 [Installation Steps](#112-installation-steps)
    - 11.3 [What the Package Sets Up](#113-what-the-package-sets-up)
    - 11.4 [Read-Only OS (Optional)](#114-read-only-os-optional)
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

### 2.1 Bill of Materials

| Component | Qty | Notes | Link |
|-----------|-----|-------|------|
| Raspberry Pi Zero 2 W | 1 | Main board — 512 MB RAM, quad-core Arm Cortex-A53, built-in 802.11n WiFi | [raspberrypi.com](https://www.raspberrypi.com/products/raspberry-pi-zero-2-w/) |
| MicroSD card | 1 | For Raspberry Pi OS Lite (64-bit); 8 GB+ recommended | — |
| Adafruit 6396 — 7.5" 800×480 Monochrome eInk display (UC8179 chipset) | 1 | Bare display, 24-pin 0.5mm FPC connector; connects directly to the Bonnet's onboard FPC connector | [adafruit.com/product/6396](https://www.adafruit.com/product/6396) |
| Adafruit E-Ink Bonnet 6418 | 1 | Plugs directly onto the Pi's 2×20 GPIO header — no passive FPC breakout or loose jumper wires needed for the display. Fixed SPI/DC/RST/BUSY pin assignments match `config/settings.yaml` | [adafruit.com/product/6418](https://www.adafruit.com/product/6418) |
| Female-to-female jumper wires | ~10 | RPi GPIO header → buttons | [adafruit.com/product/1951](https://www.adafruit.com/product/1951) |
| Tactile push buttons | 5 | PREV, NEXT, SELECT, BACK, POWER | [adafruit.com/product/367](https://www.adafruit.com/product/367) |
| Adafruit PowerBoost 1000C (product 2465) | 1 | TPS61090 boost converter (5.2V, 1A+) + MCP73871 load-sharing LiPo charger | [adafruit.com/product/2465](https://www.adafruit.com/product/2465) |
| Single-cell 3.7V LiPo battery, JST-PH connector | 1 | 2500 mAh recommended (~6.7–11h runtime, see §2.3) | [adafruit.com/product/328](https://www.adafruit.com/product/328) |
| SPDT toggle/slide switch | 1 | Manual power cutoff, wired between PowerBoost `EN` and `GND` (see §2.3, `docs/hardware_wiring.md`) | [adafruit.com/product/805](https://www.adafruit.com/product/805) (breadboard-friendly slide) or [adafruit.com/product/3221](https://www.adafruit.com/product/3221) (panel-mount toggle) |
| Micro-USB cable | 1 | Charging cable into the PowerBoost's own micro-USB jack (independent of the Pi's USB port) | — |

Software: Raspberry Pi OS Lite (64-bit) — [raspberrypi.com/software](https://www.raspberrypi.com/software/operating-systems/). Python package dependencies are listed in `requirements.txt` and installed by `setup.sh`.

### 2.2 GPIO Pinout and Button Wiring

**Button assignments:**

| Button | BCM GPIO | Physical Pin | Connect to GND at |
|--------|----------|--------------|-------------------|
| PREV   | GPIO 5   | Pin 29       | Pin 30            |
| NEXT   | GPIO 6   | Pin 31       | Pin 34            |
| SELECT | GPIO 16  | Pin 36       | Pin 34            |
| BACK   | GPIO 24  | Pin 18       | Pin 25            |
| POWER  | GPIO 15  | Pin 10       | Pin 9             |

All pin assignments are overridable via `config/settings.yaml`.

### 2.3 Power System

The **Adafruit PowerBoost 1000C** (product 2465) is the battery power solution: a TPS61090 boost
converter (5.2V, 1A+) paired with an MCP73871 load-sharing charger, wired to the Pi's 5V/GND
header pins with the battery on the board's own JST-PH connector. Charging is via the
PowerBoost's own micro-USB jack — independent of the Pi's `USB`/`PWR IN` ports — and works
simultaneously with normal operation: the board charges the battery and powers the Pi at the
same time with no output interruption.

**Behavioral note:** the PowerBoost 1000C has no auto-detect-halt cutoff. After a full shutdown
(`sudo shutdown -h now`), the Pi's halt-state idle draw continues until the board is physically
disabled (its `EN` pin pulled low) or the battery is disconnected. This can't be automated from a
GPIO: once the Pi actually halts and loses power, any GPIO driving `EN` low goes high-impedance too,
so the PowerBoost's internal pull-up re-enables the 5V output and the Pi reboots itself — a boot
loop, not an off switch. PiBook instead wires a physical SPDT switch directly between `EN` and
`GND` (independent of any GPIO): press-and-hold POWER to trigger the orderly software shutdown,
then flip the switch once the Pi has halted to cut power completely with zero idle draw; flip it
back to restart. See `docs/hardware_wiring.md` ("Power Cutoff Switch") and `ISSUES.md` [033].

An `LBO` (low-battery output) pin is available for a simple low-battery indicator — it pulls low
below ~3.2V and can be read directly from a spare GPIO, without needing an I2C battery-monitoring
stack. See `docs/hardware_wiring.md` for the full pin-to-header wiring table.

**Recommended battery: 2500mAh single-cell 3.7V LiPo** (JST-PH connector, matches the PowerBoost
1000C's `BAT` input directly), sized for 4–8 hours of reading time. PiBook's reading duty cycle
draws an estimated 150–250mA at 5V (WiFi idle-associated, periodic eInk refresh bursts, CPU idle
between page turns — no deep sleep since the CPU stays active per §9). At an estimated 90% boost
efficiency, 2500mAh yields roughly 6.7–11.1 hours across that draw range, comfortably covering the
target with margin; see `docs/hardware_wiring.md` for the full runtime-vs-capacity table.

The software is structured so that battery monitoring can be added to `src/ui/app.py` without changing any other module.

**Power button behavior:**

| Press duration | Action |
|---------------|--------|
| < 3 seconds   | No action |
| ≥ 3 seconds   | Safe system shutdown (`sudo shutdown -h now`) |

There is no short-press sleep/wake toggle on POWER — the EN/GND switch is the sole full power-off
mechanism, so a manual sleep trigger added nothing but a hazard: pressing POWER used to queue a
sleep-screen refresh immediately, and if the hold continued past 3 seconds, `_shutdown()`'s
synchronous panel write could race that still-in-flight refresh on the same SPI bus. The device
still auto-sleeps after `power.sleep_timeout` seconds of inactivity (§ below); any of the other
four buttons wakes it.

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
  │(state   │ │(gpiozero│ │  wifi_manager│ │  page_cache  │
  │machine) │ │/keyboard│ │              │ │              │
  └──┬──────┘ └─────────┘ └──────────────┘ └──────────────┘
     │
     ├── ┌──────────────────────────────────────────────┐
     │   │            display/                          │
     │   │  uc8179_driver.py  ←──→  renderer.py         │
     │   │  (hardware I/O)        (PIL composition)     │
     │   └──────────────────────────────────────────────┘
     │
     └── ┌──────────────────────────────────────────┐
         │             formats/                     │
         │  EPUBReader  PyMuPDFReader  TXTReader    │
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
│   ├── uc8179_driver.py    UC8179 eInk display driver (mock-safe)
│   └── renderer.py         Pure PIL rendering functions (no hardware dep.)
│
├── formats/
│   ├── __init__.py         get_reader() factory, SUPPORTED_EXTENSIONS set
│   ├── base.py             BookReader and TextBookReader base classes + BookMeta dataclass
│   ├── paginator.py        Splits paragraphs into display pages; block sentinels
│   ├── html_text.py        Paragraph extraction from HTML (EPUB and HTML readers)
│   ├── epub_reader.py      EPUB 2/3 reader (ebooklib + BeautifulSoup4)
│   ├── pymupdf_reader.py   Multi-format reader (PDF/MOBI/FB2/CBZ/CBR/XPS)
│   ├── txt_reader.py       Plain text and HTML reader
│   ├── rtf_reader.py       Rich Text Format reader (striprtf)
│   └── md_reader.py        Markdown reader (markdown-it-py)
│
├── storage/
│   ├── library_db.py       SQLite-backed book library and reading state
│   ├── page_cache.py       Disk PNG cache + in-memory packed-buffer LRU
│   └── struct_cache.py     JSON cache of paginated page/paragraph structure, keyed by book_id
│
├── input/
│   └── buttons.py          GPIO button handler (gpiozero) with keyboard mock
│
├── transfer/
│   ├── web_server.py       Flask web UI for WiFi book transfer
│   ├── wifi_manager.py     NetworkManager wrapper for WiFi and hotspot control
│   └── network_test.py     Ping test (DHCP server + 8.8.8.8)
│
└── ui/
    ├── app.py              Main application state machine (App class)
    └── screens/            (reserved for future screen-module split)
```

**Import convention:** `src/` is added to `sys.path` by `main.py`, so all imports are flat (e.g., `import config`, `from display import renderer`). Sub-packages use relative imports internally.

### 3.3 Threading Model

PiBook runs four concurrent threads plus the main thread:

| Thread | Name | Responsibility |
|--------|------|---------------|
| Main | `MainThread` | Blocks on `threading.Event().wait()` after startup |
| Display worker | `display` | Dequeues prepared images and drives the UC8179 hardware (~6.4s full refresh, ~1.1s fast, ~1s partial) |
| Web server | `web-server` | Flask development server on port 8080 |
| Sleep watchdog | `sleep-watchdog` | Polls for inactivity, triggers auto-sleep |
| GPIO (gpiozero) | internal | gpiozero manages its own event threads per button |

All button callbacks acquire `App._lock` (a `threading.Lock`) before modifying application state or triggering a display refresh. This prevents race conditions between simultaneous button presses and the sleep watchdog.

The display hardware push takes ~6.4s for a full refresh (~1.1s fast, ~1s partial — see §4.1). `uc8179_driver.async_show()` hands the prepared image off to a background `display` worker thread via a single-slot queue and returns immediately, so button callbacks are never blocked waiting for the ePaper panel to finish refreshing. If a new frame arrives before the previous one completes, the stale pending frame is silently dropped and replaced — only the most recent frame is ever shown. The final screen before a shutdown or reboot goes through the same thread. A failed refresh is logged, and the next frame starts from a full power-up.

---

## 4. Display System

### 4.1 The ePaper Constraint

ePaper displays are fundamentally different from LCD or OLED screens. Understanding this shapes every design decision in the display system:

- **1-bit monochrome.** The UC8179 is driven in black/white mode. The renderer produces RGB images using four color constants (BLACK, DARK_GRAY, LIGHT_GRAY, WHITE), which `uc8179_driver` converts to 1-bit via a grayscale threshold at 180: values ≥ 180 become white, values < 180 become black. DARK_GRAY (80) → black; LIGHT_GRAY (200) → white.
- **Three refresh modes, hardware-validated.** `full` (~6.4s) does a complete clean refresh; `fast` (~1.1s) and `partial` (~1s) use custom LUT waveforms. `App` sends `mode="fast"` for in-book page turns and `mode="partial"` for list cursor moves automatically, regardless of the `display.refresh_mode` config value — that setting only controls state-transition refreshes (open book, menus, home). See `ISSUES.md` [019], [030], [031], [032].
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
      ├── page_cache.get_packed()   (in-memory LRU of packed 1-bit buffers — hit is free)
      │        │ hit
      │        └───────────────────────────────────────────────┐
      │                                                        │
      │         miss                                           │
      ▼                                                        │
page_cache.get()                 (disk PNG cache — ~3ms decode)|
      │        │ hit → uc8179_driver.pack_image()                │
      │        │        (rotate + threshold + pack, cached)    │
      │        └───────────────────────────────────────────────┤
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
   + pack_image() → page_cache.put_packed()                    |
      |                   (populate memory layer)              |
      │                                                        │
      └──────────────── packed buffer ◄────────────────────────┘
                             │
                             ▼ enqueue (non-blocking)
                    ┌── display worker thread ──┐
                    │  write DTM1/DTM2 buffers  │
                    │  refresh (full/fast/      │
                    │  partial per mode)        │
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
| `render_list_screen(items, ...)` | Library list, Settings screen, Ping Test screen |
| `render_home_screen(...)` | Home/splash screen |
| `render_sleep_screen()` | Sleep state display |
| `render_font_preview(font_size, font_family)` | Font preview screen |
| `render_wifi_setup(mode, ...)` | WiFi configuration screen |

**Text layout algorithm** (`render_text_page`):

1. Load TrueType font at the requested size via `PIL.ImageFont.truetype()`
2. For each paragraph, call `_wrap_text()` to measure and word-wrap lines using `font.getlength()` (pixel-accurate, not character-count)
3. Center headings and scene breaks; indent the first line of body paragraphs (1.4 em, except after a heading or break) and justify them by widening word gaps. A line that would need gaps over 1.2 em stays ragged. List items and code lines are left-aligned.
4. Advance `y` by `font_size × line_spacing` per line, plus 20% of line height as a paragraph gap
5. Stop when `y` would exceed `display_height − margin_bottom`
6. Draw the status bar (book title left, page number right) and progress bar (filled black strip at bottom)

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
5. Pillow's built-in font (fallback, no font files required)

### 4.4 Page Cache

`src/storage/page_cache.py` stores rendered PIL Images as PNG files on the microSD card, keyed by a 12-character MD5 hash of `"{book_id}_{page_index}_{font_size}_{font_family}_{WIDTHxHEIGHT}_v{LAYOUT_VERSION}"`. `config.LAYOUT_VERSION` must be bumped whenever pagination or page rendering changes, so pages from the old layout are not reused. Including the display dimensions in the key means the cache auto-invalidates if the display is rotated or resized; including `font_family` means switching between serif and sans always produces a fresh render.

**Two layers.** On top of the disk PNG cache, `page_cache` keeps an in-memory `OrderedDict` LRU (16 entries, ~0.75 MB max) of packed 1-bit display buffers (48 KB each) via `get_packed()`/`put_packed()`. `uc8179_driver.pack_image()` performs rotate + threshold + pack once; a memory hit hands display-ready bytes straight to SPI via `display_packed()` with zero image processing on the page-turn path. The disk PNG layer remains the persistent second tier — a memory miss falls back to PNG decode + pack (skipping the render), and only a full cache miss re-renders from the `BookReader`.

**Why not skip the disk layer entirely?**

The Raspberry Pi Zero 2 W has 512 MB of RAM shared between the OS, Python runtime, all loaded libraries, and the running application. A single 480×800 RGB image is 1.15 MB uncompressed — far more than the packed 48 KB buffers, but still small enough that caching only the last 16 pages in memory is a deliberate limit, not a hardware ceiling. The disk PNG cache holds the full book's rendered pages at whatever size the microSD card allows, since the card is 1000× cheaper than RAM.

Both layers are cleared when the font size or family changes, and a book's entries are dropped when its file changes. A damaged PNG (e.g. power lost mid-write) counts as a miss and is rendered again.

**Look-ahead pre-rendering:** After every page display, `App._start_prerender()` spawns a daemon thread that renders pages N+1 and N−1 into both cache layers while the display hardware is busy with the current update. The next PREV or NEXT press is then almost always a memory hit.

---

## 5. Ebook Format Support

### 5.1 Format Reader Architecture

All format readers implement the `BookReader` abstract base class from `src/formats/base.py`. Readers that produce text extend `TextBookReader`, which adds the shared caching, pagination, and page access, so they only implement `_parse()` (read the file, fill in the metadata, return paragraphs):

```python
class BookReader(ABC):

    def load(self, book_id: int = 0) -> BookMeta:
        """Parse the book. Must be called before get_page().

        book_id keys the struct cache (src/storage/struct_cache.py) so a
        previously-paginated book's page/paragraph structure is loaded from
        a JSON cache file instead of being re-parsed from the source file."""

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

The `get_reader(path)` factory in `src/formats/__init__.py` maps file extensions to reader classes using lazy `importlib.import_module()` calls — format-specific dependencies (PyMuPDF, ebooklib, etc.) are only imported when actually needed, keeping startup time fast.

### 5.2 Supported Formats

| Format | Extension(s) | Reader Class | Library |
|--------|-------------|--------------|---------|
| EPUB 2 & 3 | `.epub` | `EPUBReader` | `ebooklib` + `beautifulsoup4` |
| PDF | `.pdf` | `PyMuPDFReader` | `PyMuPDF` |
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

**HTML text extraction:** `html_text.html_blocks()` walks the document in order and returns each piece of text exactly once, however deeply blocks are nested. EPUB chapters follow the spine (reading order), not the order of files in the archive.

**Markdown features:** `MDReader` supports headings (h1–h4 with page breaks on h1/h2), tables (rendered as monospaced grids), GitHub-flavored alert callouts (`> [!NOTE]`, `> [!WARNING]`, etc.), code blocks, ordered and unordered lists, blockquotes, and horizontal rules (page breaks).

### 5.3 Text Pagination Algorithm

Text pagination happens at `load()` time, not at render time, so that `page_count()` is immediately available for the progress bar. The algorithm lives in `paginate()` in `src/formats/paginator.py` and is shared by all text-based readers.

**Algorithm:**

1. Read all configured layout parameters from `config/settings.yaml` (font size, line spacing, margins)
2. Load the TrueType font at the configured size for pixel-accurate measurement
3. For each paragraph, count wrapped lines using `_count_wrapped_lines()` — this uses `font.getlength()` word-by-word with a shared word-width cache so each unique word is measured only once across the entire book (common words like "the" may appear thousands of times)
4. Track height consumed on the current page in pixels (matching the renderer exactly: `n_lines × line_h + gap_h` per paragraph, `blank_h` for empty separators)
5. When a paragraph would overflow the current page, split it at the exact line boundary that fits using `_split_paragraph()` — the first portion goes on the current page, the remainder is re-queued for the next page (implemented with a `deque` for O(1) re-insertion)
6. Headings (`h1`, `h2`) always begin a fresh page regardless of available space; table blocks and alert callouts are never split across pages

**Special block types:**
- **Paragraph styles** (`src/text_style.py`) are a `\x00@<flags>\x00` prefix: `l` left-aligned, `c` centered, `n` no indent, `j` justify the last line because the paragraph continues on the next page. Unprefixed strings are ordinary body text. Readers emit `l`/`c`; the paginator adds `n`/`j`.
- **Heading paragraphs** are prefixed with a NUL-byte sentinel (`\x00H1\x00`, etc.) so both the paginator and renderer know to use a bold, larger font. Font-size deltas: H1=+8pt, H2=+5pt, H3=+3pt, H4=+1pt.
- **Tables** are serialized as a single `\x00TABLE\x00` + JSON paragraph and treated as atomic (never split). The paginator estimates table height from the row count and font metrics.
- **Alert callouts** (`\x00ALERT\x00` + JSON) are also atomic. The renderer draws them as a styled box with a colored left border and bold title.

**Pixel-accurate measurement:** Both the paginator and the renderer use the same word-wrapping algorithm — summing individual word widths (`word_w + space_w`) rather than measuring the full growing line string. This avoids inter-word kerning discrepancies and ensures the renderer wraps lines at exactly the same points the paginator expected. Pages are consistently 95–100% full with no content ever clipped or skipped.

**Word cache performance:** For a 231-page MOBI, the word cache reduces font measurement calls by ~95%. Pagination of the full book completes in under 10 seconds on a Zero 2 W.

### 5.4 Image-Based Content

**PyMuPDFReader** auto-detects whether a document is text-based or image-based:

```python
def _is_scanned(self) -> bool:
    """Heuristic: if most of the first few pages have very little text, assume scanned."""
    doc = self._document
    if doc.page_count == 0:
        return False
    sample_pages = min(5, doc.page_count)
    text_pages = sum(
        1 for i in range(sample_pages)
        if len(doc[i].get_text().strip()) >= _MIN_TEXT_CHARS
    )
    return text_pages < max(1, sample_pages // 2)
```

Comic book formats (`.cbz`, `.cbr`) always use image mode. Scanned PDFs auto-detect to image mode.

In image mode, `get_page()` renders the document page to a PIL Image using PyMuPDF's `page.get_pixmap()`, scaled so the page fits within the display bounds. `renderer.render_image_page()` then centers it horizontally on a white canvas and adds the status bar.

---

## 6. User Interface

### 6.1 State Machine

The application is modeled as an explicit finite state machine in `src/ui/app.py`. The `State` enum has eight values:

```
HOME     ──SELECT──► LIBRARY            LIBRARY  ──BACK──► HOME
HOME     ──BACK────► SETTINGS           READER   ──BACK──► LIBRARY
LIBRARY  ──SELECT──► READER             SETTINGS ──BACK──► HOME

SETTINGS ──SELECT on Font item──► FONT_PREVIEW
FONT_PREVIEW ──BACK──► SETTINGS (applies change)

SETTINGS ──SELECT on WiFi item──► WIFI_SETUP
WIFI_SETUP ──BACK──► SETTINGS

SETTINGS ──SELECT on Ping Test item──► NETWORK_TEST
NETWORK_TEST ──BACK──► SETTINGS

SETTINGS ──SELECT twice on Reboot item──► REBOOT

From any non-SLEEP state:
     POWER (≥3s hold) ──► SHUTDOWN

Inactivity watchdog, any non-SLEEP state:
     sleep_timeout elapsed ──► SLEEP ──► (previous state) via any of PREV/NEXT/SELECT/BACK
```

**State data:**

Each state owns a slice of the App's instance state:

| State | Relevant fields |
|-------|----------------|
| LIBRARY | `_books` (list), `_lib_cursor` (int) |
| READER | `_reader`, `_meta`, `_page_index`, `_total_pages`, `_current_book_id` |
| SETTINGS | `_settings_cursor`, `_reboot_armed`, `_font_size`, `_font_family`, `_web_ip` |
| FONT_PREVIEW | `_preview_font_size`, `_preview_font_family` |
| WIFI_SETUP | `_wifi_mode`, `_wifi_ssid`, `_wifi_ip`, `_wifi_password` |
| NETWORK_TEST | `_network_results`, `_network_run` |
| SLEEP | `_prev_state` (to restore on wake) |

**Thread safety:** Every public button callback (`on_prev`, `on_next`, `on_select`, `on_back`) acquires `self._lock` before calling the private `_handle_*` method. `on_power_long` also acquires the lock. This makes the state machine safe to call from gpiozero's internal event threads.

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
│   WiFi: 10.0.0.5                                             │
│   SELECT to configure                                        │
│                                                              │
│   Rescan Library                                             │
│   Find new books                                             │
│                                                              │
│   Ping Test                                                  │
│   Check the DHCP server and internet connection              │
│                                                              │
│   Reboot                                                     │
│   Restart the device                                         │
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
│  Pi Zero 2 W and an Adafruit 6396 7.5" monochrome eInk       │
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
│  │   [QR code image]  │  ← 256×256 QR code                   │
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
│  │   [QR code image]  │  ← QR code for http://10.42.0.1:...  │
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
| POWER (≥3s hold) | Shutdown | Shutdown | Shutdown | Shutdown | Shutdown | Shutdown | Shutdown |

**Wake from sleep:** Any of PREV/NEXT/SELECT/BACK wakes the device and resumes the previous state (POWER is not a wake button — it only shuts down). The waking button's normal action is not performed on that press — it is consumed solely to wake.

**Font preview:** Selecting the Font item in Settings opens a live preview screen. PREV/NEXT cycle through font sizes `[16, 18, 20, 22, 24, 28]` pt; SELECT toggles between Serif and Sans families. Changes are not applied until BACK is pressed, at which point the book is immediately re-paginated at the new settings, the page cache is cleared, and both the font size and font family are saved persistently.

**Ping Test:** Pings the DHCP server that issued the current lease (or the default gateway if the lease can't be read) and `8.8.8.8`, three times each, and shows replies and average time. If only the first succeeds, the local network is fine but the internet connection is not. SELECT runs the test again; BACK returns to Settings.

**Reboot:** The first SELECT asks for confirmation and the second restarts the device; PREV, NEXT, or BACK cancels. Like shutdown, it shows the startup screen first and is skipped when no real eInk panel is detected.

**Font settings are app-wide:** Every book opens at the current font size and family, whether they were changed in Settings or with SELECT in the reader. Only the page position is per-book.

---

## 7. Storage and Library Management

### 7.1 Database Schema

PiBook uses a SQLite database stored at `~/.pibook/library.db`. The schema is minimal and deliberately stable — adding new fields in the future should be done with `ALTER TABLE`, not a schema replacement.

The base tables, as created by `library_db.init()`:

```sql
CREATE TABLE IF NOT EXISTS books (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path        TEXT    UNIQUE NOT NULL,   -- absolute path to file on disk
    title       TEXT    NOT NULL DEFAULT 'Unknown Title',
    author      TEXT    NOT NULL DEFAULT 'Unknown Author',
    format      TEXT    NOT NULL DEFAULT '',   -- e.g. 'EPUB', 'PDF'
    total_pages INTEGER NOT NULL DEFAULT 0,    -- display pages after pagination
    added_at    TEXT    NOT NULL               -- ISO 8601 UTC timestamp
);

CREATE TABLE IF NOT EXISTS reading_state (
    book_id     INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    page_index  INTEGER NOT NULL DEFAULT 0,    -- 0-based display page index
    last_read   TEXT    NOT NULL               -- ISO 8601 UTC timestamp
);
```

Immediately after, `init()` runs three `ALTER TABLE` statements (each a no-op if the column already exists), so a fresh database ends up with these additional columns:

```sql
ALTER TABLE books         ADD COLUMN file_sig    TEXT    NOT NULL DEFAULT '';  -- "{mtime_ns}:{size}"
ALTER TABLE reading_state ADD COLUMN font_size   INTEGER NOT NULL DEFAULT 0;   -- 0 = use config default
ALTER TABLE reading_state ADD COLUMN font_family TEXT    NOT NULL DEFAULT ''; -- "" = use config default
```

`reading_state` uses `ON DELETE CASCADE` so that removing a book from the library also removes its reading position. The `last_read` timestamp drives the "Continue reading" feature on the home screen (most recently read book via a JOIN sorted by `last_read DESC`).

`file_sig` stores `"{mtime_ns}:{file_size}"` — two values from a single `os.stat()` call — used by the library scanner to skip re-parsing unchanged files. A stat call takes ~10 µs vs ~200 ms to fully parse an EPUB, so a 100-book library rescans in milliseconds after the first run.

Running the `ALTER TABLE` statements unconditionally (catching and ignoring the "column exists" error) means existing databases are automatically migrated on first startup after an update — this is also how any future schema additions should be made, not a schema replacement.

### 7.2 Library Scanning

`library_db.scan_books()` walks `~/Books/` recursively and synchronises the database with the filesystem.

For each file found:
- **Unchanged** (path in DB and `file_sig` matches `stat()` result) — skipped entirely. No file I/O beyond the stat call.
- **Changed** (path in DB but sig differs) — re-parsed to update metadata and page count, and its cached pages are discarded.
- **New** (path not in DB) — parsed, inserted with sig.
- **Missing** (in DB but file deleted) — record removed.

Scanning is triggered at three points:
1. Application startup
2. After a file is uploaded via the web UI
3. When "Rescan Library" is selected in Settings

**Performance:** On first run after setup all books are parsed once (populating `file_sig`). Subsequent startups complete in under 1 second for any library size, since only new or changed files are parsed.

### 7.3 Reading Position Persistence

Reading position and font settings are saved together in `reading_state`, at four durability points rather than on every page turn — `_handle_prev()`/`_handle_next()` no longer write to SQLite on each button press (see `ISSUES.md` [024]):

- Saved when **entering sleep** (auto-sleep or the watchdog), so an idle device never loses position
- Saved when **closing a book** (navigating back to library)
- Saved when **font size or family changes** (before re-paginating)
- Saved on **shutdown** (via the shutdown handler)

A hard power loss mid-session loses at most the position since the last of these events.

On book open, only `page_index` from `get_reading_state(book_id)` is used (limited to the current page count); the font comes from the app-wide setting. The font columns record what the book was last read at. A database error while saving is logged and never blocks closing, sleeping, or shutting down.

---

## 8. File Transfer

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

---

## 9. Power Management

PiBook has two levels of power management:

**Software sleep** (inactivity watchdog only — there is no manual sleep trigger):
- A sleep watchdog thread monitors inactivity and moves the app to `State.SLEEP` after `sleep_timeout` seconds (**default: 300**; set to `0` in `settings.yaml` to disable auto-sleep), queuing the sleep image to the display asynchronously (non-blocking)
- Button polling continues — **any of PREV/NEXT/SELECT/BACK wakes the device**; the wake press is consumed and does not perform its normal action. POWER does not wake — it only shuts down
- The Pi CPU remains fully active; this is application-level sleep only, not a hardware suspend
- POWER intentionally has no short-press action: it used to toggle sleep, but that queued a sleep-screen refresh on button-down, which could still be draining the SPI bus when a continued hold crossed the shutdown threshold — racing `_shutdown()`'s own synchronous panel write on the same hardware handle. Removing the short-press path removed the race along with the now-redundant manual sleep toggle (power is cut for real via the EN/GND switch, see §2.3)

**Full shutdown** (POWER held ≥ 3 seconds):
- Reading position is saved and open file handles are closed
- The startup/home screen is rendered to the panel — the same image `_render_current_state()` shows for `State.HOME` — so the display already shows the right screen both while powered off and on the next boot
- `sudo shutdown -h now` is called — the Pi halts cleanly via systemd's ordered service/mount teardown
- Battery power itself is **not** cut automatically — the PowerBoost 1000C does not auto-cut power on halt, and a GPIO can't hold its `EN` pin low once the Pi has lost power (it would just reboot itself). Cutting power and restarting is a manual flip of the physical `EN`/`GND` switch described in §2.3 and `docs/hardware_wiring.md` (see `ISSUES.md` [033])

**Auto-sleep watchdog** runs in a daemon thread, waking every 10 seconds to check `time.monotonic() - last_activity`. Any button press resets `last_activity`. The watchdog does not fire while already in `State.SLEEP`.

---

## 10. Configuration Reference

All configurable values live in `config/settings.yaml`. Changes take effect on the next application start (no hot-reload). A runtime overlay at `~/.pibook/prefs.yaml` stores per-book font preferences written by `config.set(..., persist=True)` and is merged on top of `settings.yaml` at startup.

```yaml
display:
  width: 480            # Logical render width in pixels (portrait canvas)
  height: 800           # Logical render height in pixels (portrait canvas)
  rotation: -90         # Degrees: -90 rotates portrait render to landscape hardware
  cs_pin: 8             # BCM GPIO for SPI CS    (Bonnet fixed — GPIO8 / RPi pin 24)
  dc_pin: 22            # BCM GPIO for D/C        (Bonnet fixed — GPIO22 / RPi pin 15)
  reset_pin: 27         # BCM GPIO for RST        (Bonnet fixed — GPIO27 / RPi pin 13)
  busy_pin: 17          # BCM GPIO for BUSY       (Bonnet fixed — GPIO17 / RPi pin 11)
  refresh_mode: full    # "full" (~6.4s) | "fast" (~1.1s) | "partial" (~1s for small changes)
                        # Page turns use "fast" and list cursor moves use "partial"
                        # automatically, regardless of this setting — it only controls
                        # state-transition refreshes (open book, menus, home).
  idle_powerdown: 60    # Seconds the panel stays powered after a refresh before powering
                        # down. Refreshes within this window skip the ~1.1s power-up/init
                        # sequence. Set to 0 to power down after every refresh.
  spi_baudrate: 8000000 # SPI clock for bulk image-data writes (adafruit_epd defaults to
                        # 1 MHz). Reduce to 4000000 or 2000000 if the display shows corruption.

reader:
  font_size: 20       # Default body font size in points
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
  power: 15           # BCM GPIO pin for POWER button
  debounce: 0.05      # Debounce time in seconds
  hold_time: 3.0      # Hold duration in seconds to trigger long-press

storage:
  books_dir: ~/Books              # Where book files are stored
  cache_dir: ~/.pibook/cache      # Rendered page PNG cache
  db_path: ~/.pibook/library.db   # SQLite database location

transfer:
  web_port: 8080                  # Flask web server port

power:
  sleep_timeout: 300  # Auto-sleep after N seconds of inactivity (0 = disabled)

images:
  splash: images/pibook.jpg      # Home screen image (480×580 px recommended); also shown on shutdown
  sleep: images/sleeping.jpg     # Sleep screen image (scaled to fill display)

logging:
  debug: false        # When true, logs button timing, display timing, and GPIO events
```

**Portrait mode:** The Adafruit 6396 hardware panel is landscape (800×480). PiBook renders pages at 480×800 (portrait), then rotates the image −90° inside `uc8179_driver` before sending it to the hardware. The `display.width`/`height` settings reflect the logical render canvas, not the physical panel dimensions.

**`refresh_mode`:** Controls only state-transition refreshes (open book, menus, home) — `full` by default. `fast` and `partial` use register LUT waveforms and are hardware-validated (see `ISSUES.md` [019], [030]–[032]); page turns always use `fast` and list cursor moves always use `partial`, regardless of this setting.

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

**Build and install the package:**

```bash
# On a machine with the same OS release and architecture as the reader
bash packaging/build_deb.sh
scp dist/pibook_*.deb dist/remove_legacy.sh pi@pibook.local:

# On the reader
sudo apt install ./pibook_*.deb
sudo reboot
```

PiBook starts automatically after reboot. The web UI is available at `http://pibook.local:8080`.

The package contains the code, all Python libraries, and the fonts, so nothing is downloaded with
`pip` on the reader. It installs to `/opt/pibook`, with settings in `/etc/pibook/settings.yaml`
(your edits survive upgrades). It runs as the user who ran `sudo`; to choose another, use
`sudo PIBOOK_USER=<name> apt install ./pibook_*.deb`.

The bundled libraries only work with the Python version they were built for. A package built on
Raspberry Pi OS Trixie installs only on Trixie; `apt` refuses it elsewhere.

**Replacing an older `setup.sh` install:** the package refuses to install over one. Remove it first:

```bash
sudo bash remove_legacy.sh --dry-run   # show what would change
sudo bash remove_legacy.sh             # remove it, after asking
```

This removes the services, sudo rule, `.venv`, and the lines `setup.sh` added to `config.txt`. It
keeps `~/Books`, `~/.pibook` (reading positions), WiFi connections, and the source folder, and saves
your old `settings.yaml` and library versions in `~/pibook-legacy-backup-<date>/`. If you had changed
settings, copy them into `/etc/pibook/settings.yaml` after installing. Add `--delete-code` to delete
the source folder too; it refuses if anything there is not pushed to git.

**Uninstalling:** `sudo apt remove pibook` (or `purge` to delete the settings too), then reboot. Books
and reading data are always kept.

### 11.3 What the Package Sets Up

1. **Services** — `pibook.service` and `pibook-power.service` (runs `power_save.sh` at boot: HDMI off, Bluetooth off, CPU governor `powersave`, activity LED off)
2. **Boot settings** — a marked `# BEGIN pibook` block in `config.txt` holding only the settings that were missing: SPI, I2C, `spi0-0cs` (releases GPIO8/CE0 so `adafruit_epd` can drive it), `disable-bt`, `hdmi_blanking=2`, `camera_auto_detect=0`
3. **Permissions** — `/etc/sudoers.d/pibook` (passwordless `shutdown` and `nmcli`) and the `gpio`, `spi`, and `i2c` groups
4. **Books folder** — creates `~/Books` if it does not exist

`packaging/constraints.txt` pins the exact library versions. `setup.sh` remains for developing directly on a reader; it cannot be combined with the package.

**Service management:**

```bash
sudo systemctl start pibook       # Start manually
sudo systemctl stop pibook        # Stop
sudo systemctl restart pibook     # Restart after code changes
journalctl -u pibook -f           # Live log stream
journalctl -u pibook -n 100       # Last 100 log lines
```

### 11.4 Read-Only OS (Optional)

For an appliance-style install where the OS partition is protected from corruption if the
device's physical power-cutoff switch (§2.3, §9) is ever flipped mid-write, PiBook's root
filesystem can be converted to read-only with book storage, the library database, page cache, and
font preferences moved onto a separate, always-writable data partition on the same microSD card.
NetworkManager's WiFi profiles are relocated the same way so the device keeps reconnecting
automatically across reboots.

This is an optional extension of the base install above, targeting a 128GB microSD card and a
one-time repartitioning step done via a USB card reader on a second machine. See
`docs/readonly_os_setup.md` for the full step-by-step procedure, including the trade-offs
(updates require temporarily disabling the overlay; see `ISSUES.md` [035]).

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
| `x` | POWER (shutdown) |

`x` still exercises the full shutdown path (save state, close reader, paint the startup screen) but
**does not actually run `sudo shutdown -h now`** unless a real UC8179 panel was detected —
`uc8179_driver.is_mock()` gates it, specifically so testing on a development machine (including one
that happens to be a Raspberry Pi itself) never powers it off for real. See `ISSUES.md` [034].

The keyboard reader uses `tty.setraw()` for single-keypress input without Enter. Press `Ctrl+C` to exit.

### Code Checks

```bash
pip install -r requirements-dev.txt    # in the .venv
python -m pytest                       # all off-hardware tests (~40 s)
pylint src/*.py src/*/*.py tests/*.py
mypy src tests                         # strict: every function must have types
```

Run these from the project root. Tests never touch real hardware, `~/.pibook`, or `~/Books`, and any attempt to run an OS command (such as a reboot) fails the test. `tests/test_eink_bonnet.py` drives a real panel, so `pytest` skips it; run it by hand on the reader.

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
├── CLAUDE.md                       Guidance for AI-assisted development
├── requirements.txt                Python package dependencies
├── requirements-dev.txt            Adds the test and code-checking tools
├── pyproject.toml                  Settings for pylint, mypy, and pytest
├── setup.sh                        Source install, for developing on the reader itself
├── packaging/                      Builds the .deb (build_deb.sh, install/remove steps, pinned libraries)
│
├── docs/
│   ├── hardware_wiring.md          GPIO pinout, button wiring, assembly notes
│   ├── setup_guide.md              Step-by-step Pi OS and software setup
│   └── readonly_os_setup.md        Optional read-only root filesystem + data partition setup
│
├── images/                         Display images (splash, sleep)
│   ├── pibook.jpg                  Home screen splash image (480×580 px ideal); also shown on shutdown
│   └── sleeping.jpg                Sleep screen image (scaled to fill display)
│
├── config/
│   └── settings.yaml               User-editable configuration
│
├── systemd/
│   ├── pibook.service              Main application unit (template; setup.sh writes the real one)
│   └── pibook-power.service        Runs scripts/power_save.sh before pibook.service starts
│
├── scripts/
│   ├── remove_legacy.sh            Removes a setup.sh install so the package can replace it
│   └── power_save.sh               Boot-time power saving: HDMI/Bluetooth off, CPU governor, LED off
│
├── assets/
│   └── fonts/                      Optional bundled TrueType fonts (OFL licensed)
│                                   Place LiberationSerif-Regular.ttf etc. here
│                                   to override system fonts
│
├── tests/
│   ├── conftest.py                 Isolates tests from hardware, your home folder, and OS commands
│   ├── test_app.py                 State machine, sleep, shutdown/reboot, startup
│   ├── test_buttons.py             GPIO wiring and keyboard mock
│   ├── test_config.py              Settings, preferences, fonts
│   ├── test_display.py             Display driver and display thread, with a stand-in panel
│   ├── test_formats.py             Every book format, and the paginator
│   ├── test_renderer_mock.py       Off-hardware renderer tests
│   ├── test_storage.py             Library database and page caches
│   ├── test_transfer.py            Web server, WiFi manager, ping test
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
    │   ├── base.py                 BookReader and TextBookReader base classes, BookMeta dataclass
    │   ├── paginator.py            Splits paragraphs into display pages; block sentinels
    │   ├── html_text.py            Paragraph extraction from HTML
    │   ├── epub_reader.py          EPUB 2/3 (ebooklib + BeautifulSoup4)
    │   ├── pymupdf_reader.py       PDF, MOBI, AZW, FB2, CBZ, CBR, XPS (PyMuPDF)
    │   ├── txt_reader.py           Plain text and HTML
    │   ├── rtf_reader.py           RTF (striprtf)
    │   └── md_reader.py            Markdown (markdown-it-py)
    │
    ├── storage/
    │   ├── __init__.py
    │   ├── library_db.py           SQLite library, book metadata, reading state
    │   ├── page_cache.py           Disk PNG cache + in-memory packed-buffer LRU
    │   └── struct_cache.py         JSON cache of paginated page/paragraph structure
    │
    ├── input/
    │   ├── __init__.py
    │   └── buttons.py              gpiozero ButtonHandler + keyboard mock
    │
    ├── transfer/
    │   ├── __init__.py
    │   ├── web_server.py           Flask web UI on port 8080
    │   ├── wifi_manager.py         NetworkManager wrapper (nmcli)
    │   └── network_test.py         Ping test (DHCP server + 8.8.8.8)
    │
    └── ui/
        ├── __init__.py
        ├── app.py                  App state machine, screen routing
        └── screens/                (reserved for future screen-module split)
```

---

## 14. Dependencies

All dependencies are listed in `requirements.txt`. The table below explains why each package was chosen.

| Package | Version | Purpose | Rationale |
|---------|---------|---------|-----------|
| `adafruit-blinka` | latest | Hardware abstraction layer for CircuitPython libraries on Linux | Required by `adafruit-circuitpython-epd` to access SPI/GPIO on Raspberry Pi |
| `adafruit-circuitpython-epd` | latest | ePaper display driver for the UC8179 controller | Official Adafruit CircuitPython EPD library; `power_up()` / `write_ram()` / `update()` are the only sequence confirmed to drive this panel |
| `lgpio` | ≥ 0.2 | GPIO backend for gpiozero on Bookworm | Replaces the deprecated `RPi.GPIO` on 64-bit Pi OS; requires `liblgpio-dev` and `swig` to build |
| `pillow` | ≥ 10.1.0 | Image composition and font rendering | Industry standard PIL fork; used for all screen rendering |
| `ebooklib` | ≥ 0.18 | EPUB 2/3 parsing | Most complete Python EPUB library; handles spine, TOC, and metadata |
| `beautifulsoup4` | ≥ 4.12 | HTML parsing within EPUB chapters | Required by ebooklib for XHTML content extraction |
| `gpiod` | ≥ 2.0 | GPIO access for `adafruit-blinka` | Needed by Blinka on Raspberry Pi but not declared as its dependency |
| `PyMuPDF` | ≥ 1.24.3, < 2 | PDF, MOBI, FB2, CBZ, CBR, XPS | Single library supporting 9 formats; renders to PIL Image natively |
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

1. Create `src/formats/myformat_reader.py` inheriting from `TextBookReader`
2. Implement `_parse()`: fill in `self._meta` and return the paragraphs (for image-based pages, implement `BookReader` directly)
3. Add the file extension mapping to `_FORMAT_MAP` in `src/formats/__init__.py`

That's it — the factory, library scanner, and web uploader all use `SUPPORTED_EXTENSIONS` automatically.

**Adding a new UI screen:**

1. Add a new value to the `State` enum in `src/ui/app.py`
2. Add transition logic to the relevant `_handle_*` methods
3. Add a render branch to `_render_current_state()`
4. Add a render function to `src/display/renderer.py` if a new layout is needed

**Adding battery level display:**

Read the PowerBoost 1000C's `LBO` pin (wired to a spare GPIO) with `gpiozero.DigitalInputDevice`:
```python
from gpiozero import DigitalInputDevice
low_battery = DigitalInputDevice(21, pull_up=True)  # LBO pulls low below ~3.2V
is_low = low_battery.is_active
```
Add this reading to the home or settings screen render functions. This gives a binary
low-battery flag, not a percentage — a numeric charge-level readout would require a UPS-style
HAT with I2C battery monitoring instead.

**Changing button layout:**

Edit the BCM pin numbers in `config/settings.yaml`. No code changes required.

**Running the web UI on a different port:**

Change `transfer.web_port` in `config/settings.yaml`.

**Disabling auto-sleep:**

Set `power.sleep_timeout: 0` in `config/settings.yaml`.

---

## 16. Known Limitations and Future Work

**Current limitations:**

- **Shutdown power cutoff is manual.** The PowerBoost 1000C has no auto-detect-halt cutoff, and a GPIO can't hold `EN` low once the Pi has actually lost power (it would just reboot itself). PiBook wires a physical `EN`/`GND` switch instead — flip it after the orderly shutdown completes to fully cut power, flip it back to restart. See §2.3, `docs/hardware_wiring.md`, and `ISSUES.md` [033].
- **Temperature sensitivity.** UC8179 refresh times are rated at 25°C. In cold environments (below ~10°C) refreshes may take significantly longer.
- **MOBI/AZW DRM.** Files purchased from Amazon with DRM enabled cannot be opened. Only DRM-free MOBI/AZW files are supported.
- **Book loading time.** Opening a book at a font size/family combination it hasn't been read at before requires paginating the full text, which takes 5–10 seconds on a Zero 2 W. The display shows the previous screen during this time. (Struct cache misses re-parse; see `ISSUES.md` [022] for the disk-JSON-on-every-hit issue even on cache hits.)
- **No fonts in the repo.** The `.deb` bundles Liberation fonts, but a source checkout does not. If system Liberation fonts are not installed, Pillow's built-in font is used, and page breaks are only estimated. Install with `sudo apt install fonts-liberation`.
- **Several caching/rendering inefficiencies remain open** — see `ISSUES.md` [022] (struct cache has no in-memory layer), [023] (splash/sleep images re-decoded every render), [028] (unnecessary RGB promotion before image resize), [029] (library list reloaded from DB on every navigation).

**Planned improvements:**

- **Book covers** in the library view (extracted cover images displayed as thumbnails)
- **Table of contents navigation** (jump-to-chapter menu in reader via SELECT long press)
- **Bookmarks** (mark pages and jump between them)
- **Search** within a book (text search with page jump)
- **Battery level indicator** on the home and settings screens — a binary low-battery flag is achievable now via the PowerBoost 1000C's `LBO` pin; a numeric percentage readout would still require a UPS-style HAT with I2C monitoring
- **Multiple font options** (allow choosing between bundled fonts)
- **OPDS catalog server** (expose the library as a standard OPDS feed for Calibre and other clients)
- **Further fast-refresh optimization** — DTM2 skip (~130ms) or LUT T1 shortening (~250ms, contrast risk); see `ISSUES.md` [032]

---

## 17. License

MIT License.

Copyright (c) 2026 PiBook contributors.

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

---

*PiBook is an independent open source project and is not affiliated with Adafruit, the Raspberry Pi Foundation, or Amazon.*
