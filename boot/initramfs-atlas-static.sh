#!/bin/sh
# initramfs-tools init-bottom script (installed by boot/install_early_static.sh)
# Starts the boot static about 5 s after power-on, while systemd is still
# loading, so the screen isn't black for that time. The screen is opened here
# (fd 3) before /dev moves to the real root; boot/early_static.py runs from
# the real root filesystem (chroot) and keeps writing to that fd.
# boot/fb_static.py takes over a few seconds later.
PREREQ=""
prereqs() { echo "$PREREQ"; }
case "$1" in prereqs) prereqs; exit 0 ;; esac

[ -e /dev/fb0 ] || exit 0
[ -x "${rootmnt}/usr/bin/python3" ] || exit 0
[ -f "${rootmnt}/home/atlasmini/atlas_mini/boot/early_static.py" ] || exit 0
(
  exec 3>/dev/fb0
  exec 4>/dev/kmsg
  exec chroot "${rootmnt}" /usr/bin/python3 -S /home/atlasmini/atlas_mini/boot/early_static.py
) </dev/null >/dev/null 2>&1 &
exit 0
