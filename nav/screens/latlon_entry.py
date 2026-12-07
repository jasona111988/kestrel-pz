"""
Lat/Lon Entry Screen
Search destination by global coordinates
"""
import pygame
import json
import os
from .. import config
from .base_screen import BaseScreen


class LatLonEntryScreen(BaseScreen):
    """Lat/Lon entry with rotary digit selection"""
    
    MODE_ENTRY = 'entry'
    MODE_CONFIRM = 'confirm'
    
    def __init__(self, screen):
        super().__init__(screen)
        
        self.mode = self.MODE_ENTRY
        
        # Coordinate values (stored as strings for editing)
        self.lat_sign = 1       # 1 = N, -1 = S
        self.lon_sign = -1      # 1 = E, -1 = W
        self.lat_degrees = "33"
        self.lat_decimal = "98113"
        self.lon_degrees = "117"
        self.lon_decimal = "38311"
        
        # Navigation state
        # Fields: 0=lat_sign, 1=lat_deg, 2=lat_dec, 3=lon_sign, 4=lon_deg, 5=lon_dec
        self.current_field = 1
        self.cursor_pos = 0
        self.editing = False
        
        # Buttons
        self.buttons = ['GO', 'CLEAR', 'BACK']
        self.button_selected = -1
        
        # Validation
        self.error_message = None
        
        # Confirm popup: 0=SAVE, 1=CONFIRM, 2=CANCEL
        self.confirm_selection = 1  # Default to CONFIRM
        self.saved_checkmark = False
        self.result_lat = None
        self.result_lon = None
        
        # Shared data
        self.shared_data = None
    
    def set_shared_data(self, data):
        """Receive shared data from state manager"""
        self.shared_data = data
        # Pre-populate with current location
        if data:
            lat = data.get('user_lat', 33.98113)
            lon = data.get('user_lon', -117.38311)
            self.set_coordinates(lat, lon)
    
    def set_coordinates(self, lat, lon):
        """Set coordinate values from floats"""
        self.lat_sign = 1 if lat >= 0 else -1
        self.lon_sign = 1 if lon >= 0 else -1
        
        abs_lat = abs(lat)
        abs_lon = abs(lon)
        
        self.lat_degrees = str(int(abs_lat))
        self.lat_decimal = f"{int((abs_lat % 1) * 100000):05d}"
        
        self.lon_degrees = str(int(abs_lon))
        self.lon_decimal = f"{int((abs_lon % 1) * 100000):05d}"
    
    def get_coordinates(self):
        """Get coordinate values as floats"""
        try:
            lat = float(self.lat_degrees + "." + self.lat_decimal) * self.lat_sign
            lon = float(self.lon_degrees + "." + self.lon_decimal) * self.lon_sign
            return lat, lon
        except ValueError:
            return None, None
    
    def handle_input(self, event):
        """Handle keyboard input"""
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                if self.mode == self.MODE_CONFIRM:
                    self.mode = self.MODE_ENTRY
                    self.saved_checkmark = False
                else:
                    self.next_state = config.STATE_MAIN_MENU
                return True
            elif event.key == pygame.K_UP:
                self.handle_rotary(-1)
                return True
            elif event.key == pygame.K_DOWN:
                self.handle_rotary(1)
                return True
            elif event.key == pygame.K_LEFT:
                self.move_cursor(-1)
                return True
            elif event.key == pygame.K_RIGHT:
                self.move_cursor(1)
                return True
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.handle_rotary_press()
                return True
            # Direct digit entry for testing
            elif event.unicode and event.unicode.isdigit():
                self.insert_digit(event.unicode)
                return True
        return False
    
    def handle_rotary(self, direction):
        """Handle rotary rotation"""
        self.error_message = None
        
        if self.mode == self.MODE_CONFIRM:
            # 0=SAVE, 1=CONFIRM, 2=CANCEL
            self.confirm_selection = (self.confirm_selection + direction) % 3
            return
        
        if self.editing:
            # Change digit or sign
            if self.current_field == 0:  # Lat sign
                self.lat_sign *= -1
            elif self.current_field == 3:  # Lon sign
                self.lon_sign *= -1
            else:
                self.change_digit(direction)
        elif self.button_selected >= 0:
            self.button_selected = (self.button_selected + direction) % len(self.buttons)
        else:
            # Move between fields
            new_field = self.current_field + direction
            if new_field < 0:
                new_field = 0
            elif new_field > 5:
                self.button_selected = 0
            else:
                self.current_field = new_field
                self.cursor_pos = 0
    
    def handle_rotary_press(self):
        """Handle rotary button press"""
        if self.mode == self.MODE_CONFIRM:
            if self.confirm_selection == 0:
                # SAVE
                self._save_destination()
            elif self.confirm_selection == 1:
                # CONFIRM - navigate
                self._do_navigate()
            else:
                # CANCEL
                self.mode = self.MODE_ENTRY
                self.saved_checkmark = False
            return
        
        if self.button_selected >= 0:
            btn = self.buttons[self.button_selected]
            if btn == 'BACK':
                self.next_state = config.STATE_MAIN_MENU
            elif btn == 'CLEAR':
                self.clear_all()
            elif btn == 'GO':
                self._show_confirm()
        elif self.editing:
            self.editing = False
            self.move_cursor(1)
        else:
            self.editing = True
    
    def handle_back_button(self):
        """Handle dedicated back button"""
        if self.mode == self.MODE_CONFIRM:
            self.mode = self.MODE_ENTRY
            self.saved_checkmark = False
            return True
        return False
    
    def move_cursor(self, direction):
        """Move cursor within field"""
        if self.button_selected >= 0:
            if direction < 0:
                self.button_selected = -1
                self.current_field = 5
        else:
            field_len = self.get_field_length()
            new_pos = self.cursor_pos + direction
            
            if new_pos < 0:
                # Move to previous field
                if self.current_field > 0:
                    self.current_field -= 1
                    self.cursor_pos = self.get_field_length() - 1
            elif new_pos >= field_len:
                # Move to next field
                if self.current_field < 5:
                    self.current_field += 1
                    self.cursor_pos = 0
            else:
                self.cursor_pos = new_pos
    
    def get_field_length(self):
        """Get length of current field"""
        if self.current_field in (0, 3):  # Signs
            return 1
        elif self.current_field == 1:  # Lat degrees
            return len(self.lat_degrees) or 2
        elif self.current_field == 2:  # Lat decimal
            return 5
        elif self.current_field == 4:  # Lon degrees
            return len(self.lon_degrees) or 3
        elif self.current_field == 5:  # Lon decimal
            return 5
        return 1
    
    def get_field_value(self):
        """Get current field value"""
        if self.current_field == 1:
            return self.lat_degrees
        elif self.current_field == 2:
            return self.lat_decimal
        elif self.current_field == 4:
            return self.lon_degrees
        elif self.current_field == 5:
            return self.lon_decimal
        return ""
    
    def set_field_value(self, value):
        """Set current field value"""
        if self.current_field == 1:
            self.lat_degrees = value
        elif self.current_field == 2:
            self.lat_decimal = value
        elif self.current_field == 4:
            self.lon_degrees = value
        elif self.current_field == 5:
            self.lon_decimal = value
    
    def change_digit(self, direction):
        """Change digit at cursor position"""
        value = self.get_field_value()
        if not value or self.cursor_pos >= len(value):
            return
        
        digit = int(value[self.cursor_pos])
        new_digit = (digit + direction) % 10
        new_value = value[:self.cursor_pos] + str(new_digit) + value[self.cursor_pos + 1:]
        self.set_field_value(new_value)
    
    def insert_digit(self, digit):
        """Insert digit at cursor (for keyboard testing)"""
        value = self.get_field_value()
        max_len = 5 if self.current_field in (2, 5) else 3
        
        if len(value) < max_len:
            new_value = value[:self.cursor_pos] + digit + value[self.cursor_pos:]
            self.set_field_value(new_value)
            self.cursor_pos += 1
    
    def clear_all(self):
        """Reset to default values"""
        self.lat_degrees = "0"
        self.lat_decimal = "00000"
        self.lon_degrees = "0"
        self.lon_decimal = "00000"
        self.current_field = 1
        self.cursor_pos = 0
        self.error_message = None
    
    def _show_confirm(self):
        """Validate and show confirmation popup"""
        lat, lon = self.get_coordinates()
        
        if lat is None or lon is None:
            self.error_message = "INVALID COORDINATES"
            return
        
        if lat < -90 or lat > 90:
            self.error_message = "LAT MUST BE -90 TO 90"
            return
        
        if lon < -180 or lon > 180:
            self.error_message = "LON MUST BE -180 TO 180"
            return
        
        # Store result and show confirm popup
        self.result_lat = lat
        self.result_lon = lon
        self.confirm_selection = 1  # Default to CONFIRM
        self.saved_checkmark = False
        self.mode = self.MODE_CONFIRM
    
    def _save_destination(self):
        """Save current coordinates to destinations.json"""
        if self.result_lat is None or self.result_lon is None:
            return
        
        dest_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'destinations.json'
        )
        
        # Load existing
        destinations = []
        try:
            if os.path.exists(dest_file):
                with open(dest_file, 'r') as f:
                    destinations = json.load(f)
        except Exception as e:
            print(f"Error loading destinations: {e}")
        
        # Add new - use coordinates as name
        name = f"{self.result_lat:.5f}, {self.result_lon:.5f}"
        
        destinations.append({
            'name': name,
            'lat': self.result_lat,
            'lon': self.result_lon
        })
        
        # Save
        try:
            with open(dest_file, 'w') as f:
                json.dump(destinations, f, indent=2)
            self.saved_checkmark = True
        except Exception as e:
            print(f"Error saving destination: {e}")
    
    def _do_navigate(self):
        """Navigate to the confirmed coordinates"""
        # Set destination and navigate
        self.transition_data = {
            'dest_lat': self.result_lat,
            'dest_lon': self.result_lon,
            'navigating': True,
        }
        self.next_state = config.STATE_GPS_MAP
    
    def render(self):
        """Draw lat/lon entry screen"""
        self.screen.fill(config.COLOR_BG)
        
        # Title
        self.draw_text_centered("SEARCH BY LAT/LON", 60, self.font_large, config.COLOR_BRIGHT)
        self.draw_text_centered("(GLOBAL)", 85, self.font_small, config.COLOR_DIM)
        
        # Latitude row
        lat_y = 160
        self.draw_text_centered("LATITUDE", lat_y - 25, self.font_small, config.COLOR_DIM)
        
        # N/S selector
        sign_text = "N" if self.lat_sign > 0 else "S"
        sign_selected = (self.button_selected < 0 and self.current_field == 0)
        sign_color = config.COLOR_HIGHLIGHT if sign_selected else config.COLOR_TEXT
        if sign_selected and self.editing:
            sign_text = f"[{sign_text}]"
        sign_surface = self.font_large.render(sign_text, True, sign_color)
        self.screen.blit(sign_surface, (80, lat_y))
        
        # Lat degrees
        deg_selected = (self.button_selected < 0 and self.current_field == 1)
        self.draw_coord_field(self.lat_degrees, 120, lat_y, deg_selected, 
                             self.cursor_pos if deg_selected else -1,
                             self.editing and deg_selected)
        
        # Decimal point
        dot = self.font_large.render(".", True, config.COLOR_TEXT)
        self.screen.blit(dot, (200, lat_y))
        
        # Lat decimal
        dec_selected = (self.button_selected < 0 and self.current_field == 2)
        self.draw_coord_field(self.lat_decimal, 220, lat_y, dec_selected,
                             self.cursor_pos if dec_selected else -1,
                             self.editing and dec_selected)
        
        # Longitude row
        lon_y = 260
        self.draw_text_centered("LONGITUDE", lon_y - 25, self.font_small, config.COLOR_DIM)
        
        # E/W selector
        sign_text = "E" if self.lon_sign > 0 else "W"
        sign_selected = (self.button_selected < 0 and self.current_field == 3)
        sign_color = config.COLOR_HIGHLIGHT if sign_selected else config.COLOR_TEXT
        if sign_selected and self.editing:
            sign_text = f"[{sign_text}]"
        sign_surface = self.font_large.render(sign_text, True, sign_color)
        self.screen.blit(sign_surface, (80, lon_y))
        
        # Lon degrees
        deg_selected = (self.button_selected < 0 and self.current_field == 4)
        self.draw_coord_field(self.lon_degrees, 120, lon_y, deg_selected,
                             self.cursor_pos if deg_selected else -1,
                             self.editing and deg_selected)
        
        # Decimal point
        self.screen.blit(dot, (200, lon_y))
        
        # Lon decimal
        dec_selected = (self.button_selected < 0 and self.current_field == 5)
        self.draw_coord_field(self.lon_decimal, 220, lon_y, dec_selected,
                             self.cursor_pos if dec_selected else -1,
                             self.editing and dec_selected)
        
        # Error message
        if self.error_message:
            self.draw_text_centered(self.error_message, 330, self.font_small, config.COLOR_ALERT)
        
        # Buttons
        button_y = 380
        button_spacing = 90
        start_x = self.center_x - button_spacing
        
        for i, btn in enumerate(self.buttons):
            x = start_x + (i * button_spacing)
            selected = (self.button_selected == i)
            self.draw_button(btn, x, button_y, 70, 25, selected)
        
        # Instructions
        if self.editing:
            self.draw_text_centered("ROTATE: CHANGE  PRESS: NEXT", 420, self.font_small, config.COLOR_DIM)
        else:
            self.draw_text_centered("ROTATE: SELECT  PRESS: EDIT", 420, self.font_small, config.COLOR_DIM)
        
        # Confirm popup
        if self.mode == self.MODE_CONFIRM:
            self._draw_confirm_popup()
        
        self.apply_crt_effects()
        self.draw_round_mask()
    
    def draw_coord_field(self, value, x, y, selected, cursor_pos, editing):
        """Draw a coordinate field with optional cursor"""
        color = config.COLOR_HIGHLIGHT if selected else config.COLOR_TEXT
        
        display = ""
        for i, ch in enumerate(value):
            if editing and i == cursor_pos:
                display += f"[{ch}]"
            elif not editing and selected and i == cursor_pos:
                display += f"_{ch}"
            else:
                display += ch
        
        if not editing and selected and cursor_pos >= len(value):
            display += "_"
        
        surface = self.font_large.render(display, True, color)
        self.screen.blit(surface, (x, y))
    
    def _draw_confirm_popup(self):
        """Draw confirmation popup with SAVE option"""
        popup_w, popup_h = 280, 200
        popup_x = self.center_x - popup_w // 2
        popup_y = self.center_y - popup_h // 2
        
        pygame.draw.rect(self.screen, config.COLOR_BG, (popup_x, popup_y, popup_w, popup_h))
        pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (popup_x, popup_y, popup_w, popup_h), 2)
        
        # Title
        title = self.font_medium.render("CONFIRM DESTINATION", True, config.COLOR_BRIGHT)
        self.screen.blit(title, title.get_rect(center=(self.center_x, popup_y + 18)))
        
        pygame.draw.line(self.screen, config.COLOR_DIM,
                        (popup_x + 10, popup_y + 35), (popup_x + popup_w - 10, popup_y + 35), 1)
        
        # Coordinates
        if self.result_lat is not None and self.result_lon is not None:
            lat_text = f"LAT: {self.result_lat:.5f}"
            lat_surface = self.font_large.render(lat_text, True, config.COLOR_HIGHLIGHT)
            self.screen.blit(lat_surface, lat_surface.get_rect(center=(self.center_x, popup_y + 65)))
            
            lon_text = f"LON: {self.result_lon:.5f}"
            lon_surface = self.font_large.render(lon_text, True, config.COLOR_HIGHLIGHT)
            self.screen.blit(lon_surface, lon_surface.get_rect(center=(self.center_x, popup_y + 95)))
        
        # Three buttons: SAVE, CONFIRM, CANCEL
        btn_y = popup_y + 145
        btn_spacing = 80
        btn_start_x = self.center_x - btn_spacing
        
        # SAVE button (with checkmark if saved)
        if self.saved_checkmark:
            save_text = "SAVED [OK]"
            save_color = config.COLOR_TEXT
        elif self.confirm_selection == 0:
            save_text = "> SAVE <"
            save_color = config.COLOR_HIGHLIGHT
        else:
            save_text = "SAVE"
            save_color = config.COLOR_DIM
        save_surface = self.font_medium.render(save_text, True, save_color)
        self.screen.blit(save_surface, save_surface.get_rect(center=(btn_start_x, btn_y)))
        
        # CONFIRM button
        confirm_color = config.COLOR_HIGHLIGHT if self.confirm_selection == 1 else config.COLOR_DIM
        confirm_text = "> CONFIRM <" if self.confirm_selection == 1 else "CONFIRM"
        confirm_surface = self.font_medium.render(confirm_text, True, confirm_color)
        self.screen.blit(confirm_surface, confirm_surface.get_rect(center=(self.center_x, btn_y)))
        
        # CANCEL button
        cancel_color = config.COLOR_HIGHLIGHT if self.confirm_selection == 2 else config.COLOR_DIM
        cancel_text = "> CANCEL <" if self.confirm_selection == 2 else "CANCEL"
        cancel_surface = self.font_medium.render(cancel_text, True, cancel_color)
        self.screen.blit(cancel_surface, cancel_surface.get_rect(center=(btn_start_x + btn_spacing * 2, btn_y)))
        
        inst = self.font_small.render("ROTATE: SELECT  PRESS: CONFIRM", True, config.COLOR_DIM)
        self.screen.blit(inst, inst.get_rect(center=(self.center_x, popup_y + 175)))
