#!/bin/sh
# Turn on the Pi's GPIO serial port (GPIO14 TX / GPIO15 RX, /dev/serial0)
# for the Heltec V4 Meshtastic radio. Needs a reboot afterwards.
# Bluetooth keeps the main UART, so serial0 is the mini UART (ttyS0);
# enable_uart=1 locks the core clock so its baud rate stays steady.
set -e
CFG=/boot/firmware/config.txt
CMD=/boot/firmware/cmdline.txt
STAMP=$(date +%Y-%m-%d_%H%M)

sudo cp "$CFG" "$CFG.bak_$STAMP"
sudo cp "$CMD" "$CMD.bak_$STAMP"

grep -q '^enable_uart=1' "$CFG" || echo 'enable_uart=1' | sudo tee -a "$CFG" >/dev/null

# No login console on the serial pins (it would talk over the radio).
sudo sed -i -E 's/ ?console=(serial0|ttyS0|ttyAMA0),[0-9]+//g' "$CMD"
sudo systemctl disable --now serial-getty@ttyS0.service 2>/dev/null || true
sudo systemctl mask serial-getty@ttyS0.service 2>/dev/null || true

sudo usermod -aG dialout "$USER"
sync
echo "LoRa UART enabled. Backups: $CFG.bak_$STAMP $CMD.bak_$STAMP. Reboot to apply."
