"""
Typing in ComRad: callsign, password, texts (question 14.6, suggested answer).

Same as the rest of Atlas: the shared T9 ring from the Comm Terminal (knob
turns, press taps a key, the rotary dial types digits), DONE / CNCL on the
ring. With a keyboard connected (USB / Bluetooth) a typing box opens
instead, like Atlas's album names.

ComRad never teaches the ring's word list (passwords and private texts stay
out of Atlas's learned words).
"""
import threading

import pygame

from atlas_mini.common.input_handler import remap_arrows
from atlas_mini.common.key_entry import NameBox
from atlas_mini.common.keyboard_detect import keyboard_connected

try:
    from atlas_mini.teletype.t9_draft import DraftRing as _DraftRing
except Exception as _e:          # ring unavailable: keyboard box only
    print(f'[COMRAD] T9 ring unavailable: {_e}', flush=True)
    _DraftRing = None


if _DraftRing is not None:
    class ComRadRing(_DraftRing):
        def learn_sent(self):
            pass                  # never learn ComRad words / passwords

        def symbol_ok(self, ch):
            return True           # ComRad carries every symbol (not Teletype's limits)
else:
    ComRadRing = None


class TextEntry:
    def __init__(self, screen):
        self.screen = screen
        self.ring = None
        self.box = None
        self.active = False
        self.bg = None
        self._frames = None
        self._cb = None
        self._max = 300
        self._upper = False
        threading.Thread(target=self._preload, daemon=True).start()

    def _preload(self):
        try:
            from atlas_mini.teletype import t9_draft
            self._frames = t9_draft.preload_frames(self.screen)
            if self.ring is not None and not self.active:
                self.ring.use_frames(self._frames)
        except Exception as e:
            print(f'[COMRAD] ring preload failed: {e}', flush=True)

    @property
    def fast_fps(self):
        return getattr(self.ring, 'FAST_FPS', 45) if (self.active and self.box is None) else None

    def open(self, title, text, on_done, max_len=300, upper=False, predictive=True):
        self._cb = on_done
        self._max = max_len
        self._upper = upper
        self.title = title
        self.bg = None
        if keyboard_connected() or ComRadRing is None:
            self.box = NameBox(title, text or '', self._done, self._cancel, max_len=max_len, upper=upper)
            self.active = True
            return
        if self.ring is None:
            self.ring = ComRadRing(self.screen, self._done, self._cancel)
        self.ring.t.predictive_text = bool(predictive)
        self.ring.use_frames(self._frames)
        self.ring.open(text or '')
        self.ring.predictive_enabled = bool(predictive)
        self.box = None
        self.active = True

    def _done(self, text):
        self.active = False
        self.box = None
        text = (text or '')[:self._max]
        if self._upper:
            text = text.upper()
        cb, self._cb = self._cb, None
        if cb:
            cb(text)

    def _cancel(self):
        self.active = False
        self.box = None
        self._cb = None

    def handle(self, ev):
        if self.box is not None:
            if ev.type == pygame.KEYDOWN:
                self.box.handle_event(ev)
            return
        ring = self.ring
        ev = remap_arrows(ev, vertical=True)
        if ev.type == pygame.KEYUP:
            ring.handle_keyup(ev)
            return
        if ev.type != pygame.KEYDOWN:
            return
        ch = getattr(ev, 'unicode', '') or ''
        if getattr(ev, 'dial', False) and len(ch) == 1:
            ring.type_char(ch)                  # rotary dial digit
            return
        if (len(ch) == 1 and ch.isprintable() and ch != ' '
                and ev.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            # a real keyboard is being used: carry on in the typing box
            so_far = ring.text_so_far() + (ch.upper() if self._upper else ch)
            self.box = NameBox(self.title, so_far, self._done, self._cancel,
                               max_len=self._max, upper=self._upper)
            return
        if ev.key == pygame.K_BACKSPACE:
            ring.delete()
            return
        ring.handle_key(ev)

    def draw(self, screen, draw_behind):
        """draw_behind(): draws ComRad's own screen (once, frozen behind the ring)."""
        if self.box is not None:
            draw_behind()
            self.box.draw(screen)
            return
        if self.bg is None:
            draw_behind()
            self.bg = screen.copy()
            self.ring.set_background(self.bg)
        self.ring.draw()
