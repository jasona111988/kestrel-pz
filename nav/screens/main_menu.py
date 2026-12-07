"""
SAT NAV Main Menu Screen
Visual style matches ATLAS launcher main menu exactly:
  Outlined text with letter spacing, selection box, subtle pulse,
  CRT render-in on selection change, boot reveal, select flash.
"""
import pygame
import math
import time
import random
from .. import config
from .base_screen import BaseScreen


try:
    from ...common.theme import c as _theme_c
except ImportError:
    def _theme_c(rgb):
        return rgb


class MainMenuScreen(BaseScreen):
    """Main menu with navigation options - ATLAS launcher style"""

    def __init__(self, screen):
        super().__init__(screen)
        self.menu_items = config.MAIN_MENU_ITEMS
        self.selected_index = 0
        self.pulse_time = 0

        # Select flash
        self.select_flash_time = 0
        self.select_flash_active = False
        self.select_flash_target = None

        # Boot reveal
        self.reveal_start = time.time()
        self.reveal_duration = 0.8
        self.revealed = False

        # Fonts - match launcher
        # Atlas main menu sizes (screens/main_menu.py: title 48, items 36);
        # items a little smaller so nav's 6 items fit the round screen
        self.font_title_large = pygame.font.Font(None, 48)
        self.font_item = pygame.font.Font(None, 30)
        self.letter_spacing = 3
        self.box_pad_x = 20
        self.box_pad_y = 6

        # Text colors - match launcher exactly
        self.outline_color = _theme_c((150, 90, 0))
        self.fill_color = config.COLOR_TEXT
        self.fill_alpha = 160

        # Subtle pulse - match launcher
        self.pulse_speed = 6.8
        self.pulse_amount = 0.10

        # CRT render-in effect on selection change
        self.render_in_time = 0
        self.render_in_duration = 0.75
        self.render_in_active = False

        # EXIT MAP? confirm (Back on this menu), NO picked first, so an extra
        # knob hold doesn't drop out of the map by accident (Jase, 2026-12-07)
        self.exit_confirm = False
        self.exit_requested = False
        self._saved_index = 0

    _CONFIRM_ITEMS = [('NO', None), ('YES', None)]

    def open_exit_confirm(self):
        if self.select_flash_active:
            return
        self._saved_index = self.selected_index
        self.exit_confirm = True
        self.menu_items = self._CONFIRM_ITEMS
        self.selected_index = 0
        self.render_in_time = time.time()
        self.render_in_active = True

    def close_exit_confirm(self):
        self.exit_confirm = False
        self.menu_items = config.MAIN_MENU_ITEMS
        self.selected_index = self._saved_index
        self.render_in_time = time.time()
        self.render_in_active = True

    def handle_input(self, event):
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_UP:
                self.handle_rotary(-1)
                return True
            elif event.key == pygame.K_DOWN:
                self.handle_rotary(1)
                return True
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.handle_rotary_press()
                return True
        return False

    def handle_rotary(self, direction):
        if self.select_flash_active:
            return
        old = self.selected_index
        self.selected_index = (self.selected_index + direction) % len(self.menu_items)
        if self.selected_index != old:
            self.render_in_time = time.time()
            self.render_in_active = True

    def handle_rotary_press(self):
        if self.select_flash_active:
            return
        if self.exit_confirm:
            if self.selected_index == 1:
                self.exit_requested = True
            else:
                self.close_exit_confirm()
            return
        self.select_flash_active = True
        self.select_flash_time = time.time()
        self.select_flash_target = self.menu_items[self.selected_index][1]

    def update(self, dt):
        self.pulse_time += dt

        if self.render_in_active:
            if time.time() - self.render_in_time > self.render_in_duration:
                self.render_in_active = False

        if self.select_flash_active:
            elapsed = time.time() - self.select_flash_time
            if elapsed > 0.4:
                self.select_flash_active = False
                self.next_state = self.select_flash_target
                self.select_flash_target = None

        if not self.revealed and time.time() - self.reveal_start > self.reveal_duration:
            self.revealed = True

    # -- Pulse --

    def _line_pulse(self, line_index):
        phase = self.pulse_time * self.pulse_speed + line_index * 0.7
        return 1.0 + self.pulse_amount * math.sin(phase * math.pi * 2)

    def _pulsed_fill(self, pulse):
        return (
            min(255, int(self.fill_color[0] * pulse)),
            min(255, int(self.fill_color[1] * pulse)),
            min(255, int(self.fill_color[2] * pulse)),
        )

    # -- Text rendering (from ATLAS launcher main_menu.py) --

    def _draw_outlined_text(self, text, center_x, y, font, pulse=1.0, spaced=False):
        fill_rgb = self._pulsed_fill(pulse)

        if spaced and self.letter_spacing > 0:
            total_width = 0
            char_widths = []
            for ch in text:
                w = font.render(ch, True, (255, 255, 255)).get_width()
                char_widths.append(w)
                total_width += w + self.letter_spacing
            total_width -= self.letter_spacing

            start_x = center_x - total_width // 2
            current_x = start_x

            for idx, ch in enumerate(text):
                ch_h = font.get_height()
                cy = y - ch_h // 2

                os_surf = font.render(ch, True, self.outline_color)
                for dx, dy in [(-1, -1), (0, -1), (1, -1), (-1, 0),
                               (1, 0), (-1, 1), (0, 1), (1, 1)]:
                    self.screen.blit(os_surf, (current_x + dx, cy + dy))

                fill_surf = font.render(ch, True, fill_rgb).convert_alpha()
                fill_surf.set_alpha(self.fill_alpha)
                self.screen.blit(fill_surf, (current_x, cy))

                current_x += char_widths[idx] + self.letter_spacing
        else:
            outline_surface = font.render(text, True, self.outline_color)
            fill_surface = font.render(text, True, fill_rgb).convert_alpha()
            fill_surface.set_alpha(self.fill_alpha)

            ox = center_x - fill_surface.get_width() // 2
            oy = y - fill_surface.get_height() // 2

            for dx, dy in [(-1, -1), (0, -1), (1, -1), (-1, 0),
                           (1, 0), (-1, 1), (0, 1), (1, 1)]:
                self.screen.blit(outline_surface, (ox + dx, oy + dy))
            self.screen.blit(fill_surface, (ox, oy))

    def _spaced_text_width(self, text, font):
        total = 0
        for ch in text:
            total += font.render(ch, True, (255, 255, 255)).get_width() + self.letter_spacing
        return total - self.letter_spacing

    def _draw_render_in_text(self, text, center_x, y, font, box_w, box_h):
        elapsed = time.time() - self.render_in_time
        progress = min(1.0, elapsed / self.render_in_duration)

        temp_w = box_w + 20
        temp_h = box_h + 10
        temp = pygame.Surface((temp_w, temp_h), pygame.SRCALPHA)
        temp.fill((0, 0, 0, 0))

        fill_rgb = self._pulsed_fill(self._line_pulse(self.selected_index + 1))

        if self.letter_spacing > 0:
            total_width = 0
            char_widths = []
            for ch in text:
                w = font.render(ch, True, (255, 255, 255)).get_width()
                char_widths.append(w)
                total_width += w + self.letter_spacing
            total_width -= self.letter_spacing

            start_x = temp_w // 2 - total_width // 2
            current_x = start_x

            for idx, ch in enumerate(text):
                ch_h = font.get_height()
                cy = temp_h // 2 - ch_h // 2

                os_surf = font.render(ch, True, self.outline_color)
                for dx, dy in [(-1, -1), (0, -1), (1, -1), (-1, 0),
                               (1, 0), (-1, 1), (0, 1), (1, 1)]:
                    temp.blit(os_surf, (current_x + dx, cy + dy))

                fill_surf = font.render(ch, True, fill_rgb).convert_alpha()
                fill_surf.set_alpha(self.fill_alpha)
                temp.blit(fill_surf, (current_x, cy))

                current_x += char_widths[idx] + self.letter_spacing

        dest_x = center_x - temp_w // 2
        dest_y = y - temp_h // 2

        if progress < 0.3:
            phase = progress / 0.3
            slice_h = max(2, temp_h // 6)
            for sy in range(0, temp_h, slice_h):
                sh = min(slice_h, temp_h - sy)
                strip = temp.subsurface(pygame.Rect(0, sy, temp_w, sh)).copy()
                max_offset = int(19 * (1.0 - phase))
                offset = random.randint(-max_offset, max_offset)
                strip_alpha = min(255, int(255 * phase * 1.5))
                strip.set_alpha(strip_alpha)
                self.screen.blit(strip, (dest_x + offset, dest_y + sy))

            if random.random() < 0.4:
                scan_y = random.randint(0, temp_h - 2)
                scan_surf = pygame.Surface((temp_w, 2), pygame.SRCALPHA)
                scan_surf.fill((*self.outline_color, int(100 * (1.0 - phase))))
                self.screen.blit(scan_surf, (dest_x, dest_y + scan_y))

        elif progress < 0.7:
            phase = (progress - 0.3) / 0.4
            wobble = int(4 * (1.0 - phase))
            ox = random.randint(-wobble, wobble) if wobble > 0 else 0
            self.screen.blit(temp, (dest_x + ox, dest_y))

            num_dots = int(20 * (1.0 - phase))
            for _ in range(num_dots):
                sx = dest_x + random.randint(0, temp_w - 1)
                sy_dot = dest_y + random.randint(0, temp_h - 1)
                brightness = random.randint(120, 200)
                self.screen.set_at((sx, sy_dot), (brightness, int(brightness * 0.65), 0))

        else:
            self.screen.blit(temp, (dest_x, dest_y))

    # -- Render --

    def render(self):
        self.screen.fill(config.COLOR_BG)

        elapsed = time.time() - self.reveal_start
        reveal_progress = min(1.0, elapsed / self.reveal_duration)

        # -- Title --
        title_y = 100
        if reveal_progress > 0.05:
            self._draw_outlined_text("EXIT MAP?" if self.exit_confirm else "SAT/NAV",
                                     self.center_x, title_y,
                                     self.font_title_large, pulse=self._line_pulse(0),
                                     spaced=True)

        # -- Menu items --
        start_y = 168
        line_spacing = 46

        for i, (label, state_key) in enumerate(self.menu_items):
            line_reveal_threshold = 0.2 + (i * 0.1)
            if reveal_progress < line_reveal_threshold:
                continue

            y = start_y + i * line_spacing
            is_selected = (i == self.selected_index)

            # Selection flash
            if self.select_flash_active and is_selected:
                flash_elapsed = time.time() - self.select_flash_time
                if int(flash_elapsed * 12) % 2 != 0:
                    continue

            text_w = self._spaced_text_width(label, self.font_item)
            text_h = self.font_item.get_height()

            if is_selected and self.render_in_active:
                self._draw_render_in_text(label, self.center_x, y, self.font_item,
                                          text_w + self.box_pad_x * 2,
                                          text_h + self.box_pad_y * 2)
            else:
                self._draw_outlined_text(label, self.center_x, y,
                                         self.font_item, pulse=self._line_pulse(i + 1),
                                         spaced=True)

            # Selection box
            if is_selected:
                box_rect = pygame.Rect(
                    self.center_x - text_w // 2 - self.box_pad_x,
                    y - text_h // 2 - self.box_pad_y,
                    text_w + self.box_pad_x * 2,
                    text_h + self.box_pad_y * 2
                )
                pygame.draw.rect(self.screen, self.outline_color, box_rect, 1)

        # CRT effects and mask
        self.apply_crt_effects()
        self.draw_round_mask()
