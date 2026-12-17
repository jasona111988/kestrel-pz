"""
Main-menu style text and a curved-menu style plotter box, shared by SSTV and
Teletype (Jase, 2026-11-30: "text that populates in the sstv messages ...
formatted and animated like the main menu text of the atlas. the teletype
text should also look like that, and the teletype drafting box should behave
like the curved menu in animation").

MenuText copies screens/main_menu.py:
  * pygame default font, letter spacing,
  * solid dark outline (8 directions) behind a bright semi-transparent fill
    (alpha 160),
  * a fast brightness pulse with each line slightly out of phase,
  * the CRT render-in (sliced strips that slide and fade in, then a slight
    wobble with static dots, then clean) when a line first appears.
    A line renders in ONCE: text arriving letter by letter never restarts it.

PlotterBox copies sstv/curved_menu.py for a rectangle:
  * a pen dot draws the outline (0.5 s) with a phosphor flash, jitter, ghost
    and static, the contents fade in over the last 30 %,
  * afterwards a fast "maintenance pen" brightens the outline as it runs
    round, with a rare 1 px jitter.

Rendered lines are cached, so steady text costs two blits per line.
"""
import math
import random
import time

import pygame

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

try:  # retro emoji glyphs (Jase, 2026-12-17)
    from atlas_mini.common import glyphs as _glyphs
except Exception:
    _glyphs = None

# Same numbers as screens/main_menu.py
OUTLINE_RGB = (150, 90, 0)
FILL_ALPHA = 160
# Message text (SSTV / Teletype): the orange outline + see-through fill was
# hard to read, so messages use a near-black outline and a stronger fill
# (Jase, 2026-11-30: keep the flutter and the colour)
MSG_OUTLINE_RGB = (25, 12, 0)
MSG_FILL_ALPHA = 235
PULSE_SPEED = 6.8
PULSE_AMOUNT = 0.10
PULSE_LINE_PHASE = 0.7
RENDER_IN_S = 0.75
STAGGER_S = 0.06        # several lines appearing at once render in one after another
_OFFS = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))


def pulse(line_index, t=None):
    """Main-menu brightness pulse for one line (about 0.9 .. 1.1)."""
    if t is None:
        t = time.time()
    phase = t * PULSE_SPEED + line_index * PULSE_LINE_PHASE
    return 1.0 + PULSE_AMOUNT * math.sin(phase * math.pi * 2)


class MenuText:
    """Text drawn like the main menu items, at any size."""

    _CACHE_MAX = 300

    def __init__(self, size, spacing=None, fill_alpha=MSG_FILL_ALPHA, outline=MSG_OUTLINE_RGB):
        self.font = pygame.font.Font(None, size)
        self.outline = outline
        # main menu: 3 px between letters at size 36
        self.spacing = spacing if spacing is not None else max(1, round(size * 3 / 36))
        self.fill_alpha = fill_alpha
        self._cw = {}
        self._cache = {}

    # ─── measuring ────────────────────────────────────────────────────────
    def char_w(self, ch):
        w = self._cw.get(ch)
        if w is None:
            w = self.font.size(ch)[0]
            self._cw[ch] = w
        return w

    def _units(self, text):
        """Characters, with each emoji as one glyph unit (common/glyphs.py)."""
        if not _glyphs or not _glyphs.has_emoji(text):
            return list(text)
        out = []
        for t in _glyphs.tokens(text):
            if isinstance(t, tuple):
                out.append(t)
            else:
                out.extend(t)
        return out

    def _unit_w(self, u):
        if isinstance(u, tuple):
            return 16 * _glyphs.scale_for(self.font.get_height())
        return self.char_w(u)

    def width(self, text):
        if not text:
            return 0
        if _glyphs and _glyphs.has_emoji(text):
            us = self._units(text)
            return sum(self._unit_w(u) for u in us) + self.spacing * (len(us) - 1)
        return sum(self.char_w(ch) for ch in text) + self.spacing * (len(text) - 1)

    def height(self):
        return self.font.get_height()

    def linesize(self):
        return self.font.get_linesize() + 2   # room for the outline

    def wrap(self, text, width):
        """Word wrap with letter spacing (long words are split)."""
        out = []
        for para in text.split('\n'):
            cur = ''
            for word in para.split(' '):
                trial = (cur + ' ' + word) if cur else word
                if self.width(trial) <= width:
                    cur = trial
                    continue
                if cur:
                    out.append(cur)
                    cur = ''
                while self.width(word) > width and len(word) > 1:
                    cut = len(word) - 1
                    while cut > 1 and self.width(word[:cut]) > width:
                        cut -= 1
                    if _glyphs:
                        cut = _glyphs.safe_cut(word, cut) or cut   # never split an emoji
                    out.append(word[:cut])
                    word = word[cut:]
                cur = word
            out.append(cur)
        return out

    # ─── rendering ────────────────────────────────────────────────────────
    def surfaces(self, text, color, outline=None):
        """(outline surface, fill surface) for one line, both the same size
        with a 1 px margin for the outline. Fill alpha is applied at blit."""
        oc = _tc(outline or self.outline)
        key = (text, tuple(color), oc)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        w = self.width(text) + 2
        h = self.font.get_height() + 2
        o_surf = pygame.Surface((max(1, w), h), pygame.SRCALPHA)
        f_surf = pygame.Surface((max(1, w), h), pygame.SRCALPHA)
        x = 1
        fh = self.font.get_height()
        for ch in self._units(text):
            if isinstance(ch, tuple):        # emoji: theme-coloured pixel glyph
                sc = _glyphs.scale_for(fh)
                gy = 1 + (fh - 16 * sc) // 2
                go = _glyphs.glyph_surface(ch[1], sc, oc)
                for dx, dy in _OFFS:
                    o_surf.blit(go, (x + dx, gy + dy))
                f_surf.blit(_glyphs.glyph_surface(ch[1], sc, color), (x, gy))
                x += 16 * sc + self.spacing
                continue
            if ch != ' ':
                os_ = self.font.render(ch, True, oc)
                for dx, dy in _OFFS:
                    o_surf.blit(os_, (x + dx, 1 + dy))
                f_surf.blit(self.font.render(ch, True, color), (x, 1))
            x += self.char_w(ch) + self.spacing
        if len(self._cache) >= self._CACHE_MAX:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (o_surf, f_surf)
        return o_surf, f_surf

    def composite(self, text, color, outline=None, p=1.0):
        """One surface with outline + fill baked in (for rotating etc.)."""
        o_surf, f_surf = self.surfaces(text, color, outline)
        out = o_surf.copy()
        f = f_surf.copy()
        f.set_alpha(max(0, min(255, int(self.fill_alpha * p))))
        out.blit(f, (0, 0))
        return out

    def draw(self, screen, text, x, y, color, line_index=0, t0=None,
             center=False, outline=None, alpha=1.0, now=None):
        """Draw one line. (x, y) is the top-left of the text (or its centre
        with center=True). t0 = when the line first appeared (render-in),
        alpha = overall fade 0..1. Returns the rect."""
        if not text:
            return pygame.Rect(x, y, 0, 0)
        now = time.time() if now is None else now
        o_surf, f_surf = self.surfaces(text, color, outline)
        w, h = o_surf.get_size()
        if center:
            dx, dy = int(x - w / 2), int(y - h / 2)
        else:
            dx, dy = int(x) - 1, int(y) - 1
        p = pulse(line_index, now)
        fa = max(0, min(255, int(self.fill_alpha * p * alpha)))
        oa = max(0, min(255, int(255 * alpha)))
        prog = 1.0 if t0 is None else (now - t0) / RENDER_IN_S
        if prog < 0:
            return pygame.Rect(dx, dy, w, h)          # not started yet
        if prog >= 0.7:
            # clean (main menu phase 3)
            o_surf.set_alpha(oa)
            screen.blit(o_surf, (dx, dy))
            f_surf.set_alpha(fa)
            screen.blit(f_surf, (dx, dy))
            o_surf.set_alpha(255)
            return pygame.Rect(dx, dy, w, h)
        if prog < 0.3:
            # phase 1: horizontal slices offset (decaying), fading in
            phase = prog / 0.3
            temp = o_surf.copy()
            f = f_surf.copy()
            f.set_alpha(fa)
            temp.blit(f, (0, 0))
            slice_h = max(2, h // 6)
            max_off = int(19 * (1.0 - phase))
            sa = min(255, int(255 * phase * 1.5 * alpha))
            for sy in range(0, h, slice_h):
                sh = min(slice_h, h - sy)
                strip = temp.subsurface(pygame.Rect(0, sy, w, sh)).copy()
                strip.set_alpha(sa)
                off = random.randint(-max_off, max_off) if max_off else 0
                screen.blit(strip, (dx + off, dy + sy))
            if random.random() < 0.4 and h > 2:
                scan = pygame.Surface((w, 2), pygame.SRCALPHA)
                scan.fill((*_tc(OUTLINE_RGB), int(100 * (1.0 - phase) * alpha)))
                screen.blit(scan, (dx, dy + random.randint(0, h - 2)))
            return pygame.Rect(dx, dy, w, h)
        # phase 2: mostly resolved, slight wobble, sparse static dots
        phase = (prog - 0.3) / 0.4
        wob = int(4 * (1.0 - phase))
        ox = random.randint(-wob, wob) if wob > 0 else 0
        o_surf.set_alpha(oa)
        screen.blit(o_surf, (dx + ox, dy))
        o_surf.set_alpha(255)
        f_surf.set_alpha(fa)
        screen.blit(f_surf, (dx + ox, dy))
        sw, shh = screen.get_size()
        for _ in range(int(20 * (1.0 - phase))):
            sx = dx + random.randint(0, w - 1)
            sy = dy + random.randint(0, h - 1)
            if 0 <= sx < sw and 0 <= sy < shh:
                b = random.randint(120, 200)
                screen.set_at((sx, sy), _tc((b, int(b * 0.65), 0)))
        return pygame.Rect(dx, dy, w, h)


class AppearTracker:
    """Remembers when each line (by key) was first shown, so it renders in
    once. Lines first seen in the same frame are staggered top to bottom."""

    def __init__(self):
        self._t0 = {}
        self._frame = None
        self._frame_n = 0

    def reset(self):
        self._t0.clear()

    def t0(self, key, now=None):
        now = time.time() if now is None else now
        t = self._t0.get(key)
        if t is None:
            if self._frame != now:
                self._frame, self._frame_n = now, 0
            t = now + self._frame_n * STAGGER_S
            self._frame_n += 1
            self._t0[key] = t
            if len(self._t0) > 2000:
                for k in list(self._t0)[:1000]:
                    del self._t0[k]
        return t

    def mark_seen(self, key, now=None):
        """Treat a line as already shown (no render-in)."""
        if key not in self._t0:
            self._t0[key] = (time.time() if now is None else now) - RENDER_IN_S


# ─── curved-menu style plotter box ──────────────────────────────────────────
PLOT_S = 0.5            # sstv/curved_menu.MENU_PLOTTER_DURATION
FLASH_S = 1.0           # MENU_FLASH_DURATION
PEN_SPEED = 20.0        # MENU_PEN_SPEED (path fraction per second x 0.016 per frame)
TRAIL = 0.3
JITTER_CHANCE = 0.01
INSTABILITY = 0.2
STATIC_N = 30
PEN_DOT = (180, 140, 50)
PEN_DOT_CENTER = (200, 160, 80)


class PlotterBox:
    """A rectangle outline drawn in by a pen like the curved menu.
    Call start(rect) (or just draw with a new rect) to replay."""

    def __init__(self, jitter=JITTER_CHANCE, instability=INSTABILITY, plot_s=PLOT_S):
        self.plot_s = plot_s              # time for the pen to draw the box in
        self.jitter = jitter              # finished box: chance per frame of a 1 px jump
        self.instability = instability    # drawing-in shake/static (curved menu = 0.2)
        self.rect = None
        self.t_start = 0.0
        self.pen = 0.0
        self.ghost = []
        self._segs = []
        self._last_draw = 0.0

    def start(self, rect):
        self.rect = pygame.Rect(rect)
        self.t_start = time.time()
        self.pen = 0.0
        r = self.rect
        tl, tr = (r.left, r.top), (r.right - 1, r.top)
        br, bl = (r.right - 1, r.bottom - 1), (r.left, r.bottom - 1)
        # clockwise from the top-left corner
        self._segs = [(tl, tr), (tr, br), (br, bl), (bl, tl)]
        self._lens = [abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in self._segs]
        self._total = max(1, sum(self._lens))
        self._flash = []            # (seg index, start frac, end frac, time)
        self._drawn = 0.0

    def progress(self):
        if self.rect is None:
            return 1.0
        return min(1.0, (time.time() - self.t_start) / self.plot_s)

    def content_alpha(self):
        """0..1 fade for the contents (curved menu text fades in at 70 %)."""
        return max(0.0, min(1.0, (self.progress() - 0.7) / 0.3))

    def _point(self, dist):
        for (a, b), ln in zip(self._segs, self._lens):
            if dist <= ln:
                f = dist / ln if ln else 0
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            dist -= ln
        return self._segs[-1][1]

    def _partial_lines(self, upto):
        """Line pieces of the outline drawn up to path fraction upto."""
        dist = upto * self._total
        out = []
        for (a, b), ln in zip(self._segs, self._lens):
            if dist <= 0:
                break
            if dist >= ln:
                out.append((a, b))
            else:
                f = dist / ln
                out.append((a, (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)))
            dist -= ln
        return out

    @staticmethod
    def _boost(col, k):
        return (min(255, int(col[0] * (1 + k))), min(255, int(col[1] * (1 + k))),
                min(255, int(col[2] * (1 + k))))

    def draw(self, screen, rect, color, fill=(0, 0, 0), width=1):
        """Draw the box (fill + outline) for this frame. A changed rect
        replays the plotter. Returns content alpha 0..1."""
        rect = pygame.Rect(rect)
        now = time.time()
        # replay when the box changes size or reappears after being hidden
        if self.rect != rect or now - self._last_draw > 0.25:
            self.start(rect)
        self._last_draw = now
        p = self.progress()
        r = self.rect
        if p < 1.0:
            # instability like the curved menu intro
            if p < 0.4:
                inst = self.instability
            elif p < 0.75:
                inst = self.instability - ((p - 0.4) / 0.35) * (self.instability * 0.5)
            else:
                inst = self.instability * 0.5 - ((p - 0.75) / 0.25) * (self.instability * 0.25)
            jx = random.choice((-1, 0, 1)) if random.random() < inst * 2 else 0
            jy = random.choice((-1, 0, 1)) if random.random() < inst else 0
            fa = min(1.0, p * 1.5)
            pygame.draw.rect(screen, tuple(int(v * fa) for v in fill), r.move(jx, jy))
            # ghost of the previous frame's lines
            for a, b in self.ghost:
                pygame.draw.line(screen, _tc((60, 40, 0)), (a[0] - jx, a[1] - jy),
                                 (b[0] - jx, b[1] - jy), width)
            lines = self._partial_lines(p)
            # phosphor flash: freshly drawn lines glow, fading over FLASH_S
            if p > self._drawn:
                self._flash.append((self._drawn, p, now))
                self._drawn = p
            for a, b in lines:
                pygame.draw.line(screen, color, (a[0] + jx, a[1] + jy),
                                 (b[0] + jx, b[1] + jy), width)
            live = []
            for f0, f1, ts in self._flash:
                age = now - ts
                if age < FLASH_S:
                    k = 0.2 * (1 - age / FLASH_S) + 0.3
                    fc = self._boost(color, k)
                    d0 = f0 * self._total
                    for t in range(int(d0), int(f1 * self._total) + 1, 3):
                        x, y = self._point(t)
                        screen.set_at((int(x + jx), int(y + jy)), fc)
                    live.append((f0, f1, ts))
            self._flash = live
            self.ghost = lines
            # pen dot
            px, py = self._point(p * self._total)
            pygame.draw.circle(screen, _tc(PEN_DOT), (int(px + jx), int(py + jy)), 2)
            screen.set_at((int(px + jx), int(py + jy)), _tc(PEN_DOT_CENTER))
            # static around the box
            sw, sh = screen.get_size()
            for _ in range(int(inst * STATIC_N)):
                sx = random.randint(r.left - 6, r.right + 5)
                sy = random.randint(r.top - 6, r.bottom + 5)
                if 0 <= sx < sw and 0 <= sy < sh:
                    b = random.randint(140, 255)
                    screen.set_at((sx, sy), _tc((b, int(b * 0.65), 0)))
            return self.content_alpha()

        # finished: maintenance pen running round, rare 1 px jitter
        self.pen = (self.pen + PEN_SPEED * 0.016) % 1.0
        jx = random.choice((-1, 1)) if random.random() < self.jitter else 0
        pygame.draw.rect(screen, fill, r)
        pen_d = self.pen * self._total
        trail = self._total * TRAIL
        d = 0
        for (a, b), ln in zip(self._segs, self._lens):
            behind = pen_d - (d + ln / 2)
            if behind < 0:
                behind += self._total
            k = 0.25 * (1 - behind / trail) if behind < trail else 0.0
            pygame.draw.line(screen, self._boost(color, k), (a[0] + jx, a[1]),
                             (b[0] + jx, b[1]), width)
            d += ln
        return 1.0
