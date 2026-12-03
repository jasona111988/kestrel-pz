#!/bin/bash
# Install the early (initramfs) part of the boot static and rebuild the
# initramfs. Run as root. Also loads the screen and USB sound drivers early.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
install -m 755 "$HERE/initramfs-atlas-static.sh" /etc/initramfs-tools/scripts/init-bottom/atlas-static
for m in vc4 snd_usb_audio; do grep -qx "$m" /etc/initramfs-tools/modules || echo "$m" >> /etc/initramfs-tools/modules; done
update-initramfs -u
echo "early boot static installed"
