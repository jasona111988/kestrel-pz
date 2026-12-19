"""
What ComRad keeps on Atlas (handoff section 10), all in comrad/data/:

  account.json   user id, callsign, token, public key (never the password)
  key.der        this account's private key, PKCS#8 (mode 0600)
  chains.json    chain entries (chains.py)
  decoded.json   transmission id -> album item path it decoded to
  rx/<id>.wav    unlocked received WAVs (PLAY AGAIN)
  outbox/        transmissions waiting for a signal: <job>.wav + <job>_<n>.json
  settings.json  ComRad's own settings

Files are written to a temp name, flushed to disk and renamed, so pulling the
power right after a change can't leave an empty file (seen on the Pi once).
"""
import json
import os
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
RX = os.path.join(DATA, 'rx')
OUTBOX = os.path.join(DATA, 'outbox')
DRAFTS = os.path.join(DATA, 'drafts')

ACCOUNT = os.path.join(DATA, 'account.json')
KEY = os.path.join(DATA, 'key.der')
CHAINS = os.path.join(DATA, 'chains.json')
DECODED = os.path.join(DATA, 'decoded.json')
SETTINGS = os.path.join(DATA, 'settings.json')
NOTICE = os.path.join(DATA, 'notice.json')            # last IMPORTANT UPDATES answer
NOTICE_SEEN = os.path.join(DATA, 'notice_seen.txt')   # id DISMISSed

_lock = threading.RLock()

DEFAULTS = {
    'server': 'https://atlas.atlasradiovision.com',
    'auto_decode': 'off',          # opening a chain with NEW messages decodes the newest
    'sort': 'LATEST',              # INBOX order: LATEST / A-Z
    'split_texts': 'on',           # TEXTS and PHOTOS chains apart
    'thumbs': 'on',                # small pictures in media chains once decoded
    'notify_sound': 'on',          # sound for a new ComRad or LoRa notification (common/notify.py)
    'auto_clean': 0,               # days (0 = NEVER)
    'photo_mode': 'Robot 36',
    'text_mode': 'CONTESTIA',
    'video_color': 'B/W',          # FAST SCAN B/W or CLR
    'album': 'COMRAD',             # picture album for ComRad photos/videos (question 14.2)
    'text_album': 'COMRAD',        # text album (Teletype's text albums)
    'decode': 'mic',               # 'mic' = decode what the mic hears (Jase); 'internal' = hidden switch
    'filled': [],                  # accounts whose chains were back-filled once
}


def _ensure():
    for d in (DATA, RX, OUTBOX, DRAFTS):
        os.makedirs(d, exist_ok=True)


def write_bytes(path, data, mode=None):
    _ensure()
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)
    try:
        fd = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except (OSError, AttributeError):
        pass


def read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj, mode=None):
    write_bytes(path, json.dumps(obj, indent=1).encode('utf-8'), mode)


# ─── settings ──────────────────────────────────────────────────────────────

def settings():
    with _lock:
        s = dict(DEFAULTS)
        s.update(read_json(SETTINGS, {}))
        return s


def set_setting(key, value):
    with _lock:
        s = read_json(SETTINGS, {})
        s[key] = value
        write_json(SETTINGS, s)


# ─── account ───────────────────────────────────────────────────────────────

def load_account():
    a = read_json(ACCOUNT, None)
    if not a or not a.get('id') or not os.path.exists(KEY):
        return None
    try:
        with open(KEY, 'rb') as f:
            a['key_der'] = f.read()
    except OSError:
        return None
    return a


def save_account(user_id, callsign, token, public_key, key_der):
    with _lock:
        write_bytes(KEY, key_der, 0o600)
        write_json(ACCOUNT, {'id': user_id, 'callsign': callsign, 'token': token,
                             'public_key': public_key, 'saved': time.time()}, 0o600)


def save_token(token):
    with _lock:
        a = read_json(ACCOUNT, None)
        if a:
            a['token'] = token
            a['saved'] = time.time()
            write_json(ACCOUNT, a, 0o600)


def forget_account():
    """LOG OUT: account, key, the kept WAVs and the outbox go."""
    with _lock:
        for p in (ACCOUNT, KEY):
            try:
                os.remove(p)
            except OSError:
                pass
        for d in (RX, OUTBOX):
            for n in _listdir(d):
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass


def _listdir(d):
    try:
        return sorted(os.listdir(d))
    except OSError:
        return []


# ─── chains / decoded ──────────────────────────────────────────────────────

def load_chains(user_id):
    d = read_json(CHAINS, {})
    return list(d.get(user_id, [])) if isinstance(d, dict) else []


def save_chains(user_id, entries):
    with _lock:
        d = read_json(CHAINS, {})
        if not isinstance(d, dict):
            d = {}
        d[user_id] = entries
        write_json(CHAINS, d)


def decoded():
    d = read_json(DECODED, {})
    return d if isinstance(d, dict) else {}


def set_decoded(tx_id, item_path):
    with _lock:
        d = decoded()
        d[tx_id] = item_path
        write_json(DECODED, d)


# ─── received WAVs ─────────────────────────────────────────────────────────

def rx_path(tx_id):
    safe = ''.join(c for c in tx_id if c.isalnum())
    return os.path.join(RX, safe + '.wav')


def keep_rx(tx_id, wav_bytes):
    write_bytes(rx_path(tx_id), wav_bytes)


def has_rx(tx_id):
    return os.path.exists(rx_path(tx_id))


def drop_rx(tx_id):
    try:
        os.remove(rx_path(tx_id))
    except OSError:
        pass


# ─── outbox ────────────────────────────────────────────────────────────────

def queue(wav_bytes, recipients, meta):
    """recipients: [(user id, callsign)]; meta: kind, mode, seconds, at,
    chain keys per recipient (meta['keys'][user id]). One WAV, one JSON per
    comrade (each copy is locked for that comrade when it goes out)."""
    with _lock:
        _ensure()
        job = time.strftime('%Y%m%d_%H%M%S') + f'_{int(time.time() * 1000) % 1000:03d}'
        wav_name = job + '.wav'
        write_bytes(os.path.join(OUTBOX, wav_name), wav_bytes)
        for n, (uid, call) in enumerate(recipients):
            m = {k: v for k, v in meta.items() if k != 'keys'}
            m.update({'wav': wav_name, 'to_id': uid, 'to_call': call,
                      'key': (meta.get('keys') or {}).get(uid, '')})
            write_json(os.path.join(OUTBOX, f'{job}_{n:02d}.json'), m)
        return job


def outbox_items():
    """[(json path, meta)] oldest first."""
    out = []
    for n in _listdir(OUTBOX):
        if n.endswith('.json'):
            p = os.path.join(OUTBOX, n)
            m = read_json(p, None)
            if m:
                out.append((p, m))
    return out


def outbox_wav(meta):
    try:
        with open(os.path.join(OUTBOX, meta['wav']), 'rb') as f:
            return f.read()
    except (OSError, KeyError):
        return None


def outbox_done(json_path, meta):
    """One copy went out (or was refused for good): drop it, and the WAV
    once no copy needs it any more."""
    with _lock:
        try:
            os.remove(json_path)
        except OSError:
            pass
        wav = meta.get('wav')
        if wav and not any(m.get('wav') == wav for _, m in outbox_items()):
            try:
                os.remove(os.path.join(OUTBOX, wav))
            except OSError:
                pass


def outbox_count():
    return sum(1 for n in _listdir(OUTBOX) if n.endswith('.json'))


# ─── IMPORTANT UPDATES (notices from the server) ───────────────────────────

def load_notice():
    n = read_json(NOTICE, {})
    return n if isinstance(n, dict) else {}


def save_notice(n):
    write_json(NOTICE, n or {})


def notice_seen():
    try:
        with open(NOTICE_SEEN, 'r', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


def set_notice_seen(nid):
    write_bytes(NOTICE_SEEN, str(nid).encode('utf-8'))


def save_callsign(callsign, token):
    with _lock:
        a = read_json(ACCOUNT, None)
        if a:
            a['callsign'] = callsign
            a['token'] = token
            write_json(ACCOUNT, a, 0o600)


# ─── drafts (COMPOSE > MORE > SAVE DRAFT) ──────────────────────────────────

def save_draft(d):
    with _lock:
        name = time.strftime('%Y%m%d_%H%M%S') + '.json'
        write_json(os.path.join(DRAFTS, name), d)
        return name


def drafts():
    out = []
    for n in reversed(_listdir(DRAFTS)):
        if n.endswith('.json'):
            d = read_json(os.path.join(DRAFTS, n), None)
            if d:
                out.append((n, d))
    return out


def delete_draft(name):
    try:
        os.remove(os.path.join(DRAFTS, name))
    except OSError:
        pass
