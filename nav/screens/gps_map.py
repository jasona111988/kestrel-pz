"""
GPS Map Screen
Main navigation display - coordinates rendering, overlays, markers, PAN/NAV, and CPO
Includes CRT reveal animations, in-map transitions, and curved menu system
"""
import pygame
import math
import time
import os
import random
import threading
from .. import config
from .base_screen import BaseScreen
from .gps_map_renderer import GPSMapRenderer
from .gps_map_pan_nav import PanNavController
from .gps_map_node_cycle import NodeCycleController
from .gps_map_cpo import CPOController
from .gps_map_overlays import MapOverlays
from .gps_map_markers import MarkerDrawer


class GPSMapScreen(BaseScreen):
    """Main GPS map with PAN/NAV and CPO corridor navigation"""
    
    # Reveal animation phases
    REVEAL_IDLE = 'idle'
    REVEAL_LINE = 'line'
    REVEAL_USER = 'user'
    REVEAL_DEST = 'dest'
    REVEAL_DONE = 'done'
    
    # Reduced button set for map_view_mode (launched from COMM terminal)
    MAP_VIEW_BUTTONS = ['LOCATE NODE', 'VW', 'ZM', 'OPT', 'BCK']
    
    def __init__(self, screen, map_view_mode=False):
        super().__init__(screen)
        
        # Map view mode (reduced buttons, launched from external caller)
        self.map_view_mode = map_view_mode
        
        # Map position
        self.center_lat = 33.98113
        self.center_lon = -117.38311
        self.zoom = config.DEFAULT_ZOOM
        
        # User position
        self.user_lat = 33.98113
        self.user_lon = -117.38311
        
        # Navigation state
        self.dest_lat = None
        self.dest_lon = None
        self.navigating = False
        self.nav_mode = 'auto'
        self.waypoints = []
        self.vw_cycle = 0
        
        # Destination city (looked up from coordinates)
        self.dest_city = None
        self.dest_city_state = None
        
        # Render options
        self.opt_highways = False
        self.opt_streets = False
        self.opt_city_names = False
        self.opt_street_labels = False
        self.opt_fwy_labels = False
        self.opt_lakes = False
        self.opt_rivers = False
        self.opt_streams = False
        self.opt_states = False
        self.opt_mesh_nodes = False  # Meshtastic LoRa node overlay
        
        # Track user overrides
        self.user_override = {
            'opt_city_names': False,
            'opt_states': False,
        }
        
        # Pending options
        self.pending_opts = {}
        
        # Options menu state
        self.options_active = False
        self.options_selection = 0
        self.options_items = [
            ('HIGHWAYS (Z4-8)', 'opt_highways'),
            ('STREETS (Z12-13)', 'opt_streets'),
            ('CITY NAMES', 'opt_city_names'),
            ('STATE NAMES', 'opt_states'),
            ('STREET LABELS', 'opt_street_labels'),
            ('FWY LABELS', 'opt_fwy_labels'),
            ('LAKES', 'opt_lakes'),
            ('RIVERS', 'opt_rivers'),
            ('STREAMS', 'opt_streams'),
        ]
        self.options_on_reset = False
        self.options_on_ok = False
        
        # Animation timers
        self.dot_flash_time = 0
        self.line_anim_time = 0
        self.loading_anim_time = 0
        
        # Button state - reduced set in map_view_mode
        if self.map_view_mode:
            self.buttons = self.MAP_VIEW_BUTTONS
        else:
            self.buttons = config.MAP_BUTTONS
        self.selected_button = 0
        self.active_button = None
        # Knob zooms by default; a click opens the button menu, Back returns
        # to zooming (Jase, 2026-12-07)
        self._zoom_mode_default()
        
        # Zoom debounce
        self.zoom_changed_time = 0
        self.zoom_pending = False
        self.zoom_debounce_delay = 0.3
        self.last_auto_zoom = None
        self.custom_vw_zoom = False
        self.vw_endpoint_view = False
        self.vw_star_zoom = None  # Stored Z* value for zoom hierarchy
        
        # =====================================================================
        # REVEAL ANIMATION STATE (markers/nav line after render)
        # =====================================================================
        self.reveal_phase = self.REVEAL_IDLE
        self.reveal_start_time = 0
        self.last_render_complete = False
        
        # =====================================================================
        # IN-MAP CRT TRANSITION STATE (VW, zoom, tile changes)
        # =====================================================================
        self.map_transition_active = False
        self.map_transition_start = 0
        self.map_transition_pre_surface = None
        self.map_transition_callback = None
        self.pending_vw_cycle = None
        self.pending_cpo_action = None
        self.pending_recenter = False
        self.transition_effect_enabled = True
        
        # =====================================================================
        # CURVED MENU STATE
        # =====================================================================
        self.menu_hidden = False
        self.menu_plotter_active = True
        self.menu_plotter_progress = 0.0
        self.menu_plotter_start_time = time.time()
        self.menu_last_drawn_progress = 0.0
        self.menu_flash_lines = []
        self.menu_pulse_time = 0
        
        # Database paths — config.ROADS_DB / TIGER_DB are absolute and
        # resolved against sat_nav/, so they survive parent-directory renames
        # and any CWD the launcher is started from.
        self.roads_db_path = config.ROADS_DB
        self.tiger_db_path = config.TIGER_DB
        
        # Units (from settings)
        self.units = 'miles'
        self.auto_recenter = 0
        self.last_pan_time = time.time()
        
        # City lookup
        self.current_city = None
        self.last_city_lookup_time = 0
        self.last_city_lookup_pos = (0, 0)
        # City lookup runs on a background thread so the synchronous SQLite
        # query never blocks the main render loop. A boolean guard ensures
        # only one lookup is in flight at a time.
        self._city_lookup_in_flight = False
        
        # Initialize sub-components
        self.renderer = GPSMapRenderer(self.width, self.height, self.roads_db_path, self.tiger_db_path)
        self.pan_nav = PanNavController(self)
        self.node_cycle = NodeCycleController(self)
        self.cpo = CPOController(self)
        self.overlays = MapOverlays(self)
        self.markers = MarkerDrawer(self)
        
        # Shared data reference
        self.shared_data = None
        
        # Render control
        self.needs_render = True
    
    def set_shared_data(self, data):
        """Receive shared data from state manager"""
        self.shared_data = data
        
        if data:
            if data.get('dest_lat') and data.get('dest_lon'):
                self.dest_lat = data['dest_lat']
                self.dest_lon = data['dest_lon']
                self.navigating = True
                
                # Use city from address entry if provided, otherwise lookup
                if data.get('dest_city'):
                    self.dest_city = data['dest_city']
                    self.dest_city_state = data.get('dest_city_state')
                else:
                    self._lookup_destination_city()
            
            # where we are: radio GPS or HOME (nav/position.py via state_manager)
            if data.get('user_lat') is not None and data.get('user_lon') is not None:
                self.user_lat, self.user_lon = data['user_lat'], data['user_lon']
                if not self.navigating:
                    self.center_lat, self.center_lon = self.user_lat, self.user_lon
            
            settings = data.get('settings', {})
            self.units = settings.get('units', 'miles')
            self.auto_recenter = settings.get('auto_recenter', 0)
            
            self.plotter_animation = str(settings.get('plotter_animation', 'on')).lower() != 'off'
            transition_setting = settings.get('transition_effect', 'on')
            self.transition_effect_enabled = transition_setting != 'off'
            
            if settings.get('user_location') == 'override':
                if settings.get('override_lat') and settings.get('override_lon'):
                    self.user_lat = settings['override_lat']
                    self.user_lon = settings['override_lon']
                    self.center_lat = self.user_lat
                    self.center_lon = self.user_lon
            
            # Add MESH NODES option if launcher shared_state is available
            # This means we're running inside the launcher with Meshtastic support
            launcher_state = data.get('launcher_shared_state')
            if launcher_state is not None:
                # Check if mesh nodes option already added (screen reuse)
                has_mesh_opt = any(attr == 'opt_mesh_nodes' for _, attr in self.options_items)
                if not has_mesh_opt:
                    self.options_items.append(('MESH NODES', 'opt_mesh_nodes'))
                    self.opt_mesh_nodes = True      # mesh friends shown by default
                # NODE button: step through mesh friends -> GO TO (2026-12-07)
                if not self.map_view_mode and 'NODE' not in self.buttons:
                    self.buttons = list(self.buttons)
                    self.buttons.insert(self.buttons.index('BCK'), 'NODE')
                    self._zoom_mode_default()
                    self.overlays._calculate_button_positions()   # new button layout
                    self.overlays._build_pen_path()
    
    def _lookup_destination_city(self):
        """Look up city name for destination coordinates using city_centers table"""
        if not self.dest_lat or not self.dest_lon:
            return
        
        try:
            import sqlite3
            if self.tiger_db_path and os.path.exists(self.tiger_db_path):
                conn = sqlite3.connect(self.tiger_db_path)
                radius = 0.1
                query = '''SELECT city, state, lat, lon,
                    ((lat - ?) * (lat - ?) + (lon - ?) * (lon - ?)) as dist_sq
                    FROM city_centers
                    WHERE lat >= ? AND lat <= ? AND lon >= ? AND lon <= ?
                    ORDER BY dist_sq ASC
                    LIMIT 1'''
                cursor = conn.execute(query, (
                    self.dest_lat, self.dest_lat, self.dest_lon, self.dest_lon,
                    self.dest_lat - radius, self.dest_lat + radius,
                    self.dest_lon - radius, self.dest_lon + radius
                ))
                row = cursor.fetchone()
                if row:
                    self.dest_city = row[0].upper()
                    self.dest_city_state = row[1].upper()
                else:
                    self.dest_city = None
                    self.dest_city_state = None
                conn.close()
        except Exception as e:
            print(f"Destination city lookup error: {e}")
            self.dest_city = None
            self.dest_city_state = None
    
    def get_render_options(self):
        """Get current render options dict"""
        options = {
            'opt_highways': self.opt_highways,
            'opt_streets': self.opt_streets,
            'opt_city_names': self.opt_city_names,
            'opt_street_labels': self.opt_street_labels,
            'opt_fwy_labels': self.opt_fwy_labels,
            'opt_lakes': self.opt_lakes,
            'opt_rivers': self.opt_rivers,
            'opt_streams': self.opt_streams,
            'opt_states': self.opt_states,
            'navigating': self.navigating,
            'plotter': getattr(self, 'plotter_animation', True),
        }
        
        if self.cpo.is_active():
            options['cpo_active'] = True
            options['cpo_path'] = self.cpo.path
            options['cpo_width'] = self.cpo.width
            options['cpo_buffer_degrees'] = self.cpo.get_buffer_degrees()
            options['cpo_bbox'] = self.cpo.get_corridor_bbox()
        
        if self.navigating and self.dest_city:
            options['dest_city'] = self.dest_city
            options['dest_city_state'] = self.dest_city_state
            options['dest_lat'] = self.dest_lat
            options['dest_lon'] = self.dest_lon
        
        return options
    
    def lat_lon_to_pixel(self, lat, lon):
        """Convert lat/lon to screen pixel coordinates"""
        return self.renderer.lat_lon_to_pixel(lat, lon, self.center_lat, self.center_lon, self.zoom)
    
    def pixel_to_lat_lon(self, x, y):
        """Convert screen pixel coordinates to lat/lon"""
        return self.renderer.pixel_to_lat_lon(x, y, self.center_lat, self.center_lon, self.zoom)
    
    # =========================================================================
    # INPUT HANDLING
    # =========================================================================
    
    def handle_rotary(self, direction):
        """Handle rotary encoder rotation"""
        if self.map_transition_active:
            return
        
        if self.menu_hidden:
            return
        
        if self.options_active:
            self._handle_options_rotary(direction)
            return
        
        if self.cpo.is_in_setup():
            if self.cpo.handle_rotary(direction):
                return
        
        if self.node_cycle.is_active():
            self.node_cycle.handle_rotary(direction)
            return
        
        if self.pan_nav.is_active():
            self.pan_nav.handle_rotary(direction)
            return
        
        if self.active_button == 'ZM':
            self._do_zoom(direction)
            return
        
        self.selected_button = (self.selected_button + direction) % len(self.buttons)
    
    def handle_rotary_press(self):
        """Handle rotary encoder button press"""
        if self.map_transition_active:
            return
        
        if self.menu_hidden:
            self.menu_hidden = False
            self.replay_menu_plotter()
            return
        
        if self.options_active:
            self._handle_options_press()
            return
        
        if self.cpo.is_in_setup():
            was_active = self.cpo.is_active()
            if self.cpo.handle_press():
                if not was_active and self.cpo.is_active():
                    if self.transition_effect_enabled and not self.map_transition_active:
                        self.map_transition_pre_surface = self.screen.copy()
                        self.map_transition_active = True
                        self.map_transition_start = time.time()
                        self.pending_cpo_action = 'activate'
                        self.map_transition_callback = None
                    else:
                        # No transition - apply Z* view immediately
                        if self.navigating:
                            self._apply_vw_view(0)
                        self.needs_render = True
                return
        
        if self.node_cycle.is_active():
            self.node_cycle.handle_press()
            return
        
        if self.pan_nav.is_active():
            self.pan_nav.handle_press()
            return
        
        btn = self.buttons[self.selected_button]
        
        if btn == 'ZM':
            self.active_button = 'ZM' if self.active_button != 'ZM' else None
        
        elif btn == 'PAN/NAV':
            if not self.navigating:
                self.pan_nav.start()
        
        elif btn in ('LOCATE NODE', 'NODE'):
            self.node_cycle.toggle()
        
        elif btn == 'VW':
            if self.node_cycle.is_locked():
                self.node_cycle.execute_vw()
            else:
                self._execute_vw()
        
        elif btn == 'CPO':
            if self.cpo.is_active():
                if self.transition_effect_enabled and not self.map_transition_active:
                    self.map_transition_pre_surface = self.screen.copy()
                    self.map_transition_active = True
                    self.map_transition_start = time.time()
                    self.pending_cpo_action = 'deactivate'
                    self.map_transition_callback = None
                else:
                    self.cpo.cancel()
                    self.vw_star_zoom = None
                    self.needs_render = True
            else:
                self.cpo.start()
                if self.cpo.is_active() and self.transition_effect_enabled and not self.map_transition_active:
                    self.map_transition_pre_surface = self.screen.copy()
                    self.map_transition_active = True
                    self.map_transition_start = time.time()
                    self.pending_cpo_action = 'activate'
                    self.map_transition_callback = None
        
        elif btn == 'OPT':
            self.options_active = True
            self.options_selection = 0
            self.options_on_reset = False
            self.options_on_ok = False
            self.pending_opts = {attr: getattr(self, attr) for _, attr in self.options_items}
        
        elif btn == 'CXL':
            if self.cpo.is_active():
                self.cpo.cancel()
                self.vw_star_zoom = None
                self.needs_render = True
            else:
                self._cancel_navigation()
        
        elif btn == 'BCK':
            self.next_state = config.STATE_MAIN_MENU
        
        elif btn == 'MNU':
            self.menu_hidden = True
    
    def handle_back(self):
        """Handle dedicated back button"""
        if self.map_transition_active:
            return True
        
        if self.menu_hidden:
            self.menu_hidden = False
            self.replay_menu_plotter()
            return True
        
        if self.options_active:
            self.options_active = False
            self.pending_opts = {}
            return True
        
        if self.cpo.handle_back():
            return True
        
        if self.node_cycle.handle_back():
            return True
        
        if self.pan_nav.handle_back():
            return True
        
        if self.active_button and self.active_button != 'ZM':
            self.active_button = None
            return True
        
        if self.active_button is None and 'ZM' in self.buttons:
            self._zoom_mode_default()      # button menu -> back to zooming
            return True
        
        self.next_state = config.STATE_MAIN_MENU
        return True
    
    def handle_back_button(self):
        """nav state_manager calls this on Back (knob hold): step back inside
        the map first instead of leaving it straight away."""
        return self.handle_back()
    
    def _zoom_mode_default(self):
        if 'ZM' in self.buttons:
            self.selected_button = self.buttons.index('ZM')
            self.active_button = 'ZM'
    
    def handle_hold(self):
        """Handle hold action (spacebar) - opens popup in PAN/NAV mode"""
        if self.map_transition_active:
            return
        
        if self.menu_hidden:
            return
        
        if self.pan_nav.is_active() and self.pan_nav.state in (
            self.pan_nav.STATE_ANGLE, self.pan_nav.STATE_DISTANCE
        ):
            self.pan_nav.open_popup()
    
    def _handle_options_rotary(self, direction):
        """Handle rotary in options menu"""
        total_items = len(self.options_items)
        
        if self.options_on_ok:
            if direction < 0:
                self.options_on_ok = False
                self.options_on_reset = True
        elif self.options_on_reset:
            if direction > 0:
                self.options_on_reset = False
                self.options_on_ok = True
            else:
                self.options_on_reset = False
                self.options_selection = total_items - 1
        else:
            new_sel = self.options_selection + direction
            if new_sel < 0:
                self.options_on_reset = True
                self.options_selection = 0
            elif new_sel >= total_items:
                self.options_on_reset = True
            else:
                self.options_selection = new_sel
    
    def _handle_options_press(self):
        """Handle press in options menu"""
        if self.options_on_ok:
            self._apply_pending_options()
            self.options_active = False
        elif self.options_on_reset:
            for key in self.pending_opts:
                self.pending_opts[key] = False
        else:
            name, attr = self.options_items[self.options_selection]
            self.pending_opts[attr] = not self.pending_opts.get(attr, False)
            if attr in self.user_override:
                self.user_override[attr] = True
    
    def _apply_pending_options(self):
        """Apply pending options"""
        additions = []
        removals = []
        
        for attr in self.pending_opts:
            old_val = getattr(self, attr)
            new_val = self.pending_opts[attr]
            if new_val and not old_val:
                additions.append(attr)
            elif old_val and not new_val:
                removals.append(attr)
        
        for attr, val in self.pending_opts.items():
            setattr(self, attr, val)
        
        self.pending_opts = {}
        
        # Mesh nodes don't require a map re-render (they're drawn as overlays)
        # Filter them out of the additions/removals that trigger render
        render_additions = [a for a in additions if a != 'opt_mesh_nodes']
        render_removals = [r for r in removals if r != 'opt_mesh_nodes']
        
        if render_removals or 'opt_highways' in render_additions or 'opt_streets' in render_additions:
            self.needs_render = True
        elif render_additions:
            self.renderer.trigger_overlay(
                self.center_lat, self.center_lon, self.zoom,
                self.get_render_options(), render_additions
            )
    
    # =========================================================================
    # NAVIGATION CONTROLS
    # =========================================================================
    
    def _do_zoom(self, direction):
        """Handle zoom with debounce, optional transition, and Z* stop when CPO active"""
        # Calculate target zoom
        if self.custom_vw_zoom:
            # Currently at Z*, go to nearest integer
            if direction > 0:
                new_zoom = math.ceil(self.zoom)
            else:
                new_zoom = math.floor(self.zoom)
        else:
            new_zoom = self.zoom + direction
        
        # Check if Z* should be a stop (CPO active and Z* exists)
        if self.cpo.is_active() and self.vw_star_zoom is not None and not self.custom_vw_zoom:
            star = self.vw_star_zoom
            current = self.zoom
            
            # Zooming out: if crossing Z* from above, stop at Z*
            if direction < 0 and current > star and new_zoom < star:
                new_zoom = star
                self.custom_vw_zoom = True
            # Zooming in: if crossing Z* from below, stop at Z*
            elif direction > 0 and current < star and new_zoom > star:
                new_zoom = star
                self.custom_vw_zoom = True
        
        if config.MIN_ZOOM <= new_zoom <= config.MAX_ZOOM:
            if self.transition_effect_enabled and not self.zoom_pending and not self.map_transition_active:
                self.map_transition_pre_surface = self.screen.copy()
                self.map_transition_active = True
                self.map_transition_start = time.time()
                self.map_transition_callback = None
            
            self.zoom = new_zoom
            self.zoom_changed_time = time.time()
            self.zoom_pending = True
            
            # Clear custom_vw_zoom if we moved to an integer zoom
            if self.zoom == int(self.zoom):
                self.custom_vw_zoom = False
            
            self.vw_endpoint_view = False
    
    def _execute_vw(self):
        """Quick-jump through view positions: OVERVIEW -> DEST -> USER"""
        if not self.navigating:
            return
        
        target_cycle = self.vw_cycle
        
        if self.transition_effect_enabled and not self.map_transition_active:
            self.map_transition_pre_surface = self.screen.copy()
            self.map_transition_active = True
            self.map_transition_start = time.time()
            self.pending_vw_cycle = target_cycle
            self.map_transition_callback = None
            self.vw_cycle = (self.vw_cycle + 1) % 3
        else:
            self._apply_vw_view(target_cycle)
            self.vw_cycle = (self.vw_cycle + 1) % 3
    
    def _apply_vw_view(self, cycle):
        """Apply the VW view change for given cycle position"""
        if cycle == 0:
            self.center_lat = (self.user_lat + self.dest_lat) / 2
            self.center_lon = (self.user_lon + self.dest_lon) / 2
            self.zoom = self._calculate_fit_zoom()
            self.vw_star_zoom = self.zoom  # Store Z* for zoom hierarchy
            self.custom_vw_zoom = True
            self.vw_endpoint_view = False
        elif cycle == 1:
            self.center_lat = self.dest_lat
            self.center_lon = self.dest_lon
            self.zoom = 15
            self.custom_vw_zoom = False
            self.vw_endpoint_view = True
        else:
            self.center_lat = self.user_lat
            self.center_lon = self.user_lon
            self.zoom = 15
            self.custom_vw_zoom = False
            self.vw_endpoint_view = True
        
        self.needs_render = True
    
    def _calculate_fit_zoom(self):
        """Calculate zoom to fit both user and destination with padding"""
        lat_diff = abs(self.user_lat - self.dest_lat)
        lon_diff = abs(self.user_lon - self.dest_lon)
        
        # Adjust longitude difference for latitude (Mercator projection)
        avg_lat = (self.user_lat + self.dest_lat) / 2
        lon_diff_adjusted = lon_diff * math.cos(math.radians(avg_lat))
        
        max_diff = max(lat_diff, lon_diff_adjusted)
        
        if max_diff <= 0:
            return 15
        
        # At zoom Z, one tile (256px) covers 360/2^Z degrees
        # 0.5 factor provides more breathing room around markers
        screen_degrees = 0.5 * self.width * 360 / 256
        zoom = math.log2(screen_degrees / max_diff)
        zoom = max(config.MIN_ZOOM, min(config.MAX_ZOOM, zoom))
        
        return zoom
    
    def _cancel_navigation(self):
        """Cancel current navigation"""
        self.navigating = False
        self.dest_lat = None
        self.dest_lon = None
        self.dest_city = None
        self.dest_city_state = None
        self.waypoints = []
        self.vw_cycle = 0
        self.vw_star_zoom = None
        
        if self.shared_data:
            self.shared_data['dest_lat'] = None
            self.shared_data['dest_lon'] = None
            self.shared_data['navigating'] = False
        
        self.center_lat = self.user_lat
        self.center_lon = self.user_lon
        self.needs_render = True
    
    # =========================================================================
    # CURVED MENU
    # =========================================================================
    
    def replay_menu_plotter(self):
        """Restart pen plotter animation for curved menu"""
        self.menu_plotter_progress = 0.0
        self.menu_last_drawn_progress = 0.0
        self.menu_plotter_active = True
        self.menu_plotter_start_time = time.time()
        self.menu_flash_lines = []
        self.overlays.menu_line_surface.fill((0, 0, 0, 0))
    
    # =========================================================================
    # MAP TRANSITION SYSTEM
    # =========================================================================
    
    def _capture_pre_transition(self, callback=None):
        """Capture current screen state and start transition"""
        if self.map_transition_active:
            return False
        
        self.map_transition_pre_surface = self.screen.copy()
        self.map_transition_callback = callback
        self.map_transition_active = True
        self.map_transition_start = time.time()
        return True
    
    def _update_map_transition(self, dt):
        """Update in-map transition state"""
        if not self.map_transition_active:
            return
        
        elapsed = time.time() - self.map_transition_start
        
        if elapsed >= config.MAP_TRANSITION_DURATION:
            self.map_transition_active = False
            self.map_transition_pre_surface = None
            
            if self.pending_vw_cycle is not None:
                self._apply_vw_view(self.pending_vw_cycle)
                self.pending_vw_cycle = None
            elif self.pending_cpo_action is not None:
                if self.pending_cpo_action == 'deactivate':
                    self.cpo.cancel()
                    self.vw_star_zoom = None  # Clear Z* when CPO deactivates
                elif self.pending_cpo_action == 'activate':
                    # Show Z* overview as first view in CPO mode
                    if self.navigating:
                        self._apply_vw_view(0)
                self.needs_render = True
                self.pending_cpo_action = None
            elif self.pending_recenter:
                self.center_lat = self.user_lat
                self.center_lon = self.user_lon
                self.needs_render = True
                self.last_pan_time = time.time()
                self.pending_recenter = False
            elif self.map_transition_callback:
                self.map_transition_callback()
                self.map_transition_callback = None
            
            self.reveal_phase = self.REVEAL_IDLE
            self.last_render_complete = False
            
            # Replay menu animation after transition
            self.replay_menu_plotter()
    
    def _render_map_transition(self):
        """Render in-map CRT transition effect"""
        if not self.map_transition_pre_surface:
            return
        
        elapsed = time.time() - self.map_transition_start
        progress = min(1.0, elapsed / config.MAP_TRANSITION_DURATION)
        
        # Get current rendered surface
        current_surface = self.renderer.get_surface()
        if not current_surface:
            current_surface = pygame.Surface((self.width, self.height))
            current_surface.fill(config.COLOR_BG)
        
        # Simple crossfade with glitch effects
        result = self.map_transition_pre_surface.copy()
        
        # Add horizontal tear lines
        num_tears = int(5 * (1 - progress))
        for _ in range(num_tears):
            y = random.randint(0, self.height)
            offset = random.randint(-20, 20)
            h = random.randint(2, 8)
            
            strip = self.map_transition_pre_surface.subsurface((0, y, self.width, min(h, self.height - y))).copy()
            result.blit(strip, (offset, y))
        
        # Blend in new surface
        current_surface.set_alpha(int(255 * progress))
        result.blit(current_surface, (0, 0))
        
        # Static noise
        noise_intensity = int(50 * (1 - progress))
        for _ in range(noise_intensity):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(100, 255)
            result.set_at((x, y), (brightness, int(brightness * 0.6), 0))
        
        self.screen.blit(result, (0, 0))
    
    # =========================================================================
    # REVEAL ANIMATION
    # =========================================================================
    
    def _start_reveal_sequence(self):
        """Start the reveal animation sequence"""
        if self.navigating and self.dest_lat and self.dest_lon:
            self.reveal_phase = self.REVEAL_LINE
        else:
            self.reveal_phase = self.REVEAL_USER
        self.reveal_start_time = time.time()
    
    def _update_reveal_animation(self, dt):
        """Update reveal animation state machine"""
        if self.reveal_phase == self.REVEAL_IDLE:
            return
        
        elapsed = time.time() - self.reveal_start_time
        
        if self.reveal_phase == self.REVEAL_LINE:
            if elapsed >= config.MAP_REVEAL_LINE_DURATION:
                self.reveal_phase = self.REVEAL_USER
                self.reveal_start_time = time.time()
        
        elif self.reveal_phase == self.REVEAL_USER:
            if elapsed >= config.MAP_REVEAL_USER_DURATION:
                if self.navigating and self.dest_lat and self.dest_lon:
                    self.reveal_phase = self.REVEAL_DEST
                    self.reveal_start_time = time.time()
                else:
                    self.reveal_phase = self.REVEAL_DONE
        
        elif self.reveal_phase == self.REVEAL_DEST:
            if elapsed >= config.MAP_REVEAL_DEST_DURATION:
                self.reveal_phase = self.REVEAL_DONE
    
    # =========================================================================
    # AUTO OPTIONS (disabled - user controls all)
    # =========================================================================
    
    def _update_auto_options(self):
        """Auto options disabled - all options controlled by user"""
        pass
    
    # =========================================================================
    # UTILITY METHODS
    # =========================================================================
    
    def _haversine_distance(self, lat1, lon1, lat2, lon2):
        """Calculate distance in km between two points"""
        R = 6371
        lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
        dlat, dlon = lat2 - lat1, lon2 - lon1
        a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
        return R * 2 * math.asin(math.sqrt(a))
    
    def _calculate_bearing(self, lat1, lon1, lat2, lon2):
        """Calculate bearing from point 1 to point 2"""
        lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
        dlon = lon2 - lon1
        x = math.sin(dlon) * math.cos(lat2)
        y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
        return (math.degrees(math.atan2(x, y)) + 360) % 360
    
    def _bearing_to_cardinal(self, bearing):
        """Convert bearing to cardinal direction"""
        dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
        return dirs[int((bearing + 22.5) / 45) % 8]
    
    # =========================================================================
    # UPDATE
    # =========================================================================
    
    def update(self, dt):
        """Update screen state"""
        if self.map_transition_active:
            self._update_map_transition(dt)
            if self.map_transition_active:
                return
        
        self._update_city_lookup()
        self._update_auto_options()
        
        self.cpo.update(dt)
        self.node_cycle.update(dt)
        
        if self.cpo.is_active() and self.navigating:
            self.cpo.update_path_from_nav()
        
        if self.navigating and self.nav_mode == 'manual' and self.waypoints:
            wp_lat, wp_lon = self.waypoints[0]
            dist_km = self._haversine_distance(self.user_lat, self.user_lon, wp_lat, wp_lon)
            if dist_km * 3280.84 <= 50:
                self.waypoints.pop(0)
        
        if self.auto_recenter > 0 and not self.pan_nav.is_active() and not self.cpo.is_in_setup():
            if time.time() - self.last_pan_time > self.auto_recenter:
                if abs(self.center_lat - self.user_lat) > 0.0001 or abs(self.center_lon - self.user_lon) > 0.0001:
                    if self.transition_effect_enabled and not self.map_transition_active:
                        self.map_transition_pre_surface = self.screen.copy()
                        self.map_transition_active = True
                        self.map_transition_start = time.time()
                        self.pending_recenter = True
                        self.map_transition_callback = None
                    else:
                        self.center_lat = self.user_lat
                        self.center_lon = self.user_lon
                        self.needs_render = True
                        self.last_pan_time = time.time()
        
        if self.zoom_pending and time.time() - self.zoom_changed_time > self.zoom_debounce_delay:
            self.zoom_pending = False
            self.needs_render = True
        
        if self.needs_render:
            self.reveal_phase = self.REVEAL_IDLE
            self.last_render_complete = False
            
            self.renderer.trigger_render(
                self.center_lat, self.center_lon, self.zoom,
                self.get_render_options()
            )
            self.needs_render = False
        
        render_complete = self.renderer.is_complete()
        if render_complete and not self.last_render_complete:
            self._start_reveal_sequence()
        self.last_render_complete = render_complete
        
        self._update_reveal_animation(dt)
        
        self.dot_flash_time += dt
        self.line_anim_time += dt
        self.loading_anim_time += dt
    
    def _update_city_lookup(self):
        """Schedule a background city lookup if position changed significantly.
        The actual SQLite query runs on a worker thread so the main render
        loop never stalls on disk I/O."""
        current_time = time.time()
        if current_time - self.last_city_lookup_time < 2.0:
            return
        if self._city_lookup_in_flight:
            return

        dist = self._haversine_distance(
            self.user_lat, self.user_lon,
            self.last_city_lookup_pos[0], self.last_city_lookup_pos[1]
        )
        if dist < 0.5:
            return

        self.last_city_lookup_pos = (self.user_lat, self.user_lon)
        self.last_city_lookup_time = current_time

        if not (self.tiger_db_path and os.path.exists(self.tiger_db_path)):
            return

        # Snapshot lat/lon for the worker so we don't race with main-thread
        # GPS updates while the query is in flight.
        lat, lon = self.user_lat, self.user_lon
        self._city_lookup_in_flight = True
        threading.Thread(
            target=self._city_lookup_worker,
            args=(lat, lon),
            daemon=True,
        ).start()

    def _city_lookup_worker(self, lat, lon):
        """Background SQLite query for nearest city. Writes result back to
        self.current_city; main thread reads it whenever it next renders."""
        try:
            import sqlite3
            conn = sqlite3.connect(self.tiger_db_path)
            radius = 0.1
            query = '''SELECT city, state,
                ((lat - ?) * (lat - ?) + (lon - ?) * (lon - ?)) as dist_sq
                FROM city_centers
                WHERE lat >= ? AND lat <= ? AND lon >= ? AND lon <= ?
                ORDER BY dist_sq ASC
                LIMIT 1'''
            cursor = conn.execute(query, (
                lat, lat, lon, lon,
                lat - radius, lat + radius,
                lon - radius, lon + radius,
            ))
            row = cursor.fetchone()
            self.current_city = f"{row[0].upper()}, {row[1].upper()}" if row else None
            conn.close()
        except Exception:
            self.current_city = None
        finally:
            self._city_lookup_in_flight = False
    
    # =========================================================================
    # RENDER
    # =========================================================================
    
    def render(self):
        """Render the map screen"""
        if self.map_transition_active:
            self._render_map_transition()
            self.apply_crt_effects()
            return
        
        surface = self.renderer.get_surface()
        if surface:
            self.screen.blit(surface, (0, 0))
        else:
            self.screen.fill(config.COLOR_BG)
        
        self.renderer.draw_flash_effects(self.screen)
        
        self.overlays.draw_loading_bar(self.screen)

        # Short note from the map drawer (e.g. area too dense at this zoom)
        if self.renderer.notice:
            if not hasattr(self, '_notice_font'):
                self._notice_font = pygame.font.Font(None, 18)
            ns = self._notice_font.render(self.renderer.notice, True, config.COLOR_DIM)
            self.screen.blit(ns, ns.get_rect(center=(self.width // 2, 70)))
        
        if self.renderer.is_complete():
            self._render_with_reveal()
        
        # Draw mesh node markers (if enabled and data available)
        # Drawn after reveal markers but before UI overlays
        if self.opt_mesh_nodes:
            self.markers.draw_mesh_nodes(self.screen)
        
        # Draw node cycle overlay (blinking dot + distance line)
        if self.node_cycle.is_active():
            self.markers.draw_node_cycle_overlay(self.screen)
        
        # Draw locked node overlay (persistent line + dot after SELECT)
        if self.node_cycle.is_locked():
            self.markers.draw_locked_node_overlay(self.screen)
        
        if self.pan_nav.is_active():
            self.markers.draw_pan_nav_overlay(self.screen)
        
        if self.cpo.is_in_setup() and self.cpo.state in (self.cpo.STATE_ANGLE, self.cpo.STATE_POSITION):
            self.overlays.draw_cpo_line(self.screen)
        
        if self.cpo.state == self.cpo.STATE_DISTANCE:
            self.overlays.draw_cpo_popup(self.screen)
        
        if self.pan_nav.state == self.pan_nav.STATE_POPUP:
            self.overlays.draw_popup_menu(self.screen)

        if self.node_cycle.is_popup_open():
            self.overlays.draw_node_action_popup(self.screen)

        if self.node_cycle.is_active() and not self.node_cycle.is_popup_open():
            self.overlays.draw_node_info_panel(self.screen)
        
        if self.node_cycle.is_locked():
            self.overlays.draw_locked_node_status(self.screen)
        
        if self.options_active:
            self.overlays.draw_options_menu(self.screen)
        
        # Draw curved menu instead of menu box
        self.overlays.draw_curved_menu(self.screen)
        
        self.apply_crt_effects()
    
    def _render_with_reveal(self):
        """Render markers and nav line with reveal animation"""
        if self.navigating and self.dest_lat and self.dest_lon:
            if self.reveal_phase == self.REVEAL_LINE:
                line_progress = min(1.0, (time.time() - self.reveal_start_time) / config.MAP_REVEAL_LINE_DURATION)
                self.markers.draw_bearing_line_reveal(self.screen, line_progress)
            elif self.reveal_phase in (self.REVEAL_USER, self.REVEAL_DEST, self.REVEAL_DONE):
                self.markers.draw_bearing_line(self.screen)
        
        if self.reveal_phase == self.REVEAL_USER:
            user_progress = min(1.0, (time.time() - self.reveal_start_time) / config.MAP_REVEAL_USER_DURATION)
            self.markers.draw_user_marker_reveal(self.screen, user_progress)
        elif self.reveal_phase in (self.REVEAL_DEST, self.REVEAL_DONE):
            self.markers.draw_user_marker_flash(self.screen)
        
        if self.navigating and self.dest_lat and self.dest_lon:
            if self.reveal_phase == self.REVEAL_DEST:
                dest_progress = min(1.0, (time.time() - self.reveal_start_time) / config.MAP_REVEAL_DEST_DURATION)
                self.markers.draw_dest_marker_reveal(self.screen, dest_progress)
            elif self.reveal_phase == self.REVEAL_DONE:
                self.markers.draw_dest_marker(self.screen)
