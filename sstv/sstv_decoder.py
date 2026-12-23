"""
SSTV Decoder - Python port of PicoSSTV c_sstv_decoder
Supports: Martin M1/M2, Scottie S1/S2/DX, PD 50/90/120/180,
          SC2 60/120/180, Robot 24/36/72, B&W 8/12
"""

import numpy as np
from enum import IntEnum
from dsp import HalfBandFilter2, cordic_rectangular_to_polar
import dsp as _dsp


class Mode(IntEnum):
    MARTIN_M1 = 0
    MARTIN_M2 = 1
    SCOTTIE_S1 = 2
    SCOTTIE_S2 = 3
    SCOTTIE_DX = 4
    PD_50 = 5
    PD_90 = 6
    PD_120 = 7
    PD_180 = 8
    SC2_60 = 9
    SC2_120 = 10
    SC2_180 = 11
    ROBOT24 = 12
    ROBOT36 = 13
    ROBOT72 = 14
    BW8 = 15
    BW12 = 16
    BW24 = 17
    BW36 = 18
    NUM_MODES = 19


class SyncState(IntEnum):
    DETECT = 0
    CONFIRM = 1


class DecoderState(IntEnum):
    DETECT_SYNC = 0
    CONFIRM_SYNC = 1
    DECODE_LINE = 2


MODE_NAMES = {
    Mode.MARTIN_M1: "Martin M1",
    Mode.MARTIN_M2: "Martin M2",
    Mode.SCOTTIE_S1: "Scottie S1",
    Mode.SCOTTIE_S2: "Scottie S2",
    Mode.SCOTTIE_DX: "Scottie DX",
    Mode.PD_50: "PD 50",
    Mode.PD_90: "PD 90",
    Mode.PD_120: "PD 120",
    Mode.PD_180: "PD 180",
    Mode.SC2_60: "SC2 60",
    Mode.SC2_120: "SC2 120",
    Mode.SC2_180: "SC2 180",
    Mode.ROBOT24: "Robot 24",
    Mode.ROBOT36: "Robot 36",
    Mode.ROBOT72: "Robot 72",
    Mode.BW8: "B&W 8",
    Mode.BW12: "B&W 12",
    Mode.BW24: "B&W 24",
    Mode.BW36: "B&W 36",
}

# Lines as long as another mode's (B&W 24 as B&W 12, B&W 36 as Robot 36): the
# line length can't tell them apart, so they are picked only when the VIS
# header says so (hint_mode) or RX MODE forces them.
BY_HEADER = (Mode.BW24, Mode.BW36)

MODE_FROM_NAME = {v: k for k, v in MODE_NAMES.items()}


class SSTVMode:
    __slots__ = ['width', 'max_height', 'samples_per_line', 'samples_per_colour_line',
                 'samples_per_colour_gap', 'samples_per_pixel', 'samples_per_hsync',
                 'mode_string']
    
    def __init__(self):
        self.width = 0
        self.max_height = 0
        self.samples_per_line = 0
        self.samples_per_colour_line = 0
        self.samples_per_colour_gap = 0
        self.samples_per_pixel = 0
        self.samples_per_hsync = 0
        self.mode_string = ""


def _rgb_to_rgb888(r, g, b):
    return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))


def _ycrcb_to_rgb(y, cr, cb):
    # ITU-R BT.601 studio range (Y 16-235), matching standard SSTV encoders
    # and the Atlas encoder. Was full range before 2026-11-29.
    y = 298 * (y - 16)
    cr = cr - 128
    cb = cb - 128
    r = (y + 409 * cr + 128) >> 8
    g = (y - 100 * cb - 208 * cr + 128) >> 8
    b = (y + 516 * cb + 128) >> 8
    return _rgb_to_rgb888(r, g, b)


def _box(a, r):
    """Mean over a (2r+1)x(2r+1) window, edges replicated (numpy only)."""
    k = 2 * r + 1
    p = np.pad(a, r, mode='edge')
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def robot36_color_cleanup(lines, radius=2, eps=60.0):
    """Rebuild a Robot 36 picture with cleaner colour (2026-11-29).

    lines: {y: (Y row, this line's chroma row, is_cr)} from SSTVDecoder.r36_lines.
    1) Each line only carries one colour component; the missing one is the
       average of the lines above and below (instead of a copy of the line above).
    2) Luma-guided filter: colour is re-fitted to the brightness edges, which
       keeps colour from spilling past edges and removes most colour noise.
    Returns {y: uint8 RGB row}.
    """
    if not lines:
        return {}
    ys = sorted(lines)
    w = len(lines[ys[0]][0])
    y0, y1 = ys[0], ys[-1]
    h = y1 - y0 + 1
    Y = np.zeros((h, w)); Cr = np.full((h, w), 128.0); Cb = np.full((h, w), 128.0)
    have = np.zeros(h, bool)
    for y in ys:
        yl, c, is_cr = lines[y]
        i = y - y0
        have[i] = True
        Y[i] = yl
        (Cr if is_cr else Cb)[i] = c
    for y in ys:
        is_cr = lines[y][2]
        nb = [lines[j][1].astype(float) for j in (y - 1, y + 1)
              if j in lines and lines[j][2] != is_cr]
        if nb:
            (Cb if is_cr else Cr)[y - y0] = sum(nb) / len(nb)
    # fill rows that never arrived from the nearest received row
    idx = np.where(have)[0]
    for i in np.where(~have)[0]:
        j = idx[np.argmin(np.abs(idx - i))]
        Y[i], Cr[i], Cb[i] = Y[j], Cr[j], Cb[j]

    def guided(p):
        mI = _box(Y, radius); mp = _box(p, radius)
        a = (_box(Y * p, radius) - mI * mp) / (_box(Y * Y, radius) - mI * mI + eps)
        b = mp - a * mI
        return _box(a, radius) * Y + _box(b, radius)

    Cr = guided(Cr); Cb = guided(Cb)
    yy = 298.0 * (Y - 16.0); cr = Cr - 128.0; cb = Cb - 128.0
    rgb = np.stack([(yy + 409 * cr) / 256.0,
                    (yy - 100 * cb - 208 * cr) / 256.0,
                    (yy + 516 * cb) / 256.0], -1)
    rgb = np.clip(rgb + 0.5, 0, 255).astype(np.uint8)
    return {y: rgb[y - y0] for y in ys}


# Per-picture colour auto-align (2026-11-29, from sstv_test_pattern/synctest).
# Over the air, room echo makes the sync pulse edges (the decoder's line reference)
# arrive late; a late reference moves colour about twice as many pixels as
# brightness (colour pixels are half as long), so colour lands left of brightness.
# The offset is measured from the picture itself: the horizontal edge strength of
# each line's colour is cross-correlated with its brightness over the whole
# picture. Applied only when it is clear-cut and between 0.5 and 8 px; otherwise
# the picture is left exactly as it was. Used by the app for RX COLOR = CLEAN.
CHROMA_ALIGN_MAX_PX = 8.0
CHROMA_ALIGN_MIN_PX = 0.5
CHROMA_ALIGN_MIN_CLARITY = 1.5


def robot36_chroma_lag(lines, max_lag=8):
    """Colour-minus-brightness offset in px (+ = colour right of brightness) and
    a clarity figure (peak / mean |correlation|) for SSTVDecoder.r36_lines."""
    ys = sorted(lines)
    if len(ys) < 20:
        return 0.0, 0.0
    lags = np.arange(-max_lag, max_lag + 1)
    acc = np.zeros(len(lags))
    for y in ys:
        yl, c, _ = lines[y]
        gy = np.abs(np.diff(np.asarray(yl, float)))
        gc = np.abs(np.diff(np.asarray(c, float)))
        gy -= gy.mean()
        gc -= gc.mean()
        n = len(gy)
        for i, L in enumerate(lags):
            if L >= 0:
                acc[i] += np.dot(gc[L:], gy[:n - L])
            else:
                acc[i] += np.dot(gc[:n + L], gy[-L:])
    i = int(np.argmax(acc))
    if 0 < i < len(acc) - 1:
        den = acc[i - 1] - 2 * acc[i] + acc[i + 1]
        frac = 0.5 * (acc[i - 1] - acc[i + 1]) / den if den != 0 else 0.0
    else:
        frac = 0.0
    q = float(acc[i] / (np.abs(acc).mean() + 1e-9))
    return float(lags[i] + frac), q


def robot36_chroma_align(lines):
    """Shift every line's colour so it lines up with its brightness.
    Returns (lines, measured offset px, applied?, clarity). Unchanged lines when
    the offset is under CHROMA_ALIGN_MIN_PX, at/over CHROMA_ALIGN_MAX_PX or unclear."""
    lag, q = robot36_chroma_lag(lines, int(CHROMA_ALIGN_MAX_PX))
    if abs(lag) < CHROMA_ALIGN_MIN_PX or abs(lag) >= CHROMA_ALIGN_MAX_PX or q < CHROMA_ALIGN_MIN_CLARITY:
        return lines, lag, False, q
    out = {}
    for y, (yl, c, is_cr) in lines.items():
        xs = np.arange(len(c), dtype=float)
        out[y] = (yl, np.interp(xs + lag, xs, np.asarray(c, float)), is_cr)
    return out, lag, True, q


class SSTVDecoder:
    """
    SSTV Decoder - processes audio samples and outputs image lines.
    
    Usage:
        decoder = SSTVDecoder(sample_rate=11025)
        # Feed audio samples one at a time:
        result = decoder.process_sample(audio_sample)
        # result is None or dict with 'line_rgb', 'y', 'width', 'height', 'mode', 'complete'
    """
    
    def __init__(self, sample_rate=11025):
        self.Fs = sample_rate
        self.scale = 256  # 8 fractional bits
        
        # Init modes
        self.modes = [SSTVMode() for _ in range(Mode.NUM_MODES)]
        self._init_modes()
        
        # Decoder state
        self.state = DecoderState.DETECT_SYNC
        self.sync_state = SyncState.DETECT
        self.sync_counter = 0
        self.last_x = 0
        self.last_y = 0
        self.image_sample = 0
        self.last_sample = 0
        self.last_hsync_sample = 0
        self.sample_number = 0
        self.confirmed_sync_sample = 0
        self.mean_samples_per_line = 0
        self.sync_timeout = 0
        self.confirm_count = 0
        self.pixel_accumulator = 0
        self.pixel_n = 0
        self.decode_mode = Mode.MARTIN_M1
        self.auto_slant_correction = True
        self.timeout = int(self.Fs * 30)
        self.force_mode = None  # None=auto-detect, Mode enum=forced
        self.hint_mode = None   # BY_HEADER mode the VIS named (reset() keeps it)
        self.missed_sync_count = 0
        self.missed_sync_limit = 5  # Overridden by config.RX_MISSED_SYNC_LIMIT
        # Per-line sync lock (0 = off). On every good sync pulse the decoder's
        # line clock is pulled this fraction of the way onto the pulse, so slow
        # timing wander in the received audio (sound card / transmitter clocks,
        # acoustic path) doesn't show up as wavy vertical edges.
        self.sync_lock = 0.5
        # Picture sharpness: the pixel path uses a lighter smoothing filter than
        # the sync detector (1/2**shift per sample; 2 = 1/4). The old single
        # 1/8 filter blurred fine detail over ~2-3 pixels in Robot 36. Sync
        # detection keeps the heavier 1/8 filter so weak signals still lock.
        # Set to 3 to get the old (softer) pictures back.
        self.pixel_smooth_shift = 2
        self.smoothed_px = 0
        self._px_sample = None
        # Robot 36 timing fix (2026-11-29): the pixel map read each line about
        # 1.4 ms late, shifting the picture ~5 px right and the colour another
        # ~5 px past the brightness. Negative = sample earlier.
        self.r36_offset_ms = -1.375
        # Sync reference (prototype 2026-11-29, synctest). 'detector' = old behaviour:
        # the line clock is pulled onto the moment the heavy-filtered detector fires
        # (40 samples below 1400 Hz), which echo makes late and jumpy. 'end' = the
        # line clock is pulled onto the pulse's END edge (1200->1500 Hz porch),
        # measured to a fraction of a sample on the light pixel-path frequency.
        # sync_ref_gain is applied to the average of this and the previous line's
        # error, so a slow timing wander is followed but an even/odd zig-zag is not.
        self.sync_ref = 'end'
        self.sync_ref_gain = 0.5
        self.sync_pair_avg = False   # 2-line averaging (tested: not needed with the end-edge reference)
        self.sync_end_ms = 4.66      # end edge comes this long after the detector fires (clean audio, measured)
        self._pend = None; self._cand = None; self._cand_n = 0
        self._prev_err = None; self._prev_corr = 0.0; self._prev_k = None
        self._last_px = 0
        self.ref_log = []            # (sample_number, edge_time, error) for analysis
        # Robot 36 raw line data (Y, this line's chroma, is it Cr) kept for the
        # end-of-picture colour cleanup (robot36_color_cleanup). Cleared when a
        # new picture starts.
        self.r36_lines = {}
        
        # DSP
        self.ssb_filter = HalfBandFilter2()
        self.last_phase = 0
        self.ssb_phase = 0
        self.frequency = 0
        self.smoothed_sample = 0
        
        # Line buffer: [640][5] for separate colour components
        self.line_buf = np.zeros((640, 5), dtype=np.uint8)
        
        # Image state
        self.image_in_progress = False
        self.current_mode_name = ""
        self.current_width = 0
        self.current_height = 0
        
        # Waterfall data
        self.waterfall_freq = 0
        self.waterfall_mag = 0
    
    def _init_modes(self):
        s = self.scale
        Fs = self.Fs
        
        def setup(mode, width, max_h, hsync_ms, colour_ms, gap_ms, 
                  line_formula, name):
            m = self.modes[mode]
            m.width = width
            m.max_height = max_h
            m.samples_per_line = int(s * Fs * line_formula / 1000.0)
            m.samples_per_colour_line = int(s * Fs * colour_ms / 1000.0)
            m.samples_per_colour_gap = int(s * Fs * gap_ms / 1000.0)
            m.samples_per_pixel = int(s * Fs * colour_ms / (1000.0 * width))
            m.samples_per_hsync = int(s * Fs * hsync_ms / 1000.0)
            m.mode_string = name
        
        # Martin M1
        setup(Mode.MARTIN_M1, 320, 256, 4.862, 146.342, 0.572,
              (146.342*3 + 0.572*4 + 4.862), "Martin M1")
        # Martin M2
        setup(Mode.MARTIN_M2, 320, 256, 4.862, 73.216, 0.572,
              (73.216*3 + 0.572*4 + 4.862), "Martin M2")
        # Scottie S1
        setup(Mode.SCOTTIE_S1, 320, 256, 9, 138.240, 1.5,
              (138.240*3 + 1.5*3 + 9), "Scottie S1")
        # Scottie S2
        setup(Mode.SCOTTIE_S2, 320, 256, 9, 88.064, 1.5,
              (88.064*3 + 1.5*3 + 9), "Scottie S2")
        # Scottie DX
        setup(Mode.SCOTTIE_DX, 320, 256, 9, 345.600, 1.5,
              (345.600*3 + 1.5*3 + 9), "Scottie DX")
        # PD 50
        setup(Mode.PD_50, 320, 128, 20, 91.520, 2.08,
              (91.520*4 + 2.08 + 20), "PD 50")
        # PD 90
        setup(Mode.PD_90, 320, 128, 20, 170.240, 2.08,
              (170.240*4 + 2.08 + 20), "PD 90")
        # PD 120
        setup(Mode.PD_120, 640, 248, 20, 121.600, 2.08,
              (121.600*4 + 2.08 + 20), "PD 120")
        # PD 180
        setup(Mode.PD_180, 640, 248, 20, 183.040, 2.08,
              (183.040*4 + 2.08 + 20), "PD 180")
        # SC2 60
        m = self.modes[Mode.SC2_60]
        m.width = 320; m.max_height = 256
        m.samples_per_line = int(s * Fs * (78.468*3 + 5) / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 78.468 / 1000.0)
        m.samples_per_colour_gap = 0
        m.samples_per_pixel = int(s * Fs * 78.468 / (1000.0 * 320))
        m.samples_per_hsync = int(s * Fs * 5 / 1000.0)
        m.mode_string = "SC2 60"
        # SC2 120
        m = self.modes[Mode.SC2_120]
        m.width = 320; m.max_height = 256
        m.samples_per_line = int(s * Fs * (156.852*3 + 5) / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 156.852 / 1000.0)
        m.samples_per_colour_gap = 0
        m.samples_per_pixel = int(s * Fs * 156.852 / (1000.0 * 320))
        m.samples_per_hsync = int(s * Fs * 5 / 1000.0)
        m.mode_string = "SC2 120"
        # SC2 180
        m = self.modes[Mode.SC2_180]
        m.width = 320; m.max_height = 256
        m.samples_per_line = int(s * Fs * (235.362*3 + 5) / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 235.362 / 1000.0)
        m.samples_per_colour_gap = 0
        m.samples_per_pixel = int(s * Fs * 235.362 / (1000.0 * 320))
        m.samples_per_hsync = int(s * Fs * 5 / 1000.0)
        m.mode_string = "SC2 180"
        # Robot 24
        m = self.modes[Mode.ROBOT24]
        m.width = 160; m.max_height = 120
        m.samples_per_line = int(s * Fs * (46 + 4) * 4 / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 46 / 1000.0)
        m.samples_per_colour_gap = int(s * Fs * 1.5 / 1000.0)
        m.samples_per_pixel = int(s * Fs * 46 / (1000.0 * 160))
        m.samples_per_hsync = int(s * Fs * 4 / 1000.0)
        m.mode_string = "Robot 24"
        # Robot 36
        m = self.modes[Mode.ROBOT36]
        m.width = 320; m.max_height = 240
        m.samples_per_line = int(s * Fs * (44*3 + 6*1.5 + 9) / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 44 / 1000.0)
        m.samples_per_colour_gap = int(s * Fs * 6 / 1000.0)
        m.samples_per_pixel = int(s * Fs * 44 / (1000.0 * 320))
        m.samples_per_hsync = int(s * Fs * 9 / 1000.0)
        m.mode_string = "Robot 36"
        # Robot 72
        m = self.modes[Mode.ROBOT72]
        m.width = 320; m.max_height = 240
        m.samples_per_line = int(s * Fs * (69 + 6) * 4 / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 69 / 1000.0)
        m.samples_per_colour_gap = int(s * Fs * 1.5 / 1000.0)
        m.samples_per_pixel = int(s * Fs * 69 / (1000.0 * 320))
        m.samples_per_hsync = int(s * Fs * 6 / 1000.0)
        m.mode_string = "Robot 72"
        # BW 8
        m = self.modes[Mode.BW8]
        m.width = 160; m.max_height = 120
        m.samples_per_line = int(s * Fs * (60 + 7) / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 60 / 1000.0)
        m.samples_per_colour_gap = 0
        m.samples_per_pixel = int(s * Fs * 60 / (1000.0 * 160))
        m.samples_per_hsync = int(s * Fs * 7 / 1000.0)
        m.mode_string = "B&W 8"
        # BW 12
        m = self.modes[Mode.BW12]
        m.width = 160; m.max_height = 120
        m.samples_per_line = int(s * Fs * (93 + 7) / 1000.0)
        m.samples_per_colour_line = int(s * Fs * 93 / 1000.0)
        m.samples_per_colour_gap = 0
        m.samples_per_pixel = int(s * Fs * 93 / (1000.0 * 160))
        m.samples_per_hsync = int(s * Fs * 7 / 1000.0)
        m.mode_string = "B&W 12"
        # BW 24 / BW 36 (12 ms sync + scan, as sstv_encoder.py sends them)
        for mode, scan_ms, name in ((Mode.BW24, 88, "B&W 24"), (Mode.BW36, 138, "B&W 36")):
            m = self.modes[mode]
            m.width = 320; m.max_height = 240
            m.samples_per_line = int(s * Fs * (scan_ms + 12) / 1000.0)
            m.samples_per_colour_line = int(s * Fs * scan_ms / 1000.0)
            m.samples_per_colour_gap = 0
            m.samples_per_pixel = int(s * Fs * scan_ms / (1000.0 * 320))
            m.samples_per_hsync = int(s * Fs * 12 / 1000.0)
            m.mode_string = name
    
    def reset(self):
        """Reset decoder to idle state."""
        self.state = DecoderState.DETECT_SYNC
        self.sync_state = SyncState.DETECT
        self.sync_counter = 0
        self.missed_sync_count = 0
        self.image_in_progress = False
        self.sample_number = 0
        self.last_good_sync = 0
        self.last_hsync_sample = 0
        self.smoothed_sample = 0
        self.smoothed_px = 0
        self.last_phase = 0
        self.ssb_phase = 0
        self.ssb_filter = HalfBandFilter2()
        self._pend = None; self._cand = None; self._cand_n = 0
        self._prev_err = None; self._prev_corr = 0.0; self._prev_k = None
        self._last_px = 0
    
    def _refine_sync(self, pf):
        """Track the END edge of the sync pulse after the detector fired; when found,
        pull the line clock onto it (pair-averaged). Called once per sample in DECODE_LINE."""
        n = self.sample_number
        if self._cand is not None:
            if pf >= 1350:
                self._cand_n += 1
                if self._cand_n >= 6:
                    t = self._cand; self._cand = None; self._pend = None
                    msl = self.mean_samples_per_line
                    if msl <= 0:
                        return
                    ims_edge = self.image_sample - (n - t) * self.scale
                    E = self.scale * self.Fs * self.sync_end_ms / 1000.0
                    k = int(round((ims_edge - E) / msl))
                    err = ims_edge - E - k * msl
                    if self.sync_pair_avg and self._prev_err is not None and self._prev_k == k - 1:
                        e_avg = 0.5 * (err + (self._prev_err - self._prev_corr))
                    else:
                        e_avg = err
                    corr = self.sync_ref_gain * e_avg
                    self.image_sample -= int(corr)
                    self._prev_err, self._prev_corr, self._prev_k = err, corr, k
                    self.ref_log.append((n, t, err / self.scale / self.Fs * 1000.0, (t - self._pend_fire) / self.Fs * 1000.0))
                    if len(self.ref_log) > 1000:      # analysis log only; keep it small
                        del self.ref_log[:500]
                    return
            else:
                self._cand = None; self._cand_n = 0
        if self._pend is not None:
            # the 12 ms syncs of B&W 24 / 36 end later than the others'
            window = 0.012 if self.decode_mode in BY_HEADER else 0.008
            if n - self._pend > int(window * self.Fs):
                self._pend = None; self._cand = None
                return
            last = self._last_px
            if self._cand is None and last < 1350 <= pf and n - self._pend >= int(0.0003 * self.Fs):
                self._cand = (n - 1) + (1350 - last) / float(pf - last)
                self._cand_n = 0
    
    def _frequency_to_brightness(self, freq):
        brightness = (256 * (freq - 1500)) // (2300 - 1500)
        return max(0, min(255, brightness))
    
    def _get_frequency_sample(self, audio):
        """Convert audio sample to frequency estimate via IQ demod."""
        audio = int(audio) >> 1
        
        # Frequency shift by +Fs/4
        phase = self.ssb_phase
        audio_i = [audio, 0, -audio, 0]
        audio_q = [0, -audio, 0, audio]
        ii = audio_i[phase]
        qq = audio_q[phase]
        
        ii, qq = self.ssb_filter.filter(ii, qq)
        
        # Frequency shift by -Fs/4
        sample_i_table = [-qq, -ii, qq, ii]
        sample_q_table = [ii, -qq, -ii, qq]
        si = sample_i_table[phase]
        sq = sample_q_table[phase]
        
        self.ssb_phase = (self.ssb_phase + 1) & 3
        
        # Rectangular to polar
        magnitude, raw_phase = cordic_rectangular_to_polar(si, sq)
        
        # Ensure int16 wrapping for phase (match C++ int16_t behavior)
        raw_phase = raw_phase & 0xFFFF
        if raw_phase >= 0x8000:
            raw_phase -= 0x10000
        
        # Phase difference â†’ frequency (int16 subtraction with wrapping)
        freq_diff = (self.last_phase - raw_phase) & 0xFFFF
        if freq_diff >= 0x8000:
            freq_diff -= 0x10000
        self.last_phase = raw_phase
        
        # Scale to Hz (original C++ uses Fs here, was hardcoded to 15000)
        sample_freq = (freq_diff * self.Fs) >> 16
        
        # Smoothing IIR filter (match C++ uint32_t behavior)
        # The C++ uses: smoothed = ((smoothed << 3) + sample - smoothed) >> 3
        # Which is equivalent to: smoothed += (sample - smoothed) / 8  (low-pass)
        self.smoothed_sample = (
            (self.smoothed_sample * 7 + sample_freq + 4) >> 3
            if self.smoothed_sample > 0
            else sample_freq
        )
        smoothed = max(1000, min(2500, int(self.smoothed_sample)))
        
        self.waterfall_freq = smoothed
        self.waterfall_mag = magnitude
        
        return smoothed
    
    def _pixel_x(self, img_sample_in_colour, colour_span):
        """Bresenham-style pixel mapping - eliminates fixed-point beat pattern."""
        m = self.modes[self.decode_mode]
        if colour_span <= 0:
            return 0
        x = (img_sample_in_colour * m.width) // colour_span
        return min(x, m.width - 1)
    
    def _sample_to_pixel(self, img_sample):
        """Map sample offset to (x, y, colour). colour=4 means non-displayable."""
        dm = self.decode_mode
        m = self.modes[dm]
        colourmap_gbr = [1, 2, 0, 4]  # g-b-r â†’ r-g-b
        
        if self.mean_samples_per_line == 0:
            return 0, 0, 4
        
        if dm in (Mode.MARTIN_M1, Mode.MARTIN_M2):
            img_sample += int(self.scale * self.Fs * 2.0 / 1000.0)
            img_sample -= m.samples_per_hsync
            if img_sample < 0:
                return 0, 0, 4
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            colour = img_sample // m.samples_per_colour_line
            img_sample -= colour * m.samples_per_colour_line
            colour = colourmap_gbr[min(colour, 3)]
            x = self._pixel_x(img_sample, m.samples_per_colour_line)
            return x, y, colour
        
        elif dm == Mode.ROBOT36:
            img_sample -= m.samples_per_hsync + int(self.scale * self.Fs * self.r36_offset_ms / 1000.0)
            if img_sample < 0:
                return 0, 0, 4
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            if img_sample < m.samples_per_colour_line * 2:
                colour = 0
                x = self._pixel_x(img_sample, m.samples_per_colour_line * 2)
            elif img_sample < m.samples_per_colour_line * 2 + self.modes[Mode.ROBOT36].samples_per_colour_gap:
                colour = 3
                x = self._pixel_x(img_sample - m.samples_per_colour_line * 2, m.samples_per_colour_line)
            else:
                colour = 1 + (y % 2)
                img_sample -= m.samples_per_colour_line * 2 + self.modes[Mode.ROBOT36].samples_per_colour_gap
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            return x, y, colour
        
        elif dm in (Mode.ROBOT24, Mode.ROBOT72):
            img_sample += int(self.scale * self.Fs * 5.0 / 1000.0)
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            spc = m.samples_per_colour_line + m.samples_per_hsync
            if img_sample < 2 * spc:
                colour = 0
                img_sample -= 2 * m.samples_per_hsync
                if img_sample < 0:
                    return 0, 0, 4
                x = self._pixel_x(img_sample, 2 * m.samples_per_colour_line)
            elif img_sample < 3 * spc:
                colour = 1
                img_sample -= m.samples_per_hsync + 2 * spc
                if img_sample < 0:
                    return 0, 0, 4
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            elif img_sample < 4 * spc:
                colour = 2
                img_sample -= m.samples_per_hsync + 3 * spc
                if img_sample < 0:
                    return 0, 0, 4
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            else:
                return 0, 0, 4
            return x, y, colour
        
        elif dm in (Mode.BW8, Mode.BW12):
            img_sample += int(self.scale * self.Fs * 3.0 / 1000.0)
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            spc = m.samples_per_colour_line + m.samples_per_hsync
            if img_sample < spc:
                colour = 0
                img_sample -= m.samples_per_hsync
                if img_sample < 0:
                    return 0, 0, 4
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            else:
                return 0, 0, 4
            return x, y, colour
        
        elif dm in BY_HEADER:
            # the line starts where the sync ends
            ms = self.scale * self.Fs / 1000.0
            if self.sync_ref == 'end':
                img_sample -= int(ms * self.sync_end_ms)
            else:
                img_sample -= m.samples_per_hsync - int(ms * 4.0)
            if img_sample < 0:
                return 0, 0, 4
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            if img_sample >= m.samples_per_colour_line:
                return 0, 0, 4
            return self._pixel_x(img_sample, m.samples_per_colour_line), y, 0

        elif dm in (Mode.SCOTTIE_S1, Mode.SCOTTIE_S2, Mode.SCOTTIE_DX):
            img_sample += int(self.scale * self.Fs * 1.0 / 1000.0)
            img_sample -= m.samples_per_colour_line + m.samples_per_hsync
            if img_sample < 0:
                return 0, 0, 4
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            if img_sample < 2 * m.samples_per_colour_line:
                colour = img_sample // m.samples_per_colour_line
                img_sample -= colour * m.samples_per_colour_line
            else:
                img_sample -= 2 * m.samples_per_colour_line + m.samples_per_hsync
                if img_sample < 0:
                    return 0, 0, 4
                colour = 2 + img_sample // m.samples_per_colour_line
            colour = colourmap_gbr[min(colour, 3)]
            x = self._pixel_x(img_sample, m.samples_per_colour_line)
            return x, y, colour
        
        elif dm in (Mode.PD_50, Mode.PD_90, Mode.PD_120, Mode.PD_180):
            img_sample += int(self.scale * self.Fs * 1.0 / 1000.0)
            img_sample -= m.samples_per_hsync
            if img_sample < 0:
                return 0, 0, 4
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            colour = img_sample // m.samples_per_colour_line
            img_sample -= colour * m.samples_per_colour_line
            x = self._pixel_x(img_sample, m.samples_per_colour_line)
            return x, y, min(colour, 4)
        
        elif dm in (Mode.SC2_60, Mode.SC2_120, Mode.SC2_180):
            img_sample += int(self.scale * self.Fs * 1.0 / 1000.0)
            img_sample += int(self.scale * self.Fs * 1.25 / 1000.0)
            img_sample -= m.samples_per_hsync
            if img_sample < 0:
                return 0, 0, 4
            y = img_sample // self.mean_samples_per_line
            img_sample -= y * self.mean_samples_per_line
            if img_sample < m.samples_per_colour_line:
                colour = 0
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            elif img_sample < 2 * m.samples_per_colour_line:
                colour = 1
                img_sample -= m.samples_per_colour_line
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            elif img_sample < 3 * m.samples_per_colour_line:
                colour = 2
                img_sample -= 2 * m.samples_per_colour_line
                x = self._pixel_x(img_sample, m.samples_per_colour_line)
            else:
                return 0, 0, 4
            if img_sample < 0:
                return 0, 0, 4
            return x, y, colour
        
        return 0, 0, 4
    
    def _convert_line_to_rgb(self, pixel_y):
        """Convert accumulated line buffer to RGB array. Returns (line_rgb, y, w, h)."""
        dm = self.decode_mode
        m = self.modes[dm]
        w = m.width
        
        if dm in (Mode.PD_50, Mode.PD_90, Mode.PD_120, Mode.PD_180):
            h = m.max_height * 2
            # Two lines from one PD scan
            line1 = np.zeros((w, 3), dtype=np.uint8)
            line2 = np.zeros((w, 3), dtype=np.uint8)
            for x in range(w):
                y_val = int(self.line_buf[x, 0])
                cr = int(self.line_buf[x, 1])
                cb = int(self.line_buf[x, 2])
                line1[x] = _ycrcb_to_rgb(y_val, cr, cb)
                y2 = int(self.line_buf[x, 3])
                line2[x] = _ycrcb_to_rgb(y2, cr, cb)
            return [(line1, pixel_y * 2, w, h), (line2, pixel_y * 2 + 1, w, h)]
        
        elif dm in (Mode.ROBOT24, Mode.ROBOT72):
            h = m.max_height
            line = np.zeros((w, 3), dtype=np.uint8)
            for x in range(w):
                line[x] = _ycrcb_to_rgb(
                    int(self.line_buf[x, 0]),
                    int(self.line_buf[x, 1]),
                    int(self.line_buf[x, 2])
                )
            return [(line, pixel_y, w, h)]
        
        elif dm == Mode.ROBOT36:
            h = m.max_height
            # Detect chrominance phase
            count = sum(1 for x in range(min(40, w)) if self.line_buf[x, 3] > 128)
            if (count < 20 and pixel_y % 2 == 0) or (count > 20 and pixel_y % 2 == 1):
                crc, cbc = 1, 2
            else:
                crc, cbc = 2, 1
            fresh = 1 + (pixel_y % 2)
            self.r36_lines[pixel_y] = (self.line_buf[:w, 0].copy(),
                                       self.line_buf[:w, fresh].copy(),
                                       fresh == crc)
            line = np.zeros((w, 3), dtype=np.uint8)
            for x in range(w):
                line[x] = _ycrcb_to_rgb(
                    int(self.line_buf[x, 0]),
                    int(self.line_buf[x, crc]),
                    int(self.line_buf[x, cbc])
                )
            return [(line, pixel_y, w, h)]
        
        elif dm in (Mode.BW8, Mode.BW12, Mode.BW24, Mode.BW36):
            h = m.max_height
            line = np.zeros((w, 3), dtype=np.uint8)
            for x in range(w):
                v = int(self.line_buf[x, 0])
                line[x] = (v, v, v)
            return [(line, pixel_y, w, h)]
        
        else:
            # Martin, Scottie, SC2 - RGB modes
            h = m.max_height
            line = np.zeros((w, 3), dtype=np.uint8)
            for x in range(w):
                line[x] = _rgb_to_rgb888(
                    int(self.line_buf[x, 0]),
                    int(self.line_buf[x, 1]),
                    int(self.line_buf[x, 2])
                )
            return [(line, pixel_y, w, h)]
    
    def process_sample(self, audio_sample):
        """
        Process one audio sample (int16).
        Returns list of line results, or None.
        Each result: {'line_rgb': ndarray, 'y': int, 'width': int, 'height': int,
                      'mode': str, 'complete': bool}
        """
        return self._process_freq(self._get_frequency_sample(audio_sample))

    # ------------------------------------------------------------------
    # PERF: block processing. The per-sample front end (I/Q shift, half-band
    # FIR, CORDIC) is done with numpy over a whole block, bit-for-bit the same
    # as _get_frequency_sample. Only the light state machine runs per sample.
    # ------------------------------------------------------------------
    _HB_KS = list(range(2, 32, 2))                     # pair offsets used by the FIR
    _HB_COEFFS = HalfBandFilter2.TAPS[:15]

    def _frequencies_block(self, samples):
        a = np.asarray(samples, dtype=np.int64) >> 1
        n = len(a)
        if n == 0:
            return []
        ph = (self.ssb_phase + np.arange(n)) & 3
        zero = np.zeros(n, dtype=np.int64)
        ii = np.where(ph == 0, a, np.where(ph == 2, -a, zero))
        qq = np.where(ph == 1, -a, np.where(ph == 3, a, zero))

        # Half-band FIR with the same 64-entry history the scalar filter keeps
        f = self.ssb_filter
        p = f.pointer
        order = [(p + j) & 0x3F for j in range(1, 64)]  # oldest .. newest of last 63
        hist_i = f.bufi[order].astype(np.int64)
        hist_q = f.bufq[order].astype(np.int64)
        ext_i = np.concatenate((hist_i, ii))
        ext_q = np.concatenate((hist_q, qq))
        acc_i = ext_i[31:31 + n] * 16384
        acc_q = ext_q[31:31 + n] * 16384
        for k, c in zip(self._HB_KS, self._HB_COEFFS):
            acc_i = acc_i + (ext_i[k:k + n] + ext_i[62 - k:62 - k + n]) * c
            acc_q = acc_q + (ext_q[k:k + n] + ext_q[62 - k:62 - k + n]) * c
        fi = acc_i >> 15
        fq = acc_q >> 15
        # Update scalar filter state so it can continue sample by sample
        tail_i = ext_i[-64:]
        tail_q = ext_q[-64:]
        new_p = (p + n) & 0x3F
        idx = [(new_p + j) & 0x3F for j in range(64)]
        f.bufi[idx] = tail_i.astype(np.int16)
        f.bufq[idx] = tail_q.astype(np.int16)
        f.pointer = new_p

        # Frequency shift by -Fs/4
        si = np.select([ph == 0, ph == 1, ph == 2], [-fq, -fi, fq], fi)
        sq = np.select([ph == 0, ph == 1, ph == 2], [fi, -fq, -fi], fq)
        self.ssb_phase = (self.ssb_phase + n) & 3

        # Vectorized CORDIC (same integer steps as dsp.cordic_rectangular_to_polar)
        i32 = si.copy()
        q32 = sq.copy()
        neg = i32 < 0
        qpos = q32 > 0
        phase = np.zeros(n, dtype=np.int64)
        a_case = neg & qpos
        b_case = neg & ~qpos
        ti = i32.copy()
        i32 = np.where(a_case, q32, np.where(b_case, -q32, i32))
        q32 = np.where(a_case, -ti, np.where(b_case, ti, q32))
        phase = np.where(a_case, -_dsp._half_pi, np.where(b_case, _dsp._half_pi, 0)).astype(np.int64)
        for k in range(_dsp.CORDIC_ITERATIONS + 1):
            th = int(_dsp._thetas[k])
            pos = q32 >= 0
            ti = i32
            i32 = np.where(pos, i32 + (q32 >> k), i32 - (q32 >> k))
            q32 = np.where(pos, q32 - (ti >> k), q32 + (ti >> k))
            phase = np.where(pos, phase - th, phase + th)
        mag = ((i32 * _dsp._recip_gain) >> 14) & 0xFFFF
        raw = phase & 0xFFFF
        raw = np.where(raw >= 0x8000, raw - 0x10000, raw)

        prev = np.empty(n, dtype=np.int64)
        prev[0] = self.last_phase
        prev[1:] = raw[:-1]
        diff = (prev - raw) & 0xFFFF
        diff = np.where(diff >= 0x8000, diff - 0x10000, diff)
        self.last_phase = int(raw[-1])
        sample_freq = ((diff * self.Fs) >> 16).tolist()

        # Smoothing IIR (sequential, same integer maths as the scalar path)
        out = []
        px_out = []
        sm = self.smoothed_sample
        sp = self.smoothed_px
        k = self.pixel_smooth_shift
        km = (1 << k) - 1
        kr = 1 << (k - 1) if k > 0 else 0
        for sf in sample_freq:
            sm = (sm * 7 + sf + 4) >> 3 if sm > 0 else sf
            out.append(1000 if sm < 1000 else (2500 if sm > 2500 else int(sm)))
            sp = (sp * km + sf + kr) >> k if sp > 0 else sf
            px_out.append(1000 if sp < 1000 else (2500 if sp > 2500 else int(sp)))
        self.smoothed_sample = sm
        self.smoothed_px = sp
        self._px_block = px_out
        self.waterfall_freq = out[-1]
        self.waterfall_mag = int(mag[-1])
        return out

    def process_block(self, samples):
        """Process a block of int16 audio samples. Returns a list of results."""
        results = []
        proc = self._process_freq
        freqs = self._frequencies_block(samples)
        px = self._px_block
        for i, f in enumerate(freqs):
            self._px_sample = px[i]
            r = proc(f)
            if r:
                results.extend(r)
        self._px_sample = None
        return results

    def _process_freq(self, sample):
        """State machine for one frequency sample (Hz)."""
        # Detect sync pulses
        sync_found = False
        line_length = 0
        
        if self.sync_state == SyncState.DETECT:
            if sample < 1400 and self.last_sample >= 1400:
                self.sync_state = SyncState.CONFIRM
                self.sync_counter = 0
        elif self.sync_state == SyncState.CONFIRM:
            if sample < 1400:
                self.sync_counter += 1
            elif self.sync_counter > 0:
                self.sync_counter -= 1
            if self.sync_counter == 40:
                sync_found = True
                line_length = self.sample_number - self.last_hsync_sample
                self.last_hsync_sample = self.sample_number
                self.sync_state = SyncState.DETECT
        
        results = []
        
        if self.state == DecoderState.DETECT_SYNC:
            if sync_found:
                if self.force_mode is not None:
                    # Forced mode - wider tolerance for weak signals
                    mode_idx = int(self.force_mode)
                    expected = self.modes[mode_idx].samples_per_line // self.scale
                    if expected > 0:
                        lo = (90 * expected) // 100
                        hi = (110 * expected) // 100
                        if lo < line_length < hi:
                            self.decode_mode = self.force_mode
                            self.mean_samples_per_line = self.modes[mode_idx].samples_per_line
                            self.confirm_count = 0
                            self.state = DecoderState.CONFIRM_SYNC
                else:
                    # Auto-detect - original logic
                    least_error = 0xFFFFFFFF
                    # the header named a mode the line length can't tell: it wins
                    if self.hint_mode is not None:
                        candidates = (int(self.hint_mode),)
                        expected = self.modes[candidates[0]].samples_per_line // self.scale
                        if not (98 * expected) // 100 < line_length < (102 * expected) // 100:
                            candidates = None
                    else:
                        candidates = None
                    if candidates is None:
                        candidates = [i for i in range(Mode.NUM_MODES) if i not in BY_HEADER]
                    for mode_idx in candidates:
                        expected = self.modes[mode_idx].samples_per_line // self.scale
                        if expected > 0:
                            lo = (98 * expected) // 100
                            hi = (102 * expected) // 100
                            if lo < line_length < hi:
                                error = abs(line_length - expected)
                                if error < least_error:
                                    self.decode_mode = Mode(mode_idx)
                                    least_error = error
                                    self.mean_samples_per_line = self.modes[mode_idx].samples_per_line
                    if least_error < 0xFFFFFFFF:
                        self.confirm_count = 0
                        self.state = DecoderState.CONFIRM_SYNC
        
        elif self.state == DecoderState.CONFIRM_SYNC:
            if sync_found:
                expected = self.modes[self.decode_mode].samples_per_line // self.scale
                lo = (98 * expected) // 100
                hi = (102 * expected) // 100
                if lo < line_length < hi:
                    self.state = DecoderState.DECODE_LINE
                    self.confirmed_sync_sample = self.sample_number
                    self.pixel_accumulator = 0
                    self.pixel_n = 0
                    self.last_x = 0
                    self.last_y = 0
                    self.image_sample = 0
                    self.sync_timeout = self.timeout
                    self.image_in_progress = True
                    self.last_good_sync = self.sample_number
                    self._slant_lines = 0
                    self._slant_last = self.sample_number
                    self.current_mode_name = self.modes[self.decode_mode].mode_string
                    self.current_width = self.modes[self.decode_mode].width
                    m = self.modes[self.decode_mode]
                    if self.decode_mode in (Mode.PD_50, Mode.PD_90, Mode.PD_120, Mode.PD_180):
                        self.current_height = m.max_height * 2
                    else:
                        self.current_height = m.max_height
                    self.line_buf[:] = 0
                    self.r36_lines = {}
                else:
                    self.confirm_count += 1
                    if self.confirm_count == 4:
                        self.state = DecoderState.DETECT_SYNC
        
        elif self.state == DecoderState.DECODE_LINE:
            x, y, colour = self._sample_to_pixel(self.image_sample)
            m = self.modes[self.decode_mode]
            
            pixel_complete = False
            pixel = 0
            line_complete = False
            image_complete = False
            pixel_x = 0
            pixel_y = 0
            pixel_colour = 0
            
            if x != self.last_x and colour < 4 and self.pixel_n > 0:
                pixel_complete = True
                pixel = self.pixel_accumulator // self.pixel_n
                line_complete = y > self.last_y
                pixel_y = self.last_y
                pixel_x = self.last_x
                pixel_colour = colour
                self.pixel_accumulator = 0
                self.pixel_n = 0
                self.last_x = x
                self.last_y = y
            
            if y == 256 or y == m.max_height:
                self.state = DecoderState.DETECT_SYNC
                self.sync_counter = 0
                image_complete = True
            
            # Auto slant correction
            if sync_found:
                expected = m.samples_per_line // self.scale
                lo = (98 * expected) // 100
                hi = (102 * expected) // 100
                if lo < line_length < hi:
                    self.sync_timeout = self.timeout
                    self.last_good_sync = self.sample_number
                    self.missed_sync_count = 0
                    if self.sync_ref == 'end':
                        self._pend = self.sample_number; self._pend_fire = self.sample_number; self._cand = None
                    elif self.sync_lock > 0 and self.mean_samples_per_line > 0:
                        msl = self.mean_samples_per_line
                        k = (self.image_sample + msl // 2) // msl
                        err = self.image_sample - k * msl
                        self.image_sample -= int(err * self.sync_lock)
                    if self.auto_slant_correction:
                        samples_since = self.sample_number - self.confirmed_sync_sample
                        if samples_since > 0 and m.samples_per_line > 0:
                            # Line-count fix (Jase, 2026-11-30, always on): count lines
                            # from one accepted sync to the next instead of rounding the
                            # whole elapsed time, so a phone that plays up to ~1 % slow
                            # (>half a line late) can't make the count skip a line.
                            step = round(self.scale * (self.sample_number - self._slant_last) / m.samples_per_line)
                            self._slant_lines += max(1, step)
                            self._slant_last = self.sample_number
                            num_lines = self._slant_lines
                            if num_lines > 0:
                                new_mean = self.scale * samples_since // num_lines
                                self.mean_samples_per_line = (
                                    self.mean_samples_per_line
                                    - (self.mean_samples_per_line >> 2)
                                    + (new_mean >> 2)
                                )
                else:
                    # Sync pulse found but wrong line length for current mode
                    self.missed_sync_count += 1
                    if self.missed_sync_count >= self.missed_sync_limit:
                        self.state = DecoderState.DETECT_SYNC
                        self.sync_counter = 0
                        image_complete = True
            else:
                self.sync_timeout -= 1
                if self.sync_timeout <= 0:
                    self.state = DecoderState.DETECT_SYNC
                    self.sync_counter = 0
                    image_complete = True
            
            if pixel_complete:
                if pixel_x < 640 and pixel_colour < 4:
                    self.line_buf[pixel_x, pixel_colour] = max(0, min(255, pixel))
            
            if line_complete:
                line_results = self._convert_line_to_rgb(pixel_y)
                for lr, ly, lw, lh in line_results:
                    results.append({
                        'line_rgb': lr,
                        'y': ly,
                        'width': lw,
                        'height': lh,
                        'mode': self.current_mode_name,
                        'complete': False,
                        'sample': self.sample_number,
                    })
            
            if image_complete:
                self.image_in_progress = False
                results.append({
                    'line_rgb': None,
                    'y': -1,
                    'width': self.current_width,
                    'height': self.current_height,
                    'mode': self.current_mode_name,
                    'complete': True,
                    'sample': self.sample_number,
                })
            
            pf = sample if self._px_sample is None else self._px_sample
            if self.sync_ref == 'end' and (self._pend is not None or self._cand is not None):
                self._refine_sync(pf)
            self.pixel_accumulator += self._frequency_to_brightness(pf)
            self.pixel_n += 1
            self.image_sample += self.scale
        
        self._last_px = sample if self._px_sample is None else self._px_sample
        self.sample_number += 1
        self.last_sample = sample
        
        return results if results else None
