"""
ATLAS NAV - map data reader (Pi Zero 2W build)

Reads the compact map database made by nav_database/build_roads.py.
Only what is inside the screen is ever read: every query is an R-tree
lookup on the current view box, on the one detail layer that matches
the zoom. Nothing is kept in memory between redraws.

Geometry format (per feature): uint32 nparts, then per part
uint32 n, int32 x0, int32 y0, then (n-1) int16 (dx, dy) pairs.
Units are millionths of a degree.
"""
import math
import os
import sqlite3
import struct
import threading

import numpy as np

Q = 1_000_000

# Feature kinds (must match build_roads.py)
K_MOTORWAY, K_TRUNK, K_PRIMARY, K_SECONDARY, K_TERTIARY = 1, 2, 3, 4, 5
K_STREET, K_SERVICE = 6, 7
K_MOTORWAY_LINK, K_TRUNK_LINK, K_PRIMARY_LINK = 11, 12, 13
K_SECONDARY_LINK, K_TERTIARY_LINK = 14, 15
K_RIVER, K_STREAM, K_CANAL, K_COAST = 20, 21, 22, 23
K_LAKE = 30
K_STATE, K_COUNTY = 40, 41

ROAD_KINDS = (K_MOTORWAY, K_TRUNK, K_PRIMARY, K_SECONDARY, K_TERTIARY,
              K_STREET, K_SERVICE, K_MOTORWAY_LINK, K_TRUNK_LINK,
              K_PRIMARY_LINK, K_SECONDARY_LINK, K_TERTIARY_LINK)

# kind -> the old road type names the styles in config.py use
KIND_NAME = {
    K_MOTORWAY: 'motorway', K_TRUNK: 'trunk', K_PRIMARY: 'primary',
    K_SECONDARY: 'secondary', K_TERTIARY: 'tertiary',
    K_STREET: 'residential', K_SERVICE: 'service',
    K_MOTORWAY_LINK: 'motorway', K_TRUNK_LINK: 'trunk',
    K_PRIMARY_LINK: 'primary', K_SECONDARY_LINK: 'secondary',
    K_TERTIARY_LINK: 'tertiary',
    K_RIVER: 'river', K_STREAM: 'stream', K_CANAL: 'river',
    K_COAST: 'coastline', K_LAKE: 'water',
}

_HDR = struct.Struct('<Iii')


def layer_for_zoom(zoom):
    if zoom <= 8:
        return 0
    if zoom <= 11:
        return 1
    if zoom <= 13:
        return 2
    return 3


def decode(blob):
    """Geometry blob -> list of (xs, ys) int64 numpy arrays (units)."""
    nparts = struct.unpack_from('<I', blob, 0)[0]
    off = 4
    parts = []
    for _ in range(nparts):
        n, x0, y0 = _HDR.unpack_from(blob, off)
        off += 12
        if n > 1:
            d = np.frombuffer(blob, dtype='<i2', count=2 * (n - 1), offset=off)
            off += 4 * (n - 1)
            xs = np.empty(n, dtype=np.int64)
            ys = np.empty(n, dtype=np.int64)
            xs[0] = x0
            ys[0] = y0
            np.cumsum(d[0::2], out=xs[1:])
            np.cumsum(d[1::2], out=ys[1:])
            xs[1:] += x0
            ys[1:] += y0
        else:
            xs = np.array([x0], dtype=np.int64)
            ys = np.array([y0], dtype=np.int64)
        parts.append((xs, ys))
    return parts


class View:
    """One screen view: centre, zoom and the maths to turn map units
    into screen pixels. East-west is scaled by cos(latitude) so shapes
    are true (the old map stretched them about 20% sideways)."""

    def __init__(self, center_lat, center_lon, zoom, width, height, margin=8):
        self.center_lat = center_lat
        self.center_lon = center_lon
        self.zoom = zoom
        self.width = width
        self.height = height
        self.cx = width / 2.0
        self.cy = height / 2.0
        px_per_deg = (2 ** zoom * 256) / 360.0
        self.ky = px_per_deg / Q                       # pixels per unit (lat)
        self.kx = self.ky * math.cos(math.radians(center_lat))
        self.ux = center_lon * Q
        self.uy = center_lat * Q
        # view box in units, with a small margin so lines leaving the
        # edge are drawn to the edge
        hw = (width / 2.0 + margin) / self.kx
        hh = (height / 2.0 + margin) / self.ky
        self.box = (int(self.ux - hw), int(self.ux + hw),
                    int(self.uy - hh), int(self.uy + hh))

    def to_px(self, xs, ys):
        """numpy unit arrays -> list of (x, y) int pixel tuples"""
        px = (self.cx + (xs - self.ux) * self.kx).astype(np.int32)
        py = (self.cy - (ys - self.uy) * self.ky).astype(np.int32)
        return list(zip(px.tolist(), py.tolist()))

    def point(self, lat, lon):
        return (int(self.cx + (lon * Q - self.ux) * self.kx),
                int(self.cy - (lat * Q - self.uy) * self.ky))

    def latlon(self, x, y):
        lon = (self.ux + (x - self.cx) / self.kx) / Q
        lat = (self.uy - (y - self.cy) / self.ky) / Q
        return lat, lon

    def bbox_deg(self):
        x0, x1, y0, y1 = self.box
        return x0 / Q, x1 / Q, y0 / Q, y1 / Q


class MapData:
    """Read-only access to the map database. Safe to call from the
    render thread (one connection per thread)."""

    def __init__(self, path):
        self.path = path
        self.available = bool(path) and os.path.exists(path)
        self._local = threading.local()

    def _con(self):
        con = getattr(self._local, 'con', None)
        if con is None:
            con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True,
                                  check_same_thread=False)
            con.execute("PRAGMA cache_size=-2048")   # 2 MB page cache
            con.execute("PRAGMA mmap_size=0")
            self._local.con = con
        return con

    def close(self):
        con = getattr(self._local, 'con', None)
        if con is not None:
            con.close()
            self._local.con = None

    def query(self, view, kinds, layer=None):
        """Features of the given kinds whose box touches the view.
        Yields (kind, name_id, blob) - nothing outside the screen."""
        if not self.available or not kinds:
            return
        if layer is None:
            layer = layer_for_zoom(view.zoom)
        x0, x1, y0, y1 = view.box
        kl = ','.join(str(int(k)) for k in kinds)
        sql = (f"SELECT f.kind, f.name_id, f.geom FROM rt{layer} r "
               f"JOIN f ON f.id = r.id "
               f"WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ? "
               f"AND f.kind IN ({kl})")
        yield from self._con().execute(sql, (x0, x1, y0, y1))

    def count(self, view, kinds, layer=None):
        if not self.available or not kinds:
            return 0
        if layer is None:
            layer = layer_for_zoom(view.zoom)
        x0, x1, y0, y1 = view.box
        kl = ','.join(str(int(k)) for k in kinds)
        return self._con().execute(
            f"SELECT count(*) FROM rt{layer} r JOIN f ON f.id = r.id "
            f"WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ? "
            f"AND f.kind IN ({kl})", (x0, x1, y0, y1)).fetchone()[0]

    def names(self, ids):
        """name_id list -> {id: (name, ref)}"""
        ids = [i for i in set(ids) if i]
        out = {}
        con = self._con()
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = ','.join('?' * len(chunk))
            for nid, nm, ref in con.execute(
                    f"SELECT id, name, ref FROM names WHERE id IN ({q})", chunk):
                out[nid] = (nm, ref)
        return out
