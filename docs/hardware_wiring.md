# Hardware Wiring Guide

## Raspberry Pi Zero 2 W GPIO Pinout

```
                         3V3  (1) (2)  5V
                       GPIO2  (3) (4)  5V
                       GPIO3  (5) (6)  GND
                       GPIO4  (7) (8)  GPIO14
                         GND  (9) (10) GPIO15
                      GPIO17 (11) (12) GPIO18
                      GPIO27 (13) (14) GND
                      GPIO22 (15) (16) GPIO23
                         3V3 (17) (18) GPIO24  ← BACK button
                      GPIO10 (19) (20) GND
                       GPIO9 (21) (22) GPIO25
                      GPIO11 (23) (24) GPIO8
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

## Inky Impression Connection

The Inky Impression plugs directly onto the 40-pin GPIO header.
It uses the following pins internally:

| Signal | GPIO |
|--------|------|
| SPI MOSI | GPIO10 |
| SPI SCLK | GPIO11 |
| SPI CE0 | GPIO8 |
| SPI CE1 | GPIO7 |
| DC | GPIO22 |
| RST | GPIO27 |
| BUSY | GPIO17 |
| I2C SDA (EEPROM) | GPIO2 |
| I2C SCL (EEPROM) | GPIO3 |

**Important:** The Inky Impression occupies most of the GPIO header.
Use female-to-female jumper wires to connect buttons to the exposed
header pins on the Inky Impression HAT's pass-through holes, or use
a GPIO extender/breakout board.

## LiPo SHIM

The Pimoroni LiPo SHIM slides between the Pi and the header (or solders
directly). It uses:

| Signal | GPIO |
|--------|------|
| EN (shutdown) | GPIO4 (optional) |

Connect a single-cell (3.7V nominal) LiPo battery to the JST connector
on the LiPo SHIM.

**Charging:** The LiPo SHIM does NOT include a charger. Use an external
LiPo charger module (e.g., TP4056-based), or replace the LiPo SHIM with
a Pimoroni Pico LiPo or similar HAT that includes charging.

Alternatively, use **PiJuice** for a full UPS solution with charging,
battery monitoring, and software power management.

## Assembly Notes

1. Install Raspberry Pi OS Lite (64-bit) on microSD.
2. Enable SPI and I2C via `raspi-config` or `setup.sh`.
3. Connect Inky Impression to the 40-pin header.
4. Attach button wires to available pass-through pads.
5. Attach LiPo SHIM and battery.
6. Run `setup.sh`.
7. Reboot — PiBook starts automatically.
