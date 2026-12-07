"""
SAT NAV Map View — Lightweight entry point for external callers.
Opens the GPS map directly in reduced mode (no SAT NAV menus).
Used by COMM Terminal's MAP button to display mesh nodes on the map.

Usage:
    from ..sat_nav.map_view import run_map_view
    run_map_view(screen, shared_state)
"""
import pygame
from . import config
from ..common.input_handler import create_input_handler
from .screens.gps_map import GPSMapScreen


def run_map_view(screen, shared_state=None):
    """
    Launch GPS map in reduced mode. Blocks until user presses BCK.

    Args:
        screen: Pygame display surface (480x480)
        shared_state: Launcher shared state dict (mesh_nodes, GPS coords, etc.)

    Returns:
        False always (back to caller)
    """
    clock = pygame.time.Clock()

    # Reuse the launcher's shared input_handler when available so we don't
    # double-register GPIO edge detection on the rotary pins. Standalone
    # callers fall back to creating their own.
    if shared_state and shared_state.get('input_handler') is not None:
        input_handler = shared_state['input_handler']
        _owns_input_handler = False
    elif shared_state is not None:
        # inside Atlas: its knob already posts keys; a second GPIO handler
        # would clash with Atlas's and switch it off on cleanup
        from ..common.input_handler import MockInputHandler
        input_handler = MockInputHandler()
        _owns_input_handler = False
    else:
        input_handler = create_input_handler()
        _owns_input_handler = True

    # Build shared_data matching what GPSMapScreen expects
    shared_data = {
        'user_lat': 33.98113,
        'user_lon': -117.38311,
        'dest_lat': None,
        'dest_lon': None,
        'navigating': False,
        'settings': {},
        'override_lat': None,
        'override_lon': None,
        'override_address': None,
        'launcher_shared_state': shared_state,
    }

    # Pull user position: radio GPS, else nav HOME (nav/position.py)
    from .position import my_position
    mine = my_position(shared_state)
    if mine:
        shared_data['user_lat'], shared_data['user_lon'] = mine[0], mine[1]
    elif shared_state and shared_state.get('my_lat') is not None:
        shared_data['user_lat'] = shared_state['my_lat']
        shared_data['user_lon'] = shared_state['my_lon']

        # Pull settings from launcher if available
        master_settings = shared_state.get('master_settings', {})
        shared_data['settings'] = {
            'units': master_settings.get('units', 'miles'),
            'transition_effect': master_settings.get('transition_effect', 'on'),
        }

    # Create map screen in map view mode
    map_screen = GPSMapScreen(screen, map_view_mode=True)
    map_screen.set_shared_data(shared_data)

    # Auto-enable mesh nodes
    map_screen.opt_mesh_nodes = True

    # Default zoom: 11 (~18 mile diameter at typical US latitudes — covers a
    # whole city + outskirts). Center on the user; if a mesh node is farther
    # away, the user can zoom out manually to see it.
    map_screen.center_lat = map_screen.user_lat
    map_screen.center_lon = map_screen.user_lon
    map_screen.zoom = 11

    # Trigger initial render
    map_screen.needs_render = True

    running = True
    last_time = pygame.time.get_ticks()

    while running:
        current_time = pygame.time.get_ticks()
        dt = (current_time - last_time) / 1000.0
        last_time = current_time

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if getattr(event, 'dial', False):
                    input_handler.hold_pressed = True     # phone dial = HOLD
                elif hasattr(input_handler, 'process_keyboard_event'):
                    input_handler.process_keyboard_event(event)

        if not running:
            break

        rotation, select, hold, back = input_handler.poll()

        while rotation:
            map_screen.handle_rotary(rotation)
            rotation = input_handler.get_rotation()
        if select:
            map_screen.handle_rotary_press()
        if hold:
            map_screen.handle_hold()
        if back:
            # step back inside the map first (popup, node cycle, button menu
            # -> zooming); leaves when there is nothing left to close
            map_screen.handle_back()

        # Check if map wants to exit (BCK button pressed)
        if map_screen.next_state is not None:
            map_screen.next_state = None
            running = False
            break

        map_screen.update(dt)
        map_screen.render()
        pygame.display.flip()
        clock.tick(config.FPS)

    # Cleanup
    if hasattr(map_screen, 'renderer') and map_screen.renderer:
        map_screen.renderer.stop()

    if _owns_input_handler:
        input_handler.cleanup()

    return False
