#!/bin/bash
# SSTV Transceiver - Raspberry Pi 5 Setup Script
# Run with: bash setup_pi.sh

set -e
echo "=== SSTV Transceiver Setup for Raspberry Pi 5 ==="

# System dependencies
echo "[1/4] Installing system packages..."
sudo apt-get update
sudo apt-get install -y \
    python3-pygame \
    python3-numpy \
    python3-pil \
    portaudio19-dev \
    python3-pyaudio \
    libasound2-dev

# Python packages (if not from apt)
echo "[2/4] Installing Python packages..."
pip3 install --break-system-packages pygame numpy Pillow PyAudio 2>/dev/null || true

# Create images directory
echo "[3/4] Creating directories..."
mkdir -p ~/sstv_images

# Test audio
echo "[4/4] Testing audio..."
if python3 -c "import pyaudio; pa = pyaudio.PyAudio(); print(f'Audio devices: {pa.get_device_count()}'); pa.terminate()"; then
    echo "Audio OK"
else
    echo "WARNING: PyAudio not working. Check audio configuration."
    echo "Try: sudo raspi-config -> System Options -> Audio"
fi

echo ""
echo "=== Setup Complete ==="
echo "Run with: cd sstv_transceiver && python3 main.py"
echo ""
echo "Put images to transmit in ~/sstv_images/"
echo "Put WAV files to decode in ~/sstv_images/"
echo ""
echo "Controls:"
echo "  UP/DOWN    - Navigate menu"
echo "  LEFT/RIGHT - Change TX mode"
echo "  ENTER      - Select"
echo "  R          - Start/Stop RX"
echo "  T          - Transmit"
echo "  S          - Save image"
echo "  W          - Toggle waterfall"
echo "  L          - Load WAV"
echo "  ESC        - Stop/Quit"
