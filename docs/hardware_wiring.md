# Hardware Wiring Guide

## Raspberry Pi Zero 2 W GPIO Pinout

```
                         3V3  (1) (2)  5V
                       GPIO2  (3) (4)  5V
                       GPIO3  (5) (6)  GND
                       GPIO4  (7) (8)  GPIO14
                         GND  (9) (10) GPIO15
                      GPIO17 (11) (12) GPIO18  ← BUSY (Bonnet fixed)
                      GPIO27 (13) (14) GND     ← RST  (Bonnet fixed)
                      GPIO22 (15) (16) GPIO23  ← DC   (Bonnet fixed)
                         3V3 (17) (18) GPIO24  ← BACK button
                      GPIO10 (19) (20) GND     ← MOSI (Bonnet fixed)
                       GPIO9 (21) (22) GPIO25  ← MISO (Bonnet fixed, unused)
                      GPIO11 (23) (24) GPIO8   ← SCLK / CS (Bonnet fixed)
                         GND (25) (26) GPIO7
                       GPIO0 (27) (28) GPIO1
                       GPIO5 (29) (30) GND     ← PREV button
                       GPIO6 (31) (32) GPIO12  ← NEXT button
                      GPIO13 (33) (34) GND
                      GPIO19 (35) (36) GPIO16  ← SELECT button
                      GPIO26 (37) (38) GPIO20  ← POWER button
                         GND (39) (40) GPIO21
```

## Button Wiring

Each button connects between its GPIO pin and GND. The internal pull-up
resistors in gpiozero are used, so no external resistors are needed.

| Button | BCM Pin | Physical Pin | Connect to |
|--------|---------|--------------|------------|
| PREV   | GPIO5   | Pin 29       | GND (Pin 30) |
| NEXT   | GPIO6   | Pin 31       | GND (Pin 34) |
| SELECT | GPIO16  | Pin 36       | GND (Pin 34) |
| BACK   | GPIO24  | Pin 18       | GND (Pin 25) |
| POWER  | GPIO26  | Pin 37       | GND (Pin 39) |

## UC8179 Display Connection

The [Adafruit E-Ink Bonnet 6418](https://www.adafruit.com/product/6418) plugs
directly onto the Pi's 2x20 GPIO header — no passive FPC breakout board or
loose jumper wires are needed. The bonnet has its own onboard 24-pin FPC
connector; connect the Adafruit 6396 7.5" eInk panel (UC8179 chipset) to it
directly with the panel's ribbon cable.

The bonnet's SPI/control pins are fixed by its hardware design and are not
user-configurable (these match the defaults in `config/settings.yaml`'s
`display.dc_pin`/`reset_pin`/`busy_pin`; `display.cs_pin` is also defined
there but isn't actually read by `uc8179_driver.py`, which hardwires CS to
`board.CE0`):

| Signal | RPi GPIO | RPi Physical Pin |
|--------|----------|------------------|
| CS     | GPIO8    | Pin 24           |
| DC     | GPIO22   | Pin 15           |
| RST    | GPIO27   | Pin 13           |
| BUSY   | GPIO17   | Pin 11           |
| MOSI   | GPIO10   | Pin 19           |
| SCLK   | GPIO11   | Pin 23           |
| MISO   | GPIO9    | Pin 21 (unused — eInk displays are write-only) |

**Notes:**
- These pins are dictated by the Bonnet 6418's own hardware and don't need (or support) rewiring; the `settings.yaml` values exist to document them, not to reconfigure them.
- They don't conflict with the button GPIOs (5, 6, 16, 24, 26).
- The Bonnet also breaks out a STEMMA QT/Qwiic I2C port and has two onboard user buttons — PiBook doesn't use either; the project's 5 physical buttons are wired separately to their own GPIO pins (see Button Wiring above).
- Verify the FPC cable's contact side (Type-A vs Type-B) matches the Bonnet's connector before inserting it. Reversing the FPC can damage the display.

## PowerBoost 1000C

The Adafruit PowerBoost 1000C sits between the battery and the Pi's 5V
rail (wired point-to-point, not a HAT-style slide-on board). It breaks
out:

| Signal | GPIO |
|--------|------|
| EN (output enable, active-high) | GPIO4 (optional) |
| LBO (low battery, active-low, open-drain) | unused |

Connect a single-cell (3.7V nominal) LiPo battery to the JST connector
on the PowerBoost 1000C, and its 5V/GND output pins to the Pi's 5V
(Pin 2 or 4) and GND.

**Charging:** The PowerBoost 1000C has an on-board LiPo charger
(micro-USB input) with load-sharing, so the Pi can run from USB power
while the battery charges simultaneously.

Alternatively, use **PiJuice** for a full UPS solution with I2C battery
monitoring and software power management.

## Assembly Notes

1. Install Raspberry Pi OS Lite (64-bit) on microSD.
2. Enable SPI via `raspi-config` (Interface Options → SPI → Enable) or `setup.sh`.
3. Plug the Adafruit E-Ink Bonnet 6418 onto the Pi's 2x20 GPIO header.
4. Connect the Adafruit 6396 display panel to the Bonnet's onboard 24-pin FPC connector with its ribbon cable.
5. Connect button wires directly to RPi GPIO pins per the Button Wiring table above.
6. Attach PowerBoost 1000C and battery.
7. Run `setup.sh`.
8. Reboot — PiBook starts automatically.
