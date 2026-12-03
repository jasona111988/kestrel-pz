"""
LOCK SCREEN (Jase, 2026-11-30).

Settings: LOCK SCREEN on/off, LOCK CODE (4 digits), LOCK AFTER (no input
for this long -> back to the title screen). Separate from SCREEN SLEEP: the
sleep timer still turns the display off on its own schedule, and a key that
only wakes the screen does not count as activity here.

The title screen (intro logo animation) then asks for the code: once the
logo has finished building, Select or dialling makes four boxes glitch in
over the animation. Each digit counts up in its box as the rotary dial
pulses (keyboard digits count up quickly on their own); the 4th digit opens
the main menu, a wrong code shakes, glitches and clears.

Programs call lock_screen.activity() each frame while busy (SSTV / Teletype
receiving or sending) so the timer is paused, and leave to the menu when
lock_screen.due().
"""
import random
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

# 'manual' = never on a timer, only the knob long-press locks (Jase, 2026-12-01)
LOCK_AFTER = {'manual': None, '1 min': 60, '2 min': 120, '5 min': 300, '10 min': 600, '30 min': 1800}
LOCK_AFTER_OPTIONS = list(LOCK_AFTER)
DEFAULT_CODE = '0000'

_buzz_proc = [None]


def _buzzer():
    """Jase's buzzer (boot/sounds/buzzer.wav, from atlas_mini/buzzer.mp3):
    wrong code, a code left unfinished or cut short with Select, or Select
    on the locked screen. In the background, never blocks; skipped while the
    last buzz is still sounding (one sound at a time on the card)."""
    p = _buzz_proc[0]
    if p is not None and p.poll() is None:
        return

    def run():
        try:
            from . import bootsound
            _buzz_proc[0] = bootsound.play('buzzer', retry_s=0.0)
        except Exception as e:
            print(f"[lock] buzzer: {e}", flush=True)
    import threading
    threading.Thread(target=run, daemon=True).start()


_settings = {}
_last = time.monotonic()
_installed = False
_real_get = None

_ACTIVITY_TYPES = {pygame.KEYDOWN, pygame.KEYUP, pygame.MOUSEBUTTONDOWN,
                   pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL, DIAL_PULSE}
for _n in ('FINGERDOWN', 'FINGERUP'):
    if hasattr(pygame, _n):
        _ACTIVITY_TYPES.add(getattr(pygame, _n))


# ─── settings / timer ────────────────────────────────────────────────────

def apply_settings(settings):
    global _settings
    _settings = dict(settings or {})


def enabled():
    return str(_settings.get('lock_screen', 'off')).lower() == 'on'


def code():
    c = str(_settings.get('lock_code', DEFAULT_CODE))
    return c if len(c) == 4 and c.isdigit() else DEFAULT_CODE


def timeout_s():
    return LOCK_AFTER.get(str(_settings.get('lock_after', '5 min')), 300)


def activity():
    """Input happened (or a program is busy receiving/sending)."""
    global _last
    _last = time.monotonic()


_force = False


def request_lock():
    """Lock now (knob button held KNOB_HOLD_LOCK_S, or `echo lock` remote)."""
    global _force
    if enabled():
        _force = True
        print("[lock] lock requested", flush=True)


def forced():
    return _force and enabled()


def unlocked():
    global _force
    _force = False
    activity()


def due():
    if not enabled():
        return False
    t = timeout_s()
    return _force or (t is not None and time.monotonic() - _last > t)


def _get(*args, **kwargs):
    events = _real_get(*args, **kwargs)
    for e in events:
        if e.type in _ACTIVITY_TYPES:
            activity()
            break
    return events


def install(settings=None):
    """Watch input for the inactivity timer. Call after screen_power.install
    so a key that only wakes the screen is not counted."""
    global _installed, _real_get
    apply_settings(settings)
    try:
        _cfg.settings_listeners.append(apply_settings)
    except Exception:
        pass
    if _installed:
        return
    _real_get = pygame.event.get
    pygame.event.get = _get
    _installed = True
    activity()


# ─── the four code boxes ─────────────────────────────────────────────────

class LockPad:
    """Four digit boxes drawn over whatever is on screen.
    mode 'check': compares with the saved code, update() returns 'unlocked'.
    mode 'set'  : any 4 digits, update() returns 'done' (self.entered)."""

    N = 4
    BOX_W, BOX_H, GAP = 52, 68, 12      # was 62 x 80 (Jase: a little smaller)
    APPEAR_S = 0.45          # glitch-in time per box
    APPEAR_STAGGER = 0.03
    BOX_PLOT_S = 0.18        # pen draws each box this fast (was 0.5, too slow - Jase)
    COUNT_STEP_S = 0.07      # keyboard digits count up this fast
    WRONG_S = 0.8
    FLASH_S = 0.35           # Select: whole picture glitches this long
    BOX_JITTER = 0.025       # boxes: curved-menu pen look, a bit more jitter than
    BOX_INSTABILITY = 0.28   # the menus (0.01 / 0.2), Jase 2026-11-30
    OK_S = 0.45
    IDLE_HIDE_S = 5.0        # unfinished code: clear + back to the plain animation (Jase)
    VANISH_S = 0.55          # ...the boxes and numbers distort and vanish

    def __init__(self, mode='check', y=None):
        self.mode = mode
        self.y = y
        # numbers look like the main menu items (outline, fill, pulse, render-in)
        self.font = MenuText(50, fill_alpha=FILL_ALPHA, outline=OUTLINE_RGB)
        self.shown = False
        self.show_t = 0.0
        self.entered = ''
        self.flash_t = 0.0
        self._reset()

    def _reset(self):
        self.digits = []
        self.live = None          # dial pulses counted so far for the next box
        self.anim = None          # (digit, start) keyboard digit counting up
        self.wrong_t = None
        self.ok_t = None
        self.vanish_t = None      # timed out: distorting away
        self.last_input = time.time()
        self._box_cache = {}
        self.plots = []              # one PlotterBox per box (curved-menu pen)
        self.shown_text = []

    def show(self):
        if not self.shown:
            self.shown = True
            self.show_t = time.time()
            self._reset()

    def hide(self):
        self.shown = False
        self._reset()

    # ─── input ──────────────────────────────────────────────────────────
    def handle_event(self, ev):
        """Returns True if the event was used."""
        if self.ok_t is not None:
            return True
        if self.vanish_t is not None:
            if ev.type == DIAL_PULSE or event_digit(ev) is not None:
                self.hide()               # dialling again: start a fresh code
            elif ev.type == pygame.KEYDOWN and ev.key in (
                    pygame.K_ESCAPE, pygame.K_BACKSPACE,
                    pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                return True
        if ev.type == DIAL_PULSE:
            self.show()
            if self.wrong_t is not None:
                self._clear_wrong()
            self._settle_anim()
            self.live = ev.count
            self.last_input = time.time()
            return True
        d = event_digit(ev)
        if d is not None:
            self.show()
            if self.wrong_t is not None:
                self._clear_wrong()
            self.last_input = time.time()
            if self.live is not None:          # counted on the dial already
                self.live = None
                self._push(d)
            else:
                self._settle_anim()
                if len(self.digits) < self.N:
                    self.anim = (d, time.time())
            return True
        if ev.type != pygame.KEYDOWN:
            return False
        if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
            self.last_input = time.time()
            if self.mode == 'check' and self._code_in_progress():
                # Select part way through a code = time it out now: buzz,
                # boxes and numbers distort away (Jase, 2026-12-01)
                self._settle_anim()
                self.live = None
                self._start_vanish()
                return True
            # Select only glitches the picture; the boxes come with the
            # first digit (Jase, 2026-11-30). On the locked screen it also
            # buzzes (Jase, 2026-12-01).
            self.flash_t = time.time()
            if self.mode == 'check':
                _buzzer()
            return True
        if ev.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
            self.last_input = time.time()
            self._settle_anim()
            if self.digits and self.wrong_t is None:
                self.digits.pop()
            elif self.mode == 'check':
                self.hide()
            return True
        return False

    def _code_in_progress(self):
        return (self.shown and self.vanish_t is None and self.ok_t is None
                and (self.digits or self.anim is not None or self.live is not None))

    def _start_vanish(self):
        self.vanish_t = time.time()
        _buzzer()

    def _push(self, d):
        if len(self.digits) < self.N:
            self.digits.append(d)

    def _settle_anim(self):
        if self.anim is not None:
            self._push(self.anim[0])
            self.anim = None

    def _clear_wrong(self):
        self.wrong_t = None
        self.digits = []

    def update(self):
        """'unlocked' / 'done' once finished, 'cancel' (set mode, Esc on empty),
        else None."""
        now = time.time()
        if self.vanish_t is not None:
            if now - self.vanish_t > self.VANISH_S:
                self.hide()
            return None
        if self.ok_t is not None:
            if now - self.ok_t > self.OK_S:
                return 'unlocked' if self.mode == 'check' else 'done'
            return None
        if self.wrong_t is not None:
            if now - self.wrong_t > self.WRONG_S:
                self._clear_wrong()
            return None
        if self.anim is not None:
            d, t0 = self.anim
            n = 10 if d == 0 else d
            if now - t0 >= n * self.COUNT_STEP_S + 0.12:
                self._settle_anim()
        if self.live is not None and now - self.last_input > 1.5:
            self.live = None                  # pulses stopped without a digit
        if (len(self.digits) == self.N and self.anim is None and self.live is None):
            self.entered = ''.join(str(x) for x in self.digits)
            if self.mode == 'set' or self.entered == code():
                self.ok_t = now
            else:
                # wrong code: buzz + distort away like a timeout (Jase, 2026-12-01)
                print("[lock] wrong code", flush=True)
                self._start_vanish()
            return None
        if (self.mode == 'check' and self.shown
                and self.anim is None and self.live is None
                and now - self.last_input > self.IDLE_HIDE_S):
            self._start_vanish()
        return None

    # ─── drawing ────────────────────────────────────────────────────────
    def _current_text(self, i):
        if i < len(self.digits):
            return str(self.digits[i])
        if i == len(self.digits):
            if self.live is not None:
                return str(self.live % 10)
            if self.anim is not None:
                d, t0 = self.anim
                n = 10 if d == 0 else d
                step = min(n, int((time.time() - t0) / self.COUNT_STEP_S) + 1)
                return str(step % 10)
        return ''

    def _box_surface(self, color, fill_a):
        key = (tuple(color), fill_a)
        s = self._box_cache.get(key)
        if s is None:
            s = pygame.Surface((self.BOX_W, self.BOX_H), pygame.SRCALPHA)
            s.fill((*_tc((20, 12, 0)), fill_a))
            pygame.draw.rect(s, color, s.get_rect(), 2)
            self._box_cache[key] = s
        return s

    def draw_flash(self, screen):
        """Select pressed: the whole picture glitches for a moment."""
        k = 1.0 - (time.time() - self.flash_t) / self.FLASH_S
        if k <= 0:
            return
        sw, sh = screen.get_size()
        src = screen.copy()
        y = 0
        while y < sh:
            hh = random.randint(4, 22)
            if random.random() < 0.6 * k:
                off = random.randint(-int(30 * k) - 1, int(30 * k) + 1)
                screen.blit(src, (off, y), pygame.Rect(0, y, sw, hh))
            y += hh
        if random.random() < 0.7 * k:
            bar = pygame.Surface((sw, random.randint(2, 6)), pygame.SRCALPHA)
            bar.fill((*_tc((255, 200, 80)), int(120 * k)))
            screen.blit(bar, (0, random.randint(0, sh - 6)))

    def draw(self, screen):
        if self.flash_t:
            self.draw_flash(screen)
        if not self.shown:
            return
        now = time.time()
        sw, sh = screen.get_size()
        total = self.N * self.BOX_W + (self.N - 1) * self.GAP
        x0 = (sw - total) // 2
        cy = self.y if self.y is not None else sh // 2
        y0 = cy - self.BOX_H // 2
        base = _cfg.COLOR_TEXT           # numbers: main menu text colour
        if self.wrong_t is not None:
            self._draw_wrong(screen, x0, y0, base, now)
            return
        if self.vanish_t is not None:
            self._draw_vanish(screen, x0, y0, base, now)
            return
        if len(self.plots) != self.N:
            self.plots = [PlotterBox(self.BOX_JITTER, self.BOX_INSTABILITY, self.BOX_PLOT_S) for _ in range(self.N)]
            self.shown_text = [('', 0.0)] * self.N
        for i in range(self.N):
            if now - self.show_t < i * self.APPEAR_STAGGER:
                continue
            rect = pygame.Rect(x0 + i * (self.BOX_W + self.GAP), y0, self.BOX_W, self.BOX_H)
            # boxes in the curved menu's colours, drawn in by its pen
            col = _cfg.COLOR_FAINT
            if i == len(self.digits) and self.ok_t is None:
                k = 0.5 + 0.5 * abs(((now * 1.6) % 2) - 1)      # next box: gentle pulse
                col = tuple(min(255, int(v * (0.85 + 0.45 * k))) for v in _cfg.COLOR_FAINT)
            a = self.plots[i].draw(screen, rect, col, fill=_tc((20, 12, 0)), width=2)
            txt = self._current_text(i)
            old, t_chg = self.shown_text[i]
            if txt != old:
                self.shown_text[i] = (txt, now)      # each new count renders in again
                t_chg = now
            if txt and a > 0:
                self.font.draw(screen, txt, rect.centerx, rect.centery + 3, base,
                               line_index=i, t0=t_chg, center=True, alpha=a, now=now)

    def _draw_vanish(self, screen, x0, y0, base, now):
        """Code left unfinished: boxes and any numbers distort and vanish."""
        k = min(1.0, (now - self.vanish_t) / self.VANISH_S)
        sw, sh = screen.get_size()
        box = self._box_surface(_cfg.COLOR_FAINT, 255)
        for i in range(self.N):
            bx = x0 + i * (self.BOX_W + self.GAP)
            tmp = box.copy()
            txt = self._current_text(i)
            if txt:
                self.font.draw(tmp, txt, self.BOX_W // 2, self.BOX_H // 2 + 3, base,
                               line_index=i, center=True, now=now)
            # squash toward the centre line while slices are thrown sideways
            hh_total = max(2, int(self.BOX_H * (1.0 - 0.85 * k)))
            tmp = pygame.transform.scale(tmp, (self.BOX_W, hh_total))
            ty = y0 + (self.BOX_H - hh_total) // 2
            tmp.set_alpha(int(255 * (1.0 - k)))
            max_off = int(4 + 40 * k)
            sl = 4
            for sy in range(0, hh_total, sl):
                h = min(sl, hh_total - sy)
                if random.random() < 0.2 * k:
                    continue                  # dropped line
                off = random.randint(-max_off, max_off)
                screen.blit(tmp, (bx + off, ty + sy), pygame.Rect(0, sy, self.BOX_W, h))
            for _ in range(int(30 * (1.0 - k)) + 6):
                px = bx + random.randint(-12, self.BOX_W + 11)
                py = y0 + random.randint(0, self.BOX_H - 1)
                if 0 <= px < sw and 0 <= py < sh:
                    b = random.randint(120, 220)
                    screen.set_at((px, py), _tc((b, int(b * 0.65), 0)))

    def _draw_wrong(self, screen, x0, y0, base, now):
        """Wrong code: the boxes shake and glitch, then clear (as first built,
        Jase 2026-11-30: leave this one alone, theme colours only)."""
        sw, sh = screen.get_size()
        k = max(0.0, 1.0 - (now - self.wrong_t) / self.WRONG_S)
        shake = int(10 * k * (1 if int(now * 40) % 2 else -1))
        box = self._box_surface(_cfg.COLOR_FAINT, 255)
        for i in range(self.N):
            for pl in self.plots[i:i + 1]:
                pl._last_draw = now          # no pen replay when it clears
            bx = x0 + i * (self.BOX_W + self.GAP) + shake
            txt = self._current_text(i)
            if random.random() >= 0.5:
                screen.blit(box, (bx, y0))
                if txt:
                    self.font.draw(screen, txt, bx + self.BOX_W // 2, y0 + self.BOX_H // 2 + 3,
                                   base, center=True, now=now)
                continue
            tmp = box.copy()
            if txt:
                self.font.draw(tmp, txt, self.BOX_W // 2, self.BOX_H // 2 + 3, base,
                               center=True, now=now)
            for sy in range(0, self.BOX_H, 6):
                hh = min(6, self.BOX_H - sy)
                strip = tmp.subsurface(pygame.Rect(0, sy, self.BOX_W, hh)).copy()
                screen.blit(strip, (bx + random.randint(-6, 6), y0 + sy))
            for _ in range(8):
                px = bx + random.randint(-8, self.BOX_W + 7)
                py = y0 + random.randint(0, self.BOX_H - 1)
                if 0 <= px < sw and 0 <= py < sh:
                    b = random.randint(120, 220)
                    screen.set_at((px, py), _tc((b, int(b * 0.65), 0)))
