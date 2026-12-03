#!/usr/bin/env python3
"""
ATLAS Comm Terminal (standalone)
LoRa / Meshtastic mesh chat terminal.

Inside the launcher this module is opened by modules/comm_wrapper.py.
Standalone (for testing), from the folder that contains atlas_mini:
  python3 -m atlas_mini.comm_terminal.main

Keyboard: arrows = turn knob, ENTER = press, ESC = back / quit
"""

import sys
import os

# Add parent directory to path for standalone execution
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    from comm_terminal.lora_terminal import LoRaTerminal
    app = LoRaTerminal()
    app.run()


if __name__ == "__main__":
    main()
