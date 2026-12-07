"""
CRT MALFUNCTION (Settings > SPFX), Jase 2026-12-01.

Real faults of old CRT television sets, drawn over whatever program is on
screen. A fault never clears on its own: smacking the set (the shock sensor)
fixes it. A smack never causes a fault.

Settings
  MALFUNCTION  off / on
  FREQUENCY    rare (45-90 min) / occasional (10-20 min) / frequent (30 s-5 min)
               / demo (5-15 s):
               random time until the next fault starts
  SEVERITY     light / medium / heavy: faults at that strength
               escalating: starts subtler than light, each new fault stronger
               and sooner than the last; a smack resets it
  Any severity: faults stack up over time (random ones, at most 5) until the
  set is smacked; a smack clears them all

The faults (FAULTS below). Removed after Jase's test run (2026-12-01):
horizontal hold loss (sideways diagonal tearing), height shrink, and size
pumping (replaced by 'bright'), retrace lines.
  roll       vertical hold lost: picture rolls, a theme-colour bar between the
             frames, speeding up / hesitating / stopping half way (Jase)
  collapse   vertical deflection failing: picture squashes into a band framed by
             static; from MEDIUM: down to a line, shrinks to a dot, springs back
  ghost      multipath ghost: faint double image, drifting out of phase
  jitter     sync jitter: strips of the picture jump sideways in bursts
  humbar     the scan element (scan line or hum bar, Settings > SCAN EFFECT)
             becomes one strong, very fast hum bar (level)
  bright     failing brightness: overbright, sinking dark, flicker, blackouts
  arc        flyback arcing (silent): flash, static of varied length and
             strength, the picture shudders; in clusters
  dropout    signal lost, on and off: glitches into the opening static and its
             hiss for 3-9 s, glitches back, again a few seconds later (always light)

Where it shows
  * Everywhere, by wrapping pygame.display.flip (like screen_power): the
    finished frame is copied, distorted, shown, then put back so programs that
    draw on top of the last frame are not disturbed.
  * Paused while SSTV / Teletype receive or send (they call busy()), during
    the intro, and while the screen sleeps.
  * Lock screen: only the vertical hold roll can happen there; a smack fixes it
    even while locked (main.py sets the context).

Shock sensor: SW-520D ball tilt switch on GPIO22 (physical pin 15) and GND
(pin 14 or any GND), internal pull-up. A knock makes the ball bounce: two or more contact
changes within SMACK_WINDOW_S count as one smack.

TEST MODE (Jase, 2026-12-01): 'malfunction_demo': true in config/master.json.
On the main menu one fault at a time is shown, numbered, its strength
cycling LIGHT / MEDIUM / HEAVY (DEMO_STEP_S each). A smack (or `echo smack`)
fixes it and the next one starts; after the last (all stacked) it starts over. Works whatever MALFUNCTION
is set to. Set it to false (or delete it) to switch the test mode off.

Remote test from SSH:
  echo smack > ~/atlas_keys            # same as hitting the sensor
  echo fault:roll > ~/atlas_keys       # start a fault now (any name above)
  echo fault:all > ~/atlas_keys        # every fault at once
"""
import math
import random
import threading
import time

import pygame

try:
    from .theme import c as _tc, current as _theme_now
except ImportError:  # pragma: no cover
    def _tc(rgb):
        return rgb

    def _theme_now():
        return 'amber'

try:
    import RPi.GPIO as GPIO
    HAS_GPIO = True
except ImportError:
    HAS_GPIO = False

PIN_SHOCK = 22              # physical pin 15 (was the unused BACK button pin)
SMACK_WINDOW_S = 0.3        # contact changes this close together = a knock
SMACK_EDGES = 2
SMACK_COOLDOWN_S = 0.6

FAULTS = ['roll', 'collapse', 'ghost', 'jitter',
          'humbar', 'bright', 'arc', 'dropout']
LOCK_FAULTS = ('roll',)     # all that may show on the lock screen (Jase)

FREQUENCY = {               # seconds until the next fault
    'rare': (45 * 60, 90 * 60),             # (Jase, 2026-12-01)
    'occasional': (10 * 60, 20 * 60),
    'frequent': (30, 5 * 60),
    'demo': (5, 15),                        # for showing it off (Jase, 2026-12-01)
}
FREQ_OPTIONS = list(FREQUENCY)
SEVERITY_OPTIONS = ['light', 'medium', 'heavy', 'escalating']
STRENGTH = {'light': 0.3, 'medium': 0.6, 'heavy': 1.0}

ESC_START = 0.2             # escalating: strength of the first fault (subtler
ESC_STEP = 0.16             # ... + this per fault since the last smack
ESC_SOONER = 0.75           # each next fault comes this much sooner
ESC_MIN_GAP_S = 20.0
MAX_STACK = 5               # any severity: at most this many faults at once
BUSY_HOLD_S = 0.6           # busy() keeps faults paused this long

GLOW = (255, 200, 80)       # amber palette, themed through _tc
BRIGHT = (255, 176, 0)

# ─── state ───────────────────────────────────────────────────────────────
_lock = threading.Lock()
_enabled = False
_freq = 'occasional'
_severity = 'medium'
_faults = {}                # name -> {'state': {...}}
_level = 0                  # escalating: faults since the last smack
_clock = 0.0                # seconds of running time (paused time excluded)
_next_at = None             # _clock value when the next fault starts
_last_flip = None
_busy_until = 0.0
_context = 'normal'         # 'normal' / 'lock' / 'paused'
_smack = False
_jolt_t = None              # _clock when a smack fixed things (recovery runs)
RECOVER_S = 1.8            # smack recovery: glitch burst, then roll back to normal (Jase)
GLITCH_S = 0.4
_installed = False
_real_flip = None
_buf = {}                   # scratch surfaces
_static = {'theme': None, 'frames': []}
_sound = None               # aplay process of the dropout static
_sensor = None
_allowed = set(FAULTS)      # Settings > FAULT TYPES

DEMO_STEP_S = 6.0           # test mode: seconds per strength
DEMO_STACK = ['roll', 'ghost', 'jitter', 'humbar', 'bright']
_demo = False               # test mode on (master.json 'malfunction_demo')
_demo_menu = False          # main menu is on screen
_demo_clock = 0.0
_demo_item = None           # (fault index, strength name) now showing
_demo_idx = 0
_demo_label = ''
_demo_font = None


# ─── settings ────────────────────────────────────────────────────────────

def apply_settings(settings):
    global _enabled, _freq, _severity, _demo, _allowed
    s = settings or {}
    _demo = bool(s.get('malfunction_demo', False))
    # Settings > SPFX > FAULT TYPES (Jase): faults switched off never start,
    # and one switched off while showing goes away
    _allowed = {f for f in FAULTS if str(s.get('mf_' + f, 'on')).lower() != 'off'}
    if not _demo:
        for f in [f for f in _faults if f not in _allowed]:
            _faults.pop(f, None)
            if f == 'dropout':
                _stop_sound()
    on = str(s.get('malfunction', 'off')).lower() == 'on'
    freq = str(s.get('malfunction_freq', 'occasional')).lower()
    sev = str(s.get('malfunction_severity', 'medium')).lower()
    with _lock:
        if freq not in FREQUENCY:
            freq = 'occasional'
        if sev not in SEVERITY_OPTIONS:
            sev = 'medium'
        changed = (on != _enabled) or (freq != _freq)
        if sev != _severity and (sev == 'escalating') != (_severity == 'escalating'):
            changed = True
        _enabled, _freq, _severity = on, freq, sev
        if not on:
            _clear_locked()
        elif changed:
            _schedule_locked()


def _speech_quiet():
    """Speech-to-text listening / loading / decoding: faults pause to give the
    recognizer the CPU (Jase, 2026-12-07). Never imports speech itself."""
    import sys
    m = sys.modules.get('atlas_mini.common.speech')
    try:
        return m is not None and m.active()
    except Exception:
        return False


def busy():
    """SSTV / Teletype call this each frame while receiving or sending."""
    global _busy_until
    _busy_until = time.monotonic() + BUSY_HOLD_S


def set_context(ctx):
    """'normal', 'lock' (title screen asking for the code) or 'paused'."""
    global _context
    _context = ctx


def set_menu(on):
    """main.py: True while the main menu is on screen (test mode runs there)."""
    global _demo_menu
    _demo_menu = bool(on)


def smack():
    """The shock sensor was hit (or `echo smack`)."""
    global _smack
    _smack = True


def force(name):
    """Start a fault now (remote test)."""
    with _lock:
        names = FAULTS if name == 'all' else [name]
        for n in names:
            if n in FAULTS and n not in _faults:
                _faults[n] = {'state': {}, 'born': _clock}
                print(time.strftime("%H:%M:%S ") + f"[malfunction] {n} (forced)", flush=True)


def active():
    return list(_faults)


# ─── scheduling ──────────────────────────────────────────────────────────

def _gap():
    lo, hi = FREQUENCY.get(_freq, FREQUENCY['occasional'])
    g = random.uniform(lo, hi)
    if _severity == 'escalating':
        g = max(min(ESC_MIN_GAP_S, lo), g * (ESC_SOONER ** _level))
    return g


def _schedule_locked():
    global _next_at
    _next_at = _clock + _gap()


def _clear_locked():
    global _level, _faults
    _faults = {}
    _level = 0
    _stop_sound()


def _strength():
    if _demo_item is not None:
        return STRENGTH[_demo_item[1]]
    if _severity == 'escalating':
        return min(1.0, ESC_START + ESC_STEP * max(0, _level - 1))
    return STRENGTH.get(_severity, 0.6)


def _start_fault():
    global _level
    allowed = [f for f in (LOCK_FAULTS if _context == 'lock' else FAULTS) if f in _allowed]
    # every severity stacks faults over time, up to MAX_STACK, until a smack
    # (Jase, 2026-12-01); escalating also gets stronger and sooner each time
    if len(_faults) >= MAX_STACK:
        if _severity == 'escalating':
            _level += 1                       # no new fault, just worse
        return
    choices = [f for f in allowed if f not in _faults]
    if not choices:
        return
    name = random.choice(choices)
    _faults[name] = {'state': {}, 'born': _clock}
    _level += 1
    print(time.strftime("%H:%M:%S ") + f"[malfunction] {name} starts (strength {_strength():.2f}, "
          f"{len(_faults)} active)", flush=True)


def _tick(dt):
    """Advance running time and start faults when due. Returns True if faults
    are drawn this frame."""
    global _clock, _smack, _jolt_t
    if _demo:
        return _demo_tick(dt)
    if _smack:
        _smack = False
        if _faults:
            print(time.strftime("%H:%M:%S ") + f"[malfunction] smack: cleared {', '.join(_faults)}", flush=True)
            _jolt_t = _clock
        with _lock:
            _clear_locked()
            if _enabled:
                _schedule_locked()
    if not _enabled:
        return False
    if _context == 'paused' or time.monotonic() < _busy_until or _speech_quiet():
        _stop_sound()
        return False
    _clock += dt
    with _lock:
        if _next_at is None:
            _schedule_locked()
        if _clock >= _next_at:
            _start_fault()
            _schedule_locked()
    return True


def _demo_tick(dt):
    """Test mode: one fault at a time on the main menu, numbered. Its strength
    cycles LIGHT / MEDIUM / HEAVY every DEMO_STEP_S; a smack fixes it (with the
    recovery) and the next fault starts (Jase: progression by hitting the sensor)."""
    global _clock, _smack, _demo_clock, _demo_item, _demo_label, _faults, _jolt_t, _demo_idx
    items = FAULTS + ['stack']
    if _smack:
        _smack = False
        if _faults:
            _faults = {}
            _stop_sound()
            _jolt_t = _clock
            _demo_idx = (_demo_idx + 1) % len(items)
            _demo_item = None
            _demo_label = ''
    if not (_demo_menu and _context == 'normal') or time.monotonic() < _busy_until:
        _stop_sound()
        return False
    _clock += dt
    if _jolt_t is not None and _clock - _jolt_t < RECOVER_S:
        return True                           # recovery plays, then the next fault
    idx = _demo_idx
    if _demo_item is None or _demo_item[0] != idx:
        _demo_clock = 0.0
        names = DEMO_STACK if items[idx] == 'stack' else [items[idx]]
        _faults = {n: {'state': {}, 'born': _clock} for n in names}
        print(time.strftime("%H:%M:%S ") + f"[malfunction] test {idx + 1}: {items[idx]}", flush=True)
    _demo_clock += dt
    sev = ('light', 'medium', 'heavy')[int(_demo_clock // DEMO_STEP_S) % 3]
    _demo_item = (idx, sev)
    name = 'ALL STACKED' if items[idx] == 'stack' else DEMO_NAMES.get(items[idx], items[idx].upper())
    _demo_label = f"{idx + 1}/{len(items)}  {name}  {sev.upper()}"
    return True


DEMO_NAMES = {
    'roll': 'VERTICAL HOLD', 'collapse': 'VERT COLLAPSE',
    'ghost': 'GHOSTING', 'jitter': 'SYNC JITTER', 'humbar': 'HUM BAR',
    'bright': 'BRIGHTNESS FAIL', 'arc': 'FLYBACK ARC', 'dropout': 'SIGNAL DROPOUT',
}


def _draw_demo_label(screen):
    global _demo_font
    if not _demo_label:
        return
    if _demo_font is None:
        _demo_font = pygame.font.Font(None, 28)
    W, H = screen.get_size()
    img = _demo_font.render(_demo_label, True, _tc(BRIGHT))
    x, y = (W - img.get_width()) // 2, H - 112
    screen.fill((0, 0, 0), (x - 8, y - 5, img.get_width() + 16, img.get_height() + 10))
    pygame.draw.rect(screen, _tc((150, 90, 0)),
                     (x - 8, y - 5, img.get_width() + 16, img.get_height() + 10), 1)
    screen.blit(img, (x, y))


# ─── drawing helpers ─────────────────────────────────────────────────────

def _surf(name, like):
    s = _buf.get(name)
    if s is None or s.get_size() != like.get_size():
        s = like.copy()
        _buf[name] = s
    return s


def _static_frames(convert=True):
    th = _theme_now()
    if _static['theme'] != th:
        try:
            from ..intro import load_boot_static
            frames = load_boot_static(th)
        except Exception as e:
            print(time.strftime("%H:%M:%S ") + f"[malfunction] static frames: {e}", flush=True)
            frames = []
        _static['theme'], _static['frames'], _static['conv'] = th, frames, False
    if convert and not _static.get('conv') and pygame.display.get_surface() is not None:
        try:
            _static['frames'] = [f.convert() for f in _static['frames']]
        except Exception:
            pass
        _static['conv'] = True
    return _static['frames']


def _cached(key, make):
    k = (key, _theme_now())
    s = _buf.get(k)
    if s is None:
        s = make()
        _buf[k] = s
    return s


def _bg_colour(src):
    """The program's own background (e.g. (10, 5, 0)): the most common colour
    on a ring just inside the round mask."""
    W, H = src.get_size()
    r = min(W, H) // 2 - 6
    counts = {}
    for i in range(24):
        a = i * math.pi / 12
        x = int(W / 2 + r * math.cos(a))
        y = int(H / 2 + r * math.sin(a))
        c = tuple(src.get_at((x, y)))[:3]
        counts[c] = counts.get(c, 0) + 1
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _fill_corners(src):
    """Paint the black outside-the-circle corners of a program frame in its
    background colour before it is rolled or squashed, so the old circle edge
    does not show (Jase: the scan line showed two different blacks)."""
    col = _bg_colour(src)
    if col == (0, 0, 0):
        return src
    W, H = src.get_size()

    def make():
        s = pygame.Surface((W, H))
        s.fill(col)
        hole = (255, 0, 255) if col != (255, 0, 255) else (254, 0, 255)
        pygame.draw.circle(s, hole, (W // 2, H // 2), min(W, H) // 2)
        s.set_colorkey(hole)
        return s
    corners = _cached(('corners', W, col), make)
    out = _surf('cornered', src)
    out.blit(src, (0, 0))
    out.blit(corners, (0, 0))
    return out


# ── geometric faults: src -> dst (dst fully redrawn) ──

BAR_VARIANTS = 6            # pre-made noisy bars, cycled for live-looking noise


def _make_bars(W, h):
    """Blanking bars that look like the real thing, not a solid stripe (Jase):
    soft gradient top and bottom, scanline rows, static noise and a few
    brighter streaks, a thin sync line, rows nudged sideways. Theme colours."""
    import numpy as np
    r, g, b = _tc(GLOW)
    rng = np.random.default_rng()
    y = (np.arange(h) + 0.5) / h
    profile = np.sin(np.pi * y) ** 0.8                    # soft top / bottom
    rows = np.where(np.arange(h) % 2 == 0, 1.0, 0.45)     # scanlines
    out = []
    for _ in range(BAR_VARIANTS):
        noise = rng.random((W // 2, h)) ** 2.2             # sparse speckle
        noise = np.repeat(noise, 2, axis=0)[:W]
        streak = (rng.random((1, h)) < 0.12) * rng.random((1, h)) * 0.6
        lum = (0.22 + 0.75 * noise + streak) * (profile * rows)[None, :]
        sync = int(h * 0.35)
        lum[:, sync] = np.maximum(lum[:, sync], 0.55 + 0.3 * rng.random(W))
        lum = np.clip(lum, 0, 1)
        rgb = np.stack([lum * r, lum * g, lum * b], axis=-1).astype(np.uint8)
        alpha = np.clip(lum * 1.4 + 0.25 * profile[None, :], 0, 1)
        surf = pygame.Surface((W, h), pygame.SRCALPHA, 32)
        pygame.surfarray.pixels3d(surf)[:] = rgb
        pygame.surfarray.pixels_alpha(surf)[:] = (alpha * 230).astype(np.uint8)
        out.append(surf)
    return out


BAR_SIZES = tuple(range(16, 145, 16))   # roll bar thick (Jase, test runs 2 + 3)


def _warm_bars(W):
    for h in BAR_SIZES:
        _cached(('bar', W, h), lambda: _make_bars(W, h))


def _theme_bar(dst, y, h, W, blank=True):
    """Bar between the rolling frames (Jase: the screen is black, so a black
    blanking bar would not show): a noisy, scanlined bar in the theme colour.
    blank=False lays the static over the picture instead of blanking it."""
    H = dst.get_height()
    h = min(BAR_SIZES, key=lambda b: abs(b - h))   # few sizes, made once (_warm_bars)
    bars = _cached(('bar', W, h), lambda: _make_bars(W, h))
    bar = bars[random.randrange(len(bars))]
    yy = y % H
    if blank:
        dst.fill((0, 0, 0), (0, yy, W, h))                # picture is blanked here
    off = random.randint(-3, 3)
    dst.blit(bar, (off, yy))
    if yy + h > H:
        if blank:
            dst.fill((0, 0, 0), (0, 0, W, yy + h - H))
        dst.blit(bar, (off, yy - H))


def _roll(src, dst, m, st, t, dt):
    """Vertical hold lost. The picture does not roll at one speed: it runs,
    crawls, hesitates (often split half off the top and bottom), lurches."""
    W, H = src.get_size()
    if 'y' not in st:
        st.update(y=random.uniform(0, H), v=0.0, target=0.0, until=0.0)
    if t >= st['until']:
        # stronger = faster and wilder (Jase, run 4): light mostly crawls and
        # hesitates, heavy mostly runs and lurches
        weights = {'run': 2 + 4 * m, 'crawl': 3 - 2 * m, 'hesitate': 3.5 - 2 * m,
                   'lurch': 0.3 + 2.2 * m}
        mood = random.choices(list(weights), weights=list(weights.values()))[0]
        fast = 60 + 900 * m ** 1.5
        if mood == 'run':
            st['target'], dur = random.uniform(0.5, 1.0) * fast, random.uniform(0.8, 2.5)
        elif mood == 'crawl':
            st['target'], dur = random.uniform(8, 35) * (1 + 2 * m), random.uniform(1.0, 3.0)
        elif mood == 'hesitate':
            st['target'], dur = 0.0, random.uniform(0.4, 2.2) * (1.2 - 0.6 * m)
        else:
            st['target'], dur = fast * random.uniform(1.4, 2.0), random.uniform(0.2, 0.5)
        if random.random() < 0.15 * m:        # sometimes it slips backwards a little
            st['target'] = -random.uniform(10, 40)
        st['mood'], st['until'] = mood, t + dur
    st['v'] += (st['target'] - st['v']) * min(1.0, dt * (2.5 + 3 * m))
    bob = math.sin(t * 9.0) * 2.5 if st.get('mood') == 'hesitate' else 0.0
    st['y'] = (st['y'] + st['v'] * dt) % H
    dy = int(st['y'] + bob) % H
    bar = int((12 + 14 * m) * 5.3)            # 4x, then 1/3 thicker again (Jase)
    src = _fill_corners(src)
    dst.blit(src, (0, dy))
    dst.blit(src, (0, dy - H))
    _theme_bar(dst, dy - bar, bar, W)
    frames = _static_frames()                 # more static overall (Jase)
    if frames:
        fr = frames[random.randrange(len(frames))]
        fr.set_alpha(int(35 + 45 * m))
        dst.blit(fr, (0, 0))
        fr.set_alpha(None)


def _dot(W, H):
    """The bright dot a CRT leaves in the middle when it collapses completely."""
    def make():
        R = 26
        s = pygame.Surface((2 * R, 2 * R), pygame.SRCALPHA)
        col = _tc(GLOW)[:3]
        for r in range(R, 0, -1):
            a = int(255 * (1 - r / R) ** 2.2)
            pygame.draw.circle(s, (*col, a), (R, R), r)
        pygame.draw.circle(s, (255, 255, 255) if _theme_now() == 'bw' else _tc((255, 235, 180)), (R, R), 3)
        return s
    return _cached('dot', make)


def _collapse(src, dst, m, st, t, dt):
    """Vertical deflection failing: the picture squashes into a band framed by
    static at its edges (Jase, run 5). From MEDIUM up it keeps going: down to a
    single line, the line shrinks to a dot in the middle, then it springs back
    open and does it again."""
    W, H = src.get_size()
    bg = _bg_colour(src)
    src = _fill_corners(src)
    hold = 1.0 - 0.8 * m                                  # light .76, med .52, heavy .2
    flutter = 1.0 + 0.03 * math.sin(t * 7.0) + 0.015 * math.sin(t * 31.0)
    frac, width, dot = hold * flutter, 1.0, 0.0
    if m >= 0.5:
        if 'phase' not in st:
            st.update(phase='hold', t0=t, dur=random.uniform(1.5, 3.0))
        age = t - st['t0']
        if age >= st['dur']:
            nxt = {'hold': ('squash', 0.5), 'squash': ('shrink', 0.6),
                   'shrink': ('dot', random.uniform(0.5, 1.0)), 'dot': ('reset', 0.25),
                   'reset': ('hold', random.uniform(2.0, 5.0) * (1.4 - 0.6 * m))}[st['phase']]
            st.update(phase=nxt[0], t0=t, dur=nxt[1])
            age = 0.0
        p = min(1.0, age / st['dur'])
        ph = st['phase']
        line = 3.0 / H
        if ph == 'squash':
            frac = hold + (line - hold) * (p ** 1.5)
        elif ph == 'shrink':
            frac, width = line, 1.0 - (1.0 - 10.0 / W) * (p ** 0.8)
            dot = p
        elif ph == 'dot':
            frac, width, dot = line, 0.0, 1.0 - 0.4 * p
        elif ph == 'reset':                                # springs back open
            frac = line + (hold - line) * (1 - (1 - p) ** 3) * 1.08
            frac = min(frac, hold * 1.08)
    h = max(2, min(H, int(H * frac)))
    top = (H - h) // 2
    dst.fill(bg)
    if width >= 0.999:
        squashed = pygame.transform.scale(src, (W, h))
        dst.blit(squashed, (0, top))
        if h < 120:                                       # squashed beam = brighter
            dst.blit(squashed, (0, top), special_flags=pygame.BLEND_ADD)
    elif width > 0.0:
        w = max(2, int(W * width))
        line_s = pygame.transform.scale(src, (w, h))
        dst.blit(line_s, ((W - w) // 2, top))
        dst.blit(line_s, ((W - w) // 2, top), special_flags=pygame.BLEND_ADD)
        dst.fill(_tc(GLOW), ((W - w) // 2, H // 2 - 1, w, 2))
    if h <= 6 and width > 0.0:
        w = max(2, int(W * width))
        dst.fill(_tc(GLOW), ((W - w) // 2, H // 2 - 1, w, 2))
    if dot > 0:
        d = _dot(W, H)
        d.set_alpha(int(255 * dot))
        dst.blit(d, (W // 2 - d.get_width() // 2, H // 2 - d.get_height() // 2))
    # static framing the edges of the collapse, following it (Jase, run 5)
    if width > 0.0:
        sh = 16 if h > 30 else 16
        _theme_bar(dst, top - sh // 2 - 2, sh, W, blank=False)
        _theme_bar(dst, top + h - sh // 2 + 2, sh, W, blank=False)


def _ghost(src, dst, m, st, t, dt):
    dst.blit(src, (0, 0))
    dx = int(10 + 22 * m + math.sin(t * 0.5) * (3 + 6 * m) + math.sin(t * 2.7) * 1.5)
    src.set_alpha(int(50 + 90 * m))
    dst.blit(src, (dx, int(math.sin(t * 0.37) * 2 * m)))
    if m > 0.5:
        src.set_alpha(int(25 + 45 * m))
        dst.blit(src, (dx * 2 + 3, 0))
    src.set_alpha(None)


def _jitter(src, dst, m, st, t, dt):
    """Sync jitter (Jase, run 3): in bursts, bands of the picture - text and
    all - bend sideways in smooth, wavy, slightly noisy lines like a CRT losing
    horizontal sync for a moment. Row by row, never blocky."""
    W, H = src.get_size()
    dst.blit(src, (0, 0))
    if t >= st.get('next', 0.0):
        st['until'] = t + random.uniform(0.1, 0.18 + 0.3 * m)
        st['next'] = st['until'] + random.uniform(0.3, max(0.5, 2.5 - 1.8 * m))
        st['bands'] = [(random.randint(0, H - 40), random.randint(18, int(30 + 50 * m)),
                        random.uniform(-1, 1) * (6 + 22 * m), random.uniform(0.05, 0.25),
                        random.uniform(0, 6.3)) for _ in range(random.randint(1, 2 + int(2 * m)))]
    if t >= st.get('until', -1.0):
        return
    bg = _bg_colour(src)
    for y0, h, amp, freq, ph in st['bands']:
        h = min(h, H - y0)
        dst.fill(bg, (0, y0, W, h))
        ph2 = ph + t * 25
        for r in range(h):
            k = math.sin(math.pi * (r + 0.5) / h) ** 0.7      # eases in and out
            o = int(amp * k * (0.6 + 0.4 * math.sin(r * freq + ph2)) + random.uniform(-1.5, 1.5))
            dst.blit(src, (o, y0 + r), pygame.Rect(0, y0 + r, W, 1))
        frames = _static_frames()
        if frames:
            fr = frames[random.randrange(len(frames))]
            fr.set_alpha(int(40 + 50 * m))
            dst.blit(fr, (0, y0), pygame.Rect(0, random.randint(0, H - h), W, h))
            fr.set_alpha(None)


GEOMETRIC = [('ghost', _ghost), ('jitter', _jitter),
             ('roll', _roll), ('collapse', _collapse)]


# ── overlays: drawn on the finished frame ──

def _bright(dst, m, st, t, dt):
    """Brightness failing (Jase, run 3): nothing sudden or binary - no flashes,
    no jumps. The lit parts swell overbright and ease back, sink smoothly
    towards dark and come back, or throb in smooth pulses. Black stays black
    and it never goes fully off (level 0.3 .. 1.9, 1.0 = normal)."""
    W, H = dst.get_size()
    depth = 0.8 + 0.2 * m                  # more intense overall (Jase, run 4)
    if t >= st.get('until', -1.0):
        mood = random.choice(('swell', 'drop', 'drop', 'pulse', 'pulse', 'drift'))
        st.update(mood=mood, t0=t, until=t + random.uniform(2.0, 6.0),
                  base=st.get('lv', 1.0), peak=random.uniform(1.6, 2.0),
                  low=random.uniform(0.3, 0.42), rate=random.uniform(0.4, 1.6),
                  amp=random.uniform(0.45, 0.75))
    mood = st['mood']
    p = min(1.0, (t - st['t0']) / max(0.01, st['until'] - st['t0']))
    bell = math.sin(math.pi * p) ** 2                   # 0 -> 1 -> 0, smooth
    if mood == 'swell':
        lv = 1 + (st['peak'] - 1) * bell
    elif mood == 'drop':
        lv = 1 - (1 - st['low']) * bell
    elif mood == 'pulse':                               # smooth throbbing
        lv = 1 + st['amp'] * math.sin(2 * math.pi * st['rate'] * (t - st['t0'])) * (0.3 + 0.7 * bell)
    else:                                               # slow drift
        lv = 1 + 0.5 * math.sin(t * 0.6) + 0.25 * math.sin(t * 1.7)
    out = st.get('lv', 1.0)
    lv = out + (lv - out) * min(1.0, dt * 3.0)       # glide, never a jump
    st['lv'] = lv
    lv = max(0.3, min(1.9, 1 + (lv - 1) * depth))
    if lv > 1.02:
        # brighter: add a dimmed copy of the picture (black + anything = black)
        c = _surf('bright', dst)
        c.blit(dst, (0, 0))
        sheet = _cached('black', lambda: _full(W, H, (0, 0, 0)))
        sheet.set_alpha(int(255 * (1 - min(1.0, lv - 1))))
        c.blit(sheet, (0, 0))
        dst.blit(c, (0, 0), special_flags=pygame.BLEND_ADD)
    elif lv < 0.98:
        # darker: a black veil darkens the lit parts; black stays black
        sheet = _cached('black', lambda: _full(W, H, (0, 0, 0)))
        sheet.set_alpha(int(255 * (1 - lv)))
        dst.blit(sheet, (0, 0))


DROP_SOUND_LEAD_S = 0.2     # aplay needs about this long to start on the Pi


def _arc(dst, m, st, t, dt):
    """Flyback arcing (Jase): frequent, in uneven clusters, every arc a
    different length and strength; some are just a crackle and a shudder."""
    W, H = dst.get_size()
    if 'next' not in st:
        st['next'], st['left'] = t + random.uniform(0.2, 0.8), 0
        st['ev'] = {}
    if st.get('snd') != st['next'] and t >= st['next'] - 0.05:
        st['snd'] = st['next']                # pick this arc's length and strength
        k = random.uniform(0.35, 1.2)
        r = random.random()
        dur = (random.uniform(0.04, 0.12) if r < 0.4 else
               random.uniform(0.12, 0.35) if r < 0.8 else random.uniform(0.35, 0.8))
        st['pending'] = {'k': k, 'dur': dur, 'flash': random.random() < 0.65,
                         'flash_s': random.uniform(0.02, 0.08)}
        # (no sound: Jase, run 4)
    if t >= st['next']:
        st['ev'] = dict(st.get('pending') or {'k': 0.6, 'dur': 0.2, 'flash': True,
                                              'flash_s': 0.05}, at=t)
        if st['left'] > 0:                    # rest of a cluster: quick repeats
            st['left'] -= 1
            gap = random.uniform(0.06, 0.4)
        else:
            if random.random() < 0.45:
                st['left'] = random.randint(1, 3)
            gap = random.uniform(0.3, max(0.5, 2.6 - 1.6 * m))
        st['next'] = t + gap
    ev = st['ev']
    if not ev:
        return
    age = t - ev['at']
    if age > ev['dur']:
        return
    k = ev['k'] * (0.5 + 0.5 * m)
    fade = 1 - age / ev['dur']
    dy = int(random.choice((-1, 1)) * (2 + 10 * k) * fade)
    if dy:
        dst.scroll(0, dy)
    if ev['flash'] and age < ev['flash_s']:
        flash = _cached('flash', lambda: _full(W, H, _tc(GLOW)))
        flash.set_alpha(int(min(230, 60 + 170 * k)))
        dst.blit(flash, (0, 0))
    else:
        frames = _static_frames()
        if frames:
            fr = frames[random.randrange(len(frames))]
            fr.set_alpha(int(min(235, (70 + 150 * k) * (0.4 + 0.6 * fade))))
            dst.blit(fr, (0, 0))
            fr.set_alpha(None)


def _full(W, H, col):
    s = pygame.Surface((W, H))
    s.fill(col)
    return s


DROP_GLITCH_S = 0.35


def _dropout(dst, m, st, t, dt):
    """Signal dropout (Jase, run 3): comes and goes until smacked. Each time
    the picture glitches into the opening static (and its sound) for 3-9 s,
    then glitches back out; a few seconds later it drops out again."""
    m = STRENGTH['light']                     # Jase: dropout only ever light
    W, H = dst.get_size()
    if 'on' not in st:                        # first drop-out a moment from now
        st.update(on=False, t0=t - 9, t1=t + DROP_SOUND_LEAD_S + 0.05, snd=False)
    if not st['on'] and not st['snd'] and t >= st['t1'] - DROP_SOUND_LEAD_S:
        st['snd'] = True                      # hiss starts so it lands with the picture
        _start_sound()
    if st['on'] and t >= st['t1']:
        st.update(on=False, t0=t, t1=t + random.uniform(2.0, 7.0), snd=False)
        _stop_sound()                         # hiss stops as the picture comes back
    elif not st['on'] and t >= st['t1']:
        st.update(on=True, t0=t, t1=t + random.uniform(3, 9))
    age = t - st['t0']
    frames = _static_frames()
    if not st['on']:
        if age < DROP_GLITCH_S:               # glitching back out of the snow
            _glitch(dst, 1 - age / DROP_GLITCH_S, frames)
        return
    if age < DROP_GLITCH_S:                   # glitching into the snow
        _glitch(dst, age / DROP_GLITCH_S, frames)
        return
    target = int(175 + 80 * m)
    if frames:
        fr = frames[int(t * 16) % len(frames)]
        fr.set_alpha(target)
        dst.blit(fr, (0, 0))
        fr.set_alpha(None)
    else:
        dst.fill((0, 0, 0))


def _glitch(dst, g, frames):
    """Transition-style glitch, g 0..1 = how far into the static."""
    W, H = dst.get_size()
    dst.scroll(random.randint(-int(20 * g) - 2, int(20 * g) + 2), 0)
    for _ in range(int(4 + 10 * g)):
        y = random.randint(0, H - 6)
        h = min(random.randint(2, 18), H - y)
        strip = dst.subsurface(pygame.Rect(0, y, W, h)).copy()
        dst.blit(strip, (random.randint(-90, 90), y))
    if frames:
        fr = frames[random.randrange(len(frames))]
        fr.set_alpha(int(60 + 170 * g))
        dst.blit(fr, (0, 0))
        fr.set_alpha(None)


OVERLAYS = [('bright', _bright), ('dropout', _dropout),
            ('arc', _arc)]


# ── the scan element (scan line or hum bar) while a fault is on screen ──
# Programs draw it into their frame, so it would roll / squash with the
# picture and get cut to the old circle. While faults show, programs skip it
# (scan_bar.suppressed) and it is drawn here, on top, full width (Jase).

_scan = {'y': 0.0}


def _draw_scan(screen, show, m, recovering, dt):
    try:
        from . import scan_bar
        from .theme import _crt_values as crt
    except Exception:
        return
    if not crt.get('CRT_ENABLED', True):
        return
    W, H = screen.get_size()
    alpha = float(crt.get('CRT_SCANLINE_ALPHA', 40))
    height = int(crt.get('CRT_SCANLINE_HEIGHT', 6))
    speed = float(crt.get('CRT_SCANLINE_SPEED', 1.5)) * 30.0      # px per second
    kind, slant, mult = None, 0.0, 1.0
    if 'collapse' in show:
        mult = 8.0                                    # faster again here (Jase, run 3)
    elif recovering or 'roll' in show:
        mult = 4.0                                    # moves faster (Jase)
    hum = show.get('humbar')
    if hum is not None:
        # hum bar fault: the one scan element turns into a strong, very fast
        # hum bar, level only (the diagonal did not look good - Jase, run 5)
        kind = 'hum bar'
        alpha = min(80.0, max(alpha, 20.0) * (1.5 + 0.8 * m))
        mult = 7 + 7 * m
    _scan['y'] = (_scan['y'] + speed * mult * dt) % H
    # the dark band only belongs to the hum bar malfunction (Jase)
    scan_bar.draw_at(screen, _scan['y'], height, alpha, _tc(BRIGHT), kind, slant,
                     dark=hum is not None)


def mf_t():
    return _clock


# ── smack recovery: strong glitch, then the picture rolls back into place ──

def _recovery(src, dst, age):
    """Jase 2026-12-01: after a smack the set does not just snap back. A burst
    of transition-style glitching (flash, static, torn and shifted slices),
    then a vertical hold roll that slows down and lands exactly in place."""
    W, H = src.get_size()
    if age < GLITCH_S:
        g = 1.0 - age / GLITCH_S
        dst.fill((0, 0, 0))
        dst.blit(src, (random.randint(-int(30 * g) - 2, int(30 * g) + 2),
                       random.randint(-int(60 * g) - 2, int(60 * g) + 2)))
        for _ in range(int(6 + 14 * g)):          # torn slices thrown sideways
            y = random.randint(0, H - 6)
            h = random.randint(3, 28)
            off = random.randint(-120, 120)
            area = pygame.Rect(0, y, W, h)
            dst.fill((0, 0, 0), area)
            dst.blit(src, (off, y), area)
        frames = _static_frames()
        if frames:
            fr = frames[random.randrange(len(frames))]
            fr.set_alpha(int(90 + 140 * g))
            dst.blit(fr, (0, 0))
            fr.set_alpha(None)
        if age < 0.07:
            flash = _cached('flash', lambda: _full(W, H, _tc(GLOW)))
            flash.set_alpha(200)
            dst.blit(flash, (0, 0))
        return
    p = (age - GLITCH_S) / (RECOVER_S - GLITCH_S)
    k = max(0.0, 1.0 - p)
    src = _fill_corners(src)
    dy = int((k * k) * H * 2.2) % H           # decelerating roll, lands in place
    dst.blit(src, (0, dy))
    dst.blit(src, (0, dy - H))
    if dy:
        bh = max(16, int(138 * k))
        _theme_bar(dst, dy - bh, bh, W)
    for _ in range(int(6 * k)):               # tearing settling down
        y = random.randint(0, H - 10)
        h = random.randint(3, 10)
        off = random.randint(-int(30 * k) - 1, int(30 * k) + 1)
        strip = dst.subsurface(pygame.Rect(0, y, W, h)).copy()
        dst.blit(strip, (off, y))
    frames = _static_frames()
    if frames and k > 0.05:
        fr = frames[int(age * 16) % len(frames)]
        fr.set_alpha(int(110 * k ** 1.5))
        dst.blit(fr, (0, 0))
        fr.set_alpha(None)


# ─── sound (signal dropout plays the opening static once) ────────────────

_pcm = {}


def _static_pcm():
    """boot/sounds/static.wav in memory (int16 frames), for cutting fresh
    pieces of static: arc crackles and dropout hiss never repeat (Jase)."""
    if 'a' not in _pcm:
        import os
        import wave
        import numpy as np
        from . import bootsound
        w = wave.open(os.path.join(bootsound.SOUNDS, 'static.wav'))
        _pcm['sr'], _pcm['ch'] = w.getframerate(), w.getnchannels()
        _pcm['a'] = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, _pcm['ch'])
        w.close()
    return _pcm


def _wav_bytes(frames, sr, ch):
    import io
    import wave
    b = io.BytesIO()
    w = wave.open(b, 'wb')
    w.setnchannels(ch)
    w.setsampwidth(2)
    w.setframerate(sr)
    w.writeframes(frames.tobytes())
    w.close()
    return b.getvalue()


def _aplay_proc():
    """aplay on the USB card reading a wav from stdin (None if no card)."""
    import subprocess
    from . import bootsound
    if time.monotonic() - _card['t'] > 30:
        _card['n'], _card['t'] = bootsound.usb_card(), time.monotonic()
    if _card['n'] is None:
        return None
    return subprocess.Popen(['aplay', '-q', '-D', f"plughw:{_card['n']},0", '-'],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def _start_sound():
    """Dropout hiss: a random 10 s stretch of the static (stopped when the
    episode ends or the set is smacked).

    Fix 2026-12-01 (Jase: the hiss stopped after a few drop-outs): the next
    aplay could start while the last one was still letting go of the sound
    card, fail with "device busy" and stay silent. Now the old one is killed
    and waited for, and a failed start is retried."""
    def run():
        global _sound
        try:
            import numpy as np
            pcm = _static_pcm()
            a, sr = pcm['a'], pcm['sr']
            n = int(10 * sr)
            start = random.randint(0, max(0, len(a) - n - 1))
            seg = a[start:start + n].astype(np.float32)
            fade = int(0.03 * sr)
            seg[:fade] *= np.linspace(0, 1, fade)[:, None]
            data = _wav_bytes(seg.astype(np.int16), sr, pcm['ch'])
            t_end = time.monotonic() + 1.0          # wait for the last one to let go
            while any(q.poll() is None for q in list(_closing)) and time.monotonic() < t_end:
                time.sleep(0.02)
            chunk = 32768
            for attempt in range(4):
                p = _aplay_proc()
                if p is None:
                    return
                with _lock:
                    if 'dropout' not in _faults:      # smacked meanwhile
                        _kill(p)
                        return
                    old, _sound = _sound, p
                if old is not None and old is not p:
                    _kill(old)
                ok = True
                try:
                    p.stdin.write(data[:chunk])
                    p.stdin.flush()
                    time.sleep(0.08)
                    if p.poll() not in (None, 0):     # card still busy: try again
                        ok = False
                except Exception:
                    ok = p.poll() is None
                if not ok:
                    with _lock:
                        if _sound is p:
                            _sound = None
                    time.sleep(0.15)
                    continue
                try:                                  # feed the rest as it plays
                    for k in range(chunk, len(data), chunk):
                        if _sound is not p:
                            break
                        p.stdin.write(data[k:k + chunk])
                    p.stdin.close()
                except Exception:
                    pass
                return
            print(time.strftime("%H:%M:%S ") + "[malfunction] static sound: card busy", flush=True)
        except Exception as e:
            print(time.strftime("%H:%M:%S ") + f"[malfunction] static sound: {e}", flush=True)
    threading.Thread(target=run, daemon=True).start()


_closing = []


def _kill(p):
    """Stop an aplay at once and reap it in the background (frees the card)."""
    try:
        if p.poll() is None:
            p.kill()
    except Exception:
        pass
    _closing.append(p)

    def reap():
        try:
            p.wait(timeout=2)
        except Exception:
            pass
        try:
            _closing.remove(p)
        except ValueError:
            pass
    threading.Thread(target=reap, daemon=True).start()


_card = {'n': None, 't': 0.0}


def _stop_sound():
    global _sound
    p, _sound = _sound, None
    if p is not None:
        _kill(p)


# ─── the flip hook ───────────────────────────────────────────────────────

def _render(screen, dt):
    W, H = screen.get_size()
    m = _strength()
    t = _clock
    show = _faults
    if _context == 'lock':
        show = {k: v for k, v in _faults.items() if k in LOCK_FAULTS}
        if 'dropout' not in show:
            _stop_sound()
    recovering = _jolt_t is not None and _clock - _jolt_t < RECOVER_S
    if not show and not recovering:
        return False
    orig = _surf('orig', screen)
    orig.blit(screen, (0, 0))
    if recovering and not show:
        _recovery(orig, screen, _clock - _jolt_t)
        show = {}
    a, b = _surf('a', screen), _surf('b', screen)
    src = orig
    geo = [(n, f) for n, f in GEOMETRIC if n in show]
    for i, (name, fn) in enumerate(geo):
        dst = screen if i == len(geo) - 1 else (a if src is not a else b)
        fn(src, dst, m, show[name]['state'], t, dt)
        src = dst
    _draw_scan(screen, show, m, recovering, dt)
    for name, fn in OVERLAYS:
        if name in show:
            fn(screen, m, show[name]['state'], t, dt)
    try:
        from .crt_effects import draw_round_mask
        draw_round_mask(screen, W, H)
    except Exception:
        pass
    if _demo:
        _draw_demo_label(screen)
    return True


def _warm():
    """Make the noisy roll bars and load the static frames in the background
    (~1.5 s on the Pi) so the first fault never stutters. Redone on theme change."""
    th = _theme_now()
    if _buf.get('warm') == th:
        return
    _buf['warm'] = th

    def run():
        t0 = time.monotonic()
        try:
            _warm_bars(480)
            _static_frames(convert=False)
            _static_pcm()
        except Exception as e:
            print(time.strftime("%H:%M:%S ") + f"[malfunction] warm-up: {e}", flush=True)
        print(time.strftime("%H:%M:%S ") + f"[malfunction] ready ({time.monotonic() - t0:.1f}s)", flush=True)
    threading.Thread(target=run, daemon=True, name='malfunction-warm').start()


def _flip(*args, **kwargs):
    global _last_flip
    now = time.monotonic()
    dt = 0.0 if _last_flip is None else min(0.25, now - _last_flip)
    _last_flip = now
    drawn = False
    screen = None
    if (_enabled or _demo) and _context == 'normal':   # not during the intro
        _warm()
    try:
        asleep = False
        try:
            from . import screen_power
            asleep = screen_power.is_asleep()
        except Exception:
            pass
        if _tick(0.0 if asleep else dt) and not asleep:
            screen = pygame.display.get_surface()
            if screen is not None:
                drawn = _render(screen, dt)
    except Exception as e:
        print(time.strftime("%H:%M:%S ") + f"[malfunction] {e}", flush=True)
        drawn = False
    try:                                     # programs skip their scan line while
        from . import scan_bar               # faults draw it on top (next frame on)
        scan_bar.suppressed = drawn
    except Exception:
        pass
    r = _real_flip(*args, **kwargs)
    if drawn:
        try:
            screen.blit(_buf['orig'], (0, 0))   # programs see their own frame
        except Exception:
            pass
    return r


# ─── shock sensor ────────────────────────────────────────────────────────

class ShockSensor:
    def __init__(self, pin=PIN_SHOCK):
        self.pin = pin
        self.edges = []
        self.last = 0.0
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        GPIO.add_event_detect(pin, GPIO.BOTH, callback=self._edge)
        print(time.strftime("%H:%M:%S ") + f"[malfunction] shock sensor on GPIO{pin} (rest {GPIO.input(pin)})", flush=True)

    def _edge(self, channel):
        now = time.monotonic()
        self.edges = [e for e in self.edges if now - e < SMACK_WINDOW_S] + [now]
        if len(self.edges) >= SMACK_EDGES and now - self.last > SMACK_COOLDOWN_S:
            self.last = now
            self.edges = []
            smack()


def install(settings=None):
    """Wrap pygame.display.flip. Call after screen_power.install so faults are
    drawn before its sleep check, and the remote screenshot shows them."""
    global _installed, _real_flip, _sensor
    apply_settings(settings)
    try:
        from . import config as _cfg
        _cfg.settings_listeners.append(apply_settings)
    except Exception:
        pass
    if _installed:
        return
    _real_flip = pygame.display.flip
    pygame.display.flip = _flip
    _installed = True
    if HAS_GPIO:
        try:
            _sensor = ShockSensor()
        except Exception as e:
            print(time.strftime("%H:%M:%S ") + f"[malfunction] shock sensor not available: {e}", flush=True)
