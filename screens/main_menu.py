"""
ATLAS Main Menu Screen
Classic boot-menu style: title at top, program options stacked vertically
Rotary encoder scrolls selection, enter launches module
Selected item has CRT render-in effect when selection changes
Unread LoRa message indicator on COMM TERMINAL entry
COMM TERMINAL unfolds COMRAD / MESH NETWORK under it with little branch
lines; the items below slide down (Jase, 2026-12-17). Back folds it again.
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

        self.selected_index = 0          # index into _visible()
        self.pulse_time = 0
        # COMM TERMINAL group (config.COMM_SUBMENU)
        self.sub_items = list(getattr(config, 'COMM_SUBMENU', []))
        self.expanded = False
        self.expand_p = 0.0              # 0 folded .. 1 unfolded (animated)
        self.expand_speed = 1 / 0.25     # per second
        self.font_child = pygame.font.Font(None, 30)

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

    def _visible(self):
        """[(label, state, is_child)] as shown: the COMM TERMINAL group's
        programs sit right under it while it is unfolded."""
        out = []
        for label, state in self.menu_items:
            out.append((label, state, False))
            if state == config.STATE_MODULE_COMM and self.expanded:
                out.extend((l, st, True) for l, st in self.sub_items)
        return out

    def _comm_index(self):
        return next(i for i, (l, st, ch) in enumerate(self._visible())
                    if st == config.STATE_MODULE_COMM and not ch)

    def _set_selected(self, i):
        if i != self.selected_index:
            self.selected_index = i
            self.render_in_time = time.time()
            self.render_in_active = True

    def set_expanded(self, on):
        if on == self.expanded or not self.sub_items:
            return
        self.expanded = on
        ci = self._comm_index()
        # unfolding puts the cursor on the first program under COMM TERMINAL
        self._set_selected(ci + 1 if on else ci)

    def collapse_on_back(self):
        """Back with the group open folds it (instead of leaving the menu)."""
        if self.expanded and not self.select_flash_active:
            self.set_expanded(False)
            return True
        return False

    def handle_rotary(self, direction):
        if self.select_flash_active:
            return
        n = len(self._visible())
        self._set_selected((self.selected_index + direction) % n)

    def handle_select(self):
        if self.select_flash_active:
            return
        vis = self._visible()
        label, state, child = vis[min(self.selected_index, len(vis) - 1)]
        if state == config.STATE_MODULE_COMM and not child and self.sub_items:
            self.set_expanded(not self.expanded)      # COMM TERMINAL folds / unfolds
            return
        self.select_flash_active = True
        self.select_flash_time = time.time()
        self.select_flash_target = state

    def dial_select(self, top_index):
        """Dialled 1-5: that top-level item (2 = COMM TERMINAL unfolds)."""
        if self.select_flash_active or not 0 <= top_index < len(self.menu_items):
            return
        state = self.menu_items[top_index][1]
        if state != config.STATE_MODULE_COMM:
            self.expanded = False
        vis = self._visible()
        i = next(k for k, (l, st, ch) in enumerate(vis) if st == state and not ch)
        self._set_selected(i)
        self.handle_select()

    def handle_back(self):
        if self.collapse_on_back():
            return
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

        step = self.expand_speed * min(dt, 0.1)
        if self.expanded:
            self.expand_p = min(1.0, self.expand_p + step)
        else:
            self.expand_p = max(0.0, self.expand_p - step)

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

    # COMM TERMINAL unfolded: spacing between the rows (pixels)
    EXP_TOP_GAP = 44        # SSTV -> COMM TERMINAL
    EXP_FIRST_CHILD = 36    # COMM TERMINAL -> first program under it
    EXP_CHILD_GAP = 32      # between the programs under it
    EXP_AFTER_CHILD = 38    # last program -> TELETYPE

    def _draw_item(self, label, cx, y, font, is_selected, line_index):
        if is_selected and self.select_flash_active:
            if int((time.time() - self.select_flash_time) * 12) % 2 != 0:
                return
        text_w = self._spaced_text_width(label, font)
        text_h = font.get_height()
        if is_selected and self.render_in_active:
            self._draw_render_in_text(label, cx, y, font, text_w + self.box_pad_x * 2,
                                      text_h + self.box_pad_y * 2)
        else:
            self._draw_outlined_text(label, cx, y, font, pulse=self._line_pulse(line_index),
                                     spaced=True)
        if is_selected:
            pad_y = self.box_pad_y if font is self.font_item else 5
            box_rect = pygame.Rect(cx - text_w // 2 - self.box_pad_x, y - text_h // 2 - pad_y,
                                   text_w + self.box_pad_x * 2, text_h + pad_y * 2)
            pygame.draw.rect(self.screen, self.outline_color, box_rect, 1)

    def render(self):
        # 90-degree knob: the knob's angle picks the item (common/knob_abs.py)
        try:
            from ..common import knob_abs
            knob_abs.claim(len(self._visible()), lambda: self.selected_index, 'main',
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

        # Check unread counts from shared state
        lora_unread = 0
        comrad_unread = 0
        if self.shared_state:
            lora_unread = self.shared_state.get('lora_unread', 0)
            comrad_unread = self.shared_state.get('comrad_unread', 0) or 0

        # COMM TERMINAL group: items below slide down by `push` while its
        # programs unfold (positions eased between folded and unfolded)
        p = self.expand_p
        e = p * p * (3 - 2 * p)
        n_sub = len(self.sub_items)
        top_gap = line_spacing + (self.EXP_TOP_GAP - line_spacing) * e
        comm_i = next((k for k, (l, st) in enumerate(self.menu_items)
                       if st == config.STATE_MODULE_COMM), None)
        sub_block = (self.EXP_FIRST_CHILD + (n_sub - 1) * self.EXP_CHILD_GAP
                     + self.EXP_AFTER_CHILD) if n_sub else 0
        push = (sub_block - top_gap) * e if n_sub else 0
        vis = self._visible()
        sel = min(self.selected_index, len(vis) - 1)
        sel_state, sel_child = vis[sel][1], vis[sel][2]

        comm_y = None
        comm_w = 0
        for i, (label, state_key) in enumerate(self.menu_items):
            line_reveal_threshold = 0.2 + (i * 0.1)
            if reveal_progress < line_reveal_threshold:
                continue
            y = start_y + i * top_gap
            if comm_i is not None and i > comm_i:
                y += push
            y = int(y)
            is_selected = (state_key == sel_state and not sel_child)
            text_w = self._spaced_text_width(label, self.font_item)
            if state_key == config.STATE_MODULE_COMM:
                comm_y, comm_w = y, text_w
            self._draw_item(label, self.center_x, y, self.font_item, is_selected, i + 1)
            # unread dot: COMM TERMINAL shows the mesh's and ComRad's
            if state_key == config.STATE_MODULE_COMM and (lora_unread > 0 or comrad_unread > 0):
                self._draw_unread_indicator(self.center_x + text_w // 2 + 10, y)

        # the programs under COMM TERMINAL, with branch lines
        if comm_y is not None and n_sub and e > 0.02:
            col = self.outline_color
            bx = self.center_x - comm_w // 2 + 14
            y0 = comm_y + self.font_item.get_height() // 2 + 2
            ys = [int(comm_y + self.EXP_FIRST_CHILD * e + k * self.EXP_CHILD_GAP * e) for k in range(n_sub)]
            pygame.draw.line(self.screen, col, (bx, y0), (bx, int(y0 + (ys[-1] - y0) * min(1.0, e * 1.3))), 2)
            if e > 0.55:
                for k, (label, state_key) in enumerate(self.sub_items):
                    y = ys[k]
                    tw = self._spaced_text_width(label, self.font_child)
                    lx = bx + 22
                    pygame.draw.line(self.screen, col, (bx, y), (lx - 6, y), 2)
                    is_selected = sel_child and state_key == sel_state
                    self._draw_item(label, lx + tw // 2, y, self.font_child, is_selected, 2 + k)
                    unread = comrad_unread if state_key == config.STATE_MODULE_COMRAD else lora_unread
                    if unread and unread > 0:
                        self._draw_unread_indicator(lx + tw + 10, y)

        self.apply_crt_and_mask()
