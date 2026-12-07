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
        """Draw settings screen"""
        self.screen.fill(config.COLOR_BG)
        
        # Title
        self.draw_text_centered("SETTINGS", 70, self.font_large, config.COLOR_BRIGHT)
        
        # Decorative line
        pygame.draw.line(self.screen, config.COLOR_DIM,
                        (self.center_x - 80, 95),
                        (self.center_x + 80, 95), 1)
        
        # Settings items
        start_y = 130
        spacing = 50
        
        for i, (name, key, options) in enumerate(self.items):
            y = start_y + (i * spacing)
            selected = (i == self.selected_index)
            color = config.COLOR_HIGHLIGHT if selected else config.COLOR_TEXT
            
            if key is None:
                # It's a button (BACK)
                self.draw_menu_item(name, y, selected)
            elif key == 'user_location':
                # Special rendering for user location
                self._draw_location_setting(y, selected, color)
            else:
                # Normal setting with value
                value = self.settings.get(key, options[0] if options else '')
                
                # Format display value
                if key == 'auto_recenter':
                    display_value = self.format_recenter(value)
                elif key == 'transition_effect':
                    display_value = self.format_transition(value)
                else:
                    display_value = str(value).upper()
                
                # Draw label
                label = self.font_medium.render(name + ":", True, color)
                self.screen.blit(label, (80, y - 10))
                
                # Draw value with arrows
                value_text = f"< {display_value} >"
                value_surface = self.font_medium.render(value_text, True, color)
                self.screen.blit(value_surface, (250, y - 10))
        
        # Instructions
        self.draw_text_centered("ROTATE: SELECT  PRESS: CHANGE", 410, self.font_small, config.COLOR_DIM)
        
        # Apply CRT effects
        self.apply_crt_effects()
        
        # Round mask
        self.draw_round_mask()
    
    def _draw_location_setting(self, y, selected, color):
        """Draw the user location setting with override address box"""
        value = self.settings.get('user_location', 'automatic')
        display_value = self.format_location(value)
        
        # Draw label
        label = self.font_medium.render("USER LOCATION:", True, color)
        self.screen.blit(label, (60, y - 10))
        
        # Draw value with arrows
        value_text = f"< {display_value} >"
        value_surface = self.font_medium.render(value_text, True, color)
        self.screen.blit(value_surface, (220, y - 10))
        
        # If override is set with an address, show it in a box below
        override_addr = self.settings.get('override_address')
        if value == 'override' and override_addr:
            box_y = y + 15
            box_w = 280
            box_h = 28
            box_x = self.center_x - box_w // 2
            
            # Draw box
            pygame.draw.rect(self.screen, config.COLOR_BG, (box_x, box_y, box_w, box_h))
            pygame.draw.rect(self.screen, config.COLOR_DIM, (box_x, box_y, box_w, box_h), 1)
            
            # Truncate address if needed
            addr_display = override_addr[:32] + "..." if len(override_addr) > 32 else override_addr
            addr_surface = self.font_small.render(addr_display, True, config.COLOR_TEXT)
            addr_rect = addr_surface.get_rect(center=(self.center_x, box_y + box_h // 2))
            self.screen.blit(addr_surface, addr_rect)
