# PiBook — Issue Tracker

Open issues are tracked here until a formal bug tracker is established.
Format: **[ID] Title** — description, affected file(s), resolution.

---

## Open

---

### [022] Struct cache has no in-memory layer — JSON parsed from disk on every book open

**Severity:** High — hundreds of KB of JSON re-parsed on every book open and font-size change
**Affects:** `src/storage/struct_cache.py` (`get()`)
**Status:** Open

**Description:**
`struct_cache.get()` calls `json.load()` from disk on every invocation. A 300-page EPUB's paginated struct can be 500 KB–2 MB of JSON text. `_repaginate_current_book()` (triggered on every font-size change from SELECT in reader, and from font preview apply) closes and reopens the reader, calling `struct_cache.get()` fresh each time. A user stepping through all 6 font sizes hits 6 full JSON parses in sequence with no in-memory shortcut.

**Resolution:**
Add a module-level `dict` (or single-slot `(key, value)` pair) holding the most recently loaded struct. Clear on `invalidate()`. This makes repeated opens and font-cycling essentially free after the first parse.

---

### [023] Splash and sleep images re-decoded and LANCZOS-resized on every render

**Severity:** High — 200–600 ms of wasted image processing per HOME or SLEEP screen visit
**Affects:** `src/display/renderer.py` (`render_home_screen()`, `render_sleep_screen()`)
**Status:** Open

**Description:**
Both functions call `Image.open()`, `.convert("RGB")`, and `.resize(..., Image.LANCZOS)` unconditionally on every invocation. Every BACK press returning to HOME, every sleep transition, and app startup re-decodes and rescales the same static JPEG from disk. There is no module-level variable caching the scaled result.

**Resolution:**
Store the scaled result in a module-level variable (e.g. `_splash_cache: Image.Image | None = None`) the first time it is computed. On subsequent calls, paste the cached image directly onto a fresh canvas. Invalidate if the configured image path changes (restart required anyway).

---

### [028] render_image_page() promotes grayscale to RGB before LANCZOS resize — 3× extra work

**Severity:** Low — unnecessary memory and CPU overhead for image-based books (CBZ, PDF)
**Affects:** `src/display/renderer.py` (`render_image_page()`)
**Status:** Open

**Description:**
`page_image.convert("L").convert("RGB").resize((new_w, new_h), Image.LANCZOS)` converts the source image to grayscale (1 byte/pixel), then immediately promotes back to RGB (3 bytes/pixel) before the expensive LANCZOS resize. This triples the memory footprint of the resize input and the number of pixels the resize kernel must process. For a 1500×2100 manga page source, the resize takes ~150 ms in "L" mode vs ~450 ms in "RGB" mode on a Pi Zero 2W.

**Resolution:**
```python
scaled = page_image.convert("L").resize((new_w, new_h), Image.LANCZOS).convert("RGB")
```

---

### [029] _goto_library() reloads all books from DB on every navigation including back-from-reader

**Severity:** Low — unnecessary SELECT * + row deserialization on every library open
**Affects:** `src/ui/app.py` (`_goto_library()`), `src/storage/library_db.py` (`list_books()`)
**Status:** Open

**Description:**
`_goto_library()` calls `library_db.list_books()` unconditionally every time, including every `_close_book()` call (BACK from reader). `list_books()` opens a new DB connection and runs `SELECT * FROM books ORDER BY title COLLATE NOCASE` + `fetchall()`, materializing every book row into objects. Library contents only change on `scan_books()`, `delete_book()`, or `on_library_changed()`.

**Resolution:**
Add a `_books_dirty` flag to `App` (default `True`). Set it in `on_library_changed()` and after `rescan()`. In `_goto_library()`, only call `list_books()` when `_books_dirty` is `True`, then clear the flag. Subsequent library visits reuse `self._books`.

---

### [018] Font rendering — anti-aliasing threshold needs tuning per font/size

**Severity:** Low — text is legible but certain letter shapes appear heavier than others
**Affects:** `src/display/uc8179_driver.py` (`_pack_prepared()`), `config/settings.yaml`
**Status:** Open

**Description:**
PIL renders TrueType fonts with sub-pixel anti-aliasing, producing gray-value edge pixels (values ~40–120) around curved and diagonal strokes. When converting the rendered image to 1-bit for the UC8179 display, a hard threshold at 128 converts that fringe to black, making curved/diagonal stroke letters (t, r, g, f, a, h) appear heavier than straight-stroke letters (l, i, n, m).

Observed on the sentence *"A strange feature about the tomb."* — the crossbars of **t**, **f**, curved bowl of **g** and **a**, and the arch of **h** appeared noticeably darker than the surrounding straight-stroke characters.

**Current workaround:**
Threshold raised from 128 → 180 in `_pack_prepared()`. This discards more of the anti-aliasing fringe and produces more even stroke weights. Improvement is visible but the ideal threshold value is font- and size-dependent. The threshold table is precomputed once at module load (`_THRESHOLD_LUT`) so the per-pixel lookup runs in C via `Image.point()`, not a per-call Python lambda.

```python
# src/display/uc8179_driver.py — _pack_prepared()
_THRESHOLD = 180
_THRESHOLD_LUT = [0] * _THRESHOLD + [255] * (256 - _THRESHOLD)

def _pack_prepared(image):
    img_thresh = image.convert("L").point(_THRESHOLD_LUT)
    return img_thresh.convert("1", dither=Image.NONE).tobytes()
```

**To investigate / next steps:**
- Expose threshold as `display.threshold` in `config/settings.yaml` so it can be tuned at runtime without code changes.
- Evaluate super-sampling (render at 2× resolution, scale to 800×480 before threshold) for sharper sub-pixel accuracy.
- Compare `LiberationSans` vs `LiberationSerif` at 18pt and 20pt — serif fonts often fare better on e-ink at reading sizes.
- Ideal threshold likely lies between 160 (bolder) and 200 (thinner); 180 is a reasonable midpoint.

---

### [033] PowerBoost 1000C has no shutdown power cutoff — battery keeps trickling after halt

**Severity:** Low — continued idle battery drain after shutdown, not a functional bug
**Affects:** `src/ui/app.py` (`_shutdown()`); hardware wiring — PowerBoost 1000C `EN` pin
**Status:** Open — design decided (manual `EN`/`GND` switch); physical switch not yet wired in

**Description:**
The PowerBoost 1000C (see `docs/hardware_wiring.md`, `README.md` §2.3) has no built-in
auto-detect-halt cutoff. After POWER long-press triggers `_shutdown()` and `sudo shutdown -h now`
runs, the Pi enters its low-power halt state, but the PowerBoost's 5V output stays enabled — a
small idle draw continues until the board is physically disabled (`EN` pulled low) or the battery
is disconnected.

**Why a GPIO-driven cutoff doesn't work:** the original plan here was to wire `EN` to a spare GPIO
and drive it low from `_shutdown()`. That doesn't produce a stable off state — `EN` floats enabled
by default, and the instant the Pi actually halts and loses power, the GPIO driving it goes
high-impedance too. The PowerBoost's internal pull-up then re-enables the 5V rail and the Pi
reboots itself. A bare GPIO cutoff is a boot loop, not an off switch; holding `EN` low in a way
that survives the Pi losing its own power needs something not powered by the Pi at all.

**Resolution:** a physical SPDT switch wired directly in series between `EN` and `GND`, independent
of any GPIO. `_shutdown()` (`src/ui/app.py`) still performs the orderly software shutdown — save
reading state, close the reader, paint the startup screen, `sudo shutdown -h now` — and the user
flips the switch once the Pi has halted to cut power completely, then flips it back to restart.
Documented in `docs/hardware_wiring.md` ("Power Cutoff Switch") and `README.md` §2.3/§9/§16.
The switch itself still needs to be physically wired in on the hardware.

---

### [035] Read-only root filesystem + separate data partition (design documented, optional)

**Severity:** Low — mitigates a risk, doesn't fix a bug
**Affects:** OS/provisioning only — `docs/readonly_os_setup.md` (new); no code changes
**Status:** Open — documented and available as an optional setup path; not required, not yet applied to any deployed unit

**Description:**
[033]'s manual `EN`/`GND` power-cutoff switch means the Pi's root filesystem can, in principle, be
cut mid-write if the switch is flipped before `_shutdown()`'s `sudo shutdown -h now` has actually
finished halting the system. To remove that risk from the OS itself, `docs/readonly_os_setup.md`
documents converting the root partition to read-only (via `raspi-config`'s `overlayroot`-based
overlay) on a 128GB microSD card, with a second, always-writable ext4 partition holding `~/Books`,
`~/.pibook` (library database, page cache, font prefs — reattached via symlinks, no code changes
needed since `config.py`'s `Path.mkdir(parents=True, exist_ok=True)` is a no-op through an existing
symlink), and NetworkManager's WiFi connection profiles (reattached via a real bind mount, since NM
enforces strict directory/file permissions a bind mount preserves more naturally than a symlink).

**Accepted residual risk:** the data partition's `/etc/fstab` entries use the `nofail` option
specifically so that a failed mount (e.g. filesystem damage from the same kind of bad power cut
this design is meant to reduce) degrades to an empty library and possibly-missing WiFi profiles
rather than blocking boot of `NetworkManager`/`sshd` entirely — but recovering from that state
still requires physically re-seating the card in a USB reader to run `fsck`. This is a deliberate
trade-off (documented in `docs/readonly_os_setup.md`'s "Known, Accepted Trade-offs" and
"Troubleshooting" sections), not an oversight: it only fully eliminates once the manual
power-cutoff switch in [033] is used correctly (orderly shutdown completing before the flip), which
is the same assumption the switch design already depends on.

**Resolution:** N/A — this is a documented, optional setup procedure a user can choose to follow on
their own hardware, not a code change. See `docs/readonly_os_setup.md` for the full runbook.

---

---

## Closed

---

### [039] Books that cannot be opened failed silently

**Severity:** Medium — the upload page reported success, and selecting the book did nothing
**Affects:** `src/formats/`, `src/transfer/web_server.py`, `src/ui/app.py`
**Status:** Fixed

**Description:**
A DRM-protected `.azw` uploaded with a success message, was listed with 0 pages, and did nothing when
selected. The reason was only in the log, as PyMuPDF's generic "Failed to open file".

**Resolution:**
- `formats/drm.py` reads the encryption type from the MOBI header. PiBook does not decrypt such files.
- The upload page rejects protected files, and reports any other file that yields no pages. When several
  files are uploaded, each gets its own result line instead of overwriting the one before.
- Selecting a book that fails to open shows the reason under its title in the library list.

---

### [038] Bugs found in the full code review

**Severity:** High — includes a file-write hole in the web upload and states only a restart could fix
**Affects:** `src/transfer/`, `src/ui/app.py`, `src/storage/`, `src/formats/`, `src/display/`, `src/config.py`, `src/input/buttons.py`
**Status:** Fixed

**Web and WiFi**
- An uploaded file named like `../x.txt` was written outside the books folder. Directories are now dropped.
- The WiFi page inserted the network name as HTML, so a hostile SSID could run a script. It is now plain text.
- Network and profile names containing a colon were cut short (`nmcli -t` escapes them as `\:`).

**Getting stuck**
- Going to sleep twice made SLEEP its own previous state, so no button could wake the device.
- Deleting the open book from the web page while the device slept left the user unable to leave the reader.
- One failed refresh ended the display thread, freezing the screen until restart.
- A damaged `prefs.yaml` (power lost while saving) stopped PiBook from starting. It is now ignored, and
  the file is replaced in one step when saving.
- A database error while saving the position could block closing a book or shutting down.
- Ctrl+C did not exit mock mode, because raw keyboard input delivers it as an ordinary character.

**Wrong pages**
- EPUB chapters followed the order of files in the archive instead of the reading order.
- Replacing a book file kept showing the old text at other font sizes.
- A cached page truncated by power loss could never be displayed again.
- Changing the font during pre-rendering could cache a page under the wrong font.
- One-page scanned PDFs opened as a blank page.
- The widest cell in each table column lost its last character.

**Resolution:** each is fixed and covered by a test, except the pre-render and SSID cases, where the test
checks the guard rather than reproducing the failure. `LAYOUT_VERSION` is now 3, so all books are
paginated again when next opened. Page counts change, so saved positions in EPUBs may shift.

---

### [025] _collect_paragraphs() double-counts nested elements — p inside div found twice

**Severity:** High — text inside nested `<div>`s was shown two or more times
**Affects:** `src/formats/epub_reader.py` (`_collect_paragraphs()`)
**Status:** Fixed

**Description:**
`soup.find_all(["p", "h1", "h2", "h3", "h4", "li", "div"])` returns both a `<div>` and each `<p>` nested inside it. `elem.get_text()` on the `<div>` returns the full inner text including its `<p>` children. There is no check to skip elements whose parent is already in the result set. A chapter with 200 paragraphs inside a wrapper `<div>` produces ~400 entries in `all_paragraphs`, doubling all `_count_wrapped_lines()` calls and paginator work, and producing approximately twice the correct page count.

**Resolution:**
`formats/html_text.py` walks the document in order and yields each piece of text once, including text
that sits directly in a `<div>`, `<section>`, or `<blockquote>` beside nested paragraphs. The HTML reader
had the same bug and uses the same code.

---

### [037] Text silently dropped at page bottoms, worst at large font sizes

**Severity:** High — words missing from books with no visible sign (one novel lost 2,281 words at 28pt sans)
**Affects:** `src/formats/epub_reader.py` (`_paginate_paragraphs()`)
**Status:** Fixed

**Description:**
Two paginator/renderer disagreements. A paragraph (or remainder) taller than a full page was placed
whole on one page, and the renderer clipped its tail. Headings were measured in the regular body font
with the body gap, but drawn in larger bold type with a bigger gap, pushing the last line off the page.

**Resolution:** oversized paragraphs are now split like any other, and headings are measured with the
renderer's font and gap. `test_no_text_lost` in `tests/test_renderer_mock.py` checks that every word is
drawn at every font size. Found while adding centered headings, indents, and justified text.

---

### [036] POWER long-hold shutdown unreliable — raced the short-press sleep refresh

**Severity:** High — shutdown could silently hang, leaving the Pi powered on after the EN/GND
switch workflow expected an orderly halt to have already completed
**Affects:** `src/ui/app.py` (`on_power_short`, `on_power_long`, `_shutdown()`), `src/input/buttons.py`
**Status:** Fixed

**Description:**
The POWER button fired two independent gpiozero handlers: `when_pressed` (immediate, on button-down)
called `on_power_short()` → `_sleep()`, which queues a full-refresh sleep image via `async_show()`
onto the background `display` thread; `when_held` (after `hold_time`, default 3s, while still held)
called `on_power_long()` → `_shutdown()`, which pushes the home/startup screen to the panel via the
*synchronous* `uc8179_driver.show()` — a direct call into the same `_UC8179` driver object, bypassing
the queue entirely. A full-refresh update takes several seconds, so a hold crossing the 3-second
threshold reliably had the sleep refresh from `when_pressed` still in flight on the display thread
when `_shutdown()`'s direct call started driving the SPI bus from the GPIO callback thread — two
threads issuing hardware transactions on the same panel object at once, with no lock between them.
Depending on timing this corrupted the transfer or hung waiting on the panel's BUSY line, and since
`ButtonHandler._fire()` only logs exceptions (it never surfaces a hang), `_shutdown()` could simply
never reach `subprocess.run(["sudo", "shutdown", "-h", "now"])`.

**Resolution:** removed the short-press sleep/wake action entirely — a physical EN/GND switch (see
`docs/hardware_wiring.md`, `ISSUES.md` [033]) now fully cuts power after the orderly shutdown
completes, so a manual sleep toggle no longer served a purpose. POWER now only binds `when_held`;
there is no competing display write racing `_shutdown()`'s panel access. The auto-sleep watchdog
(`run_sleep_watchdog()`, inactivity-triggered) still uses `_sleep()`/`_wake()` unchanged, and any of
the four navigation buttons still wakes the device — POWER is no longer a wake button, only a
shutdown trigger.

**Follow-on bug found once shutdown actually ran:** with the race fixed, `_shutdown()` executed far
enough on hardware to hit a second, pre-existing bug — it called
`renderer.render_home_screen(..., usb_mode=self._usb_mode, ...)`, but `App` never initialized
`_usb_mode` (`AttributeError`) and `render_home_screen()` doesn't even accept a `usb_mode` parameter
(the other call site, in `_render_current_state()`, correctly omits it). This dead argument had
presumably never been reached before, since the display race meant `_shutdown()` rarely got this
far. Removed the stray `usb_mode=self._usb_mode` argument.

---

### [034] `_shutdown()` ran a real `sudo shutdown -h now` on a non-reader machine

**Severity:** High — powered off a real machine unintentionally during development
**Affects:** `src/ui/app.py` (`_shutdown()`)
**Status:** Fixed

**Description:**
`_shutdown()` called `subprocess.run(["sudo", "shutdown", "-h", "now"])` unconditionally, with no
check for whether the app was actually running on the PiBook reader hardware. `uc8179_driver` and
`input.buttons` both already fall back to mock mode when their respective hardware isn't present,
but `_shutdown()` didn't consult either flag, so reaching the shutdown path during mock-mode
development — e.g. the keyboard mock's `x` key (POWER long) — issued a real, passwordless (per
`setup.sh`'s sudoers entry) OS shutdown against whatever machine happened to be running the code.
This is exactly what happened during development: mock-mode testing shut down a real machine.

**Why a Raspberry-Pi-identity check isn't the fix:** the first fix attempt added a
`/proc/device-tree/model` check (`config.IS_RASPBERRY_PI`) to gate the shutdown call. That's wrong
for this project specifically — development can happen *on* a Raspberry Pi that isn't the reader
hardware (e.g. a Pi-based workstation), so a "is this some Raspberry Pi" check doesn't distinguish
"this is the eReader" from "this is any other Pi in the house." It would not have prevented this
exact incident.

**Resolution:** gate the real shutdown call on `uc8179_driver.is_mock()` instead — a new accessor
around the module's existing `_MOCK` flag, which is already set correctly based on whether the
actual UC8179 panel hardware responded at startup, independent of what SoC is underneath. If no
panel was detected, `_shutdown()` logs a warning and skips `subprocess.run(...)` entirely.

---

### [032] Bulk SPI writes at 1 MHz + fixed sleeps in adafruit_epd refresh path

**Severity:** Medium — ~1.5 s of avoidable overhead per fast page turn
**Affects:** `src/display/uc8179_driver.py` (`display_packed()`, `_refresh_and_wait()`), `config/settings.yaml` (`display.spi_baudrate`)
**Status:** Fixed — hardware-validated. Fast page turns: 2.6 s → 1.1 s.

**Description:**
With the panel kept powered ([031]), fast refreshes measured 2.6 s. The adafruit_epd source explains where it went:
1. The library configures the SPI bus at **1 MHz** — both 48 KB DTM buffers took ~0.8 s of pure bit-clocking.
2. `update()` sleeps a fixed 0.1 s after DRF, `busy_wait()` polls at 0.1 s granularity and always sleeps 0.2 s after BUSY clears, and our driver called `busy_wait()` a second time after `update()` — paying the 0.2 s tail twice.

**Resolution:**
1. `display_packed()` reconfigures the locked SPI bus to `display.spi_baudrate` (default 8 MHz) before the bulk DTM writes; back off via settings.yaml if the panel shows corruption.
2. `_refresh_and_wait()` replaces `_epd.update()` + `_epd.busy_wait()`: sends DRF, waits (bounded) for BUSY to assert, then polls GET_STATUS/BUSY at 10 ms granularity with no trailing sleep.
3. Per-phase debug log (`Refresh phases: init/DTM write/waveform`) attributes the remaining time.

**Validation result (hardware, 2026-07-23):**
Steady 1.1 s per fast page turn: init 0 ms (power/LUT skip confirmed working), DTM write 260 ms (both buffers at 8 MHz + command/Python overhead), waveform 876–885 ms. No image corruption at 8 MHz. Note: the true fast waveform + BUSY time is ~880 ms — the ~350 ms figure recorded in [019] was an underestimate. The waveform is now the dominant term; further gains require LUT timing changes ([018]-adjacent territory) rather than driver overhead removal.

---

### [031] Panel kept powered between refreshes

**Severity:** Medium
**Affects:** `src/display/uc8179_driver.py` (`display_packed()`, `power_down_if_idle()`, `_show_worker()`), `config/settings.yaml` (`display.idle_powerdown`)
**Status:** Fixed — hardware-validated. Fast page turns: 3.7 s → 2.6 s.

**Description:**
`display()` previously ran `power_up()` → refresh → `power_down()` on every call. The driver now tracks `_powered` and `_lut_mode`: fast/partial refreshes skip `power_up()` and the fast-LUT reload when the panel is already powered. The display worker powers the panel down (POF) after `display.idle_powerdown` seconds (default 60) with no new frames; `0` restores power-down-after-every-refresh. Full refreshes replicate the validated cold sequence (POF → reset → OTP init).

**Validation result (hardware, 2026-07-23):**
Consecutive fast page turns measured at a steady 2.6 s (was 3.7 s) with `Frame ready in 0.0ms` — the packed-buffer cache and prerender kept every page turn a memory hit. The `power_up()` overhead was therefore ~1.1 s; the remaining 2.6 s is addressed in [032].

---

### [021] Page cache hits still decode PNG from disk — no in-memory layer

**Severity:** High — full SD-card read + PNG decompression on every page navigation
**Affects:** `src/storage/page_cache.py`, `src/ui/app.py` (`_render_current_state()`), `src/display/uc8179_driver.py`
**Status:** Fixed

**Description:**
`page_cache.get()` called `Image.open(path)` on every cache hit, so every page turn paid an SD-card read and PNG decode, followed by RGB rotation, grayscale conversion, thresholding, and 1-bit packing on the display thread.

**Resolution:**
Went further than the originally proposed PIL-Image memory layer: the memory layer stores the final packed 1-bit DTM buffer (48 KB) instead of a decoded RGB image (~1.1 MB). `uc8179_driver.pack_image()` performs rotate + threshold + pack once; `page_cache.get_packed()`/`put_packed()` hold the last 16 buffers in an `OrderedDict` LRU (~0.75 MB max) guarded by a lock. A memory hit hands display-ready bytes straight to SPI via `display_packed()` — zero image processing on the page-turn path. The prerender worker populates the packed layer for pages N±1. Disk PNGs remain as the persistent second layer; memory layer is evicted by `clear_all()` and `invalidate_book()`. The threshold also moved from a Python lambda to a 256-entry `point()` table that runs in C.

---

### [024] save_reading_state() called on every page turn — SQLite connect per page flip

**Severity:** Medium — connection setup + SD write on every PREV/NEXT press
**Affects:** `src/ui/app.py` (`_handle_prev()`, `_handle_next()`, `_sleep()`)
**Status:** Fixed

**Description:**
`_handle_prev()` and `_handle_next()` called `library_db.save_reading_state()` synchronously on every page turn, opening a new SQLite connection and writing to the SD card per button press.

**Resolution:**
Removed the calls from the page-turn handlers. Reading position is persisted at the durability points: `_close_book()`, `_shutdown()`, `_repaginate_current_book()`, and (newly added) `_sleep()` — covering the power-button-off usage pattern. A hard power loss mid-session loses at most the position since the last of those events.

---

### [026] buf_neg XOR computed unconditionally even when unused in fast/partial mode

**Severity:** Low — 10–30 ms Python loop wasted on every fast/partial display update
**Affects:** `src/display/uc8179_driver.py` (`display_packed()`)
**Status:** Fixed

**Description:**
`buf_neg = bytes(b ^ 0xFF for b in buf)` ran unconditionally; in fast/partial mode after the first frame the result was never used.

**Resolution:**
The inverse-buffer computation now lives inside the full-refresh/first-frame `else` branch of `display_packed()`, where it is actually needed. Fast page turns skip the 48,000-byte XOR loop entirely.

---

### [027] Prerender only covers page N+1 — backward navigation always hits cold cache

**Severity:** Medium — full synchronous PIL render while lock held on every PREV press
**Affects:** `src/ui/app.py` (`_start_prerender()`)
**Status:** Fixed

**Description:**
The prerender candidate tuple contained only `page_index + 1`, so PREV always missed the cache and rendered synchronously under the App lock, blocking GPIO callbacks.

**Resolution:**
Candidates are now `(page_index + 1, page_index - 1)`. The worker also checks the packed memory layer first, reuses disk PNGs when present (decode + pack only, no re-render), and stores the packed display buffer so both NEXT and PREV are memory hits.

---

### [030] Auto-full refresh limit removed — unlimited fast refreshes validated on hardware

**Severity:** Medium — potential cumulative ghosting / long-term panel DC imbalance
**Affects:** `src/display/uc8179_driver.py` (`_UC8179.display()`)
**Status:** Fixed — hardware-validated, 40 consecutive fast page turns with no leftover artifacts

**Description:**
The "5 consecutive fast/partial refreshes then force a full refresh" behavior was software-imposed, not a hardware requirement. The UC8179 controller enforces no refresh-count limit; the `_fast_count` counter and `display.auto_full` config were a conservative guard against ghosting buildup, and the value 5 was arbitrary (never measured). All of that code was removed (`_fast_count`, `_MAX_FAST_REFRESHES`, `config.DISPLAY_AUTO_FULL`, `auto_full` in settings.yaml) — fast refreshes now run indefinitely.

Full refreshes still occur naturally: state transitions (open book, menus, home) use the config default `full` mode, so the panel gets a full clean at every reading-session boundary. Only sustained in-book page turning is fast-only.

**Validation result (hardware):**
40 consecutive fast page turns showed no ghost text accumulation and no visible artifacts. The DTM2 = actual-previous-frame comparison (from [019]) keeps drive limited to genuinely changed pixels, which appears sufficient to prevent buildup. If ghosting is ever observed in longer sessions, reinstate the promotion counter with a measured threshold.

---

### [020] Font objects loaded from disk on every render — no cache

**Severity:** High — 30–150 ms of unnecessary FreeType file I/O per button press
**Affects:** `src/display/renderer.py` (`_load_font()`, all `render_*` call sites)
**Status:** Fixed

**Description:**
`_load_font()` calls `ImageFont.truetype(path, size)` unconditionally on every invocation with no module-level cache. Every button press loads 2–5 font objects from disk: `render_text_page()` loads 2 (body + status), `render_list_screen()` loads 3 (header, item, sub), `render_font_preview()` loads 4. On a Pi Zero 2W, each `truetype()` call takes 10–30 ms (file I/O + FreeType rasterizer setup). The only font caching that exists is `_hfont_cache`, a local dict inside `render_text_page()` that covers heading variants for a single call only.

**Resolution:**
Added `@functools.lru_cache(maxsize=32)` to `_load_font()`. All but the first call for each `(size, family, bold)` combination are now a dict lookup. `maxsize=32` comfortably covers all combinations in use (6 font sizes × 3 families × 2 weights = 36 theoretical max, but in practice fewer than 15 distinct combinations are ever requested).

---

### [019] Fast/partial refresh LUT tables need hardware validation

**Severity:** Medium
**Affects:** `src/display/uc8179_driver.py` (`_LUT_FAST`, `_UC8179._load_fast_lut()`, `display()`)
**Status:** Fixed — hardware-validated. Fast mode: 3.7 s vs 6.4 s full (42% faster).

**Root causes:**
1. **Reversal waveform**: Original LUT had T3=30, T4=5 (non-zero). The UC8179 executed phases C and D with opposite voltage to phases A and B, driving pixels to the new state then immediately reversing back to the old state. Visual: new page flashed briefly, then old page restored. Fix: T3=0, T4=0 — only phases A (30 units) and B (5 units) execute.
2. **Wrong DTM2 for fast mode**: Fast mode used `~buf` (all pixels appear "previously white") as DTM2. The panel state after any non-initial refresh has real black content; the wrong reference caused waveform direction errors from the second refresh onward. Fix: fast and partial both use `_last_buf` (actual previous frame) as DTM2 — same as partial mode already did.
3. **Per-call mode override added**: `display()`, `async_show()`, `show()` accept an optional `mode` parameter. App layer sends `"fast"` for page turns, `"partial"` for list cursor moves; state transitions use the config default (`full`).

**Waveform timing** (T in ~10 ms waveform clock units): T1=30 (drive), T2=5 (settle), T3=0, T4=0, repeat=1. Total panel update time ~350 ms; full refresh cycle including `power_up()` overhead: 3.7 s.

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
- `pymupdf_reader._extract_all_text()`: lines within a PyMuPDF text block are now joined with a space into a single paragraph string. (Cross-block merging for mid-sentence soft breaks was added later in [017].)
- Paginator replaced char-count estimation with pixel-accurate measurement: `_count_wrapped_lines()` uses `font.getlength()` word-by-word with a shared word-width cache (each unique word is measured only once). The intent was to match the renderer's `_wrap_text()` logic; a remaining algorithm mismatch (full-string vs. per-word measurement) was corrected in [016].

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

### [005] Display driver GPIO conflict — GPIO8 chip-select claimed by the kernel on boot

**Severity:** Critical — display hardware unusable
**Affects:** `setup.sh`, `/boot/firmware/config.txt`
**Status:** Fixed

**Description:**
On Pi OS Bookworm, the kernel SPI driver claims GPIO8 (SPI0 CS0) via the default `spi-dev` overlay. `adafruit_epd` needs to drive GPIO8 itself as a software-controlled chip-select pin via `digitalio`, and fails to initialize the display while the kernel still holds the pin.

**Resolution:**
- Added `dtoverlay=spi0-0cs` to `/boot/firmware/config.txt` in `setup.sh`. This overlay removes the kernel's chip-select GPIO claim for SPI0, freeing GPIO8 for `adafruit_epd` to manage directly.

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

---

### [009] Status bar text unreadable

**Severity:** Low — cosmetic but affects usability
**Affects:** `src/display/renderer.py`
**Status:** Fixed

**Description:**
The status bar at the bottom of every reader page used 11pt `DARK_GRAY (80,80,80)` text. At normal reading distance on the ePaper panel the title and page number were too small and too low-contrast to read comfortably.

**Resolution:**
- Status bar font size increased from 11pt to 15pt.
- Text color changed from `DARK_GRAY` to `BLACK (0,0,0)`.
- `STATUS_H` constant increased from 18 to 22px to give the larger text sufficient vertical room.

---

### [010] Auto-sleep locked device when POWER button not wired

**Severity:** High — device became unresponsive with no recovery path
**Affects:** `config/settings.yaml`
**Status:** Fixed

**Description:**
The default `sleep_timeout` was 300 seconds. During early hardware bring-up the POWER button (GPIO 26) was not yet wired. After 5 minutes of inactivity the application entered `State.SLEEP` with no way to wake it — the only recovery was a hard power cycle.

**Resolution:**
- Default changed to `sleep_timeout: 0` (disabled) in `config/settings.yaml`.
- The sleep watchdog already short-circuits on `sleep_timeout <= 0`; no code change was needed.
- Set to a non-zero value once the POWER button is physically connected.

---

### [011] Home screen lacked visual identity

**Severity:** Low — cosmetic / UX
**Affects:** `src/display/renderer.py`
**Status:** Fixed

**Description:**
The home screen displayed only a plain text "PiBook" heading, a separator line, and button hints on a white background — no visual branding or imagery.

**Resolution:**
- `render_home_screen()` now loads `pibook.jpg` from the project root directory.
- The image is scaled to the full display width (480px, aspect ratio preserved) and the top 580px are pasted into the upper 72% of the 480×800 canvas.
- The lower 220px form a "text strip" below a `DARK_GRAY` separator line containing the continue-reading hint, button guide, and WiFi URL — all rendered in `BLACK`.
- If `pibook.jpg` is missing the function renders normally with a white background in the image area.

---

### [012] Image preparation delayed hardware update start

**Severity:** Low — added unnecessary latency before ePaper refresh
**Affects:** `src/display/uc8179_driver.py`
**Status:** Fixed

**Description:**
RGB mode conversion, −90° rotation, and resize ran inside the `display` worker thread immediately before `_display.set_image()`. This added 10–50ms of work that blocked the 27-second hardware update from starting, and was performed serially rather than in parallel with other activity.

**Resolution:**
- Extracted `_prepare_image()` helper containing the conversion, rotation, and resize steps.
- `async_show()` now calls `_prepare_image()` on the calling thread (while the previous display update is still running on the worker thread), then enqueues the fully prepared image.
- The display worker calls `_display.set_image()` and `_display.show()` directly with no preprocessing overhead.
- Direct callers of `show()` (sleep screen, `clear()`) continue to call `_prepare_image()` inside `show()` unchanged.

---

### [013] Per-book font size not remembered between sessions

**Severity:** Medium — users had to re-select preferred font size every time a book was opened
**Affects:** `src/storage/library_db.py`, `src/ui/app.py`
**Status:** Fixed

**Description:**
Font size was a single global runtime value (`App._font_size`). When a book was closed and reopened — or after a restart — it always paginated at the config default (16pt) regardless of what size had been selected for that book. Users who preferred larger text had to cycle through font sizes again on every session.

**Resolution:**
- Added `font_size INTEGER NOT NULL DEFAULT 0` column to the `reading_state` table, auto-migrated via `ALTER TABLE` in `library_db.init()` on first startup after the update.
- `save_reading_state()` now accepts and persists the current `font_size` alongside `page_index`.
- `_open_book()` reads the saved `font_size` and, if non-zero and different from the current setting, calls `config.set("reader", "font_size", saved_size)` and re-paginates the book before displaying.
- Each book can be read at a different size; the preference is remembered indefinitely and survives restarts.

---

### [015] Sleep blocked main lock and only POWER button could wake

**Severity:** Medium — sleep transition held `App._lock` for ~27 seconds; no recovery path when POWER button not wired
**Affects:** `src/ui/app.py`
**Status:** Fixed

**Description:**
`_sleep()` called `uc8179_driver.show()` (the blocking synchronous variant), which ran the full ~27-second ePaper hardware refresh while holding no lock but blocking the calling thread. For watchdog-triggered sleep this blocked the watchdog thread for 27s. Additionally, only `on_power_short()` checked for `State.SLEEP` and called `_wake()` — the four navigation buttons did nothing in SLEEP state, making recovery impossible when the POWER button is not yet wired.

**Resolution:**
- `_sleep()` changed to call `uc8179_driver.async_show()` — the sleep screen is queued and the method returns immediately.
- Added `_wake_if_sleeping()` helper: returns `True` and calls `_wake()` if currently in `State.SLEEP`.
- `on_prev()`, `on_next()`, `on_select()`, and `on_back()` each call `_wake_if_sleeping()` first and return early if it fires, so any button wakes the device without also performing its normal action.

---

### [016] Word-wrap mismatch between renderer and paginator caused orphaned line fragments

**Severity:** Low — occasional short lines like "but it" stranded alone due to different wrap points
**Affects:** `src/display/renderer.py`
**Status:** Fixed

**Description:**
The paginator's `_count_wrapped_lines()` summed individual word widths (`word_w + space_w + next_word_w`), while the renderer's `_wrap_text()` measured the full growing line string via `font.getlength("word1 word2 word3")`. PIL applies inter-word kerning when measuring multi-character strings, so the full-string measurement could be slightly wider than the sum of individual word widths. This caused the renderer to wrap a line one word earlier than the paginator expected, producing short orphaned fragments (e.g., "but it" alone on a line) at paragraph ends.

**Resolution:**
- `renderer._wrap_text()` rewritten to use the same per-word summation as the paginator: accumulate `current_w += space_w + word_w` and wrap when the next word would exceed `max_width`.
- Both algorithms now produce identical wrap points for any paragraph, eliminating the discrepancy.

---

### [017] MOBI mid-sentence soft breaks created single-word or short-phrase orphan paragraphs

**Severity:** Low — visible as unnaturally short lines in the middle of flowing text
**Affects:** `src/formats/pymupdf_reader.py`
**Status:** Fixed

**Description:**
PyMuPDF extracts MOBI text as one layout block per physical line from the source document. `_extract_all_text()` joined lines *within* a block into one paragraph string, but treated each block as a separate paragraph. A sentence split by a soft line break in the original MOBI (e.g., "...not repeated, but it" / "had been sufficient...") became two separate paragraphs. The first paragraph word-wrapped so "but it" appeared alone on its final line, then the next paragraph started on a fresh line, making the sentence look broken.

**Resolution:**
- `_extract_all_text()` now accumulates blocks into a `pending` string, only flushing to `paragraphs` when a block ends with sentence-terminal punctuation (`.!?"'\u2019\u201d\u2026)`).
- Blocks ending mid-sentence are merged with the following block, producing natural sentence-length paragraphs regardless of how the source MOBI laid out its lines.
