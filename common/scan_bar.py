"""
The moving scan element of the CRT effects (Jase, 2026-12-01).

Settings > SPFX > SCAN EFFECT picks what moves down the screen:
  SCAN LINE  the thin bright bar every program had (unchanged)
  HUM BAR    a soft faint lit band, like mains hum (the hum bar MALFUNCTION
           adds the dark band in front of it)
SCANLINE INTENSITY and SCAN BAR WIDTH set the strength and size of either.
Only one is ever drawn.

Every program's CRTEffects calls draw() where it used to blit its scan line.
While a MALFUNCTION is on screen, common/malfunction.py sets suppressed and
draws the scan element itself on top of the distorted picture (full width,
faster, or as the stronger hum bar fault), so there is never a second one.
"""
import math

import pygame

STYLES = ['scan line', 'hum bar']
DEFAULT = 'scan line'

_style = DEFAULT
suppressed = False           # malfunction draws it instead
_cache = {}


def apply_settings(settings):
    global _style
    v = str((settings or {}).get('crt_scan_style', DEFAULT)).lower()
    _style = v if v in STYLES else DEFAULT


def style():
    return _style


def hum_height(height):
    """Hum bar size from SCAN BAR WIDTH (2..40, default 6 -> 120 px)."""
    return int(max(40, min(320, height * 20)))


def _line(W, h, alpha, colour):
    key = ('line', W, h, alpha, tuple(colour[:3]))
    s = _cache.get(key)
    if s is None:
        s = pygame.Surface((W, max(1, h)), pygame.SRCALPHA)
        s.fill((*colour[:3], max(0, min(255, int(alpha)))))
        _cache[key] = s
    return s


def _hum(W, bh, alpha, colour):
    """(dark band, lit band) surfaces; alpha is SCANLINE INTENSITY (0..80)."""
    a = int(alpha)
    key = ('hum', W, bh, a, tuple(colour[:3]))
    s = _cache.get(key)
    if s is None:
        dark = pygame.Surface((W, bh), pygame.SRCALPHA)
        lit = pygame.Surface((W, bh), pygame.SRCALPHA)
        top_d = min(235, int(a * 3.3))
        top_l = min(160, int(a * 0.85))
        for y in range(bh):
            k = math.sin(math.pi * y / bh) ** 2
            dark.fill((0, 0, 0, int(top_d * k)), (0, y, W, 1))
            lit.fill((*colour[:3], int(top_l * k)), (0, y, W, 1))
        s = (dark, lit)
        if len(_cache) > 64:
            _cache.clear()
        _cache[key] = s
    return s


def draw(screen, y, height, alpha, colour):
    """A program's scan line at y (moving down). Does nothing while a
    malfunction is drawing it."""
    if suppressed:
        return
    draw_at(screen, y, height, alpha, colour, dark=False)


def draw_at(screen, y, height, alpha, colour, kind=None, slant=0.0, dark=True):
    """Draw the scan element. kind: 'scan line' / 'hum bar' (default: the
    setting). slant: hum bar tilt in pixels of drop per pixel across.
    dark=False: hum bar without its darkening band - the everyday SPFX hum
    bar (Jase, 2026-12-01); only the hum bar MALFUNCTION darkens."""
    kind = kind or _style
    W, H = screen.get_size()
    y = int(y)
    if kind != 'hum bar':
        screen.blit(_line(W, int(height), alpha, colour), (0, y))
        return
    bh = hum_height(height)
    dark_on = dark
    dark, lit = _hum(W, bh, alpha, colour)
    # dark band above the scan position, lit band leading below it; drawn
    # again one screen up/down so it wraps smoothly
    if not slant:
        for base in (y, y - H, y + H):
            if -2 * bh < base < H + bh:
                if dark_on:
                    screen.blit(dark, (0, base - bh))
                screen.blit(lit, (0, base))
        return
    cols = 16
    cw = (W + cols - 1) // cols
    for i in range(cols):
        x = i * cw
        dy = int(slant * (x + cw / 2 - W / 2))
        area = pygame.Rect(x, 0, cw, bh)
        for base in (y + dy, y + dy - H, y + dy + H):
            if -2 * bh < base < H + bh:
                if dark_on:
                    screen.blit(dark, (x, base - bh), area)
                screen.blit(lit, (x, base), area)
