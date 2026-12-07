"""
FIND - one search line on the T9 ring (Jase, 2026-12-07).

Type anything, in any order, partial is fine:
  3900 MAIN ST RIVERSIDE CA      number + street + city + state
  MAIN 92507                     street + ZIP
  RIVERSIDE                      a city on its own
  92507                          a ZIP on its own
  33.98, -117.38                 latitude, longitude
No state typed: the state you are in (nearest town to your position).
The best few matches are listed nearest to you first. DONE on an empty line
lists recent places and saved destinations instead. Pick one -> CONFIRM
(go there on the map) / SAVE / CANCEL, as in SEARCH BY ADDRESS, which stays
in the menu as the step-by-step way.
"""
import json
import math
import os
import re
import threading

import pygame

from .. import config
from .base_screen import BaseScreen
from ..database import TigerGeocoder
from .address_entry import US_STATES, STATE_NAMES, _make_ring_class, _word_guesses

_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST_FILE = os.path.join(_DIR, 'destinations.json')
RECENT_FILE = os.path.join(_DIR, 'recent.json')      # private, not in git
RECENT_MAX = 10
MAX_RESULTS = 6
_LATLON_RE = re.compile(r'^\s*(-?\d{1,3}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$')
_NAME_TO_CODE = {v: k for k, v in STATE_NAMES.items()}


def _km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2 +
         math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def _load(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def add_recent(name, lat, lon):
    """Remember a place the user went to (newest first)."""
    items = [r for r in _load(RECENT_FILE)
             if abs(r.get('lat', 0) - lat) > 1e-5 or abs(r.get('lon', 0) - lon) > 1e-5]
    items.insert(0, {'name': name, 'lat': lat, 'lon': lon})
    try:
        with open(RECENT_FILE, 'w') as f:
            json.dump(items[:RECENT_MAX], f, indent=1)
    except Exception as e:
        print(f"[FIND] recent not saved: {e}")


def parse_query(text):
    """-> dict(latlon, number, zip, state, words) from one typed line."""
    t = ' '.join(text.upper().replace(',', ' , ').split())
    m = _LATLON_RE.match(text)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return {'latlon': (lat, lon)}
    toks = [w for w in t.replace(',', ' ').split() if w]
    q = {'latlon': None, 'number': None, 'zip': None, 'state': None, 'words': []}
    # state: a 2-letter code or a full name (one or two words), anywhere
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            chunk = ' '.join(toks[i:i + n])
            code = _NAME_TO_CODE.get(chunk) or (chunk if n == 1 and chunk in US_STATES else None)
            if code and q['state'] is None:
                # a 2-letter word right after a number is a street (e.g. 3900 CA ...)
                q['state'] = code
                del toks[i:i + n]
                break
        if q['state']:
            break
    rest = []
    for w in toks:
        if q['zip'] is None and re.fullmatch(r'\d{5}', w) and (rest or q['number'] or len(toks) == 1):
            q['zip'] = w
        elif q['number'] is None and not rest and re.fullmatch(r'\d{1,6}[A-Z]?', w):
            q['number'] = re.match(r'\d+', w).group(0)
        else:
            rest.append(w)
    # '92507' alone: the number rule took it -> it's a ZIP
    if q['number'] and len(q['number']) == 5 and not rest and not q['zip']:
        q['zip'], q['number'] = q['number'], None
    q['words'] = rest
    return q


class FindScreen(BaseScreen):
    """One-line search with a results list"""

    MODE_LIST = 'list'          # results / recent+saved list
    MODE_CONFIRM = 'confirm'

    def __init__(self, screen):
        super().__init__(screen)
        self.shared_data = None
        self.mode = self.MODE_LIST
        self.query = ''
        self.results = []        # [(title, detail, lat, lon)]
        self.index = 0
        self.title = 'FIND'
        self.message = None
        self.busy = False
        self.confirm_selection = 1
        self.saved_checkmark = False
        self.db_path = getattr(config, 'TIGER_DB', None)
        self._geocoder = None
        self._lock = threading.Lock()
        self._cities = None
        self.ring = None
        self.ring_open = False
        self._opened = False
        from .address_entry import AddressEntryScreen
        AddressEntryScreen._preload_ring_frames_static(screen)

    def set_shared_data(self, data):
        self.shared_data = data

    @property
    def geocoder(self):
        if self._geocoder is None and self.db_path:
            try:
                self._geocoder = TigerGeocoder(self.db_path)
            except Exception as e:
                print(f"[FIND] geocoder: {e}")
        return self._geocoder

    def _user_pos(self):
        d = self.shared_data or {}
        return d.get('user_lat'), d.get('user_lon')

    # ------------------------------------------------------------------ ring
    @property
    def wants_text(self):
        return self.ring_open

    def _open_ring(self):
        try:
            if self.ring is None:
                self.ring = _make_ring_class()(self.screen, self._ring_done, self._ring_cancel)
            from .address_entry import AddressEntryScreen
            self.ring.use_frames(AddressEntryScreen._ring_frames)
            self.ring.open(self.query, predictor=self._guess)
            self.ring_open = True
        except Exception as e:
            print(f"[FIND] T9 ring unavailable: {e}")
            self.message = "TEXT ENTRY UNAVAILABLE"

    def _guess(self, text):
        """Word guesses: state names and cities near you."""
        names = self._city_list() + sorted(STATE_NAMES.values())
        # guess for the last word typed on its own (cities are usually typed last)
        last = text.upper().split(' ')[-1]
        return _word_guesses(last, names)

    def _city_list(self):
        if self._cities is None:
            self._cities = []
            g = self.geocoder
            lat, lon = self._user_pos()
            if g and g.available and lat is not None:
                try:
                    with self._lock:
                        self._cities = [r[0].upper() for r in g.conn.execute(
                            "SELECT city FROM city_centers WHERE lat BETWEEN ? AND ? "
                            "AND lon BETWEEN ? AND ? ORDER BY address_count DESC LIMIT 400",
                            (lat - 1.5, lat + 1.5, lon - 1.8, lon + 1.8))]
                except Exception as e:
                    print(f"[FIND] city list: {e}")
        return self._cities

    def _ring_cancel(self):
        self.ring_open = False
        if not self.results:
            self.next_state = config.STATE_MAIN_MENU

    def _ring_done(self, text):
        self.ring_open = False
        self.query = ' '.join(text.upper().split())
        self.index = 0
        if not self.query:
            self._show_places()
        else:
            self._search(self.query)

    def handle_text_event(self, event):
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
            ring.type_char(ch)
            ring._update_predictions()
            return
        if (len(ch) == 1 and ch.isprintable()
                and event.key not in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE)):
            ring.type_char(ch.upper())
            ring._update_predictions()
            return
        if event.key == pygame.K_SPACE:
            ring.type_char(' ')
            return
        if event.key == pygame.K_BACKSPACE:
            ring.delete()
            return
        ring.handle_key(event)

    # ------------------------------------------------------------------ search
    def _show_places(self):
        rows = []
        for r in _load(RECENT_FILE):
            rows.append(('RECENT', r.get('name', '?'), r['lat'], r['lon']))
        for r in _load(DEST_FILE):
            rows.append(('SAVED', r.get('name', '?'), r['lat'], r['lon']))
        self.title = 'RECENT + SAVED'
        self.results = [(name, kind, lat, lon) for kind, name, lat, lon in rows]
        self.message = None if rows else "NOTHING SAVED YET"

    def _search(self, text):
        self.title = 'FIND: ' + text[:18]
        self.results = []
        self.message = "SEARCHING..."
        self.busy = True
        threading.Thread(target=self._search_thread, args=(text,), daemon=True).start()

    def _search_thread(self, text):
        try:
            res = self.find(text)
            self.results = res
            self.message = None if res else "NOTHING FOUND"
        except Exception as e:
            print(f"[FIND] search error: {e}")
            self.message = "SEARCH ERROR"
        self.busy = False

    def _home_state(self, g):
        lat, lon = self._user_pos()
        if lat is None:
            return 'CA'
        row = g.conn.execute(
            "SELECT state FROM city_centers WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? "
            "ORDER BY (lat-?)*(lat-?)+(lon-?)*(lon-?) LIMIT 1",
            (lat - 1, lat + 1, lon - 1, lon + 1, lat, lat, lon, lon)).fetchone()
        return row[0] if row else 'CA'

    def _city(self, g, words, state):
        """Longest run of words at the END that is a city -> (city, state, lat, lon)."""
        for k in range(min(4, len(words)), 0, -1):
            name = ' '.join(words[-k:])
            sql = "SELECT city, state, lat, lon FROM city_centers WHERE city = ?"
            args = [name]
            if state:
                sql += " AND state = ?"
                args.append(state)
            rows = g.conn.execute(sql, args).fetchall()
            if rows:
                return k, rows
        return 0, []

    def find(self, text):
        """-> [(title, detail, lat, lon)] nearest first."""
        q = parse_query(text)
        if q.get('latlon'):
            lat, lon = q['latlon']
            return [(f"{lat:.5f}, {lon:.5f}", 'LAT / LON', lat, lon)]
        g = self.geocoder
        if not g or not g.available:
            return []
        ulat, ulon = self._user_pos()
        out = []
        with self._lock:
            state = q['state']
            words = q['words']
            k, cities = self._city(g, words, state)
            street_words = words[:len(words) - k] if k else words
            if k and not state and street_words:
                # several states have this city: use yours if it's one of them
                home = self._home_state(g)
                if any(c[1] == home for c in cities):
                    cities = [c for c in cities if c[1] == home]
            if not state:
                state = cities[0][1] if (k and len(cities) == 1) else None
            if q['zip'] and not state:
                row = g.conn.execute("SELECT state FROM zip_cities WHERE zip = ?",
                                     (q['zip'],)).fetchone()
                state = row[0] if row else None
            if not state:
                state = self._home_state(g)
            city = cities[0][0] if (k and cities) else None

            if not street_words:
                # a city or a ZIP on its own
                if q['zip'] and not k:
                    c = g.get_city_for_zip(q['zip'])
                    if c:
                        row = g.conn.execute(
                            "SELECT city, state, lat, lon FROM city_centers WHERE city = ? "
                            "AND state = ?", (c, state)).fetchone()
                        if row:
                            out.append((f"{q['zip']} {row[0]}", row[1], row[2], row[3]))
                for c in cities:
                    out.append((c[0], f"{c[1]}  (TOWN CENTRE)", c[2], c[3]))
                if words and not q['zip']:
                    # 'MAGNOLIA' may be a street near you as well as a town
                    st = q['state'] or self._home_state(g)
                    for name, zc, lat, lon in g.search_streets(
                            ' '.join(words), st, limit=40, near_lat=ulat, near_lon=ulon)[:4]:
                        city_name = (g.get_city_for_zip(zc) or '') if zc else ''
                        out.append((name.upper(), f"{city_name} {zc} {st}".strip(), lat, lon))
            else:
                street = ' '.join(street_words)
                if len(street.replace(' ', '')) < 2:
                    return []
                cands = g.search_streets(street, state, zip_code=q['zip'], city=None if q['zip'] else city,
                                         limit=40, near_lat=ulat, near_lon=ulon)
                if not cands and city:          # city typed but street not in it
                    cands = g.search_streets(street, state, limit=40, near_lat=ulat, near_lon=ulon)
                seen = set()
                geocodes = 0
                for name, zc, lat, lon in cands:
                    if len(out) >= MAX_RESULTS or (q['number'] and geocodes >= 4):
                        break
                    if (name, zc) in seen:
                        continue
                    seen.add((name, zc))
                    if q['number']:
                        geocodes += 1
                        r = g.geocode(f"{q['number']} {name}", state, zip_code=zc or None,
                                      max_names=1)
                        if r:
                            out.append((r[2].upper(), r[3].replace('_', ' ').upper(), r[0], r[1]))
                            continue
                    city_name = (g.get_city_for_zip(zc) or '') if zc else ''
                    out.append((name.upper(), f"{city_name} {zc} {state}".strip(), lat, lon))
        if ulat is not None:
            out.sort(key=lambda r: _km(ulat, ulon, r[2], r[3]))
        return out[:MAX_RESULTS]

    # ------------------------------------------------------------------ knob
    def update(self, dt):
        if not self._opened:
            self._opened = True
            self._open_ring()            # FIND opens straight into typing

    def handle_rotary(self, direction):
        if self.mode == self.MODE_CONFIRM:
            self.confirm_selection = (self.confirm_selection + direction) % 3
            return
        n = len(self.results) + 1            # + NEW SEARCH
        self.index = (self.index + direction) % n

    def handle_rotary_press(self):
        if self.busy:
            return
        if self.mode == self.MODE_CONFIRM:
            if self.confirm_selection == 0:
                self._save()
            elif self.confirm_selection == 1:
                self._go()
            else:
                self.mode = self.MODE_LIST
            return
        if self.index >= len(self.results):
            self._open_ring()                # NEW SEARCH
            return
        self.confirm_selection = 1
        self.saved_checkmark = False
        self.mode = self.MODE_CONFIRM

    def handle_back_button(self):
        if self.mode == self.MODE_CONFIRM:
            self.mode = self.MODE_LIST
            return True
        self.next_state = config.STATE_MAIN_MENU
        return True

    def _picked(self):
        return self.results[self.index]

    def _save(self):
        title, detail, lat, lon = self._picked()
        items = _load(DEST_FILE)
        name = title if len(title) <= 30 else title[:27] + '...'
        items.append({'name': name, 'lat': lat, 'lon': lon})
        try:
            with open(DEST_FILE, 'w') as f:
                json.dump(items, f, indent=2)
            self.saved_checkmark = True
        except Exception as e:
            print(f"[FIND] save: {e}")

    def _go(self):
        title, detail, lat, lon = self._picked()
        add_recent(title, lat, lon)
        if self.shared_data is not None:
            self.shared_data['dest_lat'] = lat
            self.shared_data['dest_lon'] = lon
            self.shared_data['navigating'] = True
        self.transition_data = {'dest_lat': lat, 'dest_lon': lon, 'navigating': True}
        self.next_state = config.STATE_GPS_MAP

    def cleanup(self):
        if self._geocoder is not None:
            try:
                self._geocoder.close()
            except Exception:
                pass
            self._geocoder = None
        self.ring = None
        self._cities = None

    # ------------------------------------------------------------------ draw
    def render(self):
        if self.ring_open and self.ring is not None:
            if self.ring.needs_background():
                self.screen.fill(config.COLOR_BG)
                self.draw_text_centered("FIND", 190, self.font_medium, config.COLOR_BRIGHT)
                self.draw_text_centered("ADDRESS, STREET, CITY, ZIP", 215, self.font_small,
                                        config.COLOR_DIM)
                self.draw_text_centered("OR LAT, LON", 233, self.font_small, config.COLOR_DIM)
                self.draw_text_centered("DONE EMPTY: RECENT + SAVED", 258, self.font_small,
                                        config.COLOR_FAINT)
                self.draw_round_mask()
                self.ring.set_background(self.screen.copy())
            self.ring.draw()
            return

        self.screen.fill(config.COLOR_BG)
        self.draw_text_centered(self.title, 80, self.font_large, config.COLOR_BRIGHT)
        ulat, ulon = self._user_pos()
        rows = list(self.results) + [('NEW SEARCH', '', None, None)]
        # show a window of 6 rows around the selection
        top = max(0, min(self.index - 2, len(rows) - 6))
        y = 120
        for i in range(top, min(len(rows), top + 6)):
            title, detail, lat, lon = rows[i]
            sel = (i == self.index and self.mode == self.MODE_LIST)
            col = config.COLOR_HIGHLIGHT if sel else config.COLOR_TEXT
            t = title if len(title) <= 26 else title[:25] + '.'
            s = self.font_medium.render(t, True, col)
            self.screen.blit(s, s.get_rect(center=(self.center_x, y + 8)))
            if lat is not None:
                dist = ''
                if ulat is not None:
                    mi = _km(ulat, ulon, lat, lon) * 0.621371
                    dist = f"{mi:.1f} MI" if mi < 100 else f"{mi:.0f} MI"
                d = f"{detail[:22]}   {dist}".strip()
                s2 = self.font_small.render(d, True, config.COLOR_DIM)
                self.screen.blit(s2, s2.get_rect(center=(self.center_x, y + 26)))
            if sel:
                box = pygame.Rect(self.center_x - 170, y - 6, 340, 44)
                pygame.draw.rect(self.screen, config.COLOR_DIM, box, 1)
            y += 46
        if self.message:
            self.draw_text_centered(self.message, 400, self.font_small, config.COLOR_DIM)
        if self.mode == self.MODE_CONFIRM:
            self._draw_confirm()
        self.apply_crt_effects()
        self.draw_round_mask()

    def _draw_confirm(self):
        title, detail, lat, lon = self._picked()
        w, h = 320, 200
        x, y = self.center_x - w // 2, self.center_y - h // 2
        pygame.draw.rect(self.screen, config.COLOR_BG, (x, y, w, h))
        pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (x, y, w, h), 2)
        self.draw_text_centered("GO HERE?", y + 20, self.font_medium, config.COLOR_BRIGHT)
        self.draw_text_centered(title[:30], y + 55, self.font_medium, config.COLOR_TEXT)
        self.draw_text_centered(detail[:34], y + 80, self.font_small, config.COLOR_DIM)
        self.draw_text_centered(f"{lat:.5f}, {lon:.5f}", y + 105, self.font_small, config.COLOR_DIM)
        labels = ['SAVED [OK]' if self.saved_checkmark else 'SAVE', 'CONFIRM', 'CANCEL']
        for i, lab in enumerate(labels):
            sel = i == self.confirm_selection
            col = config.COLOR_HIGHLIGHT if sel else config.COLOR_DIM
            txt = f"> {lab} <" if sel else lab
            s = self.font_medium.render(txt, True, col)
            self.screen.blit(s, s.get_rect(center=(self.center_x + (i - 1) * 100, y + 160)))
