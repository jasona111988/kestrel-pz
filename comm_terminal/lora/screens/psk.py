"""
Channel Passphrase Entry Screen
8-character passphrase for PBKDF2-derived private channel key.
"""

import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from ..constants import MODE_CFG
from .. import CHANNEL_PUBLIC
from .slot_typing import type_into

# Passphrase entry
PSK_MAX_CHARS = 8
PSK_CHARS = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'


class PskScreen:
    """Enter channel passphrase for private key derivation"""

    def __init__(self, terminal):
        self.t = terminal
        self.chars = [''] * PSK_MAX_CHARS
        self.cursor = 0       # 0..7 = chars, 8=SET, 9=CLEAR, 10=BACK
        self.editing = False
        self.char_index = 0

    def enter(self):
        self.chars = [''] * PSK_MAX_CHARS
        self.cursor = 0
        self.editing = False
        self.char_index = 1  # Start at 'A'

    def draw(self):
        t = self.t
        draw_text_centered(t.screen, "CHANNEL KEY", 80,
                           t.font_large, config.COLOR_BRIGHT)

        draw_text_centered(t.screen, "SAME KEY = SAME CHANNEL", 105,
                           t.font_small, config.COLOR_FAINT)

        # Draw character slots
        slot_width = 38
        slot_gap = 5
        total_width = PSK_MAX_CHARS * slot_width + (PSK_MAX_CHARS - 1) * slot_gap
        start_x = (config.SCREEN_WIDTH - total_width) // 2
        y = 125

        for i in range(PSK_MAX_CHARS):
            x = start_x + i * (slot_width + slot_gap)

            is_selected = (self.cursor == i)
            is_editing = is_selected and self.editing

            if is_editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT,
                                 (x, y, slot_width, 48))
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_DIM if not self.chars[i] else config.COLOR_TEXT

            pygame.draw.rect(t.screen, color, (x, y, slot_width, 48), 2)

            if is_editing:
                char = PSK_CHARS[self.char_index]
                if char == ' ':
                    char = '_'
            else:
                char = self.chars[i] if self.chars[i] else '_'

            char_surf = t.font_hex.render(char, True, color)
            char_rect = char_surf.get_rect(center=(x + slot_width // 2, y + 24))
            t.screen.blit(char_surf, char_rect)

        # Preview of passphrase
        preview = ''.join(c for c in self.chars if c)
        if preview:
            draw_text_centered(t.screen, f"KEY: {preview}", 195,
                               t.font_medium, config.COLOR_TEXT)
        else:
            draw_text_centered(t.screen, "(enter passphrase)", 195,
                               t.font_medium, config.COLOR_DIM)

        # Bottom buttons: SET, CLEAR, BACK
        menu_y = 225
        menu_items = ['SET', 'CLEAR']  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        menu_indices = [PSK_MAX_CHARS, PSK_MAX_CHARS + 1, PSK_MAX_CHARS + 2]
        menu_width = 75
        menu_spacing = 18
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

        # Help text
        draw_text_centered(t.screen, "ALL TERMINALS USE SAME PASSPHRASE",
                           menu_y + 40, t.font_small, config.COLOR_FAINT)

    def handle_key(self, event):
        # keyboard typing goes straight into the slot (Jase, 2026-12-05)
        _c = type_into(event, PSK_CHARS, self.chars, self.cursor)
        if _c is not None:
            self.cursor, self.editing = _c, False
            return None
        total_items = PSK_MAX_CHARS + 2  # chars + SET + CLEAR

        if self.editing:
            if event.key == pygame.K_UP:
                self.char_index = (self.char_index - 1) % len(PSK_CHARS)
            elif event.key == pygame.K_DOWN:
                self.char_index = (self.char_index + 1) % len(PSK_CHARS)
            elif event.key == pygame.K_RETURN:
                char = PSK_CHARS[self.char_index]
                self.chars[self.cursor] = char if char != ' ' else ''
                self.editing = False
                if self.cursor < PSK_MAX_CHARS - 1:
                    self.cursor += 1
            elif event.key == pygame.K_ESCAPE:
                self.editing = False
        else:
            if event.key == pygame.K_UP:
                self.cursor = (self.cursor - 1) % total_items
            elif event.key == pygame.K_DOWN:
                self.cursor = (self.cursor + 1) % total_items
            elif event.key == pygame.K_RETURN:
                if self.cursor < PSK_MAX_CHARS:
                    self.editing = True
                    current = self.chars[self.cursor]
                    if current and current in PSK_CHARS:
                        self.char_index = PSK_CHARS.index(current)
                    else:
                        self.char_index = 1  # 'A'
                elif self.cursor == PSK_MAX_CHARS:
                    self._confirm()
                elif self.cursor == PSK_MAX_CHARS + 1:
                    self.chars = [''] * PSK_MAX_CHARS
                elif self.cursor == PSK_MAX_CHARS + 2:
                    self._cancel()
            elif event.key == pygame.K_ESCAPE:
                self._cancel()
        return None

    def _confirm(self):
        """Derive key from passphrase and apply private channel"""
        passphrase = ''.join(c for c in self.chars if c).strip()
        if not passphrase:
            return
        self.t.mesh.set_channel_private_passphrase(passphrase)
        self.t.screen_mode = MODE_CFG

    def _cancel(self):
        """Cancel - revert channel to public and return"""
        self.t.mesh.channel_mode = CHANNEL_PUBLIC
        self.t.screen_mode = MODE_CFG
