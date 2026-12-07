"""
GPS Map Renderer - Roads
Handles road rendering with segment merging, flash effects, and CPO corridor filtering
Also tracks rendered freeways for label placement
"""
import pygame
import time
import re
from .. import config
from .. import projection
from ..road_merger import merge_road_segments


class RoadRenderer:
    """Renders roads from database with optional CPO corridor filtering"""
    
    def __init__(self, parent_renderer):
        self.parent = parent_renderer
        self.width = parent_renderer.width
        self.height = parent_renderer.height
        self.screen_cx = parent_renderer.screen_cx
        self.screen_cy = parent_renderer.screen_cy
    
    def draw_roads(self, conn, temp, ctx, options=None):
        """Draw roads with segment merging and optional CPO corridor filtering"""
        if options is None:
            options = {}
        
        opt_highways = options.get('opt_highways', False)
        opt_streets = options.get('opt_streets', False)
        zoom = ctx.zoom
        
        # Check for CPO corridor filtering
        cpo_active = options.get('cpo_active', False)
        cpo_path = options.get('cpo_path', [])
        cpo_buffer_deg = options.get('cpo_buffer_degrees', 0)
        cpo_bbox = options.get('cpo_bbox', None)
        
        # Clear rendered freeways tracking
        self.parent.rendered_freeways = {}
        
        # At Z4-Z8, only render highways if opt_highways is ON
        if zoom <= 8:
            if not opt_highways:
                return
        
        # Build road types list based on zoom and options
        types = ['motorway', 'motorway_link']
        
        if zoom >= 8:
            types.extend(['trunk', 'trunk_link'])
        if zoom >= 11:
            types.extend(['primary', 'primary_link'])
        
        # Street inclusion logic - CPO mode allows streets at lower zoom
        # since corridor filtering already limits the spatial extent
        if zoom >= 14:
            types.extend(['secondary', 'tertiary', 'residential', 'unclassified', 'service'])
        elif zoom >= 12 and opt_streets:
            types.extend(['secondary', 'tertiary', 'residential', 'unclassified', 'service'])
        elif cpo_active and opt_streets:
            # CPO mode: allow streets at any zoom when explicitly enabled
            types.extend(['secondary', 'tertiary', 'residential', 'unclassified', 'service'])
        
        highway_types = "('" + "', '".join(types) + "')"
        
        # Adjust limits and behavior by zoom
        render_params = self._get_render_params(zoom, opt_streets, cpo_active)
        
        # Get appropriate spatial query based on CPO state
        if cpo_active and cpo_path and len(cpo_path) >= 2:
            raw_segments = self._query_corridor_roads(conn, ctx, highway_types, cpo_path, 
                                                       cpo_buffer_deg, cpo_bbox, render_params['limit'])
        else:
            spatial_clause, spatial_params = ctx.spatial_query('lines')
            # ST_Intersection clips each road to the viewport server-side, so
            # the WKT we parse only contains visible points (not the entire
            # cross-state geometry). Returns LINESTRING / MULTILINESTRING /
            # GEOMETRYCOLLECTION EMPTY (latter filtered by parser).
            query = f'''SELECT highway, other_tags,
                    AsText(ST_Intersection(GEOMETRY, BuildMbr(?, ?, ?, ?)))
                FROM lines
                WHERE highway IN {highway_types}
                AND {spatial_clause}
                LIMIT {render_params['limit']}'''
            cur = conn.execute(query, ctx.mbr_params() + spatial_params)

            self.parent._set_progress("PARSING", 0.45)
            raw_segments = self._parse_road_segments_with_refs(cur, ctx)
        
        if not raw_segments:
            return
        
        # Merge segments at low zoom
        segments = self._merge_if_needed(raw_segments, zoom, render_params['do_merge'])
        
        # Process and simplify
        self.parent._set_progress("PROCESSING", 0.55)
        min_gap = ctx.get_min_gap()
        processed_roads = self._process_segments(segments, ctx, min_gap)
        
        # Sort by distance from center at high zoom
        if zoom >= 14 and len(processed_roads) < 5000:
            processed_roads.sort(key=lambda x: x[0])
        
        # Draw roads
        self._draw_processed_roads(temp, ctx, processed_roads, render_params)
    
    def _query_corridor_roads(self, conn, ctx, highway_types, cpo_path, buffer_deg, cpo_bbox, limit):
        """Query roads within CPO corridor using SpatiaLite Buffer()
        
        At high zoom (Z14+), removes LIMIT to ensure all corridor roads are captured.
        The corridor is narrow, so road count stays manageable.
        At low zoom, uses LIMIT since more roads are visible.
        """
        self.parent._set_progress("CPO QUERY", 0.40)
        
        coords = [f"{lon} {lat}" for lat, lon in cpo_path]
        path_wkt = f"LINESTRING({', '.join(coords)})"
        
        # Use corridor bbox for R-tree (consistent at all zoom levels)
        if cpo_bbox:
            min_lon = cpo_bbox['min_lon']
            max_lon = cpo_bbox['max_lon']
            min_lat = cpo_bbox['min_lat']
            max_lat = cpo_bbox['max_lat']
        else:
            min_lon, max_lon, min_lat, max_lat = ctx.bbox
        
        zoom = ctx.zoom
        
        # At high zoom, skip LIMIT to ensure we get all local corridor roads
        # The narrow corridor buffer keeps total road count reasonable
        use_limit = zoom < 14
        limit_clause = f"LIMIT {limit}" if use_limit else ""
        
        try:
            query = f'''
                SELECT highway, other_tags, AsText(GEOMETRY) FROM lines 
                WHERE highway IN {highway_types}
                AND ROWID IN (
                    SELECT pkid FROM idx_lines_GEOMETRY
                    WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?
                )
                AND ST_Intersects(
                    GEOMETRY,
                    Buffer(GeomFromText(?), ?)
                )
                {limit_clause}
            '''
            
            params = (min_lon, max_lon, min_lat, max_lat, path_wkt, buffer_deg)
            cur = conn.execute(query, params)
            
            self.parent._set_progress("PARSING", 0.45)
            raw_segments = self._parse_road_segments_with_refs(cur, ctx)
            
            return raw_segments
            
        except Exception as e:
            print(f"CPO corridor query error: {e}")
            
            # Fallback to standard viewport query (server-side clipped)
            min_lon, max_lon, min_lat, max_lat = ctx.bbox
            query = f'''SELECT highway, other_tags,
                    AsText(ST_Intersection(GEOMETRY, BuildMbr(?, ?, ?, ?)))
                FROM lines
                WHERE highway IN {highway_types}
                AND ROWID IN (
                    SELECT pkid FROM idx_lines_GEOMETRY
                    WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?
                )
                LIMIT {limit}'''

            cur = conn.execute(query, (min_lon, min_lat, max_lon, max_lat,
                                        min_lon, max_lon, min_lat, max_lat))
            
            self.parent._set_progress("PARSING", 0.45)
            return self._parse_road_segments_with_refs(cur, ctx)
    
    def _get_render_params(self, zoom, opt_streets, cpo_active=False):
        """Get rendering parameters based on zoom level
        
        draw_delay: seconds to pause after each surface update for pen plotter effect
                    Pi 5 is fast enough that without delay, drawing is instant at high zoom
        """
        if cpo_active:
            # CPO mode: only merge at low zoom (overview), not at high zoom (endpoint views)
            if zoom >= 14:
                return {
                    'limit': 10000, 
                    'do_merge': False,  # Don't merge at high zoom - causes fragmentation
                    'do_flash': True, 
                    'update_interval': 3,
                    'draw_delay': 0.006
                }
            else:
                return {
                    'limit': 10000, 
                    'do_merge': True,  # Merge at low zoom for clean overview
                    'do_flash': True, 
                    'update_interval': 5,
                    'draw_delay': 0.008
                }
        
        # Pi 5 renders too fast - add delays at high zoom for visible pen plotter effect
        if zoom >= 17:
            # Z17-18: Lots of residential streets
            return {
                'limit': 8000, 
                'do_merge': False, 
                'do_flash': True, 
                'update_interval': 1,
                'draw_delay': 0.012
            }
        elif zoom >= 16:
            # Z16: Service roads visible
            return {
                'limit': 8000, 
                'do_merge': False, 
                'do_flash': True, 
                'update_interval': 1,
                'draw_delay': 0.010
            }
        elif zoom >= 15:
            # Z15: Residential detail
            return {
                'limit': 8000, 
                'do_merge': False, 
                'do_flash': True, 
                'update_interval': 1,
                'draw_delay': 0.008
            }
        elif zoom >= 14:
            # Z14: Transition zoom
            return {
                'limit': 8000, 
                'do_merge': False, 
                'do_flash': True, 
                'update_interval': 3,
                'draw_delay': 0.006
            }
        elif zoom >= 12:
            # Z12-13: Merged segments
            return {
                'limit': 8000, 
                'do_merge': True, 
                'do_flash': True, 
                'update_interval': 20,
                'draw_delay': 0
            }
        elif zoom >= 8:
            # Z8-11: Highway overview
            return {
                'limit': 8000, 
                'do_merge': True, 
                'do_flash': False, 
                'update_interval': 50,
                'draw_delay': 0
            }
        else:
            # Z4-7: Continental view
            return {
                'limit': 8000, 
                'do_merge': True, 
                'do_flash': False, 
                'update_interval': 100,
                'draw_delay': 0
            }
    
    def _extract_route_ref(self, other_tags):
        """Extract route reference from OSM tags"""
        if not other_tags:
            return None
        match = re.search(r'"ref"=>"([^"]+)"', other_tags)
        return match.group(1) if match else None
    
    def _parse_road_segments_with_refs(self, cursor, ctx):
        """Parse road segments from cursor. Handles LINESTRING and
        MULTILINESTRING (the latter occurs when ST_Intersection splits a
        road that exits and re-enters the viewport)."""
        raw_segments = []

        for row in cursor.fetchall():
            if ctx.is_stopped():
                return []

            road_type = row[0]
            other_tags = row[1]
            wkt = row[2]

            if not wkt or 'LINESTRING' not in wkt:
                # Skips empty geometry collections from server-side clip too
                continue

            try:
                if wkt.startswith('MULTILINESTRING'):
                    # MULTILINESTRING((x y, x y), (x y, x y), ...)
                    inner = wkt[len('MULTILINESTRING')+1:-1]  # strip outer parens
                    parts_iter = self._split_multilinestring_parts(inner)
                else:
                    # LINESTRING(x y, x y, ...)
                    parts_iter = [wkt.split('(', 1)[1].rsplit(')', 1)[0]]

                for coords_str in parts_iter:
                    coords = []
                    for point in coords_str.split(','):
                        parts = point.strip().split(' ')
                        lon, lat = float(parts[0]), float(parts[1])
                        coords.append((lat, lon))

                    if len(coords) >= 2:
                        raw_segments.append((road_type, coords))

                        # Track route refs for label placement
                        if road_type in ('motorway', 'trunk', 'primary'):
                            ref = self._extract_route_ref(other_tags)
                            if ref:
                                if ref not in self.parent.rendered_freeways:
                                    self.parent.rendered_freeways[ref] = []
                                self.parent.rendered_freeways[ref].extend(coords)
            except Exception:
                continue

        return raw_segments

    @staticmethod
    def _split_multilinestring_parts(inner):
        """Split MULTILINESTRING inner content into per-line coord strings.
        Input: '(x y, x y), (x y, x y, x y)'
        Output: ['x y, x y', 'x y, x y, x y']"""
        parts = []
        depth = 0
        start = None
        for i, ch in enumerate(inner):
            if ch == '(':
                if depth == 0:
                    start = i + 1
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0 and start is not None:
                    parts.append(inner[start:i])
                    start = None
        return parts
    
    def _merge_if_needed(self, raw_segments, zoom, do_merge):
        """Merge segments if needed for cleaner rendering"""
        if do_merge and zoom <= 14:
            self.parent._set_progress("MERGING", 0.50)
            if zoom <= 10:
                tolerance = 0.001
            else:
                tolerance = 0.0002
            return merge_road_segments(raw_segments, tolerance_deg=tolerance)
        return raw_segments
    
    def _process_segments(self, segments, ctx, min_gap):
        """Process segments: clip to bbox, simplify, calculate distance from center"""
        processed_roads = []
        
        for road_type, coords in segments:
            if ctx.is_stopped():
                return []
            
            coords = projection.clip_line_to_bbox(coords, ctx.bbox_dict)
            if len(coords) < 2:
                continue
            
            coords = projection.simplify_coords(coords, ctx.zoom, min_pixel_gap=min_gap)
            if len(coords) < 2:
                continue
            
            if ctx.zoom >= 14:
                mid = coords[len(coords) // 2]
                px, py = ctx.lat_lon_to_pixel(mid[0], mid[1])
                dist = ((px - self.screen_cx) ** 2 + (py - self.screen_cy) ** 2) ** 0.5
            else:
                dist = 0
            
            processed_roads.append((dist, road_type, coords))
        
        return processed_roads
    
    def _draw_processed_roads(self, temp, ctx, processed_roads, params):
        """Draw processed roads to surface with pen plotter effect"""
        self.parent._set_progress("DRAWING", 0.60)
        total_roads = len(processed_roads)
        zoom = ctx.zoom
        radius_sq = 204 * 204
        
        # Get delay from params (defaults to 0 if not present)
        draw_delay = params.get('draw_delay', 0)
        
        for i, (dist, road_type, coords) in enumerate(processed_roads):
            if ctx.is_stopped():
                return
            
            style = config.ROAD_STYLES.get(road_type, (config.COLOR_DIM, 1, 10))
            color, base_width, _ = style
            
            width = self._get_road_width(zoom, road_type, base_width)
            
            points = ctx.project(coords)

            # Skip roads entirely outside visible radius at low zoom
            if zoom <= 10 and len(points) > 0:
                has_visible_point = False
                for px, py in points:
                    dx, dy = px - self.screen_cx, py - self.screen_cy
                    if dx * dx + dy * dy <= radius_sq:
                        has_visible_point = True
                        break
                if not has_visible_point:
                    continue
            
            if len(points) >= 2:
                pygame.draw.lines(temp, color, False, points, width)
                
                # Add to flash list for glow effect
                if params['do_flash']:
                    with self.parent.flash_lock:
                        self.parent.flash_roads.append((points, color, width, time.time()))
            
            # Progressive update
            if (i + 1) % params['update_interval'] == 0:
                progress = 0.60 + (0.25 * (i + 1) / total_roads)
                self.parent._set_progress("ROADS", min(0.85, progress))
                ctx.update_surface(temp)
                
                # Add delay for visible pen plotter effect
                if draw_delay > 0:
                    time.sleep(draw_delay)
        
        ctx.update_surface(temp)
    
    def _get_road_width(self, zoom, road_type, base_width):
        """Calculate road width based on zoom and type"""
        if zoom >= 16:
            multiplier = 2.0
        elif zoom >= 14:
            multiplier = 1.5
        elif zoom >= 12:
            multiplier = 1.2
        else:
            multiplier = 1.0
        
        # Major roads get extra width at high zoom
        if zoom >= 14 and road_type in ('motorway', 'trunk'):
            multiplier *= 1.3
        
        return max(1, int(base_width * multiplier))
