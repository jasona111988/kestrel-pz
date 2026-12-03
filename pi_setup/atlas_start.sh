#!/bin/bash
# Started by atlas.service at power-on. Log: ~/atlas_run.log (this boot's runs)
cd ~
if [ "$(cat /proc/sys/kernel/random/boot_id)" != "$(cat ~/.atlas_boot_id 2>/dev/null)" ]; then
  cat /proc/sys/kernel/random/boot_id > ~/.atlas_boot_id; : > ~/atlas_run.log
fi
echo "=== start $(date +%T) ===" >> ~/atlas_run.log
exec env ATLAS_RX_RAW=1 SDL_VIDEODRIVER=kmsdrm python3 -u -m atlas_mini >> ~/atlas_run.log 2>&1
