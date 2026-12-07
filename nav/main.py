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
from . import config
from .state_manager import StateManager
from ..common.input_handler import create_input_handler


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

        # Handle rotation
        if rotation:
            state_manager.handle_rotary(rotation)

        # Handle select press
        if select:
            state_manager.handle_rotary_press()

        # Handle hold press (spacebar)
        if hold:
            state_manager.handle_hold()

        # Handle back press
        if back:
            if state_manager.current_state == config.STATE_MAIN_MENU:
                # Back on main menu = exit to launcher (or quit if standalone)
                running = False
            else:
                state_manager.handle_back()

        # Update
        state_manager.update(dt)

        # Render
        state_manager.render()
        pygame.display.flip()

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
