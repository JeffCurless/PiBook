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

## 3. Build the Package

On a machine with the same OS release and architecture as the reader (it can be the reader itself):

```bash
git clone <repo-url> ~/workspace/PiBook
cd ~/workspace/PiBook
bash packaging/build_deb.sh
scp dist/pibook_*.deb dist/remove_legacy.sh pi@pibook.local:
```

## 4. Install It

If this reader was set up earlier with `setup.sh`, remove that first:

```bash
sudo bash remove_legacy.sh --dry-run   # show what would change
sudo bash remove_legacy.sh             # remove it, after asking
```

This removes the services, sudo rule, `.venv`, and the lines `setup.sh` added to `config.txt`. It
keeps `~/Books`, `~/.pibook` (reading positions), WiFi connections, and the source folder, and saves
your old `settings.yaml` and library versions in `~/pibook-legacy-backup-<date>/`. If you had changed
settings, copy them into `/etc/pibook/settings.yaml` after installing. Add `--delete-code` to delete
the source folder too; it refuses if anything there is not pushed to git.

Then install:

```bash
sudo apt install ./pibook_*.deb
```

The package contains the code, all Python libraries, and the fonts, so nothing is downloaded with
`pip` on the reader. It installs to `/opt/pibook`, with settings in `/etc/pibook/settings.yaml`
(your edits survive upgrades). It runs as the user who ran `sudo`; to choose another, use
`sudo PIBOOK_USER=<name> apt install ./pibook_*.deb`.

The bundled libraries only work with the Python version they were built for. A package built on
Raspberry Pi OS Trixie installs only on Trixie; `apt` refuses it elsewhere.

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
- Verify GPIO pin numbers in `/etc/pibook/settings.yaml` match your wiring.
- Test with `python -c "from gpiozero import Button; b=Button(5); b.wait_for_press(); print('OK')"`.

### Web UI not reachable
- Check WiFi connection: `ip addr show wlan0`
- Check the service is running: `systemctl status pibook`
- Try accessing via IP directly: `http://<ip>:8080`

## Manual Operation

```bash
# Service management
sudo systemctl start pibook
sudo systemctl stop pibook
sudo systemctl restart pibook
journalctl -u pibook -f    # Live logs
```

## Updating

Raise `VERSION` in `src/config.py`, build a new package, copy it over, and install it the same way:

```bash
sudo apt install ./pibook_*.deb
```

## Uninstalling

```bash
sudo apt remove pibook    # or: sudo apt purge pibook, to delete the settings too
sudo reboot
```

Books and reading data are kept.

## Read-Only OS Note

If you've enabled the read-only overlay from `docs/readonly_os_setup.md`, updates only take effect
if you disable the overlay first — see that doc's "Updating After Overlay Is Enabled" section
before running the commands above.
