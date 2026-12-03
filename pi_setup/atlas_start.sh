#!/bin/bash
# Started by atlas.service at power-on. Log: ~/atlas_run.log (this boot's runs)
cd ~
if [ "$(cat /proc/sys/kernel/random/boot_id)" != "$(cat ~/.atlas_boot_id 2>/dev/null)" ]; then
  cat /proc/sys/kernel/random/boot_id > ~/.atlas_boot_id; : > ~/atlas_run.log
fi
echo "=== start $(date +%T) ===" >> ~/atlas_run.log

# --- Update guard (Settings > UPDATE, common/updater.py), 2026-12-03 ---
# Lives here, outside ~/atlas_mini, so a bad update can't break it.
# While a new version is unconfirmed (~/.atlas_update/pending) every start is
# counted. After 3 failed starts the backup is copied back. A start that never
# gets its picture up within 150 s is killed so it counts as failed.
U="$HOME/.atlas_update"
if [ -f "$U/pending" ]; then
  n=$(( $(cat "$U/attempts" 2>/dev/null || echo 0) + 1 ))
  echo "$n" > "$U/attempts"
  rm -f "$U/started"
  if [ "$n" -gt 3 ]; then
    echo "=== update failed to start 3 times: restoring previous version ===" >> ~/atlas_run.log
    B="$U/backup"
    [ -d "$B/files" ] && cp -a "$B/files/." "$HOME/atlas_mini/"
    if [ -f "$B/added.txt" ]; then
      while IFS= read -r f; do
        case "$f" in ""|*..*) ;; *) rm -f -- "$HOME/atlas_mini/$f" ;; esac
      done < "$B/added.txt"
    fi
    mv -f "$U/pending" "$U/rolled_back"
    rm -f "$U/attempts" "$U/started"
    rm -rf "$B"
    sync
  else
    echo "=== update pending: start attempt $n of 3 ===" >> ~/atlas_run.log
    ME=$$
    ( sleep 150
      if [ -f "$U/pending" ] && [ ! -f "$U/started" ]; then
        echo "=== update: no picture after 150 s, stopping this attempt ===" >> ~/atlas_run.log
        kill -9 "$ME"
      fi ) &
  fi
fi

exec env ATLAS_RX_RAW=1 SDL_VIDEODRIVER=kmsdrm python3 -u -m atlas_mini >> ~/atlas_run.log 2>&1
