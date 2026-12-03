#!/bin/sh
# Keep one Bluetooth pairing key per side of a "two-sided" device (the QFX
# RETRO-1980: its RX/blue and TX/green sides share one address but each has
# its own key). BlueZ stores only one key per address, so Atlas saves each
# side's key here and puts the right one back (bluetoothd restart, ~3 s).
# Run with sudo:  bt_keyswap.sh save|load|has|clear <MAC> <side>
set -e
cmd=$1; mac=$2; side=$3
case "$mac" in [0-9A-F][0-9A-F]:[0-9A-F][0-9A-F]:[0-9A-F][0-9A-F]:[0-9A-F][0-9A-F]:[0-9A-F][0-9A-F]:[0-9A-F][0-9A-F]) ;; *) echo "bad mac"; exit 2;; esac
case "$side" in green|blue) ;; *) echo "bad side"; exit 2;; esac
store=/var/lib/atlas-bt
mkdir -p "$store"; chmod 700 "$store"
adapter=$(ls /var/lib/bluetooth | grep -E '^([0-9A-F]{2}:){5}[0-9A-F]{2}$' | head -1)
live=/var/lib/bluetooth/$adapter/$mac/info
saved=$store/$mac.$side.info
case "$cmd" in
  save)
    [ -f "$live" ] && grep -q '^\[LinkKey\]' "$live" && cp "$live" "$saved" && chmod 600 "$saved" && echo saved ;;
  has)
    [ -f "$saved" ] && echo yes || echo no ;;
  same)   # is the live key this side's saved key?
    if [ -f "$live" ] && [ -f "$saved" ] && \
       [ "$(grep -A1 '^\[LinkKey\]' "$live" | grep '^Key=')" = "$(grep -A1 '^\[LinkKey\]' "$saved" | grep '^Key=')" ]; then
      echo yes; else echo no; fi ;;
  load)
    [ -f "$saved" ] || { echo "no key"; exit 1; }
    systemctl stop bluetooth
    mkdir -p "/var/lib/bluetooth/$adapter/$mac"
    cp "$saved" "$live"; chmod 600 "$live"
    systemctl start bluetooth
    systemctl restart atlas-btagent || true
    echo loaded ;;
  clear)
    rm -f "$saved"; echo cleared ;;
esac
