#!/usr/bin/env python3
"""
ATLAS Experimental Medical Database v2
Pygame interface for 480x480 circular LED display
Reads condition data from external JSON batch files

Flow: splash → intro (face + typewriter) → body_select (with wand overlay) → conditions → treatment

Uses ATLAS CRT styling from config.py / components.py:
  - Exact amber palette, scanline, snow, white bars, round mask
  - Notebook-style lined text respecting circular edge
  - CRT glitch transitions between screens
"""

import pygame
import numpy as np
import json
import glob
import io
import os
import sys
import math
import random
import time

# ATLAS mini (2026-11-30): colour theme + lock screen when run as the hidden
# EMD easter egg (modules/emd_wrapper.py); harmless when run on its own.
try:
    from atlas_mini.common.theme import c as _tc, current as _theme_now
except ImportError:
    def _tc(rgb):
        return rgb

    def _theme_now():
        return 'amber'
try:
    from atlas_mini.common import lock_screen as _lock
except ImportError:
    _lock = None


def _tart(surf):
    """Amber line art (face, wand, diagrams) in the current colour theme."""
    theme = _theme_now()
    if surf is None or theme == 'amber':
        return surf
    try:
        if theme == 'bw':
            return pygame.transform.grayscale(surf)
        out = surf.copy()
        px = pygame.surfarray.pixels3d(out)
        r = px[..., 0].astype(np.uint16)
        g = px[..., 1].astype(np.uint16)
        px[..., 0] = (g * 3 // 10).astype(np.uint8)      # same mapping as theme.c green
        px[..., 1] = r.astype(np.uint8)
        px[..., 2] = (g * 35 // 100).astype(np.uint8)
        del px
        return out
    except Exception:
        return surf

# ─────────────────────────────────────────────
# DISPLAY (from config.py)
# ─────────────────────────────────────────────
SCREEN_WIDTH    = 480
SCREEN_HEIGHT   = 480
SCREEN_CENTER_X = 240
SCREEN_CENTER_Y = 240
SCREEN_RADIUS   = 240
FPS             = 30

# ─────────────────────────────────────────────
# COLORS — exact ATLAS amber CRT palette (config.py)
# ─────────────────────────────────────────────
COLOR_BG        = (10, 5, 0)
COLOR_TEXT       = (255, 176, 0)
COLOR_BRIGHT    = (255, 200, 80)
COLOR_DIM       = (180, 100, 0)
COLOR_FAINT     = (120, 80, 0)
COLOR_TIMESTAMP = (160, 110, 20)
COLOR_ALERT     = (255, 180, 50)
COLOR_HIGHLIGHT = (255, 220, 100)

COLOR_RED_BG    = (20, 12, 0)

EVAC_LABELS = {
    "go_fast":      "EVACUATE RAPIDLY",
    "go_slow":      "EVACUATE SLOWLY",
    "not_required": "FIELD TREATABLE",
}

# Derived color tables — rebuilt by _refresh_derived() after a palette change
EVAC_COLORS = {}


def _refresh_derived():
    """Rebuild any constants that capture base palette colors at import time.
    Invoked by common.config.apply_theme() after mutating COLOR_*.
    """
    global EVAC_COLORS, PEN_GLOW_COLOR, PEN_DOT_COLOR, PEN_DOT_CENTER
    EVAC_COLORS = {
        "go_fast":      COLOR_HIGHLIGHT,
        "go_slow":      COLOR_TEXT,
        "not_required": COLOR_DIM,
    }
    PEN_GLOW_COLOR = (*COLOR_DIM, 25)
    # Pen dot — derived from current palette so it tracks theme
    PEN_DOT_COLOR  = COLOR_DIM
    PEN_DOT_CENTER = COLOR_HIGHLIGHT


# Build derived tables for default (amber) palette before any theme is applied
_refresh_derived()

# ─────────────────────────────────────────────
# CRT PARAMS (exact from config.py)
# ─────────────────────────────────────────────
CRT_SCANLINE_SPEED    = 1.5
CRT_SCANLINE_HEIGHT   = 4
CRT_SCANLINE_ALPHA    = 22
CRT_SNOW_INTENSITY    = 0.008
CRT_WHITE_BAR_INTERVAL = (4.0, 9.0)
CRT_WHITE_BAR_CHANCE  = 0.15

# ─────────────────────────────────────────────
# FONTS (from config.py)
# ─────────────────────────────────────────────
FONT_LARGE  = 38
FONT_MEDIUM = 16
FONT_SMALL  = 12
FONT_LABEL  = 16
FONT_TITLE  = 34
FONT_HEADER = 22

# ─────────────────────────────────────────────
# LAYOUT
# ─────────────────────────────────────────────
MENU_EDGE_BUFFER = 8
LINE_HEIGHT      = 20

REGION_META = {
    "systemic":          {"label": "SYSTEMIC",        "short": "SYST"},
    "head_and_neck":     {"label": "HEAD & NECK",    "short": "HEAD"},
    "chest_and_torso":   {"label": "CHEST & TORSO",  "short": "CHST"},
    "abdomen":           {"label": "ABDOMEN",         "short": "ABDO"},
    "pelvis":            {"label": "PELVIS",          "short": "PELV"},
    "upper_extremities": {"label": "UPPER LIMBS",    "short": "UPPR"},
    "lower_extremities": {"label": "LOWER LIMBS",    "short": "LOWR"},
    "wounds_and_bites":  {"label": "WOUNDS & BITES", "short": "WNDS"},
    "radiation":         {"label": "RADIATION",       "short": "RAD"},
}

REGION_ORDER = [
    "systemic", "head_and_neck", "chest_and_torso", "abdomen", "pelvis",
    "upper_extremities", "lower_extremities", "wounds_and_bites",
    "radiation",
]

# DATA_DIR is now resolved inside NurseGladysApp.__init__()
# (was: sys.argv[1] if provided, else this file's directory)


# ─────────────────────────────────────────────
# BODY DIAGRAM — CONSTANTS
# ─────────────────────────────────────────────
PHASE1_DURATION    = 0.85
PHASE2_DURATION    = 0.85
TOTAL_DURATION     = PHASE1_DURATION + PHASE2_DURATION

PEN_DOT_RADIUS     = 5
PEN_DOT_COLOR      = (200, 160, 60)   # rebuilt by _refresh_derived()
PEN_DOT_CENTER     = (255, 220, 100)  # rebuilt by _refresh_derived()
PEN_GLOW_RADIUS    = 10
PEN_GLOW_COLOR     = (*COLOR_DIM, 25)  # rebuilt by _refresh_derived()

FLASH_DURATION     = 0.8
FLASH_BOOST        = 0.5

GHOST_ALPHA_ACTIVE = 70
GHOST_ALPHA_IDLE   = 35
GHOST_ALPHA_JITTER = 55
JITTER_CHANCE      = 0.02
JITTER_MAX         = 1
INSTABILITY_START  = 0.25
STATIC_MAX         = 40

MAINT_SPEED        = 8.35
MAINT_TRAIL        = 0.25
MAINT_BOOST        = 0.40

FILL_ALPHA         = 65
FILL_PULSE_SPEED   = 5.0

BODY_REGIONS = [
    # RADIATION first = default position (Jase, 2026-12-01)
    {"name": "RADIATION",         "id": "radiation",         "y_min": None, "y_max": None, "fill": "glow",         "label_y": 160},
    {"name": "SYSTEMIC",          "id": "systemic",          "y_min": None, "y_max": None, "fill": "pulse",        "label_y": 160},
    {"name": "HEAD & NECK",       "id": "head_and_neck",     "y_min": 28,  "y_max": 98,  "fill": "all",            "label_y": 63},
    {"name": "CHEST & TORSO",     "id": "chest_and_torso",   "y_min": 98,  "y_max": 178, "fill": "all",            "label_y": 138},
    {"name": "ABDOMEN",           "id": "abdomen",           "y_min": 178, "y_max": 258, "fill": "inner",          "label_y": 218},
    {"name": "UPPER EXTREMITIES", "id": "upper_extremities", "y_min": 178, "y_max": 268, "fill": "outer",          "label_y": 235},
    {"name": "PELVIS",            "id": "pelvis",            "y_min": 231, "y_max": 258, "fill": "inner",          "label_y": 245},
    {"name": "LOWER EXTREMITIES", "id": "lower_extremities", "y_min": 300, "y_max": 453, "fill": "all",            "label_y": 360},
    # Full-body regions are visually distinguished:
    #   pulse_dashed -> WOUNDS_AND_BITES (segmented outline; localized injuries)
    #   glow         -> RADIATION (fuzzy halo around outline)
    #   pulse        -> SYSTEMIC (smooth pulsing outline)
    {"name": "WOUNDS & BITES",    "id": "wounds_and_bites",  "y_min": None, "y_max": None, "fill": "pulse_dashed", "label_y": 160},
]


# ─────────────────────────────────────────────
# INTRO SCREEN — CONSTANTS
# ─────────────────────────────────────────────
INTRO_TEXT = (
    "THE FOLLOWING EXPERIMENTAL INTERACTIVE MEDICAL DATABASE IS FOR "
    "LIMITED FIELD USE. THIS DEVICE IS NOT A SUBSTITUTE FOR YOUR "
    "FIELD MEDIC."
)
INTRO_TERMINATED = "[CONNECTION TERMINATED]"

# Face sprite filenames (in DATA_DIR)
FACE_FILES = {
    'idle':  'face_idle.png',
    'blink': 'face_blink.png',
    'talk':  'face_talk.png',
}

# Typewriter timing (seconds per character)
TYPING_SPEED       = 0.035    # normal characters ~170 WPM
TYPING_SPACE       = 0.035
TYPING_COMMA       = 0.20     # pause at comma
TYPING_PERIOD      = 0.40     # pause at period
TYPING_TERM_SPEED  = 0.020    # fast for [CONNECTION TERMINATED]

# Face animation
BLINK_MIN_INTERVAL = 1.5      # seconds between blinks
BLINK_MAX_INTERVAL = 3.5
BLINK_DURATION     = 0.15     # how long eyes stay closed
DOUBLE_BLINK_CHANCE = 0.30    # chance of a quick double-blink
DOUBLE_BLINK_GAP   = 0.10    # gap between double blinks
MOUTH_CHARS        = 3        # toggle mouth every N non-space chars
MOUTH_OPEN_CHARS   = 2        # keep open for N chars worth of time

# Face distortion — CRT signal artifacts (no snow/noise)
FACE_TEAR_CHANCE   = 0.12     # chance of horizontal tear per frame
FACE_TEAR_PX       = 5        # max horizontal tear shift
FACE_DROPOUT_CHANCE = 0.06    # chance of scanline dropout band
FACE_DROPOUT_ROWS  = 4        # max rows blanked in dropout
FACE_INTERLACE_DIM = 0.55     # dimming factor for odd scanlines
FACE_ROLL_CHANCE   = 0.02     # rare vertical roll glitch
FACE_ROLL_PX       = 8        # max vertical roll offset

# Face reveal — messy CRT power-on
FACE_REVEAL_DUR    = 2.0      # slower reveal
FACE_TOP_Y         = 45       # top of face sprite on screen — lowered so
                              # the face + text composition centers without
                              # the chat input bar at the bottom

# Intro layout — text area lowered with the face. The chat bar and
# [CONNECTION TERMINATED] line have been removed for a cleaner look.
INTRO_TEXT_TOP     = 255      # y where text begins
INTRO_TEXT_BOT     = 425      # y where text area ends
INTRO_TEXT_WIDTH   = 300      # wrap width for typewriter text
INTRO_WAIT_DUR     = 2.0      # seconds to idle after terminated

# ─────────────────────────────────────────────
# WAND OVERLAY — shown on body_select screen
# ─────────────────────────────────────────────
WAND_FILE          = 'wand_amber_sm.png'
WAND_BLINK_RATE    = 0.6      # seconds per OFFLINE blink cycle
WAND_MATERIALIZE   = 1.8      # seconds for wand to materialize (CRT reveal)
WAND_TYPE_SPEED    = 0.04     # seconds per character for typewriter
WAND_STATUS_FLASH  = 0.1      # seconds per STATUS flash cycle (fast)
WAND_STATUS_DUR    = 2.0      # seconds STATUS flashes before becoming OFFLINE
WAND_INSTR_DELAY   = 0.5      # pause after OFFLINE appears before instruction types


# ─────────────────────────────────────────────
# BODY DIAGRAM — HELPERS
# ─────────────────────────────────────────────
def path_length(points):
    total = 0
    for i in range(len(points) - 1):
        dx = points[i+1][0] - points[i][0]
        dy = points[i+1][1] - points[i][1]
        total += math.sqrt(dx*dx + dy*dy)
    return total


def point_along_path(points, dist):
    traveled = 0
    for i in range(len(points) - 1):
        dx = points[i+1][0] - points[i][0]
        dy = points[i+1][1] - points[i][1]
        seg_len = math.sqrt(dx*dx + dy*dy)
        if seg_len < 0.001:
            continue
        if traveled + seg_len >= dist:
            t = (dist - traveled) / seg_len
            return (points[i][0] + dx * t, points[i][1] + dy * t)
        traveled += seg_len
    return points[-1]


def get_fill_spans(xs, fill_mode):
    all_spans = [(xs[i], xs[i+1]) for i in range(0, len(xs)-1, 2) if i+1 < len(xs)]
    if not all_spans:
        return []
    if fill_mode == "all":
        return all_spans
    elif fill_mode == "inner":
        return [all_spans[1]] if len(all_spans) >= 3 else all_spans
    elif fill_mode == "outer":
        return [all_spans[0], all_spans[2]] if len(all_spans) >= 3 else []
    return all_spans


# ─────────────────────────────────────────────
# BODY DIAGRAM — RENDERER
# ─────────────────────────────────────────────
class BodyDiagram:
    """Pen-plotter body outline with region selection.
    Handles its own rendering pipeline including phosphor CRT,
    scanlines, round mask, and compositing."""

    def __init__(self, data_path='body_data3.npz'):
        data = np.load(data_path)
        self.heatmap = data['heatmap']
        self.outline = [(int(p[0]), int(p[1])) for p in data['outline']]
        self.off_x = int(data['off_x'])
        self.off_y = int(data['off_y'])
        self.img_w = int(data['new_w'])
        self.img_h = int(data['new_h'])

        if self.outline[0] != self.outline[-1]:
            self.outline.append(self.outline[0])

        self.outline_len = path_length(self.outline)

        # Pre-compute X crossings for region fills
        self.y_crossings = {}
        for y in range(self.off_y, self.off_y + self.img_h):
            xs = []
            for i in range(len(self.outline) - 1):
                x1, y1 = self.outline[i]
                x2, y2 = self.outline[i+1]
                if (y1 <= y <= y2) or (y2 <= y <= y1):
                    if y1 != y2:
                        t = (y - y1) / (y2 - y1)
                        xs.append(x1 + t * (x2 - x1))
            xs.sort()
            self.y_crossings[y] = xs

        # Pre-render full heatmap surface
        self.full_surface = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
        self._prerender_full()

        # State — start dormant in select mode
        self.mode = "select"
        self.plotter_active = False
        self.plotter_start = time.time()
        self.elapsed = 0.0
        self.maint_pen_pos = 0.0
        self.phosphor_surface = None
        self.pulse_time = 0.0
        self.selected_index = 0
        self.wand_frame = None  # set externally after init
        self.wand_materialize_start = 0  # timestamp when materialize begins
        # Wand text animation state
        self.wand_text_phase = "idle"  # idle, typing_title, status_flash, offline, typing_instr
        self.wand_text_start = 0       # timestamp for current phase
        self.wand_char_index = 0       # chars revealed so far
        self.wand_instr_index = 0      # instruction chars revealed

    # ── heatmap drawn with numpy (ATLAS mini, 2026-11-30): the per-pixel
    # set_at loops ran ~2 fps on the Pi Zero. Same colours, in the theme. ──
    def _heat_setup(self):
        h, w = self.heatmap.shape
        hm = np.asarray(self.heatmap, dtype=np.float32)
        self._heat_on = hm >= 0.015                      # (h, w)
        self._heat_v0 = np.minimum(1.0, np.power(np.maximum(hm, 0), 0.45))
        self._heat_surf = pygame.Surface((w, h))
        self._heat_surf.set_colorkey((0, 0, 0))

    def _heat_colours(self, v):
        """(h, w) brightness 0..1 -> (h, w, 3) uint8 in the colour theme."""
        r = 20.0 + 235.0 * v
        g = 8.0 + 168.0 * v
        theme = _theme_now()
        out = np.zeros(v.shape + (3,), dtype=np.uint8)
        if theme == 'bw':
            gr = np.minimum(255, 0.62 * r + 0.38 * g + 0.5)
            out[..., 0] = out[..., 1] = out[..., 2] = gr
        elif theme == 'green':
            out[..., 0] = g * 0.3
            out[..., 1] = np.minimum(255, r)
            out[..., 2] = g * 0.35
        else:
            out[..., 0] = np.minimum(255, r)
            out[..., 1] = np.minimum(255, g)
        return out

    def _heat_band(self, y0, y1, row_boost):
        """Surface with heatmap rows y0..y1 (boost applied), colour-keyed."""
        v = self._heat_v0[y0:y1]
        if row_boost is not None:
            v = np.minimum(1.0, v * (1.0 + row_boost[y0:y1, None]))
        rgb = self._heat_colours(v)
        rgb[~self._heat_on[y0:y1]] = 0      # lit pixels are never pure black
        band = pygame.Surface((rgb.shape[1], y1 - y0))
        band.set_colorkey((0, 0, 0))
        pygame.surfarray.blit_array(band, rgb.transpose(1, 0, 2))
        return band

    def _heat_blit(self, surface, row_boost=None, max_row=None):
        """Draw the heatmap. row_boost: (h,) brightness boost per row;
        max_row: only rows above this are revealed (plotter). The unboosted
        picture is made once per theme; only boosted rows are redrawn."""
        h, w = self._heat_v0.shape
        theme = _theme_now()
        if getattr(self, '_heat_base_theme', None) != theme:
            self._heat_base = self._heat_band(0, h, None)
            self._heat_base_theme = theme
        top = h if max_row is None else max(0, min(h, max_row))
        if top <= 0:
            return
        surface.blit(self._heat_base, (self.off_x, self.off_y), pygame.Rect(0, 0, w, top))
        if row_boost is None:
            return
        rows = np.nonzero(row_boost[:top] > 0)[0]
        if rows.size == 0:
            return
        # contiguous runs of boosted rows (the pen's trail can wrap round)
        cuts = np.nonzero(np.diff(rows) > 1)[0]
        starts = np.concatenate(([rows[0]], rows[cuts + 1]))
        ends = np.concatenate((rows[cuts], [rows[-1]])) + 1
        for a, b in zip(starts, ends):
            band = self._heat_band(int(a), int(b), row_boost)
            surface.fill(COLOR_BG, pygame.Rect(self.off_x, self.off_y + int(a), w, int(b - a)))
            surface.blit(band, (self.off_x, self.off_y + int(a)))

    def _prerender_full(self):
        self._heat_setup()
        self.full_surface.fill((0, 0, 0, 0))
        self._heat_blit(self.full_surface)
        if len(self.outline) >= 3:
            pygame.draw.lines(self.full_surface, COLOR_TEXT, False, self.outline, 1)

    def replay(self):
        self.mode = "plotter"
        self.plotter_active = True
        self.plotter_start = time.time()
        self.elapsed = 0.0
        self.phosphor_surface = None
        self.maint_pen_pos = 0.0

    def enter_select(self):
        self.mode = "select"
        self.plotter_active = False
        self.maint_pen_pos = 0.0
        self.wand_materialize_start = time.time()
        self.wand_text_phase = "idle"
        self.wand_char_index = 0
        self.wand_instr_index = 0
        if self.phosphor_surface is None:
            self.phosphor_surface = self.full_surface.copy()

    def select_up(self):
        self.selected_index = (self.selected_index - 1) % len(BODY_REGIONS)

    def select_down(self):
        self.selected_index = (self.selected_index + 1) % len(BODY_REGIONS)

    def get_selected_region(self):
        return BODY_REGIONS[self.selected_index]

    def update(self, dt):
        self.pulse_time += dt
        self.elapsed = time.time() - self.plotter_start
        if self.mode == "plotter" and self.plotter_active:
            if self.elapsed >= TOTAL_DURATION:
                self.plotter_active = False
                self.mode = "select"
                self.maint_pen_pos = 0.0
                self.wand_materialize_start = time.time()
                self.wand_text_phase = "idle"
                self.wand_char_index = 0
                self.wand_instr_index = 0
        if self.mode == "select":
            self.maint_pen_pos += MAINT_SPEED * dt
            if self.maint_pen_pos >= 1.0:
                self.maint_pen_pos -= 1.0

    def draw(self, screen):
        frame = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
        frame.fill(COLOR_BG)

        if self.mode == "plotter":
            self._draw_plotter(frame)
        else:
            self._draw_select(frame)

        # Scanlines + round mask (built once; edge ring removed - Jase)
        if not hasattr(self, '_overlay'):
            ov = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
            for y in range(0, SCREEN_HEIGHT, 2):
                pygame.draw.line(ov, (0, 0, 0, 22), (0, y), (SCREEN_WIDTH, y), 1)
            mask = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
            mask.fill((0, 0, 0, 255))
            pygame.draw.circle(mask, (0, 0, 0, 0),
                               (SCREEN_CENTER_X, SCREEN_CENTER_Y), SCREEN_RADIUS)
            ov.blit(mask, (0, 0))
            self._overlay = ov
        frame.blit(self._overlay, (0, 0))

        # Phosphor ghost compositing
        screen.fill(COLOR_BG)
        is_drawing = (self.mode == "plotter" and self.plotter_active)

        if is_drawing:
            overall = self.elapsed / TOTAL_DURATION
            instab = INSTABILITY_START * max(0, 1.0 - overall * 2.0)
            jm = max(1, int(instab * 3))
            jx = random.randint(-jm, jm)
            jy = random.randint(-jm, jm)
            if self.phosphor_surface is not None:
                ghost = self.phosphor_surface.copy()
                ghost.set_alpha(int(GHOST_ALPHA_ACTIVE + instab * 50))
                screen.blit(ghost, (-jx, -jy))
            screen.blit(frame, (jx, jy))
        else:
            if random.random() < JITTER_CHANCE:
                jx = random.randint(-JITTER_MAX, JITTER_MAX)
                jy = random.randint(-JITTER_MAX, JITTER_MAX)
                if self.phosphor_surface is not None:
                    ghost = self.phosphor_surface.copy()
                    ghost.set_alpha(GHOST_ALPHA_JITTER)
                    screen.blit(ghost, (-jx, -jy))
                screen.blit(frame, (jx, jy))
            else:
                if self.phosphor_surface is not None:
                    ghost = self.phosphor_surface.copy()
                    ghost.set_alpha(GHOST_ALPHA_IDLE)
                    screen.blit(ghost, (0, 0))
                screen.blit(frame, (0, 0))
        self.phosphor_surface = frame.copy()

    def _draw_plotter(self, surface):
        t = self.elapsed
        if t < PHASE1_DURATION:
            prog = min(1.0, t / PHASE1_DURATION)
            draw_dist = prog * self.outline_len
            drawn_pts = [self.outline[0]]
            traveled = 0
            for i in range(len(self.outline) - 1):
                dx = self.outline[i+1][0] - self.outline[i][0]
                dy = self.outline[i+1][1] - self.outline[i][1]
                seg_len = math.sqrt(dx*dx + dy*dy)
                if seg_len < 0.001:
                    continue
                if traveled + seg_len <= draw_dist:
                    drawn_pts.append(self.outline[i+1])
                    traveled += seg_len
                else:
                    frac = (draw_dist - traveled) / seg_len
                    drawn_pts.append((int(self.outline[i][0] + dx * frac),
                                      int(self.outline[i][1] + dy * frac)))
                    break
            if len(drawn_pts) >= 2:
                flash_dist = self.outline_len * 0.08
                old_dist = max(0, draw_dist - flash_dist)
                old_pts = [self.outline[0]]
                trav = 0
                for i in range(len(self.outline) - 1):
                    dx = self.outline[i+1][0] - self.outline[i][0]
                    dy = self.outline[i+1][1] - self.outline[i][1]
                    sl = math.sqrt(dx*dx + dy*dy)
                    if sl < 0.001:
                        continue
                    if trav + sl <= old_dist:
                        old_pts.append(self.outline[i+1])
                        trav += sl
                    else:
                        frac = (old_dist - trav) / sl
                        old_pts.append((int(self.outline[i][0] + dx * frac),
                                        int(self.outline[i][1] + dy * frac)))
                        break
                if len(old_pts) >= 2:
                    pygame.draw.lines(surface, COLOR_TEXT, False, old_pts, 1)
                tail = drawn_pts[-max(8, len(drawn_pts)//4):]
                if len(tail) >= 2:
                    pygame.draw.lines(surface, COLOR_BRIGHT, False, tail, 1)
            pen = point_along_path(self.outline, draw_dist)
            self._draw_pen(surface, pen)
        else:
            pygame.draw.lines(surface, COLOR_TEXT, False, self.outline, 1)
            t2 = t - PHASE1_DURATION
            prog = min(1.0, t2 / PHASE2_DURATION)
            reveal_row = int(prog * self.img_h)
            rows = np.arange(self.heatmap.shape[0], dtype=np.float32)
            age = self.elapsed - (PHASE1_DURATION + rows / self.img_h * PHASE2_DURATION)
            boost = np.where((age > 0) & (age < FLASH_DURATION),
                             FLASH_BOOST * (1.0 - age / FLASH_DURATION), 0.0).astype(np.float32)
            self._heat_blit(surface, boost, min(reveal_row, self.img_h))
            pygame.draw.lines(surface, COLOR_TEXT, False, self.outline, 1)
            if prog < 1.0:
                pen_y = reveal_row + self.off_y
                pen_phase = (t2 * 6) % 2.0
                pen_x = int(self.off_x + (pen_phase if pen_phase < 1.0 else 2.0 - pen_phase) * self.img_w)
                self._draw_pen(surface, (pen_x, pen_y))
                glow = pygame.Surface((self.img_w, 3), pygame.SRCALPHA)
                glow.fill((*COLOR_DIM, 30))
                surface.blit(glow, (self.off_x, pen_y - 1))
        overall = self.elapsed / TOTAL_DURATION
        instab = INSTABILITY_START * max(0, 1.0 - overall * 2.0)
        for _ in range(int(instab * STATIC_MAX)):
            sx, sy = random.randint(10, 470), random.randint(10, 470)
            sb = random.randint(140, 255)
            surface.set_at((sx, sy), _tc((sb, int(sb * 0.65), 0)))

    def _draw_select(self, surface):
        region = BODY_REGIONS[self.selected_index]
        pen_frac = self.maint_pen_pos
        rows = np.arange(self.heatmap.shape[0], dtype=np.float32) / self.img_h
        dist = pen_frac - rows
        dist = np.where(dist < 0, dist + 1.0, dist)
        boost = np.where(dist < MAINT_TRAIL, MAINT_BOOST * (1.0 - dist / MAINT_TRAIL),
                         0.0).astype(np.float32)
        self._heat_blit(surface, boost)

        if region["fill"] == "pulse":
            # SYSTEMIC: smooth pulsing solid outline
            pulse = 0.5 + 0.5 * math.sin(self.pulse_time * FILL_PULSE_SPEED)
            oc = tuple(min(255, int(c * (0.4 + 0.4 * pulse))) for c in COLOR_TEXT)
            pygame.draw.lines(surface, oc, True, self.outline[:-1], 2)
        elif region["fill"] == "pulse_dashed":
            # WOUNDS & BITES: dashed outline (segmented, like wound markers
            # scattered around the body)
            pulse = 0.5 + 0.5 * math.sin(self.pulse_time * FILL_PULSE_SPEED)
            oc = tuple(min(255, int(c * (0.4 + 0.4 * pulse))) for c in COLOR_TEXT)
            # Walk outline drawing every other segment as a 'dash'
            pts = self.outline
            for i in range(0, len(pts) - 1, 4):
                # 2 visible points, then 2 hidden — gives a dot-dash feel
                if i + 1 < len(pts):
                    pygame.draw.line(surface, oc, pts[i], pts[i + 1], 2)
        elif region["fill"] == "glow":
            # RADIATION: fuzzy multi-stroke halo radiating outward from the
            # body outline. Halo intensity pulses; clean inner outline on top.
            halo_pulse = 0.5 + 0.5 * math.sin(self.pulse_time * FILL_PULSE_SPEED)
            halo_pulse = round(halo_pulse * 12) / 12.0       # cached steps (Pi speed)
            cache = self.__dict__.setdefault('_glow_cache', {})
            glow_surf = cache.get(halo_pulse)
            if glow_surf is not None:
                surface.blit(glow_surf, (0, 0))
            else:
              glow_surf = pygame.Surface(
                (SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
            # Progressively wider, dimmer strokes blend into a fuzzy halo.
            # Each (width, base_alpha) is modulated by halo_pulse so the
            # halo "breathes" outward and back. Order matters: widest first
            # so narrower bright strokes draw on top.
              strokes = [
                (13, 18),
                (10, 32),
                (7, 55),
                (5, 90),
                (3, 140),
              ]
              for w, a in strokes:
                a_pulsed = max(0, min(255,
                    int(a * (0.55 + 0.45 * halo_pulse))))
                pygame.draw.lines(
                    glow_surf, (*COLOR_TEXT, a_pulsed),
                    True, self.outline[:-1], w)
              # Bright clean inner outline at the very top of the halo
              pygame.draw.lines(
                glow_surf, COLOR_HIGHLIGHT, True, self.outline[:-1], 1)
              cache[halo_pulse] = glow_surf
              surface.blit(glow_surf, (0, 0))
        else:
            pulse = 0.7 + 0.3 * math.sin(self.pulse_time * FILL_PULSE_SPEED)
            alpha = int(FILL_ALPHA * pulse)
            cache = self.__dict__.setdefault('_fill_cache', {})
            fill_surf = cache.get(self.selected_index)
            if fill_surf is None:              # region shape drawn once (Pi speed)
                fill_surf = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
                fill_surf.set_colorkey((0, 0, 0))
                for y in range(region["y_min"], region["y_max"]):
                    xs = self.y_crossings.get(y, [])
                    for x_s, x_e in get_fill_spans(xs, region["fill"]):
                        if int(x_e - x_s) > 0:
                            pygame.draw.line(fill_surf, COLOR_BRIGHT,
                                             (int(x_s), y), (int(x_e), y), 1)
                cache[self.selected_index] = fill_surf
            fill_surf.set_alpha(alpha)
            surface.blit(fill_surf, (0, 0))
            pygame.draw.lines(surface, COLOR_TEXT, True, self.outline[:-1], 1)

        if not hasattr(self, '_fonts_sel'):     # SysFont is slow: once (Pi speed)
            self._fonts_sel = (pygame.font.SysFont("DejaVu Sans Mono", 13, bold=True),
                               pygame.font.SysFont("DejaVu Sans Mono", 10))
        font, font_sm = self._fonts_sel

        label_y = region["label_y"]
        label_text = "> " + region["name"]
        label_surf = font.render(label_text, True, COLOR_HIGHLIGHT)

        dy = label_y - SCREEN_CENTER_Y
        if abs(dy) < SCREEN_RADIUS:
            circle_x = SCREEN_CENTER_X - math.sqrt(SCREEN_RADIUS*SCREEN_RADIUS - dy*dy)
        else:
            circle_x = SCREEN_CENTER_X
        label_x = max(int(circle_x) + 8, 12)
        surface.blit(label_surf, (label_x, label_y - label_surf.get_height() // 2))

        label_right = label_x + label_surf.get_width() + 4
        xs = self.y_crossings.get(label_y, [])
        if xs:
            body_left = int(xs[0])
            if label_right < body_left - 6:
                pygame.draw.line(surface, COLOR_FAINT,
                               (label_right, label_y), (body_left - 2, label_y), 1)

        idx_text = font_sm.render(f"{self.selected_index + 1}/{len(BODY_REGIONS)}", True, COLOR_DIM)
        surface.blit(idx_text, (12, 450))

        # ── Wand overlay on right side ──
        if self.wand_frame is not None:
            self._draw_wand_overlay(surface, font_sm)

        for _ in range(25):
            sx, sy = random.randint(0, SCREEN_WIDTH-1), random.randint(0, SCREEN_HEIGHT-1)
            sb = random.randint(150, 255)
            surface.set_at((sx, sy), _tc((sb, int(sb * 0.7), 0)))

    def _draw_wand_overlay(self, surface, font_sm):
        """Draw wand with CRT materialize reveal + animated status text."""
        wand = self.wand_frame
        ww, wh = wand.get_size()

        # Position: right of body, vertically centered
        wx = 345
        wy = 135
        now = time.time()

        elapsed = now - self.wand_materialize_start
        materializing = elapsed < WAND_MATERIALIZE

        if materializing:
            self._draw_wand_materialize(surface, wand, wx, wy, ww, wh, elapsed)
            return  # no text during materialize

        # Post-materialize: static interlace only
        dirty = self._interlace_only(wand)
        surface.blit(dirty, (wx, wy))

        # ── Text animation state machine ──
        # Kick off typing when materialize just finished
        if self.wand_text_phase == "idle":
            self.wand_text_phase = "typing_title"
            self.wand_text_start = now
            self.wand_char_index = 0

        if not hasattr(self, '_fonts_wand'):    # SysFont is slow: once (Pi speed)
            self._fonts_wand = (pygame.font.SysFont("DejaVu Sans Mono", 13, bold=True),
                                pygame.font.SysFont("DejaVu Sans Mono", 11))
        font_title, font_wand = self._fonts_wand
        title_str = "IMAGING WAND"
        instr_str = "MANUALLY SELECT CONDITION"
        ty_base = wy + wh + 8

        # ── Phase: typing title ──
        if self.wand_text_phase == "typing_title":
            phase_elapsed = now - self.wand_text_start
            self.wand_char_index = min(len(title_str),
                                       int(phase_elapsed / WAND_TYPE_SPEED))
            revealed = title_str[:self.wand_char_index]
            txt = font_title.render(revealed, True, COLOR_TEXT)
            surface.blit(txt, (wx, ty_base))
            # Blinking cursor
            if int(now * 3) % 2:
                cx = wx + txt.get_width() + 2
                pygame.draw.rect(surface, COLOR_TEXT,
                                 (cx, ty_base + 1, 7, font_title.get_height() - 2))
            # Advance when done
            if self.wand_char_index >= len(title_str):
                self.wand_text_phase = "status_flash"
                self.wand_text_start = now

        # ── Phase: title done + STATUS flashing fast ──
        elif self.wand_text_phase == "status_flash":
            phase_elapsed = now - self.wand_text_start
            # Title + underline
            txt = font_title.render(title_str, True, COLOR_TEXT)
            surface.blit(txt, (wx, ty_base))
            line_y = ty_base + font_title.get_height() + 2
            pygame.draw.line(surface, COLOR_DIM,
                             (wx, line_y), (wx + txt.get_width(), line_y), 1)
            # STATUS flashing fast
            flash_on = int(now / WAND_STATUS_FLASH) % 2 == 0
            if flash_on:
                status = font_wand.render("STATUS", True, COLOR_BRIGHT)
                surface.blit(status, (wx, line_y + 6))
            # Advance after duration
            if phase_elapsed >= WAND_STATUS_DUR:
                self.wand_text_phase = "offline"
                self.wand_text_start = now
                self.wand_instr_index = 0

        # ── Phase: OFFLINE blink + type instruction ──
        elif self.wand_text_phase in ("offline", "done"):
            phase_elapsed = now - self.wand_text_start
            # Title + underline (permanent)
            txt = font_title.render(title_str, True, COLOR_TEXT)
            surface.blit(txt, (wx, ty_base))
            line_y = ty_base + font_title.get_height() + 2
            pygame.draw.line(surface, COLOR_DIM,
                             (wx, line_y), (wx + txt.get_width(), line_y), 1)
            # OFFLINE slow blink
            blink_on = int(now / WAND_BLINK_RATE) % 2 == 0
            offline_color = COLOR_TEXT if blink_on else COLOR_FAINT
            offline = font_wand.render("OFFLINE", True, offline_color)
            surface.blit(offline, (wx, line_y + 6))

            # Instruction typing
            instr_y = line_y + 24
            if self.wand_text_phase == "offline":
                # Wait for delay then start typing
                instr_elapsed = phase_elapsed - WAND_INSTR_DELAY
                if instr_elapsed > 0:
                    self.wand_instr_index = min(len(instr_str),
                                                int(instr_elapsed / WAND_TYPE_SPEED))
                if self.wand_instr_index >= len(instr_str):
                    self.wand_text_phase = "done"

            if self.wand_instr_index > 0:
                # Wrap instruction to fit — split at word boundaries
                revealed_instr = instr_str[:self.wand_instr_index]
                # Simple wrap: "MANUALLY SELECT" / "CONDITION"
                words = revealed_instr.split(" ")
                line1_words = []
                line2_words = []
                line1_w = 0
                max_w = 110  # px available
                for w in words:
                    tw = font_wand.size((" ".join(line1_words + [w])))[0]
                    if tw <= max_w or not line1_words:
                        line1_words.append(w)
                    else:
                        line2_words.append(w)
                l1 = " ".join(line1_words)
                l2 = " ".join(line2_words)
                if l1:
                    s1 = font_wand.render(l1, True, COLOR_DIM)
                    surface.blit(s1, (wx, instr_y))
                if l2:
                    s2 = font_wand.render(l2, True, COLOR_DIM)
                    surface.blit(s2, (wx, instr_y + 13))

                # Cursor while still typing
                if self.wand_text_phase == "offline" and int(now * 3) % 2:
                    last_line = l2 if l2 else l1
                    last_y = instr_y + (13 if l2 else 0)
                    cx = wx + font_wand.size(last_line)[0] + 2
                    pygame.draw.rect(surface, COLOR_DIM,
                                     (cx, last_y + 1, 6, font_wand.get_height() - 2))

    def _interlace_only(self, sprite):
        """Static interlace dimming — no jitter, tears, or roll."""
        sw, sh = sprite.get_size()
        dirty = sprite.copy()
        interlace = pygame.Surface((sw, sh), pygame.SRCALPHA)
        for y in range(0, sh, 2):
            interlace.fill((0, 0, 0, int(255 * (1.0 - FACE_INTERLACE_DIM))),
                           (0, y, sw, 1))
        dirty.blit(interlace, (0, 0))
        return dirty

    def _draw_wand_materialize(self, surface, wand, wx, wy, ww, wh, elapsed):
        """CRT power-on reveal with banding and distortion."""
        dur = WAND_MATERIALIZE

        if elapsed < dur * 0.15:
            # Phase 1: flickering scanline at center
            if random.random() < 0.7:
                line_y = wy + wh // 2 + random.randint(-2, 2)
                bright_a = random.randint(100, 220)
                bright = pygame.Surface((ww + 20, random.randint(1, 3)), pygame.SRCALPHA)
                bright.fill((*COLOR_DIM, bright_a))
                surface.blit(bright, (wx - 10 + random.randint(-3, 3), line_y))
            return

        if elapsed < dur * 0.3:
            # Phase 2: small unstable band forming
            inner_prog = (elapsed - dur * 0.15) / (dur * 0.15)
            half = int(inner_prog * wh * 0.15)
            center = wh // 2
            top = max(0, center - half)
            bot = min(wh, center + half)
            if bot > top:
                dirty = self._distort_sprite(wand)
                clip = dirty.subsurface((0, top, ww, bot - top))
                for row_y in range(bot - top):
                    jx = random.randint(-4, 4)
                    row = pygame.Surface((ww, 1), pygame.SRCALPHA)
                    row.blit(clip, (0, 0), (0, row_y, ww, 1))
                    if random.random() < 0.15:
                        continue
                    surface.blit(row, (wx + jx, wy + top + row_y))
            return

        # Phase 3: band expands with decreasing instability
        prog = min(1.0, (elapsed - dur * 0.3) / (dur * 0.7))
        prog = prog ** 0.7
        half_reveal = int(prog * wh / 2)
        center = wh // 2

        top = max(0, center - half_reveal)
        bot = min(wh, center + half_reveal)
        reveal_h = bot - top

        if reveal_h > 0:
            dirty = self._distort_sprite(wand)
            clipped = dirty.subsurface((0, top, ww, reveal_h))
            instability = max(0, 1.0 - prog * 1.2)

            for row_y in range(reveal_h):
                jx = int(instability * random.uniform(-3, 3))
                if random.random() < instability * 0.08:
                    continue
                row = pygame.Surface((ww, 1), pygame.SRCALPHA)
                row.blit(clipped, (0, 0), (0, row_y, ww, 1))
                surface.blit(row, (wx + jx, wy + top + row_y))

            # Bright scanline edges during reveal
            if instability > 0.1:
                for edge_y in [wy + top, wy + bot - 1]:
                    if random.random() < 0.4:
                        tear_w = random.randint(ww // 3, ww)
                        tear_x = wx + random.randint(-10, ww - tear_w)
                        tear = pygame.Surface((tear_w, random.randint(1, 3)), pygame.SRCALPHA)
                        tear.fill((*COLOR_DIM, random.randint(60, 140)))
                        surface.blit(tear, (tear_x, edge_y + random.randint(-3, 3)))

    def _distort_sprite(self, sprite):
        """CRT signal artifacts during materialize: interlace, tears, dropout, roll."""
        sw, sh = sprite.get_size()
        dirty = sprite.copy()

        # Interlace dimming
        interlace = pygame.Surface((sw, sh), pygame.SRCALPHA)
        for y in range(0, sh, 2):
            interlace.fill((0, 0, 0, int(255 * (1.0 - FACE_INTERLACE_DIM))),
                           (0, y, sw, 1))
        dirty.blit(interlace, (0, 0))

        # Horizontal tear
        if random.random() < FACE_TEAR_CHANCE:
            tear_y = random.randint(0, sh - 12)
            tear_h = random.randint(4, 12)
            tear_shift = random.choice([-1, 1]) * random.randint(2, FACE_TEAR_PX)
            band = pygame.Surface((sw, tear_h), pygame.SRCALPHA)
            band.blit(dirty, (0, 0), (0, tear_y, sw, tear_h))
            dirty.fill((0, 0, 0, 0), (0, tear_y, sw, tear_h))
            dirty.blit(band, (tear_shift, tear_y))

        # Scanline dropout
        if random.random() < FACE_DROPOUT_CHANCE:
            drop_y = random.randint(0, sh - FACE_DROPOUT_ROWS)
            drop_h = random.randint(1, FACE_DROPOUT_ROWS)
            dim = pygame.Surface((sw, drop_h), pygame.SRCALPHA)
            dim.fill((0, 0, 0, 200))
            dirty.blit(dim, (0, drop_y))

        # Vertical roll glitch
        if random.random() < FACE_ROLL_CHANCE:
            roll = random.randint(-FACE_ROLL_PX, FACE_ROLL_PX)
            rolled = pygame.Surface((sw, sh), pygame.SRCALPHA)
            rolled.fill((0, 0, 0, 0))
            rolled.blit(dirty, (0, roll))
            dirty = rolled

        return dirty

    def _draw_pen(self, surface, pos):
        x, y = int(pos[0]), int(pos[1])
        glow = pygame.Surface((PEN_GLOW_RADIUS*2, PEN_GLOW_RADIUS*2), pygame.SRCALPHA)
        pygame.draw.circle(glow, PEN_GLOW_COLOR,
                          (PEN_GLOW_RADIUS, PEN_GLOW_RADIUS), PEN_GLOW_RADIUS)
        surface.blit(glow, (x - PEN_GLOW_RADIUS, y - PEN_GLOW_RADIUS))
        pygame.draw.circle(surface, PEN_DOT_COLOR, (x, y), PEN_DOT_RADIUS)
        pygame.draw.circle(surface, PEN_DOT_CENTER, (x, y), max(1, PEN_DOT_RADIUS // 2))


# ─────────────────────────────────────────────
# DATA LOADING
# ─────────────────────────────────────────────
def load_database(data_dir):
    db = {}
    files = sorted(glob.glob(os.path.join(data_dir, "batch_*.json")))
    if not files:
        print(f"WARNING: No batch_*.json files found in {data_dir}")
        print(f"  Usage: python nursev2.py /path/to/json/")
        return db
    for fpath in files:
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            region = data["region"]
            db[region] = data["conditions"]
            print(f"  Loaded {os.path.basename(fpath)}: {len(data['conditions'])} conditions")
        except Exception as e:
            print(f"  ERROR loading {fpath}: {e}")
    return db


def load_descriptions(data_dir):
    desc_path = os.path.join(data_dir, "condition_descriptions.json")
    if not os.path.exists(desc_path):
        print(f"  No condition_descriptions.json found in {data_dir}")
        return {}
    try:
        with open(desc_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        descs = {k: v for k, v in data.items() if not k.startswith('_')}
        print(f"  Loaded condition_descriptions.json: {len(descs)} descriptions")
        return descs
    except Exception as e:
        print(f"  ERROR loading descriptions: {e}")
        return {}


# ─────────────────────────────────────────────
# CRT EFFECTS (exact copy from components.py)
# ─────────────────────────────────────────────
class CRTEffects:
    def __init__(self, width, height, settings=None):
        self.width = width
        self.height = height
        self.scan_line_pos = 0
        self.frame_count = 0
        self.white_bars = []
        self.white_bar_timer = time.time()

        # Honor launcher master settings if provided; fall back to module defaults
        s = settings or {}
        self.scanline_speed   = s.get('crt_scanline_speed', CRT_SCANLINE_SPEED)
        self.scanline_alpha   = s.get('crt_scanline_alpha', CRT_SCANLINE_ALPHA)
        self.snow_intensity   = s.get('crt_snow_intensity', CRT_SNOW_INTENSITY)
        self.white_bar_chance = s.get('crt_white_bar_chance', CRT_WHITE_BAR_CHANCE)
        self.white_bar_interval = CRT_WHITE_BAR_INTERVAL
        try:  # Settings > INTERFERENCE BARS how-often choice (atlas_mini/common/theme.py)
            from atlas_mini.common.theme import bar_rate
            rate = bar_rate(s)
            if rate is not None:
                self.white_bar_chance, self.white_bar_interval = rate
        except ImportError:
            pass

    def apply_all(self, screen):
        self._apply_scanline(screen)
        self._apply_snow(screen)
        self._apply_white_bars(screen)
        self.frame_count += 1

    def _apply_scanline(self, screen):
        self.scan_line_pos += self.scanline_speed
        if self.scan_line_pos >= self.height:
            self.scan_line_pos = 0
        scan_y = int(self.scan_line_pos)
        try:  # SCAN EFFECT: scan line or hum bar (atlas_mini/common/scan_bar.py)
            from atlas_mini.common import scan_bar
            scan_bar.draw(screen, scan_y, CRT_SCANLINE_HEIGHT, self.scanline_alpha, COLOR_BRIGHT)
            return
        except ImportError:
            pass
        scan_surface = pygame.Surface(
            (self.width, CRT_SCANLINE_HEIGHT), pygame.SRCALPHA
        )
        scan_surface.fill((*COLOR_BRIGHT[:3], self.scanline_alpha))
        screen.blit(scan_surface, (0, scan_y))

    def _apply_snow(self, screen):
        num_pixels = int(self.width * self.height * self.snow_intensity * 0.001)
        for _ in range(num_pixels):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(80, 180)
            screen.set_at((x, y), _tc((brightness, int(brightness * 0.65), 0)))

    def _apply_white_bars(self, screen):
        current_time = time.time()
        min_interval, max_interval = self.white_bar_interval
        if current_time - self.white_bar_timer > random.uniform(min_interval, max_interval):
            if random.random() < self.white_bar_chance:
                self.white_bars.append({
                    'y': random.randint(0, self.height - 20),
                    'height': random.randint(1, 4),
                    'start': current_time,
                    'duration': random.uniform(0.05, 0.1)
                })
            self.white_bar_timer = current_time
        active = []
        for bar in self.white_bars:
            age = current_time - bar['start']
            if age < bar['duration']:
                alpha = int(60 * (1.0 - age / bar['duration']))
                bar_surface = pygame.Surface(
                    (self.width, bar['height']), pygame.SRCALPHA
                )
                bar_surface.fill((*COLOR_TEXT[:3], alpha))
                screen.blit(bar_surface, (0, bar['y']))
                active.append(bar)
        self.white_bars = active


# ─────────────────────────────────────────────
# CRT GLITCH TRANSITION (from crt_transition.py)
# ─────────────────────────────────────────────
class CRTTransition:
    MIN_DURATION = 0.3
    MAX_DURATION = 0.9
    HEAVY_GLITCH_CHANCE = 0.10

    def __init__(self, screen):
        self.screen = screen
        self.width = SCREEN_WIDTH
        self.height = SCREEN_HEIGHT
        self.active = False
        self.start_time = 0
        self.duration = 0.7
        self.roll_speed_mult = 1.0
        self.static_mult = 1.0
        self.tear_mult = 1.0
        self.h_bar_count = 8
        self.is_heavy = False
        self.pre_surface = None
        self.post_surface = None
        self.on_complete = None

    def start(self, pre_surface, post_surface, mode='auto', on_complete=None):
        self.on_complete = on_complete
        if mode == 'off':
            self.active = False
            if on_complete:
                on_complete()
            return
        self.pre_surface = pre_surface.copy()
        self.post_surface = post_surface.copy()
        if mode == 'auto':
            self._randomize()
        else:
            self.duration = 0.7
            self.roll_speed_mult = 1.0
            self.static_mult = 1.0
            self.tear_mult = 1.0
            self.h_bar_count = 8
            self.is_heavy = False
        self.active = True
        self.start_time = time.time()

    def _randomize(self):
        self.is_heavy = random.random() < self.HEAVY_GLITCH_CHANCE
        if self.is_heavy:
            self.duration = random.uniform(0.7, self.MAX_DURATION)
            self.roll_speed_mult = random.uniform(1.2, 1.8)
            self.static_mult = random.uniform(1.5, 2.5)
            self.tear_mult = random.uniform(1.5, 2.0)
            self.h_bar_count = random.randint(12, 20)
        else:
            self.duration = random.uniform(self.MIN_DURATION, self.MAX_DURATION)
            self.roll_speed_mult = random.uniform(0.7, 1.4)
            self.static_mult = random.uniform(0.5, 1.5)
            self.tear_mult = random.uniform(0.5, 1.5)
            self.h_bar_count = random.randint(4, 12)

    def update(self):
        if not self.active:
            return False
        if time.time() - self.start_time >= self.duration:
            self.active = False
            if self.on_complete:
                self.on_complete()
            return False
        return True

    def render(self):
        if not self.active:
            return
        elapsed = time.time() - self.start_time
        p = min(1.0, elapsed / self.duration)
        self.screen.fill(COLOR_BG)
        if p < 0.15:
            pp = p / 0.15
            self._roll(self.pre_surface,
                       int(pp * 80 * self.roll_speed_mult),
                       int(math.sin(pp * 20) * 15 * self.tear_mult),
                       pp * 0.3 * self.tear_mult)
            self._static((0.1 + pp * 0.3) * self.static_mult)
        elif p < 0.5:
            pp = (p - 0.15) / 0.35
            rs = (400 + pp * 600) * self.roll_speed_mult
            ro = int((p - 0.15) * rs) % self.height
            self._blend(self.pre_surface, self.post_surface, ro, pp,
                        int(math.sin(p * 50) * 25 * self.tear_mult * (1 - pp)),
                        0.5 * self.tear_mult * (1 - pp))
            self._static(0.4 * self.static_mult * (1 - pp * 0.5))
            self._hbars(self.h_bar_count)
        elif p < 0.7:
            pp = (p - 0.5) / 0.2
            self._roll(self.post_surface,
                       int((1 - pp) * 100 * self.roll_speed_mult),
                       int(math.sin(p * 30) * 10 * self.tear_mult * (1 - pp)),
                       0.2 * self.tear_mult * (1 - pp))
            self._static(0.15 * self.static_mult * (1 - pp))
        else:
            pp = (p - 0.7) / 0.3
            j = int((1 - pp) * 5 * self.tear_mult)
            ho = random.randint(-j, j) if j > 0 else 0
            vo = random.randint(-j, j) if j > 0 else 0
            self.screen.blit(self.post_surface, (ho, vo))
            self._static(0.05 * self.static_mult * (1 - pp))

    def _roll(self, surf, ro, ho=0, tear=0):
        h = self.height
        if 0 < ro < h:
            self.screen.blit(surf.subsurface((0, h - ro, self.width, ro)), (ho, 0))
            self.screen.blit(surf.subsurface((0, 0, self.width, h - ro)), (ho, ro))
            if tear > 0:
                ts = pygame.Surface((self.width, 3), pygame.SRCALPHA)
                ts.fill((*COLOR_BRIGHT[:3], int(200 * tear)))
                self.screen.blit(ts, (0, ro - 1))
        else:
            self.screen.blit(surf, (ho, 0))

    def _blend(self, s1, s2, ro, blend, ho=0, tear=0):
        b = pygame.Surface((self.width, self.height))
        b.blit(s1, (0, 0))
        s2.set_alpha(int(blend * 255))
        b.blit(s2, (0, 0))
        s2.set_alpha(255)
        self._roll(b, ro, ho, tear)

    def _static(self, intensity):
        if intensity <= 0:
            return
        n = int(self.width * self.height * intensity * 0.02)
        for _ in range(n):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            br = random.randint(100, 255)
            self.screen.set_at((x, y), _tc((br, int(br * 0.6), 0)))

    def _hbars(self, count):
        for _ in range(count):
            y = random.randint(0, self.height - 1)
            h = random.randint(1, 4)
            a = random.randint(50, 150)
            bar = pygame.Surface((self.width, h), pygame.SRCALPHA)
            bar.fill((*COLOR_TEXT[:3], a))
            self.screen.blit(bar, (0, y))


# ─────────────────────────────────────────────
# ROUND MASK + HELPERS (from components.py)
# ─────────────────────────────────────────────
_MASKS = {}


def draw_round_mask(screen, width, height):
    mask = _MASKS.get((width, height))
    if mask is None:                       # built once (Pi speed)
        mask = pygame.Surface((width, height), pygame.SRCALPHA)
        mask.fill((0, 0, 0, 255))
        pygame.draw.circle(mask, (0, 0, 0, 0), (width // 2, height // 2), width // 2)
        _MASKS[(width, height)] = mask
    screen.blit(mask, (0, 0))


def get_line_x_extent(y, edge_buffer=MENU_EDGE_BUFFER):
    dy = abs(y - SCREEN_CENTER_Y)
    radius = SCREEN_RADIUS - edge_buffer
    if dy >= radius:
        return None, None
    dx = math.sqrt(radius * radius - dy * dy)
    return int(SCREEN_CENTER_X - dx), int(SCREEN_CENTER_X + dx)


def draw_text_centered(screen, text, y, font, color):
    surf = font.render(text, True, color)
    rect = surf.get_rect(center=(SCREEN_CENTER_X, y))
    screen.blit(surf, rect)


def wrap_text(text, font, max_width):
    words = text.split()
    lines = []
    current = ""
    for word in words:
        test = current + (" " if current else "") + word
        if font.size(test)[0] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            if font.size(word)[0] > max_width:
                while word:
                    for i in range(len(word), 0, -1):
                        if font.size(word[:i])[0] <= max_width:
                            lines.append(word[:i])
                            word = word[i:]
                            break
                    else:
                        lines.append(word[0])
                        word = word[1:]
                    current = ""
            else:
                current = word
    if current:
        lines.append(current)
    return lines if lines else [""]


def truncate_text(text, font, max_width):
    if font.size(text)[0] <= max_width:
        return text
    while len(text) > 3 and font.size(text + "...")[0] > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


# ─────────────────────────────────────────────
# APPLICATION
# ─────────────────────────────────────────────
class NurseGladysApp:
    def __init__(self, screen=None, master_settings=None, data_dir=None,
                 input_handler=None):
        # Embedded mode: launcher passes its own screen; we don't init/quit pygame
        self._embedded = screen is not None
        if self._embedded:
            self.screen = screen
        else:
            pygame.init()
            self.screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
            pygame.display.set_caption("ATLAS — Experimental Medical Database")

        # Optional rotary handler — when provided, we poll it each frame and
        # synthesize the equivalent key events into handle_key().
        self.input_handler = input_handler

        # Resolve data dir: explicit arg > this file's directory
        self.data_dir = data_dir or os.path.dirname(os.path.abspath(__file__))

        # Honor launcher CRT settings if provided
        self.master_settings = master_settings or {}
        self.crt_enabled = self.master_settings.get('crt_enabled', True)

        # Exit flags read by run() and the launcher wrapper
        self._quit_app = False           # window closed → tell launcher to fully exit
        self._exit_to_launcher = False   # back from top-level → return to menu

        self.clock = pygame.time.Clock()
        self.crt = CRTEffects(SCREEN_WIDTH, SCREEN_HEIGHT, self.master_settings)
        self.transition = CRTTransition(self.screen)

        # Fonts
        mono = ["Consolas", "Courier New", "DejaVu Sans Mono",
                "Liberation Mono", "monospace"]
        self.fonts = {}
        for name in mono:
            try:
                self.fonts['title']  = pygame.font.SysFont(name, FONT_TITLE, bold=True)
                self.fonts['header'] = pygame.font.SysFont(name, FONT_HEADER, bold=True)
                self.fonts['label']  = pygame.font.SysFont(name, FONT_LABEL)
                self.fonts['med']    = pygame.font.SysFont(name, FONT_MEDIUM)
                self.fonts['small']  = pygame.font.SysFont(name, FONT_SMALL)
                break
            except Exception:
                continue
        if 'title' not in self.fonts:
            self.fonts['title']  = pygame.font.Font(None, FONT_TITLE)
            self.fonts['header'] = pygame.font.Font(None, FONT_HEADER)
            self.fonts['label']  = pygame.font.Font(None, FONT_LABEL)
            self.fonts['med']    = pygame.font.Font(None, FONT_MEDIUM)
            self.fonts['small']  = pygame.font.Font(None, FONT_SMALL)

        # Load data
        print(f"Loading database from: {self.data_dir}")
        self.db = load_database(self.data_dir)
        self.descriptions = load_descriptions(self.data_dir)
        self.total_conditions = sum(len(v) for v in self.db.values())
        print(f"Total: {self.total_conditions} conditions across {len(self.db)} regions")
        print(f"Descriptions: {len(self.descriptions)} loaded\n")

        # Body diagram
        data_path = os.path.join(self.data_dir, 'body_data3.npz')
        if not os.path.exists(data_path):
            data_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'body_data3.npz')
        self.body = BodyDiagram(data_path)

        # Face sprites
        self.face_frames = {}
        for key, fname in FACE_FILES.items():
            fpath = os.path.join(self.data_dir, fname)
            if not os.path.exists(fpath):
                fpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), fname)
            try:
                self.face_frames[key] = _tart(pygame.image.load(fpath).convert_alpha())
                print(f"  Loaded {fname}: {self.face_frames[key].get_size()}")
            except Exception as e:
                print(f"  WARNING: Could not load {fname}: {e}")
                # Create placeholder
                s = pygame.Surface((142, 200), pygame.SRCALPHA)
                s.fill((0, 0, 0, 0))
                self.face_frames[key] = s

        # Wand sprite
        self.wand_frame = None
        for try_path in [os.path.join(self.data_dir, WAND_FILE),
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), WAND_FILE)]:
            if os.path.exists(try_path):
                try:
                    self.wand_frame = _tart(pygame.image.load(try_path).convert_alpha())
                    print(f"  Loaded {WAND_FILE}: {self.wand_frame.get_size()}")
                except Exception as e:
                    print(f"  WARNING: Could not load {WAND_FILE}: {e}")
                break
        if self.wand_frame is None:
            print(f"  WARNING: {WAND_FILE} not found, creating placeholder")
            s = pygame.Surface((70, 106), pygame.SRCALPHA)
            s.fill((0, 0, 0, 0))
            self.wand_frame = s

        # Pass wand to body diagram for overlay rendering
        self.body.wand_frame = self.wand_frame

        # Illustration cache (lazy-loaded). Keyed by filename.
        # Source: WTNID 2010 (Hesperian) and project assets.
        self._illustration_cache = {}
        self._illustrations_dir = os.path.join(self.data_dir, 'illustrations')

        # State
        self.state = "splash"
        self.pending_state = None
        self.selected_region = None
        self.selected_condition = None
        self.highlight = 0
        self.scroll_offset = 0
        self.tab = 0

        # Treatment-view focus model — two-tier:
        #   focus_zone == "tab" means the tab bar itself is focused.
        #     The illuminated tab is always self.tab.
        #     Select on tab bar -> advance self.tab (TREAT/RES/DIAG cycle),
        #     focus_zone stays "tab".
        #     Rotary down on tab bar -> drop into content of the current tab.
        #     Rotary up on tab bar -> no-op.
        #   focus_zone == "content" means a row inside the current tab's
        #     content stripe is focused.
        #     Each tab has its own remembered focus index in content_focus.
        #     Rotary up past the first item -> back to tab bar.
        #     Rotary down past the last item -> stay (no wrap).
        self.focus_zone = "tab"
        self.content_focus = {0: 0, 1: 0, 2: 0}   # tab_id -> focusable idx
        self.content_scroll = 0

        # Per-tab cached layout, keyed by tab id. Built once per
        # (condition, tab) pair to keep focus and rendering stable across
        # frames. Cleared when condition changes.
        self._tab_layout_cache = {}    # tab_id -> dict
        self._tab_layout_cond_id = None  # cache invalidation key

        # Fullscreen diagram state
        self.diagram_zoom = 1.0       # 1.0 = fit-to-screen
        self.diagram_full_idx = 0     # which diagram entry we're showing

        self.splash_start = time.time()
        self.pulse_time = 0

        # Intro state
        self._init_intro()

    def _init_intro(self):
        """Initialize / reset intro screen state."""
        self.intro_start = 0
        self.intro_phase = "reveal"  # reveal, typing, terminated, wait
        self.intro_char_index = 0
        self.intro_last_char_time = 0
        self.intro_term_index = 0
        self.intro_term_start = 0
        self.intro_wait_start = 0
        # Pre-wrap intro text into lines
        self.intro_lines = wrap_text(INTRO_TEXT, self.fonts['med'], INTRO_TEXT_WIDTH)
        self.intro_flat = INTRO_TEXT  # flat string for char-by-char
        # Blink state
        self.blink_active = False
        self.blink_start_time = 0
        self.blink_next_time = 0
        self.blink_is_double = False
        self.blink_phase = 0  # 0=first, 1=gap, 2=second (for double)
        # Mouth state
        self.mouth_open = False
        self.mouth_char_counter = 0

    def _start_intro(self):
        """Begin intro sequence fresh."""
        self._init_intro()
        self.intro_start = time.time()
        self.intro_phase = "reveal"
        self.blink_next_time = time.time() + random.uniform(BLINK_MIN_INTERVAL, BLINK_MAX_INTERVAL)

    # ─── FACE ANIMATION ───

    def _get_face_frame(self):
        """Return the correct face surface based on blink/mouth state."""
        now = time.time()

        # Blink logic
        eyes_closed = False
        if self.blink_active:
            blink_elapsed = now - self.blink_start_time
            if self.blink_is_double:
                # Double blink: close, open, close, open
                if blink_elapsed < BLINK_DURATION:
                    eyes_closed = True
                elif blink_elapsed < BLINK_DURATION + DOUBLE_BLINK_GAP:
                    eyes_closed = False
                elif blink_elapsed < BLINK_DURATION * 2 + DOUBLE_BLINK_GAP:
                    eyes_closed = True
                else:
                    self.blink_active = False
            else:
                if blink_elapsed < BLINK_DURATION:
                    eyes_closed = True
                else:
                    self.blink_active = False

        # Trigger next blink
        if not self.blink_active and now >= self.blink_next_time:
            self.blink_active = True
            self.blink_start_time = now
            self.blink_is_double = random.random() < DOUBLE_BLINK_CHANCE
            self.blink_next_time = now + random.uniform(BLINK_MIN_INTERVAL, BLINK_MAX_INTERVAL)

        # Select frame
        if eyes_closed:
            return self.face_frames['blink']
        elif self.mouth_open:
            return self.face_frames['talk']
        else:
            return self.face_frames['idle']

    def _typing_delay(self, char):
        """Return delay for a given character."""
        if char in '.!':
            return TYPING_PERIOD
        elif char == ',':
            return TYPING_COMMA
        elif char == ' ':
            return TYPING_SPACE
        else:
            return TYPING_SPEED

    # ─── STATE TRANSITIONS ───

    def _change_state(self, new_state, **kwargs):
        """State change with CRT glitch transition."""
        if self.transition.active:
            return
        pre = self.screen.copy()
        if 'region' in kwargs:
            self.selected_region = kwargs['region']
        if 'condition' in kwargs:
            self.selected_condition = kwargs['condition']
        if 'highlight' in kwargs:
            self.highlight = kwargs['highlight']
        if 'scroll' in kwargs:
            self.scroll_offset = kwargs['scroll']
        if 'tab' in kwargs:
            self.tab = kwargs['tab']
        if 'content_scroll' in kwargs:
            self.content_scroll = kwargs['content_scroll']

        # Entering treatment view: focus the tab bar; reset per-tab focus
        # indices; invalidate the layout cache (new condition).
        if new_state == "treatment":
            self.focus_zone = "tab"
            self.content_focus = {0: 0, 1: 0, 2: 0}
            self.content_scroll = 0
            self._tab_layout_cache = {}
            cond = self.selected_condition
            self._tab_layout_cond_id = cond.get("condition_id") if cond else None

        if new_state == "body_select":
            if kwargs.get('replay'):
                self.body.replay()
            else:
                self.body.enter_select()
                if 'body_index' in kwargs:
                    self.body.selected_index = kwargs['body_index']

        if new_state == "intro":
            self._start_intro()

        self.pending_state = new_state
        old_state = self.state
        self.state = new_state
        self._draw_content()
        post = self.screen.copy()
        self.state = old_state

        needs_replay = (new_state == "body_select" and kwargs.get('replay'))

        def on_done():
            self.state = self.pending_state
            self.pending_state = None
            if needs_replay:
                self.body.replay()
            if self.state == "intro":
                self._start_intro()
        self.transition.start(pre, post, mode='auto', on_complete=on_done)

    def _draw_content(self):
        """Render current state content."""
        if self.state == "body_select":
            self.body.draw(self.screen)
        else:
            self.screen.fill(COLOR_BG)
            if self.state == "splash":
                self._draw_splash()
            elif self.state == "intro":
                self._draw_intro()
            elif self.state == "conditions":
                self._draw_conditions()
            elif self.state == "treatment":
                self._draw_treatment()
            elif self.state == "diagram_full":
                self._draw_diagram_full()

    def run(self):
        running = True
        while running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self._quit_app = True
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if not self.transition.active:
                        self.handle_key(event.key)
                elif event.type == pygame.MOUSEWHEEL:
                    if not self.transition.active:
                        self.handle_scroll(event.y)

            # Poll the launcher's rotary handler (Pi GPIO). On desktop with
            # the MockInputHandler this stays a no-op since we don't feed
            # keyboard events into it from here — direct KEYDOWN above
            # handles the keyboard path.
            if self.input_handler is not None and not self.transition.active:
                rotation, select, hold, back = self.input_handler.poll()
                if rotation < 0:
                    self.handle_key(pygame.K_UP)
                elif rotation > 0:
                    self.handle_key(pygame.K_DOWN)
                if select:
                    self.handle_key(pygame.K_RETURN)
                if back:
                    self.handle_key(pygame.K_ESCAPE)

            # ATLAS mini LOCK SCREEN: no input for LOCK AFTER, or knob held
            if _lock is not None and _lock.due():
                self._exit_to_launcher = True
            if self._exit_to_launcher or self._quit_app:
                running = False
                break
            self.update()
            self.draw()
            self.clock.tick(FPS)
        # Only tear down pygame when we own it (standalone mode)
        if not self._embedded:
            pygame.quit()
        return self._quit_app

    def handle_scroll(self, direction):
        if self.state == "treatment":
            # Mousewheel mirrors rotary on the focus model. Wheel up == K_UP,
            # wheel down == K_DOWN. Reuse the keyboard handler so behavior
            # is identical (no wrap, tab-bar boundary, etc.).
            self.handle_key(pygame.K_UP if direction > 0 else pygame.K_DOWN)
        elif self.state == "diagram_full":
            # Mousewheel zooms
            if direction > 0:
                self.diagram_zoom = min(4.0, self.diagram_zoom + 0.15)
            else:
                self.diagram_zoom = max(0.5, self.diagram_zoom - 0.15)
        elif self.state == "conditions":
            conds = self.db.get(self.selected_region, [])
            if direction > 0:
                self.highlight = max(self.highlight - 1, 0)
            else:
                self.highlight = min(self.highlight + 1, len(conds) - 1)
        elif self.state == "body_select" and self.body.mode == "select":
            if direction > 0:
                self.body.select_up()
            else:
                self.body.select_down()

    def handle_key(self, key):
        # Top-level back: exit module back to launcher menu
        TOP_LEVEL_STATES = ("splash", "intro", "body_select")
        if key in (pygame.K_ESCAPE, pygame.K_BACKSPACE) and self.state in TOP_LEVEL_STATES:
            # In body_select, only exit when in select mode (not mid-animation replay)
            if self.state == "body_select" and self.body.mode != "select":
                self.body.enter_select()
                return
            self._exit_to_launcher = True
            return

        if self.state == "splash":
            if key == pygame.K_RETURN:
                self._change_state("intro")

        elif self.state == "intro":
            # Select skips intro to body select
            if key == pygame.K_RETURN:
                self._change_state("body_select", replay=True)

        elif self.state == "body_select":
            if self.body.mode == "select":
                if key in (pygame.K_DOWN, pygame.K_RIGHT):
                    self.body.select_down()
                elif key in (pygame.K_UP, pygame.K_LEFT):
                    self.body.select_up()
                elif key == pygame.K_RETURN:
                    region = self.body.get_selected_region()
                    region_id = region["id"]
                    if region_id in self.db and self.db[region_id]:
                        self._change_state("conditions", region=region_id,
                                           highlight=0, scroll=0)
            else:
                if key in (pygame.K_RETURN, pygame.K_UP, pygame.K_DOWN):
                    self.body.enter_select()

        elif self.state == "conditions":
            conditions = self.db.get(self.selected_region, [])
            if key == pygame.K_DOWN:
                self.highlight = min(self.highlight + 1, len(conditions) - 1)
            elif key == pygame.K_UP:
                self.highlight = max(self.highlight - 1, 0)
            elif key == pygame.K_RETURN:
                if conditions:
                    self._change_state("treatment",
                                       condition=conditions[self.highlight],
                                       tab=0, content_scroll=0)
            elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                body_idx = 0
                for i, r in enumerate(BODY_REGIONS):
                    if r["id"] == self.selected_region:
                        body_idx = i
                        break
                self._change_state("body_select", body_index=body_idx, region=None)

        elif self.state == "treatment":
            # Two-tier focus: tab bar OR content. See __init__ comment.
            if key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self._change_state("conditions", content_scroll=0)
                return

            layout = self._tab_layout_cache.get(self.tab)
            n_focusable = len(layout['focusable']) if layout else 0

            if self.focus_zone == "tab":
                if key == pygame.K_DOWN:
                    # Drop into content if the current tab has any focusable
                    # rows; otherwise stay on the tab bar.
                    if n_focusable > 0:
                        self.focus_zone = "content"
                        # Resume at remembered position for this tab,
                        # clamped to the current focusable count.
                        self.content_focus[self.tab] = min(
                            self.content_focus.get(self.tab, 0),
                            n_focusable - 1,
                        )
                elif key == pygame.K_UP:
                    pass  # no-op at top
                elif key == pygame.K_RETURN:
                    # Advance illuminated tab; stay on the tab bar.
                    self.tab = (self.tab + 1) % 3
                    self.content_scroll = 0

            elif self.focus_zone == "content":
                if n_focusable == 0:
                    # No content to focus on; bounce back to tab bar.
                    self.focus_zone = "tab"
                    return
                cur = self.content_focus.get(self.tab, 0)
                if key == pygame.K_DOWN:
                    if cur < n_focusable - 1:
                        self.content_focus[self.tab] = cur + 1
                    # else: stay (no wrap)
                elif key == pygame.K_UP:
                    if cur > 0:
                        self.content_focus[self.tab] = cur - 1
                    else:
                        # Past the first content row -> tab bar
                        self.focus_zone = "tab"
                        self.content_scroll = 0
                elif key == pygame.K_RETURN:
                    # Only diagram rows do anything on select. Text rows are
                    # silent.
                    foc_li = layout['focusable'][cur]
                    row = layout['rows'][foc_li]
                    if row[0] == "illus":
                        # Find which diagram entry this is (0-based among
                        # this condition's illustrations array).
                        diag_count = 0
                        for j in range(foc_li):
                            if layout['rows'][j][0] == "illus":
                                diag_count += 1
                        self.diagram_full_idx = diag_count
                        self.diagram_zoom = 1.0
                        self.state = "diagram_full"

        elif self.state == "diagram_full":
            # Fullscreen: rotary zooms; select/back returns to DIAG list.
            if key in (pygame.K_RETURN, pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self.state = "treatment"
            elif key == pygame.K_DOWN:
                self.diagram_zoom = max(0.5, self.diagram_zoom - 0.15)
            elif key == pygame.K_UP:
                self.diagram_zoom = min(4.0, self.diagram_zoom + 0.15)

    def update(self):
        self.pulse_time += 1.0 / FPS
        dt = self.clock.get_time() / 1000.0
        now = time.time()

        if self.state == "splash" and not self.transition.active:
            if now - self.splash_start > 3.5:
                self._change_state("intro")

        elif self.state == "intro" and not self.transition.active:
            elapsed = now - self.intro_start

            if self.intro_phase == "reveal":
                if elapsed >= FACE_REVEAL_DUR:
                    self.intro_phase = "typing"
                    self.intro_last_char_time = now

            elif self.intro_phase == "typing":
                # Advance typewriter
                if self.intro_char_index < len(self.intro_flat):
                    char = self.intro_flat[self.intro_char_index]
                    delay = self._typing_delay(char)
                    if now - self.intro_last_char_time >= delay:
                        self.intro_char_index += 1
                        self.intro_last_char_time = now
                        # Mouth animation: open every N non-space chars
                        if char not in ' .,!':
                            self.mouth_char_counter += 1
                            if self.mouth_char_counter % MOUTH_CHARS == 0:
                                self.mouth_open = True
                            elif self.mouth_char_counter % MOUTH_CHARS >= MOUTH_OPEN_CHARS:
                                self.mouth_open = False
                        else:
                            self.mouth_open = False
                else:
                    # Typing done — pause then start terminated
                    self.mouth_open = False
                    self.intro_phase = "terminated"
                    self.intro_term_start = now + 0.6  # brief pause
                    self.intro_term_index = 0

            elif self.intro_phase == "terminated":
                if now >= self.intro_term_start:
                    if self.intro_term_index < len(INTRO_TERMINATED):
                        if now - self.intro_last_char_time >= TYPING_TERM_SPEED:
                            self.intro_term_index += 1
                            self.intro_last_char_time = now
                    else:
                        self.intro_phase = "wait"
                        self.intro_wait_start = now

            elif self.intro_phase == "wait":
                if now - self.intro_wait_start >= INTRO_WAIT_DUR:
                    self._change_state("body_select", replay=True)

        if self.state == "body_select":
            self.body.update(dt)

        self.transition.update()

    def draw(self):
        if self.transition.active:
            self.transition.render()
            if self.crt_enabled:
                self.crt.apply_all(self.screen)
            draw_round_mask(self.screen, SCREEN_WIDTH, SCREEN_HEIGHT)   # (edge ring removed - Jase)
        elif self.state == "body_select":
            self.body.draw(self.screen)
        else:
            self._draw_content()
            if self.crt_enabled:
                self.crt.apply_all(self.screen)
            draw_round_mask(self.screen, SCREEN_WIDTH, SCREEN_HEIGHT)   # (edge ring removed - Jase)
        pygame.display.flip()

    # ─────────────────────────────────────────
    # SPLASH
    # ─────────────────────────────────────────
    def _draw_splash(self):
        elapsed = time.time() - self.splash_start
        glow = 0.75 + 0.25 * math.sin(time.time() * 3)

        if elapsed > 0.5:
            gc = tuple(int(c * glow) for c in COLOR_HIGHLIGHT)
            draw_text_centered(self.screen, "EXPERIMENTAL",
                               200, self.fonts['title'], gc)
            draw_text_centered(self.screen, "MEDICAL DATABASE",
                               235, self.fonts['title'], gc)
        if elapsed > 1.5:
            bar_w = 200
            bx = SCREEN_CENTER_X - bar_w // 2
            by = 270
            pygame.draw.rect(self.screen, COLOR_FAINT, (bx, by, bar_w, 4))
            fill = min(1.0, (elapsed - 1.5) / 2.0)
            pygame.draw.rect(self.screen, COLOR_TEXT, (bx, by, int(bar_w * fill), 4))
        if elapsed > 3.0 and int(time.time() * 2) % 2:
            draw_text_centered(self.screen, "PRESS ENTER",
                               310, self.fonts['small'], COLOR_TEXT)

    # ─────────────────────────────────────────
    # INTRO — FACE + TYPEWRITER
    # ─────────────────────────────────────────
    def _draw_intro(self):
        elapsed = time.time() - self.intro_start
        face = self._get_face_frame()
        fw, fh = face.get_size()
        fx = SCREEN_CENTER_X - fw // 2
        fy = FACE_TOP_Y

        # ── Face reveal / display ──
        if self.intro_phase == "reveal" and elapsed < FACE_REVEAL_DUR:
            self._draw_face_reveal(face, fx, fy, fw, fh, elapsed)
        else:
            # Apply CRT structural distortion before blitting
            dirty = self._distort_face(face)
            self.screen.blit(dirty, (fx, fy))

        # ── Typewriter text area ──
        if self.intro_phase in ("typing", "terminated", "wait"):
            self._draw_typewriter()
        # (Chat input bar and [CONNECTION TERMINATED] line removed —
        # cleaner composition, face + text centered together.)

    def _distort_face(self, face):
        """CRT signal artifacts: interlace, tears, scanline dropout, roll."""
        fw, fh = face.get_size()
        dirty = face.copy()

        # Interlace dimming — every other row slightly darker (constant)
        interlace = pygame.Surface((fw, fh), pygame.SRCALPHA)
        for y in range(0, fh, 2):
            interlace.fill((0, 0, 0, int(255 * (1.0 - FACE_INTERLACE_DIM))),
                           (0, y, fw, 1))
        dirty.blit(interlace, (0, 0))

        # Horizontal tear — a chunk of rows shifts sideways
        if random.random() < FACE_TEAR_CHANCE:
            tear_y = random.randint(0, fh - 12)
            tear_h = random.randint(4, 12)
            tear_shift = random.choice([-1, 1]) * random.randint(2, FACE_TEAR_PX)
            band = pygame.Surface((fw, tear_h), pygame.SRCALPHA)
            band.blit(dirty, (0, 0), (0, tear_y, fw, tear_h))
            dirty.fill((0, 0, 0, 0), (0, tear_y, fw, tear_h))
            dirty.blit(band, (tear_shift, tear_y))

        # Scanline dropout — brief blank band
        if random.random() < FACE_DROPOUT_CHANCE:
            drop_y = random.randint(0, fh - FACE_DROPOUT_ROWS)
            drop_h = random.randint(1, FACE_DROPOUT_ROWS)
            dim = pygame.Surface((fw, drop_h), pygame.SRCALPHA)
            dim.fill((0, 0, 0, 200))
            dirty.blit(dim, (0, drop_y))

        # Vertical roll glitch — rare, shifts whole image up/down
        if random.random() < FACE_ROLL_CHANCE:
            roll = random.randint(-FACE_ROLL_PX, FACE_ROLL_PX)
            rolled = pygame.Surface((fw, fh), pygame.SRCALPHA)
            rolled.fill((0, 0, 0, 0))
            rolled.blit(dirty, (0, roll))
            dirty = rolled

        return dirty

    def _draw_face_reveal(self, face, fx, fy, fw, fh, elapsed):
        """Messy CRT power-on using same distortion as post-reveal."""
        # Distort first so the face always looks the same
        dirty = self._distort_face(face)

        if elapsed < 0.3:
            # Phase 1: flickering scanline at center
            if random.random() < 0.7:
                line_y = fy + fh // 2 + random.randint(-2, 2)
                bright_a = random.randint(100, 220)
                bright = pygame.Surface((fw + 20, random.randint(1, 3)), pygame.SRCALPHA)
                bright.fill((*COLOR_DIM, bright_a))
                self.screen.blit(bright, (fx - 10 + random.randint(-3, 3), line_y))
            return

        if elapsed < 0.6:
            # Phase 2: small unstable band forming
            inner_prog = (elapsed - 0.3) / 0.3
            half = int(inner_prog * fh * 0.15)
            center = fh // 2
            top = max(0, center - half)
            bot = min(fh, center + half)
            if bot > top:
                clip = dirty.subsurface((0, top, fw, bot - top))
                for row_y in range(bot - top):
                    jx = random.randint(-4, 4)
                    row = pygame.Surface((fw, 1), pygame.SRCALPHA)
                    row.blit(clip, (0, 0), (0, row_y, fw, 1))
                    if random.random() < 0.15:
                        continue
                    self.screen.blit(row, (fx + jx, fy + top + row_y))
            return

        # Phase 3: band expands with instability
        prog = min(1.0, (elapsed - 0.6) / (FACE_REVEAL_DUR - 0.8))
        prog = prog ** 0.7
        half_reveal = int(prog * fh / 2)
        center = fh // 2

        top = max(0, center - half_reveal)
        bot = min(fh, center + half_reveal)
        reveal_h = bot - top

        if reveal_h > 0:
            clipped = dirty.subsurface((0, top, fw, reveal_h))
            instability = max(0, 1.0 - prog * 1.2)

            for row_y in range(reveal_h):
                jx = int(instability * random.uniform(-3, 3))
                if random.random() < instability * 0.08:
                    continue
                row = pygame.Surface((fw, 1), pygame.SRCALPHA)
                row.blit(clipped, (0, 0), (0, row_y, fw, 1))
                self.screen.blit(row, (fx + jx, fy + top + row_y))

            # Tear artifacts at edges
            if instability > 0.1:
                for edge_y in [fy + top, fy + bot - 1]:
                    if random.random() < 0.4:
                        tear_w = random.randint(fw // 3, fw)
                        tear_x = fx + random.randint(-10, fw - tear_w)
                        tear = pygame.Surface((tear_w, random.randint(1, 3)), pygame.SRCALPHA)
                        tear.fill((*COLOR_DIM, random.randint(60, 140)))
                        self.screen.blit(tear, (tear_x, edge_y + random.randint(-3, 3)))

    def _draw_typewriter(self):
        """Draw revealed text character by character, centered, no ruled lines."""
        revealed = self.intro_flat[:self.intro_char_index]

        if revealed:
            lines = wrap_text(revealed, self.fonts['med'], INTRO_TEXT_WIDTH)
        else:
            lines = []

        # [CONNECTION TERMINATED] line removed — kept the phase machine
        # intact (it still drives the wait → body_select transition) but
        # we no longer render that line.

        lh = self.fonts['med'].get_height() + 4
        text_area_h = INTRO_TEXT_BOT - INTRO_TEXT_TOP
        max_visible_lines = text_area_h // lh

        all_lines = list(lines)

        total_lines = len(all_lines)
        scroll_offset = max(0, total_lines - max_visible_lines)

        clip = pygame.Rect(0, INTRO_TEXT_TOP, SCREEN_WIDTH, text_area_h)
        self.screen.set_clip(clip)

        for i in range(scroll_offset, total_lines):
            line = all_lines[i]
            y = INTRO_TEXT_TOP + (i - scroll_offset) * lh
            if y > INTRO_TEXT_BOT:
                break
            if not line:
                continue

            # Centered text
            draw_text_centered(self.screen, line, y + lh // 2,
                               self.fonts['med'], COLOR_TEXT)

        # Blinking cursor after last line
        if all_lines and int(time.time() * 3) % 2:
            last_line = all_lines[-1] if all_lines else ""
            last_i = min(total_lines - 1, scroll_offset + max_visible_lines - 1)
            cursor_y = INTRO_TEXT_TOP + (last_i - scroll_offset) * lh
            if last_line:
                tw = self.fonts['med'].size(last_line)[0]
                cursor_x = SCREEN_CENTER_X + tw // 2 + 3
            else:
                cursor_x = SCREEN_CENTER_X + 3
            pygame.draw.rect(self.screen, COLOR_TEXT, (cursor_x, cursor_y + 2, 7, lh - 4))

        self.screen.set_clip(None)

    def _draw_chat_bar(self):
        """Fake chat input bar — narrow, centered."""
        bar_y = INTRO_BAR_Y
        bar_w = INTRO_BAR_WIDTH
        bx1 = SCREEN_CENTER_X - bar_w // 2
        bx2 = bx1 + bar_w

        bar_h = 24
        bar_rect = pygame.Rect(bx1, bar_y, bar_w, bar_h)
        pygame.draw.rect(self.screen, _tc((20, 12, 0)), bar_rect)
        pygame.draw.rect(self.screen, COLOR_DIM, bar_rect, 1)

        placeholder = self.fonts['med'].render("SEND MESSAGE...", True, COLOR_FAINT)
        self.screen.blit(placeholder, (bx1 + 10, bar_y + 4))

    # ─────────────────────────────────────────
    # CONDITION LIST
    # ─────────────────────────────────────────
    def _draw_conditions(self):
        conditions = self.db.get(self.selected_region, [])
        meta = REGION_META.get(self.selected_region, {"label": "??"})

        header_y = 50
        x1, x2 = get_line_x_extent(header_y)
        if x1:
            back = self.fonts['label'].render(f"< {meta['label']}", True, COLOR_TEXT)
            self.screen.blit(back, (x1 + 5, header_y - 12))
            pygame.draw.line(self.screen, COLOR_DIM, (x1, header_y + 6), (x2, header_y + 6))

        list_top = 62
        list_bottom = 400
        item_h = 26
        visible = (list_bottom - list_top) // item_h

        if self.highlight < self.scroll_offset:
            self.scroll_offset = self.highlight
        elif self.highlight >= self.scroll_offset + visible:
            self.scroll_offset = self.highlight - visible + 1

        for i in range(self.scroll_offset, min(len(conditions), self.scroll_offset + visible)):
            c = conditions[i]
            y = list_top + (i - self.scroll_offset) * item_h
            is_hl = (i == self.highlight)
            xl, xr = get_line_x_extent(y + item_h // 2)
            if xl is None:
                continue
            pygame.draw.line(self.screen,
                             COLOR_DIM if is_hl else COLOR_FAINT,
                             (xl, y + item_h - 1), (xr, y + item_h - 1))
            if is_hl:
                hl_surf = pygame.Surface((xr - xl, item_h), pygame.SRCALPHA)
                hl_surf.fill((*COLOR_DIM[:3], 50))
                self.screen.blit(hl_surf, (xl, y))
            num = self.fonts['small'].render(f"{i + 1:02d}", True, COLOR_TEXT)
            self.screen.blit(num, (xl + 6, y + 6))
            name_color = COLOR_BRIGHT if is_hl else COLOR_TEXT
            font = self.fonts['label'] if is_hl else self.fonts['med']
            name = truncate_text(c["condition_name"], font, xr - xl - 62)
            ns = font.render(name, True, name_color)
            self.screen.blit(ns, (xl + 34, y + 4))
            evac_c = EVAC_COLORS.get(c.get("evacuation", "go_slow"), COLOR_DIM)
            pygame.draw.circle(self.screen, evac_c, (xr - 12, y + item_h // 2), 4)

        if len(conditions) > visible:
            _, axr = get_line_x_extent(list_top + 10)
            arrow_x = (axr - 8) if axr else SCREEN_WIDTH - 20
            if self.scroll_offset > 0:
                pygame.draw.polygon(self.screen, COLOR_BRIGHT, [
                    (arrow_x - 4, list_top + 8),
                    (arrow_x, list_top + 2),
                    (arrow_x + 4, list_top + 8)])
            if self.scroll_offset + visible < len(conditions):
                by = list_bottom - 5
                pygame.draw.polygon(self.screen, COLOR_BRIGHT, [
                    (arrow_x - 4, by - 6),
                    (arrow_x, by),
                    (arrow_x + 4, by - 6)])

        legend_y = 414
        lx1, lxr = get_line_x_extent(legend_y)
        if lx1:
            lx = lx1 + 10
            for label, color in [("FAST", COLOR_HIGHLIGHT), ("SLOW", COLOR_TEXT), ("FIELD", COLOR_DIM)]:
                pygame.draw.circle(self.screen, color, (lx, legend_y + 5), 3)
                lt = self.fonts['small'].render(label, True, COLOR_TEXT)
                self.screen.blit(lt, (lx + 8, legend_y - 1))
                lx += lt.get_width() + 22
            esc = self.fonts['small'].render("ESC BACK", True, COLOR_TEXT)
            if lxr:
                self.screen.blit(esc, (lxr - esc.get_width() - 5, legend_y - 1))

    # ─────────────────────────────────────────
    # TREATMENT VIEW
    # ─────────────────────────────────────────
    def _get_illustration(self, filename, target_w=240):
        """Load and cache an illustration from the illustrations/ folder.
        Supports .png (raster) and .svg (rendered through resvg-py for
        sharp anti-aliased vector output).

        target_w: rasterized SVG width in pixels. SVGs preserve aspect
        ratio when scaled. Cached per (filename, target_w).
        """
        if not filename:
            return None
        cache_key = (filename, target_w)
        if cache_key in self._illustration_cache:
            return self._illustration_cache[cache_key]

        path = os.path.join(self._illustrations_dir, filename)
        surf = None
        ext = os.path.splitext(filename)[1].lower()

        if ext == '.svg':
            try:
                import resvg_py
                with open(path, 'rb') as f:
                    svg_str = f.read().decode('utf-8')
                # resvg renders to PNG bytes; we feed those to pygame.
                png_bytes = resvg_py.svg_to_bytes(
                    svg_string=svg_str, width=target_w
                )
                if isinstance(png_bytes, list):
                    png_bytes = bytes(png_bytes)
                buf = io.BytesIO(png_bytes)
                surf = _tart(pygame.image.load(buf, 'illus.png').convert_alpha())
            except Exception as e:
                print(f"  WARNING: SVG render failed for {filename}: {e}")
                surf = None
        else:
            try:
                raw = _tart(pygame.image.load(path).convert_alpha())
                # Scale PNGs to the requested width (preserve aspect ratio)
                # so the fullscreen zoom path actually does something. The
                # cache key includes target_w so different sizes are cached
                # independently.
                rw, rh = raw.get_size()
                if target_w and rw and target_w != rw:
                    new_h = max(1, int(rh * target_w / rw))
                    # smoothscale gives nicer results on these line-art
                    # 1-bit-derived PNGs than the integer scale.
                    surf = pygame.transform.smoothscale(raw, (target_w, new_h))
                else:
                    surf = raw
            except Exception:
                surf = None

        self._illustration_cache[cache_key] = surf
        return surf

    def _build_tab_layout(self, cond, tab, content_w, lh):
        """Build the row list for a given tab. Cached per (condition, tab)
        so the layout is stable across frames — fixes diagram blink + makes
        focus indices reliable.

        Returns dict with:
          rows:       list of (ltype, payload) — every visual slot
          focusable:  list of layout indices that the user can focus on
          total_h:    total stacked height in pixels
        """
        cache = self._tab_layout_cache.get(tab)
        if cache is not None:
            return cache

        rows = []

        def _push_illustration(surf, caption, step_label=None):
            # Captions are intentionally not rendered (text has its own
            # home in the TREAT tab); we still pass `caption` through so
            # nothing else upstream needs to change.
            head_h = self.fonts['small'].get_height() + 2 if step_label else 0
            total_img_h = head_h + surf.get_height() + 8
            num_slots = max(1, (total_img_h + lh - 1) // lh)
            rows.append(("illus", (surf, caption, step_label, num_slots)))
            for _ in range(num_slots - 1):
                rows.append(("illus_pad", ""))

        if tab == 0:
            # TREATMENT
            evac = cond.get("evacuation", "go_slow")
            evac_label = EVAC_LABELS.get(evac, "??")
            rows.append(("evac", evac_label))
            rows.append(("space", ""))
            for step in cond.get("treatment_steps", []):
                for wl in wrap_text(step, self.fonts['med'], content_w):
                    rows.append(("step", wl))
                rows.append(("space", ""))
            rows.append(("warn_head", "!! ESCALATION WARNING"))
            esc_text = cond.get("escalation_warning", "")
            if esc_text:
                for wl in wrap_text(esc_text, self.fonts['med'], content_w - 12):
                    rows.append(("warn", wl))
        elif tab == 1:
            # RESOURCES
            rows.append(("section", "STANDARD KIT"))
            for r in cond.get("resources_standard", []):
                for wl in wrap_text(f"> {r}", self.fonts['med'], content_w):
                    rows.append(("res", wl))
            rows.append(("space", ""))
            rows.append(("section", "WILDERNESS IMPROVISED"))
            for r in cond.get("resources_wilderness", []):
                for wl in wrap_text(f"> {r}", self.fonts['med'], content_w):
                    rows.append(("res", wl))
        else:
            # DIAGRAMS
            entries = cond.get("illustrations", []) or []
            if not entries:
                rows.append(("section", "NO DIAGRAMS"))
            else:
                for entry in entries:
                    surf = self._get_illustration(entry.get("file"))
                    if surf is None:
                        continue
                    step_idx = entry.get("step")
                    step_label = (f"STEP {step_idx}"
                                  if isinstance(step_idx, int) else None)
                    _push_illustration(surf, entry.get("caption", ""), step_label)
                    rows.append(("space", ""))

        focusable = [
            i for i, (lt, _) in enumerate(rows)
            if lt not in ("illus_pad", "space")
        ]
        cache = {
            'rows': rows,
            'focusable': focusable,
            'total_h': len(rows) * lh,
        }
        self._tab_layout_cache[tab] = cache
        return cache

    def _draw_treatment(self):
        cond = self.selected_condition
        if not cond:
            return

        # Invalidate layout cache if the condition changed under us.
        cur_id = cond.get("condition_id")
        if cur_id != self._tab_layout_cond_id:
            self._tab_layout_cache = {}
            self._tab_layout_cond_id = cur_id

        name_y = 52
        name_lines = wrap_text(cond["condition_name"].upper(), self.fonts['header'], 330)
        for line in name_lines:
            draw_text_centered(self.screen, line, name_y + self.fonts['header'].get_height() // 2,
                               self.fonts['header'], COLOR_HIGHLIGHT)
            name_y += self.fonts['header'].get_height() + 2

        desc_y = name_y + 4
        cond_id = cond.get("condition_id", "")
        desc_text = self.descriptions.get(cond_id, "")
        if desc_text:
            desc_lines = wrap_text(desc_text, self.fonts['med'], 330)
            for dl in desc_lines:
                draw_text_centered(self.screen, dl, desc_y + self.fonts['med'].get_height() // 2,
                                   self.fonts['med'], COLOR_TEXT)
                desc_y += self.fonts['med'].get_height() + 1
            desc_y += 4

        div_y = desc_y + 2
        dx1, dx2 = get_line_x_extent(div_y)
        if dx1:
            pygame.draw.line(self.screen, COLOR_FAINT, (dx1, div_y), (dx2, div_y))

        # Tab bar. The illuminated tab is always self.tab; when the tab
        # bar itself is focused we additionally brighten its color and
        # thicken its underline.
        tab_bar_focused = (self.focus_zone == "tab")
        tab_y = div_y + 6
        tx1, tx2 = get_line_x_extent(tab_y + 10)
        if tx1 and tx2:
            tab_w = (tx2 - tx1) // 3
            for ti, tl in enumerate(["TREAT", "RES", "DIAG"]):
                tab_x = tx1 + ti * tab_w
                is_active = (ti == self.tab)
                if is_active and tab_bar_focused:
                    tc = COLOR_HIGHLIGHT
                elif is_active:
                    tc = COLOR_BRIGHT
                else:
                    tc = COLOR_TEXT
                tt = self.fonts['med'].render(tl, True, tc)
                self.screen.blit(tt, (tab_x + tab_w // 2 - tt.get_width() // 2, tab_y))
                # Underline: thicker + brighter when the bar is focused.
                if is_active and tab_bar_focused:
                    line_c = COLOR_HIGHLIGHT
                    line_w = 3
                elif is_active:
                    line_c = COLOR_TEXT
                    line_w = 2
                else:
                    line_c = COLOR_FAINT
                    line_w = 1
                pygame.draw.line(self.screen, line_c,
                                 (tab_x, tab_y + 18),
                                 (tab_x + tab_w, tab_y + 18), line_w)

        content_top = tab_y + 24
        content_bot = 408
        content_h = content_bot - content_top
        mid_x1, mid_x2 = get_line_x_extent(SCREEN_CENTER_Y)
        content_w = (mid_x2 - mid_x1 - 20) if mid_x1 and mid_x2 else 320
        lh = self.fonts['med'].get_height() + 4

        # Build (or reuse) cached layout for the current tab.
        layout = self._build_tab_layout(cond, self.tab, content_w, lh)
        content_lines = layout['rows']
        focusable_layout_idx = layout['focusable']
        total_h = layout['total_h']
        max_scroll = max(0, total_h - content_h)

        # Clamp this tab's content focus so it can't index past available rows.
        n_focusable = len(focusable_layout_idx)
        if n_focusable == 0:
            self.content_focus[self.tab] = 0
        else:
            self.content_focus[self.tab] = min(
                self.content_focus.get(self.tab, 0), n_focusable - 1
            )

        # Lazy auto-scroll: tab-bar zone pins viewport to top; content zone
        # only scrolls when the focused row would otherwise be clipped.
        if self.focus_zone == "tab" or n_focusable == 0:
            self.content_scroll = 0
        else:
            cur_idx = self.content_focus[self.tab]
            li = focusable_layout_idx[cur_idx]
            row_top_abs = li * lh
            ltype = content_lines[li][0]
            if ltype == "illus":
                num_slots = content_lines[li][1][3]
                row_h = num_slots * lh
            else:
                row_h = lh
            row_bot_abs = row_top_abs + row_h
            view_top = self.content_scroll
            view_bot = self.content_scroll + content_h
            # If the focused row is taller than the viewport, just align to
            # its top and accept clipping at the bottom. Otherwise the
            # if/elif below would oscillate between "show top" and "show
            # bottom" every frame, producing visible flicker on diagrams
            # that exceed content_h.
            if row_h >= content_h:
                self.content_scroll = row_top_abs
            elif row_top_abs < view_top:
                self.content_scroll = row_top_abs
            elif row_bot_abs > view_bot:
                self.content_scroll = row_bot_abs - content_h
            self.content_scroll = max(0, min(self.content_scroll, max_scroll))

        clip = pygame.Rect(0, content_top, SCREEN_WIDTH, content_h)
        self.screen.set_clip(clip)

        for i, (ltype, line) in enumerate(content_lines):
            ly = content_top + i * lh - self.content_scroll
            if ly < content_top - lh or ly > content_bot:
                continue
            lx1, lx2 = get_line_x_extent(ly + lh // 2)
            if lx1 is None:
                lx1, lx2 = 75, 405

            if ltype == "space":
                continue
            elif ltype == "evac":
                evac = cond.get("evacuation", "go_slow")
                evac_color = EVAC_COLORS.get(evac, COLOR_TEXT)
                badge_surf = self.fonts['med'].render(line, True, evac_color)
                bw = badge_surf.get_width() + 16
                badge_x = lx1 + 4
                badge_rect = pygame.Rect(badge_x, ly, bw, lh - 2)
                pygame.draw.rect(self.screen, (evac_color[0] // 6, evac_color[1] // 6, evac_color[2] // 6), badge_rect)
                pygame.draw.rect(self.screen, evac_color, badge_rect, 1)
                self.screen.blit(badge_surf, (badge_x + 8, ly + 2))
            elif ltype == "step":
                pygame.draw.line(self.screen, COLOR_FAINT,
                                 (lx1, ly + lh - 1), (lx2, ly + lh - 1))
                s = self.fonts['med'].render(line, True, COLOR_TEXT)
                self.screen.blit(s, (lx1 + 8, ly + 1))
            elif ltype == "warn_head":
                pygame.draw.rect(self.screen, COLOR_RED_BG,
                                 (lx1, ly, lx2 - lx1, lh))
                s = self.fonts['med'].render(line, True, COLOR_BRIGHT)
                self.screen.blit(s, (lx1 + 8, ly + 1))
            elif ltype == "warn":
                pygame.draw.rect(self.screen, _tc((18, 10, 0)),
                                 (lx1, ly, lx2 - lx1, lh))
                s = self.fonts['med'].render(line, True, COLOR_TEXT)
                self.screen.blit(s, (lx1 + 12, ly + 1))
            elif ltype == "section":
                s = self.fonts['med'].render(line, True, COLOR_BRIGHT)
                self.screen.blit(s, (lx1 + 8, ly + 1))
                pygame.draw.line(self.screen, COLOR_DIM,
                                 (lx1, ly + lh - 1), (lx2, ly + lh - 1))
            elif ltype == "res":
                pygame.draw.line(self.screen, COLOR_FAINT,
                                 (lx1, ly + lh - 1), (lx2, ly + lh - 1))
                s = self.fonts['med'].render(line, True, COLOR_TEXT)
                self.screen.blit(s, (lx1 + 12, ly + 1))
            elif ltype == "illus":
                # line is a 4-tuple: (surface, caption, step_label, num_slots)
                surf, caption, step_label, n_slots = line
                cx = (lx1 + lx2) // 2
                cur_y = ly
                # Determine if this layout row is the focused diagram so we
                # can draw an amber border around it. Only highlight when
                # focus_zone is "content" (tab-bar focus shouldn't put a
                # box on a diagram).
                is_focused = False
                if (self.focus_zone == "content"
                        and 0 <= self.content_focus.get(self.tab, 0) < len(focusable_layout_idx)):
                    foc_li = focusable_layout_idx[self.content_focus[self.tab]]
                    is_focused = (foc_li == i)

                # Optional step label heading
                if step_label:
                    head_surf = self.fonts['small'].render(
                        step_label, True, COLOR_BRIGHT)
                    self.screen.blit(
                        head_surf, (cx - head_surf.get_width() // 2, cur_y)
                    )
                    cur_y += self.fonts['small'].get_height() + 2
                # Image, centered
                img_x = cx - surf.get_width() // 2
                self.screen.blit(surf, (img_x, cur_y))
                cur_y += surf.get_height() + 2
                # (caption intentionally not rendered)
                # Focus border around the entire diagram cell.
                # Drawn last so it sits on top.
                if is_focused:
                    border_x1 = lx1 + 4
                    border_x2 = lx2 - 4
                    border_y1 = ly - 1
                    border_y2 = ly + n_slots * lh - 2
                    pygame.draw.rect(
                        self.screen, COLOR_HIGHLIGHT,
                        (border_x1, border_y1,
                         border_x2 - border_x1, border_y2 - border_y1),
                        2,
                    )
                else:
                    # Thin separator below (only when not focused)
                    if lx1 and lx2:
                        pygame.draw.line(self.screen, COLOR_FAINT,
                                         (lx1 + 20, cur_y + 4),
                                         (lx2 - 20, cur_y + 4))
            elif ltype == "illus_pad":
                # Vertical spacer reserved for the preceding illustration
                pass

        self.screen.set_clip(None)

        if total_h > content_h:
            _, sr = get_line_x_extent(SCREEN_CENTER_Y)
            if sr:
                ax = sr - 8
                if self.content_scroll > 0:
                    pygame.draw.polygon(self.screen, COLOR_BRIGHT, [
                        (ax - 4, content_top + 8),
                        (ax, content_top + 2),
                        (ax + 4, content_top + 8)])
                if self.content_scroll < max_scroll:
                    by = content_bot - 5
                    pygame.draw.polygon(self.screen, COLOR_BRIGHT, [
                        (ax - 4, by - 6),
                        (ax, by),
                        (ax + 4, by - 6)])


    def _draw_diagram_full(self):
        """Render the focused diagram filling the round 480x480 display.
        Rotary zooms (clamped 0.5..4.0). Select/back returns to DIAG list."""
        cond = self.selected_condition
        if not cond:
            self.state = "treatment"
            return

        entries = cond.get("illustrations", []) or []
        if not entries or self.diagram_full_idx >= len(entries):
            self.state = "treatment"
            return

        entry = entries[self.diagram_full_idx]

        # Round display fits a 480-wide image edge to edge. We re-render
        # the source at the current zoom width to keep edges sharp at
        # higher zoom levels (resvg/raster picks up the higher target).
        base_w = SCREEN_WIDTH
        target_w = max(160, int(base_w * self.diagram_zoom))
        surf = self._get_illustration(entry.get("file"), target_w=target_w)
        if surf is None:
            self.state = "treatment"
            return

        # Center on the screen
        sw, sh = surf.get_size()
        x = (SCREEN_WIDTH - sw) // 2
        y = (SCREEN_HEIGHT - sh) // 2
        self.screen.blit(surf, (x, y))

        # Zoom indicator only — captions intentionally not rendered.
        zoom_pct = int(self.diagram_zoom * 100)
        zt = self.fonts['small'].render(f"{zoom_pct}%", True, COLOR_FAINT)
        self.screen.blit(zt, (SCREEN_WIDTH - zt.get_width() - 12, 10))


# ─────────────────────────────────────────────
if __name__ == "__main__":
    app = NurseGladysApp()
    app.run()
