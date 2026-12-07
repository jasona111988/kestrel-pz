#!/usr/bin/env python3
"""Headless test of the Pi map drawing: renders a few places/zooms,
times each, reports peak memory, saves PNGs. Run from the folder that
holds atlas_mini:  python3 atlas_mini/nav_database/test_render.py OUTDIR"""
import os
import sys
import time
import resource

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(here)))  # folder holding atlas_mini
import pygame  # noqa: E402
pygame.init()
pygame.display.set_mode((480, 480))

from atlas_mini.nav.screens.gps_map_renderer import GPSMapRenderer  # noqa: E402
from atlas_mini.nav import config  # noqa: E402
from atlas_mini.nav.geocoder import TigerGeocoder  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else '.'
os.makedirs(out, exist_ok=True)
print("map db:", config.ROADS_DB)
print("addr db:", config.TIGER_DB)

PLACES = [
    ("riverside", 33.98113, -117.38311, [6, 9, 12, 14, 16]),
    ("los_angeles", 34.0522, -118.2437, [12, 14]),
    ("manhattan", 40.758, -73.9855, [14, 16]),
    ("chicago", 41.8781, -87.6298, [11]),
]
opts = dict(opt_highways=True, opt_streets=False, opt_city_names=True,
            opt_street_labels=True, opt_fwy_labels=True, opt_lakes=True,
            opt_rivers=True, opt_streams=False, opt_states=True)

r = GPSMapRenderer(480, 480, config.ROADS_DB, config.TIGER_DB)
rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
for name, lat, lon, zooms in PLACES:
    for z in zooms:
        o = dict(opts, user_lat=lat, user_lon=lon)
        t = time.time()
        r.trigger_render(lat, lon, z, o)
        r.render_thread.join(120)
        dt = time.time() - t
        surf = r.get_surface()
        pygame.image.save(surf, os.path.join(out, f"{name}_z{z}.png"))
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(f"{name:12s} z{z:2d}  {dt:5.2f} s  peak RSS {rss/1024:.0f} MB  "
              f"notice={r.notice}", flush=True)

g = TigerGeocoder(config.TIGER_DB)
for q in [("3900 MAIN ST", "CA", None, "RIVERSIDE"), ("1600 PENNSYLVANIA AVE", "DC", None, None),
          ("350 5TH AVE", "NY", "10118", None)]:
    t = time.time()
    res = g.geocode(q[0], q[1], zip_code=q[2], city=q[3])
    print("geocode", q, "->", res, f"{time.time()-t:.2f} s")
t = time.time()
print("search 'MAG' CA:", g.search_streets("MAG", "CA", city="RIVERSIDE", limit=5), f"{time.time()-t:.2f} s")
