"""
EMD (Experimental Medical Database, Nurse Gladys) - hidden easter egg
(Jase, 2026-11-30): it is not listed anywhere; dialling 911 or 999 on the
main menu opens it (main.py SECRET_CODES). It runs in place of the Atlas UI
on the launcher's own screen, like SSTV / Teletype, and returns to the menu.

The program lives in atlas_mini/Atlas_EMD (copied from the big launcher's
atlas_launcher_CLAUDE/Atlas_EMD once its content is finished). Until that
folder exists this does nothing and returns to the menu.
"""
import os
import sys

EMD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       'Atlas_EMD')


def available():
    return os.path.exists(os.path.join(EMD_DIR, 'nursev3.py'))


def run_emd(screen, shared_state=None):
    """Blocks until the user backs out. True = quit the whole app."""
    if not available():
        print("[EMD] Atlas_EMD not installed yet", flush=True)
        return False
    path_added = False
    if EMD_DIR not in sys.path:
        sys.path.insert(0, EMD_DIR)
        path_added = True
    try:
        import nursev3
        master = (shared_state or {}).get('master_settings') or {}
        # colour theme + CRT settings: nursev3's COLOR_* follow THEME like
        # every other program (common/theme.py rewrites amber colours)
        try:
            from ..common import theme
            if not getattr(nursev3, '_atlas_theme_registered', False):
                theme.register(vars(nursev3))      # once: keeps the amber originals
                nursev3._atlas_theme_registered = True
            theme.apply_crt(master)
            if hasattr(nursev3, '_refresh_derived'):
                nursev3._refresh_derived()
        except Exception as e:
            print(f"[EMD] theme: {e}", flush=True)
        app = nursev3.NurseGladysApp(screen=screen, master_settings=master,
                                     data_dir=EMD_DIR, input_handler=None)
        return bool(app.run())
    finally:
        if path_added and EMD_DIR in sys.path:
            sys.path.remove(EMD_DIR)
