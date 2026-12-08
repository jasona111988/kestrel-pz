"""
GPS Map Overlays
Draws UI overlays: popups, menus, loading bar, info box, CPO elements
Includes curved hemispherical menu with pen plotter animation
"""
import pygame
import math
import time
import random
from .. import config


class MapOverlays:
    """Handles all UI overlay drawing for GPS map"""
    
    def __init__(self, map_screen):
        self.map = map_screen
        self.width = map_screen.width
        self.height = map_screen.height
        
        # Use map screen's fonts
        self.font_large = map_screen.font_large
        self.font_medium = map_screen.font_medium
        self.font_small = map_screen.font_small
        
        # Curved menu constants
        self.SS = config.MENU_SS
        self.ARC_START = config.MENU_ARC_START
        self.ARC_SPAN = config.MENU_ARC_SPAN
        self.EDGE_BUFFER = config.MENU_EDGE_BUFFER
        self.BAND_BUTTONS = config.MENU_BAND_BUTTONS
        self.BAND_INFO = config.MENU_BAND_INFO
        
        # Supersampled fonts for curved menu
        _sc = getattr(config, 'MENU_SCALE', 1.0)
        self.menu_font = pygame.font.Font(None, round(18 * _sc) * self.SS)
        self.menu_font_info = pygame.font.Font(None, round(19 * _sc) * self.SS)
        self.menu_font_btn_long = pygame.font.Font(None, round(15 * _sc) * self.SS)
        
        # Supersampled surfaces for curved menu
        self.menu_surface = pygame.Surface(
            (self.width * self.SS, self.height * self.SS), pygame.SRCALPHA
        )
        self.menu_line_surface = pygame.Surface(
            (self.width * self.SS, self.height * self.SS), pygame.SRCALPHA
        )
        
        # Phosphor ghost frame for effects
        self.menu_phosphor_surface = None
        
        # Maintenance pen state (continuous racing after initial draw)
        self.maintenance_pen_progress = 0.0
        self.maintenance_pen_speed = config.MENU_PEN_SPEED
        
        # Pre-calculate button positions
        self.button_angles = []
        self.button_boundaries = []
        self._calculate_button_positions()
        
        # Build pen path
        self.pen_path = []
        self.path_lengths = []
        self.total_path_length = 0
        self._build_pen_path()
    
    # =========================================================================
    # CURVED MENU GEOMETRY
    # =========================================================================
    
    def _calculate_button_positions(self):
        """Calculate angular positions for each button.
        
        Variable width: PAN/NAV gets 2x, CYCLE NODE LOCALITY gets 3x,
        all others get 1x.
        """
        buttons = self.map.buttons
        
        def _btn_weight(btn):
            # segment width follows the label's length (Jase 2026-12-08:
            # PAN/NAV didn't fit): 3-letter labels = 1, longer ones wider
            font = self.menu_font_btn_long if len(btn) > 7 else self.menu_font
            w = sum(font.size(ch)[0] for ch in btn) + font.size(' ')[0] * 0.8 * (len(btn) - 1)
            ref = sum(font.size(ch)[0] for ch in 'MNU') + font.size(' ')[0] * 1.6
            return max(1.0, w / ref)
        
        total_units = sum(_btn_weight(b) for b in buttons)
        unit_size = self.ARC_SPAN / total_units
        
        self.button_angles = []
        self.button_boundaries = []
        current_angle = self.ARC_START
        
        for btn in buttons:
            width = unit_size * _btn_weight(btn)
            start = current_angle
            end = current_angle + width
            center = current_angle + width / 2
            
            self.button_angles.append(center)
            self.button_boundaries.append((start, end))
            current_angle = end
    
    def _get_arc_point(self, angle_deg, radius, scale=1):
        """Get x,y coordinates for a point on an arc"""
        angle_rad = math.radians(angle_deg)
        cx = (self.width // 2) * scale
        cy = (self.height // 2) * scale
        x = cx + math.cos(angle_rad) * radius
        y = cy - math.sin(angle_rad) * radius
        return (x, y)
    
    def _build_pen_path(self):
        """Build the continuous pen path for drawing the menu"""
        outer_radius = (self.width // 2 - self.EDGE_BUFFER) * self.SS
        middle_radius = outer_radius - self.BAND_BUTTONS * self.SS
        inner_radius = middle_radius - self.BAND_INFO * self.SS
        end_deg = self.ARC_START + self.ARC_SPAN
        
        self.pen_path = []
        
        # 1. Outer arc (left to right)
        self.pen_path.append(('arc', outer_radius, self.ARC_START, end_deg))
        # 2. Right end cap (outer to inner)
        self.pen_path.append(('line', end_deg, outer_radius, inner_radius))
        # 3. Inner arc (right to left)
        self.pen_path.append(('arc', inner_radius, end_deg, self.ARC_START))
        # 4. Left end cap (inner to outer)
        self.pen_path.append(('line', self.ARC_START, inner_radius, outer_radius))
        # 5. Middle arc (left to right)
        self.pen_path.append(('arc', middle_radius, self.ARC_START, end_deg))
        # 6. Button dividers (outer to middle)
        for i in range(1, len(self.map.buttons)):
            boundary_angle = self.button_boundaries[i][0]
            self.pen_path.append(('line', boundary_angle, outer_radius, middle_radius))
        # 7. Info dividers (middle to inner) - 4 dividers for 5 segments
        # Segments: Zoom(10%), Lat(24%), Lon(24%), Dist(28%), Dir(14%)
        info_divider_positions = [0.10, 0.34, 0.58, 0.86]
        for pos in info_divider_positions:
            divider_angle = self.ARC_START + self.ARC_SPAN * pos
            self.pen_path.append(('line', divider_angle, middle_radius, inner_radius))
        
        # Calculate total path length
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
        """Get points list for a segment up to seg_progress"""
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
        """Get the x,y position of pen at given progress (0.0-1.0) along path"""
        target_dist = progress * self.total_path_length
        current_dist = 0
        
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_end_dist = current_dist + seg_len
            
            if target_dist <= seg_end_dist:
                # Pen is in this segment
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
        
        # Return end of path
        last_seg = self.pen_path[-1]
        if last_seg[0] == 'arc':
            _, radius, start, end = last_seg
            return self._get_arc_point(end, radius, self.SS)
        else:
            _, angle, r1, r2 = last_seg
            return self._get_arc_point(angle, r2, self.SS)
    
    # =========================================================================
    # CURVED MENU DRAWING
    # =========================================================================
    
    def _draw_pen_path_incremental(self, progress):
        """Draw new portions of the path and add to flash list"""
        last_progress = self.map.menu_last_drawn_progress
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
                        self.map.menu_flash_lines.append(
                            (points, config.COLOR_FAINT, self.SS * 2, current_time)
                        )
            
            current_dist = seg_end_dist
        
        self.map.menu_last_drawn_progress = progress
    
    def _draw_flash_effects(self, surface):
        """Draw phosphor refresh - just slightly brighter than base"""
        current_time = time.time()
        active_flashes = []
        
        for points, base_color, width, timestamp in self.map.menu_flash_lines:
            age = current_time - timestamp
            if age < config.MENU_FLASH_DURATION:
                # Very subtle - just 20% brighter than base, fading back
                intensity = 0.2 * (1.0 - (age / config.MENU_FLASH_DURATION))
                
                flash_r = min(255, int(base_color[0] * (1.0 + intensity)))
                flash_g = min(255, int(base_color[1] * (1.0 + intensity)))
                flash_b = min(255, int(base_color[2] * (1.0 + intensity)))
                
                if len(points) >= 2:
                    pygame.draw.lines(
                        surface, (flash_r, flash_g, flash_b),
                        False, points, width
                    )
                active_flashes.append((points, base_color, width, timestamp))
        
        self.map.menu_flash_lines = active_flashes
    
    def _draw_segment_fill(self, surface, start_deg, end_deg, inner_radius, outer_radius, color):
        """Fill a curved segment"""
        points_outer = []
        points_inner = []
        steps = 12
        
        for i in range(steps + 1):
            angle = start_deg + (end_deg - start_deg) * i / steps
            points_outer.append(self._get_arc_point(angle, outer_radius, self.SS))
            points_inner.append(self._get_arc_point(angle, inner_radius, self.SS))
        
        polygon_points = points_outer + points_inner[::-1]
        pygame.draw.polygon(surface, color, polygon_points)
    
    def _draw_curved_text(self, surface, text, center_angle_deg, radius, color, font=None,
                          max_span_deg=None):
        """Letters along the arc, as in Atlas's other curved menus
        (comm_terminal/ui/curved_menu.py), Jase 2026-12-08: every label
        follows the curve, centred in its segment; spacing tightens first,
        then the letters shrink, so a label always fits between its lines."""
        if not text:
            return
        if font is None:
            font = self.menu_font
        widths = [font.size(ch)[0] for ch in text]
        gap = font.size(' ')[0] * 0.8
        n_gaps = max(0, len(text) - 1)
        total = sum(widths) + gap * n_gaps
        scale = 1.0
        if max_span_deg:
            max_len = math.radians(max_span_deg) * radius * 0.80   # even margins
            if total > max_len:
                gap = max(font.size(' ')[0] * 0.15,
                          gap - (total - max_len) / max(1, n_gaps))
                total = sum(widths) + gap * n_gaps
                if total > max_len:
                    scale = max_len / total
                    total = max_len
        # increasing angle runs left -> right along the bottom arc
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

    def _draw_curved_text_letters(self, surface, text, start_angle_deg, end_angle_deg, radius,
                                  color, font=None):
        """Text centred in the segment between two angles (fits inside it)."""
        self._draw_curved_text(surface, text, (start_angle_deg + end_angle_deg) / 2,
                               radius, color, font,
                               max_span_deg=end_angle_deg - start_angle_deg)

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
    
    def _menu_top(self):
        """Screen row just above the curved menu band (cached)."""
        top = getattr(self, '_top_cache', None)
        if top is None or top[0] != (self.ARC_START, self.ARC_SPAN):
            outer = self.width // 2 - self.EDGE_BUFFER
            inner = outer - self.BAND_BUTTONS - self.BAND_INFO
            ys = [self._get_arc_point(self.ARC_START + self.ARC_SPAN * i / 40, r)[1]
                  for i in range(41) for r in (inner, outer)]
            top = ((self.ARC_START, self.ARC_SPAN), max(0, int(min(ys)) - 12))
            self._top_cache = top
        return top[1]

    def _draw_menu_to_surface(self):
        """Draw entire curved menu to supersampled surface"""
        top = self._menu_top() * self.SS
        self.menu_surface.fill((0, 0, 0, 0), (0, top, self.width * self.SS,
                                              self.height * self.SS - top))
        
        outer_radius = (self.width // 2 - self.EDGE_BUFFER) * self.SS
        middle_radius = outer_radius - self.BAND_BUTTONS * self.SS
        inner_radius = middle_radius - self.BAND_INFO * self.SS
        
        p = self.map.menu_plotter_progress
        
        # Background fill (fades in as outline progresses)
        fill_alpha = min(1.0, p * 1.5)
        if fill_alpha > 0:
            points_outer = []
            points_inner = []
            steps = 32
            
            for i in range(steps + 1):
                angle = self.ARC_START + self.ARC_SPAN * i / steps
                points_outer.append(self._get_arc_point(angle, outer_radius, self.SS))
                points_inner.append(self._get_arc_point(angle, inner_radius, self.SS))
            
            polygon_points = points_outer + points_inner[::-1]
            fill_color = (
                int(config.COLOR_BAND_BG[0] * fill_alpha),
                int(config.COLOR_BAND_BG[1] * fill_alpha),
                int(config.COLOR_BAND_BG[2] * fill_alpha)
            )
            pygame.draw.polygon(self.menu_surface, fill_color, polygon_points)
            
            # Selection fill with blink
            if p > 0.3:
                blink_on = int(self.map.menu_pulse_time * 4) % 2 == 0
                if blink_on:
                    start_ang, end_ang = self.button_boundaries[self.map.selected_button]
                    self._draw_segment_fill(
                        self.menu_surface, start_ang, end_ang,
                        middle_radius, outer_radius, config.COLOR_FILL
                    )
        
        # Draw incremental pen path
        self._draw_pen_path_incremental(p)
        
        if self.map.menu_plotter_active:
            # During initial draw, show base lines + flash
            self.menu_surface.blit(self.menu_line_surface, (0, 0))
            self._draw_flash_effects(self.menu_surface)
        else:
            # After initial draw, maintenance pen draws everything with rolling brightness
            pass
        
        # Draw pen dot at leading edge during initial creation
        if self.map.menu_plotter_active and p > 0.01:
            pen_x, pen_y = self._get_pen_position(p)
            pen_radius = int(self.SS * config.MENU_PEN_DOT_RADIUS)
            pygame.draw.circle(self.menu_surface, config.MENU_PEN_DOT_COLOR,
                             (int(pen_x), int(pen_y)), pen_radius)
            pygame.draw.circle(self.menu_surface, config.MENU_PEN_DOT_CENTER_COLOR,
                             (int(pen_x), int(pen_y)), pen_radius // 2)
        
        # Text (appears after path is mostly done)
        text_alpha = max(0, min(1, (p - 0.7) / 0.3))
        if text_alpha > 0:
            button_radius = outer_radius - (self.BAND_BUTTONS * self.SS) // 2
            
            for i, btn in enumerate(self.map.buttons):
                angle = self.button_angles[i]
                is_selected = (i == self.map.selected_button)
                
                # Button color logic
                if btn == 'PAN/NAV' and self.map.navigating:
                    base_color = config.COLOR_FAINT
                elif btn == 'LOCATE NODE' and self.map.node_cycle.is_engaged():
                    base_color = config.COLOR_HIGHLIGHT
                elif btn == 'VW' and self.map.node_cycle.is_locked():
                    base_color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_TEXT
                elif btn == 'VW' and not self.map.node_cycle.is_locked():
                    base_color = config.COLOR_FAINT
                elif btn == 'CPO':
                    base_color = self._get_cpo_button_color(i)
                elif btn == 'ZM' and self.map.active_button == 'ZM':
                    base_color = config.COLOR_HIGHLIGHT
                elif is_selected:
                    base_color = config.COLOR_HIGHLIGHT
                else:
                    base_color = config.COLOR_DIM
                
                color = (
                    int(base_color[0] * text_alpha),
                    int(base_color[1] * text_alpha),
                    int(base_color[2] * text_alpha)
                )
                
                # every label along the arc, centred between its lines
                start_ang, end_ang = self.button_boundaries[i]
                self._draw_curved_text_letters(
                    self.menu_surface, btn, start_ang, end_ang,
                    button_radius, color,
                    self.menu_font_btn_long if len(btn) > 7 else self.menu_font)
            
            # Info row - 5 segments: Zoom(10%), Lat(24%), Lon(24%), Dist(28%), Dir(14%)
            info_radius = middle_radius - (self.BAND_INFO * self.SS) // 2
            
            # Apply subtle pulse to info row
            pulse = 0.85 + 0.15 * math.sin(self.map.menu_pulse_time * 2)
            
            dim_color = (
                int(config.COLOR_DIM[0] * text_alpha * pulse),
                int(config.COLOR_DIM[1] * text_alpha * pulse),
                int(config.COLOR_DIM[2] * text_alpha * pulse)
            )
            
            # Segment boundaries as cumulative fractions
            # Zoom: 0-10%, Lat: 10-34%, Lon: 34-58%, Dist: 58-86%, Dir: 86-100%
            seg_zoom = (0.0, 0.10)
            seg_lat = (0.10, 0.34)
            seg_lon = (0.34, 0.58)
            seg_dist = (0.58, 0.86)
            seg_dir = (0.86, 1.0)
            
            # Segment 1: Zoom (short, use single rotation)
            zoom_angle = self.ARC_START + self.ARC_SPAN * (seg_zoom[0] + seg_zoom[1]) / 2
            if self.map.custom_vw_zoom:
                zoom_text = "Z*"
            else:
                zoom_text = f"Z{int(self.map.zoom)}"
            self._draw_curved_text(
                self.menu_surface, zoom_text, zoom_angle,
                info_radius, dim_color, self.menu_font_info,
                max_span_deg=self.ARC_SPAN * (seg_zoom[1] - seg_zoom[0]))
            
            # Segment 2: Latitude (letter-by-letter)
            lat_start = self.ARC_START + self.ARC_SPAN * seg_lat[0]
            lat_end = self.ARC_START + self.ARC_SPAN * seg_lat[1]
            lat_text = f"{self.map.center_lat:.2f}"
            self._draw_curved_text_letters(
                self.menu_surface, lat_text, lat_start, lat_end,
                info_radius, dim_color, self.menu_font_info
            )
            
            # Segment 3: Longitude (letter-by-letter)
            lon_start = self.ARC_START + self.ARC_SPAN * seg_lon[0]
            lon_end = self.ARC_START + self.ARC_SPAN * seg_lon[1]
            lon_text = f"{self.map.center_lon:.2f}"
            self._draw_curved_text_letters(
                self.menu_surface, lon_text, lon_start, lon_end,
                info_radius, dim_color, self.menu_font_info
            )
            
            # Segments 4 & 5: Distance and Direction (when navigating or node locked)
            dist_km = None
            cardinal = None
            
            if self.map.navigating and self.map.dest_lat and self.map.dest_lon:
                dist_km = self.map._haversine_distance(
                    self.map.user_lat, self.map.user_lon,
                    self.map.dest_lat, self.map.dest_lon
                )
                bearing = self.map._calculate_bearing(
                    self.map.user_lat, self.map.user_lon,
                    self.map.dest_lat, self.map.dest_lon
                )
                cardinal = self.map._bearing_to_cardinal(bearing)
            elif self.map.node_cycle.is_locked():
                dist_km, bearing = self.map.node_cycle.get_distance_bearing()
                if dist_km > 0:
                    cardinal = self.map._bearing_to_cardinal(bearing)
            
            if dist_km is not None and dist_km > 0 and cardinal is not None:
                
                if self.map.units == 'miles':
                    dist_mi = dist_km * 0.621371
                    if dist_mi > 9:
                        dist_text = f"{int(dist_mi)}mi"
                    else:
                        dist_text = f"{dist_mi:.1f}mi"
                else:
                    if dist_km > 9:
                        dist_text = f"{int(dist_km)}km"
                    else:
                        dist_text = f"{dist_km:.1f}km"
                
                # Distance value (letter-by-letter)
                dist_start = self.ARC_START + self.ARC_SPAN * seg_dist[0]
                dist_end = self.ARC_START + self.ARC_SPAN * seg_dist[1]
                self._draw_curved_text_letters(
                    self.menu_surface, dist_text, dist_start, dist_end,
                    info_radius, dim_color, self.menu_font_info
                )
                
                # Cardinal direction (short text, use single rotation)
                dir_angle = self.ARC_START + self.ARC_SPAN * (seg_dir[0] + seg_dir[1]) / 2
                self._draw_curved_text(
                    self.menu_surface, cardinal, dir_angle,
                    info_radius, dim_color, self.menu_font_info,
                    max_span_deg=self.ARC_SPAN * (seg_dir[1] - seg_dir[0]))
        
        # Draw maintenance pen (after initial draw complete)
        if not self.map.menu_plotter_active:
            self._draw_maintenance_pen(self.menu_surface)
    
    def replay_menu_plotter(self):
        """Restart pen plotter animation"""
        self.map.menu_plotter_progress = 0.0
        self.map.menu_last_drawn_progress = 0.0
        self.map.menu_plotter_active = True
        self.map.menu_plotter_start_time = time.time()
        self.map.menu_flash_lines = []
        self.menu_line_surface.fill((0, 0, 0, 0))
        self.menu_phosphor_surface = None
        self.maintenance_pen_progress = 0.0
    
    def draw_curved_menu(self, screen):
        """Draw the curved hemispherical menu with CRT effects"""
        if self.map.menu_hidden:
            return
        
        # Update plotter animation
        if self.map.menu_plotter_active:
            elapsed = time.time() - self.map.menu_plotter_start_time
            self.map.menu_plotter_progress = min(1.0, elapsed / config.MENU_PLOTTER_DURATION)
            if self.map.menu_plotter_progress >= 1.0:
                self.map.menu_plotter_active = False
                self.maintenance_pen_progress = 0.0
        else:
            # Update maintenance pen (continuous racing)
            self.maintenance_pen_progress += self.maintenance_pen_speed * 0.016
            if self.maintenance_pen_progress >= 1.0:
                self.maintenance_pen_progress -= 1.0
        
        # Update pulse time
        self.map.menu_pulse_time += 0.033
        
        # Scale down with smoothscale - only the band the menu sits in (the
        # whole 1440x1440 surface took ~150 ms a frame on the Pi, 2026-12-07).
        # Between changes the finished band is reused for up to 0.25 s (the
        # pen and the blink still move, at ~4 updates a second).
        top = self._menu_top()
        m = self.map
        key = (m.selected_button, m.active_button, tuple(m.buttons), m.zoom,
               round(m.center_lat, 5), round(m.center_lon, 5), m.navigating,
               m.node_cycle.state, m.cpo.state, getattr(m, 'current_city', None))
        now = time.time()
        cached = getattr(self, '_menu_cache', None)
        if (not m.menu_plotter_active and cached is not None and cached[0] == key
                and now - cached[1] < 0.25):
            scaled = cached[2].copy()
        else:
            self._draw_menu_to_surface()
            band = self.menu_surface.subsurface(
                (0, top * self.SS, self.width * self.SS, (self.height - top) * self.SS))
            scaled = pygame.transform.smoothscale(band, (self.width, self.height - top))
            self._menu_cache = (key, now, scaled.copy())
        
        # CRT effects during plotter animation
        if self.map.menu_plotter_active:
            progress = self.map.menu_plotter_progress
            if progress < 0.4:
                instability = config.MENU_INSTABILITY_START
            elif progress < 0.75:
                instability = config.MENU_INSTABILITY_START - (
                    (progress - 0.4) / 0.35) * (config.MENU_INSTABILITY_START * 0.5)
            else:
                instability = config.MENU_INSTABILITY_START * 0.5 - (
                    (progress - 0.75) / 0.25) * (config.MENU_INSTABILITY_START * 0.25)
            
            jitter_x = random.randint(
                -int(instability * config.MENU_INSTABILITY_JITTER_X),
                int(instability * config.MENU_INSTABILITY_JITTER_X))
            jitter_y = random.randint(
                -int(instability * config.MENU_INSTABILITY_JITTER_Y),
                int(instability * config.MENU_INSTABILITY_JITTER_Y))
            
            if self.menu_phosphor_surface is not None:
                ghost = self.menu_phosphor_surface.copy()
                ghost.set_alpha(int(config.MENU_GHOST_ALPHA_ACTIVE +
                                   instability * config.MENU_GHOST_ALPHA_ACTIVE_BOOST))
                screen.blit(ghost, (-jitter_x, top - jitter_y))
            
            num_static = int(instability * config.MENU_INSTABILITY_STATIC)
            for _ in range(num_static):
                x = random.randint(10, self.width - 10)
                y = random.randint(self.height - 110, self.height - 1) - top
                brightness = random.randint(140, 255)
                if 0 <= y < scaled.get_height():
                    scaled.set_at((x, y), (brightness, int(brightness * 0.65), 0))
            
            screen.blit(scaled, (jitter_x, top + jitter_y))
            self.menu_phosphor_surface = scaled.copy()
        else:
            # After animation: occasional subtle jitter
            if random.random() < config.MENU_JITTER_CHANCE:
                jitter_x = random.randint(-config.MENU_JITTER_MAX_X, config.MENU_JITTER_MAX_X)
                jitter_y = random.randint(-config.MENU_JITTER_MAX_Y, config.MENU_JITTER_MAX_Y)
                if self.menu_phosphor_surface is not None:
                    ghost = self.menu_phosphor_surface.copy()
                    ghost.set_alpha(config.MENU_GHOST_ALPHA_JITTER)
                    screen.blit(ghost, (-jitter_x, top - jitter_y))
                screen.blit(scaled, (jitter_x, top + jitter_y))
            else:
                if self.menu_phosphor_surface is not None:
                    ghost = self.menu_phosphor_surface.copy()
                    ghost.set_alpha(config.MENU_GHOST_ALPHA_IDLE)
                    screen.blit(ghost, (0, top))
                screen.blit(scaled, (0, top))
            self.menu_phosphor_surface = scaled.copy()
    
    # =========================================================================
    # UI OVERLAYS
    # =========================================================================
    
    def draw_loading_bar(self, screen):
        """Draw animated loading/progress bar"""
        if self.map.renderer.is_complete():
            return
        
        progress = self.map.renderer.render_progress
        phase = self.map.renderer.render_phase
        
        bar_width = 200
        bar_height = 16
        bar_x = (self.width - bar_width) // 2
        bar_y = 80
        
        pygame.draw.rect(screen, config.COLOR_BG,
                        (bar_x - 2, bar_y - 2, bar_width + 4, bar_height + 4))
        pygame.draw.rect(screen, config.COLOR_DIM,
                        (bar_x - 2, bar_y - 2, bar_width + 4, bar_height + 4), 1)
        
        fill_width = int(bar_width * progress)
        if fill_width > 0:
            pygame.draw.rect(screen, config.COLOR_BRIGHT,
                            (bar_x, bar_y, fill_width, bar_height))
        
        anim_width = 30
        anim_speed = 100
        anim_pos = int((self.map.loading_anim_time * anim_speed) % (bar_width + anim_width)) - anim_width
        
        if anim_pos < bar_width:
            segment_start = max(fill_width, anim_pos)
            segment_end = min(bar_width, anim_pos + anim_width)
            if segment_end > segment_start:
                for i in range(segment_start, segment_end):
                    center = anim_pos + anim_width // 2
                    dist_from_center = abs(i - center)
                    intensity = max(0, 1.0 - (dist_from_center / (anim_width // 2)))
                    alpha = int(80 * intensity)
                    if alpha > 0:
                        color = (
                            min(255, config.COLOR_DIM[0] + alpha),
                            min(255, config.COLOR_DIM[1] + alpha),
                            min(255, config.COLOR_DIM[2] + alpha)
                        )
                        pygame.draw.line(screen, color,
                                        (bar_x + i, bar_y),
                                        (bar_x + i, bar_y + bar_height - 1))
        
        if phase:
            num_dots = int(self.map.loading_anim_time * 3) % 4
            dots = "." * num_dots
            text = f"{phase} {int(progress * 100)}%{dots}"
            text_surface = self.font_small.render(text, True, config.COLOR_TEXT)
            text_rect = text_surface.get_rect(center=(self.width // 2, bar_y + bar_height + 12))
            screen.blit(text_surface, text_rect)
    
    # =========================================================================
    # NODE CYCLE INFO PANEL (CYCLE NODE LOCALITY mode)
    # =========================================================================
    
    def draw_node_info_panel(self, screen):
        """Draw info panel for the currently selected node in CYCLE NODE LOCALITY mode.
        
        Shows node details (name, coords, altitude, SNR, hops, battery,
        last heard, distance/bearing from user). Positioned in upper area
        of the display.
        """
        nc = self.map.node_cycle
        if not nc.is_active():
            return
        
        node = nc.get_selected_node()
        if not node:
            return
        
        is_user = node.get('_is_user', False)
        
        # Build info lines as (text, color) tuples
        lines = []
        
        if is_user:
            lines.append(("YOUR POSITION", config.COLOR_BRIGHT))
            lines.append((f"{self.map.user_lat:.5f}, {self.map.user_lon:.5f}", config.COLOR_TEXT))
        else:
            long_name = node.get('long_name', '')
            short_name = node.get('short_name', '???')
            
            # Header: long name or short name
            display_name = long_name.upper() if long_name else short_name.upper()
            if len(display_name) > 20:
                display_name = display_name[:20]
            lines.append((display_name, config.COLOR_BRIGHT))
            
            # ID line
            if short_name and long_name:
                lines.append((f"ID: {short_name}", config.COLOR_TEXT))
            
            # Coordinates
            lat = node.get('lat')
            lon = node.get('lon')
            if lat is not None and lon is not None:
                lines.append((f"{lat:.5f}, {lon:.5f}", config.COLOR_TEXT))
            
            # Altitude
            alt = node.get('altitude')
            if alt is not None and alt != 0:
                lines.append((f"ALT: {int(alt)}m", config.COLOR_DIM))
            
            # SNR and Hops
            snr = node.get('snr')
            hops = node.get('hops')
            snr_hops_parts = []
            if snr is not None:
                snr_hops_parts.append(f"SNR: {snr:.1f}")
            if hops is not None:
                snr_hops_parts.append(f"HOPS: {hops}")
            if snr_hops_parts:
                lines.append(("  ".join(snr_hops_parts), config.COLOR_DIM))
            
            # Battery
            battery = node.get('battery_level')
            if battery is not None and battery > 0:
                lines.append((f"BAT: {int(battery)}%", config.COLOR_DIM))
            
            # Last heard
            last_heard = node.get('last_heard')
            if last_heard:
                import time as _time
                ago = _time.time() - last_heard
                if ago < 60:
                    heard_str = f"{int(ago)}s AGO"
                elif ago < 3600:
                    heard_str = f"{int(ago / 60)}m AGO"
                elif ago < 86400:
                    heard_str = f"{int(ago / 3600)}h AGO"
                else:
                    heard_str = f"{int(ago / 86400)}d AGO"
                lines.append((f"HEARD: {heard_str}", config.COLOR_DIM))
            
            # Distance and bearing from user
            dist_km, bearing = nc.get_distance_bearing()
            if dist_km > 0:
                cardinal = self.map._bearing_to_cardinal(bearing)
                if self.map.units == 'miles':
                    dist_val = dist_km * 0.621371
                    if dist_val > 9:
                        dist_text = f"DIST: {int(dist_val)}mi {cardinal}"
                    else:
                        dist_text = f"DIST: {dist_val:.1f}mi {cardinal}"
                else:
                    if dist_km > 9:
                        dist_text = f"DIST: {int(dist_km)}km {cardinal}"
                    else:
                        dist_text = f"DIST: {dist_km:.1f}km {cardinal}"
                lines.append((dist_text, config.COLOR_BRIGHT))
        
        if not lines:
            return
        
        # Layout: upper-center of display
        font = self.font_small
        line_height = 17
        padding_x = 12
        padding_y = 8
        
        # Calculate panel size from content
        max_text_width = 0
        for text, _ in lines:
            w = font.size(text)[0]
            if w > max_text_width:
                max_text_width = w
        
        panel_w = max_text_width + padding_x * 2
        panel_h = len(lines) * line_height + padding_y * 2
        panel_x = self.width // 2 - panel_w // 2
        panel_y = 65
        
        # Panel background + border
        pygame.draw.rect(screen, config.COLOR_BG,
                        (panel_x, panel_y, panel_w, panel_h))
        pygame.draw.rect(screen, config.COLOR_BRIGHT,
                        (panel_x, panel_y, panel_w, panel_h), 1)
        
        # Separator after header line
        sep_y = panel_y + padding_y + line_height
        pygame.draw.line(screen, config.COLOR_DIM,
                        (panel_x + 4, sep_y), (panel_x + panel_w - 4, sep_y), 1)
        
        # Render each line centered
        for i, (text, color) in enumerate(lines):
            ty = panel_y + padding_y + i * line_height
            text_surface = font.render(text, True, color)
            text_rect = text_surface.get_rect(midtop=(self.width // 2, ty))
            screen.blit(text_surface, text_rect)
    
    def draw_locked_node_status(self, screen):
        """Draw compact status bar for locked node showing name + distance.
        
        Displayed at top of screen when a node is locked via LOCATE NODE.
        """
        nc = self.map.node_cycle
        if not nc.is_locked():
            return
        
        node = nc.get_locked_node()
        if not node:
            return
        
        # Build status text
        long_name = node.get('long_name', '')
        short_name = node.get('short_name', '???')
        display_name = long_name.upper() if long_name else short_name.upper()
        if len(display_name) > 16:
            display_name = display_name[:16]
        
        # Distance and bearing
        dist_km, bearing = nc.get_distance_bearing()
        cardinal = self.map._bearing_to_cardinal(bearing)
        if self.map.units == 'miles':
            dist_val = dist_km * 0.621371
            if dist_val > 9:
                dist_text = f"{int(dist_val)}mi"
            else:
                dist_text = f"{dist_val:.1f}mi"
        else:
            if dist_km > 9:
                dist_text = f"{int(dist_km)}km"
            else:
                dist_text = f"{dist_km:.1f}km"
        
        status = f"{display_name}  {dist_text} {cardinal}"
        
        font = self.font_small
        text_surface = font.render(status, True, config.COLOR_BRIGHT)
        text_rect = text_surface.get_rect(center=(self.width // 2, 68))
        bg_rect = text_rect.inflate(14, 6)
        
        pygame.draw.rect(screen, config.COLOR_BG, bg_rect)
        pygame.draw.rect(screen, config.COLOR_BRIGHT, bg_rect, 1)
        screen.blit(text_surface, text_rect)
    
    def draw_node_action_popup(self, screen):
        """NAV / CHAT picker shown after SELECT on a node in cycling mode.
        Style mirrors draw_popup_menu (PAN/NAV popup) for consistency."""
        nc = self.map.node_cycle
        node = nc.popup_node
        if not node:
            return

        popup_w, popup_h = 170, 120
        popup_x = self.width // 2 - popup_w // 2
        popup_y = self.height // 2 - popup_h // 2

        self.map.draw_popup_box(popup_x, popup_y, popup_w, popup_h)   # Atlas look

        # Node name (header)
        name = (node.get('short_name') or node.get('long_name') or '').upper()
        if not name:
            nid = node.get('node_id') or ''
            name = nid[-6:].upper() if nid else 'NODE'
        name_surf = self.font_medium.render(name, True, config.COLOR_BRIGHT)
        screen.blit(name_surf, name_surf.get_rect(
            center=(popup_x + popup_w // 2, popup_y + 14)))

        # Distance line under header — uses controller's haversine helper
        try:
            dist_km, _bearing = nc.get_distance_bearing()
            # Pull units from launcher master settings if present
            units = 'miles'
            if self.map.shared_data:
                settings = self.map.shared_data.get('settings', {})
                units = settings.get('units', 'miles')
            if units == 'miles':
                dist_str = f"{dist_km * 0.621371:.1f} MI"
            else:
                dist_str = f"{dist_km:.1f} KM"
        except Exception:
            dist_str = ""
        if dist_str:
            d_surf = self.font_small.render(dist_str, True, config.COLOR_DIM)
            screen.blit(d_surf, d_surf.get_rect(
                center=(popup_x + popup_w // 2, popup_y + 32)))

        # Separator
        pygame.draw.line(screen, config.COLOR_DIM,
                         (popup_x + 10, popup_y + 44),
                         (popup_x + popup_w - 10, popup_y + 44), 1)

        # Options
        from .gps_map_node_cycle import ACTION_NAV, ACTION_CHAT
        options = [
            ('GO TO', ACTION_NAV, True),     # straight line to the node
            ('CHAT', ACTION_CHAT, nc.popup_chat_enabled),
        ]
        for i, (label, action_idx, enabled) in enumerate(options):
            y = popup_y + 56 + i * 24
            is_selected = (action_idx == nc.popup_action_cursor)

            if not enabled:
                color = config.COLOR_FAINT
                prefix = "  "
            elif is_selected:
                color = config.COLOR_BRIGHT
                prefix = "> "
            else:
                color = config.COLOR_DIM
                prefix = "  "
            opt_surf = self.font_medium.render(prefix + label, True, color)
            screen.blit(opt_surf, (popup_x + 25, y))

        # (how-to line not shown, as in the rest of Atlas)

    def draw_popup_menu(self, screen):
        """Draw PAN/NAV action popup menu"""
        pan_nav = self.map.pan_nav
        
        popup_w, popup_h = 150, 100
        popup_x = self.width // 2 - popup_w // 2
        popup_y = self.height // 2 - popup_h // 2
        
        self.map.draw_popup_box(popup_x, popup_y, popup_w, popup_h)   # Atlas look
        
        if pan_nav.popup_menu == 'main':
            title = self.font_small.render("ACTION", True, config.COLOR_DIM)
            screen.blit(title, title.get_rect(center=(popup_x + popup_w // 2, popup_y + 12)))
            
            options = ['NAVIGATE', 'RETURN', 'SAVE']
            for i, opt in enumerate(options):
                y = popup_y + 30 + i * 22
                color = config.COLOR_BRIGHT if i == pan_nav.popup_selection else config.COLOR_DIM
                prefix = "> " if i == pan_nav.popup_selection else "  "
                
                if opt == 'SAVE' and pan_nav.saved_checkmark:
                    opt = "SAVE [OK]"
                    color = config.COLOR_HIGHLIGHT if i == pan_nav.popup_selection else config.COLOR_TEXT
                
                screen.blit(self.font_medium.render(prefix + opt, True, color), (popup_x + 15, y))
        else:
            title = self.font_small.render("PATH TYPE", True, config.COLOR_DIM)
            screen.blit(title, title.get_rect(center=(popup_x + popup_w // 2, popup_y + 12)))
            
            for i, opt in enumerate(['AUTO (DIRECT)', 'MANUAL (WAYPTS)']):
                y = popup_y + 35 + i * 25
                color = config.COLOR_BRIGHT if i == pan_nav.popup_selection else config.COLOR_DIM
                prefix = "> " if i == pan_nav.popup_selection else "  "
                screen.blit(self.font_small.render(prefix + opt, True, color), (popup_x + 10, y))
    
    def draw_cpo_popup(self, screen):
        """Draw CPO distance selection popup"""
        cpo = self.map.cpo
        
        popup_w, popup_h = 200, 130
        popup_x = self.width // 2 - popup_w // 2
        popup_y = self.height // 2 - popup_h // 2
        
        self.map.draw_popup_box(popup_x, popup_y, popup_w, popup_h)   # Atlas look
        
        title = self.font_medium.render("COLLATE PATH ONLY", True, config.COLOR_BRIGHT)
        screen.blit(title, title.get_rect(center=(popup_x + popup_w // 2, popup_y + 18)))
        
        pygame.draw.line(screen, config.COLOR_DIM,
                        (popup_x + 10, popup_y + 35), (popup_x + popup_w - 10, popup_y + 35), 1)
        
        slider_y = popup_y + 55
        slider_x = popup_x + 20
        slider_w = popup_w - 40
        slider_h = 12
        
        if cpo.popup_selection == 0 and cpo.slider_active:
            slider_border_color = config.COLOR_HIGHLIGHT
        elif cpo.popup_selection == 0:
            slider_border_color = config.COLOR_HIGHLIGHT
        else:
            slider_border_color = config.COLOR_DIM
        
        pygame.draw.rect(screen, slider_border_color, (slider_x, slider_y, slider_w, slider_h), 1)
        
        fill_fraction = cpo.get_slider_fraction()
        fill_w = int(slider_w * fill_fraction)
        if fill_w > 0:
            pygame.draw.rect(screen, config.COLOR_BRIGHT,
                           (slider_x + 1, slider_y + 1, fill_w - 1, slider_h - 2))
        
        handle_x = slider_x + fill_w
        pygame.draw.rect(screen, slider_border_color, (handle_x - 2, slider_y - 3, 5, slider_h + 6))
        
        dist_text = f"{cpo.width:.2f} MILES"
        dist_surface = self.font_large.render(dist_text, True, config.COLOR_TEXT)
        screen.blit(dist_surface, dist_surface.get_rect(center=(popup_x + popup_w // 2, popup_y + 85)))
        
        btn_y = popup_y + 110
        
        apply_color = config.COLOR_HIGHLIGHT if cpo.popup_selection == 1 else config.COLOR_DIM
        apply_text = "> APPLY <" if cpo.popup_selection == 1 else "APPLY"
        apply_surface = self.font_medium.render(apply_text, True, apply_color)
        screen.blit(apply_surface, apply_surface.get_rect(center=(popup_x + 55, btn_y)))
        
        cancel_color = config.COLOR_HIGHLIGHT if cpo.popup_selection == 2 else config.COLOR_DIM
        cancel_text = "> CANCEL <" if cpo.popup_selection == 2 else "CANCEL"
        cancel_surface = self.font_medium.render(cancel_text, True, cancel_color)
        screen.blit(cancel_surface, cancel_surface.get_rect(center=(popup_x + 145, btn_y)))
    
    def draw_cpo_line(self, screen):
        """Draw CPO manual line during angle/position setup"""
        cpo = self.map.cpo
        
        if cpo.state not in (cpo.STATE_ANGLE, cpo.STATE_POSITION):
            return
        
        line_points = cpo.get_line_screen_points()
        if not line_points:
            return
        
        x1, y1, x2, y2 = line_points
        pygame.draw.line(screen, config.COLOR_BRIGHT, (x1, y1), (x2, y2), 2)
        
        cx, cy = self.map.lat_lon_to_pixel(cpo.center_lat, cpo.center_lon)
        pygame.draw.circle(screen, config.COLOR_TEXT, (cx, cy), 6, 2)
        
        if cpo.state == cpo.STATE_ANGLE:
            mode_text = f"ANGLE: {cpo.angle}\u00b0"
        else:
            mode_text = "POSITION"
        
        text_surface = self.font_small.render(mode_text, True, config.COLOR_BRIGHT)
        text_rect = text_surface.get_rect(center=(self.width // 2, 60))
        pygame.draw.rect(screen, config.COLOR_BG, text_rect.inflate(10, 4))
        screen.blit(text_surface, text_rect)
    
    def draw_options_menu(self, screen):
        """Draw the options toggle menu"""
        num_items = len(self.map.options_items)
        popup_w, popup_h = 185, 40 + num_items * 21 + 45
        popup_x = self.width // 2 - popup_w // 2
        popup_y = self.height // 2 - popup_h // 2
        
        self.map.draw_popup_box(popup_x, popup_y, popup_w, popup_h)   # Atlas look
        
        title = self.font_medium.render("OPTIONS", True, config.COLOR_BRIGHT)
        screen.blit(title, title.get_rect(center=(popup_x + popup_w // 2, popup_y + 15)))
        
        pygame.draw.line(screen, config.COLOR_DIM,
                        (popup_x + 10, popup_y + 30), (popup_x + popup_w - 10, popup_y + 30), 1)
        
        y_start = popup_y + 40
        row_height = 21
        
        for i, (name, attr) in enumerate(self.map.options_items):
            y = y_start + i * row_height
            is_selected = (not self.map.options_on_reset and
                          not self.map.options_on_ok and
                          self.map.options_selection == i)
            
            value = self.map.pending_opts.get(attr, getattr(self.map, attr))
            checkbox = "[X]" if value else "[ ]"
            val_color = config.COLOR_BRIGHT if value else config.COLOR_DIM
            
            color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_TEXT
            prefix = "> " if is_selected else "  "
            
            screen.blit(self.font_small.render(checkbox, True, val_color), (popup_x + 10, y))
            screen.blit(self.font_small.render(prefix + name, True, color), (popup_x + 40, y))
        
        btn_y = popup_y + popup_h - 35
        pygame.draw.line(screen, config.COLOR_DIM,
                        (popup_x + 10, btn_y - 8), (popup_x + popup_w - 10, btn_y - 8), 1)
        
        reset_color = config.COLOR_HIGHLIGHT if self.map.options_on_reset else config.COLOR_DIM
        reset_text = "> RESET" if self.map.options_on_reset else "  RESET"
        screen.blit(self.font_medium.render(reset_text, True, reset_color), (popup_x + 15, btn_y))
        
        ok_color = config.COLOR_HIGHLIGHT if self.map.options_on_ok else config.COLOR_DIM
        ok_text = "> OK" if self.map.options_on_ok else "  OK"
        screen.blit(self.font_medium.render(ok_text, True, ok_color), (popup_x + 120, btn_y))
    
    def _get_cpo_button_color(self, btn_index):
        """Get CPO button color with pulsing effect when active"""
        cpo = self.map.cpo
        
        if cpo.is_active():
            pulse = (math.sin(cpo.pulse_time * 4) + 1) / 2
            r = int(config.COLOR_DIM[0] + (config.COLOR_BRIGHT[0] - config.COLOR_DIM[0]) * pulse)
            g = int(config.COLOR_DIM[1] + (config.COLOR_BRIGHT[1] - config.COLOR_DIM[1]) * pulse)
            b = int(config.COLOR_DIM[2] + (config.COLOR_BRIGHT[2] - config.COLOR_DIM[2]) * pulse)
            return (r, g, b)
        elif cpo.is_in_setup():
            return config.COLOR_HIGHLIGHT
        elif btn_index == self.map.selected_button:
            return config.COLOR_HIGHLIGHT
        else:
            return config.COLOR_DIM
