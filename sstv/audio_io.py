"""
Audio I/O for SSTV Transceiver on Raspberry Pi
Uses PyAudio for microphone input and speaker output.
"""

import numpy as np
import threading
import queue
import wave
import time
import os

try:
    import pygame
except ImportError:
    pass

try:
    import pyaudio
    HAS_PYAUDIO = True
except ImportError:
    HAS_PYAUDIO = False

try:  # Bluetooth audio (Settings > BLUETOOTH), see common/bt_audio.py
    from atlas_mini.common import bt_audio as _bt
except Exception:
    _bt = None

try:  # RADIO MODEM: walkie-talkie fob as the radio link (common/radio_modem.py)
    from atlas_mini.common import radio_modem as _radio
except Exception:
    _radio = None
RADIO_TX_LEAD_S = 1.0   # pilot-only lead after keying: the RECEIVING fob opens its link
                        # before the SSTV VIS header starts (Jase 2026-12-06; was 0.3 s)


def radio_connected():
    """The RADIO MODEM fob is connected: it is the default audio in and out
    (before the cassette player and the sound card), Jase 2026-12-06."""
    try:
        return _radio is not None and _radio.connected()
    except Exception:
        return False

# Bluetooth A2DP needs a moment to start streaming; silence in front of a
# transmission keeps the start (SSTV VIS header) from being cut off
BT_TX_LEAD_S = 0.8
BT_SETTLE_S = 8.0     # wait after a BT capture device appears before opening it
BT_STALL_S = 6.0      # BT capture silent (no data at all) this long -> reopen
_bt_seen = {}         # alsa dev -> when first seen (reset when it goes away)

try:
    import config as _sstv_config
    AUDIO_DEVICE_MATCH = getattr(_sstv_config, 'AUDIO_DEVICE_MATCH', 'USB')
except ImportError:
    AUDIO_DEVICE_MATCH = 'USB'


def bandpass_taps(rate, lo=1000.0, hi=2500.0, taps=255):
    """Windowed-sinc band-pass FIR. SSTV lives between 1100 and 2300 Hz; cutting
    everything else before demodulation removes hum, hiss and the noise that
    would otherwise alias into the band when resampling to 11025 Hz."""
    n = np.arange(taps) - (taps - 1) / 2
    h = (np.sinc(2 * hi / rate * n) * 2 * hi / rate
         - np.sinc(2 * lo / rate * n) * 2 * lo / rate) * np.hamming(taps)
    return h


def _lowpass_taps(rate, cutoff, taps):
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff / rate * n) * np.hamming(taps)
    return h / h.sum()


class ArecordStream:
    """Capture through an `arecord` child process instead of PyAudio.

    The recording runs in its own process with a 1 s ALSA buffer plus a large
    pipe, so the app's Python thread can be busy (drawing, decoding) for
    several hundred ms without any audio being lost. Mimics the bits of the
    PyAudio stream API that AudioInput uses.
    """

    def __init__(self, card, rate, channels):
        import subprocess
        self.channels = channels
        dev = card if isinstance(card, str) else f'plughw:{card},0'
        cmd = ['arecord', '-q', '-D', dev, '-f', 'S16_LE',
               '-r', str(rate), '-c', str(channels), '-t', 'raw',
               '--buffer-time=1000000']
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=0)
        try:
            import fcntl
            fcntl.fcntl(self.proc.stdout.fileno(), 1031, 1 << 20)  # F_SETPIPE_SZ = 1 MB
        except Exception:
            pass
        time.sleep(0.2)
        if self.proc.poll() is not None:
            raise RuntimeError(f"arecord exited ({self.proc.returncode})")

    def is_active(self):
        return self.proc.poll() is None

    # Bluetooth only: no audio at all for this long -> give up this stream so
    # AudioInput opens it again. The QFX re-sets up its link a few seconds
    # after connecting; a stream opened before that never gets audio.
    stall_s = None

    def read(self, frames, exception_on_overflow=False):
        import select
        want = frames * 2 * self.channels
        buf = b''
        fd = self.proc.stdout.fileno()
        while len(buf) < want:
            if self.stall_s and not select.select([fd], [], [], self.stall_s)[0]:
                break                       # stalled: caller re-opens
            chunk = self.proc.stdout.read(want - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    def stop_stream(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1)
            except Exception:
                self.proc.kill()

    def close(self):
        self.stop_stream()


def bt_active():
    """A Bluetooth audio device is connected (any direction). Jase
    2026-11-30: while Bluetooth is active and connected, ignore the sound
    card completely, for RX and TX."""
    if radio_connected():
        return True
    if _bt is None:
        return False
    try:
        p = _bt.pcms()
        return bool(p.get('capture') or p.get('playback'))
    except Exception:
        return False


def find_alsa_card(match=None):
    """ALSA card number of the first capture card whose name contains `match`."""
    import re
    import shutil
    import subprocess
    match = AUDIO_DEVICE_MATCH if match is None else match
    if not match or not shutil.which('arecord'):
        return None
    try:
        out = subprocess.run(['arecord', '-l'], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None
    for line in out.splitlines():
        m = re.match(r'card (\d+): (.*)', line)
        if m and match.lower() in m.group(2).lower():
            return int(m.group(1))
    return None


def find_audio_device(pa, want_input, match=None):
    """Return the PyAudio index of the first device whose name contains
    `match` (case-insensitive) and has input (or output) channels.
    Returns None to mean 'use the system default device'."""
    match = AUDIO_DEVICE_MATCH if match is None else match
    if not match:
        return None
    key = 'maxInputChannels' if want_input else 'maxOutputChannels'
    for i in range(pa.get_device_count()):
        d = pa.get_device_info_by_index(i)
        if match.lower() in d.get('name', '').lower() and d.get(key, 0) > 0:
            return i
    return None


class AudioInput:
    """Captures audio from microphone via PyAudio."""

    def __init__(self, sample_rate=11025, chunk_size=2048):
        self.sample_rate = sample_rate
        self.hw_rate = None
        self.decimate = None
        self.chunk_size = chunk_size
        self.running = False
        self._queue = queue.Queue(maxsize=100)
        self._stream = None
        self._pa = None
        self._thread = None
        self._lock = threading.Lock()
        self.waveform = np.zeros(128, dtype=np.int16)
        self._resample_offset = 0.0  # fractional input position carried across chunks
        self.channels = 1
        self.device_index = None
        self.source = None          # 'BT' / 'USB' / 'PA', None = no input (waiting)
        # FAST SCAN SOUND (Jase 2026-12-02): when set, the unfiltered input
        # (low-passed for 11025 Hz only) is kept too, sample-aligned with the
        # band-passed SSTV audio; get_samples() leaves it in self.last_raw
        self.raw_tap = False
        self.last_raw = None

    def start(self, wait_for_device=True):
        """Start capturing. Picks a connected Bluetooth device that sends
        audio, else the USB sound card, else PyAudio's default input.
        With no audio input at all it still starts (returns True) and keeps
        looking every ~1.5 s, so RX can be on before the sound card / player
        is plugged in or connected; self.source is None while waiting.
        A source that disappears (card unplugged) is looked for again too."""
        self.stop()
        time.sleep(0.15)

        with self._lock:
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            self._open_source_locked()
            if self._stream is None and not wait_for_device:
                print("[AudioInput] No audio input")
                return False
            if self._stream is None:
                print("[AudioInput] No audio input yet, waiting for one")
            self.running = True
            self._thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._thread.start()
            return True

    def _open_source_locked(self):
        """Try to open an input; sets self._stream/self.source (None = none)."""
        self._stream = None
        self.source = None
        if radio_connected():
            # the radio modem's receive audio (squelch closed = silence)
            st = _radio.open_stream()
            if st is not None:
                self._stream = st
                self.hw_rate, self.channels, self.decimate = st.rate, 1, None
                self.source = 'RADIO'
                print(f"[AudioInput] Listening to the radio modem at {st.rate}Hz")
                self._bp = bandpass_taps(self.hw_rate)
                self._bp_tail = np.zeros(len(self._bp) - 1)
                self._lp = _lowpass_taps(self.hw_rate, min(3800.0, self.hw_rate * 0.47), 255)
                self._lp_tail = np.zeros(len(self._lp) - 1)
                self._resample_offset = 0.0
                return True
        bt_dev = None
        if _bt is not None:
            try:
                bt_dev = _bt.capture_device()
            except Exception:
                bt_dev = None
        # Bluetooth connected -> the sound card is not used at all
        card = None if bt_active() else find_alsa_card()
        if bt_dev is None:
            _bt_seen.clear()            # gone: next connection settles again
        else:
            # let a newly connected Bluetooth device finish setting up its
            # audio link before listening (see ArecordStream.stall_s)
            first = _bt_seen.setdefault(bt_dev, time.monotonic())
            if time.monotonic() - first < BT_SETTLE_S:
                bt_dev = None
        for name, dev in (('BT', bt_dev), ('USB', card)):
            if dev is None:
                continue
            try:
                rate, ch = 48000, 1
                if name == 'BT':
                    # open at the link's own rate/channels (else BlueALSA
                    # re-sets up the link and the sender stops), see bt_audio
                    rate, ch = _bt.pcm_params('capture') or (44100, 2)
                # separate arecord process: can't drop audio when the app is busy
                self._stream = ArecordStream(dev, rate, ch)
                if name == 'BT':
                    self._stream.stall_s = BT_STALL_S
                self.hw_rate, self.channels, self.decimate = rate, ch, None
                self.source = name
                print(f"[AudioInput] Capturing with arecord from {name} {dev} at {rate}Hz x{ch}")
                break
            except Exception as e:
                print(f"[AudioInput] arecord {name} failed ({e})")
                self._stream = None
        if (self._stream is None and HAS_PYAUDIO and self._has_capture_hw()
                and not bt_active()):
            try:
                self._open_pyaudio()
            except Exception as e:
                print(f"[AudioInput] PyAudio failed: {e}")
                self._stream = None
            if self._stream is not None:
                self.source = 'PA'
            else:
                self._cleanup_locked()
        if self._stream is not None:
            self._bp = bandpass_taps(self.hw_rate)
            self._bp_tail = np.zeros(len(self._bp) - 1)
            self._lp = _lowpass_taps(self.hw_rate, 3800.0, 255)   # anti-alias before 11025 Hz (voice to ~3.8 kHz)
            self._lp_tail = np.zeros(len(self._lp) - 1)
            self._resample_offset = 0.0
        return self._stream is not None

    @staticmethod
    def _has_capture_hw():
        """Any ALSA capture device at all? (PyAudio's default needs one)"""
        try:
            import glob
            return bool(glob.glob('/dev/snd/pcmC*D*c'))
        except Exception:
            return True

    def _open_pyaudio(self):
        """Open the input with PyAudio (fallback when arecord is unavailable)."""
        self._pa = pyaudio.PyAudio()

        # Try 48000 first (proven working on Pi 5)
        # Fall back to 44100 if not supported
        # Prefer the USB sound card's mic input (config.AUDIO_DEVICE_MATCH);
        # fall back to the system default device
        self.device_index = find_audio_device(self._pa, want_input=True)
        if self.device_index is not None:
            name = self._pa.get_device_info_by_index(self.device_index).get('name')
            print(f"[AudioInput] Using device {self.device_index}: {name}")
        else:
            print("[AudioInput] No matching input device, using default")

        self._stream = None
        for rate in [48000, 44100]:
            for channels in (1, 2):  # some USB cards only capture stereo
                try:
                    self._stream = self._pa.open(
                        format=pyaudio.paInt16,
                        channels=channels,
                        rate=rate,
                        input=True,
                        input_device_index=self.device_index,
                        frames_per_buffer=self.chunk_size,
                    )
                except Exception as e:
                    print(f"[AudioInput] {rate}Hz x{channels} failed: {e}")
                    self._stream = None
                    continue
                self.hw_rate = rate
                self.channels = channels
                if rate % self.sample_rate == 0:
                    self.decimate = rate // self.sample_rate
                else:
                    self.decimate = None
                print(f"[AudioInput] Opened at {rate}Hz x{channels}, decimate={self.decimate}")
                break
            if self._stream is not None:
                break

    def _capture_loop(self):
        """Capture until stopped; waits for / re-opens the input when there
        is none or it went away (sound card unplugged, Bluetooth dropped)."""
        while self.running:
            if self._stream is None:
                with self._lock:
                    if self.running:
                        self._open_source_locked()
                if self._stream is None:
                    for _ in range(15):
                        if not self.running:
                            return
                        time.sleep(0.1)
                    continue
            self._capture_stream()
            if not self.running:
                return
            print(f"[AudioInput] input {self.source} stopped, looking again", flush=True)
            with self._lock:
                self._cleanup_locked()
            time.sleep(0.5)

    def _capture_stream(self):
        # Diagnostics: measure the real capture rate and dropped audio.
        # Set ATLAS_RX_RAW=1 to also record the raw sound-card input to ~/rx_raw_*.wav
        t_start = time.time()
        frames_total = 0
        last_report = t_start
        peak = 0
        raw_wav = None
        if os.environ.get('ATLAS_RX_RAW'):
            try:
                path = os.path.expanduser(time.strftime('~/rx_raw_%Y%m%d_%H%M%S.wav'))
                raw_wav = wave.open(path, 'wb')
                raw_wav.setnchannels(self.channels)
                raw_wav.setsampwidth(2)
                raw_wav.setframerate(self.hw_rate)
                print(f"[AudioInput] Recording raw input to {path}")
            except Exception as e:
                print(f"[AudioInput] raw record failed: {e}")
                raw_wav = None
        while self.running:
            try:
                if self._stream is None or not self._stream.is_active():
                    break
                data = self._stream.read(self.chunk_size, exception_on_overflow=False)
                if not data:
                    break           # input ended (Bluetooth dropped / card unplugged)
                if raw_wav is not None:
                    raw_wav.writeframes(data)
                samples = np.frombuffer(data, dtype=np.int16)
                frames_total += len(samples) // self.channels
                if len(samples):
                    peak = max(peak, int(np.max(np.abs(samples.astype(np.int32)))))
                now = time.time()
                if self.source != 'RADIO' and now - getattr(self, '_bt_check', 0) >= 2:
                    # Bluetooth takes over from the sound card as soon as a
                    # device that sends audio is connected (and settled), even
                    # if RX was already running on the card (Jase 2026-11-30);
                    # the radio modem takes over from both (Jase 2026-12-06)
                    self._bt_check = now
                    if radio_connected():
                        print(f"[AudioInput] Radio modem connected, leaving {self.source}", flush=True)
                        break
                    if self.source != 'BT' and _bt is not None and bt_active():
                        # Bluetooth connected: drop the sound card right
                        # away; the reopen takes Bluetooth once it has
                        # settled, or waits (never the card) meanwhile
                        print(f"[AudioInput] Bluetooth connected, leaving {self.source}", flush=True)
                        break
                if now - last_report >= 10:
                    el = now - t_start
                    rate = frames_total / el
                    lost = el * self.hw_rate - frames_total
                    print(f"[AudioInput] {el:.0f}s: {rate:.1f} frames/s "
                          f"(nominal {self.hw_rate}), missing {lost/self.hw_rate:.2f}s, "
                          f"peak level {peak} / 32767", flush=True)
                    last_report = now
                    peak = 0
                if self.channels == 2:
                    samples = samples[::2]  # left channel (mic)
                raw = None
                if self.raw_tap:
                    # voice/sound path: only an anti-alias low-pass (4.5 kHz)
                    xr = np.concatenate((self._lp_tail, samples.astype(np.float64)))
                    nl = len(self._lp)
                    self._lp_tail = xr[-(nl - 1):]
                    nfr = 1 << (len(xr) + nl - 1).bit_length()
                    if getattr(self, '_lp_nfft', 0) != nfr:
                        self._lp_nfft = nfr
                        self._lp_fft = np.fft.rfft(self._lp, nfr)
                    raw = np.clip(np.fft.irfft(np.fft.rfft(xr, nfr) * self._lp_fft, nfr)[nl - 1:len(xr)],
                                  -32768, 32767)

                # Band-pass at the sound card rate (streaming, keeps filter state).
                # FFT convolution: same result as np.convolve(x, taps, 'valid')
                # but ~20x cheaper, so the capture thread never falls behind.
                x = np.concatenate((self._bp_tail, samples.astype(np.float64)))
                nt = len(self._bp)
                self._bp_tail = x[-(nt - 1):]
                nfft = 1 << (len(x) + nt - 1).bit_length()
                if getattr(self, '_bp_nfft', 0) != nfft:
                    self._bp_nfft = nfft
                    self._bp_fft = np.fft.rfft(self._bp, nfft)
                y = np.fft.irfft(np.fft.rfft(x, nfft) * self._bp_fft, nfft)[nt - 1:len(x)]
                samples = np.clip(y, -32768, 32767).astype(np.int16)

                # Downsample to target rate
                if self.decimate is not None:
                    # Clean integer decimation (e.g. 44100->11025, take every 4th)
                    samples = samples[::self.decimate]
                    if raw is not None:
                        raw = raw[::self.decimate].astype(np.int16)
                else:
                    # Continuous resampling across chunks (e.g. 48000->11025)
                    # Carry fractional offset to prevent timing discontinuities
                    # that cause diagonal line artifacts in SSTV images
                    ratio = self.hw_rate / self.sample_rate
                    n_in = len(samples)
                    offset = self._resample_offset
                    # Generate output sample positions starting from carried offset
                    positions = []
                    pos = offset
                    while pos < n_in:
                        positions.append(pos)
                        pos += ratio
                    # Carry remaining offset to next chunk
                    self._resample_offset = pos - n_in
                    
                    if len(positions) > 0:
                        indices = np.array(positions)
                        idx_floor = indices.astype(int)
                        frac = indices - idx_floor
                        idx_ceil = np.minimum(idx_floor + 1, n_in - 1)
                        samples = (samples[idx_floor] * (1.0 - frac) + samples[idx_ceil] * frac).astype(np.int16)
                        if raw is not None:
                            raw = (raw[idx_floor] * (1.0 - frac) + raw[idx_ceil] * frac).astype(np.int16)
                    else:
                        samples = np.array([], dtype=np.int16)
                        raw = None if raw is None else np.array([], dtype=np.int16)

                # Store waveform for analyzer display
                if len(samples) >= 128:
                    self.waveform = samples[-128:].copy()
                elif len(samples) > 0:
                    self.waveform = np.zeros(128, dtype=np.int16)
                    self.waveform[:len(samples)] = samples
                if len(samples) and not self._queue.full():
                    self._queue.put((samples, raw))
            except Exception:
                break
        if raw_wav is not None:
            raw_wav.close()

    def get_samples(self):
        chunks = []
        while not self._queue.empty():
            try:
                chunks.append(self._queue.get_nowait())
            except queue.Empty:
                break
        if chunks:
            if any(r is not None for _, r in chunks):
                self.last_raw = np.concatenate([np.zeros(len(c), np.int16) if r is None else r
                                                for c, r in chunks])
            else:
                self.last_raw = None
            return np.concatenate([c for c, _ in chunks])
        self.last_raw = None
        return None

    def _cleanup_locked(self):
        if self._stream is not None:
            try:
                if self._stream.is_active():
                    self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None
        self.source = None

    def stop(self):
        self.running = False
        st = self._stream
        if isinstance(st, ArecordStream) or type(st).__name__ == 'RadioStream':
            st.stop_stream()      # unblocks a read waiting for (Bluetooth / radio) audio
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        with self._lock:
            self._cleanup_locked()


def _ahead(gen, keep_going, depth=4):
    """Run a generator in its own thread, up to `depth` items ahead."""
    q = queue.Queue(maxsize=depth)
    done = object()

    def run():
        try:
            for item in gen:
                while keep_going():
                    try:
                        q.put(item, timeout=0.2)
                        break
                    except queue.Full:
                        pass
                else:
                    return
        finally:
            while True:
                try:
                    q.put(done, timeout=0.2)
                    break
                except queue.Full:
                    if not keep_going():
                        return
    threading.Thread(target=run, daemon=True).start()
    while True:
        try:
            item = q.get(timeout=1.0)
        except queue.Empty:
            if not keep_going():
                return
            continue
        if item is done:
            return
        yield item


def _upsample_chunks(samples, src_rate, dst_rate, out_ch=1, chunk_s=0.5):
    """Linear upsample src_rate -> dst_rate a piece at a time, yielding bytes
    of S16 with out_ch channels. Same result as resampling the whole thing at
    once, but a 2-5 minute transmission no longer needs ~300 MB of float
    arrays (an 8 s FAST SCAN clip ran the Pi out of memory, 2026-12-02)."""
    samples = np.asarray(samples, dtype=np.int16)
    n = len(samples)
    if n == 0:
        return
    n_out = int(n * dst_rate / src_rate)
    if n_out <= 1:
        n_out = 1
    step = (n - 1) / (n_out - 1) if n_out > 1 else 0.0
    per = max(1024, int(chunk_s * dst_rate))
    for o0 in range(0, n_out, per):
        o1 = min(n_out, o0 + per)
        idx = np.arange(o0, o1, dtype=np.float64) * step
        lo = idx.astype(np.int64)
        hi = np.minimum(lo + 1, n - 1)
        fr = idx - lo
        mono = (samples[lo] * (1.0 - fr) + samples[hi] * fr).astype(np.int16)
        if out_ch == 1:
            yield mono.tobytes()
        else:
            yield np.repeat(mono, out_ch).tobytes()


class AudioOutput:
    def __init__(self, sample_rate=11025):
        self.sample_rate = sample_rate
        self._pa = None
        self._stream = None
        self._proc = None           # aplay process while playing over Bluetooth
        self.playing = False

    def _find_usb_output_device(self, pa):
        """Find the USB sound card output (name matches config.AUDIO_DEVICE_MATCH)"""
        match = (AUDIO_DEVICE_MATCH or 'USB').lower()
        for i in range(pa.get_device_count()):
            d = pa.get_device_info_by_index(i)
            name = d.get('name', '')
            # Look for USB audio device - check with stereo since mono reports out=0
            if match in name.lower():
                try:
                    pa.is_format_supported(
                        48000, output_device=i, output_channels=2,
                        output_format=pyaudio.paInt16)
                    print(f"[AudioOutput] Found USB device {i}: {name}")
                    return i
                except Exception:
                    pass
        return None

    def _play_bt(self, dev, samples, blocking, on_start=None):
        """Play through a connected Bluetooth device (BlueALSA) with aplay."""
        import subprocess
        hw_rate, out_ch = 48000, 2
        try:   # play at the link's own rate/channels (see bt_audio.pcm_params);
            # a headset (sco) link is mono 8 or 16 kHz
            hw_rate, out_ch = _bt.pcm_params('playback') or (48000, 2)
        except Exception:
            pass
        lead = np.zeros(int(BT_TX_LEAD_S * self.sample_rate), dtype=np.int16)
        samples = np.concatenate((lead, np.asarray(samples, dtype=np.int16)))
        proc = subprocess.Popen(
            ['aplay', '-q', '-D', dev, '-f', 'S16_LE', '-r', str(hw_rate), '-c', str(out_ch),
             '-t', 'raw'], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._proc = proc
        print(f"[AudioOutput] Playing via Bluetooth {dev}")
        self.playing = True

        last = [time.monotonic()]
        if 'PROFILE=sco' in dev:
            # a phone's call audio only flows while the phone has its audio
            # link open (in a call); otherwise aplay never takes the sound.
            # Give up after a few seconds instead of hanging the transmission.
            def watchdog():
                while proc.poll() is None and self.playing:
                    time.sleep(0.5)
                    if time.monotonic() - last[0] > 5.0:
                        print("[AudioOutput] phone call audio not open (start a call "
                              "on the phone first); stopping", flush=True)
                        try:
                            proc.kill()
                        except Exception:
                            pass
                        return
            threading.Thread(target=watchdog, daemon=True).start()

        def run():
            try:
                if on_start:
                    on_start(BT_TX_LEAD_S)
                for data in _upsample_chunks(samples, self.sample_rate, hw_rate, out_ch):
                    if not self.playing:
                        break
                    proc.stdin.write(data)
                    last[0] = time.monotonic()
                proc.stdin.close()
                proc.wait()
            except Exception:
                pass
            self.playing = False
        if blocking:
            run()
        else:
            threading.Thread(target=run, daemon=True).start()

    def _play_radio(self, samples, blocking, on_start=None):
        """Transmit through the radio modem fob: PTT on (the fob opens the
        call audio), a little silence, the audio at the link's rate, PTT off."""
        import subprocess
        self.playing = True

        def run():
            try:
                with _radio.ptt() as keyed:
                    if not keyed or not self.playing:
                        print("[AudioOutput] radio modem did not key up", flush=True)
                        return
                    rate = _radio.link_rate()
                    proc = subprocess.Popen(
                        ['aplay', '-q', '-D', _radio.device(), '-f', 'S16_LE', '-r', str(rate),
                         '-c', '1', '-t', 'raw'], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    self._proc = proc
                    print(f"[AudioOutput] Transmitting via radio modem at {rate}Hz", flush=True)
                    lead = np.zeros(int(RADIO_TX_LEAD_S * self.sample_rate), dtype=np.int16)
                    full = np.concatenate((lead, np.asarray(samples, dtype=np.int16)))
                    if on_start:
                        on_start(RADIO_TX_LEAD_S)
                    pilot = _radio.Pilot(rate)    # HOLD LINE tone under everything sent
                    for data in _upsample_chunks(full, self.sample_rate, rate, 1):
                        if not self.playing:
                            break
                        proc.stdin.write(pilot.add(data))
                    proc.stdin.close()
                    proc.wait()
            except Exception as e:
                print(f"[AudioOutput] radio modem TX error: {e}", flush=True)
            finally:
                self.playing = False
        if blocking:
            run()
        else:
            threading.Thread(target=run, daemon=True).start()

    def play(self, samples, blocking=True, on_start=None):
        """on_start(delay_s): called just before the sound starts (a FAST SCAN
        clip's sound keeps its pictures in step with it)."""
        if radio_connected():
            # radio modem: key the radio, play, un-key (Jase 2026-12-06)
            self._play_radio(samples, blocking, on_start)
            return
        bt_dev = None
        if _bt is not None:
            try:
                bt_dev = _bt.playback_device()
            except Exception:
                bt_dev = None
        if bt_dev is not None:
            try:
                self._play_bt(bt_dev, samples, blocking, on_start)
                return
            except Exception as e:
                print(f"[AudioOutput] Bluetooth play failed: {e}")
                self.playing = False
        if bt_active():
            # Bluetooth connected but it only sends to Atlas (e.g. the QFX on
            # TX/green): the sound card stays out of it (Jase 2026-11-30)
            print("[AudioOutput] Bluetooth connected with no way to play into it; "
                  "not using the sound card", flush=True)
            self.playing = False
            return
        if not HAS_PYAUDIO:
            self._play_pygame_fallback(samples)
            return
        try:
            self._pa = pyaudio.PyAudio()
            hw_rate = 48000

            # Find USB output device
            dev_idx = self._find_usb_output_device(self._pa)
            if dev_idx is None:
                print("[AudioOutput] No USB output found, falling back to pygame.mixer")
                self._cleanup()
                self._play_pygame_fallback(samples)
                return

            self._stream = self._pa.open(
                format=pyaudio.paInt16,
                channels=2,  # USB card requires stereo
                rate=hw_rate,
                output=True,
                output_device_index=dev_idx,
                frames_per_buffer=4096,   # ~85 ms of slack per period
            )
            print(f"[AudioOutput] Opened device {dev_idx} S16 stereo at {hw_rate}Hz")

            # Upsample 11025 -> 48000 and write a second at a time (low memory)
            stream = self._stream
            chunks = _upsample_chunks(samples, self.sample_rate, hw_rate, 2)
            self.playing = True
            if on_start:
                on_start(0.0)

            # The next pieces are made in their own thread, ahead of the sound
            # card: making one only after the last was written left the card
            # empty for ~20 ms every second on the Pi = a crackle each second
            # (Jase 2026-12-04, Robot 36/72)
            ahead = _ahead(chunks, lambda: self.playing)

            def _write_all():
                self._writing = True
                try:
                    for data in ahead:
                        if not self.playing:
                            break
                        stream.write(data)
                except Exception as e:
                    print(f"[AudioOutput] write error: {e}")
                self.playing = False
                self._writing = False
                self._cleanup()
            if blocking:
                _write_all()
            else:
                threading.Thread(target=_write_all, daemon=True).start()
        except Exception as e:
            print(f"[AudioOutput] Error: {e}")
            self.playing = False
            self._cleanup()

    def _play_pygame_fallback(self, samples):
        """Fallback: play via pygame.mixer (works with HDMI)"""
        import tempfile
        tmp_path = tempfile.mktemp(suffix='.wav')
        try:
            self._save_wav(samples, tmp_path)
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=self.sample_rate, size=-16, channels=1)
            self.playing = True
            pygame.mixer.music.load(tmp_path)
            pygame.mixer.music.play()
            print("[AudioOutput] Playing via pygame.mixer fallback")

            def _wait():
                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)
                self.playing = False
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            t = threading.Thread(target=_wait, daemon=True)
            t.start()
        except Exception as e:
            print(f"[AudioOutput] pygame fallback error: {e}")
            self.playing = False

    def _cleanup(self):
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._pa:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None

    def stop(self):
        self.playing = False
        p = getattr(self, '_proc', None)
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass
        try:
            pygame.mixer.music.stop()
        except Exception:
            pass
        if not getattr(self, '_writing', False):
            # a writer thread ends within ~1 s on its own and closes the
            # stream itself (closing it under a write crashed PyAudio)
            self._cleanup()

    def _save_wav(self, samples, path):
        with wave.open(path, 'w') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(samples.astype(np.int16).tobytes())


class ClipSoundPlayer:
    """A FAST SCAN clip's own sound, looping with the clip (Jase 2026-12-02).

    Always plays through an `aplay` child process (Bluetooth or the USB sound
    card), never PyAudio: stopping it is just killing the process, which is
    safe from any thread. (Opening/closing PyAudio streams from the play thread
    while the app stopped them crashed Atlas with heap corruption when
    scrolling the CLIPS gallery, 2026-12-02.)"""

    def __init__(self, sample_rate=11025):
        self.sample_rate = sample_rate
        self.proc = None
        self._card = None
        self._card_t = 0.0

    def _usb_dev(self):
        now = time.time()
        if self._card is None and now - self._card_t > 10:
            self._card_t = now
            self._card = find_alsa_card()
        return None if self._card is None else f'plughw:{self._card},0'

    def play(self, samples, on_start=None):
        """Blocks until the sound has played (run it in a thread)."""
        import subprocess
        samples = np.asarray(samples, dtype=np.int16)
        dev, rate, ch = None, self.sample_rate, 1
        if _bt is not None:
            try:
                dev = _bt.playback_device()
            except Exception:
                dev = None
            if dev is not None:
                try:
                    rate, ch = _bt.pcm_params('playback') or (48000, 2)
                except Exception:
                    rate, ch = 48000, 2
        if dev is None:
            if bt_active():
                return            # Bluetooth only sends to Atlas: the card stays out of it
            dev = self._usb_dev()
            if dev is None:
                return
        if rate != self.sample_rate or ch != 1:
            n_out = int(len(samples) * rate / self.sample_rate)
            idx = np.linspace(0, len(samples) - 1, max(1, n_out))
            lo = idx.astype(int)
            hi = np.minimum(lo + 1, len(samples) - 1)
            fr = idx - lo
            mono = (samples[lo] * (1.0 - fr) + samples[hi] * fr).astype(np.int16)
            data = (mono if ch == 1 else np.column_stack((mono, mono))).astype(np.int16).tobytes()
        else:
            data = samples.tobytes()
        try:
            proc = subprocess.Popen(
                ['aplay', '-q', '-D', dev, '-f', 'S16_LE', '-r', str(rate), '-c', str(ch), '-t', 'raw'],
                stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as e:
            print(f"[ClipSound] aplay failed: {e}")
            self._card = None
            time.sleep(1.0)
            return
        self.proc = proc
        if on_start:
            on_start(0.05)
        try:
            proc.stdin.write(data)
            proc.stdin.close()
        except Exception:
            pass
        proc.wait()
        if proc.returncode not in (0, None, -9) and dev.startswith('plughw'):
            self._card = None     # card gone/renumbered: look again
            time.sleep(0.5)

    def stop(self):
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass


def load_wav_samples(filepath, target_rate=11025):
    with wave.open(filepath, 'r') as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        fr = wf.getframerate()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    if sw == 2:
        samples = np.frombuffer(raw, dtype=np.int16)
    elif sw == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.int16) - 128) * 256
    elif sw == 4:
        samples = (np.frombuffer(raw, dtype=np.int32) >> 16).astype(np.int16)
    else:
        raise ValueError(f"Unsupported sample width: {sw}")
    if nch > 1:
        samples = samples.reshape(-1, nch)[:, 0]
    if fr != target_rate:
        num_out = int(len(samples) * target_rate / fr)
        indices = np.linspace(0, len(samples) - 1, num_out).astype(int)
        samples = samples[indices]
    return samples.astype(np.int16)


def save_wav_samples(samples, filepath, sample_rate=11025):
    with wave.open(filepath, 'w') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.astype(np.int16).tobytes())
