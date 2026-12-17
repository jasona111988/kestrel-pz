"""
Teletype storage, shared by the Teletype and SSTV programs.

  saved messages / sessions: in the albums (atlas_mini/common/albums_store.py)
  data/received.log   every received text, with time and mode
  data/settings.json  the selected text mode

The draft being written lives in memory only (SESSION), so it survives
switching between programs but not a reboot.
"""
import json
import os
import time

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
SAVED_FILE = os.path.join(DATA_DIR, 'saved.json')
RECEIVED_LOG = os.path.join(DATA_DIR, 'received.log')
SETTINGS_FILE = os.path.join(DATA_DIR, 'settings.json')
SESSIONS_FILE = os.path.join(DATA_DIR, 'sessions.json')
MAX_SESSIONS = 50

MAX_SAVED = 100

# In-memory session (lives while the app runs)
SESSION = {
    'draft': '',
    'log': [],          # [(kind, text)] kind: 'rx' / 'tx' / 'sys'
}


def _ensure():
    os.makedirs(DATA_DIR, exist_ok=True)


# Saved messages and sessions live in the albums now (albums revamp, Jase
# 2026-12-02): SAVE DRAFT / SAVE SESSION ask which album; texts saved without
# a SAVE press (texts received after SSTV, +SSTV attachments) go to TELETYPE.
# The old saved.json / sessions.json were moved into the TELETYPE album once.

try:
    from atlas_mini.common import albums_store as _albums
except ImportError:          # (stand-alone tests)
    import sys as _sys
    _sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'common'))
    import albums_store as _albums


def load_saved():
    """Saved messages from every album, newest first."""
    out = []
    for path, rec in _albums.all_texts('DRAFT'):
        if rec.get('text'):
            out.append({'text': rec['text'], 'time': rec.get('time', '')[:16],
                        'source': os.path.basename(os.path.dirname(path)), 'path': path})
    return out


def save_message(text, source='draft', album=None):
    """Save a message into an album (TELETYPE when none is given). An
    identical text already in that album is replaced, not stored twice."""
    text = (text or '').strip('\n')
    if not text.strip():
        return load_saved()
    album = album or _albums.TELETYPE
    for it in load_saved():
        if it['text'] == text and it['source'] == album:
            _albums.delete_item(it['path'])
    _albums.save_text(album, 'DRAFT', {'text': text, 'time': time.strftime('%Y-%m-%d %H:%M'),
                                       'source': source})
    return load_saved()


def delete_saved(index):
    items = load_saved()
    if 0 <= index < len(items):
        _albums.delete_item(items[index]['path'])
    return load_saved()


def log_received(text, mode, context=''):
    """Append a received text to the log file (never fails loudly)."""
    try:
        _ensure()
        with open(RECEIVED_LOG, 'a', encoding='utf-8') as f:
            tag = f" [{context}]" if context else ''
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {mode}{tag}: {text}\n")
    except Exception as e:
        print(f"[TTY] log error: {e}")


def load_settings():
    try:
        with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(settings):
    try:
        _ensure()
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(settings, f, indent=1)
    except Exception as e:
        print(f"[TTY] settings error: {e}")


def get_mode():
    from .modem import MODE_NAMES
    m = load_settings().get('mode', 'CONTESTIA')
    return m if m in MODE_NAMES else 'CONTESTIA'


def set_mode(mode):
    s = load_settings()
    s['mode'] = mode
    save_settings(s)


# ─── saved chat sessions (SAV > SAVE SESSION, MEM > SESSIONS) ───────────────

def load_sessions():
    out = []
    for path, rec in _albums.all_texts('SESSION'):
        if rec.get('log'):
            d = dict(rec)
            d['path'] = path
            d['album'] = os.path.basename(os.path.dirname(path))
            out.append(d)
    return out


def save_session(log, mode, album=None):
    """Save the whole chat log (received and sent) with a date/time stamp."""
    log = [[k, t] for k, t in log if t and t.strip()]
    if not log:
        return False
    _albums.save_text(album or _albums.TELETYPE, 'SESSION',
                      {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'mode': mode, 'log': log})
    return True


def delete_session(index):
    items = load_sessions()
    if 0 <= index < len(items):
        _albums.delete_item(items[index]['path'])
    return load_sessions()


# ─── MORE > SAVED: messages and sessions together (Jase, 2026-12-17) ───────

def saved_items(album=None):
    """Saved messages and sessions, newest first: every text album, or just
    one. Each: {'path', 'rec', 'kind' (DRAFT = a message / SESSION), 'album'}."""
    pairs = _albums.album_texts(album) if album else _albums.all_texts(None)
    out = []
    for path, rec in pairs:
        kind = rec.get('kind')
        if kind not in ('DRAFT', 'SESSION'):
            continue
        out.append({'path': path, 'rec': rec, 'kind': kind,
                    'album': os.path.basename(os.path.dirname(path))})
    return out


def move_text(path, album):
    """Move one saved message / session (and any side file with the same
    name) to another text album. The SSTV gallery is not touched.
    Returns the new path."""
    import shutil
    A = _albums
    path = str(path)
    src = os.path.dirname(path)
    if os.path.basename(src) == album:
        return path
    A.ensure_album(album, A.TEXTS)
    dest_dir = A.album_dir(album, A.TEXTS)
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    new_stem, n = stem, 2
    while os.path.exists(os.path.join(dest_dir, new_stem + ext)):
        new_stem = f"{stem}_{n}"
        n += 1
    sides = [f for f in os.listdir(src) if f != name and os.path.splitext(f)[0] == stem]
    dest = os.path.join(dest_dir, new_stem + ext)
    shutil.move(path, dest)
    for f in sides:
        shutil.move(os.path.join(src, f), os.path.join(dest_dir, new_stem + os.path.splitext(f)[1]))
    A._fsync_dir(dest_dir)
    return dest
