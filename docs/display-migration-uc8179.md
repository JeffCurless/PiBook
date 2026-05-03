# PiBook Display Migration: Pimoroni Inky Impression → Adafruit 6396 (UC8179)

## Overview

Replaces the 7-color ACeP Pimoroni Inky Impression 7.3" (27s refresh) with the Adafruit 6396 7.5" monochrome eInk display (UC8179 controller). Primary gain: dramatically faster refresh (3s full, 1.5s fast, 0.3s partial vs 27s).

| Spec | Current | New |
|------|---------|-----|
| Size | 7.3" | 7.5" |
| Resolution | 800×480 | 800×480 (unchanged) |
| Colors | 7-color ACeP | Monochrome + 4-level grayscale |
| Full refresh | ~27 seconds | ~3 seconds |
| Fast refresh | N/A | ~1.5 seconds |
| Partial refresh | N/A | ~0.3 seconds |
| Form factor | 40-pin HAT | Bare panel (24-pin FPC) + FPC breakout |

---

## Why NOT the eInk Breakout Friend (4224)

The Adafruit eInk Breakout Friend (4224) is **not compatible** with the 6396 display:

- It has only **32KB onboard SRAM** — designed to give memory-constrained microcontrollers (Arduino, Feather MCUs) a framebuffer they can't hold in RAM.
- It supports displays **up to 4.2" (300×400 max resolution)**.
- An 800×480 monochrome frame requires ~47KB (1-bit), which exceeds the buffer entirely.

**The RPi Zero 2 W doesn't need a buffer chip.** With 512MB RAM, it holds the framebuffer in system memory and streams it over SPI directly to the UC8179. All you need is a passive adapter that physically connects the 24-pin FPC to jumper wires.

---

## Parts List

| Item | Adafruit Product # | Notes |
|------|-------------------|-------|
| 7.5" 800×480 Monochrome eInk Display | 6396 | Main display panel |
| 24-pin 0.5mm FPC Breakout (passive) | —  | SparkFun does not carry this. Best options: **Tinkersphere** (24-pin 0.5/1mm dual-pitch FPC to DIP, ~$2.75) or Amazon (search "24-pin 0.5mm FFC breakout", ~$10 for 5-pack). Verify connector contact side (Type-A vs Type-B) matches the FPC cable before ordering. |
| 24-pin 0.5mm FPC Cable | 6385 | Connects display to breakout; check required length |
| Female-to-female jumper wires | — | RPi GPIO ↔ breakout header pins |

---

## Wiring Diagram

FPC pin numbers are from the Adafruit 6396 datasheet (ZJY800480-075AAAMFGN). The passive
breakout maps FPC pins 1:1 to numbered header pins.

```
RPi Zero 2 W                                   Passive FPC Breakout          Adafruit 6396
(40-pin header)           Signal               (24-pin 0.5mm header)         FPC Pin / Name
───────────────           ──────               ─────────────────────         ──────────────
Pin  1  [3.3V]  ──────── VCC ────────────────── Breakout Pin 16 ──────────── Pin 16  VCI
Pin  1  [3.3V]  ──────── VDDIO ──────────────── Breakout Pin 15 ──────────── Pin 15  VDDIO
Pin  6  [GND]   ──────── GND ────────────────── Breakout Pin 17 ──────────── Pin 17  VSS
Pin  6  [GND]   ──────── BS1 (tie LOW) ──────── Breakout Pin  8 ──────────── Pin  8  BS1
Pin 11  [GPIO17] ─────── RST ────────────────── Breakout Pin 10 ──────────── Pin 10  RES
Pin 16  [GPIO23] ─────── BUSY ───────────────── Breakout Pin  9 ──────────── Pin  9  BUSY
Pin 19  [GPIO10] ─────── MOSI ───────────────── Breakout Pin 14 ──────────── Pin 14  SDA
Pin 22  [GPIO25] ─────── DC ─────────────────── Breakout Pin 11 ──────────── Pin 11  D/C
Pin 23  [GPIO11] ─────── SCLK ───────────────── Breakout Pin 13 ──────────── Pin 13  SCL
Pin 24  [GPIO8]  ─────── CS ─────────────────── Breakout Pin 12 ──────────── Pin 12  CS

Breakout pins 1–7, 18–24 = NC / internal panel power (leave unconnected)
```

> **Notes:**
> - GPIO pins 17, 25, 23 are chosen to avoid conflicts with the PiBook button GPIOs (5, 6, 16, 24, 26).
> - **BS1 (FPC pin 8) must be tied LOW** (wire to GND, same as RPi Pin 6) to select SPI mode.
> - **VDDIO (FPC pin 15) must be connected to 3.3V** (same rail as VCI/pin 16) — per datasheet.
> - MISO is not wired — eInk displays are write-only.
> - Do not use 5V; the display and breakout operate at 3.3V only.
> - Double-check FPC cable orientation before connecting; reversing it can damage the display.
> - FPC pins 18–24 (VDD, VPP, VSH1, VGH, VSL, VGL, VCOM) are internal panel power rails driven
>   by the UC8179's onboard DC-DC converter — do not connect these to the Pi.

### RPi Pin Reference

```
RPi Zero 2 W GPIO Header (top view, USB ports at bottom)

 [3.3V] 1  2 [5V]
 [SDA]  3  4 [5V]
 [SCL]  5  6 [GND]
        7  8
  [GND] 9 10
 [GPIO17]11 12       ← RST goes here (pin 11)
        13 14 [GND]
 [GPIO22]15 16[GPIO23]  ← BUSY goes here (pin 16)
  [3.3V]17 18[GPIO24]   ← DO NOT USE pin 18 (BACK button)
 [MOSI] 19 20[GND]
        21 22[GPIO25]   ← DC goes here (pin 22)
  [SCLK]23 24[CE0]      ← CS (SPI0 CE0, pin 24)
   [GND]25 26[GPIO7]
        27 28
        29 30[GND]      ← GPIO5 = PREV button
        31 32           ← GPIO6 = NEXT button (pin 31)
        33 34[GND]
        35 36
  [GPIO26]37 38         ← DO NOT USE pin 37 (POWER button)
   [GND]39 40
```

---

## Software Changes

### 1. `requirements.txt`

Remove `inky>=2.3.0`, add Adafruit Blinka and UC8179 driver:

```diff
-inky>=2.3.0
+adafruit-blinka
+adafruit-circuitpython-uc8179
 pillow>=10.0.0
 ...
```

Install after editing:
```bash
source .venv/bin/activate
pip install -r requirements.txt
```

Enable SPI in raspi-config if not already:
```bash
sudo raspi-config  # Interface Options → SPI → Enable
```

---

### 2. `config/settings.yaml`

Add GPIO pin numbers for the new wiring. Change the existing `display:` section:

```yaml
display:
  width: 480          # leave unchanged (hardware panel width)
  height: 800         # leave unchanged (hardware panel height)
  rotation: -90       # leave unchanged (landscape → portrait)
  # --- NEW fields for UC8179 ---
  cs_pin: 8           # GPIO8 (SPI0 CE0, pin 24)
  dc_pin: 25          # GPIO25 (pin 22)
  reset_pin: 17       # GPIO17 (pin 11)
  busy_pin: 23        # GPIO23 (pin 16)
  refresh_mode: fast  # "full" (3s) | "fast" (1.5s) | "partial" (0.3s)
```

---

### 3. `src/config.py`

Add constants for the new display settings (loaded from settings.yaml):

```python
# After existing DISPLAY_* constants:
DISPLAY_CS_PIN      = get("display", "cs_pin", 8)
DISPLAY_DC_PIN      = get("display", "dc_pin", 25)
DISPLAY_RESET_PIN   = get("display", "reset_pin", 17)
DISPLAY_BUSY_PIN    = get("display", "busy_pin", 23)
DISPLAY_REFRESH_MODE = get("display", "refresh_mode", "full")
```

---

### 4. `src/display/inky_driver.py` — primary rewrite

This is the only file requiring significant changes. The Pimoroni-specific init and show logic is replaced with UC8179 via Adafruit Blinka.

**Init section** — replace `from inky.auto import auto` block with:

```python
import board
import busio
import digitalio
import adafruit_uc8179
import config

def _init_display():
    spi = busio.SPI(board.SCLK, MOSI=board.MOSI)
    cs  = digitalio.DigitalInOut(getattr(board, f"D{config.DISPLAY_CS_PIN}"))
    dc  = digitalio.DigitalInOut(getattr(board, f"D{config.DISPLAY_DC_PIN}"))
    rst = digitalio.DigitalInOut(getattr(board, f"D{config.DISPLAY_RESET_PIN}"))
    busy = digitalio.DigitalInOut(getattr(board, f"D{config.DISPLAY_BUSY_PIN}"))
    return adafruit_uc8179.UC8179(spi, cs, dc, rst, busy,
                                   width=800, height=480)
```

**Image pipeline** — `_prepare_image()` converts RGB PIL Image to grayscale palette the UC8179 expects:

```python
def _prepare_image(img: Image.Image) -> Image.Image:
    w = config.DISPLAY_WIDTH
    h = config.DISPLAY_HEIGHT
    rotation = config.DISPLAY_ROTATION
    if img.size != (w, h):
        img = img.resize((w, h), Image.LANCZOS)
    if rotation:
        img = img.rotate(rotation, expand=True)
    # UC8179 accepts "L" (8-bit grayscale); library quantizes to 4 levels internally
    return img.convert("L")
```

**show() call** — replace `_display.set_image()` + `_display.show()` with:

```python
def _push_to_hardware(img: Image.Image):
    global _consecutive_fast_count
    mode = config.DISPLAY_REFRESH_MODE

    # UC8179: full refresh required every 5 consecutive fast/partial refreshes
    if mode in ("fast", "partial"):
        _consecutive_fast_count += 1
        if _consecutive_fast_count >= 5:
            mode = "full"
            _consecutive_fast_count = 0
    else:
        _consecutive_fast_count = 0

    _display.image(img)
    if mode == "partial":
        _display.update(refresh=adafruit_uc8179.REFRESH_PARTIAL)
    elif mode == "fast":
        _display.update(refresh=adafruit_uc8179.REFRESH_FAST)
    else:
        _display.update(refresh=adafruit_uc8179.REFRESH_FULL)
```

> **Note:** Verify exact Adafruit UC8179 API method names (`image()`, `update()`, refresh constants) against the installed library version. The CircuitPython UC8179 library is at: https://github.com/adafruit/Adafruit_CircuitPython_UC8179

**Mock mode** — keep existing PNG fallback path unchanged; only the `_push_to_hardware()` path changes.

---

### 5. `src/display/renderer.py`

No logic changes required. One comment update:

```diff
-# Color palette for Inky Impression 7-color ACeP display
+# Color palette — maps cleanly to UC8179 4-level grayscale
```

Colors already used (BLACK, WHITE, DARK_GRAY, LIGHT_GRAY) work directly with grayscale rendering.

---

### 6. `src/ui/app.py`

Update stale refresh-time comments referencing 27 seconds:

```diff
-# Hardware refresh takes ~27s; pre-render next page during this window
+# Hardware refresh takes ~3s (full) or ~1.5s (fast); pre-render next page during this window
```

Optionally: pass refresh mode context to `inky_driver.async_show()` so SLEEP uses FULL and page turns use FAST:

```python
# In _handle_reader_next() / _handle_reader_prev():
inky_driver.async_show(img, mode="fast")

# In _sleep():
inky_driver.async_show(sleep_img, mode="full")
```

---

## Setup Steps (after parts arrive)

1. **Physical assembly**
   - Connect 24-pin FPC cable: display panel → eInk Breakout Friend
   - Wire Breakout Friend → RPi Zero 2 W GPIO per diagram above
   - Verify 3.3V only (no 5V lines to the display)

2. **Enable SPI**
   ```bash
   sudo raspi-config  # Interface Options → SPI → Enable
   sudo reboot
   ```

3. **Remove old Inky HAT**, install new dependencies
   ```bash
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

4. **Test display connection**
   ```bash
   python -c "import adafruit_uc8179; print('UC8179 import OK')"
   ```

5. **Run PiBook**
   ```bash
   python src/main.py
   ```
   Confirm home screen appears. On first run use FULL refresh mode.

6. **Test refresh modes**
   - Set `refresh_mode: fast` in settings.yaml, turn pages in READER state
   - Confirm 5th consecutive fast refresh triggers an automatic full refresh

7. **Ghosting check**
   - After 10+ page turns, inspect screen for ghosting
   - If ghosting visible, reduce `refresh_mode` to `full`

---

## Known Constraints

- **No color on covers/home image**: Home screen `pibook.jpg` will render in grayscale. Consider replacing with a high-contrast grayscale version.
- **Ghosting rule**: Never exceed 5 consecutive fast/partial refreshes without a full refresh — tracked by `_consecutive_fast_count` in the driver.
- **Temperature sensitivity**: UC8179 refresh times are rated at 25°C; refresh may be slower in cold environments.
- **Blinka availability**: Adafruit Blinka (`adafruit-blinka`) must be compatible with the RPi Zero 2 W OS version. If issues arise, use `pip install --upgrade adafruit-blinka` and check the Blinka compatibility matrix.
