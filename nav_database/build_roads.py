#!/usr/bin/env python3
"""
ATLAS NAV - road map database builder (lower 48 states + DC)

Reads the big Atlas SpatiaLite database READ-ONLY and writes a small,
fast, plain-SQLite map database made for the Pi Zero 2W.

    python3 build_roads.py --src /path/atlas_usa_roads.sqlite --out output/atlas_nav_map.sqlite

What it keeps (only what Atlas actually draws):
  roads    motorway, trunk, primary, secondary, tertiary (+ links),
           residential / unclassified / living_street, service
           (driveways, parking aisles and drive-throughs are dropped)
  water    rivers, streams, canals, coastline, lakes (natural=water)
  borders  state lines (admin_level 4) and county lines (admin_level 6)

How it is laid out:
  * 4 detail layers, each with its own spatial index (R-tree):
        layer 0  zoom 4-8    freeways, big lakes, coast, states
        layer 1  zoom 9-11   + highways, rivers, counties
        layer 2  zoom 12-13  + secondary/tertiary roads, streams
        layer 3  zoom 14-18  everything at full detail
    The map only asks the layer for its zoom, and only for what is on
    screen, so the work per redraw stays small at every zoom.
  * Lines are pre-simplified per layer (no work for the Pi at draw time)
    and, on layers 0-1, joined into long chains.
  * Geometry is stored as small integers (millionths of a degree,
    16-bit steps) - about 4 bytes a point instead of 16+.
  * Rows are written in map order (Morton/Z-order) so one screen's worth
    of data sits close together on the SD card.

Resumable: progress is kept in a staging file next to the output.
No extra libraries needed (standard Python only).
"""
import argparse
import math
import os
import re
import sqlite3
import struct
import sys
import time
from array import array
from multiprocessing import Pool

# Lower 48 + DC
L48 = (-125.0, 24.3, -66.8, 49.5)  # min_lon, min_lat, max_lon, max_lat
Q = 1_000_000  # coordinate units per degree

# ---------------------------------------------------------------- kinds
K_MOTORWAY, K_TRUNK, K_PRIMARY, K_SECONDARY, K_TERTIARY = 1, 2, 3, 4, 5
K_STREET, K_SERVICE = 6, 7
K_MOTORWAY_LINK, K_TRUNK_LINK, K_PRIMARY_LINK = 11, 12, 13
K_SECONDARY_LINK, K_TERTIARY_LINK = 14, 15
K_RIVER, K_STREAM, K_CANAL, K_COAST = 20, 21, 22, 23
K_LAKE = 30
K_STATE, K_COUNTY = 40, 41

HIGHWAY_KIND = {
    'motorway': K_MOTORWAY, 'trunk': K_TRUNK, 'primary': K_PRIMARY,
    'secondary': K_SECONDARY, 'tertiary': K_TERTIARY,
    'motorway_link': K_MOTORWAY_LINK, 'trunk_link': K_TRUNK_LINK,
    'primary_link': K_PRIMARY_LINK, 'secondary_link': K_SECONDARY_LINK,
    'tertiary_link': K_TERTIARY_LINK,
    'residential': K_STREET, 'unclassified': K_STREET,
    'living_street': K_STREET, 'service': K_SERVICE,
}
WATERWAY_KIND = {'river': K_RIVER, 'stream': K_STREAM, 'canal': K_CANAL}
SERVICE_DROP = ('driveway', 'parking_aisle', 'drive-through')

# Which kinds go in which layer, and the simplify tolerance (metres)
LAYERS = {
    0: dict(zoom=(4, 8), tol=250.0,
            kinds={K_MOTORWAY, K_TRUNK, K_COAST, K_STATE}, lake_km2=40.0),
    1: dict(zoom=(9, 11), tol=35.0,
            kinds={K_MOTORWAY, K_TRUNK, K_PRIMARY, K_RIVER, K_COAST,
                   K_STATE, K_COUNTY}, lake_km2=1.0),
    2: dict(zoom=(12, 13), tol=6.0,
            kinds={K_MOTORWAY, K_TRUNK, K_PRIMARY, K_SECONDARY, K_TERTIARY,
                   K_MOTORWAY_LINK, K_TRUNK_LINK, K_PRIMARY_LINK,
                   K_SECONDARY_LINK, K_TERTIARY_LINK,
                   K_RIVER, K_STREAM, K_CANAL, K_COAST, K_STATE, K_COUNTY},
            lake_km2=0.05),
    3: dict(zoom=(14, 18), tol=0.8,
            kinds=set(HIGHWAY_KIND.values()) | {K_RIVER, K_STREAM, K_CANAL,
                                                K_COAST, K_STATE, K_COUNTY},
            lake_km2=0.002),
}
MERGE_LAYERS = (0, 1)

REF_RE = re.compile(r'"ref"=>"([^"]*)"')
SERVICE_RE = re.compile(r'"service"=>"([^"]*)"')
STATE_FIPS_RE = re.compile(r'"nist:state_fips"=>"0*(\d+)"')

# ------------------------------------------------------- blob reading

def mbr(blob):
    return struct.unpack_from('<4d', blob, 6)


def read_linestring(blob):
    """SpatiaLite LINESTRING blob -> list of (lon, lat)"""
    cls = struct.unpack_from('<i', blob, 39)[0]
    if cls != 2:
        return None
    n = struct.unpack_from('<i', blob, 43)[0]
    d = struct.unpack_from('<%dd' % (2 * n), blob, 47)
    return list(zip(d[0::2], d[1::2]))


def read_multipolygon(blob):
    """SpatiaLite MULTIPOLYGON blob -> list of polygons, each a list of
    rings (outer first), ring = list of (lon, lat)"""
    cls = struct.unpack_from('<i', blob, 39)[0]
    off = 43
    polys = []
    if cls == 6:
        npoly = struct.unpack_from('<i', blob, off)[0]
        off += 4
    elif cls == 3:
        npoly = 1
        off -= 5  # pretend there is an entity header in front
    else:
        return []
    for _ in range(npoly):
        off += 5  # 0x69 entity marker + class int
        nr = struct.unpack_from('<i', blob, off)[0]
        off += 4
        rings = []
        for _ in range(nr):
            n = struct.unpack_from('<i', blob, off)[0]
            off += 4
            d = struct.unpack_from('<%dd' % (2 * n), blob, off)
            off += 16 * n
            rings.append(list(zip(d[0::2], d[1::2])))
        polys.append(rings)
    return polys

# ------------------------------------------------ geometry utilities

def quantize(pts):
    out = []
    last = None
    for lon, lat in pts:
        p = (int(round(lon * Q)), int(round(lat * Q)))
        if p != last:
            out.append(p)
            last = p
    return out


def simplify(pts, tol_m):
    """Douglas-Peucker on quantized points (tolerance in metres)."""
    n = len(pts)
    if n < 3 or tol_m <= 0:
        return pts
    lat0 = pts[0][1] / Q
    kx = 0.111319 * math.cos(math.radians(lat0))  # metres per unit (lon)
    ky = 0.110574                                  # metres per unit (lat)
    xs = [p[0] * kx for p in pts]
    ys = [p[1] * ky for p in pts]
    keep = bytearray(n)
    keep[0] = keep[-1] = 1
    stack = [(0, n - 1)]
    tol2 = tol_m * tol_m
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        ax, ay, bx, by = xs[a], ys[a], xs[b], ys[b]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            px, py = xs[i] - ax, ys[i] - ay
            if L2 == 0:
                d2 = px * px + py * py
            else:
                c = px * dy - py * dx
                d2 = c * c / L2
            if d2 > best:
                best, bi = d2, i
        if best > tol2:
            keep[bi] = 1
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def encode(parts):
    """parts: list of point lists (ints). Returns blob:
    uint32 nparts, then per part: uint32 n, int32 x0, int32 y0,
    then (n-1) pairs of int16 steps. Long steps are split with
    in-between points on the same straight line."""
    out = bytearray(struct.pack('<I', len(parts)))
    for pts in parts:
        fixed = [pts[0]]
        for x, y in pts[1:]:
            px, py = fixed[-1]
            dx, dy = x - px, y - py
            m = max(abs(dx), abs(dy))
            if m > 32767:
                k = m // 32767 + 1
                for j in range(1, k):
                    fixed.append((px + dx * j // k, py + dy * j // k))
            fixed.append((x, y))
        d = array('h')
        px, py = fixed[0]
        for x, y in fixed[1:]:
            d.append(x - px)
            d.append(y - py)
            px, py = x, y
        out += struct.pack('<Iii', len(fixed), fixed[0][0], fixed[0][1])
        out += d.tobytes()
    return bytes(out)


def bbox_of(parts):
    xs = [p[0] for pts in parts for p in pts]
    ys = [p[1] for pts in parts for p in pts]
    return min(xs), max(xs), min(ys), max(ys)


def morton(x, y):
    """Z-order key from a quantized point (lower 48 frame, 16 bits each)"""
    gx = int((x / Q - L48[0]) / (L48[2] - L48[0]) * 65535)
    gy = int((y / Q - L48[1]) / (L48[3] - L48[1]) * 65535)
    gx = min(max(gx, 0), 65535)
    gy = min(max(gy, 0), 65535)
    k = 0
    for i in range(16):
        k |= ((gx >> i) & 1) << (2 * i) | ((gy >> i) & 1) << (2 * i + 1)
    return k


def in_l48(b):
    minx, miny, maxx, maxy = b
    return not (maxx < L48[0] or minx > L48[2] or maxy < L48[1] or miny > L48[3])


def ring_area_km2(ring):
    if len(ring) < 3:
        return 0.0
    lat0 = math.radians(ring[0][1])
    kx = 111.319 * math.cos(lat0)
    ky = 110.574
    a = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        a += (x1 * kx) * (y2 * ky) - (x2 * kx) * (y1 * ky)
    return abs(a) / 2.0

BAD_LOG = []


def safe_rows(con, q, lo, hi):
    """Yield rows for rowid range [lo, hi). If the old database has a
    damaged page, split the range and skip only the unreadable rows."""
    try:
        rows = con.execute(q, (lo, hi)).fetchall()
    except sqlite3.DatabaseError:
        if hi - lo <= 64:
            BAD_LOG.append(lo)
            return
        mid = (lo + hi) // 2
        yield from safe_rows(con, q, lo, mid)
        yield from safe_rows(con, q, mid, hi)
        return
    yield from rows

# --------------------------------------------------- worker: lines

def work_lines(args):
    src, lo, hi = args
    con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
    rows = []
    q = ("SELECT highway, waterway, name, other_tags, GEOMETRY FROM lines "
         "WHERE rowid >= ? AND rowid < ? AND (highway IS NOT NULL "
         "OR waterway IS NOT NULL OR other_tags LIKE '%\"natural\"=>\"coastline\"%')")
    for hw, ww, name, tags, blob in safe_rows(con, q, lo, hi):
        if not blob:
            continue
        kind = None
        if hw:
            kind = HIGHWAY_KIND.get(hw)
            if kind == K_SERVICE and tags:
                m = SERVICE_RE.search(tags)
                if m and m.group(1) in SERVICE_DROP:
                    continue
        if kind is None and ww:
            kind = WATERWAY_KIND.get(ww)
        if kind is None and tags and '"natural"=>"coastline"' in tags:
            kind = K_COAST
        if kind is None:
            continue
        if not in_l48(mbr(blob)):
            continue
        pts = read_linestring(blob)
        if not pts or len(pts) < 2:
            continue
        q_pts = quantize(pts)
        if len(q_pts) < 2:
            continue
        ref = None
        if tags and kind in (K_MOTORWAY, K_TRUNK, K_PRIMARY, K_SECONDARY,
                             K_MOTORWAY_LINK, K_TRUNK_LINK):
            m = REF_RE.search(tags)
            if m:
                ref = m.group(1)[:24]
        nm = name[:40] if name and kind < K_RIVER or (name and kind in (K_RIVER, K_CANAL)) else None
        for layer, spec in LAYERS.items():
            if kind not in spec['kinds']:
                continue
            s = simplify(q_pts, spec['tol'])
            if len(s) < 2:
                continue
            if layer in MERGE_LAYERS and kind < K_RIVER:
                # keep raw points for chaining; encoded after merge
                rows.append(('M', layer, kind, nm, ref, s))
            else:
                rows.append(('F', layer, kind, nm, ref, s))
    con.close()
    if BAD_LOG:
        print(f"  skipped {len(BAD_LOG)} unreadable blocks (<=64 rows) near rowid {BAD_LOG[0]}", flush=True)
        BAD_LOG.clear()
    out = []
    for tag, layer, kind, nm, ref, s in rows:
        if tag == 'M':
            out.append((tag, layer, kind, nm, ref, array('i', [c for p in s for c in p]).tobytes()))
        else:
            b = bbox_of([s])
            out.append((tag, layer, kind, nm, ref, encode([s]), b, morton(s[len(s) // 2][0], s[len(s) // 2][1])))
    return lo, out

# ------------------------------------------------ worker: lakes

def work_lakes(args):
    src, lo, hi = args
    con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
    out = []
    q = ('SELECT name, GEOMETRY FROM multipolygons WHERE rowid >= ? AND rowid < ? '
         'AND "natural" = \'water\'')
    for name, blob in con.execute(q, (lo, hi)):
        if not blob or not in_l48(mbr(blob)):
            continue
        for rings in read_multipolygon(blob):
            if not rings or len(rings[0]) < 4:
                continue
            area = ring_area_km2(rings[0])
            for layer, spec in LAYERS.items():
                if area < spec['lake_km2']:
                    continue
                parts = []
                for i, r in enumerate(rings):
                    if i > 0 and ring_area_km2(r) < spec['lake_km2'] / 4:
                        continue  # skip tiny islands at this detail
                    s = simplify(quantize(r), spec['tol'])
                    if len(s) >= 4:
                        parts.append(s)
                if not parts:
                    continue
                b = bbox_of(parts)
                mp = parts[0][0]
                out.append(('F', layer, K_LAKE, (name or '')[:40] or None, None,
                            encode(parts), b, morton(mp[0], mp[1])))
    con.close()
    return lo, out

# ------------------------------------------------- borders (small)

def build_borders(src):
    """State + county outlines. California's state shape in the source
    is cut short and Kentucky's is missing, so those two are rebuilt
    from their county shapes (edges shared by two counties cancel)."""
    con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
    out = []
    rebuild = {'6': 'California', '21': 'Kentucky'}
    county_rings = {k: [] for k in rebuild}

    def add_rings(kind, name, rings_q):
        for layer, spec in LAYERS.items():
            if kind not in spec['kinds']:
                continue
            for r in rings_q:
                s = simplify(r, spec['tol'])
                if len(s) < 2:
                    continue
                out.append(('F', layer, kind, name, None, encode([s]), bbox_of([s]),
                            morton(s[0][0], s[0][1])))

    for name, level, tags, blob in con.execute(
            "SELECT name, admin_level, other_tags, GEOMETRY FROM boundaries "
            "WHERE admin_level IN ('4','6')"):
        if not blob or not in_l48(mbr(blob)):
            continue
        rings = [quantize(r) for poly in read_multipolygon(blob) for r in poly]
        if level == '4':
            if name in rebuild.values():
                continue
            add_rings(K_STATE, name, rings)
        else:
            add_rings(K_COUNTY, name, rings)
            m = STATE_FIPS_RE.search(tags or '')
            fips = m.group(1) if m else None
            if fips is None and tags:
                for f, st in rebuild.items():
                    if (', %s' % st) in tags:
                        fips = f
            if fips in county_rings:
                county_rings[fips].extend(rings)
    con.close()

    for fips, rings in county_rings.items():
        edges = {}
        for r in rings:
            for a, b in zip(r, r[1:]):
                key = (a, b) if a <= b else (b, a)
                edges[key] = edges.get(key, 0) + 1
        outer = [k for k, v in edges.items() if v == 1]
        # chain edges into polylines
        adj = {}
        for a, b in outer:
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
        used = set()
        lines = []
        for a, b in outer:
            if (a, b) in used:
                continue
            used.add((a, b))
            line = [a, b]
            while True:
                nxt = None
                for c in adj.get(line[-1], ()):
                    k = (line[-1], c) if line[-1] <= c else (c, line[-1])
                    if k not in used:
                        nxt, kk = c, k
                        break
                if nxt is None:
                    break
                used.add(kk)
                line.append(nxt)
            lines.append(line)
        print(f"  rebuilt {rebuild[fips]} border from {len(rings)} county rings "
              f"-> {len(lines)} lines", flush=True)
        add_rings(K_STATE, rebuild[fips], lines)
    return out

# ---------------------------------------------- merge (layers 0-1)

def merge_chains(segs):
    """segs: list of (kind, name, ref, pts). Joins pieces of the same
    road (same kind + ref/name) that meet end to end, but never through
    a junction where 3+ pieces meet."""
    from collections import defaultdict
    groups = defaultdict(list)
    for kind, nm, ref, pts in segs:
        groups[(kind, ref or nm)].append([pts, nm, ref])
    merged = []
    for (kind, _), items in groups.items():
        ends = defaultdict(list)
        for i, it in enumerate(items):
            ends[it[0][0]].append(i)
            ends[it[0][-1]].append(i)
        alive = [True] * len(items)
        for i in range(len(items)):
            if not alive[i]:
                continue
            pts = list(items[i][0])
            alive[i] = False
            for direction in (1, 0):
                while True:
                    tip = pts[-1] if direction else pts[0]
                    cand = [j for j in ends.get(tip, ()) if alive[j]]
                    if len(ends.get(tip, ())) != 2 or len(cand) != 1:
                        break
                    j = cand[0]
                    alive[j] = False
                    q = items[j][0]
                    if direction:
                        pts.extend(q[1:] if q[0] == tip else list(reversed(q))[1:])
                    else:
                        add = q if q[-1] == tip else list(reversed(q))
                        pts[:0] = add[:-1]
            merged.append((kind, items[i][1], items[i][2], pts))
    return merged

# ------------------------------------------------------------ main

SCHEMA = """
CREATE TABLE IF NOT EXISTS stage_merge (layer INT, kind INT, name TEXT, ref TEXT, pts BLOB);
CREATE TABLE IF NOT EXISTS done (job TEXT PRIMARY KEY);
"""
NB = 64          # spatial buckets per layer for staging (by Morton key)
MK_SHIFT = 26    # 32-bit Morton key >> 26 -> 0..63


def stage_table(st, layer, bucket, made=set()):
    name = f"s{layer}_{bucket}"
    if name not in made:
        st.execute(f"CREATE TABLE IF NOT EXISTS {name} (kind INT, name TEXT, ref TEXT, "
                   "geom BLOB, minx INT, maxx INT, miny INT, maxy INT, mk INT)")
        made.add(name)
    return name


def stage_rows(st, rows):
    groups = {}
    m = []
    for r in rows:
        if r[0] == 'F':
            _, layer, kind, nm, ref, blob, b, mk = r
            groups.setdefault((layer, mk >> MK_SHIFT), []).append(
                (kind, nm, ref, blob, b[0], b[1], b[2], b[3], mk))
        else:
            m.append(r[1:])
    for (layer, bucket), rs in groups.items():
        st.executemany(f"INSERT INTO {stage_table(st, layer, bucket)} VALUES (?,?,?,?,?,?,?,?,?)", rs)
    if m:
        st.executemany("INSERT INTO stage_merge VALUES (?,?,?,?,?)", m)


def is_done(st, key):
    return st.execute("SELECT 1 FROM done WHERE job=?", (key,)).fetchone() is not None


STAGE_RO = False


def mark(st, key):
    if STAGE_RO:
        return  # staging file locked by Windows: progress is kept in the output file
    st.execute("INSERT OR IGNORE INTO done VALUES (?)", (key,))
    st.commit()


class Deadline(Exception):
    pass


def run_jobs(st, func, src, max_rowid, chunk, label, workers, deadline):
    jobs = [(src, lo, lo + chunk) for lo in range(1, max_rowid + 1, chunk)
            if not is_done(st, f"{label}:{lo}")]
    total = (max_rowid + chunk - 1) // chunk
    print(f"{label}: {total - len(jobs)}/{total} chunks done", flush=True)
    if not jobs:
        return
    pool = Pool(workers)
    try:
        for lo, rows in pool.imap_unordered(func, jobs):
            stage_rows(st, rows)
            st.execute("INSERT INTO done VALUES (?)", (f"{label}:{lo}",))
            st.commit()
            if time.time() > deadline:
                raise Deadline()
    finally:
        pool.terminate()
        pool.join()
    print(f"{label}: all chunks done", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--chunk', type=int, default=250000)
    ap.add_argument('--seconds', type=float, default=150,
                    help='stop cleanly after this long; run again to continue')
    a = ap.parse_args()
    deadline = time.time() + a.seconds

    stage_path = a.out + '.stage'
    global STAGE_RO
    try:
        if os.path.exists(stage_path):
            open(stage_path, 'r+b').close()
        st = sqlite3.connect(stage_path)
        st.execute("PRAGMA journal_mode=TRUNCATE")
        st.execute("PRAGMA synchronous=OFF")
        st.executescript(SCHEMA)
    except (PermissionError, sqlite3.OperationalError):
        print("staging file is read-only right now; continuing read-only", flush=True)
        STAGE_RO = True
        st = sqlite3.connect(f"file:{os.path.abspath(stage_path)}?mode=ro", uri=True)

    src = os.path.abspath(a.src)
    con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
    max_lines = con.execute("SELECT max(rowid) FROM lines").fetchone()[0]
    max_mp = con.execute("SELECT max(rowid) FROM multipolygons").fetchone()[0]
    con.close()

    try:
        if not is_done(st, 'borders'):
            print("borders...", flush=True)
            stage_rows(st, build_borders(src))
            mark(st, 'borders')
        run_jobs(st, work_lakes, src, max_mp, a.chunk, 'lakes', a.workers, deadline)
        run_jobs(st, work_lines, src, max_lines, a.chunk, 'lines', a.workers, deadline)

        if not STAGE_RO:
            st.execute("CREATE INDEX IF NOT EXISTS sm_lk ON stage_merge(layer, kind)")
        for layer in MERGE_LAYERS:
            for mkind in sorted(k for k in LAYERS[layer]['kinds'] if k < K_RIVER):
                key = f"merge:{layer}:{mkind}"
                if is_done(st, key):
                    continue
                if time.time() > deadline:
                    raise Deadline()
                segs = []
                for kind, nm, ref, blob in st.execute(
                        "SELECT kind, name, ref, pts FROM stage_merge WHERE layer=? AND kind=?",
                        (layer, mkind)):
                    v = array('i')
                    v.frombytes(blob)
                    segs.append((kind, nm, ref, list(zip(v[0::2], v[1::2]))))
                before = len(segs)
                merged = merge_chains(segs)
                del segs
                rows = []
                for kind, nm, ref, pts in merged:
                    pts = simplify(pts, LAYERS[layer]['tol'])
                    mid = pts[len(pts) // 2]
                    rows.append(('F', layer, kind, nm, ref, encode([pts]), bbox_of([pts]),
                                 morton(mid[0], mid[1])))
                stage_rows(st, rows)
                st.commit()
                mark(st, key)
                print(f"merge layer {layer} kind {mkind}: {before} pieces -> {len(merged)}", flush=True)

        write_final(st, a.out, src, deadline)
    except Deadline:
        print("paused (time limit) - run again to continue", flush=True)
        st.close()
        sys.exit(3)
    st.close()


def write_final(st, out_path, src, deadline):
    tmp = out_path + '.tmp'
    out = sqlite3.connect(tmp)
    # Real journal here: if a step is cut off mid-bucket, SQLite rolls the
    # half-written bucket back on the next run instead of corrupting the file.
    out.execute("PRAGMA journal_mode=TRUNCATE")
    out.execute("PRAGMA synchronous=NORMAL")
    out.executescript("""
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS names (id INTEGER PRIMARY KEY, name TEXT, ref TEXT,
            UNIQUE(name, ref));
        CREATE TABLE IF NOT EXISTS f (id INTEGER PRIMARY KEY, layer INT, kind INT,
            name_id INT, geom BLOB);
    """)
    for L in LAYERS:
        out.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS rt{L} USING "
                    "rtree_i32(id, minx, maxx, miny, maxy)")
    out.commit()
    tables = {r[0] for r in st.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    next_nid = [(out.execute("SELECT max(id) FROM names").fetchone()[0] or 0) + 1]

    def name_ids(pairs):
        """(name, ref) pairs -> ids, adding new ones (looked up in the
        output file so nothing big is held in memory between steps)"""
        ids = {}
        new = []
        for p in pairs:
            row = out.execute("SELECT id FROM names WHERE name IS ? AND ref IS ?", p).fetchone()
            if row:
                ids[p] = row[0]
            else:
                ids[p] = next_nid[0]
                new.append((next_nid[0], p[0], p[1]))
                next_nid[0] += 1
        return ids, new

    out.execute("CREATE INDEX IF NOT EXISTS names_nr ON names(name, ref)")
    out.commit()
    for L in LAYERS:
        for b in range(NB):
            key = f"final:{L}:{b}"
            t = f"s{L}_{b}"
            if t not in tables or is_done(st, key):
                continue
            if out.execute("SELECT 1 FROM meta WHERE key=?", (key,)).fetchone():
                mark(st, key)
                continue
            if time.time() > deadline:
                out.close()
                raise Deadline()
            rows = st.execute(f"SELECT mk, rowid, kind, name, ref, geom, minx, maxx, miny, maxy "
                              f"FROM {t}").fetchall()
            rows.sort()
            SLICE = 250000
            for off in range(0, len(rows), SLICE):
                skey = f"{key}@{off}"
                if out.execute("SELECT 1 FROM meta WHERE key=?", (skey,)).fetchone():
                    continue
                if time.time() > deadline:
                    out.close()
                    raise Deadline()
                part = rows[off:off + SLICE]
                pairs = {(r[3], r[4]) for r in part if r[3] or r[4]}
                ids, nrows = name_ids(pairs)
                fid = out.execute("SELECT max(id) FROM f").fetchone()[0] or 0
                frows, rrows = [], []
                for mk, _rid, kind, nm, ref, geom, x0, x1, y0, y1 in part:
                    fid += 1
                    frows.append((fid, L, kind, ids.get((nm, ref)) if (nm or ref) else None, geom))
                    rrows.append((fid, x0, x1, y0, y1))
                out.executemany("INSERT INTO names VALUES (?,?,?)", nrows)
                out.executemany("INSERT INTO f VALUES (?,?,?,?,?)", frows)
                out.executemany(f"INSERT INTO rt{L} VALUES (?,?,?,?,?)", rrows)
                out.execute("INSERT INTO meta VALUES (?, 'done')", (skey,))
                out.commit()
                print(f"  layer {L} bucket {b} rows {off}-{off + len(part)} of {len(rows)}", flush=True)
            del rows
            out.execute("INSERT OR REPLACE INTO meta VALUES (?, 'done')", (key,))
            out.commit()
            mark(st, key)
            print(f"wrote layer {L} bucket {b}", flush=True)
    meta = {
        'format': 'atlas-nav-map-1', 'units_per_degree': str(Q),
        'area': 'lower48+DC', 'built': time.strftime('%Y-%m-%d'),
        'layers': ';'.join(f"{L}:{s['zoom'][0]}-{s['zoom'][1]}" for L, s in LAYERS.items()),
        'source': os.path.basename(src) + ' (OpenStreetMap contributors, ODbL)',
    }
    out.execute("DELETE FROM meta WHERE key LIKE 'final:%'")
    out.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", meta.items())
    out.commit()
    n = out.execute("SELECT count(*) FROM f").fetchone()[0]
    out.close()
    os.replace(tmp, out_path)
    print(f"DONE: {out_path}  {os.path.getsize(out_path)/1e9:.2f} GB, {n} features", flush=True)


if __name__ == '__main__':
    main()
