"""
ComRad screen program for Atlas (standalone for now: not in the main menu).

Atlas's own look (comm terminal / Teletype style): the curved band at the
bottom carries the actions, lists sit inside the circle and scroll, theme
colours only. The knob turns through the list rows and then the band (like
Teletype's saved lists), press = select, hold (Esc) = back. The phone's
"tap" actions become knob presses: a NEW message line says PRESS TO DECODE.

Views
  HOME      INBOX · COMPOSE · COMRADES · SETTINGS · MENU
  LOGIN     LOGIN · SIGN UP · HIDE · CANCEL      (rows CALLSIGN / PASSWORD)
  COMRADES  INVITE · REQUESTS n · GROUPS · ALERTS · MENU  (rows: comrades, ON AIR / n MIN AGO)
  COMRADE   PHOTO · VIDEO · TEXT · REMOVE
  REQUESTS  CONFIRM n · DENY n · COMRADES        (comrade requests, group invites, asking to join; ticked with the knob)
  ALERTS    COMRADES · MENU                      (rows ON / MUTED)
  INBOX     COMPOSE · SETTINGS · MENU            (one row per chain)
  CHAIN     < INBOX · DECODE · VIEW · REPLY · DELETE · MENU   (a PHOTOS chain)
  CHAT      < INBOX · COMPOSE · PHOTO · VIDEO · TRANSMIT · DELETE · MENU  (a TEXTS chain = chat room)
  DECODE    STOP, then < INBOX · REPLY · PLAY AGAIN (< INBOX = back to the chain)
  VIEW      < INBOX · REPLY · PLAY AGAIN, < PREV / NEXT > on the ring above
  COMPOSE   TO · PHOTO · VIDEO · TEXT · MORE · TRANSMIT · CANCEL
  SETTINGS  INBOX · COMRADES · MENU
"""
import math
import os
import queue
import threading
import time

import numpy as np
import pygame

import config as C                                  # sstv/config.py (theme-registered colours)
from curved_menu import CurvedMenu
from arc_submenu import ArcSubmenu
from components import CRTEffects, draw_round_mask
from crt_transition import CRTTransition

from atlas_mini.common.input_handler import remap_arrows
from atlas_mini.common.menu_text import MenuText, AppearTracker
from atlas_mini.common import albums_store as A
from atlas_mini.common import glyphs as _glyphs

try:
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

from . import chains as CH
from . import media
from . import net
from . import rx as RX
from . import store
from .entry import TextEntry
from .service import Service, seen_label, clean_callsign

W, H = C.SCREEN_WIDTH, C.SCREEN_HEIGHT
CX, CY = W // 2, H // 2
R = W // 2
LIST_TOP = 86
LIST_BOTTOM = 330
ROW_H = 34
TITLE_Y = 52
NOTICE_S = 3.0

KIND_WORD = {'picture': 'PHOTO', 'video': 'VIDEO', 'text': 'TEXT'}


def chord(y, margin=0):
    """Half the round screen's width at height y."""
    d = abs(y - CY)
    return max(0.0, math.sqrt(max(0.0, R * R - d * d)) - margin)


def _speaker_level():
    """The USB card's speaker level in % (0 when muted), or None if unknown."""
    import re
    import shutil
    import subprocess
    try:
        from atlas_mini.common import bootsound
        card = bootsound.usb_card()
    except Exception:
        card = None
    if card is None or not shutil.which('amixer'):
        return None
    for ctl in ('Speaker', 'PCM', 'Master', 'Headphone'):
        try:
            r = subprocess.run(['amixer', '-c', str(card), 'sget', ctl],
                               capture_output=True, text=True, timeout=2)
        except Exception:
            continue
        if r.returncode != 0:
            continue
        levels = [int(v) for v in re.findall(r'\[(\d+)%\]', r.stdout)]
        if '[off]' in r.stdout and '[on]' not in r.stdout:
            return 0
        return max(levels) if levels else None
    return None


def hhmm(ms):
    if not ms:
        return ''
    t = time.localtime(ms / 1000.0)
    if time.strftime('%Y%m%d', t) == time.strftime('%Y%m%d'):
        return time.strftime('%H:%M', t)
    return time.strftime('%d %b', t).upper()


class ComRadApp:
    def __init__(self, screen, shared_state=None):
        self.screen = screen
        self.shared_state = shared_state
        self.running = True
        self._quit_app = False
        self.clock = pygame.time.Clock()
        self.crt = CRTEffects(W, H)
        self.crt_transition = CRTTransition(screen)
        self.sub = ArcSubmenu(W, H)
        self.entry = TextEntry(screen)
        self._menus = {}

        self.mt_big = MenuText(34)
        self.mt_row = MenuText(22)
        self.mt_small = MenuText(18)
        self.mt_chat = MenuText(19)
        self.f_small = pygame.font.Font(None, 18)
        self.f_tiny = pygame.font.Font(None, 15)
        self.seen = AppearTracker()

        # inside Atlas the launcher already runs the service (inbox poller,
        # heartbeat, outbox); standalone ComRad starts its own
        shared = (shared_state or {}).get('comrad_service')
        self._own_svc = shared is None
        self.svc = shared if shared is not None else Service()
        if self._own_svc:
            self.svc.start()
        else:
            self.svc.nudge()
        self._jobs = queue.Queue()
        self.busy = ''                 # a background job is running (shown in the band)
        self.notice = ''
        self.notice_t = 0.0
        self.confirm = None            # (question, callback)
        self.confirm_yes = False

        self.view = 'home'
        self.focus = 0
        self.scroll = 0
        self.prev_view = None
        self._pre_surface = None
        self._last_view_drawn = 'home'

        # view state
        self.lg = {}                   # LOGIN / SIGN UP / CHANGE PASSWORD form
        self.peer = None               # comrade shown on COMRADE
        self.ticks = set()             # REQUESTS / COMPOSE TO ticks
        self.chain_key = None          # open chain
        self.pick = None               # picked chain entry key
        self.dec = None                # DECODE: dict(rx, tx, entry)
        self.inline = None             # chat line decoding in place: dict(rx, key, tx)
        self.nothing = set()           # chat lines that decoded to nothing
        self.view_idx = 0              # VIEW: index into the chain's viewable entries
        self.view_t = time.time()      # when the current view appeared
        self.gid = None                # group page open
        self.gdet = None               # its /group/{id} answer
        self.gn = {}                   # NEW group form
        self.gpick_for = 'new'         # comrade picker: for NEW or MEMBERS > INVITE
        self.gticks = set()
        self.ring_ctx = None           # a group ring (LEAVE / member actions) is open
        self.leave_after = False       # HAND OVER & LEAVE
        self.rec_email = None          # ACCOUNT: recovery email ('' = off, None = not known)
        self.nt = None                 # IMPORTANT UPDATES being shown
        self.nt_shown = None           # notice id already shown this time ComRad is open
        self.inbox_col = None          # INBOX column the knob is inside ('texts' / 'photos')
        self.col_pos = {}              # cursor row per column (kept while INBOX is open)
        self.col_scroll = {}
        self._view_cache = (None, None)
        self.chat_draft = ''
        self.cp = self._blank_compose()
        self.compose_back = 'home'
        self.mode_edit = None          # SETTINGS row being changed with the knob
        self.album = None              # CHOOSE: album open
        self.choose_kind = 'pic'
        self.cam = None                # CAMERA: CameraManager while open
        self.cam_rec = None            # RECORD 5 SEC frames
        self._thumbs = {}
        self.settings = store.settings()
        if not self.svc.logged_in:
            self._open_login('login', back='home')
        # IMPORTANT UPDATES: the kept one now, the server's newest shortly
        self._maybe_updates()

        def fetch():
            try:
                self.svc.fetch_notice()
            except Exception:
                return
            self._jobs.put(self._maybe_updates)
        threading.Thread(target=fetch, daemon=True).start()

    # ─── helpers ───────────────────────────────────────────────────────────

    def note(self, text):
        self.notice = text
        self.notice_t = time.time()
        print(f'[COMRAD] {text}', flush=True)

    def _bg(self, label, fn, done=None, fail=None):
        """Run fn() off the screen thread; done(result) / fail(message) run on
        the screen thread afterwards."""
        self.busy = label

        def run():
            try:
                res = fn()
            except net.NoSignal:
                self._jobs.put(lambda: self._job_fail('NO SIGNAL', fail))
                return
            except (net.ServerError, ValueError) as e:
                msg = getattr(e, 'message', None) or str(e)
                self._jobs.put(lambda: self._job_fail(msg.upper(), fail))
                return
            except Exception as e:
                print(f'[COMRAD] job error: {e!r}', flush=True)
                self._jobs.put(lambda: self._job_fail('ERROR: ' + str(e).upper()[:40], fail))
                return
            self._jobs.put(lambda: self._job_done(res, done))
        threading.Thread(target=run, daemon=True).start()

    def _job_done(self, res, done):
        self.busy = ''
        if done:
            done(res)

    def _job_fail(self, msg, fail):
        self.busy = ''
        if fail:
            fail(msg)
        else:
            self.note(msg)

    def _menu(self, buttons):
        key = tuple(buttons)
        m = self._menus.get(key)
        if m is None:
            m = CurvedMenu(W, H, list(buttons), info_segments=2)
            self._menus[key] = m
            if len(self._menus) > 24:
                self._menus.pop(next(iter(self._menus)))
        return m

    def _ask(self, question, cb, line=None):
        """YES / NO window. With line (SIGN OUT): an extra line and neither
        answer lit until the knob turns (Jase 2026-12-17)."""
        self.confirm = (question, cb, line)
        self.confirm_yes = None if line else False

    def go(self, view, focus=None):
        if view != self.view:
            self.sub.close()
            self.mode_edit = None
        if view == 'inbox' and self.view not in ('inbox', 'chain', 'chat', 'view', 'decode'):
            # INBOX opened afresh: pick a column first; coming back from a
            # chain keeps the column and its place (Jase 2026-12-17)
            self.inbox_col = None
            self.col_pos, self.col_scroll = {}, {}
        prev = self.view
        if view != prev:
            self.view_t = time.time()
        self.view = view
        rows = self._rows()
        if focus is None and view == 'inbox' and self._split():
            focus = (0 if self.inbox_col != 'photos' else 1) if prev != 'inbox' else self.focus
        self.focus = len(rows) if focus is None else focus
        self.scroll = 0
        self.chain_pin = True           # chains open (and come back) on the newest row
        self._cfocus = None

    @property
    def me(self):
        return self.svc.me

    # ─── rows and buttons per view ─────────────────────────────────────────
    # A row: dict(label, value, lit, dim, tick, icon, align, strike, press)

    def _buttons(self):
        v = self.view
        if v == 'home':
            n = self.svc.request_count() if self.svc.logged_in else 0
            return ['INBOX', 'COMPOSE', f'COMRADES {n}' if n else 'COMRADES', 'SETTINGS', 'MENU']
        if v == 'login':
            m = self.lg.get('mode')
            if m in ('change', 'callsign'):
                return ['CHANGE', 'HIDE', 'CANCEL']
            if m == 'forgot':
                return ['SEND LINK', '< LOGIN']
            return ['LOGIN', 'SIGN UP', 'FORGOT?', 'HIDE', 'CANCEL']
        if v == 'account':
            return ['SETTINGS', 'MENU']
        if v == 'recovery':
            return ['CHANGE' if self.rec_email else 'ADD', 'REMOVE', 'CANCEL']
        if v == 'updates':
            return ['< PREV', 'DISMISS', 'NEXT >']     # SHOW ME LATER: the ring above DISMISS
        if v == 'comrades':
            return ['INVITE', f'REQUESTS {self.svc.request_count()}', 'GROUPS', 'ALERTS', 'MENU']
        if v == 'comrade':
            return ['PHOTO', 'VIDEO', 'TEXT', 'REMOVE']
        if v == 'requests':
            k = len(self.ticks)
            return [f'CONFIRM {k}', f'DENY {k}', 'COMRADES']
        if v == 'alerts':
            return ['COMRADES', 'MENU']
        if v == 'inbox':
            return ['COMPOSE', 'SETTINGS', 'MENU']
        if v == 'chain':
            return ['< INBOX', 'DECODE', 'VIEW', 'REPLY', 'DELETE', self._menu_or_group()]
        if v == 'chat':
            # PHOTO / VIDEO in every chat (2026-12-18)
            return ['< INBOX', 'COMPOSE', 'PHOTO', 'VIDEO', 'TRANSMIT', 'DELETE', self._menu_or_group()]
        gb = self._group_buttons(v)
        if gb is not None:
            return gb
        if v == 'decode':
            if self.dec and not self.dec['rx'].done:
                return ['STOP']
            d = self.dec or {}
            out = ['< INBOX']
            if self._may_reply(d.get('e')):
                out.append('REPLY')
            return out + ['PLAY AGAIN']
        if v == 'view':
            return self._view_band()
        if v == 'compose':
            return [self._to_label(), 'PHOTO', 'VIDEO', 'TEXT', 'MORE', 'TRANSMIT', 'CANCEL']
        if v == 'drafts':
            return ['COMPOSE']
        if v == 'albums':
            return ['COMPOSE']
        if v == 'album':
            return ['< ALBUMS', 'COMPOSE']
        if v == 'camera':
            if self.choose_kind == 'flick':
                return ['RECORD', 'CANCEL'] if self.cam_rec is None else ['STOP']
            return ['SNAP', 'CANCEL']
        if v == 'settings':
            return ['INBOX', 'COMRADES', 'MENU']
        return ['MENU']

    def _disabled(self, buttons):
        out = []
        li = self.svc.logged_in
        for b in buttons:
            d = False
            if self.view == 'home' and (b in ('INBOX', 'COMPOSE') or b.startswith('COMRADES')):
                d = not li
            elif b.startswith('REQUESTS'):
                d = not self.svc.request_count()
            elif b.startswith('CONFIRM') or b.startswith('DENY'):
                d = not self.ticks
            elif self.view == 'chain' and b in ('DECODE', 'VIEW', 'DELETE'):
                e = self._picked()
                if b == 'DECODE':
                    d = not (e and e['dir'] == 'in' and self._can_decode(e))
                elif b == 'VIEW':
                    d = not (e and e.get('item'))
                else:
                    d = not self._chain_entries()
            elif self.view in ('chat', 'chain') and b in ('COMPOSE', 'TRANSMIT', 'PHOTO', 'VIDEO', 'REPLY') \
                    and not self._may_send_here():
                d = True
            elif self.view == 'chat' and b == 'TRANSMIT':
                d = not self.chat_draft.strip()
            elif self.view == 'gmembers' and b == 'INVITE':
                d = not self._i_run()
            elif self.view == 'compose' and b == 'TRANSMIT':
                d = not self._compose_ready()
            elif self.view == 'recovery' and b == 'REMOVE':
                d = not self.rec_email
            elif self.view == 'updates' and b in ('< PREV', 'NEXT >'):
                pages = (self.nt or {}).get('n', {}).get('pages') or []
                d = (self.nt['page'] <= 0) if b == '< PREV' else (self.nt['page'] >= len(pages) - 1)
            out.append(d)
        return out

    def _states(self, buttons):
        out = []
        for b in buttons:
            s = False
            if self.view == 'login':
                s = (b == 'LOGIN' and self.lg.get('mode') == 'login'
                     or b == 'SIGN UP' and self.lg.get('mode') == 'signup'
                     or b in ('CHANGE', 'SEND LINK') or b == 'HIDE' and self.lg.get('hide'))
            elif self.view == 'chain' and b == 'DECODE':
                e = self._picked()
                s = bool(e and e.get('fresh'))
            elif b.startswith('REQUESTS ') or (self.view == 'home' and b.startswith('COMRADES ')):
                s = True                        # lit while something waits on me
            elif self.view == 'chat' and b == 'TRANSMIT':
                s = bool(self.chat_draft.strip())
            elif self.view == 'compose':
                s = bool(b.startswith('TO') and (self.cp['to'] or self.cp['to_open'])
                     or b == 'PHOTO' and self.cp['photo'] is not None
                     or b == 'VIDEO' and self.cp['video'] is not None
                     or b == 'TEXT' and bool(self.cp['text'])
                     or b == 'TRANSMIT' and self._compose_ready())
            elif self.view == 'decode' and b == 'STOP':
                s = int(time.time() * 3) % 2 == 0
            elif self.view == 'camera' and b == 'STOP':
                s = int(time.time() * 3) % 2 == 0
            out.append(s)
        return out

    def _rows(self):
        v = self.view
        fn = getattr(self, '_rows_' + v, None)
        return fn() if fn else []

    # ─── HOME ──────────────────────────────────────────────────────────────

    def _press_home(self, b):
        if b == 'MENU':
            self.running = False
            return
        if b.startswith('COMRADES'):
            b = 'COMRADES'
        if not self.svc.logged_in and b in ('INBOX', 'COMPOSE', 'COMRADES'):
            self._open_login('login', back='home')
            return
        if b == 'INBOX':
            self.go('inbox')
        elif b == 'COMPOSE':
            self._open_compose(back='home')
        elif b == 'COMRADES':
            self.go('comrades')
        elif b == 'SETTINGS':
            self.go('settings', focus=0)

    def _draw_home(self):
        now = time.time()
        self.mt_big.draw(self.screen, 'COMRAD', CX, 96, C.COLOR_BRIGHT, center=True,
                         t0=self.seen.t0('home_title', now), now=now)
        lines = []
        if self.svc.logged_in:
            lines.append((self.me['callsign'], C.COLOR_TEXT))
            n = self.svc.new_count()
            if n:
                lines.append((f'{n} NEW', C.COLOR_HIGHLIGHT))
            k = self.svc.request_count()
            if k:
                lines.append((f'{k} REQUEST{"S" if k != 1 else ""}', C.COLOR_HIGHLIGHT))
            q = self.svc.outbox_count()
            if q:
                lines.append((f'{q} WAITING FOR SIGNAL', C.COLOR_DIM))
            if self.svc.online is False:
                lines.append(('NO SIGNAL', C.COLOR_DIM))
        else:
            lines.append(('SIGNED OUT', C.COLOR_DIM))
        y = 160
        for i, (t, col) in enumerate(lines):
            self.mt_row.draw(self.screen, t, CX, y, col, center=True, line_index=i,
                             t0=self.seen.t0(('home', t), now), now=now)
            y += 34

    # ─── LOGIN / SIGN UP / CHANGE PASSWORD ─────────────────────────────────

    def _open_login(self, mode, back='home'):
        self.lg = {'mode': mode, 'call': (self.me or {}).get('callsign', '') if mode == 'change' else '',
                   'pw': '', 'pw2': '', 'hide': True, 'back': back}
        self.go('login', focus=0)

    def _rows_login(self):
        lg = self.lg
        def pw(s):
            return ('*' * len(s)) if lg.get('hide') else s
        if lg.get('mode') == 'forgot':
            return [{'label': 'CALLSIGN', 'value': lg.get('call', ''), 'field': 'call'}]
        if lg.get('mode') == 'callsign':
            return [{'label': 'NEW CALLSIGN', 'value': lg.get('call', ''), 'field': 'call'},
                    {'label': 'PASSWORD', 'value': pw(lg.get('pw', '')), 'field': 'pw'}]
        if lg.get('mode') == 'change':
            return [{'label': 'NEW PASSWORD', 'value': pw(lg.get('pw', '')), 'field': 'pw'},
                    {'label': 'AGAIN', 'value': pw(lg.get('pw2', '')), 'field': 'pw2'}]
        rows = [{'label': 'CALLSIGN', 'value': lg.get('call', ''), 'field': 'call'},
                {'label': 'PASSWORD', 'value': pw(lg.get('pw', '')), 'field': 'pw'}]
        if lg.get('mode') == 'signup':
            rows.append({'label': 'AGAIN', 'value': pw(lg.get('pw2', '')), 'field': 'pw2'})
            # opt-in password recovery by email (Jase 2026-12-17), OFF by default
            rows.append({'label': 'EMAIL PASSWORD RECOVERY', 'value': 'ON' if lg.get('rec') else 'OFF',
                         'toggle': 'rec'})
            if lg.get('rec'):
                rows.append({'label': 'EMAIL', 'value': lg.get('email', ''), 'field': 'email'})
        return rows

    def _press_row_login(self, i, row):
        if row.get('toggle'):
            self.lg[row['toggle']] = not self.lg.get(row['toggle'])
            return
        f = row['field']
        titles = {'call': 'CALLSIGN', 'pw': 'PASSWORD', 'pw2': 'PASSWORD AGAIN', 'email': 'RECOVERY EMAIL'}

        def done(text, f=f, i=i):
            self.lg[f] = text.strip() if f != 'call' else (text or '').upper().strip()
            rows = self._rows_login()
            if i + 1 < len(rows) and not rows[i + 1].get('toggle'):
                self.focus = i + 1
            else:
                self.focus = len(rows) + (1 if self.lg['mode'] == 'signup' else 0)
        self.entry.open(titles[f], self.lg.get(f, ''), done,
                        max_len=10 if f == 'call' else 80 if f == 'email' else 64,
                        upper=f == 'call', predictive=False)

    def _press_login(self, b):
        lg = self.lg
        if b == 'CANCEL':
            self.go(lg.get('back') or 'home')
            return
        if b == 'HIDE':
            lg['hide'] = not lg.get('hide')
            return
        if b == 'LOGIN' and lg['mode'] != 'login':
            lg['mode'] = 'login'
            return
        if b == 'SIGN UP' and lg['mode'] != 'signup':
            lg['mode'] = 'signup'
            return
        if b == 'FORGOT?':
            lg['mode'] = 'forgot'
            self.focus = 0
            return
        if b == '< LOGIN':
            lg['mode'] = 'login'
            self.focus = 0
            return
        self._submit_login()

    def _submit_login(self):
        lg = self.lg
        mode = lg['mode']
        if mode != 'change':
            c = clean_callsign(lg.get('call'))
            if not c:
                self.note('CALLSIGN: 3-10 LETTERS, NUMBERS, _ / -')
                return
            lg['call'] = c
        if mode == 'forgot':
            def sent(_):
                self.note('IF THAT CALLSIGN HAS A RECOVERY EMAIL, A LINK IS ON ITS WAY.')
                lg['mode'] = 'login'
                self.focus = 1
            self._bg('SENDING', lambda: self.svc.forgot(lg['call']), sent)
            return
        if len(lg['pw']) < 6:
            self.note('PASSWORD: AT LEAST 6 CHARACTERS')
            return
        if mode in ('signup', 'change') and lg['pw'] != lg['pw2']:
            self.note('PASSWORDS DIFFER')
            return
        if mode == 'signup' and lg.get('rec') and '@' not in lg.get('email', ''):
            self.note('THAT EMAIL DOES NOT LOOK RIGHT')
            return
        if self.busy:
            return
        if mode == 'login':
            self._bg('LOGGING IN', lambda: self.svc.login(lg['call'], lg['pw']), self._logged_in)
        elif mode == 'signup':
            self._bg('SIGNING UP', lambda: self.svc.sign_up(lg['call'], lg['pw'],
                                                            lg.get('email', '') if lg.get('rec') else ''),
                     self._logged_in)
        elif mode == 'callsign':
            def renamed(c):
                self.lg = {}
                self.note(f'YOUR CALLSIGN IS NOW {c}')
                self.go('account', focus=0)
            self._bg('CHANGING', lambda: self.svc.change_callsign(lg['call'], lg['pw']), renamed)
        else:
            def changed(_):
                self.lg = {}
                self.note('PASSWORD CHANGED')
                self.go('account', focus=1)
            self._bg('CHANGING', lambda: self.svc.change_password(lg['pw']), changed)

    def _logged_in(self, me):
        self.lg = {}
        self.note(f"LOGGED IN AS {me['callsign']}")
        self.go('home')

    def _draw_login(self):
        mode = self.lg.get('mode')
        title = {'login': 'LOGIN', 'signup': 'SIGN UP', 'change': 'CHANGE PASSWORD',
                 'callsign': 'CHANGE CALLSIGN', 'forgot': 'FORGOT PASSWORD'}.get(mode, '')
        self._title(title)
        rows = self._rows_login()
        self._draw_rows(rows, top=100 if len(rows) > 3 else 120, row_h=40 if len(rows) > 3 else 44)
        if mode == 'callsign':
            self._empty('ONCE PER 30 DAYS', y=230)
        if self.busy:
            self.mt_small.draw(self.screen, self.busy + '...', CX, 290, C.COLOR_HIGHLIGHT, center=True)

    # ─── COMRADES ──────────────────────────────────────────────────────────

    def _rows_comrades(self):
        rows = []
        for c in sorted(self.svc.comrades, key=lambda c: c.get('callsign', '')):
            if c.get('state') == 'friend':
                # a renamed comrade: "NEW (WAS OLD)" for 14 days, only here (Jase)
                lab = c['callsign'] + (f" (WAS {c['was']})" if c.get('was') else '')
                rows.append({'label': lab, 'value': seen_label(c.get('seen_ms')),
                             'lit': seen_label(c.get('seen_ms')) == 'ON AIR', 'id': c['id'], 'c': c})
            elif c.get('state') == 'outgoing':
                rows.append({'label': c['callsign'], 'value': 'NOT CONFIRMED YET', 'dim': True, 'id': c['id'], 'c': c})
        return rows

    def _press_row_comrades(self, i, row):
        c = row['c']
        if c.get('state') == 'outgoing':
            self._ask(f"TAKE BACK INVITE TO {c['callsign']}?",
                      lambda: self._bg('TAKING BACK', lambda: self.svc.remove(c['id']),
                                       lambda _: self.note('INVITE TAKEN BACK')))
            return
        self.peer = c
        self.go('comrade', focus=0)

    def _press_comrades(self, b):
        if b == 'INVITE':
            self.entry.open('INVITE CALLSIGN', '', self._invite, max_len=10, upper=True, predictive=False)
        elif b.startswith('REQUESTS'):
            self._open_requests()
        elif b.startswith('GROUPS'):
            self.go('groups', focus=0)
        elif b == 'ALERTS':
            self.go('alerts', focus=0)
        elif b == 'MENU':
            self.go('home')

    def _invite(self, call):
        c = clean_callsign(call)
        if not c:
            self.note('CALLSIGN: 3-10 LETTERS, NUMBERS, _ / -')
            return
        words = {'sent': f'INVITE SENT TO {c}', 'friends': f'{c} IS NOW A COMRADE',
                 'not found': f'{c} NOT FOUND', 'self': "THAT'S YOU", 'already': f'{c} ALREADY ASKED'}
        self._bg('INVITING', lambda: self.svc.invite(c), lambda r: self.note(words.get(r, str(r).upper())))

    def _draw_comrades(self):
        self._title('COMRADES')
        rows = self._rows_comrades()
        if not rows:
            self._empty('NO COMRADES YET')
        self._draw_rows(rows)

    # ─── COMRADE ───────────────────────────────────────────────────────────

    def _press_comrade(self, b):
        c = self.peer
        if b == 'REMOVE':
            self._ask(f"REMOVE {c['callsign']}?",
                      lambda: self._bg('REMOVING', lambda: self.svc.remove(c['id']),
                                       lambda _: (self.note(f"{c['callsign']} REMOVED"), self.go('comrades'))))
            return
        self._open_compose(back='comrade', to=[c['id']])
        if b == 'PHOTO':
            self._compose_button('PHOTO')
        elif b == 'VIDEO':
            self._compose_button('VIDEO')
        elif b == 'TEXT':
            self._compose_button('TEXT')

    def _draw_comrade(self):
        c = self.peer or {}
        now = time.time()
        self.mt_big.draw(self.screen, c.get('callsign', ''), CX, 130, C.COLOR_BRIGHT, center=True,
                         t0=self.seen.t0(('peer', c.get('id')), now), now=now)
        cur = self.svc.comrade(c.get('id')) or c
        lab = seen_label(cur.get('seen_ms')) or 'NOT SEEN YET'
        self.mt_row.draw(self.screen, lab, CX, 190, C.COLOR_HIGHLIGHT if lab == 'ON AIR' else C.COLOR_DIM,
                         center=True)
        al = 'ALERTS MUTED' if self.svc.is_muted(c.get('id')) else 'ALERTS ON'
        self.mt_small.draw(self.screen, al, CX, 232, C.COLOR_FAINT, center=True)

    # ─── REQUESTS ──────────────────────────────────────────────────────────

    def _open_requests(self):
        """REQUESTS: everything waiting on me in one place (2026-12-18)."""
        self.ticks = set()
        self.go('requests', focus=0)
        self._bg_quiet(self.svc.load_asking, lambda _: self._one_tick())

    def _bg_quiet(self, work, done):
        def run():
            try:
                r = work()
            except Exception as ex:
                print(f'[COMRAD] {ex!r}', flush=True)
                return
            self._jobs.put(lambda: done(r))
        threading.Thread(target=run, daemon=True).start()

    def _one_tick(self):
        rows = self._rows_requests()
        if len(rows) == 1 and not self.ticks and self.view == 'requests':
            self.ticks = {rows[0]['id']}

    def _rows_requests(self):
        """a) comrade requests, b) invites to a group, c) people asking to join
        my private groups. Two lines each: the name, then what it is."""
        rows = [{'label': c['callsign'], 'sub': 'WANTS TO BE COMRADES', 'id': ('c', c['id'], ''),
                 'name': c['callsign']} for c in self.svc.incoming()]
        for g in sorted(self.svc.invites(), key=lambda g: g.get('name', '')):
            rows.append({'label': g.get('name', ''), 'icon': 'group',
                         'sub': f"INVITE FROM {g.get('creator_callsign', '')}", 'id': ('i', g['id'], ''),
                         'name': g.get('name', '')})
        asking = getattr(self.svc, 'asking', None) or {}
        for g in self.svc.groups:
            for u in asking.get(g.get('id'), []):
                rows.append({'label': f"{u.get('callsign', '')} > {g.get('name', '')}", 'icon': 'group',
                             'sub': 'WANTS TO JOIN', 'id': ('a', g['id'], u.get('id', '')),
                             'name': u.get('callsign', '')})
        for r in rows:
            r['tick'] = r['id'] in self.ticks
        return rows

    def _press_row_requests(self, i, row):
        self.ticks ^= {row['id']}

    def _press_requests(self, b):
        if b == 'COMRADES':
            self.go('comrades')
            return
        rows = {r['id']: r for r in self._rows_requests()}
        picked = [k for k in sorted(self.ticks) if k in rows]
        if not picked:
            return
        accept = b.startswith('CONFIRM')

        def work():
            for kind, rid, uid in picked:
                if kind == 'c':
                    self.svc.answer(rid, accept)
                elif kind == 'i':
                    self.svc.group_answer(rid, accept)
                else:
                    self.svc.group_admin(rid, 'accept' if accept else 'deny', user=uid)
            if any(k[0] == 'a' for k in picked):
                self.svc.load_asking()
            return len(picked)

        def done(n):
            self.ticks = set()
            if not accept:
                self.note(f'{n} DENIED')
            elif n > 1:
                self.note(f'{n} ACCEPTED')
            else:
                kind, rid, uid = picked[0]
                name = rows[picked[0]]['name']
                self.note({'c': '1 ADDED', 'i': f"YOU'RE IN {name}", 'a': f'{name} LET IN'}[kind])
            if not self.svc.request_count():
                self.go('comrades')
        self._bg('CONFIRMING' if accept else 'DENYING', work, done)

    def _draw_requests(self):
        self._title('REQUESTS')
        rows = self._rows_requests()
        if not rows:
            self._empty('NO REQUESTS' if not self.svc.request_count() else 'LOADING...')
        self._draw_rows(rows, row_h=46)

    # ─── ALERTS ────────────────────────────────────────────────────────────

    def _rows_alerts(self):
        rows = [{'label': c['callsign'], 'value': 'MUTED' if self.svc.is_muted(c['id']) else 'ON',
                 'dim': self.svc.is_muted(c['id']), 'id': c['id']}
                for c in sorted(self.svc.friends(), key=lambda c: c['callsign'])]
        rows += [{'label': g['name'], 'icon': 'group', 'value': 'MUTED' if self.svc.is_muted(g['id']) else 'ON',
                  'dim': self.svc.is_muted(g['id']), 'id': g['id']}
                 for g in sorted(self.svc.groups, key=lambda g: g.get('name', '')) if g.get('state') == 'member']
        return rows

    def _press_row_alerts(self, i, row):
        uid = row['id']
        muted = not self.svc.is_muted(uid)
        self._bg('SAVING', lambda: self.svc.set_muted(uid, muted))

    def _press_alerts(self, b):
        self.go('comrades' if b == 'COMRADES' else 'home')

    def _draw_alerts(self):
        self._title('ALERTS')
        rows = self._rows_alerts()
        if not rows:
            self._empty('NO COMRADES YET')
        self._draw_rows(rows)

    # ─── INBOX ─────────────────────────────────────────────────────────────

    def _chains(self):
        if self.svc.chains is None:
            return {}
        split = str(self.settings.get('split_texts', 'on')) == 'on'
        combine = {'g:' + g['id'] for g in self.svc.groups if self._combined(g)}
        return self.svc.chains.build(self.svc.inbox, store.decoded(), split, combine)

    def _split(self):
        return str(self.settings.get('split_texts', 'on')) == 'on'

    def _col_rows(self, col):
        """One column of INBOX (col 'texts' or 'photos'): one-line rows."""
        out = []
        for key, es in self._chains().items():
            peer, kind = CH.chain_of(key)
            if kind != col:
                continue
            call = next((e['peer_call'] for e in reversed(es) if e.get('peer_call')), '?')
            out.append({'call': call, 'time': hhmm(es[-1]['at']), 'at': es[-1]['at'],
                        'lit': any(e.get('fresh') for e in es), 'key': key, 'group': CH.is_group(peer)})
        if str(self.settings.get('sort', 'LATEST')) == 'A-Z':
            out.sort(key=lambda r: r['call'])
        else:
            out.sort(key=lambda r: r['at'], reverse=True)
        return out

    def _rows_inbox(self):
        if self._split():
            # the two columns are what the knob picks (Jase 2026-12-17);
            # inside one, the knob moves through its rows (_key_column)
            return [{'col': 'texts'}, {'col': 'photos'}]
        rows = []
        q = self.svc.outbox_count()
        if q:
            rows.append({'label': 'WAITING FOR SIGNAL', 'value': str(q), 'dim': True, 'outbox': True})
        chs = []
        for key, es in self._chains().items():
            peer, kind = CH.chain_of(key)
            new = sum(1 for e in es if e.get('fresh'))
            call = next((e['peer_call'] for e in reversed(es) if e.get('peer_call')), '?')
            chs.append({'label': call, 'value': f'{new} NEW' if new else hhmm(es[-1]['at']),
                        'lit': bool(new), 'new': new, 'icon': 'speech' if kind == 'texts' else
                        'photo' if kind == 'photos' else 'both', 'key': key, 'at': es[-1]['at']})
        if str(self.settings.get('sort', 'LATEST')) == 'A-Z':
            chs.sort(key=lambda r: (r['label'], r['icon']))
        else:
            chs.sort(key=lambda r: r['at'], reverse=True)
        return rows + chs

    def _press_row_inbox(self, i, row):
        if row.get('col'):
            if not self._col_rows(row['col']):
                return
            self.inbox_col = row['col']
            return
        if row.get('outbox'):
            self.note('TRYING NOW')
            self.svc.nudge()
            return
        self._open_chain(row['key'])

    def _press_inbox(self, b):
        if b == 'COMPOSE':
            self._open_compose(back='inbox')
        elif b == 'SETTINGS':
            self.go('settings', focus=0)
        else:
            self.go('home')

    def _key_column(self, key):
        """Inside an INBOX column: knob moves, press opens, Back steps out."""
        col = self.inbox_col
        rows = self._col_rows(col)
        pos = self.col_pos.get(col, 0)
        if key in (pygame.K_LEFT, pygame.K_RIGHT) and rows:
            pos = max(0, min(len(rows) - 1, pos + (-1 if key == pygame.K_LEFT else 1)))
            self.col_pos[col] = pos
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER) and rows:
            self._open_chain(rows[min(pos, len(rows) - 1)]['key'])
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
            self.inbox_col = None
            self.focus = 0 if col == 'texts' else 1

    def _draw_columns(self):
        """INBOX, SPLIT TEXTS on: TEXT | MEDIA columns (Jase 2026-12-17)."""
        self._title('INBOX')
        top_line = 92
        bottom = 326
        now = time.time()
        line_col = C.COLOR_FAINT
        hw = chord(top_line, 18)
        pygame.draw.line(self.screen, line_col, (CX - hw, top_line), (CX + hw, top_line), 1)
        pygame.draw.line(self.screen, line_col, (CX, top_line), (CX, int(CY + chord(CX, 0))), 1)
        q = self.svc.outbox_count()
        if q:
            bottom = 314
        row_h = 24
        for ci, (col, label) in enumerate((('texts', 'TEXT'), ('photos', 'MEDIA'))):
            picking = self.inbox_col is None and self.focus == ci
            inside = self.inbox_col == col
            lx = CX - 62 if ci == 0 else CX + 62
            lcol = self._pulse(C.COLOR_HIGHLIGHT) if picking else (C.COLOR_HIGHLIGHT if inside else C.COLOR_DIM)
            self.mt_small.draw(self.screen, label, lx, top_line - 12, lcol, center=True)
            if picking:
                w = self.mt_small.width(label) + 16
                pygame.draw.rect(self.screen, lcol, (lx - w // 2, top_line - 22, w, 20), 1)
            rows = self._col_rows(col)
            if not rows:
                self.mt_small.draw(self.screen, 'NONE', lx, top_line + 30, C.COLOR_FAINT, center=True)
                continue
            n_vis = max(1, (bottom - top_line - 6) // row_h)
            pos = min(self.col_pos.get(col, 0), len(rows) - 1)
            if len(rows) > n_vis:
                sc = max(0, min(pos - n_vis // 2, len(rows) - 1 - n_vis // 2))
            else:
                sc = 0
            self.col_scroll[col] = sc
            y = top_line + 6
            for i in range(sc, min(len(rows), sc + n_vis)):
                r = rows[i]
                half = chord(y + row_h / 2, 12)
                x0 = CX - half if ci == 0 else CX + 6
                x1 = CX - 6 if ci == 0 else CX + half
                rect = pygame.Rect(int(x0), y, int(x1 - x0), row_h - 2)
                if r['lit']:
                    fill = pygame.Surface(rect.size, pygame.SRCALPHA)
                    fill.fill((*C.COLOR_FAINT, 90))
                    self.screen.blit(fill, rect)
                cur = inside and i == pos
                if cur:
                    pygame.draw.rect(self.screen, self._pulse(C.COLOR_HIGHLIGHT), rect, 1)
                tcol = C.COLOR_HIGHLIGHT if (r['lit'] or cur) else C.COLOR_TEXT
                tx = rect.x + 6
                if r.get('group'):
                    # a group: two-heads icon, name cut to 5 (Jase 2026-12-18)
                    self._icon('group', tx + 7, rect.centery, tcol)
                    tx += 17
                    call = r['call'][:5] + ('...' if len(r['call']) > 5 else '')
                else:
                    call = r['call'][:6] + ('...' if len(r['call']) > 6 else '')
                self.mt_small.draw(self.screen, call, tx, rect.y + 4, tcol, line_index=i,
                                   t0=self.seen.t0(('col', col, r['key']), now), now=now)
                ts = self.f_tiny.render(r['time'], True, C.COLOR_DIM if not r['lit'] else C.COLOR_HIGHLIGHT)
                self.screen.blit(ts, ts.get_rect(midright=(rect.right - 5, rect.centery)))
                y += row_h
            # a short dark fade at the bottom edge of the column
            fx0 = CX - chord(bottom, 0) if ci == 0 else CX + 1
            fx1 = CX - 1 if ci == 0 else CX + chord(bottom, 0)
            for k in range(8):
                fade = pygame.Surface((max(1, int(fx1 - fx0)), 1), pygame.SRCALPHA)
                fade.fill((*C.COLOR_BG, int(255 * k / 8)))
                self.screen.blit(fade, (fx0, bottom - 8 + k))
        if q:
            self.mt_small.draw(self.screen, f'WAITING FOR SIGNAL · {q}', CX, bottom + 6, C.COLOR_DIM, center=True)

    def _draw_inbox(self):
        if self._split():
            self._draw_columns()
            return
        self._title('INBOX')
        rows = self._rows_inbox()
        if not rows:
            self._empty('NO MESSAGES YET')
        self._draw_rows(rows)

    # ─── chains ────────────────────────────────────────────────────────────

    def _chain_kind(self):
        return CH.chain_of(self.chain_key)[1] if self.chain_key else ''

    def _chain_entries(self):
        if not self.chain_key:
            return []
        return self._chains().get(self.chain_key, [])

    def _chain_peer(self):
        es = self._chain_entries()
        pid = CH.chain_of(self.chain_key)[0] if self.chain_key else None
        call = next((e['peer_call'] for e in es if e.get('peer_call')), '')
        if pid and CH.is_group(pid):
            g = self.svc.group_by_id(pid) or {}
            return {'id': pid, 'callsign': g.get('name') or call, 'group': g}
        c = self.svc.comrade(pid) or {'id': pid, 'callsign': call}
        if not c.get('callsign'):
            c = dict(c, callsign=call)
        return c

    def _open_chain(self, key):
        self.chain_key = key
        self.pick = None
        self.nothing = set()
        kind = CH.chain_of(key)[1]
        es = self._chains().get(key, [])
        if kind == 'photos':
            self.go('chain')
            if es:
                last = es[-1]
                self.pick = last['key']
                bt = self._buttons()
                if last['dir'] == 'in' and last.get('fresh'):
                    self.focus = len(self._rows()) + bt.index('DECODE')
                elif last.get('item'):
                    self.focus = len(self._rows()) + bt.index('VIEW')
        else:
            self.go('chat')
            self.focus = len(self._rows()) + 1          # on COMPOSE
        if str(self.settings.get('auto_decode', 'off')) == 'on':
            fresh = [e for e in es if e.get('fresh')]
            if fresh:
                e = fresh[-1]
                if kind == 'photos' or e['kind'] != 'text':
                    self._start_decode(e)
                else:
                    self._decode_here(e)

    def _picked(self):
        es = self._chain_entries()
        return next((e for e in es if e['key'] == self.pick), None)

    def _can_decode(self, e):
        return bool(e.get('fresh') or store.has_rx(e.get('tx_id', '') or '') or self._inbox_row(e))

    def _inbox_row(self, e):
        tid = e.get('tx_id')
        return next((t for t in self.svc.inbox if t['id'] == tid and t.get('file')), None) if tid else None

    def _tx_of(self, e):
        t = next((t for t in self.svc.inbox if t['id'] == e.get('tx_id')), None)
        if t:
            return t
        return {'id': e.get('tx_id'), 'sender': e['peer_id'], 'sender_callsign': e['peer_call'],
                'kind': e['kind'], 'mode': e.get('mode', ''), 'created': '', 'file': ''}

    def _entry_line(self, e):
        """One PHOTOS chain line: kind, time, NEW / SEEN, its text."""
        word = KIND_WORD.get(e['kind'], e['kind'].upper())
        bits = [word, hhmm(e['at'])]
        if CH.is_group(e.get('peer_id')) and e['dir'] == 'in' and e.get('from_call'):
            bits.insert(0, e['from_call'] + ' ·')      # who sent it, in a group
        if e['dir'] == 'in' and e.get('fresh'):
            bits.append('NEW')
        # (no SEEN / WAITING words: a sent row pulses until seen, Jase 2026-12-18)
        text = e.get('text') or (media.item_text(e.get('item')) if e.get('item') else '')
        return '  '.join(b for b in bits if b), text

    def _seen(self, e):
        for r in self.svc.sent_rows:
            if (r.get('recipient') == e['peer_id'] and r.get('kind') == e['kind']
                    and abs(CH.parse_time(r.get('created')) - e['at']) < 120_000):
                return bool(r.get('seen'))
        return False

    def _rows_chain(self):
        """Compact one-line media rows (handoff 2026-12-18):
        [picture] [SENDER] [caption...] [time]; no type word, no YOU."""
        rows = []
        thumbs_on = str(self.settings.get('thumbs', 'on')) == 'on'
        for e in self._chain_entries():
            fresh = e['dir'] == 'in' and bool(e.get('fresh'))
            item = e.get('item')
            kind = {'picture': 'photo', 'video': 'video'}.get(e['kind'], 'text')
            thumb = (item if thumbs_on and item and not fresh
                     and A.kind_of(item) in ('pic', 'flick') else None)
            text = '' if fresh else (e.get('text') or (media.item_text(item) if item else '') or '')
            sender = (e.get('from_call') or '') if (CH.is_group(e.get('peer_id')) and e['dir'] == 'in') else ''
            st, count = self.svc.sent_state(e)
            rows.append({'kind': kind, 'count': count, 'thumb': thumb, 'sender': sender, 'cap': text,
                         'time': hhmm(e['at']), 'fresh': fresh,
                         'wrap': kind == 'text' and not fresh,       # a decoded text in a COMBINED chain
                         'align': 'left' if e['dir'] == 'in' else 'right',
                         'tick': e['key'] == self.pick,
                         'strike': st == 'failed', 'pulse': st == 'pulse', 'e': e})
        return rows

    def _press_row_chain(self, i, row):
        e = row['e']
        self.pick = e['key']
        bt = self._buttons()
        n = len(self._rows())
        if e['dir'] == 'in' and e.get('fresh'):
            self.focus = n + bt.index('DECODE')
        elif e.get('item'):
            self.focus = n + bt.index('VIEW')

    def _press_chain(self, b):
        e = self._picked()
        if b == 'GROUP':
            self._open_group(CH.chain_of(self.chain_key)[0][2:])
            return
        if b == '< INBOX':
            self.go('inbox')
        elif b == 'MENU':
            self.go('home')
        elif b == 'DECODE' and e:
            self._start_decode(e)
        elif b == 'VIEW' and e:
            self._open_view(e)
        elif b == 'REPLY':
            self._open_compose(back=self.view, to=[self._chain_peer()['id']], under=True)
        elif b == 'DELETE':
            items = ['THIS ONE', 'ALL PHOTOS'] if self._chain_kind() == 'photos' else ['ALL']
            self.sub.open(items, self._menu(self._buttons()).button_angles[self._buttons().index('DELETE')],
                          disabled=[e is None] + [False] * (len(items) - 1))

    def _delete_entries(self, es):
        keys = [e['key'] for e in es]
        txs = [e['tx_id'] for e in es if e['dir'] == 'in' and e.get('tx_id')]

        def work():
            for t in txs:
                try:
                    self.svc.delete_tx(t)
                except net.ServerError as ex:
                    print(f'[COMRAD] delete {t}: {ex.message}', flush=True)
            self.svc.chains.forget(keys)
            return len(keys)

        def done(n):
            self.note(f'{n} DELETED')
            self.pick = None
            if not self._chain_entries():
                self.go('inbox')
            else:
                self.focus = min(self.focus, len(self._rows()) + len(self._buttons()) - 1)
        self._bg('DELETING', work, done)

    def _draw_chain(self):
        self._title(self._chain_peer().get('callsign', '') + '  MEDIA')
        rows = self._rows_chain()
        self.svc.want_sent_fast = self._recheck_sent([r['e'] for r in rows])
        if not rows:
            self._empty('NOTHING HERE')
        self._draw_compact(rows)

    def _recheck_sent(self, es):
        """Ask the server again every 15 s: a line of mine still pulses, or it
        is a BROADCAST I run (its count can still go up)."""
        mine = [e for e in es if e['dir'] == 'out']
        return bool(mine) and (self.svc.runs_broadcast(mine[0]['peer_id'])
                               or any(self.svc.sent_state(e)[0] == 'pulse' for e in mine))

    def _count_size(self, n):
        return max(22, self.f_small.size(str(n))[0] + 10), 18

    def _count_box(self, n, x, y):
        """Square box: how many members decoded a BROADCAST line (never who)."""
        w, h = self._count_size(n)
        rect = pygame.Rect(int(x), int(y), w, h)
        pygame.draw.rect(self.screen, (0, 0, 0), rect)
        pygame.draw.rect(self.screen, C.COLOR_DIM, rect, 2)
        s = self.f_small.render(str(n), True, C.COLOR_BRIGHT)
        self.screen.blit(s, s.get_rect(center=(rect.centerx, rect.centery + 1)))

    # compact media rows ----------------------------------------------------
    CBOX_HANG = 9               # the count box hangs this far below its row
    CROW_H = 34                 # one row (was about 2 lines)
    CBOX = (36, 27)             # picture / icon box

    def _crow_lines(self, r, width):
        """Wrapped lines of a decoded text row in a COMBINED chain (max 4)."""
        f = self.f_small
        words, lines, cur = r['cap'].replace('\n', ' ').split(' '), [], ''
        for w in words:
            t = (cur + ' ' + w).strip()
            if _glyphs.size(f, t)[0] <= width or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        if len(lines) > 4:
            lines = lines[:4]
            lines[3] = lines[3][:max(1, len(lines[3]) - 3)] + '...'
        return lines or ['']

    def _crow_h(self, r):
        hang = self.CBOX_HANG if r['count'] else 0
        if not r['wrap']:
            return self.CROW_H + hang
        n = len(self._crow_lines(r, 250)) + (1 if r['sender'] else 0)
        return max(self.CROW_H, n * 15 + 10) + hang

    def _draw_compact(self, rows, top=LIST_TOP, bottom=LIST_BOTTOM):
        """Media chain list. Opens and stays on the NEWEST row while rows
        redraw (thumbnails, decoded text), until the knob goes up into the
        list; knobbing back down past the last row pins it again."""
        n = len(rows)
        f = -1 if getattr(self, '_under_draw', False) else self.focus
        hs = [self._crow_h(r) for r in rows]
        gap = 2
        span = bottom - top
        prev = getattr(self, '_cfocus', None)
        if 0 <= f < n:
            self.chain_pin = False
        elif prev is not None and 0 <= prev < n and f >= n:
            self.chain_pin = prev == n - 1          # left the list from its last row
        if f >= 0:
            self._cfocus = f
        total = sum(hs) + gap * n
        margin = 20 if total > span else 0          # a little room after the last row

        def first_fitting_end(end):
            used, i = margin, end
            while i >= 0 and used + hs[i] + gap <= span:
                used += hs[i] + gap
                i -= 1
            return i + 1
        if n:
            if 0 <= f < n:
                if f < self.scroll:
                    self.scroll = f
                else:
                    lo = first_fitting_end(f) if f == n - 1 else None
                    if lo is None:
                        used, i = 0, f
                        while i >= 0 and used + hs[i] + gap <= span:
                            used += hs[i] + gap
                            i -= 1
                        lo = i + 1
                    self.scroll = max(self.scroll, lo)
            elif self.chain_pin:
                self.scroll = first_fitting_end(n - 1)
            self.scroll = max(0, min(self.scroll, n - 1))
        now = time.time()
        pk = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 4.0))
        y = top
        for i in range(self.scroll, n):
            r, h = rows[i], hs[i]
            if y + h > bottom:
                break
            rh = h - (self.CBOX_HANG if r['count'] else 0)
            self._draw_crow(r, i, y, rh, i == f, pk, now)
            if r['count']:
                right = int(CX + min(175, chord(y + rh / 2, 30)))
                self._count_box(r['count'], right - 10 - self._count_size(r['count'])[0], y + rh - 9)
            y += h + gap
        if total > span:
            pos = (f + 1) if 0 <= f < n else n
            s = self.f_tiny.render(f'{pos}/{n}', True, C.COLOR_DIM)
            self.screen.blit(s, s.get_rect(center=(CX, bottom + 6)))

    def _dashed_rect(self, col, rect, dash=4):
        x0, y0, x1, y1 = rect.left, rect.top, rect.right - 1, rect.bottom - 1
        for x in range(x0, x1 + 1, dash * 2):
            pygame.draw.line(self.screen, col, (x, y0), (min(x + dash - 1, x1), y0))
            pygame.draw.line(self.screen, col, (x, y1), (min(x + dash - 1, x1), y1))
        for y in range(y0, y1 + 1, dash * 2):
            pygame.draw.line(self.screen, col, (x0, y), (x0, min(y + dash - 1, y1)))
            pygame.draw.line(self.screen, col, (x1, y), (x1, min(y + dash - 1, y1)))

    def _draw_crow(self, r, i, y, h, focused, pk, now):
        mine = r['align'] == 'right'
        half = min(175, chord(y + h / 2, 30))
        w = int(2 * half * 0.84)
        x = int(CX - half) if not mine else int(CX + half - w)
        rect = pygame.Rect(x, y, w, h)

        def dimmed(c):
            return tuple(int(v * pk) for v in c) if r['pulse'] else c
        if focused or r['tick']:
            fill = pygame.Surface(rect.size, pygame.SRCALPHA)
            fill.fill((*C.COLOR_FAINT, 70))
            self.screen.blit(fill, rect)
        bcol = C.COLOR_TEXT if r['fresh'] else C.COLOR_DIM
        if focused:
            pygame.draw.rect(self.screen, self._pulse(C.COLOR_HIGHLIGHT), rect, 2)
        elif mine:
            self._dashed_rect(dimmed(bcol), rect)
        else:
            pygame.draw.rect(self.screen, bcol, rect, 1)
        tcol = C.COLOR_HIGHLIGHT if (focused or r['fresh']) else C.COLOR_TEXT
        tcol = dimmed(tcol)
        lx, rx = rect.x + 6, rect.right - 6
        # right end: time, or DECODE on a new one, or the pick tick
        if r['tick']:
            tx, ty = rx - 16, rect.centery - 8
            pygame.draw.rect(self.screen, C.COLOR_TEXT, (tx, ty, 16, 16))
            pygame.draw.lines(self.screen, (0, 0, 0), False,
                              [(tx + 3, ty + 8), (tx + 7, ty + 12), (tx + 13, ty + 4)], 2)
            rx = tx - 6
        elif r['fresh']:
            ds = self.f_small.render('DECODE', True, C.COLOR_HIGHLIGHT)
            dr = ds.get_rect(midright=(rx, rect.centery))
            self.screen.blit(ds, dr)
            pygame.draw.circle(self.screen, C.COLOR_HIGHLIGHT, (dr.x - 7, rect.centery), 3)
            rx = dr.x - 16
        else:
            ts = self.f_tiny.render(r['time'], True, dimmed(C.COLOR_DIM if not focused else C.COLOR_HIGHLIGHT))
            tr = ts.get_rect(midright=(rx, rect.centery if not r['wrap'] else rect.bottom - (17 if r['count'] else 10)))
            self.screen.blit(ts, tr)
            if not r['wrap']:
                rx = tr.x - 8
        if r['wrap']:                       # a decoded text: the words themselves
            yy = rect.y + 5
            if r['sender']:
                ss = self.f_tiny.render(r['sender'], True, C.COLOR_DIM)
                self.screen.blit(ss, (lx, yy))
                yy += 15
            lines = self._crow_lines(r, rect.width - 12 - 40)
            for k, ln in enumerate(lines):
                ls = _glyphs.render(self.f_small, ln, True, tcol)
                self.screen.blit(ls, (lx, yy))
                if r['strike']:
                    pygame.draw.line(self.screen, tcol, (lx, yy + 6), (lx + ls.get_width(), yy + 6), 2)
                yy += 15
            return
        # picture box: the thumbnail, or an icon in a dashed box
        bw, bh = self.CBOX
        by = rect.centery - bh // 2
        th = self._small_thumb(r['thumb'], bh) if r['thumb'] else None
        if th is not None:
            self._blit_thumb(th, lx, by, r['thumb'])
            bw = th.get_width()
        else:
            icol = C.COLOR_TEXT if r['fresh'] else C.COLOR_DIM
            self._dashed_rect(dimmed(icol), pygame.Rect(lx, by, bw, bh), 3)
            cx, cy = lx + bw // 2, by + bh // 2
            if r['kind'] == 'video':
                pygame.draw.polygon(self.screen, dimmed(icol), [(cx - 4, cy - 6), (cx - 4, cy + 6), (cx + 6, cy)])
            else:
                self._icon('photo' if r['kind'] == 'photo' else 'speech', cx, cy + 1, dimmed(icol))
        lx += bw + 8
        if r['sender']:
            ss = self.f_small.render(r['sender'], True, C.COLOR_DIM if not focused else C.COLOR_HIGHLIGHT)
            self.screen.blit(ss, ss.get_rect(midleft=(lx, rect.centery)))
            lx += ss.get_width() + 8
        cap = r['cap'].replace('\n', ' ')
        if cap and rx - lx > 20:
            if _glyphs.size(self.f_small, cap)[0] > rx - lx:
                cut = len(cap)
                while cut > 1 and _glyphs.size(self.f_small, cap[:cut].rstrip() + '...')[0] > rx - lx:
                    cut = _glyphs.safe_cut(cap, cut - 1)
                cap = cap[:cut].rstrip() + '...'
            cs = _glyphs.render(self.f_small, cap, True, tcol)
            cr = cs.get_rect(midleft=(lx, rect.centery))
            self.screen.blit(cs, cr)
            if r['strike']:
                pygame.draw.line(self.screen, tcol, (cr.x, cr.centery), (cr.right, cr.centery), 2)
        elif r['strike']:
            pygame.draw.line(self.screen, tcol, (lx, rect.centery), (rx, rect.centery), 2)

    # ─── CHAT (a TEXTS chain, or the mixed chain) ──────────────────────────

    def _rows_chat(self):
        return [{'e': e} for e in self._chain_entries()]

    def _chat_words(self, e):
        """(head, words, state) of one chat line."""
        who = 'YOU' if e['dir'] == 'out' else (e.get('from_call') or e.get('peer_call', ''))
        head = f"{who}  {hhmm(e['at'])}"
        if e['kind'] != 'text':
            word = KIND_WORD.get(e['kind'], '')
            if e['dir'] == 'in' and e.get('fresh'):
                words = f'NEW {word} · PRESS TO DECODE'
            else:
                words = f'{word} · PRESS TO VIEW' if e.get('item') else word
            text = e.get('text') or media.item_text(e.get('item'))
            if text:
                words += '\n' + text
        else:
            inl = self.inline
            if inl and inl['key'] == e['key']:
                words = inl['rx'].text or 'LISTENING...'
            elif e['dir'] == 'in' and e['key'] in self.nothing:
                words = 'NOTHING CAME THROUGH · PRESS TO DECODE AGAIN'
            elif e['dir'] == 'in' and e.get('fresh'):
                words = 'NEW · PRESS TO DECODE'
            else:
                words = e.get('text') or media.item_text(e.get('item')) or 'TEXT'
        return head, words, self.svc.sent_state(e)[0]

    def _press_row_chat(self, i, row):
        e = row['e']
        if self.inline and self.inline['key'] == e['key']:
            self._stop_inline()
            return
        if e['kind'] != 'text':
            if e['dir'] == 'in' and e.get('fresh'):
                self._start_decode(e)
            elif e.get('item'):
                self._open_view(e)
            return
        if e['dir'] == 'in' and (e.get('fresh') or e['key'] in self.nothing
                                 or not (e.get('text') or e.get('item'))):
            if self._can_decode(e):
                self._decode_here(e)
            else:
                self.note('TRANSMISSION IS GONE')

    def _press_chat(self, b):
        peer = self._chain_peer()
        if b == 'GROUP':
            self._stop_inline()
            self._open_group(peer['id'][2:])
            return
        if b == '< INBOX':
            self._stop_inline()
            self.go('inbox')
        elif b == 'MENU':
            self._stop_inline()
            self.go('home')
        elif b == 'COMPOSE':
            def done(text):
                self.chat_draft = text.strip('\n')
                if self.chat_draft.strip():
                    self.focus = len(self._rows()) + self._buttons().index('TRANSMIT')
            self.entry.open('TEXT', self.chat_draft, done, max_len=media.MAX_TEXT)
        elif b == 'TRANSMIT':
            text = self.chat_draft.strip()
            if not text:
                return
            recips = self._drop_empty_groups([(peer['id'], peer.get('callsign', ''))])
            if recips:
                self._transmit_text(text, recips, chat=True)
        elif b in ('PHOTO', 'VIDEO'):
            self._open_compose(back='chat', to=[peer['id']], under=True)
            self._compose_button(b)
        elif b == 'DELETE':
            label = 'ALL TEXTS' if self._chain_kind() == 'texts' else f"ALL WITH {peer.get('callsign', '')}"
            bt = self._buttons()
            self.sub.open([label], self._menu(bt).button_angles[bt.index('DELETE')])

    def _draw_chat(self):
        peer = self._chain_peer()
        es = self._chain_entries()
        self.svc.want_sent_fast = self._recheck_sent(es)
        top, bottom = 52, 330
        if self.chat_draft:
            bottom = 286
        self.f_title = None
        hdr = peer.get('callsign', '') + ('  TEXTS' if self._chain_kind() == 'texts' else '')
        s = self.f_small.render(hdr, True, C.COLOR_DIM)
        self.screen.blit(s, s.get_rect(center=(CX, 24)))
        if not es:
            self._empty('NO TEXTS YET. PRESS COMPOSE TO SAY HELLO.', y=190)
        nrows = len(es)
        focus_row = self.focus if (self.focus < nrows and not getattr(self, '_under_draw', False)) else None
        anchor = focus_row if focus_row is not None else nrows - 1
        mt = self.mt_chat
        lh = mt.linesize()
        y = bottom
        now = time.time()
        i = anchor
        # lines below the anchor are not drawn while scrolled up; draw from the anchor up
        while i >= 0 and y > top:
            e = es[i]
            head, words, st = self._chat_words(e)
            mid = y - 2 * lh
            half = chord(mid, 26)
            count = self.svc.sent_state(e)[1]
            room = self._count_size(count)[0] + 6 if count else 0      # the box after the last word
            width = max(120, int(2 * half)) - room
            lines = []
            for para in words.split('\n'):
                lines.extend(mt.wrap(para, width) or [''])
            block = [('head', head)] + [('w', ln) for ln in lines]
            h = len(block) * lh + 6
            y0 = y - h
            focused = focus_row == i
            if focused:
                pygame.draw.rect(self.screen, _tc((40, 25, 0)), (CX - half - 4, y0 - 2, 2 * half + 8, h), 0)
            yy = y0
            for bi, (kind, ln) in enumerate(block):
                if yy < top - lh:
                    yy += lh
                    continue
                hw = chord(yy + lh / 2, 22)
                if kind == 'head':
                    col = C.COLOR_FAINT
                    surf = self.f_tiny.render(ln, True, col)
                    x = CX - hw if e['dir'] == 'in' else CX + hw - surf.get_width()
                    self.screen.blit(surf, (x, yy + 4))
                else:
                    if e['dir'] == 'in':
                        col = C.COLOR_HIGHLIGHT if (focused or e.get('fresh')) else C.COLOR_TEXT
                    else:
                        col = C.COLOR_BRIGHT if focused else C.COLOR_DIM
                        if st == 'pulse':
                            p = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 4.0))
                            col = tuple(int(c * p) for c in col)
                    w = mt.width(ln)
                    x = CX - hw if e['dir'] == 'in' else CX + hw - w
                    if count and bi == len(block) - 1:
                        x -= room
                        self._count_box(count, x + w + 6, yy + lh / 2 - 9)
                    if e['dir'] == 'in' and e.get('fresh') and ln == lines[0] and not (self.inline and self.inline['key'] == e['key']):
                        pygame.draw.circle(self.screen, col, (int(x + 3), int(yy + lh / 2)), 4)
                        x += 12
                    mt.draw(self.screen, ln, x, yy, col, line_index=i,
                            t0=self.seen.t0(('chat', e['key'], ln[:8]), now), now=now)
                    if st == 'failed' and ln:
                        pygame.draw.line(self.screen, col, (x, yy + lh // 2), (x + w, yy + lh // 2), 2)
                yy += lh
            y = y0 - 4
            i -= 1
        if self.chat_draft:
            box = pygame.Rect(CX - 170, 292, 340, 36)
            pygame.draw.rect(self.screen, (0, 0, 0), box)
            pygame.draw.rect(self.screen, C.COLOR_DIM, box, 1)
            t = self.chat_draft.replace('\n', ' ')
            while mt.width(t) > 320 and len(t) > 4:
                t = '...' + t[4:]
            mt.draw(self.screen, t, box.x + 10, box.y + 8, C.COLOR_BRIGHT)

    # ─── decoding in the chat (texts) ──────────────────────────────────────

    def _volume_ok(self):
        """Decoding listens to the speaker: if the sound card's speaker is
        really at 0 % or muted, nothing can come through (handoff section 7).
        Reads the card itself (amixer), not the saved VOLUME setting: the
        card's own buttons change the level too. The internal switch
        doesn't need the speaker."""
        if self._decode_source() == 'internal':
            return True
        lv = _speaker_level()
        if lv is not None and lv <= 0:
            self.note('VOLUME IS 0%: TURN IT UP TO RECEIVE')
            return False
        return True

    def _decode_here(self, e):
        if self.inline is not None or self.busy or not self._volume_ok():
            return
        tx = self._tx_of(e)

        def got(wav):
            samples = media.read_wav(wav)
            r = RX.Receiver(samples, 'text', tx.get('mode', ''), self._decode_source())
            r.start()
            self.nothing.discard(e['key'])
            self.inline = {'rx': r, 'key': e['key'], 'tx': tx, 'e': e}
        self._bg('FETCHING', lambda: self.svc.fetch(tx), got)

    def _decode_source(self):
        """'mic' (default): play out loud, decode what the mic hears.
        'internal': hidden switch only (settings.json "decode"), not in SETTINGS."""
        return 'internal' if str(store.settings().get('decode', 'mic')).lower() == 'internal' else 'mic'

    def _stop_inline(self):
        if self.inline:
            self.inline['rx'].stop()
            self._inline_done()

    def _inline_update(self):
        inl = self.inline
        if inl is None:
            return
        inl['rx'].update()
        if inl['rx'].done:
            self._inline_done()

    def _inline_done(self):
        inl, self.inline = self.inline, None
        if inl is None:
            return
        r = inl['rx']
        r.close()
        tx, e = inl['tx'], inl['e']
        text = r.text.strip()
        if not text:
            self.nothing.add(e['key'])
            self.note('NOTHING CAME THROUGH')
            return
        path = media.save_text(self.settings.get('text_album') or 'COMRAD', text,
                               r.text_mode or tx.get('mode', ''), 'in', tx.get('sender_callsign', ''))
        store.set_decoded(tx['id'], path)
        self.svc.chains.log_in(tx, path, text)

    # ─── DECODE screen (photos, videos, texts from a PHOTOS chain) ─────────

    def _start_decode(self, e, again=False):
        if self.busy or not self._volume_ok():
            return
        tx = self._tx_of(e)
        if self.view in ('chain', 'chat'):
            back = self.view
        elif self.chain_key:            # PLAY AGAIN from VIEW: back to its chain
            back = 'chain' if self._chain_kind() == 'photos' else 'chat'
        else:
            back = 'inbox'

        def got(wav):
            samples = media.read_wav(wav)
            r = RX.Receiver(samples, tx['kind'], tx.get('mode', ''), self._decode_source())
            r.start()
            self.dec = {'rx': r, 'tx': tx, 'e': e, 'again': again, 'back': back, 'saved': False}
            self.go('decode', focus=0)
        self._bg('FETCHING', lambda: self.svc.fetch(tx), got)

    def _decode_update(self):
        d = self.dec
        if d is None:
            return
        r = d['rx']
        was = r.done
        r.update()
        if r.done and not was:
            self._decode_finished()

    def _decode_finished(self):
        d = self.dec
        r, tx, e = d['rx'], d['tx'], d['e']
        self.focus = 0
        if not r.got_anything():
            self.note('NOTHING CAME THROUGH')
            return
        if d['again'] or d['saved']:
            return
        album = self.settings.get('album') or 'COMRAD'
        try:
            if tx['kind'] == 'picture':
                path = media.save_rx_photo(album, r.picture.mode, r.picture.arr, r.text.strip())
            elif tx['kind'] == 'video':
                import fastscan as fsx
                path = media.save_clip(album, r.clip_frames, r.clip.mode if r.clip else fsx.MODE_BW,
                                       'RCVD', r.clip_sound, r.clip_fps)
            else:
                path = media.save_text(self.settings.get('text_album') or 'COMRAD', r.text.strip(),
                                       r.text_mode, 'in', tx.get('sender_callsign', ''))
        except Exception as ex:
            print(f'[COMRAD] keep failed: {ex!r}', flush=True)
            self.note('COULD NOT KEEP IT')
            return
        d['saved'] = True
        store.set_decoded(tx['id'], path)
        self.svc.chains.log_in(tx, path, r.text.strip())
        # (no note: nothing covers the picture, Jase 2026-12-17)

    def _press_decode(self, b):
        d = self.dec
        if b == 'STOP':
            d['rx'].stop()
            self._decode_finished()
            return
        if b == '< INBOX':
            # back to the chain it came from (its newest row), else INBOX
            back = d['back'] if d else 'inbox'
            self._close_decode()
            self.go(back)
        elif b == 'REPLY':
            peer = d['e'].get('peer_id') or d['tx']['sender']     # a group's decode replies to the group
            back = d['back']
            self._close_decode()
            self._open_compose(back=back, to=[peer])
        elif b == 'PLAY AGAIN':
            e = d['e']
            self._close_decode()
            self.view = d['back']
            self._start_decode(e, again=True)

    def _close_decode(self):
        if self.dec:
            self.dec['rx'].close()
        self.dec = None

    def _draw_decode(self):
        d = self.dec
        if d is None:
            return
        r = d['rx']
        s = self.f_small.render('INBOX  ' + d['tx'].get('sender_callsign', ''), True, C.COLOR_DIM)
        self.screen.blit(s, s.get_rect(center=(CX, 30)))
        if d['tx']['kind'] == 'picture':
            if r.picture is not None:
                self._blit_photo(r.picture.arr, (CX, 172), (336, 252), live=not r.done)
            if r.text:
                self._text_block(r.text, 290, 3)
        elif d['tx']['kind'] == 'video':
            f = r.video_frame()
            if f is not None:
                self._blit_photo(f, (CX, 172), (320, 240), smooth=False, live=True)
        else:
            if r.text:
                self._text_block(r.text, 90, 9)
        if r.no_mic and not r.done:
            self.mt_small.draw(self.screen, 'NO MIC', CX, 60, C.COLOR_HIGHLIGHT, center=True)
        if not r.done:
            w = int(300 * r.progress)
            pygame.draw.rect(self.screen, C.COLOR_TEXT, (CX - 150, 44, w, 3))

    # ─── VIEW (what a message decoded to) ──────────────────────────────────

    def _viewables(self):
        return [e for e in self._chain_entries() if e.get('item') and e['kind'] != 'text'
                or e.get('item') and self._chain_kind() == 'photos']

    def _open_view(self, e):
        vs = self._viewables()
        keys = [x['key'] for x in vs]
        self.view_idx = keys.index(e['key']) if e['key'] in keys else 0
        self.go('view', focus=0)
        self.focus = self._view_order().index('NEXT >' if self.view_idx < len(vs) - 1 else '< PREV')

    def _view_entry(self):
        vs = self._viewables()
        return vs[self.view_idx % len(vs)] if vs else None

    def _may_reply(self, e):
        if not e or not self.chain_key:
            return bool(e)
        return self._may_send_here()

    def _kept(self, e):
        """PLAY AGAIN only while the transmission is still kept."""
        return bool(e and e['dir'] == 'in' and e.get('tx_id')
                    and (store.has_rx(e['tx_id']) or self._inbox_row(e)))

    def _view_band(self):
        """VIEW band: < INBOX · REPLY · PLAY AGAIN; < PREV / NEXT > sit on the
        ring above it (like the phone, HISTORY removed 2026-12-18)."""
        e = self._view_entry()
        out = ['< INBOX']
        if self._may_reply(e):
            out.append('REPLY')
        if self._kept(e):
            out.append('PLAY AGAIN')
        return out

    def _view_order(self):
        """Knob order: < INBOX, < PREV, NEXT >, then the rest of the band."""
        band = self._view_band()
        return band[:1] + ['< PREV', 'NEXT >'] + band[1:]

    def _view_off(self, b):
        n = len(self._viewables())
        return (b == '< PREV' and self.view_idx <= 0) or (b == 'NEXT >' and self.view_idx >= n - 1)

    def _key_view(self, key):
        order = self._view_order()
        n = len(order)
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.focus = (self.focus + (-1 if key == pygame.K_LEFT else 1)) % n
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            b = order[self.focus % n]
            if not self._view_off(b):
                self._press_view(b)
        else:
            return False
        return True

    def _draw_view_ring(self, menu):
        """< PREV / NEXT > on a ring just inside the band, over its middle."""
        ring = getattr(self, '_vring', None)
        if ring is None:
            ring = self._vring = ArcSubmenu(W, H)
        if not ring.levels:
            ring.open(['< PREV', 'NEXT >'], 90)
        lvl = ring.levels[0]
        b = menu.button_boundaries
        unit = abs(b[0][1] - b[0][0]) if len(b) > 1 else 40.0
        w = max(28.0, min(46.0, unit * 0.9))
        lvl.center = (b[0][0] + b[-1][1]) / 2          # over the middle of the band
        lvl.widths = [w, w]
        lvl.disabled = [self._view_off('< PREV'), self._view_off('NEXT >')]
        order = self._view_order()
        cur = order[self.focus % len(order)]
        lvl.selected = {'< PREV': 0, 'NEXT >': 1}.get(cur, -1)
        ring.draw(self.screen)

    def _press_view(self, b):
        vs = self._viewables()
        e = self._view_entry()
        if b == '< PREV' and vs:
            self.view_idx = max(0, self.view_idx - 1)
        elif b == 'NEXT >' and vs:
            self.view_idx = min(len(vs) - 1, self.view_idx + 1)
        elif b == '< INBOX':
            self._vring = None
            self.go('chain' if self._chain_kind() == 'photos' else 'chat') if self.chain_key else self.go('inbox')
        elif b == 'REPLY':
            self._vring = None
            self._open_compose(back='view', to=[self._chain_peer()['id']])
        elif b == 'PLAY AGAIN' and e:
            self._vring = None
            self._start_decode(e, again=True)

    def _draw_view(self):
        vs = self._viewables()
        if not vs:
            self._empty('NOTHING TO VIEW')
            return
        e = vs[self.view_idx % len(vs)]
        path = e.get('item')
        head = f"{'FROM ' + e['peer_call'] if e['dir'] == 'in' else 'TO ' + e['peer_call']}  {hhmm(e['at'])}  {self.view_idx % len(vs) + 1}/{len(vs)}"
        s = self.f_small.render(head, True, C.COLOR_DIM)
        self.screen.blit(s, s.get_rect(center=(CX, 30)))
        kind = A.kind_of(path)
        if kind == 'pic':
            arr = self._load_cached(path)
            if arr is not None:
                self._blit_photo(arr, (CX, 172), (336, 252))
        elif kind == 'flick':
            frames = self._load_cached(path)
            if frames:
                self._blit_photo(frames[int(time.time() * 10) % len(frames)], (CX, 172), (320, 240), smooth=False)
        text = e.get('text') or media.item_text(path)
        if text:
            self._text_block(text, 300 if kind else 90, 2 if kind else 9)

    def _load_cached(self, path):
        if self._view_cache[0] == path:
            return self._view_cache[1]
        try:
            if A.kind_of(path) == 'flick':
                val = media.load_clip(path)[0]
            else:
                val = media.load_photo(path)
        except Exception as ex:
            print(f'[COMRAD] view load failed: {ex}', flush=True)
            val = None
        self._view_cache = (path, val)
        return val

    # ─── COMPOSE ───────────────────────────────────────────────────────────

    def _blank_compose(self):
        return {'to': [], 'to_open': False, 'photo': None, 'photo_path': '', 'video': None,
                'video_path': '', 'text': ''}

    def _open_compose(self, back='home', to=None, under=False):
        """under: REPLY / a chat's PHOTO / VIDEO (Jase 2026-12-18): the chain
        stays on screen and only the band turns into the drafting band; the
        photo / video screen comes once one is picked. CANCEL goes to INBOX."""
        if not self.svc.logged_in:
            self._open_login('login', back=self.view)
            return
        self.compose_back = back
        self.cp_under = back if under else None
        if to:
            self.cp['to'] = list(dict.fromkeys(to))
        self.cp['to_open'] = False
        self.go('compose', focus=0 if not self.cp['to'] else 1)

    def _to_targets(self):
        me = self.me
        rows = [{'id': me['id'], 'callsign': me['callsign'], 'me': True}]
        rows += [{'id': c['id'], 'callsign': c['callsign']} for c in
                 sorted(self.svc.friends(), key=lambda c: c['callsign'])]
        # groups I may send in (a BROADCAST group I don't run is left out)
        rows += [{'id': 'g:' + g['id'], 'callsign': g['name'], 'group': True}
                 for g in sorted(self.svc.groups, key=lambda g: g.get('name', '')) if self.svc.can_send(g)]
        return rows

    def _to_label(self):
        to = self.cp['to']
        if not to:
            return 'TO'
        if len(to) == 1:
            t = next((r for r in self._to_targets() if r['id'] == to[0]), None)
            return 'TO ' + (t['callsign'] if t else '?')
        return f'TO {len(to)}'

    def _rows_compose(self):
        if not self.cp['to_open']:
            return []
        return [{'label': ('ME · ' if r.get('me') else '') + r['callsign'], 'tick': r['id'] in self.cp['to'],
                 'value': 'GROUP' if r.get('group') else '', 'id': r['id']} for r in self._to_targets()]

    def _press_row_compose(self, i, row):
        to = self.cp['to']
        if row['id'] in to:
            to.remove(row['id'])
        else:
            to.append(row['id'])

    def _compose_ready(self):
        cp = self.cp
        return bool(cp['to']) and (cp['photo'] is not None or cp['video'] is not None or bool(cp['text'].strip()))

    def _press_compose(self, b):
        self._compose_button(b)

    def _compose_button(self, b):
        cp = self.cp
        bt = self._buttons()
        ang = self._menu(bt).button_angles
        if b.startswith('TO'):
            cp['to_open'] = not cp['to_open']
            self.focus = 0 if cp['to_open'] else len(self._rows())
            return
        cp['to_open'] = False
        n = len(self._rows())
        if b == 'PHOTO':
            self.sub.open(['CAMERA', 'CHOOSE', 'CANCEL'], ang[bt.index('PHOTO')],
                          disabled=[False, False, cp['photo'] is None])
            self.focus = n + bt.index('PHOTO')
        elif b == 'VIDEO':
            self.sub.open(['RECORD 5 SEC', 'CHOOSE', 'CANCEL'], ang[bt.index('VIDEO')],
                          disabled=[False, False, cp['video'] is None])
            self.focus = n + bt.index('VIDEO')
        elif b == 'TEXT':
            def done(text):
                cp['text'] = text.strip('\n')
                self.focus = len(self._rows()) + self._buttons().index('TRANSMIT' if self._compose_ready() else 'TEXT')
            self.focus = n + bt.index('TEXT')
            self.entry.open('TEXT', cp['text'], done, max_len=media.MAX_TEXT)
        elif b == 'MORE':
            self.sub.open(['MODE', 'SAVE DRAFT', 'DRAFTS'], ang[bt.index('MORE')],
                          disabled=[False, not (cp['photo'] is not None or cp['video'] is not None or cp['text']),
                                    not store.drafts()])
        elif b == 'TRANSMIT':
            if self._compose_ready():
                self._transmit_compose()
        elif b == 'CANCEL':
            self.cp = self._blank_compose()
            under = getattr(self, 'cp_under', None)
            if under:
                # drafting from a chain: CANCEL gives the chain its own band
                # back, same chain (Jase 2026-12-18)
                self.cp_under = None
                self.go(under)
                return
            self.go(self.compose_back if self.compose_back != 'compose' else 'home')

    def _transmit_compose(self):
        cp = dict(self.cp)
        targets = {r['id']: r['callsign'] for r in self._to_targets()}
        recips = [(uid, targets.get(uid, '?')) for uid in cp['to']]
        recips = self._drop_empty_groups(recips)
        if not recips:
            return
        s = self.settings
        photo_mode = s.get('photo_mode') or 'Robot 36'
        text_mode = s.get('text_mode') or 'CONTESTIA'
        album = s.get('album') or 'COMRAD'
        talbum = s.get('text_album') or 'COMRAD'
        text = cp['text'].strip()

        def work():
            jobs = []
            if cp['photo'] is not None:
                x = media.photo_audio(cp['photo'], photo_mode, text, text_mode)
                path = media.save_sent_photo(album, cp['photo'], text)
                jobs.append(('picture', photo_mode, x, text, path))
            elif cp['video'] is not None:
                frames, sound = cp['video']
                x, spec = media.video_audio(frames, s.get('video_color') or 'B/W', sound)
                path = media.save_clip(album, [np.asarray(f) for f in frames], spec.mode, 'SENT', sound)
                jobs.append(('video', 'FAST SCAN', x, '', path))
                if text:
                    # the video's own text: its own transmission, mode + ' CAP'
                    # so it sits with the video in MEDIA (Jase 2026-12-17)
                    tp = media.save_text(talbum, text, text_mode, 'out', ' '.join(c for _, c in recips))
                    jobs.append(('text', (text_mode + CH.CAP)[:24], media.text_audio(text, text_mode), text, tp))
            elif text:
                tp = media.save_text(talbum, text, text_mode, 'out', ' '.join(c for _, c in recips))
                jobs.append(('text', text_mode, media.text_audio(text, text_mode), text, tp))
            for kind, mode, x, t, path in jobs:
                keys = self.svc.transmit(media.wav_bytes(x), recips, kind, mode, media.seconds(x), text=t)
                for k in keys.values():
                    self.svc.chains.update(k, item=path)
            return self.svc.flush()

        def done(res):
            sent, refused, nosig = res
            calls = ', '.join(c for _, c in recips)
            if nosig:
                self.note('NO SIGNAL: IT GOES OUT BY ITSELF LATER')
            elif refused:
                self.note('NOT TRANSMITTED: ' + (self.svc.last_error or 'REFUSED'))
            else:
                self.note(f'TRANSMITTED TO {calls}')
            self.cp = self._blank_compose()
            self.cp_under = None
            self.go(self.compose_back if self.compose_back not in ('compose', 'camera', 'album', 'albums') else 'inbox')
        self._bg('ENCODING', work, done)

    def _transmit_text(self, text, recips, chat=False):
        mode = self.settings.get('text_mode') or 'CONTESTIA'
        talbum = self.settings.get('text_album') or 'COMRAD'

        def work():
            x = media.text_audio(text, mode)
            tp = media.save_text(talbum, text, mode, 'out', ' '.join(c for _, c in recips))
            keys = self.svc.transmit(media.wav_bytes(x), recips, 'text', mode, media.seconds(x), text=text)
            for k in keys.values():
                self.svc.chains.update(k, item=tp)
            return self.svc.flush()

        def done(res):
            sent, refused, nosig = res
            if nosig:
                self.note('NO SIGNAL: IT GOES OUT BY ITSELF LATER')
            elif refused:
                self.note('NOT TRANSMITTED: ' + (self.svc.last_error or 'REFUSED'))
            else:
                self.note('TRANSMITTED')
            if chat:
                self.chat_draft = ''
                self.focus = len(self._rows()) + 1
        self._bg('ENCODING', work, done)

    def _draw_compose(self):
        cp = self.cp
        if cp['to_open']:
            self._title('TO')
            self._draw_rows(self._rows_compose())
            return
        under = getattr(self, 'cp_under', None)
        if under in ('chain', 'chat') and cp['photo'] is None and cp['video'] is None:
            # the chain stays on screen while drafting
            self._under_draw = True
            try:
                (self._draw_chain if under == 'chain' else self._draw_chat)()
            finally:
                self._under_draw = False
            return
        if cp['to']:
            s = self.f_small.render(self._to_label(), True, C.COLOR_DIM)
            self.screen.blit(s, s.get_rect(center=(CX, 30)))
        if cp['photo'] is not None:
            self._blit_photo(cp['photo'], (CX, 168), (320, 240))
        elif cp['video'] is not None:
            frames = cp['video'][0]
            self._blit_photo(frames[int(time.time() * 10) % len(frames)], (CX, 168), (320, 240), smooth=False)
        if cp['text']:
            has_media = cp['photo'] is not None or cp['video'] is not None
            self._text_block(cp['text'], 300 if has_media else 100, 2 if has_media else 8)
        if cp['photo'] is None and cp['video'] is None and not cp['text']:
            self._title('NEW TRANSMISSION')
        if self.busy:
            self.mt_small.draw(self.screen, self.busy + '...', CX, 60, C.COLOR_HIGHLIGHT, center=True)

    # ─── PHOTO / VIDEO: CHOOSE from albums, CAMERA, RECORD ─────────────────

    def _rows_albums(self):
        out = []
        for a in A.list_albums():
            items = [p for p in media.album_media(a) if A.kind_of(p) == self.choose_kind]
            if items:
                out.append({'label': a, 'value': str(len(items)), 'album': a})
        return out

    def _press_row_albums(self, i, row):
        self.album = row['album']
        self.go('album', focus=0)

    def _press_albums(self, b):
        self.go('compose')

    def _draw_albums(self):
        self._title('PHOTO ALBUMS' if self.choose_kind == 'pic' else 'VIDEO ALBUMS')
        rows = self._rows_albums()
        if not rows:
            self._empty('NOTHING IN THE ALBUMS')
        self._draw_rows(rows)

    def _album_items(self):
        return [p for p in media.album_media(self.album) if A.kind_of(p) == self.choose_kind]

    def _rows_album(self):
        return [{'label': os.path.basename(p), 'path': p} for p in self._album_items()]

    def _press_row_album(self, i, row):
        p = row['path']
        try:
            if self.choose_kind == 'pic':
                self.cp['photo'] = media.load_photo(p)
                self.cp['photo_path'] = p
                self.cp['video'] = None
                t = media.item_text(p)
                if t and not self.cp['text']:
                    self.cp['text'] = t
            else:
                self.cp['video'] = media.load_clip(p)
                self.cp['video_path'] = p
                self.cp['photo'] = None
        except Exception as ex:
            self.note('COULD NOT OPEN IT')
            print(f'[COMRAD] open {p}: {ex!r}', flush=True)
            return
        self.go('compose')
        self.focus = self._buttons().index('TRANSMIT') if self._compose_ready() else 0

    def _press_album(self, b):
        if b == '< ALBUMS':
            self.go('albums', focus=0)
        else:
            self.go('compose')

    def _draw_album(self):
        items = self._album_items()
        if not items:
            self._empty('EMPTY')
            return
        i = min(self.focus, len(items) - 1) if self.focus < len(items) else min(self.scroll, len(items) - 1)
        self.scroll = i
        p = items[i]
        thumb = self._thumb(p)
        if thumb is not None:
            r = thumb.get_rect(center=(CX, 170))
            self.screen.blit(thumb, r)
            pygame.draw.rect(self.screen, C.COLOR_HIGHLIGHT if self.focus < len(items) else C.COLOR_DIM, r.inflate(4, 4), 1)
        tag = 'RECEIVED' if A.is_received(p) else 'SENT' if A.is_sent(p) else ''
        s = self.f_small.render(f'{self.album}  {i + 1}/{len(items)}  {tag}', True, C.COLOR_DIM)
        self.screen.blit(s, s.get_rect(center=(CX, 36)))

    def _blit_thumb(self, th, x, y, path):
        """Thin dim frame; a video gets a small play mark in the bright colour."""
        self.screen.blit(th, (x, y))
        pygame.draw.rect(self.screen, C.COLOR_DIM, (x - 1, y - 1, th.get_width() + 2, th.get_height() + 2), 1,
                         border_radius=3)
        if A.kind_of(path) == 'flick':
            bx, by = x + th.get_width() - 9, y + th.get_height() - 9
            pygame.draw.polygon(self.screen, C.COLOR_BRIGHT, [(bx, by), (bx, by + 7), (bx + 6, by + 3)])

    def _small_thumb(self, path, h):
        try:
            from atlas_mini.common.theme import current as _cur
            theme = _cur()
        except Exception:
            theme = ''
        key = ('small', path, h, theme)
        t = self._thumbs.get(key)
        if t is None:
            try:
                if A.kind_of(path) == 'flick':
                    arr = media.load_clip(path)[0][0]
                else:
                    arr = media.load_photo(path)
                if theme == 'bw':           # B/W theme: the picture in grey
                    a = np.asarray(arr)[..., :3].astype(np.float32)
                    g = (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]).astype(np.uint8)
                    arr = np.stack((g, g, g), -1)
                t = self._fit_surface(arr, (int(h * 4 / 3), h), smooth=True)
            except Exception:
                t = False
            if len(self._thumbs) > 40:
                self._thumbs.pop(next(iter(self._thumbs)))
            self._thumbs[key] = t
        return t or None

    def _thumb(self, path):
        t = self._thumbs.get(path)
        if t is None:
            try:
                if A.kind_of(path) == 'flick':
                    arr = media.load_clip(path)[0][0]
                else:
                    arr = media.load_photo(path)
                t = self._fit_surface(arr, (300, 226), smooth=True)
            except Exception:
                t = False
            if len(self._thumbs) > 12:
                self._thumbs.pop(next(iter(self._thumbs)))
            self._thumbs[path] = t
        return t or None

    def _open_camera(self, kind):
        self.choose_kind = kind
        try:
            from camera import CameraManager
            cam = CameraManager()
            if not cam.available or not cam.start_preview():
                raise RuntimeError('no camera')
        except Exception as ex:
            print(f'[COMRAD] camera: {ex!r}', flush=True)
            self.note('NO CAMERA')
            return
        self.cam = cam
        self.cam_rec = None
        self.go('camera', focus=0)

    def _close_camera(self):
        if self.cam is not None:
            try:
                self.cam.stop_preview()
                self.cam.cleanup()
            except Exception:
                pass
        self.cam = None
        self.cam_rec = None

    def _camera_update(self):
        if self.cam is None:
            return
        try:
            self.cam.update_preview()
        except Exception:
            return
        rec = self.cam_rec
        if rec is not None:
            import fastscan as fsx
            now = time.time()
            if now >= rec['next'] and self.cam.preview_frame is not None:
                rec['frames'].append(fsx.shrink(self.cam.preview_frame, fsx.MODE_CLR))
                rec['next'] += 1.0 / fsx.CLIP_FPS
            if len(rec['frames']) >= fsx.N_FRAMES or now - rec['t0'] > 5.5:
                self._camera_stop_rec()

    def _camera_stop_rec(self):
        import fastscan as fsx
        rec = self.cam_rec
        self.cam_rec = None
        if rec and rec['frames']:
            self.cp['video'] = (fsx.fit_frames(rec['frames'], fsx.MODE_CLR), None)
            self.cp['photo'] = None
        self._close_camera()
        self.go('compose')

    def _press_camera(self, b):
        if b == 'CANCEL':
            self._close_camera()
            self.go('compose')
        elif b == 'SNAP':
            f = None
            try:
                if self.cam.capture_still():
                    f = self.cam.still_frame
            except Exception:
                f = None
            if f is None:
                f = self.cam.preview_frame
            if f is not None:
                self.cp['photo'] = np.array(f)
                self.cp['video'] = None
            self._close_camera()
            self.go('compose')
        elif b == 'RECORD':
            self.cam_rec = {'frames': [], 't0': time.time(), 'next': time.time()}
            self.focus = 0
        elif b == 'STOP':
            self._camera_stop_rec()

    def _draw_camera(self):
        f = self.cam.preview_frame if self.cam is not None else None
        if f is not None:
            self._blit_photo(f, (CX, 172), (336, 252))
        if self.cam_rec is not None:
            s = self.f_small.render(f"RECORDING {time.time() - self.cam_rec['t0']:.1f} S", True, C.COLOR_HIGHLIGHT)
            self.screen.blit(s, s.get_rect(center=(CX, 36)))

    # ─── DRAFTS ────────────────────────────────────────────────────────────

    def _save_draft(self):
        cp = self.cp
        d = {'to': list(cp['to']), 'text': cp['text'], 'photo_path': cp.get('photo_path', ''),
             'video_path': cp.get('video_path', '')}
        if cp['photo'] is not None and not cp.get('photo_path'):
            name = time.strftime('%Y%m%d_%H%M%S') + '.png'
            p = os.path.join(store.DRAFTS, name)
            store.write_bytes(p, media._png_bytes(cp['photo']))
            d['photo_path'] = p
        if cp['photo'] is None:
            d['photo_path'] = ''
        if cp['video'] is None:
            d['video_path'] = ''
        store.save_draft(d)
        self.note('DRAFT SAVED')

    def _rows_drafts(self):
        out = []
        for name, d in store.drafts():
            what = 'PHOTO' if d.get('photo_path') else 'VIDEO' if d.get('video_path') else 'TEXT'
            out.append({'label': f"{name[6:8]}/{name[4:6]} {name[9:11]}:{name[11:13]}  {what}",
                        'sub': (d.get('text') or '')[:40], 'name': name, 'd': d})
        return out

    def _press_row_drafts(self, i, row):
        d = row['d']
        cp = self._blank_compose()
        cp['to'] = [u for u in d.get('to', []) if u == self.me['id'] or self.svc.comrade(u)]
        cp['text'] = d.get('text', '')
        try:
            if d.get('photo_path'):
                cp['photo'] = media.load_photo(d['photo_path'])
                cp['photo_path'] = d['photo_path'] if not d['photo_path'].startswith(store.DRAFTS) else ''
            elif d.get('video_path'):
                cp['video'] = media.load_clip(d['video_path'])
                cp['video_path'] = d['video_path']
        except Exception:
            self.note('PHOTO OR VIDEO IS GONE')
        self.cp = cp
        store.delete_draft(row['name'])
        self.go('compose')

    def _press_drafts(self, b):
        self.go('compose')

    def _draw_drafts(self):
        self._title('DRAFTS')
        rows = self._rows_drafts()
        if not rows:
            self._empty('NO DRAFTS')
        self._draw_rows(rows, row_h=44)

    # ─── SETTINGS ──────────────────────────────────────────────────────────

    SET_OPTS = {
        'auto_decode': ['off', 'on'],
        'sort': ['LATEST', 'A-Z'],
        'split_texts': ['on', 'off'],
        'thumbs': ['on', 'off'],
        'auto_clean': [0, 7, 30, 90],
        'photo_mode': media.PHOTO_MODES,
        'text_mode': media.TEXT_MODES,
        'video_color': ['B/W', 'CLR'],
    }

    def _rows_settings(self):
        s = self.settings
        li = self.svc.logged_in
        if li:
            rows = [{'label': 'ACCOUNT', 'value': self.me['callsign'], 'act': 'account'},
                    {'label': 'SIGN OUT', 'value': '', 'act': 'logout'}]
        else:
            rows = [{'label': 'ACCOUNT', 'value': 'SIGNED OUT', 'dim': True, 'act': None}]
            rows.append({'label': 'LOGIN / SIGN UP', 'value': '', 'act': 'login'})

        def val(k):
            v = s.get(k)
            if k == 'auto_clean':
                return 'NEVER' if not v else f'{v} DAYS'
            return str(v).upper()
        for k, lab in (('auto_decode', 'AUTO DECODE'), ('sort', 'SORT'), ('split_texts', 'SPLIT TEXTS'),
                       ('thumbs', 'THUMBNAILS'), ('auto_clean', 'AUTO CLEAN')):
            rows.append({'label': lab, 'value': val(k), 'set': k, 'lit': self.mode_edit == k})
        if li:
            rows.append({'label': 'READ MARKS', 'value': 'ON' if self.svc.prefs.get('readMarks', True) else 'OFF',
                         'act': 'marks'})
            rows.append({'label': 'ALERTS', 'value': '', 'act': 'alerts'})
        for k, lab in (('photo_mode', 'PHOTO MODE'), ('text_mode', 'TEXT MODE'), ('video_color', 'VIDEO')):
            rows.append({'label': lab, 'value': val(k), 'set': k, 'lit': self.mode_edit == k})
        rows.append({'label': 'ALBUM', 'value': str(s.get('album') or 'COMRAD'), 'dim': True, 'act': None})
        return rows

    def _press_row_settings(self, i, row):
        k = row.get('set')
        if k:
            opts = self.SET_OPTS[k]
            if len(opts) <= 4:
                cur = self.settings.get(k)
                nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
                store.set_setting(k, nxt)
                self.settings = store.settings()
            else:
                # long lists: press = change with the knob, press again = done
                self.mode_edit = None if self.mode_edit == k else k
            return
        act = row.get('act')
        if act == 'password':
            self._open_login('change', back='settings')
        elif act == 'login':
            self._open_login('login', back='settings')
        elif act == 'logout':
            if time.time() - self.view_t < 1.2:
                return          # a press meant for the screen before (Jase 2026-12-17)
            self._ask('SIGN OUT?', self._logout,
                      line='YOU CAN LOGIN AGAIN ANY TIME WITH YOUR CALLSIGN AND PASSWORD.')
        elif act == 'account':
            self._open_account()
        elif act == 'marks':
            on = not self.svc.prefs.get('readMarks', True)
            self._bg('SAVING', lambda: self.svc.set_read_marks(on))
        elif act == 'alerts':
            self.go('alerts', focus=0)

    def _logout(self):
        self._stop_inline()
        self._close_decode()
        self.svc.logout()
        self.cp = self._blank_compose()
        self.note('SIGNED OUT')
        self.go('settings', focus=0)

    # ─── SETTINGS › ACCOUNT (Jase 2026-12-17) ──────────────────────────────

    def _open_account(self):
        self.rec_email = None          # loading
        self.go('account', focus=0)

        def got(e):
            self.rec_email = e or ''
        self._bg('LOADING', self.svc.recovery_email, got, lambda m: setattr(self, 'rec_email', None))

    def _rows_account(self):
        rec = self.rec_email
        return [{'label': 'CHANGE CALLSIGN', 'value': self.me['callsign'] if self.me else '', 'act': 'callsign'},
                {'label': 'CHANGE PASSWORD', 'value': '', 'act': 'password'},
                {'label': 'PASSWORD RECOVERY', 'value': '...' if rec is None else ('ON' if rec else 'OFF'),
                 'act': 'recovery'}]

    def _press_row_account(self, i, row):
        act = row['act']
        if act == 'callsign':
            self._open_login('callsign', back='account')
        elif act == 'password':
            self._open_login('change', back='account')
        elif act == 'recovery' and self.rec_email is not None:
            self.go('recovery')

    def _press_account(self, b):
        self.go('settings' if b == 'SETTINGS' else 'home', focus=0 if b == 'SETTINGS' else None)

    def _draw_account(self):
        self._title('ACCOUNT')
        self._draw_rows(self._rows_account(), top=110, row_h=44)

    def _press_recovery(self, b):
        if b == 'CANCEL':
            self.go('account', focus=2)
        elif b == 'REMOVE':
            def off(e):
                self.rec_email = e or ''
                self.note('PASSWORD RECOVERY OFF')
            self._ask('REMOVE RECOVERY EMAIL?', lambda: self._bg('SAVING', lambda: self.svc.set_recovery(''), off))
        else:
            def typed(text):
                text = text.strip()
                if '@' not in text or '.' not in text.split('@')[-1]:
                    self.note('THAT EMAIL DOES NOT LOOK RIGHT')
                    return

                def saved(e):
                    self.rec_email = e or text
                    self.note('PASSWORD RECOVERY ON')
                self._bg('SAVING', lambda: self.svc.set_recovery(text), saved)
            self.entry.open('RECOVERY EMAIL', self.rec_email or '', typed, max_len=80, predictive=False)

    def _draw_recovery(self):
        self._title('PASSWORD RECOVERY')
        self.mt_row.draw(self.screen, self.rec_email or 'OFF', CX, 140,
                         C.COLOR_HIGHLIGHT if self.rec_email else C.COLOR_DIM, center=True)
        self._text_block("OPTIONAL. WITHOUT IT, A LOST PASSWORD CAN'T BE RESET.", 190, 3)
        self.mt_small.draw(self.screen, 'NEVER SHOWN TO ANYONE ELSE', CX, 260, C.COLOR_FAINT, center=True)

    # ─── IMPORTANT UPDATES (notices from the server, Jase 2026-12-17) ──────

    def _maybe_updates(self):
        n = self.svc.notice()
        if not n or self.nt_shown == n.get('id') or self.view in ('updates', 'decode') or self.entry.active:
            return
        self.nt_shown = n.get('id')
        pages = n.get('pages') or []
        self.nt = {'n': n, 'page': 0, 'back': self.view, 'focus': self.focus}
        self.go('updates')
        # start on NEXT (or PREV when there is one page): never on DISMISS /
        # SHOW ME LATER, so a stray press does nothing final
        self.focus = 3 if len(pages) > 1 else 0     # focus: 0 PREV, 1 DISMISS, 2 SHOW ME LATER, 3 NEXT

    UPD_ORDER = ['< PREV', 'DISMISS', 'SHOW ME LATER', 'NEXT >']

    def _key_updates(self, key):
        """Knob: PREV, DISMISS, SHOW ME LATER (ring above DISMISS), NEXT."""
        n = len(self.UPD_ORDER)
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.focus = (self.focus + (-1 if key == pygame.K_LEFT else 1)) % n
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            b = self.UPD_ORDER[self.focus % n]
            pages = self.nt['n'].get('pages') or []
            if b == '< PREV' and self.nt['page'] <= 0 or b == 'NEXT >' and self.nt['page'] >= len(pages) - 1:
                return
            self._press_updates(b)
        elif key == pygame.K_ESCAPE:
            self._close_updates()

    def _draw_later_ring(self, menu):
        """SHOW ME LATER: a curved ring just inside the band, above DISMISS,
        as wide as DISMISS (Jase 2026-12-17)."""
        ring = getattr(self, '_later', None)
        if ring is None:
            ring = self._later = ArcSubmenu(W, H)
        a0, a1 = menu.button_boundaries[1]
        if not ring.levels:
            ring.open(['SHOW ME LATER'], (a0 + a1) / 2)
        lvl = ring.levels[0]
        lvl.widths = [abs(a1 - a0)]
        lvl.selected = 0 if self.focus == 2 else -1
        ring.draw(self.screen)

    def _press_updates(self, b):
        nt = self.nt
        pages = nt['n'].get('pages') or []
        if b == '< PREV':
            nt['page'] = max(0, nt['page'] - 1)
        elif b == 'NEXT >':
            nt['page'] = min(len(pages) - 1, nt['page'] + 1)
        else:
            if b == 'DISMISS':
                self.svc.dismiss_notice(nt['n'].get('id'))
            self._close_updates()

    def _close_updates(self):
        nt, self.nt = self.nt, None
        self._later = None
        self.go(nt['back'] if nt and nt['back'] != 'updates' else 'home')
        if nt:
            self.focus = nt['focus']

    def _draw_updates(self):
        """A framed box in the circle: title, the page (centred), the sign-off
        (right); page number inside the box. Nothing added to the band."""
        nt = self.nt
        n = nt['n']
        pages = n.get('pages') or ['']
        page = str(pages[min(nt['page'], len(pages) - 1)])
        for k, v in (('\u203a', '>'), ('\u2039', '<'), ('\u2019', "'"), ('\u2018', "'"),
                     ('\u201c', '"'), ('\u201d', '"'), ('\u2014', '-'), ('\u2013', '-'), ('\u2026', '...')):
            page = page.replace(k, v)          # the menu font has none of these
        box = pygame.Rect(CX - 150, 60, 300, 232)
        pygame.draw.rect(self.screen, (0, 0, 0), box, border_radius=10)
        pygame.draw.rect(self.screen, C.COLOR_DIM, box, 2, border_radius=10)
        now = time.time()
        self.mt_row.draw(self.screen, str(n.get('title', '')).upper(), CX, box.y + 22, C.COLOR_BRIGHT,
                         center=True, t0=self.seen.t0(('nt', n.get('id')), now), now=now)
        mt = self.mt_small
        lines = []
        for para in page.split('\n'):
            lines.extend(mt.wrap(para.upper(), box.width - 34) or [''])
        lines = lines[:9]
        y = box.y + 46
        for i, ln in enumerate(lines):
            mt.draw(self.screen, ln, CX, y + mt.linesize() // 2, C.COLOR_TEXT, center=True, line_index=i,
                    t0=self.seen.t0(('ntl', n.get('id'), nt['page'], i), now), now=now)
            y += mt.linesize()
        frm = str(n.get('from', ''))
        if frm:
            w = mt.width(frm)
            mt.draw(self.screen, frm, box.right - 16 - w, box.bottom - 24, C.COLOR_BRIGHT)
        if len(pages) > 1:
            s2 = self.f_small.render(f"{nt['page'] + 1} OF {len(pages)}", True, C.COLOR_DIM)
            self.screen.blit(s2, (box.x + 16, box.bottom - 22))

    def _settings_knob(self, step):
        k = self.mode_edit
        opts = self.SET_OPTS[k]
        cur = self.settings.get(k)
        i = opts.index(cur) if cur in opts else 0
        store.set_setting(k, opts[(i + step) % len(opts)])
        self.settings = store.settings()

    def _press_settings(self, b):
        if b == 'INBOX':
            self.go('inbox' if self.svc.logged_in else 'home')
        elif b == 'COMRADES':
            self.go('comrades' if self.svc.logged_in else 'home')
        else:
            self.go('home')

    def _draw_settings(self):
        self._title('SETTINGS')
        self._draw_rows(self._rows_settings())

    # ─── GROUP CHATS (Jase 2026-12-18, handoff 4d) ─────────────────────────

    def _menu_or_group(self):
        peer = CH.chain_of(self.chain_key)[0] if self.chain_key else ''
        return 'GROUP' if CH.is_group(peer) else 'MENU'

    def _may_send_here(self):
        peer = CH.chain_of(self.chain_key)[0] if self.chain_key else ''
        if not CH.is_group(peer):
            return True
        return self.svc.can_send(self.svc.group_by_id(peer))

    def _i_run(self, g=None):
        g = g or self.svc.group_by_id(self.gid) or {}
        return bool(self.me) and g.get('creator') == self.me['id']

    def _combined(self, g):
        """TEXT + MEDIA COMBINED: a BROADCAST group follows its creator's choice,
        a TWO-WAY group this Atlas's own choice."""
        if str(g.get('mode', '')).upper() == 'BROADCAST':
            return bool(g.get('combine'))
        return g.get('id') in (self.settings.get('combine_groups') or [])

    def _drop_empty_groups(self, recips):
        out = []
        for uid, call in recips:
            if CH.is_group(uid):
                g = self.svc.group_by_id(uid) or {}
                if int(g.get('members') or 0) <= 1:
                    self.note('NOBODY ELSE IN THIS GROUP YET')
                    continue
            out.append((uid, call))
        return out

    def _group_buttons(self, v):
        if v == 'groups':
            return ['NEW', 'JOIN', '< COMRADES', 'MENU']
        if v == 'gnew':
            return ['CREATE', 'CANCEL']
        if v == 'group':
            g = self.svc.group_by_id(self.gid) or {}
            split = str(self.settings.get('split_texts', 'on')) == 'on'
            if not split:
                bt = ['CHAT']
            elif self._combined(g):
                bt = ['MEDIA']
            else:
                bt = ['TEXTS', 'MEDIA']
            if self.svc.can_send(g):
                bt += ['PHOTO', 'VIDEO']
            bt += ['REMOVE' if g.get('ended') else 'LEAVE', '< GROUPS']
            return bt
        if v == 'gmembers':
            return ['INVITE', '< GROUP']
        if v == 'gpick':
            return [f'INVITE {len(self.gticks)}', 'CANCEL'] if self.gpick_for == 'members' else ['DONE']
        if v == 'ghand':
            return ['< GROUP']
        return None

    # GROUPS list
    def _rows_groups(self):
        rows = []
        inv = len(self.svc.invites())
        if inv:     # invites are answered in REQUESTS now (2026-12-18)
            rows.append({'label': f"{inv} INVITE{'S' if inv > 1 else ''}: SEE REQUESTS", 'value': '',
                         'lit': True, 'g': None})
        order = {'request': 1, 'member': 2}
        for g in sorted((g for g in self.svc.groups if g.get('state') != 'invite'),
                        key=lambda g: (order.get(g.get('state'), 3), g.get('name', ''))):
            st = g.get('state')
            if st == 'request':
                val, lit = 'WAITING', False
            elif g.get('ended'):
                val, lit = 'ENDED', False
            else:
                val = f"{g.get('members', 0)} IN"
                req = int(g.get('requests') or 0) if self._i_run(g) else 0
                if req:
                    val += f' / {req} WAITING'
                lit = bool(req)
            rows.append({'label': g.get('name', ''), 'icon': 'group', 'value': val, 'lit': lit,
                         'dim': st == 'request' or g.get('ended'), 'g': g})
        return rows

    def _press_row_groups(self, i, row):
        g = row['g']
        if g is None:
            self._open_requests()
            return
        st = g.get('state')
        if st == 'request':
            self._ask(f"TAKE BACK YOUR REQUEST TO {g['name']}?",
                      lambda: self._bg('SENDING', lambda: self.svc.group_answer(g['id'], False),
                                       lambda _: self.note('REQUEST TAKEN BACK')))
        else:
            self._open_group(g['id'])

    def _press_groups(self, b):
        if b == 'NEW':
            self.gn = {'name': '', 'access': 'PRIVATE', 'mode': 'TWO-WAY', 'invite': set(), 'free': None}
            self.go('gnew', focus=0)
        elif b == 'JOIN':
            self.entry.open('GROUP NAME', '', self._join_group, max_len=10, upper=True, predictive=False)
        elif b == '< COMRADES':
            self.go('comrades')
        else:
            self.go('home')

    def _join_group(self, name):
        n = clean_callsign(name)
        if not n:
            self.note('GROUP NAME: 3-10 LETTERS, NUMBERS, _ / -')
            return
        words = {'joined': f"YOU'RE IN {n}: MESSAGES FROM NOW ON", 'asked': f'ASKED THE CREATOR OF {n}',
                 'already': f'ALREADY ASKED TO JOIN {n}', 'member': f"YOU'RE ALREADY IN {n}",
                 'cant': f"YOU CAN'T JOIN {n}", 'not found': f'NO GROUP CALLED {n}'}

        def done(r):
            res = (r or {}).get('result', '')
            self.note(words.get(res, str(res).upper()))
            if res in ('joined', 'member') and r.get('id'):
                self._open_group(r['id'])
        self._bg('JOINING', lambda: self.svc.group_join(n), done)

    def _draw_groups(self):
        self._title('GROUPS')
        rows = self._rows_groups()
        if not rows:
            self._empty('NO GROUPS YET')
        self._draw_rows(rows)

    # NEW group (one screen on Atlas, Jase 2026-12-18)
    def _rows_gnew(self):
        gn = self.gn
        name = gn.get('name', '')
        if name and gn.get('free') is False:
            name += '  TAKEN'
        return [{'label': 'NAME', 'value': name, 'act': 'name'},
                {'label': 'ACCESS', 'value': gn.get('access', 'PRIVATE'), 'act': 'access'},
                {'label': 'SENDING', 'value': gn.get('mode', 'TWO-WAY'), 'act': 'mode'},
                {'label': 'INVITE COMRADES', 'value': str(len(gn.get('invite') or ())), 'act': 'invite'}]

    def _press_row_gnew(self, i, row):
        gn = self.gn
        act = row['act']
        if act == 'name':
            def done(text):
                n = clean_callsign(text)
                if not n:
                    self.note('GROUP NAME: 3-10 LETTERS, NUMBERS, _ / -')
                    return
                gn['name'], gn['free'] = n, None

                def got(free):
                    gn['free'] = bool(free)
                    if not free:
                        self.note(f'{n} IS TAKEN')
                self._bg('CHECKING', lambda: self.svc.group_free(n), got)
                self.focus = 1
            self.entry.open('GROUP NAME', gn.get('name', ''), done, max_len=10, upper=True, predictive=False)
        elif act == 'access':
            gn['access'] = 'PUBLIC' if gn.get('access') == 'PRIVATE' else 'PRIVATE'
        elif act == 'mode':
            gn['mode'] = 'BROADCAST' if gn.get('mode') == 'TWO-WAY' else 'TWO-WAY'
        elif act == 'invite':
            self.gpick_for = 'new'
            self.gticks = set(gn.get('invite') or ())
            self.go('gpick', focus=0)

    def _press_gnew(self, b):
        gn = self.gn
        if b == 'CANCEL':
            self.go('groups', focus=0)
            return
        if not gn.get('name'):
            self.note('TYPE A GROUP NAME FIRST')
            return
        if gn.get('free') is False:
            self.note(f"{gn['name']} IS TAKEN")
            return

        def made(g):
            self.note(f"GROUP {gn['name']} IS READY")
            if g and g.get('id'):
                self._open_group(g['id'])
            else:
                self.go('groups', focus=0)
        self._bg('CREATING', lambda: self.svc.group_new(gn['name'], gn['access'], gn['mode'],
                                                       sorted(gn.get('invite') or ())), made)

    def _draw_gnew(self):
        self._title('NEW GROUP')
        self._draw_rows(self._rows_gnew(), top=110, row_h=44)

    # comrade picker (NEW > INVITE COMRADES, MEMBERS > INVITE)
    def _rows_gpick(self):
        skip = set()
        if self.gpick_for == 'members' and self.gdet:
            for k in ('list', 'invited', 'banned', 'asking'):
                skip |= {u.get('id') for u in (self.gdet.get(k) or [])}
        return [{'label': c['callsign'], 'tick': c['id'] in self.gticks, 'id': c['id']}
                for c in sorted(self.svc.friends(), key=lambda c: c['callsign']) if c['id'] not in skip]

    def _press_row_gpick(self, i, row):
        self.gticks ^= {row['id']}

    def _press_gpick(self, b):
        if self.gpick_for == 'new':
            self.gn['invite'] = set(self.gticks)
            self.go('gnew', focus=3)
            return
        if b == 'CANCEL' or not self.gticks:
            self.go('gmembers', focus=0)
            return
        ids = sorted(self.gticks)
        gid = self.gid

        def done(_):
            self.note(f'{len(ids)} INVITED')
            self._open_members()
        self._bg('INVITING', lambda: self.svc.group_admin(gid, 'invite', users=ids), done)

    def _draw_gpick(self):
        self._title('INVITE COMRADES')
        rows = self._rows_gpick()
        if not rows:
            self._empty('NO COMRADES TO INVITE')
        self._draw_rows(rows)

    # the group page
    def _open_group(self, gid):
        self.gid = gid
        self.gdet = None
        self.go('group', focus=1)
        self._load_group()

    def _load_group(self):
        gid = self.gid

        def got(d):
            if self.gid == gid:
                self.gdet = d or {}
        self._bg('LOADING', lambda: self.svc.group_detail(gid), got)

    def _rows_group(self):
        g = self.svc.group_by_id(self.gid) or {}
        d = self.gdet or {}
        me_run = self._i_run(g)
        split = str(self.settings.get('split_texts', 'on')) == 'on'
        rows = [{'label': 'RUN BY', 'value': g.get('creator_callsign', ''), 'dim': True, 'act': None},
                {'label': 'MEMBERS', 'value': str(len(d.get('list') or []) or g.get('members', 0)), 'act': 'members'}]
        comb = 'COMBINED' if (self._combined(g) or not split) else 'SPLIT'
        if str(g.get('mode', '')).upper() == 'BROADCAST' and not me_run:
            rows.append({'label': 'TEXT + MEDIA', 'value': comb, 'sub': 'SET BY THE CREATOR', 'dim': True, 'act': None})
        else:
            rows.append({'label': 'TEXT + MEDIA', 'value': comb, 'act': 'combine'})
        if me_run and not g.get('ended'):
            rows.append({'label': 'ACCESS', 'value': g.get('access', ''), 'act': 'access'})
            rows.append({'label': 'SENDING', 'value': g.get('mode', ''), 'act': 'mode'})
            rows.append({'label': 'HAND OVER', 'value': '', 'act': 'hand'})
        return rows

    def _press_row_group(self, i, row):
        g = self.svc.group_by_id(self.gid) or {}
        act = row.get('act')
        gid = self.gid
        if act == 'members':
            self._open_members()
        elif act == 'combine':
            on = not self._combined(g)
            if str(g.get('mode', '')).upper() == 'BROADCAST':
                self._bg('SAVING', lambda: self.svc.group_admin(gid, 'set', combine=on))
            else:
                lst = set(self.settings.get('combine_groups') or [])
                lst = (lst | {gid}) if on else (lst - {gid})
                store.set_setting('combine_groups', sorted(lst))
                self.settings = store.settings()
        elif act == 'access':
            new = 'PUBLIC' if g.get('access') == 'PRIVATE' else 'PRIVATE'
            self._bg('SAVING', lambda: self.svc.group_admin(gid, 'set', access=new))
        elif act == 'mode':
            new = 'BROADCAST' if g.get('mode') == 'TWO-WAY' else 'TWO-WAY'
            self._bg('SAVING', lambda: self.svc.group_admin(gid, 'set', mode=new))
        elif act == 'hand':
            self.leave_after = False
            self.go('ghand', focus=0)

    def _press_group(self, b):
        g = self.svc.group_by_id(self.gid) or {}
        gid = 'g:' + self.gid
        if b in ('TEXTS', 'MEDIA', 'CHAT'):
            kind = {'TEXTS': 'texts', 'MEDIA': 'photos', 'CHAT': 'all'}[b]
            self._open_chain(f'{gid}|{kind}')
        elif b in ('PHOTO', 'VIDEO'):
            self._open_compose(back='group', to=[gid])
            self._compose_button(b)
        elif b == '< GROUPS':
            self.go('groups', focus=0)
        elif b in ('LEAVE', 'REMOVE'):
            bt = self._buttons()
            ang = self._menu(bt).button_angles[bt.index(b)]
            name = g.get('name', '')
            if b == 'REMOVE':
                items = [f'YES, REMOVE {name}']
            elif self._i_run(g):
                items = ['END GROUP', 'HAND OVER & LEAVE']
            else:
                items = [f'YES, LEAVE {name}']
            self.sub.open(items, ang)
            self.ring_ctx = {'lvl': self.sub.levels[0], 'kind': 'leave'}

    def _draw_group(self):
        g = self.svc.group_by_id(self.gid) or {}
        self._title(g.get('name', 'GROUP'))
        self._draw_rows(self._rows_group(), top=90, row_h=40)
        if g.get('ended'):
            self._empty('THIS GROUP HAS ENDED', y=310)

    # MEMBERS
    def _open_members(self):
        self.go('gmembers', focus=0)
        self._load_group()

    def _rows_gmembers(self):
        g = self.svc.group_by_id(self.gid) or {}
        d = self.gdet or {}
        friends = {c['id'] for c in self.svc.friends()}
        rows = []
        mem = sorted(d.get('list') or [], key=lambda u: (u.get('id') != g.get('creator'), u.get('callsign', '')))
        for u in mem:
            # no YOU on my own name (2026-12-18)
            val = 'CREATOR' if u.get('id') == g.get('creator') else (
                'COMRADE' if u.get('id') in friends and u.get('id') != self.me['id'] else '')
            rows.append({'label': u.get('callsign', ''), 'value': val, 'u': u, 'st': 'member'})
        if self._i_run(g):
            # invited, no answer yet: just the callsign, pulsing (2026-12-18)
            for k, st, val in (('asking', 'asking', 'ASKING TO JOIN'), ('invited', 'invited', ''),
                               ('banned', 'banned', 'BANNED')):
                for u in d.get(k) or []:
                    rows.append({'label': u.get('callsign', ''), 'value': val, 'u': u, 'st': st,
                                 'lit': st == 'asking', 'dim': st == 'banned', 'pulse': st == 'invited'})
        return rows

    def _press_row_gmembers(self, i, row):
        if not self._i_run():
            return
        u, st = row['u'], row['st']
        if u.get('id') == self.me['id']:
            return
        items = {'member': ['REMOVE', 'BAN'], 'asking': ['ACCEPT', 'DENY', 'BAN'],
                 'invited': ['TAKE BACK'], 'banned': ['UNBAN']}[st]
        self.sub.open(items, 269.5)
        self.ring_ctx = {'lvl': self.sub.levels[0], 'kind': 'member', 'u': u}

    def _press_gmembers(self, b):
        if b == 'INVITE':
            self.gpick_for = 'members'
            self.gticks = set()
            self.go('gpick', focus=0)
        else:
            self.go('group', focus=1)

    def _draw_gmembers(self):
        self._title('MEMBERS')
        rows = self._rows_gmembers()
        if not rows:
            self._empty('LOADING...' if self.gdet is None else 'NOBODY YET')
        self._draw_rows(rows)

    # HAND OVER
    def _rows_ghand(self):
        d = self.gdet or {}
        return [{'label': u.get('callsign', ''), 'u': u} for u in (d.get('list') or [])
                if u.get('id') != self.me['id']]

    def _press_row_ghand(self, i, row):
        u = row['u']
        self.sub.open([f"YES, {u.get('callsign', '')} RUNS IT"], 269.5)
        self.ring_ctx = {'lvl': self.sub.levels[0], 'kind': 'hand', 'u': u}

    def _press_ghand(self, b):
        self.go('group', focus=0)

    def _draw_ghand(self):
        self._title('HAND OVER TO')
        rows = self._rows_ghand()
        if not rows:
            self._empty('NOBODY ELSE IN THIS GROUP YET')
        self._draw_rows(rows)

    # rings: LEAVE, member actions, HAND OVER
    def _group_ring(self, item):
        ctx = self.ring_ctx
        g = self.svc.group_by_id(self.gid) or {}
        gid = self.gid
        name = g.get('name', '')
        if item == 'END GROUP':
            self.sub.push([f'YES, END {name}'])
            return
        if item == 'HAND OVER & LEAVE':
            self.sub.close()
            self.leave_after = True
            self._open_members_for_hand()
            return
        if item in ('REMOVE', 'BAN'):
            self.sub.push([f"YES, {item} {ctx['u'].get('callsign', '')}"])
            return
        self.sub.close()
        self.ring_ctx = None
        if item.startswith('YES, END '):
            self._bg('ENDING', lambda: self.svc.group_leave(gid, end=True),
                     lambda _: (self.note(f'{name} ENDED'), self.go('groups', focus=0)))
        elif item.startswith('YES, LEAVE ') or item.startswith('YES, REMOVE ') and ctx.get('kind') == 'leave':
            self._bg('LEAVING', lambda: self.svc.group_leave(gid),
                     lambda _: (self.note(f'LEFT {name}'), self.go('groups', focus=0)))
        elif ctx.get('kind') == 'hand':
            uid = ctx['u'].get('id')
            leave = self.leave_after

            def work():
                self.svc.group_admin(gid, 'handover', user=uid)
                if leave:
                    self.svc.group_leave(gid)
            self._bg('HANDING OVER', work,
                     lambda _: (self.note(f"{ctx['u'].get('callsign', '')} RUNS {name} NOW"),
                                self.go('groups' if leave else 'group', focus=0)))
        elif ctx.get('kind') == 'member':
            uid = ctx['u'].get('id')
            action = {'ACCEPT': 'accept', 'DENY': 'deny', 'TAKE BACK': 'remove', 'UNBAN': 'unban'}.get(item)
            if item.startswith('YES, REMOVE'):
                action = 'remove'
            elif item.startswith('YES, BAN'):
                action = 'ban'
            if action:
                self._bg('SAVING', lambda: self.svc.group_admin(gid, action, user=uid),
                         lambda _: self._load_group())

    def _open_members_for_hand(self):
        self.go('ghand', focus=0)
        self._load_group()

    # ─── submenu (rings) ───────────────────────────────────────────────────

    def _sub_enter(self):
        item = self.sub.selected_item()
        if item is None:
            return
        ctx = self.ring_ctx
        if ctx is not None and self.sub.levels and ctx.get('lvl') is self.sub.levels[0]:
            return self._group_ring(item)
        if self.view == 'compose' and self.sub.depth() == 2:
            return self._mode_pick(item)
        if item == 'MODE':
            s = self.settings
            self.sub.push([f"PHOTO {s.get('photo_mode')}", f"TEXT {s.get('text_mode')}",
                           f"VIDEO {s.get('video_color')}"])
            return
        self.sub.close()
        cp = self.cp
        if item == 'CAMERA':
            self._open_camera('pic')
        elif item == 'RECORD 5 SEC':
            self._open_camera('flick')
        elif item == 'CHOOSE':
            bt = self._buttons()
            self.choose_kind = 'pic' if self.focus - len(self._rows()) == bt.index('PHOTO') else 'flick'
            self.go('albums', focus=0)
        elif item == 'CANCEL':
            bt = self._buttons()
            if self.focus - len(self._rows()) == bt.index('PHOTO'):
                cp['photo'] = None
                cp['photo_path'] = ''
                cp['text'] = ''
            else:
                cp['video'] = None
                cp['video_path'] = ''
        elif item == 'SAVE DRAFT':
            self._save_draft()
        elif item == 'DRAFTS':
            self.go('drafts', focus=0)
        elif item == 'THIS ONE':
            e = self._picked()
            if e:
                self._ask('DELETE THIS ONE?', lambda: self._delete_entries([e]))
        elif item in ('ALL PHOTOS', 'ALL TEXTS', 'ALL') or item.startswith('ALL WITH'):
            es = self._chain_entries()
            self._ask(f'DELETE ALL {len(es)}?', lambda: self._delete_entries(es))

    def _mode_pick(self, item):
        """MORE > MODE: press cycles that setting (PHOTO mode, TEXT mode, VIDEO B/W / CLR)."""
        lvl = self.sub.levels[-1]
        i = lvl.selected
        key = ('photo_mode', 'text_mode', 'video_color')[i]
        opts = self.SET_OPTS[key]
        cur = self.settings.get(key)
        store.set_setting(key, opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0])
        self.settings = store.settings()
        s = self.settings
        lvl.items[:] = [f"PHOTO {s.get('photo_mode')}", f"TEXT {s.get('text_mode')}", f"VIDEO {s.get('video_color')}"]

    # ─── input ─────────────────────────────────────────────────────────────

    BACK = {'login': None, 'comrades': 'home', 'comrade': 'comrades', 'requests': 'comrades',
            'alerts': 'comrades', 'inbox': 'home', 'chain': 'inbox', 'chat': 'inbox', 'view': None,
            'settings': 'home', 'albums': 'compose', 'album': 'albums', 'drafts': 'compose',
            'groups': 'comrades', 'gnew': 'groups', 'group': 'groups',
            'gmembers': 'group', 'ghand': 'group'}

    def _back(self):
        v = self.view
        if v == 'home':
            self.running = False
        elif v == 'login':
            if self.lg.get('mode') == 'forgot':
                self.lg['mode'] = 'login'
                self.focus = 0
                return
            self.go(self.lg.get('back') or 'home')
        elif v == 'updates':
            self._close_updates()          # Back = SHOW ME LATER
        elif v == 'account':
            self.go('settings', focus=0)
        elif v == 'recovery':
            self.go('account', focus=2)
        elif v == 'compose':
            if self.cp['to_open']:
                self.cp['to_open'] = False
                self.focus = 0
            else:
                self.cp_under = None
                self.go(self.compose_back if self.compose_back not in ('compose',) else 'home')
        elif v == 'decode':
            d = self.dec
            if d and not d['rx'].done:
                d['rx'].stop()
                self._decode_finished()
                return
            back = d['back'] if d else 'inbox'
            self._close_decode()
            self.go(back)
        elif v == 'view':
            self.go('chain' if self._chain_kind() == 'photos' else 'chat')
        elif v == 'camera':
            self._close_camera()
            self.go('compose')
        elif v == 'chat':
            self._stop_inline()
            self.go('inbox')
        elif v == 'gpick':
            self.go('gnew' if self.gpick_for == 'new' else 'gmembers', focus=0)
        else:
            self.go(self.BACK.get(v) or 'home')

    def _handle_events(self):
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                self.running = False
                self._quit_app = True
                return
            if self.entry.active:
                if ev.type in (pygame.KEYDOWN, pygame.KEYUP):
                    self.entry.handle(ev)
                continue
            if ev.type != pygame.KEYDOWN:
                continue
            ev = remap_arrows(ev, vertical=False)
            key = ev.key
            if self.confirm:
                self._key_confirm(key)
                continue
            if self.sub.active:
                if key == pygame.K_LEFT:
                    self.sub.move(-1)
                elif key == pygame.K_RIGHT:
                    self.sub.move(1)
                elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    self._sub_enter()
                elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                    self.sub.back()
                continue
            if self.mode_edit and self.view == 'settings':
                if key in (pygame.K_LEFT, pygame.K_RIGHT):
                    self._settings_knob(-1 if key == pygame.K_LEFT else 1)
                elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_ESCAPE):
                    self.mode_edit = None
                continue
            if self.busy and key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                continue
            if self.view == 'updates' and self.nt:
                self._key_updates(key)
                continue
            if self.view == 'view' and self._key_view(key):
                continue
            if self.view == 'inbox' and self.inbox_col and self._split():
                self._key_column(key)
                continue
            rows = self._rows()
            bts = self._buttons()
            n = len(rows) + len(bts)
            if key == pygame.K_LEFT:
                self.focus = (self.focus - 1) % max(1, n)
            elif key == pygame.K_RIGHT:
                self.focus = (self.focus + 1) % max(1, n)
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self._press(rows, bts)
            elif key == pygame.K_ESCAPE:
                self._back()

    def _press(self, rows, bts):
        f = self.focus
        if f < len(rows):
            fn = getattr(self, '_press_row_' + self.view, None)
            if fn:
                fn(f, rows[f])
            return
        i = f - len(rows)
        if not 0 <= i < len(bts):
            return
        b = bts[i]
        if self._disabled(bts)[i] and not (self.view == 'home'):
            return
        fn = getattr(self, '_press_' + self.view, None)
        if fn:
            fn(b)

    def _key_confirm(self, key):
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            if self.confirm_yes is None:
                self.confirm_yes = key == pygame.K_RIGHT
            else:
                self.confirm_yes = not self.confirm_yes
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.confirm_yes is None:
                return                    # nothing picked yet
            cb = self.confirm[1]
            yes = self.confirm_yes
            self.confirm = None
            if yes:
                cb()
        elif key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
            self.confirm = None

    # ─── drawing helpers ───────────────────────────────────────────────────

    def _title(self, text):
        now = time.time()
        mt = self.mt_big if self.mt_big.width(text) <= 2 * chord(TITLE_Y, 24) else self.mt_row
        mt.draw(self.screen, text, CX, TITLE_Y, C.COLOR_BRIGHT, center=True,
                t0=self.seen.t0(('title', self.view, text), now), now=now)

    def _empty(self, text, y=190):
        self.mt_small.draw(self.screen, text, CX, y, C.COLOR_DIM, center=True)

    def _draw_rows(self, rows, top=LIST_TOP, row_h=ROW_H, bottom=LIST_BOTTOM):
        """In-circle list: the focused row highlighted, scrolls with the knob.
        Each row runs as wide as the round screen is at its height."""
        n_vis = max(1, (bottom - top) // row_h)
        f = -1 if getattr(self, '_under_draw', False) else self.focus
        over = len(rows) > n_vis           # a little room after the last row
        if f < len(rows):
            if f < self.scroll:
                self.scroll = f
            elif f >= self.scroll + n_vis:
                self.scroll = f - n_vis + 1
            if over and f == len(rows) - 1:
                self.scroll = f - n_vis + 2
        self.scroll = max(0, min(self.scroll, max(0, len(rows) - n_vis + (1 if over else 0))))
        now = time.time()
        y = top
        for i in range(self.scroll, min(len(rows), self.scroll + n_vis)):
            r = rows[i]
            focused = i == f
            half = min(175, chord(y + row_h / 2, 30))
            rect = pygame.Rect(CX - half, y, 2 * half, row_h - 4)
            if r.get('tick'):
                fill = pygame.Surface(rect.size, pygame.SRCALPHA)
                fill.fill((*C.COLOR_FAINT, 70))
                self.screen.blit(fill, rect)
            if focused:
                col = self._pulse(C.COLOR_HIGHLIGHT)
                pygame.draw.rect(self.screen, col, rect, 2)
            if r.get('lit') or focused:
                tcol = C.COLOR_HIGHLIGHT
            elif r.get('dim'):
                tcol = C.COLOR_FAINT
            else:
                tcol = C.COLOR_TEXT
            if r.get('pulse'):          # sent, not seen yet (or still waiting to go out)
                pk = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 4.0))
                tcol = tuple(int(c * pk) for c in tcol)
            x = rect.x + 10
            rpad = 0
            th = self._small_thumb(r['thumb'], rect.height - 6) if r.get('thumb') else None
            if th is not None and r.get('align') != 'right':
                self._blit_thumb(th, rect.x + 6, rect.y + 3, r['thumb'])
                x += th.get_width() + 6
            icon = r.get('icon')
            if icon:
                self._icon(icon, x + 8, rect.centery - 1, tcol)
                x += 24
            label = r.get('label', '')
            if r.get('lit') and not r.get('tick'):
                # NEW dot (drawn: the menu font has no bullet glyph)
                pygame.draw.circle(self.screen, tcol, (int(x + 3), rect.centery), 4)
                x += 12
            sub = r.get('sub')
            ly = rect.y + (4 if sub else (rect.height - self.mt_row.height()) // 2)
            mt = self.mt_row if not sub else self.mt_small
            avail = rect.width - 20 - (x - rect.x)
            val = r.get('value', '')
            vs = self.f_small.render(val, True, C.COLOR_DIM if not focused else C.COLOR_HIGHLIGHT) if val else None
            if vs:
                avail -= vs.get_width() + 10
            while mt.width(label) > avail and len(label) > 3:
                label = label[:-2]
            if r.get('align') == 'right':
                x = rect.right - 10 - rpad - mt.width(label) - (vs.get_width() + 10 if vs else 0)
                if th is not None:      # sent rows stay right, the picture on their left (Jase)
                    tx = x - th.get_width() - 6
                    if sub:
                        tx = min(tx, rect.right - 10 - self.f_tiny.size(sub.replace('\n', ' '))[0]
                                 - th.get_width() - 6)
                    self._blit_thumb(th, tx, rect.y + 3, r['thumb'])
            mt.draw(self.screen, label, x, ly, tcol, line_index=i,
                    t0=self.seen.t0(('row', self.view, label), now), now=now)
            if r.get('strike'):
                pygame.draw.line(self.screen, tcol, (x, ly + mt.height() // 2),
                                 (x + mt.width(label), ly + mt.height() // 2), 2)
            if sub:
                s = sub.replace('\n', ' ')
                while self.f_tiny.size(s)[0] > rect.width - 24 and len(s) > 4:
                    s = s[:-4] + '...'
                ss = _glyphs.render(self.f_tiny, s, True, C.COLOR_FAINT)
                sx = (x if r.get('align') != 'right' else rect.right - 10 - rpad - ss.get_width())
                self.screen.blit(ss, (sx, rect.y + 24))
            if vs:
                self.screen.blit(vs, vs.get_rect(midright=(rect.right - 10, rect.centery)))
            if r.get('tick'):
                tx, ty = rect.right - 30 - (vs.get_width() + 6 if vs else 0), rect.centery - 8
                pygame.draw.rect(self.screen, C.COLOR_TEXT, (tx, ty, 16, 16))
                pygame.draw.lines(self.screen, (0, 0, 0), False,
                                  [(tx + 3, ty + 8), (tx + 7, ty + 12), (tx + 13, ty + 4)], 2)
            y += row_h
        if len(rows) > n_vis:
            pos = (min(f, len(rows) - 1) + 1) if f < len(rows) else len(rows)
            s = self.f_tiny.render(f'{pos}/{len(rows)}', True, C.COLOR_DIM)
            self.screen.blit(s, s.get_rect(center=(CX, bottom + 6)))

    def _icon(self, kind, x, y, col):
        """Small PHOTO / SPEECH / GROUP icons in the theme colour (no words)."""
        if kind == 'group':                     # two heads
            for dx, r in ((-3, 3), (4, 3)):
                pygame.draw.circle(self.screen, col, (x + dx, y - 3), r, 1)
                pygame.draw.arc(self.screen, col, (x + dx - 5, y + 1, 10, 9), 0, math.pi, 1)
            return
        if kind in ('photo', 'both'):
            pygame.draw.rect(self.screen, col, (x - 8, y - 6, 16, 12), 1)
            pygame.draw.circle(self.screen, col, (x, y), 3, 1)
            pygame.draw.rect(self.screen, col, (x - 4, y - 9, 6, 3))
        if kind in ('speech', 'both'):
            ox = 6 if kind == 'both' else 0
            pygame.draw.ellipse(self.screen, col, (x - 8 + ox, y - 7, 16, 11), 1)
            pygame.draw.polygon(self.screen, col, [(x - 4 + ox, y + 2), (x - 6 + ox, y + 8), (x + ox, y + 3)])

    def _pulse(self, color, speed=3.0, amount=0.3):
        p = 1.0 - amount + amount * math.sin(time.time() * speed * 2)
        return tuple(max(0, min(255, int(c * p))) for c in color)

    def _fit_surface(self, arr, box, smooth=True):
        a = np.ascontiguousarray(np.asarray(arr)[..., :3]).astype(np.uint8)
        h, w = a.shape[:2]
        surf = pygame.surfarray.make_surface(np.transpose(a, (1, 0, 2)))
        k = min(box[0] / float(w), box[1] / float(h))
        size = (max(1, int(w * k)), max(1, int(h * k)))
        return (pygame.transform.smoothscale(surf, size) if smooth and k < 4
                else pygame.transform.scale(surf, size))

    def _blit_photo(self, arr, center, box, smooth=True, live=False):
        """live: a photo still coming in - its scaled copy is remade at most
        4 times a second (keeps the knob and sound smooth on the Pi Zero)."""
        key = (id(arr), box, smooth)
        c = getattr(self, '_photo_cache', None)
        now = time.time()
        if c and c[0] == key and (not live and c[2] == 'still' or live and now - c[2] < 0.25):
            s = c[1]
        else:
            s = self._fit_surface(arr, box, smooth)
            self._photo_cache = (key, s, 'still' if not live else now)
        r = s.get_rect(center=center)
        self.screen.blit(s, r)
        pygame.draw.rect(self.screen, C.COLOR_FAINT, r.inflate(4, 4), 1)

    def _text_block(self, text, top, max_lines):
        mt = self.mt_chat
        lh = mt.linesize()
        lines = []
        for para in text.split('\n'):
            lines.extend(mt.wrap(para, int(2 * chord(top + lh * max_lines / 2, 40))) or [''])
        lines = lines[-max_lines:]
        y = top
        now = time.time()
        for i, ln in enumerate(lines):
            mt.draw(self.screen, ln, CX, y, C.COLOR_BRIGHT, center=True, line_index=i,
                    t0=self.seen.t0(('tb', top, i, ln[:6]), now), now=now)
            y += lh

    def _draw_confirm(self):
        ov = pygame.Surface((W, H), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 160))
        self.screen.blit(ov, (0, 0))
        f = pygame.font.Font(None, 22)
        q = self.confirm[0]
        line = self.confirm[2] if len(self.confirm) > 2 else None
        wbox = max(280, f.size(q)[0] + 40)
        extra = []
        if line:
            fs = self.f_tiny
            extra = self.mt_small.wrap(line, 300)
            wbox = max(wbox, 330)
        hbox = 80 + 16 * len(extra)
        r = pygame.Rect(CX - wbox // 2, CY - hbox // 2, wbox, hbox)
        pygame.draw.rect(self.screen, _tc((10, 6, 0)), r)
        pygame.draw.rect(self.screen, C.COLOR_DIM, r, 1)
        s = f.render(q, True, C.COLOR_BRIGHT)
        self.screen.blit(s, s.get_rect(center=(CX, r.y + 22)))
        for k, ln in enumerate(extra):
            s = self.f_tiny.render(ln, True, C.COLOR_DIM)
            self.screen.blit(s, s.get_rect(center=(CX, r.y + 42 + 16 * k)))
        yy = r.bottom - 24
        no_col = C.COLOR_HIGHLIGHT if self.confirm_yes is False else C.COLOR_DIM
        yes_col = C.COLOR_HIGHLIGHT if self.confirm_yes else C.COLOR_DIM
        for t, x, col in (('NO', CX - 40, no_col), ('YES', CX + 40, yes_col)):
            s = f.render(t, True, col)
            self.screen.blit(s, s.get_rect(center=(x, yy)))

    def _draw_notice(self):
        if self.notice and time.time() - self.notice_t < NOTICE_S:
            s = self.f_small.render(self.notice, True, self._pulse(C.COLOR_HIGHLIGHT, 4.0))
            if s.get_width() > 2 * chord(340, 20):
                s = pygame.transform.smoothscale(s, (int(2 * chord(340, 20)), s.get_height()))
            self.screen.blit(s, s.get_rect(center=(CX, 342)))

    def _update_menu(self, menu, buttons):
        info0 = self.me['callsign'] if self.svc.logged_in else 'SIGNED OUT'
        if self.busy:
            info1 = self.busy
        elif self.svc.logged_in and self.svc.online is False:
            info1 = 'NO SIGNAL'
        elif self.svc.logged_in and self.svc.outbox_count():
            info1 = f'{self.svc.outbox_count()} WAITING'
        elif self.svc.logged_in:
            n = self.svc.new_count()
            info1 = f'{n} NEW' if n else ('ON AIR' if self.svc.online else '...')
        else:
            info1 = 'COMRAD'
        menu.set_info(0, info0)
        menu.set_info(1, info1)
        r = (self.dec or {}).get('rx') if self.view == 'decode' else (self.inline or {}).get('rx')
        if r is not None and not r.done and r.started:
            seg = r.wave(512).astype(np.float32) / 32768.0
            if len(seg) >= 64:
                menu.set_waveform(seg[np.linspace(0, len(seg) - 1, 64).astype(int)])
            menu.set_level(r.level)
        else:
            menu.set_waveform(np.random.uniform(-0.02, 0.02, 64).astype(np.float32))
            menu.set_level(0.0)
        rows = len(self._rows())
        menu.selected_button = self.focus - rows if self.focus >= rows else -1

    def _draw_view_content(self):
        fn = getattr(self, '_draw_' + self.view, None)
        self.svc.want_sent_fast = False
        if fn:
            fn()

    def _draw_all(self):
        self.screen.fill(C.COLOR_BG)
        self._draw_view_content()
        buttons = self._buttons()
        menu = self._menu(buttons)
        self._update_menu(menu, buttons)
        if self.view == 'updates':
            # only PREV · DISMISS · NEXT on the band, nothing else (Jase)
            menu.set_info(0, '')
            menu.set_info(1, '')
            menu.selected_button = {0: 0, 1: 1, 3: 2}.get(self.focus, -1)
        if self.view == 'view':
            order = self._view_order()
            cur = order[self.focus % len(order)]
            menu.selected_button = buttons.index(cur) if cur in buttons else -1
        menu.draw(self.screen, self._states(buttons), self._disabled(buttons))
        if self.view == 'updates' and self.nt:
            self._draw_later_ring(menu)
        if self.view == 'view':
            self._draw_view_ring(menu)
        self.sub.draw(self.screen)
        if self.confirm:
            self._draw_confirm()
        self._draw_notice()

    # ─── loop ──────────────────────────────────────────────────────────────

    def run(self):
        while self.running:
            while True:
                try:
                    job = self._jobs.get_nowait()
                except queue.Empty:
                    break
                try:
                    job()
                except Exception as e:
                    print(f'[COMRAD] job result error: {e!r}', flush=True)
            self._handle_events()
            if not self.running:
                break
            if self.view == 'decode':
                self._decode_update()
            self._inline_update()
            if self.view == 'camera':
                self._camera_update()
            # keep focus inside the current rows + band (lists change under us)
            total = len(self._rows()) + len(self._buttons())
            if self.view == 'updates':
                total = len(self.UPD_ORDER)          # + the SHOW ME LATER ring
            elif self.view == 'view':
                total = len(self._view_order())      # + the PREV / NEXT ring
            if self.focus >= total:
                self.focus = max(0, total - 1)

            if self.entry.active:
                self.entry.draw(self.screen, self._draw_all)
            else:
                self._draw_all()
            self.crt.apply_all(self.screen)
            if self.view != self._last_view_drawn and not self.crt_transition.active and not self.entry.active:
                if self._pre_surface is not None:
                    self.crt_transition.start(self._pre_surface, self.screen.copy(), mode='auto')
                self._menu(self._buttons()).replay_plotter()
                self._last_view_drawn = self.view
            if self.crt_transition.active:
                self.crt_transition.update()
                self.crt_transition.render()
            else:
                self._pre_surface = self.screen.copy()
            draw_round_mask(self.screen, W, H)
            pygame.display.flip()
            self.clock.tick(self.entry.fast_fps or C.FPS)
            self._lock_check()
        self.close()

    def _lock_check(self):
        """Atlas's LOCK SCREEN (paused while a message plays) and MALFUNCTION
        pause, as in Teletype. Nothing happens when run on its own."""
        if self.shared_state is None:
            return
        busy = bool(self.dec and not self.dec['rx'].done) or self.inline is not None or bool(self.busy)
        try:
            from atlas_mini.common import lock_screen as _lock
            if _lock.forced() or (_lock.due() and not busy):
                self.running = False
            elif busy:
                _lock.activity()
        except Exception:
            pass
        if busy:
            try:
                from atlas_mini.common import malfunction as _mf
                _mf.busy()
            except Exception:
                pass

    def close(self):
        self._stop_inline()
        self._close_decode()
        self._close_camera()
        self.svc.want_sent_fast = False
        if self._own_svc:
            self.svc.stop()
        elif self.shared_state is not None:
            try:
                self.shared_state['comrad_unread'] = self.svc.unread()
            except Exception:
                pass
