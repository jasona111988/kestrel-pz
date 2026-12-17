"""
ComRad Module Wrapper for ATLAS Launcher (Jase, 2026-12-17)
ComRad lives under COMM TERMINAL on the main menu. It uses the SSTV look and
radio code, so the SSTV folder is on the import path while it runs (as for
Teletype). The background service (inbox poller, heartbeat, outbox) is
started by the launcher and shared through shared_state['comrad_service'].
"""
import os
import sys

SSTV_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sstv')


def run_comrad(screen, shared_state=None):
    """Launch ComRad. Blocks until the user leaves it.
    Returns True if the whole app should quit."""
    path_added = False
    if SSTV_DIR not in sys.path:
        sys.path.insert(0, SSTV_DIR)
        path_added = True
    try:
        from ..comrad.app import ComRadApp
        app = ComRadApp(screen=screen, shared_state=shared_state)
        app.run()
        return getattr(app, '_quit_app', False)
    finally:
        if path_added and SSTV_DIR in sys.path:
            sys.path.remove(SSTV_DIR)
