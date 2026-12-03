"""
Arc submenu: a small curved menu that unfolds above a button of the main
curved menu (SSTV TX -> TRANSMIT / ADD TEXT -> SAVED / DRAFT).

Drawn in the same style as curved_menu.py: dark amber band, faint outline,
blinking highlight on the selected cell, letters placed along the arc. Each
level is a band one step further toward the centre of the screen, so a second
level unfolds above the first.
"""
import math
import time

import pygame

import config
import curved_menu as _cm

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb


UNFOLD_TIME = 0.22          # seconds for a level to open
BAND = round(30 * _cm.MENU_SCALE)
GAP = 4
CELL_DEG = 25 * _cm.MENU_SCALE   # angular width of one cell
SS = 2                      # supersampling for smooth edges


def _main_menu_inner_radius(width):
    outer = width // 2 - _cm.MENU_EDGE_BUFFER
    return outer - _cm.MENU_BAND_BUTTONS - _cm.MENU_BAND_INFO - _cm.MENU_BAND_METER


class _Level:
    def __init__(self, items, center_deg, outer_r):
        self.items = list(items)
        self.center = center_deg
        self.outer = outer_r
        self.inner = outer_r - BAND
        self.selected = 0
        self.disabled = [False] * len(items)
        self.lit = [False] * len(items)   # 'on' items: lit like an active main-menu button
        self.editing = None   # cell picked for knob editing (PROTOCOL picker), steady highlight
        self.t0 = time.time()

        # longer labels get wider cells so the text stays readable
        self.widths = [max(CELL_DEG, len(it) * 3.2 * _cm.MENU_SCALE) for it in self.items]

    @property
    def span(self):
        return sum(self.widths)

    def progress(self):
        return min(1.0, (time.time() - self.t0) / UNFOLD_TIME)

    def cell_bounds(self, i, prog=1.0):
        span = self.span * prog
        start = self.center - span / 2
        a0 = start + sum(self.widths[:i]) * prog
        return a0, a0 + self.widths[i] * prog


class ArcSubmenu:
    def __init__(self, width, height):
        self.w, self.h = width, height
        self.cx, self.cy = width // 2, height // 2
        self.levels = []
        self.font = pygame.font.Font(None, round(20 * _cm.MENU_SCALE) * SS)
        self.pulse = 0.0
        self.base_r = _main_menu_inner_radius(width) - GAP

    # ── state ──
    @property
    def active(self):
        return bool(self.levels)

    def open(self, items, center_deg, disabled=None):
        """Open the first level centred on center_deg (a main menu button)."""
        self.levels = [_Level(items, center_deg, self.base_r)]
        if disabled:
            self.levels[0].disabled = list(disabled)
        self._skip_disabled(+1)

    def push(self, items, disabled=None):
        """Unfold a further level above the selected cell of the current one."""
        top = self.levels[-1]
        a0, a1 = top.cell_bounds(top.selected)
        lvl = _Level(items, (a0 + a1) / 2, top.inner - GAP)
        if disabled:
            lvl.disabled = list(disabled)
        self.levels.append(lvl)
        self._skip_disabled(+1)

    def back(self):
        """Fold the top level. Returns False when the menu is now closed."""
        if self.levels:
            self.levels.pop()
        return bool(self.levels)

    def close(self):
        self.levels = []

    def move(self, step):
        if not self.levels:
            return
        top = self.levels[-1]
        n = len(top.items)
        for _ in range(n):
            top.selected = (top.selected + step) % n
            if not top.disabled[top.selected]:
                break

    def _skip_disabled(self, step):
        top = self.levels[-1]
        if top.disabled[top.selected]:
            self.move(step)

    def selected_item(self):
        if not self.levels:
            return None
        top = self.levels[-1]
        if top.disabled[top.selected]:
            return None
        return top.items[top.selected]

    def depth(self):
        return len(self.levels)

    # ── drawing ──
    def _pt(self, ang, r, ox, oy):
        a = math.radians(ang)
        return ((self.cx - ox + math.cos(a) * r) * SS, (self.cy - oy - math.sin(a) * r) * SS)

    def _band_poly(self, a0, a1, r0, r1, ox, oy, steps=10):
        outer = [self._pt(a0 + (a1 - a0) * i / steps, r1, ox, oy) for i in range(steps + 1)]
        inner = [self._pt(a0 + (a1 - a0) * i / steps, r0, ox, oy) for i in range(steps + 1)]
        return outer + inner[::-1]

    def _curved_text(self, surf, text, ang, r, color, max_deg, ox, oy):
        widths = [self.font.size(c)[0] for c in text]
        gap = self.font.size(' ')[0] * 0.5
        total = sum(widths) + gap * max(0, len(text) - 1)
        rr = r * SS
        max_len = math.radians(max_deg) * rr * 0.86
        scale = min(1.0, max_len / total) if total > 0 else 1.0
        pos = -total * scale / 2.0
        for ch, w in zip(text, widths):
            w2 = w * scale
            mid = pos + w2 / 2.0
            pos += w2 + gap * scale
            if ch == ' ':
                continue
            a = ang + math.degrees(mid / rr)
            g = self.font.render(ch, True, color)
            if scale < 1.0:
                g = pygame.transform.smoothscale(
                    g, (max(1, int(g.get_width() * scale)), max(1, int(g.get_height() * scale))))
            g = pygame.transform.rotate(g, a - 270)
            x, y = self._pt(a, r, ox, oy)
            surf.blit(g, g.get_rect(center=(x, y)))

    def draw(self, screen):
        if not self.levels:
            return
        self.pulse += 0.033
        # bounding box of all levels
        inner_r = self.levels[-1].inner - 2
        outer_r = self.levels[0].outer + 2
        lo = min(l.center - l.span / 2 for l in self.levels) - 2
        hi = max(l.center + l.span / 2 for l in self.levels) + 2
        xs, ys = [], []
        for i in range(17):
            a = math.radians(lo + (hi - lo) * i / 16)
            for r in (inner_r, outer_r):
                xs.append(self.cx + math.cos(a) * r)
                ys.append(self.cy - math.sin(a) * r)
        ox, oy = int(min(xs)) - 4, int(min(ys)) - 4
        bw, bh = int(max(xs)) - ox + 5, int(max(ys)) - oy + 5
        surf = pygame.Surface((bw * SS, bh * SS), pygame.SRCALPHA)
        blink = int(self.pulse * 4) % 2 == 0
        n_levels = len(self.levels)
        for li, lvl in enumerate(self.levels):
            top = li == n_levels - 1
            prog = lvl.progress()
            ease = 1 - (1 - prog) ** 3
            a0, a1 = lvl.cell_bounds(0, ease)[0], lvl.cell_bounds(len(lvl.items) - 1, ease)[1]
            pygame.draw.polygon(surf, _tc((20, 12, 0, 235)),
                                self._band_poly(a0, a1, lvl.inner, lvl.outer, ox, oy, 16))
            for i, item in enumerate(lvl.items):
                c0, c1 = lvl.cell_bounds(i, ease)
                sel = i == lvl.selected
                lit = lvl.lit[i] if i < len(lvl.lit) else False
                editing = lvl.editing == i
                if editing and prog >= 1.0:
                    # picked for knob scrolling (Jase, 2026-12-02): solid, no blink
                    pygame.draw.polygon(surf, _tc((95, 60, 0)),
                                        self._band_poly(c0, c1, lvl.inner, lvl.outer, ox, oy))
                elif lit and prog >= 1.0:
                    # cursor on a lit (ON) item blinks brighter so it still shows (Jase, 2026-12-02)
                    fill = (120, 78, 0) if (sel and top and blink) else (70, 45, 0)
                    pygame.draw.polygon(surf, _tc(fill),
                                        self._band_poly(c0, c1, lvl.inner, lvl.outer, ox, oy))
                if sel and (blink or not top) and prog >= 1.0 and not lit and not editing:
                    fill = _tc((50, 32, 0)) if top else _tc((36, 23, 0))
                    pygame.draw.polygon(surf, fill,
                                        self._band_poly(c0, c1, lvl.inner, lvl.outer, ox, oy))
                outline = config.COLOR_FAINT if top else tuple(int(c * 0.6) for c in config.COLOR_FAINT)
                pygame.draw.lines(surf, outline, True,
                                  self._band_poly(c0, c1, lvl.inner, lvl.outer, ox, oy), SS * 2)
                if prog > 0.6:
                    if lvl.disabled[i]:
                        col = config.COLOR_FAINT
                    elif editing:
                        col = config.COLOR_HIGHLIGHT
                    elif lit and sel and top:
                        col = config.COLOR_HIGHLIGHT
                    elif lit:
                        col = config.COLOR_BRIGHT
                    elif sel and top:
                        col = config.COLOR_HIGHLIGHT
                    elif sel:
                        col = config.COLOR_BRIGHT
                    else:
                        col = config.COLOR_DIM if top else tuple(int(c * 0.7) for c in config.COLOR_DIM)
                    self._curved_text(surf, item, (c0 + c1) / 2, (lvl.inner + lvl.outer) / 2,
                                      col, c1 - c0, ox, oy)
        screen.blit(pygame.transform.smoothscale(surf, (bw, bh)), (ox, oy))
