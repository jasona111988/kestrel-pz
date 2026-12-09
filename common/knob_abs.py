"""
90-degree knob (Jase, 2026-12-08). The knob works inside a 90 degree
window with hard limits: 45 degrees each side of its centre. Holding the
knob button on the logo screen sets the centre (Atlas also assumes centre
at start-up). Inside the window, the main menu and the T9 ring are covered
once from end to end (left limit = first item, right limit = last); turning
past a limit does nothing, like an invisible fence: the knob's true
position keeps counting, so coming back the cursor only moves again once
the knob is back inside the window. Lists that are not claimed still move one item
per click and wrap round as before.

Jase's KY-040: QS_PER_TURN quarter steps per full turn (60 assumed; being
measured from the logged steps).

Screens that want this call claim(n_items, get_index) every frame. While a
claim is fresh, each quarter step moves the selection to the item for the
knob's position by posting the Up / Down presses needed, so every screen
keeps its own key handling.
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
    return max(0.0, min(1.0, _pos / SPAN))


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

    v3 (Jase 2026-12-08: "I want hard limits at the 90 on either end"): the
    knob lives in a 90 degree window, 45 each side of the centre set by
    holding the knob on the logo screen (or where it was at start-up).
    Past either limit nothing happens. Inside the window the claimed list
    is covered once, in equal slices: the left limit = the first item, the
    right limit = the last."""
    global _pos, _sent, _raw
    now = time.time()
    with _lock:
        _raw += down      # unlimited count, logged for measuring the knob
        # Invisible fence (Jase): the true position keeps counting outside
        # the window; the cursor stays on the end item while outside and
        # only moves again once the knob is back inside, so the screen
        # never gets out of step with the knob.
        _pos = _pos + down
        c = _claim
        if LOG_STEPS:
            print(f"[knob] q {down:+d} raw {_raw} pos {_pos:g}", flush=True)
        if c is None or now - c[0] > CLAIM_FRESH_S:
            return False
        _, n, get_index = c
        if _sent is not None and now - _sent[0] < PREDICT_S:
            current = _sent[1]
        else:
            try:
                current = int(get_index()) % n
            except Exception:
                return False
        inside = max(0.0, min(float(SPAN), _pos))
        target = min(n - 1, int(inside * n / SPAN))
        diff = target - current
        if diff:
            _sent = (now, target)
    if diff:
        _post(pygame.K_DOWN if diff > 0 else pygame.K_UP, abs(diff))
    return True
