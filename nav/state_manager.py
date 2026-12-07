"""
State Manager
Handles screen transitions and shared state
Manages user position from GPS or override

Modified for ATLAS Launcher integration:
  - settings.json path is module-relative (not cwd)
  - cleanup() method stops renderer threads and closes DB connections
  - Accepts launcher shared_state for inter-module communication (mesh nodes, etc.)
"""
import pygame
import json
import os
from . import config
from .screens import (
    MainMenuScreen,
    SettingsScreen,
    AddressEntryScreen,
    LatLonEntryScreen,
    GPSMapScreen,
    SavedDestinationsScreen,
)
from .screens.find import FindScreen
from .screens.crt_transition import CRTTransition

# Settings file path - relative to this module's directory
MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(MODULE_DIR, "settings.json")


class StateManager:
    """Manages screen states and transitions"""
    
    def __init__(self, screen, shared_state=None):
        self.screen = screen
        self.current_state = config.STATE_MAIN_MENU
        
        # Launcher shared state (inter-module: mesh_nodes, GPS coords, etc.)
        # None in standalone mode - screens check for this
        self.launcher_shared_state = shared_state
        
        # CRT transition effect
        self.transition = CRTTransition(screen)
        self.pending_state = None
        self.pending_data = None
        
        # Load saved settings
        self.saved_settings = self._load_settings()
        
        # Determine initial user position
        user_lat, user_lon = self._get_user_position()
        
        # Shared data between screens (internal to SAT NAV)
        self.shared_data = {
            'user_lat': user_lat,
            'user_lon': user_lon,
            'dest_lat': None,
            'dest_lon': None,
            'navigating': False,
            'settings': self.saved_settings,
            'override_lat': self.saved_settings.get('override_lat'),
            'override_lon': self.saved_settings.get('override_lon'),
            'override_address': self.saved_settings.get('override_address'),
            # Reference to launcher shared state for inter-module features
            'launcher_shared_state': shared_state,
        }
        
        # Screen instances (created on demand)
        self.screens = {}
        
        # Create initial screen
        self._create_screen(self.current_state)
    
    def _load_settings(self):
        """Load settings from file"""
        defaults = config.DEFAULT_SETTINGS.copy()
        defaults['user_location'] = 'automatic'
        defaults['override_lat'] = None
        defaults['override_lon'] = None
        defaults['override_address'] = None
        
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, 'r') as f:
                    saved = json.load(f)
                    defaults.update(saved)
            except:
                pass
        
        return defaults
    
    def _save_settings_to_file(self, settings):
        """Save settings to file"""
        try:
            with open(SETTINGS_FILE, 'w') as f:
                json.dump(settings, f, indent=2)
        except Exception as e:
            print(f"Warning: Could not save GPS settings: {e}")
    
    def _get_user_position(self):
        """Get user position from GPS or override"""
        # our radio's GPS first (Heltec V4 GPS via the mesh service)
        try:
            from .position import gps_position
            p = gps_position(self.launcher_shared_state)
            if p:
                return p
        except Exception:
            pass
        if (self.saved_settings.get('user_location') == 'override' and
            self.saved_settings.get('override_lat') is not None and
            self.saved_settings.get('override_lon') is not None):
            return (
                self.saved_settings['override_lat'],
                self.saved_settings['override_lon']
            )
        return (33.98113, -117.38311)
    
    def _create_screen(self, state):
        """Create a screen instance for the given state"""
        screen_classes = {
            config.STATE_MAIN_MENU: MainMenuScreen,
            config.STATE_SETTINGS: SettingsScreen,
            config.STATE_ADDRESS_ENTRY: AddressEntryScreen,
            config.STATE_LATLON_ENTRY: LatLonEntryScreen,
            config.STATE_GPS_MAP: GPSMapScreen,
            config.STATE_SAVED_DESTINATIONS: SavedDestinationsScreen,
            config.STATE_FIND: FindScreen,
        }
        
        if state in screen_classes:
            self.screens[state] = screen_classes[state](self.screen)
            
            if hasattr(self.screens[state], 'set_shared_data'):
                self.screens[state].set_shared_data(self.shared_data)
    
    def get_current_screen(self):
        """Get current screen instance"""
        if self.current_state not in self.screens:
            self._create_screen(self.current_state)
        return self.screens.get(self.current_state)
    
    def handle_input(self, event):
        """Pass input to current screen"""
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen:
            screen.handle_input(event)
    
    def handle_rotary(self, direction):
        """Pass rotary rotation to current screen"""
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen:
            screen.handle_rotary(direction)
    
    def handle_rotary_press(self):
        """Pass rotary press to current screen"""
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen:
            screen.handle_rotary_press()
    
    def handle_hold(self):
        """Pass hold action to current screen"""
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen and hasattr(screen, 'handle_hold'):
            screen.handle_hold()
    
    def handle_back(self):
        """Handle dedicated back button"""
        if self.transition.active:
            return
        
        screen = self.get_current_screen()
        
        if screen and hasattr(screen, 'handle_back_button'):
            if screen.handle_back_button():
                return
        
        if self.current_state != config.STATE_MAIN_MENU:
            if self.current_state == config.STATE_SETTINGS:
                settings_screen = self.screens.get(config.STATE_SETTINGS)
                if settings_screen:
                    settings_screen.save_settings()
                    self.shared_data['settings'] = settings_screen.settings.copy()
                    self._update_user_position_from_settings(settings_screen.settings)
            
            self._transition_to(config.STATE_MAIN_MENU)
    
    def _update_user_position_from_settings(self, settings):
        """Update user position based on settings"""
        if (settings.get('user_location') == 'override' and
            settings.get('override_lat') is not None and
            settings.get('override_lon') is not None):
            self.shared_data['user_lat'] = settings['override_lat']
            self.shared_data['user_lon'] = settings['override_lon']
            self.shared_data['override_lat'] = settings['override_lat']
            self.shared_data['override_lon'] = settings['override_lon']
            self.shared_data['override_address'] = settings.get('override_address')
            print(f"User position override: {settings['override_lat']:.5f}, {settings['override_lon']:.5f}")
        else:
            self.shared_data['override_lat'] = None
            self.shared_data['override_lon'] = None
            self.shared_data['override_address'] = None
            self.shared_data['user_lat'] = 33.98113
            self.shared_data['user_lon'] = -117.38311
            print("User position: automatic (GPS)")
    
    def update(self, dt):
        """Update current screen and check for transitions"""
        # Handle active transition
        if self.transition.active:
            self.transition.update()
            return
        
        screen = self.get_current_screen()
        if screen:
            screen.update(dt)
            
            if screen.next_state is not None:
                self._transition_to(screen.next_state, screen.transition_data)
                screen.next_state = None
                screen.transition_data = {}
    
    def _transition_to(self, new_state, data=None):
        """Start transition to a new screen"""
        # Update shared data with transition data
        if data:
            self.shared_data.update(data)
            
            if data.get('_location_override_pending'):
                self._update_user_position_from_settings({
                    'user_location': 'override',
                    'override_lat': data.get('override_lat'),
                    'override_lon': data.get('override_lon'),
                    'override_address': data.get('override_address'),
                })
        
        # Store settings if coming from settings screen
        if self.current_state == config.STATE_SETTINGS:
            settings_screen = self.screens.get(config.STATE_SETTINGS)
            if settings_screen:
                self.shared_data['settings'] = settings_screen.settings.copy()
                self._update_user_position_from_settings(settings_screen.settings)
        
        # Capture current screen
        pre_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        current_screen = self.get_current_screen()
        if current_screen:
            current_screen.render()
            pre_surface.blit(self.screen, (0, 0))
        
        # Store pending state
        self.pending_state = new_state
        
        # Create new screen and capture it
        self._create_screen(new_state)
        post_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        new_screen = self.screens.get(new_state)
        if new_screen:
            new_screen.render()
            post_surface.blit(self.screen, (0, 0))
        
        # Get transition mode from settings
        settings = self.shared_data.get('settings', {})
        transition_mode = settings.get('transition_effect', 'on')
        
        # Start transition
        self.transition.start(pre_surface, post_surface, transition_mode, self._on_transition_complete)
        
        print(f"Transition: {self.current_state} -> {new_state}")
    
    def _on_transition_complete(self):
        """Called when transition animation finishes"""
        if self.pending_state is not None:
            self.current_state = self.pending_state
            self.pending_state = None
    
    def render(self):
        """Render current screen or transition"""
        if self.transition.active:
            self.transition.render()
        else:
            screen = self.get_current_screen()
            if screen:
                screen.render()
    
    def set_user_position(self, lat, lon):
        """Update user position (from GPS)"""
        settings = self.shared_data.get('settings') or {}
        if settings.get('user_location') != 'override':
            self.shared_data['user_lat'] = lat
            self.shared_data['user_lon'] = lon
    
    def set_destination(self, lat, lon):
        """Set navigation destination"""
        self.shared_data['dest_lat'] = lat
        self.shared_data['dest_lon'] = lon
        self.shared_data['navigating'] = True
    
    def clear_destination(self):
        """Clear navigation destination"""
        self.shared_data['dest_lat'] = None
        self.shared_data['dest_lon'] = None
        self.shared_data['navigating'] = False
    
    def cleanup(self):
        """Clean up all resources - renderer threads, DB connections, etc."""
        for state, screen_obj in self.screens.items():
            # Stop renderer if screen has one
            if hasattr(screen_obj, 'renderer') and screen_obj.renderer is not None:
                if hasattr(screen_obj.renderer, 'stop'):
                    screen_obj.renderer.stop()
                    print(f"Stopped renderer for {state}")
            
            # Close database connections
            if hasattr(screen_obj, 'database') and screen_obj.database is not None:
                if hasattr(screen_obj.database, 'close'):
                    screen_obj.database.close()
                    print(f"Closed database for {state}")
            
            # Close address/tiger database
            if hasattr(screen_obj, 'addr_db') and screen_obj.addr_db is not None:
                if hasattr(screen_obj.addr_db, 'close'):
                    screen_obj.addr_db.close()
                    print(f"Closed address DB for {state}")
            
            # Generic cleanup method
            if hasattr(screen_obj, 'cleanup'):
                screen_obj.cleanup()
        
        self.screens.clear()
        print("SAT NAV cleanup complete")
