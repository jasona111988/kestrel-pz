"""
90-degree knob (Jase, 2026-12-08). Every 90 degrees of knob turn takes a
list all the way round once ("I want the 90 degrees of movement to account
for a full 360 turn of the encoder"), and lists wrap: keep turning = keep
cycling, no end stops. Jase's KY-040 gives 60 quarter steps a turn, so 90
degrees = 15 quarter steps per loop: main menu (5) = 3 steps an item, T9
ring (15 keys) = 1 step a key.

When the knob starts turning, its position is lined up with the item
already selected, so nothing jumps. (First version had end stops and a
"hold the knob on the logo = dead centre"; the hold still works but only
matters for the logged position now.)

Screens that want this call claim(n_items, get_index) every frame. While a
claim is fresh, each quarter step moves the selection to the item for the
knob's position by posting the Up / Down presses needed (the short way
round), so every screen keeps its own key handling. Screens that don't
claim keep the normal one-click-one-step knob.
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
_raw = 0
LOG_STEPS = True              # measuring Jase's knob (2026-12-08); turn off when settled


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
    when a claiming screen took it (no ordinary click keys then).

    Jase 2026-12-08 (2nd version): no end stops. Every SWEEP_DEG of turn is
    one full loop of the list, and it wraps round: keep turning = keep
    cycling. When a list is first claimed, the knob's position is lined up
    with the item already selected, so nothing jumps."""
    global _pos, _sent, _raw, _owner
    now = time.time()
    with _lock:
        _raw += down      # count, logged for measuring the knob
        c = _claim
        if c is None or now - c[0] > CLAIM_FRESH_S:
            _owner = None
            return False
        _, n, get_index = c
        if _sent is not None and now - _sent[0] < PREDICT_S:
            current = _sent[1]
        else:
            try:
                current = int(get_index()) % n
            except Exception:
                return False
        if _owner != (n, get_index.__code__) or _owner_t < now - CLAIM_FRESH_S:
            _owner = (n, get_index.__code__)
            _pos = (current + 0.5) * SPAN / n          # line up, no jump
        _set_owner_t(now)
        _pos = (_pos + down) % SPAN
        target = int(_pos * n / SPAN) % n
        diff = (target - current) % n
        if diff > n // 2:
            diff -= n                                   # the short way round
        if diff:
            _sent = (now, target)
        if LOG_STEPS:
            print(f"[knob] q {down:+d} raw {_raw} pos {_pos:g} item {target}/{n}", flush=True)
    if diff:
        _post(pygame.K_DOWN if diff > 0 else pygame.K_UP, abs(diff))
    return True


_owner = None
_owner_t = 0.0


def _set_owner_t(t):
    global _owner_t
    _owner_t = t
