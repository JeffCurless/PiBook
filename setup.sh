#!/usr/bin/env bash
# PiBook setup from source, for developing on the reader itself.
# For a normal install use the .deb package instead (docs/setup_guide.md).
# Usage: bash setup.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$SCRIPT_DIR/.venv"
SERVICE_SRC="$SCRIPT_DIR/systemd/pibook.service"
SERVICE_DEST="/etc/systemd/system/pibook.service"
BOOKS_DIR="$HOME/Books"

if dpkg-query -W -f='${db:Status-Status}' pibook 2>/dev/null | grep -qx installed; then
    echo "The pibook package is installed; this setup would override it." >&2
    echo "Remove it first: sudo apt remove pibook" >&2
    exit 1
fi

echo "=== PiBook Setup ==="

# 1. System packages
echo "[1/8] Installing system packages..."
sudo apt-get update -qq
sudo apt-get install -y \
    python3-pip python3-venv python3-dev \
    libopenjp2-7 libopenblas-dev \
    fonts-liberation \
    swig \
    liblgpio-dev \
    iputils-ping \
    --no-install-recommends

# 2. Enable SPI (required for e-ink display) and I2C (for bonnet STEMMA QT port)
echo "[2/8] Enabling SPI and I2C..."
sudo raspi-config nonint do_spi 0 || echo "raspi-config not available (non-Pi system?)"
sudo raspi-config nonint do_i2c 0 || echo "raspi-config not available (non-Pi system?)"

# 3. Python virtual environment
echo "[3/8] Creating Python virtual environment..."
python3 -m venv "$VENV"
source "$VENV/bin/activate"

# 4. Python dependencies
echo "[4/8] Installing Python packages..."
pip install --upgrade pip -q
pip install -r "$SCRIPT_DIR/requirements-pi.txt" -q

# 5. Create books directory
echo "[5/8] Creating Books directory at $BOOKS_DIR..."
mkdir -p "$BOOKS_DIR"

# 6. Boot config overlays
echo "[6/8] Configuring boot overlays..."
# Pi OS Bookworm uses /boot/firmware/config.txt; older releases use /boot/config.txt
if [ -f "/boot/firmware/config.txt" ]; then
    BOOT_CONFIG="/boot/firmware/config.txt"
elif [ -f "/boot/config.txt" ]; then
    BOOT_CONFIG="/boot/config.txt"
else
    BOOT_CONFIG=""
fi

if [ -n "$BOOT_CONFIG" ]; then
    # Release SPI0 CE0 (GPIO8) from hardware control so adafruit_epd can
    # drive it as a software chip-select via digitalio.
    if ! grep -q "dtoverlay=spi0-0cs" "$BOOT_CONFIG"; then
        echo "dtoverlay=spi0-0cs" | sudo tee -a "$BOOT_CONFIG"
    fi
    # Power saving: disable Bluetooth at hardware level (frees mini-UART)
    if ! grep -q "dtoverlay=disable-bt" "$BOOT_CONFIG"; then
        echo "dtoverlay=disable-bt" | sudo tee -a "$BOOT_CONFIG"
    fi
    # Power saving: allow HDMI to power off when blanked by tvservice
    if ! grep -q "hdmi_blanking" "$BOOT_CONFIG"; then
        echo "hdmi_blanking=2" | sudo tee -a "$BOOT_CONFIG"
    fi
    # No camera attached — skip CSI bus probe at boot
    if ! grep -q "camera_auto_detect" "$BOOT_CONFIG"; then
        echo "camera_auto_detect=0" | sudo tee -a "$BOOT_CONFIG"
    fi
else
    echo "  Warning: boot config.txt not found. Skipping boot overlays."
fi

# 7. Systemd services
echo "[7/8] Installing systemd services..."
# Update the ExecStart path in the service file to match current install location
PYTHON_BIN="$VENV/bin/python"
MAIN_SCRIPT="$SCRIPT_DIR/src/main.py"

# 7a. Power-saving service (runs as root before pibook starts)
POWER_SERVICE_DEST="/etc/systemd/system/pibook-power.service"
POWER_SCRIPT="$SCRIPT_DIR/scripts/power_save.sh"
chmod +x "$POWER_SCRIPT"

sudo tee "$POWER_SERVICE_DEST" > /dev/null <<EOF
[Unit]
Description=PiBook Power Saving
DefaultDependencies=no
After=sysinit.target
Before=pibook.service

[Service]
Type=oneshot
ExecStart=/bin/bash $POWER_SCRIPT
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

echo "  Power-saving service installed."

# 7b. Main PiBook service
sudo tee "$SERVICE_DEST" > /dev/null <<EOF
[Unit]
Description=PiBook eReader
After=network.target pibook-power.service

[Service]
ExecStart=$PYTHON_BIN $MAIN_SCRIPT
WorkingDirectory=$SCRIPT_DIR
Restart=on-failure
User=$USER
Environment=PYTHONPATH=$SCRIPT_DIR/src

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable pibook-power.service pibook.service
echo "  Services installed and enabled."

# 8. sudoers for shutdown/nmcli without password
echo "[8/8] Configuring sudo permissions..."
SUDOERS_FILE="/etc/sudoers.d/pibook"
sudo tee "$SUDOERS_FILE" > /dev/null <<EOF
# PiBook: allow shutdown and WiFi configuration without password
$USER ALL=(ALL) NOPASSWD: /sbin/shutdown, /usr/bin/nmcli
EOF
sudo chmod 440 "$SUDOERS_FILE"

echo ""
echo "=== Setup complete! ==="
echo ""
echo "  Start manually:  source .venv/bin/activate && python src/main.py"
echo "  Start service:   sudo systemctl start pibook"
echo "  View logs:       journalctl -u pibook -f"
echo ""
echo "  Books folder:    $BOOKS_DIR"
echo "  Web UI:          http://<device-ip>:8080  (after starting)"
echo ""
