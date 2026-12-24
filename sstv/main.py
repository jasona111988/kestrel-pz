#!/usr/bin/env python3
"""
SSTV Transceiver for Raspberry Pi 5
Round display with curved hemispherical menu - ATLAS GPS styling
Strip chart canvas - continuous scrolling image decoder
Camera integration via picamera2 for CSI ribbon camera
Gallery/folder management for TX images and audio

Hardware controls: Rotary encoder (LEFT/RIGHT), ENTER button, BACK button
Keyboard mapping: LEFT/RIGHT = rotate, ENTER = select, ESC = back
"""

import pygame
# Keyboard test mode: fold Up/Down and Left/Right onto one axis so either
# pair acts as "turn the knob" (see common/input_handler.remap_arrows).
try:
    from atlas_mini.common.input_handler import remap_arrows as _remap_arrows
except ImportError:
    def _remap_arrows(event, vertical=True):
        return event
import sys
import io
import os
import time
import math
import random
import threading
import shutil
import numpy as np
from datetime import datetime
from pathlib import Path

import config
from sstv_decoder import SSTVDecoder, BY_HEADER, MODE_FROM_NAME as RX_MODE_FROM_NAME
from sstv_encoder import VIS_CODES, TX_MODE_NAMES
MODE_NAME_FROM_VIS = {code: TX_MODE_NAMES[m] for m, code in VIS_CODES.items()}
try:  # Robot 36 colour cleanup (Settings > RX COLOR), 2026-11-29
    from sstv_decoder import robot36_color_cleanup
except ImportError:
    robot36_color_cleanup = None
try:  # save Settings (SSTV MODE popup > ADV PROCESS), 2026-11-30
    from atlas_mini.common.config import save_master_settings as _save_master_settings
except ImportError:
    _save_master_settings = None
try:  # per-picture colour auto-align before the cleanup (RX COLOR = CLEAN), 2026-11-29
    from sstv_decoder import robot36_chroma_align
except ImportError:
    robot36_chroma_align = None
from sstv_encoder import SSTVEncoder, TxMode, TX_MODE_NAMES, TX_MODE_FROM_NAME, crop_to_aspect
import fastscan as fsx      # FAST SCAN B/W + CLR video clips (Jase, 2026-12-02)


def _open_upright(path):
    """Open a picture file as RGB, turned upright by its EXIF orientation."""
    from PIL import Image, ImageOps
    img = Image.open(path)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    return img.convert('RGB')


def _edge_rows(arr, thr=8):
    """(first, end) rows that hold picture; blank (unreceived/VIS) rows at the
    top and bottom edge are left out, at most 1/8 of the height each."""
    h = arr.shape[0]
    nz = arr.reshape(h, -1).max(1) > thr
    if not nz.any():
        return 0, h
    cap = h // 8
    top = min(int(np.argmax(nz)), cap)
    end = max(h - int(np.argmax(nz[::-1])), h - cap)
    return top, end


def _cover_surface(arr, size=None):
    """Scale an (h, w, 3) array to cover the whole round screen (no black
    edges), centred: returns (surface, x, y) to blit."""
    W = config.SCREEN_WIDTH
    H = config.SCREEN_HEIGHT
    h, w = arr.shape[:2]
    scale = max(W / float(w), H / float(h))
    nw, nh = max(W, int(math.ceil(w * scale))), max(H, int(math.ceil(h * scale)))
    surf = pygame.surfarray.make_surface(np.transpose(np.ascontiguousarray(arr), (1, 0, 2)))
    surf = pygame.transform.scale(surf, (nw, nh))
    return surf, (W - nw) // 2, (H - nh) // 2
from audio_io import AudioInput, AudioOutput, ClipSoundPlayer, load_wav_samples, save_wav_samples
from curved_menu import CurvedMenu
from components import CRTEffects, draw_round_mask
from camera import CameraManager
from crt_transition import CRTTransition
from arc_submenu import ArcSubmenu
import albums as albums_ui      # albums revamp (Jase, 2026-12-02)
from albums import S as album_store

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc, picture as _tpic, picture_array as _tarr
except ImportError:
    def _tc(rgb):
        return rgb

    def _tpic(surf):
        return surf

    def _tarr(arr):
        return arr


# Message text drawn like the main menu text (Jase, 2026-11-30)
try:
    from atlas_mini.common import menu_text as _mtx
except Exception as _e:  # standalone run without the launcher package
    print(f"[SSTV] menu text style unavailable: {_e}")
    _mtx = None


# Teletype text modes (text attached to pictures). Imported through the
# atlas_mini package; SSTV still runs without them.
try:  # rotary dial: number box picks the mode, lock screen (Jase, 2026-11-30)
    from atlas_mini.common.number_box import NumberBox as _NumberBox
    from atlas_mini.common.rotary_dial import DIAL_PULSE as _DIAL_PULSE, event_digit as _event_digit
    from atlas_mini.common import lock_screen as _lock
except ImportError:
    _NumberBox = None
    _lock = None

try:
    from atlas_mini.teletype import modem as tty_modem
    from atlas_mini.teletype import store as tty_store
    from atlas_mini.teletype.vis_detect import VISDetector
except Exception as _e:  # standalone run without the launcher package
    print(f"[SSTV] text modes unavailable: {_e}")
    tty_modem = tty_store = VISDetector = None


def tty_modem_clean(text):
    """Tidy received text: apply backspaces, drop leading blank lines."""
    out = []
    for ch in text:
        if ch == chr(8):
            if out:
                out.pop()
        else:
            out.append(ch)
    return ''.join(out).lstrip(chr(10))


# Things that survive leaving SSTV and coming back while the app runs
# (not a reboot): the loaded TX picture and its text, received pictures,
# mode settings and the view.
_SESSION = {}


class RxImage:
    """One received picture: from its first line to its mode's line count."""

    def __init__(self, mode, w, h):
        self.mode = mode
        self.w = w
        self.h = h
        self.arr = np.zeros((h, w, 3), dtype=np.uint8)
        self.lines = 0
        self.done = False
        self.partial = False
        self.saved = False
        self.text = ''
        self.text_mode = ''
        self.t_start = time.time()
        self.t_last = self.t_start
        self.version = 0
        self.y_offset = 0
        self.unsynced = set()
        self.r36_lines = None   # decoder's Robot 36 raw lines for this picture (RX COLOR)
        self._surf = None
        self._surf_version = -1

    def set_line(self, y, rgb):
        n = min(self.w, len(rgb))
        self.arr[y, :n] = rgb[:n]
        self.lines = max(self.lines, y + 1)
        self.version += 1

    def surface(self):
        if self._surf_version != self.version or self._surf is None:
            self._surf = pygame.surfarray.make_surface(np.transpose(self.arr, (1, 0, 2)))
            self._surf_version = self.version
        return self._surf


def _grey(f):
    g = (0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]).astype(np.uint8)
    return np.stack((g, g, g), -1)


class Clip:
    """A FAST SCAN clip: RGB frames looping at fps (raw, no smoothing), plus its
    sound (int16 at 11025 Hz) when it has one."""

    def __init__(self, frames, mode, tag=None, path=None, fps=fsx.CLIP_FPS, sound=None):
        self.frames = [np.ascontiguousarray(np.asarray(f)[..., :3]).astype(np.uint8) for f in frames]
        self.mode = mode
        self.tag = tag            # 'SENT' / 'RCVD' once stored, None = only recorded
        self.path = path          # GIF file in gallery/clips, if stored
        self.fps = fps
        self.sound = sound
        self.t0 = time.time()
        self._surfs = {}

    @property
    def length(self):
        """Running time in seconds, exact (a recording stopped early, 2026-12-04)."""
        return len(self.frames) / float(self.fps)

    def index(self, now=None):
        n = len(self.frames)
        if n == 0:
            return 0
        return int(((now or time.time()) - self.t0) * self.fps) % n

    def frame(self, i):
        f = self.frames[i]
        return _grey(f) if self.mode == fsx.MODE_BW else f

    def surface(self, i=None):
        i = self.index() if i is None else i
        key = (i, self.mode)
        surf = self._surfs.get(key)
        if surf is None:
            surf = pygame.surfarray.make_surface(np.transpose(self.frame(i), (1, 0, 2)))
            self._surfs[key] = surf
        return surf


class RxClip(RxImage):
    """A FAST SCAN clip being received (then looping) in the RX picture list."""

    def __init__(self, mode, dec):
        super().__init__(mode, dec.W, dec.H)
        self.dec = dec
        self.clip = None          # Clip once the transmission is over
        self.lines = dec.H
        self.raw = []             # (abs sample, unfiltered audio) for the clip's sound
        self.base = 0             # abs sample of the decoder's first sample

    def progress(self):
        return min(1.0, self.dec.line / float(self.dec.total))

    def surface(self):
        if self.clip is not None:
            i = self.clip.index()
            self.version = 10 ** 6 + i
            self.arr = self.clip.frames[i]
            return self.clip.surface(i)
        i = self.dec.current_frame()
        if self._surf is None or self._surf_version != self.dec.line:
            self.arr = self.dec.frames[i].copy()
            self._surf = pygame.surfarray.make_surface(np.transpose(self.arr, (1, 0, 2)))
            self._surf_version = self.dec.line
        self.version = self.dec.line
        return self._surf


# â”€â”€â”€ STATES â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class AppState:
    IDLE = 0
    RECEIVING = 1
    TRANSMITTING = 2
    GALLERY = 3          # Folder/camera grid
    FOLDER_BROWSER = 4   # File list inside a folder
    CAMERA_LIVE = 5      # Live viewfinder
    CAMERA_STILL = 6     # Captured image preview
    FOLDER_PICKER = 7    # Choose folder to save into
    FOLDER_HDE = 8       # Fullscreen image viewer in folder
    CLIP_REC = 9         # RECORD CLIP: camera running for 5 s (FAST SCAN)
    CLIP_BROWSER = 10    # CLIPS gallery (FAST SCAN clips only)


class NavMode:
    MENU = 0           # LEFT/RIGHT cycles focus, ENTER activates
    CANVAS_SCROLL = 1  # LEFT/RIGHT scrolls canvas, ENTER exits
    HDE_SCROLL = 2     # Menu hidden, LEFT/RIGHT scrolls, ENTER brings menu back


FOCUS_CANVAS = 0
FOCUS_BTN_START = 1

BTN_RX = 0
BTN_TX = 1
BTN_SAV = 2
BTN_GAL = 3
BTN_MODE = 4
BTN_HDE = 5
BTN_CLR = 6          # was WF (waterfall); replaced by CLR, Jase 2026-11-28
NUM_BUTTONS = 7
FOCUS_MODEBOX = FOCUS_BTN_START + NUM_BUTTONS   # the mode box: opens the settings menu (Jase 2026-12-02)

# Gallery SENT / RECEIVED / ALL filter row (Jase, 2026-12-02); the folder
# title moved up from config.FOLDER_TITLE_Y (60) to make room for it.
GALLERY_FILTERS = ['SENT', 'RECEIVED', 'ALL']
FOLDER_TITLE_Y2 = 46
# FAST SCAN clip view sizes, pressing the clip steps through them (Jase,
# 2026-12-02): 256x192 rectangle (default), full screen, native 1:1 (96x72)
CLIP_SIZES = ['256', 'fill', 'native']
CLIP_RECT = (256, 192)
CLIP_VIEW_LABEL = {'256': "VIEW 256", 'fill': "VIEW FULL", 'native': "VIEW 1:1"}

# Settings menus on the mode box (Jase, 2026-12-02), kept in master settings
FS_DEFAULTS = {'color': 'B/W', 'quality': 'SHARP', 'length': 5, 'sound': 'VOICE', 'scramble': True,
               'view': '256'}       # sound: '' (off) or 'VOICE' (default, Jase 2026-12-03); scramble on
# LO-FI (2x squeeze) taken off the SOUND row (Jase, 2026-12-03); clips sent
# with it by other sets still decode (fastscan keeps it)
SOUND_CHOICES = ('', 'VOICE')
SOUND_LABEL = {'': "SOUND OFF", 'VOICE': "SOUND ON", 'LOFI': "SOUND ON"}   # just on/off (Jase 2026-12-03)
STD_DEFAULTS = {'bw': False, 'view': 'FULL', 'enhance': 'OFF'}
ENHANCE_LEVELS = ('OFF', 'LIGHT', 'STRONG')


def _enhance(arr, level):
    """ENHANCE (outgoing standard-mode pictures only): contrast stretch +
    sharpening. LIGHT is gentle, STRONG is punchy for weak/noisy paths."""
    if level not in ('LIGHT', 'STRONG'):
        return arr
    from PIL import Image, ImageFilter, ImageOps
    img = Image.fromarray(np.ascontiguousarray(arr[..., :3]).astype(np.uint8))
    if level == 'LIGHT':
        img = ImageOps.autocontrast(img, cutoff=0.5, preserve_tone=True)
        img = img.filter(ImageFilter.UnsharpMask(radius=1.6, percent=60, threshold=3))
    else:
        img = ImageOps.autocontrast(img, cutoff=2.0, preserve_tone=True)
        img = img.filter(ImageFilter.UnsharpMask(radius=2.2, percent=130, threshold=2))
    return np.array(img)


def _fmt_secs(sec):
    sec = int(round(sec))
    return f"{sec}S" if sec < 100 else f"{sec // 60}:{sec % 60:02d}"
FILTER_ROW_Y = 70

IMAGE_SHIFT_UP = 12   # px the full-screen picture sits higher (~1/16 in)
IMAGE_EXTRA_FILL = 12 # px extra stretch so it reaches the bottom too (Jase)

try:  # PTT button as the camera shutter (common/radio_modem.py, Jase 2026-12-24)
    from atlas_mini.common import radio_modem as _radio
except Exception:
    _radio = None
SHUTTER_EVENT = pygame.event.custom_type()


def _post_shutter():
    """Button thread: pass the press to the main loop. A press that wakes a
    sleeping screen only wakes it, like the knob."""
    try:
        from atlas_mini.common import screen_power
        if screen_power.gpio_input():
            return
    except ImportError:
        pass
    if _lock is not None:
        _lock.activity()
    pygame.event.post(pygame.event.Event(SHUTTER_EVENT))


# Camera curved menu button indices
CAM_BTN_CAPTURE = 0
CAM_BTN_SAVE = 1
CAM_BTN_TX = 2
CAM_BTN_BACK = 3
CAM_BTN_BW = 4
CAM_BTN_MODE = 5


# Settings > RX SHARPNESS -> SSTVDecoder.pixel_smooth_shift (picture path only;
# sync detection has its own filter). MAX = no pixel smoothing, SOFT = the look
# before 2026-11-29. Added 2026-11-29 (Jase).
RX_SHARPNESS_SHIFT = {'max': 0, 'high': 1, 'normal': 2, 'soft': 3}
# Settings > ADV PICTURE PROC = OFF: the receiver exactly as before 2026-11-29 (old single 1/8
# smoothing = SOFT, no colour cleanup/align = RAW, old line timing, no echo pass). The individual
# saved values stay untouched for when it is switched back on.
RX_ADV_OFF = {'rx_sharpness': 'soft', 'rx_color': 'raw', 'rx_timing': 'old'}
RX_DEFAULTS = {'rx_sharpness': 'normal', 'rx_color': 'clean', 'rx_timing': 'new'}


class SSTVApp:
    def __init__(self, screen=None, shared_state=None):
        self._owns_display = screen is None
        self._quit_app = False
        self.shared_state = shared_state
        options = {}
        if shared_state is not None:
            options = shared_state.pop('module_options', None) or {}

        if self._owns_display:
            pygame.init()
            pygame.display.set_caption("SSTV TRANSCEIVER")
            try:
                info = pygame.display.Info()
                if info.current_w <= 800:
                    self.screen = pygame.display.set_mode(
                        (config.SCREEN_WIDTH, config.SCREEN_HEIGHT), pygame.FULLSCREEN
                    )
                else:
                    self.screen = pygame.display.set_mode(
                        (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
                    )
            except Exception:
                self.screen = pygame.display.set_mode(
                    (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
                )
        else:
            self.screen = screen

        self.clock = pygame.time.Clock()
        self.crt = CRTEffects(config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
        self.crt_transition = CRTTransition(self.screen)
        self._prev_state = AppState.IDLE
        self._prev_nav_mode = NavMode.MENU
        self._was_tx = False  # Was TX image loaded before last RX start

        # Menu
        self.menu_buttons = list(config.MAIN_BUTTONS)
        self.curved_menu = CurvedMenu(
            config.SCREEN_WIDTH, config.SCREEN_HEIGHT,
            self.menu_buttons, info_segments=2
        )

        # Fonts
        self.font_title = pygame.font.Font(None, config.TITLE_FONT_SIZE)
        self.font_medium = pygame.font.Font(None, 20)
        self.font_small = pygame.font.Font(None, 16)
        self.font_tiny = pygame.font.Font(None, 13)
        self.font_action = pygame.font.Font(None, config.ACTION_BAR_FONT_SIZE)

        # State
        self.state = AppState.IDLE
        self.running = True
        self.nav_mode = NavMode.MENU
        self.focus_index = FOCUS_BTN_START + BTN_RX  # Start on RX button
        self.menu_hidden = False

        # Audio
        self.decoder = SSTVDecoder(config.SAMPLE_RATE)
        self.decoder.missed_sync_limit = config.RX_MISSED_SYNC_LIMIT
        self._apply_rx_sharpness()
        self._apply_rx_timing()
        self.encoder = SSTVEncoder(config.SAMPLE_RATE)
        # A running input handed over by Teletype ("image incoming") keeps
        # capturing through the switch, so the start of the picture isn't lost
        handoff = shared_state.pop('handoff_audio', None) if shared_state is not None else None
        self.audio_in = handoff if handoff is not None else AudioInput(config.SAMPLE_RATE)
        self.vis = VISDetector(config.SAMPLE_RATE) if VISDetector is not None else None
        self._last_vis = 0.0
        self._std_pending = None    # line 0 of a header whose mode is not read yet
        self._hint_until = 0.0
        self._abs_samples = 0       # samples received this session (decoder + VIS)
        self._dec_base = 0          # _abs_samples when the decoder was last reset
        self._vis_base = 0          # _abs_samples when the VIS detector started counting
        self._vis_line0_abs = None
        self._held = []             # lines of a picture not believed yet (_hold_back)
        self.audio_out = AudioOutput(config.SAMPLE_RATE)
        self.audio_level = 0.0

        # ─── Received pictures (one RxImage each) and the view ───
        self.rx_images = []
        self.rx_index = 0
        self._rx_cur = None          # picture being received right now
        self.view = 'rx'             # 'tx' = loaded TX picture, 'rx' = received
        self.view_fit = False        # False = fill the screen, True = whole picture
        self.pan_x = 0
        self.pan_y = 0
        self.auto_scroll = True
        self._scaled_key = None
        self._scaled_surf = None
        self._scaled_t = 0.0
        self._arc_text_key = None
        self._arc_text_surf = None
        self._flash_index = 0.0
        self.font_arc = pygame.font.Font(None, 22)
        if _mtx is not None:
            self.mt_arc = _mtx.MenuText(22)
            self.mt_box = _mtx.MenuText(16)
            self.arc_seen = _mtx.AppearTracker()
            self.box_seen = _mtx.AppearTracker()
        self._arc_prev_text = ''
        self._arc_page_shown = None
        self._arc_page_gen = 0
        self._arc_last_draw = 0.0
        self.submenu = ArcSubmenu(config.SCREEN_WIDTH, config.SCREEN_HEIGHT)

        # Text after a received picture (decoded in a helper process)
        self._worker = None
        self._txt_target = None
        self._txt_until = 0
        self._txt_parts = {}

        # Current decode info
        self.rx_mode_name = ""
        self.rx_width = 320
        self.rx_height = 256
        self.rx_line_in_image = 0
        self.rx_image_start_y = 0

        # TX
        self.tx_mode_idx = 0
        self.tx_modes = list(config.TX_MODES)
        self.tx_progress = 0.0
        self.tx_thread = None
        self.tx_image_loaded = False  # Is there a TX image on canvas?
        self.tx_image_arr = None      # Original image for encoding
        self.tx_image_folder = None   # Folder name for audio save
        self.tx_image_stem = None     # Image filename stem for audio naming
        self.tx_image_path = None     # gallery file the TX picture came from (SENT filter)
        self.tx_sent = False          # loaded TX picture has been transmitted
        self.tx_big_preview = False   # Camera TX: show HDE-style with menu
        self.tx_display_surf = None   # Pre-scaled pygame surface for TX preview
        self.tx_display_w = 0         # Display dimensions of TX image
        self.tx_display_h = 0

        # RX forced mode
        self.rx_mode_idx = 0  # 0=AUTO, 1+=forced mode in config.RX_MODES
        self.rx_modes = list(config.RX_MODES)
        self.number_box = _NumberBox() if _NumberBox else None
        # Mode knob picker (Jase, 2026-12-02): press MODE / PROTOCOL = picked
        # (lit), knob scrolls the modes in the mode box, press again = confirm,
        # Back = cancel. {'kind': 'tx'|'rx'|'cam', 'orig': idx, 'cand': idx}
        self.mode_pick = None

        # FAST SCAN clips (Jase, 2026-12-02)
        self.tx_clip = None           # recorded / loaded clip to send
        self.clip_size = '256'        # clip view size: '256', 'fill' or 'native' (press the clip to step)
        # CAMERA = live feed in the picture area (Jase, 2026-12-02)
        self.cam_live = False         # camera feed showing; SELECT on the picture captures
        self.cam_review = False       # camera still on screen: SELECT on it = back to live (retake)
        self.cam_bw = False           # (kept in step with the standard-mode COLOR / B&W setting)
        # Settings menus on the mode box (Jase, 2026-12-02), kept in the
        # master settings: FAST SCAN's own, and one shared by every standard mode
        self.fs_set = dict(FS_DEFAULTS)
        self.std_set = dict(STD_DEFAULTS)
        self.set_pick = None          # knob pick in a settings menu: {'row', 'orig'}
        self._load_mode_settings()
        self.clip_out = ClipSoundPlayer(config.SAMPLE_RATE)   # a clip's own sound, while it loops (aplay)
        self._snd_clip = None         # clip whose sound is playing
        self._snd_busy = False
        self._rec_sound = []          # SOUND: unfiltered audio while recording
        self._rec_audio_own = False   # audio input started for the recording
        self._cam_seq = 0
        self._cam_wait = 0.0
        self._cam_rgb = None          # colour original of a camera still (B/W toggle stays undoable)
        self._rec_armed = False       # 5 s clip recording running
        self._rec_t0 = 0.0
        self._rec_next = 0.0
        self._clip_tx = None          # (t0, seconds) while a clip is on air
        self._clip_note = ('', 0.0)   # short status note ('NO CAMERA' ...) and until when
        self._rec_frames = []         # RECORD CLIP: 64x48 frames (the camera video is never kept)
        self._rec_t0 = 0.0
        self._rec_next = 0.0
        self._fs_rx = None            # RxClip being received
        self._fs_ring = np.zeros(0, dtype=np.int16)   # last 2 s of RX audio (ID tone check)
        self._fs_pending = None       # line-0 sample of a VIS header not checked yet
        self._fs_join = fsx.FastScanJoiner()   # finds a clip already under way (Jase 2026-12-04)
        self._fs_join_base = 0        # _abs_samples of the joiner's first sample
        self.clip_files = []
        self.clip_idx = 0
        self.clip_focus = 0
        self.clip_scrolling = False
        self.clip_preview = None

        # Text attached to the TX picture (sent after it), TX send stage
        self.tx_text = ''
        self._tx_sending_text = False

        # â”€â”€â”€ Gallery / folder system â”€â”€â”€
        self.program_dir = Path(os.path.dirname(os.path.abspath(__file__)))
        self.gallery_images_dir = self.program_dir / config.GALLERY_IMAGES_DIR
        self.gallery_audio_dir = self.program_dir / config.GALLERY_AUDIO_DIR
        self.gallery_images_dir.mkdir(parents=True, exist_ok=True)
        self.gallery_audio_dir.mkdir(parents=True, exist_ok=True)
        self.gallery_clips_dir = self.program_dir / config.GALLERY_CLIPS_DIR
        self.gallery_clips_dir.mkdir(parents=True, exist_ok=True)

        # Legacy sstv_images dir (keep for RX saves)
        self.img_dir = Path.home() / "sstv_images"
        self.img_dir.mkdir(exist_ok=True)

        # Albums revamp (Jase, 2026-12-02): gallery / album grid / item view
        self.albums = albums_ui.AlbumUI(self)
        self.album_picker = None          # SAVE TO list while saving
        self._save_pending_clip = None    # received flicker waiting for SAVE TO

        # Gallery state
        self.gallery_items = []       # ["CAMERA", "ALBUM 01", "ALBUM 02", ...]
        self.gallery_actions = []     # ["SELECT", "CREATE", "DELETE", "BACK"]
        self.gallery_focus = 0        # Index into combined items+actions
        self.gallery_selected = -1    # Which grid item is highlighted/selected
        self.gallery_scroll = 0       # Scroll offset for grid

        # Folder browser state
        self.folder_name = ""
        self.folder_files = []
        self.folder_file_idx = 0
        self.folder_items = []        # ["IMAGE", "TX", "DELETE", "HDE", "BACK"]
        self.folder_focus = 0         # Which item is focused
        self.folder_scrolling = False # True when IMAGE_WINDOW is active for scrolling
        self.folder_preview_surf = None
        self.folder_tx_active = False # TX running in background from folder
        self._tx_aborted = False      # TX stopped part way (TX pressed while flashing)
        self.folder_hde_surf = None   # Fullscreen preview surface
        self.folder_preview_text = '' # text saved with the highlighted picture
        self.folder_text_t0 = 0.0
        # SENT / RECEIVED / ALL filter at the top of the galleries (Jase, 2026-12-02)
        self.gallery_filter = 'ALL'
        self.filter_pick = None       # filter before the knob picker opened (None = not picking)

        # Folder picker state (for camera SAVE)
        self.picker_items = []
        self.picker_actions = []
        self.picker_focus = 0
        self.picker_selected = -1
        self._picker_return_state = AppState.CAMERA_STILL

        # Confirmation dialog
        self._confirm_active = False
        self._confirm_text = ""
        self._confirm_callback = None
        self._confirm_no_callback = None
        self._confirm_focus = 0  # 0=NO, 1=YES

        self._save_pending_text = ''
        self._save_pending_rec = None

        # Save pending (for SAV button â†’ folder picker flow)
        self._save_pending_image = None
        self._save_pending_mode = ""

        # Camera
        self.camera = CameraManager(
            preview_size=(640, 480),
            still_size=(2592, 1944)
        )
        self.camera_btn_focus = 0  # Which curved menu button is focused in camera mode
        self.camera_tx_active = False  # TX running in background from camera

        # Folder browser state additions
        self.folder_preview_surf = None   # Cached pygame surface for image preview
        self.folder_in_action_bar = False # True when focus is on action bar

        # Animation
        self.pulse_time = 0

        # Crosshatch background surface (precomputed)
        self._crosshatch_surface = None
        self._transition_pre = None

        self._restore_session()
        if shared_state is not None:
            attach = shared_state.pop('sstv_attach_text', None)
            if attach:
                # Teletype "+SSTV": the draft rides along with the TX picture
                self.tx_text = attach
                if self.tx_image_loaded:
                    self.view = 'tx'
                    self._center_pan()
                self.focus_index = FOCUS_BTN_START + BTN_TX
                print(f"[SSTV] Text attached ({len(attach)} chars)")
        if options.get('start_rx'):
            # handed over from Teletype: a picture is starting right now
            self._start_receive()
            pre = options.get('prebuffer')
            if pre is not None and self.state == AppState.RECEIVING:
                self._feed_prebuffer(pre)

    # ─── SESSION (persists while the app runs, not across a reboot) ─────────

    def _restore_session(self):
        s = _SESSION
        if not s:
            return
        self.tx_mode_idx = s.get('tx_mode_idx', 0)
        self.rx_mode_idx = s.get('rx_mode_idx', 0)
        self.rx_images = s.get('rx_images', [])
        self.rx_index = min(s.get('rx_index', 0), max(0, len(self.rx_images) - 1))
        self.view = s.get('view', 'rx')
        self.view_fit = s.get('view_fit', self._std_rect())
        self.tx_text = s.get('tx_text', '')
        if s.get('tx_image_arr') is not None:
            self.tx_image_arr = s['tx_image_arr']
            self.tx_image_folder = s.get('tx_image_folder')
            self.tx_image_stem = s.get('tx_image_stem')
            self.tx_image_path = s.get('tx_image_path')
            self.tx_sent = s.get('tx_sent', False)
            self.tx_image_loaded = True
            self._make_tx_display()
        self.pan_x = s.get('pan_x', 0)
        self.pan_y = s.get('pan_y', 0)
        self.gallery_filter = s.get('gallery_filter', 'ALL')
        self.tx_clip = s.get('tx_clip')
        self.clip_size = s.get('clip_view', self.fs_set.get('view', '256'))
        if self.clip_size not in CLIP_SIZES:
            self.clip_size = '256'
        if not (0 <= self.tx_mode_idx < len(self.tx_modes)):
            self.tx_mode_idx = len(self.tx_modes) - 1     # old FAST SCAN CLR (18) -> FAST SCAN
        self.cam_bw = bool(self.std_set.get('bw'))
        self._clamp_pan()

    def _save_session(self):
        _SESSION.clear()
        _SESSION.update({
            'tx_mode_idx': self.tx_mode_idx,
            'rx_mode_idx': self.rx_mode_idx,
            'rx_images': self.rx_images,
            'rx_index': self.rx_index,
            'view': self.view,
            'view_fit': self.view_fit,
            'tx_text': self.tx_text,
            'tx_image_arr': self.tx_image_arr if self.tx_image_loaded else None,
            'tx_image_folder': self.tx_image_folder,
            'tx_image_stem': self.tx_image_stem,
            'tx_image_path': self.tx_image_path,
            'tx_sent': self.tx_sent,
            'pan_x': self.pan_x,
            'pan_y': self.pan_y,
            'gallery_filter': self.gallery_filter,
            'tx_clip': self.tx_clip,
            'clip_view': self.clip_size,
        })

    def _feed_prebuffer(self, pre):
        """Decode audio Teletype heard before it switched over."""
        self._prebuf = np.asarray(pre, dtype=np.int16)

    # ─── RX IMAGE LIST / VIEW ───────────────────────────────────────────────
    # Every received picture is its own RxImage (2026-11-28, Jase): it starts
    # with the decoder's first line and holds exactly its mode's line count,
    # so scrolling steps between whole pictures and SAV always saves a whole
    # one. A picture that stops early is closed by a silence timeout and
    # tagged PARTIAL.

    def _current_rx(self):
        if 0 <= self.rx_index < len(self.rx_images):
            return self.rx_images[self.rx_index]
        return None

    def _fs_mode(self):
        return fsx.is_fastscan(self.tx_modes[self.tx_mode_idx])

    def _showing_tx_clip(self):
        return self.view == 'tx' and self._fs_mode() and self.tx_clip is not None

    def _showing_tx(self):
        if self._fs_mode():
            # FAST SCAN: the TX side is the clip (a loaded picture waits for an SSTV mode)
            return self._showing_tx_clip()
        return self.view == 'tx' and self.tx_image_loaded and self.tx_display_surf is not None

    def _view_item(self):
        """(surface, width, height, text, key) of what is on screen, or None."""
        if self.cam_live:
            f = self._cam_frame()
            if f is None:
                return None
            surf = pygame.surfarray.make_surface(np.transpose(f, (1, 0, 2)))
            if self._fs_mode():
                return (surf, f.shape[1], f.shape[0], '', ('clip', 'cam', self._cam_seq))
            return (surf, f.shape[1], f.shape[0], '', ('cam', self._cam_seq))
        if self._showing_tx_clip():
            c = self.tx_clip
            i = c.index()
            ch, cw = c.frames[i].shape[:2] if c.frames else (fsx.H, fsx.W)
            return (c.surface(i), cw, ch, '', ('clip', id(c), c.mode, i))
        if self._showing_tx():
            return (self.tx_display_surf, self.tx_display_w, self.tx_display_h,
                    self.tx_text, ('tx', id(self.tx_display_surf)))
        rec = self._current_rx()
        if rec is None:
            return None
        self._view_top = 0
        if isinstance(rec, RxClip):
            surf = rec.surface()
            return (surf, rec.w, rec.h, '', ('clip', id(rec), rec.version))
        if not self.view_fit:
            # FULL SCREEN fills the circle with picture (Jase, 2026-11-30):
            # skip blank VIS/unreceived rows at the edges and, once a picture
            # has stopped early, the part that never arrived.
            top, end = self._rx_fill_rows(rec)
            if (top, end) != (0, rec.h):
                self._view_top = top
                return (rec.surface().subsurface((0, top, rec.w, end - top)), rec.w, end - top,
                        rec.text, ('rx', id(rec), rec.version, top, end))
        return (rec.surface(), rec.w, rec.h, rec.text, ('rx', id(rec), rec.version))

    def _rx_fill_rows(self, rec):
        c = getattr(rec, '_fill_cache', None)
        if c is not None and c[0] == (rec.version, rec.done):
            return c[1]
        top, end = _edge_rows(rec.arr)
        if rec.done:
            last = rec.lines if rec.lines > 0 else end
            if 40 <= last - top < end - top:
                end = last          # partial picture: only what arrived
        else:
            end = rec.h             # still painting in
        rows = (top, end)
        rec._fill_cache = ((rec.version, rec.done), rows)
        return rows

    def _has_view_content(self):
        return self._showing_tx() or bool(self.rx_images)

    def _scale_for(self, w, h, fit):
        if fit:
            # largest rectangle of this shape inside the round screen
            r = config.SCREEN_WIDTH / 2 - 12
            a = w / float(h)
            dw = 2 * r * a / math.sqrt(1 + a * a)
            return dw / w
        # fill the whole screen; the round mask cuts the corners. A little
        # extra height lets the picture sit IMAGE_SHIFT_UP px higher (Jase:
        # it started populating a little low).
        return max(config.SCREEN_WIDTH / float(w),
                   (config.SCREEN_HEIGHT + IMAGE_SHIFT_UP + IMAGE_EXTRA_FILL) / float(h))

    def _scaled(self, surf, key, size, live):
        ck = (key, size)
        if key[0] in ('clip', 'cam'):
            # clips: every frame, hard pixel edges (raw and grainy, no smoothing);
            # camera feed: every frame, fast scale
            if self._scaled_key != ck:
                self._scaled_surf = _tpic(pygame.transform.scale(surf, size))
                self._scaled_key = ck
            return self._scaled_surf
        # PERF: while a picture paints in, rescale it ~4x a second, not per line
        if (live and self._scaled_key is not None and self._scaled_surf is not None
                and self._scaled_key[0][:2] == key[:2] and self._scaled_key[1] == size
                and time.time() - self._scaled_t < 0.25):
            return self._scaled_surf
        if self._scaled_key != ck:
            self._scaled_t = time.time()
            if live:
                self._scaled_surf = _tpic(pygame.transform.scale(surf, size))
            else:
                self._scaled_surf = _tpic(pygame.transform.smoothscale(surf, size))
            self._scaled_key = ck
        return self._scaled_surf

    def _pan_limits(self, w, h, scale):
        sw, sh = int(w * scale), int(h * scale)
        return max(0, sw - config.SCREEN_WIDTH), max(0, sh - config.SCREEN_HEIGHT)

    def _clamp_pan(self, item=None):
        item = item or self._view_item()
        if item is None:
            return
        _, w, h, _, _ = item
        mx, my = self._pan_limits(w, h, self._scale_for(w, h, False))
        self.pan_x = max(0, min(mx, self.pan_x))
        self.pan_y = max(0, min(my, self.pan_y))

    def _center_pan(self):
        item = self._view_item()
        if item is None:
            return
        _, w, h, _, _ = item
        mx, my = self._pan_limits(w, h, self._scale_for(w, h, False))
        self.pan_x, self.pan_y = mx // 2, min(my, IMAGE_SHIFT_UP)

    def _draw_canvas(self):
        item = self._view_item()
        if item is None:
            return
        surf, w, h, text, key = item
        cx, cy = config.SCREEN_CENTER_X, config.SCREEN_CENTER_Y
        rec = None if self._showing_tx() else self._current_rx()
        live = rec is not None and not rec.done

        if key[0] == 'clip' and self.clip_size != 'fill':
            # whole clip as a rectangle: 256x192 or native 1:1 (hard pixels, no smoothing)
            dw, dh = (w, h) if self.clip_size == 'native' else CLIP_RECT
            x0 = cx - dw // 2
            y0 = cy - dh // 2 - (0 if self.menu_hidden else 30)
            self.screen.blit(self._scaled(surf, key, (dw, dh), live), (x0, y0))
            in_scroll = (self.nav_mode in (NavMode.CANVAS_SCROLL, NavMode.HDE_SCROLL)
                         or (self._is_focus_on_canvas() and (self.cam_live or self._cam_reviewing())))
            col = (self._pulse_color(config.COLOR_HIGHLIGHT, 4.0, 0.35) if in_scroll
                   else config.COLOR_DIM)
            pygame.draw.rect(self.screen, col, (x0 - 3, y0 - 3, dw + 6, dh + 6), 2)
        elif self.view_fit and key[0] != 'clip':
            # Whole picture inside the circle; neighbours peek above/below
            scale = self._scale_for(w, h, True)
            dw, dh = int(w * scale), int(h * scale)
            x0, y0 = cx - dw // 2, cy - dh // 2
            if rec is not None and len(self.rx_images) > 1:
                for off in (-1, 1):
                    j = self.rx_index + off
                    if 0 <= j < len(self.rx_images):
                        nb = self.rx_images[j]
                        ns = self._scale_for(nb.w, nb.h, True)
                        nw, nh = int(nb.w * ns), int(nb.h * ns)
                        ns_surf = _tpic(pygame.transform.scale(nb.surface(), (nw, nh)))
                        ns_surf.set_alpha(70)
                        ny = y0 - nh - 14 if off < 0 else y0 + dh + 14
                        self.screen.blit(ns_surf, (cx - nw // 2, ny))
            self.screen.blit(self._scaled(surf, key, (dw, dh), live), (x0, y0))
            in_scroll = (self.nav_mode in (NavMode.CANVAS_SCROLL, NavMode.HDE_SCROLL)
                         or (self._is_focus_on_canvas() and (self.cam_live or self._cam_reviewing())))
            col = (self._pulse_color(config.COLOR_HIGHLIGHT, 4.0, 0.35) if in_scroll
                   else config.COLOR_DIM)
            pygame.draw.rect(self.screen, col, (x0 - 3, y0 - 3, dw + 6, dh + 6), 2)
        else:
            scale = self._scale_for(w, h, False)
            dw, dh = int(w * scale), int(h * scale)
            mx, my = self._pan_limits(w, h, scale)
            if live and self.auto_scroll and rec is not None:
                # follow the newest line while a picture paints in
                newest = int((rec.lines - getattr(self, '_view_top', 0)) * scale)
                self.pan_y = max(0, min(my, max(IMAGE_SHIFT_UP, newest - config.SCREEN_HEIGHT + 40)))
            self.pan_x = max(0, min(mx, self.pan_x))
            self.pan_y = max(0, min(my, self.pan_y))
            x0 = (config.SCREEN_WIDTH - dw) // 2 if mx == 0 else -self.pan_x
            y0 = (config.SCREEN_HEIGHT - dh) // 2 if my == 0 else -self.pan_y
            self.screen.blit(self._scaled(surf, key, (dw, dh), live), (x0, y0))

        # camera: the picture frame is picked -> SELECT snaps / retakes (Jase, 2026-12-02)
        if (self._is_focus_on_canvas() and self.nav_mode == NavMode.MENU
                and (self.cam_live or self._cam_reviewing()) and not self._rec_armed):
            col = self._pulse_color(config.COLOR_HIGHLIGHT, 4.0, 0.35)
            if key[0] == 'clip' and self.clip_size != 'fill' or (self.view_fit and key[0] != 'clip'):
                pass                        # rectangle views: their own frame lights below
            else:
                pygame.draw.circle(self.screen, col, (cx, cy), config.SCREEN_WIDTH // 2 - 4, 3)

        # Which picture / scroll position (shown while browsing)
        in_scroll = self.nav_mode in (NavMode.CANVAS_SCROLL, NavMode.HDE_SCROLL)
        if rec is not None and (in_scroll or len(self.rx_images) > 1) and not self.menu_hidden:
            label = f"{self.rx_index + 1}/{len(self.rx_images)}"
            if rec.partial:
                label += " PARTIAL"
            self._draw_shadow_text(label, cx, 36, self.font_small, config.COLOR_BRIGHT)
        if self.menu_hidden and text:
            if self.view_fit and key[0] != 'clip':
                self._draw_flat_text(text)      # picture is a box: straight lines
            else:
                self._draw_arc_text(text)

        # TX progress: now a curved bar inside the menu above the meter
        # (curved_menu.progress, set in _update_menu; Jase 2026-12-02)
        # (RX fill bar removed, Jase 2026-11-29)


    def _image_fx(self):
        """Scan bar, static and interference over pictures, unless
        Settings > EFFECTS ON IMAGES is off (Jase, 2026-11-29)."""
        if getattr(config, 'CRT_ON_IMAGES', True):
            self.crt.apply_all(self.screen)

    def _draw_shadow_text(self, text, x, y, font, color):
        s = font.render(text, True, color)
        sh = font.render(text, True, (0, 0, 0))
        r = s.get_rect(center=(x, y))
        for dx, dy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            self.screen.blit(sh, (r.x + dx, r.y + dy))
        self.screen.blit(s, r)

    # ─── ATTACHED TEXT ALONG THE ARC (HDE) ──────────────────────────────────

    MORE_MARK = '[...]'          # Jase, 2026-12-05: text runs on past 2 lines

    def _fit_two(self, text, fits):
        """At most 2 lines of text, words kept whole; fits(i, s) says whether
        s fits on line i. When the text runs on, line 2 ends with [...].
        Returns (lines, more)."""
        words = text.strip().replace('\n', ' \n ').split(' ')
        lines, cur, more = [], '', False
        for i, wd in enumerate(words):
            if wd == '\n':
                lines.append(cur)
                cur = ''
                if len(lines) == 2:
                    more = any(w.strip() for w in words[i + 1:])
                    break
                continue
            if not wd:
                continue
            t = (cur + ' ' + wd).strip()
            if cur and not fits(len(lines), t):
                lines.append(cur)
                cur = wd
                if len(lines) == 2:
                    more = True
                    cur = ''
                    break
            else:
                cur = t
        if cur and len(lines) < 2:
            lines.append(cur)
        if more:
            last = lines[1]
            while last and not fits(1, last + ' ' + self.MORE_MARK):
                cut = last.rsplit(' ', 1)
                last = cut[0] if len(cut) > 1 else last[:-1]
            lines[1] = (last + ' ' + self.MORE_MARK).strip()
        return lines, more

    ARC_RADII = (196, 220)       # 2 arc lines, first on the inner one
    ARC_CAPS = (36, 42)          # letters per arc line

    def _arc_two(self, text):
        return self._fit_two(text, lambda i, t: len(t) <= self.ARC_CAPS[min(i, 1)])[0]

    def _draw_flat_text(self, text, y=None):
        """Attached text over a picture shown as a box (Jase, 2026-12-05):
        2 straight lines near the bottom of the screen, [...] when it runs on."""
        y = config.SCREEN_HEIGHT - 92 if y is None else y
        widths = (330, 290)
        if _mtx is not None:
            mt = self.mt_arc
            lines, _ = self._fit_two(text, lambda i, t: mt.width(t) <= widths[min(i, 1)])
        else:
            mt = None
            lines, _ = self._fit_two(text, lambda i, t: self.font_arc.size(t)[0] <= widths[min(i, 1)])
        if not hasattr(self, '_flat_shadow'):
            self._flat_shadow = {}
        now = time.time()
        if text != getattr(self, '_flat_prev', None) and not text.startswith(getattr(self, '_flat_prev', '') or '\0'):
            self._flat_gen = getattr(self, '_flat_gen', 0) + 1
        if now - getattr(self, '_flat_last', 0) > 0.25:
            self._flat_gen = getattr(self, '_flat_gen', 0) + 1     # shown again: renders in again
        self._flat_prev = text
        self._flat_last = now
        cx = config.SCREEN_CENTER_X
        for i, line in enumerate(lines):
            if not line:
                continue
            ly = y + i * 24
            font = mt.font if mt is not None else self.font_arc
            sh = self._flat_shadow.get((line, id(font)))
            if sh is None:
                if len(self._flat_shadow) > 16:
                    self._flat_shadow.clear()
                sh = font.render(line, True, (0, 0, 0))
                self._flat_shadow[(line, id(font))] = sh
            r = sh.get_rect(center=(cx, ly))
            for dx, dy in ((2, 2), (3, 3), (2, 3), (3, 2), (-1, 1), (1, -1)):
                self.screen.blit(sh, (r.x + dx, r.y + dy))
            if mt is not None:
                lx = random.choice((-1, 1)) if random.random() < 0.008 else 0
                mt.draw(self.screen, line, cx + lx, ly, config.COLOR_HIGHLIGHT, line_index=i,
                        t0=self.arc_seen.t0(('flat', self._flat_gen, i), now), center=True, now=now)
            else:
                s = font.render(line, True, config.COLOR_HIGHLIGHT)
                self.screen.blit(s, s.get_rect(center=(cx, ly)))

    def _arc_text_pages(self, text):
        """Split text into pages of up to 3 arc lines (outer arc longest)."""
        words = text.replace('\n', ' \n ').split(' ')
        lines, cur = [], ''
        cap = [30, 36, 42]          # top (inner) arc is the shortest
        for wd in words:
            if wd == '\n':
                lines.append(cur.strip())
                cur = ''
                continue
            limit = cap[len(lines) % 3]
            if len(cur) + len(wd) + 1 > limit and cur:
                lines.append(cur.strip())
                cur = ''
            cur += wd + ' '
        if cur.strip():
            lines.append(cur.strip())
        return [lines[i:i + 3] for i in range(0, len(lines), 3)] or [[]]

    ARC_LETTER_DELAY = 0.035     # s between letters starting to appear
    ARC_LETTER_IN = 0.35         # s for one letter to distort into place

    def _arc_letters(self, line_list):
        """Pre-rendered letters (outlined, rotated to follow the arc) and
        their centres for one page of arc text."""
        if _mtx is not None:
            return self._arc_letters_menu(line_list)
        radii = self.ARC_RADII      # first line on the upper arc, read downward
        font = self.font_arc
        letters = []
        for li, line in enumerate(line_list):
            r = radii[li]
            widths = [font.size(c)[0] for c in line]
            total = sum(widths) + 1.5 * max(0, len(line) - 1)
            pos = -total / 2.0
            for ch, wch in zip(line, widths):
                mid = pos + wch / 2.0
                pos += wch + 1.5
                if ch == ' ':
                    continue
                ang = 270 + math.degrees(mid / r)
                a = math.radians(ang)
                x = config.SCREEN_CENTER_X + math.cos(a) * r
                y = config.SCREEN_CENTER_Y - math.sin(a) * r
                fill = font.render(ch, True, config.COLOR_HIGHLIGHT)
                shadow = font.render(ch, True, (0, 0, 0))
                g = pygame.Surface((fill.get_width() + 4, fill.get_height() + 4), pygame.SRCALPHA)
                for dx, dy in ((0, 0), (2, 0), (0, 2), (2, 2), (3, 3)):
                    g.blit(shadow, (dx, dy))
                g.blit(fill, (1, 1))
                g = pygame.transform.rotate(g, ang - 270)
                letters.append((g, (x, y)))
        return letters

    def _arc_letters_menu(self, line_list):
        """Main-menu style letters along the arc: dark outline + bright
        semi-transparent fill (pulsed per line at draw time), letter
        spacing like the main menu, plus a soft black shadow so the text
        stays readable over pictures. Returns (outline, fill, shadow,
        centre, line index) per letter."""
        radii = self.ARC_RADII      # first line on the upper arc, read downward
        mt = self.mt_arc
        sp = mt.spacing
        letters = []
        for li, line in enumerate(line_list):
            r = radii[li]
            # emoji are one unit each, drawn as retro glyphs (Jase, 2026-12-17)
            units = mt._units(line) if hasattr(mt, '_units') else list(line)
            widths = [mt._unit_w(c) if hasattr(mt, '_unit_w') else mt.char_w(c) for c in units]
            total = sum(widths) + sp * max(0, len(units) - 1)
            pos = -total / 2.0
            for ch, wch in zip(units, widths):
                mid = pos + wch / 2.0
                pos += wch + sp
                if ch == ' ':
                    continue
                ang = 270 + math.degrees(mid / r)
                a = math.radians(ang)
                x = config.SCREEN_CENTER_X + math.cos(a) * r
                y = config.SCREEN_CENTER_Y - math.sin(a) * r
                if isinstance(ch, tuple):          # a glyph: draw it from its code word
                    ch = ':' + ch[2] + ':'
                o_surf, f_surf = mt.surfaces(ch, config.COLOR_HIGHLIGHT)
                # shadow + outline baked into one surface (one blit), fill
                # separate so it can pulse
                sh = mt.composite(ch, (0, 0, 0), (0, 0, 0)) if ch.startswith(':') else mt.font.render(ch, True, (0, 0, 0))
                back = pygame.Surface((o_surf.get_width() + 3, o_surf.get_height() + 3), pygame.SRCALPHA)
                for dx, dy in ((2, 2), (3, 3), (2, 3), (3, 2), (4, 4)):
                    back.blit(sh, (dx, dy))
                back.blit(o_surf, (0, 0))
                fill = pygame.Surface(back.get_size(), pygame.SRCALPHA)
                fill.blit(f_surf, (0, 0))
                rot = ang - 270
                letters.append((pygame.transform.rotate(back, rot),
                                pygame.transform.rotate(fill, rot), (x, y), li))
        return letters

    def _draw_arc_text_menu(self, letters, page):
        """Draw arc letters like the main menu: pulse per line, and each
        line renders in once (sliding strips -> wobble + static -> clean).
        Text arriving letter by letter never restarts a line."""
        now = time.time()
        rnd = random.random
        for o, f, (x, y), li in letters:
            prog = (now - self.arc_seen.t0((self._arc_page_gen, li), now)) / _mtx.RENDER_IN_S
            if prog < 0:
                continue
            p = _mtx.pulse(li, now)
            fa = max(0, min(255, int(self.mt_arc.fill_alpha * p)))
            dx = dy = 0
            a = 255
            if prog < 0.3:
                ph = prog / 0.3
                m = int(19 * (1.0 - ph))
                dx = random.randint(-m, m) if m else 0
                a = min(255, int(255 * ph * 1.5))
                fa = int(fa * a / 255)
            elif prog < 0.7:
                ph = (prog - 0.3) / 0.4
                wob = int(4 * (1.0 - ph))
                dx = random.randint(-wob, wob) if wob else 0
                if rnd() < 0.5 * (1.0 - ph):
                    b = random.randint(120, 200)
                    sx = int(x) + random.randint(-6, 6)
                    sy = int(y) + random.randint(-6, 6)
                    if 0 <= sx < config.SCREEN_WIDTH and 0 <= sy < config.SCREEN_HEIGHT:
                        self.screen.set_at((sx, sy), _tc((b, int(b * 0.65), 0)))
            else:
                # clean: keep the slight 1 px jitter (Jase, 2026-11-29)
                if rnd() < 0.008:
                    dx = random.choice((-1, 1))
                if rnd() < 0.004:
                    dy = random.choice((-1, 1))
            c = (x + dx, y + dy)
            o.set_alpha(a)
            self.screen.blit(o, o.get_rect(center=c))
            f.set_alpha(fa)
            self.screen.blit(f, f.get_rect(center=c))

    def _draw_arc_text(self, text):
        """Attached text curved where the menu was (HDE). Letters simply
        appear (no distort-in, nothing restarts as more text arrives) and
        keep a slight 1 px jitter (Jase, 2026-11-29).
        2026-11-30 (Jase): drawn and animated like the main menu text."""
        # 2 lines at most, [...] when it runs on (Jase, 2026-12-05; was
        # 3-line pages flipping every 4 s). Read it all with VIEW TEXT.
        pages = [self._arc_two(text)]
        page = 0
        key = (text, page)
        if self._arc_text_key != key:
            self._arc_letters_cache = self._arc_letters(pages[page])
            self._arc_text_key = key
        if _mtx is not None:
            # a different message (not more of the same one) renders in again
            if not text.startswith(self._arc_prev_text):
                self.arc_seen.reset()
            self._arc_prev_text = text
            # each page flip renders in like a new main menu selection
            # (and so does showing the text again after it was hidden)
            if page != self._arc_page_shown or time.time() - self._arc_last_draw > 0.25:
                self._arc_page_shown = page
                self._arc_page_gen += 1
            self._arc_last_draw = time.time()
            self._draw_arc_text_menu(self._arc_letters_cache, page)
            if len(pages) > 1:
                tag = self.font_arc.render(f"{page + 1}/{len(pages)}", True, config.COLOR_DIM)
                self.screen.blit(tag, tag.get_rect(center=(config.SCREEN_CENTER_X, config.SCREEN_CENTER_Y + 150)))
            return
        for g, (x, y) in self._arc_letters_cache:
            dx = dy = 0
            if random.random() < 0.008:
                dx = random.choice((-1, 1))
            if random.random() < 0.004:
                dy = random.choice((-1, 1))
            g.set_alpha(255)
            self.screen.blit(g, g.get_rect(center=(x + dx, y + dy)))
        if len(pages) > 1:
            tag = self.font_arc.render(f"{page + 1}/{len(pages)}", True, config.COLOR_DIM)
            self.screen.blit(tag, tag.get_rect(center=(config.SCREEN_CENTER_X, config.SCREEN_CENTER_Y + 150)))

    # ─── FOCUS ──────────────────────────────────────────────────────────────

    def _num_focus_items(self):
        if self.menu_hidden:
            return 1
        return 2 + NUM_BUTTONS          # picture, buttons, mode box

    def _is_focus_on_canvas(self):
        return self.focus_index == FOCUS_CANVAS

    def _get_menu_button_index(self):
        if FOCUS_BTN_START <= self.focus_index < FOCUS_BTN_START + NUM_BUTTONS:
            return self.focus_index - FOCUS_BTN_START
        return -1

    # ─── DRAWING HELPERS ────────────────────────────────────────────────────

    def _draw_text_centered(self, text, y, font, color):
        s = font.render(text, True, color)
        r = s.get_rect(center=(config.SCREEN_CENTER_X, y))
        self.screen.blit(s, r)

    def _draw_text(self, text, x, y, font, color):
        s = font.render(text, True, color)
        self.screen.blit(s, (x, y))

    def _pulse_color(self, base_color, speed=2.0, amount=0.15):
        p = 1.0 - amount + amount * math.sin(self.pulse_time * speed)
        return tuple(max(0, min(255, int(c * p))) for c in base_color)

    # ─── BACKGROUND ─────────────────────────────────────────────────────────

    def _draw_crosshatch_background(self):
        """No background grid (Jase, 2026-11-28): the screen is already
        cleared to the theme background colour each frame."""
        return

    def _draw_scroll_glyph(self):
        """Draw scroll arrows at the 9 o'clock position"""
        if not self._has_view_content():
            return

        gx = config.SCROLL_GLYPH_X
        gy = config.SCROLL_GLYPH_Y
        sz = config.SCROLL_GLYPH_SIZE // 2
        in_scroll = self.nav_mode in (NavMode.CANVAS_SCROLL, NavMode.HDE_SCROLL)
        focused = self._is_focus_on_canvas()

        if in_scroll:
            color = self._pulse_color(config.COLOR_HIGHLIGHT, 4.0, 0.3)
        elif focused:
            color = self._pulse_color(config.COLOR_BRIGHT, 2.0, 0.2)
        else:
            color = config.COLOR_DIM

        up_pts = [(gx, gy - 14), (gx - sz, gy - 4), (gx + sz, gy - 4)]
        dn_pts = [(gx, gy + 14), (gx - sz, gy + 4), (gx + sz, gy + 4)]
        for pts in (up_pts, dn_pts):
            pygame.draw.polygon(self.screen, (0, 0, 0), [(x + 1, y + 1) for x, y in pts])
            pygame.draw.polygon(self.screen, color, pts)

    # ─── SCROLLING ──────────────────────────────────────────────────────────

    def _scroll(self, step):
        """Knob turn while browsing: pan inside the picture, and step to the
        previous/next whole picture once the edge is reached."""
        self.auto_scroll = False
        item = self._view_item()
        if item is None:
            return
        _, w, h, _, key = item
        if key[0] == 'clip' and self.clip_size != 'fill':
            self._step_image(step)
            return
        if not self.view_fit or key[0] == 'clip':
            mx, my = self._pan_limits(w, h, self._scale_for(w, h, False))
            if mx > 0:
                if (step < 0 and self.pan_x > 0) or (step > 0 and self.pan_x < mx):
                    self.pan_x = max(0, min(mx, self.pan_x + step * config.PAN_STEP))
                    return
            elif my > 0:
                if (step < 0 and self.pan_y > 0) or (step > 0 and self.pan_y < my):
                    self.pan_y = max(0, min(my, self.pan_y + step * config.PAN_STEP))
                    return
        self._step_image(step)

    def _step_image(self, step):
        if self._showing_tx() or not self.rx_images:
            return
        j = self.rx_index + step
        if 0 <= j < len(self.rx_images):
            self.rx_index = j
            # enter the new picture from the side we came from
            item = self._view_item()
            _, w, h, _, _ = item
            mx, my = self._pan_limits(w, h, self._scale_for(w, h, False))
            self.pan_x = 0 if step > 0 else mx
            self.pan_y = 0 if step > 0 else my
            self._flash_index = time.time()

    def _clip_on_screen(self):
        item = self._view_item()
        return item is not None and item[4][0] == 'clip'

    def _toggle_fit(self):
        if self._clip_on_screen():
            # clips: each press steps 256x192 -> full screen -> native (Jase, 2026-12-02)
            i = CLIP_SIZES.index(self.clip_size) if self.clip_size in CLIP_SIZES else 0
            self.clip_size = CLIP_SIZES[(i + 1) % len(CLIP_SIZES)]
            self._scaled_key = None
            if self.clip_size == 'fill':
                self._center_pan()
            return
        self.view_fit = not self.view_fit
        self._scaled_key = None
        if not self.view_fit:
            self._center_pan()

    def _update_menu(self):
        self.curved_menu.progress = (self.tx_progress if self.state == AppState.TRANSMITTING
                                     else None)
        # Inner row has two boxes (Jase, 2026-11-27): MODE and STATUS.
        # Box 0: mode. While receiving: the detected mode once an image is
        # coming in, otherwise the RX mode setting (e.g. AUTO). Otherwise the
        # TX mode setting.
        rec = self._current_rx()
        if self.mode_pick is not None:
            mode_text = self._mode_pick_list()[self.mode_pick['cand']]
        elif self._fs_rx is not None:
            mode_text = self._fs_rx.mode
        elif self.state == AppState.RECEIVING:
            if self.decoder.image_in_progress and self.rx_mode_name:
                mode_text = self.rx_mode_name
            else:
                mode_text = self.rx_modes[self.rx_mode_idx]
        elif self.view == 'rx' and rec is not None and not self._showing_tx():
            mode_text = rec.mode
        elif self._fs_mode():
            mode_text = self._fs_color_mode()     # FAST SCAN CLR / FAST SCAN B/W
        else:
            mode_text = self.tx_modes[self.tx_mode_idx]
        self.curved_menu.set_info(0, mode_text[:13])

        # Box 1: status. TEXT DET flashes when the picture on screen came
        # with a text (Jase, 2026-11-28); PARTIAL marks a picture that stopped
        # early.
        flash_on = int(self.pulse_time * 2.5) % 2 == 0
        viewing_rx = not self._showing_tx() and rec is not None
        if self._clip_tx is not None and self.state == AppState.TRANSMITTING:
            t0, dur = self._clip_tx
            self.tx_progress = min(1.0, (time.time() - t0) / max(1.0, dur))
        if self.cam_live:
            if self._rec_armed:
                el = (time.time() - self._rec_t0) if self._rec_t0 else 0.0
                status = f"REC {max(0.0, self.fs_set['length'] - el):.1f}"
            elif self._fs_mode():
                status = f"REC {self.fs_set['length']}S" if flash_on else "CAM"
            else:
                status = "SNAP" if flash_on else "CAM"
        elif self._cam_reviewing() and self._is_focus_on_canvas():
            status = "RETAKE" if flash_on else "READY"
        elif self._clip_note[0] and time.time() < self._clip_note[1]:
            status = self._clip_note[0] if flash_on else ""
        elif self._fs_rx is not None:
            status = f"CLIP {int(self._fs_rx.progress() * 100)}%"
        elif self.state == AppState.TRANSMITTING:
            if self._tx_sending_text:
                status = "TX TEXT"
            else:
                status = f"TX {int(self.tx_progress*100)}%"
        elif self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
            if self.camera_tx_active:
                status = f"TX {int(self.tx_progress*100)}%"
            else:
                status = "CAM"
        elif viewing_rx and rec.text and rec.done:
            status = "TEXT DET" if flash_on else ""
        elif self.state == AppState.RECEIVING:
            if getattr(self.audio_in, 'source', 'X') is None:
                # RX is on but no sound card / Bluetooth input yet (keeps looking)
                status = "NO AUDIO" if flash_on else "RX"
            elif self._text_window_open() and self._text_busy():
                status = "RX TEXT"
            elif viewing_rx and rec.partial:
                status = "PARTIAL"
            else:
                status = "RX"
        elif viewing_rx and rec.partial:
            status = "PARTIAL"
        elif self.tx_text and not self.tx_image_loaded:
            # text waiting for a picture to ride on (load one from GAL)
            status = "TEXT ATT" if flash_on else "NO IMAGE"
        elif self._showing_tx_clip():
            # estimated air time before TX (Jase, 2026-12-02)
            status = f"{int(round(fsx.send_seconds(self._fs_tx_spec())))} S"
        elif self._fs_mode() and self.view == 'tx' and self.tx_clip is None:
            status = "NO CLIP"
        elif self._showing_tx() and self.tx_text:
            status = "TEXT ATT" if flash_on else "READY"
        elif self._showing_tx():
            status = "READY"
        else:
            status = "IDLE"
        self.curved_menu.set_info(1, status)

        self.curved_menu.set_level(self.audio_level)

        waveform_raw = self.audio_in.waveform
        if np.max(np.abs(waveform_raw)) > 0:
            normalized = waveform_raw.astype(np.float32) / 32768.0
            if len(normalized) > 64:
                indices = np.linspace(0, len(normalized) - 1, 64).astype(int)
                normalized = normalized[indices]
        else:
            normalized = np.zeros(64, dtype=np.float32)
            if self.state not in (AppState.RECEIVING,):
                normalized += np.random.uniform(-0.02, 0.02, 64).astype(np.float32)
        self.curved_menu.set_waveform(normalized)

        # Sync selection based on state
        if self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
            self.curved_menu.selected_button = self.camera_btn_focus
        else:
            btn_idx = self._get_menu_button_index()
            self.curved_menu.selected_button = btn_idx if btn_idx >= 0 else -1
        on_box = (self.focus_index == FOCUS_MODEBOX and not self.menu_hidden
                  and self.state not in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL))
        self.curved_menu.selected_info = 0 if on_box else None

    def _get_button_states(self):
        if self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
            states = [False] * NUM_BUTTONS
            states[CAM_BTN_BW] = self.camera.bw_mode
            states[CAM_BTN_TX] = self.camera_tx_active
            states[CAM_BTN_MODE] = self.mode_pick is not None
            return states
        states = [False] * NUM_BUTTONS
        states[BTN_RX] = (self.state == AppState.RECEIVING)
        # sending: TX flashes, press it to stop (Jase 2026-12-04)
        states[BTN_TX] = (self.state == AppState.TRANSMITTING and int(time.time() * 3) % 2 == 0) or (
            self.submenu.active and getattr(self, '_submenu_owner', 'tx') == 'tx')
        states[BTN_MODE] = self.mode_pick is not None and self.mode_pick['kind'] == 'tx'
        return states

    def _get_button_disabled(self):
        if self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
            disabled = [False] * NUM_BUTTONS
            if self.state == AppState.CAMERA_LIVE:
                disabled[CAM_BTN_SAVE] = True
                disabled[CAM_BTN_TX] = True
            if self.camera_tx_active:
                disabled[CAM_BTN_CAPTURE] = True
                disabled[CAM_BTN_SAVE] = True
                disabled[CAM_BTN_TX] = True
                disabled[CAM_BTN_BACK] = True
            return disabled
        disabled = [False] * NUM_BUTTONS
        if self.state == AppState.RECEIVING:
            disabled[BTN_TX] = True
            disabled[BTN_GAL] = True
        elif self.state == AppState.TRANSMITTING:
            disabled[BTN_RX] = True
            disabled[BTN_SAV] = True
            disabled[BTN_GAL] = True
            disabled[BTN_HDE] = True
            disabled[BTN_CLR] = True
        if not self._has_view_content():
            disabled[BTN_SAV] = True
            disabled[BTN_CLR] = True
        if self._showing_tx_clip():
            disabled[BTN_SAV] = True      # sent clips are stored by themselves
        return disabled

    # ─── ACTIONS ────────────────────────────────────────────────────────────

    def _start_receive(self):
        if self.state == AppState.RECEIVING:
            self._stop_receive()
            return
        if self.state != AppState.IDLE:
            return

        # The loaded TX picture stays loaded (it persists until CLR); the
        # screen just switches to the received pictures.
        self.view = 'rx'
        self._reset_decoder()
        # Apply forced mode setting
        if self.rx_mode_idx == 0:
            self.decoder.force_mode = None
        else:
            mode_name = self.rx_modes[self.rx_mode_idx]
            if mode_name in RX_MODE_FROM_NAME:
                self.decoder.force_mode = RX_MODE_FROM_NAME[mode_name]

        self.rx_line_in_image = 0
        self.rx_mode_name = ""
        self._rx_cur = None
        self.auto_scroll = True
        self._close_text_window()
        if self.vis is not None:
            self.vis.reset()
            self._vis_base = self._abs_samples - self.vis.frames * self.vis.n
        self._std_pending = None
        self._hint_until = 0.0
        self.decoder.hint_mode = None

        if self.audio_in.running or self.audio_in.start():
            self.state = AppState.RECEIVING

    def _stop_receive(self):
        self.audio_in.stop()
        self._fs_finish()
        self._fs_pending = None
        self._finish_rx_image(partial_ok=True)
        self._close_text_window()
        self.state = AppState.IDLE
        self.auto_scroll = False  # Freeze viewport when RX stops

    def _reset_decoder(self):
        self.decoder.reset()
        self._held = []
        self._apply_rx_sharpness()
        self._apply_rx_timing()
        self._dec_base = self._abs_samples

    def _rx_setting(self, key):
        """Effective SSTV picture processing setting (ADV PICTURE PROC master switch applied)."""
        ms = (self.shared_state or {}).get('master_settings') or {}
        if str(ms.get('rx_adv_proc', 'on')).lower() == 'off':
            return RX_ADV_OFF[key]
        return str(ms.get(key, RX_DEFAULTS[key])).lower()

    def _apply_rx_timing(self):
        """Settings > RX TIMING: NEW = end-of-sync line reference + Robot 36 offset fix (-1.375 ms);
        OLD = detector moment + no offset, as before 2026-11-29."""
        d = self.decoder
        if not hasattr(d, 'sync_ref'):
            return
        if self._rx_setting('rx_timing') == 'old':
            d.sync_ref = 'detector'; d.r36_offset_ms = 0.0
        else:
            d.sync_ref = 'end'; d.r36_offset_ms = -1.375

    def _apply_rx_color(self, rec):
        """Settings > RX COLOR = CLEAN: redo a finished Robot 36 picture with
        robot36_color_cleanup (better colour, less colour noise). RAW = as received.
        Any failure keeps the raw picture."""
        try:
            if self._rx_setting('rx_color') != 'clean':
                return
            if robot36_color_cleanup is None or rec.mode != 'Robot 36' or not rec.r36_lines:
                return
            t0 = time.time()
            lines = rec.r36_lines
            if robot36_chroma_align is not None:
                try:
                    lines, lag, applied, q = robot36_chroma_align(lines)
                    print(f"[RX] colour align: {lag:+.1f} px {'applied' if applied else 'not applied'} "
                          f"(clarity {q:.1f}, {time.time() - t0:.2f}s)")
                except Exception as e:
                    lines = rec.r36_lines
                    print(f"[RX] colour align failed, not applied: {e}")
            rows = robot36_color_cleanup(lines)
            crop = config.RX_RIGHT_CROP
            n = 0
            for y, row in rows.items():
                y_store = y + rec.y_offset
                # only lines the picture kept (trailing lines after the signal
                # stopped may have been trimmed)
                if not (0 <= y_store < rec.h) or y_store >= rec.lines:
                    continue
                w = len(row)
                line_data = row
                if crop > 0 and w > crop * 2:
                    cropped = line_data[:w - crop]
                    indices = np.linspace(0, len(cropped) - 1, w).astype(int)
                    line_data = cropped[indices]
                rec.set_line(y_store, line_data)
                n += 1
            print(f"[RX] Colour cleanup: {n} lines in {time.time() - t0:.2f}s")
        except Exception as e:
            print(f"[RX] Colour cleanup failed, keeping raw picture: {e}")

    def _apply_rx_sharpness(self):
        """Settings > RX SHARPNESS -> decoder pixel smoothing (live, no restart)."""
        shift = RX_SHARPNESS_SHIFT.get(self._rx_setting('rx_sharpness'), 2)
        if hasattr(self.decoder, 'pixel_smooth_shift'):
            self.decoder.pixel_smooth_shift = shift

    def _line_offset(self, mode):
        """The decoder needs a few lines to lock on, and calls the line it
        locked on 'line 0'. When we heard the VIS header we know where the
        real first line started, so the picture can be put in its right place
        (top lines left black instead of the bottom being cut off)."""
        line0 = self._vis_line0_abs
        if line0 is None:
            return 0
        m = self.decoder.modes[self.decoder.decode_mode]
        spl = m.samples_per_line / float(self.decoder.scale)
        conf = self._dec_base + self.decoder.confirmed_sync_sample
        k = (conf - line0) / spl if spl > 0 else -1
        self._vis_line0_abs = None
        if not (0 <= k < 14):
            return 0
        per_sync = 2 if mode.upper().startswith('PD') else 1
        return int(round(k)) * per_sync

    def _new_rx_image(self, mode, w, h):
        rec = RxImage(mode, w, h)
        rec.y_offset = self._line_offset(mode)
        # The decoder starts a new r36_lines dict for each picture; keep this
        # picture's one, since the next picture may already have started by
        # the time this one is finished.
        rec.r36_lines = getattr(self.decoder, 'r36_lines', None)
        if rec.y_offset:
            print(f"[RX] VIS timing: first decoded line is line {rec.y_offset}")
        self.rx_images.append(rec)
        if len(self.rx_images) > config.RX_MAX_IMAGES:
            self.rx_images.pop(0)
        self._rx_cur = rec
        self._close_text_window()
        # live receives open full screen and follow the newest line, unless
        # the user is browsing older pictures right now
        if self.nav_mode == NavMode.MENU or self.nav_mode == NavMode.HDE_SCROLL and self.auto_scroll:
            self.rx_index = len(self.rx_images) - 1
            self.view_fit = self._std_rect()
            self.auto_scroll = True
            self._center_pan()
        print(f"[RX] New image: mode={mode} {w}x{h} (#{len(self.rx_images)})")
        return rec

    def _finish_rx_image(self, partial_ok=True, forced=False):
        rec = self._rx_cur
        if rec is None:
            return
        self._rx_cur = None
        rec.done = True
        if rec.lines < rec.h * 0.97 and rec.unsynced:
            # drop the trailing lines decoded after the signal stopped
            keep = min(rec.unsynced)
            rec.arr[keep:] = 0
            rec.lines = keep
        rec.partial = rec.lines < rec.h * 0.97
        if not rec.partial:
            self._hint_until = 0.0          # whole: its header is used up
            self.decoder.hint_mode = None
        if rec.lines >= 8:
            self._apply_rx_color(rec)
        if rec.lines < 8:
            # a few stray lines (noise trigger) - not worth keeping as a picture
            try:
                self.rx_images.remove(rec)
            except ValueError:
                pass
            self.rx_index = min(self.rx_index, len(self.rx_images) - 1)
            return
        rec.version += 1
        print(f"[RX] Image done: {rec.lines}/{rec.h} lines"
              f"{' PARTIAL' if rec.partial else ''}{' (timeout)' if forced else ''}")
        # listen for a text sent right after the picture
        self._open_text_window(rec)

    def _process_rx_audio(self):
        pre = getattr(self, '_prebuf', None)
        if pre is not None:
            # Audio Teletype heard before it switched over: several seconds, fed
            # in small pieces like live audio. In one piece the VIS header is
            # further back than the header detector and the 2 s ring look
            # (2026-12-23).
            self._prebuf = None
            step = config.SAMPLE_RATE // 10
            for i in range(0, len(pre), step):
                self._process_rx_samples(pre[i:i + step], None)
        samples = self.audio_in.get_samples()
        self._process_rx_samples(samples, self.audio_in.last_raw)

    def _process_rx_samples(self, samples, raw):
        """raw: unfiltered samples, only while a clip with SOUND comes in."""
        if raw is not None and samples is not None and len(raw) != len(samples):
            raw = np.concatenate((np.zeros(len(samples) - len(raw), np.int16), raw))
        now = time.time()
        if samples is None or len(samples) == 0:
            self._check_rx_timeout(now)
            return

        self.audio_level = min(1.0, np.max(np.abs(samples)) / 16000.0)

        if self.vis is not None and self.vis.process(samples):
            self._last_vis = now
            self._vis_line0_abs = self._vis_base + self.vis.line0_sample
            self._fs_pending = self._vis_line0_abs
            self._std_pending = self._vis_line0_abs
            print("[RX] VIS header heard")
        self._abs_samples += len(samples)

        # FAST SCAN: an ID tone with our code takes over until the clip is in
        was_on = self._fs_rx is not None
        self._fs_check_vis(samples)
        self._read_header_mode(now)
        if self._fs_rx is None:
            if getattr(self.decoder, 'image_in_progress', False):
                # a standard SSTV picture is coming in: no clip can be (saves CPU)
                if self._fs_join._n:
                    self._fs_join.reset()
            else:
                self._fs_join_feed(samples)
        if self._fs_rx is not None:
            if was_on:
                self._fs_feed(samples, raw)  # (a clip that just started was fed from the ring)
            elif self._fs_rx.dec.done:
                self._fs_finish()
            return

        # Text after a picture (all three text modes, only for a while)
        if self._text_window_open():
            self._feed_text_decoders(samples, now)

        # PERF: decode the whole chunk at once (vectorized front end)
        result = self.decoder.process_block(samples)
        # (_vis_line0_abs is set while a header's picture hasn't started yet)
        suppress = (self._text_window_open() and self._text_busy()
                    and (self._vis_line0_abs is None or now - self._last_vis > 10))
        if suppress and result:
            # text tones can look like SSTV sync pulses; while a text is being
            # decoded, only a real VIS header may start a new picture
            if self.decoder.image_in_progress or self._held:
                self._reset_decoder()
            result = []
        elif self._held or (self._rx_cur is None and self._vis_line0_abs is None
                            and self._text_window_open()):
            result = self._hold_back(result)
        for r in result:
            if r['complete']:
                print(f"[RX] Decoder says image complete")
                self._finish_rx_image()
            elif r['line_rgb'] is not None:
                y_in_image = r['y']
                w = r['width']
                h = r['height']
                self.rx_width = w
                self.rx_height = h
                self.rx_mode_name = r['mode']
                self.rx_line_in_image = y_in_image

                rec = self._rx_cur
                if (rec is None or rec.mode != r['mode'] or rec.w != w or rec.h != h
                        or (y_in_image < 3 and rec.lines > 10)):
                    if rec is not None:
                        self._finish_rx_image()
                    rec = self._new_rx_image(r['mode'], w, h)
                y_store = y_in_image + rec.y_offset
                if not (0 <= y_store < rec.h):
                    if y_store >= rec.h:
                        # all of this mode's lines are in: picture complete
                        self._reset_decoder()
                        self._finish_rx_image()
                        break
                    continue

                line_data = r['line_rgb'][:w]
                crop = config.RX_RIGHT_CROP
                if crop > 0 and w > crop * 2:
                    cropped = line_data[:w - crop]
                    indices = np.linspace(0, len(cropped) - 1, w).astype(int)
                    line_data = cropped[indices]
                rec.set_line(y_store, line_data)
                rec.t_last = now
                # remember lines decoded long after the last good sync pulse
                # (signal gone): trimmed if the picture ends early
                m = self.decoder.modes[self.decoder.decode_mode]
                spl = m.samples_per_line / float(self.decoder.scale)
                if r.get('sample', 0) - getattr(self.decoder, 'last_good_sync', 0) > 1.5 * spl:
                    rec.unsynced.add(y_store)
                else:
                    rec.unsynced.clear()
                if y_store >= rec.h - 1:
                    self._reset_decoder()
                    self._finish_rx_image()
                    break

                if y_in_image % 50 == 0:
                    print(f"[RX] line={y_in_image}")
        self._check_rx_timeout(now)

    def _hold_back(self, result):
        """The tones of a text can look like a picture before the text decoder
        has recognised the text (2026-12-23). While a text may follow a
        picture, a new one with no VIS header is held back until RX_HOLD_LINES
        lines (slow modes: RX_HOLD_S seconds) are in and its sync pulses are
        still there; then all its lines are shown. If it turns out to be a
        text, nothing of it was shown and the text window stays open.
        Returns the results to use now."""
        for i, r in enumerate(result):
            if r['complete']:
                self._held = []         # stopped before it was believed
                return self._hold_back(result[i + 1:])
            self._held.append(r)
        if not self._held:
            return []
        waiting = self._text_window_open() and self._vis_line0_abs is None
        held_s = (self.decoder.sample_number - self.decoder.confirmed_sync_sample) / config.SAMPLE_RATE
        if waiting and len(self._held) < config.RX_HOLD_LINES and held_s < config.RX_HOLD_S:
            return []
        spl = self.decoder.mean_samples_per_line / float(self.decoder.scale)
        if self.decoder.sample_number - self.decoder.last_good_sync > 1.5 * spl:
            if not waiting:
                self._reset_decoder()   # no sync pulses: it was no picture
            return []
        held, self._held = self._held, []
        return held

    def _check_rx_timeout(self, now):
        """Close a picture whose audio stopped early (tagged PARTIAL)."""
        rec = self._rx_cur
        if rec is None or rec.lines == 0:
            return
        line_t = (rec.t_last - rec.t_start) / max(1, rec.lines)
        limit = max(config.RX_SILENCE_TIMEOUT, 8 * line_t)
        if now - rec.t_last > limit:
            self._reset_decoder()
            self._finish_rx_image(forced=True)

    # ─── TEXT AFTER A PICTURE ───────────────────────────────────────────────

    def _open_text_window(self, rec):
        if tty_modem is None:
            return
        try:
            if self._worker is None:
                # all three text modes, decoded on another CPU core
                self._worker = tty_modem.DecoderWorker(tty_modem.MODE_NAMES, config.SAMPLE_RATE)
            else:
                self._worker.reset()
                self._worker.poll()
        except Exception as e:
            print(f"[RX] text decoder unavailable: {e}")
            return
        self._txt_target = rec
        self._txt_until = time.time() + config.RX_TEXT_WAIT
        self._txt_parts = {}

    def _close_text_window(self):
        if self._txt_target is not None and self._txt_target.text:
            try:
                tty_store.log_received(self._txt_target.text, self._txt_target.text_mode,
                                       f"after SSTV {self._txt_target.mode}")
                tty_store.save_message(self._txt_target.text, source='sstv rx')
            except Exception as e:
                print(f"[RX] text save error: {e}")
        self._txt_target = None
        self._txt_until = 0

    def _text_window_open(self):
        return self._txt_target is not None and time.time() < self._txt_until

    def _text_busy(self):
        return self._worker is not None and self._worker.busy

    def _feed_text_decoders(self, samples, now):
        self._worker.feed(samples)
        for name, txt in self._worker.poll():
            rec = self._txt_target
            if rec is None:
                break
            # keep the first mode that produced text
            if rec.text_mode and rec.text_mode != name:
                continue
            rec.text_mode = name
            rec.text = tty_modem_clean(rec.text + txt)
            rec.version += 1
            print(f"[RX] text ({name}): {txt!r}")
        if self._text_busy():
            self._txt_until = max(self._txt_until, now + 6.0)
        if now >= self._txt_until:
            self._close_text_window()

    # ─── TRANSMIT ───────────────────────────────────────────────────────────

    def _start_transmit(self):
        """Transmit image currently loaded (with its attached text, if any)"""
        if self.state == AppState.TRANSMITTING:
            return
        if self.cam_live:
            self._cam_close()
        self._stop_clip_sound()
        if self._fs_mode():
            if self.tx_clip is not None and self.state == AppState.IDLE:
                self._do_clip_transmit()
            return
        if not self.tx_image_loaded or self.tx_image_arr is None:
            return
        self.view = 'tx'

        existing_audio = self._get_tx_audio_path()
        if existing_audio and existing_audio.is_file():
            self._show_confirm(
                "OVERRIDE AUDIO?",
                lambda: self._do_transmit(encode_fresh=True),
                lambda: self._do_transmit(encode_fresh=False),
            )
        else:
            self._do_transmit(encode_fresh=True)

    def _open_gallery(self):
        """Open gallery for image selection"""
        if self.state in (AppState.TRANSMITTING, AppState.RECEIVING):
            return
        self._enter_gallery()

    def _get_tx_audio_path(self):
        """Get expected audio path for current TX image + mode."""
        if not self.tx_image_folder or not self.tx_image_stem:
            return None
        mode_name = self.tx_modes[self.tx_mode_idx]
        audio_dir = self.gallery_audio_dir / self.tx_image_folder
        audio_filename = f"{self.tx_image_stem}_{mode_name.replace(' ', '_')}{self._tx_process_tag()}.wav"
        return audio_dir / audio_filename

    def _text_burst(self):
        """Audio for the attached text (sent after the picture), at the SSTV rate."""
        if not self.tx_text or tty_modem is None:
            return None
        try:
            m = tty_modem.make_modem(tty_store.get_mode())
            try:   # emoji go on the air as ASCII (:) <3 :PIZZA:), Jase 2026-12-17
                from atlas_mini.common.glyphs import to_air as _to_air
                air = _to_air(self.tx_text)
            except Exception:
                air = self.tx_text
            a = tty_modem.loud(m.encode(air))
            a = tty_modem.resample(a, tty_modem.FS, config.SAMPLE_RATE)
            gap = np.zeros(int(config.SAMPLE_RATE * config.TX_TEXT_GAP), dtype=np.float32)
            tail = np.zeros(int(config.SAMPLE_RATE * 0.3), dtype=np.float32)
            out = np.concatenate((gap, a * 32767.0, tail))
            print(f"[TX] text burst: {m.name}, {len(a) / config.SAMPLE_RATE:.1f}s")
            return np.clip(out, -32767, 32767).astype(np.int16)
        except Exception as e:
            print(f"[TX] text encode error: {e}")
            return None

    def _abort_tx(self):
        """Stop a transmission now (TX pressed while it flashes, or Back)."""
        if self.state != AppState.TRANSMITTING:
            return
        self._tx_aborted = True
        try:
            self.encoder.abort()
        except Exception:
            pass
        self.audio_out.stop()
        print("[TX] stopped")

    def _do_transmit(self, encode_fresh=True):
        """Transmit the loaded TX image, then its text (if attached)."""
        if self.tx_image_arr is None:
            return

        mode_name = self.tx_modes[self.tx_mode_idx]
        audio_path = self._get_tx_audio_path()
        self._tx_sending_text = False
        self._tx_aborted = False
        self.state = AppState.TRANSMITTING
        self.tx_progress = 0.0
        self.rx_mode_name = f"TX:{mode_name}"
        use_cached = (not encode_fresh and audio_path and audio_path.is_file())
        mode = TX_MODE_FROM_NAME[mode_name]
        # same crop + B/W + ENHANCE as the preview (the encoder's own crop is then a no-op)
        p_ = self.encoder._get_mode_params(mode)
        img_arr = np.ascontiguousarray(self._tx_process(
            crop_to_aspect(self.tx_image_arr, p_['width'] / float(p_['height']))))
        save_audio = (not use_cached and self.tx_image_folder is not None
                      and self.tx_image_stem is not None)
        if save_audio:
            audio_dir = self.gallery_audio_dir / self.tx_image_folder
            audio_dir.mkdir(parents=True, exist_ok=True)

        def _tx_thread():
            try:
                if use_cached:
                    samples = load_wav_samples(str(audio_path), config.SAMPLE_RATE)
                    print(f"[TX] Using saved audio: {audio_path}")
                else:
                    def progress(row, total):
                        self.tx_progress = row / max(1, total)
                    samples = self.encoder.encode(img_arr, mode, progress_callback=progress)
                if samples is None or self._tx_aborted:
                    return
                text = self._text_burst()
                self.tx_progress = 1.0
                self.audio_out.play(samples, blocking=True)
                if self._tx_aborted:
                    return          # stopped part way: not marked as sent
                self.tx_sent = True
                if self.tx_image_path:
                    p_ = Path(self.tx_image_path)
                    self._mark_sent(p_.parent.name, p_.name)
                if save_audio:
                    save_wav_samples(samples, str(audio_path), config.SAMPLE_RATE)
                    print(f"[TX] Audio saved: {audio_path}")
                if text is not None and self.state == AppState.TRANSMITTING and not self._tx_aborted:
                    self._tx_sending_text = True
                    self.audio_out.play(text, blocking=True)
            except Exception as e:
                print(f"[TX] Error: {e}")
            finally:
                self._tx_sending_text = False
                self.state = AppState.IDLE
                self.tx_progress = 0.0

        self.tx_thread = threading.Thread(target=_tx_thread, daemon=True)
        self.tx_thread.start()

    # ─── FAST SCAN CLIPS (Jase, 2026-12-02) ─────────────────────────────────

    def _note_clip(self, text, secs=3.0):
        self._clip_note = (text, time.time() + secs)

    def _record_clip(self):
        """RECORD CLIP: opens the camera preview; SELECT starts 5 s of recording
        (Jase, 2026-12-02), shrunk to the clip size as it comes in (the camera
        video itself is never kept). No camera: the stored test clip."""
        if self.state != AppState.IDLE:
            return
        self.curved_menu.set_buttons(config.MAIN_BUTTONS)
        if self.camera.available and self.camera.start_preview():
            self._rec_frames = []
            self._rec_t0 = 0.0          # starts with the first camera frame
            self._rec_next = 0.0
            self._rec_armed = False     # preview only until SELECT
            self.menu_hidden = True
            self.state = AppState.CLIP_REC
            print("[CLIP] preview (SELECT to record)")
            return
        path = self.program_dir / config.FASTSCAN_TEST_CLIP
        try:
            self.tx_clip = Clip(fsx.load_gif(path), self._fs_color_mode())
            self.view = 'tx'
            self._note_clip("NO CAMERA")
            print("[CLIP] no camera: test clip loaded")
        except Exception as e:
            self._note_clip("NO CAMERA")
            print(f"[CLIP] no camera and no test clip: {e}")

    def _rec_tick(self):
        """Grab camera frames at 10 fps while recording."""
        self.camera.update_preview()
        frame = self.camera.preview_frame
        now = time.time()
        if frame is None:
            if self._rec_t0 == 0.0 and not hasattr(self, '_rec_wait'):
                self._rec_wait = now
            if now - getattr(self, '_rec_wait', now) > 4.0:
                self._end_record(cancel=True)
                self._note_clip("NO CAMERA")
            return
        if not getattr(self, '_rec_armed', True):
            return                      # preview: waiting for SELECT
        if self._rec_t0 == 0.0:
            self._rec_t0 = now
            self._rec_next = now
        if now >= self._rec_next and len(self._rec_frames) < fsx.N_FRAMES:
            self._rec_frames.append(fsx.shrink(frame, fsx.MODE_CLR))   # colour kept; B/W greys on send
            self._rec_next += 1.0 / fsx.CLIP_FPS
        if len(self._rec_frames) >= fsx.N_FRAMES or now - self._rec_t0 > config.CLIP_SECONDS + 1.0:
            self._end_record()

    def _end_record(self, cancel=False):
        self.camera.stop_preview()
        if hasattr(self, '_rec_wait'):
            del self._rec_wait
        self.state = AppState.IDLE
        self.menu_hidden = False
        self.nav_mode = NavMode.MENU
        self.curved_menu.replay_plotter()
        if cancel or not self._rec_frames:
            self._rec_frames = []
            print("[CLIP] recording cancelled")
            return
        self.tx_clip = Clip(fsx.fit_frames(self._rec_frames, fsx.MODE_CLR),
                            self._fs_color_mode())
        self._rec_frames = []
        self.view = 'tx'
        print(f"[CLIP] recorded {len(self.tx_clip.frames)} frames")

    def _draw_clip_rec(self):
        frame = self.camera.get_preview_rgb()
        if frame is not None:
            if self._fs_mode() and self._fs_color_mode() == fsx.MODE_BW:
                frame = _grey(frame)
            # show exactly the part the clip keeps
            y0, y1, x0, x1 = fsx.clip_crop(*frame.shape[:2])
            frame = frame[y0:y1, x0:x1]
            fh, fw = frame.shape[:2]
            sc = max(config.SCREEN_WIDTH / float(fw), config.SCREEN_HEIGHT / float(fh))
            sw, sh = int(math.ceil(fw * sc)), int(math.ceil(fh * sc))
            surf = pygame.surfarray.make_surface(np.transpose(_tarr(frame), (1, 0, 2)))
            surf = pygame.transform.scale(surf, (sw, sh))
            self.screen.blit(surf, ((config.SCREEN_WIDTH - sw) // 2, (config.SCREEN_HEIGHT - sh) // 2))
        el = (time.time() - self._rec_t0) if self._rec_t0 else 0.0
        left = max(0.0, config.CLIP_SECONDS - el)
        armed = getattr(self, '_rec_armed', True)
        if not armed:
            title = "PRESS TO REC"
        else:
            title = f"REC {left:.1f}" if self._rec_t0 else "REC"
        self._draw_text_centered(title, config.CAMERA_TITLE_Y + 1, self.font_title, (0, 0, 0))
        col = (config.COLOR_BRIGHT if (not armed or int(time.time() * 2) % 2 == 0)
               else config.COLOR_DIM)
        self._draw_text_centered(title, config.CAMERA_TITLE_Y, self.font_title, col)
        bar = int(config.SCREEN_WIDTH * 0.6 * min(1.0, len(self._rec_frames) / float(fsx.N_FRAMES)))
        pygame.draw.rect(self.screen, config.COLOR_TEXT,
                         ((config.SCREEN_WIDTH - int(config.SCREEN_WIDTH * 0.6)) // 2,
                          config.CAMERA_TITLE_Y + 18, bar, 3))
        self.crt.apply_all(self.screen)

    # ─── CAMERA IN THE MAIN SCREEN (Jase, 2026-12-02) ────────────────────
    # GAL > CAMERA or TX > CAMERA: the picture area shows the live camera,
    # cropped the way the current MODE will send it. SELECT on the picture
    # snaps a still (SSTV modes) or records the 5 s clip (FAST SCAN). After
    # that the normal buttons apply: SAV, TX > TRANSMIT; TX > CAMERA retakes.
    # TX > COLOR / B/W is the old camera screen's B/W switch. BACK leaves.

    def _cam_open(self):
        if self.state not in (AppState.IDLE, AppState.GALLERY, AppState.FOLDER_BROWSER,
                              AppState.CLIP_BROWSER):
            return
        self.submenu.close()
        self.state = AppState.IDLE
        self.curved_menu.set_buttons(config.MAIN_BUTTONS)
        self.curved_menu.transparent_bg = False
        self.menu_hidden = False
        self.nav_mode = NavMode.MENU
        self.view = 'tx'
        self.curved_menu.replay_plotter()
        self._sync_shutter(opening=True)    # (the camera takes a moment to start)
        if self.camera.available and self.camera.start_preview():
            self.camera.bw_mode = self.cam_bw
            self.cam_live = True
            self.cam_review = False
            self._rec_frames = []
            self._rec_t0 = self._rec_next = 0.0
            self._rec_armed = False
            self._cam_wait = time.time()
            self.view_fit = self._std_rect()
            self.pan_x = self.pan_y = 0
            self.focus_index = FOCUS_CANVAS
            self._scaled_key = None
            self._stop_clip_sound()
            if self._fs_mode() and self.fs_set['sound']:
                self._rec_audio_start()
            print("[CAMERA] live (SELECT on the picture to capture)")
            return
        if self._fs_mode():
            # no camera: the stored test clip, as RECORD CLIP did
            try:
                self.tx_clip = Clip(fsx.load_gif(self.program_dir / config.FASTSCAN_TEST_CLIP),
                                    self._fs_color_mode())
                print("[CLIP] no camera: test clip loaded")
            except Exception as e:
                print(f"[CLIP] no camera and no test clip: {e}")
        self._note_clip("NO CAMERA")

    def _cam_reviewing(self):
        """A camera still is on the TX side (picture modes): SELECT on it retakes."""
        return (self.cam_review and not self.cam_live and self.view == 'tx' and not self._fs_mode()
                and self.tx_image_loaded and self.tx_image_path is None
                and self.state in (AppState.IDLE,))

    def _cam_close(self):
        if not self.cam_live:
            return
        self.camera.stop_preview()
        self.cam_live = False
        self._rec_armed = False
        self._rec_frames = []
        self._rec_sound = []
        self._rec_audio_stop()
        self._scaled_key = None
        self.pan_x = self.pan_y = 0

    # SOUND (FAST SCAN settings): the clip's own sound comes from the audio
    # input (sound card / Bluetooth), unfiltered, while the camera records
    def _rec_audio_start(self):
        ai = self.audio_in
        ai.raw_tap = True
        if not ai.running:
            if ai.start():
                self._rec_audio_own = True
        ai.get_samples()

    def _rec_audio_stop(self):
        ai = self.audio_in
        if self._rec_audio_own:
            ai.stop()
            self._rec_audio_own = False
        if self._fs_rx is None:
            ai.raw_tap = False

    def _rec_audio_poll(self, keep):
        ai = self.audio_in
        if not ai.raw_tap or not ai.running:
            return
        x = ai.get_samples()
        if keep and x is not None:
            raw = ai.last_raw
            self._rec_sound.append(raw if raw is not None else np.zeros(len(x), np.int16))

    def _cam_frame(self):
        """Live frame cropped the way the current mode sends it."""
        f = self.camera.preview_frame
        if f is None:
            return None
        mode = self.tx_modes[self.tx_mode_idx]
        if fsx.is_fastscan(mode):
            # FAST SCAN: the clip itself (its size and colour), shown in the
            # clip's view (256x192 by default) (Jase, 2026-12-02)
            sp = self._fs_spec()
            f = fsx.shrink(f, sp.mode, sp.size)
        else:
            if self.cam_bw:
                f = _grey(f)
            p = self.encoder._get_mode_params(TX_MODE_FROM_NAME[mode])
            f = crop_to_aspect(f, p['width'] / float(p['height']))
        return np.ascontiguousarray(f)

    def _cam_tick(self):
        self.camera.update_preview()
        now = time.time()
        if self.camera.preview_frame is None:
            if now - self._cam_wait > 4.0:
                self._cam_close()
                self._note_clip("NO CAMERA")
            return
        self._cam_wait = now
        self._cam_seq += 1
        self._center_pan()                  # live view stays centred (mode may change its crop)
        self._rec_audio_poll(self._rec_armed)
        if not self._rec_armed:
            return
        # every new camera frame, time-stamped; the clip then takes the frame
        # nearest each 1/fps step (the camera can't always keep up with SMOOTH)
        sp = self._fs_spec(mode=fsx.MODE_CLR)        # colour kept; B/W greys on send
        f = self.camera.preview_frame
        if self._rec_t0 == 0.0:
            self._rec_t0 = now
            self._rec_last = None
        if f is not self._rec_last:
            self._rec_last = f
            self._rec_frames.append((now - self._rec_t0, fsx.shrink(f, fsx.MODE_CLR, sp.size)))
        stop_early = getattr(self, '_rec_stop', False) and len(self._rec_frames) > 0
        if now - self._rec_t0 >= sp.length or stop_early:
            if stop_early and now - self._rec_t0 < sp.length:
                # SELECT again: stop now and keep all of it (Jase 2026-12-04):
                # the clip goes out as exactly the frames recorded, no padding
                sp = sp.replace(frames=max(1, int(math.ceil((now - self._rec_t0) * sp.fps - 1e-6))))
            self._rec_stop = False
            got = self._rec_frames
            sound = None
            if self._rec_sound:
                self._rec_audio_poll(True)
                # cleaned once here (rumble, hiss between words, level); nothing
                # boosts it again later (roar fix, 2026-12-05)
                sound = fsx.clean_voice(fsx.fit_sound(np.concatenate(self._rec_sound), sp))
            self._cam_close()
            ts = np.array([t for t, _ in got])
            frames = [got[int(np.argmin(np.abs(ts - k / float(sp.fps))))][1] for k in range(sp.n_frames)]
            self.tx_clip = Clip(frames, self._fs_color_mode(), fps=sp.fps, sound=sound)
            self.view = 'tx'
            if not self.menu_hidden:
                self.focus_index = FOCUS_BTN_START + BTN_TX   # cursor on TX (Jase, 2026-12-06)
            print(f"[CLIP] recorded {sp}: {len(got)} camera frames -> {len(frames)}"
                  f"{', sound %.1f s' % (len(sound) / float(fsx.FS)) if sound is not None else ''}")

    def _cam_select(self):
        """SELECT on the live picture."""
        if self._fs_mode():
            if self._rec_armed:
                self._rec_stop = True            # SELECT again: stop early, keep it
                return
            if not self._rec_armed:
                self._rec_stop = False
                self._rec_frames = []
                self._rec_sound = []
                self._rec_t0 = 0.0
                if self.fs_set['sound']:
                    self._rec_audio_start()      # (SOUND switched on after the camera opened)
                self._rec_armed = True
                print(f"[CLIP] recording {self._fs_spec()}")
            return
        if not self.camera.capture_still():
            self._note_clip("CAM ERROR")
            return
        rgb = self.camera.still_frame
        self.camera.clear_still()
        self._cam_close()
        if rgb is None:
            return
        # colour kept: B/W (settings menu) is applied to what is shown and sent
        hidden = self.menu_hidden
        self._load_image_to_canvas(image_array=rgb, from_camera=True)
        if hidden:
            self.menu_hidden = True         # HDE'd: stay on the picture (SELECT = retake)
        self._cam_rgb = rgb                 # colour original, for COLOR / B/W
        self.cam_review = True              # SELECT on the picture = retake (Jase, 2026-12-02)
        # cursor goes to TX; going back to the picture to retake is the
        # user's choice (Jase, 2026-12-06). HDE'd: stays on the picture.
        self.focus_index = FOCUS_CANVAS if self.menu_hidden else FOCUS_BTN_START + BTN_TX
        print(f"[CAMERA] still {rgb.shape[1]}x{rgb.shape[0]}{' B/W' if self.cam_bw else ''}")

    # PTT button = shutter while the live camera is open in a picture mode
    # (Jase, 2026-12-24): takes the photo, never keys the radio. Everywhere
    # else, FAST SCAN's camera included, the button stays PTT.

    def _sync_shutter(self, opening=False):
        if _radio is not None:
            on = (self.cam_live or opening) and not self._fs_mode()
            _radio.claim_shutter(_post_shutter if on else None)

    def _shutter_press(self):
        if (not self.cam_live or self._fs_mode() or self._confirm_active
                or self.camera.preview_frame is None):     # nothing on screen yet
            return
        self._end_set_pick(False)
        self._end_mode_pick(False)
        self.submenu.close()
        self._cam_select()

    def _bw_label(self):
        return "B/W" if self.cam_bw else "COLOR"

    def _toggle_cam_bw(self):
        self.cam_bw = not self.cam_bw
        self.camera.bw_mode = self.cam_bw
        # a camera still on the TX side follows the switch (non-destructive)
        if (self._cam_rgb is not None and self.tx_image_loaded and self.tx_image_path is None
                and self.tx_image_arr is not None and self.tx_image_arr.shape[:2] == self._cam_rgb.shape[:2]):
            self.tx_image_arr = _grey(self._cam_rgb) if self.cam_bw else self._cam_rgb
            self.tx_sent = False
            self._make_tx_display()
        self._scaled_key = None
        print(f"[CAMERA] {'B/W' if self.cam_bw else 'COLOR'}")

    # ── a clip's own SOUND plays while it loops on screen (Jase, 2026-12-02) ──

    def _shown_sound_clip(self):
        if (self.cam_live or self._fs_rx is not None or self._confirm_active
                or self.state == AppState.TRANSMITTING):
            return None
        c = None
        self._snd_loop = False
        if self.state == AppState.GALLERY:
            c = self.albums.sound_clip()
        elif self.state == AppState.CLIP_BROWSER:
            c = getattr(self, 'clip_preview', None)
        elif self.state in (AppState.IDLE, AppState.RECEIVING):
            if self._showing_tx_clip():
                c = self.tx_clip
            elif not self._showing_tx():
                rec = self._current_rx()
                if isinstance(rec, RxClip):
                    c = rec.clip
                    # a received flicker's sound loops until SAVE or CLEAR
                    # (people missed it when it played once, Jase 2026-12-03)
                    self._snd_loop = c is not None and not getattr(rec, 'saved', False)
        return c if c is not None and c.sound is not None else None

    def _clip_sound_tick(self):
        c = self._shown_sound_clip()
        if c is not self._snd_clip:
            self._stop_clip_sound()
            self._snd_clip = c
            self._snd_done = False
        # sound plays once each time a clip comes up, then the pictures loop
        # silently (Jase, 2026-12-02); in the CLIPS gallery it keeps looping
        once = (self.state not in (AppState.CLIP_BROWSER, AppState.GALLERY)
                and not getattr(self, '_snd_loop', False))
        if c is None or self._snd_busy or (once and getattr(self, '_snd_done', False)):
            return
        self._snd_busy = True
        self._snd_gen = getattr(self, '_snd_gen', 0) + 1
        gen = self._snd_gen

        def started(delay):
            c.t0 = time.time() + delay      # pictures start again with the sound
            c._surfs = c._surfs if len(c._surfs) < 400 else {}

        def run():
            try:
                if getattr(c, '_loud', None) is None:
                    c._loud = fsx.play_level(c.sound)   # light lift only (roar fix 2026-12-05)
                t_ = time.time()
                self.clip_out.play(c._loud, on_start=started)
                if time.time() - t_ < 0.5 and gen == self._snd_gen:
                    time.sleep(2.0)             # no way to play it: don't retry every frame
                elif gen == self._snd_gen:
                    self._snd_done = True       # played through once: loop pictures only
            except Exception as e:
                print(f"[CLIP] sound error: {e}")
            finally:
                if gen == self._snd_gen:
                    self._snd_busy = False
        threading.Thread(target=run, daemon=True).start()

    def _stop_clip_sound(self):
        if self._snd_clip is not None or self._snd_busy:
            self._snd_gen = getattr(self, '_snd_gen', 0) + 1
            try:
                self.clip_out.stop()
            except Exception:
                pass
            self._snd_busy = False
        self._snd_clip = None

    def _store_clip(self, clip, tag, album=None):
        """Save a clip (flicker) into an album as its processed GIF (never
        video). Sent ones go to SENT FLICKERS (Jase, 2026-12-02)."""
        try:
            album = album or (album_store.SENT_FLICKERS if tag == 'SENT' else album_store.FLICKERS)
            album_store.ensure_album(album)
            path = Path(album_store.album_dir(album)) / fsx.clip_name(tag, clip.mode)
            frames = [clip.frame(i) for i in range(len(clip.frames))]
            if clip.sound is not None:
                fsx.save_sound(path, clip.sound)    # <stem>.wav beside the GIF
            fsx.save_gif(frames, path, fps=clip.fps)
            clip.tag, clip.path = tag, str(path)
            print(f"[CLIP] saved {path.name}")
            return True
        except Exception as e:
            print(f"[CLIP] save error: {e}")
            return False

    def _do_clip_transmit(self):
        clip = self.tx_clip
        spec = self._fs_tx_spec()             # sent with the settings chosen now
        mode = spec.mode
        self._stop_clip_sound()
        self.view = 'tx'
        self.state = AppState.TRANSMITTING
        self.tx_progress = 0.0
        self._tx_sending_text = False
        self._tx_aborted = False
        self.rx_mode_name = f"TX:{mode}"
        frames = list(clip.frames)
        sound = clip.sound if spec.sound else None

        def _tx_thread():
            try:
                samples = fsx.encode(frames, spec, sound)
                if self._tx_aborted:
                    return
                if clip.tag != 'SENT':
                    # the clip on screen (and stored) becomes what went out
                    sent = fsx.fit_frames(frames, spec)
                    clip.frames, clip.fps, clip.mode, clip.sound = sent, spec.fps, mode, sound
                    clip._surfs = {}
                self._clip_tx = (time.time(), len(samples) / float(fsx.FS))
                self.audio_out.play(samples, blocking=True)
                if self.state == AppState.TRANSMITTING and clip.tag != 'SENT' and not self._tx_aborted:
                    self._store_clip(clip, 'SENT')
            except Exception as e:
                print(f"[TX] clip error: {e}")
            finally:
                self._clip_tx = None
                self.state = AppState.IDLE
                self.tx_progress = 0.0

        print(f"[TX] {spec}: ~{fsx.send_seconds(spec):.0f} s")
        self.tx_thread = threading.Thread(target=_tx_thread, daemon=True)
        self.tx_thread.start()

    def _save_rx_clip(self, rec):
        if rec.clip is None or rec.saved:
            return
        # SAVE TO asks which album (albums revamp, Jase 2026-12-02)
        self._save_pending_image = None
        self._enter_save_picker()
        self._save_pending_clip = rec
        return
        rec.saved = True          # (GIF writing takes ~2 s on the Pi: in the background)

        def run():
            if self._store_clip(rec.clip, 'RCVD'):
                self._note_clip("SAVED")
            else:
                rec.saved = False
        threading.Thread(target=run, daemon=True).start()

    # ── receive: the ID tone (VIS code) starts a clip ──

    def _read_header_mode(self, now):
        """The VIS names the mode: read it before the first lines are in.
        (_fs_check_vis has just put these samples in the 2 s ring.)"""
        if self._std_pending is not None and self._abs_samples >= self._std_pending:
            start_bit = (self._std_pending - int(0.300 * fsx.FS)
                         - (self._abs_samples - len(self._fs_ring)))
            self._std_pending = None
            code = fsx.read_vis_code(self._fs_ring, start_bit) if start_bit >= 0 else None
            name = MODE_NAME_FROM_VIS.get(code)
            if name is not None:
                mode = RX_MODE_FROM_NAME.get(name)
                self.decoder.hint_mode = mode if mode in BY_HEADER else None
                self._hint_until = now + 40.0   # longest of these photos is 37 s
        elif self._hint_until and now > self._hint_until:
            self._hint_until = 0.0
            self.decoder.hint_mode = None

    def _fs_check_vis(self, samples):
        """Keep 2 s of audio; once a VIS header's bits are in, read its code."""
        self._fs_ring = np.concatenate((self._fs_ring, samples))[-2 * fsx.FS:]
        if self._fs_pending is None or self._fs_rx is not None:
            return
        line0 = self._fs_pending
        end_abs = self._abs_samples
        ext = int(round(fsx.EXT_MS * fsx.FS / 1000.0))
        if end_abs < line0 + ext + 40:
            return                          # the settings byte isn't all in yet
        self._fs_pending = None
        ring0 = end_abs - len(self._fs_ring)
        start_bit = line0 - int(0.300 * fsx.FS) - ring0
        if start_bit < 0:
            return
        code = fsx.read_vis_code(self._fs_ring, start_bit)
        mode = fsx.MODE_FROM_VIS.get(code)
        if mode is None:
            return
        # settings byte: QUALITY / LENGTH / SOUND (none = a clip from before the
        # settings menu, SHARP 5 s, line 0 straight after the VIS)
        spec = fsx.read_spec(self._fs_ring, line0 - ring0, mode)
        if spec is not None:
            line0 += ext
        back = int(fsx.LEAD_MS * fsx.FS / 1000)
        dec = fsx.FastScanDecoder(spec or mode, t0=back)
        a = max(0, line0 - back - ring0)
        dec.feed(self._fs_ring[a:])
        self._fs_start(dec, ring0 + a)
        print(f"[RX] {dec.spec} clip starting (ID tone code {code}"
              f"{', no settings byte' if spec is None else ''})")

    def _fs_join_feed(self, samples):
        """No clip coming in: listen for one already under way (its frame
        beacons give the settings and the frame, Jase 2026-12-04)."""
        j = self._fs_join
        if j._n == 0:
            self._fs_join_base = self._abs_samples - len(samples)
        try:
            got = j.feed(samples)
        except Exception as e:
            print(f"[RX] join error: {e}")
            j.reset()
            return
        if got is None:
            return
        spec, frame, at = got
        back = int(fsx.LEAD_MS * fsx.FS / 1000)
        a0 = j.audio_start()
        a = max(0, at - back - a0)
        dec = fsx.FastScanDecoder(spec, t0=at - a0 - a, start_line=frame * spec.lines_per_frame(),
                                  locked=True)
        dec.feed(j.audio()[a:])
        self._fs_start(dec, self._fs_join_base + a0 + a)
        print(f"[RX] {spec} clip joined at frame {frame + 1}/{spec.n_frames}")

    def _fs_start(self, dec, base):
        """A clip is coming in (from its ID tone, or joined half way)."""
        mode = dec.mode
        self._fs_join.reset()
        # an SSTV picture can't be coming in at the same time
        self._reset_decoder()
        self._finish_rx_image()
        self._vis_line0_abs = None
        rec = RxClip(mode, dec)
        rec.base = base
        if dec.spec.sound:
            self.audio_in.raw_tap = True    # the clip's sound comes after its pictures
        self.rx_images.append(rec)
        if len(self.rx_images) > config.RX_MAX_IMAGES:
            self.rx_images.pop(0)
        self._fs_rx = rec
        self._close_text_window()
        if self.nav_mode == NavMode.MENU or self.nav_mode == NavMode.HDE_SCROLL and self.auto_scroll:
            self.rx_index = len(self.rx_images) - 1
            self.view = 'rx'
            self.view_fit = self._std_rect()
            self._center_pan()

    def _fs_feed(self, samples, raw=None):
        rec = self._fs_rx
        if rec.dec.spec.sound and raw is not None:
            # unfiltered audio, last LENGTH + 8 s only: the sound is at the end
            rec.raw.append((self._abs_samples - len(samples), raw))
            keep = (rec.dec.spec.length + 8) * fsx.FS
            while len(rec.raw) > 1 and self._abs_samples - rec.raw[1][0] > keep:
                rec.raw.pop(0)
        rec.dec.feed(samples)
        rec.t_last = time.time()
        if rec.dec.done:
            self._fs_finish()

    def _fs_finish(self):
        rec = self._fs_rx
        if rec is None:
            return
        self._fs_rx = None
        self._fs_join.reset()       # (never join the clip that just ended)
        dec = rec.dec
        frames = dec.clip()
        sound = None
        if dec.sound_at is not None and rec.raw:
            a0 = rec.base + dec.sound_at
            start = rec.raw[0][0]
            allraw = np.concatenate([r for _, r in rec.raw])
            i = a0 - start
            if i >= 0:
                cut = allraw[i:i + dec.sound_len]
                if len(cut) > 0.25 * fsx.FS:
                    # undo LO-FI / SCRAMBLE and the tape's speed error
                    sound = fsx.sound_from_air(cut, dec.spec, speed=dec.speed)
        rec.raw = []
        if self.audio_in.raw_tap and not self.cam_live:
            self.audio_in.raw_tap = False
        rec.clip = Clip(frames, rec.mode, fps=dec.spec.fps, sound=sound)
        rec.done = True
        rec.partial = dec.lost or not dec.done
        print(f"[RX] clip done: {len(frames)} frames, {dec.good_syncs}/{dec.line} syncs"
              f"{', sound %.1f s' % (len(sound) / float(fsx.FS)) if sound is not None else ''}"
              f"{' PARTIAL' if rec.partial else ''}")

    def _load_image_to_canvas(self, image_path=None, image_array=None, folder_name=None, from_camera=False):
        """Load an image for TX. Does NOT touch the received pictures."""
        try:
            from PIL import Image
            if image_array is not None:
                img_arr = image_array if isinstance(image_array, np.ndarray) else np.array(image_array)
            elif image_path is not None:
                img = _open_upright(image_path)
                img_arr = np.array(img)
            else:
                return

            if not from_camera:
                self._cam_rgb = None
                self.cam_review = False
            self.tx_image_arr = img_arr
            self.tx_image_folder = folder_name
            self.tx_image_loaded = True
            self.tx_big_preview = from_camera

            if image_path is not None:
                self.tx_image_stem = Path(image_path).stem
                self.tx_image_path = str(image_path)
            else:
                self.tx_image_stem = None
                self.tx_image_path = None
            self.tx_sent = False
            self._make_tx_display()

            self.view = 'tx'
            self.view_fit = self._std_rect()
            self.auto_scroll = False
            self.state = AppState.IDLE
            self.curved_menu.set_buttons(config.MAIN_BUTTONS)
            self.curved_menu.transparent_bg = False
            self.curved_menu.replay_plotter()
            self.menu_hidden = False
            self._center_pan()

            print(f"[TX] Image loaded: {self.tx_display_w}x{self.tx_display_h}")
        except Exception as e:
            print(f"[TX] Load error: {e}")

    def _make_tx_display(self):
        from PIL import Image
        img_arr = self.tx_image_arr
        if img_arr is None:
            return
        if fsx.is_fastscan(self.tx_modes[self.tx_mode_idx]):
            return      # FAST SCAN sends clips; the picture keeps its last SSTV crop
        # same centre crop the encoder uses, so the preview is what goes out
        p = self.encoder._get_mode_params(TX_MODE_FROM_NAME[self.tx_modes[self.tx_mode_idx]])
        img_arr = np.ascontiguousarray(crop_to_aspect(img_arr, p['width'] / float(p['height'])))
        # B/W + ENHANCE (settings menu): the preview is exactly what goes out
        img_arr = np.ascontiguousarray(self._tx_process(img_arr))
        src_h, src_w = img_arr.shape[:2]
        # big enough to fill the round screen without upscaling blur
        scale = min(640.0 / src_w, 640.0 / src_h, 1.0)
        disp_w = max(1, int(src_w * scale))
        disp_h = max(1, int(src_h * scale))
        pil_img = Image.fromarray(img_arr).resize((disp_w, disp_h), Image.LANCZOS)
        resized = np.array(pil_img)
        self.tx_display_surf = pygame.surfarray.make_surface(
            np.transpose(resized, (1, 0, 2))
        )
        self.tx_display_w = disp_w
        self.tx_display_h = disp_h
        self._scaled_key = None

    def _clear_tx(self):
        self._cam_rgb = None
        self.cam_review = False
        self.tx_image_loaded = False
        self.tx_image_arr = None
        self.tx_image_folder = None
        self.tx_image_stem = None
        self.tx_image_path = None
        self.tx_sent = False
        self.tx_display_surf = None
        self.tx_big_preview = False
        self.tx_text = ''
        self._scaled_key = None

    def _clear_screen(self):
        """CLR: remove what is on screen, the loaded TX picture (and its text)
        or the received picture being viewed. Never saves anything."""
        if self.state == AppState.TRANSMITTING:
            return
        if self._showing_tx_clip():
            self.tx_clip = None
            self.view = 'rx'
            print("[CLR] TX clip cleared")
        elif self._showing_tx():
            self._clear_tx()
            self.view = 'rx'
            print("[CLR] TX image cleared")
        else:
            rec = self._current_rx()
            if rec is None:
                return
            if rec is self._rx_cur:
                self._rx_cur = None
                self._reset_decoder()
            if rec is self._txt_target:
                self._txt_target = None
                self._txt_until = 0
            self.rx_images.remove(rec)
            self.rx_index = min(self.rx_index, len(self.rx_images) - 1)
            if self.rx_index < 0:
                self.rx_index = 0
            print(f"[CLR] RX image removed ({len(self.rx_images)} left)")
        self._scaled_key = None
        if not self._has_view_content() and self.nav_mode != NavMode.MENU:
            self.nav_mode = NavMode.MENU
            self.menu_hidden = False
        self._center_pan()

    def _save_image(self):
        """SAV: save the whole picture on screen (never half of one)."""
        if self._showing_tx_clip():
            return      # clips are stored when sent (SENT) or with SAV when received (RCVD)
        rec_ = self._current_rx()
        if isinstance(rec_, RxClip) and not self._showing_tx():
            self._save_rx_clip(rec_)
            return
        if self._showing_tx():
            self._save_pending_image = self.tx_image_arr.copy()
            self._save_pending_mode = "tx"
            self._save_pending_sent = self.tx_sent
            self._save_pending_text = self.tx_text
            self._enter_save_picker()
            return
        rec = self._current_rx()
        if rec is None or rec.lines == 0:
            return
        h = rec.h if rec.done and not rec.partial else max(1, rec.lines)
        self._save_pending_image = rec.arr[:h].copy()
        self._save_pending_mode = rec.mode + ("_PARTIAL" if rec.partial else "")
        self._save_pending_text = rec.text
        self._save_pending_rec = rec
        self._enter_save_picker()

    def _enter_save_picker(self):
        """SAVE TO: list of albums, starting on the last used (albums revamp)."""
        self._picker_return_state = self.state
        self.album_picker = albums_ui.AlbumPicker("SAVE TO", self._album_save_pick,
                                                  self._exit_folder_picker)
        self.state = AppState.FOLDER_PICKER
        self.menu_hidden = True
        self.submenu.close()
        return
        # (old grid picker below, no longer used)
        self._picker_return_state = self.state
        folders = self._get_folders()
        self.picker_items = folders
        self.picker_actions = ["SAVE", "CREATE", "BACK"]
        self.picker_focus = 0
        self.picker_selected = 0 if folders else -1
        self.state = AppState.FOLDER_PICKER

    def _do_save_to_folder(self, folder_name):
        """Save pending image (and its text, as a .txt next to it)"""
        if self._save_pending_image is None:
            return
        try:
            from PIL import Image
            folder_path = self.gallery_images_dir / folder_name
            folder_path.mkdir(parents=True, exist_ok=True)

            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            mode_str = (self._save_pending_mode or "img").replace(" ", "_")
            filename = f"rx_{mode_str}_{ts}.png" if mode_str != "tx" else f"img_{ts}.png"
            path = folder_path / filename

            img = Image.fromarray(self._save_pending_image)
            buf = io.BytesIO()
            img.save(buf, format='PNG')
            album_store.write_bytes(path, buf.getvalue())      # survives a power cut
            if self._save_pending_text:
                album_store.write_bytes(path.with_suffix('.txt'), self._save_pending_text.encode('utf-8'))
            print(f"[SAV] Saved: {path}")
            if self._save_pending_rec is not None:
                self._save_pending_rec.saved = True
            if mode_str == "tx" and getattr(self, '_save_pending_sent', False):
                self._mark_sent(folder_name, filename)
            self._save_pending_sent = False
            self._save_pending_image = None
            self._save_pending_text = ''
            self._save_pending_rec = None
        except Exception as e:
            print(f"[SAV] Save error: {e}")

    # ─── SETTINGS MENUS ON THE MODE BOX (Jase, 2026-12-02) ──────────────────
    # Select the mode box: FAST SCAN opens COLOR / QUALITY / LENGTH / SOUND /
    # VIEW, a standard mode opens COLOR|B/W / VIEW / ENHANCE (shared by all
    # standard modes). QUALITY and LENGTH: press = picked, knob scrolls,
    # press = keep, Back = put back. Kept in the master settings.

    def _load_mode_settings(self):
        ms = (self.shared_state or {}).get('master_settings')
        if ms is None:
            try:
                from atlas_mini.common.config import load_master_settings
                ms = load_master_settings()
            except Exception:
                ms = {}
        fs = ms.get('sstv_fast_scan')
        if isinstance(fs, dict) and not fs.get('bw5_default'):
            # default became B/W, 5 s (Jase 2026-12-04): saved settings start there once
            fs = dict(fs, color='B/W', length=5)
        if isinstance(fs, dict):
            if fs.get('color') in ('CLR', 'B/W'):
                self.fs_set['color'] = fs['color']
            if fs.get('quality') in fsx.QUALITY:
                self.fs_set['quality'] = fs['quality']
            try:
                self.fs_set['length'] = int(min(fsx.MAX_LEN, max(fsx.MIN_LEN, int(fs.get('length', 5)))))
            except (TypeError, ValueError):
                pass
            snd = fs.get('sound', '')
            self.fs_set['sound'] = 'VOICE' if (snd is True or snd == 'LOFI') else (
                snd if snd in SOUND_CHOICES else '')
            if fs.get('scramble_default_on'):
                self.fs_set['scramble'] = bool(fs.get('scramble', True))
            # else: settings from before 2026-12-03 start with SCRAMBLE ON (Jase)
            if fs.get('view') in CLIP_SIZES:
                self.fs_set['view'] = fs['view']
        std = ms.get('sstv_picture')
        if isinstance(std, dict):
            self.std_set['bw'] = bool(std.get('bw', False))
            if std.get('view') in ('FULL', 'RECT'):
                self.std_set['view'] = std['view']
            if std.get('enhance') in ENHANCE_LEVELS:
                self.std_set['enhance'] = std['enhance']
        self.clip_size = self.fs_set['view']
        self.view_fit = self._std_rect()

    def _save_mode_settings(self):
        if self.shared_state is None:
            self.shared_state = {}
        ms = self.shared_state.setdefault('master_settings', {})
        ms['sstv_fast_scan'] = dict(self.fs_set, scramble_default_on=True, bw5_default=True)
        ms['sstv_picture'] = dict(self.std_set)
        if _save_master_settings is not None:
            try:
                _save_master_settings(ms)
            except Exception as e:
                print(f"[SSTV] could not save settings: {e}")

    def _std_rect(self):
        return self.std_set.get('view') == 'RECT'

    def _fs_color_mode(self):
        return fsx.MODE_BW if self.fs_set['color'] == 'B/W' else fsx.MODE_CLR

    def _fs_spec(self, **kw):
        """The FAST SCAN settings as a Spec."""
        sp = fsx.Spec(self._fs_color_mode(), self.fs_set['quality'],
                      self.fs_set['length'], self.fs_set['sound'], self.fs_set['scramble'])
        return sp.replace(**kw) if kw else sp

    def _fs_tx_spec(self):
        """What TRANSMIT sends: the settings, at the TX clip's own running time
        (SOUND only if the clip has sound)."""
        c = self.tx_clip
        if c is None:
            return self._fs_spec()
        sp = self._fs_spec(sound=self.fs_set['sound'] if c.sound is not None else '')
        # the clip's exact running time, in frames at the quality it goes out in
        return sp.replace(frames=max(1, int(round(len(c.frames) * sp.fps / float(c.fps)))))

    def _tx_process(self, arr):
        """Standard modes: what actually goes out (B/W, ENHANCE)."""
        if arr is None:
            return arr
        out = _enhance(arr, self.std_set.get('enhance'))
        if self.std_set.get('bw'):
            out = _grey(np.asarray(out)[..., :3])
        return out

    def _tx_process_tag(self):
        """Saved TX audio file suffix for the processing (cache can't mix them up)."""
        t = ''
        if self.std_set.get('bw'):
            t += '_BW'
        if self.std_set.get('enhance') in ('LIGHT', 'STRONG'):
            t += '_ENH' + self.std_set['enhance'][0]
        return t

    def _set_rows(self):
        """[(id, label, lit)] for the settings menu of the current mode."""
        if self._fs_mode():
            f = self.fs_set
            secs = fsx.send_seconds(self._fs_spec())
            return [
                ('color', "B/W" if f['color'] == 'B/W' else "COLOR", f['color'] == 'B/W'),
                ('quality', f"{f['quality']} {_fmt_secs(secs)}", False),
                ('length', f"{f['length']} SEC", False),
                ('sound', SOUND_LABEL.get(f['sound'], "SOUND OFF"), bool(f['sound'])),
                ('scramble', "SCRAMBLE", bool(f['scramble'])),
                ('view', CLIP_VIEW_LABEL.get(self.clip_size, "VIEW 256"), False),
            ]
        st = self.std_set
        return [
            ('color', "B/W" if st['bw'] else "COLOR", bool(st['bw'])),
            ('view', "VIEW RECT" if st['view'] == 'RECT' else "VIEW FULL", False),
            ('enhance', f"ENH {st['enhance']}", st['enhance'] != 'OFF'),
        ]

    def _set_disabled(self, rows):
        # SCRAMBLE only means something with SOUND on
        return [r[0] == 'scramble' and not self.fs_set['sound'] for r in rows]

    def _open_settings_menu(self):
        if self.state == AppState.TRANSMITTING or self._rec_armed:
            return
        if self.mode_pick is not None:
            self._end_mode_pick(False)
        a0, a1 = self.curved_menu._info_bounds()[0]
        rows = self._set_rows()
        self._submenu_owner = 'fsset' if self._fs_mode() else 'stdset'
        self._set_row_ids = [r[0] for r in rows]
        self.submenu.open([r[1] for r in rows], (a0 + a1) / 2, disabled=self._set_disabled(rows))
        self.submenu.levels[-1].lit = [r[2] for r in rows]

    def _refresh_settings_menu(self):
        if not self.submenu.levels:
            return
        lvl = self.submenu.levels[-1]
        rows = self._set_rows()
        sel, editing, center = lvl.selected, lvl.editing, lvl.center
        lvl.__init__([r[1] for r in rows], center, lvl.outer)
        lvl.lit = [r[2] for r in rows]
        lvl.disabled = self._set_disabled(rows)
        lvl.selected = min(sel, len(rows) - 1)
        lvl.editing = editing
        lvl.t0 -= 1.0            # already unfolded: no re-open animation
        self._set_row_ids = [r[0] for r in rows]

    def _settings_enter(self):
        lvl = self.submenu.levels[-1]
        row = self._set_row_ids[lvl.selected]
        fs = self._fs_mode()
        if row in ('quality', 'length'):
            if self.set_pick is None:
                self.set_pick = {'row': row, 'orig': self.fs_set[row]}
                lvl.editing = lvl.selected
            else:
                self._end_set_pick(True)
            self._refresh_settings_menu()
            return
        if row == 'color':
            if fs:
                self.fs_set['color'] = 'CLR' if self.fs_set['color'] == 'B/W' else 'B/W'
                if self.tx_clip is not None:
                    self.tx_clip.mode = self._fs_color_mode()
                    self.tx_clip._surfs = {}
            else:
                self.std_set['bw'] = not self.std_set['bw']
                self.cam_bw = self.std_set['bw']
                self.camera.bw_mode = self.cam_bw
                self._tx_changed()
            print(f"[SSTV] settings: {'FAST SCAN ' if fs else ''}COLOR -> "
                  f"{(self.fs_set['color'] if fs else ('B/W' if self.std_set['bw'] else 'COLOR'))}")
        elif row == 'sound':
            # OFF <-> VOICE (LO-FI removed, Jase 2026-12-03)
            self.fs_set['sound'] = '' if self.fs_set['sound'] else 'VOICE'
            print(f"[SSTV] settings: FAST SCAN SOUND {self.fs_set['sound'] or 'OFF'}")
        elif row == 'scramble':
            self.fs_set['scramble'] = not self.fs_set['scramble']
            print(f"[SSTV] settings: FAST SCAN SCRAMBLE {'ON' if self.fs_set['scramble'] else 'OFF'}")
        elif row == 'view':
            if fs:
                i = CLIP_SIZES.index(self.clip_size) if self.clip_size in CLIP_SIZES else 0
                self.clip_size = CLIP_SIZES[(i + 1) % len(CLIP_SIZES)]
                self.fs_set['view'] = self.clip_size
            else:
                self.std_set['view'] = 'FULL' if self.std_set['view'] == 'RECT' else 'RECT'
                self.view_fit = self._std_rect()
                if not self.view_fit:
                    self._center_pan()
            self._scaled_key = None
        elif row == 'enhance':
            i = ENHANCE_LEVELS.index(self.std_set['enhance'])
            self.std_set['enhance'] = ENHANCE_LEVELS[(i + 1) % len(ENHANCE_LEVELS)]
            self._tx_changed()
            print(f"[SSTV] settings: ENHANCE {self.std_set['enhance']}")
        self._save_mode_settings()
        self._refresh_settings_menu()

    def _tx_changed(self):
        """B/W or ENHANCE changed: the TX preview shows what will now be sent."""
        if self.tx_image_loaded and self.tx_image_arr is not None:
            self._make_tx_display()
            if self.view == 'tx':
                self._center_pan()
        self._scaled_key = None

    def _end_set_pick(self, keep):
        sp = self.set_pick
        if sp is None:
            return
        self.set_pick = None
        if self.submenu.levels:
            self.submenu.levels[-1].editing = None
        if not keep:
            self.fs_set[sp['row']] = sp['orig']
        elif self.fs_set[sp['row']] != sp['orig']:
            self._save_mode_settings()
            print(f"[SSTV] settings: FAST SCAN {sp['row'].upper()} {self.fs_set[sp['row']]}")
        self._scaled_key = None

    def _set_pick_key(self, key):
        """Knob/Enter/Back while QUALITY or LENGTH is picked. True = key used."""
        sp = self.set_pick
        if sp is None:
            return False
        if not self.submenu.active:
            self._end_set_pick(False)
            return False
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            step = -1 if key == pygame.K_LEFT else 1
            if sp['row'] == 'quality':
                i = fsx.QUALITIES.index(self.fs_set['quality'])
                self.fs_set['quality'] = fsx.QUALITIES[(i + step) % len(fsx.QUALITIES)]
                self._scaled_key = None
            else:
                self.fs_set['length'] = int(min(fsx.MAX_LEN, max(fsx.MIN_LEN, self.fs_set['length'] + step)))
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._end_set_pick(True)
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
            self._end_set_pick(False)
        else:
            return False
        self._refresh_settings_menu()
        return True

    # ─── TX SUBMENU ─────────────────────────────────────────────────────────

    def _open_tx_menu(self):
        center = self.curved_menu.button_angles[BTN_TX]
        self._submenu_owner = 'tx'
        if self._fs_mode():
            # FAST SCAN: RECORD CLIP replaces the picture source; TRANSMIT
            # shows the estimated air time (Jase, 2026-12-02)
            if self.tx_clip is not None:
                self.view = 'tx'
            mode = self.tx_modes[self.tx_mode_idx]
            # RECORD opens the live camera, SELECT records 5 s (took RECORD
            # CLIP's place); the status box shows the air time, so TRANSMIT
            # is just TRANSMIT (Jase, 2026-12-02)
            self.submenu.open(["RECORD", "TRANSMIT"], center,
                              disabled=[self.cam_live, self.tx_clip is None])
            return
        if self.tx_image_loaded and not self.cam_live:
            self.view = 'tx'
            self._center_pan()
        # CAMERA moved here from the old camera screen; its COLOR / B/W is now
        # the COLOR / B&W row of the settings menu on the mode box (Jase, 2026-12-02)
        self.submenu.open(list(config.TX_SUBMENU) + ["CAMERA"], center,
                          disabled=[not self.tx_image_loaded, False, self.cam_live])

    # ─── RX MODE POPUP (MODE while RX is on) ────────────────────────────────
    # PROTOCOL <mode>: each press cycles AUTO and the RX modes (resets the receiver, as before).
    # ADV PROCESS ON/OFF: the same switch as Settings > ADV PICTURE PROC (saved), applied now.

    def _rx_menu_items(self):
        # Labels only (Jase, 2026-11-30): the mode shows in the menu's mode box,
        # and ADV PROCESS is lit when ON, dim when OFF.
        return ["PROTOCOL", "ADV PROCESS"]

    def _rx_menu_lit(self):
        return [False, self._rx_setting_adv()]

    def _rx_setting_adv(self):
        ms = (self.shared_state or {}).get('master_settings') or {}
        return str(ms.get('rx_adv_proc', 'on')).lower() != 'off'

    def _open_rx_mode_menu(self):
        center = self.curved_menu.button_angles[BTN_MODE]
        self._submenu_owner = 'mode'
        self.submenu.open(self._rx_menu_items(), center)
        self.submenu.levels[-1].lit = self._rx_menu_lit()

    def _refresh_rx_mode_menu(self):
        if not self.submenu.levels:
            return
        lvl = self.submenu.levels[-1]
        sel = lvl.selected
        center = lvl.center
        editing = lvl.editing
        lvl.__init__(self._rx_menu_items(), center, lvl.outer)
        lvl.lit = self._rx_menu_lit()
        lvl.selected = sel
        lvl.editing = editing
        lvl.t0 -= 1.0            # already unfolded: no re-open animation

    def _cycle_rx_mode(self):
        self._set_rx_mode((self.rx_mode_idx + 1) % len(self.rx_modes))

    def _set_rx_mode(self, idx):
        self.rx_mode_idx = idx
        self._reset_decoder()
        self._finish_rx_image()
        if self.rx_mode_idx == 0:
            self.decoder.force_mode = None
            print("[RX] Mode: AUTO")
        else:
            mode_name = self.rx_modes[self.rx_mode_idx]
            if mode_name in RX_MODE_FROM_NAME:
                self.decoder.force_mode = RX_MODE_FROM_NAME[mode_name]
                print(f"[RX] Forced mode: {mode_name}")

    # ─── MODE KNOB PICKER (Jase, 2026-12-02) ────────────────────────────────

    def _start_mode_pick(self, kind):
        idx = self.rx_mode_idx if kind == 'rx' else self.tx_mode_idx
        self.mode_pick = {'kind': kind, 'orig': idx, 'cand': idx}

    def _mode_pick_list(self):
        return self.rx_modes if self.mode_pick['kind'] == 'rx' else self.tx_modes

    def _mode_pick_step(self, step):
        n = len(self._mode_pick_list())
        self.mode_pick['cand'] = (self.mode_pick['cand'] + step) % n

    def _end_mode_pick(self, confirm):
        mp = self.mode_pick
        if mp is None:
            return
        self.mode_pick = None
        if self.submenu.levels:
            self.submenu.levels[-1].editing = None
        if not confirm or mp['cand'] == mp['orig']:
            return
        if mp['kind'] == 'rx':
            self._set_rx_mode(mp['cand'])
            self._refresh_rx_mode_menu()
        else:
            self._set_tx_mode(mp['cand'])

    def _mode_pick_key(self, key):
        """Knob/Enter/Back while a mode is picked. True = key used."""
        if self.mode_pick is None:
            return False
        if key == pygame.K_LEFT:
            self._mode_pick_step(-1)
        elif key == pygame.K_RIGHT:
            self._mode_pick_step(1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._end_mode_pick(True)
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
            self._end_mode_pick(False)
        else:
            return False
        return True

    def _set_tx_mode(self, idx):
        self.tx_mode_idx = idx
        if self.tx_image_loaded and self.state != AppState.TRANSMITTING:
            self.rx_mode_name = self.tx_modes[self.tx_mode_idx]
            self._make_tx_display()   # crop follows the mode's shape

    def _toggle_adv_process(self):
        if self.shared_state is None:
            self.shared_state = {}
        ms = self.shared_state.setdefault('master_settings', {})
        ms['rx_adv_proc'] = 'off' if self._rx_setting_adv() else 'on'
        if _save_master_settings is not None:
            try:
                _save_master_settings(ms)
            except Exception as e:
                print(f"[RX] could not save ADV PROCESS: {e}")
        self._apply_rx_sharpness()
        self._apply_rx_timing()
        print(f"[RX] ADV PROCESS {ms['rx_adv_proc'].upper()}")

    def _submenu_enter(self):
        item = self.submenu.selected_item()
        if item is None:
            return
        if getattr(self, '_submenu_owner', '') in ('fsset', 'stdset'):
            self._settings_enter()
            return
        if item.startswith("PROTOCOL"):
            # press = pick (lit), knob scrolls, press again = confirm (Jase, 2026-12-02)
            if self.mode_pick is None:
                self._start_mode_pick('rx')
                self.submenu.levels[-1].editing = self.submenu.levels[-1].selected
            else:
                self._end_mode_pick(True)
            self._update_menu()      # mode box shows the protocol at once
            return
        if item.startswith("ADV PROCESS"):
            self._toggle_adv_process()
            self._refresh_rx_mode_menu()
            return
        if item == "RECORD CLIP":
            self.submenu.close()
            self._record_clip()
        elif item in ("CAMERA", "RECORD"):
            self.submenu.close()
            self._cam_open()
        elif item in ("COLOR", "B/W"):
            self._toggle_cam_bw()
            lvl = self.submenu.levels[-1]
            lvl.items[lvl.selected] = self._bw_label()
            lvl.lit[lvl.selected] = self.cam_bw
        elif item.startswith("TRANSMIT"):
            self.submenu.close()
            self._start_transmit()
        elif item == "ADD TEXT":
            self.submenu.push(config.TX_TEXT_SUBMENU)
        elif item in ("SAVED", "DRAFT"):
            self.submenu.close()
            self._go_teletype('saved' if item == "SAVED" else 'draft')

    def _go_teletype(self, view):
        """Jump to Teletype's saved list or drafting area. Teletype's
        '+SSTV' brings the text back here, attached to the TX picture."""
        if self.shared_state is None:
            print("[SSTV] Teletype needs the launcher")
            return
        self.shared_state['next_module'] = ('teletype', {'view': view, 'for_sstv': True})
        self.running = False

    def _activate_button(self, btn_idx):
        if self.cam_live:
            if self._rec_armed:
                return                      # recording: only BACK cancels
            if btn_idx == BTN_HDE:
                # HDE = picture frame picked (menu out of the way); SELECT snaps (Jase, 2026-12-02)
                self.menu_hidden = True
                self.nav_mode = NavMode.MENU
                self.focus_index = FOCUS_CANVAS
                return
            if btn_idx == BTN_SAV:
                return                      # nothing captured yet
            if btn_idx in (BTN_RX, BTN_GAL, BTN_CLR):
                self._cam_close()
        if self._cam_reviewing() and btn_idx == BTN_HDE:
            # still from the camera: HDE picks the frame too (SELECT = retake)
            self.menu_hidden = True
            self.nav_mode = NavMode.MENU
            self.focus_index = FOCUS_CANVAS
            return
        if btn_idx == BTN_RX:
            self._start_receive()
        elif btn_idx == BTN_TX:
            if self.state == AppState.TRANSMITTING:
                self._abort_tx()        # TX flashes while sending: press = stop
            else:
                self._open_tx_menu()
        elif btn_idx == BTN_SAV:
            self._save_image()
        elif btn_idx == BTN_GAL:
            self._open_gallery()
        elif btn_idx == BTN_MODE:
            if self.state == AppState.RECEIVING:
                # RX on: small popup above MODE - PROTOCOL / ADV PROCESS (Jase, 2026-11-30)
                self._open_rx_mode_menu()
            else:
                # TX mode: press = pick (lit), knob scrolls, press again =
                # confirm (Jase, 2026-12-02; was one step per press)
                if self.mode_pick is None:
                    self._start_mode_pick('tx')
                else:
                    self._end_mode_pick(True)
        elif btn_idx == BTN_HDE:
            # While RX is on, HDE also works on an empty screen so the next
            # picture draws full screen with the menu already hidden (Jase).
            if not self._has_view_content() and self.state != AppState.RECEIVING:
                return
            self.menu_hidden = True
            self.focus_index = FOCUS_CANVAS
            self.nav_mode = NavMode.HDE_SCROLL
        elif btn_idx == BTN_CLR:
            self._clear_screen()


    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # GALLERY SYSTEM
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def _get_folders(self):
        """Get sorted list of folder names in gallery/images/"""
        folders = []
        if self.gallery_images_dir.is_dir():
            for d in sorted(self.gallery_images_dir.iterdir()):
                if d.is_dir():
                    folders.append(d.name)
        return folders

    def _get_next_album_name(self):
        """Generate next auto-incrementing album name"""
        existing = self._get_folders()
        idx = 1
        while True:
            name = f"ALBUM {idx:02d}"
            if name not in existing:
                return name
            idx += 1

    def _get_folder_images(self, folder_name):
        """Get sorted list of image files in a folder"""
        folder_path = self.gallery_images_dir / folder_name
        if not folder_path.is_dir():
            return []
        img_exts = {'.png', '.jpg', '.jpeg', '.bmp', '.gif'}
        files = []
        for f in sorted(folder_path.iterdir()):
            if f.suffix.lower() in img_exts:
                files.append(f)
        return files

    # ─── SENT / RECEIVED / ALL FILTER (Jase, 2026-12-02) ─────────────────────
    # RECEIVED = pictures saved from RX (rx_*). SENT = pictures this Atlas
    # transmitted: listed in gallery/sent.json when sent (or saved after being
    # sent), plus older ones that already have a cached TX audio file.

    def _sent_registry(self):
        try:
            import json
            data = json.loads((self.program_dir / config.GALLERY_BASE_DIR / 'sent.json').read_text())
            return set(data) if isinstance(data, list) else set()
        except Exception:
            return set()

    def _mark_sent(self, folder, filename):
        if not folder or not filename:
            return
        try:
            import json
            reg = self._sent_registry()
            reg.add(f"{folder}/{filename}")
            path = self.program_dir / config.GALLERY_BASE_DIR / 'sent.json'
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(sorted(reg)))
            os.replace(tmp, path)
            print(f"[GALLERY] marked SENT: {folder}/{filename}")
        except Exception as e:
            print(f"[GALLERY] sent mark error: {e}")

    def _is_sent(self, path, reg=None):
        path = Path(path)
        reg = self._sent_registry() if reg is None else reg
        if f"{path.parent.name}/{path.name}" in reg:
            return True
        audio = self.gallery_audio_dir / path.parent.name
        return audio.is_dir() and any(audio.glob(f"{path.stem}_*.wav"))

    @staticmethod
    def _is_received(path):
        return Path(path).name.lower().startswith('rx_')

    def _apply_filter(self, files):
        f = self.gallery_filter
        if f == 'RECEIVED':
            return [p for p in files if self._is_received(p)]
        if f == 'SENT':
            reg = self._sent_registry()
            return [p for p in files if self._is_sent(p, reg)]
        return list(files)

    def _filtered_folder_images(self, folder_name):
        return self._apply_filter(self._get_folder_images(folder_name))

    def _draw_filter_row(self, y, focused):
        """SENT / RECEIVED / ALL row; the applied filter is bright. Picked
        (editing) = the choice under the knob gets a solid box."""
        labels = GALLERY_FILTERS
        pad = 14
        widths = [self.font_action.size(l)[0] + 12 for l in labels]
        total = sum(widths) + pad * (len(labels) - 1)
        x = (config.SCREEN_WIDTH - total) // 2
        h = 20
        if focused and self.filter_pick is None:
            col = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
            pygame.draw.rect(self.screen, col, (x - 6, y - h // 2 - 2, total + 12, h + 4), 1)
        for lab, w in zip(labels, widths):
            on = lab == self.gallery_filter
            if self.filter_pick is not None and on:
                pygame.draw.rect(self.screen, _tc((95, 60, 0)), (x, y - h // 2, w, h))
                col = config.COLOR_HIGHLIGHT
            elif on:
                col = config.COLOR_BRIGHT
                pygame.draw.line(self.screen, config.COLOR_DIM, (x + 4, y + h // 2 - 1),
                                 (x + w - 4, y + h // 2 - 1), 1)
            else:
                col = config.COLOR_FAINT
            t = self.font_action.render(lab, True, col)
            self.screen.blit(t, t.get_rect(center=(x + w // 2, y)))
            x += w + pad

    def _filter_pick_key(self, key, on_change):
        """Knob picker for the filter row. True = key used."""
        if self.filter_pick is None:
            return False
        labels = GALLERY_FILTERS
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            i = labels.index(self.gallery_filter) + (-1 if key == pygame.K_LEFT else 1)
            self.gallery_filter = labels[i % len(labels)]
            on_change()
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.filter_pick = None
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
            if self.gallery_filter != self.filter_pick:
                self.gallery_filter = self.filter_pick
                on_change()
            self.filter_pick = None
        return True

    def _refilter_folder(self):
        cur = None
        if self.folder_files and self.folder_file_idx < len(self.folder_files):
            cur = self.folder_files[self.folder_file_idx]
        self.folder_files = self._filtered_folder_images(self.folder_name)
        self.folder_file_idx = self.folder_files.index(cur) if cur in self.folder_files else 0
        self._load_folder_preview()

    # â”€â”€â”€ GALLERY VIEW â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _enter_gallery(self):
        """Albums revamp: album tiles (albums.py)."""
        self.state = AppState.GALLERY
        self.filter_pick = None
        self.albums.open_gallery()
        self.albums.preload()
        return
        # (old grid below, no longer used)
        self.state = AppState.GALLERY
        folders = self._get_folders()
        self.gallery_items = ["CAMERA", "CLIPS"] + folders
        self.gallery_actions = ["SELECT", "CREATE", "DELETE", "BACK"]
        self.gallery_focus = 0
        self.gallery_selected = 0  # CAMERA selected by default
        self.gallery_scroll = 0

    def _draw_gallery(self):
        """Draw gallery grid with CAMERA + folder boxes and action bar"""
        self._draw_crosshatch_background()

        # Title
        self._draw_text_centered("GALLERY", config.GALLERY_TITLE_Y,
                                self.font_title, config.COLOR_BRIGHT)

        items = self.gallery_items
        actions = self.gallery_actions
        total_focusable = len(items) + len(actions)
        focus = self.gallery_focus % total_focusable if total_focusable > 0 else 0

        # â”€â”€â”€ Grid boxes â”€â”€â”€
        cols = config.GALLERY_GRID_COLS
        box_w = config.GALLERY_BOX_W
        box_h = config.GALLERY_BOX_H
        pad_x = config.GALLERY_BOX_PAD_X
        pad_y = config.GALLERY_BOX_PAD_Y
        grid_y = config.GALLERY_GRID_Y

        total_grid_w = cols * box_w + (cols - 1) * pad_x
        grid_x_start = (config.SCREEN_WIDTH - total_grid_w) // 2

        cx, cy = config.SCREEN_CENTER_X, config.SCREEN_CENTER_Y
        radius = config.SCREEN_WIDTH // 2 - 20

        for i, item in enumerate(items):
            row = i // cols
            col = i % cols
            bx = grid_x_start + col * (box_w + pad_x)
            by = grid_y + (row - self.gallery_scroll) * (box_h + pad_y)

            # Skip if outside visible area
            if by < grid_y - box_h or by > config.ACTION_BAR_Y - 20:
                continue

            # Clip to circle
            box_cy = by + box_h // 2
            dy = abs(box_cy - cy)
            if dy >= radius:
                continue

            is_focused = (focus == i)
            is_selected = (self.gallery_selected == i)

            # Box colors
            if is_focused:
                border_color = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                text_color = config.COLOR_HIGHLIGHT
            elif is_selected:
                border_color = config.COLOR_BRIGHT
                text_color = config.COLOR_BRIGHT
            else:
                border_color = config.COLOR_DIM
                text_color = config.COLOR_DIM

            # Draw box
            pygame.draw.rect(self.screen, border_color, (bx, by, box_w, box_h), 1)
            if is_selected:
                fill_surf = pygame.Surface((box_w - 2, box_h - 2), pygame.SRCALPHA)
                fill_surf.fill((*config.COLOR_FAINT, 80))
                self.screen.blit(fill_surf, (bx + 1, by + 1))

            # Label (the clips gallery is shown as FLICKERS, Jase 2026-12-02)
            label = "FLICKERS" if (item == "CLIPS" and i == 1) else item
            label = label if len(label) <= 14 else label[:11] + "..."
            label_surf = self.font_small.render(label, True, text_color)
            label_rect = label_surf.get_rect(center=(bx + box_w // 2, by + box_h // 2))
            self.screen.blit(label_surf, label_rect)

        # â”€â”€â”€ Action bar â”€â”€â”€
        self._draw_action_bar(actions, focus, len(items))

    def _draw_action_bar(self, actions, focus, item_count):
        """Draw the flat bottom action bar with < > arrows"""
        bar_y = config.ACTION_BAR_Y
        total_w = 0
        btn_widths = []
        for a in actions:
            w = self.font_action.size(a)[0] + 20
            btn_widths.append(w)
            total_w += w
        total_w += config.ACTION_BAR_PAD * (len(actions) - 1) + 30  # +30 for arrows

        start_x = (config.SCREEN_WIDTH - total_w) // 2

        # Left arrow
        arrow_color = config.COLOR_DIM
        self._draw_text("<", start_x, bar_y + 4, self.font_action, arrow_color)
        x = start_x + 15

        for i, action in enumerate(actions):
            action_idx = item_count + i
            is_focused = (focus == action_idx)
            w = btn_widths[i]

            if is_focused:
                color = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                pygame.draw.rect(self.screen, color, (x, bar_y, w, config.ACTION_BAR_H), 1)
            else:
                color = config.COLOR_DIM

            label_surf = self.font_action.render(action, True, color)
            label_rect = label_surf.get_rect(center=(x + w // 2, bar_y + config.ACTION_BAR_H // 2))
            self.screen.blit(label_surf, label_rect)

            x += w + config.ACTION_BAR_PAD

        # Right arrow
        self._draw_text(">", x, bar_y + 4, self.font_action, arrow_color)

    def _handle_gallery_key(self, key):
        items = self.gallery_items
        actions = self.gallery_actions
        total = len(items) + len(actions)
        if total == 0:
            if key == pygame.K_ESCAPE:
                self.state = AppState.IDLE
            return

        if self._confirm_active:
            if key == pygame.K_RETURN:
                self._handle_confirm_enter()
            elif key == pygame.K_LEFT or key == pygame.K_RIGHT:
                self._confirm_focus = 1 - self._confirm_focus
            elif key == pygame.K_ESCAPE:
                self._confirm_active = False
            return

        if key == pygame.K_ESCAPE:
            self.state = AppState.IDLE
            return

        if key == pygame.K_LEFT:
            self.gallery_focus = (self.gallery_focus - 1) % total
        elif key == pygame.K_RIGHT:
            self.gallery_focus = (self.gallery_focus + 1) % total
        elif key == pygame.K_RETURN:
            if self.gallery_focus < len(items):
                # Focus on a grid item - just highlight/select it
                item = items[self.gallery_focus]
                if item == "CAMERA":
                    # live feed in the main SSTV screen (Jase, 2026-12-02)
                    self._cam_open()
                elif item == "CLIPS" and self.gallery_focus == 1:
                    self._enter_clip_browser()
                else:
                    # Album: highlight it (only one at a time)
                    self.gallery_selected = self.gallery_focus
            else:
                # Focus on an action
                action_idx = self.gallery_focus - len(items)
                action = actions[action_idx]
                if action == "SELECT":
                    self._gallery_select()
                elif action == "CREATE":
                    self._gallery_create()
                elif action == "DELETE":
                    self._gallery_delete()
                elif action == "BACK":
                    self.state = AppState.IDLE

    def _gallery_select(self):
        """Open selected gallery item"""
        if self.gallery_selected < 0 or self.gallery_selected >= len(self.gallery_items):
            return
        item = self.gallery_items[self.gallery_selected]
        if item == "CAMERA":
            self._cam_open()
        elif item == "CLIPS" and self.gallery_selected == 1:
            self._enter_clip_browser()
        else:
            self._enter_folder_browser(item)

    def _gallery_create(self):
        """Create a new folder"""
        name = self._get_next_album_name()
        folder_path = self.gallery_images_dir / name
        folder_path.mkdir(parents=True, exist_ok=True)
        # Also create matching audio folder
        (self.gallery_audio_dir / name).mkdir(parents=True, exist_ok=True)
        print(f"[GALLERY] Created: {name}")
        # Refresh
        folders = self._get_folders()
        self.gallery_items = ["CAMERA", "CLIPS"] + folders
        # Focus the new folder
        if name in self.gallery_items:
            self.gallery_selected = self.gallery_items.index(name)
            self.gallery_focus = self.gallery_selected

    def _gallery_delete(self):
        """Delete selected folder (with confirmation)"""
        if self.gallery_selected < 0 or self.gallery_selected >= len(self.gallery_items):
            return
        item = self.gallery_items[self.gallery_selected]
        if item in ("CAMERA", "CLIPS") and self.gallery_selected < 2:
            return  # Can't delete camera / the clips gallery

        self._show_confirm(f"DELETE {item}?", lambda: self._gallery_do_delete(item))

    def _gallery_do_delete(self, folder_name):
        """Actually delete a folder"""
        img_path = self.gallery_images_dir / folder_name
        audio_path = self.gallery_audio_dir / folder_name
        try:
            if img_path.is_dir():
                shutil.rmtree(img_path)
            if audio_path.is_dir():
                shutil.rmtree(audio_path)
            print(f"[GALLERY] Deleted: {folder_name}")
        except Exception as e:
            print(f"[GALLERY] Delete error: {e}")
        # Refresh
        folders = self._get_folders()
        self.gallery_items = ["CAMERA", "CLIPS"] + folders
        self.gallery_selected = min(self.gallery_selected, len(self.gallery_items) - 1)
        self.gallery_focus = min(self.gallery_focus, len(self.gallery_items) + len(self.gallery_actions) - 1)

    # â”€â”€â”€ FOLDER BROWSER â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    # ─── ALBUMS: what albums.py asks of the SSTV program ───────────────────

    def _leave_gallery(self):
        self._stop_clip_sound()
        self.state = AppState.IDLE

    def _load_flicker(self, path):
        """Clip for a flicker file (GIF + sound), or None."""
        tag, mode = fsx.parse_name(path)
        try:
            frames, fps = fsx.load_gif(path, with_fps=True)
            return Clip(frames, mode or fsx.MODE_CLR, tag, str(path), fps=fps, sound=fsx.load_sound(path))
        except Exception as e:
            print(f"[ALBUMS] flicker load error {Path(path).name}: {e}")
            return None

    def _album_tx_picture(self, path, album):
        """TX on a picture: it becomes the TX picture (with its text)."""
        self._stop_clip_sound()
        saved_text = self._folder_text(path)
        self._load_image_to_canvas(image_path=str(path), folder_name=album)
        if saved_text:
            self.tx_text = saved_text

    def _album_text_to_teletype(self, text):
        """TELETYPE on a saved message: it becomes the Teletype draft."""
        if tty_store is not None:
            tty_store.SESSION['draft'] = text
        if self.shared_state is None:
            print("[SSTV] Teletype needs the launcher")
            return
        self._stop_clip_sound()
        self.shared_state['next_module'] = ('teletype', {'view': 'main'})
        self.running = False

    # ─── CLIPS GALLERY (FAST SCAN clips only, Jase 2026-12-02) ─────────────

    CLIP_ITEMS = ["CLIP", "TX", "DELETE", "BACK"]

    def _clip_list(self):
        # oldest -> newest by the time in the name (sorting by name put every
        # RCVD clip before every SENT one), and skip empty files left by a
        # power cut during a save (Jase 2026-12-02: RECEIVED looked empty)
        def when(p):
            parts = p.stem.split('_')
            return '_'.join(parts[3:5]) if len(parts) >= 5 else p.stem
        files = []
        for p in self.gallery_clips_dir.glob('clip_*.gif'):
            try:
                if p.stat().st_size > 0:
                    files.append(p)
            except OSError:
                pass
        files.sort(key=when)
        f = self.gallery_filter
        if f == 'SENT':
            files = [p for p in files if fsx.parse_name(p)[0] == 'SENT']
        elif f == 'RECEIVED':
            files = [p for p in files if fsx.parse_name(p)[0] == 'RCVD']
        return files

    def _enter_clip_browser(self):
        self.state = AppState.CLIP_BROWSER
        self.filter_pick = None
        self.clip_files = self._clip_list()
        self.clip_idx = max(0, len(self.clip_files) - 1)     # newest first in view
        self.clip_focus = 0
        self.clip_scrolling = False
        self._load_clip_preview()

    def _load_clip_preview(self):
        self.clip_preview = None
        if not self.clip_files or self.clip_idx >= len(self.clip_files):
            return
        path = self.clip_files[self.clip_idx]
        tag, mode = fsx.parse_name(path)
        try:
            frames, fps = fsx.load_gif(path, with_fps=True)
            self.clip_preview = Clip(frames, mode or fsx.MODE_CLR, tag, str(path), fps=fps,
                                     sound=fsx.load_sound(path))
        except Exception as e:
            print(f"[CLIPS] load error {path.name}: {e}")

    def _refilter_clips(self):
        cur = self.clip_files[self.clip_idx] if self.clip_files and self.clip_idx < len(self.clip_files) else None
        self.clip_files = self._clip_list()
        self.clip_idx = self.clip_files.index(cur) if cur in self.clip_files else max(0, len(self.clip_files) - 1)
        self._load_clip_preview()

    def _draw_clip_browser(self):
        self._draw_text_centered("FLICKERS", FOLDER_TITLE_Y2, self.font_title, config.COLOR_BRIGHT)
        self._draw_filter_row(FILTER_ROW_Y, self.clip_focus == self.FOLDER_ITEM_FILTER
                              and not self.clip_scrolling)
        c = self.clip_preview
        if not self.clip_files:
            self._draw_text_centered("EMPTY", 200, self.font_medium, config.COLOR_DIM)
        elif c is None:
            # one clip that can't be read must not hide the others
            self._draw_text_centered("CLIP DAMAGED", 200, self.font_medium, config.COLOR_DIM)
            self._draw_text_centered(f"{self.clip_idx + 1}/{len(self.clip_files)}",
                                     220, self.font_tiny, config.COLOR_DIM)
        else:
            pw, ph = 320, 240
            x, y = config.SCREEN_CENTER_X - pw // 2, 88
            surf = _tpic(pygame.transform.scale(c.surface(), (pw, ph)))   # hard pixels
            pygame.draw.rect(self.screen, (0, 0, 0), (x - 1, y - 1, pw + 2, ph + 2))
            self.screen.blit(surf, (x, y))
            if self.clip_scrolling:
                col = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                pygame.draw.rect(self.screen, col, (x - 3, y - 3, pw + 6, ph + 6), 2)
            elif self.clip_focus == 0:
                pygame.draw.rect(self.screen, config.COLOR_DIM, (x - 3, y - 3, pw + 6, ph + 6), 1)
            tag = {'SENT': 'SENT', 'RCVD': 'RECEIVED'}.get(c.tag, '')
            fh_, fw_ = c.frames[0].shape[:2] if c.frames else (0, 0)
            info = f"{tag}  {c.mode}  {fw_}x{fh_}  {round(c.length, 1):g}S{'  SOUND' if c.sound is not None else ''}"
            self._draw_text_centered(info, y + ph + 12, self.font_small, config.COLOR_TEXT)
            self._draw_text_centered(f"{self.clip_idx + 1}/{len(self.clip_files)}",
                                     y + ph + 28, self.font_tiny, config.COLOR_DIM)
        if not self.clip_scrolling:
            items = self.CLIP_ITEMS
            widths = [self.font_action.size(a)[0] + 20 for a in items]
            total = sum(widths) + config.ACTION_BAR_PAD * (len(items) - 1) + 30
            x = (config.SCREEN_WIDTH - total) // 2
            bar_y = config.ACTION_BAR_Y
            self._draw_text("<", x, bar_y + 4, self.font_action, config.COLOR_DIM)
            x += 15
            for i, (it, w) in enumerate(zip(items, widths)):
                col = config.COLOR_DIM
                if self.clip_focus == i:
                    col = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                    pygame.draw.rect(self.screen, col, (x, bar_y, w, config.ACTION_BAR_H), 1)
                if not self.clip_files and it in ("CLIP", "TX", "DELETE"):
                    col = config.COLOR_FAINT
                t = self.font_action.render(it, True, col)
                self.screen.blit(t, t.get_rect(center=(x + w // 2, bar_y + config.ACTION_BAR_H // 2)))
                x += w + config.ACTION_BAR_PAD
            self._draw_text(">", x, bar_y + 4, self.font_action, config.COLOR_DIM)

    def _handle_clip_browser_key(self, key):
        if self._confirm_active:
            self._handle_confirm_key(key)
            return
        if self.clip_scrolling:
            if key in (pygame.K_RETURN, pygame.K_ESCAPE):
                self.clip_scrolling = False
            elif self.clip_files and key in (pygame.K_LEFT, pygame.K_RIGHT):
                self.clip_idx = (self.clip_idx + (-1 if key == pygame.K_LEFT else 1)) % len(self.clip_files)
                self._load_clip_preview()
            return
        if self._filter_pick_key(key, self._refilter_clips):
            return
        if key == pygame.K_ESCAPE:
            self._enter_gallery()
            return
        order = [self.FOLDER_ITEM_FILTER] + list(range(len(self.CLIP_ITEMS)))
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            i = order.index(self.clip_focus) if self.clip_focus in order else 1
            i += -1 if key == pygame.K_LEFT else 1
            self.clip_focus = order[i % len(order)]
        elif key == pygame.K_RETURN:
            it = self.clip_focus
            if it == self.FOLDER_ITEM_FILTER:
                self.filter_pick = self.gallery_filter
            elif it == 0 and self.clip_files:
                self.clip_scrolling = True
            elif it == 1 and self.clip_preview is not None:
                self._clip_to_tx(self.clip_preview)
            elif it == 2 and self.clip_files:
                path = self.clip_files[self.clip_idx]
                self._show_confirm(f"DELETE {path.name[:18]}?", lambda: self._clip_delete(path))
            elif it == 3:
                self._enter_gallery()

    def _clip_to_tx(self, clip):
        """CLIPS > TX: the clip becomes the TX clip, in its own FAST SCAN mode."""
        self.tx_clip = Clip(clip.frames, clip.mode, clip.tag, clip.path, fps=clip.fps, sound=clip.sound)
        if fsx.MODE_FS in self.tx_modes:
            self.tx_mode_idx = self.tx_modes.index(fsx.MODE_FS)
        self.fs_set['color'] = 'B/W' if clip.mode == fsx.MODE_BW else 'CLR'
        if clip.sound is not None:
            if not self.fs_set['sound']:
                self.fs_set['sound'] = 'VOICE'  # it has sound: send it
        self.view = 'tx'
        self.view_fit = self._std_rect()
        self.state = AppState.IDLE
        self.menu_hidden = False
        self.nav_mode = NavMode.MENU
        self.focus_index = FOCUS_BTN_START + BTN_TX
        self.curved_menu.set_buttons(config.MAIN_BUTTONS)
        self.curved_menu.transparent_bg = False
        self.curved_menu.replay_plotter()

    def _clip_delete(self, path):
        try:
            Path(path).unlink()
            snd = Path(fsx.sound_path(path))
            if snd.is_file():
                snd.unlink()                # its sound goes with it
            print(f"[CLIPS] deleted {Path(path).name}")
        except Exception as e:
            print(f"[CLIPS] delete error: {e}")
        self.clip_files = self._clip_list()
        self.clip_idx = min(self.clip_idx, max(0, len(self.clip_files) - 1))
        self._load_clip_preview()

    FOLDER_ITEM_IMAGE = 0
    FOLDER_ITEM_TX = 1
    FOLDER_ITEM_DELETE = 2
    FOLDER_ITEM_HDE = 3
    FOLDER_ITEM_BACK = 4
    FOLDER_ITEM_FILTER = -1      # SENT / RECEIVED / ALL row at the top

    def _enter_folder_browser(self, folder_name):
        """Enter file list view for a folder"""
        self.state = AppState.FOLDER_BROWSER
        self.folder_name = folder_name
        self.filter_pick = None
        self.folder_files = self._filtered_folder_images(folder_name)
        self.folder_file_idx = 0
        self.folder_items = ["IMAGE", "TX", "DELETE", "HDE", "BACK"]
        self.folder_focus = self.FOLDER_ITEM_IMAGE
        self.folder_scrolling = False
        self.folder_preview_surf = None
        self._load_folder_preview()

    def _folder_text(self, filepath):
        """Text saved with a picture (same name, .txt), or ''."""
        try:
            t = Path(filepath).with_suffix('.txt')
            if t.is_file():
                return t.read_text(encoding='utf-8')
        except Exception:
            pass
        return ''

    def _load_folder_preview(self):
        """Load preview surface for currently highlighted file"""
        self.folder_preview_surf = None
        self.folder_preview_text = ''
        self.folder_text_t0 = time.time()
        if not self.folder_files or self.folder_file_idx >= len(self.folder_files):
            return
        try:
            from PIL import Image
            filepath = self.folder_files[self.folder_file_idx]
            self.folder_preview_text = self._folder_text(filepath)
            img = _open_upright(str(filepath))
            img_arr = np.array(img)
            # Scale to fit preview area (smaller when a text box goes below it)
            pw, ph = (360, 190) if self.folder_preview_text else (360, 240)
            src_h, src_w = img_arr.shape[:2]
            scale = min(pw / src_w, ph / src_h)
            new_w = int(src_w * scale)
            new_h = int(src_h * scale)
            surf = pygame.surfarray.make_surface(np.transpose(img_arr, (1, 0, 2)))
            self.folder_preview_surf = _tpic(pygame.transform.scale(surf, (new_w, new_h)))
        except Exception as e:
            print(f"[FOLDER] Preview load error: {e}")

    def _load_folder_hde_surf(self):
        """Load fullscreen surface for HDE mode"""
        if not self.folder_files or self.folder_file_idx >= len(self.folder_files):
            return None
        try:
            from PIL import Image
            filepath = self.folder_files[self.folder_file_idx]
            img = _open_upright(str(filepath))
            img_arr = np.array(img)
            # Cover the whole circle, centred both ways (Jase, 2026-11-30)
            top, end = _edge_rows(img_arr)
            surf, x, y = _cover_surface(img_arr[top:end])
            self._hde_xy = (x, y)
            return _tpic(surf)
        except Exception as e:
            print(f"[FOLDER] HDE load error: {e}")
            return None

    def _draw_folder_browser(self):
        """Draw folder browser: image preview + flat action items"""
        self._draw_crosshatch_background()

        # Title
        title = self.folder_name
        if self.folder_tx_active:
            title += f" TX {int(self.tx_progress*100)}%"
        self._draw_text_centered(title, FOLDER_TITLE_Y2,
                                self.font_title, config.COLOR_BRIGHT)
        self._draw_filter_row(FILTER_ROW_Y, self.folder_focus == self.FOLDER_ITEM_FILTER
                              and not self.folder_scrolling)

        files = self.folder_files

        if not files:
            self._draw_text_centered("EMPTY", 200, self.font_medium, config.COLOR_DIM)
        else:
            # Image preview area
            preview_y = 85
            preview_h = 190 if self.folder_preview_text else 240
            preview_cx = config.SCREEN_CENTER_X

            # Draw image window with highlight if focused/scrolling
            if self.folder_preview_surf is not None:
                pw = self.folder_preview_surf.get_width()
                ph = self.folder_preview_surf.get_height()
                draw_x = preview_cx - pw // 2
                draw_y = preview_y + (preview_h - ph) // 2
                pygame.draw.rect(self.screen, (0, 0, 0),
                                (draw_x - 1, draw_y - 1, pw + 2, ph + 2))
                self.screen.blit(self.folder_preview_surf, (draw_x, draw_y))

                # Highlight border when IMAGE is focused or scrolling
                if self.folder_scrolling:
                    border_color = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                    pygame.draw.rect(self.screen, border_color,
                                    (draw_x - 3, draw_y - 3, pw + 6, ph + 6), 2)
                elif self.folder_focus == self.FOLDER_ITEM_IMAGE:
                    pygame.draw.rect(self.screen, config.COLOR_DIM,
                                    (draw_x - 3, draw_y - 3, pw + 6, ph + 6), 1)

            # Attached text, typed out below the picture in a black box
            if self.folder_preview_text:
                self._draw_typed_text_box(self.folder_preview_text, preview_y + preview_h + 6)
                preview_h += 56

            # Filename and counter below preview
            filename_y = preview_y + preview_h + 8
            name = files[self.folder_file_idx].name
            if len(name) > 30:
                name = name[:27] + "..."
            counter = f"{self.folder_file_idx + 1}/{len(files)}"

            self._draw_text_centered(name, filename_y, self.font_small, config.COLOR_DIM)
            self._draw_text_centered(counter, filename_y + 16, self.font_tiny, config.COLOR_DIM)


        # TX progress bar
        if self.folder_tx_active and self.tx_progress > 0:
            bar_w = int(config.SCREEN_WIDTH * 0.7 * self.tx_progress)
            bar_x = (config.SCREEN_WIDTH - int(config.SCREEN_WIDTH * 0.7)) // 2
            pygame.draw.rect(self.screen, config.COLOR_TEXT,   # theme colour, was red (Jase)
                            (bar_x, FOLDER_TITLE_Y2 + 13, bar_w, 3))

        # Action bar (flat items)
        if not self.folder_scrolling:
            self._draw_folder_items()

    def _wrap(self, text, font, width):
        lines = []
        for para in text.split(chr(10)):
            cur = ''
            for wd in para.split(' '):
                t = (cur + ' ' + wd).strip()
                if font.size(t)[0] <= width or not cur:
                    cur = t
                else:
                    lines.append(cur)
                    cur = wd
            lines.append(cur)
        return lines

    def _draw_typed_text_box(self, text, y):
        """Black box with the first 2 lines of the text appearing as if typed
        (teletype style); [...] when it runs on (Jase, 2026-12-05: was the
        newest 3 lines, so long texts lost their start)."""
        box_w, box_h = 340, 38
        x = (config.SCREEN_WIDTH - box_w) // 2
        pygame.draw.rect(self.screen, (0, 0, 0), (x, y, box_w, box_h))
        pygame.draw.rect(self.screen, config.COLOR_DIM, (x, y, box_w, box_h), 1)
        t_start = getattr(self, 'folder_text_t0', 0)
        n = int((time.time() - t_start) * 40)
        if _mtx is not None:
            mt = self.mt_box
            width = lambda t: mt.width(t)
        else:
            mt = None
            width = lambda t: self.font_small.size(t)[0]
        full, _ = self._fit_two(text, lambda i, t: width(t) <= box_w - 22)
        total = sum(len(l) for l in full)
        lines, left = [], n
        for l in full:
            if left <= 0 and lines:
                break
            lines.append(l[:max(0, left)])
            left -= len(l)
        typing = n < total
        now = time.time()
        for i, line in enumerate(lines):
            ly = y + 4 + i * 15
            if not line:
                continue
            lx = random.choice((-1, 1)) if random.random() < 0.008 else 0
            if mt is not None:
                # main-menu style text (Jase, 2026-11-30): outline + fill, pulse,
                # each new line renders in once while the text types out
                mt.draw(self.screen, line, x + 6 + lx, ly, config.COLOR_TEXT,
                        line_index=i, t0=self.box_seen.t0((t_start, i), now), now=now)
            else:
                self._draw_text(line, x + 6 + lx, ly, self.font_small, config.COLOR_TEXT)
        if typing or int(self.pulse_time * 3) % 2 == 0:
            # blinking cursor
            last = lines[-1] if lines else ''
            cx = x + 6 + (width(last) + 2 if last else 0)
            cy = y + 4 + (len(lines) - 1) * 15 if lines else y + 4
            pygame.draw.rect(self.screen, config.COLOR_TEXT, (cx, cy + 2, 6, 10))

    def _draw_folder_items(self):
        """Draw flat selectable items below image"""
        items = self.folder_items
        bar_y = config.ACTION_BAR_Y
        total_w = 0
        btn_widths = []
        for a in items:
            w = self.font_action.size(a)[0] + 20
            btn_widths.append(w)
            total_w += w
        total_w += config.ACTION_BAR_PAD * (len(items) - 1) + 30

        start_x = (config.SCREEN_WIDTH - total_w) // 2
        arrow_color = config.COLOR_DIM
        self._draw_text("<", start_x, bar_y + 4, self.font_action, arrow_color)
        x = start_x + 15

        for i, item in enumerate(items):
            w = btn_widths[i]
            is_focused = (self.folder_focus == i)

            if is_focused:
                color = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                pygame.draw.rect(self.screen, color, (x, bar_y, w, config.ACTION_BAR_H), 1)
            else:
                color = config.COLOR_DIM

            # Dim TX/DELETE/HDE if no files
            if not self.folder_files and i in (self.FOLDER_ITEM_TX, self.FOLDER_ITEM_DELETE,
                                                self.FOLDER_ITEM_HDE, self.FOLDER_ITEM_IMAGE):
                color = config.COLOR_FAINT

            label_surf = self.font_action.render(item, True, color)
            label_rect = label_surf.get_rect(center=(x + w // 2, bar_y + config.ACTION_BAR_H // 2))
            self.screen.blit(label_surf, label_rect)
            x += w + config.ACTION_BAR_PAD

        self._draw_text(">", x, bar_y + 4, self.font_action, arrow_color)

    def _handle_folder_browser_key(self, key):
        if self._confirm_active:
            if key == pygame.K_RETURN:
                self._handle_confirm_enter()
            elif key == pygame.K_LEFT or key == pygame.K_RIGHT:
                self._confirm_focus = 1 - self._confirm_focus
            elif key == pygame.K_ESCAPE:
                self._confirm_active = False
            return

        files = self.folder_files

        if self.folder_scrolling:
            # â”€â”€â”€ Image scroll mode â”€â”€â”€
            if key == pygame.K_RETURN or key == pygame.K_ESCAPE:
                self.folder_scrolling = False
                return
            if not files:
                return
            if key == pygame.K_LEFT:
                self.folder_file_idx = (self.folder_file_idx - 1) % len(files)
                self._load_folder_preview()
            elif key == pygame.K_RIGHT:
                self.folder_file_idx = (self.folder_file_idx + 1) % len(files)
                self._load_folder_preview()
            return

        # ─── Filter row picked: knob scrolls SENT / RECEIVED / ALL ───
        if self._filter_pick_key(key, self._refilter_folder):
            return

        # â”€â”€â”€ Flat item navigation â”€â”€â”€
        if key == pygame.K_ESCAPE:
            self._enter_gallery()
            return

        # order: filter row (top), then the bar items
        order = [self.FOLDER_ITEM_FILTER] + list(range(len(self.folder_items)))
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            i = order.index(self.folder_focus) if self.folder_focus in order else 1
            i += -1 if key == pygame.K_LEFT else 1
            self.folder_focus = order[i % len(order)]
        elif key == pygame.K_RETURN:
            idx = self.folder_focus
            if idx == self.FOLDER_ITEM_FILTER:
                self.filter_pick = self.gallery_filter
            elif idx == self.FOLDER_ITEM_IMAGE:
                if files:
                    self.folder_scrolling = True
            elif idx == self.FOLDER_ITEM_TX:
                self._folder_transmit()
            elif idx == self.FOLDER_ITEM_DELETE:
                self._folder_delete_file()
            elif idx == self.FOLDER_ITEM_HDE:
                if files:
                    self._enter_folder_hde()
            elif idx == self.FOLDER_ITEM_BACK:
                self._enter_gallery()

    def _folder_transmit(self):
        """Load selected file to canvas for TX"""
        if not self.folder_files or self.folder_file_idx >= len(self.folder_files):
            return
        filepath = self.folder_files[self.folder_file_idx]
        saved_text = self._folder_text(filepath)
        self._load_image_to_canvas(image_path=str(filepath), folder_name=self.folder_name)
        if saved_text:
            # a picture saved with a text sends it along again
            self.tx_text = saved_text

    def _do_folder_transmit(self, image_path):
        """Background TX from folder browser (kept for direct TX if needed)"""
        self.folder_tx_active = True
        self.tx_progress = 0.0
        mode_name = self.tx_modes[self.tx_mode_idx]
        mode = TX_MODE_FROM_NAME[mode_name]

        audio_dir = self.gallery_audio_dir / self.folder_name
        audio_dir.mkdir(parents=True, exist_ok=True)

        try:
            from PIL import Image
            img = _open_upright(image_path)
            img_arr = np.array(img)
        except Exception as e:
            print(f"[TX] Failed to load: {e}")
            self.folder_tx_active = False
            return

        def _tx_thread():
            try:
                def progress(row, total):
                    self.tx_progress = row / max(1, total)

                samples = self.encoder.encode(img_arr, mode, progress_callback=progress)
                self.tx_progress = 1.0
                self.audio_out.play(samples, blocking=True)

                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                out_path = str(audio_dir / f"tx_{mode_name.replace(' ', '_')}_{ts}.wav")
                save_wav_samples(samples, out_path, config.SAMPLE_RATE)
                print(f"[TX] Folder audio saved: {out_path}")
            except Exception as e:
                print(f"[TX] Folder TX error: {e}")
            finally:
                self.folder_tx_active = False
                self.tx_progress = 0.0

        self.tx_thread = threading.Thread(target=_tx_thread, daemon=True)
        self.tx_thread.start()

    def _folder_delete_file(self):
        """Delete selected file"""
        if not self.folder_files or self.folder_file_idx >= len(self.folder_files):
            return
        filepath = self.folder_files[self.folder_file_idx]
        self._show_confirm(f"DELETE {filepath.name[:20]}?",
                          lambda: self._folder_do_delete(filepath))

    def _folder_do_delete(self, filepath):
        try:
            stem = filepath.stem
            audio_folder = self.gallery_audio_dir / self.folder_name
            if audio_folder.is_dir():
                for audio_file in audio_folder.glob(f"{stem}_*.wav"):
                    try:
                        audio_file.unlink()
                        print(f"[FOLDER] Deleted audio: {audio_file.name}")
                    except Exception as ae:
                        print(f"[FOLDER] Audio delete error: {ae}")
            filepath.unlink()
            side = filepath.with_suffix('.txt')
            if side.is_file():
                side.unlink()
            print(f"[FOLDER] Deleted: {filepath}")
        except Exception as e:
            print(f"[FOLDER] Delete error: {e}")
        # Refresh
        self.folder_files = self._filtered_folder_images(self.folder_name)
        self.folder_file_idx = min(self.folder_file_idx, max(0, len(self.folder_files) - 1))
        self._load_folder_preview()

    # â”€â”€â”€ FOLDER HDE (fullscreen image viewer) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _enter_folder_hde(self):
        """Enter fullscreen image viewer"""
        self.state = AppState.FOLDER_HDE
        self.folder_hde_surf = self._load_folder_hde_surf()
        self._hde_pan = 0

    def _draw_folder_hde(self):
        """Draw fullscreen image - fills 480x480 circle"""
        self.screen.fill((0, 0, 0))
        if self.folder_hde_surf is not None:
            sw = self.folder_hde_surf.get_width()
            sh = self.folder_hde_surf.get_height()
            draw_x = (config.SCREEN_WIDTH - sw) // 2
            draw_y = (config.SCREEN_HEIGHT - sh) // 2
            self.screen.blit(self.folder_hde_surf, (draw_x, draw_y))

        text = getattr(self, 'folder_preview_text', '')
        if text:
            # attached text curves along the bottom; the name moves to the top
            self._draw_arc_text(text)
            if self.folder_files and self.folder_file_idx < len(self.folder_files):
                name = self.folder_files[self.folder_file_idx].name[:35]
                counter = f"{self.folder_file_idx + 1}/{len(self.folder_files)}"
                self._draw_shadow_text(name, config.SCREEN_CENTER_X, 34, self.font_small,
                                       config.COLOR_BRIGHT)
                self._draw_shadow_text(counter, config.SCREEN_CENTER_X, 50, self.font_tiny,
                                       config.COLOR_DIM)
            return

        # Filename overlay with shadow
        if self.folder_files and self.folder_file_idx < len(self.folder_files):
            name = self.folder_files[self.folder_file_idx].name
            if len(name) > 35:
                name = name[:32] + "..."
            counter = f"{self.folder_file_idx + 1}/{len(self.folder_files)}"
            self._draw_text_centered(name, config.SCREEN_HEIGHT - 40,
                                    self.font_small, (0, 0, 0))
            self._draw_text_centered(name, config.SCREEN_HEIGHT - 41,
                                    self.font_small, config.COLOR_BRIGHT)
            self._draw_text_centered(counter, config.SCREEN_HEIGHT - 24,
                                    self.font_tiny, config.COLOR_DIM)

    def _handle_folder_hde_key(self, key):
        if key == pygame.K_RETURN or key == pygame.K_ESCAPE:
            # Exit HDE back to folder browser
            self.state = AppState.FOLDER_BROWSER
            self._load_folder_preview()
            return

        files = self.folder_files
        if not files:
            return

        if key == pygame.K_LEFT:
            self.folder_file_idx = (self.folder_file_idx - 1) % len(files)
            self.folder_hde_surf = self._load_folder_hde_surf()
        elif key == pygame.K_RIGHT:
            self.folder_file_idx = (self.folder_file_idx + 1) % len(files)
            self.folder_hde_surf = self._load_folder_hde_surf()
        self.folder_preview_text = self._folder_text(files[self.folder_file_idx])

    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
    # CAMERA SYSTEM
    # â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

    def _enter_camera(self):
        """Switch to camera live view, swap curved menu to camera buttons"""
        self.curved_menu.set_buttons(config.CAMERA_BUTTONS)
        self.curved_menu.transparent_bg = True
        self.curved_menu.replay_plotter()
        self.camera_btn_focus = CAM_BTN_CAPTURE
        self.camera.clear_still()
        self.camera.bw_mode = False
        self.menu_hidden = False

        if self.camera.start_preview():
            self.state = AppState.CAMERA_LIVE
        else:
            # Camera unavailable - show error briefly, return to gallery
            print("[CAMERA] Failed to start - returning to gallery")
            self.curved_menu.set_buttons(config.MAIN_BUTTONS)
            self.curved_menu.transparent_bg = False
            self._enter_gallery()

    def _exit_camera(self):
        """Leave camera mode, restore main menu"""
        self.camera.stop_preview()
        self.camera.clear_still()
        self.curved_menu.set_buttons(config.MAIN_BUTTONS)
        self.curved_menu.transparent_bg = False
        self.curved_menu.replay_plotter()

    def _draw_camera_view(self):
        """Draw camera live or still preview - fills full circle"""
        # Camera fills entire screen, round mask clips it
        use_still = (self.state == AppState.CAMERA_STILL)

        if use_still:
            frame = self.camera.get_still_rgb()
        else:
            frame = self.camera.get_preview_rgb()

        if frame is not None:
            fh, fw = frame.shape[:2]
            screen_w = config.SCREEN_WIDTH
            screen_h = config.SCREEN_HEIGHT

            # Cover the whole circle, centred (Jase, 2026-11-30)
            scale = max(screen_w / float(fw), screen_h / float(fh))
            scaled_w = max(screen_w, int(math.ceil(fw * scale)))
            scaled_h = max(screen_h, int(math.ceil(fh * scale)))

            # Convert numpy to pygame surface
            surf = pygame.surfarray.make_surface(np.transpose(_tarr(frame), (1, 0, 2)))
            # Use pygame.transform.scale (C-level, much faster than numpy resize)
            scaled_surf = pygame.transform.scale(surf, (scaled_w, scaled_h))

            # Center horizontally - sides may extend beyond screen (clipped by round mask)
            draw_x = (screen_w - scaled_w) // 2
            draw_y = (screen_h - scaled_h) // 2

            self.screen.blit(scaled_surf, (draw_x, draw_y))
        else:
            # No frame - draw crosshatch with placeholder
            self._draw_crosshatch_background()
            pygame.draw.rect(self.screen, config.COLOR_FAINT,
                            (40, 75, 400, 275), 1)
            self._draw_text_centered("NO SIGNAL", config.SCREEN_CENTER_Y,
                                    self.font_medium, config.COLOR_DIM)

        # Title overlay
        bw_label = " [B/W]" if self.camera.bw_mode else ""
        if self.camera_tx_active:
            title = f"TX {int(self.tx_progress*100)}%{bw_label}"
        elif self.state == AppState.CAMERA_STILL:
            title = f"CAPTURED{bw_label}"
        else:
            title = f"CAMERA{bw_label}"
        # Draw title with shadow for readability over image
        self._draw_text_centered(title, config.CAMERA_TITLE_Y + 1,
                                self.font_title, (0, 0, 0))
        self._draw_text_centered(title, config.CAMERA_TITLE_Y,
                                self.font_title, config.COLOR_BRIGHT)

        # TX progress bar across top
        if self.camera_tx_active and self.tx_progress > 0:
            bar_w = int(config.SCREEN_WIDTH * self.tx_progress)
            pygame.draw.rect(self.screen, config.COLOR_TEXT,   # theme colour, was red (Jase)
                            (0, config.CAMERA_TITLE_Y + 18, bar_w, 3))

        # CRT effects over camera feed
        self.crt.apply_all(self.screen)

    def _handle_camera_key(self, key):
        """Handle keys in camera live/still mode (curved menu navigation)"""
        if self._mode_pick_key(key):
            return
        if key == pygame.K_ESCAPE:
            if self.camera_tx_active:
                return  # Can't leave during TX
            self._exit_camera()
            self._enter_gallery()
            return

        num_cam_btns = len(config.CAMERA_BUTTONS)
        if key == pygame.K_LEFT:
            self.camera_btn_focus = (self.camera_btn_focus - 1) % num_cam_btns
        elif key == pygame.K_RIGHT:
            self.camera_btn_focus = (self.camera_btn_focus + 1) % num_cam_btns
        elif key == pygame.K_RETURN:
            self._activate_camera_button(self.camera_btn_focus)

    def _activate_camera_button(self, btn_idx):
        """Handle camera curved menu button press"""
        if btn_idx == CAM_BTN_CAPTURE:
            if self.state == AppState.CAMERA_LIVE:
                # Capture still
                if self.camera.capture_still():
                    self.state = AppState.CAMERA_STILL
                    print("[CAMERA] Still captured")
            elif self.state == AppState.CAMERA_STILL:
                # Retake - go back to live
                self.camera.clear_still()
                self.state = AppState.CAMERA_LIVE

        elif btn_idx == CAM_BTN_SAVE:
            if self.state == AppState.CAMERA_STILL and self.camera.has_still():
                self._enter_folder_picker(AppState.CAMERA_STILL)

        elif btn_idx == CAM_BTN_TX:
            if self.state == AppState.CAMERA_STILL and self.camera.has_still():
                img_arr = self.camera.get_still_for_tx()
                if img_arr is not None:
                    self._exit_camera()
                    self._load_image_to_canvas(image_array=img_arr, from_camera=True)

        elif btn_idx == CAM_BTN_BACK:
            if not self.camera_tx_active:
                self._exit_camera()
                self._enter_gallery()

        elif btn_idx == CAM_BTN_BW:
            self.camera.toggle_bw()

        elif btn_idx == CAM_BTN_MODE:
            if self.mode_pick is None:
                self._start_mode_pick('cam')
            else:
                self._end_mode_pick(True)

    # â”€â”€â”€ FOLDER PICKER (for saves) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _enter_folder_picker(self, return_state):
        """Enter folder picker to choose save destination"""
        self._picker_return_state = return_state
        self.state = AppState.FOLDER_PICKER
        folders = self._get_folders()
        self.picker_items = list(folders)
        self.picker_actions = ["SELECT", "CREATE", "BACK"]
        self.picker_focus = 0
        self.picker_selected = 0 if folders else -1

        # Hide curved menu for picker
        self.menu_hidden = True

    def _draw_folder_picker(self):
        """Draw folder picker grid"""
        self._draw_crosshatch_background()

        self._draw_text_centered("SAVE TO...", config.GALLERY_TITLE_Y,
                                self.font_title, config.COLOR_BRIGHT)

        items = self.picker_items
        actions = self.picker_actions
        total = len(items) + len(actions)
        focus = self.picker_focus

        if not items:
            self._draw_text_centered("NO FOLDERS", 200, self.font_medium, config.COLOR_DIM)
            self._draw_text_centered("Use CREATE to make one", 225, self.font_small, config.COLOR_FAINT)
        else:
            # Grid (same style as gallery)
            cols = config.GALLERY_GRID_COLS
            box_w = config.GALLERY_BOX_W
            box_h = config.GALLERY_BOX_H
            pad_x = config.GALLERY_BOX_PAD_X
            pad_y = config.GALLERY_BOX_PAD_Y
            grid_y = config.GALLERY_GRID_Y

            total_grid_w = cols * box_w + (cols - 1) * pad_x
            grid_x_start = (config.SCREEN_WIDTH - total_grid_w) // 2

            for i, item in enumerate(items):
                row = i // cols
                col = i % cols
                bx = grid_x_start + col * (box_w + pad_x)
                by = grid_y + row * (box_h + pad_y)

                if by > config.ACTION_BAR_Y - 20:
                    continue

                is_focused = (focus == i)
                is_selected = (self.picker_selected == i)

                if is_focused:
                    border_color = self._pulse_color(config.COLOR_HIGHLIGHT, 3.0, 0.3)
                    text_color = config.COLOR_HIGHLIGHT
                elif is_selected:
                    border_color = config.COLOR_BRIGHT
                    text_color = config.COLOR_BRIGHT
                else:
                    border_color = config.COLOR_DIM
                    text_color = config.COLOR_DIM

                pygame.draw.rect(self.screen, border_color, (bx, by, box_w, box_h), 1)
                if is_selected:
                    fill_surf = pygame.Surface((box_w - 2, box_h - 2), pygame.SRCALPHA)
                    fill_surf.fill((*config.COLOR_FAINT, 80))
                    self.screen.blit(fill_surf, (bx + 1, by + 1))

                label = item if len(item) <= 14 else item[:11] + "..."
                label_surf = self.font_small.render(label, True, text_color)
                label_rect = label_surf.get_rect(center=(bx + box_w // 2, by + box_h // 2))
                self.screen.blit(label_surf, label_rect)

        # Action bar
        self._draw_action_bar(actions, focus, len(items))

    def _handle_folder_picker_key(self, key):
        items = self.picker_items
        actions = self.picker_actions
        total = len(items) + len(actions)

        if key == pygame.K_ESCAPE:
            self._exit_folder_picker()
            return

        if total == 0:
            return

        if key == pygame.K_LEFT:
            self.picker_focus = (self.picker_focus - 1) % total
            if self.picker_focus < len(items):
                self.picker_selected = self.picker_focus
        elif key == pygame.K_RIGHT:
            self.picker_focus = (self.picker_focus + 1) % total
            if self.picker_focus < len(items):
                self.picker_selected = self.picker_focus
        elif key == pygame.K_RETURN:
            if self.picker_focus < len(items):
                # Focus on a folder - select and save to it
                self.picker_selected = self.picker_focus
                self._picker_save()
            else:
                action_idx = self.picker_focus - len(items)
                action = actions[action_idx]
                if action == "SELECT":
                    self._picker_save()
                elif action == "CREATE":
                    self._picker_create()
                elif action == "BACK":
                    self._exit_folder_picker()

    def _picker_save(self):
        """Save to selected folder (camera still or canvas image)"""
        if self.picker_selected < 0 or self.picker_selected >= len(self.picker_items):
            return
        folder_name = self.picker_items[self.picker_selected]

        # Check if this is a canvas save (from SAV button)
        if self._save_pending_image is not None:
            self._do_save_to_folder(folder_name)
            self._exit_folder_picker()
            return

        # Otherwise camera save
        img_arr = self.camera.get_still_for_save()
        if img_arr is not None:
            try:
                from PIL import Image
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                save_dir = self.gallery_images_dir / folder_name
                save_dir.mkdir(parents=True, exist_ok=True)
                filepath = save_dir / f"img_{ts}.png"
                img = Image.fromarray(img_arr)
                img.save(str(filepath))
                print(f"[SAV] Camera still saved: {filepath}")
            except Exception as e:
                print(f"[SAV] Error: {e}")

        self._exit_folder_picker()

    def _picker_create(self):
        """Create new folder in picker"""
        name = self._get_next_album_name()
        folder_path = self.gallery_images_dir / name
        folder_path.mkdir(parents=True, exist_ok=True)
        (self.gallery_audio_dir / name).mkdir(parents=True, exist_ok=True)
        print(f"[PICKER] Created: {name}")
        # Refresh
        folders = self._get_folders()
        self.picker_items = list(folders)
        if name in self.picker_items:
            self.picker_selected = self.picker_items.index(name)
            self.picker_focus = self.picker_selected

    def _album_save_pick(self, album):
        if self._save_pending_clip is not None:
            rec = self._save_pending_clip
            self._save_pending_clip = None
            rec.saved = True          # (GIF writing takes ~2 s on the Pi: in the background)

            def run():
                if self._store_clip(rec.clip, 'RCVD', album):
                    self._note_clip("SAVED")
                else:
                    rec.saved = False
            threading.Thread(target=run, daemon=True).start()
        elif self._save_pending_image is not None:
            self._do_save_to_folder(album)
        self._exit_folder_picker()

    def _exit_folder_picker(self):
        """Return from folder picker"""
        self.album_picker = None
        self._save_pending_clip = None
        self._save_pending_image = None  # Clear any pending save
        self._save_pending_text = ''
        self._save_pending_rec = None
        self.state = self._picker_return_state
        self.menu_hidden = False
        if self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
            self.curved_menu.set_buttons(config.CAMERA_BUTTONS)
            self.curved_menu.transparent_bg = True
            self.curved_menu.replay_plotter()
        else:
            self.curved_menu.set_buttons(config.MAIN_BUTTONS)
            self.curved_menu.transparent_bg = False
            self.curved_menu.replay_plotter()

    # â”€â”€â”€ CONFIRMATION DIALOG â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _show_confirm(self, text, callback, no_callback=None):
        """Show YES/NO confirmation overlay"""
        self._confirm_active = True
        self._confirm_text = text
        self._confirm_callback = callback
        self._confirm_no_callback = no_callback
        self._confirm_focus = 0  # Default to NO

    def _draw_confirm_dialog(self):
        """Draw confirmation dialog overlay"""
        if not self._confirm_active:
            return

        # Semi-transparent background
        overlay = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 160))
        self.screen.blit(overlay, (0, 0))

        cy = config.SCREEN_CENTER_Y
        box_w, box_h = 280, 80
        bx = (config.SCREEN_WIDTH - box_w) // 2
        by = cy - box_h // 2

        pygame.draw.rect(self.screen, config.COLOR_DIM, (bx, by, box_w, box_h), 1)
        pygame.draw.rect(self.screen, _tc((10, 6, 0)), (bx + 1, by + 1, box_w - 2, box_h - 2))

        self._draw_text_centered(self._confirm_text, by + 22,
                                self.font_medium, config.COLOR_BRIGHT)

        # YES / NO buttons
        no_color = config.COLOR_HIGHLIGHT if self._confirm_focus == 0 else config.COLOR_DIM
        yes_color = config.COLOR_HIGHLIGHT if self._confirm_focus == 1 else config.COLOR_DIM

        no_x = bx + box_w // 2 - 50
        yes_x = bx + box_w // 2 + 20
        btn_y = by + 48

        self._draw_text("NO", no_x, btn_y, self.font_medium, no_color)
        self._draw_text("YES", yes_x, btn_y, self.font_medium, yes_color)

    def _handle_confirm_key(self, key):
        if not self._confirm_active:
            return False
        if key == pygame.K_LEFT:
            self._confirm_focus = 0
            return True
        elif key == pygame.K_RIGHT:
            self._confirm_focus = 1
            return True
        elif key == pygame.K_RETURN:
            self._handle_confirm_enter()
            return True
        elif key == pygame.K_ESCAPE:
            if self._confirm_no_callback:
                self._confirm_no_callback()
            self._confirm_active = False
            self._confirm_callback = None
            self._confirm_no_callback = None
            return True
        return False

    def _handle_confirm_enter(self):
        if self._confirm_focus == 1 and self._confirm_callback:
            self._confirm_callback()
        elif self._confirm_focus == 0 and self._confirm_no_callback:
            self._confirm_no_callback()
        self._confirm_active = False
        self._confirm_callback = None
        self._confirm_no_callback = None

    # â”€â”€â”€ EVENTS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _number_box_event(self, event):
        """Dialled/typed numbers pick the mode from the list the MODE box shows:
        RX on: 0 AUTO, 1 Robot 36 ... ; otherwise TX: 1 Robot 36 ... (Jase, 2026-11-30)."""
        box = self.number_box
        if box is None or self._confirm_active:
            return False
        if self.state in (AppState.GALLERY, AppState.FOLDER_BROWSER,
                          AppState.FOLDER_HDE, AppState.FOLDER_PICKER,
                          AppState.CLIP_BROWSER, AppState.CLIP_REC):
            return False
        if not box.active:
            if event.type != _DIAL_PULSE and _event_digit(event) is None:
                return False
            if self.state == AppState.RECEIVING:
                box.set_list(self.rx_modes, first=0, on_pick=self._pick_rx_number)
            else:
                box.set_list(self.tx_modes, first=1, on_pick=self._pick_tx_number)
        return box.handle_event(event)

    def _pick_rx_number(self, n):
        if self.mode_pick is not None:
            self._end_mode_pick(False)
        self._set_rx_mode(n)
        if self.submenu.active and getattr(self, '_submenu_owner', '') == 'mode':
            self._refresh_rx_mode_menu()
        self._update_menu()

    def _pick_tx_number(self, n):
        if self.mode_pick is not None:
            self._end_mode_pick(False)
        self._set_tx_mode(n - 1)

    def _handle_events(self):
        for event in pygame.event.get():
            if event.type == SHUTTER_EVENT:
                self._shutter_press()
                continue
            raw = event
            event = _remap_arrows(event, vertical=False)
            if event.type == pygame.QUIT:
                self.running = False
                self._quit_app = True
                return
            if self.state == AppState.GALLERY and self.albums.wants_raw():
                self.albums.raw_event(raw)        # RENAME: T9 ring gets the raw events
                continue
            if self._number_box_event(event):
                continue
            if event.type == pygame.KEYDOWN:
                if self.state == AppState.GALLERY:
                    self.albums.key(event.key)
                elif self.state == AppState.FOLDER_BROWSER:
                    self._handle_folder_browser_key(event.key)
                elif self.state == AppState.FOLDER_HDE:
                    self._handle_folder_hde_key(event.key)
                elif self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
                    self._handle_camera_key(event.key)
                elif self.state == AppState.FOLDER_PICKER:
                    if self.album_picker is not None:
                        self.album_picker.key(event.key)
                    else:
                        self._handle_folder_picker_key(event.key)
                elif self.state == AppState.CLIP_BROWSER:
                    self._handle_clip_browser_key(event.key)
                elif self.state == AppState.CLIP_REC:
                    if event.key == pygame.K_ESCAPE:
                        self._end_record(cancel=True)
                    elif event.key == pygame.K_RETURN and not getattr(self, '_rec_armed', True):
                        self._rec_armed = True          # SELECT: start the 5 s
                        print("[CLIP] recording")
                else:
                    self._handle_key(event.key)

    def _handle_key(self, key):
        if self._confirm_active:
            self._handle_confirm_key(key)
            return

        # ─── MODE / PROTOCOL picked: knob scrolls the modes ───
        if self._mode_pick_key(key):
            return

        # ─── settings menu: QUALITY / LENGTH picked, knob scrolls ───
        if self._set_pick_key(key):
            return

        # ─── TX SUBMENU (unfolded above the TX button) ───
        if self.submenu.active:
            if key == pygame.K_LEFT:
                self.submenu.move(-1)
            elif key == pygame.K_RIGHT:
                self.submenu.move(1)
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self._submenu_enter()
            elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
                self.submenu.back()
            return

        # ─── BACK (ESC) ───
        if key == pygame.K_ESCAPE:
            if self.menu_hidden and self.nav_mode == NavMode.MENU and (self.cam_live or self._cam_reviewing()):
                self.menu_hidden = False    # menu back first (camera stays)
                self.curved_menu.replay_plotter()
                return
            if self.cam_live:
                self._cam_close()           # leave the camera (cancels a recording)
                return
            if self.nav_mode == NavMode.CANVAS_SCROLL:
                self.nav_mode = NavMode.MENU
                return
            if self.nav_mode == NavMode.HDE_SCROLL:
                self.menu_hidden = False
                self.nav_mode = NavMode.MENU
                self.curved_menu.replay_plotter()
                return
            if self.state == AppState.RECEIVING:
                self._stop_receive()
                return
            if self.state == AppState.TRANSMITTING:
                self._abort_tx()
                return
            self.running = False
            return

        # ─── SCROLL MODES ───
        # Knob pans inside the picture and steps to the next/previous whole
        # picture at the edge. In CANVAS_SCROLL, Enter (selecting the picture)
        # toggles full screen / whole picture; in HDE, Enter brings the menu back.
        if self.nav_mode in (NavMode.CANVAS_SCROLL, NavMode.HDE_SCROLL):
            if key == pygame.K_LEFT:
                self._scroll(-1)
            elif key == pygame.K_RIGHT:
                self._scroll(1)
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                if self.nav_mode == NavMode.HDE_SCROLL:
                    self.menu_hidden = False
                    self.nav_mode = NavMode.MENU
                    self.tx_big_preview = False  # Exit big preview on return
                    self.curved_menu.replay_plotter()
                else:
                    self._toggle_fit()
            elif key == pygame.K_SPACE:
                self.menu_hidden = False
                self.nav_mode = NavMode.MENU
            return

        # ─── MENU NAVIGATION ───
        if key == pygame.K_LEFT:
            total = self._num_focus_items()
            self.focus_index = (self.focus_index - 1) % total
        elif key == pygame.K_RIGHT:
            total = self._num_focus_items()
            self.focus_index = (self.focus_index + 1) % total
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.cam_live and self._rec_armed:
                self._cam_select()               # recording: SELECT anywhere stops it
            elif self.focus_index == FOCUS_MODEBOX:
                self._open_settings_menu()
            elif self._is_focus_on_canvas() and self.cam_live:
                self._cam_select()
            elif self._is_focus_on_canvas() and self._cam_reviewing():
                # SELECT on the still = back to live for a new one (nothing saved)
                hidden = self.menu_hidden
                self._cam_open()
                if self.cam_live and hidden:
                    self.menu_hidden = True
                    self.focus_index = FOCUS_CANVAS
            elif self._is_focus_on_canvas():
                if self._has_view_content():
                    self.nav_mode = NavMode.CANVAS_SCROLL
                    self.auto_scroll = False
            else:
                btn_idx = self._get_menu_button_index()
                if btn_idx >= 0 and not self._get_button_disabled()[btn_idx]:
                    self._activate_button(btn_idx)

        # Quick keys
        elif key == pygame.K_r:
            self._start_receive()
        elif key == pygame.K_t:
            self._start_transmit()
        elif key == pygame.K_s:
            self._save_image()
        elif key == pygame.K_g:
            self._open_gallery()
        elif key == pygame.K_c:
            self._clear_screen()

    # â”€â”€â”€ MAIN LOOP â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def run(self):
        while self.running:
            self.pulse_time += 1.0 / config.FPS
            self._handle_events()
            self._sync_shutter()

            if self.state == AppState.RECEIVING and self.audio_in.running:
                self._process_rx_audio()

            if self.cam_live:
                self._cam_tick()
            self._clip_sound_tick()
            if self.state == AppState.CAMERA_LIVE:
                self.camera.update_preview()
            elif self.state == AppState.CLIP_REC:
                self._rec_tick()

            if self.state not in (AppState.RECEIVING,):
                self.audio_level *= 0.95

            # â”€â”€â”€ DRAW â”€â”€â”€
            self.screen.fill(config.COLOR_BG)

            if self.state == AppState.GALLERY:
                self.albums.draw(self.screen)
                if not self.albums.wants_raw():
                    self._image_fx()
            elif self.state == AppState.FOLDER_BROWSER:
                self._draw_folder_browser()
            elif self.state == AppState.FOLDER_HDE:
                self._draw_folder_hde()
                self._image_fx()
            elif self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
                self._draw_camera_view()
            elif self.state == AppState.FOLDER_PICKER:
                if self.album_picker is not None:
                    self.album_picker.draw(self.screen)
                else:
                    self._draw_folder_picker()
            elif self.state == AppState.CLIP_BROWSER:
                self._draw_clip_browser()
                self._image_fx()
            elif self.state == AppState.CLIP_REC:
                self._draw_clip_rec()
            else:
                # Normal IDLE / RECEIVING / TRANSMITTING
                is_hde = self.nav_mode == NavMode.HDE_SCROLL
                big_preview = self.tx_big_preview and self.tx_image_loaded
                if not is_hde and not big_preview:
                    self._draw_crosshatch_background()
                self._draw_canvas()
                if not is_hde and not big_preview:
                    self._draw_scroll_glyph()
                if self._view_item() is None:
                    self.crt.apply_all(self.screen)
                else:
                    self._image_fx()

            # Menu on top (camera views use curved menu, gallery/picker don't)
            if self.state in (AppState.CAMERA_LIVE, AppState.CAMERA_STILL):
                self._update_menu()
                self.curved_menu.draw(self.screen,
                                     self._get_button_states(),
                                     self._get_button_disabled())
            elif not self.menu_hidden and self.state not in (
                    AppState.GALLERY, AppState.FOLDER_BROWSER, AppState.FOLDER_PICKER,
                    AppState.FOLDER_HDE, AppState.CLIP_BROWSER, AppState.CLIP_REC):
                self._update_menu()
                if (self.nav_mode == NavMode.MENU and not self._confirm_active
                        and self.mode_pick is None and self.set_pick is None
                        and not self.submenu.active):
                    try:   # 90-degree knob over the curved menu (common/knob_abs.py)
                        from atlas_mini.common import knob_abs
                        knob_abs.claim(self._num_focus_items(), lambda: self.focus_index, 'sstv',
                                       set_index=lambda i: setattr(self, 'focus_index', i))
                    except Exception:
                        pass
                self.curved_menu.draw(self.screen,
                                     self._get_button_states(),
                                     self._get_button_disabled())
                self.submenu.draw(self.screen)

            # Confirm dialog on top
            self._draw_confirm_dialog()

            # Dialled mode number box (centre of the screen)
            if self.number_box is not None:
                self.number_box.update()
                self.number_box.draw(self.screen)

            # LOCK SCREEN: timer paused while receiving/sending; when it
            # runs out (or the knob button is held) leave to the title screen
            if _lock is not None:
                busy = self.state in (AppState.RECEIVING, AppState.TRANSMITTING)
                if _lock.forced() or (_lock.due() and not busy):
                    self.running = False
                elif busy:
                    _lock.activity()
            # MALFUNCTION: CRT faults pause while receiving/sending (Jase, 2026-12-01)
            if self.state in (AppState.RECEIVING, AppState.TRANSMITTING):
                try:
                    from atlas_mini.common import malfunction as _mf
                    _mf.busy()
                except Exception:
                    pass

            # CRT transition: auto-detect state changes
            cur_state = (self.state, self.nav_mode)
            prev_state = (self._prev_state, self._prev_nav_mode)
            if cur_state != prev_state and not self.crt_transition.active:
                # Skip transition for certain changes
                skip = False
                cs, cn = cur_state
                ps, pn = prev_state
                # RX toggle (IDLE<->RECEIVING only, not coming from TX)
                if cs == AppState.RECEIVING and ps == AppState.IDLE and not self._was_tx:
                    skip = True
                if cs == AppState.IDLE and ps == AppState.RECEIVING:
                    skip = True
                # Scroll mode enter/exit (nav_mode changes only)
                if cs == ps and cn != pn:
                    skip = True
                # Camera capture (CAMERA_LIVE<->CAMERA_STILL)
                if {cs, ps} <= {AppState.CAMERA_LIVE, AppState.CAMERA_STILL}:
                    skip = True

                if not skip and self._transition_pre is not None:
                    post = self.screen.copy()
                    self.crt_transition.start(self._transition_pre, post, mode='auto')
                self._transition_pre = self.screen.copy()
                self._prev_state = self.state
                self._prev_nav_mode = self.nav_mode
            elif not self.crt_transition.active:
                self._transition_pre = self.screen.copy()

            self._was_tx = False  # Reset after transition check

            if self.crt_transition.active:
                self.crt_transition.update()
                self.crt_transition.render()

            # Round mask always last
            draw_round_mask(self.screen, config.SCREEN_WIDTH, config.SCREEN_HEIGHT)

            pygame.display.flip()
            self.clock.tick(config.FPS)

        if _radio is not None:
            _radio.claim_shutter(None)      # button = PTT again
        self._fs_finish()
        if self.state == AppState.CLIP_REC:
            self._end_record(cancel=True)
        self._finish_rx_image()
        self._close_text_window()
        if self._worker is not None:
            self._worker.close()
            self._worker = None
        self._save_session()
        self.camera.cleanup()
        self.audio_in.stop()
        self._stop_clip_sound()
        self.audio_out.stop()
        if self._owns_display:
            pygame.quit()

if __name__ == "__main__":
    app = SSTVApp()
    app.run()
