"""
SAT/NAV (nav map program) inside Atlas - Jase, 2026-12-07: "add SAT/NAV under
teletype". Runs atlas_mini/nav on Atlas's own screen. Atlas's knob already
posts key presses (common/input_handler.py), so nav gets a keyboard-only input
handler here: a second GPIO handler would clash with Atlas's edge detection,
and its cleanup would switch Atlas's GPIO off.
"""


def run_nav(screen, shared_state=None):
    """Launch SAT/NAV. Blocks until Back on the nav main menu.
    Returns True if the whole app should quit."""
    from ..common.input_handler import MockInputHandler
    from ..nav.main import main as nav_main
    state = shared_state if shared_state is not None else {}
    had = 'input_handler' in state
    old = state.get('input_handler')
    state['input_handler'] = MockInputHandler()
    try:
        return bool(nav_main(screen=screen, shared_state=state))
    finally:
        if had:
            state['input_handler'] = old
        else:
            state.pop('input_handler', None)
