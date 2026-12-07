"""
TELETYPE - text over audio for Atlas Mini (third program in the main menu).

Drafts, saves, sends and receives text through the sound card in one of three
modes: CONTESTIA, OLIVIA or MFSK16. Same look and controls as SSTV: curved
arc menu at the bottom, amber CRT style.

Menu:  DRFT  SAV  +SSTV  TX  RX  MEM  MODE   (Jase, 2026-11-28)
  RX     listen on / off. Stays on like a chat room: it pauses by itself while
         sending and carries on afterwards (an SSTV header heard while
         listening jumps to SSTV)
  DRFT   write the draft with the keyboard (ESC = done, ENTER = new line);
         SAV, TX and +SSTV sit right next to it
  SAV    unfolds SAVE SESSION (the whole chat, date/time stamped) and
         SAVE DRAFT
  TX     send the draft
  +SSTV  attach the draft to SSTV's TX picture (saved automatically) and go there
  MEM    unfolds MESSAGES (saved drafts: LOAD, DEL) and SESSIONS (saved chats:
         OPEN to read, DEL)
  MODE   CONTESTIA -> OLIVIA -> MFSK16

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

# Main-menu style text + curved-menu style plotter box (Jase, 2026-11-30)
from atlas_mini.common.menu_text import MenuText, AppearTracker, PlotterBox
from atlas_mini.common.rotary_dial import event_digit as _event_digit, DIAL_PULSE as _DIAL_PULSE
from atlas_mini.common.number_box import NumberBox
from atlas_mini.common import lock_screen as _lock
from atlas_mini.common.keyboard_detect import keyboard_connected as _keyboard_connected
from atlas_mini.common.key_entry import NameBox


C = sstv_config
W, H = C.SCREEN_WIDTH, C.SCREEN_HEIGHT
CX, CY = W // 2, H // 2

# RX and TX at the far left, RX nearest the left edge (Jase, 2026-11-29)
BUTTONS = ["RX", "TX", "DRFT", "SAV", "+SSTV", "MEM", "MODE"]
B_RX, B_TX, B_DRAFT, B_SAVE, B_SSTV, B_MEM, B_MODE = range(7)
SAV_MENU = ["SAVE SESSION", "SAVE DRAFT"]
MEM_MENU = ["MESSAGES", "SESSIONS", "ALBUMS"]   # ALBUMS: Teletype's own text albums (Jase, 2026-12-02)
# MODE unfolds PROTOCOL / CLEAR DRAFT / CLEAR SESSION; pressing PROTOCOL
# again and again cycles the mode shown in the menu, like SSTV (Jase, 2026-11-30)
MODE_MENU = ["PROTOCOL", "CLEAR DRAFT", "CLEAR SESSION"]
# DRFT unfolds TYPE (the T9 ring / keyboard draft, as before) and TALK
# (voice, no T9: common/talk_box.py), Jase 2026-12-07
DRFT_MENU = ["TYPE", "TALK"]

MAX_DRAFT = 500
LOG_LINES_KEPT = 200
TEXT_TOP = 58
TEXT_BOTTOM = 300
TEXT_X0 = 70
TEXT_W = 340
PREBUFFER_S = 4.0          # audio kept for SSTV when an image starts
IMAGE_FLASH_S = 1.0


class View:
    MAIN = 0
    DRAFT = 1
    SAVED = 2        # list of saved messages or saved sessions (self.list_kind)
    READ = 3         # reading one saved session
    ALBUMS = 4       # Teletype's own text albums (never in the SSTV gallery)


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
        self.menu = CurvedMenu(W, H, BUTTONS, info_segments=2)
        self.sub = ArcSubmenu(W, H)
        self.list_kind = 'messages'
        self.read_lines = []
        self.read_title = ''
        self.read_scroll = 0

        self.font_log = pygame.font.Font(None, 21)
        self.font_small = pygame.font.Font(None, 16)
        self.font_tiny = pygame.font.Font(None, 14)
        self.font_big = pygame.font.Font(None, 34)
        self.font_action = pygame.font.Font(None, C.ACTION_BAR_FONT_SIZE)
        # message text drawn like the main menu (outline, fill, pulse, render-in)
        self.mt_log = MenuText(21)
        self.mt_small = MenuText(17)
        self.mt_big = MenuText(34)
        self.log_seen = AppearTracker()
        self.draft_seen = AppearTracker()
        self.read_seen = AppearTracker()
        self.draft_plot = PlotterBox()
        # T9 ring from the Comm Terminal for writing the draft with the knob
        # (Jase, 2026-11-30); loaded the first time it opens
        self.ring = None
        self.ring_open = False
        self.name_box = None          # album name typed on a keyboard (no ring)
        # the ring's modules take ~2 s to import on the Pi: load them in the
        # background now so DRFT opens straight away
        threading.Thread(target=self._preload_ring, daemon=True).start()
        # speech-to-text (MIC on the draft ring, DRFT > TALK): the recognizer
        # loads in its own process only when MIC / TALK is pressed and is
        # unloaded after use (common/speech.py, 2026-12-07)
        self._speech_resume = False
        self._speech_pause_req = False
        self._speech_resume_req = False
        self._speech_paused = threading.Event()
        self.talk = None              # DRFT > TALK box, made on first use
        try:
            from atlas_mini.common import speech as _speech
            _speech.acquire('teletype')
        except Exception as e:
            print(f"[TTY] speech unavailable: {e}")

        self.view = View.MAIN
        self.focus = B_RX
        self.pulse = 0.0
        self.mode = store.get_mode()
        self.proto_pick = None      # mode before the PROTOCOL knob picker opened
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

        # saved list
        self.saved = []
        self.saved_focus = 0
        self.saved_sel = 0
        self.saved_scroll = 0
        self.confirm = None          # (text, callback) while a YES/NO is up
        self.confirm_yes = False

        self.notice = ''
        self.notice_t = 0.0
        self.cursor_t = 0.0
        self._bg = None
        self._prev_view = self.view
        self._pre_surface = None

        self.picker = None            # SAVE TO album list while open
        self.naming = None            # T9 ring renaming an album: callback(text)
        self.albums = []              # MEM > ALBUMS
        self.alb_focus = 'delete'
        self.alb_scroll = 0
        self.alb_select = None        # set of ticked albums (DELETE)
        self.alb_rename = False
        self.cur_album = None
        self.album_recs = []
        view = opts.get('view')
        if view == 'saved':
            self._open_saved()
        elif view == 'draft':
            self._open_ring()
        if self.for_sstv:
            self._note("+SSTV ATTACHES THE DRAFT")

    # ─── helpers ───────────────────────────────────────────────────────────

    @property
    def draft(self):
        return self.session['draft']

    @draft.setter
    def draft(self, v):
        self.session['draft'] = v[:MAX_DRAFT]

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

    def _wrap(self, text, font, width):
        out = []
        for para in text.split('\n'):
            line = ''
            for word in para.split(' '):
                trial = word if not line else line + ' ' + word
                if font.size(trial)[0] <= width:
                    line = trial
                    continue
                if line:
                    out.append(line)
                while font.size(word)[0] > width and len(word) > 1:
                    cut = len(word)
                    while cut > 1 and font.size(word[:cut])[0] > width:
                        cut -= 1
                    out.append(word[:cut])
                    word = word[cut:]
                line = word
            out.append(line)
        return out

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
            self._note("DRAFT IS EMPTY")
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
        audio = tty_modem.loud(m.encode(text))   # as loud as possible (Jase, 2026-11-28)
        audio = tty_modem.resample(audio, tty_modem.FS, C.SAMPLE_RATE)
        samples = np.clip(audio * 32767.0, -32767, 32767).astype(np.int16)
        self.tx_dur = max(0.5, len(samples) / float(C.SAMPLE_RATE))
        self.tx_t0 = time.time()
        self.sending = True
        self._add_log('tx', m.charset_filter(text))
        self.draft = ''          # sent: clear the draft box (Jase, 2026-11-30)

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

    # ─── actions ───────────────────────────────────────────────────────────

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
        elif b == B_DRAFT:
            self.sub.open(DRFT_MENU, self.menu.button_angles[B_DRAFT])
        elif b == B_SAVE:
            self.sub.open(SAV_MENU, self.menu.button_angles[B_SAVE],
                          disabled=[not any(t.strip() for _, t in self.log), not self.draft.strip()])
        elif b == B_MEM:
            self.sub.open(MEM_MENU, self.menu.button_angles[B_MEM])
        elif b == B_MODE:
            dis = [False, not self.draft, not any(t.strip() for _, t in self.log)]
            self.sub.open(MODE_MENU, self.menu.button_angles[B_MODE], disabled=dis)
        elif b == B_SSTV:
            self._add_to_sstv()

    # ─── T9 ring draft ──────────────────────────────────────────────────────

    def _preload_ring(self):
        """Background: import the ring, then (once Teletype has settled)
        render its expensive frames on a spare ring so DRFT opens and runs
        smoothly."""
        try:
            from . import t9_draft
            # draft ring has MIC (16 sectors); album names use the plain ring
            t9_draft.preload_frames(self.screen, mic=True)   # shared ring frames
            # no reference kept here: the ring shares one display copy and
            # the loaded originals can be freed (memory, 2026-12-07)
            self._ring_frames = None
            if self.ring is not None and not self.ring_open:
                self.ring.use_frames()
            # (album names use the no-MIC ring: its images load when a
            # rename opens, not now - memory, 2026-12-07)
        except Exception as e:
            print(f"[TTY] T9 ring preload failed: {e}")

    def _open_ring(self):
        """DRFT opens the T9 ring with the draft in it. Typing a letter on
        a USB keyboard switches to the old keyboard draft box instead.
        With a keyboard connected (USB / Bluetooth) the draft box opens
        straight away, no ring (Jase, 2026-12-05)."""
        if _keyboard_connected():
            self.view = View.DRAFT
            self.cursor_t = time.time()
            return
        if self.ring is None:
            try:
                from .t9_draft import DraftRing
                self.ring = DraftRing(self.screen, self._ring_done, self._ring_cancel)
            except Exception as e:      # ring unavailable: keyboard draft as before
                print(f"[TTY] T9 ring unavailable: {e}")
                self.view = View.DRAFT
                return
        if hasattr(self.ring, 'set_mic'):
            self.ring.set_mic(True)   # MIC: speech-to-text into the draft
            self.ring.speech_hooks = (self._speech_before, self._speech_after)
        self.ring.use_frames(getattr(self, '_ring_frames', None))
        self.ring.open(self.draft)
        self.ring_open = True
        self._ring_bg = None          # Teletype screen frozen behind the ring

    # ─── DRFT > TALK: voice into the draft, no T9 (Jase, 2026-12-07) ───────
    def _open_talk(self):
        try:
            if self.talk is None:
                from atlas_mini.common.talk_box import TalkBox
                self.talk = TalkBox(self.screen, C, 'DONE')
            self.talk.open("TALK TO DRAFT", self._talk_done, self._talk_edit,
                           lambda: None, hooks=(self._speech_before, self._speech_after))
        except Exception as e:
            print(f"[TTY] TALK unavailable: {e}")
            self._note("NO SPEECH")

    def _talk_add(self, text):
        if text:
            d = self.draft.rstrip()
            self.draft = ((d + ' ' + text) if d else text)[:MAX_DRAFT]

    def _talk_done(self, text):
        self._talk_add(text)
        self.focus = B_SSTV if self.for_sstv else B_TX

    def _talk_edit(self, text):
        self._talk_add(text)
        self._open_ring()            # EDIT: the T9 ring with the draft

    def _speech_before(self):
        """MIC / TALK pressed (speech thread): RX holds the sound card and
        its decoder process holds memory the recognizer needs, so the main
        loop pauses RX and closes the decoder (_speech_pause_step); this
        waits (max 3 s) until that is done."""
        self._speech_paused.clear()
        self._speech_pause_req = True
        self._speech_paused.wait(3.0)

    def _speech_after(self):
        """Speech finished (decoded / failed / cancelled): RX comes back."""
        self._speech_resume_req = True

    def _speech_pause_step(self):
        """Main loop, every frame: do the pause / resume asked for above."""
        if self._speech_pause_req:
            self._speech_pause_req = False
            self._speech_resume = self.listening and self.audio_in.running
            if self._speech_resume:
                self.audio_in.stop()
            if self.decoder is not None:
                d, self.decoder = self.decoder, None

                def close(d=d):        # frees its memory while speech runs
                    try:
                        d.close()      # (can take ~2 s: not on the screen thread)
                    except Exception:
                        pass
                threading.Thread(target=close, daemon=True).start()
            self._speech_paused.set()
        if self._speech_resume_req:
            self._speech_resume_req = False
            if self._speech_resume and self.listening and not self.sending:
                self._make_decoder()
                self.audio_in.start()
            self._speech_resume = False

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
        if getattr(self.ring, '_speech_busy', lambda: False)():   # listening / decoding
            self.ring.handle_key(ev)
            return
        if (self.naming and len(ch) == 1 and ch.isprintable() and ch != ' '
                and ev.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            self.ring.type_char(ch.upper())  # album name: keyboard types into the ring
            return
        if (len(ch) == 1 and ch.isprintable() and ch != ' '
                and ev.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            # a real keyboard is being used: carry on in the keyboard draft box
            self.draft = self.ring.text_so_far() + ch
            self.ring_open = False
            self.view = View.DRAFT
            self.cursor_t = time.time()
            return
        if ev.key == pygame.K_BACKSPACE:
            self.ring.delete()
            return
        self.ring.handle_key(ev)

    def _sub_enter(self):
        item = self.sub.selected_item()
        if item is None:
            return
        if item == "PROTOCOL":
            # Press = pick PROTOCOL (lit), knob scrolls the modes in the mode
            # box, press again = confirm (Jase, 2026-12-02). Was: each press
            # stepped to the next mode.
            if self.proto_pick is None:
                self.proto_pick = self.mode
                self.sub.levels[-1].editing = self.sub.levels[-1].selected
            else:
                self._proto_pick_done(True)
            return
        self.sub.close()
        if item == "SAVE SESSION":
            if any(t.strip() for _, t in self.log):
                self._ask_album(lambda a: self._note("SESSION SAVED TO " + a)
                                if store.save_session(self.log, self.mode, album=a)
                                else self._note("NOTHING TO SAVE"))
            else:
                self._note("NOTHING TO SAVE")
        elif item == "SAVE DRAFT":
            if self.draft.strip():
                text = self.draft
                self._ask_album(lambda a: (store.save_message(text, album=a),
                                           self._note("DRAFT SAVED TO " + a)))
            else:
                self._note("DRAFT IS EMPTY")
        elif item == "MESSAGES":
            self._open_saved()
        elif item == "SESSIONS":
            self._open_sessions()
        elif item == "ALBUMS":
            self._open_albums()
        elif item == "TYPE":
            self._open_ring()
        elif item == "TALK":
            self._open_talk()
        elif item == "CLEAR DRAFT":
            self._clear_draft()          # no YES/NO (Jase, 2026-11-30)
        elif item == "CLEAR SESSION":
            self.confirm = ("CLEAR SESSION?", self._clear_session)
            self.confirm_yes = False

    def _ask_album(self, on_album):
        """SAVE TO: which album (albums revamp, Jase 2026-12-02)."""
        try:
            from albums import AlbumPicker
        except Exception as e:
            print(f"[TTY] album list unavailable: {e}")
            on_album(store._albums.TELETYPE)
            return

        def picked(name):
            self.picker = None
            on_album(name)

        def cancel():
            self.picker = None
        self.picker = AlbumPicker("SAVE TO", picked, cancel, root=store._albums.TEXTS)

    def _proto_pick_done(self, confirm):
        """End the PROTOCOL knob picker: confirm keeps the mode shown, cancel restores."""
        if self.proto_pick is None:
            return
        if confirm and self.mode != self.proto_pick:
            store.set_mode(self.mode)
            if self.listening:
                self._make_decoder()
            self._note(self.mode)
        elif not confirm:
            self.mode = self.proto_pick
        self.proto_pick = None
        if self.sub.levels:
            self.sub.levels[-1].editing = None

    def _clear_draft(self):
        self.draft = ''
        self._note("DRAFT CLEARED")

    def _clear_session(self):
        """Empties the chat on screen; saved sessions are not touched."""
        self.session['trimmed'] = self.session.get('trimmed', 0) + len(self.log)
        del self.log[:]
        self._note("SESSION CLEARED")

    def _open_sessions(self):
        sess = store.load_sessions()
        self.sessions = sess
        self.saved = []
        for se in sess:
            first = next((t for _, t in se['log'] if t.strip()), '').replace('\n', ' ')
            self.saved.append({'text': first or '(empty)', 'time': se.get('time', ''),
                               'source': f"{len(se['log'])} lines {se.get('mode', '')}  {se.get('album', '')}"})
        self.list_kind = 'sessions'
        self.saved_focus = 0
        self.saved_sel = 0
        self.saved_scroll = 0
        self.view = View.SAVED

    def _open_session(self, idx):
        if not (0 <= idx < len(self.sessions)):
            return
        se = self.sessions[idx]
        self.read_title = se.get('time', '')
        lines = []
        for kind, text in se['log']:
            prefix = '> ' if kind == 'tx' else ''
            for ln in self.mt_log.wrap(prefix + text, TEXT_W):
                lines.append((kind, ln))
        self.read_lines = lines
        self.read_scroll = 0
        self.read_seen.reset()
        self.view = View.READ

    def _add_to_sstv(self):
        text = self.draft.strip('\n')
        if not text.strip():
            self._note("DRAFT IS EMPTY")
            return
        store.save_message(text, source='sstv')     # attached texts are saved
        if self.shared_state is None:
            self._note("SAVED (NO SSTV)")
            return
        self.shared_state['sstv_attach_text'] = text
        self.shared_state['next_module'] = ('sstv', {})
        self.running = False

    def _open_saved(self):
        self.list_kind = 'messages'
        self.saved = store.load_saved()
        self.saved_focus = 0
        self.saved_sel = 0
        self.saved_scroll = 0
        self.view = View.SAVED

    # ─── input ─────────────────────────────────────────────────────────────

    def _handle_events(self):
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                self.running = False
                self._quit_app = True
                return
            if self.talk is not None and self.talk.active:
                if ev.type == pygame.KEYDOWN:
                    self.talk.handle_key(_remap_arrows(ev, vertical=True))
                continue
            if self.ring_open and ev.type in (pygame.KEYDOWN, pygame.KEYUP):
                self._key_ring(ev)
                continue
            if self.name_box is not None:
                if ev.type == pygame.KEYDOWN:
                    self.name_box.handle_event(ev)
                continue
            if (self.view == View.MAIN and not self.confirm and not self.ring_open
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
            if self.confirm and self.view == View.MAIN:
                self._key_confirm(ev.key)
            elif self.sub.active:
                self._key_sub(ev.key)
            elif self.view == View.SAVED:
                self._key_saved(ev.key)
            elif self.view == View.READ:
                self._key_read(ev.key)
            elif self.view == View.ALBUMS:
                self._key_albums(ev.key)
            else:
                self._key_main(ev.key)

    def _pick_protocol(self, n):
        """Dial 1 CONTESTIA, 2 OLIVIA, 3 MFSK16 (Jase, 2026-11-30)."""
        names = tty_modem.MODE_NAMES
        if not 1 <= n <= len(names):
            return
        if self.proto_pick is not None:      # dialled while the knob picker was open
            self.proto_pick = None
            if self.sub.levels:
                self.sub.levels[-1].editing = None
        self.mode = names[n - 1]
        store.set_mode(self.mode)
        if self.listening:
            self._make_decoder()
        self._note(self.mode)

    def _key_confirm(self, key):
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.confirm_yes = not self.confirm_yes
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            cb = self.confirm[1]
            yes = self.confirm_yes
            self.confirm = None
            if yes:
                cb()
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
            self.confirm = None

    def _key_sub(self, key):
        if self.proto_pick is not None:
            names = tty_modem.MODE_NAMES
            if key in (pygame.K_LEFT, pygame.K_RIGHT):
                step = -1 if key == pygame.K_LEFT else 1
                self.mode = names[(names.index(self.mode) + step) % len(names)]
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self._proto_pick_done(True)
            elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
                self._proto_pick_done(False)
            return
        if key == pygame.K_LEFT:
            self.sub.move(-1)
        elif key == pygame.K_RIGHT:
            self.sub.move(1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._sub_enter()
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE, pygame.K_SPACE):
            self.sub.back()

    def _key_read(self, key):
        n = max(0, len(self.read_lines) - self.READ_ROWS)
        if key == pygame.K_LEFT:
            self.read_scroll = max(0, self.read_scroll - 1)
        elif key == pygame.K_RIGHT:
            self.read_scroll = min(n, self.read_scroll + 1)
        elif key in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_KP_ENTER):
            self.view = View.SAVED

    # ─── MEM > ALBUMS: Teletype's own text albums (Jase, 2026-12-02) ───────
    # Texts never go in the SSTV picture gallery. Top row DELETE / CREATE /
    # RENAME like the gallery; press an album = its messages and sessions
    # (LOAD or OPEN, DEL, DEL ALL).

    def _open_albums(self, focus=None):
        A = store._albums
        self.albums = A.list_albums(A.TEXTS)
        self.alb_select = None
        self.alb_rename = False
        if focus in self.albums:
            self.alb_focus = self.albums.index(focus)
        elif not isinstance(self.alb_focus, int) or self.alb_focus >= len(self.albums):
            self.alb_focus = 0 if self.albums else 'create'
        self.view = View.ALBUMS

    def _alb_stops(self):
        if self.alb_select is not None:
            row = ['del_n', 'cancel']
        elif self.alb_rename:
            row = ['rename_on', 'cancel']
        else:
            row = ['delete', 'create', 'rename']
        return row + list(range(len(self.albums)))

    def _alb_row(self):
        if self.alb_select is not None:
            return [(f"DELETE {len(self.alb_select)}", 'del_n'), ("CANCEL", 'cancel')]
        if self.alb_rename:
            return [("RENAME", 'rename_on'), ("CANCEL", 'cancel')]
        return [("DELETE", 'delete'), ("CREATE", 'create'), ("RENAME", 'rename')]

    def _key_albums(self, key):
        A = store._albums
        if self.confirm:
            self._key_confirm(key)
            return
        stops = self._alb_stops()
        if self.alb_focus not in stops:
            self.alb_focus = stops[0]
        i = stops.index(self.alb_focus)
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.alb_focus = stops[(i + (-1 if key == pygame.K_LEFT else 1)) % len(stops)]
            return
        if key == pygame.K_ESCAPE:
            if self.alb_select is not None or self.alb_rename:
                self.alb_select = None
                self.alb_rename = False
            else:
                self.view = View.MAIN
            return
        if key not in (pygame.K_RETURN, pygame.K_KP_ENTER):
            return
        f = self.alb_focus
        if f == 'delete':
            self.alb_select = set()
            self.alb_focus = 0 if self.albums else 'cancel'
        elif f == 'rename':
            self.alb_rename = True
            self.alb_focus = 0 if self.albums else 'cancel'
        elif f == 'create':
            name = A.create_album(root=A.TEXTS)
            self._open_albums(name)
            self._note(f"{name} CREATED")
        elif f in ('cancel', 'rename_on'):
            self.alb_select = None
            self.alb_rename = False
        elif f == 'del_n':
            names = sorted(self.alb_select or ())
            if names:
                what = names[0] if len(names) == 1 else f"{len(names)} ALBUMS"
                self.confirm = (f"DELETE {what}?", lambda: self._delete_albums(names))
                self.confirm_yes = False
        elif isinstance(f, int) and f < len(self.albums):
            name = self.albums[f]
            if self.alb_select is not None:
                self.alb_select ^= {name}
            elif self.alb_rename:
                self._rename_album(name)
            else:
                self._open_album(name)

    def _delete_albums(self, names):
        A = store._albums
        for n in names:
            A.delete_album(n, A.TEXTS)
            print(f"[TTY] deleted album {n}")
        self._open_albums()
        self._note("DELETED")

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
            self._open_albums(new)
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
            if hasattr(self.ring, 'set_mic'):
                self.ring.set_mic(False)  # no MIC for album names
                from . import t9_draft
                threading.Thread(target=lambda: t9_draft.preload_frames(self.screen, mic=False),
                                 daemon=True).start()
            self.ring.open(old)
        elif self.view == View.DRAFT:
            self.view = View.ALBUMS

    def _open_album(self, name):
        A = store._albums
        self.cur_album = name
        self.album_recs = A.album_texts(name)
        self.saved = []
        for path, rec in self.album_recs:
            if rec.get('kind') == 'SESSION':
                log = rec.get('log', [])
                first = next((t for _, t in log if t.strip()), '').replace('\n', ' ')
                self.saved.append({'text': first or '(empty)', 'time': rec.get('time', ''),
                                   'source': f"SESSION  {len(log)} lines {rec.get('mode', '')}"})
            else:
                self.saved.append({'text': rec.get('text', ''), 'time': rec.get('time', '')[:16],
                                   'source': 'MESSAGE'})
        self.list_kind = 'album'
        self.saved_focus = 0
        self.saved_sel = 0
        self.saved_scroll = 0
        self.view = View.SAVED

    def _album_open_item(self, idx):
        if not (0 <= idx < len(self.album_recs)):
            return
        path, rec = self.album_recs[idx]
        if rec.get('kind') == 'SESSION':
            self.sessions = [dict(rec, log=rec.get('log', []))]
            self._open_session(0)
        else:
            self.saved_sel = idx
            self._load_saved()

    def _album_delete(self, paths):
        for p in paths:
            store._albums.delete_item(p)
        sel = self.saved_sel
        self._open_album(self.cur_album)
        self.saved_sel = max(0, min(sel, len(self.saved) - 1))
        self.saved_focus = self.saved_sel if self.saved else len(self.saved)
        self._note("DELETED")

    def _draw_albums(self):
        A = store._albums
        self.mt_big.draw(self.screen, "ALBUMS", CX, 52, C.COLOR_BRIGHT, center=True)
        # top row: DELETE / CREATE / RENAME (gallery style)
        row = self._alb_row()
        widths = [self.font_action.size(lab)[0] + 16 for lab, _ in row]
        x = (W - (sum(widths) + 12 * (len(row) - 1))) // 2
        for (lab, stop), w in zip(row, widths):
            focused = self.alb_focus == stop
            lit = stop in ('rename_on',) or (stop == 'del_n' and self.alb_select)
            col = self._pulse(C.COLOR_HIGHLIGHT) if focused else (C.COLOR_BRIGHT if lit else C.COLOR_DIM)
            if focused:
                pygame.draw.rect(self.screen, col, (x, 74, w, 22), 1)
            self._text(lab, x + w // 2, 85, self.font_action, col, center=True)
            x += w + 12
        if not self.albums:
            self._text("NO ALBUMS", CX, 200, self.font_small, C.COLOR_DIM, center=True)
        rows_visible = 6
        f = self.alb_focus
        if isinstance(f, int):
            if f < self.alb_scroll:
                self.alb_scroll = f
            elif f >= self.alb_scroll + rows_visible:
                self.alb_scroll = f - rows_visible + 1
        else:
            self.alb_scroll = 0
        y = 106
        for i in range(self.alb_scroll, min(len(self.albums), self.alb_scroll + rows_visible)):
            name = self.albums[i]
            rect = pygame.Rect(CX - 150, y, 300, 36)
            focused = f == i
            ticked = self.alb_select is not None and name in self.alb_select
            if ticked:
                fill = pygame.Surface(rect.size, pygame.SRCALPHA)
                fill.fill((*C.COLOR_FAINT, 70))
                self.screen.blit(fill, rect)
            col = self._pulse(C.COLOR_HIGHLIGHT) if focused else (C.COLOR_BRIGHT if ticked else C.COLOR_DIM)
            pygame.draw.rect(self.screen, col, rect, 2 if focused else 1)
            self.mt_log.draw(self.screen, name, rect.x + 10, rect.y + 9,
                             C.COLOR_HIGHLIGHT if focused else C.COLOR_TEXT, line_index=i)
            n = len(A.items(name, A.TEXTS))
            self._text(str(n), rect.right - 12, rect.y + 18, self.font_small, C.COLOR_DIM)
            if ticked:
                tx, ty = rect.right - 40, rect.y + 10
                pygame.draw.rect(self.screen, C.COLOR_TEXT, (tx, ty, 16, 16))
                pygame.draw.lines(self.screen, (0, 0, 0), False,
                                  [(tx + 3, ty + 8), (tx + 7, ty + 12), (tx + 13, ty + 4)], 2)
            y += 42
        if len(self.albums) > rows_visible and isinstance(f, int):
            self._text(f"{f + 1}/{len(self.albums)}", CX, 366, self.font_tiny, C.COLOR_DIM, center=True)
        if self.notice and time.time() - self.notice_t < 2.5:
            self._text(self.notice, CX, 400, self.font_small, self._pulse(C.COLOR_HIGHLIGHT, 4.0), center=True)
        if self.confirm:
            self._draw_confirm()

    def _key_main(self, key):
        n = len(BUTTONS)
        if key == pygame.K_LEFT:
            self.focus = (self.focus - 1) % n
        elif key == pygame.K_RIGHT:
            self.focus = (self.focus + 1) % n
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._activate(self.focus)
        elif key == pygame.K_ESCAPE:
            if self.sending:
                self.audio_out.stop()
                return
            self.running = False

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

    READ_ROWS = 11

    @property
    def SAVED_ACTIONS(self):
        # no BACK: holding the knob goes back (Jase, 2026-12-02)
        if self.list_kind == 'album':
            rec = self.album_recs[self.saved_sel][1] if 0 <= self.saved_sel < len(self.album_recs) else {}
            return ["OPEN" if rec.get('kind') == 'SESSION' else "LOAD", "DEL", "DEL ALL"]
        return ["OPEN", "DEL"] if self.list_kind == 'sessions' else ["LOAD", "DEL"]

    def _key_saved(self, key):
        items = self.saved
        total = len(items) + len(self.SAVED_ACTIONS)
        if self.confirm:
            if key in (pygame.K_LEFT, pygame.K_RIGHT):
                self.confirm_yes = not self.confirm_yes
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                cb = self.confirm[1]
                yes = self.confirm_yes
                self.confirm = None
                if yes:
                    cb()
            elif key == pygame.K_ESCAPE:
                self.confirm = None
            return
        if key == pygame.K_ESCAPE:
            if self.list_kind == 'album':
                self._open_albums(self.cur_album)
            else:
                self.view = View.MAIN
            return
        if key == pygame.K_LEFT:
            self.saved_focus = (self.saved_focus - 1) % total
        elif key == pygame.K_RIGHT:
            self.saved_focus = (self.saved_focus + 1) % total
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.saved_focus < len(items):
                self.saved_sel = self.saved_focus
                if self.list_kind == 'album':
                    self._album_open_item(self.saved_sel)
                elif self.list_kind == 'sessions':
                    self._open_session(self.saved_sel)
                else:
                    self._load_saved()
                return
            act = self.SAVED_ACTIONS[self.saved_focus - len(items)]
            if self.list_kind == 'album':
                if act in ("LOAD", "OPEN"):
                    self._album_open_item(self.saved_sel)
                elif act == "DEL" and 0 <= self.saved_sel < len(self.album_recs):
                    p = self.album_recs[self.saved_sel][0]
                    self.confirm = ("DELETE THIS?", lambda: self._album_delete([p]))
                    self.confirm_yes = False
                elif act == "DEL ALL" and self.album_recs:
                    paths = [p for p, _ in self.album_recs]
                    self.confirm = (f"DELETE ALL ({len(paths)})?", lambda: self._album_delete(paths))
                    self.confirm_yes = False
                return
            if act == "LOAD":
                self._load_saved()
            elif act == "OPEN":
                self._open_session(self.saved_sel)
            elif act == "DEL":
                if 0 <= self.saved_sel < len(items):
                    idx = self.saved_sel
                    if self.list_kind == 'sessions':
                        self.confirm = ("DELETE SESSION?", lambda: self._delete_session(idx))
                    else:
                        self.confirm = ("DELETE MESSAGE?", lambda: self._delete_saved(idx))
                    self.confirm_yes = False
            elif act == "BACK":
                self.view = View.MAIN
        if self.saved_focus < len(items):
            self.saved_sel = self.saved_focus

    def _load_saved(self):
        if 0 <= self.saved_sel < len(self.saved):
            self.draft = self.saved[self.saved_sel]['text']
            self.view = View.MAIN
            self.focus = B_SSTV if self.for_sstv else B_TX
            self._note("LOADED INTO DRAFT")

    def _delete_session(self, idx):
        store.delete_session(idx)
        self._open_sessions()
        self.saved_sel = min(idx, len(self.saved) - 1)
        self.saved_focus = max(0, self.saved_sel)

    def _delete_saved(self, idx):
        self.saved = store.delete_saved(idx)
        self.saved_sel = min(self.saved_sel, len(self.saved) - 1)
        self.saved_focus = min(self.saved_focus, len(self.saved) + len(self.SAVED_ACTIONS) - 1)

    # ─── drawing ───────────────────────────────────────────────────────────

    def _draw_bg(self):
        # No grid on the Teletype screen (Jase, 2026-11-28): plain dark
        # background; the scan bar and CRT effects stay
        return
        if self._bg is None:
            self._bg = pygame.Surface((W, H), pygame.SRCALPHA)
            sp = C.CROSSHATCH_SPACING
            for i in range(0, W + H, sp):
                if i < W:
                    pygame.draw.line(self._bg, C.COLOR_GRID, (i, 0), (i, H), 1)
                if i < H:
                    pygame.draw.line(self._bg, C.COLOR_GRID, (0, i), (W, i), 1)
        self.screen.blit(self._bg, (0, 0))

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

    def _faded_text(self, text, x, y, font, color, alpha):
        if alpha <= 0:
            return
        s = font.render(text, True, color)
        if alpha < 1:
            s.set_alpha(int(255 * alpha))
        self.screen.blit(s, (x, y))

    def _draw_draft_box(self, top, bottom, active):
        """Draft box: its outline is drawn in by a pen like the curved menu
        (replays whenever the box appears or changes size), then a pen runs
        round it; the draft text is drawn like the main menu text."""
        box = pygame.Rect(TEXT_X0 - 8, top, TEXT_W + 16, bottom - top)
        col = self._pulse(C.COLOR_HIGHLIGHT) if active else C.COLOR_DIM
        fade = self.draft_plot.draw(self.screen, box, col)
        label = "DRAFT"   # (on-screen instructions removed, Jase 2026-11-29)
        self._faded_text(label, box.x + 6, box.y + 4, self.font_tiny, C.COLOR_DIM, fade)
        mt = self.mt_log
        lh = mt.linesize()
        lines = mt.wrap(self.draft, TEXT_W - 4) if self.draft else ['']
        if not self.draft:
            self.draft_seen.reset()
        total = len(lines)
        n = max(1, (box.height - 22) // lh)
        first = max(0, total - n)
        lines = lines[-n:]
        y = box.y + 18
        now = time.time()
        for i, ln in enumerate(lines):
            if ln and fade > 0:
                k = first + i
                mt.draw(self.screen, ln, TEXT_X0, y, C.COLOR_BRIGHT, line_index=k,
                        t0=self.draft_seen.t0(k, now), alpha=fade, now=now)
            y += lh
        if active and fade >= 1 and (int((time.time() - self.cursor_t) * 2.5) % 2 == 0):
            last = lines[-1] if lines else ''
            cx = TEXT_X0 + (mt.width(last) + 3 if last else 0)
            pygame.draw.rect(self.screen, C.COLOR_BRIGHT, (cx, y - lh + 3, 8, lh - 6))
        count = f"{len(self.draft)}/{MAX_DRAFT}"
        self._faded_text(count, box.right - 6 - self.font_tiny.size(count)[0], box.y + 4,
                         self.font_tiny, C.COLOR_FAINT, fade)

    def _draw_main(self):
        if self.view == View.DRAFT:
            self._draw_log(TEXT_TOP, 128)
            self._draw_draft_box(134, TEXT_BOTTOM, True)
        elif self.draft:
            self._draw_log(TEXT_TOP, 236)
            self._draw_draft_box(242, TEXT_BOTTOM, False)
        else:
            self._draw_log(TEXT_TOP, TEXT_BOTTOM)
        if self.sending:
            prog = min(1.0, (time.time() - self.tx_t0) / self.tx_dur)
            bw = int(300 * prog)
            pygame.draw.rect(self.screen, C.COLOR_TEXT, (CX - 150, TEXT_TOP - 10, bw, 3))   # was red (Jase)
        if self.notice and time.time() - self.notice_t < 2.5:
            self._text(self.notice, CX, TEXT_TOP - 22, self.font_small,
                       self._pulse(C.COLOR_HIGHLIGHT, 4.0), center=True)

    def _draw_saved(self):
        title = ("SAVED SESSIONS" if self.list_kind == 'sessions' else
                 self.cur_album if self.list_kind == 'album' else "SAVED MESSAGES")
        self.mt_big.draw(self.screen, title, CX, 52, C.COLOR_BRIGHT, center=True)
        items = self.saved
        if not items:
            self._text("NOTHING SAVED YET", CX, 200, self.font_small, C.COLOR_DIM, center=True)
        rows_visible = 6
        if self.saved_focus < len(items):
            if self.saved_focus < self.saved_scroll:
                self.saved_scroll = self.saved_focus
            elif self.saved_focus >= self.saved_scroll + rows_visible:
                self.saved_scroll = self.saved_focus - rows_visible + 1
        y = 84
        for i in range(self.saved_scroll, min(len(items), self.saved_scroll + rows_visible)):
            it = items[i]
            first = it['text'].replace('\n', ' ')
            while self.mt_log.width(first) > 300 and len(first) > 4:
                first = first[:-4] + '...'
            rect = pygame.Rect(CX - 165, y, 330, 40)
            focused = i == self.saved_focus
            selected = i == self.saved_sel
            if selected:
                fill = pygame.Surface(rect.size, pygame.SRCALPHA)
                fill.fill((*C.COLOR_FAINT, 70))
                self.screen.blit(fill, rect)
            col = self._pulse(C.COLOR_HIGHLIGHT) if focused else (C.COLOR_BRIGHT if selected else C.COLOR_DIM)
            pygame.draw.rect(self.screen, col, rect, 1)
            tcol = C.COLOR_HIGHLIGHT if focused else (C.COLOR_BRIGHT if selected else C.COLOR_DIM)
            self.mt_log.draw(self.screen, first, rect.x + 8, rect.y + 5, tcol, line_index=i)
            meta = f"{it.get('time', '')}  {it.get('source', '')}".strip()
            self._text(meta, rect.x + 8, rect.y + 24, self.font_tiny, C.COLOR_FAINT)
            y += 46
        if len(items) > rows_visible:
            self._text(f"{self.saved_sel + 1}/{len(items)}", CX, 362, self.font_tiny, C.COLOR_DIM, center=True)
        self._draw_action_bar()
        if self.confirm:
            self._draw_confirm()

    def _draw_read(self):
        self.mt_big.draw(self.screen, "SESSION", CX, 52, C.COLOR_BRIGHT, center=True)
        self._text(self.read_title, CX, 80, self.font_small, C.COLOR_DIM, center=True)
        lh = self.mt_log.linesize()
        y = 100
        now = time.time()
        for i, (kind, ln) in enumerate(self.read_lines[self.read_scroll:self.read_scroll + self.READ_ROWS]):
            col = C.COLOR_TEXT if kind == 'rx' else C.COLOR_DIM
            k = self.read_scroll + i
            if ln:
                self.mt_log.draw(self.screen, ln, TEXT_X0, y, col, line_index=k,
                                 t0=self.read_seen.t0(k, now), now=now)
            y += lh
        n = len(self.read_lines)
        if n > self.READ_ROWS:
            self._text(f"{self.read_scroll + 1}-{min(n, self.read_scroll + self.READ_ROWS)} / {n}",
                       CX, 362, self.font_tiny, C.COLOR_DIM, center=True)

    def _draw_action_bar(self):
        acts = self.SAVED_ACTIONS
        bar_y = C.ACTION_BAR_Y
        widths = [self.font_action.size(a)[0] + 20 for a in acts]
        total = sum(widths) + C.ACTION_BAR_PAD * (len(acts) - 1) + 30
        x = (W - total) // 2
        self._text("<", x, bar_y + 4, self.font_action, C.COLOR_DIM)
        x += 15
        for i, a in enumerate(acts):
            focused = self.saved_focus == len(self.saved) + i
            col = self._pulse(C.COLOR_HIGHLIGHT) if focused else C.COLOR_DIM
            if focused:
                pygame.draw.rect(self.screen, col, (x, bar_y, widths[i], C.ACTION_BAR_H), 1)
            self._text(a, x + widths[i] // 2, bar_y + C.ACTION_BAR_H // 2, self.font_action, col, center=True)
            x += widths[i] + C.ACTION_BAR_PAD
        self._text(">", x, bar_y + 4, self.font_action, C.COLOR_DIM)

    def _draw_confirm(self):
        ov = pygame.Surface((W, H), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 160))
        self.screen.blit(ov, (0, 0))
        r = pygame.Rect(CX - 140, CY - 40, 280, 80)
        pygame.draw.rect(self.screen, _tc((10, 6, 0)), r)
        pygame.draw.rect(self.screen, C.COLOR_DIM, r, 1)
        self._text(self.confirm[0], CX, r.y + 22, self.font_log, C.COLOR_BRIGHT, center=True)
        self._text("NO", CX - 40, r.y + 56, self.font_log,
                   C.COLOR_DIM if self.confirm_yes else C.COLOR_HIGHLIGHT, center=True)
        self._text("YES", CX + 40, r.y + 56, self.font_log,
                   C.COLOR_HIGHLIGHT if self.confirm_yes else C.COLOR_DIM, center=True)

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
        elif self.view == View.DRAFT or self.ring_open:
            status = "DRAFT"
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
        self.menu.selected_button = self.focus if self.view not in (View.SAVED, View.READ, View.ALBUMS) else -1

    def _button_states(self):
        st = [False] * len(BUTTONS)
        st[B_RX] = self.listening
        st[B_TX] = self.sending and int(time.time() * 3) % 2 == 0   # flashes while sending
        st[B_DRAFT] = (self.view == View.DRAFT or self.ring_open
                       or (self.talk is not None and self.talk.active)
                       or (self.sub.active and self.sub.levels[0].items == DRFT_MENU))
        st[B_SAVE] = self.sub.active and self.sub.levels[0].items == SAV_MENU
        st[B_MEM] = self.sub.active and self.sub.levels[0].items == MEM_MENU
        st[B_MODE] = self.sub.active and self.sub.levels[0].items == MODE_MENU
        return st

    def _button_disabled(self):
        dis = [False] * len(BUTTONS)
        empty = not self.draft.strip()
        dis[B_TX] = empty and not self.sending     # while sending: press to stop
        dis[B_SAVE] = empty and not any(t.strip() for _, t in self.log)
        dis[B_SSTV] = empty or self.shared_state is None
        return dis

    # ─── loop ──────────────────────────────────────────────────────────────

    def run(self):
        while self.running:
            self.pulse += 1.0 / C.FPS
            self._handle_events()
            self._speech_pause_step()
            if self.listening and self.audio_in.running and self.decoder is not None:
                self._process_audio()
            else:
                self.audio_level *= 0.95
            if self.image_flash_t and time.time() - self.image_flash_t > IMAGE_FLASH_S:
                self._hand_off_to_sstv()

            ring_fast = (self.ring_open and self.view in (View.MAIN, View.ALBUMS)
                         and getattr(self, '_ring_bg', None) is not None)
            if ring_fast:
                # T9 ring open: the screen behind it is frozen, so only the
                # ring is drawn each frame (snappy knob, Jase 2026-11-30)
                self.ring.draw()
            else:
                self.screen.fill(C.COLOR_BG)
                self._draw_bg()
            if ring_fast:
                pass
            elif self.picker is not None:
                self.picker.draw(self.screen)
            elif self.view == View.SAVED:
                self._draw_saved()
            elif self.view == View.READ:
                self._draw_read()
            elif self.view == View.ALBUMS:
                self._draw_albums()
                if self.name_box is not None:
                    self.name_box.draw(self.screen)
                if self.ring_open:
                    self._ring_bg = self.screen.copy()
                    self.ring.set_background(self._ring_bg)
                    self.ring.draw()
            else:
                self._draw_main()
                self._update_menu()
                self.menu.draw(self.screen, self._button_states(), self._button_disabled())
                self.sub.draw(self.screen)
                if self.confirm:
                    self._draw_confirm()
                self.number_box.update()
                self.number_box.draw(self.screen)
                if self.ring_open:
                    self._ring_bg = self.screen.copy()
                    self.ring.set_background(self._ring_bg)
                    self.ring.draw()
            if self.image_flash_t:
                self._draw_image_flash()
            if self.talk is not None and self.talk.active:
                self.talk.draw(self.screen)
            self.crt.apply_all(self.screen)

            # CRT transition between main and saved views (same as SSTV)
            if self.view != self._prev_view and not self.crt_transition.active:
                if self._pre_surface is not None and {self.view, self._prev_view} not in ({View.MAIN, View.DRAFT}, {View.SAVED, View.READ}, {View.ALBUMS, View.SAVED}):
                    self.crt_transition.start(self._pre_surface, self.screen.copy(), mode='auto')
                if self._prev_view in (View.SAVED, View.READ, View.ALBUMS):
                    self.menu.replay_plotter()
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

        try:   # speech-to-text: stop recording, free the recognizer's memory
            if self.ring is not None:
                self.ring.cancel_speech()
            if self.talk is not None:
                self.talk.close()
            from atlas_mini.common import speech as _speech
            _speech.release('teletype')
        except Exception:
            pass
        if not self.handing_off:
            self.audio_in.stop()
        self.audio_out.stop()
        if self.decoder is not None:
            self.decoder.close()
