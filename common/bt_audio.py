"""
Bluetooth audio for Atlas (Jase, 2026-11-29).

Settings > BLUETOOTH (on/off, default off) powers the Pi's Bluetooth radio;
Settings > BT DEVICE scans, pairs and connects a device.

Audio goes through BlueALSA (bluez-alsa-utils), so arecord/aplay can use a
connected device like a sound card:
  - a device that SENDS audio to Atlas (e.g. the QFX RETRO-1980 with its
    switch on Bluetooth OUT, playing a tape) gives a capture PCM -> SSTV /
    Teletype RX listen to it.
  - a device that PLAYS audio from Atlas (speaker, headphones, the QFX on
    Bluetooth IN) gives a playback PCM -> SSTV / Teletype TX play into it.
A2DP carries one direction at a time. Two-way headsets (HFP/HSP, phone-call
quality) are not enabled in BlueALSA here.

System side (set up 2026-11-29): bluealsa.service (a2dp-source + a2dp-sink),
bluealsa-aplay disabled (it would grab the capture PCM), atlas-btagent.service
(bt-agent NoInputNoOutput, legacy PIN 0000), /etc/bluetooth/main.conf
Class 0x200418 (shows up as headphones), AlwaysPairable, AutoEnable=false.

Keyboards (Jase, 2026-12-05): Settings > BLUETOOTH > KEYBOARD pairs one with
pair_keyboard() (shows the number to type on it). Keyboards never count as
"something connected" for the audio side (green/blue auto-connect keeps
working while one is on). Mice / pointing devices are refused when pairing
and dropped if one connects anyway.
"""
import builtins
import os
import re
import shutil
import subprocess
import threading
import time

_lock = threading.Lock()


def print(*a, **k):     # [BT] log lines get the time of day (log has none)
    builtins.print(time.strftime('%H:%M:%S'), *a, **k)
_pcm_cache = (0.0, {})

# A2DP profile UUIDs: connecting to a device's Audio SINK = Atlas sends to it
# (QFX on RX/blue); its Audio SOURCE = it sends to Atlas (QFX on TX/green).
UUID_SINK = '0000110b-0000-1000-8000-00805f9b34fb'
UUID_SOURCE = '0000110a-0000-1000-8000-00805f9b34fb'


def available():
    return bool(shutil.which('bluetoothctl'))


def _ctl(*args, timeout=8):
    """Run one bluetoothctl command; returns its output text ('' on failure)."""
    if not available():
        return ''
    try:
        r = subprocess.run(['bluetoothctl', *args], capture_output=True, text=True,
                           timeout=timeout + 4)
        return (r.stdout or '') + (r.stderr or '')
    except Exception:
        return ''


def _ctl_until(args, timeout, done=('successful', 'succeeded', 'Failed', 'Error', 'not available')):
    """Run `bluetoothctl --timeout T <args>` but return as soon as it prints
    a result line. bluetoothctl with --timeout otherwise always waits the
    full time, even after 'Pairing successful' (blue CONNECT took 30 s, of
    which ~27 s was this waiting)."""
    if not available():
        return ''
    try:
        pre = ['stdbuf', '-oL'] if shutil.which('stdbuf') else []   # line-buffered output
        proc = subprocess.Popen(pre + ['bluetoothctl', '--timeout', str(timeout), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
    except Exception:
        return ''
    out = []
    t0 = time.monotonic()
    try:
        import select
        while time.monotonic() - t0 < timeout + 2:
            r, _, _ = select.select([proc.stdout], [], [], 0.5)
            if r:
                line = proc.stdout.readline()
                if not line:
                    break
                out.append(line)
                if any(d in line for d in done):
                    break
            elif proc.poll() is not None:
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
    return ''.join(out)


def powered():
    return 'Powered: yes' in _ctl('show', timeout=3)


def set_enabled(on, wait=False):
    """Turn the Bluetooth radio on/off (runs in a thread unless wait)."""
    def work():
        with _lock:
            if on:
                subprocess.run(['sudo', '-n', 'rfkill', 'unblock', 'bluetooth'],
                               capture_output=True, timeout=5)
                time.sleep(0.3)
                # RADIO MODEM: Atlas answers to the earpiece's address (the
                # chip forgets it at power-off), see common/radio_modem.py
                try:
                    from . import radio_modem
                    radio_modem.apply_address()
                except Exception as e:
                    print(f"[BT] radio modem address: {e}", flush=True)
                _ctl('power', 'on')
                _ctl('pairable', 'on')
                _sco_over_hci()
            else:
                for mac, _ in _list('Connected'):
                    _ctl('disconnect', mac)
                _ctl('discoverable', 'off')
                _ctl('power', 'off')
        if on:
            reconnect()
            _start_watch()
            try:
                from . import radio_modem
                radio_modem.start()
            except Exception as e:
                print(f"[BT] radio modem: {e}", flush=True)
        else:
            _stop_watch()
        _invalidate()
    if not available():
        return
    if wait:
        work()
    else:
        threading.Thread(target=work, daemon=True).start()


def _sco_over_hci():
    """Headset (HFP/HSP) audio: the Pi's Broadcom chip sends call audio to
    its PCM pins by default, which go nowhere. This vendor command routes it
    over HCI so BlueALSA gets it (Write_SCO_PCM_Int_Param, routing = HCI)."""
    try:
        subprocess.run(['sudo', '-n', 'hcitool', 'cmd', '0x3f', '0x1c',
                        '0x01', '0x02', '0x00', '0x01', '0x01'],
                       capture_output=True, timeout=5)
    except Exception as e:
        print(f"[BT] sco routing: {e}", flush=True)


def set_discoverable(on):
    _watch['disc'] = None     # the auto-reconnect watcher re-checks it
    threading.Thread(target=lambda: _ctl('discoverable', 'on' if on else 'off'),
                     daemon=True).start()


def _list(which=None):
    """[(mac, name)] from `bluetoothctl devices [Paired|Connected|...]`."""
    out = _ctl('devices', *([which] if which else []), timeout=3)
    res = []
    for line in out.splitlines():
        m = re.match(r'.*Device ([0-9A-F:]{17}) (.*)', line.strip())
        if m:
            res.append((m.group(1), m.group(2).strip()))
    return res


def devices():
    """Known devices: [{'mac','name','paired','connected'}], connected first."""
    paired = {m for m, _ in _list('Paired')}
    conn = {m for m, _ in _list('Connected')}
    res = []
    for mac, name in _list():
        if name.replace('-', ':') == mac:   # nameless beacon / phone noise
            continue
        info = _ctl('info', mac, timeout=3)
        res.append({'mac': mac, 'name': name, 'paired': mac in paired,
                    'connected': mac in conn, 'role': _role(mac, info),
                    'kind': kind(mac, info)})
    # two-sided devices (QFX) stay in the list while Atlas has forgotten
    # their key between switch moves, so CONNECT is always there
    listed = {d['mac'] for d in res}
    for mac, name in _dual_names().items():
        if mac not in listed:
            res.append({'mac': mac, 'name': name or mac, 'paired': False,
                        'connected': False, 'role': '', 'kind': 'audio'})
    # Devices with the same name (the QFX RETRO-1980 has a separate Bluetooth
    # identity for its RX and TX switch positions) get the end of their
    # address added so they can be told apart
    names = [d['name'] for d in res]
    for d in res:
        d['label'] = d['name'] if names.count(d['name']) < 2 else \
            f"{d['name']} {d['mac'][-5:].replace(':', '')}"
    # your own devices first (connected, 2-sided, paired), neighbours after
    dual = _dual()
    res.sort(key=lambda d: (not d['connected'], d['mac'] not in dual, not d['paired'],
                            d['name'].lower()))
    return res


_roles = {}


def _role(mac, info=None):
    """'tx' = Atlas plays into it (it is a speaker / Audio Sink, e.g. the QFX
    on its RX/blue position), 'rx' = it sends audio to Atlas (Audio Source,
    e.g. the QFX on TX/green), '' = not known yet (learned once connected)."""
    # Not cached: the QFX uses ONE address for both switch positions and
    # changes what it offers when the switch moves. Both offered -> ''.
    if info is None:
        info = _ctl('info', mac, timeout=3)
    sink, source = 'Audio Sink' in info, 'Audio Source' in info
    if sink and not source:
        return 'tx'
    if source and not sink:
        return 'rx'
    return ''


# ─── keyboards / mice (Jase, 2026-12-05) ──────────────────────────────────────
_kinds = {}
_POINTER_ICONS = ('input-mouse', 'input-tablet')


def kind(mac, info=None):
    """'keyboard', 'pointer' (mouse, trackpad, tablet: not allowed), 'audio'
    or '' (not known). From the Icon / Class Bluetooth reports, cached."""
    k = _kinds.get(mac)
    if k:
        return k
    if info is None:
        info = _ctl('info', mac, timeout=3)
    icon = (re.search(r'Icon:\s*(\S+)', info) or [None, ''])[1]
    name = (re.search(r'Name:\s*(.*)', info) or [None, ''])[1].lower()
    cls = re.search(r'Class:\s*0x([0-9a-fA-F]+)', info)
    k = ''
    if icon == 'input-keyboard' or 'keyboard' in name:
        k = 'keyboard'
    elif icon in _POINTER_ICONS or 'mouse' in name:
        k = 'pointer'
    elif cls and (int(cls.group(1), 16) >> 8) & 0x1f == 0x05:
        # peripheral class: keyboard bit (0x40) set = keyboard (incl. combos)
        minor = int(cls.group(1), 16) & 0xc0
        k = 'keyboard' if minor & 0x40 else ('pointer' if minor == 0x80 else '')
    elif 'Audio Sink' in info or 'Audio Source' in info or icon.startswith('audio'):
        k = 'audio'
    if k:
        _kinds[mac] = k
    return k


def _input_macs(macs):
    """The keyboards / mice among `macs`."""
    return {m for m in macs if kind(m) in ('keyboard', 'pointer')}


def _audio_connected():
    """Connected devices that are not keyboards / mice: a keyboard being on
    must not stop green's search for Atlas or the blue auto-connect."""
    conn = {m for m, _ in _list('Connected')}
    return conn - _input_macs(conn) - _radio_macs()


def keyboards_connected():
    """[(mac, name)] of Bluetooth keyboards connected right now."""
    return [(m, n) for m, n in _list('Connected') if kind(m) == 'keyboard']


_ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]|\x01|\x02|\r')


def pair_keyboard(mac, on_code=None, timeout=60):
    """Pair, trust and connect a keyboard. Keyboards usually want a number
    typed on them: on_code('123456') is called with it, to show on screen
    ("type 123456 then Enter on the keyboard"). Runs its own bluetoothctl
    with a KeyboardDisplay agent just for this pairing (Atlas's normal
    pairing agent has no screen or keys). Returns (ok, message)."""
    import random
    import select
    if kind(mac) == 'pointer':
        return False, 'NO MICE - KEYBOARDS ONLY'
    with _lock:
        _watch['pairing'] = True
        proc = None
        try:
            if 'Paired: yes' in _ctl('info', mac, timeout=3):
                _ctl('trust', mac)
                ok = _connect_input(mac)
                return (True, 'CONNECTED') if ok else (False, 'KEYBOARD NOT ANSWERING')
            try:
                proc = subprocess.Popen(['bluetoothctl', '--agent', 'KeyboardDisplay'],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, bufsize=0)
            except Exception as e:
                print(f"[BT] keyboard pairing: {e}", flush=True)
                return False, 'PAIRING FAILED'

            def send(text):
                try:
                    proc.stdin.write((text + '\n').encode())
                    proc.stdin.flush()
                except Exception:
                    pass
            buf = ''
            t0 = time.monotonic()
            sent_pair = False
            result = None
            shown = None
            while time.monotonic() - t0 < timeout and result is None:
                r, _, _ = select.select([proc.stdout], [], [], 0.5)
                if not r:
                    if proc.poll() is not None:
                        break
                    if not sent_pair and time.monotonic() - t0 > 2.0:
                        sent_pair = True          # no "Agent registered" seen: go anyway
                        send(f'pair {mac}')
                    continue
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                buf += _ANSI.sub('', chunk.decode(errors='replace'))
                while True:
                    m = re.search(r'Agent registered|Passkey: (\d{1,6})|PIN code: (\d+)'
                                  r'|Enter PIN code|Enter passkey|Confirm passkey'
                                  r'|Accept pairing|Authorize service|\(yes/no\)'
                                  r'|Pairing successful|Failed to pair|AuthenticationFailed'
                                  r'|AuthenticationCanceled|AuthenticationRejected'
                                  r'|ConnectionAttemptFailed|not available', buf)
                    if not m:
                        buf = buf[-200:]
                        break
                    buf = buf[m.end():]
                    tok = m.group(0)
                    if tok == 'Agent registered':
                        if not sent_pair:
                            sent_pair = True
                            send(f'pair {mac}')
                    elif m.group(1) or m.group(2):
                        code = (m.group(1) or m.group(2))
                        code = code.zfill(6) if m.group(1) else code
                        if code != shown:
                            shown = code
                            print(f"[BT] keyboard {mac}: type {code} on it", flush=True)
                            if on_code:
                                on_code(code)
                    elif tok in ('Enter PIN code', 'Enter passkey'):
                        code = f'{random.randint(0, 999999):06d}'
                        send(code)
                        shown = code
                        print(f"[BT] keyboard {mac}: asked for a PIN, type {code} on it", flush=True)
                        if on_code:
                            on_code(code)
                    elif tok in ('Confirm passkey', 'Accept pairing', 'Authorize service', '(yes/no)'):
                        if tok == '(yes/no)':
                            send('yes')
                    elif tok == 'Pairing successful':
                        result = True
                    else:
                        result = False
                        print(f"[BT] keyboard {mac}: pairing failed ({tok})", flush=True)
            if not result:
                return False, 'PAIRING FAILED'
            send(f'trust {mac}')
            time.sleep(1.0)
            send('quit')
            ok = _connect_input(mac)
            print(f"[BT] keyboard {mac}: paired, connect {'ok' if ok else 'failed'}", flush=True)
            return (True, 'CONNECTED') if ok else (True, 'PAIRED - PRESS A KEY')
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
            _watch['pairing'] = False
            _invalidate()


def _connect_input(mac):
    """Connect a paired keyboard (it often connects by itself right after
    pairing, or when a key is pressed)."""
    for _ in range(3):
        if _is_connected(mac):
            return True
        out = _ctl_until(['connect', mac], 10)
        if 'Connection successful' in out or _is_connected(mac):
            return True
        time.sleep(1.0)
    return _is_connected(mac)


def scan(seconds=10):
    """Look for devices for `seconds` (blocking), then return devices()."""
    _ctl('--timeout', str(seconds), 'scan', 'on', timeout=seconds)
    return devices()


def connect(mac):
    """Pair (if needed), trust and connect. Returns (ok, message)."""
    k = kind(mac)
    if k == 'pointer':
        return False, 'NO MICE - KEYBOARDS ONLY'
    if k == 'keyboard':
        return pair_keyboard(mac)
    if mac in _dual():
        # QFX: each side has its own key, so pair fresh every time. Only the
        # RX/blue side can be connected from Atlas; TX/green connects itself.
        with _lock:
            if _is_connected(mac):
                return True, 'CONNECTED'
            _watch['pairing'] = True
            try:
                if not _repair(mac, scan_s=8):
                    _invalidate()
                    return False, 'NOT FOUND - PLAYER ON RX?'
                ok = _connect_paired(mac)
            finally:
                _watch['pairing'] = False
        _invalidate()
        return (True, 'CONNECTED') if ok else (False, 'CONNECT FAILED')
    with _lock:
        info = _ctl('info', mac, timeout=3)
        if 'Paired: yes' not in info:
            out = _ctl('--timeout', '20', 'pair', mac, timeout=20)
            if 'Pairing successful' not in out and 'AlreadyExists' not in out:
                return False, 'PAIRING FAILED'
        _ctl('trust', mac)
        ok = _connect_any(mac, timeout=12)
    _invalidate()
    return (True, 'CONNECTED') if ok else (False, 'CONNECT FAILED')


def _is_connected(mac):
    return 'Connected: yes' in _ctl('info', mac, timeout=3)


_last_repair = {}
REPAIR_GAP_S = 20
# "Two-sided" devices (the QFX RETRO-1980, learned 2026-11-29 with btmon):
# its RX/blue and TX/green sides share one name and address but each keeps
# its OWN pairing key. So every time the switch moves, the side that comes up
# has a key Atlas no longer holds:
#   blue  -> refuses Atlas's key ("key missing", bluetoothd Invalid exchange)
#   green -> refused by Atlas ("authentication failure", Permission denied)
#            and then just gives up, unless Atlas has NO key for it, in which
#            case it pairs fresh by itself within seconds.
# So for these devices Atlas forgets the pairing as soon as the link drops:
# green then pairs in by itself, and blue is paired by Atlas when a short scan
# finds it (it is discoverable while it flashes blue).
_DUAL_FILE = os.path.expanduser('~/.atlas_bt_dual')
_KNOWN_FILE = os.path.expanduser('~/.atlas_bt_known')   # forgotten, to pair again


def _read_set(path):
    try:
        with open(path) as f:
            return {l.strip() for l in f if re.match(r'^[0-9A-F:]{17}$', l.strip())}
    except Exception:
        return set()


def _edit_set(path, mac, keep):
    k = _read_set(path)
    (k.add if keep else k.discard)(mac)
    try:
        with open(path, 'w') as f:
            f.write(''.join(m + '\n' for m in sorted(k)))
    except Exception:
        pass


def _known():
    return _read_set(_KNOWN_FILE)


def _set_known(mac, keep):
    _edit_set(_KNOWN_FILE, mac, keep)


def _dual():
    return set(_dual_names())


def _dual_names():
    res = {}
    try:
        with open(_DUAL_FILE) as f:
            for line in f:
                m = re.match(r'^([0-9A-F:]{17})\s*(.*)$', line.strip())
                if m:
                    res[m.group(1)] = m.group(2).strip()
    except Exception:
        pass
    return res


def set_dual(mac, name, on):
    """Remember (or stop remembering) `mac` as a 2-SIDED device: one address,
    two sides that each pair separately (QFX RETRO-1980). Settings asks
    "2-SIDED DEVICE?" when a new device is paired (Jase 2026-11-30)."""
    names = _dual_names()
    if on:
        names[mac] = name or names.get(mac, '')
    else:
        names.pop(mac, None)
    try:
        with open(_DUAL_FILE, 'w') as f:
            f.write(''.join(f"{m} {n}".rstrip() + '\n' for m, n in sorted(names.items())))
    except Exception as e:
        print(f"[BT] set_dual: {e}", flush=True)
    _invalidate()


def is_dual(mac):
    return mac in _dual()


def wipe_all():
    """Forget every Bluetooth device and everything Atlas learned about them
    (2-sided flags, saved keys)."""
    with _lock:
        for mac, _ in _list():
            _ctl('remove', mac)
        for path in (_DUAL_FILE, _KNOWN_FILE):
            try:
                os.remove(path)
            except Exception:
                pass
        try:
            subprocess.run(['sudo', '-n', 'sh', '-c', 'rm -f /var/lib/atlas-bt/*'],
                           capture_output=True, timeout=10)
        except Exception:
            pass
        _roles.clear()
    _invalidate()


def _connect_any(mac, timeout=8, profiles=None, repair=True):
    """Connect, trying the audio profiles one by one (the QFX keeps ONE
    address for both switch positions, so a plain 'connect' can go for the
    side that is switched off). If the device refuses because of a stale
    pairing key it is marked two-sided and, with repair, paired again."""
    t = str(timeout)
    profiles = profiles or ((mac, UUID_SINK), (mac, UUID_SOURCE), (mac,))
    for args in profiles:
        out = _ctl('--timeout', t, 'connect', *args, timeout=timeout)
        if 'Connection successful' in out or _is_connected(mac):
            return True
        if 'Host is down' in out or 'page-timeout' in out:
            return False      # device is off / not listening: no point trying more
    if repair and _key_refused_recently():
        # stale pairing key (QFX: each side keeps its own key): forget and
        # pair again, only when the user pressed CONNECT (Settings)
        if time.monotonic() - _last_repair.get(mac, -1e9) > REPAIR_GAP_S:
            _last_repair[mac] = time.monotonic()
            print(f"[BT] {mac} refused the pairing key, pairing again", flush=True)
            return _repair(mac) and _connect_paired(mac)
    return False


def _connect_paired(mac):
    t0 = time.monotonic()
    for args in ((mac, UUID_SINK), (mac,)):
        out = _ctl_until(['connect', *args], 10)
        if 'Connection successful' in out or _is_connected(mac):
            print(f"[BT] connect {mac}: ok after {time.monotonic() - t0:.1f}s", flush=True)
            return True
    print(f"[BT] connect {mac}: failed after {time.monotonic() - t0:.1f}s", flush=True)
    return False


def _key_refused_recently(seconds=20):
    """Did a pairing key just fail? bluetoothctl doesn't say; bluetoothd logs
    'Invalid exchange (52)' (key missing) or 'Permission denied (13)'
    (authentication failure)."""
    try:
        out = subprocess.run(['journalctl', '-u', 'bluetooth', '--since', f'-{seconds}s',
                              '--no-pager', '-q'], capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return False
    return 'Invalid exchange' in out or 'Permission denied' in out


# ─── green key memory (Jase 2026-11-30) ────────────────────────────────────────
# The green (TX) side REUSES its pairing key after a blue session (seen 00:14
# and 02:11), but Atlas had forgotten it, so green got "key missing" and only
# re-paired ~30 s later (solid -> flashing -> solid). Now Atlas saves green's
# key while green is connected and puts it back when blue drops, so green
# reconnects in one go. Blue still pairs fresh every time (it does not keep
# its key). bt_keyswap.sh does the file work (root); a load restarts
# bluetoothd (~2 s).
_KEYSWAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bt_keyswap.sh')


def _keys(cmd, mac, side):
    try:
        r = subprocess.run(['sudo', '-n', 'sh', _KEYSWAP, cmd, mac, side],
                           capture_output=True, text=True, timeout=20)
        return (r.stdout or '').strip()
    except Exception as e:
        print(f"[BT] keyswap {cmd}: {e}", flush=True)
        return ''


def _after_bt_restart():
    for _ in range(40):
        if 'Controller' in _ctl('show', timeout=2):
            break
        time.sleep(0.25)
    _ctl('power', 'on')
    _ctl('pairable', 'on')
    _ctl('discoverable', 'on')
    _sco_over_hci()
    _watch['disc'] = None


def _on_dual_disconnect(mac):
    """Two-sided device dropped. Green dropped (idle, or switched to blue):
    keep its key, green reconnects with it. Blue dropped (switched to green):
    put green's saved key back, or forget the key if none is saved yet."""
    side = _watch.get('last_side')
    if side == 'green':
        print(f"[BT] {mac} (green) disconnected: keeping its key", flush=True)
        return
    if _watch.get('green_ready') == mac:
        print(f"[BT] {mac} (blue) disconnected: green's key already waiting", flush=True)
        _roles.pop(mac, None)
    elif _keys('has', mac, 'green') == 'yes' and _green_key_in(mac):
        print(f"[BT] {mac} (blue) disconnected: green's key put in place", flush=True)
        _roles.pop(mac, None)
    else:
        _forget_for_switch(mac)
    _watch['green_ready'] = None


_KEYLOAD = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bt_keyload.py')


def _green_key_in(mac):
    """Hand the Bluetooth chip green's saved key for `mac` right now, with
    no bluetoothd restart (bt_keyload.py, mgmt Load Link Keys). Restarting
    left a 1-2 s gap that green fell into and gave up (2026-11-30 09:45)."""
    try:
        r = subprocess.run(['sudo', '-n', 'python3', '-I', _KEYLOAD, mac,
                            f'/var/lib/atlas-bt/{mac}.green.info'],
                           capture_output=True, text=True, timeout=10)
        ok = (r.stdout or '').strip() == 'loaded'
        if not ok:
            print(f"[BT] green key load: {(r.stdout or r.stderr).strip()[-80:]}", flush=True)
        return ok
    except Exception as e:
        print(f"[BT] green key load: {e}", flush=True)
        return False


def _forget_for_switch(mac):
    """Two-sided device dropped (switch moved / off): forget its key so the
    next side can pair fresh, but remember to pair it again."""
    _set_known(mac, True)
    _ctl('remove', mac)
    _drop_chip_key(mac)
    _roles.pop(mac, None)
    print(f"[BT] {mac} disconnected: forgot its key for the next side", flush=True)


def _scan_until(mac, max_s=12, stop_on_connect=False):
    """Scan until `mac` shows up (or max_s): stops as soon as it is found,
    instead of always scanning for the full time (blue CONNECT took ~20 s)."""
    try:
        proc = subprocess.Popen(['bluetoothctl', '--timeout', str(max_s), 'scan', 'on'],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    found = False
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < max_s + 1:
            time.sleep(0.5)
            if mac in {m for m, _ in _list()}:
                found = True
                break
            if stop_on_connect and _audio_connected():
                break               # green connected while we searched
            if proc.poll() is not None:
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
        _ctl('scan', 'off', timeout=3)
    return found


def _drop_chip_key(mac):
    """Make sure the Bluetooth chip holds no key for `mac` (see bt_keyload.py
    --drop); a leftover key made every blue pairing fail with AlreadyExists
    (2026-11-30 09:51)."""
    try:
        # btmgmt unpair is what actually clears it (the Load Link Keys
        # --drop route did not, 2026-11-30 12:09)
        # bt_keyload.py --drop = mgmt Unpair Device (btmgmt hangs without a tty)
        subprocess.run(['sudo', '-n', 'python3', '-I', _KEYLOAD, mac, '--drop'],
                       capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
    except Exception as e:
        print(f"[BT] drop key: {e}", flush=True)


def _connect_direct(mac, timeout=20):
    """Connect to `mac` by address, no search needed (BlueZ experimental
    Adapter1.ConnectDevice; bluetoothd runs with -E, see
    /etc/systemd/system/bluetooth.service.d/override.conf). The QFX's blue
    side stops answering searches a few minutes after it starts flashing but
    still answers a direct call, and pairs as part of it (2026-11-30 12:11)."""
    try:
        r = subprocess.run(['busctl', 'call', 'org.bluez', '/org/bluez/hci0',
                            'org.bluez.Adapter1', 'ConnectDevice', 'a{sv}', '1',
                            'Address', 's', mac], capture_output=True, text=True,
                           timeout=timeout)
    except Exception as e:
        print(f"[BT] direct connect {mac}: {e}", flush=True)
        return False
    if r.returncode != 0:
        print(f"[BT] direct connect {mac}: {(r.stderr or r.stdout).strip()[-70:]}", flush=True)
        return False
    for _ in range(10):
        if 'Paired: yes' in _ctl('info', mac, timeout=3):
            return True
        time.sleep(0.5)
    return False


def _repair(mac, scan_s=6, scan_max=None, background=False):
    """Forget and pair again. Only pairs when a short scan finds the device
    (it is in pairing mode, e.g. the QFX flashing blue). True on success."""
    if background and _audio_connected():
        return False                     # green came in meanwhile: leave it
    _set_known(mac, True)
    _ctl('remove', mac)
    _drop_chip_key(mac)
    t0 = time.monotonic()
    if _connect_direct(mac):
        print(f"[BT] direct connect + pair {mac}: ok after {time.monotonic() - t0:.1f}s", flush=True)
        _ctl('trust', mac)
        _set_known(mac, False)
        return True
    # fallback: search, then pair
    t0 = time.monotonic()
    # the QFX takes a few seconds after the switch moves before it shows up;
    # the scan stops as soon as it does (or when anything connects)
    found = _scan_until(mac, scan_max or max(scan_s, 20), stop_on_connect=background)
    print(f"[BT] scan for {mac}: {'found' if found else 'not found'} after "
          f"{time.monotonic() - t0:.1f}s", flush=True)
    if not found:
        return False                     # not in pairing mode: wait for it
    t0 = time.monotonic()
    out = _ctl_until(['pair', mac], 20)
    if 'AlreadyExists' in out:
        _ctl('remove', mac)
        _drop_chip_key(mac)
        _scan_until(mac, 8)
        out = _ctl_until(['pair', mac], 20)
    print(f"[BT] pair {mac}: {'ok' if 'Pairing successful' in out else 'failed'} "
          f"after {time.monotonic() - t0:.1f}s"
          + ('' if 'Pairing successful' in out else f" ({out.strip()[-70:]!r})"), flush=True)
    if 'Pairing successful' not in out:
        print(f"[BT] pairing {mac} failed, will retry", flush=True)
        return False
    _ctl('trust', mac)
    _set_known(mac, False)
    return True


def disconnect(mac):
    _ctl('disconnect', mac)
    _invalidate()


def forget(mac):
    """FORGET in Settings: disconnect, unpair, and drop everything Atlas
    learned about it (2-sided flag, saved keys), so it only shows up again
    after a SCAN finds it (Jase 2026-11-30). Returns True if gone."""
    with _lock:
        _set_known(mac, False)
        set_dual(mac, '', False)
        for side in ('green', 'blue'):
            _keys('clear', mac, side)
        if _watch.get('green_ready') == mac:
            _watch['green_ready'] = None
        _watch['pairing'] = True        # not a switch: the monitor leaves it
        try:
            _ctl('disconnect', mac)
            _ctl('remove', mac)
            _drop_chip_key(mac)
        finally:
            _watch['pairing'] = False
        _roles.pop(mac, None)
    _invalidate()
    return mac not in {m for m, _ in _list()}


def reconnect():
    """Try paired devices again (after power on). A device that connects to
    Atlas by itself (player on Bluetooth OUT) needs nothing here."""
    for mac, _ in _list('Paired'):
        if _is_connected(mac) or mac in _dual() or kind(mac) == 'pointer':
            continue            # two-sided devices handle themselves (see _monitor_loop)
        _connect_any(mac, timeout=6, repair=False)


# ─── auto-reconnect while BLUETOOTH is ON ─────────────────────────────────────
# Flipping the QFX switch drops the link and brings up the other side with the
# same name and address:
#   RX/blue (it plays Atlas's audio) waits to be connected -> Atlas retries.
#   TX/green (it sends) connects by itself to headphones that are in pairing
#     mode -> Atlas stays discoverable while nothing is connected.
_watch = {'thread': None, 'stop': threading.Event(), 'disc': None}
DEAD_LINK_S = 8.0       # two-sided device linked but no audio this long -> drop it
AUTO_BLUE_IDLE_S = 5    # after green drops (next is blue): search soon
# After BLUE drops the switch went to green. Green first tries its old key,
# gets "key missing", and only re-pairs about 30 s later (seen 00:14 and
# 02:11). If Atlas is searching then, green gives up until it is slid
# TAPE->TX again. So stay quiet long enough for that.
AUTO_BLUE_IDLE_AFTER_BLUE_S = 50
AUTO_BLUE_SCAN_S = 10   # background search for the blue side ...
AUTO_BLUE_GAP_S = 10    # ... then this long quiet so green can find Atlas
WATCH_PERIOD_S = 6    # +5 s per idle round, max 20 s: paging slows Wi-Fi


def _start_watch():
    _watch['disc'] = None
    # after a restart nobody knows which side was on: assume blue, so Atlas
    # stays quiet first (AUTO_BLUE_IDLE_AFTER_BLUE_S) and green can pair in
    _watch.setdefault('last_side', 'blue')
    _watch.setdefault('idle_t', time.monotonic())
    if _watch['thread'] is not None and _watch['thread'].is_alive():
        _watch['stop'].clear()      # quick off/on: keep the running watcher
        return
    _watch['stop'].clear()
    t = threading.Thread(target=_watch_loop, daemon=True)
    _watch['thread'] = t
    t.start()
    if _watch.get('mon') is None or not _watch['mon'].is_alive():
        m = threading.Thread(target=_monitor_loop, daemon=True)
        _watch['mon'] = m
        m.start()


def _monitor_loop():
    """Forget a two-sided device's key the INSTANT its link drops. The QFX's
    green side tries to connect within seconds of the switch moving and gives
    up for good if Atlas still answers with the blue side's key.
    Listens passively with dbus-monitor (an interactive bluetoothctl would
    register a second pairing agent, which made pairing hang)."""
    import subprocess as sp
    rule = ("type='signal',sender='org.bluez',interface='org.freedesktop.DBus.Properties',"
            "member='PropertiesChanged',arg0='org.bluez.Device1'")
    while not _watch['stop'].is_set():
        try:
            proc = sp.Popen(['sudo', '-n', 'dbus-monitor', '--system', rule], stdout=sp.PIPE,
                            stderr=sp.DEVNULL, text=True, bufsize=1)
            _watch['mon_proc'] = proc
            mac, key = None, None
            for line in proc.stdout:
                if _watch['stop'].is_set():
                    break
                m = re.search(r'path=/org/bluez/hci\d+/dev_([0-9A-F_]{17})', line)
                if m:
                    mac, key = m.group(1).replace('_', ':'), None
                    continue
                if 'string "Connected"' in line:
                    key = 'Connected'
                    continue
                if key == 'Connected' and 'boolean' in line:
                    key = None
                    # not while CONNECT is pairing/connecting (_lock held):
                    # the link drops briefly between pairing and connecting,
                    # and forgetting then threw the new pairing away (btmon,
                    # 2026-11-30 00:12)
                    if 'false' in line and mac in _dual() and not _watch.get('pairing'):
                        _on_dual_disconnect(mac)
                        _invalidate()
            proc.kill()
        except Exception as e:
            print(f"[BT] monitor: {e}", flush=True)
        _watch['stop'].wait(2)


def _stop_watch():
    _watch['stop'].set()
    p = _watch.get('mon_proc')
    if p is not None:
        try:
            p.kill()
        except Exception:
            pass


def _set_disc(on):
    """Check the REAL state every time: Bluetooth off/on in Settings resets
    the adapter to not-discoverable while the old cached value said 'on',
    so the green side could never find Atlas (2026-11-30 02:00)."""
    want = 'yes' if on else 'no'
    if f'Discoverable: {want}' not in _ctl('show', timeout=3):
        _ctl('discoverable', 'on' if on else 'off')
    _watch['disc'] = on


def _watch_loop():
    stop = _watch['stop']
    period = WATCH_PERIOD_S
    was_connected = set()
    while not stop.wait(period):
        if not _lock.acquire(blocking=False):
            continue            # Settings is scanning / connecting right now
        try:
            if not powered():
                # the watcher only runs while BLUETOOTH is ON: if bluetoothd
                # restarted (AutoEnable=false) the adapter comes back off
                _ctl('power', 'on')
                _ctl('pairable', 'on')
                _sco_over_hci()
                _watch['disc'] = None
                continue
            conn = {m for m, _ in _list('Connected')}
            # mice are not allowed (Jase, 2026-12-05): drop one that got in
            for mac in list(conn):
                if kind(mac) == 'pointer':
                    print(f"[BT] {mac} is a mouse / pointing device: not allowed, removing", flush=True)
                    _watch['pairing'] = True
                    try:
                        _ctl('disconnect', mac)
                        _ctl('remove', mac)
                    finally:
                        _watch['pairing'] = False
            # keyboards don't count as connected for the audio side below
            conn -= _input_macs(conn)
            # nor does the RADIO MODEM fob (common/radio_modem.py); while it is
            # away Atlas must stay connectable so the fob can call in
            conn -= _radio_macs()
            _radio_keep_connectable()
            # A two-sided device "connected" with no audio link is a dead
            # half-connection (seen 2026-11-30 09:38: after a failed pairing
            # the link stayed up 2.5 min with no audio; Atlas showed ON and
            # stopped looking for blue). Drop it after a few seconds.
            p_now = pcms(max_age=0)
            audio_macs = {p_now.get('capture_mac'), p_now.get('playback_mac')}
            dead = _watch.setdefault('noaudio_t', {})
            for mac in list(conn):
                if mac in _dual() and mac not in audio_macs:
                    t0 = dead.setdefault(mac, time.monotonic())
                    if time.monotonic() - t0 > DEAD_LINK_S:
                        print(f"[BT] {mac} connected without audio for "
                              f"{DEAD_LINK_S:.0f}s: dropping it", flush=True)
                        _watch['pairing'] = True       # this drop is not a switch
                        try:
                            _ctl('disconnect', mac)
                            _ctl('remove', mac)
                        finally:
                            _watch['pairing'] = False
                        dead.pop(mac, None)
                        conn.discard(mac)
                    elif time.monotonic() - t0 > 2:
                        conn.discard(mac)          # don't treat it as connected
                else:
                    dead.pop(mac, None)
            # a paired device that just came in by itself (green side) is
            # no longer "to be paired again"
            for mac in conn:
                _set_known(mac, False)
            was_connected = conn
            if not conn:
                _watch['green_saved'] = None
            if conn:
                _set_disc(False)
                trust_new()
                period = WATCH_PERIOD_S
                _watch['idle_t'] = time.monotonic()
                p = pcms(max_age=0)
                if p.get('capture') or p.get('playback'):
                    # which QFX side was last on: decides how long to stay
                    # quiet after it drops (see AUTO_BLUE_IDLE_*) and whether
                    # to keep / restore green's key (_on_dual_disconnect)
                    side = 'green' if p.get('capture') else 'blue'
                    _watch['last_side'] = side
                    bmac = p.get('playback_mac') if side == 'blue' else None
                    if bmac and bmac in _dual() and _watch.get('blue_saved') != bmac:
                        # marks the device as really ours (background search
                        # only goes after 2-sided devices that connected before)
                        _keys('save', bmac, 'blue')
                        _watch['blue_saved'] = bmac
                    if (bmac and bmac in _dual() and _watch.get('green_ready') != bmac
                            and _keys('has', bmac, 'green') == 'yes'):
                        # blue's link is up and doesn't need its key again:
                        # give the chip green's key now, so green gets in the
                        # moment the switch moves
                        if _green_key_in(bmac):
                            print(f"[BT] {bmac}: green's key ready for the switch", flush=True)
                            _watch['green_ready'] = bmac
                    mac = p.get('capture_mac') if side == 'green' else None
                    if mac and mac in _dual() and _watch.get('green_saved') != mac:
                        if _keys('save', mac, 'green') == 'saved':
                            print(f"[BT] {mac}: saved green's key", flush=True)
                            _watch['green_saved'] = mac
                else:
                    _watch['green_saved'] = None
                continue
            _set_disc(True)
            done = False
            for mac, _ in ([] if True else _list('Paired')):   # paging disabled 2026-11-29
                if stop.is_set():
                    break
                # short page attempt for the side that waits to be connected
                # (QFX RX/blue); the TX/green side connects in by itself
                if _connect_any(mac, timeout=4, profiles=((mac, UUID_SINK),)):
                    print(f"[BT] reconnected {mac}", flush=True)
                    done = True
                    break
            # Blue auto-connect (Jase 2026-11-30): blue never reaches out, so
            # while nothing is connected Atlas searches for it ~10 s, then
            # pauses ~10 s (green needs those pauses to find Atlas), and
            # pairs + connects when it shows up.
            quiet = (AUTO_BLUE_IDLE_AFTER_BLUE_S if _watch.get('last_side') == 'blue'
                     else AUTO_BLUE_IDLE_S)
            # not while the RADIO MODEM fob is connected: 10 s searches every
            # ~20 s break up the radio's call audio (Jase 2026-12-06); the
            # cassette's RX side can still be connected from CASSETTE MEMORY
            if time.monotonic() - _watch.get('idle_t', 0) >= quiet and not _radio_macs():
                for mac in _dual():
                    if stop.is_set() or _audio_connected():
                        break
                    # only a 2-sided device that has connected before (it has
                    # a saved key): never keep pairing at a stranger's device
                    # that was marked 2-sided by mistake (2026-11-30 11:56)
                    if (_keys('has', mac, 'blue') != 'yes'
                            and _keys('has', mac, 'green') != 'yes'):
                        continue
                    if time.monotonic() - _last_repair.get(mac, -1e9) >= AUTO_BLUE_GAP_S:
                        _last_repair[mac] = time.monotonic()
                        _watch['pairing'] = True
                        try:
                            ok = (_repair(mac, scan_max=AUTO_BLUE_SCAN_S, background=True)
                                  and _connect_paired(mac))
                        finally:
                            _watch['pairing'] = False
                        if ok:
                            print(f"[BT] blue side connected by itself {mac}", flush=True)
                            done = True
                            break
                        _last_repair[mac] = time.monotonic()   # pause counts from the end
            period = 3
        except Exception as e:
            print(f"[BT] watch: {e}", flush=True)
        finally:
            _lock.release()
            _invalidate()


def _radio_macs():
    try:
        from . import radio_modem
        m = radio_modem.fob()
        return {m} if m else set()
    except Exception:
        return set()


def _radio_keep_connectable():
    """The fob calls Atlas; BlueZ sometimes turns page scan off while
    nothing is connected (seen 2026-12-06: 'Connectable: no'), then the fob
    can never get in. Every ~30 s while the fob is away, switch it back on."""
    try:
        from . import radio_modem
        if not radio_modem.configured() or radio_modem.fob() is not None:
            return
    except Exception:
        return
    if time.monotonic() - _watch.get('conn_t', -1e9) < 30:
        return
    _watch['conn_t'] = time.monotonic()
    try:
        subprocess.run(['sudo', '-n', 'timeout', '8', 'script', '-qc',
                        'btmgmt connectable on', '/dev/null'],
                       capture_output=True, timeout=12)
    except Exception:
        pass


def trust_new():
    """Trust devices that paired with Atlas from their side, so they may
    reconnect and stream without asking."""
    for mac, _ in _list('Paired'):
        if 'Trusted: no' in _ctl('info', mac, timeout=3):
            _ctl('trust', mac)


# ─── audio PCMs (BlueALSA) ────────────────────────────────────────────────────

def _invalidate():
    global _pcm_cache
    _pcm_cache = (0.0, {})


def pcms(max_age=1.0):
    """{'capture': alsa_dev, 'playback': alsa_dev, 'capture_name': ..., ...}
    for connected Bluetooth audio (only the directions that exist)."""
    global _pcm_cache
    t, cached = _pcm_cache
    if time.monotonic() - t < max_age:
        return cached
    res = {}
    if shutil.which('bluealsa-cli'):
        try:
            out = subprocess.run(['bluealsa-cli', '-q', 'list-pcms'], capture_output=True,
                                 text=True, timeout=3).stdout
        except Exception:
            out = ''
        # Atlas as the HEADSET (hfphf / hsphs) = the RADIO MODEM fob: its
        # audio belongs to common/radio_modem.py, not to the cassette logic
        # (a phone connected in GENERAL uses the same kind of link but is
        # not the fob: it stays here, A2DP from it + call audio both ways)
        radio = {m.replace(':', '_') for m in _radio_macs()}
        for path in out.split():
            m = re.match(r'/org/bluealsa/hci\d+/dev_([0-9A-F_]{17})/(\w+)/(sink|source)$', path)
            if not m or m.group(1) in radio:
                continue
            mac = m.group(1).replace('_', ':')
            prof = m.group(2)
            # 'source' PCM = audio coming from the device (Atlas records it)
            kind = 'capture' if m.group(3) == 'source' else 'playback'
            if prof.startswith('a2dp'):
                # music-quality link wins over a headset link
                if kind not in res or res.get(kind + '_profile') != 'a2dp':
                    res[kind] = f'bluealsa:DEV={mac},PROFILE=a2dp'
                    res[kind + '_mac'] = mac
                    res[kind + '_profile'] = 'a2dp'
                    res[kind + '_path'] = path
            elif prof.startswith(('hfp', 'hsp')):
                # headset / hands-free (two-way, phone-call quality 8-16 kHz)
                if kind not in res:
                    res[kind] = f'bluealsa:DEV={mac},PROFILE=sco'
                    res[kind + '_mac'] = mac
                    res[kind + '_profile'] = 'sco'
                    res[kind + '_path'] = path
    _pcm_cache = (time.monotonic(), res)
    return res


def pcm_params(kind):
    """(rate, channels) the device's audio link runs at right now. Opening
    a BlueALSA PCM with other values makes BlueALSA re-set up the link
    (SelectCodec), and the QFX then never starts sending again (2026-11-29)."""
    p = pcms()
    path = p.get(kind + '_path')     # A2DP or headset (sco) link
    if not path:
        return None
    try:
        out = subprocess.run(['bluealsa-cli', 'info', path], capture_output=True,
                             text=True, timeout=3).stdout
        rate = int(re.search(r'Sampling:\s*(\d+)', out).group(1))
        ch = int(re.search(r'Channels:\s*(\d+)', out).group(1))
        return rate, ch
    except Exception:
        return None


def capture_device():
    return pcms().get('capture')


def playback_device():
    return pcms().get('playback')
