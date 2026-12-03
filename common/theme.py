"""
Colour themes for the whole launcher: AMBER (original), GREEN, B/W.

Every program was drawn in amber. Instead of rewriting each screen, the
amber-family colours are mapped to the chosen theme:

  * config modules (common, SSTV, COMM) register their COLOR_* values here and
    get them rewritten when the theme changes (the amber originals are kept),
  * hand-written colours in drawing code go through theme.c((r, g, b)).

In GREEN only amber-family colours (orange / yellow-brown, no blue) change,
so alert reds and pictures keep their colours. In B/W every interface colour
goes grey, and pictures are greyed where they are drawn (theme.picture). That
is display only: saved and transmitted pictures keep their colour (Jase,
2026-11-28).

The theme is stored as 'color_scheme' in config/master.json.
"""
import pygame

THEMES = ['amber', 'green', 'bw']
LABELS = {'amber': 'AMBER', 'green': 'GREEN', 'bw': 'B/W'}

_current = 'amber'
_registered = []          # (namespace dict, {name: amber original})
_cache = {}


def current():
    return _current


def _is_amber(r, g, b):
    # b up to 0.45 r so the warm yellow highlight (255, 220, 100) follows the
    # theme too; it stayed yellow in GREEN before (Jase, 2026-11-30)
    return r > 0 and b <= 0.45 * r and 0.3 * r <= g <= 1.0 * r


def c(rgb):
    """Theme a colour given in the original amber palette (3 or 4 values)."""
    if _current == 'amber':
        return rgb
    key = (tuple(rgb), _current)
    out = _cache.get(key)
    if out is not None:
        return out
    r, g, b = rgb[0], rgb[1], rgb[2]
    rest = tuple(rgb[3:])
    if _current == 'bw':
        if _is_amber(r, g, b):
            v = min(255, int(0.62 * r + 0.38 * g + 0.15 * b + 0.5))
        else:
            v = min(255, int(0.3 * r + 0.59 * g + 0.11 * b + 0.5))
        out = (v, v, v) + rest
    elif not _is_amber(r, g, b):
        out = tuple(rgb)
    elif _current == 'green':
        # P1 phosphor look: brightness from red, a little white from green
        out = (min(255, int(g * 0.3)), r, min(255, int(g * 0.35))) + rest
    _cache[key] = out
    return out


def register(ns):
    """Called at the end of a config module with globals(): its COLOR_*
    entries (and a few other colour constants) follow the theme."""
    originals = {k: v for k, v in ns.items()
                 if (k.startswith('COLOR_') or k.endswith('_COLOR'))
                 and isinstance(v, tuple) and len(v) in (3, 4)}
    _registered.append((ns, originals))
    _apply(ns, originals)
    _push_crt(ns)


def _apply(ns, originals):
    for k, v in originals.items():
        ns[k] = c(v)


def set_theme(name):
    global _current
    if name not in THEMES:
        name = 'amber'
    if name == _current:
        return
    _current = name
    _cache.clear()
    for ns, originals in _registered:
        _apply(ns, originals)


def load_from_settings(settings):
    set_theme((settings or {}).get('color_scheme', 'amber'))


# ─── B/W: pictures on screen go grey (display only) ────────────────────────
# (Greying the whole finished frame cost ~35 ms per frame on the Pi Zero, so
# the palette goes grey via c() and pictures are greyed where they are drawn.)

def picture(surf):
    """A picture surface as it should look on screen in this theme."""
    if _current != 'bw' or surf is None:
        return surf
    try:
        return pygame.transform.grayscale(surf)
    except Exception:
        return surf


def picture_array(arr):
    """Same for an RGB numpy array (camera preview): cheap integer grey."""
    if _current != 'bw' or arr is None:
        return arr
    g = (arr[..., 0] // 4 + arr[..., 1] // 2 + arr[..., 2] // 4).astype(arr.dtype)
    out = arr.copy()
    out[..., 0] = g
    out[..., 1] = g
    out[..., 2] = g
    return out


def install_flip_hook():
    """Kept for compatibility; nothing to hook any more."""
    return


# Settings (CRT effects, transitions) shared by every program. Each program's
# config has its own CRT_* values; Settings overrides them all.
_CRT_MAP = {
    'crt_enabled': 'CRT_ENABLED',
    'crt_on_images': 'CRT_ON_IMAGES',
    'crt_scanline_alpha': 'CRT_SCANLINE_ALPHA',
    'crt_scanline_height': 'CRT_SCANLINE_HEIGHT',
    'crt_scanline_speed': 'CRT_SCANLINE_SPEED',
    'crt_snow_intensity': 'CRT_SNOW_INTENSITY',
    'crt_white_bar_chance': 'CRT_WHITE_BAR_CHANCE',
}
_crt_values = {}
_transitions = True

# Settings > INTERFERENCE BARS, as how often a bar flashes across the screen
# (Jase, 2026-12-01: the old 0.35 meant "every 3-7 s there is a 35 % chance").
# value -> (chance at each check, seconds between checks)
BAR_RATES = {
    'off': (0.0, (3.0, 7.0)),
    'rare': (1.0, (20.0, 40.0)),        # about one every 30 s
    'sometimes': (1.0, (8.0, 16.0)),    # about one every 12 s (close to the old 0.35)
    'often': (1.0, (2.0, 5.0)),         # about one every 3-4 s
    'constant': (1.0, (0.3, 1.2)),      # nearly all the time
}
BAR_RATE_OPTIONS = list(BAR_RATES)


def bar_rate(settings):
    """(chance, (min s, max s)) for Settings > INTERFERENCE BARS, or None."""
    v = str((settings or {}).get('crt_bar_rate', '')).lower()
    return BAR_RATES.get(v)


def transitions_on():
    return _transitions


def _push_crt(ns):
    for name, v in _crt_values.items():
        ns[name] = v


def apply_crt(settings):
    """Settings > CRT EFFECTS / SCANLINE INTENSITY / SCAN BAR WIDTH / STATIC /
    INTERFERENCE BARS / TRANSITIONS apply to every program (Jase, 2026-11-28)."""
    global _transitions
    settings = settings or {}
    for key, name in _CRT_MAP.items():
        if key in settings:
            v = settings[key]
            if name == 'CRT_SCANLINE_HEIGHT':
                v = int(v)
            _crt_values[name] = v
    rate = bar_rate(settings)
    if rate is not None:
        _crt_values['CRT_WHITE_BAR_CHANCE'], _crt_values['CRT_WHITE_BAR_INTERVAL'] = rate
    _transitions = settings.get('transition_effect', 'on') != 'off'
    try:
        from . import scan_bar          # SCAN EFFECT: scan line / hum bar
        scan_bar.apply_settings(settings)
    except Exception:
        pass
    for ns, _ in _registered:
        _push_crt(ns)
