#!/bin/sh
# Give the Bluetooth adapter another public address + name (RADIO MODEM,
# common/radio_modem.py). Run as root: sudo -n sh bt_setaddr.sh MAC NAME
# The Pi's Broadcom chip forgets it on power-off, so Atlas runs this every
# time Bluetooth turns on. btmgmt needs a terminal, hence `script`.
MAC=$1; NAME=${2:-atlasmini}
case "$MAC" in ??:??:??:??:??:??) ;; *) echo "bad address"; exit 1;; esac
BM() { timeout 10 script -qc "btmgmt $*" /dev/null; }
BM power off >/dev/null
BM public-addr "$MAC" >/dev/null
sleep 3
BM power on >/dev/null
sleep 1
# call audio over HCI to BlueALSA (Broadcom Write_SCO_PCM_Int_Param)
hcitool cmd 0x3f 0x1c 0x01 0x02 0x00 0x01 0x01 >/dev/null 2>&1
bluetoothctl system-alias "$NAME" >/dev/null 2>&1
BM connectable on >/dev/null
BM bondable on >/dev/null
# BlueALSA picks up the re-made adapter cleanly after a restart
timeout 100 systemctl restart bluealsa
sleep 1
bluetoothctl show | head -1
