"""
SPEECH-TO-TEXT for the LoRa chat and Teletype (Jase, 2026-12-07).

  * The recognizer (sherpa-onnx, ~127 MB) runs in its own process,
    common/speech_helper.py, so a memory problem can never freeze or kill
    Atlas. It is started when the LoRa chat or Teletype opens (acquire) and
    stopped when you leave them (release); loading takes ~12 s.
  * Dictation records 16 kHz mono from the same input Atlas uses for sound:
    a Bluetooth device that sends audio, else the USB sound card's mic
    (while Bluetooth audio is connected the card is ignored, like SSTV;
    with the RADIO MODEM fob connected the card mic is used, like the
    walkie-talkie PTT). Max 10 s per clip.
  * No helper / no model / no mic -> a short message, never a crash.

Nothing here imports sherpa-onnx; Atlas only talks to the helper over pipes.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import numpy as np

RATE = 16000
MAX_S = 10.0             # auto-stop
MESSAGE_S = 1.6          # NO SPEECH / NO MIC shown this long
_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'speech_helper.py')
CARD_MATCH = 'USB'       # same sound card as SSTV (sstv/config.py AUDIO_DEVICE_MATCH)


def _log(msg):
    print(f"[SPEECH] {msg}", flush=True)


def _die_with_parent():
    """preexec_fn: the child is killed when Atlas exits."""
    try:
        import ctypes
        import signal
        ctypes.CDLL('libc.so.6', use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG
    except Exception:
        pass


# ═══ helper process ══════════════════════════════════════════════════════════

class _Helper:
    def __init__(self):
        self.lock = threading.Lock()
        self.users = set()
        self.proc = None
        self.ready = False
        self.failed = None          # reason the helper could not load (fatal)
        self.next_id = 1
        self.pending = {}           # id -> callback(text or None)
        self.queue = []             # (id, path) waiting for the model to load

    # --- start / stop ---------------------------------------------------------
    def acquire(self, who):
        with self.lock:
            self.users.add(who)
            self._start_locked()

    def release(self, who):
        with self.lock:
            self.users.discard(who)
            if not self.users:
                self._stop_locked()

    def _start_locked(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        self.ready = False
        self.failed = None
        if not os.path.exists(_HELPER):
            self.failed = 'no helper'
            return
        try:
            self.proc = subprocess.Popen(
                [sys.executable, '-u', _HELPER],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1, cwd=os.path.expanduser('~'),
                preexec_fn=_die_with_parent)
        except Exception as e:
            self.proc = None
            self.failed = str(e)
            _log(f"helper did not start: {e}")
            return
        _log(f"helper starting (pid {self.proc.pid})")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _stop_locked(self):
        p, self.proc = self.proc, None
        self.ready = False
        self._fail_all_locked()
        if p is not None and p.poll() is None:
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.terminate()
                p.wait(timeout=1.0)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            _log("helper stopped")

    def _fail_all_locked(self):
        cbs = list(self.pending.values())
        for _, path in self.queue:
            try:
                os.remove(path)
            except OSError:
                pass
        self.pending, self.queue = {}, []
        for cb in cbs:
            try:
                cb(None)
            except Exception:
                pass

    # --- talking to it ------------------------------------------------------------
    def _reader(self, proc):
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                _log(line.rstrip()[:200])
                continue
            with self.lock:
                if proc is not self.proc:
                    return
                if msg.get('ready'):
                    self.ready = True
                    _log(f"model loaded in {msg.get('load_s')} s")
                    for rid, path in self.queue:
                        self._send_locked(rid, path)
                    self.queue = []
                    continue
                if 'fatal' in msg:
                    self.failed = msg['fatal']
                    _log(f"helper can't run: {self.failed}")
                    continue
                cb = self.pending.pop(msg.get('id'), None)
            if 'error' in msg:
                _log(f"decode error: {msg['error']}")
            else:
                _log(f"{msg.get('audio_s')} s decoded in {msg.get('decode_s')} s: {msg.get('text')!r}")
            if cb is not None:
                try:
                    cb(msg.get('text') if 'error' not in msg else None)
                except Exception:
                    pass
        # helper ended (closed, failed to load, or killed for memory)
        with self.lock:
            if proc is self.proc:
                code = proc.wait()
                if self.failed is None and code not in (0, None):
                    self.failed = f'helper exited ({code})'
                _log(f"helper ended: {self.failed or 'ok'}")
                self.proc = None
                self.ready = False
                self._fail_all_locked()

    def _send_locked(self, rid, path):
        try:
            self.proc.stdin.write(f"{rid} {path}\n")
            self.proc.stdin.flush()
        except Exception as e:
            _log(f"send failed: {e}")
            cb = self.pending.pop(rid, None)
            if cb is not None:
                threading.Thread(target=cb, args=(None,), daemon=True).start()

    def transcribe(self, pcm, callback):
        """pcm: int16 16 kHz mono. callback(text or None) from a thread."""
        with self.lock:
            if self.failed and (self.proc is None or self.proc.poll() is not None):
                # it could not load before: try once more (a killed helper
                # comes back on the next use)
                self.failed = None
            self._start_locked()
            if self.proc is None:
                rid = None
            else:
                rid = self.next_id
                self.next_id += 1
                path = f"/tmp/atlas_speech_{os.getpid()}_{rid}.raw"
                try:
                    with open(path, 'wb') as f:
                        f.write(pcm.astype(np.int16).tobytes())
                except OSError as e:
                    _log(f"clip not written: {e}")
                    rid = None
        if rid is None:
            callback(None)
            return
        with self.lock:
            self.pending[rid] = callback
            if self.ready:
                self._send_locked(rid, path)
            else:
                self.queue.append((rid, path))

    def state(self):
        """'ready', 'loading' or 'off' (not running / failed)."""
        p = self.proc
        if p is None or p.poll() is not None:
            return 'off'
        if self.failed:
            return 'off'
        return 'ready' if self.ready else 'loading'


_helper = _Helper()


def acquire(who):
    """A program that offers MIC / TALK opened: start loading the model."""
    try:
        _helper.acquire(who)
    except Exception as e:
        _log(f"acquire failed: {e}")


def release(who):
    """That program closed: stop the helper when nobody needs it (frees ~127 MB)."""
    try:
        _helper.release(who)
    except Exception as e:
        _log(f"release failed: {e}")


def helper_state():
    return _helper.state()


# ═══ microphone ══════════════════════════════════════════════════════════════

def _find_card():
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


def mic_source():
    """(alsa device, rate, channels, name) of the input to record, or None."""
    try:
        from atlas_mini.common import radio_modem
        fob = radio_modem.connected()
    except Exception:
        fob = False
    bt = None
    if not fob:
        try:
            from atlas_mini.common import bt_audio
            p = bt_audio.pcms()
            if p.get('capture'):
                rate, ch = bt_audio.pcm_params('capture') or (44100, 2)
                return p['capture'], rate, ch, 'BT'
            bt = bool(p.get('playback'))
        except Exception:
            bt = None
    if bt:
        return None          # Bluetooth audio connected: the card is ignored
    card = _find_card()
    if card is None:
        return None
    return f'plughw:{card},0', RATE, 1, 'CARD'


class Dictation:
    """One press-to-talk at a time. Drive it from the program's loop:
    start() / stop() / cancel(), then poll() every frame; poll() returns the
    text once when it is ready. label() is what to show in the ring centre."""

    def __init__(self):
        self.state = None           # None / 'listening' / 'decoding' / 'message'
        self.message = ''
        self._until = 0.0
        self._proc = None
        self._chunks = []
        self._t0 = 0.0
        self._got_audio = False
        self._result = None
        self._done = None           # text arrived from the helper
        self._gen = 0
        self._after = None
        self.level = 0.0

    # --- control ------------------------------------------------------------------
    def busy(self):
        return self.state in ('listening', 'decoding')

    def start(self, before=None, after=None):
        """Start listening. before/after: called around the recording (Teletype
        frees the sound card it is listening on)."""
        if self.busy():
            return False
        self._gen += 1
        self._chunks = []
        self._got_audio = False
        self._result = None
        self.level = 0.0
        if before is not None:
            try:
                before()
            except Exception as e:
                _log(f"before-hook failed: {e}")
        self._after = after
        src = mic_source()
        if src is None:
            self._end_audio()
            self._show("NO MIC")
            _log("no microphone input")
            return False
        dev, rate, ch, name = src
        try:
            self._proc = subprocess.Popen(
                ['arecord', '-q', '-D', dev, '-f', 'S16_LE', '-r', str(rate),
                 '-c', str(ch), '-t', 'raw'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                preexec_fn=_die_with_parent)
        except Exception as e:
            self._proc = None
            self._end_audio()
            self._show("NO MIC")
            _log(f"arecord failed: {e}")
            return False
        _log(f"listening on {name} {dev} {rate} Hz x{ch}")
        self.state = 'listening'
        self._t0 = time.monotonic()
        threading.Thread(target=self._record, args=(self._proc, rate, ch, self._gen),
                         daemon=True).start()
        return True

    def _record(self, proc, rate, ch, gen):
        block = int(rate * 0.05) * ch * 2
        while True:
            try:
                data = proc.stdout.read(block)
            except Exception:
                data = b''
            if not data or gen != self._gen:
                break
            x = np.frombuffer(data[:len(data) // (2 * ch) * 2 * ch], dtype=np.int16)
            if ch > 1:
                x = x[::ch]
            if rate != RATE and len(x):
                n = int(round(len(x) * RATE / rate))
                x = np.interp(np.arange(n) * rate / RATE, np.arange(len(x)),
                              x.astype(np.float32)).astype(np.int16)
            if len(x):
                self._chunks.append(x)
                self._got_audio = True
                self.level = min(1.0, float(np.max(np.abs(x.astype(np.int32)))) / 20000.0)

    def _kill_rec(self):
        p, self._proc = self._proc, None
        if p is not None:
            try:
                p.kill()
                p.wait(timeout=1.0)
            except Exception:
                pass

    def _end_audio(self):
        """Recording over: give the sound card back (Teletype listens again)."""
        after, self._after = self._after, None
        if after is not None:
            try:
                after()
            except Exception as e:
                _log(f"after-hook failed: {e}")

    def stop(self):
        """Stop listening and decode what was said."""
        if self.state != 'listening':
            return
        self._kill_rec()
        self._end_audio()
        pcm = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.int16)
        self._chunks = []
        if len(pcm) < int(0.2 * RATE):
            self._show("NO SPEECH")
            return
        self.state = 'decoding'
        gen = self._gen

        def done(text):
            if gen == self._gen:
                self._done = text is not None
                self._result = '' if text is None else text
        _helper.transcribe(pcm, done)

    def cancel(self):
        """Back: drop the recording / result."""
        self._gen += 1
        if self.state == 'listening':
            self._kill_rec()
            self._end_audio()
        self._chunks = []
        self.state = None
        self._result = None

    def _show(self, text):
        self.state = 'message'
        self.message = text
        self._until = time.monotonic() + MESSAGE_S

    # --- each frame ---------------------------------------------------------------
    def remaining(self):
        if self.state != 'listening':
            return 0.0
        return max(0.0, MAX_S - (time.monotonic() - self._t0))

    def poll(self):
        """Returns the recognised text once (str), else None."""
        if self.state == 'listening':
            if self.remaining() <= 0:
                self.stop()                    # auto-stop at 10 s
            elif self._proc is not None and self._proc.poll() is not None:
                _log("microphone stopped")
                self.stop()                    # input went away
        elif self.state == 'decoding' and self._result is not None:
            text, self._result = self._result, None
            if not self._done or not text.strip():
                self._show("NO SPEECH")
                return None
            self.state = None
            return text.strip()
        elif self.state == 'message' and time.monotonic() > self._until:
            self.state = None
        return None

    def label(self):
        """(big text, small text) for the ring centre, or None when idle."""
        if self.state == 'listening':
            if not self._got_audio:
                return "MIC ON", "WAIT..."
            return "LISTENING", f"{int(self.remaining() + 0.99)} S  -  MIC = STOP"
        if self.state == 'decoding':
            if _helper.state() == 'loading':
                return "LOADING", "SPEECH STARTING UP"
            return "DECODING", ""
        if self.state == 'message':
            return self.message, ""
        return None
