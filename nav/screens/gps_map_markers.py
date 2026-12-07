"""
GPS Map Markers
Draws user marker, destination marker, bearing lines, PAN/NAV overlay,
and Meshtastic mesh node markers.
Includes CRT reveal animations for markers and navigation line.
"""
import pygame
import math
import time
import random
from .. import config


class MarkerDrawer:
    """Handles drawing of map markers and navigation lines"""
    
    def __init__(self, map_screen):
        self.map = map_screen
        self.width = map_screen.width
        self.height = map_screen.height
        
        # Font for mesh node labels (small, readable)
        self.mesh_label_font = pygame.font.Font(None, 16)
    
    # =========================================================================
    # STANDARD DRAWING (no animation)
    # =========================================================================
    
    def draw_user_marker_flash(self, screen):
        """Draw flashing user position marker"""
        if int(time.time() * 3) % 2 == 0:
            x, y = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)
            pygame.draw.circle(screen, config.COLOR_BRIGHT, (x, y), 10, 1)
    
    def draw_dest_marker(self, screen):
        """Draw flashing destination triangle marker"""
        x, y = self.map.lat_lon_to_pixel(self.map.dest_lat, self.map.dest_lon)
        flash = (time.time() % 1.0) < 0.5
        color = config.COLOR_BRIGHT if flash else config.COLOR_DIM
        points = [(x, y - 8), (x - 8, y + 8), (x + 8, y + 8)]
        pygame.draw.polygon(screen, color, points, 2)
    
    def draw_bearing_line(self, screen):
        """Draw navigation line from user to destination"""
        ux, uy = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)
        
        if self.map.nav_mode == 'manual' and self.map.waypoints:
            # Draw through waypoints
            prev_x, prev_y = ux, uy
            
            # First waypoint - animated line
            wp_lat, wp_lon = self.map.waypoints[0]
            wp_x, wp_y = self.map.lat_lon_to_pixel(wp_lat, wp_lon)
            self._draw_dashed_line_animated(screen, prev_x, prev_y, wp_x, wp_y, 3)
            pygame.draw.circle(screen, config.COLOR_TEXT, (wp_x, wp_y), 5, 2)
            prev_x, prev_y = wp_x, wp_y
            
            # Remaining waypoints - static lines
            for wp_lat, wp_lon in self.map.waypoints[1:]:
                wp_x, wp_y = self.map.lat_lon_to_pixel(wp_lat, wp_lon)
                self._draw_dashed_line_static(screen, prev_x, prev_y, wp_x, wp_y, config.COLOR_DIM, 2)
                pygame.draw.circle(screen, config.COLOR_DIM, (wp_x, wp_y), 4, 1)
                prev_x, prev_y = wp_x, wp_y
            
            # Final segment to destination
            dx, dy = self.map.lat_lon_to_pixel(self.map.dest_lat, self.map.dest_lon)
            self._draw_dashed_line_static(screen, prev_x, prev_y, dx, dy, config.COLOR_DIM, 2)
        else:
            # Direct line to destination
            dx, dy = self.map.lat_lon_to_pixel(self.map.dest_lat, self.map.dest_lon)
            self._draw_dashed_line_animated(screen, ux, uy, dx, dy, 3)
    
    # =========================================================================
    # MESH NODE MARKERS (Meshtastic LoRa nodes from shared_state)
    # =========================================================================
    
    def draw_mesh_nodes(self, screen):
        """Draw Meshtastic mesh node markers on the map.
        
        Reads mesh_nodes from launcher shared_state via the map screen's
        shared_data['launcher_shared_state']. Each node is drawn as a
        pulsing amber dot with its short_name label.
        
        Node freshness affects brightness:
          - Active (< STALE_SECONDS): full brightness pulse
          - Stale (< DEAD_SECONDS): dimmed, slower pulse
          - Dead (>= DEAD_SECONDS): skipped
        """
        # Get mesh nodes from launcher shared state
        launcher_state = None
        if self.map.shared_data:
            launcher_state = self.map.shared_data.get('launcher_shared_state')
        
        if not launcher_state:
            return
        
        mesh_nodes = launcher_state.get('mesh_nodes', [])
        if not mesh_nodes:
            return
        
        current_time = time.time()
        pulse_phase = current_time * config.MESH_NODE_PULSE_SPEED
        
        for node in mesh_nodes:
            lat = node.get('lat')
            lon = node.get('lon')
            if lat is None or lon is None:
                continue
            
            # Convert to screen coordinates
            x, y = self.map.lat_lon_to_pixel(lat, lon)
            
            # Skip if off-screen (with margin for label)
            if x < -30 or x > self.width + 30 or y < -30 or y > self.height + 30:
                continue
            # Pulsing brightness (ignore freshness for now — always full bright)
            pulse = (math.sin(pulse_phase * math.pi * 2) + 1) / 2
            brightness = 0.7 + 0.3 * pulse
            
            # Pulsing dot only
            pulse = (math.sin(pulse_phase * math.pi * 2) + 1) / 2
            brightness = 0.7 + 0.3 * pulse
            dot_color = (255, int(200 * brightness), int(80 * brightness))
            
            radius = 4
            pygame.draw.circle(screen, dot_color, (x, y), radius)
            pygame.draw.circle(screen, config.COLOR_BRIGHT, (x, y), radius, 1)
            
            # Short name label — static, boxed, no pulse
            short_name = node.get('short_name', '')
            if short_name:
                hops = node.get('hops', 0)
                label_text = f"{short_name} {hops}H"
                label_surface = self.mesh_label_font.render(label_text, True, config.COLOR_BRIGHT)
                label_x = x + config.MESH_NODE_LABEL_OFFSET_X
                label_y = y + config.MESH_NODE_LABEL_OFFSET_Y
                label_rect = label_surface.get_rect(topleft=(label_x, label_y))
                bg_rect = label_rect.inflate(6, 4)
                pygame.draw.rect(screen, config.COLOR_BG, bg_rect)
                pygame.draw.rect(screen, config.COLOR_DIM, bg_rect, 1)
                screen.blit(label_surface, label_rect)

    # =========================================================================
    # NODE CYCLE OVERLAY (map_view_mode — CYCLE NODE LOCALITY)
    # =========================================================================

    def draw_node_cycle_overlay(self, screen):
        """Draw blinking dot on selected node, distance line from user,
        and top-layer label for the selected node.
        
        Called when node_cycle controller is active.
        """
        nc = self.map.node_cycle
        if not nc.is_active():
            return

        node = nc.get_selected_node()
        if not node:
            return

        node_lat = node.get('lat', self.map.user_lat)
        node_lon = node.get('lon', self.map.user_lon)
        nx, ny = self.map.lat_lon_to_pixel(node_lat, node_lon)

        # --- Distance line from user to selected node (skip when on user) ---
        if not nc.is_on_user():
            ux, uy = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)
            self._draw_dashed_line_animated(screen, ux, uy, nx, ny, 2)

        # --- Blinking dot on selected node ---
        blink_on = int(nc.blink_time * 4) % 2 == 0
        if blink_on:
            # Bright outer ring + filled center
            pygame.draw.circle(screen, config.COLOR_BRIGHT, (nx, ny), 8)
            pygame.draw.circle(screen, config.COLOR_BG, (nx, ny), 5)
            pygame.draw.circle(screen, config.COLOR_BRIGHT, (nx, ny), 3)
        else:
            # Dim ring only
            pygame.draw.circle(screen, config.COLOR_TEXT, (nx, ny), 8, 2)

        # --- Top-layer label for selected node (drawn last = highest z) ---
        short_name = node.get('short_name', '')
        long_name = node.get('long_name', '')
        is_user = node.get('_is_user', False)

        if is_user:
            label_text = "YOU"
        elif short_name:
            hops = node.get('hops', 0)
            label_text = f"{short_name} {hops}H"
        else:
            label_text = "???"

        label_font = pygame.font.Font(None, 20)
        label_surface = label_font.render(label_text, True, config.COLOR_BRIGHT)
        label_x = nx + config.MESH_NODE_LABEL_OFFSET_X
        label_y = ny + config.MESH_NODE_LABEL_OFFSET_Y
        label_rect = label_surface.get_rect(topleft=(label_x, label_y))
        bg_rect = label_rect.inflate(8, 6)
        pygame.draw.rect(screen, config.COLOR_BG, bg_rect)
        pygame.draw.rect(screen, config.COLOR_BRIGHT, bg_rect, 1)
        screen.blit(label_surface, label_rect)

        # --- Node counter indicator (e.g. "3/7") ---
        counter_text = f"{nc.selected_index + 1}/{nc.get_node_count()}"
        counter_font = pygame.font.Font(None, 18)
        counter_surface = counter_font.render(counter_text, True, config.COLOR_DIM)
        counter_rect = counter_surface.get_rect(center=(self.width // 2, 50))
        counter_bg = counter_rect.inflate(10, 4)
        pygame.draw.rect(screen, config.COLOR_BG, counter_bg)
        pygame.draw.rect(screen, config.COLOR_DIM, counter_bg, 1)
        screen.blit(counter_surface, counter_rect)

    def draw_locked_node_overlay(self, screen):
        """Draw persistent line and dot for locked node after SELECT.
        
        Shows dashed distance line from user to locked node,
        and a steady bright dot on the locked node position.
        """
        nc = self.map.node_cycle
        if not nc.is_locked():
            return

        node = nc.get_locked_node()
        if not node:
            return

        node_lat = node.get('lat')
        node_lon = node.get('lon')
        if node_lat is None or node_lon is None:
            return

        nx, ny = self.map.lat_lon_to_pixel(node_lat, node_lon)
        ux, uy = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)

        # --- Dashed distance line from user to locked node ---
        self._draw_dashed_line_animated(screen, ux, uy, nx, ny, 2)

        # --- Steady bright dot on locked node ---
        pygame.draw.circle(screen, config.COLOR_BRIGHT, (nx, ny), 8)
        pygame.draw.circle(screen, config.COLOR_BG, (nx, ny), 5)
        pygame.draw.circle(screen, config.COLOR_BRIGHT, (nx, ny), 3)

        # --- Label ---
        short_name = node.get('short_name', '???')
        hops = node.get('hops', 0)
        label_text = f"{short_name} {hops}H"

        label_font = pygame.font.Font(None, 20)
        label_surface = label_font.render(label_text, True, config.COLOR_BRIGHT)
        label_x = nx + config.MESH_NODE_LABEL_OFFSET_X
        label_y = ny + config.MESH_NODE_LABEL_OFFSET_Y
        label_rect = label_surface.get_rect(topleft=(label_x, label_y))
        bg_rect = label_rect.inflate(8, 6)
        pygame.draw.rect(screen, config.COLOR_BG, bg_rect)
        pygame.draw.rect(screen, config.COLOR_BRIGHT, bg_rect, 1)
        screen.blit(label_surface, label_rect)

    # =========================================================================
    # CRT REVEAL ANIMATIONS
    # =========================================================================
    
    def draw_bearing_line_reveal(self, screen, progress):
        """Draw navigation line with CRT reveal effect
        
        Args:
            screen: pygame surface to draw on
            progress: 0.0 to 1.0 animation progress
        """
        ux, uy = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)
        
        if self.map.nav_mode == 'manual' and self.map.waypoints:
            dx, dy = self.map.lat_lon_to_pixel(self.map.dest_lat, self.map.dest_lon)
        else:
            dx, dy = self.map.lat_lon_to_pixel(self.map.dest_lat, self.map.dest_lon)
        
        # Calculate how much of the line to draw based on progress
        line_progress = min(1.0, progress * 1.2)  # Slightly faster than full duration
        
        # Current endpoint (animating from user to dest)
        cur_x = int(ux + (dx - ux) * line_progress)
        cur_y = int(uy + (dy - uy) * line_progress)
        
        # Draw the partial line
        if line_progress > 0.05:
            self._draw_dashed_line_animated(screen, ux, uy, cur_x, cur_y, 3)
        
        # Draw CRT interference at the leading edge
        if progress < 0.9:
            self._draw_reveal_static(screen, cur_x, cur_y, 30, 1.0 - progress)
        
        # Draw waypoint markers as line reaches them
        if self.map.nav_mode == 'manual' and self.map.waypoints:
            total_dist = math.sqrt((dx - ux)**2 + (dy - uy)**2)
            if total_dist > 0:
                for wp_lat, wp_lon in self.map.waypoints:
                    wp_x, wp_y = self.map.lat_lon_to_pixel(wp_lat, wp_lon)
                    wp_dist = math.sqrt((wp_x - ux)**2 + (wp_y - uy)**2)
                    wp_progress = wp_dist / total_dist
                    if line_progress >= wp_progress:
                        pygame.draw.circle(screen, config.COLOR_TEXT, (wp_x, wp_y), 5, 2)
    
    def draw_user_marker_reveal(self, screen, progress):
        """Draw user marker with CRT materialization effect
        
        Args:
            screen: pygame surface to draw on
            progress: 0.0 to 1.0 animation progress
        """
        x, y = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)
        
        # Static intensity decreases as marker materializes
        static_intensity = 1.0 - progress
        
        # Draw localized static first (behind marker)
        if progress < 0.8:
            self._draw_reveal_static(screen, x, y, 20, static_intensity * 0.8)
        
        # Draw marker with increasing opacity/stability
        if progress > 0.2:
            marker_alpha = min(255, int((progress - 0.2) / 0.8 * 255))
            
            # Jitter decreases with progress
            jitter = int((1.0 - progress) * 4)
            jx = x + (random.randint(-jitter, jitter) if jitter > 0 else 0)
            jy = y + (random.randint(-jitter, jitter) if jitter > 0 else 0)
            
            # Flash effect (same as normal)
            if int(time.time() * 3) % 2 == 0:
                color = config.COLOR_BRIGHT
            else:
                color = config.COLOR_DIM
            
            # Draw with potential jitter
            pygame.draw.circle(screen, color, (jx, jy), 10, 1)
    
    def draw_dest_marker_reveal(self, screen, progress):
        """Draw destination marker with CRT materialization effect
        
        Args:
            screen: pygame surface to draw on
            progress: 0.0 to 1.0 animation progress
        """
        x, y = self.map.lat_lon_to_pixel(self.map.dest_lat, self.map.dest_lon)
        
        # Static intensity decreases as marker materializes
        static_intensity = 1.0 - progress
        
        # Draw localized static first (behind marker)
        if progress < 0.8:
            self._draw_reveal_static(screen, x, y, 25, static_intensity * 0.8)
        
        # Draw marker with increasing stability
        if progress > 0.2:
            # Jitter decreases with progress
            jitter = int((1.0 - progress) * 5)
            jx = x + (random.randint(-jitter, jitter) if jitter > 0 else 0)
            jy = y + (random.randint(-jitter, jitter) if jitter > 0 else 0)
            
            # Flash effect (same as normal)
            flash = (time.time() % 1.0) < 0.5
            color = config.COLOR_BRIGHT if flash else config.COLOR_DIM
            
            # Triangle points with jitter
            points = [(jx, jy - 8), (jx - 8, jy + 8), (jx + 8, jy + 8)]
            pygame.draw.polygon(screen, color, points, 2)
    
    def _draw_reveal_static(self, screen, cx, cy, radius, intensity):
        """Draw localized CRT static around a point
        
        Args:
            screen: pygame surface
            cx, cy: center position
            radius: radius of static effect
            intensity: 0.0 to 1.0
        """
        if intensity <= 0:
            return
        
        num_pixels = int(radius * radius * intensity * 0.3)
        for _ in range(num_pixels):
            # Random position within radius
            angle = random.random() * 2 * math.pi
            dist = random.random() * radius
            px = int(cx + math.cos(angle) * dist)
            py = int(cy + math.sin(angle) * dist)
            
            # Keep within screen bounds
            if 0 <= px < self.width and 0 <= py < self.height:
                brightness = random.randint(100, 255)
                color = (brightness, int(brightness * 0.6), 0)
                screen.set_at((px, py), color)
        
        # Occasional horizontal tear lines near the element
        if intensity > 0.3 and random.random() < intensity * 0.5:
            tear_y = cy + random.randint(-radius, radius)
            if 0 <= tear_y < self.height:
                tear_width = random.randint(10, 30)
                tear_x = cx - tear_width // 2
                tear_surface = pygame.Surface((tear_width, 2), pygame.SRCALPHA)
                tear_surface.fill((*config.COLOR_BRIGHT[:3], int(100 * intensity)))
                screen.blit(tear_surface, (tear_x, tear_y))
    
    # =========================================================================
    # DASHED LINE HELPERS
    # =========================================================================
    
    def _draw_dashed_line_animated(self, screen, x1, y1, x2, y2, width):
        """Draw animated marching ants dashed line"""
        dx, dy = x2 - x1, y2 - y1
        dist = math.sqrt(dx * dx + dy * dy)
        if dist < 1:
            return
        
        dash_len = 12
        offset = int(self.map.line_anim_time * 80) % (dash_len * 2)
        nx, ny = dx / dist, dy / dist
        pos = offset
        is_amber = True
        
        while pos < dist + dash_len * 2:
            start = max(0, pos - dash_len)
            end = min(dist, pos)
            if end > start:
                sx, sy = x1 + nx * start, y1 + ny * start
                ex, ey = x1 + nx * end, y1 + ny * end
                color = config.COLOR_BRIGHT if is_amber else config.COLOR_BG
                pygame.draw.line(screen, color, (int(sx), int(sy)), (int(ex), int(ey)), width)
            pos += dash_len
            is_amber = not is_amber
    
    def _draw_dashed_line_static(self, screen, x1, y1, x2, y2, color, width):
        """Draw static dashed line"""
        dx, dy = x2 - x1, y2 - y1
        dist = math.sqrt(dx * dx + dy * dy)
        if dist < 1:
            return
        
        dash_len = 10
        nx, ny = dx / dist, dy / dist
        pos = 0
        is_colored = True
        
        while pos < dist:
            start, end = pos, min(dist, pos + dash_len)
            if end > start:
                sx, sy = x1 + nx * start, y1 + ny * start
                ex, ey = x1 + nx * end, y1 + ny * end
                draw_color = color if is_colored else config.COLOR_BG
                pygame.draw.line(screen, draw_color, (int(sx), int(sy)), (int(ex), int(ey)), width)
            pos += dash_len
            is_colored = not is_colored
    
    # =========================================================================
    # PAN/NAV OVERLAY
    # =========================================================================
    
    def draw_pan_nav_overlay(self, screen):
        """Draw PAN/NAV radar lines and joints"""
        pan_nav = self.map.pan_nav
        
        origin_x, origin_y = self.map.lat_lon_to_pixel(pan_nav.origin_lat, pan_nav.origin_lon)
        prev_x, prev_y = self.map.lat_lon_to_pixel(self.map.user_lat, self.map.user_lon)
        
        # Draw joint path
        for joint_lat, joint_lon in pan_nav.joints:
            jx, jy = self.map.lat_lon_to_pixel(joint_lat, joint_lon)
            pygame.draw.line(screen, config.COLOR_DIM, (prev_x, prev_y), (jx, jy), 1)
            pygame.draw.circle(screen, config.COLOR_TEXT, (jx, jy), 4, 1)
            prev_x, prev_y = jx, jy
        
        # Line from last joint to current origin
        if pan_nav.joints:
            pygame.draw.line(screen, config.COLOR_DIM, (prev_x, prev_y), (origin_x, origin_y), 1)
        
        # Radar line
        angle_rad = math.radians(pan_nav.radar_angle - 90)
        line_length = max(self.width, self.height) * 2
        edge_x = origin_x + math.cos(angle_rad) * line_length
        edge_y = origin_y + math.sin(angle_rad) * line_length
        
        if pan_nav.state == pan_nav.STATE_ANGLE:
            # Full radar line from origin
            pygame.draw.line(screen, config.COLOR_BRIGHT,
                           (origin_x, origin_y), (int(edge_x), int(edge_y)), 2)
            pygame.draw.circle(screen, config.COLOR_TEXT, (origin_x, origin_y), 5, 1)
        else:
            # Line to dot, then dim line to edge
            dot_x, dot_y = pan_nav.get_dot_screen_pos()
            pygame.draw.line(screen, config.COLOR_BRIGHT, (origin_x, origin_y), (dot_x, dot_y), 2)
            pygame.draw.line(screen, config.COLOR_DIM, (dot_x, dot_y), (int(edge_x), int(edge_y)), 1)
            
            # Flashing dot
            if int(self.map.dot_flash_time * 4) % 2 == 0:
                pygame.draw.circle(screen, config.COLOR_BRIGHT, (dot_x, dot_y), 6)
            else:
                pygame.draw.circle(screen, config.COLOR_BG, (dot_x, dot_y), 6)
            pygame.draw.circle(screen, config.COLOR_TEXT, (dot_x, dot_y), 6, 1)
            pygame.draw.circle(screen, config.COLOR_TEXT, (origin_x, origin_y), 5, 1)
