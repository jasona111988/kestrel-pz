"""
Text-over-audio modems for the Atlas Teletype program: Contestia, Olivia, MFSK16.

The transmit side follows fldigi's encoders (Pawel Jalocha's MFSK/Olivia code in
fldigi's src/include/jalocha/pj_mfsk.h, and fldigi's src/mfsk/) so a normal
fldigi station should be able to read what Atlas sends. The receivers are our
own, written for numpy on a Pi Zero 2W (no fldigi code runs here).

All modems work at 8000 Hz internally. Use Resampler to go to/from the sound
card or SSTV rate (11025 Hz).

Usage:
    m = make_modem('CONTESTIA')
    audio = m.encode("HELLO")             # float32, 8000 Hz, peak ~0.9
    rx = m.make_decoder()
    text = rx.process(samples_8k)          # returns newly decoded text ('' if none)
"""
import math
import random
import numpy as np

FS = 8000
CENTER_FREQ = 1500.0

MODE_NAMES = ["CONTESTIA", "OLIVIA", "MFSK16"]

# Submodes (tones / bandwidth). 8 tones over 500 Hz is a common fldigi setting,
# wide enough that cassette/phone speed wobble does not smear the tones.
OLIVIA_TONES, OLIVIA_BW = 8, 500
CONTESTIA_TONES, CONTESTIA_BW = 8, 500


# ─── helpers ───────────────────────────────────────────────────────────────

class Resampler:
    """Streaming linear-interpolation resampler (keeps phase across chunks).
    Fine for our signals, which are band-limited well below both Nyquists."""

    def __init__(self, in_rate, out_rate):
        self.ratio = in_rate / float(out_rate)   # input samples per output sample
        self.pos = 0.0
        self.prev = 0.0

    def process(self, x):
        x = np.asarray(x, dtype=np.float32)
        if len(x) == 0:
            return np.zeros(0, dtype=np.float32)
        ext = np.concatenate(([self.prev], x))        # ext[0] is sample -1
        # output positions are relative to ext index 1 (= x[0])
        n_out = int(math.floor((len(x) - 1 - self.pos) / self.ratio)) + 1
        if n_out <= 0:
            self.pos -= len(x)
            self.prev = float(x[-1])
            return np.zeros(0, dtype=np.float32)
        p = self.pos + self.ratio * np.arange(n_out) + 1.0
        i0 = np.floor(p).astype(np.int64)
        fr = (p - i0).astype(np.float32)
        i1 = np.minimum(i0 + 1, len(ext) - 1)
        y = ext[i0] * (1.0 - fr) + ext[i1] * fr
        self.pos = self.pos + self.ratio * n_out - len(x)
        self.prev = float(x[-1])
        return y.astype(np.float32)


def resample(x, in_rate, out_rate):
    return Resampler(in_rate, out_rate).process(x)


def _fht(a):
    """fldigi's forward Fast Hadamard Transform along the last axis."""
    a = np.array(a, dtype=np.float32, copy=True)
    n = a.shape[-1]
    step = 1
    while step < n:
        v = a.reshape(a.shape[:-1] + (n // (2 * step), 2, step))
        b1 = v[..., 0, :].copy()
        b2 = v[..., 1, :].copy()
        v[..., 0, :] = b2 + b1
        v[..., 1, :] = b2 - b1
        step *= 2
    return a


def _ifht(a):
    """fldigi's inverse Fast Hadamard Transform (1-D, ints)."""
    a = list(a)
    n = len(a)
    step = n // 2
    while step:
        for ptr in range(0, n, 2 * step):
            for p2 in range(ptr, ptr + step):
                b1, b2 = a[p2], a[p2 + step]
                a[p2], a[p2 + step] = b1 - b2, b1 + b2
        step //= 2
    return a


def _gray(x):
    return x ^ (x >> 1)


def _ungray(g):
    g ^= g >> 4
    g ^= g >> 2
    g ^= g >> 1
    return g


# ═══════════════════════════════════════════════════════════════════════════
# OLIVIA / CONTESTIA
# ═══════════════════════════════════════════════════════════════════════════

class OliviaModem:
    def __init__(self, contestia=False, tones=8, bandwidth=500, center=CENTER_FREQ):
        self.contestia = contestia
        self.name = "CONTESTIA" if contestia else "OLIVIA"
        self.tones = tones
        self.bps = int(round(math.log2(tones)))          # bits per symbol
        self.bandwidth = bandwidth
        self.bpc = 6 if contestia else 7                  # bits per character
        self.spb = 1 << (self.bpc - 1)                    # symbols per block
        self.code = 0xEDB88320 if contestia else 0xE257E6D0291574EC
        self.nshift = 5 if contestia else 13
        lb = int(round(math.log2(bandwidth / 125)))
        self.L = 1 << (self.bps + 7 - lb)                 # symbol (FFT) length
        self.sep = self.L // 2                            # symbol spacing
        if contestia:
            fcm = (center - bandwidth / 2.0) / 500.0
        else:
            fcm = (center - bandwidth * (1.0 - 0.5 / tones) / 2.0) / 500.0
        self.first_carrier = int((self.L // 16) * fcm) + 1  # in FFT bins
        self.center = center
        # scrambling sign table: sign[f][j]
        sw = self.spb - 1
        self._scr = np.ones((self.bps, self.spb), dtype=np.float32)
        for f in range(self.bps):
            cb = (f * self.nshift) & sw
            for j in range(self.spb):
                if (self.code >> cb) & 1:
                    self._scr[f, j] = -1.0
                cb = (cb + 1) & sw

    # ── characters ──
    def _char_code(self, c):
        c = ord(c) if isinstance(c, str) else int(c)
        if not self.contestia:
            return c & 127
        if ord('a') <= c <= ord('z'):
            c -= 32
        if c == 32:
            return 59
        if c == 13:
            return 60
        if c == 10 or c == 0:
            return 0
        if 33 <= c <= 90:
            return c - 32
        if c == 8:
            return 61
        return ord('?') - 32

    def _code_char(self, code):
        if not self.contestia:
            return code
        if code == 0:
            return 0
        if code == 59:
            return 32
        if code == 60:
            return 13
        if code == 61:
            return 8
        return code + 32

    def charset_filter(self, text):
        """What will actually arrive: Contestia is capitals/digits/punctuation."""
        if not self.contestia:
            return text
        out = []
        for ch in text:
            c = self._code_char(self._char_code(ch))
            out.append('\n' if c == 13 else (chr(c) if c else ''))
        return ''.join(out)

    # ── encoder (identical to fldigi's MFSK_Encoder) ──
    def _encode_block(self, chars):
        out = [0] * self.spb
        for f in range(self.bps):
            code = self._char_code(chars[f]) if f < len(chars) else 0
            buf = [0] * self.spb
            if code < self.spb:
                buf[code] = 1
            else:
                buf[code - self.spb] = -1
            buf = _ifht(buf)
            for j in range(self.spb):
                if self._scr[f, j] < 0:
                    buf[j] = -buf[j]
            rot = 0
            for j in range(self.spb):
                if buf[j] < 0:
                    bit = f + rot
                    if bit >= self.bps:
                        bit -= self.bps
                    out[j] |= 1 << bit
                rot += 1
                if rot >= self.bps:
                    rot -= self.bps
        return out

    # Idle (NUL) blocks before and after the text. Other receivers (fldigi,
    # AndFlmsg) need a few blocks to sync: with only ~1 s of lead-in Jase's
    # phone lost the first word (2026-11-28); tested 1.5 s (fails), 2 s (ok).
    LEAD_SECONDS = 2.5      # 2 s was the shortest Jase's phone decoded fully (1.5 s lost the start)
    TAIL_SECONDS = 1.0

    def encode(self, text, lead_blocks=None, tail_blocks=None, preamble=True):
        """Text -> float32 audio at 8000 Hz."""
        block_s = self.spb * self.sep / float(FS)
        if lead_blocks is None:
            lead_blocks = max(2, int(math.ceil(self.LEAD_SECONDS / block_s)))
        if tail_blocks is None:
            tail_blocks = max(1, int(math.ceil(self.TAIL_SECONDS / block_s)))
        text = text.replace('\n', '\r')
        chars = [0] * (self.bps * lead_blocks) + [ord(c) for c in text] + [0] * (self.bps * tail_blocks)
        while len(chars) % self.bps:
            chars.append(0)
        symbols = []
        for i in range(0, len(chars), self.bps):
            symbols.extend(self._encode_block(chars[i:i + self.bps]))

        L, sep = self.L, self.sep
        n = np.arange(L)
        shape = (1.0 - np.cos(2 * np.pi * n / L)).astype(np.float32)
        out = np.zeros(len(symbols) * sep + L, dtype=np.float32)
        phase = 0
        mask = L - 1
        for k, s in enumerate(symbols):
            freq = self.first_carrier + 2 * _gray(s)
            phase = (phase + freq * (sep // 2 - L // 2)) & mask
            ph = (phase + freq * n) & mask
            out[k * sep:k * sep + L] += np.cos(2 * np.pi * ph / L).astype(np.float32) * shape
            phase = (phase + freq * (sep // 2 + L // 2)) & mask
            phase = (phase + (L // 4 if random.random() < 0.5 else -L // 4)) & mask
        out /= max(1e-6, float(np.max(np.abs(out))))
        out *= 0.9
        if preamble:
            out = np.concatenate((self._edge_tones(), out, self._edge_tones()))
        return out

    def _edge_tones(self):
        """fldigi's optional start/end marker: band-edge tones, 4 x 0.25 s."""
        n = FS // 4
        t = np.arange(n) / FS
        env = np.ones(n, dtype=np.float32)
        r = n // 8
        env[:r] = 0.5 * (1 - np.cos(np.pi * np.arange(r) / r))
        env[-r:] = env[:r][::-1]
        lo = self.center - self.bandwidth / 2.0
        hi = self.center + self.bandwidth / 2.0
        a = (np.cos(2 * np.pi * lo * t) * env).astype(np.float32)
        b = (np.cos(2 * np.pi * hi * t) * env).astype(np.float32)
        return np.concatenate((a, b, a, b)) * 0.9

    def make_decoder(self):
        return OliviaDecoder(self)


class OliviaDecoder:
    """Blind Olivia/Contestia receiver.

    Every 1/P of a symbol it takes an FFT, measures the tone energies for a few
    frequency offsets, and keeps one soft-bit history per (timing phase,
    frequency offset). Each step it tries to decode a whole FEC block ending
    at the newest symbol for every candidate; a real block gives a much sharper
    Walsh peak than noise. It locks onto the best candidate and then decodes
    one block per block period, re-picking the best neighbour each time to
    follow timing and frequency drift."""

    P = 4                 # timing phases per symbol
    FREQ_OFFSETS = (-1, 0, 1)   # in FFT bins (1 bin = half a tone), covers ~2% speed error
    LOCK_Q = 5.0
    KEEP_Q = 3.6
    CHAR_Q = 3.5
    TRACK = 4             # hops either side of the expected block boundary

    def __init__(self, modem):
        self.m = modem
        self.L = modem.L
        self.hop = modem.sep // self.P
        self.win = (1.0 - np.cos(2 * np.pi * np.arange(self.L) / self.L)).astype(np.float32)
        nd = len(self.FREQ_OFFSETS)
        self.nd = nd
        T = modem.tones
        # bin index per (offset, tone)
        self.bins = np.array([[modem.first_carrier + 2 * t + d for t in range(T)]
                              for d in self.FREQ_OFFSETS])
        # soft-bit sign matrix: [tone, bit] = +1 if bit set in ungray(tone)
        self.bitsign = np.array([[1.0 if (_ungray(t) >> b) & 1 else -1.0
                                  for b in range(modem.bps)] for t in range(T)],
                                dtype=np.float32)
        spb = modem.spb
        self.hist = np.zeros((self.P, nd, spb, modem.bps), dtype=np.float32)
        self.htone = np.zeros((self.P, nd, spb), dtype=np.int16)   # loudest tone per symbol
        self.count = np.zeros(self.P, dtype=np.int64)
        self.buf = np.zeros(0, dtype=np.float32)
        self.hop_index = 0
        self.locked = False
        self.lock = None          # (hop_index_of_next_boundary, phase, d)
        self.pending = []         # recent evaluations (hop, p, d, q, chars, charq)
        self.weak_blocks = 0
        self.search_best = None
        self.search_deadline = None
        self.signal_q = 0.0
        self.period = float(spb * self.P)
        self.last_emit = -10 ** 9
        idx = np.arange(spb)
        self._rot_idx = [(f + idx) % modem.bps for f in range(modem.bps)]
        # PERF (Pi Zero): one gather + one matrix product per step instead of
        # per-character loops. gather[f, j] picks symbol j's bit for char f;
        # the FHT is linear, so it is a fixed spb x spb matrix.
        bps = modem.bps
        self._gather = np.array([[j * bps + (f + j) % bps for j in range(spb)]
                                 for f in range(bps)])
        self._fhtm = _fht(np.eye(spb, dtype=np.float32))

    def reset(self):
        self.__init__(self.m)

    @property
    def busy(self):
        return self.locked

    def process(self, x):
        """Feed 8 kHz samples (float or int16). Returns newly decoded text."""
        x = np.asarray(x, dtype=np.float32)
        if x.dtype != np.float32:
            x = x.astype(np.float32)
        self.buf = np.concatenate((self.buf, x))
        L, hop = self.L, self.hop
        nframes = (len(self.buf) - L) // hop + 1
        if nframes <= 0:
            return ''
        idx = np.arange(nframes)[:, None] * hop + np.arange(L)[None, :]
        frames = self.buf[idx] * self.win
        spec = np.fft.rfft(frames, axis=1)
        pw = (spec.real ** 2 + spec.imag ** 2).astype(np.float32)
        self.buf = self.buf[nframes * hop:]
        # energies[frame, d, tone]
        en = pw[:, self.bins]
        tot = en.sum(axis=2, keepdims=True) + 1e-9
        soft = np.einsum('fdt,tb->fdb', en / tot, self.bitsign)   # [-1,1], + = bit 1
        loud = np.argmax(en, axis=2).astype(np.int16)              # [frame, d]
        out = []
        for k in range(nframes):
            out.append(self._step(soft[k], loud[k]))
        return ''.join(out)

    def _step(self, soft, loud):
        p = self.hop_index % self.P
        h = self.hist[p]
        h[:, :-1] = h[:, 1:]
        h[:, -1] = -soft            # bit 1 <=> negative Walsh value
        ht = self.htone[p]
        ht[:, :-1] = ht[:, 1:]
        ht[:, -1] = loud
        self.count[p] += 1
        hop = self.hop_index
        self.hop_index += 1
        if self.count[p] < self.m.spb:
            return ''
        # decode a block ending here for all frequency offsets
        m = self.m
        nd = self.nd
        v = h.reshape(nd, -1)[:, self._gather] * m._scr           # [d, f, spb]
        w = (v.reshape(nd * m.bps, m.spb) @ self._fhtm)            # FHT of every row
        w2 = w * w
        pk = np.argmax(w2, axis=1)
        rows = np.arange(nd * m.bps)
        peak = w[rows, pk]
        p2 = w2[rows, pk]
        rest = np.sqrt(np.maximum(w2.sum(axis=1) - p2, 1e-9) / (m.spb - 1))
        charq = (np.abs(peak) / rest).reshape(nd, m.bps)          # [d, f]
        pk = pk.reshape(nd, m.bps)
        peak = peak.reshape(nd, m.bps)
        q = charq.mean(axis=1)                                    # [d]
        # A steady tone (e.g. fldigi's start/end marker tones, or a carrier)
        # can fake a sharp Walsh peak. Real data uses the tones evenly.
        for d in range(self.nd):
            if q[d] >= self.KEEP_Q:
                counts = np.bincount(self.htone[p, d], minlength=self.m.tones)
                if counts.max() > 0.5 * self.m.spb:
                    q[d] = 0.0
        di = int(np.argmax(q))
        codes = pk[di] + np.where(peak[di] < 0, m.spb, 0)
        ev = (hop, p, di, float(q[di]), [int(c) for c in codes], charq[di].tolist())
        return self._decide(ev)

    def _emit(self, ev):
        _, _, _, q, codes, cq = ev
        s = []
        floor = max(self.CHAR_Q, 0.4 * max(cq))
        for c, cqv in zip(codes, cq):
            if cqv < floor:
                continue
            ch = self.m._code_char(c)
            if ch == 13 or ch == 10:
                s.append('\n')
            elif ch == 8:
                s.append('\b')
            elif 32 <= ch < 127:
                s.append(chr(ch))
        return ''.join(s)

    def _decide(self, ev):
        hop, p, di, q, codes, cq = ev
        spb_hops = self.m.spb * self.P
        if not self.locked:
            # search: wait one symbol after the first good block for a better one
            if q >= self.LOCK_Q and (self.search_best is None or q > self.search_best[3]):
                self.search_best = ev
                if self.search_deadline is None:
                    self.search_deadline = hop + self.P
            if self.search_deadline is not None and hop >= self.search_deadline:
                best = self.search_best
                self.search_best = None
                self.search_deadline = None
                self.locked = True
                self.weak_blocks = 0
                self.signal_q = best[3]
                self.period = float(spb_hops)
                self.lock = best[0] + spb_hops
                if best[0] < self.last_emit + 0.75 * spb_hops:
                    return ''          # same block we already printed
                self.last_emit = best[0]
                return self._emit(best)
            return ''
        # locked: a much stronger block somewhere else means we locked onto
        # the wrong alignment (or a new transmission started): jump to it
        if (abs(hop - self.lock) > self.TRACK and q >= self.LOCK_Q
                and q > 2.0 * max(self.signal_q, self.KEEP_Q)):
            self.locked = False
            self.pending = []
            self.search_best = ev
            self.search_deadline = hop + self.P
            return ''
        # collect candidates around the expected block boundary
        W = self.TRACK
        if abs(hop - self.lock) <= W:
            self.pending.append(ev)
        if hop < self.lock + W:
            return ''
        cands = self.pending or [ev]
        self.pending = []
        best = max(cands, key=lambda e: e[3])
        # follow clock drift (tape speed error): adapt the block period
        err = best[0] - self.lock
        self.period = min(spb_hops * 1.03, max(spb_hops * 0.97, self.period + 0.3 * err))
        self.lock = int(round(best[0] + self.period))
        prev_q = self.signal_q
        self.signal_q = 0.7 * self.signal_q + 0.3 * best[3]
        # a sudden collapse in quality = the transmission ended mid-block
        if best[3] < max(self.KEEP_Q, 0.2 * prev_q):
            self.weak_blocks += 1
            if self.weak_blocks >= 3:
                self.locked = False
                self.signal_q = 0.0
            return ''
        self.weak_blocks = 0
        self.last_emit = best[0]
        return self._emit(best)


# ═══════════════════════════════════════════════════════════════════════════
# MFSK16
# ═══════════════════════════════════════════════════════════════════════════

# IZ8BLY MFSK varicode (the code bits for character n), from fldigi mfskvaricode.cxx
_VARIDECODE = [
    0x75C, 0x760, 0x768, 0x76C, 0x770, 0x774, 0x778, 0x77C,
    0x0A8, 0x780, 0x7A0, 0x7A8, 0x7AC, 0x0AC, 0x7B0, 0x7B4,
    0x7B8, 0x7BC, 0x7C0, 0x7D0, 0x7D4, 0x7D8, 0x7DC, 0x7E0,
    0x7E8, 0x7EC, 0x7F0, 0x7F4, 0x7F8, 0x7FC, 0x800, 0xA00,
    0x004, 0x1C0, 0x1FC, 0x2D8, 0x2A8, 0x2A0, 0x200, 0x1BC,
    0x1F4, 0x1F0, 0x2B4, 0x1E0, 0x0A0, 0x1D8, 0x1D4, 0x1E8,
    0x0E0, 0x0F0, 0x140, 0x154, 0x174, 0x160, 0x16C, 0x1A0,
    0x180, 0x1AC, 0x1EC, 0x1F8, 0x2C0, 0x1DC, 0x2BC, 0x1D0,
    0x280, 0x0BC, 0x100, 0x0D4, 0x0DC, 0x0B8, 0x0F8, 0x150,
    0x158, 0x0C0, 0x1B4, 0x17C, 0x0F4, 0x0E8, 0x0FC, 0x0D0,
    0x0EC, 0x1B0, 0x0D8, 0x0B4, 0x0B0, 0x15C, 0x1A8, 0x168,
    0x170, 0x178, 0x1B8, 0x2E8, 0x2D0, 0x2EC, 0x2D4, 0x2B0,
    0x2AC, 0x014, 0x060, 0x038, 0x034, 0x008, 0x050, 0x058,
    0x030, 0x018, 0x080, 0x070, 0x02C, 0x040, 0x01C, 0x010,
    0x054, 0x078, 0x020, 0x028, 0x00C, 0x03C, 0x06C, 0x068,
    0x074, 0x05C, 0x07C, 0x2DC, 0x2B8, 0x2E0, 0x2F0, 0xA80,
]
_VARI_LOOKUP = {code: ch for ch, code in enumerate(_VARIDECODE)}

_K = 7
_POLY1, _POLY2 = 0x6D, 0x4F


def _parity(x):
    return bin(x).count('1') & 1


_CONV_OUT = [(_parity(_POLY1 & i), _parity(_POLY2 & i)) for i in range(1 << _K)]


class _Interleaver:
    """fldigi's interleave class (size x size x depth)."""

    def __init__(self, size, depth, forward, fill=0.0):
        self.size, self.depth, self.forward = size, depth, forward
        self.table = np.full((depth, size, size), fill, dtype=np.float32)

    def symbols(self, syms):
        s = list(syms)
        n = self.size
        for k in range(self.depth):
            t = self.table[k]
            t[:, :-1] = t[:, 1:]
            t[:, -1] = s
            if self.forward:
                s = [t[i, n - i - 1] for i in range(n)]
            else:
                s = [t[i, i] for i in range(n)]
        return s


class MFSKModem:
    def __init__(self, center=CENTER_FREQ):
        self.name = "MFSK16"
        self.symlen = 512
        self.symbits = 4
        self.numtones = 16
        self.depth = 10
        self.preamble = 107
        self.spacing = FS / self.symlen                    # 15.625 Hz
        self.bandwidth = (self.numtones - 1) * self.spacing
        self.center = center
        self.f0 = center - self.bandwidth / 2.0

    def charset_filter(self, text):
        return text

    def encode(self, text):
        il = _Interleaver(self.symbits, self.depth, True)
        state = {'shreg': 0, 'bitshreg': 0, 'bitstate': 0}
        syms = []

        def push_pair(bitpair, send=True):
            for b in bitpair:
                state['bitshreg'] = (state['bitshreg'] << 1) | b
                state['bitstate'] += 1
                if state['bitstate'] == self.symbits:
                    bits = [(state['bitshreg'] >> (self.symbits - i - 1)) & 1
                            for i in range(self.symbits)]
                    bits = il.symbols(bits)
                    v = 0
                    for b2 in bits:
                        v = (v << 1) | int(b2)
                    if send:
                        syms.append(v)
                    state['bitstate'] = 0
                    state['bitshreg'] = 0

        def sendbit(bit, send=True):
            state['shreg'] = ((state['shreg'] << 1) | (1 if bit else 0)) & 0x7F
            push_pair(_CONV_OUT[state['shreg']], send)

        def sendchar(c):
            code = _VARIDECODE[c] if c < len(_VARIDECODE) else _VARIDECODE[ord('?')]
            for b in bin(code)[2:]:
                sendbit(int(b))

        # preamble: clear the interleaver, then zeros
        for _ in range(self.preamble):
            push_pair(_CONV_OUT[0], send=False)
        for _ in range(self.preamble // 3):
            sendbit(0)
        for c in (13, 2, 13):
            sendchar(c)
        for ch in text.replace('\n', '\r'):
            c = ord(ch)
            sendchar(c if c < 128 else ord('?'))
        for c in (13, 4, 13):
            sendchar(c)
        sendbit(1)
        for _ in range(self.preamble):
            sendbit(0)

        out = np.zeros(len(syms) * self.symlen, dtype=np.float32)
        phase = 0.0
        n = np.arange(self.symlen)
        for k, s in enumerate(syms):
            f = self.f0 + _gray(s & (self.numtones - 1)) * self.spacing
            inc = 2 * np.pi * f / FS
            out[k * self.symlen:(k + 1) * self.symlen] = np.cos(phase + inc * n)
            phase = (phase + inc * self.symlen) % (2 * np.pi)
        # soft edges so the start/end don't click
        r = 80
        out[:r] *= np.linspace(0, 1, r)
        out[-r:] *= np.linspace(1, 0, r)
        return out * 0.9

    def make_decoder(self):
        return MFSKDecoder(self)


class _Viterbi:
    """Soft-decision Viterbi for the K=7 NASA code (fldigi POLY1/POLY2)."""
    TRACE = 45

    def __init__(self):
        ns = 64
        self.ns = ns
        self.metric = np.zeros(ns, dtype=np.float32)
        # for next state s', the two predecessors and the bit
        prev0 = np.array([(s >> 1) for s in range(ns)])           # predecessor with high bit 0
        prev1 = prev0 | 32
        self.prev = np.stack((prev0, prev1))                       # [2, ns]
        # expected output (+1/-1) for transition prev -> s (input bit = s & 1)
        exp = np.zeros((2, ns, 2), dtype=np.float32)
        for j in range(2):
            for s in range(ns):
                full = ((self.prev[j, s] << 1) | (s & 1)) & 0x7F
                o = _CONV_OUT[full]
                exp[j, s] = (1.0 if o[0] else -1.0, 1.0 if o[1] else -1.0)
        self.exp = exp
        self.hist = []          # list of choice arrays (which predecessor)
        self.avg = 0.0

    def step(self, s0, s1):
        """s0, s1 in [-1, 1] (+ = 1). Returns a decided bit or None."""
        bm = self.exp[..., 0] * s0 + self.exp[..., 1] * s1          # [2, ns]
        cand = self.metric[self.prev] + bm
        choice = np.argmax(cand, axis=0)
        new = cand[choice, np.arange(self.ns)]
        gain = float(new.max() - self.metric.max())
        self.avg = 0.98 * self.avg + 0.02 * gain
        self.metric = new - new.max()
        self.hist.append(choice)
        if len(self.hist) <= self.TRACE:
            return None
        s = int(np.argmax(self.metric))
        for ch in reversed(self.hist[1:]):
            s = int(self.prev[ch[s], s])
        bit = s & 1
        self.hist.pop(0)
        return bit


class MFSKDecoder:
    HOPS = 8                      # timing phases per symbol
    OFFSETS = tuple(range(-3, 4))  # AFC search, in half-tone steps
    SQUELCH = 0.45
    DELAY = 50                    # symbols from tone to decoded character

    def __init__(self, modem):
        self.m = modem
        self.L = modem.symlen
        self.nfft = 2 * self.L
        self.hop = self.L // self.HOPS
        self.buf = np.zeros(0, dtype=np.float32)
        b0 = modem.f0 / (FS / self.nfft)
        self.base_bin = int(round(b0))
        self.bins = np.array([[self.base_bin + 2 * t + d for t in range(modem.numtones)]
                              for d in self.OFFSETS])
        self.hop_index = 0
        self.score = np.zeros((self.HOPS, len(self.OFFSETS)), dtype=np.float32)
        self.fscore = np.zeros(len(self.OFFSETS), dtype=np.float32)
        self.cur = (0, len(self.OFFSETS) // 2)
        self.next_hop = 0
        self.deint = _Interleaver(modem.symbits, modem.depth, False, fill=0.0)
        self.bits = []
        self.vit = [_Viterbi(), _Viterbi()]
        self.parity = 0
        self.datashreg = 1
        self.vshreg = [1, 1]
        self.text = ['', '']
        self.conc = 0.0
        self.conc_hist = []
        self.bitsign = np.array([[1.0 if (_ungray(t) >> (modem.symbits - 1 - b)) & 1 else -1.0
                                  for b in range(modem.symbits)] for t in range(modem.numtones)],
                                dtype=np.float32)

    def reset(self):
        self.__init__(self.m)

    @property
    def busy(self):
        return self.conc > self.SQUELCH

    @property
    def signal_q(self):
        return self.conc

    def process(self, x):
        x = np.asarray(x, dtype=np.float32)
        self.buf = np.concatenate((self.buf, x))
        L, hop = self.L, self.hop
        nframes = (len(self.buf) - L) // hop + 1
        if nframes <= 0:
            return ''
        idx = np.arange(nframes)[:, None] * hop + np.arange(L)[None, :]
        spec = np.fft.rfft(self.buf[idx], n=self.nfft, axis=1)
        pw = (spec.real ** 2 + spec.imag ** 2).astype(np.float32)
        self.buf = self.buf[nframes * hop:]
        en = pw[:, self.bins]                                  # [frame, d, tone]
        tot = en.sum(axis=2) + 1e-9                            # energy in each window
        conc = en.max(axis=2) / tot                            # [frame, d]
        out = []
        for k in range(nframes):
            out.append(self._step(en[k], conc[k], tot[k]))
        return ''.join(out)

    def _step(self, en, conc, wine):
        p = self.hop_index % self.HOPS
        self.score[p] = 0.9 * self.score[p] + 0.1 * conc
        # AFC: the frequency offset whose 16-tone window holds the most energy
        # (slow average + hysteresis; a one-tone slip must never happen mid-text)
        w = wine / (wine.max() + 1e-9)
        self.fscore = 0.97 * self.fscore + 0.03 * w
        hop = self.hop_index
        self.hop_index += 1
        cd = self.cur[1]
        bd = int(np.argmax(self.fscore))
        if bd != cd and self.fscore[bd] > self.fscore[cd] * 1.04:
            cd = bd
        if hop < self.next_hop:
            self.cur = (self.cur[0], cd)
            return ''
        # time for a symbol: nudge timing toward the best phase
        col = self.score[:, cd]
        bp = int(np.argmax(col))
        bd = cd
        dp = (bp - p + self.HOPS // 2) % self.HOPS - self.HOPS // 2
        adjust = 0
        if dp != 0 and col[bp] > col[p] * 1.08:
            # nudge the sampling time one hop toward the better phase
            # (a symbol is taken a bit later or earlier, never twice)
            adjust = 1 if dp > 0 else -1
        if adjust > 0:
            self.next_hop = hop + 1
            return ''
        self.cur = (p, bd)
        self.next_hop = hop + self.HOPS + adjust
        e = en[bd]
        self.conc = 0.9 * self.conc + 0.1 * float(conc[bd])
        e = e / (e.sum() + 1e-9)
        soft = (e[:, None] * self.bitsign).sum(axis=0)          # MSB first, + = 1
        soft = np.clip(soft * 1.5, -1, 1)
        syms = self.deint.symbols(soft.tolist())
        out = []
        for s in syms:
            self.bits.append(float(s))
            if len(self.bits) >= 2:
                # two decoders, one per pair alignment
                k = self.parity
                b = self.vit[k].step(self.bits[-2], self.bits[-1])
                if b is not None:
                    c = self._varibit(k, b)
                    if c:
                        self.text[k] += c
                self.parity ^= 1
                if len(self.bits) > 4:
                    self.bits = self.bits[-2:]
        # emit from the decoder with the better path metric
        k = 0 if self.vit[0].avg >= self.vit[1].avg else 1
        t = self.text[k]
        self.text = ['', '']
        # Squelch. Decoded text lags the audio by the interleaver + Viterbi
        # delay, so judge the signal as it was DELAY symbols ago.
        self.conc_hist.append(self.conc)
        if len(self.conc_hist) > self.DELAY + 1:
            self.conc_hist.pop(0)
        if len(self.conc_hist) <= self.DELAY or self.conc_hist[0] < self.SQUELCH:
            return ''
        return t

    def _varibit(self, k, bit):
        sh = (self.vshreg[k] << 1) | bit
        ch = ''
        if (sh & 7) == 1:
            code = sh >> 1
            c = _VARI_LOOKUP.get(code, -1)
            if c == 13 or c == 10:
                ch = '\n'
            elif c == 8:
                ch = '\b'
            elif 32 <= c < 127:
                ch = chr(c)
            sh = 1
        if sh >= (1 << 13):
            # longer than any varicode (12 bits): noise or a run of idle zeros.
            # Wait for the next '1', which starts a real code.
            sh = 0
        self.vshreg[k] = sh
        return ch


# ═══════════════════════════════════════════════════════════════════════════

def make_modem(name):
    name = (name or '').upper()
    if name == 'OLIVIA':
        return OliviaModem(False, OLIVIA_TONES, OLIVIA_BW)
    if name == 'MFSK16' or name == 'MFSK':
        return MFSKModem()
    return OliviaModem(True, CONTESTIA_TONES, CONTESTIA_BW)


def chars_per_second(name):
    m = make_modem(name)
    if isinstance(m, MFSKModem):
        return 3.9
    return m.bps * FS / (m.spb * m.sep)


class MultiDecoder:
    """Runs several mode decoders on the same audio (used by SSTV to catch a
    text attached after an image without knowing the sender's mode)."""

    def __init__(self, names=MODE_NAMES):
        self.decoders = [(n, make_modem(n).make_decoder()) for n in names]

    def process(self, x8k):
        out = []
        for n, d in self.decoders:
            t = d.process(x8k)
            if t:
                out.append((n, t))
        return out

    def reset(self):
        for _, d in self.decoders:
            d.reset()


# ═══════════════════════════════════════════════════════════════════════════
# Background decoding (Pi Zero: keeps the screen smooth)
# ═══════════════════════════════════════════════════════════════════════════

def _worker_main(names, in_rate, inq, outq):
    """Runs in its own process (another CPU core)."""
    def build(ns):
        return [(n, make_modem(n).make_decoder()) for n in ns]
    decs = build(names)
    rs = Resampler(in_rate, FS)
    busy = False
    while True:
        msg = inq.get()
        if msg is None:
            break
        kind = msg[0]
        if kind == 'reset':
            decs = build([n for n, _ in decs])
            rs = Resampler(in_rate, FS)
            continue
        if kind == 'modes':
            decs = build(msg[1])
            rs = Resampler(in_rate, FS)
            continue
        x8 = rs.process(msg[1])
        for n, d in decs:
            t = d.process(x8)
            if t:
                outq.put(('text', n, t))
        b = any(d.busy for _, d in decs)
        if b != busy:
            busy = b
            outq.put(('busy', b))


class DecoderWorker:
    """Text decoders in a separate process. feed() audio, poll() for text.

    names: modes to decode at once (SSTV uses all three after a picture).
    in_rate: sample rate of the audio passed to feed()."""

    def __init__(self, names, in_rate):
        import multiprocessing as mp
        try:
            ctx = mp.get_context('fork')
        except ValueError:
            ctx = mp.get_context('spawn')
        self.inq = ctx.Queue(maxsize=300)
        self.outq = ctx.Queue()
        self.proc = ctx.Process(target=_worker_main, args=(list(names), in_rate, self.inq, self.outq),
                                daemon=True)
        self.proc.start()
        self.busy = False

    def feed(self, samples):
        try:
            self.inq.put_nowait(('audio', np.asarray(samples, dtype=np.float32)))
        except Exception:
            pass   # worker behind: drop rather than stall the screen

    def reset(self, names=None):
        self.busy = False
        try:
            self.inq.put_nowait(('modes', list(names)) if names else ('reset',))
        except Exception:
            pass

    def poll(self):
        out = []
        while True:
            try:
                msg = self.outq.get_nowait()
            except Exception:
                break
            if msg[0] == 'text':
                out.append((msg[1], msg[2]))
            elif msg[0] == 'busy':
                self.busy = msg[1]
        return out

    def close(self):
        try:
            self.inq.put_nowait(None)
        except Exception:
            pass
        # never let unsent queue data hold up leaving the program
        self.inq.cancel_join_thread()
        self.outq.cancel_join_thread()
        self.proc.join(timeout=1.0)
        if self.proc.is_alive():
            self.proc.terminate()
            self.proc.join(timeout=0.5)
        if self.proc.is_alive():
            # a forked copy of Atlas can inherit Atlas's SIGTERM handling and
            # ignore terminate(); left alive it holds ~90 MB of old Atlas
            # memory in swap (found 2026-12-07): kill it for sure
            self.proc.kill()
            self.proc.join(timeout=0.5)


def loud(audio, drive=2.5):
    """Make a transmission as loud as possible for speaker-to-mic use: a soft
    limiter flattens the symbol-shape dips so the average level rises ~5 dB
    while peaks stay just under full scale (the tones are unaffected)."""
    a = np.asarray(audio, dtype=np.float32)
    return (np.tanh(a * drive) / np.tanh(drive) * 0.98).astype(np.float32)
