"""
DSP utilities for SSTV - ported from C++ PicoSSTV
Half-band filter, CORDIC rectangular-to-polar conversion
"""

import math
import numpy as np

# ─── CORDIC ───────────────────────────────────────────────────────────────────

CORDIC_ITERATIONS = 16
_thetas = np.zeros(CORDIC_ITERATIONS + 1, dtype=np.int16)
_half_pi = 16384
_recip_gain = 0


def cordic_init():
    global _thetas, _recip_gain
    k = 1.0
    for idx in range(CORDIC_ITERATIONS + 1):
        _thetas[idx] = int(round(math.atan(k) * 32768 / math.pi))
        k *= 0.5
    gain = 1.0
    for idx in range(CORDIC_ITERATIONS):
        d = 2.0 ** idx
        magnitude = math.sqrt(1 + (1.0 / d) * (1.0 / d))
        gain *= magnitude
    _recip_gain = int(32767 / gain)


def cordic_rectangular_to_polar(i_val, q_val):
    """Convert I/Q to magnitude and phase. Returns (magnitude, phase)."""
    i32 = int(i_val)
    q32 = int(q_val)

    if i32 < 0:
        temp_i = i32
        if q32 > 0:
            i32 = q32
            q32 = -temp_i
            phase = -_half_pi
        else:
            i32 = -q32
            q32 = temp_i
            phase = _half_pi
    else:
        phase = 0

    for idx in range(CORDIC_ITERATIONS + 1):
        temp_i = i32
        if q32 >= 0:
            i32 += q32 >> idx
            q32 -= temp_i >> idx
            phase -= int(_thetas[idx])
        else:
            i32 -= q32 >> idx
            q32 += temp_i >> idx
            phase += int(_thetas[idx])

    magnitude = (i32 * _recip_gain) >> 14
    return int(magnitude) & 0xFFFF, int(phase) & 0xFFFF


# ─── Half-Band Filter ────────────────────────────────────────────────────────

class HalfBandFilter2:
    """Half-band FIR filter - ported from C++ half_band_filter2"""
    
    BUF_SIZE = 64
    # Filter kernel coefficients (symmetric)
    TAPS = [1, -6, 16, -32, 60, -102, 164, -254, 381, -561,
            818, -1209, 1876, -3347, 10387, 16384]
    
    def __init__(self):
        self.bufi = np.zeros(self.BUF_SIZE, dtype=np.int16)
        self.bufq = np.zeros(self.BUF_SIZE, dtype=np.int16)
        self.pointer = 0
    
    def filter(self, i_val, q_val):
        """Apply half-band filter to I/Q sample pair. Returns (i_filtered, q_filtered)."""
        self.bufi[self.pointer] = np.int16(i_val)
        self.bufq[self.pointer] = np.int16(q_val)
        self.pointer = (self.pointer + 1) & 0x3F
        
        # Even-indexed taps
        even_indices = list(range(2, 62, 2))  # 2,4,6,...,60
        acc_i = 0
        acc_q = 0
        
        for tap_idx, coeff in enumerate(self.TAPS[:-1]):  # 15 symmetric pairs
            idx_a = (self.pointer + even_indices[tap_idx]) & 0x3F
            idx_b = (self.pointer + 62 - even_indices[tap_idx]) & 0x3F
            acc_i += (int(self.bufi[idx_a]) + int(self.bufi[idx_b])) * coeff
            acc_q += (int(self.bufq[idx_a]) + int(self.bufq[idx_b])) * coeff
        
        # Center tap
        idx31 = (self.pointer + 31) & 0x3F
        acc_i += int(self.bufi[idx31]) * 16384
        acc_q += int(self.bufq[idx31]) * 16384
        
        return int(acc_i >> 15), int(acc_q >> 15)


# Initialize CORDIC on import
cordic_init()
