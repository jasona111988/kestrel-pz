"""
Run ComRad on its own (it is not in the Atlas main menu yet):

    cd ~ && SDL_VIDEODRIVER=kmsdrm python3 -m atlas_mini.comrad

On the Pi use comrad/run_comrad.sh: it stops Atlas first (the screen, knob
and sound card can only have one owner) and starts Atlas again afterwards.
Same controls as Atlas: knob turns, press = select, hold = back; arrows /
Enter / Esc on a keyboard; `echo enter > ~/atlas_keys` over SSH.
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)                  # atlas_mini
ROOT = os.path.dirname(PKG)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
SSTV = os.path.join(PKG, 'sstv')
if SSTV not in sys.path:
    sys.path.insert(0, SSTV)                 # Atlas's SSTV look + radio code (read-only)

import pygame  # noqa: E402

from atlas_mini.common import config as AC  # noqa: E402
from atlas_mini.common import theme  # noqa: E402


def main():
    try:
        from atlas_mini.common import memory as _memory      # same malloc settings as Atlas
        _memory.setup() if hasattr(_memory, 'setup') else None
    except Exception:
        pass
    ms = AC.load_master_settings()
    theme.load_from_settings(ms)
    theme.apply_crt(ms)
    theme.install_flip_hook()
    from atlas_mini.common import screen_rotate   # screen mounted on its side
    screen_rotate.install(ms)
    pygame.init()
    try:
        pygame.mixer.quit()               # Atlas plays sound with aplay; free the card
    except Exception:
        pass
    info = pygame.display.Info()
    if info.current_w and info.current_w <= 800:
        try:
            screen = pygame.display.set_mode((AC.SCREEN_WIDTH, AC.SCREEN_HEIGHT), pygame.FULLSCREEN)
        except Exception:
            screen = pygame.display.set_mode((AC.SCREEN_WIDTH, AC.SCREEN_HEIGHT))
    else:
        screen = pygame.display.set_mode((AC.SCREEN_WIDTH, AC.SCREEN_HEIGHT))
    pygame.display.set_caption('COMRAD')
    try:
        pygame.mouse.set_visible(False)
        pygame.event.set_blocked([pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN,
                                  pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL])
    except Exception:
        pass
    try:
        from atlas_mini.common import remote_keys
        remote_keys.start()               # echo enter > ~/atlas_keys, `shot` = screenshot
    except Exception as e:
        print(f'Remote keys unavailable: {e}')
    from atlas_mini.common.input_handler import create_input_handler
    ih = create_input_handler()
    try:
        from atlas_mini.common import rotary_dial
        rotary_dial.start()
    except Exception as e:
        print(f'Rotary dial unavailable: {e}')
    try:
        from atlas_mini.common import haptic
        haptic.install(ms)
    except Exception:
        pass
    from atlas_mini.comrad.app import ComRadApp
    t0 = time.time()
    app = ComRadApp(screen, None)
    print(f'[COMRAD] started in {time.time() - t0:.1f}s', flush=True)
    try:
        app.run()
    finally:
        try:
            ih.cleanup()
        except Exception:
            pass
        pygame.quit()


if __name__ == '__main__':
    main()
