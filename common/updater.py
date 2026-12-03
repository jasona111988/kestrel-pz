"""
Software update for Atlas (Settings > UPDATE), Jase 2026-12-03.

Manual only: nothing is checked or downloaded until CHECK FOR UPDATES or
UPDATE FROM USB is chosen.

  * Wi-Fi: asks GitHub for the newest *release* of the public repo named in
    REPO below (not every commit) and downloads its source archive. No key is
    needed (Jase made the repo public, 2026-12-03). A key file is still used
    if one is ever put at ~/.config/atlas/update_token (e.g. repo made private
    again), but nothing needs one.
  * USB stick: the same archive ("Source code (tar.gz)" or ".zip" from the
    GitHub release page) copied onto a stick.

Install: unpack -> check every .py compiles -> back up every file that will
change (plus a list of new files) -> copy the new files in -> mark the update
"pending" -> restart Atlas.

Auto-rollback lives in ~/atlas_start.sh (outside the code folder, so a bad
release can't break it): while an update is pending it counts start attempts;
after 3 failed starts it copies the backup back. A started-but-stuck Atlas is
killed by the same script's watchdog so it counts as a failed start. Atlas
marks the update good (confirm()) once its main loop has run 20 s.

User data (pictures, saves, chat history, settings) is never touched.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

# The ONE place the GitHub repo is named. If the repo is renamed, change this
# line and publish a release; GitHub also redirects the old name for a while.
REPO = 'jasona111988/kestrel-pz'      # was atlas-mini (renamed 2026-12-03)
REPO_NAME = REPO.split('/')[-1]
API_BASE = os.environ.get('ATLAS_UPDATE_API', 'https://api.github.com')

APP_DIR = os.environ.get('ATLAS_APP_DIR') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.path.expanduser('~')
STATE_DIR = os.environ.get('ATLAS_UPDATE_DIR', os.path.join(HOME, '.atlas_update'))
TOKEN_FILES = [os.path.join(HOME, '.config', 'atlas', 'update_token'),
               '/etc/atlas/update_token']
USB_MOUNT = '/mnt/atlas_usb'

INSTALLED = os.path.join(STATE_DIR, 'installed.json')   # {tag, time, source}
PENDING = os.path.join(STATE_DIR, 'pending')            # json, while unconfirmed
ATTEMPTS = os.path.join(STATE_DIR, 'attempts')          # written by atlas_start.sh
STARTED = os.path.join(STATE_DIR, 'started')            # this attempt reached the screen
ROLLED_BACK = os.path.join(STATE_DIR, 'rolled_back')    # written by atlas_start.sh
RESULT = os.path.join(STATE_DIR, 'result.json')         # last outcome, shown once
BACKUP = os.path.join(STATE_DIR, 'backup')              # files/, added.txt, info.json
WORK = os.path.join(STATE_DIR, 'work')                  # download + unpack

# Never written by an update, even if a release ever contained them
PROTECT_PREFIXES = ('sstv/gallery/', 'teletype/data/', 'comm_terminal/data/',
                    'config/master.json', 'intro/cache/', 'comm_terminal/lora/ring_cache/')
SKIP_PARTS = ('__pycache__', '.git')

CONFIRM_AFTER_S = 20.0


class UpdateError(Exception):
    """Short, screen-ready message (upper case, fits the round screen)."""


# ─── small helpers ──────────────────────────────────────────────────────────

def _read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _sync():
    try:
        os.sync()
    except Exception:
        pass


def norm_tag(tag):
    """'v1.2', 'V1.2', '1.2' all compare equal."""
    t = str(tag or '').strip()
    return t[1:] if t[:1] in ('v', 'V') else t


def show_tag(tag):
    """How a version is written on screen: V1.2 (DEV when unknown)."""
    t = norm_tag(tag)
    return ('V' + t).upper()[:12] if t else 'DEV'


def installed_tag():
    return (_read_json(INSTALLED, {}) or {}).get('tag')


def has_backup():
    info = _read_json(os.path.join(BACKUP, 'info.json'))
    return bool(info) and os.path.isdir(os.path.join(BACKUP, 'files'))


def backup_tag():
    return (_read_json(os.path.join(BACKUP, 'info.json'), {}) or {}).get('tag')


def _token():
    tok = os.environ.get('ATLAS_UPDATE_TOKEN', '').strip()
    if tok:
        return tok
    for p in TOKEN_FILES:
        try:
            with open(p) as f:
                tok = f.read().strip()
            if tok:
                return tok
        except OSError:
            pass
    return None


def under_systemd():
    return bool(os.environ.get('INVOCATION_ID'))


# ─── start-up bookkeeping (called from main.py) ─────────────────────────────

def note_boot():
    """At start: turn a rollback done by atlas_start.sh into a result the
    UPDATE screen shows once."""
    try:
        if os.path.exists(ROLLED_BACK):
            info = _read_json(ROLLED_BACK, {}) or {}
            _write_json(RESULT, {'kind': 'rolled_back', 'tag': info.get('tag'),
                                 'from': info.get('from'), 'time': time.time()})
            os.remove(ROLLED_BACK)
            prev = info.get('from')
            _write_json(INSTALLED, {'tag': prev, 'time': time.time(), 'source': 'rollback'})
            _sync()
            print(f"[update] {info.get('tag')} failed to start, previous version restored", flush=True)
    except Exception as e:
        print(f"[update] note_boot: {e}", flush=True)


def mark_started():
    """The display is up (called just before the intro). Tells the watchdog in
    atlas_start.sh that this start got past loading the code."""
    if os.path.exists(PENDING):
        try:
            open(STARTED, 'w').close()
        except Exception:
            pass


def pending():
    return os.path.exists(PENDING)


def confirm():
    """The new version has run fine for CONFIRM_AFTER_S: keep it."""
    if not os.path.exists(PENDING):
        return
    try:
        info = _read_json(PENDING, {}) or {}
        _write_json(INSTALLED, {'tag': info.get('tag'), 'time': time.time(),
                                'source': info.get('source', '?')})
        _write_json(RESULT, {'kind': 'updated', 'tag': info.get('tag'),
                             'from': info.get('from'), 'time': time.time()})
        for p in (PENDING, ATTEMPTS, STARTED):
            try:
                os.remove(p)
            except OSError:
                pass
        _sync()
        print(f"[update] {info.get('tag')} confirmed", flush=True)
    except Exception as e:
        print(f"[update] confirm: {e}", flush=True)


def take_result():
    """Last outcome ('updated' / 'rolled_back'), once; None after that."""
    r = _read_json(RESULT)
    if r:
        try:
            os.remove(RESULT)
        except OSError:
            pass
    return r


# ─── radio busy check ───────────────────────────────────────────────────────

def radio_busy(shared_state=None):
    """Never update while receiving or sending. SSTV / Teletype can't run
    while Settings is open, but check anyway: their audio processes, and the
    mesh radio in the middle of a send."""
    mesh = (shared_state or {}).get('mesh_service')
    if mesh is not None and getattr(mesh, '_pending_ack_id', None) is not None:
        return 'MESH SENDING'
    try:
        out = subprocess.run(['pgrep', '-u', str(os.getuid()), '-x', 'arecord|aplay'],
                             capture_output=True, text=True, timeout=3).stdout.split()
        if out:
            return 'AUDIO IN USE'
    except Exception:
        pass
    return None


# ─── finding an update ──────────────────────────────────────────────────────

def _headers():
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'atlas-updater'}
    token = _token()             # optional: only if the repo is ever private
    if token:
        h['Authorization'] = f'Bearer {token}'
    return h


def _api(path, timeout=15):
    req = urllib.request.Request(API_BASE + path, headers=_headers())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def check_online():
    """Newest GitHub release -> {'tag', 'name', 'url', 'source':'wifi', 'newer'}."""
    from . import netinfo
    if not netinfo.ip_address():
        raise UpdateError('NO WI-FI')
    try:
        rel = _api(f'/repos/{REPO}/releases/latest')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError('NO RELEASES YET')
        if e.code in (403, 429):
            raise UpdateError('GITHUB BUSY - TRY LATER')
        if e.code == 401:
            raise UpdateError('UPDATE KEY REFUSED')
        raise UpdateError(f'GITHUB ERROR {e.code}')
    except urllib.error.URLError as e:
        reason = str(getattr(e, 'reason', e)).lower()
        if 'certificate' in reason:
            raise UpdateError('CLOCK NOT SET')
        raise UpdateError('NO INTERNET')
    except Exception:
        raise UpdateError('NO INTERNET')
    tag = rel.get('tag_name') or ''
    url = rel.get('tarball_url') or f'{API_BASE}/repos/{REPO}/tarball/{tag}'
    cur = installed_tag()
    return {'tag': tag, 'name': rel.get('name') or tag, 'url': url, 'source': 'wifi',
            'newer': norm_tag(tag) != norm_tag(cur)}


def _usb_partitions():
    """USB disk partitions with a filesystem: [(device, mountpoint or None)]."""
    try:
        out = subprocess.run(['lsblk', '-J', '-p', '-o', 'NAME,TRAN,FSTYPE,MOUNTPOINT,TYPE'],
                             capture_output=True, text=True, timeout=8).stdout
        data = json.loads(out or '{}')
    except Exception:
        return []
    parts = []

    def walk(devs, usb):
        for d in devs or []:
            is_usb = usb or d.get('tran') == 'usb'
            if is_usb and d.get('fstype') and d.get('type') in ('part', 'disk'):
                parts.append((d['name'], d.get('mountpoint')))
            walk(d.get('children'), is_usb)
    walk(data.get('blockdevices'), False)
    return parts


def _is_update_name(name):
    n = name.lower()
    return ('atlas' in n or REPO_NAME.lower() in n) and (n.endswith('.tar.gz') or n.endswith('.tgz') or n.endswith('.zip'))


def _tag_from_name(name):
    n = os.path.basename(name)
    for ext in ('.tar.gz', '.tgz', '.zip'):
        if n.lower().endswith(ext):
            n = n[:-len(ext)]
    for pre in (REPO_NAME.lower() + '-', 'atlas-mini-', 'atlas_mini-', 'atlas-mini_', 'atlas_mini_'):
        if n.lower().startswith(pre):
            return n[len(pre):]
    return n


def check_usb():
    """Look for an update file on a USB stick. Copies it off the stick (so the
    stick can be pulled) -> {'tag', 'name', 'path', 'source':'usb', 'newer'}."""
    found = None
    mounted_here = []
    try:
        for dev, mnt in _usb_partitions():
            if not mnt:
                mnt = USB_MOUNT
                subprocess.run(['sudo', '-n', 'mkdir', '-p', mnt], timeout=5)
                r = subprocess.run(['sudo', '-n', 'mount', '-o', f'ro,uid={os.getuid()}', dev, mnt],
                                   capture_output=True, timeout=15)
                if r.returncode != 0:
                    r = subprocess.run(['sudo', '-n', 'mount', '-o', 'ro', dev, mnt],
                                       capture_output=True, timeout=15)
                if r.returncode != 0:
                    continue
                mounted_here.append(mnt)
            cands = []
            for root, dirs, files in os.walk(mnt):
                if root.count(os.sep) - mnt.count(os.sep) >= 2:
                    dirs[:] = []
                dirs[:] = [d for d in dirs if not d.startswith('.') and d != 'System Volume Information']
                for f in files:
                    if _is_update_name(f) and not f.startswith('._'):
                        p = os.path.join(root, f)
                        cands.append((os.path.getmtime(p), p))
            if cands:
                cands.sort()
                src = cands[-1][1]                   # newest file on the stick
                os.makedirs(WORK, exist_ok=True)
                ext = '.zip' if src.lower().endswith('.zip') else '.tar.gz'
                dst = os.path.join(WORK, 'usb' + ext)
                shutil.copyfile(src, dst)
                name = os.path.basename(src)
                found = {'tag': _tag_from_name(name), 'name': name, 'path': dst, 'source': 'usb'}
                break
            if mounted_here and mounted_here[-1] == mnt:
                subprocess.run(['sudo', '-n', 'umount', mnt], timeout=15)
                mounted_here.pop()
    finally:
        for mnt in mounted_here:
            subprocess.run(['sudo', '-n', 'umount', mnt], timeout=15)
    if found is None:
        if not _usb_partitions():
            raise UpdateError('NO USB STICK')
        raise UpdateError('NO UPDATE FILE ON USB')
    found['newer'] = norm_tag(found['tag']) != norm_tag(installed_tag())
    return found


# ─── installing ─────────────────────────────────────────────────────────────

def _download(url, dst, progress):
    req = urllib.request.Request(url, headers=_headers())
    got = 0
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(dst, 'wb') as f:
            total = int(r.headers.get('Content-Length') or 0)
            while True:
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                progress('DOWNLOADING', got / total if total else None, got)
    except urllib.error.HTTPError as e:
        raise UpdateError(f'DOWNLOAD FAILED {e.code}')
    except Exception:
        raise UpdateError('DOWNLOAD FAILED')
    if got < 1000:
        raise UpdateError('DOWNLOAD FAILED')


def _unpack(archive, dest, progress):
    """Unpack and return the folder that holds the program (main.py etc.)."""
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)
    try:
        if archive.lower().endswith('.zip'):
            with zipfile.ZipFile(archive) as z:
                for m in z.namelist():
                    p = os.path.normpath(m)
                    if p.startswith('..') or os.path.isabs(p):
                        raise UpdateError('BAD UPDATE FILE')
                z.extractall(dest)
        else:
            with tarfile.open(archive, 'r:*') as t:
                try:
                    t.extractall(dest, filter='data')
                except TypeError:            # Python without extraction filters
                    for m in t.getmembers():
                        p = os.path.normpath(m.name)
                        if p.startswith('..') or os.path.isabs(p) or m.issym() or m.islnk():
                            raise UpdateError('BAD UPDATE FILE')
                    t.extractall(dest)
    except UpdateError:
        raise
    except Exception:
        raise UpdateError('BAD UPDATE FILE')
    progress('UNPACKING', 1.0, 0)
    for root, dirs, files in os.walk(dest):
        dirs[:] = [d for d in dirs if d not in SKIP_PARTS]
        if {'main.py', '__main__.py', 'state_manager.py'} <= set(files) and \
                os.path.isdir(os.path.join(root, 'common')):
            return root
    raise UpdateError('NOT AN ATLAS UPDATE')


def _release_files(root):
    out = []
    for r, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_PARTS]
        for f in files:
            rel = os.path.relpath(os.path.join(r, f), root).replace(os.sep, '/')
            if f.endswith('.pyc') or any(rel.startswith(p) for p in PROTECT_PREFIXES):
                continue
            out.append(rel)
    return sorted(out)


def _check_code(root, files, progress):
    """Every .py must compile, or nothing is installed."""
    py = [f for f in files if f.endswith('.py')]
    for i, rel in enumerate(py):
        try:
            with open(os.path.join(root, rel), 'rb') as f:
                compile(f.read(), rel, 'exec', dont_inherit=True)
        except SyntaxError as e:
            print(f"[update] {rel}: {e}", flush=True)
            raise UpdateError('UPDATE HAS ERRORS')
        if i % 10 == 0:
            progress('CHECKING FILES', (i + 1) / max(1, len(py)), 0)


def _digest(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def install(found, shared_state=None, progress=lambda *a: None):
    """Download (Wi-Fi) or take the USB copy, check, back up and install.
    Returns True when Atlas should now restart. Raises UpdateError."""
    os.makedirs(WORK, exist_ok=True)
    busy = radio_busy(shared_state)
    if busy:
        raise UpdateError(busy)
    if found['source'] == 'wifi':
        archive = os.path.join(WORK, 'release.tar.gz')
        progress('DOWNLOADING', 0.0, 0)
        _download(found['url'], archive, progress)
    else:
        archive = found['path']
    root = _unpack(archive, os.path.join(WORK, 'unpacked'), progress)
    files = _release_files(root)
    _check_code(root, files, progress)

    # which files actually change
    changed, added = [], []
    for i, rel in enumerate(files):
        cur = os.path.join(APP_DIR, rel)
        if not os.path.exists(cur):
            added.append(rel)
        elif os.path.getsize(cur) != os.path.getsize(os.path.join(root, rel)) or \
                _digest(cur) != _digest(os.path.join(root, rel)):
            changed.append(rel)
        if i % 20 == 0:
            progress('COMPARING', (i + 1) / max(1, len(files)), 0)
    if not changed and not added:
        _write_json(INSTALLED, {'tag': found['tag'], 'time': time.time(), 'source': found['source']})
        raise UpdateError('ALREADY UP TO DATE')

    busy = radio_busy(shared_state)
    if busy:
        raise UpdateError(busy)

    # back up the version being replaced (only the files that change)
    if os.path.isdir(BACKUP):
        shutil.rmtree(BACKUP)
    bfiles = os.path.join(BACKUP, 'files')
    os.makedirs(bfiles)
    for i, rel in enumerate(changed):
        dst = os.path.join(bfiles, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(APP_DIR, rel), dst)
        progress('BACKING UP', (i + 1) / max(1, len(changed)), 0)
    with open(os.path.join(BACKUP, 'added.txt'), 'w') as f:
        f.write(''.join(r + '\n' for r in added))
    _write_json(os.path.join(BACKUP, 'info.json'),
                {'tag': installed_tag(), 'replaced_by': found['tag'], 'time': time.time(),
                 'changed': len(changed), 'added': len(added)})
    _sync()

    # install: each file written beside its place, then swapped in
    todo = changed + added
    try:
        for i, rel in enumerate(todo):
            dst = os.path.join(APP_DIR, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + '.atlas_new'
            shutil.copy2(os.path.join(root, rel), tmp)
            os.replace(tmp, dst)
            progress('INSTALLING', (i + 1) / len(todo), 0)
    except Exception as e:
        print(f"[update] install failed: {e}; restoring", flush=True)
        _restore_files()
        raise UpdateError('INSTALL FAILED - RESTORED')
    _write_json(PENDING, {'tag': found['tag'], 'from': installed_tag(),
                          'source': found['source'], 'time': time.time()})
    for p in (ATTEMPTS, STARTED, ROLLED_BACK):
        try:
            os.remove(p)
        except OSError:
            pass
    _sync()
    shutil.rmtree(WORK, ignore_errors=True)
    print(f"[update] installed {found['tag']} ({len(changed)} changed, {len(added)} new), restarting",
          flush=True)
    return True


def _restore_files():
    """Copy the backup back over the program and remove files it added."""
    bfiles = os.path.join(BACKUP, 'files')
    for r, dirs, files in os.walk(bfiles):
        for f in files:
            src = os.path.join(r, f)
            rel = os.path.relpath(src, bfiles)
            dst = os.path.join(APP_DIR, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + '.atlas_new'
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
    try:
        with open(os.path.join(BACKUP, 'added.txt')) as f:
            for line in f:
                rel = line.strip()
                if rel and '..' not in rel.split('/'):
                    try:
                        os.remove(os.path.join(APP_DIR, rel))
                    except OSError:
                        pass
    except OSError:
        pass
    _sync()


def restore_previous():
    """Settings > UPDATE > RESTORE PREVIOUS: put the backed-up version back.
    Returns True when Atlas should restart."""
    if not has_backup():
        raise UpdateError('NO BACKUP')
    info = _read_json(os.path.join(BACKUP, 'info.json'), {}) or {}
    _restore_files()
    _write_json(INSTALLED, {'tag': info.get('tag'), 'time': time.time(), 'source': 'restore'})
    for p in (PENDING, ATTEMPTS, STARTED):
        try:
            os.remove(p)
        except OSError:
            pass
    shutil.rmtree(BACKUP, ignore_errors=True)      # used up: that version is back
    _sync()
    print(f"[update] restored previous version {info.get('tag')}", flush=True)
    return True


def restart_atlas():
    """Restart the program (atlas.service starts it again)."""
    _sync()
    if under_systemd():
        try:
            subprocess.Popen(['sudo', '-n', 'systemctl', 'restart', '--no-block', 'atlas.service'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            time.sleep(10)          # systemd stops us before this ends
        except Exception:
            pass
        os._exit(75)                # not stopped: exit as failed, Restart=on-failure starts us again
    print("[update] not running under systemd: restart Atlas by hand", flush=True)
    return False


class Job:
    """Runs one check or install in a thread; the screen reads its fields."""

    def __init__(self, fn, *args, with_progress=False):
        self.with_progress = with_progress
        self.stage = ''
        self.fraction = None      # 0..1, or None = unknown (download size)
        self.bytes = 0
        self.result = None
        self.error = None
        self.done = False
        self._t = threading.Thread(target=self._run, args=(fn,) + args, daemon=True)
        self._t.start()

    def progress(self, stage, fraction, nbytes):
        self.stage, self.fraction, self.bytes = stage, fraction, nbytes

    def _run(self, fn, *args):
        try:
            if self.with_progress:
                self.result = fn(*args, progress=self.progress)
            else:
                self.result = fn(*args)
        except UpdateError as e:
            self.error = str(e)
        except Exception as e:
            print(f"[update] {fn.__name__}: {e!r}", flush=True)
            self.error = 'UPDATE FAILED'
        self.done = True


if __name__ == '__main__':
    # python3 -m atlas_mini.common.updater  -> what would CHECK FOR UPDATES say
    print(f"Installed version: {show_tag(installed_tag())}")
    try:
        r = check_online()
        print(f"Newest release on GitHub: {r['tag']}"
              f" ({'newer than installed' if r['newer'] else 'already installed'})")
    except UpdateError as e:
        print(f"Atlas says: {e}")
