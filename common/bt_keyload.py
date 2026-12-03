#!/usr/bin/env python3
"""
Give the Bluetooth chip a different pairing key for one device WITHOUT
restarting bluetoothd (run as root).

Why: the QFX RETRO-1980 has two sides (blue = RX, green = TX) on one address,
each with its own pairing key. Restarting bluetoothd to swap keys left a 1-2 s
gap with Bluetooth off, and green tried to connect in exactly that gap and
gave up (2026-11-30 09:45). The kernel answers link-key requests itself from
the list bluetoothd loads at start, so we hand it a new list with the
Management API "Load Link Keys" command (0x0012). The list must contain every
paired device's key (it replaces the whole list), so they are read from
/var/lib/bluetooth/<adapter>/<device>/info, with the chosen device's key taken
from the given file instead. The info file is updated too, so a bluetoothd
restart later keeps the same key.

Usage: bt_keyload.py <MAC> <saved_info_file>
       bt_keyload.py <MAC> --drop     (take that device's key OUT of the chip:
       bluetoothctl remove can't when BlueZ doesn't know the device, and a
       leftover key makes the next pairing fail with AlreadyExists)
"""
import ctypes
import glob
import os
import re
import socket
import struct
import sys

AF_BLUETOOTH, BTPROTO_HCI = 31, 1
HCI_DEV_NONE, HCI_CHANNEL_CONTROL = 0xFFFF, 3
MGMT_OP_LOAD_LINK_KEYS = 0x0012
MGMT_EV_CMD_COMPLETE, MGMT_EV_CMD_STATUS = 0x0001, 0x0002


def read_key(path):
    try:
        txt = open(path).read()
    except OSError:
        return None
    m = re.search(r'\[LinkKey\](.*?)(?:\n\[|\Z)', txt, re.S)
    if not m:
        return None
    sec = m.group(1)
    key = re.search(r'^Key=([0-9A-Fa-f]{32})', sec, re.M)
    typ = re.search(r'^Type=(\d+)', sec, re.M)
    pin = re.search(r'^PINLength=(\d+)', sec, re.M)
    if not key:
        return None
    return bytes.fromhex(key.group(1)), int(typ.group(1)) if typ else 4, int(pin.group(1)) if pin else 0


def mgmt_socket():
    s = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW | socket.SOCK_CLOEXEC, BTPROTO_HCI)

    class SockaddrHci(ctypes.Structure):
        _fields_ = [('family', ctypes.c_ushort), ('dev', ctypes.c_ushort),
                    ('channel', ctypes.c_ushort)]
    addr = SockaddrHci(AF_BLUETOOTH, HCI_DEV_NONE, HCI_CHANNEL_CONTROL)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.bind(s.fileno(), ctypes.byref(addr), ctypes.sizeof(addr)) != 0:
        raise OSError(ctypes.get_errno(), 'bind mgmt socket')
    return s


def main():
    mac, saved = sys.argv[1].upper(), sys.argv[2]
    adapters = [d for d in glob.glob('/var/lib/bluetooth/*') if re.search(r'([0-9A-F]{2}:){5}[0-9A-F]{2}$', d)]
    adir = adapters[0]
    drop = saved == '--drop'
    if drop:
        # Unpair Device (0x001B), disconnect=0: removes the device's key from
        # the chip even when BlueZ no longer knows the device (Load Link Keys
        # without it did not clear it, 2026-11-30 12:09; btmgmt hangs w/o tty)
        bd = bytes(int(x, 16) for x in reversed(mac.split(':')))
        s = mgmt_socket()
        s.settimeout(3)
        s.send(struct.pack('<HHH', 0x001B, 0, 8) + bd + struct.pack('<BB', 0, 0))
        st = None
        try:
            while True:
                data = s.recv(1024)
                ev = struct.unpack('<H', data[:2])[0]
                if ev in (MGMT_EV_CMD_COMPLETE, MGMT_EV_CMD_STATUS):
                    op, st = struct.unpack('<HB', data[6:9])
                    if op == 0x001B:
                        break
        except socket.timeout:
            pass
        s.close()
        # 0 = removed, 0x06 = Not Paired (nothing to remove): both fine
        print('dropped' if st in (0, 0x06) else f'status {st}')
        return 0 if st in (0, 0x06) else 1
    new = read_key(saved)
    if new is None and not drop:
        print('no key in saved file'); return 1
    keys = {}
    for info in glob.glob(os.path.join(adir, '*', 'info')):
        dev = os.path.basename(os.path.dirname(info)).upper()
        if re.match(r'^([0-9A-F]{2}:){5}[0-9A-F]{2}$', dev):
            k = read_key(info)
            if k:
                keys[dev] = k
    if drop:
        keys.pop(mac, None)
    else:
        keys[mac] = new
    params = struct.pack('<BH', 0, len(keys))
    for dev, (val, typ, pin) in keys.items():
        bd = bytes(int(x, 16) for x in reversed(dev.split(':')))
        params += bd + struct.pack('<BB', 0, typ) + val + struct.pack('<B', pin)
    s = mgmt_socket()
    s.settimeout(3)
    s.send(struct.pack('<HHH', MGMT_OP_LOAD_LINK_KEYS, 0, len(params)) + params)
    status = None
    while True:
        data = s.recv(1024)
        ev, idx, ln = struct.unpack('<HHH', data[:6])
        if ev in (MGMT_EV_CMD_COMPLETE, MGMT_EV_CMD_STATUS):
            op, st = struct.unpack('<HB', data[6:9])
            if op == MGMT_OP_LOAD_LINK_KEYS:
                status = st
                break
    s.close()
    # keep bluetoothd's file in step (used at its next start)
    live = os.path.join(adir, mac, 'info')
    if not drop and os.path.exists(live):
        txt = open(live).read()
        sec = open(saved).read()
        m = re.search(r'\[LinkKey\].*?(?=\n\[|\Z)', sec, re.S)
        if m:
            if '[LinkKey]' in txt:
                txt = re.sub(r'\[LinkKey\].*?(?=\n\[|\Z)', m.group(0), txt, flags=re.S)
            else:
                txt = txt.rstrip('\n') + '\n\n' + m.group(0) + '\n'
            open(live, 'w').write(txt)
    print('loaded' if status == 0 else f'status {status}')
    return 0 if status == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
