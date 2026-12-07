"""
ATLAS Comm Terminal Configuration
Matches ATLAS GPS styling
Unified chat + conv menu version

v3: MESH directory shifted down 30px, BATT column removed,
    column layout adjusted for bigger text.
v4: Added short name (ID) column to MESH directory.
"""

import os

# =============================================================================
# DISPLAY
# =============================================================================
SCREEN_WIDTH = 480
SCREEN_HEIGHT = 480
SCREEN_CENTER_X = 240
SCREEN_CENTER_Y = 240
SCREEN_RADIUS = 240
FPS = 30

# =============================================================================
# FONTS
# =============================================================================
FONT_LARGE = 38
FONT_MEDIUM = 16
FONT_SMALL = 12
FONT_LABEL = 16
FONT_TIMESTAMP = 14

# =============================================================================
# COLORS (ATLAS Amber CRT palette)
# =============================================================================
COLOR_BG = (10, 5, 0)
COLOR_TEXT = (255, 176, 0)
COLOR_BRIGHT = (255, 200, 80)
COLOR_DIM = (180, 100, 0)
COLOR_FAINT = (120, 80, 0)
COLOR_TIMESTAMP = (160, 110, 20)
COLOR_ALERT = (255, 180, 50)
COLOR_HIGHLIGHT = (255, 220, 100)

# =============================================================================
# AUDIO
# =============================================================================
SAMPLE_RATE = 44100
MORSE_TONE_FREQ = 700

# =============================================================================
# MORSE TIMING
# =============================================================================
DEFAULT_WPM = 30

def get_morse_timing(wpm):
    """Calculate morse timing from WPM"""
    unit = 1.2 / wpm
    return {
        'dit': unit,
        'dah': unit * 3,
        'symbol_gap': unit,
        'letter_gap': unit * 3,
        'word_gap': unit * 7,
    }

# =============================================================================
# CRT EFFECTS
# =============================================================================
CRT_SCANLINE_SPEED = 1.5
CRT_SCANLINE_HEIGHT = 6
CRT_SCANLINE_ALPHA = 40
CRT_SNOW_INTENSITY = 0.02
CRT_PHOSPHOR_FRAMES = 5
CRT_WHITE_BAR_INTERVAL = (3.0, 7.0)
CRT_WHITE_BAR_CHANCE = 0.25
CRT_PHOSPHOR_FLICKER = 0.023
CRT_PHOSPHOR_DIM_MIN = 0.45
CRT_PHOSPHOR_DIM_MAX = 0.95

# =============================================================================
# UI LAYOUT — UNIFIED CHAT VERSION
# =============================================================================
MENU_EDGE_BUFFER = 8

TITLE_Y = 45
STATUS_BOX_Y = 72
STATUS_BOX_WIDTH = 90
STATUS_BOX_HEIGHT = 22

LINE_HEIGHT = 20

# Unified chat area
CHAT_AREA_Y = 100
NUM_CHAT_LINES = 12

# Right margin when conv menu is visible (shrinks chat lines)
CHAT_RIGHT_MARGIN_CONV = 80   # was 60 before the side list was enlarged

# Legacy — kept for CW terminal compatibility
OUTGOING_Y = 140
RECEIVED_Y = 250
NUM_LINES_PER_AREA = 4

# =============================================================================
# CONV MENU (right-side curved conversation list)
# =============================================================================
# Sized to match the bottom curved menu (which is 20% larger than the
# original). Original values: span 44, start 338, depth 50, SS 2, font 18.
# 7 cells over the arc, centered at 0° (3 o'clock)
CONV_ARC_SPAN = 44.0 * 1.2
CONV_ARC_START = 360.0 - CONV_ARC_SPAN / 2

# Band depth toward the centre: same as the whole bottom menu (29+29+12 px)
CONV_BAND_DEPTH = 70
CONV_EDGE_BUFFER = 8

CONV_TOTAL_CELLS = 7
CONV_FROZEN_CELLS = 1
CONV_SCROLL_CELLS = 6

CONV_SS = 3                   # same supersampling as the bottom menu
CONV_FONT_SIZE = 22           # same text size as the bottom menu

# Plotter animation
CONV_PLOTTER_DURATION = 0.5
CONV_PEN_SPEED = 20.0
CONV_GHOST_ALPHA = 50

# =============================================================================
# MESH DIRECTORY (centered fullscreen) — "ACTIVE MESH NODES"
# Shifted down 30px from original, BATT column removed.
# v4: Added short name (ID) column between NAME and HEARD.
# =============================================================================
MESH_DIR_Y_START = 165          # was 140 — shifted down 25px more
MESH_DIR_LINE_H = 28
MESH_DIR_VISIBLE = 6
MESH_DIR_COL_NAME = 65
MESH_DIR_COL_SHORT = 215        # Short name / ID column
MESH_DIR_COL_HEARD = 262        # was 280; MI column added 2026-12-07
MESH_DIR_COL_DIST = 310         # miles to the node (? = position unknown)
MESH_DIR_COL_SNR = 360

# Search popup — PSK-style slot entry overlay
SEARCH_POPUP_X = 60
SEARCH_POPUP_Y = 185            # was 160 — shifted down with MESH directory
SEARCH_POPUP_W = 360
SEARCH_POPUP_H = 140

# MESH active filter options (seconds). None = ALL (no filter)
MESH_ACTIVE_FILTER_OPTIONS = [
    (300, "5 MIN"),
    (900, "15 MIN"),
    (1800, "30 MIN"),
    (3600, "1 HR"),
    (7200, "2 HR"),
    (14400, "4 HR"),
    (28800, "8 HR"),
    (43200, "12 HR"),
    (86400, "24 HR"),
    (None, "ALL"),
]
MESH_ACTIVE_FILTER_DEFAULT = 9  # Index into above list (ALL)

# =============================================================================
# LORA / MESHTASTIC
# =============================================================================
# Heltec V4 is wired to the Pi's serial pins (GPIO 14/15 -> /dev/serial0),
# its Meshtastic serial module in PROTO mode at LORA_BAUD.
# A radio on USB (ttyACM*/ttyUSB*) wins if one is plugged in.
# ATLAS_LORA_PORT in the environment overrides both.
LORA_UART = "/dev/serial0"
LORA_USB_GLOBS = ("/dev/ttyACM*", "/dev/ttyUSB*")


def lora_port():
    """Pick the port the Meshtastic radio is on."""
    env = os.environ.get("ATLAS_LORA_PORT")
    if env:
        return env
    import glob
    for pattern in LORA_USB_GLOBS:
        found = sorted(glob.glob(pattern))
        if found:
            return found[0]
    return LORA_UART
LORA_BAUD = 115200
LORA_NODE_LONG_NAME = "ATLAS"
LORA_NODE_SHORT_NAME = "ATLS"

# =============================================================================
# PERSISTENCE
# =============================================================================
_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = os.path.join(_MODULE_DIR, 'data')

CHAT_HISTORY_DB = os.path.join(_DATA_DIR, 'chat_history.db')
LORA_CONFIG_FILE = os.path.join(_DATA_DIR, 'lora_config.json')

def ensure_data_dir():
    """Create data directory if it doesn't exist"""
    os.makedirs(_DATA_DIR, exist_ok=True)

# =============================================================================
# MESSAGE ENTRY
# =============================================================================
# How messages are typed in the LoRa terminal (KEY button):
#   'keyboard' - physical USB keyboard (lora/screens/keyboard_entry.py)
#   't9'       - the shared T9 ring driven by the knob (lora/screens/t9_ring.py,
#                same ring as Teletype's draft). Typing a letter on a USB
#                keyboard while it is open switches to the keyboard box with
#                the text carried over (Jase, 2026-11-30: both programs use
#                the same T9 ring).
# A capacitive touch keyboard can be added later as another option.
TEXT_ENTRY = 't9'

# Colour theme: COLOR_* values above are the amber originals; the
# chosen theme (Settings > THEME) rewrites them (common/theme.py).
try:
    from atlas_mini.common import theme as _theme
    _theme.register(globals())
except ImportError:
    pass
