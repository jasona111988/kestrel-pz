"""
ATLAS Launcher - Master Configuration
Shared theme, CRT settings, and display constants
Module-specific settings live in their own config files
"""
import json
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
# COLORS (Amber CRT palette - shared by all modules)
# =============================================================================
COLOR_BG = (10, 5, 0)
COLOR_TEXT = (255, 176, 0)
COLOR_BRIGHT = (255, 200, 80)
COLOR_DIM = (180, 100, 0)
COLOR_FAINT = (120, 80, 0)
COLOR_ALERT = (255, 100, 0)
COLOR_HIGHLIGHT = (255, 220, 100)

# =============================================================================
# CRT EFFECTS (shared defaults - overridable via master.json)
# =============================================================================
CRT_ENABLED = True
CRT_SCANLINE_SPEED = 1.5
CRT_SCANLINE_HEIGHT = 6
CRT_SCANLINE_ALPHA = 40
CRT_SNOW_INTENSITY = 0.02
CRT_PHOSPHOR_FRAMES = 3
CRT_WHITE_BAR_CHANCE = 0.25
CRT_WHITE_BAR_INTERVAL = (3, 7)

# =============================================================================
# SCREEN STATES
# =============================================================================
STATE_INTRO = 'intro'
STATE_MAIN_MENU = 'main_menu'
STATE_SETTINGS = 'settings'
STATE_MODULE_SSTV = 'module_sstv'
STATE_MODULE_COMM = 'module_comm'
STATE_MODULE_RADIO = 'module_radio'
STATE_MODULE_TELETYPE = 'module_teletype'
STATE_MODULE_NAV = 'module_nav'      # SAT/NAV map (atlas_mini/nav), Jase 2026-12-07
STATE_MODULE_COMRAD = 'module_comrad'  # ComRad messenger (atlas_mini/comrad), Jase 2026-12-17
STATE_MODULE_EMD = 'module_emd'      # hidden: dial 911 / 999 on the main menu (main.py)

# =============================================================================
# MAIN MENU
# =============================================================================
MAIN_MENU_ITEMS = [
    ('SSTV TRANSCEIVER', STATE_MODULE_SSTV),
    ('COMM TERMINAL', STATE_MODULE_COMM),
    ('TELETYPE', STATE_MODULE_TELETYPE),
    ('SAT/NAV', STATE_MODULE_NAV),
]

# Pressing COMM TERMINAL unfolds these under it (Jase, 2026-12-17; labels COMRAD / LORA, all caps like the menu): the items
# below slide down, little branch lines point to them, knob picks one.
COMM_SUBMENU = [
    ('COMRAD', STATE_MODULE_COMRAD),
    ('LORA', STATE_MODULE_COMM),
]

# =============================================================================
# TRANSITION EFFECTS
# =============================================================================
TRANSITION_DURATION = 0.4       # Seconds for screen transitions
TRANSITION_GLITCH_LINES = 12    # Number of horizontal glitch slices

# =============================================================================
# PATHS
# =============================================================================
CONFIG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config')
MASTER_SETTINGS_FILE = os.path.join(CONFIG_DIR, 'master.json')

# =============================================================================
# DEFAULT MASTER SETTINGS (saved to master.json)
# =============================================================================
DEFAULT_MASTER_SETTINGS = {
    'crt_enabled': True,
    'crt_on_images': True,           # Settings > EFFECTS ON IMAGES
    'crt_scanline_speed': 1.5,
    'crt_scanline_alpha': 40,
    'volume': 100,                   # sound card output % (Settings > VOLUME)
    'screen_sleep': '5 min',         # Settings > SCREEN SLEEP: off, 30 sec, 1/2/5/10/30 min (common/screen_power.py)
    'screen_rotate': 90,             # picture turned clockwise on the panel: 0/90/180/270 (common/screen_rotate.py)
    'crt_scanline_height': 6,        # scan bar width in pixels (all programs)
    'crt_scan_style': 'scan line',   # Settings > SCAN EFFECT: 'scan line' or 'hum bar' (common/scan_bar.py)
    'crt_snow_intensity': 0.02,
    'crt_white_bar_chance': 0.25,
    'crt_bar_rate': 'sometimes',     # Settings > INTERFERENCE BARS: off/rare/sometimes/often/constant
                                     # (sets the chance + timing above, common/theme.py BAR_RATES)
    'malfunction': 'off',            # Settings > SPFX > MALFUNCTION: CRT faults, smack the
    'malfunction_freq': 'occasional',    # shock sensor to fix (common/malfunction.py),
    'malfunction_severity': 'medium',    # rare/occasional/frequent, light/medium/heavy/escalating
    # Settings > SPFX > FAULT TYPES: each malfunction on/off (common/malfunction.py FAULTS)
    'mf_roll': 'on', 'mf_collapse': 'on', 'mf_ghost': 'on', 'mf_jitter': 'on',
    'mf_humbar': 'on', 'mf_bright': 'on', 'mf_arc': 'on', 'mf_dropout': 'on',
    'transition_effect': 'on',       # 'off', 'on'
    'intro_on_boot': True,
    'color_scheme': 'amber',         # amber, green, bw (Settings > THEME)
    'rx_sharpness': 'normal',        # SSTV RX picture sharpness: max, high, normal, soft
                                     # (Settings > RX SHARPNESS, see sstv/main.py RX_SHARPNESS_SHIFT)
    'rx_color': 'clean',             # Robot 36 colour cleanup when a picture ends: clean, raw
                                     # (Settings > RX COLOR; raw = no cleanup)
    'rx_timing': 'new',              # Robot 36 line timing: new (end-of-sync + offset fix), old (as before 2026-11-29)
    'knob_mode': 'dial',             # Settings > KNOB: dial (hand-turned knob) or swipe (spring
                                     # thumb wheel), common/input_handler.py, Jase 2026-11-30
    'lock_screen': 'off',            # Settings > LOCK SCREEN (common/lock_screen.py), Jase 2026-11-30
    'lock_code': '0000',             # 4-digit code asked on the title screen
    'lock_after': '5 min',           # no input this long -> locked title screen
    'bluetooth': 'off',             # Settings > BLUETOOTH radio on/off (common/bt_audio.py); BT DEVICE pairs
    'haptic': 'on',                  # Settings > HAPTIC: coin motor buzz per cursor move (common/haptic.py)
    'haptic_strength': 'medium',     # Settings > HAPTIC > STRENGTH: low, medium, high, max
    'rx_adv_proc': 'on',             # Settings > ADV PICTURE PROC master switch. off = receiver exactly as before
                                     # 2026-11-29 (soft/raw/old timing); the rx_* values above are kept
}


def load_master_settings():
    """Load persistent master settings from disk"""
    settings = DEFAULT_MASTER_SETTINGS.copy()
    if os.path.exists(MASTER_SETTINGS_FILE):
        try:
            with open(MASTER_SETTINGS_FILE, 'r') as f:
                saved = json.load(f)
                settings.update(saved)
        except Exception as e:
            print(f"Warning: Could not load master settings: {e}")
    return settings


# Functions called with the settings dict after every save (e.g. the knob
# picks up Settings > KNOB straight away, common/input_handler.py)
settings_listeners = []


def save_master_settings(settings):
    """Save master settings to disk"""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    try:                             # changed live, so older copies of the settings don't have it
        from . import screen_rotate
        if screen_rotate.installed():
            settings['screen_rotate'] = screen_rotate.angle()
    except Exception as e:
        print(f"Warning: screen rotation not saved: {e}")
    try:
        with open(MASTER_SETTINGS_FILE, 'w') as f:
            json.dump(settings, f, indent=2)
    except Exception as e:
        print(f"Warning: Could not save master settings: {e}")
    for fn in list(settings_listeners):
        try:
            fn(settings)
        except Exception as e:
            print(f"Warning: settings listener failed: {e}")

# Colour theme: COLOR_* values above are the amber originals; the
# chosen theme (Settings > THEME) rewrites them (common/theme.py).
try:
    from . import theme as _theme
    _theme.register(globals())
except ImportError:
    pass
