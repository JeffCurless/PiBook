#!/usr/bin/env bash
# Build a self-contained PiBook .deb: application, Python libraries, and fonts.
#
#   bash packaging/build_deb.sh        → dist/pibook_<version>_<arch>.deb
#
# Build on the same OS release and architecture as the reader: the bundled
# libraries only work with the Python version they were built for.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG="$ROOT/packaging"
LOCK="$PKG/constraints.txt"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/stage"
APP="$STAGE/opt/pibook"

die() { echo "error: $*" >&2; exit 1; }
python3 -c 'import venv, ensurepip' 2>/dev/null || die "missing python3-venv (sudo apt install python3-venv)"

VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$ROOT/src/config.py")"
[ -n "$VERSION" ] || die "no VERSION in src/config.py"
ARCH="$(dpkg --print-architecture)"
PYVER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
PYNEXT="$(python3 -c 'import sys; print("%d.%d" % (sys.version_info[0], sys.version_info[1] + 1))')"
echo "Building pibook $VERSION for $ARCH, Python $PYVER"

# ── Application ──────────────────────────────────────────────────────────────
mkdir -p "$APP/lib" "$APP/scripts" "$APP/assets/fonts" "$STAGE/etc/pibook" "$STAGE/DEBIAN" \
         "$STAGE/usr/lib/systemd/system" "$STAGE/usr/lib/modules-load.d" "$STAGE/usr/share/doc/pibook"
tar -C "$ROOT" --exclude=__pycache__ -cf - src images | tar -C "$APP" -xf -
cp "$ROOT/scripts/power_save.sh" "$APP/scripts/"
cp "$ROOT/config/settings.yaml" "$STAGE/etc/pibook/"
ln -s /etc/pibook "$APP/config"
cp "$PKG"/systemd/*.service "$STAGE/usr/lib/systemd/system/"
echo i2c-dev > "$STAGE/usr/lib/modules-load.d/pibook.conf"

# ── Python libraries ─────────────────────────────────────────────────────────
python3 -m venv "$WORK/venv"
PIP=("$WORK/venv/bin/pip" --disable-pip-version-check)
grep -v '^lgpio' "$ROOT/requirements.txt" > "$WORK/requirements.txt"
CONSTRAIN=()
[ -f "$LOCK" ] && CONSTRAIN=(-c "$LOCK")
"${PIP[@]}" install -q --only-binary=:all: --no-compile --target "$APP/lib" \
    "${CONSTRAIN[@]}" -r "$WORK/requirements.txt"

# lgpio has no PyPI wheel for every Python version; fall back to the OS package's files
if ! "${PIP[@]}" install -q --only-binary=:all: --no-deps --no-compile --target "$APP/lib" \
        'lgpio>=0.2' 2>/dev/null; then
    echo "No lgpio wheel for Python $PYVER, using the OS package"
    mkdir "$WORK/lgpio"
    (cd "$WORK/lgpio" && apt-get download -qq python3-lgpio liblgpio1 >/dev/null \
        && for deb in ./*.deb; do dpkg-deb -x "$deb" x; done) || die "could not download python3-lgpio"
    cp -r "$WORK"/lgpio/x/usr/lib/python3/dist-packages/* "$APP/lib/"
    cp -L "$WORK"/lgpio/x/usr/lib/*/liblgpio.so.1 "$APP/lib/"
fi
rm -rf "$APP/lib/bin"

# ── Fonts ────────────────────────────────────────────────────────────────────
FONTS=/usr/share/fonts/truetype/liberation
for f in Serif-Regular Serif-Bold Sans-Regular Sans-Bold Mono-Regular; do
    cp "$FONTS/Liberation$f.ttf" "$APP/assets/fonts/" 2>/dev/null \
        || die "missing Liberation fonts (sudo apt install fonts-liberation)"
done
cp /usr/share/doc/fonts-liberation/copyright "$APP/assets/fonts/LICENSE-Liberation"

# ── Check the bundle is complete before packaging it ─────────────────────────
# Without its libraries PiBook silently falls back to a mock display, so a missing
# hardware module has to fail here. Imports only: no pin or bus is opened.
(cd "$WORK" && env -i HOME="$WORK" PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$APP/lib" LD_LIBRARY_PATH="$APP/lib" \
    BLINKA_FORCEBOARD=RASPBERRY_PI_ZERO_2_W BLINKA_FORCECHIP=BCM2XXX \
    /usr/bin/python3 -s - "$APP/lib" <<'PY'
import sys
import board, busio, digitalio, adafruit_epd.uc8179
import gpiozero, lgpio, gpiod
import bs4, ebooklib, flask, lxml.etree, markdown_it, PIL.ImageFont, pymupdf, qrcode, striprtf, yaml
outside = [m.__name__ for m in (board, gpiozero, lgpio, gpiod, bs4, ebooklib, flask, lxml, markdown_it,
           PIL, pymupdf, qrcode, striprtf, yaml) if not (m.__file__ or m.__path__[0]).startswith(sys.argv[1])]
sys.exit(f"not bundled: {outside}" if outside else 0)
PY
) || die "the bundled libraries are incomplete"

"$WORK/venv/bin/python" -m pip list --path "$APP/lib" --format=freeze 2>/dev/null \
    > "$STAGE/usr/share/doc/pibook/bundled-libraries.txt"

# Compile now: /opt is not writable by the service user
python3 -m compileall -q -j 0 --invalidation-mode unchecked-hash \
    -s "$STAGE" "$APP/src" "$APP/lib"

# ── Package metadata ─────────────────────────────────────────────────────────
install -m 755 "$PKG"/debian/{preinst,postinst,prerm,postrm} "$STAGE/DEBIAN/"
echo /etc/pibook/settings.yaml > "$STAGE/DEBIAN/conffiles"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: pibook
Version: $VERSION
Architecture: $ARCH
Maintainer: PiBook <noreply@localhost>
Section: text
Priority: optional
Installed-Size: $(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)
Depends: python3 (>= $PYVER), python3 (<< $PYNEXT), sudo, util-linux, passwd, iputils-ping, iproute2
Recommends: network-manager, rfkill
Description: ePaper eReader for Raspberry Pi
 eBook reader for a Raspberry Pi with an Adafruit UC8179 eInk display.
 Includes all Python libraries and fonts it needs.
EOF
find "$STAGE" -type d -exec chmod 755 {} +
find "$STAGE/opt" "$STAGE/etc" "$STAGE/usr" -type f -exec chmod u=rwX,go=rX {} +

mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/pibook_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group -Zzstd -z10 --build "$STAGE" "$OUT" >/dev/null
cp "$ROOT/scripts/remove_legacy.sh" "$ROOT/dist/"
echo "Built $OUT ($(du -h "$OUT" | cut -f1))"
