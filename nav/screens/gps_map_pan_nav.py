"""
GPS Map PAN/NAV Controller
Handles radar-style navigation state machine and waypoint management
"""
import math
import json
import os


class PanNavController:
    """Manages PAN/NAV polar coordinate navigation system"""
    
    STATE_IDLE = 'idle'
    STATE_ANGLE = 'angle'
    STATE_DISTANCE = 'distance'
    STATE_POPUP = 'popup'
    
    def __init__(self, map_screen):
        self.map = map_screen
        
        # PAN/NAV state
        self.state = self.STATE_IDLE
        self.radar_angle = 0
        self.radar_distance = 50
        self.joints = []
        self.origin_lat = None
        self.origin_lon = None
        
        # Popup state
        self.popup_selection = 0
        self.popup_menu = 'main'  # 'main' or 'path'
        self.saved_checkmark = False
    
    def is_active(self):
        """Check if PAN/NAV mode is active"""
        return self.state != self.STATE_IDLE
    
    def start(self):
        """Enter PAN/NAV mode"""
        self.state = self.STATE_ANGLE
        self.radar_angle = 0
        self.radar_distance = 50
        self.joints = []
        self.origin_lat = self.map.user_lat
        self.origin_lon = self.map.user_lon
        self.map.active_button = None
    
    def exit(self):
        """Exit PAN/NAV mode and reset"""
        self.state = self.STATE_IDLE
        self.joints = []
        self.origin_lat = None
        self.origin_lon = None
        self.map.center_lat = self.map.user_lat
        self.map.center_lon = self.map.user_lon
        self.map.needs_render = True
    
    def open_popup(self):
        """Open the action popup menu"""
        self.state = self.STATE_POPUP
        self.popup_menu = 'main'
        self.popup_selection = 0
        self.saved_checkmark = False
    
    def get_dot_screen_pos(self):
        """Get current dot position in screen coordinates"""
        origin_x, origin_y = self.map.lat_lon_to_pixel(self.origin_lat, self.origin_lon)
        angle_rad = math.radians(self.radar_angle - 90)
        dot_x = origin_x + math.cos(angle_rad) * self.radar_distance
        dot_y = origin_y + math.sin(angle_rad) * self.radar_distance
        return int(dot_x), int(dot_y)
    
    def get_dot_lat_lon(self):
        """Get current dot position in lat/lon"""
        dot_x, dot_y = self.get_dot_screen_pos()
        return self.map.pixel_to_lat_lon(dot_x, dot_y)
    
    def add_joint_at_dot(self):
        """Add waypoint joint at current dot position"""
        dot_lat, dot_lon = self.get_dot_lat_lon()
        self.joints.append((self.origin_lat, self.origin_lon))
        self.origin_lat = dot_lat
        self.origin_lon = dot_lon
        self.state = self.STATE_ANGLE
        self.radar_angle = 0
        self.radar_distance = 50
    
    def smart_pan_to_dot(self):
        """Pan map when dot reaches edge"""
        dot_lat, dot_lon = self.get_dot_lat_lon()
        self.joints.append((self.origin_lat, self.origin_lon))
        self.origin_lat = dot_lat
        self.origin_lon = dot_lon
        
        dot_x, dot_y = self.get_dot_screen_pos()
        margin = 60
        deg_per_pixel = 360 / (2 ** self.map.zoom * 256)
        
        if dot_x > self.map.width - margin:
            self.map.center_lon = dot_lon + (self.map.width / 2 - margin) * deg_per_pixel
        elif dot_x < margin:
            self.map.center_lon = dot_lon - (self.map.width / 2 - margin) * deg_per_pixel
        elif dot_y > self.map.height - margin:
            self.map.center_lat = dot_lat - (self.map.height / 2 - margin) * deg_per_pixel
        elif dot_y < margin:
            self.map.center_lat = dot_lat + (self.map.height / 2 - margin) * deg_per_pixel
        
        self.state = self.STATE_ANGLE
        self.radar_angle = 0
        self.radar_distance = 50
        self.map.needs_render = True
    
    def handle_rotary(self, direction):
        """Handle rotary input in PAN/NAV mode"""
        if self.state == self.STATE_POPUP:
            if self.popup_menu == 'main':
                self.popup_selection = (self.popup_selection + direction) % 3
            else:
                self.popup_selection = (self.popup_selection + direction) % 2
            return True
        
        if self.state == self.STATE_ANGLE:
            self.radar_angle = (self.radar_angle + direction * 5) % 360
            return True
        
        if self.state == self.STATE_DISTANCE:
            self.radar_distance += direction * 10
            self.radar_distance = max(20, self.radar_distance)
            
            # Check if dot is near edge
            dot_x, dot_y = self.get_dot_screen_pos()
            margin = 30
            if (dot_x < margin or dot_x > self.map.width - margin or
                dot_y < margin or dot_y > self.map.height - margin):
                self.smart_pan_to_dot()
            return True
        
        return False
    
    def handle_press(self):
        """Handle rotary press in PAN/NAV mode"""
        if self.state == self.STATE_POPUP:
            self._handle_popup_select()
            return True
        
        if self.state == self.STATE_ANGLE:
            self.state = self.STATE_DISTANCE
            self.radar_distance = 50
            return True
        
        if self.state == self.STATE_DISTANCE:
            self.add_joint_at_dot()
            return True
        
        return False
    
    def handle_back(self):
        """Handle back button in PAN/NAV mode"""
        if self.state == self.STATE_POPUP:
            if self.popup_menu == 'path':
                self.popup_menu = 'main'
                self.popup_selection = 0
            else:
                self.state = self.STATE_DISTANCE
            return True
        elif self.state == self.STATE_DISTANCE:
            self.state = self.STATE_ANGLE
            self.radar_distance = 50
            return True
        elif self.state != self.STATE_IDLE:
            self.exit()
            return True
        return False
    
    def _handle_popup_select(self):
        """Handle selection in popup menu"""
        if self.popup_menu == 'main':
            if self.popup_selection == 0:  # NAVIGATE
                self.popup_menu = 'path'
                self.popup_selection = 0
            elif self.popup_selection == 1:  # RETURN
                self._do_return()
            elif self.popup_selection == 2:  # SAVE
                self._do_save()
        elif self.popup_menu == 'path':
            if self.popup_selection == 0:  # AUTO
                self._do_navigate('auto')
            else:  # MANUAL
                self._do_navigate('manual')
    
    def _do_navigate(self, mode='auto'):
        """Set destination and start navigation"""
        dot_lat, dot_lon = self.get_dot_lat_lon()
        
        self.map.dest_lat = dot_lat
        self.map.dest_lon = dot_lon
        self.map.navigating = True
        self.map.nav_mode = mode
        self.map.waypoints = list(self.joints) if mode == 'manual' and self.joints else []
        
        # Look up destination city
        self.map._lookup_destination_city()
        
        if self.map.shared_data:
            self.map.shared_data['dest_lat'] = self.map.dest_lat
            self.map.shared_data['dest_lon'] = self.map.dest_lon
            self.map.shared_data['navigating'] = True
        
        # Reset PAN/NAV state
        self.state = self.STATE_IDLE
        self.popup_menu = 'main'
        self.saved_checkmark = False
        self.joints = []
        self.origin_lat = None
        self.origin_lon = None
        
        # Re-center on user
        self.map.center_lat = self.map.user_lat
        self.map.center_lon = self.map.user_lon
        self.map.needs_render = True
    
    def _do_return(self):
        """Return to map without navigating"""
        self.state = self.STATE_IDLE
        self.popup_menu = 'main'
        self.popup_selection = 0
        self.saved_checkmark = False
        self.joints = []
        self.origin_lat = None
        self.origin_lon = None
        self.radar_angle = 0
        self.radar_distance = 50
        
        self.map.center_lat = self.map.user_lat
        self.map.center_lon = self.map.user_lon
        self.map.needs_render = True
    
    def _do_save(self):
        """Save current dot position to destinations"""
        dot_lat, dot_lon = self.get_dot_lat_lon()
        
        from datetime import datetime
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        
        destinations = self._load_destinations()
        destinations.append({'name': timestamp, 'lat': dot_lat, 'lon': dot_lon})
        self._save_destinations(destinations)
        
        self.saved_checkmark = True
    
    def _load_destinations(self):
        """Load destinations from JSON file"""
        dest_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'destinations.json'
        )
        try:
            if os.path.exists(dest_file):
                with open(dest_file, 'r') as f:
                    return json.load(f)
        except Exception as e:
            print(f"Error loading destinations: {e}")
        return []
    
    def _save_destinations(self, destinations):
        """Save destinations to JSON file"""
        dest_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'destinations.json'
        )
        try:
            with open(dest_file, 'w') as f:
                json.dump(destinations, f, indent=2)
        except Exception as e:
            print(f"Error saving destinations: {e}")
