"""
Name box for typing on a real keyboard (Jase, 2026-12-05).

When a keyboard is connected (common/keyboard_detect.py) album names in SSTV
and Teletype are typed here instead of on the T9 ring. Same look as the
other boxes: a pen-drawn PlotterBox, theme colours only.

Keys: letters / numbers / symbols type, BACKSPACE deletes, ENTER = done,
ESC = cancel. Rotary dial digits type too.
"""
import time

import pygame

from atlas_mini.common import config
from atlas_mini.common.menu_text import PlotterBox

BOX_W, BOX_H = 340, 96


class NameBox:
    def __init__(self, title, text, on_done, on_cancel, max_len=24, upper=True):
        self.title = title
        self.text = text or ''
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.max_len = max_len
        self.upper = upper
        self.box = PlotterBox(plot_s=0.25)
        self.t0 = time.time()
        self.f_title = pygame.font.Font(None, 22)
        self.f_text = pygame.font.Font(None, 30)
        self._shade = None

    def handle_event(self, event):
        """KEYDOWN events while the box is open. True when it closed."""
        if event.type != pygame.KEYDOWN:
            return False
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.on_done(self.text)
            return True
        if event.key == pygame.K_ESCAPE:
            self.on_cancel()
            return True
        if event.key == pygame.K_BACKSPACE:
            self.text = self.text[:-1]
            return False
        ch = getattr(event, 'unicode', '') or ''
        if len(ch) == 1 and ch.isprintable() and len(self.text) < self.max_len:
            self.text += ch.upper() if self.upper else ch
        return False

    def draw(self, screen):
        w, h = screen.get_size()
        if self._shade is None or self._shade.get_size() != (w, h):
            self._shade = pygame.Surface((w, h), pygame.SRCALPHA)
            self._shade.fill((0, 0, 0, 150))
        screen.blit(self._shade, (0, 0))
        rect = pygame.Rect(w // 2 - BOX_W // 2, h // 2 - BOX_H // 2, BOX_W, BOX_H)
        a = self.box.draw(screen, rect, config.COLOR_DIM)
        if a <= 0:
            return

        def col(c):
            return tuple(int(v * a) for v in c)
        t = self.f_title.render(self.title, True, col(config.COLOR_DIM))
        screen.blit(t, t.get_rect(midtop=(rect.centerx, rect.y + 8)))
        shown = self.text
        while shown and self.f_text.size(shown)[0] > BOX_W - 40:
            shown = shown[1:]
        s = self.f_text.render(shown, True, col(config.COLOR_BRIGHT))
        x = rect.centerx - (s.get_width() + 10) // 2
        y = rect.centery + 2
        screen.blit(s, s.get_rect(midleft=(x, y)))
        if int((time.time() - self.t0) * 2.5) % 2 == 0:
            pygame.draw.rect(screen, col(config.COLOR_BRIGHT), (x + s.get_width() + 2, y - 9, 8, 18))
