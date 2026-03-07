# PiBook — Issue Tracker

Open issues are tracked here until a formal bug tracker is established.
Format: **[ID] Title** — description, affected file(s), proposed fix.

---

## Open

*No open issues.*

---

## Closed

---

### [001] USB mass storage books not imported into library after eject

**Severity:** High — feature does not work as documented
**Affects:** `src/transfer/usb_gadget.py`, `src/storage/library_db.py`, `src/ui/app.py`
**Status:** Fixed

**Description:**
When a user copies ebook files onto the PIBOOK USB drive from a host PC and then ejects it, those files reside inside the FAT32 disk image at `/data/pibook.img`. The library scanner (`library_db.scan_books()`) only walks `~/Books/` — it has no visibility into the unmounted FAT32 image. As a result, books transferred via USB were never added to the library.

**Resolution:**
- Added `import_books()` to `src/transfer/usb_gadget.py`: after `g_mass_storage` is unloaded (releasing the exclusive file lock), loop-mounts the image read-only, copies any new supported files into `~/Books/`, and unmounts.
- `disable()` now calls `import_books()` automatically after unloading the module.
- `toggle_usb()` in `src/ui/app.py` calls `library_db.scan_books()` after `disable()` so newly imported books appear immediately in the UI.
- `setup.sh` sudoers rule extended to include `/bin/mount`, `/bin/umount`, `/usr/bin/mount`, `/usr/bin/umount`.
