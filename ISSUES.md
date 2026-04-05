# PiBook — Issue Tracker

Open issues are tracked here until a formal bug tracker is established.
Format: **[ID] Title** — description, affected file(s), resolution.

---

## Open

*No open issues.*

---

## Closed

---

### [001] USB mass storage books not imported into library after eject

**Severity:** High — feature does not work as documented
**Affects:** `src/transfer/usb_gadget.py`, `src/storage/library_db.py`, `src/ui/app.py`
**Status:** Fixed

**Description:**
When a user copies ebook files onto the PIBOOK USB drive from a host PC and then ejects it, those files reside inside the FAT32 disk image at `/data/pibook.img`. The library scanner (`library_db.scan_books()`) only walks `~/Books/` — it has no visibility into the unmounted FAT32 image. As a result, books transferred via USB were never added to the library.

**Resolution:**
- Added `import_books()` to `src/transfer/usb_gadget.py`: after `g_mass_storage` is unloaded (releasing the exclusive file lock), loop-mounts the image read-only, copies any new supported files into `~/Books/`, and unmounts.
- `disable()` now calls `import_books()` automatically after unloading the module.
- `toggle_usb()` in `src/ui/app.py` calls `library_db.scan_books()` after `disable()` so newly imported books appear immediately in the UI.
- `setup.sh` sudoers rule extended to include `/bin/mount`, `/bin/umount`, `/usr/bin/mount`, `/usr/bin/umount`.

---

### [002] Pages under-filled — text occupies ~50% of display height

**Severity:** Medium — readability significantly degraded
**Affects:** `src/formats/epub_reader.py`, `src/formats/pymupdf_reader.py`
**Status:** Fixed

**Description:**
Text pages were consistently half-empty. Two root causes:
1. `pymupdf_reader._extract_all_text()` treated every source line as a separate paragraph, producing hundreds of tiny single-line "paragraphs". The paginator then added a gap after each one, consuming space rapidly.
2. The paginator used a char-count estimate (`ceil(len(para) / chars_per_line)`) that significantly overestimated line counts for short paragraphs, causing premature page breaks.

**Resolution:**
- `pymupdf_reader._extract_all_text()`: lines within a PyMuPDF text block are now joined with a space into a single paragraph string.
- Paginator replaced char-count estimation with pixel-accurate measurement: `_count_wrapped_lines()` uses `font.getlength()` word-by-word with a shared word-width cache (each unique word is measured only once). This matches the renderer's `_wrap_text()` logic exactly, eliminating page-boundary disagreements.

---

### [003] Paginator slow — font size change took 2+ minutes for 231-page MOBI

**Severity:** High — application appeared frozen after SELECT in reader
**Affects:** `src/formats/epub_reader.py`
**Status:** Fixed

**Description:**
After implementing pixel-accurate line measurement, changing font size triggered re-pagination of the full book. For a 231-page MOBI, `_count_wrapped_lines()` called `font.getlength()` once per word per paragraph — tens of thousands of calls taking 2+ minutes on a Zero 2 W.

**Resolution:**
- Added a shared `word_cache` dict passed to `_count_wrapped_lines()` and `_split_paragraph()`. Each unique word token is measured exactly once across all paragraphs. Common English words like "the" may appear thousands of times; the cache reduces total `getlength()` calls by ~95%.
- A 231-page MOBI now paginates in under 10 seconds.

---

### [004] Font size mismatch — book paginated at startup size, rendered at user-selected size

**Severity:** Medium — `paras_skipped > 0` at non-default font sizes; content lost from pages
**Affects:** `src/ui/app.py`, `src/formats/epub_reader.py`
**Status:** Fixed

**Description:**
`_paginate_paragraphs()` read `config.get("reader", "font_size")` at book-load time (always the startup default). If the user changed font size via SELECT in the reader, the rendered font was larger but the page divisions had been computed for the smaller font. Paragraphs that fit at 16pt overflowed at 18pt, producing `paras_skipped=1` entries in the renderer log.

**Resolution:**
- `config.set("reader", "font_size", new_size)` is now called in both `_show_reader_menu()` and `_cycle_font()` before re-paginating, so the paginator always reads the current font size.
- `_repaginate_current_book()` re-opens and re-paginates the current book when font size changes, restoring the saved page position (clamped to new page count).

---

### [005] Inky GPIO conflict — "Woah there, some pins we need are in use" on boot

**Severity:** Critical — display hardware unusable
**Affects:** `setup.sh`, `/boot/firmware/config.txt`
**Status:** Fixed

**Description:**
On Pi OS Bookworm, the kernel SPI driver claims GPIO8 (SPI0 CS0) via the default `spi-dev` overlay. The Pimoroni `gpiodevice` library (used internally by `inky`) also tries to claim GPIO8, producing the error `Woah there, some pins we need are in use! Chip Select: (line 8, GPIO8) currently claimed by spi0 CS0`.

**Resolution:**
- Added `dtoverlay=spi0-0cs` to `/boot/firmware/config.txt` in `setup.sh`. This overlay removes the kernel's chip-select GPIO claim for SPI0, freeing GPIO8 for the `inky` library to manage directly.

---

### [006] `lgpio` build failure — `swig` and `liblgpio-dev` not installed

**Severity:** High — `pip install` failed, application would not start
**Affects:** `setup.sh`
**Status:** Fixed

**Description:**
On Pi OS Bookworm 64-bit, `gpiozero` requires `lgpio` as its GPIO backend (replacing the deprecated `RPi.GPIO`). Building `lgpio` from source requires `swig` (SWIG interface generator) and `liblgpio-dev` (C library headers). Neither was included in the original `setup.sh` apt package list.

**Resolution:**
- Added `swig` and `liblgpio-dev` to the `apt install` step in `setup.sh`.
- Also added `python3-dev` (required to build C extension modules like `spidev`) and replaced the unavailable `libatlas-base-dev` with `libopenblas-dev`.

---

### [007] Library startup scan slow — 100 EPUBs took 15–30 seconds

**Severity:** Medium — application startup blocked
**Affects:** `src/storage/library_db.py`
**Status:** Fixed

**Description:**
`scan_books()` opened and fully parsed every book file on every startup to check for new additions. A 100-book library required 100 full EPUB/MOBI parses at startup regardless of whether anything had changed.

**Resolution:**
- Added `file_sig TEXT` column to the `books` table (auto-migrated via `ALTER TABLE` on first run).
- `file_sig` stores `"{mtime_ns}:{file_size}"` from `os.stat()` — a ~10 µs operation per file.
- `scan_books()` now skips any file whose stored sig matches the current `stat()` result. Only new or modified files are parsed.
- After the first full scan (which populates all sigs), subsequent startup scans complete in under 1 second for any library size.

---

### [008] Sentences split mid-page — "all-or-nothing" paragraph rendering left large gaps

**Severity:** Low — pages sometimes 70–80% full with unnecessary whitespace at bottom
**Affects:** `src/formats/epub_reader.py`, `src/display/renderer.py`
**Status:** Fixed

**Description:**
The renderer refused to start drawing a paragraph unless the entire paragraph fit on the remaining page space (`if y + line_h * len(lines) > H - mb: break`). This caused the last paragraph of each page to be pushed to the next page in its entirety, leaving visible whitespace. Long paragraphs made this worse.

**Resolution:**
- Added `_split_paragraph()` to `epub_reader.py`: splits a paragraph at a specified wrapped-line boundary using the same word-cache algorithm as `_count_wrapped_lines()`.
- Paginator (`_paginate_paragraphs()`) restructured to use a `deque`. When a paragraph overflows the current page, it is split: the fitting portion is added to the current page, and the remainder is `appendleft`'d back onto the queue to become the first content of the next page. This handles arbitrarily long paragraphs without special-casing.
- Renderer's "skip whole paragraph" guard replaced with a per-line boundary check — lines are drawn until the page edge is reached, preventing any pixel overflow while drawing all content the paginator allocated to the page.
- EPUB `h1`/`h2` headings now always begin a fresh page (matching printed book conventions).
