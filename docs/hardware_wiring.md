# Hardware Wiring Guide

## Raspberry Pi Zero 2 W GPIO Pinout

```
                         3V3  (1) (2)  5V
                       GPIO2  (3) (4)  5V
                       GPIO3  (5) (6)  GND
                       GPIO4  (7) (8)  GPIO14
                         GND  (9) (10) GPIO15  ← POWER button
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
                      GPIO26 (37) (38) GPIO20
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
| POWER  | GPIO15  | Pin 10       | GND (Pin 9) |

## UC8179 Display Connection

The [Adafruit E-Ink Bonnet 6418](https://www.adafruit.com/product/6418) plugs directly onto
the Pi's 2×20 GPIO header — no passive FPC breakout board or loose jumper wires are needed
for the display. The Bonnet has its own onboard 24-pin FPC connector; connect the Adafruit
6396 7.5" eInk panel (UC8179 chipset) to it directly with the panel's ribbon cable.

The Bonnet's SPI/control pins are fixed by its hardware design and are not user-configurable.
They match the defaults in `config/settings.yaml`'s `display.cs_pin`/`dc_pin`/`reset_pin`/
`busy_pin` (those settings document the fixed assignment — they don't reconfigure it):

| Signal | RPi GPIO | RPi Physical Pin |
|--------|----------|-------------------|
| CS     | GPIO8    | Pin 24            |
| DC     | GPIO22   | Pin 15            |
| RST    | GPIO27   | Pin 13            |
| BUSY   | GPIO17   | Pin 11            |
| MOSI   | GPIO10   | Pin 19            |
| SCLK   | GPIO11   | Pin 23            |
| MISO   | GPIO9    | Pin 21 (unused — eInk displays are write-only) |

**Notes:**
- These pins are dictated by the Bonnet 6418's own hardware and don't need (or support) rewiring.
- They don't conflict with the button GPIOs (5, 6, 16, 24, 15).
- The Bonnet also breaks out a STEMMA QT/Qwiic I2C port and has its own onboard buttons —
  PiBook doesn't use either; the project's 5 physical buttons are wired separately to their
  own GPIO pins (see Button Wiring above).
- Verify the FPC cable's contact side (Type-A vs Type-B) matches the Bonnet's connector
  before inserting it. Reversing the FPC can damage the display.

## Battery Power — Adafruit PowerBoost 1000C

The **Adafruit PowerBoost 1000C** (product 2465) is the battery power solution: a TPS61090 boost
converter (5.2V, 1A+) paired with an MCP73871 load-sharing charger. It is a standalone board wired
to the Pi via jumper wires (not a direct GPIO-header HAT).

| PowerBoost 1000C pin | Connect to |
|-----------------------|------------|
| `5V`   | RPi 5V (Pin 2 or 4) |
| `GND`  | RPi GND (Pin 6, or any other GND pin) |
| `BAT`  | Single-cell (3.7V nominal) LiPo battery, via the onboard JST-PH connector |
| `EN`   | Wire a SPDT switch in series between `EN` and `GND` (see "Power Cutoff Switch" below) — leave unconnected for always-on |
| `LBO`  | Optional — wire to a spare GPIO for a low-battery signal (open-drain, pulls low below ~3.2V) |

**Charging:** connect a micro-USB cable to the PowerBoost 1000C's own micro-USB jack — this is
independent of the Pi's `USB`/`PWR IN` ports. The MCP73871's load-sharing charges the battery
(up to 1A) and powers the Pi at the same time, with no output interruption (true UPS behavior).

**Battery capacity: 2500mAh recommended**, for 4–8 hours of reading time. PiBook's reading duty
cycle (WiFi idle-associated, periodic short eInk refreshes, CPU idle between page turns — software
sleep keeps the CPU active, so there's no deep-sleep power drop between pages) draws an estimated
150–250mA at 5V. Using `hours ≈ 0.666 × capacity(mAh) / current(mA)` (accounts for the TPS61090's
~90% boost efficiency):

| Capacity | @150mA | @200mA | @250mA (conservative) |
|----------|--------|--------|------------------------|
| 1500mAh  | 6.7h   | 5.0h   | 4.0h |
| 2000mAh  | 8.9h   | 6.7h   | 5.3h |
| **2500mAh** | **11.1h** | **8.3h** | **6.7h** |
| 3000mAh  | 13.3h  | 10.0h  | 8.0h |

2500mAh covers the full 4–8h target across all three draw estimates, including the conservative
case, with margin. 2000mAh is a smaller/lighter fallback that still mostly covers the target;
batteries below ~1500mAh risk missing the 4-hour floor under conservative draw.

**Behavioral note:** the PowerBoost 1000C has no built-in auto-detect-halt cutoff. After
`sudo shutdown -h now`, the Pi enters its low-power halt state, but the PowerBoost's 5V output
stays enabled — a small idle draw continues until the board is physically disabled (`EN` pulled
low) or the battery is disconnected. This is why the power cutoff switch below is wired directly
into `EN`/`GND` rather than being driven from a GPIO.

### Power Cutoff Switch

A GPIO **cannot** hold `EN` low on its own: `EN` floats enabled by default, and the moment the Pi
actually halts and loses power, its GPIO output stage goes high-impedance — it stops pulling `EN`
low, the PowerBoost's internal pull-up wins, 5V comes back, and the Pi immediately reboots itself.
A software-only cutoff is therefore a boot loop, not an off switch; holding `EN` low in a way that
survives the Pi losing power needs something that isn't powered by the Pi at all.

The simple fix is a physical **SPDT toggle/slide switch wired in series between `EN` and `GND`**,
independent of any GPIO:

- **To power off:** press and hold the POWER button (≥ 3s) to trigger PiBook's orderly shutdown —
  it saves reading state, closes the book, paints the startup screen to the panel, and runs
  `sudo shutdown -h now`. Once the Pi has halted (a few seconds), flip the switch to pull `EN` to
  `GND`, cutting the PowerBoost's 5V output entirely. Zero idle battery draw while off.
- **To restart:** flip the switch back. `EN` floats enabled again, the PowerBoost's 5V output
  comes up, and the Pi boots fresh — `pibook.service` starts automatically and renders the same
  startup screen that was already on the panel.

This needs no extra components beyond the switch itself, and carries no boot-loop risk since
nothing but the mechanical switch position ever holds `EN` low. See `ISSUES.md` [033].

## Assembly Notes

1. Install Raspberry Pi OS Lite (64-bit) on microSD.
2. Enable SPI via `raspi-config` (Interface Options → SPI → Enable), or let the PiBook package do it.
3. Plug the Adafruit E-Ink Bonnet 6418 onto the Pi's 2×20 GPIO header.
4. Connect the Adafruit 6396 display panel to the Bonnet's onboard 24-pin FPC connector with its ribbon cable.
5. Connect button wires directly to RPi GPIO pins per the Button Wiring table above.
6. Wire the PowerBoost 1000C to the Pi's 5V/GND header pins, connect the battery to its JST
   connector, attach a charging cable to its micro-USB jack, and wire the power cutoff switch
   between `EN` and `GND` per the Power Cutoff Switch section above.
7. Install the PiBook package (see `docs/setup_guide.md`).
8. Reboot — PiBook starts automatically.
