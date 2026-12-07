"""
Join a Chat Room (Jase, 2026-12-07)

Atlas-only chat rooms: each room is a radio channel whose key comes from
a 4-digit code, so every Atlas that dials the same code is in the same
room. Phones and other Meshtastic radios can't join.

Opened from +ROOM in the CONV side panel. 4 digit boxes: the rotary dial
or keyboard digits fill them in order; the knob picks a box and turns its
digit. JOIN / CLEAR. Joining (or a code you are already in) opens that
room's chat. Holding the knob (Esc) goes back. Leaving a room is LEAVE in
the room's side-panel menu.
"""

import math
import threading

import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from .. import ROOM_CODE_LEN, room_conv_id
from ..constants import MODE_INVITE

DIGITS = '0123456789'

_JOIN_MESSAGES = {
    'ok': "JOINED ROOM {code}",
    'already': "ALREADY IN ROOM {code}",
    'full': "ROOMS FULL (MAX 7)",
    'bad': "NEED 4 DIGITS",
    'error': "RADIO ERROR - TRY AGAIN",
}


def _typed_digit(event):
    """Digit from the rotary dial or a keyboard, else None."""
    ch = getattr(event, 'unicode', '') or ''
    if len(ch) == 1 and ch in DIGITS:
        return ch
    return None


class RoomsScreen:
    """4-digit code entry that joins an Atlas chat room."""

    def __init__(self, terminal):
        self.t = terminal
        self.digits = [''] * ROOM_CODE_LEN
        self.cursor = 0              # 0..3 boxes, 4 JOIN, 5 CLEAR
        self.editing = False
        self.digit_index = 0
        self.message = ""
        self.busy = False
        self._joined = None          # code to open once the join finished

    def enter(self):
        self.digits = [''] * ROOM_CODE_LEN
        self.cursor = 0
        self.editing = False
        self.message = ""
        self._joined = None

    # ------------------------------------------------------------------
    # DRAW
    # ------------------------------------------------------------------
    def draw(self):
        t = self.t
        if self._joined and not self.busy:
            # join finished in the worker thread: open the room's chat
            (code, result), self._joined = self._joined, None
            if result == 'ok':
                # new room: offer to invite other Atlas units (Jase, 2026-12-07)
                t.invite_screen.enter(code, after_join=True)
                t.screen_mode = MODE_INVITE
                return
            t.switch_chat(room_conv_id(code))
            t.return_to_main()
            return

        draw_text_centered(t.screen, "JOIN CHAT ROOM", 80,
                           t.font_large, config.COLOR_BRIGHT)
        draw_text_centered(t.screen, "SAME CODE = SAME ROOM  -  ATLAS ONLY", 105,
                           t.font_small, config.COLOR_FAINT)

        slot_w, slot_h, gap = 52, 64, 10
        total = ROOM_CODE_LEN * slot_w + (ROOM_CODE_LEN - 1) * gap
        x0 = (config.SCREEN_WIDTH - total) // 2
        y = 135
        for i in range(ROOM_CODE_LEN):
            x = x0 + i * (slot_w + gap)
            sel = (self.cursor == i)
            editing = sel and self.editing
            if editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT, (x, y, slot_w, slot_h))
            elif sel:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_TEXT if self.digits[i] else config.COLOR_DIM
            pygame.draw.rect(t.screen, color, (x, y, slot_w, slot_h), 2)
            ch = DIGITS[self.digit_index] if editing else (self.digits[i] or '_')
            surf = t.font_hex.render(ch, True, color)
            t.screen.blit(surf, surf.get_rect(center=(x + slot_w // 2, y + slot_h // 2)))

        draw_text_centered(t.screen, "DIAL OR TYPE THE ROOM CODE", 220,
                           t.font_small, config.COLOR_FAINT)

        menu_y = 245
        items = ['JOIN', 'CLEAR']
        w, sp = 75, 18
        mx = (config.SCREEN_WIDTH - (len(items) * w + sp)) // 2
        for i, label in enumerate(items):
            x = mx + i * (w + sp)
            sel = (self.cursor == ROOM_CODE_LEN + i)
            ready = (i == 0 and all(self.digits))
            color = (config.COLOR_HIGHLIGHT if sel else
                     config.COLOR_TEXT if ready else config.COLOR_DIM)
            pygame.draw.rect(t.screen, color, (x, menu_y, w, 26), 2 if sel else 1)
            surf = t.font_label.render(label, True, color)
            t.screen.blit(surf, surf.get_rect(center=(x + w // 2, menu_y + 13)))

        if self.message:
            color = config.COLOR_TEXT
            if self.busy:
                pulse = 0.6 + 0.4 * math.sin(t.pulse_time * 6)
                color = tuple(int(c * pulse) for c in config.COLOR_TEXT)
            draw_text_centered(t.screen, self.message, 300, t.font_medium, color)

    # ------------------------------------------------------------------
    # INPUT
    # ------------------------------------------------------------------
    def handle_key(self, event):
        if self.busy or self._joined:
            return None
        d = _typed_digit(event)
        if d is not None:
            self._put_digit(d)
            return None

        total = ROOM_CODE_LEN + 2
        if self.editing:
            if event.key == pygame.K_UP:
                self.digit_index = (self.digit_index - 1) % 10
            elif event.key == pygame.K_DOWN:
                self.digit_index = (self.digit_index + 1) % 10
            elif event.key == pygame.K_RETURN:
                self._put_digit(DIGITS[self.digit_index])
            elif event.key == pygame.K_ESCAPE:
                self.editing = False
            return None

        if event.key == pygame.K_UP:
            self.cursor = (self.cursor - 1) % total
        elif event.key == pygame.K_DOWN:
            self.cursor = (self.cursor + 1) % total
        elif event.key == pygame.K_BACKSPACE:
            filled = [k for k in range(ROOM_CODE_LEN) if self.digits[k]]
            if filled:
                self.digits[filled[-1]] = ''
                self.cursor = filled[-1]
        elif event.key == pygame.K_RETURN:
            if self.cursor < ROOM_CODE_LEN:
                self.editing = True
                cur = self.digits[self.cursor]
                self.digit_index = DIGITS.index(cur) if cur else 0
            elif self.cursor == ROOM_CODE_LEN:
                self._join()
            else:
                self.digits = [''] * ROOM_CODE_LEN
                self.cursor = 0
                self.message = ""
        elif event.key == pygame.K_ESCAPE:
            self.t.return_to_main()
        return None

    def _put_digit(self, d):
        if self.cursor >= ROOM_CODE_LEN:
            if all(self.digits):
                return            # full: JOIN or CLEAR first
            self.cursor = self.digits.index('')
        self.digits[self.cursor] = d
        self.editing = False
        self.cursor = self.cursor + 1   # after the 4th digit: JOIN
        self.message = ""

    # ------------------------------------------------------------------
    def _join(self):
        if not all(self.digits):
            self.message = _JOIN_MESSAGES['bad']
            return
        mesh = self.t.mesh
        if not mesh.connected:
            self.message = "NO DEVICE"
            return
        code = ''.join(self.digits)
        self.busy = True
        self.message = "JOINING..."

        def work():
            result = mesh.join_room(code)
            self.message = _JOIN_MESSAGES.get(result, "").format(code=code)
            if result in ('ok', 'already'):
                self._joined = (code, result)
            self.busy = False

        threading.Thread(target=work, daemon=True).start()
