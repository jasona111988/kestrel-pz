"""
Settings Screen
Units, auto-recenter, transition effects, and user location override
"""
import pygame
import json
import os
from .. import config
from .base_screen import BaseScreen


class SettingsScreen(BaseScreen):
    """Settings menu for units, auto-recenter, transition, and location override"""
    
    SETTINGS_FILE = "settings.json"
    
    UNITS_OPTIONS = ['miles', 'km']
    RECENTER_OPTIONS = [0, 5, 10, 15, 30]  # 0 = off
    LOCATION_OPTIONS = ['automatic', 'override']
    TRANSITION_OPTIONS = ['off', 'auto', 'on']
    
    def __init__(self, screen):
        super().__init__(screen)
        self.selected_index = 0
        self.settings = self.load_settings()
        self.shared_data = None
        
        # Menu structure: (name, setting_key, options) - None options = button
        self.items = [
            ('UNITS', 'units', self.UNITS_OPTIONS),
            ('AUTO-RECENTER', 'auto_recenter', self.RECENTER_OPTIONS),
            ('TRANSITION', 'transition_effect', self.TRANSITION_OPTIONS),
            ('PLOTTER ANIMATION', 'plotter_animation', ['on', 'off']),
            ('USER LOCATION', 'user_location', self.LOCATION_OPTIONS),
            ('BACK', None, None),
        ]
    
    def set_shared_data(self, data):
        """Receive shared data from state manager"""
        self.shared_data = data
        # Check if returning from address entry with override location
        if data and data.get('_location_override_pending'):
            self.settings['user_location'] = 'override'
            self.settings['override_lat'] = data.get('override_lat')
            self.settings['override_lon'] = data.get('override_lon')
            self.settings['override_address'] = data.get('override_address')
            # Clear the pending flag
            data['_location_override_pending'] = False
            self.save_settings()
    
    def load_settings(self):
        """Load settings from file or use defaults"""
        defaults = config.DEFAULT_SETTINGS.copy()
        
        if os.path.exists(self.SETTINGS_FILE):
            try:
                with open(self.SETTINGS_FILE, 'r') as f:
                    saved = json.load(f)
                    defaults.update(saved)
            except:
                pass
        
        return defaults
    
    def save_settings(self):
        """Save settings to file"""
        try:
            with open(self.SETTINGS_FILE, 'w') as f:
                json.dump(self.settings, f, indent=2)
        except Exception as e:
            print(f"Error saving settings: {e}")
    
    def handle_input(self, event):
        """Handle keyboard input"""
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_UP:
                self.handle_rotary(-1)
                return True
            elif event.key == pygame.K_DOWN:
                self.handle_rotary(1)
                return True
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.handle_rotary_press()
                return True
            elif event.key == pygame.K_LEFT:
                self.cycle_option(-1)
                return True
            elif event.key == pygame.K_RIGHT:
                self.cycle_option(1)
                return True
            elif event.key == pygame.K_ESCAPE:
                self.save_settings()
                self.next_state = config.STATE_MAIN_MENU
                return True
        return False
    
    def handle_rotary(self, direction):
        """Move between settings"""
        self.selected_index = (self.selected_index + direction) % len(self.items)
    
    def handle_rotary_press(self):
        """Select/cycle current option or go back"""
        name, key, options = self.items[self.selected_index]
        
        if name == 'BACK':
            self.save_settings()
            self.next_state = config.STATE_MAIN_MENU
        elif key == 'user_location':
            # Special handling for user location
            current = self.settings.get(key, 'automatic')
            if current == 'override':
                # Already on override - pressing clears it back to automatic
                self.settings['user_location'] = 'automatic'
                self.settings['override_lat'] = None
                self.settings['override_lon'] = None
                self.settings['override_address'] = None
            else:
                # On automatic - pressing launches address entry to set override
                self._launch_location_override()
        elif options is not None:
            # Normal cycle option
            self.cycle_option(1)
    
    def _launch_location_override(self):
        """Launch address entry for location override"""
        # Set flag so address entry knows to return here
        if self.shared_data:
            self.shared_data['_address_entry_mode'] = 'location_override'
        self.save_settings()
        self.next_state = config.STATE_ADDRESS_ENTRY
    
    def cycle_option(self, direction):
        """Cycle through options for current setting"""
        name, key, options = self.items[self.selected_index]
        if key is None or options is None:
            return
        
        # Special handling for user_location - only cycle, don't auto-launch
        if key == 'user_location':
            current = self.settings.get(key, 'automatic')
            idx = options.index(current) if current in options else 0
            new_idx = (idx + direction) % len(options)
            new_val = options[new_idx]
            
            if new_val == 'automatic':
                # Clear override when switching to automatic
                self.settings['user_location'] = 'automatic'
                self.settings['override_lat'] = None
                self.settings['override_lon'] = None
                self.settings['override_address'] = None
            else:
                # Just set to override mode (will need to press to set location)
                self.settings['user_location'] = 'override'
            return
        
        current = self.settings.get(key)
        try:
            idx = options.index(current)
            new_idx = (idx + direction) % len(options)
            self.settings[key] = options[new_idx]
        except ValueError:
            self.settings[key] = options[0]
    
    def format_recenter(self, value):
        """Format auto-recenter value for display"""
        if value == 0:
            return "OFF"
        return f"{value}s"
    
    def format_location(self, value):
        """Format user location value for display"""
        if value == 'override' and self.settings.get('override_address'):
            return "OVERRIDE"
        elif value == 'override':
            return "OVERRIDE (SET...)"
        return "AUTOMATIC"
    
    def format_transition(self, value):
        """Format transition effect value for display"""
        return value.upper()
    
    def render(self):
        """Settings in the Atlas look (screens/settings.py): outlined title,
        name left / value right rows, box round the selected row."""
        self.screen.fill(config.COLOR_BG)
        self.draw_title("SETTINGS")

        start_y = 150
        spacing = 46
        y = start_y
        for i, (name, key, options) in enumerate(self.items):
            selected = (i == self.selected_index)
            if key is None:
                self.draw_row(name, '', y, selected, i)          # BACK
            else:
                value = self.settings.get(key, options[0] if options else '')
                if key == 'auto_recenter':
                    shown = self.format_recenter(value)
                elif key == 'transition_effect':
                    shown = self.format_transition(value)
                elif key == 'user_location':
                    shown = self.format_location(value)
                else:
                    shown = str(value).upper()
                self.draw_row(name, shown, y, selected, i)
                if key == 'user_location':
                    y += self._draw_location_address(y)
            y += spacing

        self.apply_crt_effects()
        self.draw_round_mask()

    def _draw_location_address(self, y):
        """HOME address under USER LOCATION when it is an override.
        Returns the extra height used."""
        override_addr = self.settings.get('override_address')
        if self.settings.get('user_location') != 'override' or not override_addr:
            return 0
        addr = override_addr[:32] + "..." if len(override_addr) > 32 else override_addr
        s = self.font_small.render(addr, True, config.COLOR_DIM)
        self.screen.blit(s, s.get_rect(center=(self.center_x, y + 26)))
        return 24
