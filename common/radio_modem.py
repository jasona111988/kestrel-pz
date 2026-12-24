"""
RADIO MODEM: a wireless speaker-mic kit's K-plug Bluetooth fob used as
Atlas's radio interface (Jase, 2026-12-06).

How the kit works: the fob plugs into the walkie-talkie and only ever calls
the one earpiece / speaker-mic it was paired with at the factory, by that
earpiece's Bluetooth address. The fob acts like a phone, the earpiece like a
headset (HFP). So Atlas takes the earpiece's address and name for good
(Settings > BLUETOOTH > RADIO MODEM > SET UP); the fob then calls Atlas,
re-pairs with it by itself, and Atlas is the "earpiece":

  - Atlas transmits: AT+BLDN ("redial", what the mic's P1 button sends) keys
    the radio, the fob opens the call audio link, Atlas plays into it, AT+CHUP
    ("hang up") un-keys.
  - Atlas receives: when the radio's squelch opens the fob signals an
    incoming call and streams the audio until the signal ends.

Call audio is 8 kHz CVSD (the Pi Zero's chip can't do the 16 kHz mSBC
link: the fob drops after 20 s, 2026-12-06), which covers a handheld's
~300-3000 Hz FM audio. BlueALSA runs with -p hfp-hf -p hsp-hs -c -mSBC
-c -LC3-SWB (pi_setup/bluealsa-override.conf).

Atlas side:
  - one RX thread owns the fob's call-audio capture and hands it to the
    apps (open_stream(), used by sstv/audio_io AudioInput) and to the sound
    card speaker (walkie-talkie monitor) while audio flows;
  - TX from SSTV / Teletype: audio_io AudioOutput uses ptt() + play device;
  - PTT button on GPIO25 (physical pin 22) + GND (pin 20): held = radio keyed
    with the sound card mic, like the walkie's own PTT. While the SSTV camera
    screen is open the same button is the shutter instead: it takes the photo
    and never keys the radio (claim_shutter(), Jase 2026-12-24).
Atlas's address only changes when the radio modem is set up or removed;
other Bluetooth devices (cassette player, keyboard) then pair again once,
because they know Atlas by its address.
"""
import builtins
import json
import os
import re
import select
import shutil
import subprocess
import threading
import time
from collections import deque
from contextlib import contextmanager


def print(*a, **k):
    builtins.print(time.strftime('%H:%M:%S'), '[RADIO]', *a, **k)


# Kept OUTSIDE the program folder, so software updates and rollbacks never
# touch it, plus a copy on the boot partition: if the home copy is ever lost
# the boot copy brings it back (Jase 2026-12-06: protect the address). Write
# the earpiece address on a label too: after a full re-flash, RADIO MODEM can
# be set up again from the earpiece (or that address) and the fob re-pairs.
CONF = os.path.expanduser('~/.atlas_radio_modem.json')
BOOT_COPY = '/boot/firmware/atlas_radio_modem.json'
# every earpiece this unit has been set up with (kept on FORGET too), so a
# FOB ONLY set up can bring one back without the earpiece (Jase 2026-12-06)
HISTORY = os.path.expanduser('~/.atlas_radio_modem_history.json')
BOOT_HISTORY = '/boot/firmware/atlas_radio_modem_history.json'
# earpiece names of the kits seen so far (the name is the same per model)
KNOWN_NAMES = ['KST_vEAR025', 'KST_vHMIC010']
OWN_ADDR_FILE = os.path.expanduser('~/.atlas_bt_own_addr')   # the Pi's real address
PTT_PIN = 25            # BCM; physical pin 22, other leg to GND (pin 20)
CARD_MATCH = 'USB'      # sound card for the speaker / mic (same as SSTV)
MONITOR = True          # radio receive audio on the sound card speaker
RX_IDLE_S = 0.25        # no call audio this long = squelch closed (apps get silence)
MON_HANG_S = 1.0        # speaker closes this long after the audio stops
# Speaker loudness (Jase 2026-12-06: radio voice too quiet with the card at
# 100%): automatic gain brings speech up to MON_TARGET peak, at most
# MON_MAX_GAIN x, coming down fast on loud bits and up slowly; a soft limiter
# keeps it from crackling. Only the speaker; SSTV / Teletype get the raw audio.
MON_TARGET = 24000
# HOLD LINE pilot (Jase 2026-12-06): the receiving fob closes its link to its
# Atlas after ~1 s of quiet (VOX), clipping words. While Atlas transmits it
# adds a steady tone nobody hears on a walkie (100 Hz at -40 dBFS was silent
# on a plain walkie, 50 Hz too) from the moment the radio keys until PTT is
# let go; the receiving Atlas filters it out of its speaker.
PILOT_ON = True
PILOT_HZ = 100.0
PILOT_DB = -40.0
MON_HIGHPASS_HZ = 250.0  # speaker: removes the pilot (walkies pass ~300-3000 Hz anyway)
MON_MAX_GAIN = 12.0
KEY_SETTLE_S = 0.5      # after the fob says the call is up, before audio
_HERE = os.path.dirname(os.path.abspath(__file__))

_tx_lock = threading.RLock()
_state = {'keyed': False, 'started': False, 'fob': None, 'fob_t': 0.0,
          'rx_t': 0.0, 'rate': 8000, 'walkie': False}
_subs = []
_subs_lock = threading.Lock()


def _die_with_parent():
    """preexec_fn: a child (arecord / aplay) is killed when Atlas exits, so
    it can't keep the fob's audio busy for the next run."""
    try:
        import ctypes
        import signal
        ctypes.CDLL('libc.so.6', use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG
    except Exception:
        pass


# ─── settings file ────────────────────────────────────────────────────────────

def _read(path):
    try:
        with open(path) as f:
            c = json.load(f)
        return c if c.get('ear_mac') else None
    except Exception:
        return None


def config():
    c = _read(CONF)
    if c is None and not os.path.exists(CONF + '.removed'):
        b = _read(BOOT_COPY)
        if b is not None:            # home copy lost: restore from the boot partition
            try:
                _save(b, boot=False)
                print("radio modem setting restored from the boot partition", flush=True)
            except Exception:
                pass
            return b
    return c


def configured():
    return config() is not None


def _save(c, boot=True):
    tmp = CONF + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(c, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CONF)
    try:
        os.remove(CONF + '.removed')
    except FileNotFoundError:
        pass
    if boot:
        _boot_write(BOOT_COPY, c)
    _remember(c)


def _boot_write(path, obj):
    try:
        subprocess.run(['sudo', '-n', 'sh', '-c', f'cat > {path} && sync'],
                       input=json.dumps(obj).encode(), capture_output=True, timeout=10)
    except Exception as e:
        print(f"boot copy failed: {e}", flush=True)


def _read_list(path):
    try:
        with open(path) as f:
            v = json.load(f)
        return [e for e in v if isinstance(e, dict) and e.get('ear_mac')]
    except Exception:
        return []


def saved_earpieces():
    """Earpieces this unit was ever set up with, newest first (home copy,
    else the boot partition copy)."""
    h = _read_list(HISTORY) or _read_list(BOOT_HISTORY)
    for extra in (_read(CONF), _read(BOOT_COPY)):
        if extra and all(e['ear_mac'] != extra['ear_mac'] for e in h):
            h.insert(0, extra)
    return h


def _remember(c):
    h = [e for e in saved_earpieces() if e['ear_mac'] != c['ear_mac']]
    h.insert(0, {'ear_mac': c['ear_mac'], 'ear_name': c.get('ear_name', ''), 't': time.time()})
    h = h[:8]
    try:
        with open(HISTORY, 'w') as f:
            json.dump(h, f)
    except Exception:
        pass
    _boot_write(BOOT_HISTORY, h)


# ─── Atlas's own Bluetooth address ────────────────────────────────────────────

def controller_addr():
    try:
        out = subprocess.run(['bluetoothctl', 'show'], capture_output=True, text=True,
                             timeout=5).stdout
        m = re.search(r'Controller ([0-9A-F:]{17})', out)
        return m.group(1) if m else None
    except Exception:
        return None


def own_addr():
    """The Pi's real address, remembered before Atlas first takes another."""
    try:
        with open(OWN_ADDR_FILE) as f:
            a = f.read().strip().upper()
            if re.fullmatch(r'[0-9A-F:]{17}', a):
                return a
    except Exception:
        pass
    a = controller_addr()
    c = config()
    if a and not (c and a == c.get('ear_mac')):
        with open(OWN_ADDR_FILE, 'w') as f:
            f.write(a + '\n')
        return a
    return None


def _set_addr(mac, name):
    """Give the adapter `mac` (root helper, ~5 s, link drops)."""
    print(f"Bluetooth address -> {mac} ({name})", flush=True)
    try:
        r = subprocess.run(['sudo', '-n', 'sh', os.path.join(_HERE, 'bt_setaddr.sh'), mac, name],
                           capture_output=True, text=True, timeout=150)
        print(f"set address: {(r.stdout + r.stderr).strip()[-200:]}", flush=True)
    except Exception as e:
        print(f"set address failed: {e}", flush=True)
    return controller_addr() == mac


def apply_address():
    """Make the adapter address match the setting (earpiece's when the radio
    modem is set up, else the Pi's own). Called when Bluetooth turns on."""
    c = config()
    want = c['ear_mac'] if c else own_addr()
    if not want:
        return True
    cur = controller_addr()
    if cur is None or cur == want:
        return True
    if c:
        own_addr()          # remember the real one before it is replaced
    return _set_addr(want, c['ear_name'] if c else 'atlasmini')


def adopt(mac, name):
    """SET UP: Atlas becomes this earpiece for the fob, for good."""
    own_addr()
    _save({'ear_mac': mac.upper(), 'ear_name': name, 'set_t': time.time()})
    _state['fob'] = None
    return _set_addr(mac.upper(), name)


def remove():
    """Forget the radio modem: Atlas goes back to its own address."""
    own = own_addr()
    try:
        os.remove(CONF)
    except FileNotFoundError:
        pass
    open(CONF + '.removed', 'w').close()      # don't restore it from the boot copy
    try:
        subprocess.run(['sudo', '-n', 'rm', '-f', BOOT_COPY], capture_output=True, timeout=10)
    except Exception:
        pass
    _state['fob'] = None
    return _set_addr(own, 'atlasmini') if own else True


# ─── the fob ──────────────────────────────────────────────────────────────────

def _hf_macs():
    """Devices Atlas is the headset for (hfphf / hsphs PCMs) = the fob."""
    try:
        out = subprocess.run(['bluealsa-cli', '-q', 'list-pcms'], capture_output=True,
                             text=True, timeout=3).stdout
    except Exception:
        return []
    macs = []
    for path in out.split():
        m = re.match(r'/org/bluealsa/hci\d+/dev_([0-9A-F_]{17})/(hfphf|hsphs)/', path)
        if m:
            mac = m.group(1).replace('_', ':')
            if mac not in macs:
                macs.append(mac)
    return macs


_cls = {}


def _is_fob_dev(mac):
    """A phone also gets Atlas-as-headset links (GENERAL, Jase 2026-12-06):
    the fob says it is an audio device (class 0x24xxxx, 'YHD_BTA...'),
    a phone says phone (major class 0x02)."""
    if mac not in _cls:
        try:
            info = subprocess.run(['bluetoothctl', 'info', mac], capture_output=True,
                                  text=True, timeout=4).stdout
        except Exception:
            return False
        m = re.search(r'Class:\s*0x([0-9a-fA-F]+)', info)
        major = (int(m.group(1), 16) >> 8) & 0x1f if m else None
        name = (re.search(r'Name:\s*(.*)', info) or [None, ''])[1]
        if major is None and not name:
            return False             # not known yet: ask again next time
        _cls[mac] = major == 0x04 or name.upper().startswith('YHD_BTA')
    return _cls[mac]


def fob(max_age=1.0):
    """MAC of the connected fob, or None (only while the modem is set up)."""
    if time.monotonic() - _state['fob_t'] < max_age:
        return _state['fob']
    macs = [m for m in _hf_macs() if _is_fob_dev(m)] if configured() else []
    _state['fob'] = macs[0] if macs else None
    _state['fob_t'] = time.monotonic()
    if _state['fob']:
        c = config()
        if c is not None and c.get('fob_mac') != _state['fob']:
            c['fob_mac'] = _state['fob']           # for CONNECT / DISCONNECT
            _save(c)
    return _state['fob']


def fob_mac():
    """The fob's address once it has connected (also while disconnected)."""
    c = config() or {}
    return c.get('fob_mac')


def disconnect_fob():
    """DISCONNECT (Jase 2026-12-06): drop the fob and keep it out (blocked)
    until CONNECT; the fob keeps calling Atlas otherwise."""
    mac = fob(max_age=0) or fob_mac()
    if not mac:
        return False, "FOB NOT KNOWN YET"
    subprocess.run(['bluetoothctl', 'disconnect', mac], capture_output=True, timeout=15)
    subprocess.run(['bluetoothctl', 'block', mac], capture_output=True, timeout=10)
    _state['fob'] = None
    _state['fob_t'] = time.monotonic()
    return True, "FOB DISCONNECTED"


def blocked():
    mac = fob_mac()
    if not mac:
        return False
    try:
        return 'Blocked: yes' in subprocess.run(['bluetoothctl', 'info', mac], capture_output=True,
                                                text=True, timeout=5).stdout
    except Exception:
        return False


def connect_fob(wait_s=25):
    """CONNECT: let the fob in again and call it (it must be on)."""
    mac = fob_mac()
    if not mac:
        return False, "FOB NOT KNOWN YET"
    subprocess.run(['bluetoothctl', 'unblock', mac], capture_output=True, timeout=10)
    t0 = time.monotonic()
    while time.monotonic() - t0 < wait_s:
        if fob(max_age=0):
            return True, "FOB CONNECTED"
        subprocess.run(['bluetoothctl', '--timeout', '6', 'connect', mac], capture_output=True,
                       timeout=12)
        time.sleep(2)
    return False, "FOB DID NOT ANSWER - IS IT ON?"


def connected():
    return fob() is not None


def connected_cached():
    """For drawing: no subprocess (the receive thread keeps it current)."""
    return configured() and _state['fob'] is not None


def is_fob(mac):
    return mac is not None and mac == fob()


def device(mac=None):
    mac = mac or fob()
    return f'bluealsa:DEV={mac},PROFILE=sco' if mac else None


def _path(mac, kind):
    return f"/org/bluealsa/hci0/dev_{mac.replace(':', '_')}/hfphf/{kind}"


def link_rate(mac=None):
    mac = mac or fob()
    if not mac:
        return 8000
    try:
        out = subprocess.run(['bluealsa-cli', 'info', _path(mac, 'sink')], capture_output=True,
                             text=True, timeout=3).stdout
        r = int(re.search(r'Sampling:\s*(\d+)', out).group(1))
        return r if r > 0 else 8000
    except Exception:
        return 8000


def _at(cmd, until=('OK', 'ERROR'), timeout=4.0):
    """Send one AT command to the fob over the headset control link."""
    mac = fob(max_age=0)
    if not mac or not shutil.which('bluealsa-rfcomm'):
        return ''
    try:
        p = subprocess.Popen(['bluealsa-rfcomm', f"/org/bluealsa/hci0/dev_{mac.replace(':', '_')}"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, bufsize=1)
    except Exception:
        return ''
    out = []
    try:
        p.stdin.write(cmd + '\n')
        p.stdin.flush()
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            r, _, _ = select.select([p.stdout], [], [], 0.2)
            if r:
                line = p.stdout.readline()
                if not line:
                    break
                out.append(line.strip())
                if any(u in line for u in until):
                    break
            elif p.poll() is not None:
                break
    except Exception:
        pass
    finally:
        try:
            p.terminate()
            p.wait(timeout=1)
        except Exception:
            p.kill()
    return ' '.join(out)


def key():
    """PTT down: 'redial' -> the fob keys the radio and opens call audio."""
    r = _at('AT+BLDN', until=('+CIEV: 2,1', 'ERROR'))
    ok = '+CIEV: 2,1' in r or 'OK' in r
    _state['keyed'] = ok
    print(f"PTT ON ({r.strip() or 'no answer'})", flush=True)
    if ok:
        time.sleep(KEY_SETTLE_S)
    return ok


def unkey():
    r = _at('AT+CHUP')
    _state['keyed'] = False
    print(f"PTT OFF ({r.strip() or 'no answer'})", flush=True)


@contextmanager
def ptt():
    """Radio keyed for the duration (one transmitter at a time)."""
    with _tx_lock:
        try:
            yield key()
        finally:
            unkey()


def transmitting():
    return _state['keyed']


# ─── receive: one owner of the fob's call-audio capture ───────────────────────

class RadioStream:
    """What AudioInput reads while the radio modem is connected. Looks like
    sstv.audio_io.ArecordStream. Radio audio as it comes; silence (at the
    real pace) while the squelch is closed, so the decoders keep going."""

    channels = 1
    stall_s = None

    def __init__(self, rate):
        self.rate = rate
        self._buf = deque()
        self._n = 0
        self._cond = threading.Condition()
        self._open = True
        with _subs_lock:
            _subs.append(self)

    def _feed(self, data):
        with self._cond:
            if self._n > self.rate * 2 * 4:          # >4 s unread: drop the oldest
                while self._buf and self._n > self.rate * 2:
                    self._n -= len(self._buf.popleft())
            self._buf.append(data)
            self._n += len(data)
            self._cond.notify_all()

    def is_active(self):
        return self._open and fob() is not None

    def read(self, frames, exception_on_overflow=False):
        want = frames * 2
        out = bytearray()
        t0 = time.monotonic()
        quiet_at = t0 + frames / self.rate          # squelch closed: silence at the real pace
        deadline = quiet_at + RX_IDLE_S             # audio flowing but late: wait a bit more
        with self._cond:
            while len(out) < want and self._open:
                while self._buf and len(out) < want:
                    b = self._buf.popleft()
                    self._n -= len(b)
                    take = want - len(out)
                    out += b[:take]
                    if len(b) > take:
                        self._buf.appendleft(b[take:])
                        self._n += len(b) - take
                if len(out) >= want:
                    break
                now = time.monotonic()
                left = deadline - now
                if left <= 0 or (now >= quiet_at and not receiving()):
                    out += bytes(want - len(out))     # squelch closed: silence
                    break
                self._cond.wait(min(left, 0.1))
        return bytes(out)

    def stop_stream(self):
        self._open = False
        with self._cond:
            self._cond.notify_all()
        with _subs_lock:
            if self in _subs:
                _subs.remove(self)

    close = stop_stream


def open_stream():
    """A receive stream for an app, or None when no fob is connected."""
    if not connected():
        return None
    return RadioStream(_state['rate'])


def _card():
    if not shutil.which('arecord'):
        return None
    try:
        out = subprocess.run(['arecord', '-l'], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None
    for line in out.splitlines():
        m = re.match(r'card (\d+): (.*)', line)
        if m and CARD_MATCH.lower() in m.group(2).lower():
            return int(m.group(1))
    return None


class _Monitor:
    """Radio receive audio on the sound card speaker, only while it flows."""

    def __init__(self):
        self.proc = None
        self.last = 0.0
        self.gain = 4.0
        self.peak = 0
        self.dump = None

    def _highpass(self, x):
        """2nd-order high-pass (RBJ biquad) at MON_HIGHPASS_HZ, state kept
        across chunks: takes the HOLD LINE pilot out of the speaker."""
        import math
        if getattr(self, '_hp', None) is None:
            w = 2 * math.pi * MON_HIGHPASS_HZ / 8000.0
            al = math.sin(w) / (2 * 0.707)
            c = math.cos(w)
            a0 = 1 + al
            self._hp = ((1 + c) / 2 / a0, -(1 + c) / a0, (1 + c) / 2 / a0,
                        -2 * c / a0, (1 - al) / a0)
            self._hz = [0.0, 0.0, 0.0, 0.0]
        b0, b1, b2, a1, a2 = self._hp
        x1, x2, y1, y2 = self._hz
        y = [0.0] * len(x)
        for i, v in enumerate(x.tolist()):
            o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, v, y1, o
            y[i] = o
        self._hz = [x1, x2, y1, y2]
        import numpy as np
        return np.array(y)

    def _louder(self, data):
        try:
            import numpy as np
        except Exception:
            return data
        x = np.frombuffer(data[:len(data) // 2 * 2], dtype=np.int16).astype(np.float64)
        if not len(x):
            return b''
        x = self._highpass(x)
        pk = float(np.max(np.abs(x)))
        self.peak = max(self.peak, int(pk))
        if pk > 300:                       # speech, not just hiss: aim the gain
            want = min(MON_MAX_GAIN, MON_TARGET / pk)
            if want < self.gain:
                self.gain = want                       # loud: drop at once
            else:
                self.gain += (want - self.gain) * 0.05  # quiet: rise slowly
        y = x * self.gain
        y = np.tanh(y / 32767.0 * 1.2) * (32767.0 / np.tanh(1.2))    # soft limiter
        return y.astype(np.int16).tobytes()

    def write(self, data, rate):
        if not MONITOR or _state['keyed']:
            self.close()
            return
        self.last = time.monotonic()
        if self.proc is None or self.proc.poll() is not None:
            card = _card()
            if card is None:
                return
            try:
                self.proc = subprocess.Popen(
                    ['aplay', '-q', '-D', f'plughw:{card},0', '-f', 'S16_LE', '-r', str(rate),
                     '-c', '1', '-t', 'raw', '--buffer-time=300000'],
                    stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, preexec_fn=_die_with_parent)
                print(f"speaker on (card {card})", flush=True)
            except Exception as e:
                print(f"speaker failed: {e}", flush=True)
                self.proc = None
                return
        try:
            if self.dump is None:
                # the last reception, raw, for checking levels (/tmp, ~16 kB/s)
                try:
                    self.dump = open('/tmp/radio_last_rx.raw', 'wb')
                except Exception:
                    self.dump = False
            if self.dump:
                self.dump.write(data)
            self.proc.stdin.write(self._louder(data))
            self.proc.stdin.flush()
        except Exception:
            self.close()

    def tick(self):
        if self.proc is not None and time.monotonic() - self.last > MON_HANG_S:
            self.close()

    def close(self):
        p, self.proc = self.proc, None
        if p is not None:
            print(f"speaker off (radio peak {self.peak}, gain x{self.gain:.1f})", flush=True)
            self.peak = 0
            if self.dump:
                try:
                    self.dump.close()
                except Exception:
                    pass
            self.dump = None
            try:
                p.stdin.close()
            except Exception:
                pass
            # SIGKILL: aplay ignored SIGTERM, kept the sound card and every
            # later speaker-on failed = no radio audio (2026-12-06 13:39)
            try:
                p.kill()
                p.wait(timeout=1)
            except Exception:
                pass


def _rx_loop():
    mon = _Monitor()
    while True:
        mac = fob(max_age=0) if configured() else None
        if not mac:
            mon.close()
            time.sleep(2)
            continue
        rate = link_rate(mac)
        _state['rate'] = rate
        print(f"fob {mac} connected, listening at {rate} Hz", flush=True)
        try:
            proc = subprocess.Popen(['arecord', '-q', '-D', device(mac), '-f', 'S16_LE',
                                     '-r', str(rate), '-c', '1', '-t', 'raw'],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                    preexec_fn=_die_with_parent)
        except Exception as e:
            print(f"arecord failed: {e}", flush=True)
            time.sleep(3)
            continue
        time.sleep(0.3)
        if proc.poll() is not None:
            # the fob's capture is busy: a leftover arecord from an earlier run
            print("fob capture busy, clearing a leftover recorder", flush=True)
            subprocess.run(['pkill', '-f', f'arecord -q -D {device(mac)}'], capture_output=True)
            time.sleep(2)
            continue
        fd = proc.stdout.fileno()
        chunk = rate // 50 * 2            # 20 ms
        last_check = time.monotonic()
        while True:
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                data = os.read(fd, chunk * 4)
                if not data:
                    break
                _state['rx_t'] = time.monotonic()
                with _subs_lock:
                    subs = list(_subs)
                for s in subs:
                    s._feed(data)
                mon.write(data, rate)
            else:
                mon.tick()
            if time.monotonic() - last_check > 2:
                last_check = time.monotonic()
                if fob(max_age=0) != mac or proc.poll() is not None:
                    break
        try:
            proc.kill()
        except Exception:
            pass
        mon.close()
        print(f"fob {mac} gone", flush=True)
        time.sleep(1)


def receiving():
    """Radio audio is coming in right now (squelch open)."""
    return time.monotonic() - _state['rx_t'] < RX_IDLE_S * 2


# ─── PTT button: walkie-talkie with the sound card mic ───────────────────────

class Pilot:
    """The HOLD LINE tone, phase-continuous across chunks."""

    def __init__(self, rate):
        self.rate = rate
        self.n = 0
        self.amp = 10 ** (PILOT_DB / 20.0) * 32767.0 if PILOT_ON else 0.0

    def chunk(self, frames):
        import numpy as np
        t = (np.arange(frames) + self.n) / float(self.rate)
        self.n += frames
        return self.amp * np.sin(2 * np.pi * PILOT_HZ * t)

    def add(self, data):
        """Mix the pilot into S16 mono bytes."""
        import numpy as np
        x = np.frombuffer(data[:len(data) // 2 * 2], dtype=np.int16).astype(np.float64)
        y = np.clip(x + self.chunk(len(x)), -32768, 32767)
        return y.astype(np.int16).tobytes()


def _walkie_tx():
    """PTT button held: radio keyed, sound card mic + pilot into the fob."""
    card = _card()
    mac = fob(max_age=0)
    if mac is None:
        return
    rate = link_rate(mac)
    with _tx_lock:
        if not key():
            unkey()
            return
        _state['walkie'] = True
        out = mic = None
        try:
            out = subprocess.Popen(['aplay', '-q', '-D', device(mac), '-f', 'S16_LE', '-r', str(rate),
                                    '-c', '1', '-t', 'raw'], stdin=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, preexec_fn=_die_with_parent)
            if card is not None:
                mic = subprocess.Popen(['arecord', '-q', '-D', f'plughw:{card},0', '-f', 'S16_LE',
                                        '-r', str(rate), '-c', '1', '-t', 'raw'],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       bufsize=0, preexec_fn=_die_with_parent)
            pilot = Pilot(rate)
            frames = rate // 50                        # 20 ms pieces
            out.stdin.write(pilot.add(bytes(frames * 2 * 5)))   # pilot at once (100 ms)
            t_next = time.monotonic()
            while _ptt_down():
                data = b''
                if mic is not None and mic.poll() is None:
                    r, _, _ = select.select([mic.stdout], [], [], 0.05)
                    if r:
                        data = os.read(mic.stdout.fileno(), frames * 2 * 4)
                if not data:
                    # no mic (or not yet): pilot alone, at the real pace
                    if time.monotonic() < t_next:
                        time.sleep(0.005)
                        continue
                    data = bytes(frames * 2)
                    t_next = time.monotonic() + frames / float(rate)
                out.stdin.write(pilot.add(data))
                out.stdin.flush()
        except Exception as e:
            print(f"walkie TX: {e}", flush=True)
        finally:
            for p in (mic, out):
                if p is not None:
                    try:
                        if p is out:
                            p.stdin.close()
                        p.kill()
                        p.wait(timeout=1)
                    except Exception:
                        pass
            _state['walkie'] = False
            unkey()


_gpio = {'ok': False}


def _ptt_down():
    try:
        import RPi.GPIO as GPIO
        return GPIO.input(PTT_PIN) == 0
    except Exception:
        return False


# PTT button as the camera shutter (Jase 2026-12-24). A program claims the
# button while its camera screen is open; a press then belongs to the shutter
# from first contact until it is let go, even if the screen closes meanwhile,
# so holding the button down can't end up keying the radio.
PRESS_S = 0.06          # button down this long = a press (debounce)
RELEASE_S = 0.15        # after a photo: up this long = let go (contact bounce)
_shutter = None


def claim_shutter(callback):
    """callback() is called (button thread) for each press instead of PTT;
    None gives the button back to the radio."""
    global _shutter
    _shutter = callback


def _button_loop():
    try:
        import RPi.GPIO as GPIO
        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(PTT_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        print(f"PTT button on GPIO{PTT_PIN} (pin 22) + GND", flush=True)
    except Exception as e:
        print(f"no PTT button ({e})", flush=True)
        return
    down_t = None
    shutter = None          # this press is the shutter's
    while True:
        time.sleep(0.03)
        if _ptt_down():
            down_t = down_t or time.monotonic()
            shutter = shutter or _shutter
            if time.monotonic() - down_t < PRESS_S:                 # debounce
                continue
            if shutter is not None:
                print("PTT button: shutter", flush=True)
                try:
                    shutter()
                except Exception as e:
                    print(f"shutter: {e}", flush=True)
                _wait_release()
                down_t = shutter = None
            elif connected():
                print("PTT button down", flush=True)
                _walkie_tx()
                print("PTT button up", flush=True)
                down_t = None
        else:
            down_t = shutter = None


def _wait_release():
    """Until the button has been up for RELEASE_S without a break."""
    up_t = None
    while up_t is None or time.monotonic() - up_t < RELEASE_S:
        time.sleep(0.03)
        up_t = None if _ptt_down() else (up_t or time.monotonic())


_button_started = threading.Lock()


def start_button():
    """PTT button watcher (once per run). On its own, so the button also
    works as the shutter with BLUETOOTH off or no radio modem set up."""
    if _button_started.acquire(blocking=False):
        threading.Thread(target=_button_loop, daemon=True, name='radio-ptt').start()


def start():
    """Start the receive owner + PTT button watcher (once per run)."""
    if _state['started']:
        return
    _state['started'] = True
    threading.Thread(target=_rx_loop, daemon=True, name='radio-rx').start()
    start_button()


# ─── SET UP: find the earpiece ────────────────────────────────────────────────

def earpieces(devs):
    """Headset-type devices from bt_audio.devices()-style info, for SET UP."""
    res = []
    for d in devs:
        try:
            info = subprocess.run(['bluetoothctl', 'info', d['mac']], capture_output=True,
                                  text=True, timeout=4).stdout
        except Exception:
            continue
        cls = re.search(r'Class:\s*0x([0-9a-fA-F]+)', info)
        c = int(cls.group(1), 16) if cls else 0
        headset = ((c >> 8) & 0x1f) == 0x04 and ((c >> 2) & 0x3f) in (1, 2)
        if (headset or 'audio-headset' in info) and 'Handsfree Audio Gateway' not in info \
                and not d.get('paired'):
            res.append(d)
    res.sort(key=lambda d: (not d['name'].upper().startswith('KST'), d['name']))
    return res


def test_beep(seconds=2.0, freq=1000.0):
    """Settings > RADIO MODEM > TEST BEEP: key up, a short tone, un-key."""
    mac = fob(max_age=0)
    if not mac:
        return False, "FOB NOT CONNECTED"
    import math
    import struct
    rate = link_rate(mac)
    n = int(rate * seconds)
    tone = b''.join(struct.pack('<h', int(9000 * math.sin(2 * math.pi * freq * i / rate)))
                    for i in range(n))
    with ptt() as keyed:
        if not keyed:
            return False, "FOB DID NOT KEY UP"
        try:
            subprocess.run(['aplay', '-q', '-D', device(mac), '-f', 'S16_LE', '-r', str(rate),
                            '-c', '1', '-t', 'raw'], input=Pilot(rate).add(bytes(int(rate * 0.3) * 2) + tone),
                           timeout=seconds + 10)
        except Exception as e:
            return False, f"BEEP FAILED: {e}"[:30]
    return True, "BEEP SENT"
