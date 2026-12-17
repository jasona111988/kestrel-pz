#!/bin/bash
# ComRad on its own (not in the Atlas menu yet). Stops Atlas first (the
# screen, knob and sound card can only have one owner), runs ComRad full
# screen, and starts Atlas again when ComRad ends - also if this SSH window
# closes or ComRad crashes.   Run:  bash ~/atlas_mini/comrad/run_comrad.sh
cd ~
restart_atlas() { echo "Starting Atlas again..."; sudo systemctl start atlas; }
trap restart_atlas EXIT
trap 'exit 1' HUP INT TERM
echo "Stopping Atlas..."
sudo systemctl stop atlas
sleep 1
SDL_VIDEODRIVER=kmsdrm python3 -u -m atlas_mini.comrad 2>&1 | tee ~/comrad_run.log
