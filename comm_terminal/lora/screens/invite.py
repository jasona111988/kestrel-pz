"""
Invite Atlas units to a chat room (Jase, 2026-12-07)

Opened from a room's INVITE in the CONV side panel, and straight after
creating a new room with +ROOM. Lists only radios known to be Atlas units
(they answer Atlas's HELLO). The knob moves, a press ticks / unticks a
unit; SEND INVITES sends the room code to every ticked unit as a direct
message only Atlas reads. SKIP (or holding the knob) goes to the room.
"""

import math
import threading

import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from .. import room_conv_id

VISIBLE_ROWS = 7


class InviteScreen:
    """Tick Atlas units and send them a room invite."""

    def __init__(self, terminal):
        self.t = terminal
        self.code = None
        self.nodes = []
        self.ticked = set()
        self.cursor = 0
        self.scroll = 0
        self.message = ""
        self.busy = False
        self._done = False

    def enter(self, code=None, after_join=False):
        if code is not None:          # None: re-entered by the screen transition
            self.code = code
        self.after_join = after_join
        self.nodes = self.t.mesh.atlas_node_list()
        self.ticked = set()
        self.cursor = 0
        self.scroll = 0
        self.message = ""
        self.busy = False
        self._done = False

    def _rows(self):
        # node rows, then SEND INVITES, then SKIP / BACK
        return list(self.nodes) + ['SEND', 'SKIP']

    # ------------------------------------------------------------------
    def draw(self):
        t = self.t
        if self._done and not self.busy:
            self._finish()
            return
        title = f"INVITE TO ROOM {self.code}"
        draw_text_centered(t.screen, title, 80, t.font_large, config.COLOR_BRIGHT)
        sub = ("ROOM CREATED - WHO ELSE SHOULD JOIN?" if self.after_join
               else "ATLAS UNITS HEARD ON THE MESH")
        draw_text_centered(t.screen, sub, 105, t.font_small, config.COLOR_FAINT)

        rows = self._rows()
        self.cursor = min(self.cursor, len(rows) - 1)
        y0, row_h, x = 128, 22, 120

        if not self.nodes:
            draw_text_centered(t.screen, "NO OTHER ATLAS UNITS HEARD YET", y0 + 10,
                               t.font_medium, config.COLOR_DIM)
            draw_text_centered(t.screen, "THEY APPEAR WHEN THEIR RADIO ANNOUNCES ITSELF",
                               y0 + 32, t.font_small, config.COLOR_FAINT)
            draw_text_centered(t.screen, f"OR TELL THEM THE CODE: {self.code}",
                               y0 + 48, t.font_small, config.COLOR_FAINT)
        else:
            n = len(self.nodes)
            if self.cursor < n:
                if self.cursor < self.scroll:
                    self.scroll = self.cursor
                elif self.cursor >= self.scroll + VISIBLE_ROWS:
                    self.scroll = self.cursor - VISIBLE_ROWS + 1
            for k, node in enumerate(self.nodes[self.scroll:self.scroll + VISIBLE_ROWS]):
                i = self.scroll + k
                y = y0 + k * row_h
                sel = (i == self.cursor)
                color = self._row_color(sel, node.node_id in self.ticked)
                if sel:
                    t.screen.blit(t.font_label.render(">", True, color), (x - 15, y))
                box = "[X]" if node.node_id in self.ticked else "[ ]"
                text = f"{box} {node.short_name[:4]:<4}  {node.long_name[:14]}"
                t.screen.blit(t.font_label.render(text, True, color), (x, y))
                age = t.font_label.render(node.last_heard_str(), True, config.COLOR_FAINT)
                t.screen.blit(age, (x + 230, y))
            if self.scroll + VISIBLE_ROWS < n:
                draw_text_centered(t.screen, "...", y0 + VISIBLE_ROWS * row_h - 4,
                                   t.font_small, config.COLOR_FAINT)

        # buttons
        by = 300
        labels = [f"SEND INVITES ({len(self.ticked)})",
                  "SKIP" if self.after_join else "BACK"]
        widths = [150, 70]
        gap = 16
        bx = (config.SCREEN_WIDTH - sum(widths) - gap) // 2
        for k, label in enumerate(labels):
            sel = (self.cursor == len(self.nodes) + k)
            usable = (k == 1) or bool(self.ticked)
            color = (config.COLOR_HIGHLIGHT if sel else
                     config.COLOR_TEXT if usable else config.COLOR_DIM)
            pygame.draw.rect(t.screen, color, (bx, by, widths[k], 26), 2 if sel else 1)
            surf = t.font_label.render(label, True, color)
            t.screen.blit(surf, surf.get_rect(center=(bx + widths[k] // 2, by + 13)))
            bx += widths[k] + gap

        if self.message:
            color = config.COLOR_TEXT
            if self.busy:
                pulse = 0.6 + 0.4 * math.sin(t.pulse_time * 6)
                color = tuple(int(c * pulse) for c in color)
            draw_text_centered(t.screen, self.message, 345, t.font_medium, color)

    def _row_color(self, selected, ticked):
        if selected:
            return config.COLOR_HIGHLIGHT
        return config.COLOR_TEXT if ticked else config.COLOR_DIM

    # ------------------------------------------------------------------
    def handle_key(self, event):
        if self.busy or self._done:
            return None
        rows = self._rows()
        n = len(self.nodes)
        if event.key == pygame.K_UP:
            self.cursor = (self.cursor - 1) % len(rows)
        elif event.key == pygame.K_DOWN:
            self.cursor = (self.cursor + 1) % len(rows)
        elif event.key == pygame.K_RETURN:
            if self.cursor < n:
                nid = self.nodes[self.cursor].node_id
                self.ticked.symmetric_difference_update({nid})
            elif self.cursor == n:
                self._send()
            else:
                self._finish()
        elif event.key == pygame.K_ESCAPE:
            self._finish()
        return None

    def _send(self):
        if not self.ticked:
            self.message = "TICK AT LEAST ONE UNIT"
            return
        targets = list(self.ticked)
        mesh = self.t.mesh
        self.busy = True
        self.message = "SENDING INVITES..."

        def work():
            ok = sum(1 for nid in targets if mesh.send_invite(nid, self.code))
            self.message = f"INVITES SENT {ok}/{len(targets)}"
            self._done = True
            self.busy = False

        threading.Thread(target=work, daemon=True).start()

    def _finish(self):
        """Leave the picker: into the room's chat."""
        self._done = False
        self.t.switch_chat(room_conv_id(self.code))
        if self.message.startswith("INVITES SENT"):
            self.t.flash_status(self.message)
        self.t.return_to_main()
