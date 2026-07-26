# Read-Only OS Setup (Optional, Advanced)

This guide converts a PiBook installation to a **read-only root filesystem**, with book storage,
the library database, page cache, and font preferences on a **separate writable data partition**.
This protects the OS from corruption if the device's physical power-cutoff switch (see
`docs/hardware_wiring.md`, "Power Cutoff Switch") is ever flipped mid-write, while keeping your
books and reading state genuinely persistent.

This is an extension of the base install in `docs/setup_guide.md` — follow that guide's steps
first (Phases A below assumes you're starting fresh, but the commands are the same either way).
It targets a **128GB microSD card** and assumes you have a second Linux machine with a USB SD card
reader available (referred to below as "the dev machine" — this does not have to be anything
special, just something that can read/write a raw block device with `parted`/`resize2fs`).

**Time required:** roughly 45–60 minutes, plus two physical card swaps.

**You will lose easy in-place upgradability.** Once the overlay is enabled (Phase D), applying any
OS or PiBook update requires temporarily disabling the overlay, rebooting, updating, then
re-enabling it — see "Updating After Overlay Is Enabled" below. This is normal and expected for a
read-only appliance-style install; if you plan to iterate on PiBook's code frequently, do that
first and treat Phase D as the last thing you do before putting the device into regular use.

---

## Partition Layout

| Partition | Filesystem | Size | Contents |
|-----------|-----------|------|----------|
| p1 (boot) | FAT32 | ~512MB | Kernel, `config.txt`, `cmdline.txt` — as flashed, untouched |
| p2 (root) | ext4 | 16GB | OS + PiBook install (`.venv`, `src/`, `config/settings.yaml`) — becomes read-only in Phase D |
| p3 (data) | ext4 | remainder (~100GB+) | `Books/`, `.pibook/` (library.db, cache, prefs.yaml), NetworkManager WiFi profiles — always writable |

16GB for root is deliberately generous — a fresh Pi OS Lite install plus PiBook's dependencies
typically uses 2–3GB, but leaving headroom for kernel package churn over the device's service life
costs nothing on a 128GB card.

---

## Phase A — Normal First Boot & Install

Do this exactly as `docs/setup_guide.md` describes, with a few extra checks at the end.

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In the advanced settings
   (gear icon): set hostname `pibook`, enable SSH, set username/password, configure WiFi.
2. Boot the Pi and SSH in:
   ```bash
   ssh pi@pibook.local
   ```
   Root will auto-expand to fill the entire 128GB card on this first boot. That's expected and
   fine — this full-size state is temporary; Phase B shrinks it back down.
3. Update the OS:
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   ```
4. Clone and install PiBook:
   ```bash
   git clone <repo-url> ~/workspace/PiBook
   cd ~/workspace/PiBook
   bash setup.sh
   sudo reboot
   ```
   After reboot, confirm PiBook is running and the web UI is reachable at
   `http://pibook.local:8080`.
5. Clean up and check actual root usage against the 16GB target:
   ```bash
   sudo apt clean && sudo apt autoremove --purge -y
   df -h /
   ```
   If usage is unexpectedly close to 16GB, increase the target size in Phase B accordingly.
6. Check which swap mechanism is active — this determines whether you need the swap step in
   Phase D:
   ```bash
   swapon --show
   ```
   Note the result. If it shows a `zram0` device, no action is needed later. If it shows a real
   file path (typically `/var/swap`, from `dphys-swapfile`), you'll need to either disable it or
   relocate it onto the data partition in Phase D — see that section.
7. **Pre-flight check** — confirm first-boot customization fully completed and won't re-trigger on
   a later boot:
   ```bash
   grep -o 'resize\|systemd\.run=' /boot/firmware/cmdline.txt   # should print nothing
   test -f /boot/firmware/firstrun.sh && echo "STALE - do not proceed to Phase B"
   ```
   If either check finds something, first boot didn't fully finish its customization/resize
   cycle — reboot once more and re-check before continuing; don't proceed to Phase B with stale
   state, since a later boot's initramfs could silently re-grow root's partition table entry over
   the data partition you're about to create.
8. Power off cleanly:
   ```bash
   sudo systemctl poweroff
   ```

---

## Phase B — Repartition (on the dev machine)

Move the card from the (now powered-off) Pi into your dev machine's USB SD card reader. All
commands in this phase run on the **dev machine**, not the Pi.

1. Identify the reader's block device. Do **not** assume `/dev/mmcblk0` — that naming only applies
   when the card is read directly by a Pi's own SD slot; a USB reader shows up as `/dev/sdX`.
   ```bash
   lsblk
   ```
   Unmount anything your desktop environment auto-mounted for this device (adjust `sdX` to match):
   ```bash
   sudo umount /dev/sdX1 /dev/sdX2 2>/dev/null
   ```
2. Confirm the partition table type — Raspberry Pi OS still ships MBR (`msdos`), which caps you at
   4 primary partitions (fine, we're using 3) and uses `mkpart primary <fs> <start> <end>` syntax:
   ```bash
   sudo parted /dev/sdX print
   ```
3. Shrink the root filesystem, then the partition table entry. Shrink the filesystem to slightly
   **below** your target size, not exactly to it — `resize2fs`'s block-count math and `parted`'s
   MB/GB math round differently, and a filesystem that ends up larger than its partition is a
   classic, avoidable corruption cause.
   ```bash
   sudo e2fsck -f /dev/sdX2
   sudo resize2fs /dev/sdX2 15800M
   sudo parted /dev/sdX resizepart 2 16GiB
   sudo e2fsck -f /dev/sdX2
   ```
4. Create the data partition in the freed space and format it:
   ```bash
   sudo parted /dev/sdX mkpart primary ext4 16GiB 100%
   sudo mkfs.ext4 -L pibook-data /dev/sdX3
   ```
5. Move the card back to the target Pi.

---

## Phase C — Populate the Data Partition

Boot the Pi with the repartitioned card and SSH back in. All commands here run **on the Pi**.

1. Confirm the new layout and re-check for stale first-boot state (belt-and-suspenders — it
   shouldn't have resurfaced, but confirm before wiring anything to `/etc/fstab`):
   ```bash
   lsblk
   grep -o 'resize\|systemd\.run=' /boot/firmware/cmdline.txt   # should print nothing
   ```
2. Get the new partition's `PARTUUID` and add it to `/etc/fstab`:
   ```bash
   sudo blkid /dev/mmcblk0p3
   sudo nano /etc/fstab
   ```
   Add this line (replace `<PARTUUID>` with the value from `blkid`):
   ```
   PARTUUID=<PARTUUID>  /mnt/pibook-data  ext4  defaults,noatime,nofail  0  2
   ```
   `nofail` matters here: without it, a p3 mount failure (e.g. filesystem damage from an abrupt
   power cut) would make `local-fs.target` itself fail, which cascades to block every service that
   waits on it — **including NetworkManager and sshd** — bricking remote access to a headless
   device. With `nofail`, the mount is still attempted in the same order, but a failure doesn't
   block boot; you'd just see an empty library until you can physically recover the card (see
   Troubleshooting below).
3. Mount it and create the directories that will hold each piece of writable state:
   ```bash
   sudo mkdir -p /mnt/pibook-data/{Books,pibook,nm-connections}
   sudo mount -a
   ```
4. Move existing content onto the data partition, then replace the original directories with
   symlinks. PiBook's `config.py` uses `Path.mkdir(parents=True, exist_ok=True)` for these paths,
   which is a safe no-op when the path is already a symlink to an existing directory — no code or
   config changes needed.
   ```bash
   sudo systemctl stop pibook
   rsync -a ~/Books/ /mnt/pibook-data/Books/
   rsync -a ~/.pibook/ /mnt/pibook-data/pibook/
   rm -rf ~/Books ~/.pibook
   ln -s /mnt/pibook-data/Books ~/Books
   ln -s /mnt/pibook-data/pibook ~/.pibook
   sudo chown -R pi:pi /mnt/pibook-data/Books /mnt/pibook-data/pibook
   ```
5. Persist WiFi credentials onto the data partition via a real bind mount (not a symlink — 
   NetworkManager enforces strict directory/file permissions that a bind mount preserves more
   conventionally). Copy, don't move, so you still have a working connection if anything below
   goes wrong before the bind mount takes effect:
   ```bash
   sudo cp -a /etc/NetworkManager/system-connections/*.nmconnection /mnt/pibook-data/nm-connections/
   sudo chmod 700 /mnt/pibook-data/nm-connections
   sudo chmod 600 /mnt/pibook-data/nm-connections/*.nmconnection
   ```
   Add to `/etc/fstab`:
   ```
   /mnt/pibook-data/nm-connections  /etc/NetworkManager/system-connections  none  bind,nofail,x-systemd.requires=mnt-pibook\x2ddata.mount  0  0
   ```
   The `x-systemd.requires=` is necessary here specifically because this is a bind mount: systemd
   automatically orders a mount after whatever filesystem its *target* is nested under, but does
   **not** inspect a bind mount's *source* path the same way — without this explicit dependency,
   there's a boot-time race where NetworkManager could start before `/mnt/pibook-data` is mounted.
   ```bash
   sudo mount -a
   ```
6. Restart and verify everything:
   ```bash
   sudo systemctl start pibook
   findmnt /mnt/pibook-data
   readlink -f ~/Books ~/.pibook
   nmcli connection show
   ip addr show wlan0
   ```
   Confirm the web UI at `http://pibook.local:8080` shows your library, and WiFi is connected.
7. Reboot once more and re-verify all of the above survives. This is your last checkpoint before
   root becomes hard to modify in Phase D — don't skip it.
   ```bash
   sudo reboot
   ```

---

## Phase D — Enable the Read-Only Overlay

Only proceed once Phase C's reboot-and-reverify step passed cleanly.

1. **Handle swap**, based on what you found in Phase A step 6:
   - If `swapon --show` showed `zram0`: no action needed, skip to step 2.
   - If it showed a real swapfile (`dphys-swapfile`, typically `/var/swap`): that file lives on
     root, and once the overlay is enabled, writes to it would land in the ephemeral tmpfs upper
     layer — pointless, and wastes the Pi Zero 2W's scarce 512MB RAM. Either disable it:
     ```bash
     sudo systemctl disable --now dphys-swapfile
     ```
     or relocate it to the data partition (edit `/etc/dphys-swapfile`, set
     `CONF_SWAPFILE=/mnt/pibook-data/swapfile`, then `sudo systemctl restart dphys-swapfile`).
2. Re-run the pre-flight check one last time:
   ```bash
   grep -o 'resize\|systemd\.run=' /boot/firmware/cmdline.txt   # should print nothing
   ```
3. Enable the overlay. This single command both enables the root tmpfs overlay **and**
   write-protects `/boot/firmware`:
   ```bash
   sudo raspi-config nonint do_overlayfs 0
   sudo reboot
   ```
   (If you prefer the interactive menu instead: `sudo raspi-config` → *Performance Options* →
   *Overlay File System* → answer yes to both prompts.)
4. Verify the setup end to end:
   ```bash
   mount | grep overlay        # confirm / is an overlay mount
   sudo touch /test123
   sudo reboot
   ```
   After reboot, `/test123` should be **gone** (root writes are discarded — confirms it's really
   read-only-with-ephemeral-overlay):
   ```bash
   ls /test123                 # should say "No such file or directory"
   touch ~/Books/test.txt
   sudo reboot
   ```
   After this reboot, `~/Books/test.txt` should **still be there** (confirms the data partition is
   genuinely unaffected by the overlay):
   ```bash
   ls ~/Books/test.txt         # should exist — remove it once confirmed
   rm ~/Books/test.txt
   ```
   Finally, confirm WiFi reconnected automatically and PiBook's web UI is reachable without any
   manual intervention after this reboot.

**Setup is now complete.** The OS partition is read-only (any runtime writes to `/` are discarded
on reboot), and all book data, reading state, and WiFi credentials persist on the data partition.

---

## Known, Accepted Trade-offs

- **`journalctl -u pibook` history resets every boot.** The journal directory lives under
  `/var/log`, which is part of the ephemeral root overlay. Use `journalctl -b` to see logs from
  just the current boot. This is a deliberate trade-off (avoids wearing the SD card with constant
  log writes), not a bug.
- **p3 mount failure degrades gracefully but needs physical recovery.** If the data partition
  fails to mount (e.g. filesystem damage from an abrupt power cut before this setup was in place,
  or a rare fault afterward), `nofail` means the Pi still boots and stays reachable over WiFi/SSH —
  but the library will appear empty (dangling `~/Books`/`~/.pibook` symlinks), and if the
  NetworkManager bind mount also failed, saved WiFi profiles may be missing too. Recovery requires
  physically re-seating the card in a reader and running `fsck` on p3 (see Troubleshooting). This
  is an accepted risk given the device's manual physical power-cutoff switch design (`ISSUES.md`
  [033], [035]) — not something this setup attempts to eliminate entirely.

## Updating After Overlay Is Enabled

Any OS package update, `git pull`, or `pip install` only affects the ephemeral overlay unless you
temporarily disable it first:

```bash
sudo raspi-config nonint do_overlayfs 1   # disable — confirm this is the disable form for your
                                           # raspi-config version before relying on it; if unsure,
                                           # use the interactive menu instead
sudo reboot
# ... apply your update (git pull, pip install, apt upgrade, etc.) ...
sudo raspi-config nonint do_overlayfs 0   # re-enable
sudo reboot
```

Verify the update actually took effect and the app still runs correctly *before* re-enabling the
overlay — once it's back on, further changes to root are ephemeral again.

## Troubleshooting

**Data partition won't mount / library appears empty after a reboot:**
1. SSH in and check: `findmnt /mnt/pibook-data` (if it prints nothing, the mount failed) and
   `journalctl -b -u systemd-fsck@dev-*` for fsck errors.
2. Power off (`sudo systemctl poweroff`), remove the card, and check it from the dev machine's USB
   reader:
   ```bash
   sudo e2fsck -f /dev/sdX3
   ```
3. Reinsert the card and reboot. If PiBook still shows an empty library after `fsck` completes
   without further errors, restart the service manually: `sudo systemctl restart pibook`.

**WiFi doesn't reconnect after enabling the overlay:**
Check whether the bind mount succeeded: `findmnt /etc/NetworkManager/system-connections`. If it's
not mounted, the NM directory is falling back to whatever's in the (empty, ephemeral) overlay
layer — follow the same physical-recovery steps as above for p3.

**Need to fully undo the read-only setup:**
```bash
sudo raspi-config nonint do_overlayfs 1
sudo reboot
```
This restores a normal writable root. The data partition and its symlinks/bind mount remain in
place and continue to work either way.
