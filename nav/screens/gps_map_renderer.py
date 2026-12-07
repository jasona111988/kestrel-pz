"""
GPS Map Renderer - Core Orchestrator
Coordinates background rendering of map features.

Pi Zero 2W version: reads the compact map database through mapdata.py
(no SpatiaLite, no text geometry) and draws with map_draw.py. Only the
screen's own box is ever queried.
"""
import math
import pygame
import threading
import time
import os
from .. import config

# Import render submodules
from .gps_map_render_labels import LabelRenderer
from .map_draw import MapDrawer
from .. import mapdata


class GPSMapRenderer:
    """Renders map features from the compact map database"""
    
    def __init__(self, width, height, roads_db_path, tiger_db_path=None):
        self.width = width
        self.height = height
        self.roads_db_path = roads_db_path
        self.tiger_db_path = tiger_db_path
        
        self.screen_cx = width // 2
        self.screen_cy = height // 2

        # Map data (read-only, opened lazily on the render thread)
        self.map_data = mapdata.MapData(roads_db_path)
        self.notice = None            # short message for the map screen
        self.street_label_candidates = []
        
        # Surface management
        self.map_surface = None
        self.render_thread = None
        self.render_lock = threading.Lock()
        self.render_stop = threading.Event()
        self.render_complete = False
        self.render_version = 0  # Incremented each render to detect stale results
        
        # Progress tracking
        self.render_progress = 0.0
        self.render_phase = ""
        
        # Flash effects (owned by road renderer, accessed here)
        self.flash_roads = []
        self.flash_lock = threading.Lock()
        
        # Rendered freeways tracking for CPO label placement
        self.rendered_freeways = {}
        
        # Lazy-loaded fonts
        self._label_font = None
        self._city_font = None
        self._city_font_large = None
        
        # Sub-renderers (created on first use with db connection)
        self._road_renderer = None
        self._feature_renderer = None
        self._label_renderer = None

        # Label render cache: (text, id(font), color) -> Surface.
        # Cleared by clear_label_cache() when fonts/palette change. Bounded
        # to avoid unbounded growth across long sessions.
        self._label_cache = {}
        self._label_cache_max = 256
    
    # =========================================================================
    # FONT PROPERTIES
    # =========================================================================
    
    @property
    def label_font(self):
        if self._label_font is None:
            self._label_font = pygame.font.Font(None, 16)
        return self._label_font
    
    @property
    def city_font(self):
        if self._city_font is None:
            self._city_font = pygame.font.Font(None, 18)
        return self._city_font
    
    @property
    def city_font_large(self):
        if self._city_font_large is None:
            self._city_font_large = pygame.font.Font(None, 24)
        return self._city_font_large
    
    # =========================================================================
    # COORDINATE HELPERS
    # =========================================================================
    
    def lat_lon_to_pixel(self, lat, lon, center_lat, center_lon, zoom):
        """lat/lon -> screen pixel. East-west is scaled by cos(latitude)
        so the map has true shapes (same maths as mapdata.View)."""
        ky = (2 ** zoom * 256) / 360.0
        kx = ky * math.cos(math.radians(center_lat))
        x = int(self.width / 2 + (lon - center_lon) * kx)
        y = int(self.height / 2 - (lat - center_lat) * ky)
        return x, y

    def pixel_to_lat_lon(self, x, y, center_lat, center_lon, zoom):
        ky = (2 ** zoom * 256) / 360.0
        kx = ky * math.cos(math.radians(center_lat))
        lon = center_lon + (x - self.width / 2) / kx
        lat = center_lat - (y - self.height / 2) / ky
        return lat, lon

    def make_projector(self, center_lat, center_lon, zoom):
        """Batch projector for (lat, lon) lists (labels, markers)."""
        ky = (2 ** zoom * 256) / 360.0
        kx = ky * math.cos(math.radians(center_lat))
        cx = self.width / 2
        cy = self.height / 2

        def project(coords):
            return [(int(cx + (lon - center_lon) * kx),
                     int(cy - (lat - center_lat) * ky))
                    for lat, lon in coords]
        return project

    def render_label(self, text, font, color):
        """Cached font.render() — returns the same Surface for repeat
        (text, font, color) keys. Bounded LRU-ish: oldest entry evicted
        when the cache exceeds _label_cache_max."""
        if not text:
            return font.render("", True, color)
        # Color may be a 3- or 4-tuple; normalize for hashing.
        key = (text, id(font), tuple(color))
        cached = self._label_cache.get(key)
        if cached is not None:
            return cached
        surf = font.render(text, True, color)
        if len(self._label_cache) >= self._label_cache_max:
            # Drop oldest entry (Python dicts preserve insertion order)
            self._label_cache.pop(next(iter(self._label_cache)))
        self._label_cache[key] = surf
        return surf

    def clear_label_cache(self):
        """Drop all cached label surfaces (call after palette change)."""
        self._label_cache.clear()
    
    def _get_bbox(self, center_lat, center_lon, zoom):
        """Calculate bounding box for viewport"""
        deg_per_pixel = 360 / (2 ** zoom * 256)
        half_width_deg = (self.width / 2) * deg_per_pixel / max(0.2, math.cos(math.radians(center_lat)))
        half_height_deg = (self.height / 2) * deg_per_pixel
        return (
            center_lon - half_width_deg,  # min_lon
            center_lon + half_width_deg,  # max_lon
            center_lat - half_height_deg, # min_lat
            center_lat + half_height_deg  # max_lat
        )
    
    def _get_bbox_dict(self, bbox):
        """Convert bbox tuple to dict format"""
        return {
            'min_lon': bbox[0], 'max_lon': bbox[1],
            'min_lat': bbox[2], 'max_lat': bbox[3]
        }
    
    def _get_min_gap(self, zoom):
        """Get minimum pixel gap for coordinate simplification"""
        if zoom <= 10:
            return 1
        elif zoom <= 13:
            return 2
        elif zoom <= 16:
            return 3
        return 4
    
    def _spatial_query(self, table, bbox):
        """Build spatial query clause using R-tree index"""
        min_lon, max_lon, min_lat, max_lat = bbox
        subquery = f"""ROWID IN (
            SELECT pkid FROM idx_{table}_GEOMETRY
            WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?
        )"""
        params = (min_lon, max_lon, min_lat, max_lat)
        return subquery, params
    
    def _set_progress(self, phase, progress):
        """Update render progress"""
        self.render_phase = phase
        self.render_progress = progress
    
    # =========================================================================
    # RENDER TRIGGERS
    # =========================================================================
    
    def trigger_render(self, center_lat, center_lon, zoom, options):
        """Full re-render from scratch"""
        self.render_stop.set()
        if self.render_thread and self.render_thread.is_alive():
            self.render_thread.join(timeout=0.5)
        
        with self.flash_lock:
            self.flash_roads = []
        
        # Clear rendered freeways for fresh render
        self.rendered_freeways = {}
        
        # Start with blank surface
        blank = pygame.Surface((self.width, self.height))
        blank.fill(config.COLOR_BG)
        with self.render_lock:
            self.map_surface = blank
        
        # Increment version to invalidate any stale renders
        self.render_version += 1
        current_version = self.render_version
        
        self.render_complete = False
        self.render_stop.clear()
        self.render_thread = threading.Thread(
            target=self._render_worker,
            args=(center_lat, center_lon, zoom, options, None, current_version),
            daemon=True
        )
        self.render_thread.start()
    
    def trigger_overlay(self, center_lat, center_lon, zoom, options, additions):
        """Overlay specific features on existing surface"""
        self.render_stop.set()
        if self.render_thread and self.render_thread.is_alive():
            self.render_thread.join(timeout=0.5)
        
        with self.flash_lock:
            self.flash_roads = []
        
        # Increment version to invalidate any stale renders
        self.render_version += 1
        current_version = self.render_version
        
        self.render_complete = False
        self.render_stop.clear()
        self.render_thread = threading.Thread(
            target=self._render_worker,
            args=(center_lat, center_lon, zoom, options, additions, current_version),
            daemon=True
        )
        self.render_thread.start()
    
    def get_surface(self):
        """Get current rendered surface (thread-safe)"""
        with self.render_lock:
            return self.map_surface
    
    def is_complete(self):
        """Check if render is complete"""
        return self.render_complete
    
    # =========================================================================
    # RENDER WORKER
    # =========================================================================
    
    def _render_worker(self, center_lat, center_lon, zoom, options, overlay_only, version):
        """Background render thread - orchestrates all rendering"""
        if self.render_stop.is_set():
            return
        
        self._set_progress("INIT", 0.0)
        
        # Start with existing or blank surface
        if overlay_only and self.map_surface:
            with self.render_lock:
                temp = self.map_surface.copy()
        else:
            temp = pygame.Surface((self.width, self.height))
            temp.fill(config.COLOR_BG)
        
        try:
            self.notice = None
            bbox = self._get_bbox(center_lat, center_lon, zoom)
            bbox_dict = self._get_bbox_dict(bbox)
            render_ctx = RenderContext(self, center_lat, center_lon, zoom, bbox, bbox_dict, version)
            view = mapdata.View(center_lat, center_lon, zoom, self.width, self.height)
            drawer = MapDrawer(self)
            label_renderer = LabelRenderer(self)
            if overlay_only:
                self._render_overlay(temp, render_ctx, options, overlay_only,
                                     drawer, label_renderer, view)
            else:
                self._render_full(temp, render_ctx, options, drawer, label_renderer, view)
        except Exception as e:
            print(f"Render error: {e}")
            import traceback
            traceback.print_exc()
        finally:
            # nothing is kept between redraws: close the file and drop
            # the per-redraw lists so memory goes back to the Pi
            self.map_data.close()
            self.street_label_candidates = []

        # Only commit final surface if this render is still current
        if version == self.render_version:
            self._set_progress("DONE", 1.0)
            with self.render_lock:
                self.map_surface = temp
            self.render_complete = True
        else:
            print(f"Discarding stale render (v{version}, current is v{self.render_version})")
    
    def _render_full(self, temp, ctx, options, drawer, label_r, view):
        """Full render of all features (only what is on screen)"""
        if not self.map_data.available:
            self.notice = "NO MAP DATABASE"
        else:
            drawer.draw(temp, ctx, options, view, self.map_data)
        if ctx.is_stopped():
            return

        # State names (Z4-5)
        if options.get('opt_states'):
            self._set_progress("STATES", 0.82)
            label_r.draw_state_names(temp, ctx)

        # Freeway labels (from the roads that were just drawn)
        if options.get('opt_fwy_labels') and self.rendered_freeways:
            self._set_progress("FWY LABELS", 0.85)
            label_r._draw_freeway_labels_from_rendered(temp, ctx, self.rendered_freeways)

        # Street labels
        if options.get('opt_street_labels'):
            self._set_progress("STREETS", 0.9)
            drawer.draw_street_labels(temp, ctx, self.map_data)

        # City names - pass options for destination city handling
        if options.get('opt_city_names') and self.tiger_db_path and os.path.exists(self.tiger_db_path):
            self._set_progress("CITIES", 0.95)
            label_r.draw_city_names(temp, ctx, self.tiger_db_path, options)

        # User position marker (static X)
        ux, uy = self.lat_lon_to_pixel(
            options.get('user_lat', ctx.center_lat),
            options.get('user_lon', ctx.center_lon),
            ctx.center_lat, ctx.center_lon, ctx.zoom
        )
        pygame.draw.line(temp, config.COLOR_DIM, (ux-6, uy-6), (ux+6, uy+6), 1)
        pygame.draw.line(temp, config.COLOR_DIM, (ux-6, uy+6), (ux+6, uy-6), 1)

    def _render_overlay(self, temp, ctx, options, additions, drawer, label_r, view):
        """Turning an option on: the new compact database is quick enough
        that a full redraw (which keeps draw order right) is used."""
        temp.fill(config.COLOR_BG)
        self._render_full(temp, ctx, options, drawer, label_r, view)

    # =========================================================================
    # FLASH EFFECTS
    # =========================================================================
    
    def draw_flash_effects(self, screen):
        """Draw flash effects for recently rendered roads"""
        current_time = time.time()
        active_flashes = []
        
        with self.flash_lock:
            for points, base_color, width, timestamp in self.flash_roads:
                age = current_time - timestamp
                if age < 0.3:
                    intensity = 1.0 - (age / 0.3)
                    flash_color = (
                        min(255, int(base_color[0] + (255 - base_color[0]) * intensity)),
                        min(255, int(base_color[1] + (255 - base_color[1]) * intensity)),
                        min(255, int(base_color[2] + (200 - base_color[2]) * intensity))
                    )
                    pygame.draw.lines(screen, flash_color, False, points, width + 1)
                    active_flashes.append((points, base_color, width, timestamp))
            self.flash_roads = active_flashes
    
    def stop(self):
        """Stop any active rendering"""
        self.render_stop.set()
        if self.render_thread and self.render_thread.is_alive():
            self.render_thread.join(timeout=0.5)


class RenderContext:
    """Holds render parameters passed to sub-renderers"""
    
    def __init__(self, renderer, center_lat, center_lon, zoom, bbox, bbox_dict, version):
        self.renderer = renderer
        self.center_lat = center_lat
        self.center_lon = center_lon
        self.zoom = zoom
        self.bbox = bbox
        self.bbox_dict = bbox_dict
        self.version = version
        # Pre-built fast batch projector for this view
        self.project = renderer.make_projector(center_lat, center_lon, zoom)

    def lat_lon_to_pixel(self, lat, lon):
        return self.renderer.lat_lon_to_pixel(lat, lon, self.center_lat, self.center_lon, self.zoom)

    
    def get_min_gap(self):
        return self.renderer._get_min_gap(self.zoom)
    
    def is_stopped(self):
        return self.renderer.render_stop.is_set()
    
    def is_stale(self):
        """Check if this render has been superseded"""
        return self.version != self.renderer.render_version
    
    def update_surface(self, temp):
        """Update surface only if this render is still current"""
        if self.version == self.renderer.render_version:
            with self.renderer.render_lock:
                self.renderer.map_surface = temp.copy()
