"""
Saved Destinations Screen
View, navigate to, edit, and delete saved locations
"""
import pygame
import json
import os
from .. import config
from .base_screen import BaseScreen

class SavedDestinationsScreen(BaseScreen):
    """Saved destinations list with NAVIGATE/EDIT/DELETE options"""
    
    def __init__(self, screen):
        super().__init__(screen)
        
        # Destinations list
        self.destinations = []
        self.selected_index = 0
        self.scroll_offset = 0
        self.max_visible = 6  # How many fit on screen
        
        # Popup state
        self.popup_active = False
        self.popup_selection = 0
        self.popup_options = ['NAVIGATE', 'EDIT', 'DELETE']
        
        # Edit mode
        self.edit_mode = False
        self.edit_field = 0  # 0=name, 1=lat, 2=lon
        self.edit_char_index = 0
        self.edit_buffer = ""
        self.editing_dest_index = -1
        
        # Charset for name editing
        self.charset = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_'
        
        # Bottom buttons
        self.buttons = ['ADD', 'BACK']
        self.button_selected = -1  # -1 = list selected, 0+ = button
        
        # Shared data
        self.shared_data = None
        
        # Load destinations
        self.load_destinations()
    
    def set_shared_data(self, data):
        self.shared_data = data
    
    def get_dest_file_path(self):
        """Get path to destinations.json"""
        module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(module_dir, 'destinations.json')
    
    def load_destinations(self):
        """Load destinations from JSON file"""
        dest_file = self.get_dest_file_path()
        try:
            if os.path.exists(dest_file):
                with open(dest_file, 'r') as f:
                    self.destinations = json.load(f)
            else:
                self.destinations = []
        except Exception as e:
            print(f"Error loading destinations: {e}")
            self.destinations = []
        
        # Reset selection if needed
        if self.selected_index >= len(self.destinations):
            self.selected_index = max(0, len(self.destinations) - 1)
    
    def save_destinations(self):
        """Save destinations to JSON file"""
        dest_file = self.get_dest_file_path()
        try:
            with open(dest_file, 'w') as f:
                json.dump(self.destinations, f, indent=2)
        except Exception as e:
            print(f"Error saving destinations: {e}")
    
    def handle_input(self, event):
        """Handle keyboard input"""
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                if self.edit_mode:
                    self.cancel_edit()
                elif self.popup_active:
                    self.popup_active = False
                else:
                    self.next_state = config.STATE_MAIN_MENU
                return True
            elif event.key == pygame.K_UP:
                self.handle_rotary(-1)
                return True
            elif event.key == pygame.K_DOWN:
                self.handle_rotary(1)
                return True
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.handle_rotary_press()
                return True
            elif event.key == pygame.K_BACKSPACE and self.edit_mode:
                self.handle_backspace()
                return True
        return False
    
    def handle_rotary(self, direction):
        """Handle rotary rotation"""
        if self.edit_mode:
            # Cycle through characters or digits
            if self.edit_field == 0:  # Name
                self.edit_char_index = (self.edit_char_index + direction) % len(self.charset)
            else:  # Lat or Lon - cycle digit
                self.cycle_coord_digit(direction)
            return
        
        if self.popup_active:
            self.popup_selection = (self.popup_selection + direction) % len(self.popup_options)
            return
        
        if self.button_selected >= 0:
            # Navigate buttons or back to list
            new_sel = self.button_selected + direction
            if new_sel < 0:
                self.button_selected = -1
                if self.destinations:
                    self.selected_index = len(self.destinations) - 1
            elif new_sel >= len(self.buttons):
                self.button_selected = len(self.buttons) - 1
            else:
                self.button_selected = new_sel
        else:
            # Navigate list
            if not self.destinations:
                self.button_selected = 0
                return
            
            new_idx = self.selected_index + direction
            if new_idx < 0:
                new_idx = 0
            elif new_idx >= len(self.destinations):
                # Move to buttons
                self.button_selected = 0
            else:
                self.selected_index = new_idx
            
            # Scroll if needed
            if self.selected_index < self.scroll_offset:
                self.scroll_offset = self.selected_index
            elif self.selected_index >= self.scroll_offset + self.max_visible:
                self.scroll_offset = self.selected_index - self.max_visible + 1
    
    def handle_rotary_press(self):
        """Handle rotary button press"""
        if self.edit_mode:
            self.confirm_edit_char()
            return
        
        if self.popup_active:
            self.execute_popup_action()
            return
        
        if self.button_selected >= 0:
            btn = self.buttons[self.button_selected]
            if btn == 'BACK':
                self.next_state = config.STATE_MAIN_MENU
            elif btn == 'ADD':
                self.start_add_new()
        else:
            # Select destination - show popup
            if self.destinations:
                self.popup_active = True
                self.popup_selection = 0
    
    def execute_popup_action(self):
        """Execute the selected popup action"""
        action = self.popup_options[self.popup_selection]
        self.popup_active = False
        
        if action == 'NAVIGATE':
            self.navigate_to_selected()
        elif action == 'EDIT':
            self.start_edit()
        elif action == 'DELETE':
            self.delete_selected()
    
    def navigate_to_selected(self):
        """Navigate to the selected destination"""
        if not self.destinations or self.selected_index >= len(self.destinations):
            return
        
        dest = self.destinations[self.selected_index]
        
        if self.shared_data:
            self.shared_data['dest_lat'] = dest['lat']
            self.shared_data['dest_lon'] = dest['lon']
            self.shared_data['navigating'] = True
        
        self.transition_data = {
            'dest_lat': dest['lat'],
            'dest_lon': dest['lon'],
            'navigating': True,
        }
        self.next_state = config.STATE_GPS_MAP
    
    def start_edit(self):
        """Start editing the selected destination"""
        if not self.destinations or self.selected_index >= len(self.destinations):
            return
        
        self.edit_mode = True
        self.editing_dest_index = self.selected_index
        self.edit_field = 0  # Start with name
        self.edit_buffer = self.destinations[self.selected_index]['name']
        self.edit_char_index = 0
    
    def start_add_new(self):
        """Start adding a new destination"""
        # Create new destination with current user location
        lat = self.shared_data.get('user_lat', 33.98113) if self.shared_data else 33.98113
        lon = self.shared_data.get('user_lon', -117.38311) if self.shared_data else -117.38311
        
        from datetime import datetime
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        
        new_dest = {
            'name': timestamp,
            'lat': lat,
            'lon': lon
        }
        
        self.destinations.append(new_dest)
        self.selected_index = len(self.destinations) - 1
        self.save_destinations()
        
        # Immediately start editing the new one
        self.start_edit()
    
    def delete_selected(self):
        """Delete the selected destination"""
        if not self.destinations or self.selected_index >= len(self.destinations):
            return
        
        del self.destinations[self.selected_index]
        self.save_destinations()
        
        # Adjust selection
        if self.selected_index >= len(self.destinations):
            self.selected_index = max(0, len(self.destinations) - 1)
        
        if not self.destinations:
            self.button_selected = 0
    
    def confirm_edit_char(self):
        """Confirm current character and advance"""
        if self.edit_field == 0:  # Name editing
            char = self.charset[self.edit_char_index]
            self.edit_buffer += char
            self.edit_char_index = 0
            
            # If name is getting long, auto-save
            if len(self.edit_buffer) >= 20:
                self.finish_name_edit()
        else:
            # Coordinate editing - advance to next digit or finish
            self.advance_coord_edit()
    
    def handle_backspace(self):
        """Handle backspace in edit mode"""
        if self.edit_field == 0 and self.edit_buffer:
            self.edit_buffer = self.edit_buffer[:-1]
    
    def finish_name_edit(self):
        """Finish editing name, move to lat"""
        if self.edit_buffer.strip():
            self.destinations[self.editing_dest_index]['name'] = self.edit_buffer.strip()
        
        # Move to lat edit
        self.edit_field = 1
        lat = self.destinations[self.editing_dest_index]['lat']
        self.edit_buffer = f"{lat:.5f}"
        self.edit_char_index = 0
    
    def cycle_coord_digit(self, direction):
        """Cycle digit at current position in coordinate"""
        if not self.edit_buffer or self.edit_char_index >= len(self.edit_buffer):
            return
        
        char = self.edit_buffer[self.edit_char_index]
        
        if char == '.':
            # Skip decimal point
            return
        elif char == '-':
            # Toggle sign
            if self.edit_buffer.startswith('-'):
                self.edit_buffer = self.edit_buffer[1:]
            else:
                self.edit_buffer = '-' + self.edit_buffer
            return
        elif char.isdigit():
            digit = int(char)
            new_digit = (digit + direction) % 10
            self.edit_buffer = (self.edit_buffer[:self.edit_char_index] + 
                              str(new_digit) + 
                              self.edit_buffer[self.edit_char_index + 1:])
    
    def advance_coord_edit(self):
        """Advance to next position in coordinate editing"""
        self.edit_char_index += 1
        
        # Skip decimal point
        if self.edit_char_index < len(self.edit_buffer):
            if self.edit_buffer[self.edit_char_index] == '.':
                self.edit_char_index += 1
        
        # Check if done with this field
        if self.edit_char_index >= len(self.edit_buffer):
            self.finish_coord_field()
    
    def finish_coord_field(self):
        """Finish editing current coordinate field"""
        try:
            value = float(self.edit_buffer)
            
            if self.edit_field == 1:  # Lat
                if -90 <= value <= 90:
                    self.destinations[self.editing_dest_index]['lat'] = value
                
                # Move to lon
                self.edit_field = 2
                lon = self.destinations[self.editing_dest_index]['lon']
                self.edit_buffer = f"{lon:.5f}"
                self.edit_char_index = 0
            
            elif self.edit_field == 2:  # Lon
                if -180 <= value <= 180:
                    self.destinations[self.editing_dest_index]['lon'] = value
                
                # Done editing
                self.finish_edit()
        except ValueError:
            pass
    
    def finish_edit(self):
        """Finish editing and save"""
        self.edit_mode = False
        self.editing_dest_index = -1
        self.edit_field = 0
        self.edit_buffer = ""
        self.save_destinations()
    
    def cancel_edit(self):
        """Cancel editing without saving"""
        self.edit_mode = False
        self.editing_dest_index = -1
        self.edit_field = 0
        self.edit_buffer = ""
        self.load_destinations()  # Reload to discard changes
    
    def render(self):
        """Draw saved destinations screen"""
        self.screen.fill(config.COLOR_BG)
        
        # Title
        self.draw_text_centered("SAVED DESTINATIONS", 50, self.font_large, config.COLOR_BRIGHT)
        
        # Decorative line
        pygame.draw.line(self.screen, config.COLOR_DIM,
                        (self.center_x - 100, 75),
                        (self.center_x + 100, 75), 1)
        
        # Destination list
        if not self.destinations:
            self.draw_text_centered("(NO SAVED DESTINATIONS)", 200, self.font_medium, config.COLOR_DIM)
        else:
            self.draw_destination_list()
        
        # Buttons at bottom
        button_y = 400
        button_spacing = 100
        start_x = self.center_x - button_spacing // 2
        
        for i, btn in enumerate(self.buttons):
            x = start_x + (i * button_spacing)
            selected = (self.button_selected == i)
            self.draw_button(btn, x, button_y, 70, 25, selected)
        
        # Instructions
        if self.edit_mode:
            if self.edit_field == 0:
                self.draw_text_centered("ROTATE: CHAR  PRESS: ADD  BACK: DONE", 440, self.font_small, config.COLOR_DIM)
            else:
                self.draw_text_centered("ROTATE: DIGIT  PRESS: NEXT  BACK: CANCEL", 440, self.font_small, config.COLOR_DIM)
        elif self.popup_active:
            self.draw_text_centered("ROTATE: SELECT  PRESS: CONFIRM", 440, self.font_small, config.COLOR_DIM)
        else:
            self.draw_text_centered("ROTATE: SELECT  PRESS: OPTIONS", 440, self.font_small, config.COLOR_DIM)
        
        # Popup overlay
        if self.popup_active:
            self.draw_popup()
        
        # Edit overlay
        if self.edit_mode:
            self.draw_edit_overlay()
        
        self.apply_crt_effects()
        self.draw_round_mask()
    
    def draw_destination_list(self):
        """Draw the scrollable destination list"""
        y_start = 100
        row_height = 45
        
        visible_dests = self.destinations[self.scroll_offset:self.scroll_offset + self.max_visible]
        
        for i, dest in enumerate(visible_dests):
            actual_idx = self.scroll_offset + i
            y = y_start + i * row_height
            
            is_selected = (self.button_selected < 0 and actual_idx == self.selected_index)
            is_editing = (self.edit_mode and actual_idx == self.editing_dest_index)
            
            if is_editing:
                color = config.COLOR_ALERT
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_TEXT
            
            # Selection indicator
            prefix = "> " if is_selected else "  "
            
            # Name (truncated)
            name = dest.get('name', 'Unknown')[:16]
            name_surface = self.font_medium.render(prefix + name, True, color)
            self.screen.blit(name_surface, (60, y))
            
            # Coordinates (smaller, below name)
            lat = dest.get('lat', 0)
            lon = dest.get('lon', 0)
            coord_text = f"{lat:.4f}, {lon:.4f}"
            coord_surface = self.font_small.render(coord_text, True, config.COLOR_DIM)
            self.screen.blit(coord_surface, (80, y + 20))
        
        # Scroll indicators
        if self.scroll_offset > 0:
            self.draw_text_centered("▲", 90, self.font_small, config.COLOR_DIM)
        
        if self.scroll_offset + self.max_visible < len(self.destinations):
            self.draw_text_centered("▼", y_start + self.max_visible * row_height - 10, 
                                   self.font_small, config.COLOR_DIM)
    
    def draw_popup(self):
        """Draw action popup"""
        popup_w, popup_h = 140, 95
        popup_x = self.width // 2 - popup_w // 2
        popup_y = self.height // 2 - popup_h // 2
        
        # Background
        pygame.draw.rect(self.screen, config.COLOR_BG, (popup_x, popup_y, popup_w, popup_h))
        pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (popup_x, popup_y, popup_w, popup_h), 2)
        
        # Title
        title = self.font_small.render("ACTION", True, config.COLOR_DIM)
        title_rect = title.get_rect(center=(popup_x + popup_w // 2, popup_y + 12))
        self.screen.blit(title, title_rect)
        
        # Options
        for i, opt in enumerate(self.popup_options):
            y = popup_y + 30 + i * 20
            color = config.COLOR_BRIGHT if i == self.popup_selection else config.COLOR_DIM
            prefix = "> " if i == self.popup_selection else "  "
            text = self.font_medium.render(prefix + opt, True, color)
            self.screen.blit(text, (popup_x + 15, y))
    
    def draw_edit_overlay(self):
        """Draw edit mode overlay"""
        popup_w, popup_h = 200, 120
        popup_x = self.width // 2 - popup_w // 2
        popup_y = self.height // 2 - popup_h // 2
        
        # Background
        pygame.draw.rect(self.screen, config.COLOR_BG, (popup_x, popup_y, popup_w, popup_h))
        pygame.draw.rect(self.screen, config.COLOR_ALERT, (popup_x, popup_y, popup_w, popup_h), 2)
        
        # Title
        if self.edit_field == 0:
            title_text = "EDIT NAME"
        elif self.edit_field == 1:
            title_text = "EDIT LATITUDE"
        else:
            title_text = "EDIT LONGITUDE"
        
        title = self.font_small.render(title_text, True, config.COLOR_ALERT)
        title_rect = title.get_rect(center=(popup_x + popup_w // 2, popup_y + 15))
        self.screen.blit(title, title_rect)
        
        # Current value
        if self.edit_field == 0:
            # Name with current char selector
            display = self.edit_buffer
            char_display = f"[{self.charset[self.edit_char_index]}]"
            
            value_surface = self.font_medium.render(display, True, config.COLOR_TEXT)
            self.screen.blit(value_surface, (popup_x + 20, popup_y + 45))
            
            char_surface = self.font_medium.render(char_display, True, config.COLOR_BRIGHT)
            char_x = popup_x + 20 + value_surface.get_width()
            self.screen.blit(char_surface, (char_x, popup_y + 45))
        else:
            # Coordinate with digit highlight
            display = ""
            for i, c in enumerate(self.edit_buffer):
                if i == self.edit_char_index:
                    display += f"[{c}]"
                else:
                    display += c
            
            value_surface = self.font_large.render(display, True, config.COLOR_BRIGHT)
            value_rect = value_surface.get_rect(center=(popup_x + popup_w // 2, popup_y + 55))
            self.screen.blit(value_surface, value_rect)
        
        # Hint
        if self.edit_field == 0:
            hint = "BACKSPACE: DELETE"
        else:
            hint = f"{'LAT: -90 to 90' if self.edit_field == 1 else 'LON: -180 to 180'}"
        
        hint_surface = self.font_small.render(hint, True, config.COLOR_DIM)
        hint_rect = hint_surface.get_rect(center=(popup_x + popup_w // 2, popup_y + 95))
        self.screen.blit(hint_surface, hint_rect)
