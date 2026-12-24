"""
SSTV Module Wrapper for ATLAS Launcher
Launches SSTV Transceiver as a blocking module.
SSTV takes over the event loop and rendering until the user exits back.
"""
import sys
import os

SSTV_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sstv')


def run_sstv(screen, shared_state=None):
    """
    Launch SSTV transceiver. Blocks until user presses back.

    Args:
        screen: Pygame display surface (480x480)
        shared_state: launcher shared state (lets SSTV hand over to Teletype)

    Returns:
        True if the whole app should quit (window closed)
        False if user just pressed back (return to menu)
    """
    # Add SSTV directory to path so its imports resolve
    path_added = False
    if SSTV_DIR not in sys.path:
        sys.path.insert(0, SSTV_DIR)
        path_added = True

    try:
        # Import SSTV app (uses SSTV's own config, components, etc.)
        from main import SSTVApp

        # Create with launcher's screen (skips pygame.init/set_mode)
        app = SSTVApp(screen=screen, shared_state=shared_state)
        app.run()

        # Check if user closed the window vs pressed back
        return getattr(app, '_quit_app', False)

    finally:
        # the PTT button always goes back to the radio (sstv/main.py _sync_shutter)
        try:
            from ..common import radio_modem
            radio_modem.claim_shutter(None)
        except Exception:
            pass
        # Clean up sys.path
        if path_added and SSTV_DIR in sys.path:
            sys.path.remove(SSTV_DIR)
