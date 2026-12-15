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
import math
import threading
import time

import pygame

# Jase 2026-12-15: 90-degree mode switched OFF, back to normal 360 degree
# turning (one click = one item, every menu wraps round). The code is kept;
# set True to bring the 90-degree window back.
ENABLED = False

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
_anchor = True                # line the knob up with the list before moving it
LOG_STEPS = False
# How a list that opens meets the knob:
#   'knob'   - the knob decides: the list starts on the item the knob points
#              at; one fixed 90 degree window set by the logo-screen hold
#              (Jase 2026-12-08, chosen)
#   'anchor' - the window is moved to wherever the knob is, around the item
#              already selected (tried 2026-12-08: offsets piled up)
# A spring-return knob (Jase may prototype one) would be a third mode.
SYNC = 'knob'              # measuring Jase's knob (2026-12-08); turn off when settled


def recentre():
    """Knob is at its middle now (hold on the logo screen)."""
    global _pos, _sent, _anchor
    with _lock:
        _pos = SPAN / 2.0
        _sent = None
        _anchor = False
    print("[knob] 90 deg knob centred", flush=True)


def claim(n_items, get_index, owner='', reverse=False, wrap=False, set_index=None):
    """Called by a screen every frame: this list follows the knob's angle.
    owner names the list (a newly opened list starts on the item the knob
    points at); reverse = the knob turns this list the other way; wrap =
    the T9 ring (Jase 2026-12-08): the same fenced 90 degrees, but the
    knob's centre is key 0 ('1') and the keys either side of it run round
    the ring, so the limits meet opposite '1'. set_index(i) = put the
    selection straight there when the list opens (no visible jump), else
    Up / Down presses are posted.""" 
    global _claim, _anchor, _sent
    if not ENABLED:
        return
    if not n_items or n_items < 2:
        return
    now = time.time()
    old = _claim
    new = old is None or old[3] != owner or now - old[0] > 1.0
    _claim = (now, int(n_items), get_index, owner, reverse, wrap)
    if not new:
        return
    if SYNC != 'knob':
        _anchor = True
        return
    # KNOB DECIDES (Jase 2026-12-08): a list that opens starts on the item
    # the knob points at, so the screen never disagrees with the knob and
    # offsets can't pile up from screen to screen.
    with _lock:
        n = int(n_items)
        try:
            current = int(get_index()) % n
        except Exception:
            return
        target, diff = _target(n, current, wrap)
        if diff and set_index is None:
            _sent = (now, target)
    if diff and set_index is not None:
        try:
            set_index(target)          # open already on the knob's item
            return
        except Exception as e:
            print(f"[knob] set_index: {e}", flush=True)
    if diff:
        _post(pygame.K_DOWN if diff > 0 else pygame.K_UP, abs(diff))


def _target(n, current, wrap):
    """(item the knob points at, presses from current) - call with _lock."""
    inside = max(0.0, min(float(SPAN), _pos))   # the fence (true count untouched)
    if wrap:                                   # T9 ring: centre = key 0
        target = int(math.floor((inside / SPAN - 0.5) * n + 0.5)) % n
        diff = (target - current) % n
        if diff > n // 2:
            diff -= n                          # the short way round
    else:                                      # fenced list
        target = min(n - 1, int(inside * n / SPAN))
        diff = target - current
    return target, diff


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
    global _pos, _sent, _raw, _anchor
    if not ENABLED:
        return False
    now = time.time()
    with _lock:
        _raw += down      # unlimited count, logged for measuring the knob
        c = _claim
        fresh = c is not None and now - c[0] <= CLAIM_FRESH_S
        if fresh and c[4]:
            down = -down                     # this list turns the other way
        if fresh and _anchor and SYNC != 'knob':
            # First turn in a newly opened list (Jase: "when I move it the
            # first time it jumps to the centre item"): put the knob's
            # window where the selected item already is, then move.
            _anchor = False
            try:
                cur = int(c[2]()) % c[1]
                _pos = (cur + 0.5) * SPAN / c[1]
                _sent = None
            except Exception:
                pass
        # Invisible fence (Jase): the true position keeps counting outside
        # the window; the cursor stays on the end item while outside and
        # only moves again once the knob is back inside, so the screen
        # never gets out of step with the knob.
        _pos = _pos + down
        if LOG_STEPS:
            print(f"[knob] q {down:+d} raw {_raw} pos {_pos:g}", flush=True)
        if not fresh:
            return False
        n, get_index = c[1], c[2]
        if _sent is not None and now - _sent[0] < PREDICT_S:
            current = _sent[1]
        else:
            try:
                current = int(get_index()) % n
            except Exception:
                return False
        target, diff = _target(n, current, c[5])
        if diff:
            _sent = (now, target)
    if diff:
        _post(pygame.K_DOWN if diff > 0 else pygame.K_UP, abs(diff))
    return True
