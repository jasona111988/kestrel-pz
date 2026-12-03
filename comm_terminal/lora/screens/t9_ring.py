"""
T9 RING - the one T9 ring used by both the Comm Terminal (mesh messages)
and Teletype (draft). Jase, 2026-11-30: "shouldnt they both be using the
same program of that t9 ring? so when we make 1 change?" - change it here
and both programs get it. Teletype only relabels SEND as DONE and decides
what DONE / CNCL do (teletype/t9_draft.py).

Builds on T9Keyboard (t9_keyboard.py: ring drawing, plotter animation,
multi-tap, caps, word list) and adds:

  * WORD sector next to SPC: word predictions without a long press. The
    popup shows the likely words while you type (shortest first); press
    WORD for the first, press again quickly (multi-tap) for the next. The
    word is accepted with a space after the multi-tap time or when you turn
    away; Back while it is showing puts your letters back.
  * Up/Lo taps cycle lower -> Shift (one letter) -> LOCK -> lower; a knob
    hold is Back everywhere, so there are no long-press actions.
  * Speed (Jase: "that t9 menu needs to be super smooth. and the buttons
    and movement snappy"): the base ring re-rendered its supersampled ring
    on every knob click (~150 ms on the Pi). Here the expensive frames
    (plotter intro + 8 pen phases) are rendered once per colour theme,
    saved in comm_terminal/lora/ring_cache and loaded in the background;
    the program freezes its screen behind the ring (set_background) and the
    selected sector is filled at screen resolution. Text is cached.
"""
import math
import os
import random
import time

import pygame

from . import t9_keyboard as _t9
from .t9_keyboard import T9Keyboard, SECTORS
from ..constants import CAPS_OFF, CAPS_SHIFT, CAPS_LOCK

try:
    from atlas_mini.common.theme import c as _tc, current as _theme_name
except ImportError:
    def _tc(rgb):
        return rgb

    def _theme_name():
        return 'amber'

_PEN_PHASES = 8
_PLOT_STEPS = 16        # ready-made plotter intro frames
_WORD_CHOICES = 6       # predictions offered by WORD (then your own letters)
_CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'ring_cache')
_CACHE_VERSION = 1      # bump when the ring's look changes
FAST_FPS = 45           # frame rate programs use while the ring is open


def ring_sectors(send_label='SEND'):
    out = []
    for s in SECTORS:
        s = dict(s)
        if s['type'] == 'send':
            s['label'] = send_label
        out.append(s)
        if s['label'] == 'SPC':
            out.append({"label": "WORD", "sublabel": "", "chars": [], "type": "word"})
    return out


class _CachedFont:
    """pygame Font with render() results cached (labels are redrawn every
    frame but rarely change)."""

    def __init__(self, font, size=400):
        self._f = font
        self._cache = {}
        self._max = size

    def render(self, text, aa, color, *rest):
        key = (text, aa, tuple(color), tuple(rest))
        s = self._cache.get(key)
        if s is None:
            s = self._f.render(text, aa, color, *rest)
            if len(self._cache) >= self._max:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = s
        return s

    def __getattr__(self, name):
        return getattr(self._f, name)


# frames shared by every ring in this run: (theme, (plot, base))
_shared_frames = {}


def preload_frames(screen):
    """Load (or, the first time per theme, render and save) the ring frames.
    Call from a background thread when a program starts."""
    theme = _theme_name()
    if theme in _shared_frames:
        return _shared_frames[theme]
    frames = T9Ring.load_frames()
    if frames is None:
        frames = T9Ring(_Dummy(screen)).prerender()
        T9Ring.save_frames(frames)
    _shared_frames[theme] = frames
    return frames


class _Dummy:
    def __init__(self, screen):
        self.screen = screen
        self.predictive_text = True
        self.t9_commit_speed = 0.8
        self.screen_mode = None

    def _send_message(self, text):
        pass


class T9Ring(T9Keyboard):
    SECTOR_LIST = ring_sectors('SEND')

    def __init__(self, terminal):
        super().__init__(terminal)
        for name in list(vars(self)):
            if name.startswith('font_') and isinstance(getattr(self, name), pygame.font.Font):
                setattr(self, name, _CachedFont(getattr(self, name)))
        self._del_idx = next(i for i, s in enumerate(self.sectors) if s['type'] == 'delete')
        self._word_idx_sector = next(i for i, s in enumerate(self.sectors) if s['type'] == 'word')
        self._bg = None
        self._comps = {}
        self._no_sel = False
        self._sel_cache = {}
        self._plot_frames = None
        self._base_frames = None
        self._frames_src = None
        self._word = None             # WORD cycling: dict(base, choices, idx, t)
        self._label_word = False

    # ─── ready-made frames ──────────────────────────────────────────────────
    @staticmethod
    def _cache_path():
        return os.path.join(_CACHE_DIR, f"v{_CACHE_VERSION}_{_theme_name()}")

    @classmethod
    def load_frames(cls):
        d = cls._cache_path()
        try:
            plot = [pygame.image.load(os.path.join(d, f"plot_{k:02d}.png"))
                    for k in range(_PLOT_STEPS)]
            base = [pygame.image.load(os.path.join(d, f"base_{q}.png"))
                    for q in range(_PEN_PHASES)]
            return plot, base
        except Exception:
            return None

    @classmethod
    def save_frames(cls, frames):
        d = cls._cache_path()
        try:
            os.makedirs(d, exist_ok=True)
            plot, base = frames
            for k, f in enumerate(plot):
                pygame.image.save(f, os.path.join(d, f"plot_{k:02d}.png"))
            for q, f in enumerate(base):
                pygame.image.save(f, os.path.join(d, f"base_{q}.png"))
        except Exception as e:
            print(f"[T9] ring cache not saved: {e}")

    def prerender(self):
        """Render the expensive supersampled ring frames."""
        T9Keyboard.enter(self)
        plot = []
        for k in range(1, _PLOT_STEPS + 1):
            self.plotter_progress = k / _PLOT_STEPS
            plot.append(self._render_ring_scaled())
        self.plotter_active = False
        self.plotter_progress = 1.0
        base = []
        self._no_sel = True
        try:
            for q in range(_PEN_PHASES):
                self.maintenance_pen_progress = q / _PEN_PHASES
                base.append(self._render_ring_scaled())
        finally:
            self._no_sel = False
        return plot, base

    def use_frames(self, frames=None):
        """Use ready-made frames (default: those preloaded this run)."""
        if frames is None:
            frames = _shared_frames.get(_theme_name())
        if frames and frames is not self._frames_src:
            self._frames_src = frames
            plot, base = frames
            try:   # display-format copies blit faster (main thread only)
                plot = [f.convert_alpha() for f in plot]
                base = [f.convert_alpha() for f in base]
            except pygame.error:
                pass
            self._plot_frames, self._base_frames = plot, base
            self._comps = {}

    # ─── open / background ──────────────────────────────────────────────────
    def enter(self, text=''):
        super().enter()
        self.composed_text = text or ''
        self._word = None
        self._bg = None
        self._comps = {}
        self.use_frames()
        if self.composed_text:
            self._update_predictions()

    def needs_background(self):
        """True on the first frame after opening: the program should draw
        its own screen, then pass a copy to set_background()."""
        return self._bg is None

    def set_background(self, background):
        self._bg = background
        self._comps = {}

    def fast(self):
        """True when the program can skip drawing its own screen (the ring
        covers it with the frozen copy)."""
        return self._bg is not None and not self.plotter_active

    def text_so_far(self):
        """Text including a letter or word still being chosen."""
        self._finish_word()
        self._commit_pending()
        return self.composed_text

    def delete(self):
        self._tap_sector(self._del_idx)

    def type_char(self, ch):
        """Add a character straight to the text (rotary dial digits,
        Jase 2026-11-30)."""
        self._finish_word()
        self._commit_pending()
        self.composed_text += ch

    def _send_composed(self):
        self._finish_word()
        super()._send_composed()

    def _cancel(self):
        self._word = None
        super()._cancel()

    # ─── WORD sector + caps ─────────────────────────────────────────────────
    def _update_predictions(self):
        super()._update_predictions()
        # shortest words first: the common ones (the, that, this) come up
        # before long rare ones; the word list itself is alphabetical
        self.predictions.sort(key=lambda w: (len(w), w))

    def _finish_word(self, space=True):
        if self._word is None:
            return
        self._word = None
        if space:
            self.composed_text += ' '
        self.predictions = []

    def _tap_word(self):
        now = time.time()
        if self._word is not None:          # next choice (multi-tap)
            w = self._word
            w['idx'] = (w['idx'] + 1) % len(w['choices'])
            w['t'] = now
            self.composed_text = w['base'] + w['choices'][w['idx']]
            return
        self._commit_pending()
        self._update_predictions()
        if not self.predictions:
            return
        parts = self.composed_text.rsplit(' ', 1)
        typed = parts[-1]
        base = (parts[0] + ' ') if len(parts) > 1 else ''
        up = self._is_uppercase() or (typed.isupper() and len(typed) > 1)
        choices = [(p.upper() if up else p) for p in self.predictions[:_WORD_CHOICES]]
        choices.append(typed)               # last: back to your own letters
        self._word = {'base': base, 'choices': choices, 'idx': 0, 't': now}
        self.composed_text = base + choices[0]

    def _tap_sector(self, sector_idx):
        s_type = self.sectors[sector_idx]["type"]
        if s_type == "word":
            self._tap_word()
            return
        self._finish_word()
        if s_type == "capslock":
            self.caps_state = {CAPS_OFF: CAPS_SHIFT, CAPS_SHIFT: CAPS_LOCK}.get(
                self.caps_state, CAPS_OFF)
            return
        super()._tap_sector(sector_idx)

    def _check_auto_commit(self):
        w = self._word
        if w is not None and time.time() - w['t'] > self.auto_commit_time:
            self._finish_word()
        super()._check_auto_commit()

    def handle_key(self, event):
        if event.type == pygame.KEYDOWN and self._word is not None:
            if event.key == pygame.K_ESCAPE:     # put the typed letters back
                w = self._word
                self.composed_text = w['base'] + w['choices'][-1]
                self._word = None
                self._update_predictions()
                return None
            if event.key in (pygame.K_UP, pygame.K_DOWN):
                self._finish_word()
        if event.type == pygame.KEYDOWN and event.key == pygame.K_BACKSPACE:
            self.delete()
            return None
        return super().handle_key(event)

    def _handle_long_press(self):
        return      # hold = Back (knob); no long-press actions

    def _draw_cycling_popup(self, screen):
        w = self._word
        if w is None:
            return super()._draw_cycling_popup(screen)
        parts = []
        for i, c in enumerate(w['choices'][:-1]):
            parts.append(f"[{c}]" if i == w['idx'] else c)
        if w['idx'] == len(w['choices']) - 1:
            parts.append(f"[{w['choices'][-1]}]")
        surf = self.font_hint.render("  ".join(parts), True, _t9.config.COLOR_BRIGHT)
        bw, bh = surf.get_width() + 28, surf.get_height() + 16
        box = pygame.Rect(self.cx - bw // 2, self.cy + _t9.T9_INNER_RADIUS - 55 - bh // 2, bw, bh)
        pygame.draw.rect(screen, (0, 0, 0), box)
        pygame.draw.rect(screen, _t9.config.COLOR_FAINT, box, 1)
        screen.blit(surf, surf.get_rect(center=box.center))

    def _draw_action_label(self, screen, idx, tx, ty, text_color, is_sel):
        if not (self._label_word and idx == self._word_idx_sector):
            return super()._draw_action_label(screen, idx, tx, ty, text_color, is_sel)
        lbl = self.font_sector_action.render("WORD", True, text_color)
        screen.blit(lbl, lbl.get_rect(center=(tx, ty - 7)))
        top = self.predictions[0] if self.predictions else ''
        if self._word is not None:
            top = self._word['choices'][self._word['idx']]
        if top:
            if len(top) > 7:
                top = top[:6] + '.'
            s = self.font_hint.render(top, True, _t9.config.COLOR_TEXT)
            screen.blit(s, s.get_rect(center=(tx, ty + 9)))

    def _draw_sector_labels_screen(self, screen):
        # draw WORD through the action-label path (it has no letters)
        i = self._word_idx_sector
        saved = self.sectors[i]
        self.sectors[i] = dict(saved, type='send')
        self._label_word = True
        try:
            super()._draw_sector_labels_screen(screen)
        finally:
            self.sectors[i] = saved
            self._label_word = False

    # ─── drawing ────────────────────────────────────────────────────────────
    def _draw_sector_fill_ss(self, surface, sector_idx, color):
        if self._no_sel:
            return
        super()._draw_sector_fill_ss(surface, sector_idx, color)

    def _ring_frame(self):
        if self.plotter_active and self._plot_frames:
            n = len(self._plot_frames)
            k = max(0, min(n - 1, int(round(self.plotter_progress * n)) - 1))
            return self._plot_frames[k].copy()     # copy: draw() adds static to it
        return super()._ring_frame()

    def _overlay(self):
        ov = self.__dict__.get('_dark_overlay')
        if ov is None:
            ov = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
            ov.fill((0, 0, 0, 160))
            self._dark_overlay = ov
        return ov

    def _build_comp(self, q):
        """Opaque frame: program screen + dark overlay + ring (no selected
        sector) with the maintenance pen at phase q."""
        if self._base_frames:
            scaled = self._base_frames[q]
        else:
            real = self.maintenance_pen_progress
            self.maintenance_pen_progress = q / _PEN_PHASES
            self._no_sel = True
            try:
                scaled = self._render_ring_scaled()
            finally:
                self._no_sel = False
                self.maintenance_pen_progress = real
        comp = self._bg.copy()
        comp.blit(self._overlay(), (0, 0))
        scaled.set_alpha(_t9.T9_GHOST_ALPHA_IDLE)      # phosphor ghost
        comp.blit(scaled, (0, 0))
        scaled.set_alpha(255)
        comp.blit(scaled, (0, 0))
        comp = comp.convert()
        self._comps[q] = comp
        return comp

    def _sel_polygon(self, idx):
        poly = self._sel_cache.get(idx)
        if poly is None:
            a0, a1 = self.sector_angles[idx]
            # stay just inside the 2 px sector lines, like the SS fill
            r_out = _t9.T9_OUTER_RADIUS - 2
            r_in = _t9.T9_INNER_RADIUS + 2
            s = math.copysign(1.0, a1 - a0)
            pts_o, pts_i = [], []
            for r, pts in ((r_out, pts_o), (r_in, pts_i)):
                pad = math.degrees(2.0 / r)
                start, end = a0 + s * pad, a1 - s * pad
                for i in range(13):
                    pts.append(self._get_arc_point(start + (end - start) * i / 12, r))
            poly = pts_o + pts_i[::-1]
            self._sel_cache[idx] = poly
        return poly

    def _draw_fast(self):
        screen = self.t.screen
        self.pulse_time += 0.033
        self.update()
        self.maintenance_pen_progress = (self.maintenance_pen_progress
                                         + _t9.T9_PEN_SPEED * 0.016) % 1.0
        q = int(self.maintenance_pen_progress * _PEN_PHASES) % _PEN_PHASES
        comp = self._comps.get(q) or self._build_comp(q)
        jx = random.randint(-1, 1) if random.random() < _t9.T9_JITTER_CHANCE else 0
        screen.blit(comp, (jx, 0))
        pygame.draw.polygon(screen, _tc((50, 32, 0)), self._sel_polygon(self.current_sector))
        self._draw_sector_labels_screen(screen)
        self._draw_center_text(screen)
        if self.predictions and self.predict_mode:
            self._draw_predictions(screen)

    def draw(self):
        if self.fast():
            self._draw_fast()
        else:
            if self._bg is not None:
                self.t.screen.blit(self._bg, (0, 0))
            super().draw()
