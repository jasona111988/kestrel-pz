#!/bin/bash
# Runs one short step of the address database build. Run again until it prints DONE.
cd "$(dirname "$0")"
SRC="${ATLAS_TIGER_SRC:-$HOME/mnt/OSM GPS Prototype/GPS_Spatialite/database/atlas_tiger_addr.sqlite}"
mkdir -p output/tmp
SQLITE_TMPDIR="$PWD/output/tmp" python3 build_addresses.py --src "$SRC" \
    --out output/atlas_nav_addr.sqlite --seconds "${1:-100}" 2>&1 | tee -a output/build_addresses.log | tail -6
