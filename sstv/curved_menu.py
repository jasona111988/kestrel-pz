"""
Curved Hemispherical Menu for SSTV Terminal
Adapted from ATLAS GPS Map
"""
import pygame
import math
import time
import random
import numpy as np
import config

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb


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
MENU_BAND_METER = round(16 * MENU_SCALE)  # Wider for waveform
MENU_SS = 3

# Initial plotter animation
MENU_PLOTTER_DURATION = 0.5
MENU_FLASH_DURATION = 1.0

# Phosphor refresh effect
MENU_PEN_SPEED = 20.0
MENU_TRAIL_LENGTH = 0.3
MENU_TRAIL_BOOST = 1.0
MENU_BASE_COLOR_KEY = 'DIM'

# Ghost/phosphor overlay
MENU_GHOST_ALPHA_ACTIVE = 140
MENU_GHOST_ALPHA_ACTIVE_BOOST = 90
MENU_GHOST_ALPHA_IDLE = 65
MENU_GHOST_ALPHA_JITTER = 70

# Jitter / CRT instability
MENU_JITTER_CHANCE = 0.01
MENU_JITTER_MAX_X = 1
MENU_JITTER_MAX_Y = 0
MENU_INSTABILITY_START = 0.2
MENU_INSTABILITY_STATIC = 30
MENU_INSTABILITY_JITTER_X = 1
MENU_INSTABILITY_JITTER_Y = 1

# Initial draw pen dot
MENU_PEN_DOT_RADIUS = 1.9
MENU_PEN_DOT_COLOR = (180, 140, 50)
MENU_PEN_DOT_CENTER_COLOR = (200, 160, 80)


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
        self.selected_info = None     # info box picked with the knob (mode box -> settings menu)
        self.info_values = [""] * info_segments
        self.level = 0.0
        self.waveform = np.zeros(64, dtype=np.float32)
        self.progress = None   # 0..1 = curved TX progress bar above the meter (Jase, 2026-12-02)
        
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
        """Angle ranges of the info boxes (inner row).
        2 boxes: wide MODE box (60%) + STATUS box (40%).
        3 boxes: original layout (lines up with the last two buttons)."""
        start, span = self.ARC_START, self.ARC_SPAN
        end = start + span
        if self.num_info_segments == 2:
            split = start + span * 0.6
            return [(start, split), (split, end)]
        num_btn = len(self.buttons)
        if num_btn >= 6:
            return [
                (start, self.button_boundaries[num_btn - 2][0]),
                (self.button_boundaries[num_btn - 2][0], self.button_boundaries[num_btn - 1][0]),
                (self.button_boundaries[num_btn - 1][0], end),
            ]
        if num_btn >= 3:
            third = span / 3
            return [(start, start + third), (start + third, start + 2 * third), (start + 2 * third, end)]
        return [(start, end)]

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
        
        for i in range(len(self.buttons)):
            start_ang, end_ang = self.button_boundaries[i]
            self.pen_path.append(('arc', outer_radius, start_ang, end_ang))
            self.pen_path.append(('line', end_ang, outer_radius, middle_radius))
            self.pen_path.append(('arc', middle_radius, end_ang, start_ang))
            self.pen_path.append(('line', start_ang, middle_radius, outer_radius))
        
        info_bounds = self._info_bounds()
        
        for start_ang, end_ang in info_bounds:
            self.pen_path.append(('arc', middle_radius, start_ang, end_ang))
            self.pen_path.append(('line', end_ang, middle_radius, inner_radius))
            self.pen_path.append(('arc', inner_radius, end_ang, start_ang))
            self.pen_path.append(('line', start_ang, inner_radius, middle_radius))
        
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
            return self._get_arc_point(last_seg[3], last_seg[1], self.SS)
        else:
            return self._get_arc_point(last_seg[1], last_seg[3], self.SS)
    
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
                draw_end = min(1, (target_dist - seg_start_dist) / seg_len)
                points = self._get_points_for_segment(seg, draw_end)
                if len(points) >= 2:
                    pygame.draw.lines(self.menu_line_surface, config.COLOR_FAINT, False, points, self.SS * 2)
                    self.flash_lines.append((points, config.COLOR_FAINT, self.SS * 2, current_time))
            current_dist = seg_end_dist
        self.last_drawn_progress = progress
    
    def _draw_flash_effects(self, surface):
        current_time = time.time()
        active = []
        for points, base_color, width, timestamp in self.flash_lines:
            age = current_time - timestamp
            if age < MENU_FLASH_DURATION:
                intensity = 0.2 * (1.0 - age / MENU_FLASH_DURATION)
                fc = (
                    min(255, int(base_color[0] * (1.0 + intensity))),
                    min(255, int(base_color[1] * (1.0 + intensity))),
                    min(255, int(base_color[2] * (1.0 + intensity)))
                )
                if len(points) >= 2:
                    pygame.draw.lines(surface, fc, False, points, width)
                active.append((points, base_color, width, timestamp))
        self.flash_lines = active
    
    def _draw_segment_fill(self, surface, start_deg, end_deg, inner_radius, outer_radius, color):
        points_outer = []
        points_inner = []
        steps = 12
        for i in range(steps + 1):
            angle = start_deg + (end_deg - start_deg) * i / steps
            points_outer.append(self._get_arc_point(angle, outer_radius, self.SS))
            points_inner.append(self._get_arc_point(angle, inner_radius, self.SS))
        pygame.draw.polygon(surface, color, points_outer + points_inner[::-1])
    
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
        pen_dist = self.maintenance_pen_progress * self.total_path_length
        trail_length = self.total_path_length * 0.3
        current_dist = 0
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_mid_dist = current_dist + seg_len / 2
            dist_behind = pen_dist - seg_mid_dist
            if dist_behind < 0:
                dist_behind += self.total_path_length
            if dist_behind < trail_length:
                boost = 0.25 * (1.0 - dist_behind / trail_length)
            else:
                boost = 0.0
            base = config.COLOR_FAINT
            r = min(255, int(base[0] * (1.0 + boost)))
            g = min(255, int(base[1] * (1.0 + boost)))
            b = min(255, int(base[2] * (1.0 + boost)))
            points = self._get_points_for_segment(seg, 1.0)
            if len(points) >= 2:
                pygame.draw.lines(surface, (r, g, b), False, points, self.SS * 2)
            current_dist += seg_len
    
    def _draw_waveform_screen(self, screen, jx=0, jy=0):
        """PERF: live waveform drawn directly on screen at 1x with anti-aliased
        lines, so the (cached) supersampled menu doesn't need re-rendering
        every frame just because the waveform wiggles."""
        outer_radius = self.width // 2 - self.EDGE_BUFFER
        inner_radius = outer_radius - self.BAND_BUTTONS - self.BAND_INFO
        meter_inner = inner_radius - self.BAND_METER
        meter_center = (inner_radius + meter_inner) / 2
        meter_half = (inner_radius - meter_inner) / 2 * 0.8
        start_ang = self.ARC_START
        span = self.ARC_SPAN
        num_samples = len(self.waveform)
        num_points = 60
        cx, cy = self.width // 2 + jx, self.height // 2 + jy
        center_points, wave_points = [], []
        for i in range(num_points + 1):
            t = i / num_points
            a = math.radians(start_ang + span * t)
            ca, sa = math.cos(a), math.sin(a)
            center_points.append((cx + ca * meter_center, cy - sa * meter_center))
            idx = max(0, min(num_samples - 1, int(t * (num_samples - 1))))
            r = meter_center + float(self.waveform[idx]) * meter_half
            wave_points.append((cx + ca * r, cy - sa * r))
        faint = tuple(int(c * 0.6) for c in config.COLOR_FAINT[:3])
        pygame.draw.aalines(screen, faint, False, center_points)
        glow = (config.COLOR_BRIGHT[0] // 3, config.COLOR_BRIGHT[1] // 3, config.COLOR_BRIGHT[2] // 3)
        pygame.draw.lines(screen, glow, False, wave_points, 2)
        pygame.draw.aalines(screen, config.COLOR_BRIGHT, False, wave_points)

    def _draw_progress_screen(self, screen, jx=0, jy=0):
        """Curved TX progress bar just above (inside) the waveform meter,
        filling left to right (Jase, 2026-12-02: replaces the bar that crawled
        across the picture)."""
        p = self.progress
        if p is None:
            return
        p = max(0.0, min(1.0, float(p)))
        outer_radius = self.width // 2 - self.EDGE_BUFFER
        meter_inner = outer_radius - self.BAND_BUTTONS - self.BAND_INFO - self.BAND_METER
        r = meter_inner - 5
        cx, cy = self.width // 2 + jx, self.height // 2 + jy
        start, span = self.ARC_START, self.ARC_SPAN
        def arc(t0, t1, n):
            pts = []
            for i in range(n + 1):
                a = math.radians(start + span * (t0 + (t1 - t0) * i / n))
                pts.append((cx + math.cos(a) * r, cy - math.sin(a) * r))
            return pts
        track = tuple(int(c * 0.6) for c in config.COLOR_FAINT[:3])
        pygame.draw.lines(screen, track, False, arc(0.0, 1.0, 60), 3)
        if p > 0.002:
            pts = arc(0.0, p, max(2, int(60 * p)))
            glow = (config.COLOR_BRIGHT[0] // 3, config.COLOR_BRIGHT[1] // 3, config.COLOR_BRIGHT[2] // 3)
            pygame.draw.lines(screen, glow, False, pts, 5)
            pygame.draw.lines(screen, config.COLOR_BRIGHT, False, pts, 3)
            pygame.draw.circle(screen, config.COLOR_HIGHLIGHT,
                               (int(pts[-1][0]), int(pts[-1][1])), 3)

    def _draw_waveform_meter(self, surface):
        """Draw audio waveform as a squiggly line inside the meter arc band"""
        outer_radius = (self.width // 2 - self.EDGE_BUFFER) * self.SS
        middle_radius = outer_radius - self.BAND_BUTTONS * self.SS
        inner_radius = middle_radius - self.BAND_INFO * self.SS
        meter_outer = inner_radius
        meter_inner = inner_radius - self.BAND_METER * self.SS
        meter_center = (meter_outer + meter_inner) / 2
        meter_half = (meter_outer - meter_inner) / 2 * 0.8
        
        start_ang = self.ARC_START
        end_ang = self.ARC_START + self.ARC_SPAN
        
        num_samples = len(self.waveform)
        num_points = 60
        
        # Draw center line (dim)
        center_points = []
        for i in range(num_points + 1):
            angle = start_ang + (end_ang - start_ang) * i / num_points
            pt = self._get_arc_point(angle, meter_center, self.SS)
            center_points.append((int(pt[0]), int(pt[1])))
        if len(center_points) >= 2:
            pygame.draw.lines(surface, config.COLOR_FAINT, False, center_points, 1)
        
        # Draw waveform
        wave_points = []
        for i in range(num_points + 1):
            t = i / num_points
            angle = start_ang + (end_ang - start_ang) * t
            
            idx = int(t * (num_samples - 1))
            idx = max(0, min(num_samples - 1, idx))
            sample = self.waveform[idx]
            
            offset = sample * meter_half
            radius = meter_center + offset
            pt = self._get_arc_point(angle, radius, self.SS)
            wave_points.append((int(pt[0]), int(pt[1])))
        
        if len(wave_points) >= 2:
            # Glow
            glow = (config.COLOR_BRIGHT[0] // 3, config.COLOR_BRIGHT[1] // 3, config.COLOR_BRIGHT[2] // 3)
            pygame.draw.lines(surface, glow, False, wave_points, self.SS * 2)
            # Main line
            pygame.draw.lines(surface, config.COLOR_BRIGHT, False, wave_points, self.SS)
    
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
                    self._draw_segment_fill(self.menu_surface, start_ang, end_ang,
                                           middle_radius, outer_radius, _tc((50, 32, 0)))
                
                if blink_on and self.selected_info is not None:
                    bounds = self._info_bounds()
                    if 0 <= self.selected_info < len(bounds):
                        a0, a1 = bounds[self.selected_info]
                        self._draw_segment_fill(self.menu_surface, a0, a1,
                                                inner_radius, middle_radius, _tc((50, 32, 0)))

                if button_states:
                    for i, active in enumerate(button_states):
                        if active and i < len(self.button_boundaries):
                            start_ang, end_ang = self.button_boundaries[i]
                            self._draw_segment_fill(self.menu_surface, start_ang, end_ang,
                                                   middle_radius, outer_radius, _tc((70, 45, 0)))
                    # cursor on a lit (ON) button: blinks brighter so it still shows (Jase, 2026-12-02)
                    sb = self.selected_button
                    if (blink_on and 0 <= sb < len(button_states) and button_states[sb]
                            and sb < len(self.button_boundaries)):
                        start_ang, end_ang = self.button_boundaries[sb]
                        self._draw_segment_fill(self.menu_surface, start_ang, end_ang,
                                                middle_radius, outer_radius, _tc((120, 78, 0)))
        
        self._draw_pen_path_incremental(p)
        
        if self.plotter_active:
            self.menu_surface.blit(self.menu_line_surface, (0, 0))
            self._draw_flash_effects(self.menu_surface)
        
        if p > 0.5 and self.plotter_active:
            # After the intro the waveform is drawn straight to screen (see draw)
            self._draw_waveform_meter(self.menu_surface)
        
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
                is_active = button_states[i] if button_states and i < len(button_states) else False
                is_disabled = button_disabled[i] if button_disabled and i < len(button_disabled) else False
                
                if is_disabled:
                    base_color = config.COLOR_FAINT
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
            
            info_radius = middle_radius - (self.BAND_INFO * self.SS) // 2
            pulse = 0.85 + 0.15 * math.sin(self.pulse_time * 2)
            dim_color = (
                int(config.COLOR_DIM[0] * text_alpha * pulse),
                int(config.COLOR_DIM[1] * text_alpha * pulse),
                int(config.COLOR_DIM[2] * text_alpha * pulse)
            )
            
            seg_bounds = self._info_bounds()
            
            for i, (seg_start, seg_end) in enumerate(seg_bounds):
                if i < len(self.info_values):
                    text = self.info_values[i]
                    if text:
                        col = dim_color
                        if i == self.selected_info:
                            col = tuple(int(c * text_alpha) for c in config.COLOR_HIGHLIGHT)
                        self._draw_curved_text(self.menu_surface, text, (seg_start + seg_end) / 2,
                                               info_radius, col, self.menu_font_info,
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

    def set_buttons(self, buttons):
        """Change the button labels and recalculate layout"""
        self.buttons = list(buttons)
        self._calculate_button_positions()
        self._build_pen_path()
        self.replay_plotter()
    
    def set_info(self, index, value):
        if 0 <= index < len(self.info_values):
            self.info_values[index] = value
    
    def set_level(self, level):
        self.level = max(0.0, min(1.0, level))
    
    def set_waveform(self, waveform_data):
        """Set waveform data as normalized float array (-1.0 to 1.0)"""
        if len(waveform_data) > 0:
            self.waveform = np.array(waveform_data[:64], dtype=np.float32)
            # Pad if needed
            if len(self.waveform) < 64:
                padded = np.zeros(64, dtype=np.float32)
                padded[:len(self.waveform)] = self.waveform
                self.waveform = padded
    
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
        cacheable = not self.plotter_active
        if not cacheable:
            self._draw_menu_to_surface(button_states, button_disabled)
            return pygame.transform.smoothscale(self.menu_surface, (self._cw, self._ch))

        pen_q = int(self.maintenance_pen_progress * self._CACHE_PEN_STEPS) % self._CACHE_PEN_STEPS
        blink = int(self.pulse_time * 4) % 2
        pulse_q = int(self.pulse_time * 2 / (2 * math.pi) * self._CACHE_PULSE_STEPS) % self._CACHE_PULSE_STEPS
        if not any(self.info_values):
            pulse_q = 0  # pulse only affects the info row text
        key = (pen_q, blink, pulse_q, self.selected_button, self.selected_info,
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
        if self.plotter_active:
            elapsed = time.time() - self.plotter_start_time
            self.plotter_progress = min(1.0, elapsed / MENU_PLOTTER_DURATION)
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
            
            jx = random.randint(-int(instability * MENU_INSTABILITY_JITTER_X), int(instability * MENU_INSTABILITY_JITTER_X))
            jy = random.randint(-int(instability * MENU_INSTABILITY_JITTER_Y), int(instability * MENU_INSTABILITY_JITTER_Y))
            
            if self.menu_phosphor_surface is not None:
                ghost = self.menu_phosphor_surface
                ghost.set_alpha(int(MENU_GHOST_ALPHA_ACTIVE + instability * MENU_GHOST_ALPHA_ACTIVE_BOOST))
                screen.blit(ghost, (self._ox + -jx, self._oy + -jy))
            
            scaled.set_alpha(255)
            screen.blit(scaled, (self._ox + jx, self._oy + jy))

            num_static = int(instability * MENU_INSTABILITY_STATIC)
            for _ in range(num_static):
                sx = random.randint(10, self.width - 10)
                sy = random.randint(self.height - 110, self.height)
                b = random.randint(140, 255)
                screen.set_at((sx, sy), _tc((b, int(b * 0.65), 0)))
            
            self.menu_phosphor_surface = scaled
            if self.plotter_progress > 0.7:
                self._draw_progress_screen(screen, jx, jy)
        else:
            if random.random() < MENU_JITTER_CHANCE:
                jx = random.randint(-MENU_JITTER_MAX_X, MENU_JITTER_MAX_X)
                jy = random.randint(-MENU_JITTER_MAX_Y, MENU_JITTER_MAX_Y)
                if self.menu_phosphor_surface is not None:
                    ghost = self.menu_phosphor_surface
                    ghost.set_alpha(MENU_GHOST_ALPHA_JITTER)
                    screen.blit(ghost, (self._ox + -jx, self._oy + -jy))
                scaled.set_alpha(255)
                screen.blit(scaled, (self._ox + jx, self._oy + jy))
                self._draw_waveform_screen(screen, jx, jy)
                self._draw_progress_screen(screen, jx, jy)
            else:
                if self.menu_phosphor_surface is not None:
                    ghost = self.menu_phosphor_surface
                    ghost.set_alpha(MENU_GHOST_ALPHA_IDLE)
                    screen.blit(ghost, (self._ox + 0, self._oy + 0))
                scaled.set_alpha(255)
                screen.blit(scaled, (self._ox + 0, self._oy + 0))
                self._draw_waveform_screen(screen, 0, 0)
                self._draw_progress_screen(screen, 0, 0)
            self.menu_phosphor_surface = scaled
