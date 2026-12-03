"""
SSTV Encoder - Python port of PicoSSTV c_sstv_encoder
Generates audio samples for SSTV transmission.
Supports: Martin M1/M2, Scottie S1/S2/DX, PD 50/90/120/180,
          Robot 24/36/72, B&W 8/12/24/36
"""

import math
import numpy as np
from enum import IntEnum


class TxMode(IntEnum):
    MARTIN_M1 = 0
    MARTIN_M2 = 1
    SCOTTIE_S1 = 2
    SCOTTIE_S2 = 3
    SCOTTIE_DX = 4
    PD_50 = 5
    PD_90 = 6
    PD_120 = 7
    PD_180 = 8
    ROBOT_24 = 9
    ROBOT_36 = 10
    ROBOT_72 = 11
    BW_8 = 12
    BW_12 = 13
    BW_24 = 14
    BW_36 = 15


TX_MODE_NAMES = {
    TxMode.MARTIN_M1: "Martin M1",
    TxMode.MARTIN_M2: "Martin M2",
    TxMode.SCOTTIE_S1: "Scottie S1",
    TxMode.SCOTTIE_S2: "Scottie S2",
    TxMode.SCOTTIE_DX: "Scottie DX",
    TxMode.PD_50: "PD 50",
    TxMode.PD_90: "PD 90",
    TxMode.PD_120: "PD 120",
    TxMode.PD_180: "PD 180",
    TxMode.ROBOT_24: "Robot 24",
    TxMode.ROBOT_36: "Robot 36",
    TxMode.ROBOT_72: "Robot 72",
    TxMode.BW_8: "B&W 8",
    TxMode.BW_12: "B&W 12",
    TxMode.BW_24: "B&W 24",
    TxMode.BW_36: "B&W 36",
}

TX_MODE_FROM_NAME = {v: k for k, v in TX_MODE_NAMES.items()}

VIS_CODES = {
    TxMode.PD_50: 93, TxMode.PD_90: 94, TxMode.PD_120: 95, TxMode.PD_180: 97,
    TxMode.MARTIN_M1: 44, TxMode.MARTIN_M2: 45,
    TxMode.SCOTTIE_S1: 60, TxMode.SCOTTIE_S2: 61, TxMode.SCOTTIE_DX: 79,
    TxMode.ROBOT_24: 4, TxMode.ROBOT_36: 8, TxMode.ROBOT_72: 12,
    TxMode.BW_8: 2, TxMode.BW_12: 6, TxMode.BW_24: 10, TxMode.BW_36: 14,
}


def _rgb_to_ycrcb(r, g, b):
    # ITU-R BT.601 "studio range" (Y 16-235, Cr/Cb 16-240), the level range
    # standard SSTV software (MMSSTV, QSSTV, Robot36, SSTV Encoder) uses.
    # Was full range (Y 0-255) before 2026-11-29.
    y = 16 + ((66 * r + 129 * g + 25 * b + 128) >> 8)
    cb = 128 + ((-38 * r - 74 * g + 112 * b + 128) >> 8)
    cr = 128 + ((112 * r - 94 * g - 18 * b + 128) >> 8)
    return max(0, min(255, y)), max(0, min(255, cr)), max(0, min(255, cb))


def crop_to_aspect(arr, aspect):
    """Centre-crop an (h, w, 3) array to width/height = aspect."""
    h, w = arr.shape[:2]
    if h == 0 or w == 0 or abs(w / float(h) - aspect) < 0.005:
        return arr
    if w / float(h) > aspect:
        nw = max(1, int(round(h * aspect)))
        x = (w - nw) // 2
        return arr[:, x:x + nw]
    nh = max(1, int(round(w / aspect)))
    y = (h - nh) // 2
    return arr[y:y + nh]


class SSTVEncoder:
    """
    SSTV Encoder - generates audio samples from an image.
    
    Usage:
        encoder = SSTVEncoder(sample_rate=11025)
        samples = encoder.encode(image_array, mode=TxMode.MARTIN_M1,
                                 progress_callback=fn)
        # samples is a numpy int16 array of audio
    """
    
    def __init__(self, sample_rate=11025):
        self.Fs = sample_rate
        self.phase = 0
        self.residue_f16 = 0
        self.abort_flag = False
        
        # Build sin table
        self.sin_table = np.array(
            [int(round(32767.0 * math.sin(2.0 * i * math.pi / 1024.0)))
             for i in range(1024)], dtype=np.int16
        )
        
        self._samples = []  # accumulate output samples
    
    def _output_sample(self, val):
        self._samples.append(int(val))
    
    def _output_samples(self, frequency, num_samples):
        step = int((frequency * (1 << 32)) / self.Fs)
        for _ in range(num_samples):
            self._output_sample(self.sin_table[self.phase >> 22])
            self.phase = (self.phase + step) & 0xFFFFFFFF
    
    def _generate_tone(self, frequency, time_ms_f16):
        samples_exact = (self.Fs * time_ms_f16 // 1000) + self.residue_f16
        num_samples = samples_exact >> 16
        self.residue_f16 = samples_exact - (num_samples << 16)
        self._output_samples(frequency, num_samples)
    
    def _vis_bit(self, level):
        if level:
            self._generate_tone(1100, 30 << 16)
        else:
            self._generate_tone(1300, 30 << 16)
    
    def _calculate_parity(self, number):
        result = 0
        while number:
            result ^= (number & 1)
            number >>= 1
        return result
    
    def _vis_code(self, mode):
        vis = VIS_CODES.get(mode, 0)
        self._generate_tone(1200, 30 << 16)  # start bit
        # 7 data bits, LSB first, then even parity (standard VIS). It used to
        # send 8 data bits + parity, which made strict decoders see a parity error.
        for i in range(7):
            self._vis_bit(vis & 1)
            vis >>= 1
        self._vis_bit(self._calculate_parity(VIS_CODES.get(mode, 0)))
        self._generate_tone(1200, 30 << 16)  # stop bit
    
    def _get_pixel(self, image, width, height, y, x, colour):
        """Get pixel brightness mapped to SSTV frequency range."""
        if y >= height or x >= width:
            return 1500
        pixel = int(image[y, x, colour])
        return 1500 + ((2300 - 1500) * pixel) // 256
    
    def _get_pixel_raw(self, image, width, height, y, x, colour):
        if y >= height or x >= width:
            return 0
        return int(image[y, x, colour])
    
    def encode(self, image, mode, progress_callback=None):
        """
        Encode an image as SSTV audio.
        
        image: numpy array (height, width, 3) uint8 RGB
        mode: TxMode enum value
        progress_callback: optional fn(row, total_rows) called per row
        
        Returns: numpy int16 array of audio samples
        """
        self._samples = []
        self.phase = 0
        self.residue_f16 = 0
        self.abort_flag = False
        
        # Resize image to match mode dimensions
        img = self._prepare_image(image, mode)
        
        # Leader tone + VIS code
        self._generate_tone(1900, 300 << 16)
        self._generate_tone(1200, 10 << 16)
        self._generate_tone(1900, 300 << 16)
        self._vis_code(mode)
        
        # Mode-specific encoding
        if mode in (TxMode.MARTIN_M1, TxMode.MARTIN_M2):
            self._encode_martin(img, mode, progress_callback)
        elif mode in (TxMode.SCOTTIE_S1, TxMode.SCOTTIE_S2, TxMode.SCOTTIE_DX):
            self._encode_scottie(img, mode, progress_callback)
        elif mode in (TxMode.PD_50, TxMode.PD_90, TxMode.PD_120, TxMode.PD_180):
            self._encode_pd(img, mode, progress_callback)
        elif mode in (TxMode.ROBOT_24, TxMode.ROBOT_36, TxMode.ROBOT_72):
            self._encode_robot(img, mode, progress_callback)
        elif mode in (TxMode.BW_8, TxMode.BW_12, TxMode.BW_24, TxMode.BW_36):
            self._encode_bw(img, mode, progress_callback)
        
        return np.array(self._samples, dtype=np.int16)
    
    def _prepare_image(self, image, mode):
        """Centre-crop to the mode's shape, then resize - never stretch
        (Jase, 2026-11-30). EXIF rotation is applied where files are opened."""
        from PIL import Image
        params = self._get_mode_params(mode)
        w, h = params['width'], params['height']
        image = crop_to_aspect(np.asarray(image), w / float(h))
        img = Image.fromarray(np.ascontiguousarray(image))
        img = img.resize((w, h), Image.LANCZOS)
        return np.array(img)
    
    def _get_mode_params(self, mode):
        params = {
            TxMode.MARTIN_M1: {'width': 320, 'height': 240, 'colour_ms': 146.320},
            TxMode.MARTIN_M2: {'width': 320, 'height': 240, 'colour_ms': 73.216},
            TxMode.SCOTTIE_S1: {'width': 320, 'height': 240, 'colour_ms': 138.240},
            TxMode.SCOTTIE_S2: {'width': 320, 'height': 240, 'colour_ms': 88.064},
            TxMode.SCOTTIE_DX: {'width': 320, 'height': 256, 'colour_ms': 345.6},
            TxMode.PD_50: {'width': 320, 'height': 240, 'colour_ms': 91.520},
            TxMode.PD_90: {'width': 320, 'height': 240, 'colour_ms': 170.240},
            TxMode.PD_120: {'width': 640, 'height': 480, 'colour_ms': 121.600},
            TxMode.PD_180: {'width': 640, 'height': 480, 'colour_ms': 183.040},
            TxMode.ROBOT_24: {'width': 160, 'height': 120, 'colour_ms': 88.0},
            TxMode.ROBOT_36: {'width': 320, 'height': 240, 'colour_ms': 90.0},
            TxMode.ROBOT_72: {'width': 320, 'height': 240, 'colour_ms': 138.0},
            TxMode.BW_8: {'width': 160, 'height': 120, 'colour_ms': 56.0},
            TxMode.BW_12: {'width': 160, 'height': 120, 'colour_ms': 93.0},
            TxMode.BW_24: {'width': 320, 'height': 240, 'colour_ms': 88.0},
            TxMode.BW_36: {'width': 320, 'height': 240, 'colour_ms': 138.0},
        }
        return params.get(mode, params[TxMode.MARTIN_M1])
    
    def _encode_martin(self, img, mode, progress_cb):
        p = self._get_mode_params(mode)
        w, h = p['width'], p['height']
        colour_ms = p['colour_ms']
        hsync_f16 = int(4.862 * (1 << 16))
        gap_f16 = int(0.572 * (1 << 16))
        pixel_f16 = int(colour_ms * (1 << 16) / w)
        
        for row in range(h):
            if progress_cb:
                progress_cb(row, h)
            if self.abort_flag:
                return
            # GBR order
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(self._get_pixel(img, w, h, row, col, 1), pixel_f16)
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(self._get_pixel(img, w, h, row, col, 2), pixel_f16)
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(self._get_pixel(img, w, h, row, col, 0), pixel_f16)
            self._generate_tone(1500, gap_f16)
            self._generate_tone(1200, hsync_f16)
    
    def _encode_scottie(self, img, mode, progress_cb):
        p = self._get_mode_params(mode)
        w, h = p['width'], p['height']
        colour_ms = p['colour_ms']
        hsync_f16 = int(9.0 * (1 << 16))
        gap_f16 = int(1.5 * (1 << 16))
        pixel_f16 = int(colour_ms * (1 << 16) / w)
        
        for row in range(h):
            if progress_cb:
                progress_cb(row, h)
            if self.abort_flag:
                return
            # GBR with sync between B and R
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(self._get_pixel(img, w, h, row, col, 1), pixel_f16)
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(self._get_pixel(img, w, h, row, col, 2), pixel_f16)
            self._generate_tone(1200, hsync_f16)
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(self._get_pixel(img, w, h, row, col, 0), pixel_f16)
    
    def _encode_pd(self, img, mode, progress_cb):
        p = self._get_mode_params(mode)
        w, h = p['width'], p['height']
        colour_ms = p['colour_ms']
        hsync_f16 = int(20.0 * (1 << 16))
        gap_f16 = int(2.08 * (1 << 16))
        pixel_f16 = int(colour_ms * (1 << 16) / w)
        
        for row in range(0, h, 2):
            if progress_cb:
                progress_cb(row, h)
            if self.abort_flag:
                return
            # Convert to YCrCb
            row_y = np.zeros(w, dtype=np.uint8)
            row_cr = np.zeros(w, dtype=np.uint8)
            row_cb = np.zeros(w, dtype=np.uint8)
            for col in range(w):
                r = self._get_pixel_raw(img, w, h, row, col, 0)
                g = self._get_pixel_raw(img, w, h, row, col, 1)
                b = self._get_pixel_raw(img, w, h, row, col, 2)
                y, cr, cb = _rgb_to_ycrcb(r, g, b)
                row_y[col] = y
                row_cr[col] = cr
                row_cb[col] = cb
            
            self._generate_tone(1200, hsync_f16)
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_y[col])) // 256, pixel_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_cr[col])) // 256, pixel_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_cb[col])) // 256, pixel_f16)
            
            # Second row Y
            row_y2 = np.zeros(w, dtype=np.uint8)
            for col in range(w):
                r = self._get_pixel_raw(img, w, h, row + 1, col, 0)
                g = self._get_pixel_raw(img, w, h, row + 1, col, 1)
                b = self._get_pixel_raw(img, w, h, row + 1, col, 2)
                y2, _, _ = _rgb_to_ycrcb(r, g, b)
                row_y2[col] = y2
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_y2[col])) // 256, pixel_f16)
    
    def _encode_robot(self, img, mode, progress_cb):
        if mode == TxMode.ROBOT_36:
            self._encode_robot36(img, progress_cb)
            return
        
        p = self._get_mode_params(mode)
        w, h = p['width'], p['height']
        colour_ms = p['colour_ms']
        
        hsync_ms_map = {TxMode.ROBOT_24: 9, TxMode.ROBOT_72: 9}
        gap_ms_map = {TxMode.ROBOT_24: 6, TxMode.ROBOT_72: 6}
        hsync_f16 = int(hsync_ms_map[mode] * (1 << 16))
        gap_f16 = int(gap_ms_map[mode] * (1 << 16))
        pulse_f16 = int(3 * (1 << 16))
        pixel_f16 = int(colour_ms * (1 << 16) / w)
        
        for row in range(0, h, 2):
            if progress_cb:
                progress_cb(row, h)
            if self.abort_flag:
                return
            
            # Row 1 YCrCb
            row_y = np.zeros(w, dtype=np.uint8)
            row_cr = np.zeros(w, dtype=np.uint8)
            row_cb = np.zeros(w, dtype=np.uint8)
            for col in range(w):
                r, g, b = [self._get_pixel_raw(img, w, h, row, col, c) for c in range(3)]
                y, cr, cb = _rgb_to_ycrcb(r, g, b)
                row_y[col], row_cr[col], row_cb[col] = y, cr, cb
            
            self._generate_tone(1200, hsync_f16)
            self._generate_tone(1500, pulse_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_y[col])) // 256, pixel_f16)
            self._generate_tone(1500, gap_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_cr[col])) // 256, pixel_f16 // 2)
            
            if mode in (TxMode.ROBOT_72, TxMode.ROBOT_24):
                self._generate_tone(2300, gap_f16)
                for col in range(w):
                    self._generate_tone(1500 + (800 * int(row_cb[col])) // 256, pixel_f16 // 2)
            
            # Row 2
            for col in range(w):
                r, g, b = [self._get_pixel_raw(img, w, h, row + 1, col, c) for c in range(3)]
                y, cr, cb = _rgb_to_ycrcb(r, g, b)
                row_y[col], row_cr[col], row_cb[col] = y, cr, cb
            
            self._generate_tone(1200, hsync_f16)
            self._generate_tone(1500, pulse_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_y[col])) // 256, pixel_f16)
            
            if mode in (TxMode.ROBOT_72, TxMode.ROBOT_24):
                self._generate_tone(1500, gap_f16)
                for col in range(w):
                    self._generate_tone(1500 + (800 * int(row_cr[col])) // 256, pixel_f16 // 2)
            
            self._generate_tone(2300, gap_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_cb[col])) // 256, pixel_f16 // 2)

    def _encode_robot36(self, img, progress_cb):
        """Robot 36 encoding - dedicated method with spec-correct timings.
        
        Line structure (150ms):
          9ms sync (1200Hz) | 3ms porch (1500Hz) | 88ms Y |
          4.5ms separator (1500Hz even/2300Hz odd) | 1.5ms porch (1900Hz) |
          44ms chroma (R-Y on even, B-Y on odd)
        """
        w, h = 320, 240
        
        # Exact spec timings in f16 format
        sync_f16 = int(9.0 * (1 << 16))
        porch_f16 = int(3.0 * (1 << 16))
        y_pixel_f16 = int(88.0 * (1 << 16) / w)      # 88ms / 320 pixels
        sep_f16 = int(4.5 * (1 << 16))
        chroma_porch_f16 = int(1.5 * (1 << 16))
        c_pixel_f16 = int(44.0 * (1 << 16) / w)      # 44ms / 320 pixels
        
        for row in range(h):
            if progress_cb:
                progress_cb(row, h)
            if self.abort_flag:
                return
            
            # Convert row to YCrCb
            row_y = np.zeros(w, dtype=np.uint8)
            row_cr = np.zeros(w, dtype=np.uint8)
            row_cb = np.zeros(w, dtype=np.uint8)
            for col in range(w):
                r, g, b = [self._get_pixel_raw(img, w, h, row, col, c) for c in range(3)]
                y, cr, cb = _rgb_to_ycrcb(r, g, b)
                row_y[col], row_cr[col], row_cb[col] = y, cr, cb
            
            # Sync + porch
            self._generate_tone(1200, sync_f16)
            self._generate_tone(1500, porch_f16)
            
            # Y luminance scan (88ms)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_y[col])) // 256, y_pixel_f16)
            
            # Separator (frequency indicates which chroma follows)
            if row % 2 == 0:
                # Even line: separator 1500Hz, then R-Y (Cr)
                self._generate_tone(1500, sep_f16)
                self._generate_tone(1900, chroma_porch_f16)  # spec porch is 1900 Hz (was 1500)
                for col in range(w):
                    self._generate_tone(1500 + (800 * int(row_cr[col])) // 256, c_pixel_f16)
            else:
                # Odd line: separator 2300Hz, then B-Y (Cb)
                self._generate_tone(2300, sep_f16)
                self._generate_tone(1900, chroma_porch_f16)  # spec porch is 1900 Hz (was 1500)
                for col in range(w):
                    self._generate_tone(1500 + (800 * int(row_cb[col])) // 256, c_pixel_f16)
    
    def _encode_bw(self, img, mode, progress_cb):
        bw_params = {
            TxMode.BW_8: (160, 120, 10.0, 56.0),
            TxMode.BW_12: (160, 120, 7.0, 93.0),
            TxMode.BW_24: (320, 240, 12.0, 88.0),
            TxMode.BW_36: (320, 240, 12.0, 138.0),
        }
        w, h, hsync_ms, scan_ms = bw_params[mode]
        hsync_f16 = int(hsync_ms * (1 << 16))
        pixel_f16 = int(scan_ms * (1 << 16) / w)
        
        for row in range(h):
            if progress_cb:
                progress_cb(row, h)
            if self.abort_flag:
                return
            row_y = np.zeros(w, dtype=np.uint8)
            for col in range(w):
                r, g, b = [self._get_pixel_raw(img, w, h, row, col, c) for c in range(3)]
                # B&W modes keep full-range brightness (the Atlas B&W decoder
                # shows the level directly)
                row_y[col] = max(0, min(255, (77 * r + 150 * g + 29 * b) >> 8))
            self._generate_tone(1200, hsync_f16)
            for col in range(w):
                self._generate_tone(1500 + (800 * int(row_y[col])) // 256, pixel_f16)
    
    def abort(self):
        self.abort_flag = True
