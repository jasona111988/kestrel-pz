#!/bin/bash
# Make sure the ATLAS boot static frames exist for every THEME.
# The boot player (boot/fb_static.py) reads the saved THEME itself at power-on,
# so changing THEME needs nothing else. Run as root.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ALL=/usr/share/atlas-boot-static
if [ ! -f "$ALL/amber/static-00.rgb565" ] || [ ! -f "$ALL/bw/static-00.rgb565" ] || [ ! -f "$ALL/green/static-00.rgb565" ]; then
  python3 "$HERE/make_boot_static.py" "$ALL"
fi
echo "boot static frames ready"
