"""
ATLAS Dot-Matrix Intro Animation
Adapted from dotmatrix_converterEX.py for launcher integration.
- Accepts screen surface instead of creating its own
- Uses shared CRT effects from common
- Returns when complete (no pygame.quit())
- Any button press skips to main menu
"""
import pygame
from PIL import Image
import numpy as np
import os
import glob
import time
import random
import pickle
import hashlib

from ..common import config
from ..common.crt_effects import CRTEffects, draw_round_mask

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb



# =============================================================================
# DOT MATRIX SETTINGS
# =============================================================================
DISPLAY_SIZE = 480
CONTENT_SIZE = 340       # Render area (smaller than 480 to fit in circle)
CONTENT_OFFSET_X = (DISPLAY_SIZE - CONTENT_SIZE) // 2
CONTENT_OFFSET_Y = (DISPLAY_SIZE - CONTENT_SIZE) // 2 - 30  # Shifted up 20px
RESOLUTION = 6           # 1=coarse ... 6=fine
SPEED = 95               # Dots drawn per frame during initial reveal
BRIGHTNESS = 25          # Threshold (lower = more dots visible)
FRAME_DURATION = 0.05    # Seconds per animation frame
LOOP_COUNT = 0           # Number of times to loop animation (then auto-exit)

# Resolution lookup tables
SPACING_MAP = {1: 20, 2: 12, 3: 8, 4: 5, 5: 4, 6: 3}
DOT_SIZE_MAP = {1: 16, 2: 10, 3: 7, 4: 4, 5: 3, 6: 2}

# Default frames path (relative to this file)
DEFAULT_FRAMES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'frames')
DEFAULT_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')


def process_image_to_dots(img_path, dots_x, dots_y, threshold, invert=False):
    """Convert an image to dot data"""
    img = Image.open(img_path).convert('L')
    if invert:
        img = Image.eval(img, lambda x: 255 - x)
    img_resized = img.resize((dots_x, dots_y), Image.Resampling.LANCZOS)
    return np.array(img_resized)


def get_cache_key(image_files, dots_x, dots_y, threshold):
    """Generate cache key from image files and settings"""
    file_info = []
    for img_path in image_files:
        mtime = os.path.getmtime(img_path)
        file_info.append(f"{img_path}:{mtime}")
    settings = f"{dots_x}x{dots_y}:{threshold}"
    combined = "|".join(file_info) + "|" + settings
    return hashlib.md5(combined.encode()).hexdigest()


def load_cached_dots(cache_file):
    """Load processed dot data from cache"""
    try:
        if os.path.exists(cache_file):
            with open(cache_file, 'rb') as f:
                data = pickle.load(f)
            print(f"Loaded {len(data['pixels'])} frames from cache")
            return data['pixels']
    except Exception as e:
        print(f"Cache load failed: {e}")
    return None


def save_cached_dots(cache_file, all_pixels, image_files, dots_x, dots_y, threshold):
    """Save processed dot data to cache"""
    try:
        os.makedirs(os.path.dirname(cache_file), exist_ok=True)
        cache_data = {
            'pixels': all_pixels,
            'image_files': image_files,
            'dots_x': dots_x,
            'dots_y': dots_y,
            'threshold': threshold
        }
        with open(cache_file, 'wb') as f:
            pickle.dump(cache_data, f)
        print(f"Saved cache: {cache_file}")
    except Exception as e:
        print(f"Cache save failed: {e}")


_DOT_STAMPS = {}


def _dot_stamp(radius):
    """Pixel offsets that pygame.draw.circle fills for a given radius."""
    offs = _DOT_STAMPS.get(radius)
    if offs is None:
        size = radius * 2 + 5
        c = size // 2
        tmp = pygame.Surface((size, size))
        tmp.fill((0, 0, 0))
        pygame.draw.circle(tmp, (255, 255, 255), (c, c), radius)
        arr = pygame.surfarray.pixels_red(tmp)
        xs, ys = np.nonzero(arr)
        del arr
        offs = list(zip((xs - c).tolist(), (ys - c).tolist()))
        _DOT_STAMPS[radius] = offs
    return offs


def draw_dots_to_surface(surface, pixels, dot_size, spacing, threshold):
    """Draw all dots for a frame to a surface.

    PERF: vectorized with numpy. Produces exactly the same pixels as drawing
    each dot with pygame.draw.circle (the old loop took ~100 ms per frame on
    a Pi Zero 2W, slower than the animation's 50 ms frame time).
    """
    ORANGE = _tc((255, 165, 0))
    surface.fill((0, 0, 0))
    pix = np.asarray(pixels, dtype=np.float64)
    rows, cols = np.nonzero(pix > threshold)
    if rows.size == 0:
        return
    normalized = (pix[rows, cols] - threshold) / (255 - threshold)
    sizes = np.maximum((dot_size * normalized).astype(int), 2)
    radii = np.maximum(sizes // 2, 1)
    cx = cols * spacing + spacing // 2
    cy = rows * spacing + spacing // 2
    w, h = surface.get_size()
    mask = np.zeros((w, h), dtype=bool)
    for r in np.unique(radii).tolist():
        sel = radii == r
        x0, y0 = cx[sel], cy[sel]
        for dx, dy in _dot_stamp(r):
            x, y = x0 + dx, y0 + dy
            ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
            mask[x[ok], y[ok]] = True
    px = pygame.surfarray.pixels3d(surface)
    px[mask] = ORANGE
    del px


def _draw_dots_to_surface_slow(surface, pixels, dot_size, spacing, threshold):
    """Original per-dot implementation (kept for reference/testing)"""
    ORANGE = _tc((255, 165, 0))
    surface.fill((0, 0, 0))
    dots_y, dots_x = pixels.shape

    for row in range(dots_y):
        for col in range(dots_x):
            brightness = pixels[row, col]
            if brightness > threshold:
                normalized = (brightness - threshold) / (255 - threshold)
                current_dot_size = int(dot_size * normalized)
                if current_dot_size < 2:
                    current_dot_size = 2
                if current_dot_size > 0:
                    center_x = col * spacing + spacing // 2
                    center_y = row * spacing + spacing // 2
                    radius = max(1, current_dot_size // 2)
                    pygame.draw.circle(surface, ORANGE, (center_x, center_y), radius)


def draw_dots_progressive(surface, pixels, dot_size, spacing, threshold, current_row, current_col):
    """Draw a single dot progressively for initial reveal animation"""
    ORANGE = _tc((255, 165, 0))
    brightness = pixels[current_row, current_col]

    if brightness > threshold:
        normalized = (brightness - threshold) / (255 - threshold)
        current_dot_size = int(dot_size * normalized)
        if current_dot_size < 2:
            current_dot_size = 2
        if current_dot_size > 0:
            center_x = current_col * spacing + spacing // 2
            center_y = current_row * spacing + spacing // 2
            radius = max(1, current_dot_size // 2)
            pygame.draw.circle(surface, ORANGE, (center_x, center_y), radius)


# Hidden way out to the Pi console (Jase, 2026-11-28): hold Back (Esc) for
# EXIT_HOLD_S seconds on the intro. A normal Back press does nothing here, so
# the app can't be closed by accident.
EXIT_HOLD_S = 13.0   # was 3 s; 13 s so it is not hit by accident (it also skips the lock), Jase 2026-11-30
_esc_down_since = [None]


def check_skip(input_handler):
    """Select skips the intro; holding Back for a few seconds closes the app."""
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            return 'quit'
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            if _esc_down_since[0] is None:
                _esc_down_since[0] = time.time()
        elif event.type == pygame.KEYUP and event.key == pygame.K_ESCAPE:
            _esc_down_since[0] = None
        input_handler.process_keyboard_event(event)

    _, select, _, back = input_handler.poll()
    if _esc_down_since[0] is not None and time.time() - _esc_down_since[0] >= EXIT_HOLD_S:
        _esc_down_since[0] = None
        return 'quit'
    if select:
        return 'skip'
    return None


def _lock_input(pad):
    """Lock screen title: input goes to the code pad (common/lock_screen.py).
    Holding Back still closes the app. Returns 'quit', 'used' or None."""
    used = None
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            return 'quit'
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            if _esc_down_since[0] is None:
                _esc_down_since[0] = time.time()
        elif event.type == pygame.KEYUP and event.key == pygame.K_ESCAPE:
            _esc_down_since[0] = None
        if pad.handle_event(event):
            used = 'used'
    if _esc_down_since[0] is not None and time.time() - _esc_down_since[0] >= EXIT_HOLD_S:
        _esc_down_since[0] = None
        return 'quit'
    return used


BOOT_STATIC_DIR = '/usr/share/atlas-boot-static'   # written by boot/apply_boot_theme.sh
BOOT_STATIC_FPS = 16


def load_boot_static(theme_name='amber'):
    """The power-on static frames (same as the Plymouth boot screen) as
    pygame surfaces, for the hand-over from boot screen to Atlas. Generated on
    the fly where the boot files are missing (e.g. on the PC)."""
    frames = []
    d = os.path.join(BOOT_STATIC_DIR, theme_name if theme_name in ('amber', 'green', 'bw') else 'amber')
    files = sorted(glob.glob(os.path.join(d, 'static-*.png')))
    try:
        for f in files:
            frames.append(pygame.image.load(f))
    except Exception as e:
        print(f"Boot static: {e}")
        frames = []
    if frames:
        return frames
    # fallback: same recipe as boot/make_boot_static.py, 8 frames
    col = {'green': (60, 255, 70), 'bw': (235, 235, 235)}.get(theme_name, (255, 176, 0))
    col = np.array(col, dtype=np.float32)
    W = H = DISPLAY_SIZE
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.hypot(xx - W / 2, yy - H / 2)
    vign = np.clip(1.15 - (r / (W / 2)) ** 2 * 0.55, 0, 1).astype(np.float32)
    rng = np.random.default_rng(7)
    for f in range(8):
        n = rng.random((H // 2, W // 2), dtype=np.float32)
        n = np.repeat(np.repeat(n, 2, axis=0), 2, axis=1) ** 2.2 * 0.85
        band = np.exp(-((yy - (f * 120) % H) / 18.0) ** 2) * 0.35
        v = np.clip((n + band) * vign, 0, 1)
        rgb = (v[..., None] * col).astype(np.uint8)
        frames.append(pygame.surfarray.make_surface(np.transpose(rgb, (1, 0, 2))))
    return frames


def _play_static(screen, clock, frames, seconds, t0):
    """Keep the boot static running (continues the boot screen's animation)."""
    n = 0
    while time.time() - t0 < seconds:
        pygame.event.pump()
        n = int((time.time() - t0) * BOOT_STATIC_FPS)    # keeps moving across calls
        screen.fill((0, 0, 0))
        screen.blit(frames[n % len(frames)], (0, 0))
        draw_round_mask(screen, DISPLAY_SIZE, DISPLAY_SIZE)
        pygame.display.flip()
        clock.tick(BOOT_STATIC_FPS)
    return frames[n % len(frames)]


ROLL_TIME = 2.4      # seconds of vertical-hold roll as the logo starts building


def _vertical_hold(screen, static_frames, t):
    """Detuned-CRT start: the picture rolls vertically (a dark blanking bar at
    the seam), slices jump sideways and the boot static fades off it. All of it
    settles to nothing over ROLL_TIME. Returns False once finished."""
    p = t / ROLL_TIME
    if p >= 1.0:
        return False
    k = (1.0 - p)
    H = DISPLAY_SIZE
    src = screen.copy()
    # roll: decelerating, lands exactly in place
    dy = int((k * k) * H * 2.6) % H
    screen.fill((0, 0, 0))
    screen.blit(src, (0, dy))
    screen.blit(src, (0, dy - H))
    bar = max(4, int(26 * k))
    screen.fill((0, 0, 0), pygame.Rect(0, dy - bar // 2, H, bar))
    # horizontal tearing
    n = int(10 * k)
    for _ in range(n):
        y = random.randint(0, H - 12)
        hgt = random.randint(3, 12)
        off = random.randint(-int(40 * k) - 1, int(40 * k) + 1)
        strip = screen.subsurface(pygame.Rect(0, y, H, hgt)).copy()
        screen.blit(strip, (off, y))
    # static fading off
    if static_frames:
        st = static_frames[int(t * 16) % len(static_frames)].copy()
        st.set_alpha(int(255 * min(1.0, k ** 1.6 * 1.1)))
        screen.blit(st, (0, 0))
    return True


def run_intro(screen, clock, input_handler, master_settings, boot_static=None,
              on_logo_start=None, lock_pad=None):
    """
    Run the dot-matrix intro animation.

    Returns:
        True  - completed normally or skipped, continue to main menu
        False - user quit (close window)
    """
    if not master_settings.get('intro_on_boot', True) and lock_pad is None:
        return True

    # Check for frames
    frames_dir = DEFAULT_FRAMES_DIR
    image_files = sorted(glob.glob(os.path.join(frames_dir, "*.png")))

    if not image_files:
        print(f"No intro frames found in {frames_dir}")
        print("Skipping intro animation")
        return True

    # Settings
    spacing = SPACING_MAP.get(RESOLUTION, 3)
    dot_size = DOT_SIZE_MAP.get(RESOLUTION, 2)
    threshold = BRIGHTNESS

    content_size = CONTENT_SIZE
    dots_x = content_size // spacing
    dots_y = content_size // spacing

    t_static = time.time()
    if not boot_static:
        # Show blank black screen while loading (no text)
        screen.fill((0, 0, 0))
        draw_round_mask(screen, DISPLAY_SIZE, DISPLAY_SIZE)
        pygame.display.flip()

    # Load or process dot data. At power-on this reads the intro frames from
    # a cold SD card (several seconds), so it runs in the background while
    # the boot static keeps moving (Jase, 2026-11-28: the static froze).
    result = {}

    def _load():
        cache_key = get_cache_key(image_files, dots_x, dots_y, threshold)
        cache_file = os.path.join(DEFAULT_CACHE_DIR, f"dotmatrix_{cache_key}.pkl")
        px = load_cached_dots(cache_file)
        if px is None:
            print(f"Processing {len(image_files)} intro frames...")
            px = []
            for img_path in image_files:
                px.append(process_image_to_dots(img_path, dots_x, dots_y, threshold, invert=False))
            save_cached_dots(cache_file, px, image_files, dots_x, dots_y, threshold)
        result['px'] = px

    if boot_static:
        import threading as _th
        th = _th.Thread(target=_load, daemon=True)
        th.start()
        while th.is_alive():
            _play_static(screen, clock, boot_static, time.time() - t_static + 0.1, t_static)
    else:
        _load()
    all_pixels = result['px']

    print(f"Intro: {len(all_pixels)} frames ready")

    # CRT effects
    crt = CRTEffects(DISPLAY_SIZE, DISPLAY_SIZE, master_settings)

    # Content surface (smaller, centered on screen)
    content_surface = pygame.Surface((content_size, content_size))
    content_surface.fill((0, 0, 0))

    # ── Phase 1: Progressive dot reveal of first frame ──
    pixels = all_pixels[0]
    current_row = 0
    current_col = 0
    dots_per_frame = max(1, SPEED)
    complete = False

    roll_t0 = None
    if boot_static:
        # Power-on: the boot static keeps running for a moment, then the logo
        # starts building under a decaying "vertical hold" roll with the
        # static fading off it (Jase, 2026-11-28)
        _play_static(screen, clock, boot_static, 0.3, t_static)
        roll_t0 = time.time()
        if on_logo_start:
            on_logo_start()

    while not complete:
        if lock_pad is not None:
            # locked: no skipping; dialling/Select finishes the logo at once
            result = _lock_input(lock_pad)
            if result == 'quit':
                return False
            if result == 'used':
                draw_dots_to_surface(content_surface, pixels, dot_size, spacing, threshold)
                current_row = dots_y
        else:
            result = check_skip(input_handler)
            if result == 'quit':
                return False
            if result == 'skip':
                return True

        dots_drawn = 0
        while dots_drawn < dots_per_frame and current_row < dots_y:
            draw_dots_progressive(content_surface, pixels, dot_size, spacing,
                                  threshold, current_row, current_col)
            current_col += 1
            if current_col >= dots_x:
                current_col = 0
                current_row += 1
            dots_drawn += 1

        if current_row >= dots_y:
            complete = True

        # Blit content centered on screen
        screen.fill((0, 0, 0))
        screen.blit(content_surface, (CONTENT_OFFSET_X, CONTENT_OFFSET_Y))
        crt.apply_all(screen)
        if roll_t0 is not None:
            if not _vertical_hold(screen, boot_static, time.time() - roll_t0):
                roll_t0 = None
        if lock_pad is not None:
            lock_pad.draw(screen)
        draw_round_mask(screen, DISPLAY_SIZE, DISPLAY_SIZE)
        pygame.display.flip()
        clock.tick(60)

    # ── Phase 2: Animate through all frames ──
    frame_index = 0
    last_frame_time = time.time()
    loops_completed = 0

    while True:
        if lock_pad is not None:
            if _lock_input(lock_pad) == 'quit':
                return False
            if lock_pad.update() == 'unlocked':
                return True
        else:
            result = check_skip(input_handler)
            if result == 'quit':
                return False
            if result == 'skip':
                return True

        current_time = time.time()
        if current_time - last_frame_time >= FRAME_DURATION:
            draw_dots_to_surface(content_surface, all_pixels[frame_index],
                                 dot_size, spacing, threshold)
            frame_index += 1
            if frame_index >= len(all_pixels):
                loops_completed += 1
                if LOOP_COUNT > 0 and loops_completed >= LOOP_COUNT and lock_pad is None:
                    return True
                frame_index = 0
            last_frame_time = current_time

        # Blit content centered on screen
        screen.fill((0, 0, 0))
        screen.blit(content_surface, (CONTENT_OFFSET_X, CONTENT_OFFSET_Y))
        crt.apply_all(screen)
        if roll_t0 is not None:
            if not _vertical_hold(screen, boot_static, time.time() - roll_t0):
                roll_t0 = None
        if lock_pad is not None:
            lock_pad.draw(screen)
        draw_round_mask(screen, DISPLAY_SIZE, DISPLAY_SIZE)
        pygame.display.flip()
        clock.tick(60)

    return True
