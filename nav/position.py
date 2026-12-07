"""
Where am I? One answer for SAT/NAV, the COMM map and the MESH distances
(Jase, 2026-12-07):
  1. our own radio's GPS (Heltec V4 with a GPS module), read by the mesh
     service, when it has a fix;
  2. else nav SETTINGS > USER LOCATION = override (the HOME position set with
     an address), saved in nav/settings.json;
  3. else unknown (None).
"""
import json
import math
import os

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'settings.json')
GPS_MAX_AGE_S = 1800          # an older GPS fix is ignored


def home_position():
    try:
        with open(SETTINGS_FILE) as f:
            st = json.load(f)
        if st.get('user_location') == 'override' and st.get('override_lat') is not None:
            return float(st['override_lat']), float(st['override_lon'])
    except Exception:
        pass
    return None


def gps_position(shared_state=None, mesh=None):
    mesh = mesh or (shared_state or {}).get('mesh_service')
    try:
        if mesh is not None and getattr(mesh, 'connected', False):
            return mesh.get_my_position(max_age=GPS_MAX_AGE_S)
    except Exception:
        pass
    return None


def my_position(shared_state=None, mesh=None):
    """(lat, lon, source) with source 'GPS' or 'HOME', or None."""
    p = gps_position(shared_state, mesh)
    if p:
        return p[0], p[1], 'GPS'
    h = home_position()
    if h:
        return h[0], h[1], 'HOME'
    return None


def distance_miles(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2 +
         math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(a)))


def short_distance(miles):
    """'0.3', '12', '840' - fits a narrow column (miles)."""
    if miles < 10:
        return f"{miles:.1f}"
    return f"{miles:.0f}"
