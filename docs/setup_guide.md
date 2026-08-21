# Setup Guide

## 1. Prepare the SD Card

1. Download **Raspberry Pi OS Lite (64-bit)** from raspberrypi.com.
2. Flash it to a microSD card using Raspberry Pi Imager.
3. In Imager's advanced settings (gear icon):
   - Set hostname: `pibook`
   - Enable SSH
   - Set username/password
   - Configure WiFi SSID and password
4. Insert card into the Pi and power on.

## 2. Connect via SSH

```bash
ssh pi@pibook.local
```

## 3. Clone the Repository

```bash
git clone <repo-url> ~/workspace/PiBook
cd ~/workspace/PiBook
```

## 4. Run Setup

```bash
bash setup.sh
```

This will:
- Install system dependencies
- Enable SPI for the display
- Create a Python virtual environment
- Install all Python packages
- Install and enable the systemd service

## 5. Reboot

```bash
sudo reboot
```

PiBook starts automatically after reboot.

**Optional — read-only OS:** if you want the OS partition to be read-only (protecting it from
corruption if the physical power-cutoff switch is ever flipped mid-write) with book storage on a
separate writable partition, see `docs/readonly_os_setup.md` instead of continuing below. It's an
extension of this guide, not a replacement — it assumes you've completed steps 1–5 here first.

## 6. Find the Device IP

From another machine on your network:
```bash
ping pibook.local
# or
nmap -sn 192.168.1.0/24 | grep pibook
```

The IP is also shown on PiBook's Settings screen.

## 7. Transfer Your First Book

Open a browser to `http://pibook.local:8080` and upload an EPUB or PDF.

## Troubleshooting

### Display not updating
- Check SPI is enabled: `ls /dev/spi*` should show devices.
- Check the Adafruit E-Ink Bonnet 6418 is fully seated on the GPIO header (see `docs/hardware_wiring.md`).
- Check the eInk panel's FPC ribbon cable is fully seated in the Bonnet's connector and the correct side is facing in.
- Check `journalctl -u pibook -n 50` for errors.

### Buttons not responding
- Verify GPIO pin numbers in `config/settings.yaml` match your wiring.
- Test with `python -c "from gpiozero import Button; b=Button(5); b.wait_for_press(); print('OK')"`.

### Web UI not reachable
- Check WiFi connection: `ip addr show wlan0`
- Check the service is running: `systemctl status pibook`
- Try accessing via IP directly: `http://<ip>:8080`

## Manual Operation

```bash
# Start manually (with virtual env)
cd ~/workspace/PiBook
source .venv/bin/activate
python src/main.py

# Service management
sudo systemctl start pibook
sudo systemctl stop pibook
sudo systemctl restart pibook
journalctl -u pibook -f    # Live logs
```

## Updating

```bash
cd ~/workspace/PiBook
git pull
source .venv/bin/activate
pip install -r requirements.txt -q
sudo systemctl restart pibook
```

If you've enabled the read-only overlay from `docs/readonly_os_setup.md`, updates only take effect
if you disable the overlay first — see that doc's "Updating After Overlay Is Enabled" section
before running the commands above.
