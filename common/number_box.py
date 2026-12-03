"""
Number pick box (Jase, 2026-11-30): dial (or type) a number to pick from a
list, e.g. the SSTV modes. A box opens in the middle of the screen with the
number and the name it stands for. A single digit waits WAIT_S for a second
one, unless no longer number exists (with 16 modes, '2'..'9' pick at once,
'1' waits because 10..16 are possible); a two-digit number picks at once.

    box = NumberBox()
    box.open_list(names, first=1, on_pick=fn)   # names[0] is number `first`
    box.handle_event(ev)  -> True if it used the event
    box.update(); box.draw(screen)
"""
import time

import pygame

from . import config as _cfg
from .menu_text import MenuText, PlotterBox, OUTLINE_RGB, FILL_ALPHA
from .rotary_dial import DIAL_PULSE, event_digit

try:
    from .theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

WAIT_S = 1.8          # single digit: wait this long for a second one (was 1.2, Jase)
SHOW_S = 0.7          # picked / not-in-list: box stays this long, then closes
from .lock_screen import LockPad as _Pad
BOX_W, BOX_H = _Pad.BOX_W * 2, _Pad.BOX_H   # lock code box, twice as wide (Jase)
BOX_PLOT_S = 0.12         # pen draws the box this fast (Jase: way faster)


class NumberBox:
    def __init__(self):
        self.active = False
        self.text = ''
        self.counting = None      # live pulse count while the dial runs back
        self.t = 0.0
        self.result = None        # (ok, label) once picked
        self.result_t = 0.0
        self.names = []
        self.first = 1
        self.on_pick = None
        self.plot = PlotterBox(_Pad.BOX_JITTER, _Pad.BOX_INSTABILITY, BOX_PLOT_S)
        self.big = MenuText(50, fill_alpha=FILL_ALPHA, outline=OUTLINE_RGB)   # main menu text
        self._shown, self._shown_t = '', 0.0

    # ─── setup ──────────────────────────────────────────────────────────
    def set_list(self, names, first=1, on_pick=None):
        self.names = list(names)
        self.first = first
        self.on_pick = on_pick

    @property
    def lo(self):
        return self.first

    @property
    def hi(self):
        return self.first + len(self.names) - 1

    def _name(self, n):
        i = n - self.first
        return self.names[i] if 0 <= i < len(self.names) else None

    def close(self):
        self.active = False
        self.text = ''
        self.counting = None
        self.result = None

    # ─── input ──────────────────────────────────────────────────────────
    def handle_event(self, ev):
        if ev.type == DIAL_PULSE:
            if self.result is not None:
                self.close()
            self.active = True
            self.counting = ev.count
            self.t = time.time()
            return True
        d = event_digit(ev)
        if d is None:
            if self.active and ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                self.close()
                return True
            return False
        self.digit(d)
        return True

    def digit(self, d):
        if self.result is not None:
            self.close()
        self.counting = None
        self.active = True
        self.t = time.time()
        self.text += str(d)
        n = int(self.text)
        if n > self.hi or (len(self.text) > 1 and n < self.lo):
            self._finish(False)
            return
        # no longer number possible -> pick now
        if n * 10 > self.hi or n == 0:
            self._finish(n >= self.lo)

    def _finish(self, ok):
        n = int(self.text) if self.text else -1
        label = self._name(n) if ok else None
        self.result = (bool(label), label or 'NOT IN LIST')
        self.result_t = time.time()
        if label and self.on_pick:
            self.on_pick(n)

    def update(self):
        if not self.active:
            return
        now = time.time()
        if self.result is not None:
            if now - self.result_t > SHOW_S:
                self.close()
            return
        if self.counting is not None:
            if now - self.t > 1.5:          # pulses stopped without a digit
                self.counting = None
                if not self.text:
                    self.close()
            return
        if self.text and now - self.t > WAIT_S:
            self._finish(self.lo <= int(self.text) <= self.hi)

    # ─── drawing ────────────────────────────────────────────────────────
    # Same look as the lock screen code boxes, twice as wide; just the
    # number, no mode name and no timer bar (Jase, 2026-11-30).
    def draw(self, screen):
        if not self.active:
            return
        w, h = screen.get_size()
        rect = pygame.Rect(0, 0, BOX_W, BOX_H)
        rect.center = (w // 2, h // 2)
        a = self.plot.draw(screen, rect, _cfg.COLOR_FAINT, fill=_tc((20, 12, 0)), width=2)
        if a <= 0:
            return
        shown = self.text
        if self.counting is not None:
            shown = self.text + str(self.counting % 10)
        if shown != self._shown:
            self._shown, self._shown_t = shown, time.time()   # each change renders in
        col = _cfg.COLOR_TEXT
        if self.result is not None and not self.result[0]:
            col = _cfg.COLOR_DIM                              # not in the list
        if shown:
            self.big.draw(screen, shown, rect.centerx, rect.centery + 3, col,
                          t0=self._shown_t, center=True, alpha=a)
