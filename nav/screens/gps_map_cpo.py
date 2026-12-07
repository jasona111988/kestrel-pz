"""
GPS Map CPO (Collate Path Only) Controller
Handles corridor-based road rendering along navigation path or manual line
"""
import math


class CPOController:
    """Manages Collate Path Only corridor rendering system"""
    
    STATE_IDLE = 'idle'
    STATE_ANGLE = 'angle'
    STATE_POSITION = 'position'
    STATE_DISTANCE = 'distance'
    STATE_ACTIVE = 'active'
    
    # Distance options in miles (0.25 to 10.0 in 0.25 increments)
    DISTANCE_OPTIONS = [0.25 * i for i in range(1, 41)]  # 0.25 to 10.0
    
    def __init__(self, map_screen):
        self.map = map_screen
        
        # CPO state
        self.state = self.STATE_IDLE
        self.width = 0.25  # miles
        self.width_index = 0  # index into DISTANCE_OPTIONS
        
        # Manual line state (when no navigation)
        self.angle = 0  # degrees, 0 = East-West, 90 = North-South
        self.center_lat = None
        self.center_lon = None
        
        # Generated path for corridor query
        self.path = []  # list of (lat, lon)
        
        # Popup state: 0 = slider, 1 = APPLY, 2 = CANCEL
        self.popup_selection = 0
        self.slider_active = False  # True when actively adjusting slider value
        
        # Pulse animation
        self.pulse_time = 0
    
    def is_active(self):
        """Check if CPO corridor is actively filtering roads"""
        return self.state == self.STATE_ACTIVE
    
    def is_in_setup(self):
        """Check if CPO is in any setup state"""
        return self.state in (self.STATE_ANGLE, self.STATE_POSITION, self.STATE_DISTANCE)
    
    def start(self):
        """Start CPO - either jump to distance (if navigating) or start manual line"""
        if self.map.navigating:
            # Navigation active - go straight to distance selection
            self._build_nav_path()
            self.state = self.STATE_DISTANCE
            self.width_index = 0
            self.width = self.DISTANCE_OPTIONS[0]
            self.popup_selection = 0  # Start on slider
            self.slider_active = False  # Not editing yet
        else:
            # No navigation - start manual line drawing
            self.state = self.STATE_ANGLE
            self.angle = 0
            self.center_lat = self.map.center_lat
            self.center_lon = self.map.center_lon
    
    def open_adjust(self):
        """Open distance adjustment popup (when already active)"""
        if self.state == self.STATE_ACTIVE:
            self.state = self.STATE_DISTANCE
            self.popup_selection = 0  # Start on slider
            self.slider_active = False  # Not editing yet
    
    def cancel(self):
        """Cancel CPO entirely and reset"""
        self.state = self.STATE_IDLE
        self.path = []
        self.center_lat = None
        self.center_lon = None
        self.angle = 0
        self.width_index = 0
        self.width = 0.25
        self.slider_active = False
        self.map.needs_render = True
    
    def apply(self):
        """Apply current settings and activate corridor"""
        self.width = self.DISTANCE_OPTIONS[self.width_index]
        self.slider_active = False
        
        if not self.map.navigating:
            # Build manual line path
            self._build_manual_path()
        
        self.state = self.STATE_ACTIVE
        self.map.needs_render = True
    
    def _build_nav_path(self):
        """Build path from navigation route"""
        self.path = [(self.map.user_lat, self.map.user_lon)]
        
        # Add waypoints if in manual nav mode
        if self.map.nav_mode == 'manual' and self.map.waypoints:
            self.path.extend(self.map.waypoints)
        
        # Add destination
        if self.map.dest_lat and self.map.dest_lon:
            self.path.append((self.map.dest_lat, self.map.dest_lon))
    
    def _build_manual_path(self):
        """Build path from manual line (extends across viewport)"""
        if self.center_lat is None or self.center_lon is None:
            return
        
        # Calculate line extending well beyond viewport
        deg_per_pixel = 360 / (2 ** self.map.zoom * 256)
        line_extent = max(self.map.width, self.map.height) * deg_per_pixel * 2
        
        angle_rad = math.radians(self.angle)
        
        dx = math.cos(angle_rad) * line_extent
        dy = math.sin(angle_rad) * line_extent
        
        lat1 = self.center_lat - dy
        lon1 = self.center_lon - dx
        lat2 = self.center_lat + dy
        lon2 = self.center_lon + dx
        
        self.path = [(lat1, lon1), (self.center_lat, self.center_lon), (lat2, lon2)]
    
    def update_path_from_nav(self):
        """Update path when navigation changes (user moves)"""
        if self.map.navigating and self.state == self.STATE_ACTIVE:
            self._build_nav_path()
    
    def get_buffer_degrees(self):
        """
        Convert corridor width (miles) to approximate degrees.
        Uses conservative estimate for mid-latitudes.
        """
        miles_per_degree = 60.0
        return self.width / miles_per_degree
    
    def get_corridor_bbox(self):
        """
        Get expanded bounding box that contains the entire corridor.
        Used for initial R-tree filtering before Buffer() intersection.
        """
        if not self.path:
            return None
        
        buffer_deg = self.get_buffer_degrees()
        
        lats = [p[0] for p in self.path]
        lons = [p[1] for p in self.path]
        
        return {
            'min_lat': min(lats) - buffer_deg,
            'max_lat': max(lats) + buffer_deg,
            'min_lon': min(lons) - buffer_deg,
            'max_lon': max(lons) + buffer_deg,
        }
    
    # =========================================================================
    # INPUT HANDLING
    # =========================================================================
    
    def handle_rotary(self, direction):
        """Handle rotary input"""
        if self.state == self.STATE_ANGLE:
            # Rotate line angle
            self.angle = (self.angle + direction * 5) % 360
            return True
        
        elif self.state == self.STATE_POSITION:
            # Move line perpendicular to its angle
            deg_per_pixel = 360 / (2 ** self.map.zoom * 256)
            move_amount = 10 * deg_per_pixel
            
            perp_rad = math.radians(self.angle + 90)
            
            self.center_lat += math.sin(perp_rad) * move_amount * direction
            self.center_lon += math.cos(perp_rad) * move_amount * direction
            return True
        
        elif self.state == self.STATE_DISTANCE:
            # Navigation depends on whether slider is being actively adjusted
            if self.popup_selection == 0 and self.slider_active:
                # Actively adjusting slider value
                new_idx = self.width_index + direction
                if 0 <= new_idx < len(self.DISTANCE_OPTIONS):
                    self.width_index = new_idx
                    self.width = self.DISTANCE_OPTIONS[new_idx]
                # Stay on slider even at min/max
            else:
                # Navigate between items: slider (0) -> APPLY (1) -> CANCEL (2)
                new_sel = self.popup_selection + direction
                if 0 <= new_sel <= 2:
                    self.popup_selection = new_sel
                # Don't wrap around
            
            return True
        
        return False
    
    def handle_press(self):
        """Handle select press"""
        if self.state == self.STATE_ANGLE:
            # Lock angle, move to position
            self.state = self.STATE_POSITION
            return True
        
        elif self.state == self.STATE_POSITION:
            # Lock position, move to distance selection
            self.state = self.STATE_DISTANCE
            self.width_index = 0
            self.width = self.DISTANCE_OPTIONS[0]
            self.popup_selection = 0
            self.slider_active = False
            return True
        
        elif self.state == self.STATE_DISTANCE:
            if self.popup_selection == 0:
                # On slider - toggle active/inactive
                self.slider_active = not self.slider_active
            elif self.popup_selection == 1:
                # APPLY button
                self.apply()
            elif self.popup_selection == 2:
                # CANCEL button
                self.cancel()
            return True
        
        return False
    
    def handle_back(self):
        """Handle back button"""
        if self.state == self.STATE_ANGLE:
            # Exit manual line mode
            self.state = self.STATE_IDLE
            self.center_lat = None
            self.center_lon = None
            return True
        
        elif self.state == self.STATE_POSITION:
            # Go back to angle
            self.state = self.STATE_ANGLE
            return True
        
        elif self.state == self.STATE_DISTANCE:
            self.slider_active = False  # Reset slider state
            if self.map.navigating:
                # Exit distance selection (was direct from nav)
                self.state = self.STATE_IDLE
            else:
                # Go back to position
                self.state = self.STATE_POSITION
            return True
        
        elif self.state == self.STATE_ACTIVE:
            # Cancel active CPO
            self.cancel()
            return True
        
        return False
    
    # =========================================================================
    # RENDERING HELPERS
    # =========================================================================
    
    def get_line_screen_points(self):
        """Get manual line endpoints in screen coordinates for drawing"""
        if self.center_lat is None or self.center_lon is None:
            return None
        
        angle_rad = math.radians(self.angle)
        line_length = max(self.map.width, self.map.height) * 2
        
        cx, cy = self.map.lat_lon_to_pixel(self.center_lat, self.center_lon)
        
        dx = math.cos(angle_rad) * line_length
        dy = -math.sin(angle_rad) * line_length
        
        x1 = int(cx - dx)
        y1 = int(cy - dy)
        x2 = int(cx + dx)
        y2 = int(cy + dy)
        
        return (x1, y1, x2, y2)
    
    def get_slider_fraction(self):
        """Get slider position as fraction (0-1)"""
        return self.width_index / (len(self.DISTANCE_OPTIONS) - 1)
    
    def update(self, dt):
        """Update animation timers"""
        self.pulse_time += dt
