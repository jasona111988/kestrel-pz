"""
Curved Hemispherical Menu for Comm Terminal
Adapted from ATLAS GPS Map
"""
import pygame
import math
import time
import random

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb


try:
    from .. import config
except ImportError:
    import config

# Menu geometry constants
# Overall menu size. 1.0 = original size (backup: atlas_mini_backup_before_menu_scale_2026-11-27.tgz).
# Scales the arc length, band thickness and fonts together.
MENU_SCALE = 1.2

_ARC_CENTER = 269.5                       # bottom of the screen
MENU_ARC_SPAN = 100 * MENU_SCALE
MENU_ARC_START = _ARC_CENTER - MENU_ARC_SPAN / 2
MENU_EDGE_BUFFER = 8
MENU_BAND_BUTTONS = round(24 * MENU_SCALE)
MENU_BAND_INFO = round(24 * MENU_SCALE)
MENU_BAND_METER = round(10 * MENU_SCALE)
MENU_SS = 3

# Initial plotter animation
MENU_PLOTTER_DURATION = 0.5        # Seconds to draw initial menu
MENU_FLASH_DURATION = 1.0          # Flash decay time during initial draw

# Phosphor refresh effect
MENU_PEN_SPEED = 20.0              # How fast pen races around path
MENU_TRAIL_LENGTH = 0.3            # % of path that's brighter (0.0-1.0)
MENU_TRAIL_BOOST = 1.0            # Max brightness boost (0.25 = 25%)
MENU_BASE_COLOR_KEY = 'DIM'      # Base line color: 'FAINT', 'DIM', or 'TEXT'

# Ghost/phosphor overlay
MENU_GHOST_ALPHA_ACTIVE = 140      # During plotter animation (base)
MENU_GHOST_ALPHA_ACTIVE_BOOST = 90 # Added based on instability
MENU_GHOST_ALPHA_IDLE = 65         # Constant subtle ghost
MENU_GHOST_ALPHA_JITTER = 70       # When jitter triggers

# Jitter / CRT instability
MENU_JITTER_CHANCE = 0.01          # Chance per frame when idle (0.0-1.0)
MENU_JITTER_MAX_X = 1              # Max horizontal jitter pixels
MENU_JITTER_MAX_Y = 0              # Max vertical jitter pixels
MENU_INSTABILITY_START = 0.2       # Instability at start of plotter
MENU_INSTABILITY_STATIC = 30       # Max static dots during plotter
MENU_INSTABILITY_JITTER_X = 1      # Jitter multiplier during plotter
MENU_INSTABILITY_JITTER_Y = 1      # Jitter multiplier during plotter

# Initial draw pen dot
MENU_PEN_DOT_RADIUS = 1.9          # Pen dot size (multiplied by SS)
MENU_PEN_DOT_COLOR = (180, 140, 50)
MENU_PEN_DOT_CENTER_COLOR = (200, 160, 80)  # Long phosphor decay


class CurvedMenu:
    """Curved hemispherical menu with pen plotter animation"""
    
    def __init__(self, width, height, buttons, info_segments=3):
        self.width = width
        self.height = height
        self.buttons = buttons
        self.num_info_segments = info_segments
        
        self.SS = MENU_SS
        self.ARC_START = MENU_ARC_START
        self.ARC_SPAN = MENU_ARC_SPAN
        self.EDGE_BUFFER = MENU_EDGE_BUFFER
        self.BAND_BUTTONS = MENU_BAND_BUTTONS
        self.BAND_INFO = MENU_BAND_INFO
        self.BAND_METER = MENU_BAND_METER
        
        self.menu_font = pygame.font.Font(None, round(18 * MENU_SCALE) * self.SS)
        self.menu_font_info = pygame.font.Font(None, round(19 * MENU_SCALE) * self.SS)
        
        self._compute_crop()
        self.menu_surface = pygame.Surface(
            (self._cw * self.SS, self._ch * self.SS), pygame.SRCALPHA
        )
        self.menu_line_surface = pygame.Surface(
            (self._cw * self.SS, self._ch * self.SS), pygame.SRCALPHA
        )
        self.menu_phosphor_surface = None
        
        self.plotter_active = True
        self.plotter_progress = 0.0
        self.plotter_start_time = time.time()
        self.last_drawn_progress = 0.0
        self.flash_lines = []
        self.pulse_time = 0
        
        self.maintenance_pen_progress = 0.0
        self.maintenance_pen_speed = MENU_PEN_SPEED
        
        self.selected_button = 0
        self.info_values = [""] * info_segments
        self.level = 0.0
        
        self.button_angles = []
        self.button_boundaries = []
        self._calculate_button_positions()
        
        self.pen_path = []
        self.path_lengths = []
        self.total_path_length = 0
        self._build_pen_path()
    
    def _calculate_button_positions(self):
        num_buttons = len(self.buttons)
        unit_size = self.ARC_SPAN / num_buttons
        
        self.button_angles = []
        self.button_boundaries = []
        current_angle = self.ARC_START
        
        for _ in self.buttons:
            start = current_angle
            end = current_angle + unit_size
            center = current_angle + unit_size / 2
            
            self.button_angles.append(center)
            self.button_boundaries.append((start, end))
            current_angle = end
    
    def _compute_crop(self):
        """Screen-space bounding box of the menu band.

        PERF: the menu used to be drawn on a full-screen supersampled surface
        and smoothscaled every frame (~80 ms on a Pi Zero 2W). Only the bottom
        band is ever drawn, so we render and scale just that box instead.
        """
        outer_r = self.width // 2 - self.EDGE_BUFFER
        inner_r = outer_r - self.BAND_BUTTONS - self.BAND_INFO - self.BAND_METER
        cx, cy = self.width // 2, self.height // 2
        xs, ys = [], []
        steps = 64
        for i in range(steps + 1):
            a = math.radians(self.ARC_START + self.ARC_SPAN * i / steps)
            for r in (outer_r, inner_r):
                xs.append(cx + math.cos(a) * r)
                ys.append(cy - math.sin(a) * r)
        margin = 12
        x0 = max(0, int(min(xs)) - margin)
        y0 = max(0, int(min(ys)) - margin)
        x1 = min(self.width, int(max(xs)) + margin + 1)
        y1 = min(self.height, int(max(ys)) + margin + 1)
        self._ox, self._oy = x0, y0
        self._cw, self._ch = x1 - x0, y1 - y0

    def _info_bounds(self):
        """Angle ranges of the three info boxes (inner row).

        With 6+ buttons the boxes line up with the last button edges (original
        layout); with fewer buttons the row is split into equal thirds, as in
        the SSTV menu, so the info row never disappears."""
        nb = len(self.button_boundaries)
        end = self.ARC_START + self.ARC_SPAN
        if nb >= 6:
            return [
                (self.ARC_START, self.button_boundaries[nb - 2][0]),
                (self.button_boundaries[nb - 2][0], self.button_boundaries[nb - 1][0]),
                (self.button_boundaries[nb - 1][0], end),
            ]
        third = self.ARC_SPAN / 3
        return [
            (self.ARC_START, self.ARC_START + third),
            (self.ARC_START + third, self.ARC_START + 2 * third),
            (self.ARC_START + 2 * third, end),
        ]

    def _get_arc_point(self, angle_deg, radius, scale=1):
        # Points at supersample scale are relative to the cropped menu surface
        angle_rad = math.radians(angle_deg)
        ox, oy = (self._ox, self._oy) if scale == self.SS else (0, 0)
        cx = (self.width // 2 - ox) * scale
        cy = (self.height // 2 - oy) * scale
        x = cx + math.cos(angle_rad) * radius
        y = cy - math.sin(angle_rad) * radius
        return (x, y)
    
    def _build_pen_path(self):
        outer_radius = (self.width // 2 - self.EDGE_BUFFER) * self.SS
        middle_radius = outer_radius - self.BAND_BUTTONS * self.SS
        inner_radius = middle_radius - self.BAND_INFO * self.SS
        meter_radius = inner_radius - self.BAND_METER * self.SS
        
        self.pen_path = []
        
        # Draw each button as a box: outer arc → right line down → middle arc back → left line up
        for i in range(len(self.buttons)):
            start_ang, end_ang = self.button_boundaries[i]
            self.pen_path.append(('arc', outer_radius, start_ang, end_ang))
            self.pen_path.append(('line', end_ang, outer_radius, middle_radius))
            self.pen_path.append(('arc', middle_radius, end_ang, start_ang))
            self.pen_path.append(('line', start_ang, middle_radius, outer_radius))
        
        # Draw info segments as boxes
        for start_ang, end_ang in self._info_bounds():
            self.pen_path.append(('arc', middle_radius, start_ang, end_ang))
            self.pen_path.append(('line', end_ang, middle_radius, inner_radius))
            self.pen_path.append(('arc', inner_radius, end_ang, start_ang))
            self.pen_path.append(('line', start_ang, inner_radius, middle_radius))
        
        # Meter ring
        end_deg = self.ARC_START + self.ARC_SPAN
        self.pen_path.append(('arc', inner_radius, self.ARC_START, end_deg))
        self.pen_path.append(('line', end_deg, inner_radius, meter_radius))
        self.pen_path.append(('arc', meter_radius, end_deg, self.ARC_START))
        self.pen_path.append(('line', self.ARC_START, meter_radius, inner_radius))
        
        self.path_lengths = []
        total = 0
        for seg in self.pen_path:
            if seg[0] == 'arc':
                _, radius, start, end = seg
                arc_len = abs(end - start) * math.pi / 180 * radius
                self.path_lengths.append(arc_len)
                total += arc_len
            else:
                _, angle, r1, r2 = seg
                line_len = abs(r2 - r1)
                self.path_lengths.append(line_len)
                total += line_len
        
        self.total_path_length = total
    
    def _get_points_for_segment(self, seg, seg_progress):
        if seg[0] == 'arc':
            _, radius, start, end = seg
            actual_end = start + (end - start) * seg_progress
            points = []
            steps = max(2, int(abs(actual_end - start) / 2))
            for i in range(steps + 1):
                angle = start + (actual_end - start) * i / steps
                points.append(self._get_arc_point(angle, radius, self.SS))
            return points
        else:
            _, angle, r1, r2 = seg
            actual_r2 = r1 + (r2 - r1) * seg_progress
            p1 = self._get_arc_point(angle, r1, self.SS)
            p2 = self._get_arc_point(angle, actual_r2, self.SS)
            return [p1, p2]
    
    def _get_pen_position(self, progress):
        target_dist = progress * self.total_path_length
        current_dist = 0
        
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_end_dist = current_dist + seg_len
            
            if target_dist <= seg_end_dist:
                seg_progress = (target_dist - current_dist) / seg_len if seg_len > 0 else 0
                
                if seg[0] == 'arc':
                    _, radius, start, end = seg
                    angle = start + (end - start) * seg_progress
                    return self._get_arc_point(angle, radius, self.SS)
                else:
                    _, angle, r1, r2 = seg
                    r = r1 + (r2 - r1) * seg_progress
                    return self._get_arc_point(angle, r, self.SS)
            
            current_dist = seg_end_dist
        
        last_seg = self.pen_path[-1]
        if last_seg[0] == 'arc':
            _, radius, start, end = last_seg
            return self._get_arc_point(end, radius, self.SS)
        else:
            _, angle, r1, r2 = last_seg
            return self._get_arc_point(angle, r2, self.SS)
    
    def _draw_pen_path_incremental(self, progress):
        last_progress = self.last_drawn_progress
        if progress <= last_progress:
            return
        
        target_dist = progress * self.total_path_length
        last_dist = last_progress * self.total_path_length
        current_dist = 0
        current_time = time.time()
        
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_start_dist = current_dist
            seg_end_dist = current_dist + seg_len
            
            if target_dist > seg_start_dist and last_dist < seg_end_dist:
                draw_start = max(0, (last_dist - seg_start_dist) / seg_len)
                draw_end = min(1, (target_dist - seg_start_dist) / seg_len)
                
                if draw_end > draw_start:
                    points = self._get_points_for_segment(seg, draw_end)
                    if len(points) >= 2:
                        pygame.draw.lines(
                            self.menu_line_surface, config.COLOR_FAINT,
                            False, points, self.SS * 2
                        )
                        self.flash_lines.append(
                            (points, config.COLOR_FAINT, self.SS * 2, current_time)
                        )
            
            current_dist = seg_end_dist
        
        self.last_drawn_progress = progress
    
    def _draw_flash_effects(self, surface):
        """Draw phosphor refresh - just slightly brighter than base"""
        current_time = time.time()
        active_flashes = []
        
        for points, base_color, width, timestamp in self.flash_lines:
            age = current_time - timestamp
            if age < MENU_FLASH_DURATION:
                # Very subtle - just 15-20% brighter than base, fading back
                intensity = 0.2 * (1.0 - (age / MENU_FLASH_DURATION))
                
                flash_r = min(255, int(base_color[0] * (1.0 + intensity)))
                flash_g = min(255, int(base_color[1] * (1.0 + intensity)))
                flash_b = min(255, int(base_color[2] * (1.0 + intensity)))
                
                if len(points) >= 2:
                    pygame.draw.lines(
                        surface, (flash_r, flash_g, flash_b),
                        False, points, width
                    )
                active_flashes.append((points, base_color, width, timestamp))
        
        self.flash_lines = active_flashes
    
    def _draw_segment_fill(self, surface, start_deg, end_deg, inner_radius, outer_radius, color):
        points_outer = []
        points_inner = []
        steps = 12
        
        for i in range(steps + 1):
            angle = start_deg + (end_deg - start_deg) * i / steps
            points_outer.append(self._get_arc_point(angle, outer_radius, self.SS))
            points_inner.append(self._get_arc_point(angle, inner_radius, self.SS))
        
        polygon_points = points_outer + points_inner[::-1]
        pygame.draw.polygon(surface, color, polygon_points)
    
    def _draw_curved_text(self, surface, text, center_angle_deg, radius, color,
                          font=None, max_span_deg=None):
        """Draw text letter by letter along the arc so it follows the menu's
        curve. Letters are spaced by their real widths. If the text is wider
        than max_span_deg, the spacing is tightened first, then the letters
        are scaled down, instead of letters overlapping."""
        if not text:
            return
        if font is None:
            font = self.menu_font
        widths = [font.size(ch)[0] for ch in text]
        gap = font.size(' ')[0] * 0.8          # similar to the old spaced look
        n_gaps = max(0, len(text) - 1)
        total = sum(widths) + gap * n_gaps
        scale = 1.0
        if max_span_deg:
            max_len = math.radians(max_span_deg) * radius * 0.86
            if total > max_len:
                gap = max(font.size(' ')[0] * 0.15,
                          gap - (total - max_len) / max(1, n_gaps))
                total = sum(widths) + gap * n_gaps
                if total > max_len:
                    scale = max_len / total
                    total = max_len
        # Bottom arc: increasing angle runs left -> right on screen
        pos = -total / 2.0
        for ch, w in zip(text, widths):
            w2 = w * scale
            mid = pos + w2 / 2.0
            pos += w2 + gap * scale
            if ch == ' ':
                continue
            angle = center_angle_deg + math.degrees(mid / radius)
            glyph = font.render(ch, True, color)
            if scale < 1.0:
                glyph = pygame.transform.smoothscale(
                    glyph, (max(1, int(glyph.get_width() * scale)),
                            max(1, int(glyph.get_height() * scale))))
            rotated = pygame.transform.rotate(glyph, angle - 270)
            x, y = self._get_arc_point(angle, radius, self.SS)
            surface.blit(rotated, rotated.get_rect(center=(x, y)))

    def _draw_curved_text_letters(self, surface, text, start_angle_deg, end_angle_deg,
                                  radius, color, font=None):
        """Kept for compatibility: text centred in a box between two angles."""
        self._draw_curved_text(surface, text, (start_angle_deg + end_angle_deg) / 2,
                               radius, color, font, max_span_deg=end_angle_deg - start_angle_deg)

    def _draw_maintenance_pen(self, surface):
        """Draw all lines with brightness based on distance from pen - rolling phosphor wave"""
        pen_dist = self.maintenance_pen_progress * self.total_path_length
        trail_length = self.total_path_length * 0.3  # 30% of path is the bright trail
        
        current_dist = 0
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_mid_dist = current_dist + seg_len / 2
            
            # Calculate distance behind the pen (wrapping)
            dist_behind = pen_dist - seg_mid_dist
            if dist_behind < 0:
                dist_behind += self.total_path_length
            
            # Brightness based on how recently pen passed
            if dist_behind < trail_length:
                boost = 0.25 * (1.0 - dist_behind / trail_length)  # 0 to 25% brighter
            else:
                boost = 0.0
            
            # Draw segment with boosted color
            base = config.COLOR_FAINT
            r = min(255, int(base[0] * (1.0 + boost)))
            g = min(255, int(base[1] * (1.0 + boost)))
            b = min(255, int(base[2] * (1.0 + boost)))
            
            points = self._get_points_for_segment(seg, 1.0)
            if len(points) >= 2:
                pygame.draw.lines(surface, (r, g, b), False, points, self.SS * 2)
            
            current_dist += seg_len
    
    def _draw_level_meter(self, surface):
        """Draw curved level meter in innermost ring"""
        if self.level <= 0:
            return
        
        outer_radius = (self.width // 2 - self.EDGE_BUFFER) * self.SS
        middle_radius = outer_radius - self.BAND_BUTTONS * self.SS
        inner_radius = middle_radius - self.BAND_INFO * self.SS
        meter_outer = inner_radius
        meter_inner = inner_radius - self.BAND_METER * self.SS
        
        center_angle = self.ARC_START + self.ARC_SPAN / 2
        max_spread = self.ARC_SPAN / 2 * self.level
        start_angle = center_angle - max_spread
        end_angle = center_angle + max_spread
        
        points_outer = []
        points_inner = []
        steps = max(4, int(max_spread))
        
        for i in range(steps + 1):
            angle = start_angle + (end_angle - start_angle) * i / steps
            points_outer.append(self._get_arc_point(angle, meter_outer, self.SS))
            points_inner.append(self._get_arc_point(angle, meter_inner, self.SS))
        
        if len(points_outer) >= 2:
            polygon_points = points_outer + points_inner[::-1]
            intensity = 0.6 + 0.4 * self.level
            meter_color = (
                int(config.COLOR_BRIGHT[0] * intensity),
                int(config.COLOR_BRIGHT[1] * intensity),
                int(config.COLOR_BRIGHT[2] * intensity)
            )
            pygame.draw.polygon(surface, meter_color, polygon_points)
    
    def _draw_menu_to_surface(self, button_states=None, button_disabled=None):
        self.menu_surface.fill((0, 0, 0, 0))
        
        outer_radius = (self.width // 2 - self.EDGE_BUFFER) * self.SS
        middle_radius = outer_radius - self.BAND_BUTTONS * self.SS
        inner_radius = middle_radius - self.BAND_INFO * self.SS
        meter_radius = inner_radius - self.BAND_METER * self.SS
        
        p = self.plotter_progress
        
        fill_alpha = min(1.0, p * 1.5)
        if fill_alpha > 0:
            points_outer = []
            points_inner = []
            steps = 32
            
            for i in range(steps + 1):
                angle = self.ARC_START + self.ARC_SPAN * i / steps
                points_outer.append(self._get_arc_point(angle, outer_radius, self.SS))
                points_inner.append(self._get_arc_point(angle, meter_radius, self.SS))
            
            polygon_points = points_outer + points_inner[::-1]
            band_bg = _tc((20, 12, 0))
            fill_color = (
                int(band_bg[0] * fill_alpha),
                int(band_bg[1] * fill_alpha),
                int(band_bg[2] * fill_alpha)
            )
            pygame.draw.polygon(self.menu_surface, fill_color, polygon_points)
            
            if p > 0.3:
                blink_on = int(self.pulse_time * 4) % 2 == 0
                if blink_on and 0 <= self.selected_button < len(self.button_boundaries):
                    start_ang, end_ang = self.button_boundaries[self.selected_button]
                    fill_col = _tc((50, 32, 0))
                    self._draw_segment_fill(
                        self.menu_surface, start_ang, end_ang,
                        middle_radius, outer_radius, fill_col
                    )
                
                if button_states:
                    for i, active in enumerate(button_states):
                        if active and i < len(self.button_boundaries):
                            start_ang, end_ang = self.button_boundaries[i]
                            active_fill = _tc((70, 45, 0))
                            self._draw_segment_fill(
                                self.menu_surface, start_ang, end_ang,
                                middle_radius, outer_radius, active_fill
                            )
                    # cursor on a lit (ON) button: blinks brighter so it still shows (Jase, 2026-12-02)
                    sb = self.selected_button
                    if (blink_on and 0 <= sb < len(button_states) and button_states[sb]
                            and sb < len(self.button_boundaries)):
                        start_ang, end_ang = self.button_boundaries[sb]
                        self._draw_segment_fill(self.menu_surface, start_ang, end_ang,
                                                middle_radius, outer_radius, _tc((120, 78, 0)))
        
        self._draw_pen_path_incremental(p)
        
        if self.plotter_active:
            # During initial draw, show base lines + flash
            self.menu_surface.blit(self.menu_line_surface, (0, 0))
            self._draw_flash_effects(self.menu_surface)
        else:
            # After initial draw, maintenance pen draws everything with rolling brightness
            pass
        
        if p > 0.5:
            self._draw_level_meter(self.menu_surface)
        
        if self.plotter_active and p > 0.01:
            pen_x, pen_y = self._get_pen_position(p)
            pen_radius = int(self.SS * MENU_PEN_DOT_RADIUS)
            pygame.draw.circle(self.menu_surface, _tc(MENU_PEN_DOT_COLOR), (int(pen_x), int(pen_y)), pen_radius)
            pygame.draw.circle(self.menu_surface, _tc(MENU_PEN_DOT_CENTER_COLOR), (int(pen_x), int(pen_y)), pen_radius // 2)
        
        text_alpha = max(0, min(1, (p - 0.7) / 0.3))
        if text_alpha > 0:
            button_radius = outer_radius - (self.BAND_BUTTONS * self.SS) // 2
            
            for i, btn in enumerate(self.buttons):
                angle = self.button_angles[i]
                is_selected = (i == self.selected_button)
                
                is_active = False
                if button_states and i < len(button_states):
                    is_active = button_states[i]
                
                is_disabled = False
                if button_disabled and i < len(button_disabled):
                    is_disabled = button_disabled[i]
                
                # Determine color based on state
                if is_disabled:
                    base_color = config.COLOR_FAINT  # Greyed out
                elif is_active and is_selected:
                    base_color = config.COLOR_HIGHLIGHT
                elif is_active:
                    base_color = config.COLOR_BRIGHT
                elif is_selected:
                    base_color = config.COLOR_HIGHLIGHT
                else:
                    base_color = config.COLOR_DIM
                
                color = (
                    int(base_color[0] * text_alpha),
                    int(base_color[1] * text_alpha),
                    int(base_color[2] * text_alpha)
                )
                self._draw_curved_text(self.menu_surface, btn, angle, button_radius, color,
                                       max_span_deg=self.button_boundaries[i][1] - self.button_boundaries[i][0])
            
            # Info row
            info_radius = middle_radius - (self.BAND_INFO * self.SS) // 2
            pulse = 0.85 + 0.15 * math.sin(self.pulse_time * 2)
            dim_color = (
                int(config.COLOR_DIM[0] * text_alpha * pulse),
                int(config.COLOR_DIM[1] * text_alpha * pulse),
                int(config.COLOR_DIM[2] * text_alpha * pulse)
            )
            
            for i, (seg_start, seg_end) in enumerate(self._info_bounds()):
                if i < len(self.info_values) and self.info_values[i]:
                    self._draw_curved_text(self.menu_surface, self.info_values[i],
                                           (seg_start + seg_end) / 2, info_radius,
                                           dim_color, self.menu_font_info,
                                           max_span_deg=seg_end - seg_start)

        if not self.plotter_active:
            self._draw_maintenance_pen(self.menu_surface)
    
    def replay_plotter(self):
        self.plotter_progress = 0.0
        self.last_drawn_progress = 0.0
        self.plotter_active = True
        self.plotter_start_time = time.time()
        self.flash_lines = []
        self.menu_line_surface.fill((0, 0, 0, 0))
        self.menu_phosphor_surface = None
        self.maintenance_pen_progress = 0.0
        self.__dict__.pop('_frame_cache', None)
    
    def set_info(self, index, value):
        if 0 <= index < len(self.info_values):
            self.info_values[index] = value
    
    def set_level(self, level):
        self.level = max(0.0, min(1.0, level))
    
    # PERF: rendering the supersampled menu and smoothscaling it is the most
    # expensive thing on screen. Once the plotter intro has finished, the menu
    # only changes with a handful of inputs, so finished frames are cached.
    # The rolling "maintenance pen" and info pulse are quantized into a few
    # phases (the pen already jumps about a third of the path per frame).
    _CACHE_PEN_STEPS = 8
    _CACHE_PULSE_STEPS = 4
    _CACHE_MAX = 80

    def _render_scaled(self, button_states, button_disabled):
        wave = getattr(self, 'waveform', None)
        cacheable = not self.plotter_active and (wave is None or not wave.any())
        if not cacheable:
            self._draw_menu_to_surface(button_states, button_disabled)
            return pygame.transform.smoothscale(self.menu_surface, (self._cw, self._ch))

        pen_q = int(self.maintenance_pen_progress * self._CACHE_PEN_STEPS) % self._CACHE_PEN_STEPS
        blink = int(self.pulse_time * 4) % 2
        pulse_q = int(self.pulse_time * 2 / (2 * math.pi) * self._CACHE_PULSE_STEPS) % self._CACHE_PULSE_STEPS
        if not any(self.info_values):
            pulse_q = 0  # pulse only affects the info row text
        key = (pen_q, blink, pulse_q, self.selected_button,
               tuple(button_states or ()), tuple(button_disabled or ()),
               tuple(self.info_values), round(self.level, 2), tuple(self.buttons))
        cache = self.__dict__.setdefault('_frame_cache', {})
        scaled = cache.get(key)
        if scaled is None:
            real_pen = self.maintenance_pen_progress
            # Render the pen at the bucket's phase so a key always maps to one picture
            self.maintenance_pen_progress = pen_q / self._CACHE_PEN_STEPS
            self._draw_menu_to_surface(button_states, button_disabled)
            self.maintenance_pen_progress = real_pen
            scaled = pygame.transform.smoothscale(self.menu_surface, (self._cw, self._ch))
            if len(cache) >= self._CACHE_MAX:
                cache.pop(next(iter(cache)))
            cache[key] = scaled
        scaled.set_alpha(255)  # undo ghost alpha from a previous frame
        return scaled

    def draw(self, screen, button_states=None, button_disabled=None):
        plotter_duration = MENU_PLOTTER_DURATION
        
        if self.plotter_active:
            elapsed = time.time() - self.plotter_start_time
            self.plotter_progress = min(1.0, elapsed / plotter_duration)
            if self.plotter_progress >= 1.0:
                self.plotter_active = False
                self.maintenance_pen_progress = 0.0
        else:
            self.maintenance_pen_progress += self.maintenance_pen_speed * 0.016
            if self.maintenance_pen_progress >= 1.0:
                self.maintenance_pen_progress -= 1.0
        
        self.pulse_time += 0.033
        
        scaled = self._render_scaled(button_states, button_disabled)
        
        if self.plotter_active:
            progress = self.plotter_progress
            if progress < 0.4:
                instability = MENU_INSTABILITY_START
            elif progress < 0.75:
                instability = MENU_INSTABILITY_START - ((progress - 0.4) / 0.35) * (MENU_INSTABILITY_START * 0.5)
            else:
                instability = MENU_INSTABILITY_START * 0.5 - ((progress - 0.75) / 0.25) * (MENU_INSTABILITY_START * 0.25)
            
            jitter_x = random.randint(-int(instability * MENU_INSTABILITY_JITTER_X), int(instability * MENU_INSTABILITY_JITTER_X))
            jitter_y = random.randint(-int(instability * MENU_INSTABILITY_JITTER_Y), int(instability * MENU_INSTABILITY_JITTER_Y))
            
            if self.menu_phosphor_surface is not None:
                ghost = self.menu_phosphor_surface
                ghost.set_alpha(int(MENU_GHOST_ALPHA_ACTIVE + instability * MENU_GHOST_ALPHA_ACTIVE_BOOST))
                screen.blit(ghost, (self._ox + -jitter_x, self._oy + -jitter_y))
            
            scaled.set_alpha(255)
            screen.blit(scaled, (self._ox + jitter_x, self._oy + jitter_y))

            num_static = int(instability * MENU_INSTABILITY_STATIC)
            for _ in range(num_static):
                x = random.randint(10, self.width - 10)
                y = random.randint(self.height - 110, self.height)
                brightness = random.randint(140, 255)
                screen.set_at((x, y), _tc((brightness, int(brightness * 0.65), 0)))
            
            self.menu_phosphor_surface = scaled
        else:
            if random.random() < MENU_JITTER_CHANCE:
                jitter_x = random.randint(-MENU_JITTER_MAX_X, MENU_JITTER_MAX_X)
                jitter_y = random.randint(-MENU_JITTER_MAX_Y, MENU_JITTER_MAX_Y)
                if self.menu_phosphor_surface is not None:
                    ghost = self.menu_phosphor_surface
                    ghost.set_alpha(MENU_GHOST_ALPHA_JITTER)
                    screen.blit(ghost, (self._ox + -jitter_x, self._oy + -jitter_y))
                scaled.set_alpha(255)
                screen.blit(scaled, (self._ox + jitter_x, self._oy + jitter_y))
            else:
                if self.menu_phosphor_surface is not None:
                    ghost = self.menu_phosphor_surface
                    ghost.set_alpha(MENU_GHOST_ALPHA_IDLE)
                    screen.blit(ghost, (self._ox + 0, self._oy + 0))
                scaled.set_alpha(255)
                screen.blit(scaled, (self._ox + 0, self._oy + 0))
            self.menu_phosphor_surface = scaled
