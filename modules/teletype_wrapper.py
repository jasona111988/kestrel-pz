"""
Teletype Module Wrapper for ATLAS Launcher
Teletype reuses the SSTV program's look (curved menu, CRT effects, audio I/O),
so the SSTV folder is put on the import path while it runs, the same way
run_sstv does.
"""
import sys
import os

SSTV_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sstv')


def run_teletype(screen, shared_state=None):
    """Launch Teletype. Blocks until the user presses back.
    Returns True if the whole app should quit."""
    path_added = False
    if SSTV_DIR not in sys.path:
        sys.path.insert(0, SSTV_DIR)
        path_added = True
    try:
        from ..teletype.teletype_app import TeletypeApp
        app = TeletypeApp(screen=screen, shared_state=shared_state)
        app.run()
        return getattr(app, '_quit_app', False)
    finally:
        if path_added and SSTV_DIR in sys.path:
            sys.path.remove(SSTV_DIR)
