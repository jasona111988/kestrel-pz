"""
Device and Wi-Fi information for the Settings screen (Raspberry Pi OS with
NetworkManager). Everything here can be slow (scanning takes seconds), so the
Settings screen calls it from a background thread.

No passwords are ever read or shown. A Wi-Fi password typed in Settings is
passed straight to NetworkManager, which stores it.
"""
import getpass
import shutil
import socket
import subprocess


def _run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:
        return 1, '', str(e)


def has_nmcli():
    return shutil.which('nmcli') is not None


def hostname():
    return socket.gethostname()


def username():
    try:
        return getpass.getuser()
    except Exception:
        return '?'


def ip_address():
    """IPv4 address used for the default route (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


def current_ssid():
    if not has_nmcli():
        return None
    code, out, _ = _run(['nmcli', '-t', '-f', 'ACTIVE,SSID', 'dev', 'wifi'], timeout=8)
    for line in out.splitlines():
        if line.startswith('yes:'):
            return line[4:].replace('\\:', ':') or None
    return None


def scan():
    """List nearby networks: [(ssid, signal 0-100, secured bool)], strongest
    first, one entry per name."""
    if not has_nmcli():
        return []
    code, out, _ = _run(['nmcli', '-t', '-f', 'SSID,SIGNAL,SECURITY', 'dev', 'wifi',
                         'list', '--rescan', 'yes'], timeout=25)
    best = {}
    for line in out.splitlines():
        # fields are ':' separated; an escaped ':' inside the SSID is '\:'
        parts, cur, esc = [], '', False
        for ch in line:
            if esc:
                cur += ch
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == ':':
                parts.append(cur)
                cur = ''
            else:
                cur += ch
        parts.append(cur)
        if len(parts) < 3 or not parts[0]:
            continue
        ssid = parts[0]
        try:
            sig = int(parts[1])
        except ValueError:
            sig = 0
        secured = parts[2] not in ('', '--')
        if ssid not in best or sig > best[ssid][1]:
            best[ssid] = (ssid, sig, secured)
    return sorted(best.values(), key=lambda t: -t[1])


def connect(ssid, password=None):
    """Join a network. Returns (ok, short message)."""
    if not has_nmcli():
        return False, 'NO NETWORK MANAGER'
    cmd = ['sudo', '-n', 'nmcli', 'dev', 'wifi', 'connect', ssid]
    if password:
        cmd += ['password', password]
    code, out, err = _run(cmd, timeout=45)
    if code == 0:
        return True, 'CONNECTED'
    msg = (err or out or 'FAILED').upper()
    if 'SECRETS' in msg or 'PASSWORD' in msg or '802-11-WIRELESS-SECURITY' in msg:
        return False, 'WRONG PASSWORD?'
    if 'NO NETWORK WITH SSID' in msg:
        return False, 'NETWORK NOT FOUND'
    return False, msg[:40]


# ─── saved networks: DISCONNECT / AUTO RECONNECT / FORGET (Jase, 2026-12-07) ──
# Saved networks are NetworkManager wifi profiles in client mode (Atlas's own
# SHARE hotspot profile is mode 'ap' and is never listed). Profiles are
# addressed by UUID so odd names can't confuse nmcli. Passwords never read.

def _split_t(line):
    """Split one `nmcli -t` line on unescaped ':'."""
    parts, cur, esc = [], '', False
    for ch in line:
        if esc:
            cur += ch
            esc = False
        elif ch == '\\':
            esc = True
        elif ch == ':':
            parts.append(cur)
            cur = ''
        else:
            cur += ch
    parts.append(cur)
    return parts


def saved_networks():
    """[{'uuid', 'name', 'ssid', 'auto': bool, 'active': bool}] for saved
    Wi-Fi networks (client mode only)."""
    if not has_nmcli():
        return []
    code, out, _ = _run(['nmcli', '-t', '-f', 'UUID,TYPE,AUTOCONNECT,ACTIVE,NAME',
                         'con', 'show'], timeout=10)
    res = []
    for line in out.splitlines():
        p = _split_t(line)
        if len(p) < 5 or p[1] != '802-11-wireless':
            continue
        uuid = p[0]
        c2, o2, _ = _run(['nmcli', '-t', '-f', '802-11-wireless.ssid,802-11-wireless.mode',
                          'con', 'show', 'uuid', uuid], timeout=10)
        ssid, mode = p[4], 'infrastructure'
        for l2 in o2.splitlines():
            k, _, v = l2.partition(':')
            if k == '802-11-wireless.ssid' and v:
                ssid = v.replace('\\:', ':')
            elif k == '802-11-wireless.mode' and v:
                mode = v
        if mode == 'ap':
            continue
        res.append({'uuid': uuid, 'name': p[4], 'ssid': ssid,
                    'auto': p[2] == 'yes', 'active': p[3] == 'yes'})
    return res


def _wifi_iface():
    code, out, _ = _run(['nmcli', '-t', '-f', 'DEVICE,TYPE', 'dev'], timeout=8)
    for line in out.splitlines():
        p = _split_t(line)
        if len(p) >= 2 and p[1] == 'wifi':
            return p[0]
    return 'wlan0'


def _short_err(err, out):
    return ((err or out or 'FAILED').upper().replace('ERROR: ', ''))[:40]


def connect_saved(uuid):
    """Join a saved network (no password needed)."""
    code, out, err = _run(['sudo', '-n', 'nmcli', 'con', 'up', 'uuid', uuid], timeout=45)
    if code == 0:
        return True, 'CONNECTED'
    msg = (err or out or '').upper()
    if 'SECRETS' in msg or 'PASSWORD' in msg:
        return False, 'WRONG PASSWORD?'
    if 'NO NETWORK' in msg or 'NOT FOUND' in msg or 'NOT AVAILABLE' in msg:
        return False, 'NETWORK NOT FOUND'
    return False, _short_err(err, out)


def disconnect():
    """Leave the current Wi-Fi. NetworkManager will not rejoin any network
    on its own until the next power-on (or a manual CONNECT)."""
    code, out, err = _run(['sudo', '-n', 'nmcli', 'dev', 'disconnect', _wifi_iface()],
                          timeout=20)
    return (True, 'DISCONNECTED') if code == 0 else (False, _short_err(err, out))


def set_autoconnect(uuid, on):
    code, out, err = _run(['sudo', '-n', 'nmcli', 'con', 'modify', 'uuid', uuid,
                           'connection.autoconnect', 'yes' if on else 'no'], timeout=15)
    return (True, 'OK') if code == 0 else (False, _short_err(err, out))


def forget(uuid):
    """Delete a saved network (its stored password goes with it)."""
    code, out, err = _run(['sudo', '-n', 'nmcli', 'con', 'delete', 'uuid', uuid], timeout=20)
    return (True, 'FORGOTTEN') if code == 0 else (False, _short_err(err, out))
