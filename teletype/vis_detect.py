"""
SSTV VIS header detector (cheap enough to run beside a text decoder).

Every SSTV picture starts with a calibration header:
    1900 Hz leader 300 ms, 1200 Hz break 10 ms, 1900 Hz leader 300 ms,
    1200 Hz start bit 30 ms, 8 data bits (1100 / 1300 Hz, 30 ms each), 1200 stop.
We look at 5 ms frames, label each one by its loudest tone (or '.' when no
tone clearly dominates) and match leader / break / leader / start bit.
"""
import re
import numpy as np


class VISDetector:
    FRAME_MS = 5.0
    # With 5 ms frames the three low tones (1100/1200/1300) blur together,
    # which is fine: we only need "leader" (1900) versus "low tone".
    TONES = {'L': 1900.0, 'B': 1200.0}
    # leader (>=150 ms), short break, leader (>=150 ms), start bit (>=15 ms)
    _PATTERN = re.compile(r'L{30,}[^L]{0,3}B{1,4}[^L]{0,3}L{30,}[^LB]{0,3}(B{3,})')
    VIS_AFTER_START_MS = 300.0     # start bit + 8 bits + stop bit

    def __init__(self, sample_rate, min_rms=60.0):
        self.fs = sample_rate
        self.n = int(round(sample_rate * self.FRAME_MS / 1000.0))
        t = np.arange(self.n) / sample_rate
        win = np.hanning(self.n + 2)[1:-1]
        self.keys = list(self.TONES.keys())
        self.basis = np.array([win * np.exp(-2j * np.pi * f * t) for f in self.TONES.values()])
        self.win2 = win ** 2
        # a pure tone gives |sum(w x e)|^2 = c * sum((w x)^2)
        self.c = win.sum() ** 2 / (2.0 * self.win2.sum())
        self.min_e = (min_rms ** 2) * self.win2.sum()
        self.buf = np.zeros(0, dtype=np.float32)
        self.labels = ''
        self.cooldown = 0
        self.frames = 0            # frames labelled so far
        self.line0_sample = None   # sample index where the picture's first line starts

    def reset(self):
        self.buf = np.zeros(0, dtype=np.float32)
        self.labels = ''

    def process(self, x):
        """Feed samples. Returns True once when a VIS header has just ended."""
        x = np.asarray(x, dtype=np.float32)
        self.buf = np.concatenate((self.buf, x))
        nf = len(self.buf) // self.n
        if nf == 0:
            return False
        fr = self.buf[:nf * self.n].reshape(nf, self.n)
        self.buf = self.buf[nf * self.n:]
        tone_p = np.abs(fr @ self.basis.T) ** 2                       # [nf, tones]
        energy = (fr * fr) @ self.win2 + 1e-9
        best = np.argmax(tone_p, axis=1)
        frac = tone_p[np.arange(nf), best] / (self.c * energy)
        lab = ''.join(self.keys[b] if (f > 0.6 and e > self.min_e) else '.'
                      for b, f, e in zip(best, frac, energy))
        self.frames += nf
        self.labels = (self.labels + lab)[-260:]
        if self.cooldown > 0:
            self.cooldown -= nf
            return False
        m = self._PATTERN.search(self.labels)
        if m:
            first = self.frames - len(self.labels) + m.start(1)
            self.line0_sample = (first * self.n
                                 + int(self.fs * self.VIS_AFTER_START_MS / 1000.0))
            self.labels = ''
            self.cooldown = int(2000 / self.FRAME_MS)
            return True
        return False
