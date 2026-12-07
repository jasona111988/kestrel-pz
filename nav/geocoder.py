"""
ATLAS NAV - address finder for the Pi Zero 2W

Uses the compact address database made by
nav_database/build_addresses.py (US Census TIGER address ranges).

How an address is found:
  1. the street name is looked up in a word index (FTS5), limited to the
     state - instant, instead of scanning millions of rows
  2. only that street's blocks in that state are read (one small index
     lookup), filtered by ZIP / city when given
  3. the block whose number range holds the house number is picked, and
     the house is placed along the block in proportion to its number,
     nudged a few metres to the correct side of the street

Same methods and return values as the old TigerGeocoder, so the
address screens did not have to change.
"""
import math
import os
import re
import sqlite3

Q = 1_000_000
SIDE_OFFSET_M = 8.0   # houses sit a little off the centre line

ABBREV = [
    (r'\bST\b', 'STREET'), (r'\bAVE\b', 'AVENUE'), (r'\bAV\b', 'AVENUE'),
    (r'\bBLVD\b', 'BOULEVARD'), (r'\bDR\b', 'DRIVE'), (r'\bRD\b', 'ROAD'),
    (r'\bLN\b', 'LANE'), (r'\bCT\b', 'COURT'), (r'\bCIR\b', 'CIRCLE'),
    (r'\bPL\b', 'PLACE'), (r'\bTER\b', 'TERRACE'), (r'\bPKWY\b', 'PARKWAY'),
    (r'\bHWY\b', 'HIGHWAY'), (r'\bN\b', 'NORTH'), (r'\bS\b', 'SOUTH'),
    (r'\bE\b', 'EAST'), (r'\bW\b', 'WEST'),
]
ABBREV_RE = [(re.compile(p), r) for p, r in ABBREV]


class TigerGeocoder:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.conn = None
        self.available = False
        self.has_zip_cities = False
        if db_path and os.path.exists(db_path):
            try:
                self.conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True,
                                            check_same_thread=False)
                self.conn.execute("PRAGMA cache_size=-2048")
                self.available = self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='name_fts'").fetchone() is not None
                self.has_zip_cities = self.available
                if not self.available:
                    print(f"Address database is not the Pi format: {db_path}")
            except Exception as e:
                print(f"Error opening address database: {e}")
        else:
            print(f"Address database not found: {db_path}")

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None

    # ------------------------------------------------------------ text
    def normalize_street(self, name):
        if not name:
            return ""
        name = name.upper().strip()
        for rx, rep in ABBREV_RE:
            name = rx.sub(rep, name)
        return ' '.join(name.split())

    def _fts_query(self, norm):
        """'MAIN ST' -> '"MAIN" "STREET"*' (every word must appear,
        last word may be partly typed)"""
        words = [w for w in re.split(r'[^A-Z0-9]+', norm) if w]
        if not words:
            return None
        parts = ['"%s"' % w for w in words[:-1]] + ['"%s"*' % words[-1]]
        return ' '.join(parts)

    def _candidate_names(self, norm, state, limit=200):
        """Street names matching the typed words that exist in the state.
        The word index is read in batches and each batch is checked
        against the state's street list (two small indexed lookups)."""
        q = self._fts_query(norm)
        if not q or not self.available:
            return []
        out = []
        cur = self.conn.execute("SELECT rowid FROM name_fts WHERE name_fts MATCH ?", (q,))
        while len(out) < limit:
            ids = [r[0] for r in cur.fetchmany(500)]
            if not ids:
                break
            ph = ','.join('?' * len(ids))
            out += self.conn.execute(
                f"SELECT n.id, n.name, n.norm FROM streets s JOIN names n ON n.id = s.name_id "
                f"WHERE s.state = ? AND s.name_id IN ({ph})", [state] + ids).fetchall()
        # best first: exact name, then names starting with what was typed, then shorter
        out.sort(key=lambda r: (r[2] != norm, not r[2].startswith(norm), len(r[2])))
        return out[:limit]

    # ------------------------------------------------------------ cities
    def get_city_for_zip(self, zip_code):
        if not self.available or not zip_code:
            return None
        row = self.conn.execute("SELECT city FROM zip_cities WHERE zip = ?",
                                (zip_code.strip()[:5],)).fetchone()
        return row[0] if row else None

    def get_zips_for_city(self, city, state):
        if not self.available or not city or not state:
            return []
        return [r[0] for r in self.conn.execute(
            "SELECT zip FROM zip_cities WHERE city LIKE ? AND state = ? ORDER BY zip",
            (city.strip().upper() + '%', state.strip().upper()))]

    def search_cities(self, partial_name, state, limit=20):
        if not self.available or not partial_name or len(partial_name) < 2:
            return []
        return [(r[0], r[1]) for r in self.conn.execute(
            "SELECT city, COUNT(zip) FROM zip_cities WHERE city LIKE ? AND state = ? "
            "GROUP BY city ORDER BY COUNT(zip) DESC LIMIT ?",
            (partial_name.strip().upper() + '%', state.strip().upper(), limit))]

    # ------------------------------------------------------------ search
    def _zip_list(self, zip_code, city, state):
        if zip_code:
            return [int(zip_code.strip()[:5])]
        if city:
            return [int(z) for z in self.get_zips_for_city(city, state) if z.isdigit()]
        return []

    def search_streets(self, partial_name, state, zip_code=None, city=None, limit=20,
                       near_lat=None, near_lon=None):
        """Autocomplete: [(street_name, zip, centre_lat, centre_lon), ...]"""
        if not self.available or not state:
            return []
        state = state.upper()
        norm = self.normalize_street(partial_name)
        if len(norm) < 2:
            return []
        zips = self._zip_list(zip_code, city, state)
        if (zip_code or city) and not zips:
            return []
        t = f"r_{state}"
        results = []
        for nid, name, _ in self._candidate_names(norm, state):
            if zips:
                q = ','.join('?' * len(zips))
                row = self.conn.execute(
                    f"SELECT coalesce(zl, zr), avg(y0 + y1) / 2, avg(x0 + x1) / 2 FROM {t} "
                    f"WHERE name_id = ? AND (zl IN ({q}) OR zr IN ({q}))",
                    [nid] + zips + zips).fetchone()
                if not row or row[1] is None:
                    continue
                results.append((name, '%05d' % row[0] if row[0] else '', row[1] / Q, row[2] / Q))
            else:
                for z, cy, cx in self.conn.execute(
                        f"SELECT coalesce(zl, zr), avg(y0 + y1) / 2, avg(x0 + x1) / 2 FROM {t} "
                        f"WHERE name_id = ? GROUP BY coalesce(zl, zr)", (nid,)):
                    results.append((name, '%05d' % z if z else '', cy / Q, cx / Q))
            # nearest-first lists look at every candidate name (a common name
            # like MAGNOLIA ST fills the list with far-away ZIPs otherwise)
            if len(results) >= limit * 3 and near_lat is None:
                break
        if near_lat is not None and near_lon is not None:
            results.sort(key=lambda r: self._haversine(near_lat, near_lon, r[2], r[3]))
        return results[:limit]

    def geocode(self, street, state, house_number=None, zip_code=None, city=None,
                near_lat=None, near_lon=None, radius_km=50, max_names=50):
        """-> (lat, lon, matched_address, confidence) or None"""
        if not self.available or not state or not street:
            return None
        state = state.upper()
        if house_number is None:
            m = re.match(r'^(\d+)\s+(.+)$', street.strip())
            if m:
                house_number = int(m.group(1))
                street = m.group(2)
        norm = self.normalize_street(street)
        if not norm:
            return None
        zips = self._zip_list(zip_code, city, state)
        t = f"r_{state}"
        best = None
        # max_names=1: the exact street name only (FIND already picked it)
        for nid, name, nnorm in self._candidate_names(norm, state, limit=max_names):
            if zips:     # ZIP filter in SQL: far fewer rows on the Pi (2026-12-07)
                q = ','.join('?' * len(zips))
                rows = self.conn.execute(
                    f"SELECT zl, zr, lf, lt, rf, rt, x0, y0, x1, y1 FROM {t} WHERE name_id = ? "
                    f"AND (zl IN ({q}) OR zr IN ({q}))", [nid] + zips + zips)
            else:
                rows = self.conn.execute(
                    f"SELECT zl, zr, lf, lt, rf, rt, x0, y0, x1, y1 FROM {t} WHERE name_id = ?",
                    (nid,))
            for (zl, zr, lf, lt, rf, rt, x0, y0, x1, y1) in rows:
                if zips and zl not in zips and zr not in zips:
                    continue
                if near_lat is not None and not zips:
                    if self._haversine(near_lat, near_lon, y0 / Q, x0 / Q) > radius_km:
                        continue
                score = 0 if nnorm == norm else 1
                side = None
                if house_number:
                    if self._in_range(house_number, lf, lt):
                        side = 'L'
                    elif self._in_range(house_number, rf, rt):
                        side = 'R'
                    if side is None:
                        score += 10 + self._range_gap(house_number, lf, lt, rf, rt) / 1e6
                if near_lat is not None:
                    score += self._haversine(near_lat, near_lon, y0 / Q, x0 / Q) / 1e4
                if best is None or score < best[0]:
                    best = (score, name, zl, zr, lf, lt, rf, rt, x0, y0, x1, y1, side)
            if best and best[0] == 0:
                break
        if not best:
            return None
        score, name, zl, zr, lf, lt, rf, rt, x0, y0, x1, y1, side = best
        if house_number and side:
            a, b = (lf, lt) if side == 'L' else (rf, rt)
            t_ = 0.5 if a == b else (house_number - a) / float(b - a)
            t_ = min(1.0, max(0.0, t_))
            lon = (x0 + (x1 - x0) * t_) / Q
            lat = (y0 + (y1 - y0) * t_) / Q
            # nudge to the correct side of the street
            dx = (x1 - x0) * math.cos(math.radians(lat))
            dy = (y1 - y0)
            L = math.hypot(dx, dy)
            if L > 0:
                s = 1 if side == 'L' else -1
                off_deg = SIDE_OFFSET_M / 111320.0
                lon += s * (-dy / L) * off_deg / max(0.2, math.cos(math.radians(lat)))
                lat += s * (dx / L) * off_deg
            confidence = 'interpolated'
        else:
            lat = (y0 + y1) / 2 / Q
            lon = (x0 + x1) / 2 / Q
            confidence = 'street_center' if not house_number else 'nearest_block'
        parts = []
        if house_number:
            parts.append(str(house_number))
        parts.append(name)
        mz = zip_code or ('%05d' % (zl or zr) if (zl or zr) else '')
        if mz:
            parts.append(mz)
        parts.append(state)
        return (lat, lon, ' '.join(parts), confidence)

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _in_range(n, a, b):
        if a is None or b is None:
            return False
        lo, hi = min(a, b), max(a, b)
        return lo <= n <= hi and (n % 2) == (a % 2)

    @staticmethod
    def _range_gap(n, lf, lt, rf, rt):
        g = []
        for a, b in ((lf, lt), (rf, rt)):
            if a is not None and b is not None:
                lo, hi = min(a, b), max(a, b)
                g.append(0 if lo <= n <= hi else min(abs(n - lo), abs(n - hi)))
        return min(g) if g else 1e6

    @staticmethod
    def _haversine(lat1, lon1, lat2, lon2):
        R = 6371.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = p2 - p1
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * R * math.asin(math.sqrt(a))
