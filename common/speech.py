"""
SPEECH-TO-TEXT for the LoRa chat and Teletype (Jase, 2026-12-07).

  * The recognizer (sherpa-onnx, ~105 MB) runs in its own process,
    common/speech_helper.py ("atlas_speech"), so a memory problem can only
    ever take the helper down, never freeze or kill Atlas.
  * MEMORY SAFETY (after the 2026-12-07 freeze: the helper loaded when
    Teletype opened and the Pi thrashed in swap):
      - the helper is started only when MIC / TALK is pressed, and only if
        MemAvailable >= START_MIN_MB (else NO SPEECH);
      - it is killed at once if MemAvailable falls under FLOOR_MB: by its
        own guard thread (every 0.1 s), by a watchdog thread here, and by
        earlyoom as a last resort (pi_setup/install_speech.sh);
      - it is unloaded IDLE_S after its last use and when the program closes.
  * Nothing here blocks the screen: starting the helper, opening the mic,
    stopping processes all happen in threads; failures show NO SPEECH /
    NO MIC and Atlas carries on.
  * active() is True while listening / loading / decoding: the CRT effects
    and MALFUNCTION faults pause meanwhile (Jase's idea) to give the helper
    the CPU.
  * Dictation records 16 kHz mono from the same input Atlas uses for sound:
    a Bluetooth device that sends audio, else the USB sound card's mic
    (while Bluetooth audio is connected the card is ignored, like SSTV;
    with the RADIO MODEM fob connected the card mic is used, like the
    walkie-talkie PTT). Max 10 s per clip.

Nothing here imports sherpa-onnx; Atlas only talks to the helper over pipes.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import weakref

import numpy as np

RATE = 16000
MAX_S = 10.0             # auto-stop
MESSAGE_S = 1.6          # NO SPEECH / NO MIC shown this long
START_MIN_MB = 60        # don't start the helper with less MemAvailable than this
                         # (zram swap takes the slack: in Teletype + RX it starts at
                         # ~80 MB and bottoms out ~50 MB without thrashing, 2026-12-07)
FLOOR_MB = 30            # emergency: kill the helper under this (never reached in tests)
IDLE_S = 60.0            # unload the helper this long after its last use
DECODE_TIMEOUT_S = 40.0  # a clip not back by then counts as failed (helper killed)
_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'speech_helper.py')
CARD_MATCH = 'USB'       # same sound card as SSTV (sstv/config.py AUDIO_DEVICE_MATCH)


def _log(msg):
    print(time.strftime("%H:%M:%S ") + f"[SPEECH] {msg}", flush=True)


def _die_with_parent():
    """preexec_fn: the child is killed when Atlas exits."""
    try:
        import ctypes
        ctypes.CDLL('libc.so.6', use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG
    except Exception:
        pass


def mem_available_mb():
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


# ═══ helper process ══════════════════════════════════════════════════════════

class _Helper:
    def __init__(self):
        self.lock = threading.Lock()
        self.users = set()
        self.proc = None
        self.ready = False
        self.failed = None          # why the last helper could not run
        self.next_id = 1
        self.pending = {}           # id -> (callback, deadline)
        self.queue = []             # (id, path) waiting for the model to load
        self.last_use = 0.0
        self.starting = False
        self.kills = 0

    # --- users ----------------------------------------------------------------
    def acquire(self, who):
        """A program offering MIC / TALK opened. Does NOT load the model
        (memory): that happens on the first press."""
        with self.lock:
            self.users.add(who)

    def release(self, who):
        with self.lock:
            self.users.discard(who)
            if not self.users:
                self._stop_locked("program closed")

    # --- start / stop -------------------------------------------------------------
    def _alive(self):
        p = self.proc
        return p is not None and p.poll() is None

    def _start_locked(self):
        """Start the helper in a thread (fork can take a moment)."""
        if self._alive() or self.starting:
            return True
        avail = mem_available_mb()
        if avail is not None and avail < START_MIN_MB:
            self.failed = f'low memory ({avail} MB free)'
            _log(f"not starting: {self.failed}")
            return False
        if not os.path.exists(_HELPER):
            self.failed = 'no helper'
            return False
        self.ready = False
        self.failed = None
        self.starting = True
        threading.Thread(target=self._spawn, daemon=True).start()
        return True

    def _spawn(self):
        try:
            proc = subprocess.Popen(
                [sys.executable, '-u', _HELPER, '--floor', str(FLOOR_MB)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1, cwd=os.path.expanduser('~'))
            # no PDEATHSIG here: it fires when the THREAD that started the
            # child ends (this one, at once). The helper leaves by itself
            # when Atlas goes: its stdin closes.
        except Exception as e:
            with self.lock:
                self.starting = False
                self.failed = str(e)
                self._fail_all_locked()
            _log(f"helper did not start: {e}")
            return
        with self.lock:
            self.starting = False
            self.proc = proc
            self.last_use = time.monotonic()
            if not self.users and not self.pending and not self.queue:
                self._stop_locked("program closed")
                return
        _log(f"helper starting (pid {proc.pid}, {mem_available_mb()} MB free)")
        threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
        threading.Thread(target=self._watchdog, args=(proc,), daemon=True).start()

    def _stop_locked(self, why):
        p, self.proc = self.proc, None
        self.ready = False
        self._fail_all_locked()
        if p is not None and p.poll() is None:
            _log(f"helper stopped ({why})")

            def end():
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
            threading.Thread(target=end, daemon=True).start()

    def _fail_all_locked(self):
        cbs = [cb for cb, _ in self.pending.values()]
        for _, path in self.queue:
            try:
                os.remove(path)
            except OSError:
                pass
        self.pending, self.queue = {}, []
        for cb in cbs:
            threading.Thread(target=cb, args=(None,), daemon=True).start()

    def _watchdog(self, proc):
        """Kill the helper before memory runs out; unload it when idle;
        give up on a clip that never comes back."""
        while proc.poll() is None:
            avail = mem_available_mb()
            now = time.monotonic()
            with self.lock:
                if proc is not self.proc:
                    return
                if avail is not None and avail < FLOOR_MB:
                    self.kills += 1
                    self.failed = f'low memory ({avail} MB free)'
                    _log(f"KILLED helper: only {avail} MB free")
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    self.proc = None
                    self.ready = False
                    self._fail_all_locked()
                    return
                late = [rid for rid, (_, dl) in self.pending.items() if now > dl]
                if late:
                    self.failed = 'timeout'
                    _log("decode timed out, helper stopped")
                    self._stop_locked("timeout")
                    return
                if (not self.pending and not self.queue and self.ready
                        and now - self.last_use > IDLE_S):
                    self._stop_locked(f"idle {IDLE_S:.0f} s, memory freed")
                    return
            time.sleep(0.2)

    # --- talking to it ------------------------------------------------------------
    def _reader(self, proc):
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                _log(line.rstrip()[:200])
                continue
            cb = None
            with self.lock:
                if proc is not self.proc:
                    break
                if msg.get('ready'):
                    self.ready = True
                    _log(f"model loaded in {msg.get('load_s')} s, {mem_available_mb()} MB free")
                    for rid, path in self.queue:
                        self._send_locked(rid, path)
                    self.queue = []
                    continue
                if 'fatal' in msg:
                    self.failed = msg['fatal']
                    _log(f"helper can't run: {self.failed}")
                    continue
                entry = self.pending.pop(msg.get('id'), None)
                cb = entry[0] if entry else None
                self.last_use = time.monotonic()
            if 'error' in msg:
                _log(f"decode error: {msg['error']}")
            else:
                _log(f"{msg.get('audio_s')} s decoded in {msg.get('decode_s')} s: {msg.get('text')!r}")
            if cb is not None:
                try:
                    cb(msg.get('text') if 'error' not in msg else None)
                except Exception:
                    pass
        # helper ended (closed, failed to load, guard exit, or killed)
        code = proc.wait()
        with self.lock:
            if proc is self.proc:
                if self.failed is None and code not in (0, None):
                    self.failed = 'low memory' if code == 3 else f'helper exited ({code})'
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
            entry = self.pending.pop(rid, None)
            if entry is not None:
                threading.Thread(target=entry[0], args=(None,), daemon=True).start()

    def warm(self):
        """MIC / TALK pressed: start loading now, while the user speaks."""
        with self.lock:
            self.last_use = time.monotonic()
            self._start_locked()

    def transcribe(self, pcm, callback):
        """pcm: int16 16 kHz mono. callback(text or None) from a thread."""
        with self.lock:
            self.last_use = time.monotonic()
            ok = self._alive() or self.starting or self._start_locked()
            rid = None
            if ok:
                rid = self.next_id
                self.next_id += 1
                path = f"/tmp/atlas_speech_{os.getpid()}_{rid}.raw"
                try:
                    with open(path, 'wb') as f:
                        f.write(pcm.astype(np.int16).tobytes())
                except OSError as e:
                    _log(f"clip not written: {e}")
                    rid = None
            if rid is not None:
                self.pending[rid] = (callback, time.monotonic() + DECODE_TIMEOUT_S)
                if self.ready and self._alive():
                    self._send_locked(rid, path)
                else:
                    self.queue.append((rid, path))
        if rid is None:
            threading.Thread(target=callback, args=(None,), daemon=True).start()

    def state(self):
        """'ready', 'loading' or 'off'."""
        if self.starting:
            return 'loading'
        if not self._alive():
            return 'off'
        return 'ready' if self.ready else 'loading'


_helper = _Helper()
_dictations = weakref.WeakSet()


def acquire(who):
    try:
        _helper.acquire(who)
    except Exception as e:
        _log(f"acquire failed: {e}")


def release(who):
    """That program closed: stop recording and the helper (frees its memory)."""
    try:
        for d in list(_dictations):
            d.cancel()
        _helper.release(who)
    except Exception as e:
        _log(f"release failed: {e}")


def helper_state():
    return _helper.state()


def active():
    """Listening / loading / decoding right now (SPFX pause meanwhile)."""
    try:
        return any(d.busy() for d in list(_dictations))
    except Exception:
        return False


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


def _kill_quietly(p):
    if p is None:
        return

    def end():
        try:
            p.kill()
            p.wait(timeout=2.0)
        except Exception:
            pass
    threading.Thread(target=end, daemon=True).start()


class Dictation:
    """One press-to-talk at a time. Drive it from the program's loop:
    start() / stop() / cancel(), then poll() every frame; poll() returns the
    text once when it is ready. label() is what to show. Every call returns
    at once (the work happens in threads)."""

    def __init__(self):
        self.state = None           # None / 'listening' / 'decoding' / 'message'
        self.message = ''
        self._until = 0.0
        self._proc = None
        self._chunks = []
        self._t0 = 0.0
        self._got_audio = False
        self._result = None
        self._done = None
        self._gen = 0
        self._after = None
        self._mic_failed = False
        self.level = 0.0
        _dictations.add(self)

    # --- control ------------------------------------------------------------------
    def busy(self):
        return self.state in ('listening', 'decoding')

    def start(self, before=None, after=None):
        """Start listening. before/after: called (in a thread) around it;
        after runs when the whole thing is over (decoded / failed /
        cancelled). Teletype pauses its RX with them."""
        if self.busy():
            return False
        self._gen += 1
        gen = self._gen
        self._chunks = []
        self._got_audio = False
        self._mic_failed = False
        self._result = None
        self.level = 0.0
        self._after = after
        self.state = 'listening'
        self._t0 = time.monotonic()
        threading.Thread(target=self._open_and_record, args=(gen, before), daemon=True).start()
        return True

    def _open_and_record(self, gen, before):
        if before is not None:
            try:
                before()
            except Exception as e:
                _log(f"before-hook failed: {e}")
        src = mic_source()
        if gen != self._gen:
            return
        if src is None:
            _log("no microphone input")
            self._mic_failed = True
            return
        dev, rate, ch, name = src
        try:
            proc = subprocess.Popen(
                ['arecord', '-q', '-D', dev, '-f', 'S16_LE', '-r', str(rate),
                 '-c', str(ch), '-t', 'raw'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                preexec_fn=_die_with_parent)
        except Exception as e:
            _log(f"arecord failed: {e}")
            self._mic_failed = True
            return
        if gen != self._gen:
            _kill_quietly(proc)
            return
        self._proc = proc
        _helper.warm()         # mic is open: the model loads while you speak
        _log(f"listening on {name} {dev} {rate} Hz x{ch}, {mem_available_mb()} MB free")
        self._t0 = time.monotonic()        # the 10 s start when the mic is open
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
        if gen == self._gen and self.state == 'listening' and proc.poll() is not None:
            self._mic_failed = not self._got_audio

    def _end_audio(self):
        """All over: run the after-hook (in a thread)."""
        after, self._after = self._after, None
        if after is not None:
            def run():
                try:
                    after()
                except Exception as e:
                    _log(f"after-hook failed: {e}")
            threading.Thread(target=run, daemon=True).start()

    def stop(self):
        """Stop listening and decode what was said."""
        if self.state != 'listening':
            return
        p, self._proc = self._proc, None
        _kill_quietly(p)
        pcm = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.int16)
        self._chunks = []
        if not self._got_audio:
            self._gen += 1
            self._end_audio()
            self._show("NO MIC")
            return
        if len(pcm) < int(0.2 * RATE):
            self._end_audio()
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
        was = self.state
        self._gen += 1
        p, self._proc = self._proc, None
        _kill_quietly(p)
        self._chunks = []
        self.state = None
        self._result = None
        if was in ('listening', 'decoding'):
            self._end_audio()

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
            if self._mic_failed:
                self._gen += 1
                p, self._proc = self._proc, None
                _kill_quietly(p)
                self._end_audio()
                self._show("NO MIC")
            elif self.remaining() <= 0:
                self.stop()                    # auto-stop at 10 s
        elif self.state == 'decoding' and self._result is not None:
            text, self._result = self._result, None
            self._end_audio()
            if not self._done or not text.strip():
                low = not self._done and str(_helper.failed or '').startswith('low memory')
                self._show("LOW MEMORY" if low else "NO SPEECH")
                return None
            self.state = None
            return text.strip()
        elif self.state == 'message' and time.monotonic() > self._until:
            self.state = None
        return None

    def label(self):
        """(big text, small text) for the screen, or None when idle."""
        if self.state == 'listening':
            if not self._got_audio:
                return "MIC ON", "WAIT..."
            return "LISTENING", f"{int(self.remaining() + 0.99)} S  -  PRESS = STOP"
        if self.state == 'decoding':
            if _helper.state() == 'loading':
                return "LOADING", "SPEECH STARTING UP"
            return "DECODING", ""
        if self.state == 'message':
            return self.message, ""
        return None
