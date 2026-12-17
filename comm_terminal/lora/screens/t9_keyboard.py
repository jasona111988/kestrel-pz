"""
T9 Circular Keyboard Overlay for LoRa Terminal
Full-screen overlay with 14-sector ring, pen plotter animation,
multi-tap input via rotary encoder, predictive text, and
notebook-style text area filling the inner ring.

Sectors (clockwise from 12 o'clock):
  0: .!?:;1  1: ABC2    2: DEF3    3: GHI4
  4: JKL5    5: MNO6    6: PQRS7   7: TUV8
  8: WXYZ9   9: SPC0   10: CNCL   11: SEND
 12: DEL    13: Up/Lo
Numbers 1-0 continuous (sectors 0-9). Actions grouped (sectors 10-13).

Controls:
  Rotary LEFT/RIGHT = rotate between sectors
  Short press ENTER  = cycle letters within sector (multi-tap)
  Long press ENTER   = enter prediction browse mode (or caps lock on Up/Lo)
  ESC                = delete pending -> delete composed -> exit
  Auto-commit after configurable timeout or when rotating away

Caps behavior:
  Default lowercase. Short press Up/Lo = shift (one letter uppercase).
  Long press Up/Lo = caps lock. Short press while locked = disengage.

v6: Configurable T9_AUTO_COMMIT_TIME via CFG. Three-state caps (OFF/SHIFT/LOCK).
    Default lowercase. Ring labels show actual case.
v8: Sectors reordered — numbers 1-0 continuous, actions (CNCL/SEND/DEL/Up-Lo) grouped.
    Removed duplicate DEL sector, added SPC/0 sector.
"""

import math
import time
import random
import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

from ..constants import (
    MODE_MAIN, MODE_T9,
    SEND_IDLE,
    CAPS_OFF, CAPS_SHIFT, CAPS_LOCK,
    T9_SPEED_DEFAULT,
)

# ============================================================================
# T9 GEOMETRY
# ============================================================================
T9_NUM_SECTORS = 14
T9_SECTOR_SPAN = 360.0 / T9_NUM_SECTORS   # ~25.71 deg
T9_OUTER_RADIUS = 215
T9_INNER_RADIUS = 148
T9_MID_RADIUS = (T9_OUTER_RADIUS + T9_INNER_RADIUS) // 2
T9_SS = 3

# Sector 0 starts at 12 o'clock, clockwise
T9_START_ANGLE = 90.0 + T9_SECTOR_SPAN / 2

# Plotter animation
T9_PLOTTER_DURATION = 0.6
T9_FLASH_DURATION = 1.0
T9_PEN_SPEED = 18.0
T9_TRAIL_LENGTH = 0.3
T9_PEN_DOT_RADIUS = 1.9
T9_PEN_DOT_COLOR = (180, 140, 50)
T9_PEN_DOT_CENTER = (200, 160, 80)

# Ghost/phosphor
T9_GHOST_ALPHA_ACTIVE = 130
T9_GHOST_ALPHA_IDLE = 55
T9_GHOST_ALPHA_JITTER = 60
T9_JITTER_CHANCE = 0.01
T9_INSTABILITY_START = 0.18
T9_INSTABILITY_STATIC = 25

# Input timing (defaults — overridden by CFG at enter())
T9_AUTO_COMMIT_TIME = T9_SPEED_DEFAULT
T9_LONG_PRESS_TIME = 0.5

# Text area
T9_TEXT_LINE_HEIGHT = 18
T9_TEXT_EDGE_PAD = 12

# ============================================================================
# SECTOR DEFINITIONS
# ============================================================================
try:  # retro emoji glyphs in the typed text (Jase, 2026-12-17)
    from atlas_mini.common import glyphs as _glyphs
    _gsize, _grender = _glyphs.size, _glyphs.render
except Exception:
    _glyphs = None

    def _gsize(font, text):
        return font.size(text)

    def _grender(font, text, aa, color):
        return font.render(text, aa, color)


def _count(text):
    """Characters typed, an emoji counted once."""
    if _glyphs and _glyphs.has_emoji(text):
        return sum(1 if isinstance(t, tuple) else len(t) for t in _glyphs.tokens(text))
    return len(text)


SECTORS = [
    {"label": ".!?@",  "sublabel": "1",
     # 1 first, then . , ! ? @ ( ) (Jase 2026-12-17); the rest are in GLYPH > SYMBOL
     "chars": list("1.,!?@() "),                                    "type": "symbols"},   # 0  ~12 o'clock
    {"label": "ABC",    "sublabel": "2", "chars": list("ABC2 "),   "type": "letters"},   # 1
    {"label": "DEF",    "sublabel": "3", "chars": list("DEF3 "),   "type": "letters"},   # 2
    {"label": "GHI",    "sublabel": "4", "chars": list("GHI4 "),   "type": "letters"},   # 3
    {"label": "JKL",    "sublabel": "5", "chars": list("JKL5 "),   "type": "letters"},   # 4
    {"label": "MNO",    "sublabel": "6", "chars": list("MNO6 "),   "type": "letters"},   # 5
    {"label": "PQRS",   "sublabel": "7", "chars": list("PQRS7 "), "type": "letters"},    # 6  ~6 o'clock
    {"label": "TUV",    "sublabel": "8", "chars": list("TUV8 "),   "type": "letters"},   # 7
    {"label": "WXYZ",   "sublabel": "9", "chars": list("WXYZ9 "), "type": "letters"},    # 8
    {"label": "SPC",    "sublabel": "0", "chars": list(" 0"),      "type": "letters"},   # 9
    {"label": "CNCL",   "sublabel": "",  "chars": [],               "type": "cancel"},    # 10 ~9 o'clock
    {"label": "SEND",   "sublabel": "",  "chars": [],               "type": "send"},      # 11
    {"label": "DEL",    "sublabel": "",  "chars": [],               "type": "delete"},    # 12
    {"label": "Up/Lo",  "sublabel": "",  "chars": [],               "type": "capslock"},  # 13
]

# ============================================================================
# WORD DICTIONARY
# ============================================================================
WORD_DICT = sorted(set("""
a about above after again against all am an and any are as at be because been
before being below between both but by can could did do does doing down during
each few for from further get got had has have having he her here hers herself
him himself his how i if in into is it its itself just know let like make me
might more most my myself no nor not now of off on once only or other our ours
ourselves out over own same she should so some still such than that the their
theirs them themselves then there these they this those through to too under
until up us very was we were what when where which while who whom why will with
would you your yours yourself yourselves
able also always another ask back bad best better big call came come could
day did different does each end even every feel find first give go going good
great had hand has help here high home house keep kind know large last left
life like line little long look made make man many may mean might most much
must name need never new next night no not now number off old one only open
order other our out over own part people place play point put quite read right
run said same say second see set she show side since small so some something
sometimes start state still stop such take tell than that the them then there
thing think this those thought three through time to too try turn two under
up us use very want water way well went were what when where which while who
will with word work world would write year you young your
hello message radio over copy roger wilco base station frequency channel
transmit receive signal clear confirm negative affirmative repeat standby
emergency mayday location position heading north south east west alpha bravo
charlie delta echo foxtrot golf hotel india juliet kilo lima mike november
oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu
mesh network node packet data link status battery power antenna range beacon
atlas terminal morse code lora test testing check checking ready waiting send
sent received okay done stop start begin finish complete abort cancel retry
yes yeah sure thanks thank please sorry hey hi goodbye bye morning afternoon
evening today tomorrow yesterday weather rain sun wind cold warm hot cool nice
monday tuesday wednesday thursday friday saturday sunday
""".lower().split()))


# ============================================================================
# T9 KEYBOARD CLASS
# ============================================================================
class T9Keyboard:
    """T9 circular keyboard overlay for message composition."""

    SECTOR_LIST = None      # subclasses may give their own sector list

    def __init__(self, terminal):
        self.t = terminal
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        self.cx = self.width // 2
        self.cy = self.height // 2
        self.SS = T9_SS

        # Ring layout per instance (the Teletype draft ring adds a sector;
        # the mesh ring uses the module SECTORS unchanged)
        self.sectors = list(self.SECTOR_LIST if self.SECTOR_LIST is not None else SECTORS)
        self.num_sectors = len(self.sectors)
        self.sector_span = 360.0 / self.num_sectors
        self.start_angle = 90.0 + self.sector_span / 2

        # --- Screen-space fonts (demo sizes, upright labels) ---
        self.font_sector_label  = pygame.font.Font(None, 22)
        self.font_sector_num    = pygame.font.Font(None, 26)
        self.font_sector_action = pygame.font.Font(None, 22)
        self.font_sector_letter = pygame.font.Font(None, 36)
        self.font_sector_sym    = pygame.font.Font(None, 20)
        self.font_caps_ind      = pygame.font.Font(None, 15)
        self.font_hint          = pygame.font.Font(None, 15)
        self.font_charcount     = pygame.font.Font(None, 14)
        self.font_text          = pygame.font.Font(None, 20)
        self.font_predict       = pygame.font.Font(None, 20)
        self.font_dest          = pygame.font.Font(None, 16)
        self.font_cycling       = pygame.font.Font(None, 22)

        # --- Supersampled surfaces (ring lines only) ---
        self.surface = pygame.Surface(
            (self.width * T9_SS, self.height * T9_SS), pygame.SRCALPHA
        )
        self.line_surface = pygame.Surface(
            (self.width * T9_SS, self.height * T9_SS), pygame.SRCALPHA
        )
        self.phosphor_surface = None

        # Plotter animation
        self.plotter_active = True
        self.plotter_progress = 0.0
        self.plotter_start_time = 0
        self.last_drawn_progress = 0.0
        self.flash_lines = []
        self.maintenance_pen_progress = 0.0
        self.pulse_time = 0

        # Pen path
        self.pen_path = []
        self.path_lengths = []
        self.total_path_length = 0

        # Sector geometry
        self.sector_angles = []
        self.sector_centers = []
        self._build_sector_geometry()
        self._build_pen_path()

        # Input state
        self.current_sector = 0
        self.composed_text = ""
        self.pending_char = ""
        self.pending_index = -1
        self.pending_sector = -1
        self.pending_time = 0
        self.caps_state = CAPS_OFF

        # Configurable commit speed (read from terminal at enter())
        self.auto_commit_time = T9_AUTO_COMMIT_TIME

        # Prediction
        self.predictive_enabled = True
        self.predict_mode = False
        self.predictions = []
        self.predict_index = 0
        self.predict_prefix = ""

        # Long-press
        self._enter_down_time = 0
        self._enter_is_down = False
        self._long_press_fired = False

    # ========================================================================
    # GEOMETRY
    # ========================================================================
    def _build_sector_geometry(self):
        """Precompute angle ranges and centers for all 14 sectors."""
        self.sector_angles = []
        self.sector_centers = []
        for i in range(self.num_sectors):
            start = self.start_angle - i * self.sector_span
            end = start - self.sector_span
            self.sector_angles.append((start, end))
            self.sector_centers.append((start + end) / 2.0)

    def _get_arc_point(self, angle_deg, radius, scale=1):
        """Get x,y for a point at angle/radius.
        Matches CurvedMenu pattern: scale affects center only, NOT radius.
        Caller must pre-scale radius for SS surface."""
        rad = math.radians(angle_deg)
        cx = self.cx * scale
        cy = self.cy * scale
        x = cx + math.cos(rad) * radius
        y = cy - math.sin(rad) * radius
        return (x, y)

    def _screen_pt(self, angle_deg, radius):
        """Get screen-space x,y (no scaling)."""
        rad = math.radians(angle_deg)
        return (self.cx + int(math.cos(rad) * radius),
                self.cy - int(math.sin(rad) * radius))

    def _get_text_line_x_extent(self, y):
        """Get x_start, x_end for a horizontal line at y inside inner ring."""
        dy = abs(y - self.cy)
        r = T9_INNER_RADIUS - T9_TEXT_EDGE_PAD
        if dy >= r:
            return None, None
        dx = math.sqrt(r * r - dy * dy)
        return int(self.cx - dx), int(self.cx + dx)

    # ========================================================================
    # PEN PATH — radii pre-scaled for SS surface
    # ========================================================================
    def _build_pen_path(self):
        self.pen_path = []
        outer_r = T9_OUTER_RADIUS * T9_SS
        inner_r = T9_INNER_RADIUS * T9_SS

        for i in range(self.num_sectors):
            start_ang, end_ang = self.sector_angles[i]
            self.pen_path.append(('arc', outer_r, start_ang, end_ang))
            self.pen_path.append(('line', end_ang, outer_r, inner_r))
            self.pen_path.append(('arc', inner_r, end_ang, start_ang))
            self.pen_path.append(('line', start_ang, inner_r, outer_r))

        self.path_lengths = []
        total = 0
        for seg in self.pen_path:
            if seg[0] == 'arc':
                _, radius, s, e = seg
                seg_len = abs(e - s) * math.pi / 180.0 * radius
            else:
                _, angle, r1, r2 = seg
                seg_len = abs(r2 - r1)
            self.path_lengths.append(seg_len)
            total += seg_len
        self.total_path_length = total

    def _get_points_for_segment(self, seg, seg_progress):
        if seg[0] == 'arc':
            _, radius, start, end = seg
            actual_end = start + (end - start) * seg_progress
            steps = max(2, int(abs(actual_end - start) / 2))
            points = []
            for i in range(steps + 1):
                angle = start + (actual_end - start) * i / steps
                points.append(self._get_arc_point(angle, radius, self.SS))
            return points
        else:
            _, angle, r1, r2 = seg
            actual_r2 = r1 + (r2 - r1) * seg_progress
            return [
                self._get_arc_point(angle, r1, self.SS),
                self._get_arc_point(angle, actual_r2, self.SS),
            ]

    def _get_pen_position(self, progress):
        target_dist = progress * self.total_path_length
        current_dist = 0
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_end = current_dist + seg_len
            if target_dist <= seg_end:
                sp = (target_dist - current_dist) / seg_len if seg_len > 0 else 0
                if seg[0] == 'arc':
                    _, radius, start, end = seg
                    angle = start + (end - start) * sp
                    return self._get_arc_point(angle, radius, self.SS)
                else:
                    _, angle, r1, r2 = seg
                    r = r1 + (r2 - r1) * sp
                    return self._get_arc_point(angle, r, self.SS)
            current_dist = seg_end
        last = self.pen_path[-1]
        if last[0] == 'arc':
            return self._get_arc_point(last[3], last[1], self.SS)
        else:
            return self._get_arc_point(last[1], last[3], self.SS)

    def _draw_pen_path_incremental(self, progress):
        last_progress = self.last_drawn_progress
        if progress <= last_progress:
            return
        target_dist = progress * self.total_path_length
        last_dist = last_progress * self.total_path_length
        current_dist = 0
        now = time.time()

        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_start_dist = current_dist
            seg_end_dist = current_dist + seg_len
            if target_dist > seg_start_dist and last_dist < seg_end_dist:
                draw_end = min(1, (target_dist - seg_start_dist) / seg_len)
                points = self._get_points_for_segment(seg, draw_end)
                if len(points) >= 2:
                    pygame.draw.lines(
                        self.line_surface, config.COLOR_FAINT,
                        False, points, self.SS * 2
                    )
                    self.flash_lines.append(
                        (points, config.COLOR_FAINT, self.SS * 2, now))
            current_dist = seg_end_dist
        self.last_drawn_progress = progress

    def _draw_flash_effects(self, surface):
        now = time.time()
        active = []
        for points, base_color, width, timestamp in self.flash_lines:
            age = now - timestamp
            if age < T9_FLASH_DURATION:
                intensity = 0.2 * (1.0 - age / T9_FLASH_DURATION)
                color = tuple(min(255, int(c * (1.0 + intensity))) for c in base_color)
                if len(points) >= 2:
                    pygame.draw.lines(surface, color, False, points, width)
                active.append((points, base_color, width, timestamp))
        self.flash_lines = active

    def _draw_maintenance_pen(self, surface):
        pen_dist = self.maintenance_pen_progress * self.total_path_length
        trail_length = self.total_path_length * T9_TRAIL_LENGTH
        current_dist = 0
        for i, seg in enumerate(self.pen_path):
            seg_len = self.path_lengths[i]
            seg_mid = current_dist + seg_len / 2
            dist_behind = pen_dist - seg_mid
            if dist_behind < 0:
                dist_behind += self.total_path_length
            boost = 0.25 * (1.0 - dist_behind / trail_length) if dist_behind < trail_length else 0.0
            base = config.COLOR_FAINT
            color = tuple(min(255, int(c * (1.0 + boost))) for c in base)
            points = self._get_points_for_segment(seg, 1.0)
            if len(points) >= 2:
                pygame.draw.lines(surface, color, False, points, self.SS * 2)
            current_dist += seg_len

    # ========================================================================
    # SS SURFACE: sector fill
    # ========================================================================
    def _draw_sector_fill_ss(self, surface, sector_idx, color):
        start_ang, end_ang = self.sector_angles[sector_idx]
        outer_r = T9_OUTER_RADIUS * T9_SS
        inner_r = T9_INNER_RADIUS * T9_SS
        pts_out, pts_in = [], []
        steps = 12
        for i in range(steps + 1):
            angle = start_ang + (end_ang - start_ang) * i / steps
            pts_out.append(self._get_arc_point(angle, outer_r, self.SS))
            pts_in.append(self._get_arc_point(angle, inner_r, self.SS))
        polygon = pts_out + pts_in[::-1]
        if len(polygon) >= 3:
            pygame.draw.polygon(surface, color, polygon)

    # ========================================================================
    # CAPS HELPERS
    # ========================================================================
    def _is_uppercase(self):
        """Return True if current caps state means uppercase."""
        return self.caps_state != CAPS_OFF

    def _apply_case(self, char):
        """Apply current case to a character."""
        if char == ' ':
            return char
        return char.upper() if self._is_uppercase() else char.lower()

    def _get_label_case(self, label):
        """Return label in current case for ring display."""
        return label.upper() if self._is_uppercase() else label.lower()

    # ========================================================================
    # SCREEN-SPACE: sector labels (upright, demo style)
    # ========================================================================
    def _draw_sector_labels_screen(self, screen):
        """Draw upright sector labels on screen with glitch-in after ring draws."""
        # Labels only appear after ring is mostly drawn (like curved menu text)
        p = self.plotter_progress
        if p < 0.65:
            return

        # Text alpha ramps 0->1 over p=0.65..0.95
        text_alpha = min(1.0, (p - 0.65) / 0.30)

        # During fade-in, glitch effect: random per-sector visibility + jitter
        glitching = text_alpha < 1.0

        angle_step = 2 * math.pi / self.num_sectors
        start_offset = -math.pi / 2 - angle_step / 2

        for i in range(self.num_sectors):
            a1 = start_offset + i * angle_step
            a2 = a1 + angle_step
            mid_angle = (a1 + a2) / 2
            is_sel = (i == self.current_sector and not self.predict_mode)
            sector = self.sectors[i]
            s_type = sector["type"]

            tx = self.cx + int(T9_MID_RADIUS * math.cos(mid_angle))
            ty = self.cy + int(T9_MID_RADIUS * math.sin(mid_angle))

            # Glitch: random skip, offset, and flicker during fade-in
            if glitching:
                # Each sector has its own random threshold based on index
                seed = (int(self.pulse_time * 12) + i * 7) % 17
                if seed > text_alpha * 17:
                    continue  # Skip this sector this frame
                # Random jitter offset
                jx = random.randint(-2, 2)
                jy = random.randint(-2, 2)
                tx += jx
                ty += jy

            # Color with alpha
            if is_sel:
                pulse = 0.8 + 0.2 * math.sin(self.pulse_time * 6)
                base = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
            elif self.predict_mode:
                base = tuple(c // 3 for c in config.COLOR_DIM)
            else:
                base = config.COLOR_DIM

            text_color = tuple(int(c * text_alpha) for c in base)

            if s_type in ("delete", "send", "cancel", "capslock"):
                self._draw_action_label(screen, i, tx, ty, text_color, is_sel)
            elif is_sel and self.pending_char and self.pending_sector == i:
                display = self.pending_char if self.pending_char != " " else "SPC"
                if self.pending_char != " ":
                    display = self._apply_case(display)
                ch = self.font_sector_letter.render(display, True, config.COLOR_HIGHLIGHT)
                screen.blit(ch, ch.get_rect(center=(tx, ty - 4)))
                hint_label = self._get_label_case(sector["label"])
                lbl = self.font_hint.render(hint_label, True, config.COLOR_DIM)
                screen.blit(lbl, lbl.get_rect(center=(tx, ty + 16)))
            else:
                self._draw_letter_label(screen, i, tx, ty, text_color)

    def _draw_letter_label(self, screen, idx, tx, ty, text_color):
        sector = self.sectors[idx]
        if sector["type"] == "symbols":
            s1 = self.font_sector_sym.render(".,!?@", True, text_color)
            s2 = self.font_sector_sym.render("()", True, text_color)
            screen.blit(s1, s1.get_rect(center=(tx, ty - 8)))
            screen.blit(s2, s2.get_rect(center=(tx, ty + 6)))
            n = self.font_sector_num.render("1", True, config.COLOR_TEXT)
            screen.blit(n, n.get_rect(center=(tx, ty + 19)))
            return

        # Show label in current case
        label = self._get_label_case(sector["label"])
        lbl = self.font_sector_label.render(label, True, text_color)
        screen.blit(lbl, lbl.get_rect(center=(tx, ty - 6)))
        if sector["sublabel"]:
            n = self.font_sector_num.render(sector["sublabel"], True, config.COLOR_TEXT)
            screen.blit(n, n.get_rect(center=(tx, ty + 14)))

    def _draw_action_label(self, screen, idx, tx, ty, text_color, is_sel):
        sector = self.sectors[idx]
        s_type = sector["type"]
        action_color = text_color

        if is_sel:
            blink = int(self.pulse_time * 4) % 2 == 0
            if s_type == "send":
                action_color = config.COLOR_HIGHLIGHT if blink else config.COLOR_DIM
            elif s_type == "cancel":
                action_color = config.COLOR_HIGHLIGHT if blink else config.COLOR_DIM
            elif s_type == "delete":
                action_color = config.COLOR_ALERT if blink else config.COLOR_HIGHLIGHT

        if s_type == "capslock":
            # Show caps state indicator
            if self.caps_state == CAPS_LOCK:
                label = "LOCK"
                ind_color = config.COLOR_HIGHLIGHT if is_sel else config.COLOR_ALERT
            elif self.caps_state == CAPS_SHIFT:
                label = "Shift"
                ind_color = config.COLOR_HIGHLIGHT if is_sel else config.COLOR_BRIGHT
            else:
                label = "Up/Lo"
                ind_color = text_color
            lbl = self.font_sector_action.render(label, True, ind_color)
            screen.blit(lbl, lbl.get_rect(center=(tx, ty)))
        else:
            lbl = self.font_sector_action.render(sector["label"], True, action_color)
            screen.blit(lbl, lbl.get_rect(center=(tx, ty)))

    # ========================================================================
    # SCREEN-SPACE: sector selection fill overlay
    # ========================================================================
    def _draw_sector_sel_screen(self, screen):
        """Draw selected sector fill and divider lines on screen."""
        angle_step = 2 * math.pi / self.num_sectors
        start_offset = -math.pi / 2 - angle_step / 2

        ring_c = config.COLOR_FAINT if not self.predict_mode else (
            tuple(c // 3 for c in config.COLOR_FAINT))

        for i in range(self.num_sectors):
            a1 = start_offset + i * angle_step
            a2 = a1 + angle_step
            is_sel = (i == self.current_sector and not self.predict_mode)

            if is_sel:
                pulse = 0.8 + 0.2 * math.sin(self.pulse_time * 6)
                arc_c = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
                self._fill_sector_screen(screen, a1, a2, arc_c)

            # Dividers
            lc = ring_c
            for angle in (a1, a2):
                x1 = self.cx + int(T9_INNER_RADIUS * math.cos(angle))
                y1 = self.cy + int(T9_INNER_RADIUS * math.sin(angle))
                x2 = self.cx + int(T9_OUTER_RADIUS * math.cos(angle))
                y2 = self.cy + int(T9_OUTER_RADIUS * math.sin(angle))
                pygame.draw.line(screen, lc, (x1, y1), (x2, y2), 1)

        pygame.draw.circle(screen, ring_c, (self.cx, self.cy), T9_OUTER_RADIUS, 1)
        pygame.draw.circle(screen, ring_c, (self.cx, self.cy), T9_INNER_RADIUS, 1)

    def _fill_sector_screen(self, screen, a1, a2, color):
        steps = 20
        pts_out, pts_in = [], []
        for s in range(steps + 1):
            t_val = a1 + (a2 - a1) * s / steps
            pts_out.append((self.cx + int(T9_OUTER_RADIUS * math.cos(t_val)),
                            self.cy + int(T9_OUTER_RADIUS * math.sin(t_val))))
            pts_in.append((self.cx + int(T9_INNER_RADIUS * math.cos(t_val)),
                           self.cy + int(T9_INNER_RADIUS * math.sin(t_val))))
        pts_in.reverse()
        poly = pts_out + pts_in
        wedge = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        pygame.draw.polygon(wedge, (*color[:3], 35), poly)
        screen.blit(wedge, (0, 0))
        pygame.draw.polygon(screen, color, poly, 2)

    # ========================================================================
    # CENTER TEXT + CYCLING POPUP
    # ========================================================================
    def _draw_center_text(self, screen):
        top_y = self.cy - T9_INNER_RADIUS + T9_TEXT_EDGE_PAD + 10
        bottom_y = self.cy + T9_INNER_RADIUS - T9_TEXT_EDGE_PAD - 10
        num_lines = int((bottom_y - top_y) / T9_TEXT_LINE_HEIGHT)

        # Notebook lines
        pulse = 0.7 + 0.3 * math.sin(self.pulse_time * 1.2)
        line_color = tuple(int(c * 0.35 * pulse) for c in config.COLOR_FAINT)
        for i in range(num_lines):
            ly = int(top_y + (i + 1) * T9_TEXT_LINE_HEIGHT)
            x_start, x_end = self._get_text_line_x_extent(ly)
            if x_start is not None:
                pygame.draw.line(screen, line_color, (x_start, ly), (x_end, ly), 1)

        # Build display text
        display = self.composed_text
        if self.pending_char:
            ch = self._apply_case(self.pending_char)
            display += ch

        if not display:
            self._draw_cycling_popup(screen)
            return

        wrapped = self._wrap_text_circular(display, top_y, num_lines)
        total = len(wrapped)
        scroll = max(0, total - num_lines)

        for i in range(min(num_lines, total)):
            line_idx = scroll + i
            if line_idx >= total:
                break
            text_line = wrapped[line_idx]
            ly = int(top_y + i * T9_TEXT_LINE_HEIGHT + 2)
            x_start, _ = self._get_text_line_x_extent(ly + T9_TEXT_LINE_HEIGHT // 2)
            if x_start is None:
                continue
            surf = _grender(self.font_text, text_line, True, config.COLOR_TEXT)
            screen.blit(surf, (x_start + 4, ly))

        # Cursor blink
        if int(self.pulse_time * 2.5) % 2 == 0 and total > 0:
            last_idx = min(num_lines - 1, total - scroll - 1)
            last_line = wrapped[-1]
            cly = int(top_y + last_idx * T9_TEXT_LINE_HEIGHT + 2)
            cx_s, _ = self._get_text_line_x_extent(cly + T9_TEXT_LINE_HEIGHT // 2)
            if cx_s is not None:
                cx_pos = cx_s + 4 + _gsize(self.font_text, last_line)[0] + 2
                pygame.draw.line(screen, config.COLOR_BRIGHT,
                                 (cx_pos, cly + 1), (cx_pos, cly + T9_TEXT_LINE_HEIGHT - 3), 2)

        # Char count
        cs = self.font_charcount.render(str(_count(self.composed_text)), True, config.COLOR_FAINT)
        screen.blit(cs, cs.get_rect(center=(self.cx, bottom_y + 8)))

        self._draw_cycling_popup(screen)

    def _draw_cycling_popup(self, screen):
        """Draw combined cycling + predictions popup at bottom of inner circle."""
        has_cycling = self.pending_char and self.pending_sector >= 0
        has_predictions = self.predictions and self.predictive_enabled and not self.predict_mode

        if not has_cycling and not has_predictions:
            return

        # Build cycling text
        cycling_surf = None
        if has_cycling:
            sector = self.sectors[self.pending_sector]
            chars = sector["chars"]
            if chars and self.pending_index >= 0:
                parts = []
                for ci, c in enumerate(chars):
                    c_disp = "SPC" if c == " " else self._apply_case(c)
                    if ci == self.pending_index:
                        parts.append(f"[{c_disp}]")
                    else:
                        parts.append(f" {c_disp} ")
                cycling_surf = self.font_cycling.render("".join(parts), True, config.COLOR_BRIGHT)

        # Build prediction text
        predict_surf = None
        if has_predictions:
            pred_words = []
            for word in self.predictions[:4]:
                if self._is_uppercase():
                    word = word.upper()
                pred_words.append(word)
            predict_surf = self.font_hint.render("  ".join(pred_words), True, config.COLOR_DIM)

        # Calculate box size
        pad_x, pad_y = 14, 8
        content_h = 0
        max_w = 0

        if predict_surf:
            content_h += predict_surf.get_height() + 4
            max_w = max(max_w, predict_surf.get_width())
        if cycling_surf:
            content_h += cycling_surf.get_height()
            max_w = max(max_w, cycling_surf.get_width())
        if predict_surf and cycling_surf:
            content_h += 4  # gap between them

        box_w = max_w + pad_x * 2
        box_h = content_h + pad_y * 2

        # Position at bottom of inner circle
        popup_cy = self.cy + T9_INNER_RADIUS - 55
        box_x = self.cx - box_w // 2
        box_y = popup_cy - box_h // 2

        # Draw box
        pygame.draw.rect(screen, (0, 0, 0), (box_x, box_y, box_w, box_h))
        pygame.draw.rect(screen, config.COLOR_FAINT, (box_x, box_y, box_w, box_h), 1)

        # Draw content top-down: predictions first, then cycling
        y_cursor = box_y + pad_y

        if predict_surf:
            screen.blit(predict_surf, predict_surf.get_rect(center=(self.cx, y_cursor + predict_surf.get_height() // 2)))
            y_cursor += predict_surf.get_height() + 4

        if cycling_surf:
            if predict_surf:
                y_cursor += 4
            screen.blit(cycling_surf, cycling_surf.get_rect(center=(self.cx, y_cursor + cycling_surf.get_height() // 2)))

    def _wrap_text_circular(self, text, top_y, max_lines):
        lines = []
        remaining = text
        line_idx = 0
        while remaining and line_idx < max_lines * 3:
            ly = top_y + line_idx * T9_TEXT_LINE_HEIGHT + T9_TEXT_LINE_HEIGHT // 2
            x_start, x_end = self._get_text_line_x_extent(ly)
            if x_start is None:
                line_idx += 1
                continue
            max_width = (x_end - x_start) - 8
            if max_width <= 0:
                line_idx += 1
                continue
            fit_len = 0
            for j in range(1, len(remaining) + 1):
                w = _gsize(self.font_text, remaining[:j])[0]
                if w > max_width:
                    break
                fit_len = j
            if _glyphs and 0 < fit_len < len(remaining):
                fit_len = _glyphs.safe_cut(remaining, fit_len) or fit_len   # never split an emoji
            if fit_len == 0:
                fit_len = 1
            if fit_len < len(remaining):
                space_idx = remaining[:fit_len].rfind(' ')
                if space_idx > 0:
                    fit_len = space_idx + 1
            lines.append(remaining[:fit_len])
            remaining = remaining[fit_len:]
            line_idx += 1
        if remaining and lines:
            lines[-1] += remaining
        return lines

    # ========================================================================
    # PREDICTIONS — both typing hints and browse mode
    # ========================================================================
    def _update_predictions(self):
        text = self.composed_text
        if self.pending_char:
            ch = self._apply_case(self.pending_char)
            text += ch
        if text.endswith(" "):
            self.predictions = []
            self.predict_prefix = ""
            return
        words = text.split(' ')
        current_word = words[-1].lower() if words else ""
        if len(current_word) < 1:
            self.predictions = []
            self.predict_prefix = ""
            return
        self.predict_prefix = current_word
        self.predictions = [w for w in WORD_DICT
                            if w.startswith(current_word) and w != current_word][:20]
        self.predict_index = 0

    def _accept_prediction(self):
        if not self.predictions or self.predict_index >= len(self.predictions):
            return
        word = self.predictions[self.predict_index]
        if self.pending_char:
            self._commit_pending()
        parts = self.composed_text.rsplit(' ', 1)
        self.composed_text = (parts[0] + ' ') if len(parts) > 1 else ""
        if self._is_uppercase():
            word = word.upper()
        self.composed_text += word + ' '
        self.predict_mode = False
        self.predictions = []

    def _draw_predictions(self, screen):
        """Draw prediction browse mode (vertical list)."""
        if not self.predictions or not self.predict_mode:
            return

        num_shown = min(len(self.predictions), 5)
        row_h = 22
        list_h = row_h * num_shown
        start_y = self.cy - list_h // 2

        bg_w = 160
        bg = pygame.Surface((bg_w, list_h + 8), pygame.SRCALPHA)
        bg.fill((0, 0, 0, 220))
        screen.blit(bg, (self.cx - bg_w // 2, start_y - 4))

        for i in range(num_shown):
            word = self.predictions[i]
            if self._is_uppercase():
                word = word.upper()
            y = start_y + i * row_h + row_h // 2
            if i == self.predict_index:
                p = 0.85 + 0.15 * math.sin(self.pulse_time * 8)
                col = tuple(int(c * p) for c in config.COLOR_HIGHLIGHT)
                text = "> " + word
            else:
                col = config.COLOR_DIM
                text = "  " + word
            surf = self.font_predict.render(text, True, col)
            screen.blit(surf, surf.get_rect(center=(self.cx, y)))

    # ========================================================================
    # ENTER / EXIT
    # ========================================================================
    def enter(self):
        self.composed_text = ""
        self.pending_char = ""
        self.pending_index = -1
        self.pending_sector = -1
        self.pending_time = 0
        self.current_sector = 0
        self.caps_state = CAPS_OFF  # Default lowercase
        self.predict_mode = False
        self.predictions = []
        self._enter_is_down = False
        self._long_press_fired = False
        self.predictive_enabled = getattr(self.t, 'predictive_text', True)

        # Read configurable commit speed from terminal
        self.auto_commit_time = getattr(self.t, 't9_commit_speed', T9_SPEED_DEFAULT)

        self.plotter_active = True
        self.plotter_progress = 0.0
        self.plotter_start_time = time.time()
        self.last_drawn_progress = 0.0
        self.flash_lines = []
        self.line_surface.fill((0, 0, 0, 0))
        self.phosphor_surface = None
        self.maintenance_pen_progress = 0.0

    def _send_composed(self):
        text = self.composed_text.strip()
        if text:
            self.t._send_message(text)
        self.t.screen_mode = MODE_MAIN

    def _cancel(self):
        self.composed_text = ""
        self.pending_char = ""
        self.t.screen_mode = MODE_MAIN

    # ========================================================================
    # MULTI-TAP
    # ========================================================================
    def _commit_pending(self):
        if self.pending_char:
            char = self.pending_char
            if char == ' ':
                self.composed_text += ' '
            else:
                char = self._apply_case(char)
                self.composed_text += char
            self.pending_char = ""
            self.pending_index = -1
            self.pending_sector = -1

            # Auto-revert SHIFT after one character
            if self.caps_state == CAPS_SHIFT:
                self.caps_state = CAPS_OFF

    def _tap_sector(self, sector_idx):
        sector = self.sectors[sector_idx]
        s_type = sector["type"]
        if s_type == "send":
            self._commit_pending()
            self._send_composed()
            return
        if s_type == "cancel":
            self._cancel()
            return
        if s_type == "delete":
            if self.pending_char:
                self.pending_char = ""
                self.pending_index = -1
                self.pending_sector = -1
            elif self.composed_text:
                self.composed_text = self.composed_text[:-1]
            self._update_predictions()
            return
        if s_type == "capslock":
            # Short press: OFF→SHIFT, SHIFT→OFF, LOCK→OFF
            if self.caps_state == CAPS_OFF:
                self.caps_state = CAPS_SHIFT
            else:
                self.caps_state = CAPS_OFF
            return
        chars = sector["chars"]
        if not chars:
            return
        if self.pending_sector == sector_idx and self.pending_index >= 0:
            self.pending_index = (self.pending_index + 1) % len(chars)
        else:
            self._commit_pending()
            self.pending_index = 0
            self.pending_sector = sector_idx
        self.pending_char = chars[self.pending_index]
        self.pending_time = time.time()

    def _check_auto_commit(self):
        if self.pending_char and time.time() - self.pending_time > self.auto_commit_time:
            self._commit_pending()
            if self.predictive_enabled:
                self._update_predictions()

    # ========================================================================
    # INPUT HANDLING
    # ========================================================================
    def handle_key(self, event):
        if event.type == pygame.KEYDOWN and event.key == pygame.K_RETURN:
            self._enter_down_time = time.time()
            self._enter_is_down = True
            self._long_press_fired = False
            return None

        if event.type == pygame.KEYUP and event.key == pygame.K_RETURN:
            was_down = self._enter_is_down
            self._enter_is_down = False
            if self._long_press_fired:
                return None
            if was_down:
                return self._handle_short_press()
            return None

        if event.type != pygame.KEYDOWN:
            return None

        if self.predict_mode:
            return self._handle_predict_key(event)

        if event.key == pygame.K_UP:
            if self.pending_char:
                self._commit_pending()
                if self.predictive_enabled:
                    self._update_predictions()
            self.current_sector = (self.current_sector - 1) % self.num_sectors
        elif event.key == pygame.K_DOWN:
            if self.pending_char:
                self._commit_pending()
                if self.predictive_enabled:
                    self._update_predictions()
            self.current_sector = (self.current_sector + 1) % self.num_sectors
        elif event.key == pygame.K_ESCAPE:
            if self.pending_char:
                self.pending_char = ""
                self.pending_index = -1
                self.pending_sector = -1
            elif self.composed_text:
                self.composed_text = self.composed_text[:-1]
                self._update_predictions()
            else:
                self._cancel()
        elif event.key == pygame.K_SPACE:
            if self.predictive_enabled:
                self._commit_pending()
                self._update_predictions()
                if self.predictions:
                    self.predict_mode = True
                    self.predict_index = 0
        return None

    def _handle_short_press(self):
        if self.predict_mode:
            self._accept_prediction()
            return None
        self._tap_sector(self.current_sector)
        if self.predictive_enabled and self.sectors[self.current_sector]["type"] in ("letters", "symbols"):
            self._update_predictions()
        return None

    def _handle_long_press(self):
        # Long press on capslock sector = CAPS_LOCK toggle
        if self.sectors[self.current_sector]["type"] == "capslock":
            if self.caps_state == CAPS_LOCK:
                self.caps_state = CAPS_OFF
            else:
                self.caps_state = CAPS_LOCK
            return

        # Long press on other sectors = prediction browse
        if not self.predictive_enabled:
            return
        self._commit_pending()
        self._update_predictions()
        if self.predictions:
            self.predict_mode = True
            self.predict_index = 0

    def _handle_predict_key(self, event):
        if event.key == pygame.K_UP:
            self.predict_index = max(0, self.predict_index - 1)
        elif event.key == pygame.K_DOWN:
            self.predict_index = min(len(self.predictions) - 1, self.predict_index + 1)
        elif event.key == pygame.K_RETURN:
            self._accept_prediction()
        elif event.key == pygame.K_ESCAPE:
            self.predict_mode = False
        return None

    def handle_keyup(self, event):
        if event.key == pygame.K_RETURN:
            was_down = self._enter_is_down
            self._enter_is_down = False
            if self._long_press_fired:
                return None
            if was_down:
                return self._handle_short_press()
        return None

    def update(self):
        if self._enter_is_down and not self._long_press_fired:
            if time.time() - self._enter_down_time > T9_LONG_PRESS_TIME:
                self._long_press_fired = True
                self._handle_long_press()
        self._check_auto_commit()

    def _render_ring_scaled(self):
        """Render the supersampled ring and return it downscaled to screen size."""
        # === SS SURFACE: ring lines only ===
        self.surface.fill((0, 0, 0, 0))
        p = self.plotter_progress

        # Ring background fill
        fill_alpha = min(1.0, p * 1.5)
        if fill_alpha > 0:
            outer_r = T9_OUTER_RADIUS * T9_SS
            inner_r = T9_INNER_RADIUS * T9_SS
            bg_c = tuple(int(c * fill_alpha) for c in _tc((18, 10, 0)))
            pts_out, pts_in = [], []
            for i in range(65):
                angle = i * 360.0 / 64
                pts_out.append(self._get_arc_point(angle, outer_r, self.SS))
                pts_in.append(self._get_arc_point(angle, inner_r, self.SS))
            polygon = pts_out + pts_in[::-1]
            if len(polygon) >= 3:
                pygame.draw.polygon(self.surface, bg_c, polygon)

        # Selected sector on SS
        if p > 0.3:
            self._draw_sector_fill_ss(self.surface, self.current_sector, _tc((50, 32, 0)))

        # Pen path lines
        self._draw_pen_path_incremental(p)

        if self.plotter_active:
            self.surface.blit(self.line_surface, (0, 0))
            self._draw_flash_effects(self.surface)

        # Pen dot
        if self.plotter_active and p > 0.01:
            pen_x, pen_y = self._get_pen_position(p)
            pen_r = int(self.SS * T9_PEN_DOT_RADIUS)
            pygame.draw.circle(self.surface, T9_PEN_DOT_COLOR,
                               (int(pen_x), int(pen_y)), pen_r)
            pygame.draw.circle(self.surface, T9_PEN_DOT_CENTER,
                               (int(pen_x), int(pen_y)), pen_r // 2)

        # Maintenance pen
        if not self.plotter_active:
            self._draw_maintenance_pen(self.surface)

        # === Downscale and composite with CRT effects ===
        return pygame.transform.smoothscale(self.surface, (self.width, self.height))

    def _ring_frame(self):
        """PERF: once the plotter intro is done the ring only changes with the
        selected sector and the rolling pen, so finished frames are cached
        (pen quantized to 8 phases; it moves ~1/3 of the path per frame)."""
        if self.plotter_active:
            return self._render_ring_scaled()
        pen_q = int(self.maintenance_pen_progress * 8) % 8
        key = (pen_q, self.current_sector)
        cache = self.__dict__.setdefault('_ring_cache', {})
        scaled = cache.get(key)
        if scaled is None:
            real_pen = self.maintenance_pen_progress
            self.maintenance_pen_progress = pen_q / 8
            scaled = self._render_ring_scaled()
            self.maintenance_pen_progress = real_pen
            if len(cache) >= 48:
                cache.pop(next(iter(cache)))
            cache[key] = scaled
        scaled.set_alpha(255)
        return scaled

    # ========================================================================
    # MAIN DRAW
    # ========================================================================
    def draw(self):
        t = self.t
        screen = t.screen
        self.pulse_time += 0.033
        self.update()

        if self.plotter_active:
            elapsed = time.time() - self.plotter_start_time
            self.plotter_progress = min(1.0, elapsed / T9_PLOTTER_DURATION)
            if self.plotter_progress >= 1.0:
                self.plotter_active = False
                self.maintenance_pen_progress = 0.0
        else:
            self.maintenance_pen_progress += T9_PEN_SPEED * 0.016
            if self.maintenance_pen_progress >= 1.0:
                self.maintenance_pen_progress -= 1.0

        # Darken background
        overlay = self.__dict__.get('_dark_overlay')
        if overlay is None:  # PERF: built once instead of every frame
            overlay = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
            overlay.fill((0, 0, 0, 160))
            self._dark_overlay = overlay
        screen.blit(overlay, (0, 0))

        scaled = self._ring_frame()
        p = self.plotter_progress

        if self.plotter_active:
            instability = T9_INSTABILITY_START * max(0, 1.0 - p * 2)
            jx = random.randint(-max(1, int(instability)), max(1, int(instability)))
            jy = random.randint(-max(1, int(instability * 0.5)), max(1, int(instability * 0.5)))
            if self.phosphor_surface is not None:
                ghost = self.phosphor_surface
                ghost.set_alpha(T9_GHOST_ALPHA_ACTIVE)
                screen.blit(ghost, (-jx, -jy))
            num_static = int(instability * T9_INSTABILITY_STATIC)
            for _ in range(num_static):
                sx = random.randint(10, self.width - 10)
                sy = random.randint(10, self.height - 10)
                brt = random.randint(140, 255)
                scaled.set_at((min(sx, self.width - 1), min(sy, self.height - 1)),
                              (brt, int(brt * 0.65), 0))
            scaled.set_alpha(255)
            screen.blit(scaled, (jx, jy))
            self.phosphor_surface = scaled
        else:
            if random.random() < T9_JITTER_CHANCE:
                jx = random.randint(-1, 1)
                if self.phosphor_surface is not None:
                    ghost = self.phosphor_surface
                    ghost.set_alpha(T9_GHOST_ALPHA_JITTER)
                    screen.blit(ghost, (-jx, 0))
                scaled.set_alpha(255)
                screen.blit(scaled, (jx, 0))
            else:
                if self.phosphor_surface is not None:
                    ghost = self.phosphor_surface
                    ghost.set_alpha(T9_GHOST_ALPHA_IDLE)
                    screen.blit(ghost, (0, 0))
                scaled.set_alpha(255)
                screen.blit(scaled, (0, 0))
            self.phosphor_surface = scaled

        # === SCREEN-SPACE overlays ===
        # Upright sector labels (demo style)
        self._draw_sector_labels_screen(screen)

        # Center text area + cycling popup
        self._draw_center_text(screen)

        # Prediction browse mode (vertical list)
        if self.predictions and self.predict_mode:
            self._draw_predictions(screen)
