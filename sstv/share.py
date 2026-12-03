"""
SHARE from the albums (Jase, 2026-12-02).

Always over Atlas's OWN Wi-Fi hotspot, never the home Wi-Fi:
  1. Atlas starts a hotspot (NetworkManager, new password every time) and
     shows a JOIN QR code (phone camera -> joins the Wi-Fi).
  2. When a phone is on it, the screen shows the OPEN QR code: a page on
     Atlas listing the files, each with a download button, + DOWNLOAD ALL.
  Back (hold) closes the screen, stops the page and the hotspot, and the
  home Wi-Fi comes back.

The Zero 2W has one Wi-Fi radio, so the home Wi-Fi (and SSH) is off while
sharing. Flickers stay GIF on Atlas; the page also offers a phone-ready
VIDEO WITH SOUND made only for the download (needs ffmpeg) and deleted when
sharing stops.

Test on a PC (no nmcli): runs on 127.0.0.1 with no hotspot.
"""
import html
import io
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pygame

import config

try:
    from atlas_mini.common import albums_store as S
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'common'))
    import albums_store as S

_VENDOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'common', '_vendor')
if _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)
import qrcode  # noqa: E402  (vendored copy, see common/_vendor)

try:
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

IFACE = 'wlan0'
CON = 'atlas-share'
PORT = 8080
OPEN_NETWORK = True       # True = no Wi-Fi password (QR joins with no password)
PW_CHARS = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'   # no 0/O, 1/I/L


def _run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '') + (p.stderr or '')
    except Exception as e:
        return -1, str(e)


def _ssid():
    try:
        with open('/etc/machine-id') as f:
            return 'ATLAS-' + f.read().strip()[-4:].upper()
    except OSError:
        return 'ATLAS-' + ''.join(random.choice('0123456789ABCDEF') for _ in range(4))


class ShareSession:
    def __init__(self, files, album):
        self.files = [str(p) for p in files]
        self.album = album or 'ATLAS'
        self.sim = os.environ.get('ATLAS_SHARE_SIM') == '1' or shutil.which('nmcli') is None
        self.state = 'starting'      # starting / join / open / error
        self.msg = ''
        self.ssid = _ssid()
        self.password = ''.join(random.choice(PW_CHARS) for _ in range(8))
        self.ip = '127.0.0.1' if self.sim else '10.42.0.1'
        self.phone = False
        self._stop = threading.Event()
        self._server = None
        self._tmp = tempfile.mkdtemp(prefix='atlas_share_')
        self._video = {}             # index -> path / 'making' / None (failed)
        self._vlock = threading.Lock()
        self.ffmpeg = shutil.which('ffmpeg')

    @property
    def url(self):
        return f"http://{self.ip}:{PORT}/"

    @property
    def wifi_qr(self):
        if OPEN_NETWORK:
            return f"WIFI:T:nopass;S:{self.ssid};;"
        return f"WIFI:T:WPA;S:{self.ssid};P:{self.password};;"

    # ── bring up / take down ──
    def start(self):
        threading.Thread(target=self._up, daemon=True).start()

    def _up(self):
        if not self.sim:
            _run(['sudo', '-n', 'nmcli', 'con', 'delete', CON], 15)       # leftover
            code, out = self._hotspot_up()
            if self._stop.is_set():
                return
            if code != 0:
                print(f"[SHARE] hotspot failed: {out.strip()}")
                self.state, self.msg = 'error', 'HOTSPOT FAILED'
                self._restore()
                return
            _run(['sudo', '-n', 'nmcli', 'con', 'modify', CON, 'connection.autoconnect', 'no'], 10)
            for _ in range(20):
                code, out = _run(['ip', '-4', '-o', 'addr', 'show', 'dev', IFACE], 5)
                parts = out.split()
                if 'inet' in parts:
                    self.ip = parts[parts.index('inet') + 1].split('/')[0]
                    break
                time.sleep(0.5)
            print(f"[SHARE] hotspot {self.ssid} up, page {self.url}")
        try:
            self._server = ThreadingHTTPServer((self.ip, PORT), self._handler())
            self._server.daemon_threads = True
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
        except Exception as e:
            print(f"[SHARE] page failed: {e}")
            self.state, self.msg = 'error', 'PAGE FAILED'
            return
        self.state = 'join'
        if self.ffmpeg:
            threading.Thread(target=self._make_videos, daemon=True).start()
        while not self._stop.is_set():
            if not self.phone and self._phone_joined():
                self.phone = True
                if self.state == 'join':
                    self.state = 'open'
            time.sleep(1.0)

    def _hotspot_up(self):
        """Hotspot profile made by hand (Jase's phone could not join the one
        'nmcli dev wifi hotspot' makes, 2026-12-02): plain WPA2-PSK, AES only,
        PMF off (the Zero's brcmfmac AP + optional PMF stops phones joining),
        2.4 GHz channel 6, no autoconnect."""
        cmd = ['sudo', '-n', 'nmcli', 'con', 'add', 'type', 'wifi', 'ifname', IFACE,
               'con-name', CON, 'autoconnect', 'no', 'ssid', self.ssid,
               '802-11-wireless.mode', 'ap', '802-11-wireless.band', 'bg',
               '802-11-wireless.channel', '6',
               'ipv4.method', 'shared', 'ipv6.method', 'disabled']
        if not OPEN_NETWORK:
            cmd += ['wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', self.password,
                    'wifi-sec.proto', 'rsn', 'wifi-sec.pairwise', 'ccmp',
                    'wifi-sec.group', 'ccmp', 'wifi-sec.pmf', 'disable']
        code, out = _run(cmd, 20)
        if code == 0:
            code, out2 = _run(['sudo', '-n', 'nmcli', 'con', 'up', CON], 45)
            out += out2
            if code == 0:
                return code, out
        print(f"[SHARE] own hotspot profile failed ({out.strip()}), trying nmcli hotspot")
        _run(['sudo', '-n', 'nmcli', 'con', 'delete', CON], 15)
        return _run(['sudo', '-n', 'nmcli', 'dev', 'wifi', 'hotspot', 'ifname', IFACE,
                     'con-name', CON, 'ssid', self.ssid, 'password', self.password], 45)

    def _phone_joined(self):
        if self.sim:
            return False
        code, out = _run(['ip', 'neigh', 'show', 'dev', IFACE], 5)
        for line in out.splitlines():
            if 'lladdr' in line and 'FAILED' not in line and 'INCOMPLETE' not in line:
                return True
        return False

    def stop(self):
        self._stop.set()
        srv = self._server
        self._server = None

        def down():
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
            if not self.sim:
                self._restore()
            shutil.rmtree(self._tmp, ignore_errors=True)
        threading.Thread(target=down, daemon=True).start()

    def _restore(self):
        _run(['sudo', '-n', 'nmcli', 'con', 'down', CON], 20)
        _run(['sudo', '-n', 'nmcli', 'con', 'delete', CON], 15)
        _run(['sudo', '-n', 'nmcli', 'dev', 'connect', IFACE], 40)    # home Wi-Fi back
        print("[SHARE] hotspot off, home Wi-Fi reconnecting")

    # ── phone-ready videos for flickers ──
    def _make_videos(self):
        for i, p in enumerate(self.files):
            if self._stop.is_set():
                return
            if S.kind_of(p) == 'flick':
                self.video(i)

    def video(self, i):
        with self._vlock:
            v = self._video.get(i)
            if v is not None or i in self._video:
                return v
            self._video[i] = 'making'
        p = self.files[i]
        out = os.path.join(self._tmp, f"v{i}.mp4")
        snd = os.path.splitext(p)[0] + '.wav'
        cmd = [self.ffmpeg, '-y', '-loglevel', 'error', '-i', p]
        if os.path.isfile(snd):
            cmd += ['-i', snd]
        cmd += ['-vf', 'scale=trunc(480/iw)*iw:trunc(480/iw)*ih:flags=neighbor,format=yuv420p',
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-movflags', '+faststart']
        if os.path.isfile(snd):
            cmd += ['-c:a', 'aac', '-b:a', '96k', '-ar', '44100']
        cmd += [out]
        code, msg = _run(cmd, 180)
        res = out if code == 0 and os.path.isfile(out) else None
        if res is None:
            print(f"[SHARE] video failed for {os.path.basename(p)}: {msg.strip()[:200]}")
        self._video[i] = res
        return res

    # ── the page ──
    def _name(self, i, ext=None):
        base = os.path.basename(self.files[i])
        if ext:
            base = os.path.splitext(base)[0] + ext
        return f"{self.album} - {base}"

    def _page(self):
        e = html.escape
        cards = []
        for i, p in enumerate(self.files):
            k = S.kind_of(p)
            links = []
            if k == 'pic':
                prev = f'<img src="/p/{i}" alt="">'
                links.append(f'<a download="{e(self._name(i))}" href="/f/{i}">PICTURE</a>')
                if os.path.isfile(os.path.splitext(p)[0] + '.txt'):
                    links.append(f'<a download="{e(self._name(i, ".txt"))}" href="/t/{i}">TEXT</a>')
            elif k == 'flick':
                prev = f'<img class="px" src="/p/{i}" alt="">'
                if self.ffmpeg:
                    links.append(f'<a download="{e(self._name(i, ".mp4"))}" href="/v/{i}">VIDEO WITH SOUND</a>')
                links.append(f'<a download="{e(self._name(i))}" href="/f/{i}">GIF</a>')
                if os.path.isfile(os.path.splitext(p)[0] + '.wav'):
                    links.append(f'<a download="{e(self._name(i, ".wav"))}" href="/s/{i}">SOUND</a>')
            else:
                rec = S.read_text(p)
                body = e(S.text_of(rec)[:600])
                prev = f'<pre>{body}</pre>'
                links.append(f'<a download="{e(self._name(i, ".txt"))}" href="/t/{i}">TEXT</a>')
            cards.append(f'<div class="card">{prev}<div class="name">{e(os.path.basename(p))}</div>'
                         f'<div class="links">{"".join(links)}</div></div>')
        return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ATLAS</title><style>
body{{background:#0a0500;color:#ffb000;font-family:monospace;margin:0;padding:16px}}
h1{{color:#ffc850;font-size:22px;letter-spacing:3px;text-align:center;margin:8px 0 4px}}
.sub{{text-align:center;color:#b46400;margin-bottom:16px}}
.all{{display:block;text-align:center;margin:0 auto 18px;max-width:420px}}
.card{{border:1px solid #b46400;margin:0 auto 14px;max-width:480px;padding:8px}}
img{{width:100%;display:block;background:#000}} img.px{{image-rendering:pixelated}}
pre{{white-space:pre-wrap;background:#000;padding:8px;margin:0;color:#ffb000}}
.name{{color:#b46400;font-size:12px;margin:6px 0}}
a{{display:inline-block;border:1px solid #ffb000;color:#ffdc64;padding:10px 12px;margin:4px 6px 0 0;text-decoration:none}}
</style></head><body><h1>ATLAS</h1><div class="sub">{e(self.album)} &middot; {len(self.files)} FILE{'S' if len(self.files) != 1 else ''}</div>
<a class="all" download="{e(self.album)}.zip" href="/all.zip">DOWNLOAD ALL</a>
{''.join(cards)}</body></html>"""

    def _zip(self):
        out = os.path.join(self._tmp, 'all.zip')
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as z:
            for i, p in enumerate(self.files):
                k = S.kind_of(p)
                if k == 'text':
                    z.writestr(self._name(i, '.txt'), S.text_of(S.read_text(p)))
                    continue
                z.write(p, self._name(i))
                side = os.path.splitext(p)[0] + ('.txt' if k == 'pic' else '.wav')
                if os.path.isfile(side):
                    z.write(side, self._name(i, os.path.splitext(side)[1]))
                if k == 'flick' and self.ffmpeg:
                    v = self.video(i)
                    if v and v != 'making':
                        z.write(v, self._name(i, '.mp4'))
        return out

    def _handler(self):
        sess = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, data, ctype, name=None):
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(data)))
                if name:
                    self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quote(name)}")
                self.end_headers()
                self.wfile.write(data)

            def _file(self, path, ctype, name=None):
                with open(path, 'rb') as f:
                    self._send(f.read(), ctype, name)

            def do_GET(self):
                sess.phone = True
                if sess.state == 'join':
                    sess.state = 'open'
                parts = self.path.split('?')[0].strip('/').split('/')
                try:
                    if parts == ['']:
                        return self._send(sess._page().encode('utf-8'), 'text/html; charset=utf-8')
                    if parts == ['all.zip']:
                        return self._file(sess._zip(), 'application/zip', f"{sess.album}.zip")
                    if len(parts) == 2 and parts[1].isdigit():
                        i = int(parts[1])
                        if not 0 <= i < len(sess.files):
                            raise IndexError
                        p = sess.files[i]
                        ext = os.path.splitext(p)[1].lower()
                        ctype = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                                 '.bmp': 'image/bmp', '.gif': 'image/gif'}.get(ext, 'application/octet-stream')
                        if parts[0] == 'p' and S.kind_of(p) != 'text':
                            return self._file(p, ctype)
                        if parts[0] == 'f' and S.kind_of(p) != 'text':
                            return self._file(p, ctype, sess._name(i))
                        if parts[0] == 's':
                            return self._file(os.path.splitext(p)[0] + '.wav', 'audio/wav', sess._name(i, '.wav'))
                        if parts[0] == 't':
                            if S.kind_of(p) == 'text':
                                txt = S.text_of(S.read_text(p))
                            else:
                                with open(os.path.splitext(p)[0] + '.txt', encoding='utf-8') as f:
                                    txt = f.read()
                            return self._send(txt.encode('utf-8'), 'text/plain; charset=utf-8', sess._name(i, '.txt'))
                        if parts[0] == 'v' and sess.ffmpeg:
                            v = sess.video(i)
                            while v == 'making':
                                time.sleep(0.3)
                                v = sess._video.get(i)
                            if v:
                                return self._file(v, 'video/mp4', sess._name(i, '.mp4'))
                except Exception as e:
                    print(f"[SHARE] {self.path}: {e}")
                self.send_error(404)

        return H


# ─── the screen ────────────────────────────────────────────────────────────

class ShareScreen:
    """SHARE N: starting -> JOIN QR -> OPEN QR. Knob flips between the two
    codes, press = next code, hold (Esc) = stop sharing."""

    def __init__(self, files, album, on_close):
        self.session = ShareSession(files, album)
        self.n = len(files)
        self.on_close = on_close
        self.view = None              # None = follow the session, else 'join'/'open'
        self.f_title = pygame.font.Font(None, config.TITLE_FONT_SIZE)
        self.f_mid = pygame.font.Font(None, 20)
        self.f_small = pygame.font.Font(None, 16)
        self._qr = {}

    def start(self):
        self.session.start()

    def key(self, key):
        st = self.session.state
        if key == pygame.K_ESCAPE:
            self.session.stop()
            self.on_close()
        elif st in ('join', 'open') and key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_RETURN, pygame.K_KP_ENTER):
            cur = self.view or st
            self.view = 'open' if cur == 'join' else 'join'

    def _qr_surf(self, data, size=216):
        s = self._qr.get(data)
        if s is None:
            q = qrcode.QRCode(border=2, box_size=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
            q.add_data(data)
            q.make(fit=True)
            m = q.get_matrix()
            n = len(m)
            cell = max(1, size // n)
            s = pygame.Surface((n * cell, n * cell))
            s.fill(config.COLOR_BRIGHT)             # bright panel, dark modules: phones read it
            for r, row in enumerate(m):
                for c, v in enumerate(row):
                    if v:
                        s.fill(_tc((10, 5, 0)), (c * cell, r * cell, cell, cell))
            self._qr[data] = s
        return s

    def _t(self, screen, s, y, font, col):
        t = font.render(s, True, col)
        screen.blit(t, t.get_rect(center=(240, y)))

    def draw(self, screen):
        ss = self.session
        st = ss.state
        self._t(screen, f"SHARE {self.n}", 52, self.f_title, config.COLOR_BRIGHT)
        if st == 'starting':
            dots = '.' * (int(time.time() * 2) % 4)
            self._t(screen, "STARTING WI-FI" + dots, 230, self.f_mid, config.COLOR_TEXT)
            return
        if st == 'error':
            self._t(screen, ss.msg, 230, self.f_mid, config.COLOR_TEXT)
            return
        view = self.view or st
        j_col = config.COLOR_BRIGHT if view == 'join' else config.COLOR_DIM
        o_col = config.COLOR_BRIGHT if view == 'open' else config.COLOR_DIM
        a = self.f_small.render("1  JOIN", True, j_col)
        b = self.f_small.render("2  OPEN", True, o_col)
        m = self.f_small.render(">", True, config.COLOR_FAINT)
        w = a.get_width() + b.get_width() + 40
        x = 240 - w // 2
        screen.blit(a, (x, 72))
        screen.blit(m, (x + a.get_width() + 16, 72))
        screen.blit(b, (x + a.get_width() + 40, 72))
        q = self._qr_surf(ss.wifi_qr if view == 'join' else ss.url)
        r = q.get_rect(midtop=(240, 96))
        screen.blit(q, r)
        y = r.bottom + 18
        if view == 'join':
            self._t(screen, f"WI-FI  {ss.ssid}", y, self.f_mid, config.COLOR_BRIGHT)
            if not OPEN_NETWORK:
                self._t(screen, f"PASSWORD  {ss.password}", y + 20, self.f_small, config.COLOR_DIM)
        else:
            self._t(screen, ss.url.replace('http://', '').rstrip('/'), y, self.f_mid, config.COLOR_BRIGHT)
            self._t(screen, "PHONE CONNECTED" if ss.phone else f"{self.n} FILE{'S' if self.n != 1 else ''}",
                    y + 20, self.f_small, config.COLOR_DIM)
