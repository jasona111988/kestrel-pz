"""
INBOX chains (handoff section 8, a port of the phone's src/app/chains.ts).

Every message with one comrade, sent and received, oldest first. Kept on
Atlas only (no backup). Each entry is a dict:
  key        'out:<ms>-<n>' / 'out:srv:<id>' or 'in:<transmission id>'
  dir        'in' | 'out'
  peer_id, peer_call
  kind       'picture' | 'video' | 'text'   (server words; the screen says PHOTO)
  at         ms
  item       album file it is kept as (photo / video / text record), or ''
  text       a text, or the text that came with a photo
  tx_id      received: the INBOX transmission id
  fresh      received but not decoded yet (from the server inbox)
  heard      received: decoded at least once
  failed     sent: the server refused it (drawn struck through)
  queued     sent: still waiting in the outbox (pulses)
"""
import threading
import time

from . import store

CAP = ' CAP'                    # a video's own text: its mode ends in ' CAP' (Jase 2026-12-17)


def is_caption(e):
    return e.get('kind') == 'text' and str(e.get('mode') or '').upper().endswith(CAP)


def now_ms():
    return int(time.time() * 1000)


def parse_time(s):
    """PocketBase '2026-12-16 21:04:05.123Z' -> ms."""
    if not s:
        return 0
    try:
        import calendar
        s = s.replace('T', ' ').rstrip('Z')
        main, _, frac = s.partition('.')
        t = time.strptime(main, '%Y-%m-%d %H:%M:%S')
        ms = int((frac + '000')[:3]) if frac else 0
        return calendar.timegm(t) * 1000 + ms
    except Exception:
        return 0


class Chains:
    def __init__(self, user_id):
        self.user_id = user_id
        self._lock = threading.RLock()
        self._n = 0
        self.entries = store.load_chains(user_id)

    def _save(self):
        store.save_chains(self.user_id, self.entries)

    # ── logging ──
    def log_out(self, peer_id, peer_call, kind, text='', item='', at=None, queued=False, mode=''):
        with self._lock:
            self._n += 1
            e = {'key': f'out:{now_ms()}-{self._n}', 'dir': 'out', 'peer_id': peer_id,
                 'peer_call': peer_call, 'kind': kind, 'at': at or now_ms(), 'item': item,
                 'text': text, 'queued': queued, 'failed': False, 'mode': mode}
            self.entries.append(e)
            self._save()
            return e['key']

    def log_in(self, tx, item='', text=''):
        """A received message was decoded: it joins (or updates) its chain."""
        with self._lock:
            key = 'in:' + tx['id']
            old = next((e for e in self.entries if e['key'] == key), {})
            pid, pcall = peer_of(tx)
            e = {'key': key, 'dir': 'in', 'peer_id': pid, 'peer_call': pcall,
                 'from_call': tx.get('sender_callsign', ''),
                 'kind': tx['kind'], 'at': parse_time(tx.get('created')) or old.get('at') or now_ms(),
                 'item': item or old.get('item', ''), 'text': text or old.get('text', ''),
                 'tx_id': tx['id'], 'heard': True, 'mode': tx.get('mode', '')}
            self.entries = [x for x in self.entries if x['key'] != key] + [e]
            self._save()
            return key

    def update(self, key, **kw):
        with self._lock:
            for e in self.entries:
                if e['key'] == key:
                    e.update(kw)
                    self._save()
                    return e
        return None

    def forget(self, keys):
        ks = set(keys)
        with self._lock:
            self.entries = [e for e in self.entries if e['key'] not in ks]
            self._save()

    def prune(self, days):
        """AUTO CLEAN: chain lines older than so many days go (albums keep their copies)."""
        if not days:
            return
        cut = now_ms() - int(days) * 86_400_000
        with self._lock:
            if any(e['at'] < cut for e in self.entries):
                self.entries = [e for e in self.entries if e['at'] >= cut]
                self._save()

    # ── grouping ──
    def build(self, inbox, decoded, split=True, combine=()):
        """{chain key: [entries oldest first]}; chain key = '<peer id>|texts|photos|all'.
        Messages still in the server inbox and not decoded yet show as fresh."""
        with self._lock:
            lst = [dict(e) for e in self.entries]
        have = {e['key'] for e in lst}
        for t in inbox:
            key = 'in:' + t['id']
            if key in have:
                continue
            item = decoded.get(t['id'])
            pid, pcall = peer_of(t)
            lst.append({'key': key, 'dir': 'in', 'peer_id': pid, 'from_call': t.get('sender_callsign', ''),
                        'peer_call': pcall, 'kind': t['kind'],
                        'at': parse_time(t.get('created')), 'item': item or '', 'text': '',
                        'tx_id': t['id'], 'fresh': item is None, 'heard': bool(t.get('heard')),
                        'mode': t.get('mode', ''), 'has_file': bool(t.get('file'))})
        peers = {}
        for e in lst:
            peers.setdefault(e['peer_id'], []).append(e)
        out = {}
        for peer, es in peers.items():
            es.sort(key=lambda e: e['at'])
            for e in es:
                # each comrade: TEXTS (chat) and PHOTOS (photos, videos and a
                # video's own text, mode '... CAP'); no time window any more
                media = e['kind'] != 'text' or is_caption(e)
                if peer in combine:
                    media = True      # a COMBINED group: everything in its MEDIA chain
                k = f"{peer}|{'all' if not split else 'photos' if media else 'texts'}"
                out.setdefault(k, []).append(e)
        return out

    # ── once per account on this Atlas: what happened before chains were kept ──
    def backfill(self, inbox, decoded, sent_rows):
        with self._lock:
            have = {e['key'] for e in self.entries}
            for t in inbox:
                item = decoded.get(t['id'])
                if item is None or ('in:' + t['id']) in have:
                    continue
                self.entries.append({'key': 'in:' + t['id'], 'dir': 'in', 'peer_id': t['sender'],
                                     'peer_call': t.get('sender_callsign', ''), 'kind': t['kind'],
                                     'at': parse_time(t.get('created')), 'item': item, 'text': '',
                                     'tx_id': t['id'], 'heard': True})
            for r in sent_rows:
                key = 'out:srv:' + r['id']
                at = parse_time(r.get('created'))
                if key in have:
                    continue
                if any(e['dir'] == 'out' and e['peer_id'] == r['recipient'] and e['kind'] == r['kind']
                       and abs((e.get('sent_at') or e['at']) - at) < 120_000 for e in self.entries):
                    continue
                self.entries.append({'key': key, 'dir': 'out', 'peer_id': r['recipient'],
                                     'peer_call': r.get('recipient_callsign', ''), 'kind': r['kind'],
                                     'at': at, 'item': '', 'text': ''})
            self._save()


def peer_of(t):
    """(peer id, peer name) of an inbox row: a group's rows belong to the
    group ('g:<id>'), the sender is kept per line (from_call)."""
    if t.get('grp'):
        return 'g:' + t['grp'], t.get('grp_name', '')
    return t['sender'], t.get('sender_callsign', '')


def is_group(peer_id):
    return str(peer_id).startswith('g:')


def chain_of(key):
    peer, _, kind = key.rpartition('|')
    return peer, kind


MATCH_MS = 120_000


def _nearest(e, rows, same):
    """The server row of one of my lines: nearest in time, within 2 minutes.
    sent_at = when it really went out (it may have waited for signal)."""
    t = e.get('sent_at') or e['at']
    best, gap = None, MATCH_MS
    for r in rows:
        if r.get('kind') != e['kind'] or not same(r):
            continue
        d = abs((r.get('_at') or parse_time(r.get('created'))) - t)
        if d < gap:
            best, gap = r, d
    return best


def sent_state(e, sent_rows):
    """'pulse' (waiting for SEEN or still queued), 'solid', or 'failed' for one of my lines."""
    if e.get('failed'):
        return 'failed'
    if e.get('queued'):
        return 'pulse'
    r = _nearest(e, sent_rows, lambda r: r.get('recipient') == e['peer_id'])
    return 'pulse' if r and r.get('marks') and not r.get('seen') else 'solid'


def group_state(e, gsent, counted):
    """(state, count) of a line I sent to a group. Pulses until one member has
    decoded it. counted = a BROADCAST group I created: then the number of
    members who decoded it (never who); 0 = no box."""
    if e.get('failed'):
        return 'failed', 0
    if e.get('queued'):
        return 'pulse', 0
    gid = str(e['peer_id'])[2:]
    r = _nearest(e, gsent.get('sends') or [], lambda r: r.get('grp') == gid)
    if not r or not gsent.get('marks'):
        return 'solid', 0
    heard = int(r.get('heard') or 0)
    if not heard:
        return 'pulse', 0
    return 'solid', heard if counted else 0
