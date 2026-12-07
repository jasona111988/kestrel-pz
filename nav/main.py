#!/usr/bin/env python3
"""
ATLAS SSTV - Global Position Terminal
Main entry point

Modified for ATLAS Launcher integration:
  - main(screen=None, shared_state=None): if screen provided, skip pygame.init()/set_mode()
  - shared_state: launcher dict for inter-module communication (mesh nodes, GPS, etc.)
  - Returns True (quit app) or False (back to menu)
  - No sys.exit(), conditional pygame.quit()

Hardware inputs:
  - Rotary encoder (rotate + press)
  - Dedicated back button
  - Hold action (spacebar on keyboard)

Desktop testing:
  - UP/DOWN arrows = rotate
  - ENTER = select
  - SPACE = hold/menu action
  - ESC = back
"""

import pygame
import sys
import time
from . import config
from .state_manager import StateManager
from ..common.input_handler import create_input_handler


_SLOW_FRAME_S = 0.12          # log frames slower than this (Pi perf check)
_last_slow_log = [0.0]


def _slow_log(sm, t0, t1, t2, t3):
    if t3 - t0 < _SLOW_FRAME_S or t3 - _last_slow_log[0] < 1.0:
        return
    _last_slow_log[0] = t3
    extra = ''
    scr = sm.screens.get(sm.current_state) if hasattr(sm, 'screens') else None
    pn = getattr(scr, 'pan_nav', None)
    if pn is not None and pn.is_active():
        extra = f' pan_nav={pn.state}'
    print(f"[nav-perf] slow frame {1000*(t3-t0):.0f} ms (update {1000*(t1-t0):.0f}"
          f" render {1000*(t2-t1):.0f} flip {1000*(t3-t2):.0f}) {sm.current_state}{extra}",
          flush=True)


def _refresh_mesh(shared_state, state_manager):
    mesh = shared_state.get('mesh_service')
    if mesh is None or not getattr(mesh, 'connected', False):
        return
    try:
        shared_state['mesh_nodes'] = mesh.get_positioned_nodes()
        from .position import gps_position
        p = gps_position(shared_state, mesh)
        if p:          # our radio's GPS moved us
            shared_state['my_lat'], shared_state['my_lon'] = p
            state_manager.shared_data['user_lat'], state_manager.shared_data['user_lon'] = p
            m = state_manager.screens.get(config.STATE_GPS_MAP)
            if m is not None:
                m.user_lat, m.user_lon = p
    except Exception as e:
        print(f"[nav] mesh refresh: {e}", flush=True)


def main(screen=None, shared_state=None):
    """
    Main application entry point.
    
    Args:
        screen: Pygame display surface. If None, creates own display (standalone mode).
        shared_state: Launcher shared state dict for inter-module communication.
                      Contains mesh_nodes, GPS coords, etc. None in standalone mode.
    
    Returns:
        True if the whole app should quit (window closed)
        False if user just pressed back (return to menu)
    """
    _owns_display = screen is None
    _quit_app = False

    if _owns_display:
        pygame.init()
        screen = pygame.display.set_mode((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        pygame.display.set_caption("ATLAS - Global Position Terminal")
        # standalone: use the Atlas colour theme (AMBER / GREEN / B&W)
        try:
            from ..common import config as _atlas_cfg
            from ..common import theme as _theme
            _theme.load_from_settings(_atlas_cfg.load_master_settings())
        except Exception as e:
            print(f"Theme not loaded: {e}")

    clock = pygame.time.Clock()

    # When launched from the ATLAS launcher, reuse its input_handler so we
    # don't double-register GPIO edge detection on the rotary pins. In
    # standalone mode, create our own.
    if shared_state and shared_state.get('input_handler') is not None:
        input_handler = shared_state['input_handler']
        _owns_input_handler = False
    else:
        input_handler = create_input_handler()
        _owns_input_handler = True

    state_manager = StateManager(screen, shared_state=shared_state)

    if _owns_display:
        print("=" * 60)
        print("ATLAS - GLOBAL POSITION TERMINAL")
        print("=" * 60)
        print("Controls:")
        print("  ROTATE     - Navigate / Pan / Zoom")
        print("  SELECT     - Confirm / Activate")
        print("  HOLD       - Open menu (in PAN/NAV mode)")
        print("  BACK       - Return to previous screen")
        print()
        print("Desktop testing:")
        print("  UP/DOWN    - Simulate rotation")
        print("  ENTER      - Simulate select")
        print("  SPACE      - Simulate hold/menu")
        print("  ESC        - Simulate back")
        print("=" * 60)

    running = True
    last_time = pygame.time.get_ticks()
    last_mesh_refresh = 0.0

    while running:
        # Delta time
        current_time = pygame.time.get_ticks()
        dt = (current_time - last_time) / 1000.0
        last_time = current_time

        # Process pygame events
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                _quit_app = True
                running = False
            elif (event.type in (pygame.KEYDOWN, pygame.KEYUP)
                  and not state_manager.transition.active
                  and getattr(state_manager.get_current_screen(), 'wants_text', False)):
                # a T9 ring is open (address entry): it reads the raw keys
                state_manager.get_current_screen().handle_text_event(event)
            elif event.type == pygame.KEYDOWN:
                if getattr(event, 'dial', False):
                    # rotary phone dial: any number = HOLD (the knob has no
                    # third gesture: click = select, held = back)
                    input_handler.hold_pressed = True
                elif hasattr(input_handler, 'process_keyboard_event'):
                    input_handler.process_keyboard_event(event)

        if not running:
            break

        # Poll hardware/mock inputs
        rotation, select, hold, back = input_handler.poll()

        # Handle rotation: every knob click queued since the last frame, not
        # one per frame (on the Pi a fast turn used to trail behind, Jase
        # saw PAN/NAV lag 2026-12-07)
        while rotation:
            state_manager.handle_rotary(rotation)
            rotation = input_handler.get_rotation()

        # Handle select press
        if select:
            state_manager.handle_rotary_press()

        # Handle hold press (spacebar)
        if hold:
            state_manager.handle_hold()

        # Handle back press
        if back:
            if state_manager.current_state == config.STATE_MAIN_MENU:
                # Inside Atlas: Back on the nav main menu = back to Atlas's menu.
                # Standalone test: EXIT MAP? (NO / YES); Back again = NO
                menu = state_manager.get_current_screen()
                if shared_state is not None:
                    running = False
                elif menu is not None and hasattr(menu, 'open_exit_confirm'):
                    if menu.exit_confirm:
                        menu.close_exit_confirm()
                    else:
                        menu.open_exit_confirm()
                else:
                    running = False
            else:
                state_manager.handle_back()

        # EXIT MAP? answered YES
        if (state_manager.current_state == config.STATE_MAIN_MENU and
                getattr(state_manager.get_current_screen(), 'exit_requested', False)):
            running = False

        # Mesh friends for the map: positions from the mesh service every 5 s
        if shared_state is not None and time.time() - last_mesh_refresh > 5:
            last_mesh_refresh = time.time()
            _refresh_mesh(shared_state, state_manager)

        # Update
        _t0 = time.perf_counter()
        state_manager.update(dt)

        # Render
        _t1 = time.perf_counter()
        state_manager.render()
        _t2 = time.perf_counter()
        pygame.display.flip()
        _t3 = time.perf_counter()
        _slow_log(state_manager, _t0, _t1, _t2, _t3)

        # Cap framerate
        clock.tick(config.FPS)

    # Cleanup - stop renderer threads and close DB connections
    state_manager.cleanup()

    if _owns_input_handler:
        input_handler.cleanup()
    if _owns_display:
        pygame.quit()
        sys.exit(0)

    return _quit_app


if __name__ == "__main__":
    main()
