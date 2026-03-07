#!/usr/bin/env bash
# PiBook setup script — run once on a fresh Raspberry Pi Zero 2 W
# Usage: bash setup.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$SCRIPT_DIR/.venv"
SERVICE_SRC="$SCRIPT_DIR/systemd/pibook.service"
SERVICE_DEST="/etc/systemd/system/pibook.service"
USB_IMAGE="/data/pibook.img"
USB_SIZE_GB=4
BOOKS_DIR="$HOME/Books"

echo "=== PiBook Setup ==="

# 1. System packages
echo "[1/9] Installing system packages..."
sudo apt-get update -qq
sudo apt-get install -y \
    python3-pip python3-venv \
    libopenjp2-7 libatlas-base-dev \
    fonts-liberation \
    dosfstools \
    --no-install-recommends

# 2. Enable SPI (needed for Inky display)
echo "[2/9] Enabling SPI..."
sudo raspi-config nonint do_spi 0 || echo "raspi-config not available (non-Pi system?)"

# 3. Python virtual environment
echo "[3/9] Creating Python virtual environment..."
python3 -m venv "$VENV"
source "$VENV/bin/activate"

# 4. Python dependencies
echo "[4/9] Installing Python packages..."
pip install --upgrade pip -q
pip install -r "$SCRIPT_DIR/requirements.txt" -q

# 5. Create books directory
echo "[5/9] Creating Books directory at $BOOKS_DIR..."
mkdir -p "$BOOKS_DIR"

# 6. USB gadget kernel modules
echo "[6/9] Configuring USB gadget mode..."
BOOT_CONFIG="/boot/config.txt"
if [ -f "$BOOT_CONFIG" ]; then
    if ! grep -q "dtoverlay=dwc2" "$BOOT_CONFIG"; then
        echo "dtoverlay=dwc2" | sudo tee -a "$BOOT_CONFIG"
    fi
else
    echo "  Warning: $BOOT_CONFIG not found. Skipping USB gadget config."
fi

MODULES_FILE="/etc/modules"
for mod in dwc2 g_mass_storage; do
    if ! grep -q "^$mod" "$MODULES_FILE"; then
        echo "$mod" | sudo tee -a "$MODULES_FILE"
    fi
done

# 7. Create USB image file (FAT32, for mass storage gadget)
echo "[7/9] Creating USB storage image ($USB_SIZE_GB GB)..."
sudo mkdir -p "$(dirname "$USB_IMAGE")"
if [ ! -f "$USB_IMAGE" ]; then
    sudo dd if=/dev/zero of="$USB_IMAGE" bs=1M count=$((USB_SIZE_GB * 1024)) status=progress
    sudo mkdosfs -F 32 -n PIBOOK "$USB_IMAGE"
    echo "  USB image created: $USB_IMAGE"
else
    echo "  USB image already exists: $USB_IMAGE"
fi

# 8. Systemd service
echo "[8/9] Installing systemd service..."
# Update the ExecStart path in the service file to match current install location
PYTHON_BIN="$VENV/bin/python"
MAIN_SCRIPT="$SCRIPT_DIR/src/main.py"

sudo tee "$SERVICE_DEST" > /dev/null <<EOF
[Unit]
Description=PiBook eReader
After=network.target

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
sudo systemctl enable pibook.service
echo "  Service installed and enabled."

# 9. sudoers for shutdown/modprobe without password
echo "[9/9] Configuring sudo permissions..."
SUDOERS_FILE="/etc/sudoers.d/pibook"
sudo tee "$SUDOERS_FILE" > /dev/null <<EOF
# PiBook: allow shutdown and USB gadget control without password
$USER ALL=(ALL) NOPASSWD: /sbin/shutdown, /sbin/modprobe, /sbin/rmmod, /bin/mount, /bin/umount, /usr/bin/mount, /usr/bin/umount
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
