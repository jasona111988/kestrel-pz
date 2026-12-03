"""
Boot static frames for each THEME (PNG for Atlas, raw RGB565 for the
framebuffer player that shows them during boot).
Same look as the samples Jase approved on 2026-11-28: snow in the round
frame, a slow rolling bright band and the odd interference line.

    python3 make_boot_static.py OUT_DIR      -> OUT_DIR/{amber,green,bw}/static-NN.png
"""
import os
import sys
import numpy as np
from PIL import Image

COLOURS = {'amber': (255, 176, 0), 'green': (60, 255, 70), 'bw': (235, 235, 235)}
W = H = 480
N = 16


def make(out_dir):
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.hypot(xx - 240, yy - 240)
    mask = r <= 240
    vign = np.clip(1.15 - (r / 240.0) ** 2 * 0.55, 0, 1)
    for name, col in COLOURS.items():
        rng = np.random.default_rng(7)          # same pattern for every theme
        d = os.path.join(out_dir, name)
        os.makedirs(d, exist_ok=True)
        c = np.array(col, dtype=np.float32)
        for f in range(N):
            n = rng.random((H // 2, W // 2)).astype(np.float32)
            n = np.repeat(np.repeat(n, 2, axis=0), 2, axis=1) ** 2.2 * 0.85
            band_y = (f * H // N * 2) % H
            band = np.exp(-((yy - band_y) / 18.0) ** 2) * 0.35
            lines = np.zeros((H, W), np.float32)
            for _ in range(rng.integers(1, 4)):
                y0 = rng.integers(0, H - 3)
                lines[y0:y0 + rng.integers(1, 3), :] = rng.uniform(0.3, 0.6)
            v = np.clip((n + band + lines) * vign, 0, 1)
            rgb = (v[..., None] * c).astype(np.uint8)
            rgb[~mask] = 0
            Image.fromarray(rgb, 'RGB').save(os.path.join(d, f'static-{f:02d}.png'), optimize=True)
            # raw RGB565 copy for the framebuffer player (boot/fb_static.py)
            r16 = (rgb[..., 0].astype(np.uint16) >> 3) << 11
            g16 = (rgb[..., 1].astype(np.uint16) >> 2) << 5
            b16 = rgb[..., 2].astype(np.uint16) >> 3
            (r16 | g16 | b16).astype('<u2').tofile(os.path.join(d, f'static-{f:02d}.rgb565'))


if __name__ == '__main__':
    make(sys.argv[1])
