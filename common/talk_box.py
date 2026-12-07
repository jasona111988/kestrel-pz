"""
TALK BOX - make a message by voice, no T9 (Jase, 2026-12-07).

Used by the LoRa chat (TALK button) and Teletype (DRFT > TALK):

    TALK -> LISTENING (press = stop, 10 s auto-stop, Back = cancel)
         -> DECODING -> the words, with a small curved choice row:
            SEND / REDO / EDIT / CNCL
            (Teletype: DONE instead of SEND; the words go into the draft)

EDIT hands the words to the program's T9 ring (the only T9 path from here).
Speech runs in its own process (common/speech.py); nothing here blocks.
Colours come from the program's config (theme-aware COLOR_* values).
"""
import math
import time

import pygame

try:
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

from atlas_mini.common import speech

PANEL_W = 340
PANEL_TOP = 92
PANEL_H = 236
ROW_R_IN = 168        # curved choice row: ring band under the panel
ROW_R_OUT = 206
ROW_SPAN = (218.0, 322.0)   # degrees (maths angles, 270 = straight down)


class TalkBox:
    def __init__(self, screen, cfg, send_label='SEND'):
        self.screen = screen
        self.cfg = cfg
        self.send_label = send_label
        w, h = screen.get_size()
        self.cx, self.cy = w // 2, h // 2
        self.font_big = pygame.font.Font(None, 40)
        self.font_title = pygame.font.Font(None, 18)
        self.font_text = pygame.font.Font(None, 24)
        self.font_hint = pygame.font.Font(None, 16)
        self.font_choice = pygame.font.Font(None, 22)
        self.dictation = speech.Dictation()
        self.active = False
        self.title = ''
        self.text = ''
        self.choice = 0
        self.pulse = 0.0
        self.hooks = (None, None)
        self.on_send = self.on_edit = self.on_cancel = None
        self._overlay = pygame.Surface((w, h), pygame.SRCALPHA)
        self._overlay.fill((0, 0, 0, 170))
        self._row_cache = None

    # ─── open / close ────────────────────────────────────────────────────────
    def open(self, title, on_send, on_edit, on_cancel, hooks=(None, None)):
        """on_send(text), on_edit(text), on_cancel(). Starts listening."""
        self.title = title
        self.on_send, self.on_edit, self.on_cancel = on_send, on_edit, on_cancel
        self.hooks = hooks
        self.text = ''
        self.active = True
        self._listen()

    def _listen(self):
        self.text = ''
        self.choice = 0
        before, after = self.hooks
        self.dictation.start(before, after)

    def close(self):
        self.dictation.cancel()
        self.active = False

    def _choices(self):
        return [self.send_label, 'REDO', 'EDIT', 'CNCL']

    def _enabled(self, i):
        return i != 0 or bool(self.text.strip())

    def showing_result(self):
        return self.active and not self.dictation.busy() and self.dictation.state != 'message'

    # ─── input ───────────────────────────────────────────────────────────────
    def handle_key(self, event):
        """KEYDOWN events (knob turns are UP/DOWN, press RETURN, Back ESC)."""
        if event.type != pygame.KEYDOWN:
            return
        d = self.dictation
        k = event.key
        if d.busy():
            if k == pygame.K_ESCAPE:
                self._cancel()
            elif k in (pygame.K_RETURN, pygame.K_KP_ENTER) and d.state == 'listening':
                d.stop()
            return
        if k == pygame.K_ESCAPE:
            self._cancel()
            return
        n = len(self._choices())
        if k in (pygame.K_UP, pygame.K_LEFT, pygame.K_DOWN, pygame.K_RIGHT):
            step = -1 if k in (pygame.K_UP, pygame.K_LEFT) else 1
            for _ in range(n):
                self.choice = (self.choice + step) % n
                if self._enabled(self.choice):
                    break
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._pick(self.choice)

    def _pick(self, i):
        if not self._enabled(i):
            return
        text = self.text.strip()
        if i == 0:
            self.close()
            if self.on_send:
                self.on_send(text)
        elif i == 1:
            self._listen()
        elif i == 2:
            self.close()
            if self.on_edit:
                self.on_edit(text)
        else:
            self._cancel()

    def _cancel(self):
        self.close()
        if self.on_cancel:
            self.on_cancel()

    # ─── each frame ──────────────────────────────────────────────────────────
    def update(self):
        if not self.active:
            return
        got = self.dictation.poll()
        if got:
            self.text = (self.text + ' ' + got).strip() if self.text else got
            self.choice = 0
        elif (self.dictation.state is None and not self.text and self.choice == 0):
            self.choice = 1          # nothing heard: REDO first

    def draw(self, screen=None):
        if not self.active:
            return
        screen = screen or self.screen
        cfg = self.cfg
        self.update()
        self.pulse += 0.033
        screen.blit(self._overlay, (0, 0))
        x0 = self.cx - PANEL_W // 2
        panel = pygame.Rect(x0, PANEL_TOP, PANEL_W, PANEL_H)
        pygame.draw.rect(screen, (0, 0, 0), panel)
        pygame.draw.rect(screen, cfg.COLOR_DIM, panel, 1)
        t = self.font_title.render(self.title, True, cfg.COLOR_BRIGHT)
        screen.blit(t, (x0 + 12, PANEL_TOP + 8))
        pygame.draw.line(screen, cfg.COLOR_FAINT, (x0 + 6, PANEL_TOP + 28),
                         (x0 + PANEL_W - 6, PANEL_TOP + 28), 1)

        d = self.dictation
        lab = d.label()
        if d.busy() or d.state == 'message':
            self._draw_status(screen, lab, d)
        else:
            self._draw_text(screen, x0)
            self._draw_row(screen)

    def _draw_status(self, screen, lab, d):
        cfg = self.cfg
        big, small = lab if lab else ('', '')
        blink = int(self.pulse * 4) % 2 == 0
        listening = d.state == 'listening'
        col = cfg.COLOR_HIGHLIGHT if (blink or not listening) else cfg.COLOR_DIM
        s = self.font_big.render(big, True, col)
        cy = PANEL_TOP + PANEL_H // 2 - 8
        screen.blit(s, s.get_rect(center=(self.cx, cy)))
        if small:
            s2 = self.font_hint.render(small, True, cfg.COLOR_TEXT)
            screen.blit(s2, s2.get_rect(center=(self.cx, cy + 30)))
        if listening:
            w = PANEL_W - 80
            x = self.cx - w // 2
            y = cy + 48
            pygame.draw.rect(screen, cfg.COLOR_FAINT, (x, y, w, 4), 1)
            bw = int(w * max(0.0, min(1.0, d.level)))
            if bw > 0:
                pygame.draw.rect(screen, cfg.COLOR_BRIGHT, (x, y, bw, 4))
        hint = "PRESS = STOP   BACK = CANCEL" if listening else "BACK = CANCEL"
        if d.state == 'message':
            hint = ""
        if hint:
            h = self.font_hint.render(hint, True, cfg.COLOR_FAINT)
            screen.blit(h, h.get_rect(center=(self.cx, PANEL_TOP + PANEL_H - 14)))

    def _wrap(self, text, max_w):
        lines, line = [], ''
        for word in text.split(' '):
            trial = word if not line else line + ' ' + word
            if self.font_text.size(trial)[0] <= max_w:
                line = trial
            else:
                if line:
                    lines.append(line)
                line = word
        lines.append(line)
        return lines

    def _draw_text(self, screen, x0):
        cfg = self.cfg
        top = PANEL_TOP + 38
        if not self.text:
            s = self.font_big.render("NOTHING HEARD", True, cfg.COLOR_DIM)
            screen.blit(s, s.get_rect(center=(self.cx, PANEL_TOP + PANEL_H // 2)))
            return
        lines = self._wrap(self.text, PANEL_W - 28)[-7:]
        for i, ln in enumerate(lines):
            s = self.font_text.render(ln, True, cfg.COLOR_TEXT)
            screen.blit(s, (x0 + 14, top + i * 26))

    # ─── curved choice row ───────────────────────────────────────────────────
    def _pt(self, ang, r):
        a = math.radians(ang)
        return (self.cx + r * math.cos(a), self.cy - r * math.sin(a))

    def _cells(self):
        n = len(self._choices())
        a0, a1 = ROW_SPAN
        step = (a1 - a0) / n
        out = []
        for i in range(n):     # left to right = SEND first
            s, e = a0 + i * step, a0 + (i + 1) * step
            pts = [self._pt(s + (e - s) * k / 10, ROW_R_OUT) for k in range(11)]
            pts += [self._pt(e - (e - s) * k / 10, ROW_R_IN) for k in range(11)]
            mid = self._pt((s + e) / 2, (ROW_R_IN + ROW_R_OUT) / 2)
            out.append((pts, mid))
        return out

    def _draw_row(self, screen):
        cfg = self.cfg
        if self._row_cache is None:
            self._row_cache = self._cells()
        for i, (label, (pts, mid)) in enumerate(zip(self._choices(), self._row_cache)):
            sel = i == self.choice
            on = self._enabled(i)
            pygame.draw.polygon(screen, _tc((50, 32, 0)) if sel else (0, 0, 0), pts)
            pygame.draw.polygon(screen, cfg.COLOR_BRIGHT if sel else cfg.COLOR_FAINT, pts, 2 if sel else 1)
            if sel:
                p = 0.8 + 0.2 * math.sin(self.pulse * 6)
                col = tuple(int(c * p) for c in cfg.COLOR_HIGHLIGHT)
            else:
                col = cfg.COLOR_TEXT if on else cfg.COLOR_FAINT
            s = self.font_choice.render(label, True, col)
            screen.blit(s, s.get_rect(center=(int(mid[0]), int(mid[1]))))
