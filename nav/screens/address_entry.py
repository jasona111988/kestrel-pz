"""
Address Entry Screen (T9 ring, ZIP optional) - Jase, 2026-12-07
Search destination by USA address using TIGER interpolated geocoding.

Rows (turn the knob to move, click to edit):
  STATE   T9 ring, word guesses = state names / codes (CA or CALIFORNIA)
  CITY    T9 ring, word guesses = cities in that state      (optional)
  ZIP     T9 ring, digits only; fills CITY                  (optional)
  NUMBER  T9 ring, digits only                              (optional)
  STREET  T9 ring, word guesses = street names in the state after 3
          letters; DONE with 3+ letters lists matching streets
  SEARCH / BACK
Every text box uses Atlas's shared T9 ring (comm_terminal/lora/screens/
t9_ring.py via teletype/t9_draft.DraftRing): DONE keeps the text, CNCL leaves
it unchanged. The phone dial types digits. Without ZIP the search uses the
city's ZIPs, or the whole state with the match nearest you.

Supports two modes:
  - 'navigation' (default): Sets destination and goes to GPS map
  - 'location_override': Sets user location override and returns to settings
Before this version (knob letter picker, ZIP required, ZIP DB popup):
'atlas mini program archive/nav_address_entry_before_t9_2026-12-07.py'.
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
STATE_NAMES = {
    'AL': 'ALABAMA', 'AK': 'ALASKA', 'AZ': 'ARIZONA', 'AR': 'ARKANSAS',
    'CA': 'CALIFORNIA', 'CO': 'COLORADO', 'CT': 'CONNECTICUT', 'DE': 'DELAWARE',
    'DC': 'DISTRICT OF COLUMBIA', 'FL': 'FLORIDA', 'GA': 'GEORGIA', 'HI': 'HAWAII',
    'ID': 'IDAHO', 'IL': 'ILLINOIS', 'IN': 'INDIANA', 'IA': 'IOWA', 'KS': 'KANSAS',
    'KY': 'KENTUCKY', 'LA': 'LOUISIANA', 'ME': 'MAINE', 'MD': 'MARYLAND',
    'MA': 'MASSACHUSETTS', 'MI': 'MICHIGAN', 'MN': 'MINNESOTA', 'MS': 'MISSISSIPPI',
    'MO': 'MISSOURI', 'MT': 'MONTANA', 'NE': 'NEBRASKA', 'NV': 'NEVADA',
    'NH': 'NEW HAMPSHIRE', 'NJ': 'NEW JERSEY', 'NM': 'NEW MEXICO', 'NY': 'NEW YORK',
    'NC': 'NORTH CAROLINA', 'ND': 'NORTH DAKOTA', 'OH': 'OHIO', 'OK': 'OKLAHOMA',
    'OR': 'OREGON', 'PA': 'PENNSYLVANIA', 'RI': 'RHODE ISLAND',
    'SC': 'SOUTH CAROLINA', 'SD': 'SOUTH DAKOTA', 'TN': 'TENNESSEE', 'TX': 'TEXAS',
    'UT': 'UTAH', 'VT': 'VERMONT', 'VA': 'VIRGINIA', 'WA': 'WASHINGTON',
    'WV': 'WEST VIRGINIA', 'WI': 'WISCONSIN', 'WY': 'WYOMING',
}

ROWS = ['STATE', 'CITY', 'ZIP', 'NUMBER', 'STREET', 'SEARCH', 'BACK']
TEXT_ROWS = ('STATE', 'CITY', 'ZIP', 'NUMBER', 'STREET')
DIGIT_ROWS = ('ZIP', 'NUMBER')
MAX_LEN = {'STATE': 20, 'CITY': 30, 'ZIP': 5, 'NUMBER': 6, 'STREET': 30}
STREET_GUESS_MIN = 3          # street guesses only after this many letters (Jase)
WORD_GUESSES = 8              # word guesses offered by the ring's WORD key


def _word_guesses(typed, names):
    """Completions for the word being typed, from whole names that start
    with everything typed so far ('SAN D' -> 'diego' from 'SAN DIEGO')."""
    t = typed.upper()
    if t.endswith(' ') or not t.strip():
        return []
    n = len(t.split(' ')) - 1           # index of the word being typed
    out = []
    for name in names:
        if name.startswith(t):
            parts = name.split(' ')
            if n < len(parts):
                w = parts[n].lower()
                if w not in out:
                    out.append(w)
        if len(out) >= WORD_GUESSES:
            break
    return out


def _make_ring_class():
    """The shared Atlas T9 ring, tuned for address boxes (imported lazily:
    pulls in the Comm Terminal ring code)."""
    from ...teletype.t9_draft import DraftRing
    from ...comm_terminal.lora.constants import CAPS_LOCK
    from ...comm_terminal.lora.screens import t9_keyboard as _t9k
    from ...comm_terminal.lora.screens.t9_ring import _CachedFont
    import math as _m

    TEXT_SIZE = 30          # typed address (Comm ring: 20) - Jase 2026-12-08 "tiny"
    LINE_H = 34
    GUESS_SIZE = 24         # word guesses (Comm ring: 15)

    class AddressRing(DraftRing):
        def __init__(self, screen, on_done, on_cancel):
            super().__init__(screen, on_done, on_cancel)
            self.predictor = None        # fn(text) -> [word, ...]
            self.digits_only = False
            # bigger, easier-to-read text in address boxes only (the shared
            # Comm / Teletype ring keeps its sizes)
            self.font_text = _CachedFont(pygame.font.Font(None, TEXT_SIZE))
            self.font_hint = _CachedFont(pygame.font.Font(None, GUESS_SIZE))
            self.font_cycling = _CachedFont(pygame.font.Font(None, 28))

        def _draw_center_text(self, screen):
            """Typed text in big letters, wrapped inside the ring."""
            r = _t9k.T9_INNER_RADIUS
            top_y = self.cy - r + _t9k.T9_TEXT_EDGE_PAD + 18
            display = self.composed_text
            if self.pending_char:
                display += self._apply_case(self.pending_char)
            # wrap to the width of the circle at each line
            lines, rest, i = [], display, 0
            while rest and i < 6:
                ly = top_y + i * LINE_H + LINE_H // 2
                half = _m.sqrt(max(0, r * r - (ly - self.cy) ** 2)) - 22
                maxw = max(40, 2 * half)
                n = len(rest)
                while n > 1 and self.font_text.size(rest[:n])[0] > maxw:
                    n -= 1
                if n < len(rest) and ' ' in rest[:n]:
                    n = rest[:n].rfind(' ') + 1          # break between words
                lines.append(rest[:n].rstrip())
                rest = rest[n:]
                i += 1
            lines = lines[-3:]                         # newest 3 lines
            pulse = 0.7 + 0.3 * _m.sin(self.pulse_time * 1.2)
            line_c = tuple(int(c * 0.35 * pulse) for c in config.COLOR_FAINT)
            for k in range(3):
                ly = top_y + (k + 1) * LINE_H
                half = _m.sqrt(max(0, r * r - (ly - self.cy) ** 2)) - 22
                pygame.draw.line(screen, line_c, (self.cx - half, ly), (self.cx + half, ly), 1)
            for k, ln in enumerate(lines):
                surf = self.font_text.render(ln, True, config.COLOR_TEXT)
                screen.blit(surf, surf.get_rect(midbottom=(self.cx, top_y + (k + 1) * LINE_H - 3)))
            if int(self.pulse_time * 2.5) % 2 == 0:
                k = max(0, len(lines) - 1)
                w = self.font_text.size(lines[-1])[0] if lines else 0
                x = self.cx + w // 2 + 3
                yb = top_y + (k + 1) * LINE_H - 5
                pygame.draw.line(screen, config.COLOR_BRIGHT, (x, yb - 22), (x, yb), 2)
            self._draw_cycling_popup(screen)

        def _draw_cycling_popup(self, screen):
            """Guesses in bigger letters: as many as fit inside the ring."""
            full = self.predictions
            maxw = 2 * _t9k.T9_INNER_RADIUS - 60
            n = min(4, len(full))
            while n > 1 and self.font_hint.size('  '.join(full[:n]).upper())[0] > maxw:
                n -= 1
            self.predictions = full[:n]
            try:
                super()._draw_cycling_popup(screen)
            finally:
                self.predictions = full

        def open(self, text, predictor=None, digits_only=False):
            self.predictor = predictor
            self.digits_only = digits_only
            super().open(text)
            self.caps_state = CAPS_LOCK  # addresses are all capitals

        def learn_sent(self):
            pass                         # keep addresses out of the Comm word bank

        def _update_predictions(self):
            text = self.composed_text
            if self.pending_char:
                text += self._apply_case(self.pending_char)
            current = text.split(' ')[-1] if text and not text.endswith(' ') else ''
            self.predict_prefix = current.lower()
            self.predictions = (self.predictor(text) if (self.predictor and current)
                                else [])
            self.predict_index = 0

        def _tap_sector(self, sector_idx):
            s = self.sectors[sector_idx]
            if s['type'] == 'word':
                self._tap_word()             # no PHRASE list in address boxes
                return
            if self.digits_only and s['type'] in ('letters', 'symbols'):
                d = s.get('sublabel', '')    # digit boxes: a key types its number
                if d.isdigit():
                    self._commit_pending()
                    self.composed_text += d
                return
            super()._tap_sector(sector_idx)

    return AddressRing


class AddressEntryScreen(BaseScreen):
    """Address entry: STATE / CITY / ZIP / NUMBER / STREET on the T9 ring"""

    MODE_ENTRY = 'entry'
    MODE_STREET_SUGGEST = 'street_suggest'
    MODE_CONFIRM = 'confirm'

    _ring_frames = None               # preloaded ring pictures (shared)

    def __init__(self, screen):
        super().__init__(screen)

        self.mode = self.MODE_ENTRY
        self.entry_mode = 'navigation'

        self.row = 0
        self.values = {'STATE': 'CA', 'CITY': '', 'ZIP': '', 'NUMBER': '', 'STREET': ''}
        self.city_from_zip = False

        self.street_suggestions = []
        self.street_suggest_index = 0
        self._street_zip = None       # ZIP of the street picked from the list

        self.result_lat = None
        self.result_lon = None
        self.result_address = None
        self.result_confidence = None

        # Confirm popup: 0=SAVE, 1=CONFIRM, 2=CANCEL
        self.confirm_selection = 1
        self.saved_checkmark = False

        self.search_error = None
        self.status_message = None
        self.loading = False

        self.shared_data = None

        self.db_path = getattr(config, 'TIGER_DB', None)
        if not self.db_path:
            module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            self.db_path = os.path.join(module_dir, 'database', 'atlas_tiger_addr.sqlite')
        self._geocoder = None
        self._db_lock = threading.Lock()

        # T9 ring
        self.ring = None
        self.ring_open = False
        self.ring_row = None
        self._cities = {}             # state -> [CITY, ...] most ZIPs first
        self._street_words = {}       # (state, typed) -> [word, ...]
        self._street_query = None     # typed text being looked up
        self._street_pending = None   # newest typed text still to look up
        self._preload_ring()

    # ------------------------------------------------------------------ setup
    @property
    def geocoder(self):
        if self._geocoder is None:
            try:
                self._geocoder = TigerGeocoder(self.db_path)
            except Exception as e:
                print(f"Failed to load geocoder: {e}")
        return self._geocoder

    @property
    def selected_state(self):
        return self.values['STATE']

    def set_shared_data(self, data):
        self.shared_data = data
        if data and data.get('_address_entry_mode') == 'location_override':
            self.entry_mode = 'location_override'
            data['_address_entry_mode'] = None
        else:
            self.entry_mode = 'navigation'

    def _preload_ring(self):
        AddressEntryScreen._preload_ring_frames_static(self.screen)

    @staticmethod
    def _preload_ring_frames_static(screen):
        """Load the ring pictures in the background (shared with FIND)."""
        if AddressEntryScreen._ring_frames is not None:
            return

        def work():
            try:
                from ...teletype import t9_draft
                AddressEntryScreen._ring_frames = t9_draft.preload_frames(screen)
            except Exception as e:
                print(f"[ADDRESS] T9 ring preload failed: {e}")
        threading.Thread(target=work, daemon=True, name='addr-ring-preload').start()

    def _user_pos(self):
        d = self.shared_data or {}
        return d.get('user_lat'), d.get('user_lon')

    def cleanup(self):
        """Leaving nav: close the address database (memory, 2026-12-07)."""
        if self._geocoder is not None:
            try:
                self._geocoder.close()
            except Exception:
                pass
            self._geocoder = None
        self._cities.clear()
        self._street_words.clear()
        self.ring = None

    # ------------------------------------------------------------ word lists
    def _state_names(self):
        return sorted(set(STATE_NAMES.values()) | set(US_STATES))

    def _city_names(self, state):
        if state not in self._cities:
            names = []
            g = self.geocoder
            if g and g.available:
                try:
                    with self._db_lock:
                        names = [r[0].upper() for r in g.conn.execute(
                            "SELECT city FROM zip_cities WHERE state = ? "
                            "GROUP BY city ORDER BY COUNT(zip) DESC", (state,))]
                except Exception as e:
                    print(f"[ADDRESS] city list: {e}")
            self._cities[state] = names
        return self._cities[state]

    def _street_guesses(self, typed):
        """Word guesses for STREET: looked up in the background (the DB can
        take a moment on the Pi), shown when ready."""
        t = typed.upper()
        if len(t.replace(' ', '')) < STREET_GUESS_MIN or t.endswith(' '):
            return []
        key = (self.selected_state, t)
        if key in self._street_words:
            return self._street_words[key]
        self._street_pending = t
        if self._street_query is None:
            self._start_street_query()
        return []

    def _start_street_query(self):
        t, state = self._street_pending, self.selected_state
        self._street_pending = None
        self._street_query = t

        def work():
            names = []
            try:
                g = self.geocoder
                if g and g.available:
                    with self._db_lock:
                        cands = g._candidate_names(g.normalize_street(t), state, limit=60)
                    names = [c[1].upper() for c in cands]
            except Exception as e:
                print(f"[ADDRESS] street guesses: {e}")
            words = _word_guesses(t, names)
            if not words and names:             # abbreviations: 'ST' vs 'STREET'
                n = len(t.split(' ')) - 1
                for nm in names:
                    parts = nm.split(' ')
                    if n < len(parts) and parts[n].lower() not in words:
                        words.append(parts[n].lower())
                    if len(words) >= WORD_GUESSES:
                        break
            self._street_words[(state, t)] = words
            self._street_query = None
        threading.Thread(target=work, daemon=True, name='addr-street-guess').start()

    # ------------------------------------------------------------------ ring
    @property
    def wants_text(self):
        """nav/main.py sends raw key events here while the ring is open."""
        return self.ring_open

    def _open_ring(self, row):
        try:
            if self.ring is None:
                self.ring = _make_ring_class()(self.screen, self._ring_done, self._ring_cancel)
            self.ring.use_frames(AddressEntryScreen._ring_frames)
            predictor = None
            if row == 'STATE':
                predictor = lambda t: _word_guesses(t, self._state_names())
            elif row == 'CITY':
                predictor = lambda t: _word_guesses(t, self._city_names(self.selected_state))
            elif row == 'STREET':
                predictor = self._street_guesses
            self.ring.open(self.values[row], predictor=predictor,
                           digits_only=row in DIGIT_ROWS)
            self.ring_row = row
            self.ring_open = True
            if row == 'CITY':      # build the list now, not on the first letter
                threading.Thread(target=self._city_names, args=(self.selected_state,),
                                 daemon=True).start()
        except Exception as e:
            print(f"[ADDRESS] T9 ring unavailable: {e}")
            self.search_error = "TEXT ENTRY UNAVAILABLE"

    def _ring_cancel(self):
        self.ring_open = False

    def _ring_done(self, text):
        self.ring_open = False
        row = self.ring_row
        text = ' '.join(text.upper().split())[:MAX_LEN[row]]
        self.search_error = None
        if row in DIGIT_ROWS:
            text = ''.join(ch for ch in text if ch.isdigit())[:MAX_LEN[row]]
        if row == 'STATE':
            code = self._state_code(text)
            if not code:
                self.search_error = "UNKNOWN STATE"
                return
            if code != self.values['STATE']:
                self.values.update({'CITY': '', 'ZIP': ''})
                self.city_from_zip = False
            self.values['STATE'] = code
        elif row == 'CITY':
            if text:
                names = self._city_names(self.selected_state)
                if text not in names:
                    match = next((n for n in names if n.startswith(text)), None)
                    if not match:
                        self.search_error = f"NO CITY {text[:14]} IN {self.selected_state}"
                        return
                    text = match
            self.values['CITY'] = text
            self.city_from_zip = False
            if text and self.values['ZIP'] and self.geocoder:
                zips = self.geocoder.get_zips_for_city(text, self.selected_state)
                if self.values['ZIP'] not in zips:
                    self.values['ZIP'] = ''      # ZIP from another city
        elif row == 'ZIP':
            if text and len(text) != 5:
                self.search_error = "ZIP NEEDS 5 DIGITS"
                return
            self.values['ZIP'] = text
            if text and self.geocoder:
                city = self.geocoder.get_city_for_zip(text)
                if city:
                    self.values['CITY'] = city.upper()
                    self.city_from_zip = True
                else:
                    self.search_error = "UNKNOWN ZIP"
            elif self.city_from_zip:
                self.values['CITY'] = ''
                self.city_from_zip = False
        elif row == 'NUMBER':
            self.values['NUMBER'] = text
        elif row == 'STREET':
            self.values['STREET'] = text
            self._street_zip = None
            if len(text.replace(' ', '')) >= STREET_GUESS_MIN:
                self.load_street_suggestions()
                return
        # on to the next box
        self.row = min(ROWS.index(row) + 1, len(ROWS) - 1)

    @staticmethod
    def _state_code(text):
        t = text.strip().upper()
        if t in US_STATES:
            return t
        for code, name in STATE_NAMES.items():
            if name == t:
                return code
        hits = [c for c, n in STATE_NAMES.items() if n.startswith(t)] if t else []
        return hits[0] if len(hits) == 1 else None

    def handle_text_event(self, event):
        """Raw keys while the ring is open (knob / USB keyboard / dial)."""
        from ...common.input_handler import remap_arrows
        ring = self.ring
        event = remap_arrows(event, vertical=True)
        if event.type == pygame.KEYUP:
            ring.handle_keyup(event)
            return
        if event.type != pygame.KEYDOWN:
            return
        ch = getattr(event, 'unicode', '') or ''
        if getattr(event, 'dial', False) and len(ch) == 1:
            ring.type_char(ch)                       # rotary dial digit
            ring._update_predictions()
            return
        if (len(ch) == 1 and ch.isprintable()
                and event.key not in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE)):
            if self.ring_row in DIGIT_ROWS and not ch.isdigit():
                return
            ring.type_char(ch.upper())               # USB keyboard letter
            ring._update_predictions()
            return
        if event.key == pygame.K_BACKSPACE:
            ring.delete()
            return
        ring.handle_key(event)

    def update(self, dt):
        if self.ring_open and self.ring is not None:
            if self._street_query is None and self._street_pending:
                self._start_street_query()
            # street guesses arrived for the text on the ring: show them
            if self.ring_row == 'STREET' and not self.ring.predictions:
                self.ring._update_predictions()

    # ------------------------------------------------------------------ search
    def load_street_suggestions(self):
        name = self.values['STREET']
        if len(name.replace(' ', '')) < STREET_GUESS_MIN or not self.geocoder:
            return
        self.loading = True
        self.status_message = "SEARCHING STREETS..."
        lat, lon = self._user_pos()
        state, zip_code, city = self.selected_state, self.values['ZIP'], self.values['CITY']

        def load_thread():
            try:
                with self._db_lock:
                    results = self.geocoder.search_streets(
                        name, state, zip_code=zip_code or None, city=city or None,
                        limit=20, near_lat=lat, near_lon=lon)
                sugg = []
                seen = set()
                for street_name, zc, slat, slon in results:
                    key = f"{street_name}_{zc}"
                    if key not in seen:
                        seen.add(key)
                        display = f"{street_name} ({zc})" if zc else street_name
                        sugg.append((display, street_name, zc, slat, slon))
                self.street_suggestions = sugg
                self.street_suggest_index = 0
                if sugg:
                    self.mode = self.MODE_STREET_SUGGEST
                else:
                    where = zip_code or city or state
                    self.search_error = f"NO {name[:12]} IN {where[:14]}"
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
        self.values['STREET'] = street_name.upper()
        self._street_zip = zip_code or None
        self.mode = self.MODE_ENTRY
        if self.values['NUMBER']:
            self.do_search()             # house number: find it on that street
            return
        self.result_lat = lat
        self.result_lon = lon
        parts = [street_name]
        if self.values['CITY']:
            parts.append(self.values['CITY'])
        if zip_code:
            parts.append(zip_code)
        parts.append(self.selected_state)
        self.result_address = ', '.join(parts)
        self.result_confidence = 'street_match'
        self.confirm_selection = 1
        self.saved_checkmark = False
        self.mode = self.MODE_CONFIRM

    def do_search(self):
        if not self.values['STREET'].strip():
            self.search_error = "ENTER STREET NAME"
            return
        if not self.geocoder:
            self.search_error = "GEOCODER NOT AVAILABLE"
            return
        self.loading = True
        self.status_message = "SEARCHING..."
        self.search_error = None
        v = dict(self.values)
        zip_code = v['ZIP'] or self._street_zip
        lat, lon = self._user_pos()

        def search_thread():
            try:
                address = v['STREET'].strip()
                if v['NUMBER']:
                    address = f"{v['NUMBER']} {address}"
                near = not (zip_code or v['CITY'])
                with self._db_lock:
                    result = self.geocoder.geocode(
                        street=address, state=v['STATE'],
                        zip_code=zip_code or None,
                        city=None if zip_code else (v['CITY'] or None),
                        near_lat=lat if near else None,
                        near_lon=lon if near else None,
                        radius_km=100)
                if result:
                    rlat, rlon, matched_address, confidence = result
                    self.result_lat = rlat
                    self.result_lon = rlon
                    self.result_address = matched_address
                    self.result_confidence = confidence
                    self.confirm_selection = 1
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
        destinations = []
        try:
            if os.path.exists(dest_file):
                with open(dest_file, 'r') as f:
                    destinations = json.load(f)
        except Exception as e:
            print(f"Error loading destinations: {e}")
        name = self.result_address if self.result_address else f"{self.result_lat:.5f}, {self.result_lon:.5f}"
        if len(name) > 30:
            name = name[:27] + "..."
        destinations.append({'name': name, 'lat': self.result_lat, 'lon': self.result_lon})
        try:
            with open(dest_file, 'w') as f:
                json.dump(destinations, f, indent=2)
            self.saved_checkmark = True
        except Exception as e:
            print(f"Error saving destination: {e}")

    def confirm_result(self):
        """Confirm the result - behavior depends on entry mode"""
        if self.entry_mode == 'location_override':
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

    # ------------------------------------------------------------------ knob
    def handle_rotary(self, direction):
        self.search_error = None
        if self.mode == self.MODE_CONFIRM:
            self.confirm_selection = (self.confirm_selection + direction) % 3
            return
        if self.mode == self.MODE_STREET_SUGGEST:
            if self.street_suggestions:
                self.street_suggest_index = (self.street_suggest_index + direction) % len(self.street_suggestions)
            return
        if self.loading:
            return
        self.row = max(0, min(len(ROWS) - 1, self.row + direction))

    def handle_rotary_press(self):
        if self.mode == self.MODE_CONFIRM:
            if self.confirm_selection == 0:
                self._save_destination()
            elif self.confirm_selection == 1:
                self.confirm_result()
            else:
                self.mode = self.MODE_ENTRY
                self.saved_checkmark = False
            return
        if self.mode == self.MODE_STREET_SUGGEST:
            self.select_street()
            return
        if self.loading:
            return
        name = ROWS[self.row]
        if name == 'BACK':
            self._handle_back()
        elif name == 'SEARCH':
            self.do_search()
        else:
            self._open_ring(name)

    def _handle_back(self):
        if self.entry_mode == 'location_override':
            self.next_state = config.STATE_SETTINGS
        else:
            self.next_state = config.STATE_MAIN_MENU

    def handle_back_button(self):
        if self.mode == self.MODE_CONFIRM:
            self.mode = self.MODE_ENTRY
            self.saved_checkmark = False
            return True
        if self.mode == self.MODE_STREET_SUGGEST:
            self.mode = self.MODE_ENTRY
            self.street_suggestions = []
            return True
        self._handle_back()
        return True

    # ------------------------------------------------------------------ draw
    def render(self):
        if self.ring_open and self.ring is not None:
            if self.ring.needs_background():
                self.ring.set_background(self._ring_background())
            self.ring.draw()
            return

        self._render_entry()
        if self.mode == self.MODE_STREET_SUGGEST:
            self._draw_street_popup()
        elif self.mode == self.MODE_CONFIRM:
            self._draw_confirm_popup()

        self.apply_crt_effects()
        self.draw_round_mask()

    def _ring_background(self):
        """Behind the ring: just the name of the box being typed, so the
        ring's centre stays readable."""
        self.screen.fill(config.COLOR_BG)
        hint = {'STATE': 'STATE (CA OR CALIFORNIA)', 'CITY': 'CITY IN ' + self.selected_state,
                'ZIP': 'ZIP CODE', 'NUMBER': 'HOUSE NUMBER', 'STREET': 'STREET NAME'}
        self.draw_text_centered(hint.get(self.ring_row, ''), 262, self.font_small,
                                config.COLOR_FAINT)
        self.draw_round_mask()
        return self.screen.copy()

    def _render_entry(self):
        self.screen.fill(config.COLOR_BG)
        title = "SET USER LOCATION" if self.entry_mode == 'location_override' else "SEARCH BY ADDRESS"
        self.draw_title(title, 86)

        y0, row_h = 132, 40
        hints = {'STATE': '', 'CITY': '(OPTIONAL)', 'ZIP': '(OPTIONAL)',
                 'NUMBER': '(OPTIONAL)', 'STREET': ''}
        for i, name in enumerate(TEXT_ROWS):
            y = y0 + i * row_h
            sel = self.mode == self.MODE_ENTRY and self.row == i
            label = self.font_row.render(name, True, config.COLOR_DIM)
            self.screen.blit(label, (58, y + 3))
            val = self.values[name]
            if name == 'STATE':
                val = f"{val}  {STATE_NAMES.get(val, '')}"
            shown = val if val else hints[name]
            col = (config.COLOR_HIGHLIGHT if sel else
                   (config.COLOR_TEXT if self.values[name] else config.COLOR_FAINT))
            fnt = self._font(29)
            while len(shown) > 4 and fnt.size(shown)[0] > 250:
                shown = shown[:-2].rstrip() + '.'
            surf = fnt.render(shown, True, col)
            self.screen.blit(surf, (172, y))
            if sel:
                box = pygame.Rect(164, y - 6, 266, row_h - 6)
                pygame.draw.rect(self.screen, self.outline_color, box, 1)

        msg_y = y0 + len(TEXT_ROWS) * row_h + 4
        if self.search_error:
            self.draw_text_centered(self.search_error, msg_y, self.font_small, config.COLOR_HIGHLIGHT)
        elif self.status_message:
            self.draw_text_centered(self.status_message, msg_y, self.font_small, config.COLOR_DIM)
        elif self.mode == self.MODE_ENTRY and self.row < len(TEXT_ROWS):
            self.draw_text_centered("PRESS: TYPE   DIAL: DIGITS", msg_y, self.font_small,
                                    config.COLOR_FAINT)

        button_y = 395
        button_spacing = 120
        start_x = self.center_x - button_spacing // 2
        for i, btn in enumerate(('SEARCH', 'BACK')):
            x = start_x + (i * button_spacing)
            selected = (self.mode == self.MODE_ENTRY and ROWS[self.row] == btn)
            self.draw_button(btn, x, button_y, 80, 28, selected)

    def _draw_street_popup(self):
        popup_w, popup_h = 320, 260
        popup_x = self.center_x - popup_w // 2
        popup_y = self.center_y - popup_h // 2
        
        self.draw_popup_box(popup_x, popup_y, popup_w, popup_h)
        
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
        
        # (how-to lines not shown, as in the rest of Atlas)
    
    def _draw_confirm_popup(self):
        popup_w, popup_h = 320, 240
        popup_x = self.center_x - popup_w // 2
        popup_y = self.center_y - popup_h // 2
        
        self.draw_popup_box(popup_x, popup_y, popup_w, popup_h)
        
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
        btn_spacing = 100
        btn_start_x = self.center_x - btn_spacing
        
        # SAVE / CONFIRM / CANCEL as Atlas buttons (restyle 2026-12-07)
        labels = ['SAVED' if self.saved_checkmark else 'SAVE', 'CONFIRM', 'CANCEL']
        for i, lab in enumerate(labels):
            self.draw_button(lab, btn_start_x + btn_spacing * i, btn_y, 92, 30,
                             i == self.confirm_selection)
