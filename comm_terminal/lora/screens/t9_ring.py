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
  * MIC sector after WORD (speech-to-text, Jase 2026-12-07): only on the
    LoRa message ring and the Teletype draft ring (set_mic(True)); hidden
    on the other uses (Wi-Fi password, renames). Press MIC = LISTENING
    (sector blinks), press again = stop (auto-stop 10 s), Back = cancel;
    then DECODING and the words go in at the end of the text, following
    the caps state. The recognizer runs in its own process
    (common/speech.py + speech_helper.py).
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
_CACHE_VERSION = 2      # bump when the ring's look changes (2: MIC sector layout)
FAST_FPS = 45           # frame rate programs use while the ring is open


def ring_sectors(send_label='SEND', mic=False):
    out = []
    for s in SECTORS:
        s = dict(s)
        if s['type'] == 'send':
            s['label'] = send_label
        out.append(s)
        if s['label'] == 'SPC':
            out.append({"label": "WORD", "sublabel": "", "chars": [], "type": "word"})
            if mic:     # speech-to-text, between WORD and CNCL (16 sectors)
                out.append({"label": "MIC", "sublabel": "", "chars": [], "type": "mic"})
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


# frames shared by every ring in this run: (theme, mic) -> (plot, base)
_shared_frames = {}
_converted = {}     # (theme, mic) -> (source frames, display-format frames)


def preload_frames(screen, mic=False):
    """Load (or, the first time per theme, render and save) the ring frames
    (mic=True: the 16-sector layout with MIC). Call from a background
    thread when a program starts."""
    key = (_theme_name(), bool(mic))
    if key in _shared_frames:
        return _shared_frames[key]
    frames = T9Ring.load_frames(mic)
    if frames is None:
        ring = T9Ring(_Dummy(screen))
        ring.set_mic(mic)
        frames = ring.prerender()
        T9Ring.save_frames(frames, mic)
    _shared_frames[key] = frames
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
        self._mic_on = any(s['type'] == 'mic' for s in self.sectors)
        self._index_sectors()
        self.dictation = None         # speech-to-text (common/speech.Dictation)
        self.speech_hooks = (None, None)   # (before, after) around recording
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

    def _index_sectors(self):
        self._del_idx = next(i for i, s in enumerate(self.sectors) if s['type'] == 'delete')
        self._word_idx_sector = next(i for i, s in enumerate(self.sectors) if s['type'] == 'word')
        self._mic_idx = next((i for i, s in enumerate(self.sectors) if s['type'] == 'mic'), None)

    def set_mic(self, on):
        """Show / hide the MIC sector (LoRa message + Teletype draft only)."""
        on = bool(on)
        if on == self._mic_on:
            return
        self.cancel_speech()
        self._mic_on = on
        send = next((s['label'] for s in self.sectors if s['type'] == 'send'), 'SEND')
        self.sectors = ring_sectors(send, mic=on)
        self.num_sectors = len(self.sectors)
        self.sector_span = 360.0 / self.num_sectors
        self.start_angle = 90.0 + self.sector_span / 2
        self._build_sector_geometry()
        self._build_pen_path()
        self._index_sectors()
        self.current_sector = 0
        self._sel_cache = {}
        self._comps = {}
        self.__dict__.pop('_ring_cache', None)
        self._plot_frames = self._base_frames = self._frames_src = None
        self.use_frames()

    # ─── ready-made frames ──────────────────────────────────────────────────
    @staticmethod
    def _cache_path(mic=False):
        return os.path.join(_CACHE_DIR, f"v{_CACHE_VERSION}_{_theme_name()}"
                            + ("_mic" if mic else ""))

    @classmethod
    def load_frames(cls, mic=False):
        d = cls._cache_path(mic)
        try:
            plot = [pygame.image.load(os.path.join(d, f"plot_{k:02d}.png"))
                    for k in range(_PLOT_STEPS)]
            base = [pygame.image.load(os.path.join(d, f"base_{q}.png"))
                    for q in range(_PEN_PHASES)]
            return plot, base
        except Exception:
            return None

    @classmethod
    def save_frames(cls, frames, mic=False):
        d = cls._cache_path(mic)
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
        """Use ready-made frames (those preloaded this run for this ring's
        layout; frames passed in for the other layout are ignored)."""
        key = (_theme_name(), self._mic_on)
        mine = _shared_frames.get(key)
        if frames is None or mine is not None or not self._frames_fit(frames):
            frames = mine
        if frames and frames is not self._frames_src:
            self._frames_src = frames
            conv = _converted.get(key)
            if conv is None or conv[0] is not frames:
                plot, base = frames
                try:   # display-format copies blit faster (main thread only)
                    plot = [f.convert_alpha() for f in plot]
                    base = [f.convert_alpha() for f in base]
                except pygame.error:
                    pass
                # ONE converted copy per layout, shared by every ring; the
                # loaded originals are let go (memory, 2026-12-07)
                conv_frames = (plot, base)
                conv = (conv_frames, conv_frames)
                _converted[key] = conv
                if key in _shared_frames:
                    _shared_frames[key] = conv_frames
                self._frames_src = conv_frames
            self._plot_frames, self._base_frames = conv[1]
            self._comps = {}

    def _frames_fit(self, frames):
        """Frames passed in belong to this layout (not the other one)?"""
        return not any(frames is f for k, f in _shared_frames.items()
                       if k[1] != self._mic_on)

    # ─── open / background ──────────────────────────────────────────────────
    def enter(self, text=''):
        super().enter()
        self.composed_text = text or ''
        self._word = None
        self._phr_open = False
        self._creating = None
        self.cancel_speech()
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
        if self._speech_busy():
            return
        self._tap_sector(self._del_idx)

    def type_char(self, ch):
        """Add a character straight to the text (rotary dial digits,
        Jase 2026-11-30)."""
        if self._speech_busy():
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

    # ─── MIC: speech-to-text ────────────────────────────────────────────────
    def _speech(self):
        if self.dictation is None:
            from atlas_mini.common.speech import Dictation
            self.dictation = Dictation()
        return self.dictation

    def _speech_busy(self):
        d = self.dictation
        return d is not None and d.busy()

    def has_mic(self):
        return self._mic_idx is not None

    def start_listening(self):
        """TALK: open the ring with this, it starts listening at once."""
        if self._mic_idx is None:
            return
        self.current_sector = self._mic_idx
        self._mic_press()

    def cancel_speech(self):
        """Stop any recording / drop a pending result (ring closing)."""
        if self.dictation is not None:
            self.dictation.cancel()

    def _mic_press(self):
        try:
            d = self._speech()
        except Exception as e:
            print(f"[T9] speech unavailable: {e}")
            return
        if d.state == 'listening':
            d.stop()
        elif not d.busy():
            before, after = self.speech_hooks
            d.start(before, after)

    def _poll_speech(self):
        d = self.dictation
        if d is None:
            return
        text = d.poll()
        if text:
            self._insert_speech(text)

    def _insert_speech(self, text):
        self._finish_word()
        self._commit_pending()
        if self.caps_state == CAPS_LOCK:
            text = text.upper()
        elif self.caps_state == CAPS_SHIFT:
            text = text[:1].upper() + text[1:]
            self.caps_state = CAPS_OFF
        if self.composed_text and not self.composed_text.endswith(' '):
            text = ' ' + text
        self.composed_text += text + ' '
        self.predictions = []

    def _draw_speech_layer(self, screen):
        d = self.dictation
        lab = d.label() if d is not None else None
        if lab is None:
            return
        big, small = lab
        cfg = _t9.config
        blink = int(self.pulse_time * 4) % 2 == 0
        listening = d.state == 'listening'
        col = cfg.COLOR_HIGHLIGHT if (blink or not listening) else cfg.COLOR_DIM
        t1 = self.font_sector_letter.render(big, True, col)
        t2 = self.font_hint.render(small, True, cfg.COLOR_TEXT) if small else None
        w = max(170, t1.get_width() + 30, (t2.get_width() + 30) if t2 else 0)
        h = 64 if (t2 or listening) else 46
        box = pygame.Rect(self.cx - w // 2, self.cy - h // 2, w, h)
        pygame.draw.rect(screen, (0, 0, 0), box)
        pygame.draw.rect(screen, cfg.COLOR_FAINT, box, 1)
        screen.blit(t1, t1.get_rect(center=(self.cx, box.y + 22)))
        if t2 is not None:
            screen.blit(t2, t2.get_rect(center=(self.cx, box.y + 44)))
        if listening:       # input level
            bw = int((w - 30) * max(0.0, min(1.0, d.level)))
            pygame.draw.rect(screen, cfg.COLOR_FAINT, (box.x + 15, box.bottom - 9, w - 30, 3), 1)
            if bw > 0:
                pygame.draw.rect(screen, cfg.COLOR_BRIGHT, (box.x + 15, box.bottom - 9, bw, 3))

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
        if s_type == "mic":
            self._finish_word()
            self._commit_pending()
            self._mic_press()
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
        self._poll_speech()
        w = self._word
        if w is not None and time.time() - w['t'] > self.auto_commit_time:
            self._finish_word()
        super()._check_auto_commit()

    def handle_key(self, event):
        if self._speech_busy():
            # listening / decoding: press = stop listening, Back = cancel,
            # the knob does nothing meanwhile
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    self.dictation.cancel()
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
        if self._speech_busy():
            if self.dictation.state == 'listening':
                self.dictation.stop()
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

    def _draw_action_label(self, screen, idx, tx, ty, text_color, is_sel):
        if self._label_word and idx == self._mic_idx:
            d = self.dictation
            col = text_color
            if d is not None and d.state == 'listening':
                blink = int(self.pulse_time * 4) % 2 == 0
                col = _t9.config.COLOR_HIGHLIGHT if blink else _t9.config.COLOR_DIM
            lbl = self.font_sector_action.render("MIC", True, col)
            screen.blit(lbl, lbl.get_rect(center=(tx, ty)))
            return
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
        m = self._mic_idx
        mic_saved = self.sectors[m] if m is not None else None
        if m is not None:
            self.sectors[m] = dict(mic_saved, type='send')
        send_i = next(k for k, s in enumerate(self.sectors) if s['type'] == 'send' and k not in (i, m))
        send_saved = self.sectors[send_i]
        if self._creating is not None:          # new phrase: SEND saves it
            self.sectors[send_i] = dict(send_saved, label='SAVE')
        self._label_word = True
        try:
            super()._draw_sector_labels_screen(screen)
        finally:
            self.sectors[i] = saved
            if m is not None:
                self.sectors[m] = mic_saved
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
        d = self.dictation
        if (d is not None and d.state == 'listening' and self._mic_idx is not None
                and int(self.pulse_time * 4) % 2 == 0):
            pygame.draw.polygon(screen, _tc((110, 70, 0)), self._sel_polygon(self._mic_idx))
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
        self._draw_speech_layer(screen)

    def draw(self):
        if self.fast():
            self._draw_fast()
        else:
            if self._bg is not None:
                self.t.screen.blit(self._bg, (0, 0))
            super().draw()
            self._draw_phrase_layer(self.t.screen)
