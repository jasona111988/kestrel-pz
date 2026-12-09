"""
ATLAS Main Menu Screen
Classic boot-menu style: title at top, program options stacked vertically
Rotary encoder scrolls selection, enter launches module
Selected item has CRT render-in effect when selection changes
Unread LoRa message indicator on COMM TERMINAL entry
"""
import pygame
import math
import time
import random
from .base_screen import BaseScreen
from ..common import config

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb



class MainMenuScreen(BaseScreen):
    """Main launcher menu - program selector"""

    def __init__(self, screen, master_settings=None):
        super().__init__(screen, master_settings)

        self.menu_items = list(config.MAIN_MENU_ITEMS)
        self.menu_items.append(('SETTINGS', config.STATE_SETTINGS))

        self.selected_index = 0
        self.pulse_time = 0

        self.select_flash_time = 0
        self.select_flash_active = False
        self.select_flash_target = None

        self.reveal_start = time.time()
        self.reveal_duration = 0.8
        self.revealed = False

        # Larger text for the 480x480 round display
        self.font_title_large = pygame.font.Font(None, 48)
        self.font_item = pygame.font.Font(None, 36)
        self.letter_spacing = 3
        self.box_pad_x = 20
        self.box_pad_y = 8

        # Vertical layout: title, gap, then the items; the whole block is
        # centered on the screen's center line
        self.title_to_items = 74   # title center -> first item center
        self.line_spacing = 52     # item center -> next item center
        # Nudge the whole block down: centred by the numbers it still looked
        # high on the round screen (Jase, 2026-11-28). 0 = mathematically centred.
        self.y_offset = 34

        # Text colors
        self.outline_color = _tc((150, 90, 0))
        self.fill_color = config.COLOR_TEXT
        self.fill_alpha = 160

        # Subtle pulse
        self.pulse_speed = 6.8
        self.pulse_amount = 0.10

        # CRT render-in effect on selection change
        self.render_in_time = 0
        self.render_in_duration = 0.75
        self.render_in_active = False

        # Shared state reference (set by state_manager via set_shared_data)
        self.shared_state = None

    def set_shared_data(self, shared_state):
        """Receive shared state dict from the launcher state manager"""
        self.shared_state = shared_state

    def handle_rotary(self, direction):
        if self.select_flash_active:
            return
        old = self.selected_index
        self.selected_index = (self.selected_index + direction) % len(self.menu_items)
        if self.selected_index != old:
            self.render_in_time = time.time()
            self.render_in_active = True

    def handle_select(self):
        if self.select_flash_active:
            return
        self.select_flash_active = True
        self.select_flash_time = time.time()
        self.select_flash_target = self.menu_items[self.selected_index][1]

    def handle_back(self):
        self.next_state = '__quit__'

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

    def _line_pulse(self, line_index):
        phase = self.pulse_time * self.pulse_speed + line_index * 0.7
        return 1.0 + self.pulse_amount * math.sin(phase * math.pi * 2)

    def _pulsed_fill(self, pulse):
        return (
            min(255, int(self.fill_color[0] * pulse)),
            min(255, int(self.fill_color[1] * pulse)),
            min(255, int(self.fill_color[2] * pulse)),
        )

    def _draw_outlined_text(self, text, center_x, y, font, pulse=1.0, spaced=False):
        """Draw text: solid dark outline behind, bright semi-transparent fill on top."""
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

    def _draw_render_in_text(self, text, center_x, y, font, box_w, box_h):
        """Draw selected text with CRT render-in effect."""
        elapsed = time.time() - self.render_in_time
        progress = min(1.0, elapsed / self.render_in_duration)

        # Render the text normally to a temp surface
        temp_w = box_w + 20
        temp_h = box_h + 10
        temp = pygame.Surface((temp_w, temp_h), pygame.SRCALPHA)
        temp.fill((0, 0, 0, 0))

        # Draw the outlined text onto temp surface centered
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

        # Now apply CRT render-in distortion to the temp surface
        dest_x = center_x - temp_w // 2
        dest_y = y - temp_h // 2

        if progress < 0.3:
            # Phase 1: horizontal slices offset, partial visibility
            phase = progress / 0.3
            slice_h = max(2, temp_h // 6)
            for sy in range(0, temp_h, slice_h):
                sh = min(slice_h, temp_h - sy)
                strip = temp.subsurface(pygame.Rect(0, sy, temp_w, sh)).copy()

                # Horizontal offset that decays
                max_offset = int(19 * (1.0 - phase))
                offset = random.randint(-max_offset, max_offset)

                # Fade in from left to right
                strip_alpha = min(255, int(255 * phase * 1.5))
                strip.set_alpha(strip_alpha)

                self.screen.blit(strip, (dest_x + offset, dest_y + sy))

            # Scanline flash across the text area
            if random.random() < 0.4:
                scan_y = random.randint(0, temp_h - 2)
                scan_surf = pygame.Surface((temp_w, 2), pygame.SRCALPHA)
                scan_surf.fill((*self.outline_color, int(100 * (1.0 - phase))))
                self.screen.blit(scan_surf, (dest_x, dest_y + scan_y))

        elif progress < 0.7:
            # Phase 2: mostly resolved, slight wobble
            phase = (progress - 0.3) / 0.4
            wobble = int(4 * (1.0 - phase))
            ox = random.randint(-wobble, wobble) if wobble > 0 else 0
            self.screen.blit(temp, (dest_x + ox, dest_y))

            # Sparse static dots
            num_dots = int(20 * (1.0 - phase))
            for _ in range(num_dots):
                sx = dest_x + random.randint(0, temp_w - 1)
                sy_dot = dest_y + random.randint(0, temp_h - 1)
                brightness = random.randint(120, 200)
                self.screen.set_at((sx, sy_dot), _tc((brightness, int(brightness * 0.65), 0)))

        else:
            # Phase 3: clean, done
            self.screen.blit(temp, (dest_x, dest_y))

    def _spaced_text_width(self, text, font):
        total = 0
        for ch in text:
            total += font.render(ch, True, (255, 255, 255)).get_width() + self.letter_spacing
        return total - self.letter_spacing

    def _draw_unread_indicator(self, x, y):
        """Draw a blinking amber dot indicating unread LoRa messages."""
        if int(self.pulse_time * 2) % 2 == 0:
            return
        color = self._pulsed_fill(self._line_pulse(1))
        pygame.draw.circle(self.screen, color, (x, y - 1), 3)

    def render(self):
        # 90-degree knob: the knob's angle picks the item (common/knob_abs.py)
        try:
            from ..common import knob_abs
            knob_abs.claim(len(self.menu_items), lambda: self.selected_index, 'main',
                           set_index=lambda i: setattr(self, 'selected_index', i))
        except Exception:
            pass
        self.screen.fill(config.COLOR_BG)

        elapsed = time.time() - self.reveal_start
        reveal_progress = min(1.0, elapsed / self.reveal_duration)

        # -- Layout: center the title + items block vertically --
        n = len(self.menu_items)
        title_h = self.font_title_large.get_height()
        item_box_h = self.font_item.get_height() + self.box_pad_y * 2
        block_top_from_title = -title_h // 2
        block_bottom_from_title = self.title_to_items + (n - 1) * self.line_spacing + item_box_h // 2
        title_y = (self.center_y + self.y_offset
                   - (block_top_from_title + block_bottom_from_title) // 2)

        # -- Title --
        if reveal_progress > 0.05:
            self._draw_outlined_text("ATLAS RADIOVISION", self.center_x, title_y,
                                     self.font_title_large, pulse=self._line_pulse(0),
                                     spaced=True)

        # -- Menu items --
        start_y = title_y + self.title_to_items
        line_spacing = self.line_spacing

        # Check unread count from shared state
        lora_unread = 0
        if self.shared_state:
            lora_unread = self.shared_state.get('lora_unread', 0)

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
                # CRT render-in effect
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

            # Unread indicator for COMM TERMINAL
            if state_key == config.STATE_MODULE_COMM and lora_unread > 0:
                dot_x = self.center_x + text_w // 2 + 10
                self._draw_unread_indicator(dot_x, y)

        self.apply_crt_and_mask()
