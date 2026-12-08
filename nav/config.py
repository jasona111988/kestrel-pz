"""
ATLAS Configuration
All tunables in one place
"""

# =============================================================================
# DISPLAY
# =============================================================================
SCREEN_WIDTH = 480
SCREEN_HEIGHT = 480
SCREEN_CENTER_X = 240
SCREEN_CENTER_Y = 240
SCREEN_RADIUS = 240  # Round display
FPS = 30

# =============================================================================
# COLORS (Amber CRT palette)
# =============================================================================
COLOR_BG = (10, 5, 0)
COLOR_TEXT = (255, 176, 0)
COLOR_BRIGHT = (255, 200, 80)
COLOR_DIM = (180, 100, 0)
COLOR_FAINT = (120, 80, 0)
COLOR_ALERT = (255, 100, 0)
COLOR_WATER = (80, 50, 0)
COLOR_HIGHLIGHT = (255, 220, 100)  # Selected button highlight
COLOR_BOUNDARY = (100, 70, 0)  # State/county boundaries

# =============================================================================
# ZOOM LEVELS
# =============================================================================
MIN_ZOOM = 4    # Continental view
MAX_ZOOM = 18   # Street level
DEFAULT_ZOOM = 16

# =============================================================================
# ROAD STYLES: (color, base_width, min_zoom_to_show)
# Note: min_zoom_to_show is now handled by OPT toggles with auto behavior
# =============================================================================
ROAD_STYLES = {
    'motorway':     (COLOR_BRIGHT, 3, 4),   # Auto Z4+
    'trunk':        (COLOR_BRIGHT, 3, 7),   # Auto Z7+
    'primary':      (COLOR_BRIGHT, 2, 7),   # Auto Z7+
    'secondary':    (COLOR_TEXT, 1, 10),
    'tertiary':     (COLOR_TEXT, 1, 12),
    'residential':  (COLOR_FAINT, 1, 14),
    'unclassified': (COLOR_FAINT, 1, 14),
    'service':      (COLOR_FAINT, 1, 16),
}

# =============================================================================
# BOUNDARY STYLES: (color, width, min_zoom, max_zoom)
# =============================================================================
BOUNDARY_STYLES = {
    '4': (COLOR_BOUNDARY, 2, 4, 14),   # States - auto Z4-14
    '6': (COLOR_FAINT, 1, 10, 14),     # Counties - auto Z10-14
}

# =============================================================================
# WATER STYLES: (color, base_width, min_zoom_to_show)
# =============================================================================
WATER_STYLES = {
    'coastline': (COLOR_BRIGHT, 2, 4),  # Auto Z4+
    'river':     (COLOR_DIM, 1, 8),     # Auto Z8+
    'stream':    (COLOR_FAINT, 1, 12),  # Auto Z12+
    'water':     (COLOR_WATER, 0, 6),   # Lakes, auto Z6+
}

# =============================================================================
# MARKERS
# =============================================================================
MARKER_YOU_SIZE = 8
MARKER_YOU_FLASH_RATE = 0.8  # seconds per cycle
MARKER_DEST_SIZE = 12
MARKER_DEST_FLASH_RATE = 1.0
MARKER_CROSSHAIR_SIZE = 15  # Crosshair in center when panning

# =============================================================================
# MESH NODE MARKERS (Meshtastic LoRa nodes from shared_state)
# =============================================================================
MESH_NODE_DOT_RADIUS = 5           # Base dot radius in pixels
MESH_NODE_PULSE_SPEED = 2.0        # Pulse cycle speed (Hz)
MESH_NODE_PULSE_MIN = 0.6          # Min brightness multiplier during pulse
MESH_NODE_LABEL_OFFSET_X = 8       # Label offset from dot center
MESH_NODE_LABEL_OFFSET_Y = -4      # Label offset from dot center
MESH_NODE_STALE_SECONDS = 900      # 15 min - dim nodes not heard recently
MESH_NODE_DEAD_SECONDS = 3600      # 1 hour - very dim / skip drawing

# =============================================================================
# CRT EFFECTS
# =============================================================================
CRT_SCANLINE_SPEED = 1.5
CRT_SCANLINE_HEIGHT = 6
CRT_SCANLINE_ALPHA = 40
CRT_SNOW_INTENSITY = 0.02
CRT_PHOSPHOR_FRAMES = 3
CRT_WHITE_BAR_CHANCE = 0.25
CRT_WHITE_BAR_INTERVAL = (3, 7)  # seconds min/max

# =============================================================================
# MAP REVEAL ANIMATIONS (markers/nav line after render)
# =============================================================================
MAP_REVEAL_LINE_DURATION = 0.2    # Navigation line reveal
MAP_REVEAL_USER_DURATION = 0.2    # User marker reveal
MAP_REVEAL_DEST_DURATION = 0.2    # Destination marker reveal

# =============================================================================
# IN-MAP CRT TRANSITIONS (VW changes, zoom, tile changes)
# =============================================================================
MAP_TRANSITION_DURATION = 0.25    # Lighter/faster than screen transitions

# =============================================================================
# DATABASE - ROADS (map rendering)
# =============================================================================
# Path strings (still exposed for backward compat / display).
ROADS_DATABASE_PATH = "database/atlas_usa_roads.sqlite"
PI_ROADS_DB = "/home/atlas/atlas_launcher/sat_nav/database/atlas_usa_roads.sqlite"
# =============================================================================
# DATABASE - TIGER ADDRESS RANGES (geocoding)
# =============================================================================
# TIGER interpolated address database - much smaller than point-based
# ~5-10GB for full USA vs 58GB+ for individual address points
TIGER_DATABASE_PATH = "database/atlas_tiger_addr.sqlite"
PI_TIGER_DB = "/home/atlas/atlas_launcher/sat_nav/database/atlas_tiger_addr.sqlite"

# =============================================================================
# RESOLVED ABSOLUTE PATHS — directory-independent, computed once at import.
# Always prefer these over the raw constants above so the launcher works
# regardless of the working directory or the parent folder name.
# =============================================================================
import os as _os
_SAT_NAV_DIR = _os.path.dirname(_os.path.abspath(__file__))


def _resolve_db(pi_path, rel_path):
    """Pick the Pi absolute path if it exists, else resolve `rel_path` against
    the sat_nav/ module directory (NOT the current working directory)."""
    if pi_path and _os.path.exists(pi_path):
        return pi_path
    return _os.path.join(_SAT_NAV_DIR, rel_path)


# Pi Zero 2W build: compact databases made by atlas_mini/nav_database.
# Looked for in this order: $ATLAS_NAV_DIR, ~/atlas_maps (outside the app
# folder, so app updates never touch the big map files), then
# atlas_mini/nav_database/output (the PC build folder).
NAV_MAP_FILE = "atlas_nav_map.sqlite"
NAV_ADDR_FILE = "atlas_nav_addr.sqlite"


def _find_nav_file(fname):
    dirs = [_os.environ.get('ATLAS_NAV_DIR'),
            _os.path.expanduser('~/atlas_maps'),
            _os.path.join(_os.path.dirname(_SAT_NAV_DIR), 'nav_database', 'output')]
    for d in dirs:
        if d and _os.path.exists(_os.path.join(d, fname)):
            return _os.path.join(d, fname)
    return _os.path.join(_os.path.expanduser('~/atlas_maps'), fname)


ROADS_DB = _find_nav_file(NAV_MAP_FILE)
TIGER_DB = _find_nav_file(NAV_ADDR_FILE)

# Geocoding settings
GEOCODE_SEARCH_RADIUS_KM = 100  # Default search radius
GEOCODE_MAX_RESULTS = 20        # Max autocomplete results

# =============================================================================
# DATABASE - LEGACY (for backward compatibility)
# =============================================================================
# Old single database path - no longer used
DATABASE_PATH = "database/atlas_usa_v2.sqlite"
# Old addresses database path - replaced by TIGER
ADDRESSES_DATABASE_PATH = "database/atlas_usa_addresses.sqlite"
PI_ADDRESSES_DB = "/home/atlas/GPS_Spatialite/database/atlas_usa_addresses.sqlite"

# OSM download settings (for building database)
OSM_COVERAGE_KM = 10.0  # Default coverage when fetching from Overpass
JSON_CACHE_PATH = "osm_cache_z14.json"  # Fallback for testing

# =============================================================================
# USER SETTINGS (saved to settings.json)
# =============================================================================
DEFAULT_SETTINGS = {
    'units': 'miles',           # 'miles' or 'km'
    'auto_recenter': 0,         # 0 = off, or seconds (5, 10, 15, 30)
    'user_location': 'automatic',  # 'automatic' (GPS) or 'override'
    'override_lat': None,       # Override latitude (when user_location='override')
    'override_lon': None,       # Override longitude (when user_location='override')
    'override_address': None,   # Override address string for display
    'transition_effect': 'on',      # 'off', 'auto', or 'on'
    'plotter_animation': 'on',      # roads spread out from the centre (2026-12-08)
}

# =============================================================================
# SCREEN STATES
# =============================================================================
STATE_MAIN_MENU = 'main_menu'
STATE_SETTINGS = 'settings'
STATE_ADDRESS_ENTRY = 'address_entry'
STATE_LATLON_ENTRY = 'latlon_entry'
STATE_GPS_MAP = 'gps_map'
STATE_SAVED_DESTINATIONS = 'saved_destinations'
STATE_FIND = 'find'                # one-line T9 search (Jase, 2026-12-07)

# =============================================================================
# MAIN MENU
# =============================================================================
MAIN_MENU_ITEMS = [
    ('FIND', STATE_FIND),
    ('SEARCH BY ADDRESS', STATE_ADDRESS_ENTRY),
    ('SEARCH BY LAT/LON', STATE_LATLON_ENTRY),
    ('SAVED DESTINATIONS', STATE_SAVED_DESTINATIONS),
    ('MANUAL SEARCH', STATE_GPS_MAP),
    ('SETTINGS', STATE_SETTINGS),
]

# =============================================================================
# GPS MAP BUTTONS
# =============================================================================
MAP_BUTTONS = ['PAN/NAV', 'ZM', 'OPT', 'VW', 'CXL', 'BCK']

# =============================================================================
# UI LAYOUT
# =============================================================================
UI_BOX_WIDTH = 240   # Widened for 6 buttons
UI_BOX_HEIGHT = 85
UI_BOX_Y = 355

# =============================================================================
# ADDRESS ENTRY
# =============================================================================
ADDRESS_FIELDS = [
    ('NUMBER', 6, 'digits'),
    ('STREET', 20, 'alpha_num'),
    ('CITY', 15, 'alpha'),
    ('STATE', 2, 'alpha'),
]

CHAR_SETS = {
    'digits': '0123456789',
    'alpha': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ ',
    'alpha_num': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ',
}

# =============================================================================
# NAVIGATION
# =============================================================================
PAN_SPEED_BASE = 0.001  # Degrees per rotary tick at Z16
ZOOM_PER_TICK = 1       # Zoom levels per rotary tick

# =============================================================================
# OPTIONS AUTO-ZOOM DEFAULTS (for reference)
# =============================================================================
# Feature          | Auto Show Range
# -----------------|----------------
# Motorways        | Z4+
# Highways         | Z7+
# Streets          | Z13+
# State Borders    | Z4-14
# County Borders   | Z10-14
# Coastlines       | Z4+
# Lakes            | Z6+
# Rivers           | Z8+
# Streams          | Z12+
# Freeway Labels   | Z6-14
# =============================================================================

# =============================================================================
# CURVED MENU (GPS Map bottom arc menu)
# =============================================================================
# Same size as the Atlas curved menus (comm_terminal/ui/curved_menu.py,
# sstv/curved_menu.py: MENU_SCALE 1.2), Jase 2026-12-07. 1.0 = old nav size.
MENU_SCALE = 1.2
MENU_ARC_SPAN = 100 * MENU_SCALE            # Total arc span (degrees)
MENU_ARC_START = 269.5 - MENU_ARC_SPAN / 2  # Starting angle (centred at the bottom)
MENU_EDGE_BUFFER = 8          # Pixels from screen edge
MENU_BAND_BUTTONS = round(24 * MENU_SCALE)  # Outer band depth (buttons)
MENU_BAND_INFO = round(24 * MENU_SCALE)     # Inner band depth (info row)
MENU_SS = 3                   # Supersample factor for smooth rendering
MENU_PLOTTER_DURATION = 1.25   # Pen plotter animation duration (seconds)
MENU_FLASH_DURATION = 1.0     # Flash trail effect duration (seconds)

# Maintenance pen (phosphor refresh)
MENU_PEN_SPEED = 20.0         # How fast pen races around path

# Ghost/phosphor overlay
MENU_GHOST_ALPHA_ACTIVE = 140       # During plotter animation (base)
MENU_GHOST_ALPHA_ACTIVE_BOOST = 90  # Added based on instability
MENU_GHOST_ALPHA_IDLE = 65          # Constant subtle ghost
MENU_GHOST_ALPHA_JITTER = 70        # When jitter triggers

# Jitter / CRT instability
MENU_JITTER_CHANCE = 0.01           # Chance per frame when idle (0.0-1.0)
MENU_JITTER_MAX_X = 1               # Max horizontal jitter pixels
MENU_JITTER_MAX_Y = 0               # Max vertical jitter pixels
MENU_INSTABILITY_START = 0.2        # Instability at start of plotter
MENU_INSTABILITY_STATIC = 30        # Max static dots during plotter
MENU_INSTABILITY_JITTER_X = 1       # Jitter multiplier during plotter
MENU_INSTABILITY_JITTER_Y = 1       # Jitter multiplier during plotter

# Initial draw pen dot
MENU_PEN_DOT_RADIUS = 1.9           # Pen dot size (multiplied by SS)
MENU_PEN_DOT_COLOR = (180, 140, 50)
MENU_PEN_DOT_CENTER_COLOR = (200, 160, 80)

# Curved menu colors
COLOR_BAND_BG = (20, 12, 0)   # Dark amber background for menu band
COLOR_FILL = (50, 32, 0)      # Selection highlight fill

# =============================================================================
# GPS MAP BUTTONS (updated to 8 buttons with MNU)
# =============================================================================
MAP_BUTTONS = ['PAN/NAV', 'CPO', 'ZM', 'OPT', 'VW', 'CXL', 'BCK', 'MNU']


# =============================================================================
# DERIVED PALETTE TABLES — rebuilt by _refresh_derived() after a palette
# change so road/water/boundary styles track the active theme.
# =============================================================================
def _refresh_derived():
    """Rebuild constants that capture base palette colors at import time.
    Invoked by common.config.apply_theme() after mutating COLOR_*.
    """
    global ROAD_STYLES, BOUNDARY_STYLES, WATER_STYLES
    global MENU_PEN_DOT_COLOR, MENU_PEN_DOT_CENTER_COLOR

    ROAD_STYLES = {
        'motorway':     (COLOR_BRIGHT, 3, 4),
        'trunk':        (COLOR_BRIGHT, 3, 7),
        'primary':      (COLOR_BRIGHT, 2, 7),
        'secondary':    (COLOR_TEXT, 1, 10),
        'tertiary':     (COLOR_TEXT, 1, 12),
        'residential':  (COLOR_FAINT, 1, 14),
        'unclassified': (COLOR_FAINT, 1, 14),
        'service':      (COLOR_FAINT, 1, 16),
    }
    BOUNDARY_STYLES = {
        '4': (COLOR_BOUNDARY, 2, 4, 14),
        '6': (COLOR_FAINT, 1, 10, 14),
    }
    WATER_STYLES = {
        'coastline': (COLOR_BRIGHT, 2, 4),
        'river':     (COLOR_DIM, 1, 8),
        'stream':    (COLOR_FAINT, 1, 12),
        'water':     (COLOR_WATER, 0, 6),
    }
    # Pen dot used by curved menu intro plotter — track palette
    MENU_PEN_DOT_COLOR = COLOR_DIM
    MENU_PEN_DOT_CENTER_COLOR = COLOR_HIGHLIGHT


# =============================================================================
# THEME - every COLOR_* / *_COLOR above follows the Atlas theme
# (AMBER / GREEN / B&W); the amber values are the originals.
# =============================================================================
try:
    from ..common import theme as _theme
    _theme.register(globals())
except ImportError:  # running outside atlas_mini
    pass
