#!/usr/bin/env python3
"""
ATLAS NAV - address database builder (lower 48 states + DC)

Reads the big Atlas TIGER address database READ-ONLY and writes a
smaller, faster one for the Pi Zero 2W.

Method (same idea as before, it is the right one for a small device):
TIGER address ranges. Each street block knows its house-number range on
the left and right side; a house is placed by sliding along the block
in proportion to its number. Exact address points for the whole country
would be several times bigger and are not on this PC.

What is better than the old database:
  * street search uses a word index (FTS5) - "MAIN" finds MAIN STREET,
    NORTH MAIN STREET, MAIN AVENUE... instantly, instead of reading the
    whole 50-million-row table for every search
  * ranges are stored per state, as small whole numbers, with an index
    on the street, so a lookup reads a few pages
  * each street has a box, so "near me" filters without a big index
  * only lower 48 + DC (Alaska, Hawaii, Puerto Rico dropped)

    python3 build_addresses.py --src atlas_tiger_addr.sqlite --out output/atlas_nav_addr.sqlite

Resumable in short steps (--seconds), like build_roads.py.
"""
import argparse
import os
import sqlite3
import sys
import time

Q = 1_000_000
L48 = ['AL', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'DC', 'FL', 'GA', 'ID', 'IL',
       'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD', 'MA', 'MI', 'MN', 'MS', 'MO',
       'MT', 'NE', 'NV', 'NH', 'NJ', 'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR',
       'PA', 'RI', 'SC', 'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY']
CHUNK = 400_000


class Deadline(Exception):
    pass


def zint(z):
    try:
        return int(z) if z else None
    except ValueError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--seconds', type=float, default=100)
    a = ap.parse_args()
    deadline = time.time() + a.seconds

    src = sqlite3.connect(f"file:{os.path.abspath(a.src)}?mode=ro&immutable=1", uri=True)
    tmp = a.out + '.tmp'
    out = sqlite3.connect(tmp)
    out.execute("PRAGMA journal_mode=TRUNCATE")
    out.execute("PRAGMA synchronous=NORMAL")
    out.executescript("""
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS names (id INTEGER PRIMARY KEY, name TEXT, norm TEXT);
        CREATE TABLE IF NOT EXISTS zip_cities (zip TEXT PRIMARY KEY, city TEXT, state TEXT);
        CREATE TABLE IF NOT EXISTS city_centers (id INTEGER PRIMARY KEY, city TEXT, state TEXT,
            lat REAL, lon REAL, address_count INTEGER, UNIQUE(city, state));
        CREATE TABLE IF NOT EXISTS streets (state TEXT, name_id INT, x0 INT, x1 INT,
            y0 INT, y1 INT, PRIMARY KEY (state, name_id)) WITHOUT ROWID;
    """)

    def done(key):
        return out.execute("SELECT 1 FROM meta WHERE key=?", ('done:' + key,)).fetchone()

    def mark(key):
        out.execute("INSERT OR REPLACE INTO meta VALUES (?, '1')", ('done:' + key,))
        out.commit()

    def check():
        if time.time() > deadline:
            raise Deadline()

    try:
        # 1. names + small tables
        if not done('names'):
            out.execute("DELETE FROM names")
            cur = src.execute("SELECT id, name, name_normalized FROM street_names")
            while True:
                rows = cur.fetchmany(50000)
                if not rows:
                    break
                out.executemany("INSERT INTO names VALUES (?,?,?)", rows)
            out.execute("DELETE FROM zip_cities")
            out.executemany("INSERT INTO zip_cities VALUES (?,?,?)",
                            [r for r in src.execute("SELECT zip, city, state FROM zip_cities")
                             if r[2] in L48])
            out.execute("DELETE FROM city_centers")
            out.executemany("INSERT INTO city_centers VALUES (?,?,?,?,?,?)",
                            [r for r in src.execute(
                                "SELECT id, city, state, lat, lon, address_count FROM city_centers")
                             if r[2] in L48])
            out.execute("CREATE INDEX IF NOT EXISTS zc_city ON zip_cities(city, state)")
            out.execute("CREATE INDEX IF NOT EXISTS cc_state ON city_centers(state)")
            out.execute("CREATE INDEX IF NOT EXISTS cc_coords ON city_centers(lat, lon)")
            mark('names')
            print("names, zip/city tables copied", flush=True)
        check()

        # 2. word index for street search
        if not done('fts'):
            out.execute("CREATE VIRTUAL TABLE IF NOT EXISTS name_fts USING fts5("
                        "norm, content='names', content_rowid='id', prefix='1 2 3')")
            out.execute("INSERT INTO name_fts(name_fts) VALUES('rebuild')")
            mark('fts')
            print("street word index built", flush=True)
        check()

        # 3. ranges, in source order (the source is grouped by state)
        max_id = src.execute("SELECT max(rowid) FROM street_ranges").fetchone()[0]
        made = set()
        for lo in range(1, max_id + 1, CHUNK):
            key = f"ranges:{lo}"
            if done(key):
                continue
            check()
            groups = {}
            for (nid, st, zl, zr, lf, lt, rf, rt, la0, lo0, la1, lo1) in src.execute(
                    "SELECT street_name_id, state, zip_left, zip_right, left_from, left_to, "
                    "right_from, right_to, start_lat, start_lon, end_lat, end_lon "
                    "FROM street_ranges WHERE rowid >= ? AND rowid < ?", (lo, lo + CHUNK)):
                if st not in L48:
                    continue
                if lf is None and lt is None and rf is None and rt is None:
                    continue
                groups.setdefault(st, []).append((
                    nid, zint(zl), zint(zr), lf, lt, rf, rt,
                    int(round(lo0 * Q)), int(round(la0 * Q)),
                    int(round(lo1 * Q)), int(round(la1 * Q))))
            for st, rows in groups.items():
                t = f"r_{st}"
                if t not in made:
                    out.execute(f"CREATE TABLE IF NOT EXISTS {t} (name_id INT, zl INT, zr INT, "
                                "lf INT, lt INT, rf INT, rt INT, x0 INT, y0 INT, x1 INT, y1 INT)")
                    made.add(t)
                out.executemany(f"INSERT INTO {t} VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
            out.execute("INSERT OR REPLACE INTO meta VALUES (?, '1')", ('done:' + key,))
            out.commit()
            print(f"ranges {lo // CHUNK + 1}/{(max_id + CHUNK - 1) // CHUNK}", flush=True)

        # 4. per state: street index + street boxes
        for st in L48:
            if done('state:' + st):
                continue
            check()
            t = f"r_{st}"
            if not out.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
                mark('state:' + st)
                continue
            out.execute(f"CREATE INDEX IF NOT EXISTS i_{st} ON {t}(name_id)")
            out.execute("DELETE FROM streets WHERE state=?", (st,))
            out.execute(f"INSERT INTO streets SELECT ?, name_id, "
                        f"min(min(x0,x1)), max(max(x0,x1)), min(min(y0,y1)), max(max(y0,y1)) "
                        f"FROM {t} GROUP BY name_id", (st,))
            mark('state:' + st)
            print(f"state {st} indexed", flush=True)

        out.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", {
            'format': 'atlas-nav-addr-1', 'units_per_degree': str(Q),
            'area': 'lower48+DC', 'built': time.strftime('%Y-%m-%d'),
            'source': 'US Census TIGER/Line 2023 ADDRFEAT (via atlas_tiger_addr.sqlite)',
        }.items())
        out.commit()
        out.close()
        os.replace(tmp, a.out)
        print(f"DONE: {a.out}  {os.path.getsize(a.out)/1e9:.2f} GB", flush=True)
    except Deadline:
        out.close()
        print("paused (time limit) - run again to continue", flush=True)
        sys.exit(3)


if __name__ == '__main__':
    main()
