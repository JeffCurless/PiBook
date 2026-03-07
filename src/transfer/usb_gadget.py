"""USB mass storage gadget management.

Uses the g_mass_storage kernel module to make the Pi appear as a USB drive
when connected to a host PC via the OTG USB port.

Requirements (configured by setup.sh):
  - dtoverlay=dwc2 in /boot/config.txt
  - dwc2 and g_mass_storage in /etc/modules
  - A FAT32 image file at config.USB_IMAGE
"""

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import config

log = logging.getLogger(__name__)

_MODULE = "g_mass_storage"


def is_available() -> bool:
    """Return True if the USB image file exists."""
    return Path(config.USB_IMAGE).exists()


def is_active() -> bool:
    """Return True if g_mass_storage is currently loaded."""
    try:
        result = subprocess.run(
            ["lsmod"],
            capture_output=True, text=True, timeout=5
        )
        return _MODULE in result.stdout
    except Exception:
        return False


def enable() -> bool:
    """Load the g_mass_storage module, mounting the USB image as a drive."""
    if not is_available():
        log.error("USB image not found at %s. Run setup.sh first.", config.USB_IMAGE)
        return False

    if is_active():
        log.info("USB gadget already active.")
        return True

    try:
        subprocess.run(
            ["sudo", "modprobe", _MODULE,
             f"file={config.USB_IMAGE}", "stall=0", "ro=0"],
            check=True, timeout=10
        )
        log.info("USB mass storage enabled: %s", config.USB_IMAGE)
        return True
    except subprocess.CalledProcessError as e:
        log.error("Failed to enable USB gadget: %s", e)
        return False


def disable() -> bool:
    """Unload the g_mass_storage module, then import any new books from the image."""
    if not is_active():
        return True
    try:
        subprocess.run(
            ["sudo", "modprobe", "-r", _MODULE],
            check=True, timeout=10
        )
        log.info("USB mass storage disabled.")
    except subprocess.CalledProcessError as e:
        log.error("Failed to disable USB gadget: %s", e)
        return False

    import_books()   # image file is now unlocked; copy new files out
    return True


def import_books() -> int:
    """Mount the USB image read-only and copy new ebook files into ~/Books/.

    Must be called AFTER g_mass_storage is unloaded (module holds exclusive
    lock on the image file while active).

    Returns the number of files copied.
    """
    from formats import SUPPORTED_EXTENSIONS  # lazy import avoids circular dep

    image_path = Path(config.USB_IMAGE)
    if not image_path.exists():
        log.warning("USB image not found, skipping import.")
        return 0

    config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)

    mnt = tempfile.mkdtemp(prefix="pibook_usb_")
    copied = 0
    try:
        subprocess.run(
            ["sudo", "mount", "-o", "loop,ro", str(image_path), mnt],
            check=True, timeout=15
        )
        for f in Path(mnt).rglob("*"):
            if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS:
                dest = config.BOOKS_DIR / f.name
                if not dest.exists():
                    shutil.copy2(str(f), str(dest))
                    log.info("Imported from USB: %s", f.name)
                    copied += 1
    except subprocess.CalledProcessError as e:
        log.error("Failed to mount USB image for import: %s", e)
    finally:
        subprocess.run(["sudo", "umount", mnt], timeout=10)
        Path(mnt).rmdir()

    log.info("USB import complete: %d file(s) copied to %s", copied, config.BOOKS_DIR)
    return copied


def create_image(size_gb: int = 4) -> bool:
    """Create the FAT32 image file used for USB mass storage.

    This is called once by setup.sh, not at runtime.
    """
    image_path = Path(config.USB_IMAGE)
    image_path.parent.mkdir(parents=True, exist_ok=True)

    if image_path.exists():
        log.info("USB image already exists: %s", image_path)
        return True

    size_mb = size_gb * 1024
    log.info("Creating %dGB USB image at %s...", size_gb, image_path)
    try:
        # Create sparse file
        subprocess.run(
            ["sudo", "dd", "if=/dev/zero", f"of={image_path}",
             "bs=1M", f"count={size_mb}", "status=progress"],
            check=True
        )
        # Format as FAT32
        subprocess.run(
            ["sudo", "mkdosfs", "-F", "32", "-n", "PIBOOK", str(image_path)],
            check=True
        )
        log.info("USB image created successfully.")
        return True
    except subprocess.CalledProcessError as e:
        log.error("Failed to create USB image: %s", e)
        return False
