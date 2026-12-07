"""
Chat Rooms Screen (Jase, 2026-12-07)

Atlas-only chat rooms: each room is a radio channel whose key comes from
a 4-digit code, so every Atlas that dials the same code is in the same
room. Phones and other Meshtastic radios can't join.

LIST view : joined rooms + JOIN ROOM.  Select a room -> CHAT / LEAVE
            (LEAVE asks once more).
JOIN view : 4 digit boxes. Rotary dial or keyboard digits fill them in
            order; the knob picks a box and turns its digit. JOIN / CLEAR.
Holding the knob (Esc) goes back, as everywhere in the comm terminal.
"""

import math
import threading

import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from ..constants import MODE_CFG
from .. import ROOM_CODE_LEN, ROOM_MAX, room_conv_id

DIGITS = '0123456789'

VIEW_LIST = 'list'
VIEW_JOIN = 'join'

ACT_CHAT = 0
ACT_LEAVE = 1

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
    """Join, open and leave Atlas chat rooms."""

    def __init__(self, terminal):
        self.t = terminal
        self.view = VIEW_LIST
        self.cursor = 0              # list row
        self.action_open = False     # CHAT / LEAVE row under a room
        self.action_cursor = ACT_CHAT
        self.leave_armed = False
        # join view
        self.digits = [''] * ROOM_CODE_LEN
        self.jcursor = 0             # 0..3 boxes, 4 JOIN, 5 CLEAR
        self.editing = False
        self.digit_index = 0
        # status line
        self.message = ""
        self.busy = False

    # ------------------------------------------------------------------
    def enter(self):
        self.view = VIEW_LIST
        self.cursor = 0
        self.action_open = False
        self.leave_armed = False
        self.message = ""

    def _codes(self):
        return self.t.mesh.room_codes()

    def _rows(self):
        rows = list(self._codes())
        if len(rows) < ROOM_MAX:
            rows.append(None)        # None = JOIN ROOM
        return rows

    # ------------------------------------------------------------------
    # DRAW
    # ------------------------------------------------------------------
    def draw(self):
        t = self.t
        draw_text_centered(t.screen, "CHAT ROOMS", 80,
                           t.font_large, config.COLOR_BRIGHT)
        draw_text_centered(t.screen, "SAME CODE = SAME ROOM  -  ATLAS ONLY", 105,
                           t.font_small, config.COLOR_FAINT)
        if self.view == VIEW_JOIN:
            self._draw_join()
        else:
            self._draw_list()
        if self.busy:
            pulse = 0.6 + 0.4 * math.sin(t.pulse_time * 6)
            color = tuple(int(c * pulse) for c in config.COLOR_TEXT)
            draw_text_centered(t.screen, self.message, 330, t.font_medium, color)
        elif self.message:
            draw_text_centered(t.screen, self.message, 330,
                               t.font_medium, config.COLOR_TEXT)

    def _pulse(self, speed=2.5):
        return 0.85 + 0.15 * math.sin(self.t.pulse_time * speed)

    def _draw_list(self):
        t = self.t
        rows = self._rows()
        self.cursor = min(self.cursor, len(rows) - 1)
        y0 = 128
        row_h = 24
        label_x = 120
        for i, code in enumerate(rows):
            y = y0 + i * row_h
            sel = (i == self.cursor)
            if sel:
                color = tuple(int(c * self._pulse()) for c in config.COLOR_BRIGHT)
                ind = t.font_label.render(">", True, color)
                t.screen.blit(ind, (label_x - 15, y))
            else:
                color = config.COLOR_TEXT if code else config.COLOR_DIM
            label = f"ROOM {code}" if code else "+ JOIN ROOM"
            if code and t.active_chat == room_conv_id(code):
                label += "  (OPEN)"
            surf = t.font_label.render(label, True, color)
            t.screen.blit(surf, (label_x, y))

            if sel and code and self.action_open:
                self._draw_actions(label_x + 140, y)

        if not self._codes():
            draw_text_centered(t.screen, "NO ROOMS YET - JOIN ONE WITH A 4-DIGIT CODE",
                               y0 + row_h * 2, t.font_small, config.COLOR_FAINT)

    def _draw_actions(self, x, y):
        t = self.t
        labels = ["CHAT", "CONFIRM LEAVE?" if self.leave_armed else "LEAVE"]
        for i, label in enumerate(labels):
            sel = (i == self.action_cursor)
            if sel and i == ACT_LEAVE and self.leave_armed:
                pulse = 0.7 + 0.3 * math.sin(t.pulse_time * 6)
                color = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
            elif sel:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_DIM
            text = ("[" + label + "]") if sel else label
            surf = t.font_label.render(text, True, color)
            t.screen.blit(surf, (x, y))
            x += surf.get_width() + 10

    def _draw_join(self):
        t = self.t
        slot_w, slot_h, gap = 52, 64, 10
        total = ROOM_CODE_LEN * slot_w + (ROOM_CODE_LEN - 1) * gap
        x0 = (config.SCREEN_WIDTH - total) // 2
        y = 135
        for i in range(ROOM_CODE_LEN):
            x = x0 + i * (slot_w + gap)
            sel = (self.jcursor == i)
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
            sel = (self.jcursor == ROOM_CODE_LEN + i)
            ready = (i == 0 and all(self.digits))
            color = (config.COLOR_HIGHLIGHT if sel else
                     config.COLOR_TEXT if ready else config.COLOR_DIM)
            pygame.draw.rect(t.screen, color, (x, menu_y, w, 26), 2 if sel else 1)
            surf = t.font_label.render(label, True, color)
            t.screen.blit(surf, surf.get_rect(center=(x + w // 2, menu_y + 13)))

    # ------------------------------------------------------------------
    # INPUT
    # ------------------------------------------------------------------
    def handle_key(self, event):
        if self.busy:
            return None
        if self.view == VIEW_JOIN:
            return self._key_join(event)
        return self._key_list(event)

    def _key_list(self, event):
        rows = self._rows()
        if self.action_open:
            if event.key in (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT):
                self.action_cursor = 1 - self.action_cursor
                self.leave_armed = False
            elif event.key == pygame.K_RETURN:
                code = rows[self.cursor]
                if self.action_cursor == ACT_CHAT:
                    self._open_chat(code)
                elif not self.leave_armed:
                    self.leave_armed = True
                else:
                    self._leave(code)
            elif event.key == pygame.K_ESCAPE:
                self.action_open = False
                self.leave_armed = False
            return None

        # a dialled / typed digit starts a join straight away
        d = _typed_digit(event)
        if d is not None and len(self._codes()) < ROOM_MAX:
            self._start_join()
            self._put_digit(d)
            return None

        if event.key == pygame.K_UP:
            self.cursor = (self.cursor - 1) % len(rows)
            self.message = ""
        elif event.key == pygame.K_DOWN:
            self.cursor = (self.cursor + 1) % len(rows)
            self.message = ""
        elif event.key == pygame.K_RETURN:
            if rows[self.cursor] is None:
                self._start_join()
            else:
                self.action_open = True
                self.action_cursor = ACT_CHAT
                self.leave_armed = False
        elif event.key == pygame.K_ESCAPE:
            self.t.screen_mode = MODE_CFG
        return None

    def _start_join(self):
        self.view = VIEW_JOIN
        self.digits = [''] * ROOM_CODE_LEN
        self.jcursor = 0
        self.editing = False
        self.message = ""

    def _put_digit(self, d):
        if self.jcursor >= ROOM_CODE_LEN:
            if all(self.digits):
                return            # full: JOIN or CLEAR first
            self.jcursor = self.digits.index('')
        self.digits[self.jcursor] = d
        self.editing = False
        if self.jcursor < ROOM_CODE_LEN - 1:
            self.jcursor += 1
        else:
            self.jcursor = ROOM_CODE_LEN   # -> JOIN
        self.message = ""

    def _key_join(self, event):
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
            self.jcursor = (self.jcursor - 1) % total
        elif event.key == pygame.K_DOWN:
            self.jcursor = (self.jcursor + 1) % total
        elif event.key == pygame.K_BACKSPACE:
            i = max(k for k in range(ROOM_CODE_LEN)
                    if self.digits[k] or k == 0)
            self.digits[i] = ''
            self.jcursor = i
        elif event.key == pygame.K_RETURN:
            if self.jcursor < ROOM_CODE_LEN:
                self.editing = True
                cur = self.digits[self.jcursor]
                self.digit_index = DIGITS.index(cur) if cur else 0
            elif self.jcursor == ROOM_CODE_LEN:
                self._join()
            else:
                self.digits = [''] * ROOM_CODE_LEN
                self.jcursor = 0
                self.message = ""
        elif event.key == pygame.K_ESCAPE:
            self.view = VIEW_LIST
            self.message = ""
        return None

    # ------------------------------------------------------------------
    # ACTIONS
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
                self.view = VIEW_LIST
                codes = mesh.room_codes()
                self.cursor = codes.index(code) if code in codes else 0
                self.action_open = False
            self.busy = False

        threading.Thread(target=work, daemon=True).start()

    def _leave(self, code):
        mesh = self.t.mesh
        self.busy = True
        self.action_open = False
        self.leave_armed = False
        self.message = "LEAVING..."

        def work():
            ok = mesh.leave_room(code)
            self.message = f"LEFT ROOM {code}" if ok else "RADIO ERROR - TRY AGAIN"
            if ok and self.t.active_chat == room_conv_id(code):
                self.t.switch_chat(None)
            self.cursor = 0
            self.busy = False

        threading.Thread(target=work, daemon=True).start()

    def _open_chat(self, code):
        self.action_open = False
        self.t.switch_chat(room_conv_id(code))
        self.t.return_to_main()
