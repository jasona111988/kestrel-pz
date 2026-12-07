"""
Right-side Curved Conversation Menu
7 cells: 1 frozen (BROADCAST) + 6 scrollable conversations.
Text aligned ON radial lines, rotated to follow radius angle.
Cells ~24px tall, ~50px deep. Centered at 3 o'clock.
Active conversation highlighted. Unread = pulsing label.
BROADCAST follows same color rules as any conversation.
"""

import pygame
import math
import time

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb


try:
    from .. import config
except ImportError:
    import config


class ConvMenuItem:
    """Single item in the conversation menu"""
    def __init__(self, label, item_type, node_id=None, has_unread=False, is_pinned=False):
        self.label = label
        self.item_type = item_type    # 'broadcast', 'conversation'
        self.node_id = node_id
        self.has_unread = has_unread
        self.is_pinned = is_pinned


class ConvMenu:
    """Right-side curved menu for active conversations."""

    TOTAL_CELLS = config.CONV_TOTAL_CELLS
    FROZEN = config.CONV_FROZEN_CELLS
    SCROLL = config.CONV_SCROLL_CELLS

    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.cx = width // 2
        self.cy = height // 2

        self.ARC_START = config.CONV_ARC_START
        self.ARC_SPAN = config.CONV_ARC_SPAN
        self.ARC_END = self.ARC_START + self.ARC_SPAN
        self.BAND_DEPTH = config.CONV_BAND_DEPTH
        self.EDGE_BUFFER = config.CONV_EDGE_BUFFER
        self.SS = config.CONV_SS

        self.outer_r = self.width // 2 - self.EDGE_BUFFER
        self.inner_r = self.outer_r - self.BAND_DEPTH
        self.mid_r = (self.outer_r + self.inner_r) // 2

        self.cell_span = self.ARC_SPAN / self.TOTAL_CELLS

        # Fonts scaled by SS so text is readable after downscale
        self.font = pygame.font.Font(None, config.CONV_FONT_SIZE * self.SS)
        self.font_small = pygame.font.Font(None, round(config.CONV_FONT_SIZE * 0.78) * self.SS)

        # Render surfaces (PERF: only the box around the arc band, not the
        # whole screen, is supersampled and smoothscaled each frame)
        xs, ys = [], []
        for i in range(33):
            a = math.radians(self.ARC_START + self.ARC_SPAN * i / 32)
            for r in (self.outer_r, self.inner_r):
                xs.append(self.cx + math.cos(a) * r)
                ys.append(self.cy - math.sin(a) * r)
        margin = 10
        x0 = max(0, int(min(xs)) - margin)
        y0 = max(0, int(min(ys)) - margin)
        x1 = min(self.width, int(max(xs)) + margin + 1)
        y1 = min(self.height, int(max(ys)) + margin + 1)
        self._ox, self._oy, self._cw, self._ch = x0, y0, x1 - x0, y1 - y0
        self.surface = pygame.Surface(
            (self._cw * self.SS, self._ch * self.SS), pygame.SRCALPHA
        )
        self.line_surface = pygame.Surface(
            (self._cw * self.SS, self._ch * self.SS), pygame.SRCALPHA
        )
        self.phosphor_surface = None

        # Plotter animation
        self.plotter_active = True
        self.plotter_progress = 0.0
        self.plotter_start_time = time.time()
        self.last_drawn_progress = 0.0
        self.maintenance_pen_progress = 0.0
        self.pulse_time = 0

        # Items and selection
        self.items = []
        self.selected_index = 0
        self.scroll_offset = 0
        self.focused = False
        self.highlighted = False

        # Active conversation ID — used to highlight current chat
        self.active_conv_id = None

        self.pen_path = []
        self.path_lengths = []
        self.total_path_length = 0
        self._build_pen_path()

    # =========================================================================
    # GEOMETRY
    # =========================================================================
    def _get_arc_point(self, angle_deg, radius, scale=1):
        angle_rad = math.radians(angle_deg)
        # Supersampled points are relative to the cropped render surface
        ox, oy = (self._ox, self._oy) if scale == self.SS and scale != 1 else (0, 0)
        x = (self.cx - ox) * scale + math.cos(angle_rad) * radius * scale
        y = (self.cy - oy) * scale - math.sin(angle_rad) * radius * scale
        return (x, y)

    def _cell_angle_range(self, cell_idx):
        top = self.ARC_END - cell_idx * self.cell_span
        bottom = top - self.cell_span
        return (bottom, top)

    def _cell_center_angle(self, cell_idx):
        bottom, top = self._cell_angle_range(cell_idx)
        return (bottom + top) / 2.0

    def _cell_center_xy(self, cell_idx, scale=1):
        angle = self._cell_center_angle(cell_idx)
        return self._get_arc_point(angle, self.mid_r, scale)

    def get_depth(self):
        return self.BAND_DEPTH + self.EDGE_BUFFER + 10

    # =========================================================================
    # ITEMS
    # =========================================================================
    def set_items(self, items):
        self.items = items
        if self.selected_index >= len(items):
            self.selected_index = max(0, len(items) - 1)

    def _get_cell_item(self, cell_idx):
        if cell_idx < self.FROZEN:
            if cell_idx < len(self.items):
                return self.items[cell_idx]
            return None
        else:
            scroll_pos = cell_idx - self.FROZEN
            item_idx = self.FROZEN + self.scroll_offset + scroll_pos
            if item_idx < len(self.items):
                return self.items[item_idx]
            return None

    def _get_cell_item_index(self, cell_idx):
        if cell_idx < self.FROZEN:
            return cell_idx
        return self.FROZEN + self.scroll_offset + (cell_idx - self.FROZEN)

    def _selected_cell(self):
        idx = self.selected_index
        if idx < self.FROZEN:
            return idx
        scroll_idx = idx - self.FROZEN - self.scroll_offset
        return self.FROZEN + scroll_idx

    def _ensure_selected_visible(self):
        if self.selected_index < self.FROZEN:
            return
        conv_idx = self.selected_index - self.FROZEN
        if conv_idx < self.scroll_offset:
            self.scroll_offset = conv_idx
        elif conv_idx >= self.scroll_offset + self.SCROLL:
            self.scroll_offset = conv_idx - self.SCROLL + 1
        max_scroll = max(0, len(self.items) - self.FROZEN - self.SCROLL)
        self.scroll_offset = max(0, min(self.scroll_offset, max_scroll))

    def _is_active_conv(self, item):
        """Check if this item represents the currently active conversation"""
        if item is None:
            return False
        if item.item_type == 'broadcast':
            from ..lora.constants import CONV_BROADCAST
            return self.active_conv_id == CONV_BROADCAST
        elif item.item_type == 'conversation' and item.node_id:
            return self.active_conv_id == item.node_id
        return False

    def replay_plotter(self):
        self.plotter_progress = 0.0
        self.last_drawn_progress = 0.0
        self.plotter_active = True
        self.plotter_start_time = time.time()
        self.line_surface.fill((0, 0, 0, 0))
        self.phosphor_surface = None
        self.maintenance_pen_progress = 0.0
        self._build_pen_path()

    # =========================================================================
    # PEN PATH
    # =========================================================================
    def _build_pen_path(self):
        ss = self.SS
        outer_r = self.outer_r * ss
        inner_r = self.inner_r * ss

        self.pen_path = []
        self.pen_path.append(('arc', outer_r, self.ARC_START, self.ARC_END))
        self.pen_path.append(('radial', self.ARC_END, outer_r, inner_r))
        self.pen_path.append(('arc', inner_r, self.ARC_END, self.ARC_START))
        self.pen_path.append(('radial', self.ARC_START, inner_r, outer_r))

        for i in range(1, self.TOTAL_CELLS):
            angle = self.ARC_END - i * self.cell_span
            self.pen_path.append(('radial', angle, outer_r, inner_r))

        self.path_lengths = []
        total = 0
        for seg in self.pen_path:
            if seg[0] == 'arc':
                _, radius, start, end = seg
                seg_len = abs(end - start) * math.pi / 180 * radius
            else:
                _, angle, r1, r2 = seg
                seg_len = abs(r2 - r1)
            self.path_lengths.append(seg_len)
            total += seg_len
        self.total_path_length = total

    # =========================================================================
    # DRAWING
    # =========================================================================
    def draw(self, screen):
        if not self.items:
            return

        self._ensure_selected_visible()

        if self.plotter_active:
            elapsed = time.time() - self.plotter_start_time
            self.plotter_progress = min(1.0, elapsed / config.CONV_PLOTTER_DURATION)
            if self.plotter_progress >= 1.0:
                self.plotter_active = False
                self.maintenance_pen_progress = 0.0
        else:
            self.maintenance_pen_progress += config.CONV_PEN_SPEED * 0.016
            if self.maintenance_pen_progress >= 1.0:
                self.maintenance_pen_progress -= 1.0

        self.pulse_time += 0.033
        self._draw_to_surface()

        scaled = pygame.transform.smoothscale(
            self.surface, (self._cw, self._ch)
        )

        if self.phosphor_surface is not None:
            ghost = self.phosphor_surface
            ghost.set_alpha(config.CONV_GHOST_ALPHA)
            screen.blit(ghost, (self._ox, self._oy))

        screen.blit(scaled, (self._ox, self._oy))
        self.phosphor_surface = scaled

    def _draw_to_surface(self):
        self.surface.fill((0, 0, 0, 0))
        ss = self.SS
        outer_r = self.outer_r * ss
        inner_r = self.inner_r * ss
        p = self.plotter_progress

        is_bright_all = self.highlighted and not self.focused

        # Background fill
        if p > 0.1:
            fill_alpha = min(1.0, p * 2)
            self._draw_arc_band_fill(self.ARC_START, self.ARC_END,
                                     inner_r, outer_r,
                                     (int(15 * fill_alpha), int(8 * fill_alpha), 0))

        # Active conversation highlight (always shown)
        if p > 0.3:
            for cell in range(self.TOTAL_CELLS):
                item = self._get_cell_item(cell)
                if self._is_active_conv(item):
                    bot, top = self._cell_angle_range(cell)
                    self._draw_arc_band_fill(bot, top, inner_r, outer_r, _tc((35, 22, 0)))
                    break

        # Unseen messages: the whole cell flashes, not just its label
        # (Jase, 2026-12-07)
        if p > 0.3 and int(self.pulse_time * 2.5) % 2 == 0:
            for cell in range(self.TOTAL_CELLS):
                item = self._get_cell_item(cell)
                if item is not None and item.has_unread:
                    bot, top = self._cell_angle_range(cell)
                    self._draw_arc_band_fill(bot, top, inner_r, outer_r, _tc((70, 45, 0)))

        # Selected cell highlight (when browsing inside)
        if p > 0.3 and self.focused:
            sel_cell = self._selected_cell()
            if 0 <= sel_cell < self.TOTAL_CELLS:
                pulse_val = 0.6 + 0.4 * math.sin(self.pulse_time * 3)
                bot, top = self._cell_angle_range(sel_cell)
                hl_color = (int(50 * pulse_val), int(32 * pulse_val), 0)
                self._draw_arc_band_fill(bot, top, inner_r, outer_r, hl_color)

        # Plotter lines
        if self.plotter_active:
            self._draw_plotter_lines(p)
            self.surface.blit(self.line_surface, (0, 0))
        else:
            self._draw_maintenance_pen()

        # Structural lines
        if p > 0.4:
            line_alpha = min(1.0, (p - 0.4) * 3)
            sel_cell = self._selected_cell() if self.focused else -1

            if is_bright_all:
                base_lc = tuple(int(c * line_alpha) for c in config.COLOR_DIM)
            else:
                base_lc = tuple(int(c * line_alpha) for c in config.COLOR_FAINT)

            bright_lc = tuple(int(c * line_alpha) for c in config.COLOR_BRIGHT)

            for i in range(1, self.TOTAL_CELLS):
                angle = self.ARC_END - i * self.cell_span
                p1 = self._get_arc_point(angle, self.outer_r, ss)
                p2 = self._get_arc_point(angle, self.inner_r, ss)

                adjacent = (i == sel_cell or i == sel_cell + 1) if self.focused else False
                color = bright_lc if adjacent else base_lc
                width = ss * 2 if (adjacent or is_bright_all) else ss
                pygame.draw.line(self.surface, color, p1, p2, width)

            # Edge radials
            for edge_angle in (self.ARC_END, self.ARC_START):
                p1 = self._get_arc_point(edge_angle, self.outer_r, ss)
                p2 = self._get_arc_point(edge_angle, self.inner_r, ss)
                edge_lc = bright_lc if is_bright_all else base_lc
                edge_w = ss * 2 if is_bright_all else ss
                pygame.draw.line(self.surface, edge_lc, p1, p2, edge_w)

            # Arc borders
            outer_c = bright_lc if is_bright_all else base_lc
            self._draw_arc_line(self.outer_r, self.ARC_START, self.ARC_END,
                                outer_c, edge_w, ss)
            self._draw_arc_line(self.inner_r, self.ARC_START, self.ARC_END,
                                outer_c, edge_w, ss)

            # Brighten selected cell border
            if self.focused and 0 <= sel_cell < self.TOTAL_CELLS:
                bot, top = self._cell_angle_range(sel_cell)
                self._draw_arc_line(self.outer_r, bot, top, bright_lc, ss * 2, ss)
                self._draw_arc_line(self.inner_r, bot, top, bright_lc, ss * 2, ss)

        # Text labels
        text_alpha = max(0, min(1, (p - 0.5) / 0.5))
        if text_alpha > 0:
            self._draw_labels(text_alpha)

    # =========================================================================
    # LABELS — Radially aligned, unread = pulse full label
    # =========================================================================
    def _draw_labels(self, alpha):
        ss = self.SS

        for cell in range(self.TOTAL_CELLS):
            item = self._get_cell_item(cell)
            if item is None:
                continue

            item_idx = self._get_cell_item_index(cell)
            is_sel = (item_idx == self.selected_index and self.focused)
            is_active = self._is_active_conv(item)

            center_angle = self._cell_center_angle(cell)
            cx, cy = self._cell_center_xy(cell, ss)

            # Color logic — BROADCAST follows same rules as conversations
            if is_sel:
                base_color = config.COLOR_HIGHLIGHT
            elif is_active:
                base_color = config.COLOR_BRIGHT
            elif item.is_pinned:
                base_color = config.COLOR_TEXT
            else:
                base_color = config.COLOR_DIM

            # Unread = pulse the entire label amber
            if item.has_unread:
                pulse = 0.4 + 0.6 * max(0, math.sin(self.pulse_time * 4))
                base_color = (
                    int(config.COLOR_ALERT[0] * pulse),
                    int(config.COLOR_ALERT[1] * pulse),
                    int(config.COLOR_ALERT[2] * pulse),
                )

            color = tuple(int(c * alpha) for c in base_color)

            # Build label text
            text = item.label[:5]
            if item.is_pinned and item.item_type == 'conversation':
                text = "*" + text[:4]

            text_surf = self.font.render(text, True, color)

            # Rotate to align with radial direction
            rotation = center_angle
            rotated = pygame.transform.rotate(text_surf, rotation)
            rect = rotated.get_rect(center=(int(cx), int(cy)))
            self.surface.blit(rotated, rect)

        # Scroll arrows
        num_convs = len(self.items) - self.FROZEN
        if num_convs > self.SCROLL:
            arrow_color = tuple(int(c * alpha) for c in config.COLOR_DIM)
            if self.scroll_offset > 0:
                arr_angle = self._cell_center_angle(self.FROZEN)
                ax, ay = self._get_arc_point(arr_angle, self.outer_r + 8, ss)
                arr = self.font_small.render("^", True, arrow_color)
                self.surface.blit(arr, (int(ax) - 4 * ss, int(ay) - 5 * ss))
            if self.scroll_offset + self.SCROLL < num_convs:
                arr_angle = self._cell_center_angle(self.TOTAL_CELLS - 1)
                ax, ay = self._get_arc_point(arr_angle, self.outer_r + 8, ss)
                arr = self.font_small.render("v", True, arrow_color)
                self.surface.blit(arr, (int(ax) - 4 * ss, int(ay) - 5 * ss))

    # =========================================================================
    # ARC HELPERS
    # =========================================================================
    def _draw_arc_band_fill(self, start_deg, end_deg, inner_r, outer_r, color):
        ss = self.SS
        points_o = []
        points_i = []
        steps = 12
        for i in range(steps + 1):
            a = start_deg + (end_deg - start_deg) * i / steps
            points_o.append(self._get_arc_point(a, outer_r / ss, ss))
            points_i.append(self._get_arc_point(a, inner_r / ss, ss))
        poly = points_o + points_i[::-1]
        if len(poly) >= 3:
            pygame.draw.polygon(self.surface, color, poly)

    def _draw_arc_line(self, radius, start_deg, end_deg, color, width, ss):
        points = []
        steps = 16
        for i in range(steps + 1):
            a = start_deg + (end_deg - start_deg) * i / steps
            points.append(self._get_arc_point(a, radius, ss))
        if len(points) >= 2:
            pygame.draw.lines(self.surface, color, False, points, width)

    # =========================================================================
    # PLOTTER
    # =========================================================================
    def _draw_plotter_lines(self, progress):
        if progress <= self.last_drawn_progress:
            return
        target_dist = progress * self.total_path_length
        last_dist = self.last_drawn_progress * self.total_path_length
        current_dist = 0
        ss = self.SS

        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_start = current_dist
            seg_end = current_dist + seg_len
            if target_dist > seg_start and last_dist < seg_end:
                draw_end = min(1, (target_dist - seg_start) / seg_len)
                points = self._get_segment_points(seg, draw_end)
                if len(points) >= 2:
                    pygame.draw.lines(self.line_surface, config.COLOR_FAINT,
                                      False, points, ss * 2)
            current_dist = seg_end
        self.last_drawn_progress = progress

    def _draw_maintenance_pen(self):
        ss = self.SS
        pen_dist = self.maintenance_pen_progress * self.total_path_length
        trail_len = self.total_path_length * 0.3
        current_dist = 0

        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_mid = current_dist + seg_len / 2
            dist_behind = pen_dist - seg_mid
            if dist_behind < 0:
                dist_behind += self.total_path_length

            if dist_behind < trail_len:
                boost = 0.25 * (1.0 - dist_behind / trail_len)
            else:
                boost = 0.0

            base = config.COLOR_FAINT
            r = min(255, int(base[0] * (1.0 + boost)))
            g = min(255, int(base[1] * (1.0 + boost)))
            b = min(255, int(base[2] * (1.0 + boost)))

            points = self._get_segment_points(seg, 1.0)
            if len(points) >= 2:
                pygame.draw.lines(self.surface, (r, g, b), False, points, ss * 2)
            current_dist += seg_len

    def _get_segment_points(self, seg, progress):
        ss = self.SS
        if seg[0] == 'arc':
            _, radius, start, end = seg
            actual_end = start + (end - start) * progress
            points = []
            steps = max(2, int(abs(actual_end - start) / 2))
            for i in range(steps + 1):
                a = start + (actual_end - start) * i / steps
                points.append(self._get_arc_point(a, radius / ss, ss))
            return points
        else:
            _, angle, r1, r2 = seg
            actual_r2 = r1 + (r2 - r1) * progress
            p1 = self._get_arc_point(angle, r1 / ss, ss)
            p2 = self._get_arc_point(angle, actual_r2 / ss, ss)
            return [p1, p2]

    # =========================================================================
    # CURVED SUBMENU (Jase, 2026-12-07)
    # The CHAT / DEL CHAT / LEAVE ... actions of the selected item fan out
    # of the side menu as a second, inner arc band beside that item,
    # instead of a box popup.
    # =========================================================================
    SUB_DEPTH = 54          # narrower than the side menu (Jase, 2026-12-07)
    SUB_GAP = 5             # gap between side menu and submenu
    SUB_OPEN_S = 0.22       # grow-out time

    def open_submenu(self):
        """Call when the submenu opens: replays the grow-out."""
        self._sub_t0 = time.time()

    def draw_submenu(self, screen, labels, cursor):
        if not labels:
            return
        ss = self.SS
        n = len(labels)
        cell = self._selected_cell()
        if not 0 <= cell < self.TOTAL_CELLS:
            cell = 0
        # same cell height in pixels as the side menu's cells
        sub_mid = self.inner_r - self.SUB_GAP - self.SUB_DEPTH / 2.0
        span = self.cell_span * self.mid_r / sub_mid
        top = self._cell_center_angle(cell) + n * span / 2.0
        # stay beside the side menu (its arc runs ARC_START..ARC_END,
        # around 0 deg = 3 o'clock)
        top = min(top, self.ARC_END + span)
        bottom = top - n * span
        if bottom < self.ARC_START - span:
            top += (self.ARC_START - span) - bottom
            bottom = top - n * span

        t0 = getattr(self, '_sub_t0', 0.0)
        prog = max(0.0, min(1.0, (time.time() - t0) / self.SUB_OPEN_S))
        ease = 1 - (1 - prog) ** 3
        r_out = self.inner_r - self.SUB_GAP
        r_in_final = r_out - self.SUB_DEPTH
        r_in = r_out - self.SUB_DEPTH * ease

        # bounding box of the band
        xs, ys = [], []
        for i in range(17):
            a = math.radians(bottom + (top - bottom) * i / 16)
            for r in (r_out, r_in_final):
                xs.append(self.cx + math.cos(a) * r)
                ys.append(self.cy - math.sin(a) * r)
        m = 8
        x0, y0 = int(min(xs)) - m, int(min(ys)) - m
        x1, y1 = int(max(xs)) + m + 1, int(max(ys)) + m + 1
        w, h = x1 - x0, y1 - y0
        key = (w, h)
        if getattr(self, '_sub_key', None) != key:
            self._sub_surf = pygame.Surface((w * ss, h * ss), pygame.SRCALPHA)
            self._sub_key = key
        surf = self._sub_surf
        surf.fill((0, 0, 0, 0))

        def pt(angle, radius):
            a = math.radians(angle)
            return ((self.cx - x0 + math.cos(a) * radius) * ss,
                    (self.cy - y0 - math.sin(a) * radius) * ss)

        def band(a0, a1, ri, ro, color):
            steps = 10
            po = [pt(a0 + (a1 - a0) * k / steps, ro) for k in range(steps + 1)]
            pi = [pt(a0 + (a1 - a0) * k / steps, ri) for k in range(steps + 1)]
            pygame.draw.polygon(surf, color, po + pi[::-1])

        def arc(radius, a0, a1, color, width):
            pts = [pt(a0 + (a1 - a0) * k / 16, radius) for k in range(17)]
            pygame.draw.lines(surf, color, False, pts, width)

        band(bottom, top, r_in, r_out, _tc((15, 8, 0)))
        sel = max(0, min(n - 1, cursor))
        pulse = 0.6 + 0.4 * math.sin(self.pulse_time * 3)
        s_top = top - sel * span
        band(s_top - span, s_top, r_in, r_out,
             _tc((int(50 * pulse), int(32 * pulse), 0)))

        faint, bright = config.COLOR_FAINT, config.COLOR_BRIGHT
        arc(r_out, bottom, top, faint, ss)
        arc(r_in, bottom, top, faint, ss)
        for i in range(n + 1):
            a = top - i * span
            edge = (i == sel or i == sel + 1)
            pygame.draw.line(surf, bright if edge else faint,
                             pt(a, r_in), pt(a, r_out), ss * 2 if edge else ss)
        arc(r_out, s_top - span, s_top, bright, ss * 2)
        arc(r_in, s_top - span, s_top, bright, ss * 2)

        if ease > 0.6:
            alpha = (ease - 0.6) / 0.4
            if not hasattr(self, '_sub_font'):
                self._sub_font = pygame.font.Font(
                    None, round(config.CONV_FONT_SIZE * 0.68) * ss)
            r_mid = (r_out + r_in) / 2.0
            for i, label in enumerate(labels):
                a = top - (i + 0.5) * span
                base = config.COLOR_HIGHLIGHT if i == sel else config.COLOR_DIM
                color = tuple(int(c * alpha) for c in base)
                txt = self._sub_font.render(label, True, color)
                rot = pygame.transform.rotate(txt, a)
                surf.blit(rot, rot.get_rect(center=tuple(int(v) for v in pt(a, r_mid))))

        screen.blit(pygame.transform.smoothscale(surf, (w, h)), (x0, y0))
