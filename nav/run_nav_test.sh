#!/bin/bash
# Test the nav (map) program on the real screen (Jase, 2026-12-07).
# Copy to ~/run_nav_test.sh on the Pi and start it detached:
#   setsid nohup ~/run_nav_test.sh > /dev/null 2>&1 < /dev/null &
# Stops Atlas (atlas.service), runs nav full screen, and when nav exits
# (Back on the nav main menu, a crash, or the 60 min limit) starts Atlas again
# the same way it starts at power-on. Log: ~/nav_test.log
LOG="$HOME/nav_test.log"
LIMIT_S=3600
echo "=== nav test $(date '+%F %T') ===" >> "$LOG"

restore() {
  echo "--- restoring Atlas $(date +%T) ---" >> "$LOG"
  # at boot getty@tty1 is not running; stopping Atlas started it
  sudo -n systemctl stop getty@tty1.service >> "$LOG" 2>&1
  sudo -n systemctl start atlas.service >> "$LOG" 2>&1
  echo "atlas: $(systemctl is-active atlas.service)" >> "$LOG"
}
trap restore EXIT

sudo -n systemctl stop atlas.service >> "$LOG" 2>&1
sudo -n systemctl stop getty@tty1.service >> "$LOG" 2>&1
sleep 1

cd ~
NAV_TEST_MAX_S=$LIMIT_S SDL_VIDEODRIVER=kmsdrm \
  timeout -k 15 $((LIMIT_S + 30)) python3 -u -m atlas_mini.nav.pi_run >> "$LOG" 2>&1
echo "--- nav exited with code $? at $(date +%T) ---" >> "$LOG"
