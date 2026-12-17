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
from . import word_bank, phrases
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
_CACHE_VERSION = 4      # bump when the ring's look changes (3: back to 15 keys
                        # after the speech-to-text MIC key was removed, 2026-12-07;
                        # 4: EMOJI key, 16 keys, 2026-12-17)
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
            # GLYPH key (Jase, 2026-12-17): SYMBOL / EMOTE pickers
            out.append({"label": "GLYPH", "sublabel": "", "chars": [], "type": "emoji"})
    return out


try:
    from atlas_mini.common import glyphs as _glyphs
except Exception:
    _glyphs = None
_EMO_COLS, _EMO_ROWS = 6, 4
# GLYPH > SYMBOL: what key 1 has, what moved off it, and the common symbols
# the ring never had (Jase, 2026-12-17)
SYMBOLS = list(".,!?@()") + list("-':;<>") + list('"#$%&*+/=_\\|~^[]{}`') + list('°£€¢©')
_SYM_COLS, _SYM_ROWS = 8, 5
_GMENU = ['SYMBOL', 'EMOTE']
_EMO_DIAL_S = 1.5       # two dialled digits within this = a TOP 60 number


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
_converted = {}     # theme -> (source frames, display-format frames)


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
        # PHRASE list (WORD at the start of a word, Jase 2026-12-07)
        self._phr_open = False        # list showing
        self._phr_delete = False      # list is picking one to delete
        self._phr_items = []
        self._phr_idx = 0
        self._creating = None         # text saved while a new phrase is typed
        # EMOJI picker: TOP 60 first, then every glyph by group
        self._emo_open = False        # a picker is open (self._pick = 'emote' / 'symbol')
        self._pick = 'emote'
        self._emo_idx = 0
        self._emo_digits = ''
        self._emo_t = 0.0
        self._gmenu = None            # GLYPH menu open: index of SYMBOL / EMOTE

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
        theme = _theme_name()
        mine = _shared_frames.get(theme)
        if frames is None or mine is not None:
            frames = mine
        if frames and frames is not self._frames_src:
            self._frames_src = frames
            conv = _converted.get(theme)
            if conv is None or conv[0] is not frames:
                plot, base = frames
                try:   # display-format copies blit faster (main thread only)
                    plot = [f.convert_alpha() for f in plot]
                    base = [f.convert_alpha() for f in base]
                except pygame.error:
                    pass
                # ONE display copy shared by every ring (each ring used to
                # keep its own ~22 MB copy); the loaded originals are let go
                # (memory, 2026-12-07)
                conv_frames = (plot, base)
                conv = (conv_frames, conv_frames)
                _converted[theme] = conv
                if theme in _shared_frames:
                    _shared_frames[theme] = conv_frames
                self._frames_src = conv_frames
            self._plot_frames, self._base_frames = conv[1]
            self._comps = {}

    # ─── open / background ──────────────────────────────────────────────────
    def enter(self, text=''):
        super().enter()
        self.composed_text = text or ''
        self._word = None
        self._phr_open = False
        self._emo_open = False
        self._gmenu = None
        self._creating = None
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

    # ─── GLYPH key: SYMBOL / EMOTE pickers (Jase, 2026-12-17) ───────────────
    # Each press in a picker inserts one and the picker stays open; Back
    # closes it. Symbols a program can't send (symbol_ok) are greyed out and
    # skipped (Teletype: teletype/t9_draft.py).
    def symbol_ok(self, ch):
        return True

    def _emo_items(self):
        if self._pick == 'symbol':
            return list(SYMBOLS)
        if _glyphs is None:
            return []
        return list(_glyphs.TOP60) + list(_glyphs.order())

    def _open_glyph_menu(self):
        self._gmenu = 0

    def _open_picker(self, kind):
        self._gmenu = None
        self._pick = kind
        if not self._emo_items():
            return
        self._emo_open = True
        self._emo_idx = 0
        self._emo_digits = ''
        if kind == 'symbol':
            self._emo_move(0)

    def _open_emoji(self):
        self._open_picker('emote')

    def _emo_move(self, step):
        items = self._emo_items()
        n = len(items)
        if not n:
            return
        i = (self._emo_idx + step) % n
        if self._pick == 'symbol':
            for _ in range(n):
                if self.symbol_ok(items[i]):
                    break
                i = (i + (step or 1)) % n
        self._emo_idx = i

    def _emo_insert(self, code):
        self._finish_word()
        self._commit_pending()
        if self._pick == 'symbol':
            if not self.symbol_ok(code):
                return
            self.composed_text += code
        else:
            self.composed_text += ':' + code + ':'
        self.predictions = []

    def _emo_section(self, i):
        if self._pick == 'symbol':
            return 'SYMBOL'
        if i < len(_glyphs.TOP60):
            return 'EMOTE  TOP 60'
        name = ''
        k = i - len(_glyphs.TOP60)
        for n, start in _glyphs.groups():
            if k >= start:
                name = n
        return 'EMOTE  ' + (name or 'ALL')

    def _glyph_key_point(self):
        i = next(k for k, s in enumerate(self.sectors) if s['type'] == 'emoji')
        step = 2 * math.pi / self.num_sectors
        mid = -math.pi / 2 - step / 2 + (i + 0.5) * step
        return mid

    def _draw_glyph_menu(self, screen):
        """Two boxes just inside the ring by the GLYPH key: SYMBOL, EMOTE."""
        cfg = _t9.config
        mid = self._glyph_key_point()
        r = _t9.T9_INNER_RADIUS - 62
        cx = self.cx + int(r * math.cos(mid))
        cy = self.cy + int(r * math.sin(mid))
        bw, bh = 104, 34
        for k, label in enumerate(_GMENU):
            box = pygame.Rect(cx - bw // 2, cy - bh + k * (bh + 6) - 3, bw, bh)
            pygame.draw.rect(screen, (0, 0, 0), box)
            sel = k == self._gmenu
            if sel:
                p = 0.85 + 0.15 * math.sin(self.pulse_time * 8)
                col = tuple(int(v * p) for v in cfg.COLOR_HIGHLIGHT)
                pygame.draw.rect(screen, _tc((50, 32, 0)), box.inflate(-2, -2))
            else:
                col = cfg.COLOR_DIM
            pygame.draw.rect(screen, col, box, 1)
            t = self.font_hint.render(label, True, col)
            if label == 'EMOTE' and _glyphs is not None:
                g = _glyphs.glyph_surface(_glyphs.glyph_for('1F642'), 1, col)
                screen.blit(g, (box.x + 10, box.centery - 8))
                screen.blit(t, t.get_rect(midleft=(box.x + 32, box.centery)))
            else:
                screen.blit(t, t.get_rect(center=box.center))

    def _draw_emoji(self, screen):
        items = self._emo_items()
        cfg = _t9.config
        sym = self._pick == 'symbol'
        cols, rows_n = (_SYM_COLS, _SYM_ROWS) if sym else (_EMO_COLS, _EMO_ROWS)
        cell = 30 if sym else 38
        w, h = cols * cell + 24, rows_n * cell + 64
        box = pygame.Rect(self.cx - w // 2, self.cy - h // 2, w, h)
        bg = pygame.Surface(box.size, pygame.SRCALPHA)
        bg.fill((0, 0, 0, 235))
        screen.blit(bg, box.topleft)
        pygame.draw.rect(screen, cfg.COLOR_FAINT, box, 1)
        i = self._emo_idx
        page = cols * rows_n
        first = (i // page) * page
        t = self.font_hint.render(f"{self._emo_section(i)}   {i + 1}/{len(items)}", True, cfg.COLOR_BRIGHT)
        screen.blit(t, t.get_rect(center=(self.cx, box.y + 14)))
        gx0 = box.x + 12
        gy0 = box.y + 28
        for k in range(page):
            j = first + k
            if j >= len(items):
                break
            r, c = divmod(k, cols)
            x, y = gx0 + c * cell, gy0 + r * cell
            sel = j == i
            ok = not sym or self.symbol_ok(items[j])
            if sel:
                p = 0.85 + 0.15 * math.sin(self.pulse_time * 8)
                col = tuple(int(v * p) for v in cfg.COLOR_HIGHLIGHT)
                pygame.draw.rect(screen, col, (x, y, cell - 2, cell - 2), 1)
            else:
                col = cfg.COLOR_TEXT if ok else cfg.COLOR_FAINT   # greyed: can't be sent here
            if sym:
                ch = self.font_sector_letter.render(items[j], True, col)
                screen.blit(ch, ch.get_rect(center=(x + (cell - 2) // 2, y + (cell - 2) // 2)))
                continue
            g = _glyphs.glyph_for(items[j])
            if g:
                screen.blit(_glyphs.glyph_surface(g, 2, col), (x + 2, y + 2))
        if sym:
            nm = "GREY = CAN'T BE SENT HERE" if not all(self.symbol_ok(c) for c in items) else ''
        else:
            nm = _glyphs.name(items[i])
            if i < len(_glyphs.TOP60):
                nm = f"{i + 1:02d} {nm}"
        if len(nm) > 26:
            nm = nm[:25] + '.'
        if nm:
            s2 = self.font_hint.render(nm, True, cfg.COLOR_DIM)
            screen.blit(s2, s2.get_rect(center=(self.cx, box.bottom - 16)))
        if self._emo_digits:
            s3 = self.font_hint.render(self._emo_digits + '_', True, cfg.COLOR_HIGHLIGHT)
            screen.blit(s3, (box.right - 30, box.y + 6))

    def delete(self):
        self._tap_sector(self._del_idx)

    def type_char(self, ch):
        """Add a character straight to the text (rotary dial digits,
        Jase 2026-11-30). With the EMOJI picker open two dialled digits pick
        a TOP 60 glyph (07 = kiss)."""
        if self._emo_open and self._pick == 'emote' and ch.isdigit():
            now = time.time()
            if now - self._emo_t > _EMO_DIAL_S:
                self._emo_digits = ''
            self._emo_t = now
            self._emo_digits += ch
            if len(self._emo_digits) >= 2:
                n = int(self._emo_digits)
                self._emo_digits = ''
                if 1 <= n <= len(_glyphs.TOP60):
                    self._emo_insert(_glyphs.TOP60[n - 1])
            return
        self._finish_word()
        self._commit_pending()
        self.composed_text += ch

    def _send_composed(self):
        self._finish_word()
        if self._creating is not None:          # SAVE a new phrase
            self._save_new_phrase()
            return
        self.learn_sent()
        super()._send_composed()

    def learn_sent(self):
        """Count the words of the message being sent (smarter WORD)."""
        try:
            word_bank.learn(self.composed_text, 2)
        except Exception:
            pass

    def _cancel(self):
        self._word = None
        if self._creating is not None:          # CNCL a new phrase
            self.composed_text, self._creating = self._creating, None
            self.pending_char = ''
            return
        super()._cancel()

    # ─── PHRASE list ────────────────────────────────────────────────────────
    def _at_word_start(self):
        return (self._word is None and not self.pending_char and
                (not self.composed_text or self.composed_text.endswith(' ')))

    def _open_phrases(self, delete=False):
        self._phr_items = phrases.load()
        self._phr_delete = delete
        if delete and not self._phr_items:
            delete = self._phr_delete = False
        self._phr_open = True
        self._phr_idx = 0

    def _phr_rows(self):
        if self._phr_delete:
            return list(self._phr_items)
        return list(self._phr_items) + ['+ CREATE', '- DELETE']

    def _phr_press(self):
        rows = self._phr_rows()
        i = self._phr_idx
        if self._phr_delete:
            phrases.remove(i)
            self._open_phrases(delete=True)   # stay to delete more; Back = done
            self._phr_idx = min(i, max(0, len(self._phr_items) - 1))
            if not self._phr_items:
                self._open_phrases()
            return
        n = len(self._phr_items)
        if i < n:                              # insert the phrase
            self._phr_open = False
            self.composed_text += rows[i]
            self.predictions = []
        elif i == n:                           # + CREATE
            self._phr_open = False
            self._creating = self.composed_text
            self.composed_text = ''
            self.pending_char = ''
        else:                                  # - DELETE
            self._open_phrases(delete=True)

    def _save_new_phrase(self):
        self._commit_pending()
        text = self.composed_text.strip()
        if text:
            phrases.add(text.upper() if self._is_uppercase() else text)
        self.composed_text, self._creating = self._creating, None
        self._open_phrases()                   # show it in the list
        self._phr_idx = max(0, len(self._phr_items) - 1)

    def _draw_phrases(self, screen):
        rows = self._phr_rows()
        visible = 6
        row_h = 22
        top = max(0, min(self._phr_idx - visible // 2, len(rows) - visible))
        shown = rows[top:top + visible]
        title = "DELETE WHICH?" if self._phr_delete else "PHRASES"
        h = 30 + row_h * len(shown) + 6
        w = 230
        box = pygame.Rect(self.cx - w // 2, self.cy - h // 2, w, h)
        bg = pygame.Surface(box.size, pygame.SRCALPHA)
        bg.fill((0, 0, 0, 230))
        screen.blit(bg, box.topleft)
        pygame.draw.rect(screen, _t9.config.COLOR_FAINT, box, 1)
        t = self.font_hint.render(title, True, _t9.config.COLOR_BRIGHT)
        screen.blit(t, t.get_rect(center=(self.cx, box.y + 14)))
        for k, label in enumerate(shown):
            i = top + k
            y = box.y + 30 + k * row_h + row_h // 2
            if i == self._phr_idx:
                p = 0.85 + 0.15 * math.sin(self.pulse_time * 8)
                col = tuple(int(c * p) for c in _t9.config.COLOR_HIGHLIGHT)
                text = "> " + label
            else:
                col = (_t9.config.COLOR_TEXT if label[:2] in ('+ ', '- ')
                       else _t9.config.COLOR_DIM)
                text = "  " + label
            if len(text) > 24:
                text = text[:23] + '.'
            s = self.font_predict.render(text, True, col)
            screen.blit(s, s.get_rect(center=(self.cx, y)))

    def _draw_creating_hint(self, screen):
        s = self.font_hint.render("NEW PHRASE - SAVE / CNCL", True, _t9.config.COLOR_BRIGHT)
        screen.blit(s, s.get_rect(center=(self.cx, self.cy - _t9.T9_INNER_RADIUS + 22)))

    # ─── WORD sector + caps ─────────────────────────────────────────────────
    def _update_predictions(self):
        # word bank: your own words (most used first), then everyday words,
        # radio words and place names in usage order (word_bank.py)
        text = self.composed_text
        if self.pending_char:
            text += self._apply_case(self.pending_char)
        current = text.split(' ')[-1] if text and not text.endswith(' ') else ''
        self.predict_prefix = current.lower()
        self.predictions = word_bank.predict(current) if current else []
        self.predict_index = 0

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
        if s_type == "emoji":                   # GLYPH: SYMBOL / EMOTE
            self._finish_word()
            self._commit_pending()
            self._open_glyph_menu()
            return
        if (s_type == "delete" and _glyphs is not None and not self.pending_char
                and self._word is None):
            n = _glyphs.last_token_len(self.composed_text)
            if n:                               # DEL takes a whole emoji
                self.composed_text = self.composed_text[:-n]
                self._update_predictions()
                return
        if s_type == "word":
            if self._at_word_start():
                self._open_phrases()           # PHRASE
            else:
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
        if self._gmenu is not None or self._emo_open:
            if event.type == pygame.KEYDOWN:
                if event.key in (pygame.K_UP, pygame.K_DOWN):
                    step = -1 if event.key == pygame.K_UP else 1
                    if self._gmenu is not None:
                        self._gmenu = (self._gmenu + step) % len(_GMENU)
                    else:
                        self._emo_move(step)
                elif event.key == pygame.K_ESCAPE:
                    self._gmenu = None                # Back closes the picker / menu
                    self._emo_open = False
                elif event.key == pygame.K_BACKSPACE and self._emo_open:
                    self.delete()                     # (keyboard) take the last one back
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    self._enter_is_down = True    # act on release, like sectors
                    self._long_press_fired = False
                    self._enter_down_time = time.time()
            elif event.type == pygame.KEYUP and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                return self.handle_keyup(event)
            return None
        if self._phr_open:
            if event.type == pygame.KEYDOWN:
                rows = self._phr_rows()
                if event.key == pygame.K_UP and rows:
                    self._phr_idx = (self._phr_idx - 1) % len(rows)
                elif event.key == pygame.K_DOWN and rows:
                    self._phr_idx = (self._phr_idx + 1) % len(rows)
                elif event.key == pygame.K_ESCAPE:
                    if self._phr_delete:
                        self._open_phrases()
                    else:
                        self._phr_open = False
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    self._enter_is_down = True    # act on release, like sectors
                    self._long_press_fired = False
                    self._enter_down_time = time.time()
            elif event.type == pygame.KEYUP and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                return self.handle_keyup(event)
            return None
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

    def _handle_short_press(self):
        if self._gmenu is not None:            # GLYPH menu: open SYMBOL / EMOTE
            self._open_picker('symbol' if self._gmenu == 0 else 'emote')
            return None
        if self._emo_open:                     # press in a picker: insert, stay open
            items = self._emo_items()
            if items:
                self._emo_insert(items[self._emo_idx % len(items)])
            return None
        if self._phr_open:                     # press in the PHRASE list
            self._phr_press()
            return None
        return super()._handle_short_press()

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

    def _draw_letter_label(self, screen, idx, tx, ty, text_color):
        if self.sectors[idx]['type'] == 'emoji' and _glyphs is not None:
            rows = _glyphs.glyph_for('1F642')
            if rows:
                g = _glyphs.glyph_surface(rows, 1, text_color)
                screen.blit(g, g.get_rect(center=(tx, ty - 7)))
            lbl = self.font_hint.render("GLYPH", True, text_color)
            screen.blit(lbl, lbl.get_rect(center=(tx, ty + 10)))
            return
        return super()._draw_letter_label(screen, idx, tx, ty, text_color)

    def _draw_action_label(self, screen, idx, tx, ty, text_color, is_sel):
        if not (self._label_word and idx == self._word_idx_sector):
            return super()._draw_action_label(screen, idx, tx, ty, text_color, is_sel)
        if self._at_word_start():
            lbl = self.font_sector_action.render("PHRASE", True, text_color)
            screen.blit(lbl, lbl.get_rect(center=(tx, ty)))
            return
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
        send_i = next(k for k, s in enumerate(self.sectors) if s['type'] == 'send' and k != i)
        send_saved = self.sectors[send_i]
        if self._creating is not None:          # new phrase: SEND saves it
            self.sectors[send_i] = dict(send_saved, label='SAVE')
        self._label_word = True
        try:
            super()._draw_sector_labels_screen(screen)
        finally:
            self.sectors[i] = saved
            self.sectors[send_i] = send_saved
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
        self._draw_phrase_layer(screen)

    def _draw_phrase_layer(self, screen):
        if self._creating is not None:
            self._draw_creating_hint(screen)
        if self._phr_open:
            self._draw_phrases(screen)
        if self._emo_open:
            self._draw_emoji(screen)
        if self._gmenu is not None:
            self._draw_glyph_menu(screen)

    def draw(self):
        # 90-degree knob (Jase 2026-12-08): the knob's angle picks the key,
        # one end = '1', the other = DEL. Lists inside the ring (phrases,
        # word choices) keep one click = one step.
        if (not getattr(self, '_phr_open', False) and not getattr(self, 'predict_mode', False)
                and not getattr(self, '_emo_open', False) and getattr(self, '_gmenu', None) is None):
            try:
                from atlas_mini.common import knob_abs
                knob_abs.claim(self.num_sectors, lambda: self.current_sector, 't9', wrap=True,
                               set_index=lambda i: setattr(self, 'current_sector', i))
                # (reverse=True was tried 2026-12-08: Jase said wrong way)
            except Exception:
                pass
        if self.fast():
            self._draw_fast()
        else:
            if self._bg is not None:
                self.t.screen.blit(self._bg, (0, 0))
            super().draw()
            self._draw_phrase_layer(self.t.screen)
