#!/bin/sh
# Speech-to-text for Atlas (MIC on the T9 ring, TALK in the LoRa chat), 2026-12-07.
# Run once on every unit / the master Pi as the atlasmini user (NOT with sudo):
#     sh ~/atlas_mini/pi_setup/install_speech.sh
# Offline: put the two wheels and the model .tar.bz2 in one folder and pass it:
#     sh ~/atlas_mini/pi_setup/install_speech.sh /media/usb/speech
#
# 1. sherpa-onnx into the Python Atlas runs with (system python3, user site).
#    --no-deps: sherpa-onnx only needs sherpa-onnx-core; this keeps pip from
#    replacing the apt numpy that pygame / picamera2 are built against.
# 2. The model (int8 encoder/decoder/joiner + tokens.txt only, ~43 MB) into
#    ~/atlas_models/ (outside the app folder: updates never touch it).
# 3. earlyoom with pi_setup/earlyoom.default (offline: earlyoom_*.deb in the folder).
set -e
VER=2.0.3
NAME=sherpa-onnx-streaming-zipformer-en-20M-2023-02-17
URL=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$NAME.tar.bz2
SRC=${1:-}
DEST=$HOME/atlas_models/$NAME

if [ -n "$SRC" ]; then
    pip install --user --break-system-packages --no-deps --no-index --find-links "$SRC" \
        sherpa-onnx==$VER sherpa-onnx-core==$VER
else
    pip install --user --break-system-packages --no-deps sherpa-onnx==$VER sherpa-onnx-core==$VER
fi
python3 -c "import sherpa_onnx; print('sherpa-onnx OK')"

mkdir -p "$DEST"
if [ ! -f "$DEST/encoder-epoch-99-avg-1.int8.onnx" ]; then
    TMP=$(mktemp -d)
    if [ -n "$SRC" ] && [ -f "$SRC/$NAME.tar.bz2" ]; then
        cp "$SRC/$NAME.tar.bz2" "$TMP/"
    else
        wget -q -O "$TMP/$NAME.tar.bz2" "$URL"
    fi
    tar xjf "$TMP/$NAME.tar.bz2" -C "$TMP" \
        "$NAME/encoder-epoch-99-avg-1.int8.onnx" "$NAME/decoder-epoch-99-avg-1.int8.onnx" \
        "$NAME/joiner-epoch-99-avg-1.int8.onnx" "$NAME/tokens.txt"
    mv "$TMP/$NAME"/* "$DEST/"
    rm -rf "$TMP"
fi
ls -la "$DEST"

# 3. earlyoom: last-resort memory safety net (kills the speech helper, never
#    Atlas) - added after the 2026-12-07 freeze. Needs sudo (passwordless).
HERE=$(cd "$(dirname "$0")" && pwd)
if ! command -v earlyoom >/dev/null 2>&1; then
    if [ -n "$SRC" ] && ls "$SRC"/earlyoom_*.deb >/dev/null 2>&1; then
        sudo apt-get install -y "$SRC"/earlyoom_*.deb
    else
        sudo apt-get install -y earlyoom
    fi
fi
sudo cp "$HERE/earlyoom.default" /etc/default/earlyoom
sudo systemctl enable earlyoom
sudo systemctl restart earlyoom
systemctl is-active earlyoom
sync
echo "Speech-to-text installed. Test: python3 ~/atlas_mini/common/speech_helper.py --wav some_16k.wav"
