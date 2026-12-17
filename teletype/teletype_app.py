"""
TELETYPE - text over audio for Atlas Mini (third program in the main menu).

Writes, saves, sends and receives text through the sound card in one of three
modes: CONTESTIA, OLIVIA or MFSK16. Same look and controls as SSTV: curved
arc menu at the bottom, amber CRT style.

Band:  RX  TX  COMPOSE  +SSTV  CLR  MORE   (Jase, 2026-12-17, same as the
phone app; the physical back key leaves Teletype, no MENU button)
  RX       listen on / off. Stays on like a chat room: it pauses by itself
           while sending and carries on afterwards (an SSTV header heard
           while listening jumps to SSTV)
  TX       send the message (flashes while sending, press = stop)
  COMPOSE  write the message: the T9 ring, or with a keyboard connected a
           black typing box over the log. Reads DONE (lit) while writing.
           The message waiting to go shows dim under the log ("» ").
  +SSTV    attach the message to SSTV's TX picture (saved automatically)
  CLR      ring SESSION / MESSAGE, each with a CLEAR ... / CANCEL ring
  MORE     ring SAVED / SAVE / PROTOCOL
           SAVED     saved messages and sessions together, newest first,
                     with its own band ALL / ALBUM / CREATE / RENAME / DELETE
                     (album management lives here); open one = LOAD / MOVE /
                     DELETE ring
           SAVE      SESSION / MESSAGE, then SAVE TO (album)
           PROTOCOL  CONTESTIA / OLIVIA / MFSK16, the one in use lit

The "draft" is called the MESSAGE everywhere the user sees it.

Runs with the SSTV folder on sys.path (see modules/teletype_wrapper.py) so it
shares SSTV's curved menu, CRT effects and audio I/O.
"""
import math
import threading
import time

import numpy as np
import pygame

import config as sstv_config
from audio_io import AudioInput, AudioOutput
from curved_menu import CurvedMenu
from arc_submenu import ArcSubmenu
import arc_submenu as _asub
import curved_menu as _cm
from components import CRTEffects, draw_round_mask
from crt_transition import CRTTransition

try:
    from atlas_mini.common.input_handler import remap_arrows as _remap_arrows
except ImportError:
    def _remap_arrows(event, vertical=True):
        return event

from . import modem as tty_modem
from . import store
from .vis_detect import VISDetector

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

# Main-menu style text (Jase, 2026-11-30)
from atlas_mini.common.menu_text import MenuText, AppearTracker
from atlas_mini.common.rotary_dial import event_digit as _event_digit, DIAL_PULSE as _DIAL_PULSE
from atlas_mini.common.number_box import NumberBox
from atlas_mini.common import lock_screen as _lock
from atlas_mini.common.keyboard_detect import keyboard_connected as _keyboard_connected
from atlas_mini.common.key_entry import NameBox


C = sstv_config
W, H = C.SCREEN_WIDTH, C.SCREEN_HEIGHT
CX, CY = W // 2, H // 2

# New band (Jase, 2026-12-17): RX and TX still at the far left
BUTTONS = ["RX", "TX", "COMPOSE", "+SSTV", "CLR", "MORE"]
B_RX, B_TX, B_COMPOSE, B_SSTV, B_CLR, B_MORE = range(6)
FOCUS_MSG = len(BUTTONS)        # the waiting message under the log (ENTER = COMPOSE)
CLR_MENU = ["SESSION", "MESSAGE"]
MORE_MENU = ["SAVED", "SAVE", "PROTOCOL"]
SAVE_MENU = ["SESSION", "MESSAGE"]
SUB_CENTER = 270            # rings centred over the band (Jase, 2026-12-17)
SUB_DEG_PER_CHAR = 4.8      # wider cells: PROTOCOL etc. at full size (was 3.2)

# MORE > SAVED has its own band (album management lives here, Jase 2026-12-17)
SAVED_BUTTONS = ["ALL", "ALBUM", "CREATE", "RENAME", "DELETE"]
S_ALL, S_ALBUM, S_CREATE, S_RENAME, S_DELETE = range(5)

MAX_DRAFT = 500
LOG_LINES_KEPT = 200
TEXT_TOP = 58
TEXT_BOTTOM = 300
TEXT_X0 = 70
TEXT_W = 340
MSG_PREFIX = "» "         # "» " in front of the waiting message
PREBUFFER_S = 4.0          # audio kept for SSTV when an image starts
IMAGE_FLASH_S = 1.0
SAVED_ROWS = 5             # rows visible in MORE > SAVED
PREVIEW_CHARS = 60


class View:
    MAIN = 0
    DRAFT = 1        # keyboard typing box over the log
    SAVED = 2        # MORE > SAVED: messages and sessions
    READ = 3         # one saved message / session opened


def _short_time(t):
    """'2026-12-17 08:59:12' -> '12-17 08:59'."""
    t = t or ''
    return t[5:16] if len(t) >= 16 else t


class TeletypeApp:
    def __init__(self, screen, shared_state=None):
        self.screen = screen
        self.shared_state = shared_state
        self._quit_app = False
        self.running = True
        opts = {}
        if shared_state is not None:
            opts = shared_state.pop('module_options', None) or {}
        self.for_sstv = bool(opts.get('for_sstv'))

        self.clock = pygame.time.Clock()
        self.crt = CRTEffects(W, H)
        self.crt_transition = CRTTransition(screen)
        self.menu = CurvedMenu(W, H, list(BUTTONS), info_segments=2)
        self.saved_menu = CurvedMenu(W, H, list(SAVED_BUTTONS), info_segments=2)
        self.sub = ArcSubmenu(W, H)
        self.sub_root = None          # which ring is open: clr / more / album_del / item

        self.font_log = pygame.font.Font(None, 21)
        self.font_small = pygame.font.Font(None, 16)
        self.font_tiny = pygame.font.Font(None, 14)
        self.font_big = pygame.font.Font(None, 34)
        # message text drawn like the main menu (outline, fill, pulse, render-in)
        self.mt_log = MenuText(21)
        self.mt_small = MenuText(17)
        self.mt_big = MenuText(34)
        self.log_seen = AppearTracker()
        self.draft_seen = AppearTracker()
        self.read_seen = AppearTracker()
        # T9 ring from the Comm Terminal for writing with the knob
        # (Jase, 2026-11-30); loaded the first time it opens
        self.ring = None
        self.ring_open = False
        self.name_box = None          # album name typed on a keyboard (no ring)
        # the ring's modules take ~2 s to import on the Pi: load them in the
        # background now so COMPOSE opens straight away
        threading.Thread(target=self._preload_ring, daemon=True).start()

        self.view = View.MAIN
        self.focus = B_RX
        self.pulse = 0.0
        self.mode = store.get_mode()
        self.number_box = NumberBox()     # dialled protocol number (Jase, 2026-11-30)
        self.session = store.SESSION
        self.log = self.session['log']

        # audio
        self.audio_in = AudioInput(C.SAMPLE_RATE)
        self.audio_out = AudioOutput(C.SAMPLE_RATE)
        self.listening = False
        self.decoder = None
        self.resamp = None
        self.vis = VISDetector(C.SAMPLE_RATE)
        self.prebuf = []
        self.prebuf_len = 0
        self.image_flash_t = 0.0
        self.handing_off = False
        self.audio_level = 0.0

        # transmit
        self.sending = False
        self.tx_t0 = 0.0
        self.tx_dur = 1.0

        # MORE > SAVED
        self.saved_album = None       # None = ALL, else one text album
        self.saved_items = []
        self.sv_focus = 0             # row index, or len(rows) + band button
        self.sv_scroll = 0
        self.item = None              # the opened saved item (View.READ)
        self.read_lines = []
        self.read_title = ''
        self.read_sub = ''
        self.read_scroll = 0

        self.notice = ''
        self.notice_t = 0.0
        self.cursor_t = 0.0
        self._prev_view = self.view
        self._pre_surface = None

        self.picker = None            # SAVE TO / ALBUM / MOVE TO list while open
        self.naming = None            # T9 ring renaming an album: callback(text)
        view = opts.get('view')
        if view == 'saved':
            self._open_saved()
        elif view == 'draft':
            self._open_ring()
        if self.for_sstv:
            self._note("+SSTV ATTACHES THE MESSAGE")

    # ─── helpers ───────────────────────────────────────────────────────────

    @property
    def draft(self):
        return self.session['draft']

    @draft.setter
    def draft(self, v):
        self.session['draft'] = v[:MAX_DRAFT]

    @property
    def writing(self):
        return self.view == View.DRAFT or (self.ring_open and not self.naming)

    def _log_has_text(self):
        return any(t.strip() for _, t in self.log)

    def _note(self, text):
        self.notice = text
        self.notice_t = time.time()

    def _add_log(self, kind, text):
        if self.log and self.log[-1][0] == kind and kind == 'rx':
            self.log[-1] = (kind, self.log[-1][1] + text)
        else:
            self.log.append((kind, text))
        extra = len(self.log) - LOG_LINES_KEPT
        if extra > 0:
            self.session['trimmed'] = self.session.get('trimmed', 0) + extra
        del self.log[:-LOG_LINES_KEPT]

    def _pulse(self, color, speed=3.0, amount=0.3):
        p = 1.0 - amount + amount * math.sin(self.pulse * speed)
        return tuple(max(0, min(255, int(c * p))) for c in color)

    # ─── audio ─────────────────────────────────────────────────────────────

    def _make_decoder(self):
        # decoding runs in a helper process (another CPU core on the Pi Zero)
        if self.decoder is None:
            self.decoder = tty_modem.DecoderWorker([self.mode], C.SAMPLE_RATE)
        else:
            self.decoder.reset([self.mode])

    def _start_listen(self):
        if self.sending:
            return
        if self.audio_in.start():
            self.listening = True
            self._make_decoder()
            self.vis.reset()
            self.prebuf, self.prebuf_len = [], 0
            if getattr(self.audio_in, 'source', 'X') is None:
                self._note("NO AUDIO YET, LISTENING " + self.mode)
            else:
                self._note("LISTENING " + self.mode)
        else:
            self._note("NO SOUND CARD")

    def _stop_listen(self):
        self.listening = False
        if not self.handing_off:
            self.audio_in.stop()

    def _process_audio(self):
        x = self.audio_in.get_samples()
        if x is None or len(x) == 0:
            return
        self.audio_level = min(1.0, float(np.max(np.abs(x))) / 16000.0)
        # keep the last few seconds for SSTV in case a picture starts
        self.prebuf.append(x)
        self.prebuf_len += len(x)
        while self.prebuf and self.prebuf_len - len(self.prebuf[0]) > PREBUFFER_S * C.SAMPLE_RATE:
            self.prebuf_len -= len(self.prebuf.pop(0))
        if self.image_flash_t:
            return            # switching to SSTV: just keep buffering
        if self.vis.process(x):
            print("[TTY] SSTV header heard - switching to SSTV")
            self.image_flash_t = time.time()
            return
        self.decoder.feed(x)
        for _, text in self.decoder.poll():
            # the whole RX line is redrawn as it grows, so emoji code words
            # (:1F602:) turn into glyphs once complete (common/glyphs.py)
            self._add_log('rx', text)
            store.log_received(text, self.mode)

    def _hand_off_to_sstv(self):
        """An SSTV picture is starting: give SSTV the running sound input
        and the audio heard so far, so the start of the picture isn't lost."""
        if self.shared_state is None:
            self.image_flash_t = 0.0
            return
        pre = np.concatenate(self.prebuf) if self.prebuf else None
        self.handing_off = True
        self.shared_state['handoff_audio'] = self.audio_in
        self.shared_state['next_module'] = ('sstv', {'start_rx': True, 'prebuffer': pre})
        self.running = False

    # ─── transmit ──────────────────────────────────────────────────────────

    def _send(self):
        text = self.draft.strip('\n')
        if not text.strip():
            self._note("MESSAGE IS EMPTY")
            return
        if self.sending:
            return
        was_listening = self.listening
        if self.listening:
            self._stop_listen()
        m = tty_modem.make_modem(self.mode)
        # lead-in length can be tuned in data/settings.json ('lead_seconds')
        lead = store.load_settings().get('lead_seconds')
        if lead is not None and hasattr(m, 'LEAD_SECONDS'):
            m.LEAD_SECONDS = float(lead)
        # emoji go on the air as ASCII (:) <3 :PIZZA:), shown as glyphs (Jase, 2026-12-17)
        try:
            from atlas_mini.common.glyphs import to_air as _to_air
            air = _to_air(text)
        except Exception:
            air = text
        audio = tty_modem.loud(m.encode(air))   # as loud as possible (Jase, 2026-11-28)
        audio = tty_modem.resample(audio, tty_modem.FS, C.SAMPLE_RATE)
        samples = np.clip(audio * 32767.0, -32767, 32767).astype(np.int16)
        self.tx_dur = max(0.5, len(samples) / float(C.SAMPLE_RATE))
        self.tx_t0 = time.time()
        self.sending = True
        self._add_log('tx', m.charset_filter(text))
        self.draft = ''          # sent: clear the message (Jase, 2026-11-30)
        if self.focus == FOCUS_MSG:
            self.focus = B_TX

        def run():
            try:
                self.audio_out.play(samples, blocking=True)
            except Exception as e:
                print(f"[TTY] TX error: {e}")
            finally:
                self.sending = False
                if was_listening and self.running:
                    self._start_listen()

        threading.Thread(target=run, daemon=True).start()

    # ─── band actions ──────────────────────────────────────────────────────

    def _activate(self, b):
        if b == B_RX:
            if self.listening:
                self._stop_listen()
                self._note("LISTEN OFF")
            else:
                self._start_listen()
        elif b == B_TX:
            if self.sending:
                # TX flashes while sending: press = stop (Jase 2026-12-04)
                self.audio_out.stop()
                self._note("TX STOPPED")
            else:
                self._send()
        elif b in (B_COMPOSE, FOCUS_MSG):
            self._open_ring()
        elif b == B_CLR:
            self._open_sub('clr', CLR_MENU, SUB_CENTER,
                           disabled=[not self._log_has_text(), not self.draft.strip()])
        elif b == B_MORE:
            self._open_sub('more', MORE_MENU, SUB_CENTER,
                           disabled=[False, not self._log_has_text() and not self.draft.strip(), False])
        elif b == B_SSTV:
            self._add_to_sstv()

    # Teletype rings sit centred over the band, cells wide enough for full
    # size words, and a next step REPLACES the ring in place instead of
    # unfolding a second ring above it (Jase, 2026-12-17). Back / CANCEL
    # brings the ring before it back.

    def _open_sub(self, root, items, angle=None, disabled=None, lit=None, selected=None):
        self.sub_root = root
        self._sub_hist = []
        self._show_ring(items, disabled, lit, selected)

    def _show_ring(self, items, disabled=None, lit=None, selected=None):
        self.sub.open(items, SUB_CENTER, disabled=disabled)
        lvl = self.sub.levels[-1]
        lvl.widths = [max(_asub.CELL_DEG, len(it) * SUB_DEG_PER_CHAR * _cm.MENU_SCALE) for it in lvl.items]
        if lit:
            lvl.lit = list(lit)
        if selected is not None and not lvl.disabled[selected]:
            lvl.selected = selected

    def _push(self, items, disabled=None, lit=None, selected=None):
        lvl = self.sub.levels[-1]
        self._sub_hist.append((list(lvl.items), list(lvl.disabled), list(lvl.lit), lvl.selected))
        self._show_ring(items, disabled, lit, selected)

    def _sub_back(self):
        """Back / CANCEL: the ring before this one, or close."""
        if getattr(self, '_sub_hist', None):
            items, dis, lit, sel = self._sub_hist.pop()
            self._show_ring(items, dis, lit, sel)
        else:
            self._close_sub()

    def _close_sub(self):
        self.sub.close()
        self.sub_root = None
        self._sub_hist = []

    def _sub_path(self):
        """Labels picked on the rings before this one."""
        return [h[0][h[3]] for h in getattr(self, '_sub_hist', [])]

    def _sub_enter(self):
        item = self.sub.selected_item()
        if item is None:
            return
        path = self._sub_path()
        root = self.sub_root
        if item == "CANCEL":
            self._sub_back()
            return

        if root == 'clr':
            if not path:
                # every clear asks first (Jase, 2026-12-17)
                self._push(["CLEAR " + item, "CANCEL"], lit=[True, False])
            elif item == "CLEAR SESSION":
                self._close_sub()
                self._clear_session()
            elif item == "CLEAR MESSAGE":
                self._close_sub()
                self._clear_draft()

        elif root == 'more':
            if not path:
                if item == "SAVED":
                    self._close_sub()
                    self._open_saved()
                elif item == "SAVE":
                    self._push(SAVE_MENU, disabled=[not self._log_has_text(), not self.draft.strip()])
                elif item == "PROTOCOL":
                    names = tty_modem.MODE_NAMES
                    self._push(names, lit=[n == self.mode for n in names],
                               selected=names.index(self.mode) if self.mode in names else 0)
            elif path[0] == "SAVE":
                self._close_sub()
                if item == "SESSION":
                    self._save_session()
                else:
                    self._save_message()
            elif path[0] == "PROTOCOL":
                # picking switches straight away; the ring stays open so the
                # new one shows lit (Jase, 2026-12-17)
                self._set_mode(item)

        elif root == 'album_del':
            name = self.saved_album
            self._close_sub()
            if name:
                store._albums.delete_album(name, store._albums.TEXTS)
                print(f"[TTY] deleted album {name}")
                self.saved_album = None
                self._load_saved_items()
                self.sv_focus = 0 if self.saved_items else self._sv_btn(S_ALL)
                self._note(name + " DELETED")

        elif root == 'item':
            if not path:
                if item == "LOAD":
                    self._close_sub()
                    self._load_item()
                elif item == "MOVE":
                    self._move_item()
                elif item == "DELETE":
                    what = "MESSAGE" if self.item and self.item['kind'] == 'DRAFT' else "SESSION"
                    self._push(["DELETE " + what, "CANCEL"], lit=[True, False])
            elif item.startswith("DELETE"):
                self._close_sub()
                self._delete_item()

    def _set_mode(self, mode):
        if mode not in tty_modem.MODE_NAMES:
            return
        if mode != self.mode:
            self.mode = mode
            store.set_mode(self.mode)
            if self.listening:
                self._make_decoder()
        self._note(self.mode)
        self._refresh_proto_lit()

    def _refresh_proto_lit(self):
        if self.sub_root == 'more' and self.sub.active and self._sub_path() == ["PROTOCOL"]:
            self.sub.levels[-1].lit = [n == self.mode for n in self.sub.levels[-1].items]

    def _save_session(self):
        if not self._log_has_text():
            self._note("NOTHING TO SAVE")
            return
        log = list(self.log)
        self._ask_album("SAVE TO", lambda a: self._note("SESSION SAVED TO " + a)
                        if store.save_session(log, self.mode, album=a)
                        else self._note("NOTHING TO SAVE"))

    def _save_message(self):
        if not self.draft.strip():
            self._note("MESSAGE IS EMPTY")
            return
        text = self.draft
        self._ask_album("SAVE TO", lambda a: (store.save_message(text, album=a),
                                              self._note("MESSAGE SAVED TO " + a)))

    def _ask_album(self, title, on_album, exclude=()):
        """Album list (SAVE TO / ALBUM / MOVE TO), Teletype's text albums only."""
        try:
            from albums import AlbumPicker
        except Exception as e:
            print(f"[TTY] album list unavailable: {e}")
            if title == "SAVE TO":
                on_album(store._albums.TELETYPE)
            return

        def picked(name):
            self.picker = None
            on_album(name)

        def cancel():
            self.picker = None
        self.picker = AlbumPicker(title, picked, cancel, exclude=exclude, root=store._albums.TEXTS)

    def _clear_draft(self):
        self.draft = ''
        if self.focus == FOCUS_MSG:
            self.focus = B_COMPOSE
        self._note("MESSAGE CLEARED")

    def _clear_session(self):
        """Empties the chat on screen; saved sessions are not touched."""
        self.session['trimmed'] = self.session.get('trimmed', 0) + len(self.log)
        del self.log[:]
        self._note("SESSION CLEARED")

    def _add_to_sstv(self):
        text = self.draft.strip('\n')
        if not text.strip():
            self._note("MESSAGE IS EMPTY")
            return
        store.save_message(text, source='sstv')     # attached texts are saved
        if self.shared_state is None:
            self._note("SAVED (NO SSTV)")
            return
        self.shared_state['sstv_attach_text'] = text
        self.shared_state['next_module'] = ('sstv', {})
        self.running = False

    # ─── COMPOSE: T9 ring / keyboard box ───────────────────────────────────

    def _preload_ring(self):
        """Background: import the ring, then (once Teletype has settled)
        render its expensive frames on a spare ring so COMPOSE opens and runs
        smoothly."""
        try:
            from . import t9_draft
            frames = t9_draft.preload_frames(self.screen)   # shared ring frames
            self._ring_frames = frames
            if self.ring is not None and not self.ring_open:
                self.ring.use_frames(frames)
        except Exception as e:
            print(f"[TTY] T9 ring preload failed: {e}")

    def _open_ring(self):
        """COMPOSE opens the T9 ring with the message in it. Typing a letter
        on a USB keyboard switches to the keyboard box instead. With a
        keyboard connected (USB / Bluetooth) the keyboard box opens straight
        away, no ring (Jase, 2026-12-05)."""
        if _keyboard_connected():
            self.view = View.DRAFT
            self.cursor_t = time.time()
            return
        if self.ring is None:
            try:
                from .t9_draft import DraftRing
                self.ring = DraftRing(self.screen, self._ring_done, self._ring_cancel)
            except Exception as e:      # ring unavailable: keyboard box as before
                print(f"[TTY] T9 ring unavailable: {e}")
                self.view = View.DRAFT
                return
        self.ring.use_frames(getattr(self, '_ring_frames', None))
        self.ring.open(self.draft)
        self.ring_open = True
        self._ring_bg = None          # Teletype screen frozen behind the ring

    def _ring_done(self, text):
        self.ring_open = False
        if self.naming:
            cb, self.naming = self.naming, None
            cb(text)
            return
        self.draft = text
        self.focus = B_SSTV if self.for_sstv else B_TX

    def _ring_cancel(self):
        self.ring_open = False
        self.naming = None

    def _key_ring(self, ev):
        ev = _remap_arrows(ev, vertical=True)
        if ev.type == pygame.KEYUP:
            self.ring.handle_keyup(ev)
            return
        ch = getattr(ev, 'unicode', '') or ''
        if getattr(ev, 'dial', False) and len(ch) == 1:
            self.ring.type_char(ch)          # rotary dial digit goes into the text
            return
        if (self.naming and len(ch) == 1 and ch.isprintable() and ch != ' '
                and ev.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            self.ring.type_char(ch.upper())  # album name: keyboard types into the ring
            return
        if (len(ch) == 1 and ch.isprintable() and ch != ' '
                and ev.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            # a real keyboard is being used: carry on in the keyboard box
            self.draft = self.ring.text_so_far() + ch
            self.ring_open = False
            self.view = View.DRAFT
            self.cursor_t = time.time()
            return
        if ev.key == pygame.K_BACKSPACE:
            self.ring.delete()
            return
        self.ring.handle_key(ev)

    def _key_draft(self, ev):
        key = ev.key
        if key == pygame.K_ESCAPE:
            self.view = View.MAIN
            if self.for_sstv:
                self.focus = B_SSTV
            return
        if key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.draft = self.draft + '\n'
        elif key == pygame.K_BACKSPACE:
            self.draft = self.draft[:-1]
        elif key == pygame.K_DELETE:
            self.draft = ''
        else:
            ch = getattr(ev, 'unicode', '') or ''
            if key == pygame.K_TAB:
                ch = ' '
            if len(ch) == 1 and ch.isprintable():
                self.draft = self.draft + ch
        self.cursor_t = time.time()

    # ─── MORE > SAVED: messages + sessions, album management ───────────────

    def _sv_btn(self, b):
        return len(self.saved_items) + b

    def _sv_disabled(self):
        dis = [False] * len(SAVED_BUTTONS)
        dis[S_RENAME] = dis[S_DELETE] = self.saved_album is None   # only with one album shown
        return dis

    def _sv_stops(self):
        dis = self._sv_disabled()
        return list(range(len(self.saved_items))) + [
            self._sv_btn(b) for b in range(len(SAVED_BUTTONS)) if not dis[b]]

    def _load_saved_items(self):
        A = store._albums
        if self.saved_album and self.saved_album not in A.list_albums(A.TEXTS):
            self.saved_album = None
        self.saved_items = store.saved_items(self.saved_album)

    def _open_saved(self, album=None):
        """MORE > SAVED (also SSTV's ADD TEXT > SAVED). Opens on ALL."""
        self.saved_album = album
        self._load_saved_items()
        self.sv_focus = 0 if self.saved_items else self._sv_btn(S_ALL)
        self.sv_scroll = 0
        self.view = View.SAVED

    def _show_album(self, name, focus_btn=None):
        self.saved_album = name
        self._load_saved_items()
        self.sv_scroll = 0
        if focus_btn is not None:
            self.sv_focus = self._sv_btn(focus_btn)
        else:
            self.sv_focus = 0 if self.saved_items else self._sv_btn(S_ALBUM)

    def _key_saved(self, key):
        stops = self._sv_stops()
        if self.sv_focus not in stops:
            self.sv_focus = stops[0]
        i = stops.index(self.sv_focus)
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.sv_focus = stops[(i + (-1 if key == pygame.K_LEFT else 1)) % len(stops)]
            return
        if key == pygame.K_ESCAPE:
            self.view = View.MAIN          # the back key leaves SAVED
            return
        if key not in (pygame.K_RETURN, pygame.K_KP_ENTER):
            return
        n = len(self.saved_items)
        if self.sv_focus < n:
            self._open_item(self.sv_focus)
            return
        b = self.sv_focus - n
        A = store._albums
        if b == S_ALL:
            self._show_album(None, S_ALL)
        elif b == S_ALBUM:
            self._ask_album("ALBUM", lambda a: self._show_album(a))
        elif b == S_CREATE:
            name = A.create_album(root=A.TEXTS)      # a new EMPTY album, shown
            self._show_album(name, S_CREATE)
            self._note(f"{name} CREATED")
        elif b == S_RENAME and self.saved_album:
            self._rename_album(self.saved_album)
        elif b == S_DELETE and self.saved_album:
            self._open_sub('album_del', ["DELETE " + self.saved_album, "CANCEL"], lit=[True, False])

    def _rename_album(self, old):
        A = store._albums

        def done(text):
            try:
                new = A.rename_album(old, text, A.TEXTS)
            except OSError as e:
                print(f"[TTY] rename failed: {e}")
                self._note("RENAME FAILED")
                return
            if new is None:
                self._note("NAME TAKEN" if A.clean_name(text) else "NO NAME")
                return
            if A.last_used(A.TEXTS) == old:
                A.set_last_used(new, A.TEXTS)
            self._show_album(new, S_RENAME)
            if new != old:
                self._note("RENAMED")
        if _keyboard_connected():
            # keyboard connected: type the name in a box, no ring (Jase, 2026-12-05)
            def close():
                self.name_box = None

            def typed(text):
                close()
                done(text)
            self.name_box = NameBox("ALBUM NAME", old, typed, close)
            return
        self._open_ring()
        if self.ring_open:            # (no ring: nothing to rename with)
            self.naming = done
            self.ring.open(old)
        elif self.view == View.DRAFT:
            self.view = View.SAVED

    def _item_preview(self, it):
        rec = it['rec']
        if it['kind'] == 'SESSION':
            text = next((t for _, t in rec.get('log', []) if t and t.strip()), '')
        else:
            text = rec.get('text', '')
        text = ' '.join(text.split())
        if not text:
            return "(EMPTY)"
        return text[:PREVIEW_CHARS] + ('...' if len(text) > PREVIEW_CHARS else '')

    def _open_item(self, idx):
        if not (0 <= idx < len(self.saved_items)):
            return
        it = self.item = self.saved_items[idx]
        rec = it['rec']
        lines = []
        if it['kind'] == 'SESSION':
            self.read_title = "SESSION"
            for kind, text in rec.get('log', []):
                prefix = '> ' if kind == 'tx' else ''
                for ln in self.mt_log.wrap(prefix + text, TEXT_W):
                    lines.append((kind, ln))
            acts = ["MOVE", "DELETE"]              # sessions are read here, no LOAD
        else:
            self.read_title = "MESSAGE"
            for ln in self.mt_log.wrap(rec.get('text', ''), TEXT_W):
                lines.append(('rx', ln))
            acts = ["LOAD", "MOVE", "DELETE"]
        if not any(ln for _, ln in lines):
            lines = [('sys', "(EMPTY)")]
        self.read_sub = f"{_short_time(rec.get('time', ''))} · {it['album']}"
        self.read_lines = lines
        self.read_scroll = 0
        self.read_seen.reset()
        self.view = View.READ
        self._item_acts = acts
        self._open_item_ring()

    def _open_item_ring(self):
        # opens by itself under the text, like the SSTV album item view;
        # back folds it so the knob scrolls the text
        self._open_sub('item', self._item_acts)

    def _key_read(self, key):
        n = max(0, len(self.read_lines) - self.READ_ROWS)
        if key == pygame.K_LEFT:
            self.read_scroll = max(0, self.read_scroll - 1)
        elif key == pygame.K_RIGHT:
            self.read_scroll = min(n, self.read_scroll + 1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._open_item_ring()
        elif key == pygame.K_ESCAPE:
            self._back_to_saved()

    def _back_to_saved(self):
        self._close_sub()
        path = self.item['path'] if self.item else None
        self.item = None
        self._load_saved_items()
        idx = next((i for i, it in enumerate(self.saved_items) if it['path'] == path), None)
        if idx is not None:
            self.sv_focus = idx
        elif self.sv_focus >= len(self.saved_items) or not self.saved_items:
            self.sv_focus = (min(self.sv_focus, len(self.saved_items) - 1)
                             if self.saved_items else self._sv_btn(S_ALL))
        self.view = View.SAVED

    def _load_item(self):
        if not self.item:
            return
        self.draft = self.item['rec'].get('text', '')
        self.item = None
        self.view = View.MAIN
        self.focus = B_SSTV if self.for_sstv else B_TX
        self._note("LOADED INTO COMPOSE")

    def _move_item(self):
        """MOVE: this one item to another album (Jase, 2026-12-17)."""
        it = self.item
        if not it:
            return

        def moved(album):
            try:
                new = store.move_text(it['path'], album)
            except OSError as e:
                print(f"[TTY] move failed: {e}")
                self._note("MOVE FAILED")
                return
            it['path'] = new
            self._note("MOVED TO " + album)
            self._back_to_saved()
        self._close_sub()
        self._ask_album("MOVE TO", moved, exclude=(it['album'],))
        if self.picker is None:            # no album list: back to the item ring
            self._open_item_ring()

    def _delete_item(self):
        if not self.item:
            return
        store._albums.delete_item(self.item['path'])
        idx = self.sv_focus
        self.item = None
        self._back_to_saved()
        if self.saved_items:
            self.sv_focus = max(0, min(idx, len(self.saved_items) - 1))
        self._note("DELETED")

    # ─── input ─────────────────────────────────────────────────────────────

    def _handle_events(self):
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                self.running = False
                self._quit_app = True
                return
            if self.ring_open and ev.type in (pygame.KEYDOWN, pygame.KEYUP):
                self._key_ring(ev)
                continue
            if self.name_box is not None:
                if ev.type == pygame.KEYDOWN:
                    self.name_box.handle_event(ev)
                continue
            if (self.view == View.MAIN and not self.ring_open
                    and self.picker is None
                    and (self.number_box.active or ev.type == _DIAL_PULSE
                         or _event_digit(ev) is not None)):
                if not self.number_box.active:
                    self.number_box.set_list(tty_modem.MODE_NAMES, first=1,
                                             on_pick=self._pick_protocol)
                if self.number_box.handle_event(ev):
                    continue
            if ev.type != pygame.KEYDOWN:
                continue
            if self.picker is not None:
                self.picker.key(_remap_arrows(ev, vertical=False).key)
                continue
            if self.view == View.DRAFT:
                self._key_draft(ev)
                continue
            ev = _remap_arrows(ev, vertical=False)
            if self.sub.active:
                self._key_sub(ev.key)
            elif self.view == View.SAVED:
                self._key_saved(ev.key)
            elif self.view == View.READ:
                self._key_read(ev.key)
            else:
                self._key_main(ev.key)

    def _pick_protocol(self, n):
        """Dial 1 CONTESTIA, 2 OLIVIA, 3 MFSK16 (Jase, 2026-11-30)."""
        names = tty_modem.MODE_NAMES
        if 1 <= n <= len(names):
            self._set_mode(names[n - 1])

    def _key_sub(self, key):
        if key == pygame.K_LEFT:
            self.sub.move(-1)
        elif key == pygame.K_RIGHT:
            self.sub.move(1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._sub_enter()
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
            self._sub_back()

    def _main_stops(self):
        stops = list(range(len(BUTTONS)))
        if self.draft.strip():
            stops.append(FOCUS_MSG)          # the waiting message: ENTER = COMPOSE
        return stops

    def _key_main(self, key):
        stops = self._main_stops()
        if self.focus not in stops:
            self.focus = B_COMPOSE
        i = stops.index(self.focus)
        if key == pygame.K_LEFT:
            self.focus = stops[(i - 1) % len(stops)]
        elif key == pygame.K_RIGHT:
            self.focus = stops[(i + 1) % len(stops)]
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._activate(self.focus)
        elif key == pygame.K_ESCAPE:
            if self.sending:
                self.audio_out.stop()
                return
            self.running = False

    READ_ROWS = 11

    # ─── drawing ───────────────────────────────────────────────────────────

    def _text(self, text, x, y, font, color, center=False):
        s = font.render(text, True, color)
        r = s.get_rect(center=(x, y)) if center else s.get_rect(topleft=(x, y))
        self.screen.blit(s, r)
        return r

    def _draw_log(self, top, bottom):
        """Terminal log: received text bright, sent text dim with '>'.
        Drawn like the main menu text; each new line renders in once
        (text arriving letter by letter never restarts it)."""
        mt = self.mt_log
        lh = mt.linesize()
        rows = []
        base = self.session.get('trimmed', 0)
        for ei, (kind, text) in enumerate(self.log):
            prefix = '> ' if kind == 'tx' else ''
            for ri, ln in enumerate(mt.wrap(prefix + text, TEXT_W)):
                rows.append((kind, ln, (base + ei, ri)))
        n = max(1, (bottom - top) // lh)
        rows = rows[-n:]
        y = bottom - len(rows) * lh
        now = time.time()
        for kind, ln, key in rows:
            col = {'rx': C.COLOR_TEXT, 'tx': C.COLOR_DIM}.get(kind, C.COLOR_FAINT)
            if ln:
                mt.draw(self.screen, ln, TEXT_X0, y, col, line_index=key[0] + key[1],
                        t0=self.log_seen.t0(key, now), now=now)
            y += lh
        if not rows:
            if self.listening:     # (on-screen instructions removed, Jase 2026-11-29)
                self.mt_small.draw(self.screen, "LISTENING...", CX, (top + bottom) // 2,
                                   C.COLOR_FAINT, t0=self.log_seen.t0('listening', now),
                                   center=True, now=now)

    def _waiting_lines(self):
        """Last 2 lines of the message waiting to go, the first one led by '» '."""
        mt = self.mt_log
        pre_w = mt.width(MSG_PREFIX)
        lines = mt.wrap(self.draft, TEXT_W - pre_w)
        lines = [ln for ln in lines] or ['']
        first = max(0, len(lines) - 2)
        out = []
        for k, ln in enumerate(lines[first:]):
            out.append((first + k, (MSG_PREFIX if k == 0 else '') + ln, 0 if k == 0 else pre_w))
        return out

    def _draw_waiting(self, bottom):
        """The message waiting to go: dim under the log, no box (Jase 2026-12-17).
        Brighter while the knob is on it (ENTER opens COMPOSE)."""
        mt = self.mt_log
        lh = mt.linesize()
        rows = self._waiting_lines()
        y = bottom - len(rows) * lh
        focused = self.focus == FOCUS_MSG and self.view == View.MAIN and not self.sub.active
        col = C.COLOR_HIGHLIGHT if focused else C.COLOR_DIM
        now = time.time()
        for k, ln, dx in rows:
            if ln:
                mt.draw(self.screen, ln, TEXT_X0 + dx, y, col, line_index=k,
                        t0=self.draft_seen.t0(k, now), now=now)
            y += lh
        if focused:
            a = (int(self.pulse * 4) % 2 == 0)
            if a:
                pygame.draw.rect(self.screen, C.COLOR_HIGHLIGHT,
                                 (TEXT_X0 - 10, bottom - len(rows) * lh + 2, 3, len(rows) * lh - 4))

    def _draw_typing_box(self):
        """Keyboard COMPOSE box: black, rounded, faint theme outline, laid
        over the log in the middle of the circle, message in bright theme
        colour (like the phone app, Jase 2026-12-17)."""
        box = pygame.Rect(TEXT_X0 - 14, 112, TEXT_W + 28, 190)
        pygame.draw.rect(self.screen, (0, 0, 0), box, border_radius=12)
        pygame.draw.rect(self.screen, C.COLOR_FAINT, box, 1, border_radius=12)
        mt = self.mt_log
        lh = mt.linesize()
        lines = mt.wrap(self.draft, TEXT_W - 4) if self.draft else ['']
        if not self.draft:
            self.draft_seen.reset()
        total = len(lines)
        n = max(1, (box.height - 34) // lh)
        first = max(0, total - n)
        lines = lines[-n:]
        y = box.y + 12
        now = time.time()
        for i, ln in enumerate(lines):
            if ln:
                k = first + i
                mt.draw(self.screen, ln, TEXT_X0, y, C.COLOR_BRIGHT, line_index=k,
                        t0=self.draft_seen.t0(k, now), now=now)
            y += lh
        if int((time.time() - self.cursor_t) * 2.5) % 2 == 0:
            last = lines[-1] if lines else ''
            cx = TEXT_X0 + (mt.width(last) + 3 if last else 0)
            pygame.draw.rect(self.screen, C.COLOR_BRIGHT, (cx, y - lh + 3, 8, lh - 6))
        count = f"{len(self.draft)}/{MAX_DRAFT}"
        self._text(count, box.right - 12 - self.font_tiny.size(count)[0], box.bottom - 16,
                   self.font_tiny, C.COLOR_FAINT)

    def _draw_main(self):
        if self.view == View.DRAFT:
            self._draw_log(TEXT_TOP, TEXT_BOTTOM)
            self._draw_typing_box()
        elif self.draft.strip():
            lh = self.mt_log.linesize()
            n = len(self._waiting_lines())
            self._draw_log(TEXT_TOP, TEXT_BOTTOM - n * lh - 6)
            self._draw_waiting(TEXT_BOTTOM)
        else:
            self.draft_seen.reset()
            self._draw_log(TEXT_TOP, TEXT_BOTTOM)     # no message: the log uses the space
        if self.sending:
            prog = min(1.0, (time.time() - self.tx_t0) / self.tx_dur)
            bw = int(300 * prog)
            pygame.draw.rect(self.screen, C.COLOR_TEXT, (CX - 150, TEXT_TOP - 10, bw, 3))   # was red (Jase)
        self._draw_notice(TEXT_TOP - 22)

    def _draw_notice(self, y):
        if self.notice and time.time() - self.notice_t < 2.5:
            self._text(self.notice, CX, y, self.font_small,
                       self._pulse(C.COLOR_HIGHLIGHT, 4.0), center=True)

    def _draw_saved(self):
        title = self.saved_album or "SAVED"
        self.mt_big.draw(self.screen, title, CX, 46, C.COLOR_BRIGHT, center=True)
        items = self.saved_items
        if not items:
            self._text("NOTHING SAVED YET" if self.saved_album is None else "EMPTY ALBUM",
                       CX, 190, self.font_small, C.COLOR_DIM, center=True)
        n = len(items)
        f = self.sv_focus
        if f < n:
            if f < self.sv_scroll:
                self.sv_scroll = f
            elif f >= self.sv_scroll + SAVED_ROWS:
                self.sv_scroll = f - SAVED_ROWS + 1
        self.sv_scroll = max(0, min(self.sv_scroll, max(0, n - SAVED_ROWS)))
        y = 76
        for i in range(self.sv_scroll, min(n, self.sv_scroll + SAVED_ROWS)):
            it = items[i]
            rect = pygame.Rect(CX - 165, y, 330, 42)
            focused = i == f
            col = self._pulse(C.COLOR_HIGHLIGHT) if focused else C.COLOR_DIM
            pygame.draw.rect(self.screen, col, rect, 2 if focused else 1)
            kind = "SESSION" if it['kind'] == 'SESSION' else "MESSAGE"
            meta = f"{kind} · {_short_time(it['rec'].get('time', ''))}"
            if self.saved_album is None:
                meta += f" · {it['album']}"            # ALL: each row shows its album
            self._text(meta, rect.x + 8, rect.y + 4, self.font_small,
                       C.COLOR_HIGHLIGHT if focused else C.COLOR_DIM)
            first = self._item_preview(it)
            while self.mt_log.width(first) > 312 and len(first) > 4:
                first = first[:-4] + '...'
            self.mt_log.draw(self.screen, first, rect.x + 8, rect.y + 20,
                             C.COLOR_HIGHLIGHT if focused else C.COLOR_TEXT, line_index=i)
            y += 46
        if n > SAVED_ROWS:
            pos = f + 1 if f < n else self.sv_scroll + 1
            self._text(f"{pos}/{n}", CX, 314, self.font_tiny, C.COLOR_DIM, center=True)
        self._draw_notice(66)
        # the SAVED band
        m = self.saved_menu
        m.set_info(0, self.saved_album or "ALL")
        m.set_info(1, f"{n} SAVED")
        m.set_level(0.0)
        m.set_waveform(np.random.uniform(-0.02, 0.02, 64).astype(np.float32))
        m.selected_button = (f - n) if f >= n and not self.sub.active else -1
        st = [False] * len(SAVED_BUTTONS)
        st[S_ALL] = self.saved_album is None
        st[S_ALBUM] = self.saved_album is not None
        st[S_DELETE] = self.sub.active and self.sub_root == 'album_del'
        m.draw(self.screen, st, self._sv_disabled())
        self.sub.draw(self.screen)

    def _draw_read(self):
        self.mt_big.draw(self.screen, self.read_title, CX, 52, C.COLOR_BRIGHT, center=True)
        self._text(self.read_sub, CX, 80, self.font_small, C.COLOR_DIM, center=True)
        lh = self.mt_log.linesize()
        y = 100
        now = time.time()
        for i, (kind, ln) in enumerate(self.read_lines[self.read_scroll:self.read_scroll + self.READ_ROWS]):
            col = {'rx': C.COLOR_TEXT, 'tx': C.COLOR_DIM}.get(kind, C.COLOR_FAINT)
            k = self.read_scroll + i
            if ln:
                self.mt_log.draw(self.screen, ln, TEXT_X0, y, col, line_index=k,
                                 t0=self.read_seen.t0(k, now), now=now)
            y += lh
        n = len(self.read_lines)
        if n > self.READ_ROWS:
            self._text(f"{self.read_scroll + 1}-{min(n, self.read_scroll + self.READ_ROWS)} / {n}",
                       CX, 296, self.font_tiny, C.COLOR_DIM, center=True)
        self._draw_notice(30)
        self.sub.draw(self.screen)

    def _draw_image_flash(self):
        if int((time.time() - self.image_flash_t) * 6) % 2:
            return
        r = pygame.Rect(CX - 150, CY - 34, 300, 68)
        pygame.draw.rect(self.screen, (0, 0, 0), r)
        pygame.draw.rect(self.screen, C.COLOR_HIGHLIGHT, r, 2)
        self._text("IMAGE INCOMING", CX, CY - 6, self.font_big, C.COLOR_HIGHLIGHT, center=True)
        self._text("SWITCHING TO SSTV", CX, CY + 20, self.font_small, C.COLOR_DIM, center=True)

    def _update_menu(self):
        self.menu.set_info(0, self.mode)
        if self.sending:
            prog = min(1.0, (time.time() - self.tx_t0) / self.tx_dur)
            status = f"TX {int(prog * 100)}%"
        elif self.image_flash_t:
            status = "IMAGE"
        elif self.listening:
            status = "RX LOCK" if (self.decoder and self.decoder.busy) else "RX"
        elif self.writing:
            status = "COMPOSE"
        else:
            status = "IDLE"
        self.menu.set_info(1, status)
        self.menu.set_level(self.audio_level)
        wf = self.audio_in.waveform
        if self.listening and np.max(np.abs(wf)) > 0:
            v = wf.astype(np.float32) / 32768.0
            v = v[np.linspace(0, len(v) - 1, 64).astype(int)]
        else:
            v = np.random.uniform(-0.02, 0.02, 64).astype(np.float32)
        self.menu.set_waveform(v)
        # COMPOSE reads DONE while writing (Jase, 2026-12-17)
        self.menu.buttons[B_COMPOSE] = "DONE" if self.writing else "COMPOSE"
        self.menu.selected_button = (self.focus if self.view == View.MAIN and self.focus < len(BUTTONS)
                                     else -1)

    def _button_states(self):
        st = [False] * len(BUTTONS)
        st[B_RX] = self.listening
        st[B_TX] = self.sending and int(time.time() * 3) % 2 == 0   # flashes while sending
        st[B_COMPOSE] = self.writing
        st[B_CLR] = self.sub.active and self.sub_root == 'clr'
        st[B_MORE] = self.sub.active and self.sub_root == 'more'
        return st

    def _button_disabled(self):
        dis = [False] * len(BUTTONS)
        empty = not self.draft.strip()
        dis[B_TX] = empty and not self.sending     # while sending: press to stop
        dis[B_SSTV] = empty or self.shared_state is None
        dis[B_CLR] = empty and not self._log_has_text()     # nothing to clear
        return dis

    # ─── loop ──────────────────────────────────────────────────────────────

    def run(self):
        while self.running:
            self.pulse += 1.0 / C.FPS
            self._handle_events()
            if self.listening and self.audio_in.running:
                self._process_audio()
            else:
                self.audio_level *= 0.95
            if self.image_flash_t and time.time() - self.image_flash_t > IMAGE_FLASH_S:
                self._hand_off_to_sstv()
            if self.view == View.MAIN and self.focus == FOCUS_MSG and not self.draft.strip():
                self.focus = B_COMPOSE

            ring_fast = (self.ring_open and self.view in (View.MAIN, View.SAVED)
                         and getattr(self, '_ring_bg', None) is not None)
            if ring_fast:
                # T9 ring open: the screen behind it is frozen, so only the
                # ring is drawn each frame (snappy knob, Jase 2026-11-30)
                self.ring.draw()
            else:
                self.screen.fill(C.COLOR_BG)
            if ring_fast:
                pass
            elif self.picker is not None:
                self.picker.draw(self.screen)
            elif self.view == View.SAVED:
                self._draw_saved()
                if self.name_box is not None:
                    self.name_box.draw(self.screen)
                if self.ring_open:
                    self._ring_bg = self.screen.copy()
                    self.ring.set_background(self._ring_bg)
                    self.ring.draw()
            elif self.view == View.READ:
                self._draw_read()
            else:
                self._draw_main()
                self._update_menu()
                if (self.view == View.MAIN and not self.sub.active
                        and self.picker is None and not self.ring_open):
                    try:   # 90-degree knob over the curved menu (common/knob_abs.py)
                        from atlas_mini.common import knob_abs
                        stops = self._main_stops()
                        knob_abs.claim(len(stops),
                                       lambda: stops.index(self.focus) if self.focus in stops else 0,
                                       'tty', set_index=lambda i: setattr(self, 'focus', stops[i]))
                    except Exception:
                        pass
                self.menu.draw(self.screen, self._button_states(), self._button_disabled())
                self.sub.draw(self.screen)
                self.number_box.update()
                self.number_box.draw(self.screen)
                if self.ring_open:
                    self._ring_bg = self.screen.copy()
                    self.ring.set_background(self._ring_bg)
                    self.ring.draw()
            if self.image_flash_t:
                self._draw_image_flash()
            self.crt.apply_all(self.screen)

            # CRT transition between main and saved views (same as SSTV)
            if self.view != self._prev_view and not self.crt_transition.active:
                if self._pre_surface is not None and {self.view, self._prev_view} not in ({View.MAIN, View.DRAFT}, {View.SAVED, View.READ}):
                    self.crt_transition.start(self._pre_surface, self.screen.copy(), mode='auto')
                if self._prev_view in (View.SAVED, View.READ) and self.view in (View.MAIN, View.DRAFT):
                    self.menu.replay_plotter()
                if self.view == View.SAVED and self._prev_view in (View.MAIN, View.DRAFT):
                    self.saved_menu.replay_plotter()
                self._prev_view = self.view
            if self.crt_transition.active:
                self.crt_transition.update()
                self.crt_transition.render()
            else:
                self._pre_surface = self.screen.copy()

            draw_round_mask(self.screen, W, H)
            pygame.display.flip()
            self.clock.tick(self.ring.FAST_FPS if self.ring_open else C.FPS)

            # LOCK SCREEN: paused while listening/sending (Jase, 2026-11-30)
            busy = self.listening or self.sending
            if _lock.forced() or (_lock.due() and not busy):
                self.running = False
            elif busy:
                _lock.activity()
            if busy:      # MALFUNCTION: CRT faults pause while listening/sending
                try:
                    from atlas_mini.common import malfunction as _mf
                    _mf.busy()
                except Exception:
                    pass

        if not self.handing_off:
            self.audio_in.stop()
        self.audio_out.stop()
        if self.decoder is not None:
            self.decoder.close()
