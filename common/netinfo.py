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
