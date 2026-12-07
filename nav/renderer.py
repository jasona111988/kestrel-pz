"""
ATLAS Renderer
Draws map features, markers, and manages progressive rendering
"""

import pygame
import threading
import time
from . import config
from . import projection


class MapRenderer:
    """Handles all map drawing operations"""
    
    def __init__(self, database):
        self.database = database
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        
        # Rendering thread
        self.render_thread = None
        self.render_stop_event = threading.Event()
        self.render_lock = threading.Lock()
        
        # Render state
        self.display_surface = None
        self.current_render_key = None
        self.render_progress = 0.0
        self.is_rendering = False
        
        # Flash effect for progressive rendering
        self.flash_roads = []
    
    def trigger_render(self, center_lat, center_lon, zoom):
        """Trigger a new background render for viewport"""
        render_key = (round(center_lat, 4), round(center_lon, 4), zoom)
        
        # Skip if already rendering same view
        if render_key == self.current_render_key and self.is_rendering:
            return
        
        # Stop existing render
        self.render_stop_event.set()
        if self.render_thread and self.render_thread.is_alive():
            self.render_thread.join(timeout=0.1)
        
        # Start new render
        self.render_stop_event.clear()
        self.current_render_key = render_key
        self.render_thread = threading.Thread(
            target=self._render_worker,
            args=(center_lat, center_lon, zoom),
            daemon=True
        )
        self.render_thread.start()
    
    def _render_worker(self, center_lat, center_lon, zoom):
        """Background thread - renders roads progressively"""
        self.is_rendering = True
        self.render_progress = 0.0
        
        # Create temporary surface
        temp = pygame.Surface((self.width, self.height))
        temp.fill(config.COLOR_BG)
        
        # Get viewport bounding box
        bbox = projection.get_viewport_bbox(center_lat, center_lon, zoom, buffer=0.1)
        
        # Scale factor for line widths
        zoom_diff = zoom - config.MIN_ZOOM
        scale_factor = min(2 ** zoom_diff, 4)  # Cap at 4x
        
        # Collect all features to draw
        features_to_draw = []
        
        # Query water first (draws underneath roads)
        water_features = self.database.query_water(bbox, zoom)
        for water_type, coords in water_features:
            style = config.WATER_STYLES.get(water_type, (config.COLOR_DIM, 1, 0))
            color, base_width, _ = style
            width = base_width if base_width == 0 else max(1, int(base_width * scale_factor))
            features_to_draw.append((0, water_type, coords, color, width))  # Priority 0
        
        # Query roads
        road_features = self.database.query_roads(bbox, zoom)
        for road_type, coords in road_features:
            style = config.ROAD_STYLES.get(road_type, (config.COLOR_FAINT, 1, 14))
            color, base_width, _ = style
            width = max(1, int(base_width * scale_factor))
            
            # Priority: motorways first, residential last
            priority = {'motorway': 1, 'trunk': 1, 'primary': 2, 'secondary': 3,
                       'tertiary': 3, 'residential': 4, 'unclassified': 4, 'service': 5}
            p = priority.get(road_type, 4)
            features_to_draw.append((p, road_type, coords, color, width))
        
        # Sort by priority
        features_to_draw.sort(key=lambda x: x[0])
        total_features = len(features_to_draw)
        
        # Draw features one at a time (progressive)
        for i, (priority, feature_type, coords, color, width) in enumerate(features_to_draw):
            if self.render_stop_event.is_set():
                break
            
            # Convert coordinates to screen pixels
            points = [projection.lat_lon_to_pixel(lat, lon, center_lat, center_lon, zoom) 
                     for lat, lon in coords]
            
            if len(points) > 1:
                # Water polygons are filled
                if feature_type == 'water' and len(points) > 2:
                    pygame.draw.polygon(temp, color, points, 0)
                else:
                    pygame.draw.lines(temp, color, False, points, width)
                    # Add to flash list (not water)
                    if feature_type != 'water':
                        self.flash_roads.append((points, color, width, time.time()))
                
                # Update display surface
                with self.render_lock:
                    self.display_surface = temp.copy()
                
                self.render_progress = (i + 1) / total_features if total_features > 0 else 1.0
        
        # Final update
        if not self.render_stop_event.is_set():
            with self.render_lock:
                self.display_surface = temp.copy()
            self.render_progress = 1.0
        
        self.is_rendering = False
    
    def get_surface(self):
        """Get current rendered surface (thread-safe)"""
        with self.render_lock:
            return self.display_surface
    
    def draw_flash_effects(self, screen):
        """Draw flash effects for recently rendered roads"""
        current_time = time.time()
        active_flashes = []
        
        for points, base_color, width, timestamp in self.flash_roads:
            age = current_time - timestamp
            if age < 0.2:  # Flash lasts 0.2 seconds
                intensity = 1.0 - (age / 0.2)
                flash_r = min(255, int(base_color[0] + (255 - base_color[0]) * intensity))
                flash_g = min(255, int(base_color[1] + (255 - base_color[1]) * intensity))
                flash_b = min(255, int(base_color[2] + (200 - base_color[2]) * intensity))
                pygame.draw.lines(screen, (flash_r, flash_g, flash_b), False, points, width + 1)
                active_flashes.append((points, base_color, width, timestamp))
        
        self.flash_roads = active_flashes
    
    def draw_you_marker(self, screen, lat, lon, center_lat, center_lon, zoom):
        """Draw YOU marker - small flashing X"""
        x, y = projection.lat_lon_to_pixel(lat, lon, center_lat, center_lon, zoom)
        
        # Flash effect
        flash_on = (time.time() % config.MARKER_YOU_FLASH_RATE) < (config.MARKER_YOU_FLASH_RATE / 2)
        color = config.COLOR_BRIGHT if flash_on else config.COLOR_DIM
        
        size = config.MARKER_YOU_SIZE
        
        # Draw X
        pygame.draw.line(screen, color, (x - size, y - size), (x + size, y + size), 2)
        pygame.draw.line(screen, color, (x - size, y + size), (x + size, y - size), 2)
        pygame.draw.circle(screen, color, (x, y), size + 2, 1)
    
    def draw_dest_marker(self, screen, lat, lon, center_lat, center_lon, zoom):
        """Draw DESTINATION marker - flashing filled triangle"""
        x, y = projection.lat_lon_to_pixel(lat, lon, center_lat, center_lon, zoom)
        
        # Flash effect
        flash_on = (time.time() % config.MARKER_DEST_FLASH_RATE) < (config.MARKER_DEST_FLASH_RATE / 2)
        color = config.COLOR_BRIGHT if flash_on else config.COLOR_DIM
        
        size = config.MARKER_DEST_SIZE
        
        # Triangle pointing down (like a map pin)
        points = [
            (x, y + size),       # Bottom point
            (x - size, y - size),  # Top left
            (x + size, y - size)   # Top right
        ]
        pygame.draw.polygon(screen, color, points, 0)  # Filled
        pygame.draw.polygon(screen, config.COLOR_BRIGHT, points, 2)  # Outline
    
    def draw_distance_line(self, screen, user_pos, dest_pos, center_lat, center_lon, zoom):
        """Draw dashed line between user and destination with distance label"""
        x1, y1 = projection.lat_lon_to_pixel(user_pos[0], user_pos[1], center_lat, center_lon, zoom)
        x2, y2 = projection.lat_lon_to_pixel(dest_pos[0], dest_pos[1], center_lat, center_lon, zoom)
        
        # Calculate pixel distance for dashes
        import math
        dx = x2 - x1
        dy = y2 - y1
        dist = math.sqrt(dx**2 + dy**2)
        
        if dist > 0:
            # Animated dashes
            dash_length = 10
            offset = int(time.time() * 20) % (dash_length * 2)
            
            steps = int(dist / dash_length)
            for i in range(steps):
                if (i + offset // dash_length) % 2 == 0:
                    start_x = x1 + (dx * i / steps)
                    start_y = y1 + (dy * i / steps)
                    end_x = x1 + (dx * (i + 1) / steps)
                    end_y = y1 + (dy * (i + 1) / steps)
                    pygame.draw.line(screen, config.COLOR_DIM,
                                   (int(start_x), int(start_y)),
                                   (int(end_x), int(end_y)), 1)
        
        # Distance label at midpoint
        distance_km = projection.haversine_distance(
            user_pos[0], user_pos[1], dest_pos[0], dest_pos[1]
        )
        
        mid_x = (x1 + x2) // 2
        mid_y = (y1 + y2) // 2
        
        if distance_km < 1:
            dist_text = f"{int(distance_km * 1000)}m"
        else:
            dist_text = f"{distance_km:.1f}km"
        
        # Draw with background for readability
        font = pygame.font.Font(None, 16)
        text = font.render(dist_text, True, config.COLOR_TEXT)
        text_rect = text.get_rect(center=(mid_x, mid_y - 10))
        
        pygame.draw.rect(screen, config.COLOR_BG, text_rect.inflate(4, 2))
        screen.blit(text, text_rect)
    
    def stop(self):
        """Stop any active rendering"""
        self.render_stop_event.set()
        if self.render_thread and self.render_thread.is_alive():
            self.render_thread.join(timeout=0.5)
