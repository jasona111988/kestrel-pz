"""
ATLAS NAV - map drawing for the Pi Zero 2W

Draws one screen of map from the compact map database (mapdata.py).
Replaces the old SpatiaLite/WKT road, water and border drawing:

  * one R-tree query per feature group, on the detail layer for the zoom,
    limited to the screen box - nothing off screen is read or decoded
  * lines are already simplified for the layer, so the Pi only decodes,
    projects (numpy) and draws
  * the pen-plotter look is kept: roads are drawn nearest-the-centre
    first and the screen is refreshed every ~50 ms while drawing (time
    based, so a slow Pi does not waste time copying the picture)
  * a hard cap on how many features one redraw may draw keeps a dense
    city at a low zoom from freezing the Pi
"""
import math
import time

import numpy as np
import pygame

from .. import config
from .. import mapdata as md

try:  # road style colours follow the Atlas theme (AMBER / GREEN / B&W)
    from ...common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

UPDATE_EVERY_S = 0.05       # progressive refresh while drawing
# Pen plotter (Jase 2026-12-08: "bring back the plotter animation drawing the
# maps from the center"): roads drawn nearest the centre first, and paced
# so the spread is visible even when the Pi draws fast. A slow draw is not
# slowed down any further.
PLOTTER_MIN_S = 1.0         # shortest time the roads take to spread out
PLOTTER_STEP_S = 0.035      # screen refresh / pause step while plotting
FLASH_KEEP = 80             # most recent roads that get the glow flash
MAX_FEATURES = 9000         # per redraw, roads (safety cap for the Zero)
STREETS_AT_Z12_MAX = 6000   # STREETS option at Z12-13: skip if denser

# road kinds by zoom (mirrors the old program's rules)
def road_kinds(zoom, opt_highways, opt_streets):
    k = []
    if zoom <= 8:
        if not opt_highways:
            return [], False
        k = [md.K_MOTORWAY]
        if zoom >= 8:
            k.append(md.K_TRUNK)
        return k, False
    k = [md.K_MOTORWAY, md.K_TRUNK]
    if zoom >= 11:
        k += [md.K_PRIMARY]
    if zoom >= 12:
        k += [md.K_MOTORWAY_LINK, md.K_TRUNK_LINK, md.K_PRIMARY_LINK]
    streets_from_l3 = False
    if zoom >= 14:
        k += [md.K_SECONDARY, md.K_TERTIARY, md.K_SECONDARY_LINK,
              md.K_TERTIARY_LINK, md.K_STREET]
        if zoom >= 16:
            k.append(md.K_SERVICE)
    elif zoom >= 12 and opt_streets:
        k += [md.K_SECONDARY, md.K_TERTIARY, md.K_SECONDARY_LINK, md.K_TERTIARY_LINK]
        streets_from_l3 = True
    return k, streets_from_l3


ROAD_ORDER = {  # draw minor first so major roads end up on top
    md.K_SERVICE: 0, md.K_STREET: 1, md.K_TERTIARY_LINK: 2, md.K_TERTIARY: 2,
    md.K_SECONDARY_LINK: 3, md.K_SECONDARY: 3, md.K_PRIMARY_LINK: 4,
    md.K_PRIMARY: 4, md.K_TRUNK_LINK: 5, md.K_TRUNK: 5,
    md.K_MOTORWAY_LINK: 6, md.K_MOTORWAY: 6,
}


def road_width(zoom, kind, base):
    if zoom >= 16:
        m = 2.0
    elif zoom >= 14:
        m = 1.5
    elif zoom >= 12:
        m = 1.2
    else:
        m = 1.0
    if zoom >= 14 and kind in (md.K_MOTORWAY, md.K_TRUNK):
        m *= 1.3
    return max(1, int(base * m))


class MapDrawer:
    def __init__(self, parent):
        self.parent = parent            # GPSMapRenderer
        self.w = parent.width
        self.h = parent.height

    # ------------------------------------------------------------------
    def _refresh(self, ctx, temp, force=False):
        now = time.time()
        if force or now - self._last_update >= UPDATE_EVERY_S:
            ctx.update_surface(temp)
            self._last_update = now

    def _in_corridor(self, parts, cpo):
        """True if any point of the feature is within the CPO corridor."""
        if not cpo:
            return True
        (px, py, qx, qy, buf2) = cpo
        for xs, ys in parts:
            # distance from every point to every corridor segment (few segs)
            for i in range(len(px)):
                ax, ay, bx, by = px[i], py[i], qx[i], qy[i]
                dx, dy = bx - ax, by - ay
                L2 = dx * dx + dy * dy or 1.0
                t = np.clip(((xs - ax) * dx + (ys - ay) * dy) / L2, 0.0, 1.0)
                ex = xs - (ax + t * dx)
                ey = ys - (ay + t * dy)
                if np.any(ex * ex + ey * ey <= buf2):
                    return True
        return False

    def _cpo_setup(self, view, options):
        if not options.get('cpo_active'):
            return None
        path = options.get('cpo_path') or []
        if len(path) < 2:
            return None
        buf_deg = options.get('cpo_buffer_degrees', 0) or 0
        # work in map units, x scaled by cos(lat) so the buffer is round
        c = math.cos(math.radians(view.center_lat))
        pts = [(lon * md.Q * c, lat * md.Q) for lat, lon in path]
        px = [a[0] for a in pts[:-1]]
        py = [a[1] for a in pts[:-1]]
        qx = [b[0] for b in pts[1:]]
        qy = [b[1] for b in pts[1:]]
        buf = buf_deg * md.Q
        self._cpo_c = c
        return (px, py, qx, qy, buf * buf)

    def _keep(self, parts, cpo):
        if not cpo:
            return True
        c = self._cpo_c
        return self._in_corridor([(xs * c, ys) for xs, ys in parts], cpo)

    # ------------------------------------------------------------------
    def draw(self, temp, ctx, options, view, data):
        """Full map draw for one view. Returns nothing; fills
        parent.rendered_freeways for the freeway label pass."""
        self._last_update = 0
        zoom = view.zoom
        cpo = self._cpo_setup(view, options)
        P = self.parent

        # 1. lakes (filled) and coastline
        if options.get('opt_lakes'):
            P._set_progress("LAKES", 0.1)
            for kind, nid, blob in data.query(view, [md.K_LAKE]):
                if ctx.is_stopped():
                    return
                parts = md.decode(blob)
                if not self._keep(parts, cpo):
                    continue
                for i, (xs, ys) in enumerate(parts):
                    pts = view.to_px(xs, ys)
                    if len(pts) > 2:
                        if i == 0:
                            pygame.draw.polygon(temp, config.COLOR_WATER, pts, 0)
                            pygame.draw.polygon(temp, config.COLOR_DIM, pts, 1)
                        else:  # island
                            pygame.draw.polygon(temp, config.COLOR_BG, pts, 0)
                            pygame.draw.polygon(temp, config.COLOR_DIM, pts, 1)
                self._refresh(ctx, temp)
        for kind, nid, blob in data.query(view, [md.K_COAST]):
            if ctx.is_stopped():
                return
            for xs, ys in md.decode(blob):
                pts = view.to_px(xs, ys)
                if len(pts) > 1:
                    pygame.draw.lines(temp, config.COLOR_DIM, False, pts, 1)
        self._refresh(ctx, temp)

        # 2. state borders
        P._set_progress("BORDERS", 0.2)
        for kind, nid, blob in data.query(view, [md.K_STATE]):
            if ctx.is_stopped():
                return
            for xs, ys in md.decode(blob):
                pts = view.to_px(xs, ys)
                if len(pts) > 1:
                    pygame.draw.lines(temp, config.COLOR_BOUNDARY, False, pts, 2)
        self._refresh(ctx, temp)

        # 3. rivers / streams
        wk = []
        if options.get('opt_rivers'):
            wk += [md.K_RIVER, md.K_CANAL]
        if options.get('opt_streams'):
            wk.append(md.K_STREAM)
        if wk:
            P._set_progress("RIVERS", 0.3)
            for kind, nid, blob in data.query(view, wk):
                if ctx.is_stopped():
                    return
                parts = md.decode(blob)
                if not self._keep(parts, cpo):
                    continue
                for xs, ys in parts:
                    pts = view.to_px(xs, ys)
                    if len(pts) > 1:
                        pygame.draw.lines(temp, config.COLOR_WATER, False, pts,
                                          2 if kind == md.K_RIVER else 1)
                self._refresh(ctx, temp)

        # 4. roads
        P._set_progress("ROADS", 0.4)
        kinds, streets_l3 = road_kinds(zoom, options.get('opt_highways'),
                                       options.get('opt_streets'))
        rows = list(data.query(view, kinds)) if kinds else []
        if streets_l3 and data.count(view, [md.K_STREET], layer=3) <= STREETS_AT_Z12_MAX:
            rows += list(data.query(view, [md.K_STREET], layer=3))
        elif streets_l3:
            P.notice = "TOO MANY STREETS HERE - ZOOM IN"
        if len(rows) > MAX_FEATURES:
            # keep the most important roads, drop the minor ones
            rows.sort(key=lambda r: -ROAD_ORDER.get(r[0], 0))
            rows = rows[:MAX_FEATURES]
            P.notice = "SOME MINOR ROADS HIDDEN - ZOOM IN"
        P._set_progress("PARSING", 0.45)
        plotter = bool(options.get('plotter', True)) and zoom >= 10
        roads = []
        ref_ids = []
        for kind, nid, blob in rows:
            if ctx.is_stopped():
                return
            parts = md.decode(blob)
            if not self._keep(parts, cpo):
                continue
            for xs, ys in parts:
                pts = view.to_px(xs, ys)
                if len(pts) < 2:
                    continue
                if plotter:
                    # centre-out spread, whatever the road type
                    mx, my = pts[len(pts) // 2]
                    order = (0, (mx - view.cx) ** 2 + (my - view.cy) ** 2)
                elif zoom >= 14:
                    mx, my = pts[len(pts) // 2]
                    d = (mx - view.cx) ** 2 + (my - view.cy) ** 2
                    order = (ROAD_ORDER.get(kind, 0), d)
                else:
                    order = (ROAD_ORDER.get(kind, 0), 0)
                roads.append((order, kind, nid, pts, xs, ys))
            if nid and kind in (md.K_MOTORWAY, md.K_TRUNK, md.K_PRIMARY):
                ref_ids.append(nid)
        del rows
        # pen plotter: by importance, and nearest the centre first
        roads.sort(key=lambda r: r[0])
        P._set_progress("DRAWING", 0.6)
        names = data.names(ref_ids) if ref_ids else {}
        flash = options.get('do_flash', zoom >= 12 or plotter)
        t_plot = time.time()
        styles = config.ROAD_STYLES
        total = len(roads) or 1
        P.rendered_freeways = {}
        P.street_label_candidates = []
        for i, (order, kind, nid, pts, xs, ys) in enumerate(roads):
            if ctx.is_stopped():
                return
            rname = md.KIND_NAME.get(kind, 'residential')
            color, base, _ = styles.get(rname, (config.COLOR_DIM, 1, 10))
            if kind in (md.K_MOTORWAY_LINK, md.K_TRUNK_LINK, md.K_PRIMARY_LINK,
                        md.K_SECONDARY_LINK, md.K_TERTIARY_LINK):
                color, base = config.COLOR_DIM, 1
            color = _tc(color)
            width = road_width(zoom, kind, base)
            pygame.draw.lines(temp, color, False, pts, width)
            if flash:
                with P.flash_lock:
                    P.flash_roads.append((pts, color, width, time.time()))
                    if len(P.flash_roads) > FLASH_KEEP:
                        del P.flash_roads[0]
            if nid in names:
                ref = names[nid][1]
                if ref:
                    lst = P.rendered_freeways.setdefault(ref.split(';')[0], [])
                    lst.extend(zip((ys / md.Q).tolist(), (xs / md.Q).tolist()))
            if nid and kind in (md.K_STREET, md.K_TERTIARY, md.K_SECONDARY, md.K_PRIMARY):
                P.street_label_candidates.append((nid, pts))
            if i % 25 == 0:
                P._set_progress("ROADS", min(0.85, 0.6 + 0.25 * (i + 1) / total))
            if plotter:
                # keep pace with the plotter clock: show what is drawn, then
                # wait if we are ahead (stops at once on a new zoom/pan)
                ahead = t_plot + PLOTTER_MIN_S * (i + 1) / total - time.time()
                if ahead > PLOTTER_STEP_S:
                    self._refresh(ctx, temp, force=True)
                    if ctx.is_stale() or ctx.is_stopped():
                        return
                    time.sleep(min(ahead, PLOTTER_STEP_S * 2))
                    continue
            self._refresh(ctx, temp)
        self._refresh(ctx, temp, force=True)

    # ------------------------------------------------------------------
    def draw_street_labels(self, temp, ctx, data):
        """Street names on roads that were drawn (Z15+)."""
        if ctx.zoom < 15:
            return
        cands = getattr(self.parent, 'street_label_candidates', [])
        if not cands:
            return
        names = data.names([nid for nid, _ in cands])
        placed = []
        seen = set()
        font = self.parent.label_font
        for nid, pts in cands:
            if ctx.is_stopped():
                return
            nm = names.get(nid, (None, None))[0]
            if not nm or nm in seen:
                continue
            x, y = pts[len(pts) // 2]
            if not (30 < x < self.w - 30 and 30 < y < self.h - 30):
                continue
            if any((x - a) ** 2 + (y - b) ** 2 < 80 * 80 for a, b in placed):
                continue
            surf = self.parent.render_label(nm.upper()[:20], font, config.COLOR_TEXT)
            r = surf.get_rect(center=(x, y))
            pygame.draw.rect(temp, config.COLOR_BG, r.inflate(4, 2))
            temp.blit(surf, r)
            placed.append((x, y))
            seen.add(nm)
            if len(placed) >= 40:
                break
        ctx.update_surface(temp)
