"""
Configuration for SSTV Transceiver - ATLAS GPS CRT styling
Round 480x480 display - Strip chart canvas
"""

# Display
SCREEN_WIDTH = 480
SCREEN_HEIGHT = 480
SCREEN_CENTER_X = SCREEN_WIDTH // 2
SCREEN_CENTER_Y = SCREEN_HEIGHT // 2
FPS = 30

# Audio
SAMPLE_RATE = 11025

# Sound card used for SSTV receive (mic in) and transmit (speaker out).
# Any device whose name contains this text (case-insensitive) is used, e.g. a
# USB sound card shows up as "USB Audio Device". '' = system default device.
AUDIO_DEVICE_MATCH = 'USB'

# Colors - amber CRT palette (matched to the COMM terminal / launcher)
COLOR_BG = (10, 5, 0)
COLOR_BRIGHT = (255, 200, 80)
COLOR_HIGHLIGHT = (255, 220, 100)
COLOR_TEXT = (255, 176, 0)
COLOR_DIM = (180, 100, 0)
COLOR_FAINT = (120, 80, 0)
COLOR_RED = (200, 50, 0)
COLOR_GREEN = (0, 180, 60)
COLOR_GRID = (60, 45, 0)   # background crosshatch (kept dim)

# CRT Effects (matched to the COMM terminal / launcher)
CRT_SCANLINE_SPEED = 1.5
CRT_SCANLINE_HEIGHT = 6
CRT_SCANLINE_ALPHA = 40
CRT_SNOW_INTENSITY = 0.02
CRT_ON_IMAGES = True      # Settings > EFFECTS ON IMAGES
CRT_WHITE_BAR_INTERVAL = (3.0, 7.0)
CRT_WHITE_BAR_CHANCE = 0.25

# Title
TITLE_Y = 55
TITLE_FONT_SIZE = 27

# Canvas area (strip chart) - full vertical, inset horizontal
CANVAS_X = 30
CANVAS_Y = 0
CANVAS_W = 420
CANVAS_H = 480

# Canvas area - HDE mode (menu hidden)
CANVAS_HDE_X = 20
CANVAS_HDE_Y = 0
CANVAS_HDE_W = 440
CANVAS_HDE_H = 480

# Scroll glyph (â‡• at 9 o'clock position)
SCROLL_GLYPH_X = 18           # X position (left edge of circle)
SCROLL_GLYPH_Y = 240          # Y position (center, 9 o'clock)
SCROLL_GLYPH_SIZE = 22        # Font size for glyph

# Scroll behavior
SCROLL_STEP = 4                # Rows per scroll input (old strip canvas)
PAN_STEP = 24                  # Screen pixels per knob step when panning a picture

# Capture frame (horizontal bars showing save area)
FRAME_LINE_THICKNESS = 2       # Thickness of horizontal bars
FRAME_MARGIN_X = 30            # Inset from screen edge

# Crosshatch background
CROSSHATCH_SPACING = 16

# Menu
MENU_EDGE_BUFFER = 12

# RX image edge crop (removes stale colour data on right edge)
RX_RIGHT_CROP = 20

# SSTV TX modes (Robot 36 default/first)
TX_MODES = [
    "Robot 36",
    "Robot 72", "Robot 24",
    "Martin M1", "Martin M2",
    "Scottie S1", "Scottie S2", "Scottie DX",
    "PD 50", "PD 90", "PD 120", "PD 180",
    "B&W 8", "B&W 12", "B&W 24", "B&W 36",
    # Atlas-only video clips (sstv/fastscan.py, Jase 2026-12-02). At the end
    # so the dialled numbers 1-16 stay as they were (17 = FAST SCAN; B/W or
    # CLR, quality, length, sound are in its settings menu on the mode box).
    "FAST SCAN",
]

# SSTV RX modes (AUTO first, then all decodable modes)
RX_MODES = [
    "AUTO",
    "Robot 36", "Robot 72", "Robot 24",
    "Martin M1", "Martin M2",
    "Scottie S1", "Scottie S2", "Scottie DX",
    "PD 50", "PD 90", "PD 120", "PD 180",
    "SC2 60", "SC2 120", "SC2 180",
    "B&W 8", "B&W 12", "B&W 24", "B&W 36",
]

# â”€â”€â”€ Gallery / TX UI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

# Gallery grid layout
GALLERY_TITLE_Y = 60
GALLERY_GRID_Y = 90           # Top of grid area
GALLERY_GRID_COLS = 2          # Boxes per row
GALLERY_BOX_W = 160            # Box width
GALLERY_BOX_H = 38             # Box height
GALLERY_BOX_PAD_X = 16         # Horizontal gap between boxes
GALLERY_BOX_PAD_Y = 8          # Vertical gap between rows
GALLERY_MAX_VISIBLE_ROWS = 5   # Max rows visible before scrolling

# Action bar (flat bottom bar for gallery/folders)
ACTION_BAR_Y = 390             # Y position of action bar
ACTION_BAR_H = 28              # Height of each action button
ACTION_BAR_PAD = 6             # Padding between action buttons
ACTION_BAR_FONT_SIZE = 17

# Folder browser (file list inside a folder)
FOLDER_TITLE_Y = 60
FOLDER_LIST_Y = 90
FOLDER_LIST_VISIBLE = 10       # Max visible files
FOLDER_LIST_LINE_H = 22        # Line height

# Camera preview area (uses canvas area, curved menu stays)
CAMERA_TITLE_Y = 55
CAMERA_PREVIEW_X = CANVAS_X
CAMERA_PREVIEW_Y = 75
CAMERA_PREVIEW_W = CANVAS_W
CAMERA_PREVIEW_H = 275

# Camera curved menu button labels
CAMERA_BUTTONS = ["CAPT", "SAVE", "TX", "BACK", "B/W", "MODE"]
# WF (waterfall) replaced by CLR (clear screen), Jase 2026-11-28
MAIN_BUTTONS = ["RX", "TX", "SAV", "GAL", "MODE", "HDE", "CLR"]

# TX button unfolds this curved submenu; ADD TEXT unfolds a second level
TX_SUBMENU = ["TRANSMIT", "ADD TEXT"]
TX_TEXT_SUBMENU = ["SAVED", "DRAFT"]
# In a FAST SCAN mode the picture source is a 5 s clip instead (TRANSMIT
# shows the estimated air time)
TX_SUBMENU_FS = ["RECORD CLIP", "TRANSMIT"]
CLIP_SECONDS = 5.0            # RECORD CLIP length (50 frames at 10 fps)

# RX decoder
RX_MISSED_SYNC_LIMIT = 5  # Mismatched sync pulses before aborting decode
RX_SILENCE_TIMEOUT = 3.0  # s without a new line -> picture closed as PARTIAL
RX_MAX_IMAGES = 40        # received pictures kept in memory (oldest dropped)
RX_TEXT_WAIT = 12.0       # s to listen for a text after each picture
RX_HOLD_LINES = 24        # in that time, a picture with no VIS header shows after this many lines...
RX_HOLD_S = 8.0           # ...or this many s (slow modes)

# Text attached to a TX picture
TX_TEXT_GAP = 1.0         # s of silence between the picture and its text

# Gallery directory structure (relative to program directory)
GALLERY_BASE_DIR = "gallery"
GALLERY_IMAGES_DIR = "gallery/images"
GALLERY_AUDIO_DIR = "gallery/audio"
GALLERY_CLIPS_DIR = "gallery/clips"     # FAST SCAN clips, GIF only
FASTSCAN_TEST_CLIP = "fastscan_test_clip.gif"   # used by RECORD CLIP when no camera is fitted
GALLERY_UNSAVED_AUDIO = "_unsaved"

# Colour theme: COLOR_* values above are the amber originals; the
# chosen theme (Settings > THEME) rewrites them (common/theme.py).
try:
    from atlas_mini.common import theme as _theme
    _theme.register(globals())
except ImportError:
    pass
