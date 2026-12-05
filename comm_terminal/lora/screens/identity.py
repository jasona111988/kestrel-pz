"""
Device Identity Screen
View/edit long name and short name, view node ID and port.
Includes the character-entry sub-screen for name editing.

v3: Uses t.return_to_main() for CRT transitions when returning to main screen.
"""

import math
import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from ..constants import MODE_MAIN, MODE_ID, MODE_ID_EDIT
from .slot_typing import type_into

# Name entry alphabet (space first so blank = index 0)
NAME_CHARS = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_'

# ID screen item indices
ID_ITEM_LONG = 0
ID_ITEM_SHORT = 1
ID_ITEM_NODEID = 2   # read-only
ID_ITEM_PORT = 3     # read-only
ID_ITEM_SAVE = 4
ID_ITEM_BACK = 5
ID_NUM_ITEMS = 5      # BACK (5) removed, Jase 2026-12-02


class IdentityScreen:
    """Device identity: view and edit long/short names"""

    def __init__(self, terminal):
        self.t = terminal
        # View state
        self.cursor = 0
        self.long_name = ""
        self.short_name = ""
        # Edit sub-screen state
        self.edit_field = ""       # 'long' or 'short'
        self.edit_chars = []       # Working char array
        self.edit_max = 12         # Max chars for current field
        self.edit_cursor = 0       # 0..max-1 = chars, max=DONE, max+1=CLEAR, max+2=BACK
        self.edit_editing = False  # True when scrolling alphabet on a slot
        self.edit_char_index = 0

    def enter(self):
        """Enter ID view screen - load current names"""
        self.long_name = self.t.mesh.device_long_name
        self.short_name = self.t.mesh.device_short_name
        self.cursor = 0

    # =========================================================================
    # ID VIEW SCREEN
    # =========================================================================
    def draw(self):
        if self.t.screen_mode == MODE_ID_EDIT:
            self._draw_edit()
        else:
            self._draw_view()

    def _draw_view(self):
        t = self.t
        draw_text_centered(t.screen, "DEVICE IDENTITY", 80,
                           t.font_large, config.COLOR_BRIGHT)

        y_start = 118
        row_height = 30
        label_x = 65
        value_x = 200

        items = [
            ("LONG NAME", self.long_name, True),
            ("SHORT NAME", self.short_name, True),
            ("NODE ID", t.mesh.my_node_id or "----", False),
            ("PORT", t.mesh.port, False),
        ]

        for i, (label, value, editable) in enumerate(items):
            y = y_start + i * row_height
            is_selected = (self.cursor == i)

            if is_selected:
                pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 2.5)
                label_color = tuple(int(c * pulse) for c in config.COLOR_BRIGHT)
                val_color = config.COLOR_HIGHLIGHT
                indicator_surf = t.font_label.render(">", True, label_color)
                t.screen.blit(indicator_surf, (label_x - 15, y))
            else:
                label_color = config.COLOR_DIM
                val_color = config.COLOR_TEXT if editable else config.COLOR_DIM

            label_surf = t.font_label.render(f"{label}:", True, label_color)
            t.screen.blit(label_surf, (label_x, y))

            val_surf = t.font_value.render(str(value), True, val_color)
            t.screen.blit(val_surf, (value_x, y))

        # Bottom buttons: SAVE, BACK
        btn_y = y_start + 4 * row_height + 10
        btn_items = ['SAVE']  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        btn_width = 80
        btn_spacing = 20
        total_btn_width = len(btn_items) * btn_width + (len(btn_items) - 1) * btn_spacing
        btn_start_x = (config.SCREEN_WIDTH - total_btn_width) // 2

        for i, item in enumerate(btn_items):
            idx = ID_ITEM_SAVE + i
            x = btn_start_x + i * (btn_width + btn_spacing)
            is_selected = (self.cursor == idx)
            color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_DIM

            pygame.draw.rect(t.screen, color,
                             (x, btn_y, btn_width, 26),
                             2 if is_selected else 1)

            label_surf = t.font_label.render(item, True, color)
            label_rect = label_surf.get_rect(center=(x + btn_width // 2, btn_y + 13))
            t.screen.blit(label_surf, label_rect)

    def handle_key(self, event):
        if self.t.screen_mode == MODE_ID_EDIT:
            return self._handle_key_edit(event)
        return self._handle_key_view(event)

    def _handle_key_view(self, event):
        if event.key == pygame.K_UP:
            self.cursor = (self.cursor - 1) % ID_NUM_ITEMS
        elif event.key == pygame.K_DOWN:
            self.cursor = (self.cursor + 1) % ID_NUM_ITEMS
        elif event.key == pygame.K_RETURN:
            if self.cursor == ID_ITEM_LONG:
                self._start_edit('long', self.long_name, 12)
            elif self.cursor == ID_ITEM_SHORT:
                self._start_edit('short', self.short_name, 4)
            elif self.cursor == ID_ITEM_SAVE:
                self._save()
                self.t.return_to_main()
            elif self.cursor == ID_ITEM_BACK:
                self.t.return_to_main()
            # NODE ID and PORT are read-only
        elif event.key == pygame.K_ESCAPE:
            self.t.return_to_main()
        return None

    # =========================================================================
    # NAME EDIT SUB-SCREEN
    # =========================================================================
    def _start_edit(self, field, current_value, max_chars):
        """Enter name character editing sub-screen"""
        self.edit_field = field
        self.edit_max = max_chars
        self.edit_chars = [''] * max_chars
        for i, c in enumerate(current_value[:max_chars]):
            self.edit_chars[i] = c.upper()
        self.edit_cursor = 0
        self.edit_editing = False
        self.edit_char_index = 1  # Start at 'A'
        self.t.screen_mode = MODE_ID_EDIT

    def _draw_edit(self):
        t = self.t
        field_label = "LONG NAME" if self.edit_field == 'long' else "SHORT NAME"
        draw_text_centered(t.screen, f"EDIT {field_label}", 80,
                           t.font_large, config.COLOR_BRIGHT)

        max_chars = self.edit_max
        slot_width = 32 if max_chars > 6 else 38
        slot_gap = 3
        total_width = max_chars * slot_width + (max_chars - 1) * slot_gap
        start_x = (config.SCREEN_WIDTH - total_width) // 2
        y = 120

        for i in range(max_chars):
            x = start_x + i * (slot_width + slot_gap)

            is_selected = (self.edit_cursor == i)
            is_editing = is_selected and self.edit_editing

            if is_editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT,
                                 (x, y, slot_width, 45))
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                char_val = self.edit_chars[i] if i < len(self.edit_chars) else ''
                color = config.COLOR_DIM if not char_val or char_val == ' ' else config.COLOR_TEXT

            pygame.draw.rect(t.screen, color, (x, y, slot_width, 45), 2)

            if is_editing:
                char = NAME_CHARS[self.edit_char_index]
                if char == ' ':
                    char = '_'
            else:
                char_val = self.edit_chars[i] if i < len(self.edit_chars) else ''
                char = char_val if char_val and char_val != ' ' else '_'

            font = t.font_hex if max_chars <= 6 else t.font_value
            char_surf = font.render(char, True, color)
            char_rect = char_surf.get_rect(center=(x + slot_width // 2, y + 22))
            t.screen.blit(char_surf, char_rect)

        # Preview
        preview = ''.join(c for c in self.edit_chars if c and c != ' ').strip()
        if not preview:
            preview = "(empty)"
        draw_text_centered(t.screen, preview, 185,
                           t.font_medium, config.COLOR_TEXT)

        # Bottom buttons
        menu_y = 215
        menu_items = ['DONE', 'CLEAR']  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        btn_base = max_chars  # DONE index
        menu_width = 70
        menu_spacing = 15
        total_menu_width = len(menu_items) * menu_width + (len(menu_items) - 1) * menu_spacing
        menu_start_x = (config.SCREEN_WIDTH - total_menu_width) // 2

        for i, item in enumerate(menu_items):
            menu_idx = btn_base + i
            x = menu_start_x + i * (menu_width + menu_spacing)

            is_selected = (self.edit_cursor == menu_idx)
            color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_DIM

            pygame.draw.rect(t.screen, color,
                             (x, menu_y, menu_width, 26),
                             2 if is_selected else 1)

            label_surf = t.font_label.render(item, True, color)
            label_rect = label_surf.get_rect(center=(x + menu_width // 2, menu_y + 13))
            t.screen.blit(label_surf, label_rect)

    def _handle_key_edit(self, event):
        # keyboard typing goes straight into the slot (Jase, 2026-12-05)
        _c = type_into(event, NAME_CHARS, self.edit_chars, self.edit_cursor)
        if _c is not None:
            self.edit_cursor, self.edit_editing = _c, False
            return None
        max_chars = self.edit_max
        total_items = max_chars + 2  # chars + DONE + CLEAR

        if self.edit_editing:
            if event.key == pygame.K_UP:
                self.edit_char_index = (self.edit_char_index - 1) % len(NAME_CHARS)
            elif event.key == pygame.K_DOWN:
                self.edit_char_index = (self.edit_char_index + 1) % len(NAME_CHARS)
            elif event.key == pygame.K_RETURN:
                char = NAME_CHARS[self.edit_char_index]
                self.edit_chars[self.edit_cursor] = char if char != ' ' else ''
                self.edit_editing = False
                if self.edit_cursor < max_chars - 1:
                    self.edit_cursor += 1
            elif event.key == pygame.K_ESCAPE:
                self.edit_editing = False
        else:
            if event.key == pygame.K_UP:
                self.edit_cursor = (self.edit_cursor - 1) % total_items
            elif event.key == pygame.K_DOWN:
                self.edit_cursor = (self.edit_cursor + 1) % total_items
            elif event.key == pygame.K_RETURN:
                if self.edit_cursor < max_chars:
                    self.edit_editing = True
                    current = self.edit_chars[self.edit_cursor]
                    if current and current in NAME_CHARS:
                        self.edit_char_index = NAME_CHARS.index(current)
                    else:
                        self.edit_char_index = 1  # 'A'
                elif self.edit_cursor == max_chars:
                    # DONE - save to working copy and return
                    name = ''.join(c for c in self.edit_chars if c).strip()
                    if self.edit_field == 'long':
                        self.long_name = name
                    else:
                        self.short_name = name[:4]
                    self.t.screen_mode = MODE_ID
                elif self.edit_cursor == max_chars + 1:
                    # CLEAR
                    self.edit_chars = [''] * max_chars
                elif self.edit_cursor == max_chars + 2:
                    # BACK - discard and return
                    self.t.screen_mode = MODE_ID
            elif event.key == pygame.K_ESCAPE:
                self.t.screen_mode = MODE_ID
        return None

    def _save(self):
        """Apply name changes to device"""
        mesh = self.t.mesh
        if self.long_name and self.long_name != mesh.device_long_name:
            mesh.set_long_name(self.long_name)
        if self.short_name and self.short_name != mesh.device_short_name:
            mesh.set_short_name(self.short_name)
