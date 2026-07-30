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
git clone <repo-url> ~/workspace/ePaper
cd ~/workspace/ePaper
```

## 4. Run Setup

```bash
bash setup.sh
```

This will:
- Install system dependencies
- Enable SPI (for the display) and I2C (for the Bonnet's STEMMA QT port)
- Create a Python virtual environment
- Install all Python packages
- Configure USB gadget mode and power-saving boot overlays (disable Bluetooth, allow HDMI to power off, skip camera probe)
- Create the USB mass storage image
- Install and enable two systemd services: `pibook-power.service` (runs `scripts/power_save.sh` before PiBook starts) and `pibook.service` (the main app)
- Configure passwordless sudo for shutdown, USB gadget control, and WiFi configuration

## 5. Reboot

```bash
sudo reboot
```

PiBook starts automatically after reboot.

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
- Check the Adafruit E-Ink Bonnet 6418 is fully seated on the GPIO header, and the eInk panel's FPC ribbon cable is fully inserted into the Bonnet's connector (see `docs/hardware_wiring.md`).
- Check `journalctl -u pibook -n 50` for errors.

### Buttons not responding
- Verify GPIO pin numbers in `config/settings.yaml` match your wiring.
- Test with `python -c "from gpiozero import Button; b=Button(5); b.wait_for_press(); print('OK')"`.

### Web UI not reachable
- Check WiFi connection: `ip addr show wlan0`
- Check the service is running: `systemctl status pibook`
- Try accessing via IP directly: `http://<ip>:8080`

### USB mass storage not working
- Ensure you're using the **OTG USB port** (labeled "USB"), not the power port.
- Use a data-capable USB cable (not charge-only).
- Verify `/data/pibook.img` exists and `dtoverlay=dwc2` is in `/boot/firmware/config.txt` (or `/boot/config.txt` on older Pi OS releases).

## Manual Operation

```bash
# Start manually (with virtual env)
cd ~/workspace/ePaper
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
cd ~/workspace/ePaper
git pull
source .venv/bin/activate
pip install -r requirements.txt -q
sudo systemctl restart pibook
```
