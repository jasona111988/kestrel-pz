"""
GPS Map Renderer - Labels
Handles freeway labels, street labels, city names, and state names
Now CPO-aware: uses rendered_freeways data when available
City names filtered by CPO corridor when active
"""
import pygame
import math
import re
from .. import config

# US State data: (full_name, abbrev, center_lat, center_lon, capital, cap_lat, cap_lon)
US_STATES = [
    ("ALABAMA", "AL", 32.7, -86.7, "MONTGOMERY", 32.377, -86.300),
    ("ALASKA", "AK", 64.0, -153.0, "JUNEAU", 58.302, -134.420),
    ("ARIZONA", "AZ", 34.2, -111.6, "PHOENIX", 33.448, -112.074),
    ("ARKANSAS", "AR", 34.8, -92.2, "LITTLE ROCK", 34.746, -92.290),
    ("CALIFORNIA", "CA", 37.2, -119.4, "SACRAMENTO", 38.576, -121.494),
    ("COLORADO", "CO", 39.0, -105.5, "DENVER", 39.739, -104.990),
    ("CONNECTICUT", "CT", 41.6, -72.7, "HARTFORD", 41.764, -72.683),
    ("DELAWARE", "DE", 39.0, -75.5, "DOVER", 39.158, -75.525),
    ("FLORIDA", "FL", 28.6, -82.4, "TALLAHASSEE", 30.455, -84.253),
    ("GEORGIA", "GA", 32.6, -83.4, "ATLANTA", 33.749, -84.388),
    ("HAWAII", "HI", 20.8, -156.3, "HONOLULU", 21.307, -157.858),
    ("IDAHO", "ID", 44.4, -114.6, "BOISE", 43.618, -116.215),
    ("ILLINOIS", "IL", 40.0, -89.2, "SPRINGFIELD", 39.799, -89.644),
    ("INDIANA", "IN", 39.9, -86.3, "INDIANAPOLIS", 39.768, -86.158),
    ("IOWA", "IA", 42.0, -93.5, "DES MOINES", 41.591, -93.604),
    ("KANSAS", "KS", 38.5, -98.4, "TOPEKA", 39.049, -95.678),
    ("KENTUCKY", "KY", 37.8, -85.7, "FRANKFORT", 38.197, -84.873),
    ("LOUISIANA", "LA", 31.0, -92.0, "BATON ROUGE", 30.457, -91.187),
    ("MAINE", "ME", 45.3, -69.0, "AUGUSTA", 44.307, -69.782),
    ("MARYLAND", "MD", 39.0, -76.7, "ANNAPOLIS", 38.979, -76.491),
    ("MASSACHUSETTS", "MA", 42.2, -71.8, "BOSTON", 42.361, -71.057),
    ("MICHIGAN", "MI", 44.3, -85.4, "LANSING", 42.733, -84.555),
    ("MINNESOTA", "MN", 46.3, -94.3, "ST. PAUL", 44.954, -93.102),
    ("MISSISSIPPI", "MS", 32.7, -89.7, "JACKSON", 32.303, -90.182),
    ("MISSOURI", "MO", 38.3, -92.4, "JEFFERSON CITY", 38.577, -92.173),
    ("MONTANA", "MT", 47.0, -109.6, "HELENA", 46.586, -112.018),
    ("NEBRASKA", "NE", 41.5, -99.8, "LINCOLN", 40.810, -96.681),
    ("NEVADA", "NV", 39.3, -116.6, "CARSON CITY", 39.165, -119.766),
    ("NEW HAMPSHIRE", "NH", 43.6, -71.5, "CONCORD", 43.207, -71.538),
    ("NEW JERSEY", "NJ", 40.1, -74.7, "TRENTON", 40.220, -74.770),
    ("NEW MEXICO", "NM", 34.4, -106.1, "SANTA FE", 35.687, -105.938),
    ("NEW YORK", "NY", 42.9, -75.5, "ALBANY", 42.653, -73.758),
    ("NORTH CAROLINA", "NC", 35.5, -79.8, "RALEIGH", 35.780, -78.639),
    ("NORTH DAKOTA", "ND", 47.4, -100.3, "BISMARCK", 46.809, -100.784),
    ("OHIO", "OH", 40.4, -82.8, "COLUMBUS", 39.962, -83.000),
    ("OKLAHOMA", "OK", 35.6, -97.5, "OKLAHOMA CITY", 35.472, -97.520),
    ("OREGON", "OR", 43.9, -120.6, "SALEM", 44.943, -123.035),
    ("PENNSYLVANIA", "PA", 40.9, -77.8, "HARRISBURG", 40.264, -76.884),
    ("RHODE ISLAND", "RI", 41.7, -71.5, "PROVIDENCE", 41.824, -71.413),
    ("SOUTH CAROLINA", "SC", 33.9, -80.9, "COLUMBIA", 34.000, -81.035),
    ("SOUTH DAKOTA", "SD", 44.4, -100.2, "PIERRE", 44.368, -100.351),
    ("TENNESSEE", "TN", 35.8, -86.3, "NASHVILLE", 36.167, -86.778),
    ("TEXAS", "TX", 31.5, -99.4, "AUSTIN", 30.267, -97.743),
    ("UTAH", "UT", 39.3, -111.7, "SALT LAKE CITY", 40.759, -111.888),
    ("VERMONT", "VT", 44.0, -72.7, "MONTPELIER", 44.260, -72.576),
    ("VIRGINIA", "VA", 37.5, -78.8, "RICHMOND", 37.541, -77.434),
    ("WASHINGTON", "WA", 47.4, -120.5, "OLYMPIA", 47.038, -122.893),
    ("WEST VIRGINIA", "WV", 38.9, -80.5, "CHARLESTON", 38.350, -81.633),
    ("WISCONSIN", "WI", 44.6, -89.7, "MADISON", 43.075, -89.384),
    ("WYOMING", "WY", 43.0, -107.5, "CHEYENNE", 41.140, -104.820),
]


class LabelRenderer:
    """Renders map labels (freeways, streets, cities)"""
    
    def __init__(self, parent_renderer):
        self.parent = parent_renderer
        self.width = parent_renderer.width
        self.height = parent_renderer.height
    
    # =========================================================================
    # FREEWAY LABELS
    # =========================================================================
    
    def _get_freeway_label_min_dist(self, zoom):
        """Get minimum distance between freeway labels based on zoom level
        
        At low zoom (Z* overview), freeways are compressed into fewer pixels,
        so we allow tighter label spacing to ensure all major routes get labeled.
        At high zoom, spread labels out more to avoid clutter.
        """
        if zoom <= 8:
            return 30
        elif zoom <= 10:
            return 40
        elif zoom <= 12:
            return 50
        else:
            return 60
    
    def draw_freeway_labels(self, conn, temp, ctx):
        """Draw freeway/highway route labels
        
        When rendered_freeways data exists (from road renderer), uses that
        to place labels only on actually rendered roads. Otherwise falls
        back to standard DB query.
        """
        rendered_freeways = getattr(self.parent, 'rendered_freeways', None)
        
        if rendered_freeways and len(rendered_freeways) > 0:
            self._draw_freeway_labels_from_rendered(temp, ctx, rendered_freeways)
        else:
            self._draw_freeway_labels_from_db(conn, temp, ctx)
    
    def _draw_freeway_labels_from_rendered(self, temp, ctx, rendered_freeways):
        """Draw labels using rendered_freeways data collected during road rendering
        
        Improved: finds center of VISIBLE portion rather than global midpoint,
        ensuring labels appear even for short freeway runs in CPO corridors.
        Uses zoom-scaled min_dist to allow tighter spacing at low zoom.
        """
        label_positions = []
        min_dist = self._get_freeway_label_min_dist(ctx.zoom)
        
        for ref, coords in rendered_freeways.items():
            if ctx.is_stopped():
                break
            
            if not coords or len(coords) < 2:
                continue
            
            # First pass: find all visible coordinates
            visible_coords = []
            for lat, lon in coords:
                x, y = ctx.lat_lon_to_pixel(lat, lon)
                if 20 < x < self.width - 20 and 20 < y < self.height - 20:
                    visible_coords.append((x, y, lat, lon))
            
            if not visible_coords:
                continue
            
            # Use center of VISIBLE portion (not global midpoint)
            mid_idx = len(visible_coords) // 2
            mid_x, mid_y = visible_coords[mid_idx][0], visible_coords[mid_idx][1]
            
            if self._too_close(mid_x, mid_y, label_positions, min_dist=min_dist):
                continue
            
            self._draw_boxed_label(temp, ref, mid_x, mid_y, 
                                  self.parent.label_font, 
                                  config.COLOR_BRIGHT, config.COLOR_DIM)
            label_positions.append((mid_x, mid_y))
        
        ctx.update_surface(temp)
        print(f"Drew {len(label_positions)} freeway labels from rendered data (min_dist={min_dist})")
    
    def _draw_freeway_labels_from_db(self, conn, temp, ctx):
        """Draw labels using standard DB query (non-CPO mode)"""
        spatial_clause, spatial_params = ctx.spatial_query('lines')
        min_dist = self._get_freeway_label_min_dist(ctx.zoom)
        
        try:
            query = f'''SELECT highway, name, other_tags, AsText(GEOMETRY) FROM lines 
                WHERE highway IN ('motorway', 'trunk', 'primary')
                AND (name IS NOT NULL OR other_tags LIKE '%"ref"%')
                AND {spatial_clause}
                LIMIT 100'''
            
            cur = conn.execute(query, spatial_params)
            label_positions = []
            
            for highway, name, other_tags, wkt in cur.fetchall():
                if ctx.is_stopped():
                    break
                if not wkt or 'LINESTRING' not in wkt:
                    continue
                
                ref = self._extract_route_ref(other_tags)
                if not ref:
                    continue
                
                try:
                    coords = self._parse_linestring_simple(wkt)
                    if len(coords) < 2:
                        continue
                    
                    mid_lat, mid_lon = coords[len(coords) // 2]
                    mid_x, mid_y = ctx.lat_lon_to_pixel(mid_lat, mid_lon)
                    
                    if not (20 < mid_x < self.width - 20 and 20 < mid_y < self.height - 20):
                        continue
                    
                    if self._too_close(mid_x, mid_y, label_positions, min_dist=min_dist):
                        continue
                    
                    self._draw_boxed_label(temp, ref, mid_x, mid_y, 
                                          self.parent.label_font, 
                                          config.COLOR_BRIGHT, config.COLOR_DIM)
                    label_positions.append((mid_x, mid_y))
                    
                except:
                    pass
            
            ctx.update_surface(temp)
            
        except Exception as e:
            print(f"Freeway label error: {e}")
    
    def _extract_route_ref(self, other_tags):
        """Extract route reference from OSM tags"""
        if not other_tags:
            return None
        match = re.search(r'"ref"=>"([^"]+)"', other_tags)
        return match.group(1) if match else None
    
    def _draw_boxed_label(self, surface, text, x, y, font, text_color, box_color):
        """Draw a label with background box"""
        label_surface = self.parent.render_label(text, font, text_color)
        label_rect = label_surface.get_rect(center=(x, y))
        bg_rect = label_rect.inflate(6, 4)
        
        pygame.draw.rect(surface, config.COLOR_BG, bg_rect)
        pygame.draw.rect(surface, box_color, bg_rect, 1)
        surface.blit(label_surface, label_rect)
    
    # =========================================================================
    # STREET LABELS
    # =========================================================================
    
    def draw_street_labels(self, conn, temp, ctx):
        """Draw street name labels"""
        if ctx.zoom < 15:
            return
        
        spatial_clause, spatial_params = ctx.spatial_query('lines')
        
        try:
            query = f'''SELECT highway, name, AsText(GEOMETRY) FROM lines 
                WHERE highway IN ('residential', 'tertiary', 'secondary', 'primary')
                AND name IS NOT NULL AND name != ''
                AND {spatial_clause}
                LIMIT 200'''
            
            cur = conn.execute(query, spatial_params)
            label_positions = []
            count = 0
            
            for highway, name, wkt in cur.fetchall():
                if ctx.is_stopped():
                    break
                if not wkt or 'LINESTRING' not in wkt or not name:
                    continue
                
                try:
                    coords = self._parse_linestring_simple(wkt)
                    if len(coords) < 2:
                        continue
                    
                    label = name.upper()[:20]
                    mid_lat, mid_lon = coords[len(coords) // 2]
                    mid_x, mid_y = ctx.lat_lon_to_pixel(mid_lat, mid_lon)
                    
                    if not (30 < mid_x < self.width - 30 and 30 < mid_y < self.height - 30):
                        continue
                    
                    if self._too_close(mid_x, mid_y, label_positions, min_dist=80):
                        continue
                    
                    label_surface = self.parent.render_label(label.upper(), self.parent.label_font, config.COLOR_TEXT)
                    label_rect = label_surface.get_rect(center=(mid_x, mid_y))
                    bg_rect = label_rect.inflate(4, 2)
                    pygame.draw.rect(temp, config.COLOR_BG, bg_rect)
                    temp.blit(label_surface, label_rect)
                    
                    label_positions.append((mid_x, mid_y))
                    count += 1
                    
                    if count % 10 == 0:
                        ctx.update_surface(temp)
                        
                except:
                    pass
            
            ctx.update_surface(temp)
            
        except Exception as e:
            print(f"Street label error: {e}")
    
    # =========================================================================
    # CITY NAMES
    # =========================================================================
    
    def draw_city_names(self, temp, ctx, tiger_db_path, options=None):
        """Draw city name labels from TIGER database
        
        If navigating with a destination city, that city is:
        1. Excluded from normal rendering (prevents duplicates)
        2. Rendered above the destination marker with edge clamping
        
        If CPO is active, cities outside the corridor are filtered out.
        """
        min_lon, max_lon, min_lat, max_lat = ctx.bbox
        zoom = ctx.zoom
        
        # Get destination city info if navigating
        dest_city = options.get('dest_city') if options else None
        dest_city_state = options.get('dest_city_state') if options else None
        dest_lat = options.get('dest_lat') if options else None
        dest_lon = options.get('dest_lon') if options else None
        navigating = options.get('navigating', False) if options else False
        
        # Get CPO corridor info for filtering
        cpo_active = options.get('cpo_active', False) if options else False
        cpo_path = options.get('cpo_path', []) if options else []
        cpo_width_miles = options.get('cpo_width', 1.0) if options else 1.0
        
        if zoom <= 7:
            min_addresses, limit = 10000, 20
        elif zoom <= 10:
            min_addresses, limit = 1000, 50
        else:
            min_addresses, limit = 100, 100
        
        try:
            import sqlite3
            conn = sqlite3.connect(tiger_db_path)
            
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='city_centers'"
            )
            if not cursor.fetchone():
                conn.close()
                return
            
            query = '''SELECT city, state, lat, lon, address_count FROM city_centers
                WHERE lat >= ? AND lat <= ? AND lon >= ? AND lon <= ?
                AND address_count >= ?
                ORDER BY address_count DESC
                LIMIT ?'''
            
            cursor = conn.execute(query, (min_lat, max_lat, min_lon, max_lon, min_addresses, limit))
            label_positions = []
            count = 0
            
            for city, state, lat, lon, addr_count in cursor.fetchall():
                if ctx.is_stopped():
                    break
                
                # Skip destination city - we'll render it above the marker instead
                if (navigating and dest_city and dest_city_state and 
                    city.upper() == dest_city.upper() and 
                    state.upper() == dest_city_state.upper()):
                    continue
                
                # CPO corridor filtering - skip cities outside corridor
                if cpo_active and cpo_path and len(cpo_path) >= 2:
                    if not self._point_in_corridor(lat, lon, cpo_path, cpo_width_miles):
                        continue
                
                x, y = ctx.lat_lon_to_pixel(lat, lon)
                
                if not (20 < x < self.width - 20 and 20 < y < self.height - 20):
                    continue
                
                min_dist = 100 if zoom <= 8 else 70 if zoom <= 12 else 50
                if self._too_close(x, y, label_positions, min_dist=min_dist):
                    continue
                
                font = self.parent.city_font_large if addr_count > 50000 else self.parent.city_font
                label = city.upper()
                
                label_surface = self.parent.render_label(label, font, config.COLOR_TEXT)
                label_rect = label_surface.get_rect(center=(x, y))
                bg_rect = label_rect.inflate(6, 2)
                pygame.draw.rect(temp, config.COLOR_BG, bg_rect)
                temp.blit(label_surface, label_rect)
                
                label_positions.append((x, y))
                count += 1
                
                if count % 5 == 0:
                    ctx.update_surface(temp)
            
            conn.close()
            
            # Draw destination city above marker if navigating
            if navigating and dest_city and dest_lat is not None and dest_lon is not None:
                self._draw_dest_city_label(temp, ctx, dest_city, dest_lat, dest_lon)
            
            ctx.update_surface(temp)
            
        except Exception as e:
            print(f"City name error: {e}")
    
    def _point_in_corridor(self, lat, lon, path, width_miles):
        """Check if a point is within the CPO corridor
        
        Args:
            lat, lon: Point to check
            path: List of (lat, lon) tuples defining the corridor path
            width_miles: Corridor width in miles
            
        Returns:
            True if point is within corridor, False otherwise
        """
        if not path or len(path) < 2:
            return True  # No valid path, don't filter
        
        # Check distance to each segment of the path
        for i in range(len(path) - 1):
            p1_lat, p1_lon = path[i]
            p2_lat, p2_lon = path[i + 1]
            
            dist = self._point_to_segment_distance(lat, lon, p1_lat, p1_lon, p2_lat, p2_lon)
            if dist <= width_miles:
                return True
        
        return False
    
    def _point_to_segment_distance(self, lat, lon, p1_lat, p1_lon, p2_lat, p2_lon):
        """Calculate distance from point to line segment in miles
        
        Uses projection onto segment with haversine for actual distance.
        """
        # Convert to approximate Cartesian for projection calculation
        avg_lat = (p1_lat + p2_lat + lat) / 3
        lon_scale = math.cos(math.radians(avg_lat))
        
        # Scale coordinates
        x = lon * lon_scale
        y = lat
        x1 = p1_lon * lon_scale
        y1 = p1_lat
        x2 = p2_lon * lon_scale
        y2 = p2_lat
        
        # Vector from p1 to p2
        dx = x2 - x1
        dy = y2 - y1
        
        # Length squared of segment
        len_sq = dx * dx + dy * dy
        
        if len_sq < 1e-10:
            closest_lat, closest_lon = p1_lat, p1_lon
        else:
            t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / len_sq))
            closest_lon = (p1_lon + t * (p2_lon - p1_lon))
            closest_lat = (p1_lat + t * (p2_lat - p1_lat))
        
        return self._haversine_miles(lat, lon, closest_lat, closest_lon)
    
    def _haversine_miles(self, lat1, lon1, lat2, lon2):
        """Calculate distance between two points in miles"""
        R = 3959  # Earth radius in miles
        lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
        return R * 2 * math.asin(math.sqrt(a))
    
    def _draw_dest_city_label(self, temp, ctx, city_name, dest_lat, dest_lon):
        """Draw destination city label above the marker with edge clamping
        
        Only draws if destination marker is visible or close to visible on screen.
        """
        # Get marker pixel position
        x, y = ctx.lat_lon_to_pixel(dest_lat, dest_lon)
        
        # Only draw if marker is on screen or within 50px of screen edge
        # Don't draw if marker is completely off-screen
        margin = 50
        if x < -margin or x > self.width + margin or y < -margin or y > self.height + margin:
            return
        
        # Position label above marker (triangle marker is ~16px tall)
        label_y = y - 22
        
        # Use standard city font
        font = self.parent.city_font
        label = city_name.upper()
        label_surface = self.parent.render_label(label, font, config.COLOR_TEXT)
        label_rect = label_surface.get_rect(center=(x, label_y))
        
        # Clamp to screen edges with 20px padding
        edge_pad = 20
        if label_rect.left < edge_pad:
            label_rect.left = edge_pad
        if label_rect.right > self.width - edge_pad:
            label_rect.right = self.width - edge_pad
        if label_rect.top < edge_pad:
            label_rect.top = edge_pad
        if label_rect.bottom > self.height - edge_pad:
            label_rect.bottom = self.height - edge_pad
        
        # Draw background and label (same style as other city labels)
        bg_rect = label_rect.inflate(6, 2)
        pygame.draw.rect(temp, config.COLOR_BG, bg_rect)
        temp.blit(label_surface, label_rect)
    
    # =========================================================================
    # STATE NAMES (Z4-5)
    # =========================================================================
    
    def draw_state_names(self, temp, ctx):
        """Draw state names and capital cities at Z4-5"""
        min_lon, max_lon, min_lat, max_lat = ctx.bbox
        zoom = ctx.zoom
        
        state_font = pygame.font.Font(None, 28)
        capital_font = pygame.font.Font(None, 18)
        
        for state_name, abbrev, lat, lon, capital, cap_lat, cap_lon in US_STATES:
            if ctx.is_stopped():
                break
            
            if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
                continue
            
            x, y = ctx.lat_lon_to_pixel(lat, lon)
            
            if not (30 < x < self.width - 30 and 30 < y < self.height - 30):
                continue
            
            if zoom <= 4:
                label = abbrev
            else:
                label = state_name if len(state_name) <= 12 else abbrev
            
            label_surface = self.parent.render_label(label, state_font, config.COLOR_TEXT)
            label_rect = label_surface.get_rect(center=(x, y))
            bg_rect = label_rect.inflate(8, 4)
            pygame.draw.rect(temp, config.COLOR_BG, bg_rect)
            pygame.draw.rect(temp, config.COLOR_DIM, bg_rect, 1)
            temp.blit(label_surface, label_rect)

            # Draw capital at Z5
            if zoom >= 5 and min_lat <= cap_lat <= max_lat and min_lon <= cap_lon <= max_lon:
                cx, cy = ctx.lat_lon_to_pixel(cap_lat, cap_lon)
                if 20 < cx < self.width - 20 and 20 < cy < self.height - 20:
                    pygame.draw.circle(temp, config.COLOR_BRIGHT, (cx, cy), 3)
                    cap_surface = self.parent.render_label(capital, capital_font, config.COLOR_DIM)
                    cap_rect = cap_surface.get_rect(midleft=(cx + 6, cy))
                    temp.blit(cap_surface, cap_rect)
        
        ctx.update_surface(temp)
    
    # =========================================================================
    # HELPERS
    # =========================================================================
    
    def _parse_linestring_simple(self, wkt):
        """Parse WKT LINESTRING to coordinate list"""
        coords = []
        try:
            inner = wkt.split('(')[1].split(')')[0]
            for pair in inner.split(','):
                parts = pair.strip().split()
                if len(parts) >= 2:
                    coords.append((float(parts[1]), float(parts[0])))
        except:
            pass
        return coords
    
    def _too_close(self, x, y, positions, min_dist=50):
        """Check if position is too close to existing positions"""
        for px, py in positions:
            if abs(x - px) < min_dist and abs(y - py) < min_dist:
                return True
        return False
