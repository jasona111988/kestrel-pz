"""
Turned picture for a turned screen (Jase, 2026-12-23): the round screen is
mounted with its left side (HDMI / USB-C sockets) facing down, so the picture is
turned a quarter turn clockwise on the panel to look upright.

One place for every program: pygame.display.set_mode hands out an ordinary
480x480 surface to draw on, and pygame.display.flip turns that onto the real
screen. Programs, screenshots, saved and transmitted pictures never see the
turn. install() must run before anything else that wraps display.flip.

The angle is 'screen_rotate' in config/master.json (degrees clockwise: 0, 90,
180, 270; 90 when missing). Change it while Atlas runs, no restart needed:

    echo rotate:0 > ~/atlas_keys       # as it was before the screen was turned
    echo rotate:90 > ~/atlas_keys      # screen's left side down

The boot static (boot/fb_static.py, boot/early_static.py, through
boot/rotate_frame.py) and the text console (common/console_lock.py) read the
same setting. Cost on the Pi Zero 2 W: about 4 ms a frame.
"""
import sys

import pygame

try:
    import numpy as np
except ImportError:
    np = None

ANGLES = (0, 90, 180, 270)
DEFAULT = 90
_BLOCK = 80          # copied in blocks: kinder to the Pi's small cache

_installed = False
_angle = DEFAULT
_real = None         # the real screen
_canvas = None       # what the programs draw on
_real_set_mode = None
_real_get_surface = None
_real_flip = None


def clean(value):
    try:
        value = int(value) % 360
    except (TypeError, ValueError):
        return DEFAULT
    return value if value in ANGLES else DEFAULT


def installed():
    return _installed


def angle():
    return _angle


def set_angle(value):
    """Turn the picture from the next frame on, and remember it."""
    global _angle
    _angle = clean(value)
    from . import config
    # (save_master_settings puts the current angle in)
    config.save_master_settings(config.load_master_settings())
    print(f"[screen] picture turned {_angle} degrees clockwise", flush=True)


def turn(src, dst, degrees):
    """Copy src onto dst (same square size) turned clockwise."""
    if degrees == 0:
        dst.blit(src, (0, 0))
        return
    if (np is None or src.get_bytesize() != 4 or src.get_masks() != dst.get_masks()
            or src.get_bytesize() != dst.get_bytesize()):
        dst.blit(pygame.transform.rotate(src, -degrees), (0, 0))
        return
    s = pygame.surfarray.pixels2d(src).T          # [row, column]
    d = pygame.surfarray.pixels2d(dst).T
    if degrees == 90:
        s = s[::-1].T
    elif degrees == 180:
        s = s[::-1, ::-1]
    else:
        s = s.T[::-1]
    h, w = d.shape
    for y in range(0, h, _BLOCK):
        for x in range(0, w, _BLOCK):
            d[y:y + _BLOCK, x:x + _BLOCK] = s[y:y + _BLOCK, x:x + _BLOCK]


def _set_mode(*args, **kwargs):
    global _real, _canvas
    _real = _real_set_mode(*args, **kwargs)
    size = _real.get_size()
    if size[0] != size[1]:                        # only a square picture can be turned
        _canvas = None
        return _real
    if _canvas is None or _canvas.get_size() != size:
        _canvas = pygame.Surface(size, 0, _real)
    return _canvas


def _get_surface():
    real = _real_get_surface()
    return _canvas if real is not None and _canvas is not None else real


def _flip():
    if _canvas is not None:
        turn(_canvas, _real, _angle)
    return _real_flip()


def install(settings=None):
    """Call before pygame.display.set_mode and before any other flip hook.
    Only on the Pi: on a PC the window stays upright."""
    global _installed, _angle, _real_set_mode, _real_get_surface, _real_flip
    if _installed or not sys.platform.startswith('linux'):
        return
    _angle = clean((settings or {}).get('screen_rotate', DEFAULT))
    _real_set_mode = pygame.display.set_mode
    _real_get_surface = pygame.display.get_surface
    _real_flip = pygame.display.flip
    pygame.display.set_mode = _set_mode
    pygame.display.get_surface = _get_surface
    pygame.display.flip = _flip
    _installed = True
    print(f"[screen] picture turned {_angle} degrees clockwise", flush=True)
