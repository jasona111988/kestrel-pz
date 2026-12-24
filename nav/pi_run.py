"""
Run the nav (map) program on its own on the Pi's real screen, for testing
before it is in the Atlas menu (Jase, 2026-12-07).

    SDL_VIDEODRIVER=kmsdrm python3 -u -m atlas_mini.nav.pi_run

Started by ~/run_nav_test.sh, which stops Atlas first and starts it again
when this exits. Same display set-up as Atlas (480x480 full screen, no mouse
pointer, colour theme from Settings). Inputs:
  knob turn / Up-Down arrows   = rotate
  knob click / Enter           = select
  knob held 0.4 s / Esc        = back (back on the nav main menu = quit)
  dial any number / Space      = HOLD (PAN/NAV popup menu)
  ~/atlas_keys remote keys + `shot` screenshots, as in Atlas
Safety: quits by itself after NAV_TEST_MAX_S (default 60 min).
"""
import os
import sys
import threading
import time

import pygame

MAX_S = float(os.environ.get('NAV_TEST_MAX_S', 3600))


def _timeout():
    time.sleep(MAX_S)
    print(f"[nav-test] {MAX_S:.0f} s limit reached, quitting", flush=True)
    try:
        pygame.event.post(pygame.event.Event(pygame.QUIT))
    except Exception:
        pass
    time.sleep(10)          # main loop stuck? leave anyway
    print("[nav-test] forced exit", flush=True)
    os._exit(3)


def run():
    pygame.init()
    try:
        pygame.mixer.quit()          # don't hold the sound card
    except Exception:
        pass
    from . import config
    try:
        from ..common import config as atlas_cfg, screen_rotate   # screen mounted on its side
        screen_rotate.install(atlas_cfg.load_master_settings())
    except Exception as e:
        print(f"[nav-test] screen turn off: {e}", flush=True)
    try:
        screen = pygame.display.set_mode((config.SCREEN_WIDTH, config.SCREEN_HEIGHT),
                                         pygame.FULLSCREEN)
    except Exception:
        screen = pygame.display.set_mode((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
    pygame.mouse.set_visible(False)
    try:
        from ..common import config as atlas_cfg
        from ..common import theme
        theme.load_from_settings(atlas_cfg.load_master_settings())
    except Exception as e:
        print(f"[nav-test] theme not loaded: {e}", flush=True)
    try:
        from ..common import remote_keys
        remote_keys.start()
    except Exception as e:
        print(f"[nav-test] remote keys off: {e}", flush=True)
    try:
        from ..common import rotary_dial
        rotary_dial.start()
    except Exception as e:
        print(f"[nav-test] dial off: {e}", flush=True)
    threading.Thread(target=_timeout, daemon=True, name='nav-timeout').start()

    print("[nav-test] nav running", flush=True)
    from .main import main
    main(screen=screen)
    print("[nav-test] nav closed", flush=True)
    pygame.quit()


if __name__ == '__main__':
    run()
    sys.exit(0)
