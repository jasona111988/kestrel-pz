"""
GPS Map Renderer - Features
Handles water (lakes, rivers, streams) and boundary rendering
"""
import pygame
from .. import config
from .. import projection


class FeatureRenderer:
    """Renders water features and boundaries"""
    
    def __init__(self, parent_renderer):
        self.parent = parent_renderer
        self.width = parent_renderer.width
        self.height = parent_renderer.height
    
    # =========================================================================
    # STATE BORDERS
    # =========================================================================
    
    def draw_state_borders(self, conn, temp, ctx):
        """Draw state/admin boundaries"""
        spatial_clause, spatial_params = ctx.spatial_query('boundaries')
        min_gap = ctx.get_min_gap()
        limit = 200 if ctx.zoom <= 8 else 500

        try:
            # ST_Boundary converts polygon to its outline (LINESTRING /
            # MULTILINESTRING); ST_Intersection clips it to the viewport.
            query = f'''SELECT AsText(ST_Intersection(ST_Boundary(GEOMETRY),
                                                     BuildMbr(?, ?, ?, ?)))
                FROM boundaries
                WHERE admin_level = '4'
                AND {spatial_clause}
                LIMIT {limit}'''

            cur = conn.execute(query, ctx.mbr_params() + spatial_params)
            count = 0

            for (wkt,) in cur.fetchall():
                if ctx.is_stopped():
                    break
                if not wkt or 'LINESTRING' not in wkt:
                    # Skips empty geometry collections from clipping
                    continue

                for coords in self._parse_linestring_geom(wkt):
                    if len(coords) < 2:
                        continue
                    coords = projection.simplify_coords(coords, ctx.zoom, min_pixel_gap=min_gap)
                    if len(coords) < 2:
                        continue

                    points = ctx.project(coords)
                    if len(points) > 1:
                        pygame.draw.lines(temp, config.COLOR_BOUNDARY, False, points, 2)
                        count += 1

                # Periodic update
                update_every = 10 if ctx.zoom >= 10 else 50
                if count % update_every == 0:
                    ctx.update_surface(temp)

            ctx.update_surface(temp)

        except Exception as e:
            print(f"State border error: {e}")
    
    # =========================================================================
    # WATER LINES (Rivers, Streams)
    # =========================================================================
    
    def draw_water_lines(self, conn, temp, ctx, options):
        """Draw rivers and streams"""
        spatial_clause, spatial_params = ctx.spatial_query('lines')
        
        types = []
        if options.get('opt_rivers'):
            types.extend(['river', 'canal'])
        if options.get('opt_streams'):
            types.append('stream')
        
        if not types:
            return
        
        waterway_types = "('" + "', '".join(types) + "')"
        min_gap = ctx.get_min_gap()
        
        try:
            query = f'''SELECT waterway,
                    AsText(ST_Intersection(GEOMETRY, BuildMbr(?, ?, ?, ?)))
                FROM lines
                WHERE waterway IN {waterway_types}
                AND {spatial_clause}
                LIMIT 2000'''

            cur = conn.execute(query, ctx.mbr_params() + spatial_params)
            count = 0

            for water_type, wkt in cur.fetchall():
                if ctx.is_stopped():
                    break
                if not wkt or 'LINESTRING' not in wkt:
                    continue

                try:
                    for coords in self._parse_linestring_geom(wkt):
                        if len(coords) < 2:
                            continue
                        coords = projection.simplify_coords(coords, ctx.zoom, min_pixel_gap=min_gap)
                        if len(coords) < 2:
                            continue

                        points = ctx.project(coords)
                        if len(points) > 1:
                            width = 2 if water_type == 'river' else 1
                            pygame.draw.lines(temp, config.COLOR_WATER, False, points, width)
                            count += 1

                            if count % 20 == 0:
                                ctx.update_surface(temp)
                except:
                    pass

            ctx.update_surface(temp)

        except Exception as e:
            print(f"Water line error: {e}")
    
    # =========================================================================
    # WATER POLYGONS (Lakes)
    # =========================================================================
    
    def draw_water_polygons(self, conn, temp, ctx):
        """Draw lakes and water bodies"""
        spatial_clause, spatial_params = ctx.spatial_query('multipolygons')
        min_gap = ctx.get_min_gap()
        
        try:
            # Check if table exists
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='multipolygons'"
            )
            if not cursor.fetchone():
                return
            
            limit = 500 if ctx.zoom >= 14 else 300 if ctx.zoom >= 10 else 100

            query = f'''SELECT AsText(ST_Intersection(GEOMETRY, BuildMbr(?, ?, ?, ?)))
                FROM multipolygons
                WHERE natural IN ('water', 'bay')
                AND {spatial_clause}
                LIMIT {limit}'''

            cur = conn.execute(query, ctx.mbr_params() + spatial_params)
            count = 0

            for (wkt,) in cur.fetchall():
                if ctx.is_stopped():
                    break
                if not wkt or 'POLYGON' not in wkt:
                    continue

                try:
                    for coords in self._parse_polygon_outer_rings(wkt):
                        coords = projection.simplify_coords(coords, ctx.zoom, min_pixel_gap=min_gap)
                        points = ctx.project(coords)

                        if len(points) > 2:
                            pygame.draw.polygon(temp, config.COLOR_WATER, points, 0)
                            pygame.draw.polygon(temp, config.COLOR_DIM, points, 1)
                            count += 1

                            if count % 10 == 0:
                                ctx.update_surface(temp)
                except:
                    pass

            ctx.update_surface(temp)
            
        except Exception as e:
            print(f"Water polygon error: {e}")
    
    # =========================================================================
    # WKT PARSING
    # =========================================================================
    
    def _parse_boundary_wkt(self, wkt):
        """Parse boundary WKT (POLYGON, MULTIPOLYGON, LINESTRING)"""
        results = []
        try:
            if 'MULTIPOLYGON' in wkt:
                content = wkt.replace('MULTIPOLYGON(((', '').replace(')))', '')
                for poly in content.split(')),(('):
                    for ring in poly.split('),('):
                        coords = self._parse_ring(ring)
                        if coords:
                            results.append(coords)
            elif 'POLYGON' in wkt:
                content = wkt.replace('POLYGON((', '').replace('))', '')
                for ring in content.split('),('):
                    coords = self._parse_ring(ring)
                    if coords:
                        results.append(coords)
            elif 'LINESTRING' in wkt:
                coords_str = wkt.split('(')[1].split(')')[0]
                coords = self._parse_ring(coords_str)
                if coords:
                    results.append(coords)
        except:
            pass
        return results
    
    def _parse_polygon_outer_rings(self, wkt):
        """Parse polygon WKT, returning only outer rings"""
        results = []
        try:
            if 'MULTIPOLYGON' in wkt:
                content = wkt.replace('MULTIPOLYGON(((', '').replace(')))', '')
                for poly in content.split(')),(('):
                    outer_ring = poly.split('),(')[0]
                    coords = self._parse_ring(outer_ring)
                    if coords and len(coords) > 2:
                        results.append(coords)
            elif 'POLYGON' in wkt:
                content = wkt.replace('POLYGON((', '').replace('))', '')
                outer_ring = content.split('),(')[0]
                coords = self._parse_ring(outer_ring)
                if coords and len(coords) > 2:
                    results.append(coords)
        except:
            pass
        return results
    
    def _parse_ring(self, ring_str):
        """Parse a coordinate ring string"""
        coords = []
        try:
            for point in ring_str.split(','):
                parts = point.strip().split(' ')
                if len(parts) >= 2:
                    coords.append((float(parts[1]), float(parts[0])))
        except:
            pass
        return coords
    
    def _parse_linestring(self, wkt):
        """Parse LINESTRING WKT"""
        try:
            coords_str = wkt.split('(')[1].split(')')[0]
            coords = []
            for point in coords_str.split(','):
                parts = point.strip().split(' ')
                coords.append((float(parts[1]), float(parts[0])))
            return coords if len(coords) >= 2 else None
        except:
            return None

    def _parse_linestring_geom(self, wkt):
        """Yield list-of-coords for each line in a LINESTRING or
        MULTILINESTRING WKT. Server-side clipping with ST_Intersection
        produces MULTILINESTRING when a feature exits and re-enters the
        viewport, so both shapes need handling."""
        try:
            if wkt.startswith('MULTILINESTRING'):
                inner = wkt[len('MULTILINESTRING')+1:-1]
                for part in self._split_paren_groups(inner):
                    coords = self._parse_ring(part)
                    if coords:
                        yield coords
            elif wkt.startswith('LINESTRING'):
                coords_str = wkt.split('(', 1)[1].rsplit(')', 1)[0]
                coords = self._parse_ring(coords_str)
                if coords:
                    yield coords
        except Exception:
            return

    @staticmethod
    def _split_paren_groups(inner):
        """Split '(a,b),(c,d,e)' into ['a,b', 'c,d,e']."""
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
