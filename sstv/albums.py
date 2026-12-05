"""
Albums: the SSTV gallery, revamped (Jase, 2026-12-02).

  GALLERY   album tiles (newest picture as the cover + how many it holds),
            CAMERA first, + NEW ALBUM last. Top row DELETE ALBUMS: press it,
            tick albums, the row reads DELETE N / CANCEL.
  ALBUM     title (press = RENAME with the T9 ring), SENT / RECEIVED / ALL,
            SHARE ALL / SHARE SELECT / DELETE ALL, then 3 thumbnails per row.
            Flickers (FAST SCAN clips) have a film edge; the one under the
            cursor plays. SHARE SELECT: press thumbnails to tick them, the row
            reads SHARE N / CANCEL.
  ITEM      one picture / flicker / text. Knob = next / previous, press = arc
            menu (TX / FULL / MOVE / SHARE / DELETE; texts: TELETYPE / READ ...).
            A picture sent with text also gets TEXT -> SHOW/HIDE TEXT (the
            2-line preview, kept in albums.json) and VIEW TEXT (the whole
            text, no picture, knob scrolls). Grid tiles with text show a T.
  SHARE     share.py: Atlas's own hotspot, join QR then page QR.

No BACK buttons anywhere: holding the knob (Esc) goes back.
Storage: atlas_mini/common/albums_store.py.
"""
import os
import queue
import threading
import time

import numpy as np
import pygame

import config
from arc_submenu import ArcSubmenu

try:
    from atlas_mini.common import albums_store as S
except ImportError:          # (stand-alone tests)
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'common'))
    import albums_store as S

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc, picture as _tpic
except ImportError:
    def _tc(rgb):
        return rgb

    def _tpic(surf):
        return surf

W = H = 480
CX = CY = 240

THUMB_W, THUMB_H = 160, 120          # stored thumbnail size (4:3), scaled on screen
GRID_COLS = 3
CELL_W, CELL_H, CELL_GAP = 104, 78, 8
GRID_Y = 112
GRID_ROWS = 3
TILE_W, TILE_H = 150, 92
TILE_ROW = TILE_H + 26
TILE_Y = 92
TILE_ROWS = 3


def _font(size):
    return pygame.font.Font(None, size)


# ─── thumbnails (made in the background, kept in gallery/.thumbs) ──────────

class Thumbs:
    def __init__(self):
        self._q = queue.Queue()
        self._ready = {}       # key -> (bytes, size)   (from the worker)
        self._surf = {}        # key -> Surface         (main thread)
        self._scaled = {}      # (key, w, h) -> Surface
        self._asked = set()
        threading.Thread(target=self._work, daemon=True).start()

    @staticmethod
    def _key(path):
        try:
            return (str(path), os.path.getmtime(path))
        except OSError:
            return (str(path), 0)

    def get(self, path, w, h):
        """Surface of the thumbnail at w x h, or None while it is being made."""
        key = self._key(path)
        surf = self._surf.get(key)
        if surf is None:
            raw = self._ready.pop(key, None)
            if raw is None:
                if key not in self._asked:
                    self._asked.add(key)
                    self._q.put(key)
                return None
            surf = _tpic(pygame.image.fromstring(raw[0], raw[1], 'RGB'))
            self._surf[key] = surf
        sk = (key, w, h)
        s = self._scaled.get(sk)
        if s is None:
            hard = S.kind_of(path) == 'flick'
            s = (pygame.transform.scale if hard else pygame.transform.smoothscale)(surf, (w, h))
            if len(self._scaled) > 300:
                self._scaled.clear()
            self._scaled[sk] = s
        return s

    def _work(self):
        from PIL import Image, ImageOps
        while True:
            key = self._q.get()
            path = key[0]
            if not os.path.isfile(path):
                continue           # moved / renamed / deleted since it was asked for
            try:
                album = os.path.basename(os.path.dirname(path))
                cache = os.path.join(S.THUMBS, album, os.path.basename(path) + '.png')
                im = None
                if os.path.isfile(cache) and os.path.getmtime(cache) >= key[1]:
                    try:
                        with Image.open(cache) as f:
                            im = f.convert('RGB')
                    except Exception:
                        im = None
                if im is None:
                    with Image.open(path) as f:
                        try:
                            f.seek(0)
                        except Exception:
                            pass
                        try:
                            src = ImageOps.exif_transpose(f)
                        except Exception:
                            src = f
                        src = src.convert('RGB')
                    resample = Image.NEAREST if S.kind_of(path) == 'flick' else Image.BILINEAR
                    im = ImageOps.fit(src, (THUMB_W, THUMB_H), resample)
                    try:
                        os.makedirs(os.path.dirname(cache), exist_ok=True)
                        im.save(cache)
                    except Exception:
                        pass
                self._ready[key] = (im.tobytes(), im.size)
            except Exception as e:
                print(f"[ALBUMS] thumb error {os.path.basename(path)}: {e}")
                blank = np.zeros((THUMB_H, THUMB_W, 3), np.uint8)
                self._ready[key] = (blank.tobytes(), (THUMB_W, THUMB_H))


# ─── SAVE TO / MOVE TO list ────────────────────────────────────────────────

class AlbumPicker:
    """Centred scrolling list of albums (Settings style), starting on the last
    used album, + NEW ALBUM at the end. Press = pick, hold (Esc) = cancel.
    Used by SSTV (SAV, MOVE) and Teletype (SAVE SESSION / SAVE DRAFT)."""

    NEW = '+ NEW ALBUM'

    def __init__(self, title, on_pick, on_cancel, exclude=(), root=None):
        self.title = title
        self.on_pick = on_pick
        self.on_cancel = on_cancel
        self.root = root or S.IMAGES          # S.TEXTS for Teletype's own albums
        self.items = [a for a in S.list_albums(self.root) if a not in exclude] + [self.NEW]
        last = S.last_used(self.root)
        self.sel = self.items.index(last) if last in self.items else 0
        self.pos = float(self.sel)
        self.f_title = _font(config.TITLE_FONT_SIZE)
        self.f_sel = _font(28)
        self.f_row = _font(20)
        self.t0 = time.time()

    def key(self, key):
        if key in (pygame.K_LEFT, pygame.K_UP):
            self.sel = (self.sel - 1) % len(self.items)
        elif key in (pygame.K_RIGHT, pygame.K_DOWN):
            self.sel = (self.sel + 1) % len(self.items)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            name = self.items[self.sel]
            if name == self.NEW:
                name = S.create_album(root=self.root)
            S.set_last_used(name, self.root)
            self.on_pick(name)
        elif key == pygame.K_ESCAPE:
            self.on_cancel()

    def draw(self, screen, title_y=60):
        self.pos += (self.sel - self.pos) * 0.35
        t = self.f_title.render(self.title, True, config.COLOR_BRIGHT)
        screen.blit(t, t.get_rect(center=(CX, title_y)))
        clip = screen.get_clip()
        screen.set_clip(pygame.Rect(0, title_y + 30, W, 380 - title_y))
        for i, name in enumerate(self.items):
            d = i - self.pos
            y = int(CY + 6 + d * 40)
            if y < title_y + 10 or y > 440:
                continue
            if i == self.sel:
                ts = self.f_sel.render(name, True, config.COLOR_HIGHLIGHT)
                r = ts.get_rect(center=(CX, y))
                box = r.inflate(40, 12)
                box.width = max(box.width, 220)
                box.centerx = CX
                pygame.draw.rect(screen, config.COLOR_HIGHLIGHT, box, 1)
                screen.blit(ts, r)
            else:
                k = max(0.25, 1.0 - abs(d) * 0.28)
                col = tuple(int(v * k) for v in config.COLOR_TEXT)
                ts = self.f_row.render(name, True, col)
                screen.blit(ts, ts.get_rect(center=(CX, y)))
        screen.set_clip(clip)


# ─── the gallery / album / item screens ────────────────────────────────────

class AlbumUI:
    """Driven by SSTVApp while its state is GALLERY: draw(), key(), raw_event()."""

    def __init__(self, app):
        self.app = app
        try:
            S.migrate()            # old CLIPS gallery + Teletype saves -> albums (once)
        except Exception as e:
            print(f"[ALBUMS] migrate error: {e}")
        self.thumbs = Thumbs()
        self.f_title = _font(config.TITLE_FONT_SIZE)
        self.f_row = _font(config.ACTION_BAR_FONT_SIZE)
        self.f_small = _font(16)
        self.f_tiny = _font(13)
        self.f_text = _font(18)
        self.menu = ArcSubmenu(W, H)
        self._std_menu_r = self.menu.base_r
        self.screen_name = 'gallery'
        self.picker = None
        self.share = None
        self.ring = None
        self._ring_frames = None
        self._ring_open = False
        self.name_box = None          # name typed on a keyboard (no ring), Jase 2026-12-05
        self.note = ('', 0)
        # gallery
        self.g_focus = 0
        self.g_top = 0
        self.g_select = None         # set of ticked album names (DELETE ALBUMS)
        # album
        self.album = None
        self.files = []
        self.focus = 'grid'
        self.idx = 0
        self.top_row = 0
        self.select = None           # set of ticked paths (SHARE SELECT)
        # item view
        self.full = False
        self.read_top = 0
        self.reading = None          # VIEW TEXT: the text on screen, no picture
        try:
            self.text_on = S.text_preview_on()
        except Exception:
            self.text_on = True
        self._clips = {}             # path -> Clip (or 'loading' / None)
        self._texts = {}
        self._has_text = {}          # picture path -> has a .txt beside it

    # ── helpers ──
    def _flash(self, text, secs=2.0):
        self.note = (text, time.time() + secs)

    def _pulse(self, col):
        return self.app._pulse_color(col, 3.0, 0.3)

    def _text(self, screen, s, x, y, font, col, center=True):
        t = font.render(s, True, col)
        screen.blit(t, t.get_rect(center=(x, y)) if center else t.get_rect(midleft=(x, y)))

    def _row(self, screen, labels, y, focus_i=None, lit=None):
        """Flat option row, same look as the SENT / RECEIVED / ALL row."""
        pad = 14
        widths = [self.f_row.size(l)[0] + 12 for l in labels]
        total = sum(widths) + pad * (len(labels) - 1)
        x = (W - total) // 2
        h = 20
        for i, (lab, w) in enumerate(zip(labels, widths)):
            if focus_i == i:
                pygame.draw.rect(screen, self._pulse(config.COLOR_HIGHLIGHT), (x, y - h // 2, w, h), 1)
                col = config.COLOR_HIGHLIGHT
            elif lit == i or (isinstance(lit, tuple) and i in lit):
                col = config.COLOR_BRIGHT
            else:
                col = config.COLOR_DIM
            self._text(screen, lab, x + w // 2, y, self.f_row, col)
            x += w + pad

    def _film_edge(self, screen, x, y, w, h):
        """Sprocket holes down both sides: this one moves (flicker)."""
        hole_h, step = max(3, h // 14), max(7, h // 8)
        for k in range(3, h - hole_h - 2, step):
            for hx in (x + 2, x + w - 7):
                pygame.draw.rect(screen, (0, 0, 0), (hx, y + k, 5, hole_h))
                pygame.draw.rect(screen, config.COLOR_TEXT, (hx, y + k, 5, hole_h), 1)

    def _pic_has_text(self, p):
        v = self._has_text.get(p)
        if v is None:
            v = S.kind_of(p) == 'pic' and os.path.isfile(os.path.splitext(p)[0] + '.txt')
            self._has_text[p] = v
        return v

    def _t_badge(self, screen, x, y):
        """T in a small box: this picture came with text (like the film edge
        marks a flicker). Jase, 2026-12-05."""
        pygame.draw.rect(screen, config.COLOR_TEXT, (x, y, 15, 15))
        pygame.draw.rect(screen, (0, 0, 0), (x, y, 15, 15), 1)
        pygame.draw.rect(screen, (0, 0, 0), (x + 3, y + 3, 9, 2))
        pygame.draw.rect(screen, (0, 0, 0), (x + 6, y + 3, 3, 9))

    def _tick(self, screen, x, y):
        pygame.draw.rect(screen, config.COLOR_TEXT, (x, y, 16, 16))
        pygame.draw.lines(screen, (0, 0, 0), False, [(x + 3, y + 8), (x + 7, y + 12), (x + 13, y + 4)], 2)

    def _text_rec(self, path):
        rec = self._texts.get(path)
        if rec is None:
            rec = S.read_text(path)
            self._texts[path] = rec
        return rec

    def _text_tile(self, screen, path, x, y, w, h):
        rec = self._text_rec(path)
        pygame.draw.rect(screen, (0, 0, 0), (x, y, w, h))
        lab = 'SESSION' if rec.get('kind') == 'SESSION' else 'MESSAGE'
        self._text(screen, lab, x + w // 2, y + 9, self.f_tiny, config.COLOR_DIM)
        lines = []
        for ln in S.text_of(rec).split('\n'):
            while ln and len(lines) < 6:
                lines.append(ln[:18])
                ln = ln[18:]
            if len(lines) >= 6:
                break
        for i, ln in enumerate(lines[:max(1, (h - 20) // 11)]):
            self._text(screen, ln, x + 5, y + 22 + i * 11, self.f_tiny, config.COLOR_TEXT, center=False)

    def _clip(self, path):
        """Clip for a flicker (loaded in the background), or None while loading."""
        c = self._clips.get(path)
        if c == 'loading':
            return None
        if c is None and path not in self._clips:
            self._clips[path] = 'loading'

            def run():
                self._clips[path] = self.app._load_flicker(path)
            threading.Thread(target=run, daemon=True).start()
            return None
        if len(self._clips) > 6:            # keep memory small on the Zero
            for k in list(self._clips)[:-6]:
                if k != path:
                    self._clips.pop(k, None)
        return c

    def _item_surface(self, path, w, h, animate):
        """Picture / flicker surface at w x h (thumb, or the playing clip)."""
        if animate and S.kind_of(path) == 'flick':
            c = self._clip(path)
            if c is not None:
                return _tpic(pygame.transform.scale(c.surface(), (w, h)))
        return self.thumbs.get(path, w, h)

    def sound_clip(self):
        """The flicker whose sound should play (item view), or None."""
        if (self.screen_name == 'item' and self.files and self.share is None and self.picker is None
                and S.sound_on()):
            p = self.files[self.idx]
            if S.kind_of(p) == 'flick':
                c = self._clips.get(p)
                return c if c not in (None, 'loading') else None
        return None

    # ══ GALLERY ═════════════════════════════════════════════════════════════

    def open_gallery(self, focus_album=None):
        self.screen_name = 'gallery'
        self.g_select = None
        self.g_rename = False
        self._tiles = ['CAMERA'] + S.list_albums()
        if focus_album in self._tiles:
            self.g_focus = self._tiles.index(focus_album)
        if isinstance(self.g_focus, int):
            self.g_focus = min(self.g_focus, len(self._tiles) - 1)
        self._g_stops()

    def _g_stops(self):
        if self.g_select is not None:
            row = ['del_n', 'cancel']
        elif self.g_rename:
            row = ['rename_on', 'cancel']
        else:
            row = ['delete', 'create', 'rename', 'sound']
        self._gstops = row + list(range(len(self._tiles)))
        if self.g_focus not in self._gstops:
            self.g_focus = row[0] if isinstance(self.g_focus, str) else 0

    def _g_key(self, key):
        stops = self._gstops
        i = stops.index(self.g_focus) if self.g_focus in stops else 0
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.g_focus = stops[(i + (-1 if key == pygame.K_LEFT else 1)) % len(stops)]
        elif key == pygame.K_ESCAPE:
            if self.g_select is not None or self.g_rename:
                self.g_select = None
                self.g_rename = False
                self._g_stops()
            else:
                self.app._leave_gallery()
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            f = self.g_focus
            if f == 'delete':
                self.g_select = set()
                self._g_stops()
                self.g_focus = 1 if len(self._tiles) > 1 else 'cancel'
            elif f == 'create':
                name = S.create_album()
                print(f"[ALBUMS] created {name}")
                self.open_gallery(name)
                self._flash(f"{name} CREATED")
            elif f == 'sound':
                S.set_sound(not S.sound_on())          # kept across reboots
                if not S.sound_on():
                    self.app._stop_clip_sound()
            elif f == 'rename':
                self.g_rename = True
                self._g_stops()
                self.g_focus = 1 if len(self._tiles) > 1 else 'cancel'
            elif f in ('cancel', 'rename_on'):
                self.g_select = None
                self.g_rename = False
                self._g_stops()
            elif f == 'del_n':
                names = sorted(self.g_select or ())
                if names:
                    what = names[0] if len(names) == 1 else f"{len(names)} ALBUMS"
                    self.app._show_confirm(f"DELETE {what}?", lambda: self._delete_albums(names))
            elif isinstance(f, int):
                tile = self._tiles[f]
                if self.g_select is not None:
                    if tile != 'CAMERA':
                        self.g_select ^= {tile}
                elif self.g_rename:
                    if tile != 'CAMERA':
                        self._open_rename(tile)
                elif tile == 'CAMERA':
                    self.app._cam_open()
                else:
                    self.open_album(tile)

    def _delete_albums(self, names):
        for n in names:
            S.delete_album(n)
            print(f"[ALBUMS] deleted album {n}")
        self.g_select = None
        self.open_gallery()
        self._flash("DELETED")

    def _draw_gallery(self, screen):
        self._text(screen, "GALLERY", CX, 40, self.f_title, config.COLOR_BRIGHT)
        f = self.g_focus
        if self.g_select is not None:
            n = len(self.g_select)
            self._row(screen, [f"DELETE {n}", "CANCEL"], 66,
                      focus_i={'del_n': 0, 'cancel': 1}.get(f), lit=0 if n else None)
        elif self.g_rename:
            self._row(screen, ["RENAME", "CANCEL"], 66,
                      focus_i={'rename_on': 0, 'cancel': 1}.get(f), lit=0)
        else:
            self._row(screen, ["DELETE", "CREATE", "RENAME", "SOUND ON" if S.sound_on() else "SOUND OFF"], 66,
                      focus_i={'delete': 0, 'create': 1, 'rename': 2, 'sound': 3}.get(f),
                      lit=3 if S.sound_on() else None)
        tiles = self._tiles
        if isinstance(f, int):
            r = f // 2
            if r < self.g_top:
                self.g_top = r
            elif r >= self.g_top + TILE_ROWS:
                self.g_top = r - TILE_ROWS + 1
        else:
            self.g_top = 0
        x0 = (W - (2 * TILE_W + 12)) // 2
        for i, name in enumerate(tiles):
            r, c = divmod(i, 2)
            if not (self.g_top <= r < self.g_top + TILE_ROWS):
                continue
            x = x0 + c * (TILE_W + 12)
            y = TILE_Y + (r - self.g_top) * TILE_ROW
            if i == len(tiles) - 1 and c == 0:
                x = CX - TILE_W // 2
            focus = f == i
            if name == 'CAMERA':
                pygame.draw.rect(screen, _tc((40, 24, 0)), (x, y, TILE_W, TILE_H))
                self._text(screen, "LIVE", x + TILE_W // 2, y + TILE_H // 2, self.f_title,
                           config.COLOR_HIGHLIGHT if focus else config.COLOR_DIM)
            else:
                cov = S.cover(name)
                n = len(S.items(name))
                surf = self._item_surface(cov, TILE_W, TILE_H, focus) if cov else None
                if surf is not None:
                    screen.blit(surf, (x, y))
                    if S.kind_of(cov) == 'flick':
                        self._film_edge(screen, x, y, TILE_W, TILE_H)
                else:
                    pygame.draw.rect(screen, (0, 0, 0), (x, y, TILE_W, TILE_H))
                    if not cov:
                        self._text(screen, "EMPTY", x + TILE_W // 2, y + TILE_H // 2,
                                   self.f_small, config.COLOR_FAINT)
                shade = pygame.Surface((36, 16), pygame.SRCALPHA)
                shade.fill((0, 0, 0, 170))
                screen.blit(shade, (x + TILE_W - 36, y + TILE_H - 16))
                self._text(screen, str(n), x + TILE_W - 18, y + TILE_H - 8, self.f_tiny, config.COLOR_BRIGHT)
                if self.g_select is not None and name in self.g_select:
                    self._tick(screen, x + TILE_W - 20, y + 4)
            col = self._pulse(config.COLOR_HIGHLIGHT) if focus else config.COLOR_DIM
            pygame.draw.rect(screen, col, (x - 2, y - 2, TILE_W + 4, TILE_H + 4), 2 if focus else 1)
            label = name if len(name) <= 16 else name[:15] + '.'
            self._text(screen, label, x + TILE_W // 2, y + TILE_H + 11, self.f_small,
                       config.COLOR_HIGHLIGHT if focus else config.COLOR_DIM)

    # ══ ALBUM GRID ══════════════════════════════════════════════════════════

    def open_album(self, name, keep=None):
        self.screen_name = 'album'
        self.album = name
        self.app.filter_pick = None
        self.select = None
        self._refresh(keep)
        if keep is None:
            self.focus = 0 if self.files else 'filter'
            self.idx = 0

    def _refresh(self, keep=None):
        cur = keep if keep is not None else (self.files[self.idx] if self.files and self.idx < len(self.files) else None)
        self.files = S.apply_filter(S.items(self.album), self.app.gallery_filter)
        self.idx = self.files.index(cur) if cur in self.files else min(self.idx, max(0, len(self.files) - 1))
        if isinstance(self.focus, int):
            self.focus = self.idx if self.files else 'filter'
        self._texts.clear()
        self._has_text.clear()
        self._a_stops()

    def _a_stops(self):
        if self.select is not None:
            row = ['share_n', 'del_n', 'cancel']
        else:
            row = ['share_all', 'share_sel', 'del_all']
        self._stops = ['title', 'filter'] + row + list(range(len(self.files)))
        if self.focus not in self._stops:
            self.focus = row[0]

    def _a_key(self, key):
        app = self.app
        if app.filter_pick is not None:
            app._filter_pick_key(key, self._refresh)
            return
        stops = self._stops
        i = stops.index(self.focus) if self.focus in stops else 0
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.focus = stops[(i + (-1 if key == pygame.K_LEFT else 1)) % len(stops)]
            if isinstance(self.focus, int):
                self.idx = self.focus
            return
        if key == pygame.K_ESCAPE:
            if self.select is not None:
                self.select = None
                self._a_stops()
            else:
                self.open_gallery(self.album)
            return
        if key not in (pygame.K_RETURN, pygame.K_KP_ENTER):
            return
        f = self.focus
        if f == 'title':
            self._open_rename()
        elif f == 'filter':
            app.filter_pick = app.gallery_filter
        elif f == 'share_all':
            if self.files:
                self.start_share(list(self.files))
        elif f == 'share_sel':
            self.select = []
            self._a_stops()
            self.focus = 0 if self.files else 'cancel'
        elif f == 'share_n':
            if self.select:
                self.start_share([p for p in self.files if p in self.select])
        elif f == 'del_n':
            files = [p for p in self.files if p in self.select]
            if files:
                app._show_confirm(f"DELETE {len(files)}?", lambda: self._delete_many(files))
        elif f == 'cancel':
            self.select = None
            self._a_stops()
        elif f == 'del_all':
            files = list(self.files)
            if files:
                what = "ALL" if app.gallery_filter == 'ALL' else app.gallery_filter
                app._show_confirm(f"DELETE {what} ({len(files)})?", lambda: self._delete_many(files))
        elif isinstance(f, int) and f < len(self.files):
            p = self.files[f]
            if self.select is not None:
                if p in self.select:
                    self.select.remove(p)
                else:
                    self.select.append(p)
            else:
                self.idx = f
                self.open_item()

    def _delete_many(self, files):
        for p in files:
            S.delete_item(p)
            self._clips.pop(p, None)
        print(f"[ALBUMS] deleted {len(files)} from {self.album}")
        self.select = None
        self.focus = 'filter'
        self._refresh()
        self._flash("DELETED")

    def _draw_album(self, screen):
        app = self.app
        f = self.focus
        tcol = self._pulse(config.COLOR_HIGHLIGHT) if f == 'title' else config.COLOR_BRIGHT
        self._text(screen, self.album, CX, 38, self.f_title, tcol)
        if f == 'title':
            tw = self.f_title.size(self.album)[0]
            pygame.draw.line(screen, tcol, (CX - tw // 2, 52), (CX + tw // 2, 52), 1)
        app._draw_filter_row(64, f == 'filter')
        if self.select is None:
            self._row(screen, ["SHARE ALL", "SELECT", "DELETE ALL"], 89,
                      focus_i={'share_all': 0, 'share_sel': 1, 'del_all': 2}.get(f))
        else:
            n = len(self.select)
            self._row(screen, [f"SHARE {n}", f"DELETE {n}", "CANCEL"], 89,
                      focus_i={'share_n': 0, 'del_n': 1, 'cancel': 2}.get(f),
                      lit=(0, 1) if n else None)
        if not self.files:
            self._text(screen, "EMPTY", CX, 220, self.f_text, config.COLOR_DIM)
            return
        if isinstance(f, int):
            r = f // GRID_COLS
            if r < self.top_row:
                self.top_row = r
            elif r >= self.top_row + GRID_ROWS:
                self.top_row = r - GRID_ROWS + 1
        else:
            self.top_row = 0
        x0 = (W - (GRID_COLS * CELL_W + (GRID_COLS - 1) * CELL_GAP)) // 2
        for i, p in enumerate(self.files):
            r, c = divmod(i, GRID_COLS)
            if not (self.top_row <= r < self.top_row + GRID_ROWS):
                continue
            x = x0 + c * (CELL_W + CELL_GAP)
            y = GRID_Y + (r - self.top_row) * (CELL_H + CELL_GAP)
            k = S.kind_of(p)
            if k == 'text':
                self._text_tile(screen, p, x, y, CELL_W, CELL_H)
            else:
                surf = self._item_surface(p, CELL_W, CELL_H, f == i)
                if surf is not None:
                    screen.blit(surf, (x, y))
                else:
                    pygame.draw.rect(screen, (0, 0, 0), (x, y, CELL_W, CELL_H))
                if k == 'flick':
                    self._film_edge(screen, x, y, CELL_W, CELL_H)
                elif self._pic_has_text(p):
                    self._t_badge(screen, x + 4, y + 4)
            if f == i:
                pygame.draw.rect(screen, self._pulse(config.COLOR_HIGHLIGHT), (x - 3, y - 3, CELL_W + 6, CELL_H + 6), 2)
            else:
                pygame.draw.rect(screen, config.COLOR_FAINT, (x - 1, y - 1, CELL_W + 2, CELL_H + 2), 1)
            if self.select is not None and p in self.select:
                self._tick(screen, x + CELL_W - 20, y + 4)
        # more rows above / below
        rows = (len(self.files) + GRID_COLS - 1) // GRID_COLS
        if self.top_row > 0:
            self._text(screen, "^", CX, GRID_Y - 6, self.f_tiny, config.COLOR_DIM)
        if self.top_row + GRID_ROWS < rows:
            self._text(screen, "v", CX, GRID_Y + GRID_ROWS * (CELL_H + CELL_GAP) - 2, self.f_tiny, config.COLOR_DIM)
        i = f if isinstance(f, int) else self.idx
        if i < len(self.files):
            self._text(screen, self._info(self.files[i]), CX, 384, self.f_tiny, config.COLOR_DIM)
            self._text(screen, f"{i + 1}/{len(self.files)}", CX, 398, self.f_tiny, config.COLOR_FAINT)

    def _info(self, p):
        k = S.kind_of(p)
        tag = 'RECEIVED' if S.is_received(p) else ('SENT' if S.is_sent(p) else '')
        try:
            when = time.strftime('%d %b %H:%M', time.localtime(os.path.getmtime(p))).upper()
        except OSError:
            when = ''
        what = {'pic': 'PICTURE', 'flick': 'FLICKER', 'text': 'TEXT'}.get(k, '')
        if k == 'text':
            what = 'SESSION' if self._text_rec(p).get('kind') == 'SESSION' else 'MESSAGE'
        return '  '.join(x for x in (tag, what, when) if x)

    # ══ ITEM VIEW ═══════════════════════════════════════════════════════════

    PREV, NEXT = "PREV", "NEXT"
    ITEM_MENU_R = 228          # near the screen edge, below the picture

    def open_item(self):
        self.screen_name = 'item'
        self.full = False
        self.reading = None
        self.read_top = 0
        self.app.folder_text_t0 = time.time()
        self._open_item_menu(1)

    def _open_item_menu(self, sel=1):
        """The curved menu opens by itself with the picture (Jase, 2026-12-02),
        low on the screen so it never covers the picture: PREV TX FULL MOVE SHARE DELETE NEXT"""
        p = self._cur()
        if p is None:
            return
        items = [self.PREV] + self._menu_items(p) + [self.NEXT]
        self.menu.base_r = self.ITEM_MENU_R
        self.menu.open(items, 270)
        lvl = self.menu.levels[0]
        k = self._std_menu_r / self.ITEM_MENU_R      # same cell length as usual
        lvl.widths = [w * k for w in lvl.widths]
        lvl.selected = max(0, min(sel, len(items) - 1))

    def _cur(self):
        return self.files[self.idx] if self.files and self.idx < len(self.files) else None

    def _menu_items(self, p):
        if self._pic_has_text(p):
            return ["TX", "FULL", "TEXT", "MOVE", "SHARE", "DELETE"]
        return ["TX", "FULL", "MOVE", "SHARE", "DELETE"]

    def _text_items(self):
        return ["HIDE TEXT" if self.text_on else "SHOW TEXT", "VIEW TEXT"]

    def _i_key(self, key):
        p = self._cur()
        if p is None:
            self.open_album(self.album)
            return
        if self.reading is not None:
            # VIEW TEXT: knob scrolls, press or hold goes back to the picture
            if key in (pygame.K_LEFT, pygame.K_RIGHT):
                self.read_top = max(0, self.read_top + (-1 if key == pygame.K_LEFT else 1))
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_ESCAPE):
                self.reading = None
                self.read_top = 0
                self.app.folder_text_t0 = time.time()
            return
        if self.full:
            if key in (pygame.K_LEFT, pygame.K_RIGHT):
                self._step(-1 if key == pygame.K_LEFT else 1)
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_ESCAPE):
                self.full = False
            return
        if not self.menu.active:
            self._open_item_menu(1)
        if key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.menu.move(-1 if key == pygame.K_LEFT else 1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            act = self.menu.selected_item()
            if act in ("SHOW TEXT", "HIDE TEXT"):
                self.text_on = not self.text_on
                try:
                    S.set_text_preview(self.text_on)
                except Exception as e:
                    print(f"[ALBUMS] text preview setting: {e}")
                lvl = self.menu.levels[-1]
                lvl.items[lvl.selected] = self._text_items()[0]
                self.app.folder_text_t0 = time.time()
            elif act == "VIEW TEXT":
                self.reading = self.app._folder_text(p)
                self.read_top = 0
                self.menu.back()
            elif act == self.PREV:
                self._step(-1)
            elif act == self.NEXT:
                self._step(1)
            else:
                self._do(act, p)
        elif key == pygame.K_ESCAPE and self.menu.depth() > 1:
            self.menu.back()                # TEXT submenu folds back first
        elif key == pygame.K_ESCAPE:
            self.menu.close()
            self.screen_name = 'album'
            self.focus = self.idx
            self._a_stops()

    def _step(self, d):
        if self.files:
            self.idx = (self.idx + d) % len(self.files)
            self.read_top = 0
            self.app.folder_text_t0 = time.time()
            if self.menu.active and not self.full:
                # TEXT comes and goes with the picture; stay on the same cell
                lvl = self.menu.levels[0]
                label = lvl.items[lvl.selected]
                self._open_item_menu(1)
                items = self.menu.levels[0].items
                if label in items:
                    self.menu.levels[0].selected = items.index(label)

    def _do(self, act, p):
        app = self.app
        if act == "TX":
            if S.kind_of(p) == 'flick':
                c = self._clips.get(p)
                c = c if c not in (None, 'loading') else app._load_flicker(p)
                if c is not None:
                    app._clip_to_tx(c)
            else:
                app._album_tx_picture(p, self.album)
        elif act == "TEXT":
            self.menu.push(self._text_items())
        elif act in ("FULL", "READ"):
            self.full = True
            self.read_top = 0
        elif act == "TELETYPE":
            app._album_text_to_teletype(S.text_of(self._text_rec(p)))
        elif act == "MOVE":
            def picked(name):
                self.picker = None
                S.move_item(p, name)
                self._flash(f"MOVED TO {name}")
                self._refresh()
                if not self.files:
                    self.open_album(self.album)

            def cancel():
                self.picker = None
            self.picker = AlbumPicker("MOVE TO", picked, cancel, exclude=(self.album,))
        elif act == "SHARE":
            self.start_share([p])
        elif act == "DELETE":
            app._show_confirm("DELETE THIS?", lambda: self._delete_one(p))

    def _delete_one(self, p):
        S.delete_item(p)
        self._clips.pop(p, None)
        self._refresh()
        if not self.files:
            self.open_album(self.album)
        self._flash("DELETED")

    def _draw_item(self, screen):
        p = self._cur()
        if p is None:
            return
        k = S.kind_of(p)
        if self.reading is not None:
            self._draw_reading(screen)
            return
        if self.full:
            self._draw_full(screen, p, k)
            return
        self._text(screen, f"{self.idx + 1}/{len(self.files)}", CX, 46, self.f_tiny, config.COLOR_DIM)
        if k == 'text':
            self._draw_text_box(screen, p, pygame.Rect(90, 64, 300, 256), 16)
        else:
            text = self.app._folder_text(p) if k == 'pic' and self.text_on else ''
            pw, ph = (320, 240) if not text else (264, 198)
            x, y = CX - pw // 2, 62
            surf = self._item_surface(p, pw, ph, True)
            if k == 'pic':
                surf = self._big_picture(p, pw, ph) or surf
            if surf is not None:
                screen.blit(surf, (x, y))
            if k == 'flick':
                self._film_edge(screen, x, y, pw, ph)
            pygame.draw.rect(screen, config.COLOR_DIM, (x - 2, y - 2, pw + 4, ph + 4), 1)
            if text:
                self.app._draw_typed_text_box(text, y + ph + 6)
        self._text(screen, self._info(p), CX, 342, self.f_tiny, config.COLOR_DIM)
        self.menu.draw(screen)

    def _big_picture(self, p, w, h):
        """Picture at viewing size (from the file, not the thumbnail)."""
        key = (p, w, h)
        if getattr(self, '_big_key', None) != key:
            self._big_key = key
            self._big = None
            try:
                from PIL import Image, ImageOps
                with Image.open(p) as f:
                    im = ImageOps.exif_transpose(f).convert('RGB')
                im.thumbnail((w, h), Image.BILINEAR)
                self._big = _tpic(pygame.image.fromstring(im.tobytes(), im.size, 'RGB'))
            except Exception as e:
                print(f"[ALBUMS] open error {os.path.basename(p)}: {e}")
        s = self._big
        if s is not None and s.get_size() != (w, h):
            canvas = pygame.Surface((w, h))
            canvas.fill((0, 0, 0))
            canvas.blit(s, s.get_rect(center=(w // 2, h // 2)))
            self._big = s = canvas
        return s

    def _draw_full(self, screen, p, k):
        screen.fill((0, 0, 0))
        if k == 'text':
            self._draw_text_box(screen, p, pygame.Rect(80, 64, 320, 330), 22, scroll=True)
            return
        surf = self._big_picture(p, 480, 360) if k == 'pic' else self._item_surface(p, 480, 360, True)
        if surf is not None:
            screen.blit(surf, (0, 60))
        text = self.app._folder_text(p) if k == 'pic' and self.text_on else ''
        if text:
            # the picture is a box here: 2 straight lines near the bottom (Jase, 2026-12-05)
            self.app._draw_flat_text(text)

    READ_RECT = pygame.Rect(80, 64, 320, 330)
    READ_ROWS = 22

    def _draw_reading(self, screen):
        """VIEW TEXT: the picture goes away, the whole text fills the screen."""
        screen.fill((0, 0, 0))
        rect = self.READ_RECT
        pygame.draw.rect(screen, config.COLOR_DIM, rect, 1)
        lines = []
        for para in (self.reading or '').split('\n'):
            lines += self.app._wrap(para, self.f_small, rect.width - 14)
        rows = self.READ_ROWS
        self.read_top = min(self.read_top, max(0, len(lines) - rows))
        for i, ln in enumerate(lines[self.read_top:self.read_top + rows]):
            self._text(screen, ln, rect.x + 7, rect.y + 10 + i * 14, self.f_small,
                       config.COLOR_TEXT, center=False)
        if self.read_top > 0:
            self._text(screen, "^", CX, rect.y - 8, self.f_tiny, config.COLOR_DIM)
        if self.read_top + rows < len(lines):
            self._text(screen, "v", CX, rect.bottom + 8, self.f_tiny, config.COLOR_DIM)
        p = self._cur()
        if p is not None:
            self._text(screen, os.path.basename(p)[:34], CX, 46, self.f_tiny, config.COLOR_DIM)

    def _draw_text_box(self, screen, p, rect, rows, scroll=False):
        rec = self._text_rec(p)
        pygame.draw.rect(screen, (0, 0, 0), rect)
        pygame.draw.rect(screen, config.COLOR_DIM, rect, 1)
        lines = []
        if rec.get('kind') == 'SESSION':
            src = [(kd, ('> ' if kd == 'tx' else '') + t) for kd, t in rec.get('log', [])]
        else:
            src = [('tx', rec.get('text', ''))]
        for kd, t in src:
            for para in t.split('\n'):
                for ln in self.app._wrap(para, self.f_small, rect.width - 14):
                    lines.append((kd, ln))
        if scroll:
            self.read_top = min(self.read_top, max(0, len(lines) - rows))
            lines = lines[self.read_top:self.read_top + rows]
        else:
            lines = lines[:rows]
        for i, (kd, ln) in enumerate(lines):
            col = config.COLOR_BRIGHT if kd == 'tx' else config.COLOR_TEXT
            self._text(screen, ln, rect.x + 7, rect.y + 10 + i * 14, self.f_small, col, center=False)
        head = rec.get('time', '')
        if rec.get('mode'):
            head += '  ' + rec['mode']
        self._text(screen, head, CX, rect.bottom + 10, self.f_tiny, config.COLOR_FAINT)

    # ══ RENAME (T9 ring, like the Wi-Fi password) ═══════════════════════════

    def preload(self):
        def work():
            try:
                from atlas_mini.teletype import t9_draft
                self._ring_frames = t9_draft.preload_frames(self.app.screen)
            except Exception as e:
                print(f"[ALBUMS] T9 ring preload failed: {e}")
        if self._ring_frames is None:
            threading.Thread(target=work, daemon=True).start()

    def _open_rename(self, name=None):
        self._rename_target = name or self.album
        try:
            from atlas_mini.common.keyboard_detect import keyboard_connected
            if keyboard_connected():
                # keyboard connected (USB / Bluetooth): type the name in a
                # box, no T9 ring (Jase, 2026-12-05)
                from atlas_mini.common.key_entry import NameBox

                def close():
                    self.name_box = None

                def typed(text):
                    close()
                    self._rename_done(text)
                self.name_box = NameBox("ALBUM NAME", self._rename_target, typed, close)
                return
        except Exception as e:
            print(f"[ALBUMS] keyboard name box unavailable: {e}")
        try:
            if self.ring is None:
                from atlas_mini.teletype.t9_draft import DraftRing
                self.ring = DraftRing(self.app.screen, self._rename_done, self._rename_cancel)
            self.ring.use_frames(self._ring_frames)
            self.ring.open(self._rename_target)
            self._ring_open = True
        except Exception as e:
            print(f"[ALBUMS] T9 ring unavailable: {e}")
            self._flash("NO KEYBOARD")

    def _rename_done(self, text):
        self._ring_open = False
        old = self._rename_target
        try:
            new = S.rename_album(old, text)
        except OSError as e:
            print(f"[ALBUMS] rename failed: {e}")
            self._flash("RENAME FAILED")
            return
        if new is None:
            self._flash("NAME TAKEN" if S.clean_name(text) else "NO NAME")
            return
        if new != old:
            print(f"[ALBUMS] renamed {old} -> {new}")
            self._clips = {}
            if S.last_used() == old:
                S.set_last_used(new)
            if self.screen_name == 'gallery':
                self.open_gallery(new)
            elif self.album == old:
                self.album = new
                self.files = [os.path.join(S.album_dir(new), os.path.basename(f)) for f in self.files]
                self._refresh()
            self._flash("RENAMED")
        elif self.screen_name == 'gallery':
            self.open_gallery(new)

    def _rename_cancel(self):
        self._ring_open = False

    def wants_raw(self):
        return self._ring_open or self.name_box is not None

    def raw_event(self, event):
        """Raw events while the T9 ring is open (KEYUP, dial digits, keyboard)."""
        if self.name_box is not None:
            if event.type == pygame.KEYDOWN:
                self.name_box.handle_event(event)
            return
        try:
            from atlas_mini.common.input_handler import remap_arrows
            event = remap_arrows(event, vertical=True)
        except Exception:
            pass
        ring = self.ring
        if event.type == pygame.KEYUP:
            ring.handle_keyup(event)
            return
        if event.type != pygame.KEYDOWN:
            return
        ch = getattr(event, 'unicode', '') or ''
        if getattr(event, 'dial', False) and len(ch) == 1:
            ring.type_char(ch)
            return
        if event.key == pygame.K_BACKSPACE:
            ring.delete()
            return
        if (len(ch) == 1 and ch.isprintable() and ch != ' '
                and event.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            ring.type_char(ch.upper())
            return
        ring.handle_key(event)

    # ══ SHARE ═══════════════════════════════════════════════════════════════

    def start_share(self, files):
        try:
            import share
        except Exception as e:
            print(f"[ALBUMS] share unavailable: {e}")
            self._flash("SHARE UNAVAILABLE")
            return
        self.app._stop_clip_sound()
        self.share = share.ShareScreen(files, self.album, on_close=self._share_closed)
        self.share.start()

    def _share_closed(self):
        self.share = None
        if self.select is not None:
            self.select = None
            self._a_stops()

    # ══ host interface ══════════════════════════════════════════════════════

    def key(self, key):
        app = self.app
        if app._confirm_active:
            app._handle_confirm_key(key)
            return
        if self.share is not None:
            self.share.key(key)
            return
        if self.picker is not None:
            self.picker.key(key)
            return
        if self.screen_name == 'gallery':
            self._g_key(key)
        elif self.screen_name == 'album':
            self._a_key(key)
        else:
            self._i_key(key)

    def draw(self, screen):
        if self._ring_open and self.ring is not None:
            if self.ring.needs_background():
                self._ring_open = False
                self.draw(screen)
                self._ring_open = True
                self.ring.set_background(screen.copy())
            self.ring.draw()
            return
        if self.name_box is not None:
            box, self.name_box = self.name_box, None
            try:
                self.draw(screen)           # the album screen behind the box
            finally:
                if self.name_box is None:
                    self.name_box = box
            box.draw(screen)
            return
        if self.share is not None:
            self.share.draw(screen)
            return
        if self.picker is not None:
            self.picker.draw(screen)
            return
        if self.screen_name == 'gallery':
            self._draw_gallery(screen)
        elif self.screen_name == 'album':
            self._draw_album(screen)
        else:
            self._draw_item(screen)
        text, until = self.note
        if text and time.time() < until:
            t = self.f_small.render(text, True, config.COLOR_HIGHLIGHT)
            r = t.get_rect(center=(CX, 424))
            pygame.draw.rect(screen, (0, 0, 0), r.inflate(14, 8))
            pygame.draw.rect(screen, config.COLOR_DIM, r.inflate(14, 8), 1)
            screen.blit(t, r)
