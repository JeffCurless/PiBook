#!/usr/bin/env bash
# PiBook power saving — runs as root at boot via pibook-power.service
# WiFi is intentionally NOT touched here; it is managed by the PiBook UI.

set -euo pipefail

# ── HDMI ─────────────────────────────────────────────────────────────────────
# Saves ~25-30 mA. tvservice available on Pi OS Bullseye and earlier;
# vcgencmd display_power is the fallback for Bookworm/newer firmware.
if command -v tvservice >/dev/null 2>&1; then
    tvservice -o && echo "power_save: HDMI off (tvservice)"
elif command -v vcgencmd >/dev/null 2>&1; then
    vcgencmd display_power 0 && echo "power_save: HDMI off (vcgencmd)"
else
    echo "power_save: HDMI control not available (skipping)"
fi

# ── Bluetooth ─────────────────────────────────────────────────────────────────
# Saves ~15-20 mA. rfkill soft-blocks the radio; also stop/disable the service
# so it doesn't interfere. dtoverlay=disable-bt in config.txt handles the deep
# hardware-level disable across reboots.
if command -v rfkill >/dev/null 2>&1; then
    rfkill block bluetooth && echo "power_save: Bluetooth blocked"
fi
systemctl disable --now bluetooth.service 2>/dev/null && echo "power_save: bluetooth.service disabled" || true

# ── CPU frequency governor ────────────────────────────────────────────────────
# powersave keeps each core at its minimum frequency when idle (~300 MHz on
# Pi Zero 2 W vs 1000 MHz default). Saves ~10-20 mA under light load.
count=0
for gov in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    if [ -f "$gov" ]; then
        echo powersave > "$gov"
        count=$((count + 1))
    fi
done
[ "$count" -gt 0 ] && echo "power_save: CPU powersave governor set on $count core(s)"

# ── Activity LED ──────────────────────────────────────────────────────────────
# Turns off the green ACT LED. LED sysfs name differs across Pi models.
for trigger in /sys/class/leds/ACT/trigger /sys/class/leds/led0/trigger; do
    [ -f "$trigger" ] && echo none > "$trigger"
done
for brightness in /sys/class/leds/ACT/brightness /sys/class/leds/led0/brightness; do
    [ -f "$brightness" ] && echo 0 > "$brightness"
done
echo "power_save: activity LED off (if available)"

echo "power_save: done"
