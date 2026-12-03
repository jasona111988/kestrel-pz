"""
Manual Hex Node ID Entry Screen
8-digit hex entry with rotary encoder navigation.
Back returns to MAIN. Confirm switches active chat.

v3: Uses t.return_to_main() for CRT transition back.
"""

import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from ..constants import MODE_MAIN

HEX_CHARS = '0123456789ABCDEF'


class NodeIdScreen:
    """Enter a node ID manually as 8 hex digits"""

    def __init__(self, terminal):
        self.t = terminal
        self.chars = [''] * 8
        self.cursor = 0       # 0-7 = hex digits, 8=SET DEST, 9=CLEAR, 10=BACK
        self.editing = False
        self.char_index = 0

    def enter(self):
        self.chars = [''] * 8
        self.cursor = 0
        self.char_index = 0
        self.editing = False

    def draw(self):
        t = self.t
        draw_text_centered(t.screen, "ENTER NODE ID", 80,
                           t.font_large, config.COLOR_BRIGHT)

        prefix_surf = t.font_hex.render("!", True, config.COLOR_DIM)
        prefix_x = (config.SCREEN_WIDTH - (9 * 38 + 7 * 4)) // 2
        t.screen.blit(prefix_surf, (prefix_x, 125))

        slot_width = 38
        slot_gap = 4
        start_x = prefix_x + 30
        y = 120

        for i in range(8):
            x = start_x + i * (slot_width + slot_gap)
            is_selected = (self.cursor == i)
            is_editing = is_selected and self.editing

            if is_editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT,
                                 (x, y, slot_width, 50))
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_DIM if not self.chars[i] else config.COLOR_TEXT

            pygame.draw.rect(t.screen, color, (x, y, slot_width, 50), 2)

            if is_editing:
                char = HEX_CHARS[self.char_index]
            else:
                char = self.chars[i] if self.chars[i] else '_'

            char_surf = t.font_hex.render(char, True, color)
            char_rect = char_surf.get_rect(center=(x + slot_width // 2, y + 25))
            t.screen.blit(char_surf, char_rect)

        preview = ''.join(c if c else '_' for c in self.chars)
        draw_text_centered(t.screen, f"!{preview}", 195,
                           t.font_medium, config.COLOR_TEXT)

        menu_y = 230
        menu_items = ['SET DEST', 'CLEAR']  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        menu_indices = [8, 9, 10]
        menu_width = 80
        menu_spacing = 15
        total_menu_width = len(menu_items) * menu_width + (len(menu_items) - 1) * menu_spacing
        menu_start_x = (config.SCREEN_WIDTH - total_menu_width) // 2

        for i, item in enumerate(menu_items):
            menu_idx = menu_indices[i]
            x = menu_start_x + i * (menu_width + menu_spacing)
            is_selected = (self.cursor == menu_idx)
            color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_DIM

            pygame.draw.rect(t.screen, color,
                             (x, menu_y, menu_width, 26),
                             2 if is_selected else 1)

            label_surf = t.font_label.render(item, True, color)
            label_rect = label_surf.get_rect(center=(x + menu_width // 2, menu_y + 13))
            t.screen.blit(label_surf, label_rect)

    def handle_key(self, event):
        if self.editing:
            if event.key == pygame.K_UP:
                self.char_index = (self.char_index - 1) % len(HEX_CHARS)
            elif event.key == pygame.K_DOWN:
                self.char_index = (self.char_index + 1) % len(HEX_CHARS)
            elif event.key == pygame.K_RETURN:
                self.chars[self.cursor] = HEX_CHARS[self.char_index]
                self.editing = False
                if self.cursor < 7:
                    self.cursor += 1
            elif event.key == pygame.K_ESCAPE:
                self.editing = False
        else:
            if event.key == pygame.K_UP:
                self.cursor = (self.cursor - 1) % 10
            elif event.key == pygame.K_DOWN:
                self.cursor = (self.cursor + 1) % 10
            elif event.key == pygame.K_RETURN:
                if self.cursor < 8:
                    self.editing = True
                    current = self.chars[self.cursor]
                    if current and current in HEX_CHARS:
                        self.char_index = HEX_CHARS.index(current)
                    else:
                        self.char_index = 0
                elif self.cursor == 8:
                    self._confirm()
                elif self.cursor == 9:
                    self.chars = [''] * 8
                elif self.cursor == 10:
                    self.t.return_to_main()
            elif event.key == pygame.K_ESCAPE:
                self.t.return_to_main()
        return None

    def _confirm(self):
        """Confirm manual hex ID and switch active chat"""
        hex_str = ''.join(c if c else '0' for c in self.chars)
        if hex_str and hex_str != '00000000':
            node_id = f"!{hex_str.lower()}"
            self.t.mesh.set_destination(node_id)
            self.t.switch_chat(node_id)
            self.t.return_to_main()
