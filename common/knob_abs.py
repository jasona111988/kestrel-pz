"""
90-degree knob (Jase, 2026-12-08): the knob is treated as if it only turns
90 degrees, and those 90 degrees cover a whole menu: one end = the first
item, the other end = the last, the middle = the middle. Turning further
past an end does nothing.

The KY-040 only counts steps (it can't tell where it is), so its position
is tracked here in quarter steps (Jase's knob: 60 a turn, so 90 deg = 15),
starting at dead centre. Holding the knob button on the logo (intro)
screen re-centres it: hold it with the knob at its middle.

Screens that want this call claim(n_items, get_index) every frame. While a
claim is fresh, each quarter step moves the selection straight to the item
for the knob's position, by posting the Up / Down presses needed (so every
screen keeps its own key handling). Screens that don't claim (long lists
like the gallery and chat, maps, Settings, the curved menus) keep the
normal one-click-one-step knob.
"""
import threading
import time

import pygame

SWEEP_DEG = 90
QS_PER_TURN = 60              # Jase's KY-040 (15 pulses a turn), measured 2026-12-08
SPAN = max(2, int(round(QS_PER_TURN * SWEEP_DEG / 360.0)))   # quarter steps end to end

CLAIM_FRESH_S = 0.5           # a screen must have claimed within this long
PREDICT_S = 0.25              # keys posted this recently may not be handled yet

on_logo = False               # set while the intro / logo screen shows

_lock = threading.Lock()
_pos = SPAN / 2.0             # quarter steps from the "first item" end
_claim = None                 # (time, n_items, get_index)
_sent = None                  # (time, index the posted keys lead to)


def recentre():
    """Knob is at its middle now (hold on the logo screen)."""
    global _pos, _sent
    with _lock:
        _pos = SPAN / 2.0
        _sent = None
    print("[knob] 90 deg knob centred", flush=True)


def claim(n_items, get_index):
    """Called by a screen every frame: this list follows the knob's angle."""
    global _claim
    if n_items and n_items > 1:
        _claim = (time.time(), int(n_items), get_index)


def position():
    """0..1 along the 90 degrees (for drawing)."""
    return _pos / SPAN


def _post(key, count):
    for _ in range(count):
        try:
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0,
                                                 unicode='', scancode=0))
            pygame.event.post(pygame.event.Event(pygame.KEYUP, key=key, mod=0,
                                                 unicode='', scancode=0))
        except Exception as e:
            print(f"[knob] post failed: {e}", flush=True)


def quarter(down):
    """One quarter step (+1 = the way that moves down a list). Returns True
    when a claiming screen took it (no ordinary click keys then)."""
    global _pos, _sent
    now = time.time()
    with _lock:
        _pos = max(0.0, min(float(SPAN), _pos + down))
        c = _claim
        if c is None or now - c[0] > CLAIM_FRESH_S:
            return False
        _, n, get_index = c
        target = int(round(_pos / SPAN * (n - 1)))
        if _sent is not None and now - _sent[0] < PREDICT_S:
            current = _sent[1]
        else:
            try:
                current = int(get_index()) % n
            except Exception:
                return False
        diff = target - current
        if diff:
            _sent = (now, target)
    if diff:
        _post(pygame.K_DOWN if diff > 0 else pygame.K_UP, abs(diff))
    return True
