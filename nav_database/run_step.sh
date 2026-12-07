#!/bin/bash
# Runs one ~150 s step of the map database build. Run again until it prints DONE.
cd "$(dirname "$0")"
SRC="${ATLAS_ROADS_SRC:-$HOME/mnt/OSM GPS Prototype/GPS_Spatialite/database/atlas_usa_roads.sqlite}"
mkdir -p output/tmp
SQLITE_TMPDIR="$PWD/output/tmp" python3 build_roads.py --src "$SRC" \
    --out output/atlas_nav_map.sqlite --workers 3 --seconds "${1:-100}" 2>&1 | tee -a output/build_roads.log | tail -6
