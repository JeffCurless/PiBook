#!/usr/bin/env bash
# Remove a PiBook installation made with setup.sh, so the .deb can replace it.
#
#   sudo bash remove_legacy.sh --dry-run     show what would change
#   sudo bash remove_legacy.sh               remove it (asks first)
#
# Never touched: books (~/Books), reading positions and preferences (~/.pibook),
# WiFi connections, and apt packages.

set -euo pipefail

usage() {
    cat <<'EOF'
Usage: sudo bash remove_legacy.sh [options]
  --dry-run           show what would be done, change nothing
  --yes               do not ask for confirmation
  --dir PATH          PiBook source folder, if it cannot be detected
  --keep-boot-config  leave config.txt as it is
  --delete-code       also delete the source folder; refused if it holds
                      anything that is not already pushed to git
EOF
}

die() { echo "error: $*" >&2; exit 1; }

# Everything runs from main() so bash has read the whole file before --delete-code can remove it
main() {
    local dry=0 yes=0 delete_code=0 boot_config=1 dir=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run) dry=1 ;;
            --yes) yes=1 ;;
            --delete-code) delete_code=1 ;;
            --keep-boot-config) boot_config=0 ;;
            --dir) dir="${2:?--dir needs a path}"; shift ;;
            -h|--help) usage; exit 0 ;;
            *) usage >&2; die "unknown option: $1" ;;
        esac
        shift
    done
    [ "$(id -u)" = 0 ] || die "run with sudo"
    if [ "$(findmnt -n -o FSTYPE / 2>/dev/null)" = overlay ]; then
        die "the root filesystem is a read-only overlay; disable it first (docs/readonly_os_setup.md)"
    fi
    if dpkg-query -W -f='${db:Status-Status}' pibook 2>/dev/null | grep -qx installed; then
        die "the pibook package is installed; use 'sudo apt remove pibook' instead"
    fi

    local unit=/etc/systemd/system/pibook.service
    local power_unit=/etc/systemd/system/pibook-power.service
    local sudoers=/etc/sudoers.d/pibook
    local user=""
    if [ -f "$unit" ]; then
        [ -n "$dir" ] || dir="$(sed -n 's/^WorkingDirectory=//p' "$unit")"
        user="$(sed -n 's/^User=//p' "$unit")"
    fi
    if [ -n "$dir" ]; then
        dir="$(realpath -m "$dir")"
        if [ ! -f "$dir/setup.sh" ] || [ ! -f "$dir/src/main.py" ]; then
            echo "note: $dir is not a PiBook source folder; leaving it alone"
            dir=""
        fi
    fi
    [ -n "$user" ] || user="${SUDO_USER:-}"
    [ -n "$user" ] || { [ -z "$dir" ] || user="$(stat -c %U "$dir")"; }
    id "$user" >/dev/null 2>&1 || die "cannot tell which user PiBook runs as"
    local home; home="$(getent passwd "$user" | cut -d: -f6)"

    local boot="" f
    for f in /boot/firmware/config.txt /boot/config.txt; do
        [ -f "$f" ] && { boot="$f"; break; }
    done
    # The exact lines setup.sh appended
    local boot_re='^(dtoverlay=spi0-0cs|dtoverlay=disable-bt|hdmi_blanking=2|camera_auto_detect=0)$'
    local boot_lines=""
    if [ $boot_config = 1 ] && [ -n "$boot" ]; then
        boot_lines="$(grep -E "$boot_re" "$boot" || true)"
    fi

    local venv=""
    if [ -n "$dir" ] && [ -f "$dir/.venv/pyvenv.cfg" ] && [ ! -L "$dir/.venv" ]; then venv="$dir/.venv"; fi

    if [ $delete_code = 1 ]; then
        [ -n "$dir" ] || die "--delete-code: source folder not found (use --dir)"
        check_code_is_disposable "$dir" "$user"
    fi

    local files=()
    for f in "$unit" "$power_unit" "$sudoers"; do [ -e "$f" ] && files+=("$f"); done
    if [ ${#files[@]} = 0 ] && [ -z "$venv" ] && [ -z "$boot_lines" ] && [ $delete_code = 0 ]; then
        echo "No setup.sh installation of PiBook found; nothing to do."
        exit 0
    fi

    local backup; backup="$home/pibook-legacy-backup-$(date +%Y%m%d-%H%M%S)"
    echo "This will:"
    echo "  - stop and disable pibook and pibook-power"
    for f in "${files[@]}"; do echo "  - delete $f"; done
    [ -z "$venv" ] || echo "  - delete $venv"
    if [ -n "$boot_lines" ]; then
        echo "  - remove these lines from $boot:"
        sed 's/^/        /' <<<"$boot_lines"
    fi
    [ $delete_code = 0 ] || echo "  - delete the source folder $dir"
    echo "  - save a copy of the settings and removed files in $backup"
    echo "Kept: $home/Books, $home/.pibook, WiFi connections, SPI/I2C, apt packages"
    if [ -n "$dir" ] && [ $delete_code = 0 ]; then echo "Kept: source folder $dir"; fi

    [ $dry = 0 ] || { echo "Dry run: nothing was changed."; exit 0; }
    if [ $yes = 0 ]; then
        local answer=""
        read -r -p "Continue? [y/N] " answer || true
        [[ "$answer" =~ ^[Yy]$ ]] || { echo "Cancelled."; exit 1; }
    fi

    cd /
    mkdir -p "$backup"
    for f in "${files[@]}"; do cp -p "$f" "$backup/$(basename "$f")$([ "$f" = "$sudoers" ] && echo .sudoers || true)"; done
    [ -z "$boot" ] || cp "$boot" "$backup/config.txt"
    [ -z "$dir" ] || [ ! -f "$dir/config/settings.yaml" ] || cp "$dir/config/settings.yaml" "$backup/"
    if [ -n "$venv" ]; then
        runuser -u "$user" -- "$venv/bin/python" -m pip freeze > "$backup/python-packages.txt" 2>/dev/null || true
    fi
    chown -R "$user:" "$backup"

    systemctl disable --now pibook.service pibook-power.service 2>/dev/null || true
    [ ${#files[@]} = 0 ] || rm -f "${files[@]}"
    systemctl daemon-reload 2>/dev/null || true
    # power_save.sh had disabled Bluetooth
    systemctl enable bluetooth.service 2>/dev/null || true
    [ -z "$boot_lines" ] || sed -i -E "/$boot_re/d" "$boot"
    [ -z "$venv" ] || rm -rf "$venv"
    [ $delete_code = 0 ] || rm -rf "$dir"

    echo
    echo "Old PiBook setup removed. Backup: $backup"
    echo "Next: sudo apt install ./pibook_<version>_<arch>.deb && sudo reboot"
    echo "If you had changed settings.yaml, copy your changes into /etc/pibook/settings.yaml."
}

# Refuse to delete a source folder holding work that exists nowhere else
check_code_is_disposable() {
    local dir="$1" user="$2" out
    local git=(runuser -u "$user" -- git -C "$dir")
    [ -d "$dir/.git" ] || die "--delete-code: $dir is not a git clone, so nothing proves it is safe to delete"
    out="$("${git[@]}" status --porcelain --ignored)" || die "--delete-code: git status failed in $dir"
    out="$(grep -vE '^!! (\.venv/|\.lgd-nfy[0-9]+|(.*/)?__pycache__/)$' <<<"$out" || true)"
    [ -z "$out" ] || die "--delete-code: $dir has files that are not in git; move them first:
$out"
    [ -z "$("${git[@]}" stash list)" ] || die "--delete-code: $dir has stashed changes"
    out="$("${git[@]}" log --oneline --branches --not --remotes)" || die "--delete-code: git log failed in $dir"
    [ -z "$out" ] || die "--delete-code: $dir has commits that are not pushed:
$out"
}

main "$@"
