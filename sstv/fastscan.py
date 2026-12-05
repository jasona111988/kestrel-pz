"""
FAST SCAN (Atlas only, Jase 2026-12-02).

A short video clip sent store-and-forward as analog FM over radio audio,
the same way SSTV sends a picture: 1500 Hz = black, 2300 Hz = white,
1200 Hz sync pulse at the start of every line.

    header   standard SSTV leader + VIS with our own code (the "ID tone",
             17 = B/W, 19 = CLR), so receivers that do not know the mode
             just ignore it; then one more VIS-style word (start bit, 9 bits,
             parity, stop bit, 360 ms) saying QUALITY, LENGTH, SOUND and
             SCRAMBLE, so the receiver needs no settings
    line     1200 Hz sync 1.5 ms, porch 0.8 ms (1500 Hz, 1900 on chroma lines),
             W pixels x 0.22 ms, last pixel held 0.8 ms
    B/W      frames x H lines (grey)
    CLR      frames x (H Y lines + H/2 chroma lines); chroma line = W/2 R-Y +
             W/2 B-Y samples in the W pixel slots, averaged over 2 Y rows
    QUALITY  SHARP 96x72 @ 10 fps, SMOOTH 64x48 @ 20 fps, DETAIL 128x96 @ 5 fps
    LENGTH   1-15 s
    SOUND    after the last line: marker (1900 Hz 300 ms, 1200 Hz 100 ms),
             then the clip's own sound, as it is (analog): VOICE = real speed
             (LENGTH seconds), LO-FI = squeezed to double speed (LENGTH / 2 s,
             the receiver slows it back: half the bandwidth, rough on purpose)
    SCRAMBLE the sound's 300-3000 Hz band turned upside down on air / tape
             (garbled); the receiver turns it back (Jase 2026-12-02)

Raw and grainy on purpose: the receiver averages each pixel's own slot and
nothing else, no smoothing between pixels or frames. The decoder follows the
line syncs (phase + speed), so a sender running slightly fast or slow still
lines up.
"""
import math
import os
import time
import wave

import numpy as np

FS = 11025                    # SSTV audio rate (config.SAMPLE_RATE)
SYNC_MS = 1.5
PORCH_MS = 0.8
PX_MS = 0.22
HOLD_MS = 0.8                 # last pixel held a little, so the next sync can't smear into it
F_CPORCH = 1900.0             # chroma line porch = neutral colour
F_SYNC, F_PORCH, F_BLACK, F_WHITE = 1200.0, 1500.0, 1500.0, 2300.0
MAX_MISSED_S = 20.0            # seconds without a sync before RX gives up, while there is
                               # still signal (Jase + phone app, 2026-12-04; was ~3 s).
                               # Lines decoded meanwhile are drawn as they come (glitches kept)
QUIET_LINES = 90               # lines (~2 s) of silence or plain static before RX gives up
                               # (a weak but clean signal is not quiet: only < 2 % of the synced level)
# Plain static/hiss vs FAST SCAN tones: the demodulated frequency of real tones
# moves smoothly (median sample-to-sample step ~5-45 Hz even at 3 dB SNR),
# noise jumps about (~70-80 Hz). Averaged over ROUGH_AVG lines.
NOISE_ROUGH = 62.0
ROUGH_AVG = 25

MODE_FS = "FAST SCAN"         # the one TX mode entry (colour etc. in its settings menu)
MODE_BW = "FAST SCAN B/W"
MODE_CLR = "FAST SCAN CLR"
MODES = (MODE_BW, MODE_CLR)
VIS = {MODE_BW: 17, MODE_CLR: 19}             # unused by the standard SSTV modes
MODE_FROM_VIS = {v: k for k, v in VIS.items()}
SHORT = {MODE_BW: "FSBW", MODE_CLR: "FSCLR"}  # file name tags
MODE_FROM_SHORT = {v: k for k, v in SHORT.items()}

# QUALITY (Jase 2026-12-02): name -> (width, height, fps)
QUALITY = {'SHARP': (96, 72, 10), 'SMOOTH': (64, 48, 20), 'DETAIL': (128, 96, 5)}
QUALITIES = ('SHARP', 'SMOOTH', 'DETAIL')
MIN_LEN, MAX_LEN = 1, 15

# defaults = SHARP, 5 s (what every clip was before the settings menu)
W, H = 96, 72
N_FRAMES = 50
CLIP_FPS = 10
LINE_MS = SYNC_MS + PORCH_MS + W * PX_MS + HOLD_MS   # 24.22 ms

LEAD_MS = 50.0                # receiver starts this long before the ID tone's line-0 estimate
VIS_MS = 300 + 10 + 300 + 30 + 8 * 30 + 30     # leader, break, leader, VIS (910 ms)
EXT_BITS = 13                                  # settings word (exact frame count, 2026-12-04)
EXT_MS = 30 + (EXT_BITS + 1) * 30 + 30         # settings word (480 ms)
HEADER_MS = VIS_MS + EXT_MS
MARK_HI_MS, MARK_LO_MS = 300, 100              # sound marker
TAIL_MS = 300
SOUND_PEAK = 24000
SOUNDS = ('', 'VOICE')                         # '' = no sound (LO-FI dropped 2026-12-03/04)
MAX_FRAMES = 511                               # 9-bit frame count
SCRAMBLE_HZ = (300.0, 3000.0)


class Spec:
    """What a clip is: colour mode, quality, length, sound on/off.

    The clip goes out as an exact number of frames (Jase 2026-12-04: a
    recording stopped at 3.4 s must not be padded to 4 s). `length` (whole
    seconds, 1-15) sets the frame count when `frames` isn't given."""

    def __init__(self, mode=MODE_CLR, quality='SHARP', length=5, sound='', scramble=False,
                 frames=None):
        self.mode = mode if mode in MODES else MODE_CLR
        self.quality = quality if quality in QUALITY else 'SHARP'
        fps = QUALITY[self.quality][2]
        if frames is None:
            frames = fps * int(min(MAX_LEN, max(MIN_LEN, round(float(length)))))
        self._frames = int(min(MAX_FRAMES, fps * MAX_LEN, max(1, int(frames))))
        if sound is True or sound == 'LOFI':
            sound = 'VOICE'
        self.sound = sound if sound in SOUNDS else ''
        self.scramble = bool(scramble) and bool(self.sound)

    @property
    def length(self):
        """Running time in seconds (a clip stopped early can be e.g. 3.4 s)."""
        return self._frames / float(self.fps)

    @property
    def sound_air_s(self):
        """Seconds of sound on air (as long as the pictures' running time)."""
        return self.length if self.sound else 0.0

    @property
    def w(self):
        return QUALITY[self.quality][0]

    @property
    def h(self):
        return QUALITY[self.quality][1]

    @property
    def size(self):
        return self.w, self.h

    @property
    def fps(self):
        return QUALITY[self.quality][2]

    @property
    def n_frames(self):
        return self._frames

    @property
    def line_ms(self):
        return SYNC_MS + PORCH_MS + self.w * PX_MS + HOLD_MS

    def lines_per_frame(self):
        return self.h + self.h // 2 if self.mode == MODE_CLR else self.h

    def total_lines(self):
        return self.n_frames * self.lines_per_frame()

    def code(self):
        """The 13-bit settings word: bits 0-1 quality (0 SHARP, 1 SMOOTH,
        2 DETAIL), bit 2 sound, bit 3 scramble, bits 4-12 frame count."""
        return (QUALITIES.index(self.quality) | (4 if self.sound else 0)
                | (8 if self.scramble else 0) | (self._frames << 4))

    @classmethod
    def from_code(cls, mode, code):
        q = code & 3
        frames = (code >> 4) & 0x1FF
        if q >= len(QUALITIES) or frames < 1 or frames > QUALITY[QUALITIES[q]][2] * MAX_LEN:
            return None
        return cls(mode, QUALITIES[q], sound='VOICE' if code & 4 else '',
                   scramble=bool(code & 8), frames=frames)

    def replace(self, **kw):
        """A changed copy. A new quality or length (seconds) sets the frame
        count again unless frames= is given too."""
        d = dict(mode=self.mode, quality=self.quality, length=self.length, sound=self.sound,
                 scramble=self.scramble, frames=self._frames)
        if ('quality' in kw or 'length' in kw) and 'frames' not in kw:
            d['frames'] = None
        d.update(kw)
        return Spec(**d)

    def _key(self):
        return (self.mode, self.quality, self._frames, self.sound, self.scramble)

    def __eq__(self, o):
        return isinstance(o, Spec) and self._key() == o._key()

    def __repr__(self):
        return (f"Spec({self.mode}, {self.quality} {self.w}x{self.h}@{self.fps}, "
                f"{self.length:g}s{'' if self._frames % self.fps == 0 else ' (%d frames)' % self._frames}"
                f"{', ' + self.sound if self.sound else ''}"
                f"{', scrambled' if self.scramble else ''})")


def as_spec(x):
    if isinstance(x, Spec):
        return x
    return Spec(x if x in MODES else MODE_CLR)


def lines_per_frame(spec):
    return as_spec(spec).lines_per_frame()


def total_lines(spec):
    return as_spec(spec).total_lines()


def send_seconds(spec):
    """Estimated air time, shown before TX."""
    sp = as_spec(spec)
    ms = HEADER_MS + sp.total_lines() * sp.line_ms + TAIL_MS
    if sp.sound:
        ms += MARK_HI_MS + MARK_LO_MS + sp.sound_air_s * 1000.0
    return ms / 1000.0


def is_fastscan(mode_name):
    return mode_name in MODES or mode_name == MODE_FS


# ─── frame beacon: lets a receiver join a clip half way (Jase, 2026-12-04) ──
# The top two picture rows (Y rows 0 and 1) of EVERY frame are sent as data
# instead of picture: 16 equal slots across each row (row 0 = slots 0-15,
# row 1 = slots 16-31; a slot is W/16 pixels, >= 0.9 ms, wide enough to get
# through a receiver's band-pass filter), each black (1500 Hz) = 0 or white
# (2300 Hz) = 1:
#   slots 0-1   1 0                     start mark
#   slots 2-24  23 data bits, LSB first: colour (1 = CLR), the 13-bit settings
#               word (same as the header's), the 9-bit frame number (0 = first)
#   slots 25-31 CRC-7 (poly 0x09, init 0, MSB-first shift) of the 23 data
#               bits, LSB first
# Line timing is unchanged, so receivers without this still decode the clip
# (they show the data as a thin stripe along the top). Receivers that know it
# redraw rows 0 and 1 from row 2.
BEACON_SLOTS = 32
BEACON_ROWS = 2
_SLOTS_PER_ROW = BEACON_SLOTS // BEACON_ROWS
_BEACON_HEAD = (1, 0)


def _crc7(bits):
    c = 0
    for b in bits:
        top = ((c >> 6) & 1) ^ (b & 1)
        c = (c << 1) & 0x7F
        if top:
            c ^= 0x09
    return c


def beacon_bits(spec, frame):
    sp = as_spec(spec)
    code = sp.code()
    data = ([1 if sp.mode == MODE_CLR else 0]
            + [(code >> i) & 1 for i in range(EXT_BITS)]
            + [(int(frame) >> i) & 1 for i in range(9)])
    crc = _crc7(data)
    return list(_BEACON_HEAD) + data + [(crc >> i) & 1 for i in range(7)]


def beacon_pixels(spec, frame, row):
    """Beacon row 0 or 1 of a frame as pixel values (0/255), W wide."""
    sp = as_spec(spec)
    per = sp.w // _SLOTS_PER_ROW
    bits = beacon_bits(sp, frame)[row * _SLOTS_PER_ROW:(row + 1) * _SLOTS_PER_ROW]
    return np.repeat(np.array(bits, np.float32) * 255.0, per)


def beacon_slots(row0, row1):
    """Pixel values (0..255) of decoded rows 0 and 1 -> 32 slot values, from
    the middle pixels of each slot (the edges are smeared by the filter)."""
    out = []
    for values in (row0, row1):
        v = np.asarray(values, dtype=np.float32)
        per = len(v) // _SLOTS_PER_ROW
        if per < 1:
            return None
        v = v[:per * _SLOTS_PER_ROW].reshape(_SLOTS_PER_ROW, per)
        if per >= 3:
            e = max(1, per // 4)
            v = v[:, e:per - e]
        out.append(v.mean(1))
    return np.concatenate(out)


def read_beacon(slots):
    """32 slot values -> (Spec, frame) or None."""
    if slots is None or len(slots) != BEACON_SLOTS:
        return None
    b = [1 if x >= 128.0 else 0 for x in slots]
    if tuple(b[:2]) != _BEACON_HEAD:
        return None
    data = b[2:25]
    if _crc7(data) != sum(bit << i for i, bit in enumerate(b[25:32])):
        return None
    mode = MODE_CLR if data[0] else MODE_BW
    code = sum(bit << i for i, bit in enumerate(data[1:1 + EXT_BITS]))
    frame = sum(bit << i for i, bit in enumerate(data[1 + EXT_BITS:]))
    sp = Spec.from_code(mode, code)
    if sp is None or frame >= sp.n_frames:
        return None
    return sp, frame


# ─── frames ────────────────────────────────────────────────────────────────

def _ycc(rgb):
    rgb = rgb.astype(np.float32)
    y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    cr = 128.0 + 0.713 * (rgb[..., 0] - y)
    cb = 128.0 + 0.564 * (rgb[..., 2] - y)
    return y, cr, cb


def _rgb(y, cr, cb):
    r = y + (cr - 128.0) / 0.713
    b = y + (cb - 128.0) / 0.564
    g = (y - 0.299 * r - 0.114 * b) / 0.587
    return np.clip(np.stack((r, g, b), -1), 0, 255).astype(np.uint8)


def shrink(frame, mode, size=None):
    """Any RGB frame -> size (default W x H) (centre crop to 4:3, box average).
    Grey for B/W."""
    W_, H_ = size or (W, H)
    f = np.asarray(frame)
    if f.ndim == 2:
        f = np.stack((f, f, f), -1)
    f = f[..., :3]
    h, w = f.shape[:2]
    if w * 3 > h * 4:              # too wide
        nw = h * 4 // 3
        f = f[:, (w - nw) // 2:(w - nw) // 2 + nw]
    elif w * 3 < h * 4:
        nh = w * 3 // 4
        f = f[(h - nh) // 2:(h - nh) // 2 + nh]
    h, w = f.shape[:2]
    if h == H_ and w == W_:
        out = np.ascontiguousarray(f).astype(np.uint8)
        return _grey_u8(out) if mode == MODE_BW else out
    if h < H_ or w < W_:
        # smaller than a frame (an older 64x48 clip): plain pixel repeat
        out = f[(np.arange(H_) * h) // H_][:, (np.arange(W_) * w) // W_].astype(np.uint8)
        return _grey_u8(out) if mode == MODE_BW else out
    k = min(h // H_, w // W_)
    if k >= 2 and (h != k * H_ or w != k * W_):
        # trim the edges to a whole number of blocks (640x480 -> 576x432 for
        # 96x72): keeps the cheap block average below (the cumsum path takes
        # ~0.3 s a frame on the Pi)
        y0, x0 = (h - k * H_) // 2, (w - k * W_) // 2
        f = f[y0:y0 + k * H_, x0:x0 + k * W_]
        h, w = f.shape[:2]
    if h % H_ == 0 and w % W_ == 0:
        # camera preview: plain block average, cheap on the Pi
        # summed with strided slices: ~8 ms a frame on the Pi (numpy's
        # multi-axis mean took ~70 ms)
        ky, kx = h // H_, w // W_
        r = f[0::ky].astype(np.uint32)
        for i in range(1, ky):
            r += f[i::ky]
        c = r[:, 0::kx].copy()
        for i in range(1, kx):
            c += r[:, i::kx]
        out = (c // (ky * kx)).astype(np.uint8)
        if mode == MODE_BW:
            out = _grey_u8(out)
        return out
    ys = (np.arange(H_ + 1) * h) // H_
    xs = (np.arange(W_ + 1) * w) // W_
    # box average via cumulative sums
    c = np.zeros((h + 1, w + 1, 3), dtype=np.float64)
    c[1:, 1:] = f.astype(np.float64).cumsum(0).cumsum(1)
    s = c[ys[1:]][:, xs[1:]] - c[ys[:-1]][:, xs[1:]] - c[ys[1:]][:, xs[:-1]] + c[ys[:-1]][:, xs[:-1]]
    area = np.outer(np.diff(ys), np.diff(xs))[..., None]
    out = (s / area).astype(np.uint8)
    if mode == MODE_BW:
        out = _grey_u8(out)
    return out


def clip_crop(h, w, size=None):
    """(y0, y1, x0, x1): the part of an h x w (4:3) camera frame a clip keeps."""
    W_, H_ = size or (W, H)
    k = min(h // H_, w // W_)
    if k < 2:
        return 0, h, 0, w
    y0, x0 = (h - k * H_) // 2, (w - k * W_) // 2
    return y0, y0 + k * H_, x0, x0 + k * W_


def _grey_u8(out):
    g = (0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]).astype(np.uint8)
    return np.stack((g, g, g), -1)


def fit_frames(frames, spec):
    """Exactly spec.n_frames frames of the spec's size (repeats/drops evenly
    over the whole clip, so the clip keeps its running time)."""
    sp = as_spec(spec)
    frames = list(frames)
    if not frames:
        frames = [np.zeros((sp.h, sp.w, 3), np.uint8)]
    idx = np.linspace(0, len(frames) - 1, sp.n_frames).round().astype(int)
    cache = {}
    out = []
    for i in idx:
        if i not in cache:
            cache[i] = shrink(frames[i], sp.mode, sp.size)
        out.append(cache[i])
    return out


def fit_sound(sound, spec, fs=FS):
    """The clip's sound, exactly its running time (cut or padded with
    silence). Level untouched: it is set once, where the sound is made
    (clean_voice) or arrives (set_level). (Calling loud() at every step lifted
    the hiss between words into a roar, 2026-12-05.)"""
    sp = as_spec(spec)
    n = int(round(sp.length * fs))
    a = np.zeros(n, np.float64)
    if sound is not None and len(sound):
        x = np.asarray(sound, dtype=np.float64)[:n]
        a[:len(x)] = x
    return np.clip(a, -32767, 32767).astype(np.int16)


def _highpass(a, fs, hz=120.0):
    """Cut rumble below ~hz (gentle FFT roll-off)."""
    n = len(a)
    if n < 64:
        return a
    S = np.fft.rfft(a)
    f = np.fft.rfftfreq(n, 1.0 / fs)
    S *= np.clip((f - hz * 0.5) / (hz * 0.5), 0.0, 1.0)
    return np.fft.irfft(S, n)


NR_N = 256              # noise reduction: STFT frame (23 ms at 11025 Hz), 50 % overlap
NR_QUIET = 15.0         # % of frames (quietest by loudness) that teach the noise
NR_K = 1.3              # how hard the noise is taken out (1 = plain Wiener)
NR_FLOOR = 0.18         # deepest a bin is turned down (-15 dB), keeps it natural


def _frame_rms(a, fs):
    """Loudness of each 20 ms frame, and that frame length."""
    fr = max(1, int(0.02 * fs))
    nf = (len(a) + fr - 1) // fr
    pad = np.zeros(nf * fr)
    pad[:len(a)] = a
    return np.sqrt(np.mean(pad.reshape(nf, fr) ** 2, axis=1)) + 1e-9, fr, nf


def _speech_clear(rms):
    """True when the clip has speech clearly above its noise floor."""
    floor = float(np.percentile(rms, 15))
    loud_ = float(np.percentile(rms, 95))
    return not (loud_ < 3.0 * floor or loud_ < 20.0)


def _denoise(a):
    """Steady noise (hiss, hum, fan) taken out from under the speech too, not
    only between words (Jase 2026-12-05, from the phone app, whose mic does
    this itself). Spectral noise reduction, once per clip: 256-point Hann
    frames, 50 % overlap; the noise is learned from the quietest 15 % of
    frames; each bin gets a Wiener-style gain max(-15 dB, 1 - 1.3 noise/power),
    with power and gain smoothed over neighbouring frames and bins so what is
    left doesn't warble. Exact length back; numpy only."""
    n = len(a)
    N, H = NR_N, NR_N // 2
    if n < 4 * N:
        return a
    w = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N) / N)   # periodic Hann: 50 % overlaps sum to 1
    nfr = (n + H) // H + 1
    pad = np.zeros((nfr + 1) * H)
    pad[H:H + n] = a
    idx = np.arange(nfr)[:, None] * H + np.arange(N)[None, :]
    frames = pad[idx]
    X = np.fft.rfft(frames * w, axis=1)
    P = X.real ** 2 + X.imag ** 2
    e = np.sum(frames ** 2, axis=1)
    quiet = e <= np.percentile(e, NR_QUIET)
    noise = np.mean(P[quiet], axis=0) + 1e-9

    def smooth(M):     # 3 frames x 3 bins average, edges held
        M = np.pad(M, 1, mode='edge')
        t = (M[:-2] + M[1:-1] + M[2:]) / 3.0
        return (t[:, :-2] + t[:, 1:-1] + t[:, 2:]) / 3.0

    g = np.maximum(NR_FLOOR, 1.0 - NR_K * noise / (smooth(P) + 1e-9))
    g = smooth(g)
    y = np.fft.irfft(X * g, N, axis=1)
    out = np.zeros_like(pad)
    np.add.at(out, idx, y)   # overlap-add
    return out[H:H + n]


def clean_voice(sound, fs=FS):
    """A recorded clip voice, made ready ONCE before it is stored/sent
    (Jase 2026-12-05, roar fix from the phone app):
    rumble cut, steady noise taken out from under the speech (_denoise), the
    hiss between words turned down (expander: quiet parts near the noise
    floor go down by up to 24 dB, speech untouched), then the level set once
    (speech loud, peaks rounded off only at the very top)."""
    a = np.asarray(sound, dtype=np.float64)
    if len(a) < 64:
        return np.clip(a, -32767, 32767).astype(np.int16)
    a = _highpass(a - a.mean(), fs)
    rms, fr, nf = _frame_rms(a, fs)
    if _speech_clear(rms):
        a = _denoise(a)
        rms, fr, nf = _frame_rms(a, fs)
    # 20 ms frames: loudness of each
    floor = float(np.percentile(rms, 15))          # the hiss between words
    loud_ = float(np.percentile(rms, 95))
    if loud_ < 3.0 * floor or loud_ < 20.0:
        g_db = np.zeros(nf)                         # no clear speech: leave it
    else:
        # expander: at the floor -24 dB, from 4x the floor (+12 dB) up: 0 dB
        x = np.clip(np.log(rms / floor) / np.log(4.0), 0.0, 1.0)
        g_db = -24.0 * (1.0 - x) ** 2
    # smooth: fast open (5 ms), slow close (80 ms) so words aren't chopped
    g = 10 ** (g_db / 20.0)
    sm = np.empty_like(g)
    cur = g[0]
    for i, v in enumerate(g):
        cur = v if v > cur else cur + (v - cur) * 0.25
        sm[i] = cur
    t = (np.arange(len(a)) + 0.5) / fr - 0.5
    a = a * np.interp(t, np.arange(nf), sm)
    # level, once: speech (99th percentile) to ~26000, the top rounded off
    p = float(np.percentile(np.abs(a), 99))
    if p > 20.0:
        a = a * min(30.0, 26000.0 / p)
    return _soft_top(a)


def _soft_top(a, knee=22000.0):
    """Peaks above `knee` rounded off smoothly (max ~32000); below untouched."""
    a = np.asarray(a, dtype=np.float64)
    room = 32000.0 - knee
    m = np.abs(a) > knee
    a = a.copy()
    a[m] = np.sign(a[m]) * (knee + room * np.tanh((np.abs(a[m]) - knee) / room))
    return np.clip(a, -32767, 32767).astype(np.int16)


def set_level(sound, peak=SOUND_PEAK):
    """A received clip's sound: only its level set (peak to `peak`), nothing
    lifted out of the gaps."""
    a = np.asarray(sound, dtype=np.float64)
    if not len(a):
        return a.astype(np.int16)
    a = a - a.mean()
    pk = float(np.percentile(np.abs(a), 99.5))
    if pk > 30.0:
        a = a * (peak / pk)
    return _soft_top(a)


def play_level(sound):
    """Clip sound for the speaker: at most a light lift (+6 dB), never into
    clipping."""
    a = np.asarray(sound, dtype=np.float64)
    if not len(a):
        return a.astype(np.int16)
    p = float(np.percentile(np.abs(a), 99.5))
    if p > 30.0:
        a = a * min(2.0, 26000.0 / p)
    return _soft_top(a)


def _invert_band(x, fs=FS):
    """Turn the 300-3000 Hz band upside down (f -> 3300 - f). Doing it twice
    gives the sound back (scramble on TX, unscramble on RX)."""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    if n < 16:
        return x
    S = np.fft.rfft(x)
    df = fs / float(n)
    lo, hi = SCRAMBLE_HZ
    K = int(round((lo + hi) / df))
    k = np.arange(int(np.ceil(lo / df)), int(np.floor(hi / df)) + 1)
    k = k[(K - k >= 0) & (K - k < len(S)) & (k < len(S))]
    out = np.zeros_like(S)
    out[k] = np.conj(S[K - k])
    return np.fft.irfft(out, n)


def _speed(x, factor):
    """Play x factor times faster (factor 2: low-passed first, half the samples)."""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    if n < 4:
        return x
    if factor > 1:
        S = np.fft.rfft(x)
        cut = int(len(S) / factor * 0.95)
        S[cut:] = 0
        x = np.fft.irfft(S, n)
    m = max(1, int(round(n / float(factor))))
    return np.interp(np.arange(m) * (n - 1) / float(max(1, m - 1)), np.arange(n), x)


def loud(a):
    """(No longer used on clip sound: it lifted the hiss into a roar each time,
    2026-12-05. Kept for reference.)
    Clip sound made loud (Jase 2026-12-02: it was a whisper): the busy part
    of the sound (95th percentile) driven past full scale, peaks
    rounded off (soft clip) instead of setting the level."""
    a = np.asarray(a, dtype=np.float64)
    if not len(a):
        return a.astype(np.int16)
    a = a - a.mean()
    p = float(np.percentile(np.abs(a), 95))
    if p < 30.0:
        return np.clip(a, -32767, 32767).astype(np.int16)    # silence: leave it
    y = a * min(80.0, 45000.0 / p)        # driven into the soft clip: ~+11 dB on a typical clip
    return (32000.0 * np.tanh(y / 32000.0)).astype(np.int16)


def _peak(a):
    a = np.asarray(a, dtype=np.float64)
    a = a - (a.mean() if len(a) else 0.0)
    pk = float(np.max(np.abs(a))) if len(a) else 0.0
    if pk > 50.0:
        a = a * (SOUND_PEAK / pk)
    return np.clip(a, -32767, 32767).astype(np.int16)


def sound_to_air(sound, spec, fs=FS):
    """The clip's sound (LENGTH s) as it goes on air: LO-FI squeezed, scrambled."""
    sp = as_spec(spec)
    a = fit_sound(sound, sp, fs).astype(np.float64)
    if sp.sound == 'LOFI':
        a = _speed(a, 2.0)
    if sp.scramble:
        a = _invert_band(a, fs)
    a = _peak(a)
    n = int(round(sp.sound_air_s * fs))
    out = np.zeros(n, np.int16)
    out[:min(n, len(a))] = a[:n]
    return out


def sound_from_air(air, spec, fs=FS, speed=1.0):
    """What the receiver cut from the air back to the clip's sound. speed: the
    decoder's line length / nominal (tape slow > 1), undone first so pitch and
    the unscramble line up."""
    sp = as_spec(spec)
    a = np.asarray(air, dtype=np.float64)
    if abs(speed - 1.0) > 0.001:
        a = _speed(a, speed)
    if sp.scramble:
        a = _invert_band(a, fs)
    if sp.sound == 'LOFI':
        a = _speed(a, 0.5)
    return set_level(fit_sound(a, sp, fs))


# ─── encoder ───────────────────────────────────────────────────────────────

class _Tone:
    """Frequency segments -> one phase-continuous sine (sample-exact timing)."""

    def __init__(self, fs):
        self.fs = fs
        self.t = 0.0          # running time in samples (float)
        self.parts = []

    def add(self, freq, ms):
        t1 = self.t + ms * self.fs / 1000.0
        n = int(round(t1)) - int(round(self.t))
        if n > 0:
            self.parts.append(np.full(n, freq, dtype=np.float32))
        self.t = t1

    def add_pixels(self, freqs, ms_each):
        """Many equal-length segments at once (one line of pixels)."""
        edges = np.round(self.t + np.arange(len(freqs) + 1) * ms_each * self.fs / 1000.0).astype(int)
        counts = np.diff(edges)
        self.parts.append(np.repeat(np.asarray(freqs, dtype=np.float32), counts))
        self.t += len(freqs) * ms_each * self.fs / 1000.0

    def render(self, amp=30000.0, block=16384):
        """Rendered a block at a time with the phase carried over, so a 7
        minute clip needs ~20 MB instead of ~150 MB (Pi OOM, 2026-12-02)."""
        parts = self.parts
        total = sum(len(p) for p in parts)
        out = np.empty(total, np.int16)
        k = pos = 0
        ph = 0.0
        w = 2.0 * np.pi / self.fs
        while k < len(parts):
            grp = []
            n = 0
            while k < len(parts) and (n < block or not grp):
                grp.append(parts[k])
                n += len(parts[k])
                k += 1
            f = np.concatenate(grp).astype(np.float64)
            phase = np.cumsum(f)
            phase *= w
            phase += ph
            ph = float(phase[-1]) % (2.0 * np.pi)
            np.sin(phase, out=phase)
            phase *= amp
            out[pos:pos + n] = phase
            pos += n
        self.parts = []
        return out


def _bits(tone, value, n):
    """start bit, n data bits (LSB first, 1100 = 1, 1300 = 0), even parity, stop bit"""
    tone.add(1200, 30)
    par = 0
    for i in range(n):
        bit = (value >> i) & 1
        par ^= bit
        tone.add(1100 if bit else 1300, 30)
    tone.add(1100 if par else 1300, 30)
    tone.add(1200, 30)


def _vis(tone, code):
    tone.add(1900, 300)
    tone.add(1200, 10)
    tone.add(1900, 300)
    _bits(tone, code, 7)


def _px_freq(v):
    return F_BLACK + (F_WHITE - F_BLACK) * (np.asarray(v, dtype=np.float32) / 255.0)


def encode(frames, spec, sound=None, fs=FS, progress=None):
    """frames: list of RGB frames (any size), spec: Spec (or a colour mode for
    SHARP 5 s), sound: the clip's own sound at fs (used when spec.sound).
    Returns int16 audio."""
    sp = as_spec(spec)
    frames = fit_frames(frames, sp)
    w, h = sp.size
    tone = _Tone(fs)
    _vis(tone, VIS[sp.mode])
    _bits(tone, sp.code(), EXT_BITS)
    for k, fr in enumerate(frames):
        y, cr, cb = _ycc(fr)
        for row in range(h):
            tone.add(F_SYNC, SYNC_MS)
            tone.add(F_PORCH, PORCH_MS)
            fy = _px_freq(beacon_pixels(sp, k, row) if row < BEACON_ROWS else y[row])
            tone.add_pixels(fy, PX_MS)
            tone.add(float(fy[-1]), HOLD_MS)
            if sp.mode == MODE_CLR and row % 2 == 1:
                # one chroma line after every second Y line: rows (row-1, row)
                r2 = slice(row - 1, row + 1)
                crl = cr[r2].reshape(2, w // 2, 2).mean(axis=(0, 2))
                cbl = cb[r2].reshape(2, w // 2, 2).mean(axis=(0, 2))
                tone.add(F_SYNC, SYNC_MS)
                tone.add(F_CPORCH, PORCH_MS)
                fc = _px_freq(np.concatenate((crl, cbl)))
                tone.add_pixels(fc, PX_MS)
                tone.add(float(fc[-1]), HOLD_MS)
        if progress:
            progress(k + 1, len(frames))
    if not sp.sound:
        tone.add(1500, TAIL_MS)
        return tone.render()
    tone.add(1900, MARK_HI_MS)
    tone.add(1200, MARK_LO_MS)
    head = tone.render()
    tail = _Tone(fs)
    tail.add(1500, TAIL_MS)
    return np.concatenate((head, sound_to_air(sound, sp, fs), tail.render()))


# ─── ID tone (VIS code) + settings byte reader ────────────────────────────

def _goertzel(seg, freq, fs):
    t = np.arange(len(seg)) / fs
    return abs(np.sum(seg * np.exp(-2j * np.pi * freq * t)))


def read_bits(audio, start_bit, n, fs=FS):
    """Read n data bits + even parity after a start bit beginning at start_bit
    (+-5 ms). Returns the value, or None if parity/levels look wrong."""
    best = None
    for shift_ms in (0.0, -4.0, 4.0):
        bits = []
        ok = True
        for i in range(n + 1):
            c = start_bit + (30.0 * (i + 1) + 15.0 + shift_ms) * fs / 1000.0
            a, b = int(c - 0.009 * fs), int(c + 0.009 * fs)
            if a < 0 or b > len(audio):
                return None
            seg = np.asarray(audio[a:b], dtype=np.float64)
            e1 = _goertzel(seg, 1100, fs)
            e3 = _goertzel(seg, 1300, fs)
            if max(e1, e3) < 1e-6 or max(e1, e3) < 1.6 * min(e1, e3):
                ok = False
            bits.append(1 if e1 > e3 else 0)
        code = sum(b << i for i, b in enumerate(bits[:n]))
        par = 0
        for b in bits[:n]:
            par ^= b
        if ok and par == bits[n]:
            return code
        if best is None and par == bits[n]:
            best = code
    return best


def read_vis_code(audio, start_bit, fs=FS):
    """audio: samples holding the VIS, start_bit: index where the start bit
    begins (+-5 ms). Returns the code or None if parity/levels look wrong."""
    return read_bits(audio, start_bit, 7, fs)


def read_spec(audio, start_bit, mode, fs=FS):
    """The settings byte right after the VIS stop bit (start_bit = where the VIS
    stop bit ends). Returns a Spec, or None for a clip from before the settings
    menu (no settings byte: line 0 starts there)."""
    a = int(start_bit + 5e-3 * fs)
    b = int(start_bit + 25e-3 * fs)
    if a < 0 or b > len(audio):
        return None
    seg = np.asarray(audio[a:b], dtype=np.float64)
    e12 = _goertzel(seg, 1200, fs)
    other = max(_goertzel(seg, f, fs) for f in (1500, 1700, 1900, 2100, 2300))
    if e12 < 1.5 * other:
        return None                     # pixels there, not a start bit
    code = read_bits(audio, start_bit, EXT_BITS, fs)
    if code is None:
        return None
    return Spec.from_code(mode, code)


# ─── decoder ──────────────────────────────────────────────────────────────

def _lowpass(fs, cutoff, taps):
    n = np.arange(taps) - (taps - 1) / 2.0
    h = np.sinc(2 * cutoff / fs * n) * np.hamming(taps)
    return (h / h.sum()).astype(np.float64)


class FastScanDecoder:
    """Feed audio after the ID tone; frames come out line by line.

    spec: Spec (or a colour mode = SHARP 5 s).
    t0: sample index (within what is fed) where line 0's sync starts.
    With SOUND, after the last line it finds the marker and sets sound_at
    (sample index within what was fed where the clip's sound starts); the
    caller cuts the sound from its own unfiltered audio.
    """
    F_MIX = 1900.0
    KEEP_S = 20                       # buffer size; older audio is dropped as lines are done

    def __init__(self, spec, t0=0.0, fs=FS, start_line=0, locked=False):
        """start_line: first line fed (a clip joined half way: a frame's line 0).
        locked: t0 is that line's sync start exactly (no ID tone to lock on)."""
        sp = as_spec(spec)
        self.spec = sp
        self.mode = sp.mode
        self.W, self.H = sp.w, sp.h
        self.n_frames = sp.n_frames
        self.fs = fs
        self.lpf = _lowpass(fs, 1100.0, 17)
        self._tail = np.zeros(len(self.lpf) - 1, dtype=np.complex128)
        self._n = 0                       # samples fed so far
        self._last_z = 0j
        self._buf = np.zeros(int(fs * self.KEEP_S), dtype=np.float32)
        self._mag = np.zeros_like(self._buf)   # signal strength in the band
        self._len = 0                     # valid samples in _buf
        self._shift = 0                   # samples dropped from the front of _buf
        self._ref = None                  # typical line strength while synced
        self.quiet = 0                    # consecutive lines with (almost) no signal
        self._rough = []                  # recent lines' frequency roughness (static test)
        self.max_missed = int(MAX_MISSED_S * 1000.0 / sp.line_ms)
        self.L = sp.line_ms * fs / 1000.0  # line length (samples), tracked
        self.L_nom = self.L
        self.next_pred = float(t0)        # predicted sync start of the next line
        self.first = not locked
        self._first_tries = 0
        self.line = int(start_line)       # next line index
        self.start_line = self.line
        self.beacons = 1 if locked else 0  # frame beacons read (row 0 = data, not picture);
                                           # a joined clip was found by its beacons
        self.total = sp.total_lines()
        self.lpf_delay = (len(self.lpf) - 1) / 2.0
        N, H_, W_ = self.n_frames, self.H, self.W
        self.frames = np.zeros((N, H_, W_, 3), dtype=np.uint8)
        self._y = np.zeros((N, H_, W_), dtype=np.float32)
        self._cr = np.full((N, H_ // 2, W_ // 2), 128.0, dtype=np.float32)
        self._cb = np.full((N, H_ // 2, W_ // 2), 128.0, dtype=np.float32)
        self.good_syncs = 0
        self.missed = 0                   # consecutive lines without a sync
        self.frames_done = 0              # complete frames
        self.lines_done = False           # all picture lines in
        self.done = False
        self.lost = False                 # signal gone before the end
        self.sound_at = None              # (fed-sample index) start of the clip's sound
        self.sound_len = int(round(sp.sound_air_s * fs))   # samples on air
        self._snd_from = None
        self.speed = 1.0                  # sender/tape speed (line length found / nominal)

    # front end: complex mix to 1900 Hz, low-pass, instantaneous frequency
    def _demod(self, x):
        n = np.arange(self._n, self._n + len(x))
        z = np.asarray(x, dtype=np.float64) * np.exp(-2j * np.pi * self.F_MIX * n / self.fs)
        zz = np.concatenate((self._tail, z))
        y = np.convolve(zz, self.lpf, mode='valid')
        self._tail = zz[-(len(self.lpf) - 1):]
        prev = np.concatenate(([self._last_z], y[:-1]))
        self._last_z = y[-1] if len(y) else self._last_z
        f = self.F_MIX + np.angle(y * np.conj(prev)) * self.fs / (2 * np.pi)
        self._n += len(x)
        return f.astype(np.float32), np.abs(y).astype(np.float32)

    def _make_room(self, n):
        """Drop audio no longer needed (a 15 s clip is up to ~6.5 minutes of
        audio: the Pi Zero can't keep it all)."""
        keep_from = int(min(self.next_pred, self._snd_from if self._snd_from is not None
                            else self.next_pred) - 2 * self.L - 0.1 * self.fs)
        drop = max(0, min(keep_from, self._len))
        if drop > 0:
            self._buf[:self._len - drop] = self._buf[drop:self._len]
            self._mag[:self._len - drop] = self._mag[drop:self._len]
            self._len -= drop
            self._shift += drop
            self.next_pred -= drop
            if self._snd_from is not None:
                self._snd_from -= drop
        if self._len + n > len(self._buf):
            grow = np.zeros(self._len + n - len(self._buf) + 2 * self.fs, np.float32)
            self._buf = np.concatenate((self._buf, grow))
            self._mag = np.concatenate((self._mag, grow))

    def feed(self, samples):
        """Returns list of (frame, row_kind, row) for every line decoded."""
        if self.done or samples is None or len(samples) == 0:
            return []
        f, mag = self._demod(samples)
        if self._len + len(f) > len(self._buf):
            self._make_room(len(f))
        self._buf[self._len:self._len + len(f)] = f
        self._mag[self._len:self._len + len(f)] = mag
        self._len += len(f)
        out = []
        D = self.lpf_delay
        while not self.lines_done:
            # after a few lines without a sync, look further out to win lock back
            # (mic/speaker audio smears the short sync pulses, 2026-12-02)
            wide = self.missed >= 4
            win = (40.0e-3 * self.fs if self.first else
                   (0.45 * self.L if wide else 4.0e-3 * self.fs))
            end_needed = self.next_pred + D + win + self.L
            if end_needed >= self._len:
                break
            # signal strength of this line: silence (sender stopped) must not
            # throw up false syncs from noise
            a0 = int(self.next_pred + D)
            lvl = float(np.median(self._mag[max(0, a0):a0 + int(self.L)]))
            seg = self._buf[max(0, a0):a0 + int(self.L)]
            if len(seg) > 2:
                self._rough.append(float(np.median(np.abs(np.diff(seg)))))
                if len(self._rough) > ROUGH_AVG:
                    del self._rough[0]
            static = (len(self._rough) >= ROUGH_AVG // 2
                      and sum(self._rough) / len(self._rough) > NOISE_ROUGH)
            # quiet = sender gone: plain static, or (almost) nothing at all. A
            # weak but clean signal (phone further from the mic) keeps going
            quiet = (not self.first and self._ref is not None
                     and (lvl < 0.02 * self._ref or static))
            if self.first:
                pos = self._find_first(self.next_pred + D)
            elif quiet:
                pos = None
            else:
                pos = self._find_sync(self.next_pred + D, win, strict=wide)
            self.quiet = self.quiet + 1 if quiet else 0
            if pos is not None:
                start = pos - D
                if not self.first:
                    err = start - self.next_pred
                    if wide:
                        # re-lock: jump to the sync found, keep the speed
                        start = self.next_pred + err
                    else:
                        # phase follows quickly, speed slowly (sender clock off by up to ~1-2 %)
                        self.L += 0.03 * err
                        self.L = min(self.L_nom * 1.03, max(self.L_nom * 0.97, self.L))
                        start = self.next_pred + 0.6 * err
                self.first = False
                self._ref = lvl if self._ref is None else 0.95 * self._ref + 0.05 * lvl
                self.good_syncs += 1
                self.missed = 0
            elif self.first:
                # line 0 not found yet: look a little further on (no line used up)
                self._first_tries += 1
                self.next_pred += 10e-3 * self.fs
                if self._first_tries > 40:
                    self.done = self.lost = self.lines_done = True
                continue
            else:
                start = self.next_pred
                self.missed += 1
            out.append(self._decode_line(start + D))
            self.next_pred = start + self.L
            self.line += 1
            if self.line >= self.total:
                self.lines_done = True
                if self.sound_len:
                    self._snd_from = self.next_pred        # the marker starts here
                else:
                    self.done = True
            elif self.good_syncs > 0 and (self.missed > self.max_missed or self.quiet > QUIET_LINES):
                # no sync for 20 s, or ~2 s of silence/static: the sender has stopped
                self.done = self.lost = self.lines_done = True
        if self.lines_done and not self.done:
            self._sound_step()
        return out

    def _sound_step(self):
        """After the last line: find the marker's 1900 -> 1200 Hz drop, then
        wait until the sound is all in."""
        D = self.lpf_delay
        fs = self.fs
        if self.sound_at is None:
            p = self._snd_from + D
            want = p + MARK_HI_MS * fs / 1000.0
            a = int(want - 0.18 * fs)
            b = int(want + 0.18 * fs)
            w = int(0.02 * fs)
            if b + w >= self._len:
                return
            a = max(w, a)
            c = np.concatenate(([0.0], np.cumsum(self._buf[a - w:b + w].astype(np.float64))))
            idx = np.arange(a, b)
            j = idx - (a - w)
            before = (c[j] - c[j - w]) / w
            after = (c[j + w] - c[j]) / w
            score = before - after
            ok = (before > 1700.0) & (after < 1400.0)
            if not ok.any():
                print("[FASTSCAN] sound marker not found")
                self.done = True
                return
            score[~ok] = -1e9
            edge = idx[int(np.argmax(score))]
            start = edge - D + MARK_LO_MS * fs / 1000.0
            self.sound_at = int(round(self._shift + start))
            # a tape running slow/fast stretches the sound as it did the lines
            self.speed = self.L / self.L_nom
            self.sound_len = int(round(self.spec.sound_air_s * fs * self.speed))
            self._snd_from = start
        end = self._snd_from + self.sound_len + 0.05 * fs + D
        if end <= self._len:
            self.done = True

    @property
    def freq(self):
        return self._buf[:self._len]

    def _find_first(self, centre):
        """Line 0: the header bits, stop bit and first sync are all below 1350 Hz,
        so line 0's sync ends at the first rise to the porch near the expected
        spot (the ID tone's timing is only good to ~5 ms)."""
        a = int(max(0, centre - 40e-3 * self.fs))
        b = int(min(self._len - 8, centre + 12e-3 * self.fs))
        if b <= a:
            return None
        seg = self._buf[a:b + 8]
        ns = int(round(SYNC_MS * self.fs / 1000.0))
        low = seg < 1350.0
        want = centre - a + ns          # where the sync should end
        best = None
        for i in range(ns, b - a):
            if not low[i] and low[i - 1] and not low[i + 1:i + 4].any() \
                    and low[i - ns:i].mean() > 0.8:
                if best is None or abs(i - want) < abs(best - want):
                    best = i
        if best is None:
            return None
        # crossing sits ~half way up the filtered rise: back off a little
        return a + best - SYNC_MS * self.fs / 1000.0 - 1.0

    def _find_sync(self, centre, win, strict=False):
        """Start of the 1200 Hz sync pulse near centre, or None.

        Soft score: 1200 Hz counts fully, 1500 Hz (porch/black) not at all, so a
        sync blurred by a speaker and mic still stands out (2026-12-02)."""
        a = int(max(0, centre - win))
        ns = int(round(SYNC_MS * self.fs / 1000.0))
        b = int(min(self._len - ns - 1, centre + win))
        if b <= a:
            return None
        seg = self._buf[a:b + ns]
        ind = np.clip((1450.0 - seg) / 200.0, 0.0, 1.0).astype(np.float32)
        c = np.concatenate(([0.0], np.cumsum(ind)))
        box = c[ns:] - c[:-ns]                      # low samples in a sync-long window
        # prefer windows followed by porch/pixels (>1400), i.e. the sync's real end
        k = min(3, ns)
        hi = (seg >= 1400.0).astype(np.float32)
        ch = np.concatenate(([0.0], np.cumsum(hi)))
        idx = np.arange(len(box))
        j = np.minimum(idx + ns + k, len(seg))
        after = ch[j] - ch[np.minimum(idx + ns, len(seg))]
        score = box + 0.5 * after
        m = score.max()
        if box[np.argmax(score)] < (0.6 if strict else 0.45) * ns:
            return None
        best = np.flatnonzero(score >= m - 0.25)
        return a + float(best[len(best) // 2])

    def _px(self, start, first_ms, n, each_ms):
        """Mean frequency of n slots (each_ms long) starting first_ms after start."""
        r = self.fs / 1000.0 * (self.L / self.L_nom)
        edges = start + (first_ms + np.arange(n + 1) * each_ms) * r
        # average 4 points inside each slot (own slot only: no smoothing across pixels)
        pts = edges[:-1, None] + (np.arange(4)[None, :] + 0.5) / 4.0 * np.diff(edges)[:, None]
        p = np.clip(pts.ravel(), 0, self._len - 2)
        i0 = p.astype(np.int64)
        fr = p - i0
        f = self._buf[i0] * (1 - fr) + self._buf[i0 + 1] * fr
        v = f.reshape(n, 4).mean(1)
        return np.clip((v - F_BLACK) / (F_WHITE - F_BLACK) * 255.0, 0, 255)

    def _decode_line(self, s):
        lpf = self.spec.lines_per_frame()
        W_ = self.W
        fr, k = divmod(self.line, lpf)
        if self.mode == MODE_BW:
            row = k
            v = self._px(s, SYNC_MS + PORCH_MS, W_, PX_MS)
            self._y[fr, row] = v
            self._row_beacon(fr, row, v)
            self.frames[fr, row] = self._y[fr, row][:, None].astype(np.uint8)
            if row == BEACON_ROWS and self.beacons:
                self.frames[fr, :BEACON_ROWS] = self.frames[fr, BEACON_ROWS]
            kind = 'y'
        else:
            # Y0 Y1 C0 Y2 Y3 C1 ...
            grp, j = divmod(k, 3)
            if j < 2:
                row = grp * 2 + j
                self._y[fr, row] = self._px(s, SYNC_MS + PORCH_MS, W_, PX_MS)
                self._row_beacon(fr, row, self._y[fr, row])
                kind = 'y'
            else:
                row = grp
                c = self._px(s, SYNC_MS + PORCH_MS, W_, PX_MS)
                self._cr[fr, row] = c[:W_ // 2]
                self._cb[fr, row] = c[W_ // 2:]
                kind = 'c'
            rows = slice(grp * 2, grp * 2 + 2)
            cr = np.repeat(np.repeat(self._cr[fr, grp:grp + 1], 2, 0), 2, 1)
            cb = np.repeat(np.repeat(self._cb[fr, grp:grp + 1], 2, 0), 2, 1)
            self.frames[fr, rows] = _rgb(self._y[fr, rows], cr, cb)
        if k == lpf - 1:
            self.frames_done = fr + 1
        return fr, kind, row

    def _row_beacon(self, fr, row, v):
        """Rows 0-1 are the frame beacon: count it; row 2 then stands in."""
        if row == BEACON_ROWS - 1:
            got = read_beacon(beacon_slots(self._y[fr, 0], self._y[fr, 1]))
            if got is not None and got[0] == self.spec and got[1] == fr:
                if not self.beacons and fr > 0:
                    # frames before the first clean beacon: their top was data too
                    for r in range(BEACON_ROWS):
                        self._y[:fr, r] = self._y[:fr, BEACON_ROWS]
                        self.frames[:fr, r] = self.frames[:fr, BEACON_ROWS]
                self.beacons += 1
        elif row == BEACON_ROWS and self.beacons:
            self._y[fr, :BEACON_ROWS] = self._y[fr, BEACON_ROWS]
            if self.mode == MODE_CLR:
                # rows 0-1 share chroma line 0, already in: redraw them now
                cr = np.repeat(np.repeat(self._cr[fr, 0:1], 2, 0), 2, 1)
                cb = np.repeat(np.repeat(self._cb[fr, 0:1], 2, 0), 2, 1)
                self.frames[fr, 0:2] = _rgb(self._y[fr, 0:2], cr, cb)

    def current_frame(self):
        return min(self.n_frames - 1, self.line // self.spec.lines_per_frame())

    def clip(self):
        """Frames received so far (complete ones, plus the one in progress).
        A clip joined half way shows its first received frame until then."""
        lpf = self.spec.lines_per_frame()
        n = min(self.n_frames, self.line // lpf + (0 if self.lines_done else 1))
        first = min(self.start_line // lpf, max(0, n - 1))
        return [self.frames[max(i, first)].copy() for i in range(max(1, n))]


class _BeaconProbe(FastScanDecoder):
    """A decoder that only follows the lines and reads each one as a possible
    frame beacon (used by FastScanJoiner; no pictures kept)."""

    def __init__(self, quality, t0, fs=FS):
        super().__init__(Spec(MODE_BW, quality, MIN_LEN), t0=t0, fs=fs)
        self.total = 10 ** 9
        self.q = quality
        self.hits = []        # (line, Spec, frame, sync start counted in what was fed)

    def _decode_line(self, s):
        v = self._px(s, SYNC_MS + PORCH_MS, self.W, PX_MS)
        prev = getattr(self, '_prev', None)
        self._prev = (v, self._shift + s - self.lpf_delay)
        if prev is not None:
            got = read_beacon(beacon_slots(prev[0], v))
            if got is not None and got[0].quality == self.q:
                self.hits.append((self.line - 1, got[0], got[1], prev[1]))
        return 0, 'y', 0


class FastScanJoiner:
    """Listens while no clip is coming in and finds a clip already under way
    (Jase, 2026-12-04): the line rhythm of the sync pulses gives the line
    length, then a probe decoder follows the lines until two frame beacons
    agree (same settings, frame numbers matching the lines between them).

    feed(samples) with every RX block; returns None, or (spec, frame, at):
    the clip's settings and the frame whose line 0 sync starts at sample `at`
    (counted in everything fed). Start FastScanDecoder(spec, t0, start_line=
    frame * spec.lines_per_frame()) on audio() from just before `at`
    (audio() begins at sample audio_start()).
    """
    KEEP_S = 12.0          # audio kept
    FOLD_S = 1.5           # rhythm search window
    EVERY_S = 1.0          # how often to look for a rhythm
    LOCK = 3.0             # rhythm score needed (static stays under ~2.2)
    PROBE_S = 25.0         # give a probe this long to find two beacons
    SPEEDS = np.arange(-0.03, 0.0301, 0.0025)   # sender/tape speed error tried

    def __init__(self, fs=FS):
        self.fs = fs
        self.lpf = _lowpass(fs, 1100.0, 17)
        self.D = (len(self.lpf) - 1) / 2.0
        self.reset()

    def reset(self):
        self._x = np.zeros(0, np.int16)     # band-passed audio (for a decoder)
        self._f = np.zeros(0, np.float32)   # demodulated frequency, same samples
        self._n = 0                         # samples fed in all
        self._tail = np.zeros(len(self.lpf) - 1, dtype=np.complex128)
        self._last_z = 0j
        self._next_look = self.FOLD_S
        self.probe = None
        self._probe_base = 0
        self._probe_until = 0

    def audio_start(self):
        return self._n - len(self._x)

    def audio(self):
        return self._x

    def _demod(self, x):
        n = np.arange(self._n, self._n + len(x))
        z = np.asarray(x, dtype=np.float64) * np.exp(-2j * np.pi * 1900.0 * n / self.fs)
        zz = np.concatenate((self._tail, z))
        y = np.convolve(zz, self.lpf, mode='valid')
        self._tail = zz[-(len(self.lpf) - 1):]
        prev = np.concatenate(([self._last_z], y[:-1]))
        if len(y):
            self._last_z = y[-1]
        return (1900.0 + np.angle(y * np.conj(prev)) * self.fs / (2 * np.pi)).astype(np.float32)

    def feed(self, samples):
        if samples is None or len(samples) == 0:
            return None
        x = np.asarray(samples, dtype=np.int16)
        keep = int(self.KEEP_S * self.fs)
        self._x = np.concatenate((self._x, x))[-keep:]
        if self.probe is not None:
            self._n += len(x)
            self.probe.feed(x)
            got = self._pair()
            if got is not None:
                self.probe = None
                return got
            if self.probe.done or self._n > self._probe_until:
                self.probe = None
                self._f = np.zeros(0, np.float32)    # look afresh
                self._next_look = self._n / self.fs + self.FOLD_S
            return None
        f = self._demod(x)
        self._n += len(x)
        self._f = np.concatenate((self._f, f))[-int(self.FOLD_S * self.fs):]
        if self._n / self.fs < self._next_look:
            return None
        self._next_look = self._n / self.fs + self.EVERY_S
        return self._look()

    def _rhythm(self, ind):
        # fold the "sync-ness" of the samples over each possible line length,
        # in 4-sample steps (the Pi Zero does this every second while idle)
        n4 = len(ind) // 4
        ind4 = ind[:n4 * 4].reshape(n4, 4).sum(1)
        t4 = np.arange(n4) * 4.0 + 1.5
        best = None
        for q in QUALITIES:
            L0 = Spec(MODE_BW, q).line_ms * self.fs / 1000.0
            nb = int(L0 // 4)
            for e in self.SPEEDS:
                L = L0 * (1.0 + e)
                pos = t4 % L
                b = np.minimum((pos * nb / L).astype(np.int64), nb - 1)
                fold = np.bincount(b, weights=ind4, minlength=nb)
                w = fold + np.roll(fold, -1) + np.roll(fold, -2) + np.roll(fold, -3)
                k = int(np.argmax(w))
                score = w[k] / (4.0 * fold.mean() + 1e-9)
                if best is None or score > best[0]:
                    best = (score, q, L, k * L / nb)
        return best

    def _look(self):
        f = self._f
        nf = int(self.FOLD_S * self.fs)
        if len(f) < nf:
            return None
        ind = np.clip((1450.0 - f) / 200.0, 0.0, 1.0)
        # cheap checks first: plain static, silence, no low tones -> nothing
        if (float(np.median(np.abs(np.diff(f)))) > NOISE_ROUGH
                or not 0.02 < float(ind.mean()) < 0.5):
            return None
        r = self._rhythm(ind)
        if r is None or r[0] < self.LOCK:
            return None
        _, q, L, phase = r
        # a probe decoder from the start of the kept audio, first sync near
        # the rhythm's phase (f[0] is input sample len(f) back, delayed by D)
        x = self._x
        start_in_x = len(x) - len(f)
        t0 = start_in_x + phase - self.D
        while t0 - L > 0:
            t0 -= L                          # back to the oldest line kept
        self.probe = _BeaconProbe(q, t0=t0, fs=self.fs)
        self._probe_base = self.audio_start()
        self._probe_until = self._n + int(self.PROBE_S * self.fs)
        self.probe.feed(x)
        return self._pair()

    def _pair(self):
        hits = self.probe.hits
        for i in range(len(hits) - 1):
            li, si, fi, pi = hits[i]
            for j in range(i + 1, len(hits)):
                lj, sj, fj, pj = hits[j]
                if si == sj and fj > fi and lj - li == (fj - fi) * si.lines_per_frame():
                    # start from the earlier frame if its audio is still kept
                    at_i = self._probe_base + int(round(pi))
                    if at_i - int(0.1 * self.fs) >= self.audio_start():
                        return si, fi, at_i
                    return sj, fj, self._probe_base + int(round(pj))
        if len(hits) > 40:
            del hits[:-40]
        return None


# ─── files: GIF (the picture) + WAV beside it (the sound, if any) ─────────

def save_gif(frames, path, fps=CLIP_FPS):
    from PIL import Image
    imgs = [Image.fromarray(np.asarray(f, dtype=np.uint8)) for f in frames]
    imgs = [im.convert('P', palette=Image.ADAPTIVE, colors=256) for im in imgs]
    tmp = str(path) + '.tmp'
    with open(tmp, 'wb') as fh:
        imgs[0].save(fh, format='GIF', save_all=True, append_images=imgs[1:],
                     duration=int(round(1000.0 / fps)), loop=0, optimize=False)
        _sync(fh)
    _commit(tmp, path)


def _sync(fh):
    """Push a file's bytes to the SD card before it is renamed into place.
    Without this a power cut soon after saving left 0-byte clips (2026-12-02)."""
    fh.flush()
    os.fsync(fh.fileno())


def _commit(tmp, path):
    os.replace(tmp, str(path))
    try:                                  # make the rename itself stick too
        d = os.open(os.path.dirname(os.path.abspath(str(path))), os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    except (OSError, AttributeError):
        pass                              # (Windows test runs)


def load_gif(path, with_fps=False):
    """Frames of a stored clip (with_fps: (frames, fps))."""
    from PIL import Image, ImageSequence
    raw = []
    with Image.open(str(path)) as im:          # (closed after: lets albums be renamed)
        for f in ImageSequence.Iterator(im):
            raw.append((np.array(f.convert('RGB')), int(f.info.get('duration', 100) or 100)))
    # GIF writers merge identical frames into one longer frame: unmerge by
    # the shortest frame (= 1 / the clip's fps)
    step = min(d for _, d in raw) if raw else 100
    fps = min((5, 10, 20), key=lambda r: abs(1000.0 / r - step))
    step = 1000.0 / fps
    out = []
    for a, d in raw:
        out.extend([a] * max(1, int(round(d / step))))
    return (out, fps) if with_fps else out


def sound_path(gif_path):
    return os.path.splitext(str(gif_path))[0] + '.wav'


def save_sound(gif_path, samples, fs=FS):
    p = sound_path(gif_path)
    with open(p + '.tmp', 'wb') as fh:
        with wave.open(fh, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(fs)
            wf.writeframes(np.asarray(samples, dtype=np.int16).tobytes())
        _sync(fh)
    _commit(p + '.tmp', p)


def load_sound(gif_path):
    p = sound_path(gif_path)
    if not os.path.isfile(p):
        return None
    try:
        with wave.open(p, 'rb') as wf:
            return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).copy()
    except Exception:
        return None


def clip_name(tag, mode):
    """clip_SENT_FSBW_20261202_134500.gif"""
    return f"clip_{tag}_{SHORT[mode]}_{time.strftime('%Y%m%d_%H%M%S')}.gif"


def parse_name(name):
    """(tag, mode) from a clip file name, or (None, None)."""
    parts = os.path.basename(str(name)).split('_')
    if len(parts) >= 3 and parts[0] == 'clip':
        return parts[1], MODE_FROM_SHORT.get(parts[2])
    return None, None


def make_test_clip(photo_path, out_path, mode=MODE_CLR):
    """Stored test clip for when no camera is fitted: a slow zoom/pan over a photo."""
    from PIL import Image
    src = np.array(Image.open(str(photo_path)).convert('RGB'))
    h, w = src.shape[:2]
    frames = []
    for i in range(N_FRAMES):
        t = i / (N_FRAMES - 1)
        z = 1.0 - 0.45 * t                       # zoom in
        cw, ch = int(w * z), int(h * z)
        cw = min(cw, ch * 4 // 3)
        ch = cw * 3 // 4
        x = int((w - cw) * (0.5 + 0.35 * math.sin(t * math.pi * 1.5)))
        y = int((h - ch) * (0.5 - 0.3 * t))
        frames.append(shrink(src[y:y + ch, x:x + cw], mode))
    save_gif(frames, out_path)
    return frames
