"""
ComRad's background side (handoff section 11): the logged-in session, a
poller and the offline outbox, in one daemon thread.

While online, every POLL_S (and at once when nudged): inbox + comrades, the
ON AIR heartbeat every HEARTBEAT_S, and the outbox is flushed oldest first.
A network error stops a flush (it is tried again later); a refusal from the
server drops that copy and marks its chain line as failed.

The screen never waits on the network: it reads the snapshot fields here and
calls the blocking methods from its own worker threads (app.py _bg).
"""
import threading
import time

from . import chains as _chains
from . import crypto
from . import net
from . import store

POLL_S = 30
HEARTBEAT_S = 45
SENT_S = 15             # re-check SEEN while a chat line pulses
REFRESH_TOKEN_S = 24 * 3600
NOTICE_S = 30 * 60      # IMPORTANT UPDATES: checked at start, then every 30 min
MIN_PASSWORD = 6


def clean_callsign(s):
    """3-10 of A-Z 0-9 _ / -, at least one letter, upper case (phone rule)."""
    c = ''.join(ch for ch in (s or '').upper() if not ch.isspace())
    c = ''.join(ch for ch in c if ch.isalnum() and ch.isascii() or ch in '_/-')
    if not (3 <= len(c) <= 10) or not any('A' <= ch <= 'Z' for ch in c):
        return None
    return c


def seen_label(seen_ms, now_ms=None):
    if not seen_ms:
        return ''
    s = ((now_ms or _chains.now_ms()) - seen_ms) / 1000.0
    if s < 90:
        return 'ON AIR'
    if s < 3600:
        return f'{round(s / 60)} MIN AGO'
    if s < 86400:
        return f'{round(s / 3600)} H AGO'
    return f'{round(s / 86400)} D AGO'


class Service:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = store.settings()
        self.client = net.Client(self.settings.get('server') or net.DEFAULT_URL)
        self.me = None              # {'id', 'callsign', 'public_key'}
        self.key = None             # private key object
        self.chains = None
        self.comrades = []          # server rows (+ 'seen_ms')
        self.inbox = []             # comrade rows + group rows (group rows carry 'grp')
        self.groups = []            # /api/atlas/groups (handoff 4d)
        self.sent_rows = []
        self.group_sent = {}        # /api/atlas/group-sent: who-less decoded counts
        self.prefs = {'readMarks': True, 'muted': []}
        self.online = None          # None = not tried yet
        self.last_error = ''
        self.version = 0            # bumps whenever the snapshot changes
        self._flush_lock = threading.Lock()     # the screen and the poller never upload the same copy twice
        self._wake = threading.Event()
        self._stop = False
        self._t_poll = 0.0
        self._t_beat = 0.0
        self._t_sent = 0.0
        self._t_token = 0.0
        self.want_sent_fast = False     # a chat with pulsing lines is open
        self.on_change = None
        self._rung = None               # what was already waiting (None = first look, no sound)
        self._rung_notice = None
        self._load_saved()
        self._thread = threading.Thread(target=self._run, daemon=True, name='comrad-service')

    # ── life ──
    def start(self):
        self._thread.start()

    def stop(self):
        self._stop = True
        self._wake.set()

    def nudge(self):
        self._t_poll = 0.0
        self._wake.set()

    def _changed(self):
        self.version += 1
        cb = self.on_change
        if cb:
            try:
                cb()
            except Exception:
                pass

    def _load_saved(self):
        a = store.load_account()
        if not a:
            return
        try:
            self.key = crypto.private_from_der(a['key_der'])
        except Exception as e:
            print(f'[COMRAD] saved key unreadable: {e}', flush=True)
            return
        self.me = {'id': a['id'], 'callsign': a['callsign'], 'public_key': a.get('public_key', '')}
        self.client.token = a.get('token')
        self.chains = _chains.Chains(self.me['id'])

    @property
    def logged_in(self):
        return self.me is not None and self.key is not None

    # ── accounts (blocking: call from a worker thread) ──
    # ── account (Jase 2026-12-17: callsign change, opt-in email recovery) ──
    def change_callsign(self, new, password):
        c = clean_callsign(new)
        if not c:
            raise ValueError('CALLSIGN: 3-10 LETTERS, NUMBERS, _ / -')
        if c == self.me['callsign']:
            raise ValueError('THAT IS YOUR CALLSIGN ALREADY')
        old = crypto.login_secret(self.me['callsign'], password)
        newsec = crypto.login_secret(c, password)
        self.client.change_callsign(c, old, newsec, crypto.relock(self.key, password))
        self.client.login(crypto.login_email(c), newsec)
        with self.lock:
            self.me['callsign'] = c
        store.save_callsign(c, self.client.token)
        self._changed()
        return c

    def recovery_email(self):
        return self.client.recovery()

    def set_recovery(self, email):
        """Opt-in recovery: the server keeps a second copy of the same key,
        locked with a random code (handoff 6e); '' turns it off."""
        email = (email or '').strip()
        if not email:
            return self.client.set_recovery('')
        import base64
        import os as _os
        secret = base64.b64encode(_os.urandom(32)).decode('ascii').rstrip('=')
        return self.client.set_recovery(email, crypto.relock(self.key, secret), secret)

    def forgot(self, callsign):
        c = clean_callsign(callsign) or (callsign or '').upper()
        return net.Client(self.client.base).forgot(c)

    # ── IMPORTANT UPDATES ──
    def notice(self):
        """The notice to show now, or None (last one kept for no Wi-Fi)."""
        n = store.load_notice()
        if n.get('id') and n.get('id') != store.notice_seen() and n.get('pages'):
            return n
        return None

    def fetch_notice(self):
        n = net.Client(self.client.base).notice()
        store.save_notice(n if isinstance(n, dict) else {})
        self._changed()
        cur = self.notice()
        nid = cur.get('id') if cur else ''
        if self._rung_notice is not None and nid and nid != self._rung_notice:
            self._sound()
        self._rung_notice = nid or self._rung_notice or ''
        return cur

    def dismiss_notice(self, nid):
        store.set_notice_seen(nid)
        self._changed()

    def sign_up(self, callsign, password, email=''):
        c = clean_callsign(callsign)
        if not c:
            raise ValueError('CALLSIGN: 3-10 LETTERS, NUMBERS, _ / -')
        if len(password or '') < MIN_PASSWORD:
            raise ValueError(f'PASSWORD: AT LEAST {MIN_PASSWORD} CHARACTERS')
        if not self.client.callsign_free(c):
            raise ValueError(f'{c} IS TAKEN')
        pub, box, priv = crypto.make_keys(password)
        self._signup_email = (email or '').strip()
        secret = crypto.login_secret(c, password)
        try:
            self.client.sign_up(crypto.login_email(c), secret, c, pub, box)
        except net.ServerError as e:
            if any(w in e.message.lower() for w in ('unique', 'exists', 'email')):
                raise ValueError(f'{c} IS TAKEN')
            raise
        me = self._become(c, secret, password, priv)
        if self._signup_email:
            try:
                self.set_recovery(self._signup_email)
            except Exception as e:
                print(f'[COMRAD] recovery email not set: {e}', flush=True)
                self.last_error = 'RECOVERY EMAIL NOT SET: ADD IT IN SETTINGS > ACCOUNT'
        return me

    def login(self, callsign, password):
        c = clean_callsign(callsign) or (callsign or '').upper()
        return self._become(c, crypto.login_secret(c, password), password)

    def _become(self, c, secret, password, priv=None):
        cl = net.Client(self.client.base)
        try:
            rec = cl.login(crypto.login_email(c), secret)
        except net.ServerError as e:
            if e.status == 400:
                raise ValueError('WRONG CALLSIGN OR PASSWORD')
            raise
        if priv is None:
            try:
                priv = crypto.open_key_box(rec['key_box'], password)
            except crypto.InvalidTag:
                raise ValueError('WRONG PASSWORD FOR THIS KEY')
        store.save_account(rec['id'], rec['callsign'], cl.token, rec.get('public_key', ''),
                           crypto.private_to_der(priv))
        with self.lock:
            self.client = cl
            self.key = priv
            self.me = {'id': rec['id'], 'callsign': rec['callsign'], 'public_key': rec.get('public_key', '')}
            self.chains = _chains.Chains(rec['id'])
            self.comrades, self.inbox, self.sent_rows = [], [], []
            self.group_sent = {}
            self.groups = []
            self.online = True
            self._t_token = time.time()
        self._changed()
        self.nudge()
        return self.me

    def logout(self):
        with self.lock:
            self.me = None
            self.key = None
            self.chains = None
            self.client.token = None
            self.comrades, self.inbox, self.sent_rows = [], [], []
            self.group_sent = {}
            self.groups = []
        store.forget_account()
        self._changed()

    def change_password(self, password):
        if len(password or '') < MIN_PASSWORD:
            raise ValueError(f'PASSWORD: AT LEAST {MIN_PASSWORD} CHARACTERS')
        c = self.me['callsign']
        secret = crypto.login_secret(c, password)
        self.client.change_password(secret, crypto.relock(self.key, password))
        # the old token stops working: straight back in with the new secret
        self.client.login(crypto.login_email(c), secret)
        store.save_token(self.client.token)

    # ── comrades ──
    def friends(self):
        return [c for c in self.comrades if c.get('state') == 'friend']

    def incoming(self):
        return [c for c in self.comrades if c.get('state') == 'incoming']

    def comrade(self, uid):
        return next((c for c in self.comrades if c['id'] == uid), None)

    def invite(self, callsign):
        c = clean_callsign(callsign)
        if not c:
            return 'not found'
        r = self.client.invite(c)
        self.refresh()
        return r

    def answer(self, uid, accept):
        self.client.answer(uid, accept)
        self.refresh()

    def remove(self, uid):
        self.client.remove(uid)
        self.refresh()

    def set_read_marks(self, on):
        p = self.client.set_prefs(readMarks=bool(on))
        with self.lock:
            self.prefs.update(p or {})
        self._changed()

    def set_muted(self, uid, muted):
        cur = set(self.prefs.get('muted') or [])
        cur = (cur | {uid}) if muted else (cur - {uid})
        p = self.client.set_prefs(muted=sorted(cur))
        with self.lock:
            self.prefs.update(p or {})
        self._changed()

    def is_muted(self, uid):
        return uid in (self.prefs.get('muted') or [])

    # ── counts for the screen ──
    def unread(self):
        """New messages not decoded yet (not from muted comrades) + requests
        waiting: what lights the main-menu dot (shared_state 'comrad_unread')."""
        muted = set(self.prefs.get('muted') or [])
        n = sum(1 for t in self.inbox if not t.get('heard') and t.get('file')
                and (t.get('grp') or t.get('sender')) not in muted and not self._decoded(t['id']))
        # an unseen IMPORTANT UPDATE lights the dot like a new message (Jase);
        # groups: invites to me + people asking to join my groups
        return (n + len(self.incoming()) + self.group_waiting()
                + (1 if self.notice() else 0))

    def _decoded(self, tx_id):
        return tx_id in store.decoded()

    def new_count(self):
        return sum(1 for t in self.inbox if t.get('file') and not self._decoded(t['id']))

    # ── receiving ──
    def fetch(self, tx):
        """The WAV of a received transmission: kept copy, else fetched, unlocked,
        kept and deleted from the server (handoff 5 'Receiving')."""
        p = store.rx_path(tx['id'])
        try:
            with open(p, 'rb') as f:
                return f.read()
        except OSError:
            pass
        name = tx.get('file')
        if not name:
            self.refresh()
            t2 = next((t for t in self.inbox if t['id'] == tx['id']), None)
            if t2:
                tx = t2
            name = (t2 or {}).get('file')
        if not name:
            raise ValueError('TRANSMISSION IS GONE')
        token = self.client.file_token()
        if tx.get('grp'):
            # a group transmission: one sealed copy, its key locked for me
            blob = self.client.download_group(tx['gfile'], tx['gfile_name'], token)
            key = crypto.unlock(crypto.unb64(tx['gkey']), self.key)
            wav = crypto.unseal(blob, key)
        else:
            blob = self.client.download(tx['id'], name, token)
            wav = crypto.unlock(blob, self.key)
        store.keep_rx(tx['id'], wav)
        try:
            self.client.fetched(tx['id'])
        except Exception as e:
            print(f'[COMRAD] fetched mark failed: {e}', flush=True)
        with self.lock:
            for t in self.inbox:
                if t['id'] == tx['id']:
                    t['file'] = ''
                    t['heard'] = True
        self._changed()
        return wav

    def delete_tx(self, tx_id):
        try:
            self.client.delete_tx(tx_id)
        except net.ServerError as e:
            if e.status != 404:
                raise
        store.drop_rx(tx_id)
        with self.lock:
            self.inbox = [t for t in self.inbox if t['id'] != tx_id]
        self._changed()

    # ── transmitting ──
    def transmit(self, wav_bytes, recipients, kind, mode, seconds, text=''):
        """recipients [(id, callsign)]. Logs the chain lines (queued) and puts
        one copy per comrade in the outbox; the service sends them now if it
        can. Returns the chain keys."""
        keys = {}
        for uid, call in recipients:
            keys[uid] = self.chains.log_out(uid, call, kind, text=text, queued=True, mode=mode)
        store.queue(wav_bytes, recipients, {'kind': kind, 'mode': mode, 'seconds': seconds,
                                            'at': _chains.now_ms(), 'keys': keys})
        self._changed()
        self.nudge()
        return keys

    # ── groups (handoff 4d) ──
    def group_by_id(self, gid):
        gid = str(gid)[2:] if str(gid).startswith('g:') else gid
        return next((g for g in self.groups if g.get('id') == gid), None)

    def group_waiting(self):
        """Invites to me + people asking to join groups I run (the GROUPS n count)."""
        n = 0
        for g in self.groups:
            if g.get('state') == 'invite':
                n += 1
            elif g.get('creator') == (self.me or {}).get('id') and not g.get('ended'):
                n += int(g.get('requests') or 0)
        return n

    def request_count(self):
        """Everything waiting on me (REQUESTS n, COMRADES n): comrade requests,
        group invites, people asking to join my groups (2026-12-18)."""
        return len(self.incoming()) + self.group_waiting()

    def invites(self):
        return [g for g in self.groups if g.get('state') == 'invite']

    def load_asking(self):
        """Names of people asking to join groups I run (GET /group/{id} asking)."""
        out = {}
        me = (self.me or {}).get('id')
        for g in self.groups:
            if g.get('creator') == me and not g.get('ended') and int(g.get('requests') or 0):
                try:
                    d = self.client.group(g['id']) or {}
                except net.NoSignal:
                    continue
                out[g['id']] = d.get('asking') or []
        self.asking = out
        return out

    def can_send(self, g):
        return bool(g) and g.get('state') == 'member' and not g.get('ended') and (
            str(g.get('mode', '')).upper() != 'BROADCAST' or g.get('creator') == self.me['id'])

    def group_detail(self, gid):
        return self.client.group(gid)

    def _after(self, r):
        try:
            self.refresh()
        except net.NoSignal:
            pass
        return r

    def group_new(self, name, access, mode, invite):
        return self._after(self.client.group_new(name, access, mode, invite))

    def group_free(self, name):
        return self.client.group_free(name)

    def group_join(self, name):
        return self._after(self.client.group_join(name))

    def group_answer(self, gid, accept):
        return self._after(self.client.group_answer(gid, accept))

    def group_admin(self, gid, action, **kw):
        return self._after(self.client.group_admin(gid, action, **kw))

    def group_leave(self, gid, end=False):
        return self._after(self.client.group_leave(gid, end))

    def _send_group(self, gid, wav, m):
        """Seal once, lock the key for every member but me, upload, send."""
        d = self.client.group(gid)
        others = [u for u in (d.get('list') or []) if u.get('id') != self.me['id'] and u.get('public_key')]
        if not others:
            raise net.ServerError(400, 'NOBODY ELSE IN THIS GROUP YET')
        import os as _os
        key = _os.urandom(32)
        keys = {u['id']: crypto.b64(crypto.lock(key, u['public_key'])) for u in others}
        gfile = self.client.upload_group_file(gid, self.me['id'], crypto.seal(wav, key))
        self.client.group_send(gid, gfile, m['kind'], m['mode'], float(m['seconds']), keys)

    def outbox_count(self):
        return store.outbox_count()

    def flush(self):
        """Send what waits in the outbox. Returns (sent, refused, stopped_by_no_signal)."""
        if not self.logged_in:
            return 0, 0, False
        with self._flush_lock:
            return self._flush()

    def _flush(self):
        sent = refused = 0
        for path, m in store.outbox_items():
            wav = store.outbox_wav(m)
            if wav is None:
                store.outbox_done(path, m)
                continue
            uid = m['to_id']
            if str(uid).startswith('g:'):
                try:
                    self._send_group(uid[2:], wav, m)
                    sent += 1
                    if self.chains and m.get('key'):
                        self.chains.update(m['key'], queued=False, sent_at=_chains.now_ms())
                    print(f"[COMRAD] transmitted {m['kind']} to group {m.get('to_call')}", flush=True)
                except net.NoSignal:
                    self.online = False
                    self._changed()
                    return sent, refused, True
                except net.ServerError as e:
                    refused += 1
                    self.last_error = e.message
                    if self.chains and m.get('key'):
                        self.chains.update(m['key'], queued=False, failed=True)
                    print(f"[COMRAD] group refused: {e.message}", flush=True)
                store.outbox_done(path, m)
                self._changed()
                continue
            if uid == self.me['id']:
                pub = self.me.get('public_key')
            else:
                c = self.comrade(uid)
                if c is None or not c.get('public_key'):
                    try:
                        self._poll_comrades()
                    except net.NoSignal:
                        return sent, refused, True
                    c = self.comrade(uid)
                pub = (c or {}).get('public_key')
            try:
                if not pub:
                    raise net.ServerError(403, 'NOT A CONFIRMED COMRADE')
                blob = crypto.lock(wav, pub)
                self.client.upload(self.me['id'], uid, m['kind'], m['mode'], float(m['seconds']), blob)
                sent += 1
                if self.chains and m.get('key'):
                    self.chains.update(m['key'], queued=False, sent_at=_chains.now_ms())
                print(f"[COMRAD] transmitted {m['kind']} to {m.get('to_call')}", flush=True)
            except net.NoSignal:
                self.online = False
                self._changed()
                return sent, refused, True
            except net.ServerError as e:
                refused += 1
                self.last_error = e.message
                if self.chains and m.get('key'):
                    self.chains.update(m['key'], queued=False, failed=True)
                print(f"[COMRAD] refused {m['kind']} to {m.get('to_call')}: {e.message}", flush=True)
            store.outbox_done(path, m)
            self._changed()
        if sent:
            self._t_sent = 0.0
        return sent, refused, False

    # ── polling ──
    def _poll_comrades(self):
        rows = self.client.comrades()
        for r in rows:
            r['seen_ms'] = _chains.parse_time(r.get('seen') or '')
        with self.lock:
            self.comrades = rows

    def refresh(self):
        """Inbox + comrades + prefs now (blocking). Raises NoSignal."""
        if not self.logged_in:
            return
        inbox = self.client.inbox()
        try:
            gin = self.client.group_inbox()
            groups = self.client.groups()
        except net.ServerError:
            gin, groups = [], self.groups
        for t in gin:
            t = dict(t)
            t['file'] = t.get('gfile_name', '') if t.get('gkey') else ''   # fetchable while the key is there
            inbox.append(t)
        with self.lock:
            self.groups = groups
        self._poll_comrades()
        try:
            prefs = self.client.prefs()
        except net.ServerError:
            prefs = None
        with self.lock:
            self.inbox = inbox
            if prefs:
                self.prefs.update(prefs)
            self.online = True
        self._changed()
        self._ring()

    def _ring(self):
        """Notification sound when something NEW lights the dot (not from muted
        comrades / groups). The first look after start or login is silent."""
        me = (self.me or {}).get('id')
        muted = set(self.prefs.get('muted') or [])
        msgs = {t['id'] for t in self.inbox if not t.get('heard') and t.get('file')
                and not self._decoded(t['id'])}
        loud = {t['id'] for t in self.inbox if (t.get('grp') or t.get('sender')) not in muted}
        asks = {('c', c['id']) for c in self.incoming()}
        for g in self.groups:
            if g.get('state') == 'invite':
                asks.add(('i', g.get('id')))
            elif g.get('creator') == me and not g.get('ended'):
                asks |= {('a', g.get('id'), i) for i in range(int(g.get('requests') or 0))}
        old = self._rung
        if old is None or old[0] != me:
            self._rung = (me, msgs, asks)
            return
        self._rung = (me, old[1] | msgs, asks)
        if (msgs - old[1]) & loud or asks - old[2]:
            self._sound()

    def _sound(self):
        try:
            from atlas_mini.common import notify
            notify.play('comrad')
        except Exception as e:
            print(f'[COMRAD] notify: {e!r}', flush=True)

    def refresh_sent(self):
        rows = self.client.sent()
        gs = self.group_sent
        if self.groups:
            try:
                gs = self.client.group_sent()
            except net.ServerError as e:
                print(f'[COMRAD] group-sent: {e.status} {e.message}', flush=True)
        for r in rows + (gs.get('sends') or []):
            r['_at'] = _chains.parse_time(r.get('created'))     # parsed once, matched every frame
        with self.lock:
            self.sent_rows = rows
            self.group_sent = gs
        self._changed()

    def sent_state(self, e):
        """(state, count) of one of my lines; count > 0 only in a BROADCAST I created."""
        if e.get('dir') != 'out':
            return '', 0
        if _chains.is_group(e['peer_id']):
            return _chains.group_state(e, self.group_sent, self.runs_broadcast(e['peer_id']))
        return _chains.sent_state(e, self.sent_rows), 0

    def runs_broadcast(self, gid):
        g = self.group_by_id(gid) or {}
        return bool(self.me) and str(g.get('mode', '')).upper() == 'BROADCAST' and g.get('creator') == self.me['id']

    def _session_check(self):
        """Tokens last ~7 days: refresh at start and daily; refused = LOGIN again."""
        try:
            rec = self.client.refresh()
            store.save_token(self.client.token)
            with self.lock:
                if self.me is not None:
                    self.me['callsign'] = rec.get('callsign', self.me['callsign'])
                    self.me['public_key'] = rec.get('public_key') or self.me.get('public_key', '')
            self._t_token = time.time()
        except net.ServerError as e:
            if e.status in (401, 403, 404):
                print('[COMRAD] session gone: LOGIN again', flush=True)
                self.last_error = 'SESSION ENDED: LOGIN AGAIN'
                self.logout()

    def _run(self):
        while not self._stop:
            self._wake.wait(1.0)
            self._wake.clear()
            if self._stop:
                break
            now = time.time()
            if now - getattr(self, '_t_notice', 0) > NOTICE_S:
                self._t_notice = now
                try:
                    self.fetch_notice()
                except Exception:
                    self._t_notice = now - NOTICE_S + 60     # no signal: try in a minute
            if not self.logged_in:
                continue
            try:
                if now - self._t_token > REFRESH_TOKEN_S:
                    self._session_check()
                    if not self.logged_in:
                        continue
                if now - self._t_poll >= POLL_S:
                    self._t_poll = now
                    self.refresh()
                    if self.chains is not None:
                        days = int(store.settings().get('auto_clean') or 0)
                        self.chains.prune(days)
                        self._backfill_once()
                    self.flush()
                if now - self._t_beat >= HEARTBEAT_S:
                    self._t_beat = now
                    self.client.heartbeat()
                if self.want_sent_fast and now - self._t_sent >= SENT_S or now - self._t_sent >= POLL_S * 4:
                    self._t_sent = now
                    self.refresh_sent()
                if self.online is False:
                    self.online = True
                    self._changed()
            except net.NoSignal as e:
                if self.online is not False:
                    print(f'[COMRAD] no signal: {e}', flush=True)
                self.online = False
                self._t_poll = now - POLL_S + 10      # try again in ~10 s
                self._changed()
            except net.ServerError as e:
                self.last_error = e.message
                print(f'[COMRAD] server: {e.status} {e.message}', flush=True)
                if e.status in (401, 403) and 'COMRADE' not in e.message:
                    self._session_check()
            except Exception as e:
                print(f'[COMRAD] service error: {e!r}', flush=True)

    def _backfill_once(self):
        s = store.settings()
        done = list(s.get('filled') or [])
        if self.me['id'] in done:
            return
        try:
            rows = self.client.sent()
        except net.ServerError:
            return
        self.chains.backfill(self.inbox, store.decoded(), rows)
        with self.lock:
            self.sent_rows = rows
        store.set_setting('filled', done + [self.me['id']])
