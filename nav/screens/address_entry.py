"""
Address Entry Screen (ZIP Required)
Search destination by USA address using TIGER interpolated geocoding
ZIP is required - city auto-populates from ZIP lookup

Supports two modes:
  - 'navigation' (default): Sets destination and goes to GPS map
  - 'location_override': Sets user location override and returns to settings
"""
import pygame
import threading
import json
import os

try:
    from .. import config
    from .base_screen import BaseScreen
    from ..database import TigerGeocoder
except ImportError:
    import config
    from base_screen import BaseScreen
    from database import TigerGeocoder

# All 50 US states + DC
US_STATES = [
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'DC', 'FL',
    'GA', 'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME',
    'MD', 'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH',
    'NJ', 'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI',
    'SC', 'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY'
]


class AddressEntryScreen(BaseScreen):
    """Address entry with ZIP required, city auto-populated"""
    
    MODE_ENTRY = 'entry'
    MODE_STREET_SUGGEST = 'street_suggest'
    MODE_CITY_LOOKUP = 'city_lookup'
    MODE_CONFIRM = 'confirm'
    
    def __init__(self, screen):
        super().__init__(screen)
        
        self.mode = self.MODE_ENTRY
        
        # Entry mode: 'navigation' (default) or 'location_override'
        self.entry_mode = 'navigation'
        
        self.fields = ['STATE', 'ZIP', 'NUMBER', 'STREET']
        self.current_field = 0
        
        self.state_index = 4  # Default CA
        self.selected_state = US_STATES[self.state_index]
        
        self.zip_code = ''
        self.zip_editing = False
        self.zip_digit = 0
        
        self.city_name = ''
        
        self.street_number = ''
        self.number_editing = False
        self.current_digit = 0
        
        self.street_name = ''
        self.street_editing = False
        self.street_char_index = 0
        self.charset = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
        
        self.street_suggestions = []
        self.street_suggest_index = 0
        
        # City lookup state
        self.city_search_text = ''
        self.city_search_editing = False
        self.city_search_char_index = 0
        self.city_search_action = 0
        self.city_lookup_results = []
        self.city_lookup_index = 0
        self.city_lookup_on_results = False
        self.city_zip_results = []
        self.city_zip_index = 0
        self.city_lookup_stage = 'search'
        self.city_lookup_on_back = False
        
        self.field_action = 0
        self.city_button_selected = False
        
        self.result_lat = None
        self.result_lon = None
        self.result_address = None
        self.result_confidence = None
        
        # Confirm popup: 0=SAVE, 1=CONFIRM, 2=CANCEL
        self.confirm_selection = 1  # Default to CONFIRM
        self.saved_checkmark = False
        
        self.buttons = ['SEARCH', 'BACK']
        self.button_selected = -1
        
        self.search_error = None
        self.status_message = None
        self.loading = False
        
        self.shared_data = None
        
        # config.TIGER_DB is absolute and directory-independent
        self.db_path = getattr(config, 'TIGER_DB', None)
        if not self.db_path:
            module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            self.db_path = os.path.join(module_dir, 'database', 'atlas_tiger_addr.sqlite')
        
        self._geocoder = None
    
    @property
    def geocoder(self):
        if self._geocoder is None:
            try:
                self._geocoder = TigerGeocoder(self.db_path)
            except Exception as e:
                print(f"Failed to load geocoder: {e}")
        return self._geocoder
    
    def set_shared_data(self, data):
        self.shared_data = data
        # Check if we're in location override mode
        if data and data.get('_address_entry_mode') == 'location_override':
            self.entry_mode = 'location_override'
            # Clear the flag so it doesn't persist
            data['_address_entry_mode'] = None
        else:
            self.entry_mode = 'navigation'
    
    def lookup_city_from_zip(self):
        if len(self.zip_code) == 5 and self.geocoder:
            city = self.geocoder.get_city_for_zip(self.zip_code)
            if city:
                self.city_name = city
            else:
                self.city_name = '(UNKNOWN ZIP)'
    
    def open_city_lookup(self):
        self.mode = self.MODE_CITY_LOOKUP
        self.city_search_text = ''
        self.city_search_editing = False
        self.city_search_char_index = 0
        self.city_search_action = 0
        self.city_lookup_results = []
        self.city_lookup_on_results = False
        self.city_zip_results = []
        self.city_zip_index = 0
        self.city_lookup_stage = 'search'
        self.city_button_selected = False
        self.city_lookup_on_back = False
    
    def search_cities_in_db(self):
        if len(self.city_search_text.strip()) < 2 or not self.geocoder:
            return
        results = self.geocoder.search_cities(self.city_search_text, self.selected_state, limit=15)
        self.city_lookup_results = results
        self.city_lookup_index = 0
        self.city_search_editing = False
        if results:
            self.city_lookup_on_results = True
    
    def select_city_from_lookup(self):
        if not self.city_lookup_results:
            return
        city_name, zip_count = self.city_lookup_results[self.city_lookup_index]
        self.city_zip_results = self.geocoder.get_zips_for_city(city_name, self.selected_state)
        self.city_zip_index = 0
        self.city_lookup_stage = 'zips'
        self.city_lookup_on_back = False
        self.city_lookup_on_results = False
    
    def select_zip_from_lookup(self):
        if not self.city_zip_results:
            return
        selected_zip = self.city_zip_results[self.city_zip_index]
        self.zip_code = selected_zip
        self.lookup_city_from_zip()
        self.mode = self.MODE_ENTRY
        self.current_field = 2
        self.field_action = 0
        self.city_button_selected = False
    
    def load_street_suggestions(self):
        if len(self.street_name.strip()) < 2 or not self.geocoder:
            return
        if len(self.zip_code) < 5:
            self.search_error = "ENTER ZIP CODE FIRST"
            return
        self.loading = True
        self.status_message = "SEARCHING STREETS..."
        
        def load_thread():
            try:
                results = self.geocoder.search_streets(
                    self.street_name, self.selected_state,
                    zip_code=self.zip_code, limit=20
                )
                self.street_suggestions = []
                seen = set()
                for street_name, zip_code, lat, lon in results:
                    key = f"{street_name}_{zip_code}"
                    if key not in seen:
                        seen.add(key)
                        display = f"{street_name} ({zip_code})" if zip_code else street_name
                        self.street_suggestions.append((display, street_name, zip_code, lat, lon))
                self.street_suggest_index = 0
                if self.street_suggestions:
                    self.mode = self.MODE_STREET_SUGGEST
                else:
                    self.search_error = "NO STREETS FOUND IN ZIP"
            except Exception as e:
                print(f"Street search error: {e}")
                self.search_error = "SEARCH ERROR"
            self.loading = False
            self.status_message = None
        
        threading.Thread(target=load_thread, daemon=True).start()
    
    def select_street(self):
        if not self.street_suggestions:
            return
        display, street_name, zip_code, lat, lon = self.street_suggestions[self.street_suggest_index]
        self.street_name = street_name
        self.result_lat = lat
        self.result_lon = lon
        parts = []
        if self.street_number:
            parts.append(self.street_number)
        parts.append(street_name)
        if self.city_name and self.city_name != '(UNKNOWN ZIP)':
            parts.append(self.city_name)
        parts.append(self.zip_code)
        parts.append(self.selected_state)
        self.result_address = ', '.join(parts)
        self.result_confidence = 'street_match'
        self.confirm_selection = 1  # Default to CONFIRM
        self.saved_checkmark = False
        self.mode = self.MODE_CONFIRM
    
    def do_search(self):
        if len(self.zip_code) < 5:
            self.search_error = "ZIP CODE REQUIRED"
            return
        if not self.street_name.strip():
            self.search_error = "ENTER STREET NAME"
            return
        if not self.geocoder:
            self.search_error = "GEOCODER NOT AVAILABLE"
            return
        self.loading = True
        self.status_message = "SEARCHING..."
        self.search_error = None
        
        def search_thread():
            try:
                address = self.street_name.strip()
                if self.street_number:
                    address = f"{self.street_number} {address}"
                result = self.geocoder.geocode(
                    street=address, state=self.selected_state,
                    zip_code=self.zip_code, radius_km=100
                )
                if result:
                    lat, lon, matched_address, confidence = result
                    self.result_lat = lat
                    self.result_lon = lon
                    self.result_address = matched_address
                    self.result_confidence = confidence
                    self.confirm_selection = 1  # Default to CONFIRM
                    self.saved_checkmark = False
                    self.mode = self.MODE_CONFIRM
                else:
                    self.search_error = "ADDRESS NOT FOUND"
            except Exception as e:
                self.search_error = f"ERROR: {str(e)[:20]}"
            self.loading = False
            self.status_message = None
        
        threading.Thread(target=search_thread, daemon=True).start()
    
    def _save_destination(self):
        """Save current result to destinations.json"""
        if not self.result_lat or not self.result_lon:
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
        
        # Add new - use address as name
        name = self.result_address if self.result_address else f"{self.result_lat:.5f}, {self.result_lon:.5f}"
        # Truncate long names
        if len(name) > 30:
            name = name[:27] + "..."
        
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
    
    def confirm_result(self):
        """Confirm the result - behavior depends on entry mode"""
        if self.entry_mode == 'location_override':
            # Return to settings with override location
            if self.shared_data:
                self.shared_data['_location_override_pending'] = True
                self.shared_data['override_lat'] = self.result_lat
                self.shared_data['override_lon'] = self.result_lon
                self.shared_data['override_address'] = self.result_address
            self.transition_data = {
                '_location_override_pending': True,
                'override_lat': self.result_lat,
                'override_lon': self.result_lon,
                'override_address': self.result_address,
            }
            self.next_state = config.STATE_SETTINGS
        else:
            # Normal navigation mode - go to GPS map
            if self.shared_data:
                self.shared_data['dest_lat'] = self.result_lat
                self.shared_data['dest_lon'] = self.result_lon
                self.shared_data['navigating'] = True
            self.transition_data = {
                'dest_lat': self.result_lat,
                'dest_lon': self.result_lon,
                'navigating': True,
            }
            self.next_state = config.STATE_GPS_MAP
    
    def handle_rotary(self, direction):
        self.search_error = None
        
        if self.mode == self.MODE_CONFIRM:
            # 0=SAVE, 1=CONFIRM, 2=CANCEL
            self.confirm_selection = (self.confirm_selection + direction) % 3
            return
        
        if self.mode == self.MODE_CITY_LOOKUP:
            self._handle_city_lookup_rotate(direction)
            return
        
        if self.mode == self.MODE_STREET_SUGGEST:
            if self.street_suggestions:
                self.street_suggest_index = (self.street_suggest_index + direction) % len(self.street_suggestions)
            return
        
        if self.button_selected >= 0:
            new_sel = self.button_selected + direction
            if new_sel < 0:
                self.button_selected = -1
                self.current_field = 3
                self.field_action = 0
                self.city_button_selected = False
            elif new_sel >= len(self.buttons):
                self.button_selected = len(self.buttons) - 1
            else:
                self.button_selected = new_sel
            return
        
        if self.is_editing():
            self._handle_edit_rotate(direction)
        else:
            self._handle_field_navigate(direction)
    
    def _handle_city_lookup_rotate(self, direction):
        if self.city_lookup_on_back:
            if direction < 0:
                self.city_lookup_on_back = False
                if self.city_lookup_stage == 'zips' and self.city_zip_results:
                    self.city_zip_index = len(self.city_zip_results) - 1
                elif self.city_lookup_on_results and self.city_lookup_results:
                    self.city_lookup_index = len(self.city_lookup_results) - 1
                else:
                    self.city_lookup_on_results = False
                    self.city_search_action = 2
            return
        
        if self.city_lookup_stage == 'search':
            if self.city_lookup_on_results:
                if self.city_lookup_results:
                    new_idx = self.city_lookup_index + direction
                    if new_idx < 0:
                        self.city_lookup_on_results = False
                        self.city_search_action = 2
                    elif new_idx >= len(self.city_lookup_results):
                        self.city_lookup_on_back = True
                    else:
                        self.city_lookup_index = new_idx
                else:
                    if direction > 0:
                        self.city_lookup_on_back = True
                    else:
                        self.city_lookup_on_results = False
                        self.city_search_action = 2
            elif self.city_search_editing:
                self.city_search_char_index = (self.city_search_char_index + direction) % len(self.charset)
            else:
                new_action = self.city_search_action + direction
                if new_action < 0:
                    self.city_search_action = 0
                elif new_action > 2:
                    if self.city_lookup_results:
                        self.city_lookup_on_results = True
                        self.city_lookup_index = 0
                    else:
                        self.city_lookup_on_back = True
                else:
                    self.city_search_action = new_action
        else:
            if self.city_zip_results:
                new_idx = self.city_zip_index + direction
                if new_idx < 0:
                    self.city_zip_index = 0
                elif new_idx >= len(self.city_zip_results):
                    self.city_lookup_on_back = True
                else:
                    self.city_zip_index = new_idx
    
    def _handle_edit_rotate(self, direction):
        if self.current_field == 1:
            self.zip_digit = (self.zip_digit + direction) % 10
        elif self.current_field == 2:
            self.current_digit = (self.current_digit + direction) % 10
        elif self.current_field == 3:
            self.street_char_index = (self.street_char_index + direction) % len(self.charset)
    
    def _handle_field_navigate(self, direction):
        if self.city_button_selected:
            if direction > 0:
                self.city_button_selected = False
                self.current_field = 2
                self.field_action = 0
            else:
                self.city_button_selected = False
                self.current_field = 1
                self.field_action = 2
            return
        
        if self.current_field == 0:
            self.state_index = (self.state_index + direction) % len(US_STATES)
            self.selected_state = US_STATES[self.state_index]
            return
        
        new_action = self.field_action + direction
        if new_action < 0:
            if self.current_field == 2:
                self.city_button_selected = True
                self.field_action = 0
            elif self.current_field > 0:
                self.current_field -= 1
                self.field_action = 2 if self.current_field > 0 else 0
        elif new_action > 2:
            if self.current_field == 1:
                self.city_button_selected = True
                self.field_action = 0
            elif self.current_field < 3:
                self.current_field += 1
                self.field_action = 0
            else:
                self.button_selected = 0
                self.city_button_selected = False
        else:
            self.field_action = new_action
    
    def is_editing(self):
        return self.zip_editing or self.number_editing or self.street_editing
    
    def handle_rotary_press(self):
        if self.mode == self.MODE_CONFIRM:
            if self.confirm_selection == 0:
                # SAVE
                self._save_destination()
            elif self.confirm_selection == 1:
                # CONFIRM - navigate
                self.confirm_result()
            else:
                # CANCEL
                self.mode = self.MODE_ENTRY
                self.saved_checkmark = False
            return
        
        if self.mode == self.MODE_CITY_LOOKUP:
            self._handle_city_lookup_press()
            return
        
        if self.mode == self.MODE_STREET_SUGGEST:
            self.select_street()
            return
        
        if self.button_selected >= 0:
            btn = self.buttons[self.button_selected]
            if btn == 'BACK':
                self._handle_back()
            elif btn == 'SEARCH':
                self.do_search()
            return
        
        if self.field_action == 1:
            self._do_backspace()
            return
        elif self.field_action == 2:
            self._do_clear()
            return
        
        if self.city_button_selected:
            self.open_city_lookup()
            return
        
        self._handle_field_press()
    
    def _handle_city_lookup_press(self):
        if self.city_lookup_on_back:
            if self.city_lookup_stage == 'zips':
                self.city_lookup_stage = 'search'
                self.city_lookup_on_results = True if self.city_lookup_results else False
                self.city_lookup_on_back = False
            else:
                self.mode = self.MODE_ENTRY
                self.city_button_selected = True
                self.city_lookup_on_back = False
            return
        
        if self.city_lookup_stage == 'search':
            if self.city_lookup_on_results:
                self.select_city_from_lookup()
                return
            
            if self.city_search_action == 1:
                if self.city_search_text:
                    self.city_search_text = self.city_search_text[:-1]
                    self.city_lookup_results = []
                    self.city_lookup_on_results = False
            elif self.city_search_action == 2:
                self.city_search_text = ''
                self.city_lookup_results = []
                self.city_lookup_on_results = False
                self.city_search_editing = False
            elif self.city_search_action == 0:
                if self.city_search_editing:
                    char = self.charset[self.city_search_char_index]
                    self.city_search_text += char
                    self.city_search_char_index = 0
                    if len(self.city_search_text.strip()) >= 2:
                        self.search_cities_in_db()
                else:
                    self.city_search_editing = True
                    self.city_search_char_index = 0
        else:
            self.select_zip_from_lookup()
    
    def _handle_field_press(self):
        if self.current_field == 0:
            self.current_field = 1
            self.field_action = 0
        elif self.current_field == 1:
            if self.zip_editing:
                self.zip_code += str(self.zip_digit)
                self.zip_digit = 0
                self.zip_editing = False
                if len(self.zip_code) >= 5:
                    self.lookup_city_from_zip()
                    self.current_field = 2
                    self.field_action = 0
            else:
                if len(self.zip_code) < 5:
                    self.zip_editing = True
                    self.zip_digit = 0
                else:
                    self.current_field = 2
                    self.field_action = 0
        elif self.current_field == 2:
            if self.number_editing:
                self.street_number += str(self.current_digit)
                self.current_digit = 0
                self.number_editing = False
            else:
                if len(self.street_number) < 6:
                    self.number_editing = True
                    self.current_digit = 0
                else:
                    self.current_field = 3
                    self.field_action = 0
        elif self.current_field == 3:
            if self.street_editing:
                char = self.charset[self.street_char_index]
                self.street_name += char
                self.street_char_index = 0
                self.street_editing = False
                if len(self.street_name.strip()) >= 2:
                    self.load_street_suggestions()
            else:
                self.street_editing = True
                self.street_char_index = 0
    
    def _do_backspace(self):
        if self.current_field == 1:
            if self.zip_code:
                self.zip_code = self.zip_code[:-1]
                self.city_name = ''
            self.zip_editing = False
        elif self.current_field == 2:
            if self.street_number:
                self.street_number = self.street_number[:-1]
            self.number_editing = False
        elif self.current_field == 3:
            if self.street_name:
                self.street_name = self.street_name[:-1]
            self.street_editing = False
    
    def _do_clear(self):
        if self.current_field == 1:
            self.zip_code = ''
            self.zip_editing = False
            self.city_name = ''
        elif self.current_field == 2:
            self.street_number = ''
            self.number_editing = False
        elif self.current_field == 3:
            self.street_name = ''
            self.street_editing = False
            self.street_suggestions = []
    
    def _handle_back(self):
        """Handle back - return to appropriate screen based on mode"""
        if self.entry_mode == 'location_override':
            self.next_state = config.STATE_SETTINGS
        else:
            self.next_state = config.STATE_MAIN_MENU
    
    def handle_back_button(self):
        if self.mode == self.MODE_CONFIRM:
            self.mode = self.MODE_ENTRY
            self.saved_checkmark = False
            return True
        elif self.mode == self.MODE_CITY_LOOKUP:
            if self.city_lookup_stage == 'zips':
                self.city_lookup_stage = 'search'
                self.city_lookup_on_results = True if self.city_lookup_results else False
                self.city_lookup_on_back = False
            else:
                self.mode = self.MODE_ENTRY
                self.city_button_selected = True
                self.city_lookup_on_back = False
            return True
        elif self.mode == self.MODE_STREET_SUGGEST:
            self.mode = self.MODE_ENTRY
            self.street_suggestions = []
            return True
        else:
            self._handle_back()
            return True
    
    def render(self):
        self.screen.fill(config.COLOR_BG)
        
        # Title changes based on mode
        if self.entry_mode == 'location_override':
            self.draw_text_centered("SET USER LOCATION", 100, self.font_large, config.COLOR_BRIGHT)
        else:
            self.draw_text_centered("SEARCH BY ADDRESS", 100, self.font_large, config.COLOR_BRIGHT)
        
        y_start = 130
        row_height = 48
        
        self._draw_state_row(y_start)
        self._draw_digit_field("ZIP:", self.zip_code, y_start + row_height, 1, 5,
                               self.zip_editing, self.zip_digit, "(REQUIRED)")
        self._draw_city_display(y_start + row_height * 2)
        self._draw_digit_field("NUMBER:", self.street_number, y_start + row_height * 3, 2, 6,
                               self.number_editing, self.current_digit, "(OPTIONAL)")
        self._draw_text_field("STREET:", self.street_name, y_start + row_height * 4, 3, 20,
                              self.street_editing, self.charset[self.street_char_index])
        
        msg_y = y_start + row_height * 5 + 5
        if self.search_error:
            self.draw_text_centered(self.search_error, msg_y, self.font_small, config.COLOR_ALERT)
        elif self.status_message:
            self.draw_text_centered(self.status_message, msg_y, self.font_small, config.COLOR_DIM)
        
        button_y = 410
        button_spacing = 120
        start_x = self.center_x - button_spacing // 2
        for i, btn in enumerate(self.buttons):
            x = start_x + (i * button_spacing)
            selected = (self.mode == self.MODE_ENTRY and self.button_selected == i)
            self.draw_button(btn, x, button_y, 80, 28, selected)
        
        if self.mode == self.MODE_CITY_LOOKUP:
            self._draw_city_lookup_popup()
        elif self.mode == self.MODE_STREET_SUGGEST:
            self._draw_street_popup()
        elif self.mode == self.MODE_CONFIRM:
            self._draw_confirm_popup()
        
        self.apply_crt_effects()
        self.draw_round_mask()
    
    def _draw_state_row(self, y):
        is_selected = (self.mode == self.MODE_ENTRY and self.button_selected < 0 and self.current_field == 0)
        color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_TEXT
        label = self.font_small.render("STATE:", True, config.COLOR_DIM)
        self.screen.blit(label, (50, y))
        display = f"< {self.selected_state} >" if is_selected else self.selected_state
        surface = self.font_large.render(display, True, color)
        self.screen.blit(surface, (120, y - 5))
    
    def _draw_city_display(self, y):
        label = self.font_small.render("CITY:", True, config.COLOR_DIM)
        self.screen.blit(label, (50, y))
        if self.city_name:
            display = self.city_name
            color = config.COLOR_DIM
        else:
            display = "(ENTER ZIP ABOVE)"
            color = config.COLOR_FAINT
        surface = self.font_medium.render(display, True, color)
        self.screen.blit(surface, (120, y))
        btn_color = config.COLOR_HIGHLIGHT if self.city_button_selected else config.COLOR_DIM
        btn_text = "> ZIP DB <" if self.city_button_selected else "ZIP DB"
        btn_surface = self.font_small.render(btn_text, True, btn_color)
        self.screen.blit(btn_surface, (320, y))
    
    def _draw_digit_field(self, label, value, y, field_idx, max_len, editing, digit, hint):
        is_current = (self.mode == self.MODE_ENTRY and self.button_selected < 0 and self.current_field == field_idx)
        label_surface = self.font_small.render(label, True, config.COLOR_DIM)
        self.screen.blit(label_surface, (50, y))
        if editing:
            display = value + f"[{digit}]"
        elif is_current and self.field_action == 0:
            display = value + "_" if len(value) < max_len else value
        else:
            display = value if value else hint
        val_color = config.COLOR_HIGHLIGHT if (is_current and self.field_action == 0) else config.COLOR_TEXT
        if not value and not editing:
            val_color = config.COLOR_DIM
        val_surface = self.font_medium.render(display, True, val_color)
        self.screen.blit(val_surface, (120, y))
        bs_color = config.COLOR_HIGHLIGHT if (is_current and self.field_action == 1) else config.COLOR_DIM
        self.screen.blit(self.font_small.render("DEL", True, bs_color), (320, y))
        clr_color = config.COLOR_HIGHLIGHT if (is_current and self.field_action == 2) else config.COLOR_DIM
        self.screen.blit(self.font_small.render("CLR", True, clr_color), (365, y))
    
    def _draw_text_field(self, label, value, y, field_idx, max_len, editing, current_char):
        is_current = (self.mode == self.MODE_ENTRY and self.button_selected < 0 and self.current_field == field_idx)
        label_surface = self.font_small.render(label, True, config.COLOR_DIM)
        self.screen.blit(label_surface, (50, y))
        if editing:
            char_display = '_' if current_char == ' ' else current_char
            display = value + f"[{char_display}]"
        elif is_current and self.field_action == 0:
            display = value + "_" if len(value) < max_len else value
        else:
            display = value if value else ""
        if len(display) > 14:
            display = "..." + display[-11:]
        val_color = config.COLOR_HIGHLIGHT if (is_current and self.field_action == 0) else config.COLOR_TEXT
        if not value and not editing:
            val_color = config.COLOR_DIM
        val_surface = self.font_medium.render(display, True, val_color)
        self.screen.blit(val_surface, (120, y))
        bs_color = config.COLOR_HIGHLIGHT if (is_current and self.field_action == 1) else config.COLOR_DIM
        self.screen.blit(self.font_small.render("DEL", True, bs_color), (320, y))
        clr_color = config.COLOR_HIGHLIGHT if (is_current and self.field_action == 2) else config.COLOR_DIM
        self.screen.blit(self.font_small.render("CLR", True, clr_color), (365, y))
    
    def _draw_city_lookup_popup(self):
        popup_w, popup_h = 320, 280
        popup_x = self.center_x - popup_w // 2
        popup_y = self.center_y - popup_h // 2
        
        pygame.draw.rect(self.screen, config.COLOR_BG, (popup_x, popup_y, popup_w, popup_h))
        pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (popup_x, popup_y, popup_w, popup_h), 2)
        
        title = self.font_medium.render("ZIP DATABASE", True, config.COLOR_BRIGHT)
        self.screen.blit(title, title.get_rect(center=(self.center_x, popup_y + 18)))
        
        pygame.draw.line(self.screen, config.COLOR_DIM,
                        (popup_x + 10, popup_y + 35), (popup_x + popup_w - 10, popup_y + 35), 1)
        
        if self.city_lookup_stage == 'search':
            state_text = f"STATE: {self.selected_state}"
            state_surface = self.font_small.render(state_text, True, config.COLOR_DIM)
            self.screen.blit(state_surface, state_surface.get_rect(center=(self.center_x, popup_y + 50)))
            
            input_y = popup_y + 75
            in_input_area = not self.city_lookup_on_results and not self.city_lookup_on_back
            
            label_surface = self.font_small.render("CITY:", True, config.COLOR_DIM)
            self.screen.blit(label_surface, (popup_x + 20, input_y))
            
            if self.city_search_editing:
                char = self.charset[self.city_search_char_index]
                char_display = '_' if char == ' ' else char
                search_display = self.city_search_text + f"[{char_display}]"
            elif in_input_area and self.city_search_action == 0:
                search_display = self.city_search_text + "_"
            else:
                search_display = self.city_search_text if self.city_search_text else ""
            
            input_selected = in_input_area and self.city_search_action == 0
            search_color = config.COLOR_HIGHLIGHT if input_selected else config.COLOR_TEXT
            if not self.city_search_text and not self.city_search_editing:
                search_color = config.COLOR_DIM
            search_surface = self.font_medium.render(search_display[:12], True, search_color)
            self.screen.blit(search_surface, (popup_x + 70, input_y))
            
            del_selected = in_input_area and self.city_search_action == 1
            del_color = config.COLOR_HIGHLIGHT if del_selected else config.COLOR_DIM
            del_text = ">DEL<" if del_selected else "DEL"
            self.screen.blit(self.font_small.render(del_text, True, del_color), (popup_x + 220, input_y))
            
            clr_selected = in_input_area and self.city_search_action == 2
            clr_color = config.COLOR_HIGHLIGHT if clr_selected else config.COLOR_DIM
            clr_text = ">CLR<" if clr_selected else "CLR"
            self.screen.blit(self.font_small.render(clr_text, True, clr_color), (popup_x + 265, input_y))
            
            if self.city_lookup_results:
                city_name, zip_count = self.city_lookup_results[self.city_lookup_index]
                result_selected = self.city_lookup_on_results and not self.city_lookup_on_back
                result_color = config.COLOR_HIGHLIGHT if result_selected else config.COLOR_TEXT
                result_surface = self.font_large.render(city_name[:18], True, result_color)
                self.screen.blit(result_surface, result_surface.get_rect(center=(self.center_x, popup_y + 125)))
                count_text = f"({zip_count} ZIP codes)"
                count_surface = self.font_small.render(count_text, True, config.COLOR_DIM)
                self.screen.blit(count_surface, count_surface.get_rect(center=(self.center_x, popup_y + 150)))
                nav_text = f"< {self.city_lookup_index + 1} / {len(self.city_lookup_results)} >"
                nav_surface = self.font_medium.render(nav_text, True, config.COLOR_TEXT)
                self.screen.blit(nav_surface, nav_surface.get_rect(center=(self.center_x, popup_y + 175)))
                inst = "PRESS: VIEW ZIPS"
            elif self.city_search_text and len(self.city_search_text.strip()) >= 2:
                no_results = self.font_medium.render("NO CITIES FOUND", True, config.COLOR_ALERT)
                self.screen.blit(no_results, no_results.get_rect(center=(self.center_x, popup_y + 140)))
                inst = "ROTATE: NAV  PRESS: SELECT"
            else:
                hint = self.font_small.render("TYPE 2+ LETTERS TO SEARCH", True, config.COLOR_FAINT)
                self.screen.blit(hint, hint.get_rect(center=(self.center_x, popup_y + 140)))
                inst = "ROTATE: NAV  PRESS: SELECT"
        else:
            city_name, _ = self.city_lookup_results[self.city_lookup_index]
            city_surface = self.font_medium.render(city_name, True, config.COLOR_TEXT)
            self.screen.blit(city_surface, city_surface.get_rect(center=(self.center_x, popup_y + 55)))
            
            if self.city_zip_results:
                zip_code = self.city_zip_results[self.city_zip_index]
                zip_selected = not self.city_lookup_on_back
                zip_color = config.COLOR_HIGHLIGHT if zip_selected else config.COLOR_TEXT
                zip_surface = self.font_large.render(zip_code, True, zip_color)
                self.screen.blit(zip_surface, zip_surface.get_rect(center=(self.center_x, popup_y + 110)))
                nav_text = f"< {self.city_zip_index + 1} / {len(self.city_zip_results)} >"
                nav_surface = self.font_medium.render(nav_text, True, config.COLOR_TEXT)
                self.screen.blit(nav_surface, nav_surface.get_rect(center=(self.center_x, popup_y + 155)))
            inst = "PRESS: SELECT ZIP"
        
        inst_surface = self.font_small.render(inst, True, config.COLOR_DIM)
        self.screen.blit(inst_surface, inst_surface.get_rect(center=(self.center_x, popup_y + 220)))
        
        back_color = config.COLOR_HIGHLIGHT if self.city_lookup_on_back else config.COLOR_DIM
        back_text = "> BACK <" if self.city_lookup_on_back else "BACK"
        back_surface = self.font_medium.render(back_text, True, back_color)
        self.screen.blit(back_surface, back_surface.get_rect(center=(self.center_x, popup_y + 250)))
    
    def _draw_street_popup(self):
        popup_w, popup_h = 320, 260
        popup_x = self.center_x - popup_w // 2
        popup_y = self.center_y - popup_h // 2
        
        pygame.draw.rect(self.screen, config.COLOR_BG, (popup_x, popup_y, popup_w, popup_h))
        pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (popup_x, popup_y, popup_w, popup_h), 2)
        
        title = self.font_medium.render("SELECT STREET", True, config.COLOR_BRIGHT)
        self.screen.blit(title, title.get_rect(center=(self.center_x, popup_y + 18)))
        
        pygame.draw.line(self.screen, config.COLOR_DIM,
                        (popup_x + 10, popup_y + 35), (popup_x + popup_w - 10, popup_y + 35), 1)
        
        if self.street_suggestions:
            display, name, zip_code, lat, lon = self.street_suggestions[self.street_suggest_index]
            name_surface = self.font_large.render(name[:20], True, config.COLOR_HIGHLIGHT)
            self.screen.blit(name_surface, name_surface.get_rect(center=(self.center_x, popup_y + 65)))
            if zip_code:
                zip_surface = self.font_medium.render(f"ZIP: {zip_code}", True, config.COLOR_TEXT)
                self.screen.blit(zip_surface, zip_surface.get_rect(center=(self.center_x, popup_y + 95)))
            coord_text = f"LAT: {lat:.5f}"
            coord_surface = self.font_small.render(coord_text, True, config.COLOR_DIM)
            self.screen.blit(coord_surface, coord_surface.get_rect(center=(self.center_x, popup_y + 125)))
            coord_text2 = f"LON: {lon:.5f}"
            coord_surface2 = self.font_small.render(coord_text2, True, config.COLOR_DIM)
            self.screen.blit(coord_surface2, coord_surface2.get_rect(center=(self.center_x, popup_y + 145)))
            nav_text = f"< {self.street_suggest_index + 1} / {len(self.street_suggestions)} >"
            nav_surface = self.font_medium.render(nav_text, True, config.COLOR_TEXT)
            self.screen.blit(nav_surface, nav_surface.get_rect(center=(self.center_x, popup_y + 180)))
        
        inst1 = self.font_small.render("ROTATE: BROWSE  PRESS: SELECT", True, config.COLOR_DIM)
        self.screen.blit(inst1, inst1.get_rect(center=(self.center_x, popup_y + 215)))
        inst2 = self.font_small.render("ESC: BACK", True, config.COLOR_DIM)
        self.screen.blit(inst2, inst2.get_rect(center=(self.center_x, popup_y + 235)))
    
    def _draw_confirm_popup(self):
        popup_w, popup_h = 320, 240
        popup_x = self.center_x - popup_w // 2
        popup_y = self.center_y - popup_h // 2
        
        pygame.draw.rect(self.screen, config.COLOR_BG, (popup_x, popup_y, popup_w, popup_h))
        pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (popup_x, popup_y, popup_w, popup_h), 2)
        
        # Title changes based on mode
        if self.entry_mode == 'location_override':
            title_text = "CONFIRM LOCATION"
        else:
            title_text = "CONFIRM DESTINATION"
        title = self.font_medium.render(title_text, True, config.COLOR_BRIGHT)
        self.screen.blit(title, title.get_rect(center=(self.center_x, popup_y + 18)))
        
        pygame.draw.line(self.screen, config.COLOR_DIM,
                        (popup_x + 10, popup_y + 35), (popup_x + popup_w - 10, popup_y + 35), 1)
        
        if self.result_address:
            addr = self.result_address[:30] + "..." if len(self.result_address) > 30 else self.result_address
            addr_surface = self.font_medium.render(addr, True, config.COLOR_TEXT)
            self.screen.blit(addr_surface, addr_surface.get_rect(center=(self.center_x, popup_y + 60)))
        
        if self.result_lat and self.result_lon:
            lat_text = f"LAT: {self.result_lat:.5f}"
            lat_surface = self.font_large.render(lat_text, True, config.COLOR_HIGHLIGHT)
            self.screen.blit(lat_surface, lat_surface.get_rect(center=(self.center_x, popup_y + 95)))
            lon_text = f"LON: {self.result_lon:.5f}"
            lon_surface = self.font_large.render(lon_text, True, config.COLOR_HIGHLIGHT)
            self.screen.blit(lon_surface, lon_surface.get_rect(center=(self.center_x, popup_y + 120)))
        
        if self.result_confidence:
            conf_surface = self.font_small.render(f"({self.result_confidence})", True, config.COLOR_DIM)
            self.screen.blit(conf_surface, conf_surface.get_rect(center=(self.center_x, popup_y + 145)))
        
        # Three buttons: SAVE, CONFIRM, CANCEL
        btn_y = popup_y + 185
        btn_spacing = 90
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
        self.screen.blit(inst, inst.get_rect(center=(self.center_x, popup_y + 215)))
