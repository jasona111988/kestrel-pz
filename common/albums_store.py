"""
Album storage shared by SSTV and Teletype (albums revamp, Jase 2026-12-02).

Picture albums (SSTV gallery): folders in sstv/gallery/images/<ALBUM>/ with
  pictures  *.png / *.jpg / *.bmp   (+ <stem>.txt = text sent with it,
                                       + cached TX audio in gallery/audio/<ALBUM>/<stem>_*.wav)
  flickers  *.gif                    (FAST SCAN clips, + <stem>.wav = their sound)
Text albums (Teletype, kept apart from the pictures, Jase 2026-12-02):
  folders in teletype/data/albums/<ALBUM>/ with
  texts     *.tty                    (JSON {kind DRAFT|SESSION, ...})
Functions take root=IMAGES (default) or root=TEXTS.

No pygame here: Teletype's store uses it too.
"""
import json
import os
import re
import shutil
import time

BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sstv', 'gallery')
IMAGES = os.path.join(BASE, 'images')
AUDIO = os.path.join(BASE, 'audio')
THUMBS = os.path.join(BASE, '.thumbs')
CLIPS_OLD = os.path.join(BASE, 'clips')          # the old CLIPS gallery (moved into albums)
META = os.path.join(BASE, 'albums.json')
SENT_FILE = os.path.join(BASE, 'sent.json')
TEXTS = os.path.join(os.path.dirname(BASE), '..', 'teletype', 'data', 'albums')
TEXTS = os.path.normpath(TEXTS)

FLICKERS = 'FLICKERS'                # old CLIPS gallery content lands here
SENT_FLICKERS = 'SENT FLICKERS'      # sent clips are kept here automatically
TELETYPE = 'TELETYPE'                # Teletype texts saved without asking (auto saves)

PIC_EXT = ('.png', '.jpg', '.jpeg', '.bmp')
FLICK_EXT = ('.gif',)
TEXT_EXT = ('.tty',)


# ─── small file helpers ─────────────────────────────────────────────────────

def _fsync_dir(d):
    try:
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except (OSError, AttributeError):
        pass


def write_bytes(path, data):
    """Write so a power cut can't leave an empty file (Atlas gets switched off)."""
    path = str(path)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(os.path.dirname(os.path.abspath(path)))


def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_bytes(path, json.dumps(obj, indent=1).encode('utf-8'))


def kind_of(path):
    ext = os.path.splitext(str(path))[1].lower()
    if ext in PIC_EXT:
        return 'pic'
    if ext in FLICK_EXT:
        return 'flick'
    if ext in TEXT_EXT:
        return 'text'
    return None


# ─── albums ────────────────────────────────────────────────────────────────

def album_dir(name, root=IMAGES):
    return os.path.join(root, name)


def list_albums(root=IMAGES):
    migrate()
    try:
        names = [d for d in os.listdir(root) if os.path.isdir(album_dir(d, root)) and not d.startswith('.')]
    except OSError:
        names = []
    return sorted(names)


def next_album_name(existing=None, root=IMAGES):
    existing = set(existing if existing is not None else list_albums(root))
    i = 1
    while f"ALBUM {i:02d}" in existing:
        i += 1
    return f"ALBUM {i:02d}"


def create_album(name=None, root=IMAGES):
    name = name or next_album_name(root=root)
    os.makedirs(album_dir(name, root), exist_ok=True)
    if root == IMAGES:
        os.makedirs(os.path.join(AUDIO, name), exist_ok=True)
    return name


def ensure_album(name, root=IMAGES):
    if not os.path.isdir(album_dir(name, root)):
        create_album(name, root)
    return name


def delete_album(name, root=IMAGES):
    if root != IMAGES:
        shutil.rmtree(album_dir(name, root), ignore_errors=True)
    else:
        for d in (album_dir(name), os.path.join(AUDIO, name), os.path.join(THUMBS, name)):
            if os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)
        reg = load_sent()
        keep = {k for k in reg if not k.startswith(name + '/')}
        if keep != reg:
            _write_json(SENT_FILE, sorted(keep))
    if last_used(root) == name:
        _meta_set(_last_key(root), None)


def clean_name(text):
    """Album name from typed text: capitals, no path characters, 16 max."""
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', (text or '').upper()).strip(' .')
    return re.sub(r'\s+', ' ', t)[:16].strip()


def rename_album(old, new, root=IMAGES):
    """Returns the new name, or None if it can't be used (empty / taken)."""
    new = clean_name(new)
    if not new or new == old:
        return None if not new else old
    if os.path.exists(album_dir(new, root)):
        return None
    os.rename(album_dir(old, root), album_dir(new, root))   # the album itself (must work)
    if root != IMAGES:
        if last_used(root) == old:
            _meta_set(_last_key(root), new)
        return new
    for root in (AUDIO, THUMBS):                        # cached TX audio / thumbnails
        src = os.path.join(root, old)
        if os.path.isdir(src):
            try:
                os.rename(src, os.path.join(root, new))
            except OSError:
                if root == THUMBS:
                    shutil.rmtree(src, ignore_errors=True)    # (made again when needed)
                else:
                    shutil.copytree(src, os.path.join(root, new), dirs_exist_ok=True)
                    shutil.rmtree(src, ignore_errors=True)
    reg = load_sent()
    moved = {(new + k[len(old):]) if k.startswith(old + '/') else k for k in reg}
    if moved != reg:
        _write_json(SENT_FILE, sorted(moved))
    if last_used() == old:
        _meta_set('last', new)
    _fsync_dir(IMAGES)
    return new


def items(name, root=IMAGES):
    """Paths of the album's items, newest first. Empty files (a power cut
    during a save) are left out. Picture albums: pictures + flickers only;
    text albums: Teletype texts only."""
    d = album_dir(name, root)
    want = ('text',) if root == TEXTS else ('pic', 'flick')
    out = []
    try:
        for fn in os.listdir(d):
            p = os.path.join(d, fn)
            if kind_of(p) not in want or not os.path.isfile(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_size > 0:
                out.append((st.st_mtime, fn, p))
    except OSError:
        pass
    out.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [p for _, _, p in out]


def cover(name):
    """Newest picture or flicker of an album (texts have no picture), or None."""
    for p in items(name):
        if kind_of(p) in ('pic', 'flick'):
            return p
    return None


# ─── last used album (SAVE TO starts on it) ────────────────────────────────

def _meta():
    m = _read_json(META, {})
    return m if isinstance(m, dict) else {}


def _meta_set(key, value):
    m = _meta()
    m[key] = value
    _write_json(META, m)


def _last_key(root):
    return 'last_text' if root == TEXTS else 'last'


def last_used(root=IMAGES):
    return _meta().get(_last_key(root))


def set_last_used(name, root=IMAGES):
    if name and name != last_used(root):
        _meta_set(_last_key(root), name)


# ─── flicker sound in the albums: on / off (Jase, 2026-12-03) ─────────────

def sound_on():
    """ON unless turned off; the choice is kept in albums.json."""
    return bool(_meta().get('sound', True))


def set_sound(on):
    _meta_set('sound', bool(on))


# ─── text preview on pictures: on / off (Jase, 2026-12-05) ──────────────

def text_preview_on():
    """ON unless turned off; kept in albums.json."""
    return bool(_meta().get('text_preview', True))


def set_text_preview(on):
    _meta_set('text_preview', bool(on))


# ─── SENT / RECEIVED ───────────────────────────────────────────────────────

def load_sent():
    data = _read_json(SENT_FILE, [])
    return set(data) if isinstance(data, list) else set()


def mark_sent(album, filename):
    reg = load_sent()
    key = f"{album}/{filename}"
    if key not in reg:
        reg.add(key)
        _write_json(SENT_FILE, sorted(reg))


def is_received(path):
    n = os.path.basename(str(path))
    return n.lower().startswith('rx_') or n.startswith('clip_RCVD_')


def is_sent(path, reg=None):
    n = os.path.basename(str(path))
    if n.startswith('clip_SENT_'):
        return True
    if kind_of(path) != 'pic':
        return False
    album = os.path.basename(os.path.dirname(str(path)))
    reg = load_sent() if reg is None else reg
    if f"{album}/{n}" in reg:
        return True
    stem = os.path.splitext(n)[0]
    a = os.path.join(AUDIO, album)
    try:
        return any(f.startswith(stem + '_') and f.endswith('.wav') for f in os.listdir(a))
    except OSError:
        return False


def apply_filter(paths, f):
    if f == 'RECEIVED':
        return [p for p in paths if is_received(p)]
    if f == 'SENT':
        reg = load_sent()
        return [p for p in paths if is_sent(p, reg)]
    return list(paths)


# ─── one item: its side files, delete, move ────────────────────────────────

def side_files(path):
    """Files that belong to an item (moved/deleted with it)."""
    path = str(path)
    stem, _ = os.path.splitext(path)
    k = kind_of(path)
    out = []
    if k in ('pic', 'flick'):
        side = stem + ('.txt' if k == 'pic' else '.wav')
        if os.path.isfile(side):
            out.append(side)
    if k == 'pic':
        album = os.path.basename(os.path.dirname(path))
        base = os.path.basename(stem)
        a = os.path.join(AUDIO, album)
        try:
            out += [os.path.join(a, f) for f in os.listdir(a)
                    if f.startswith(base + '_') and f.endswith('.wav')]
        except OSError:
            pass
    return out


def _drop_thumb(path):
    album = os.path.basename(os.path.dirname(str(path)))
    t = os.path.join(THUMBS, album, os.path.basename(str(path)) + '.png')
    try:
        os.remove(t)
    except OSError:
        pass


def delete_item(path):
    path = str(path)
    for f in side_files(path) + [path]:
        try:
            os.remove(f)
        except OSError:
            pass
    _drop_thumb(path)
    album = os.path.basename(os.path.dirname(path))
    reg = load_sent()
    key = f"{album}/{os.path.basename(path)}"
    if key in reg:
        reg.discard(key)
        _write_json(SENT_FILE, sorted(reg))


def move_item(path, dest_album):
    """Move an item (and its side files) to another album. Returns the new path."""
    path = str(path)
    src_album = os.path.basename(os.path.dirname(path))
    if src_album == dest_album:
        return path
    ensure_album(dest_album)
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    new_stem, n = stem, 2
    while os.path.exists(os.path.join(album_dir(dest_album), new_stem + ext)):
        new_stem = f"{stem}_{n}"
        n += 1
    sides = side_files(path)
    dest = os.path.join(album_dir(dest_album), new_stem + ext)
    shutil.move(path, dest)
    for s in sides:
        base = os.path.basename(s)
        if os.path.dirname(s) == os.path.dirname(path):        # .txt / .wav beside it
            shutil.move(s, os.path.join(album_dir(dest_album), new_stem + base[len(stem):]))
        else:                                                    # cached TX audio
            d = os.path.join(AUDIO, dest_album)
            os.makedirs(d, exist_ok=True)
            shutil.move(s, os.path.join(d, new_stem + base[len(stem):]))
    _drop_thumb(path)
    reg = load_sent()
    key = f"{src_album}/{name}"
    if key in reg:
        reg.discard(key)
        reg.add(f"{dest_album}/{new_stem + ext}")
        _write_json(SENT_FILE, sorted(reg))
    _fsync_dir(album_dir(dest_album))
    return dest


# ─── Teletype texts ────────────────────────────────────────────────────────

def save_text(album, kind, data):
    """kind DRAFT (a message) or SESSION (a whole chat). Returns the path."""
    ensure_album(album, TEXTS)
    ts = time.strftime('%Y%m%d_%H%M%S')
    path = os.path.join(album_dir(album, TEXTS), f"txt_{kind}_{ts}.tty")
    n = 2
    while os.path.exists(path):
        path = os.path.join(album_dir(album, TEXTS), f"txt_{kind}_{ts}_{n}.tty")
        n += 1
    rec = dict(data)
    rec['kind'] = kind
    rec.setdefault('time', time.strftime('%Y-%m-%d %H:%M:%S'))
    write_bytes(path, json.dumps(rec, indent=1).encode('utf-8'))
    return path


def read_text(path):
    d = _read_json(str(path), {})
    return d if isinstance(d, dict) else {}


def text_of(rec):
    """Plain text of a Teletype item (a session: '> ' marks sent lines)."""
    if rec.get('kind') == 'SESSION':
        return '\n'.join(('> ' if k == 'tx' else '') + t for k, t in rec.get('log', []))
    return rec.get('text', '')


def album_texts(album):
    """(path, record) of one text album, newest first."""
    out = [(p, read_text(p)) for p in items(album, TEXTS)]
    out.sort(key=lambda pr: (pr[1].get('time', ''), os.path.getmtime(pr[0])), reverse=True)
    return out


def all_texts(kind):
    """(path, record) of every Teletype item of that kind in every album, newest first."""
    out = []
    for a in list_albums(TEXTS):
        for p in items(a, TEXTS):
            r = read_text(p)
            if kind is None or r.get('kind') == kind:
                out.append((p, r))
    out.sort(key=lambda pr: (pr[1].get('time', ''), os.path.getmtime(pr[0])), reverse=True)
    return out


# ─── one-time move of the old places into albums ───────────────────────────

_migrated = False


def migrate():
    """Old CLIPS gallery -> FLICKERS / SENT FLICKERS albums; Teletype's
    saved.json / sessions.json -> TELETYPE album. Runs once."""
    global _migrated
    if _migrated:
        return
    _migrated = True
    os.makedirs(IMAGES, exist_ok=True)
    os.makedirs(TEXTS, exist_ok=True)
    m = _meta()
    if m.get('migrated'):
        _migrate_texts_out()
        return
    try:
        if os.path.isdir(CLIPS_OLD):
            for fn in sorted(os.listdir(CLIPS_OLD)):
                p = os.path.join(CLIPS_OLD, fn)
                if not fn.endswith('.gif') or os.path.getsize(p) == 0:
                    continue
                dest = SENT_FLICKERS if fn.startswith('clip_SENT_') else FLICKERS
                ensure_album(dest)
                shutil.move(p, os.path.join(album_dir(dest), fn))
                snd = p[:-4] + '.wav'
                if os.path.isfile(snd) and os.path.getsize(snd) > 0:
                    shutil.move(snd, os.path.join(album_dir(dest), fn[:-4] + '.wav'))
        tty = os.path.join(os.path.dirname(BASE), '..', 'teletype', 'data')
        tty = os.path.normpath(tty)
        saved = _read_json(os.path.join(tty, 'saved.json'), [])
        sess = _read_json(os.path.join(tty, 'sessions.json'), [])
        for it in reversed(saved if isinstance(saved, list) else []):
            if isinstance(it, dict) and it.get('text'):
                save_text(TELETYPE, 'DRAFT', it)
        for it in reversed(sess if isinstance(sess, list) else []):
            if isinstance(it, dict) and it.get('log'):
                save_text(TELETYPE, 'SESSION', it)
        for fn in ('saved.json', 'sessions.json'):
            p = os.path.join(tty, fn)
            if os.path.isfile(p):
                os.replace(p, p + '.moved_to_albums')
    except Exception as e:
        print(f"[ALBUMS] migrate error: {e}")
    m = _meta()
    m['migrated'] = 1
    _write_json(META, m)
    print("[ALBUMS] old CLIPS + Teletype saves moved into albums")
    _migrate_texts_out()


def _migrate_texts_out():
    """Texts never belong in the picture gallery (Jase, 2026-12-02): move any
    .tty out of the picture albums into the Teletype text album of the same
    name; a picture album left empty that only held texts goes."""
    try:
        for a in os.listdir(IMAGES):
            d = album_dir(a)
            if not os.path.isdir(d):
                continue
            moved = 0
            for fn in os.listdir(d):
                if fn.endswith('.tty'):
                    ensure_album(a, TEXTS)
                    shutil.move(os.path.join(d, fn), os.path.join(album_dir(a, TEXTS), fn))
                    moved += 1
            if moved:
                print(f"[ALBUMS] {moved} texts moved from picture album {a} to Teletype")
                if not os.listdir(d):
                    delete_album(a)
    except Exception as e:
        print(f"[ALBUMS] text move error: {e}")
