"""
ATLAS Launcher - Main Entry Point
Owns the Pygame lifecycle, display, and main loop.
Runs dot-matrix intro animation, then hands off to state manager for menu navigation.

Usage:
    python -m atlas_mini
    or
    python atlas_mini/main.py
"""
import os
import pygame
import sys
import time

from .common import memory as _memory
_memory.setup()     # before any thread starts (memory leak fix 2026-12-07)

from .common import config
from .common.input_handler import create_input_handler
from .common.crt_effects import draw_round_mask
from .state_manager import LauncherStateManager
from .intro import run_intro

# Module launchers - maps state keys to launch functions
# Each function takes (screen, shared_state) and returns True (quit app) or False (back to menu)
MODULE_LAUNCHERS = {}

try:
    from .modules.sstv_wrapper import run_sstv
    MODULE_LAUNCHERS[config.STATE_MODULE_SSTV] = run_sstv
except ImportError:
    print("SSTV module not available")

try:
    from .modules.comm_wrapper import run_comm
    MODULE_LAUNCHERS[config.STATE_MODULE_COMM] = run_comm
except ImportError:
    print("COMM module not available")

try:
    from .modules.teletype_wrapper import run_teletype
    MODULE_LAUNCHERS[config.STATE_MODULE_TELETYPE] = run_teletype
except ImportError as e:
    print(f"TELETYPE module not available: {e}")

try:  # SAT/NAV map program, under TELETYPE (Jase, 2026-12-07)
    from .modules.nav_wrapper import run_nav
    MODULE_LAUNCHERS[config.STATE_MODULE_NAV] = run_nav
except ImportError as e:
    print(f"SAT/NAV module not available: {e}")

try:  # ComRad messenger, under COMM TERMINAL (Jase, 2026-12-17)
    from .modules.comrad_wrapper import run_comrad
    MODULE_LAUNCHERS[config.STATE_MODULE_COMRAD] = run_comrad
except ImportError as e:
    print(f"ComRad module not available: {e}")

try:  # EMD medical database: hidden easter egg, not in any menu (Jase, 2026-11-30)
    from .modules.emd_wrapper import run_emd
    MODULE_LAUNCHERS[config.STATE_MODULE_EMD] = run_emd
except ImportError as e:
    print(f"EMD module not available: {e}")

# Dialled on the main menu, these open a hidden program. No box shows the
# digits; a digit that can't continue a code acts as a normal shortcut
# (1-5: SSTV, COMM, TELETYPE, SAT/NAV, SETTINGS).
SECRET_CODES = {'911': config.STATE_MODULE_EMD, '999': config.STATE_MODULE_EMD}
SECRET_GAP_S = 4.0       # max time between the digits of a code

# Modules can ask to jump straight to another module (SSTV <-> Teletype) by
# setting shared_state['next_module'] = (module name, options) before exiting.
MODULE_NAMES = {
    'sstv': config.STATE_MODULE_SSTV,
    'comm': config.STATE_MODULE_COMM,
    'teletype': config.STATE_MODULE_TELETYPE,
    'nav': config.STATE_MODULE_NAV,
    'comrad': config.STATE_MODULE_COMRAD,
}



def _bt(what):
    """Boot timing line in ~/atlas_run.log (seconds since power-on)."""
    t = time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, "CLOCK_BOOTTIME") else time.monotonic()
    print(f"[boot {t:6.2f}s] {what}", flush=True)


def _preload_graphics():
    """Load the graphics driver libraries (Mesa/LLVM, ~150 MB) while the boot
    static is still on screen. Opening the display used to load them, which
    left the screen black for ~3 s after the boot static (measured on the Pi,
    2026-11-28)."""
    import ctypes
    import glob as _glob
    libs = ['libEGL.so.1', 'libGLESv2.so.2', 'libgbm.so.1']
    libs += _glob.glob('/usr/lib/aarch64-linux-gnu/libgallium-*.so')
    for lib in libs:
        try:
            ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
        except OSError:
            pass


_boot_static_stopped = [False]


def _stop_boot_static():
    """Stop the early-boot static player (boot/fb_static.py) and its sound.
    Atlas's own picture is already up by then, so there is no gap."""
    import subprocess
    if _boot_static_stopped[0]:
        return
    _boot_static_stopped[0] = True
    import signal
    # The player (same user) left its pid and its sound's pid here. Stopping
    # it directly takes milliseconds; the static sound must have let go of the
    # sound card before the logo sound can start (one sound at a time).
    pids = []
    try:
        with open('/run/atlas/bootstatic.pids') as f:
            pids = [int(x) for x in f.read().split()]
    except Exception:
        pass
    try:
        open('/run/atlas/stop', 'w').close()     # the player checks every frame
    except Exception:
        pass
    for pid in reversed(pids):           # (works too when it runs as our user)
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    def _alive(pid):
        try:
            with open(f'/proc/{pid}/stat') as f:
                return f.read().split(') ')[-1][:1] not in ('Z', 'X')   # zombie = gone
        except OSError:
            return False
    for _ in range(30):
        if not any(_alive(p) for p in pids):
            break
        time.sleep(0.03)
    if not pids:
        try:
            subprocess.Popen(['sudo', '-n', 'systemctl', 'stop', 'atlas-bootstatic.service'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    _bt('boot static stopped')


def _quit_boot_screen():
    """Stop the Plymouth boot static, keeping its last frame on screen, so the
    hand-over to Atlas has no black gap (Jase, 2026-11-28)."""
    import shutil
    import subprocess
    if not shutil.which('plymouth'):
        return
    try:
        # (as root: a normal user can't even --ping the boot screen daemon)
        r = subprocess.run(['sudo', '-n', 'plymouth', '--ping'], timeout=3)
        if r.returncode != 0:
            return
        subprocess.run(['sudo', '-n', 'plymouth', 'quit', '--retain-splash'], timeout=8)
        for _ in range(30):      # wait until it has really let go of the screen
            if subprocess.run(['sudo', '-n', 'plymouth', '--ping'], timeout=3).returncode != 0:
                break
            time.sleep(0.1)
    except Exception as e:
        print(f"Boot screen hand-over: {e}")


def main():
    """Main launcher entry point"""
    # Load master settings and the colour theme first (no display needed), so
    # the boot static can be picked up in the right colour
    master_settings = config.load_master_settings()
    # Settings > UPDATE: note a rollback done by ~/atlas_start.sh (Jase, 2026-12-03)
    try:
        from .common import updater
    except Exception as e:
        updater = None
        print(f"Updater unavailable: {e}")
    if updater:
        updater.note_boot()
    from .common import theme
    theme.load_from_settings(master_settings)
    theme.apply_crt(master_settings)
    theme.install_flip_hook()
    # The screen is mounted on its side: turn the picture (before any other hook
    # on pygame.display, Jase 2026-12-23)
    from .common import screen_rotate
    screen_rotate.install(master_settings)

    # Same static frames the boot screen shows; loaded before taking over the
    # screen so the static carries on without a pause
    from .intro import load_boot_static
    boot_static = load_boot_static(master_settings.get('color_scheme', 'amber'))
    _bt('static loaded')
    _preload_graphics()
    _bt('graphics libraries loaded')
    _quit_boot_screen()      # only matters if the old Plymouth boot screen is in use

    pygame.init()
    # pygame.init() also opens the sound card through its mixer and keeps it
    # open, which blocked the logo sound (and any other player) with "device
    # busy". Atlas plays sound through aplay/PyAudio, so release it.
    try:
        pygame.mixer.quit()
    except Exception:
        pass
    _bt('pygame init')
    # Right after the boot screen lets go, the display can take a moment to
    # become free; keep trying instead of failing (seen at power-on)
    for _ in range(40):
        if pygame.display.get_init():
            break
        time.sleep(0.15)
        try:
            pygame.display.init()
        except pygame.error:
            pass

    # The radio library (meshtastic) takes ~1.8 s to import on the Pi Zero.
    # It used to load only after the intro, so pressing Enter to skip the
    # intro hung for a moment. Load it in the background while the intro plays.
    def _preload_radio():
        try:
            from .comm_terminal import lora  # noqa: F401
        except Exception as e:
            print(f"Radio preload: {e}")
        # SSTV's code (camera library ~2 s, plus Teletype) loaded on first
        # launch, so selecting SSTV paused about a second. Load it here in the
        # background too (Jase, 2026-11-30).
        import os as _os
        import sys as _sys
        import importlib as _il
        sstv_dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'sstv')
        added = sstv_dir not in _sys.path
        if added:
            _sys.path.insert(0, sstv_dir)
        try:
            t0 = time.time()
            _il.import_module('main')                       # sstv/main.py
            _il.import_module('atlas_mini.teletype.teletype_app')
            print(f"[boot] SSTV/Teletype preloaded in {time.time() - t0:.1f}s", flush=True)
        except Exception as e:
            print(f"SSTV preload: {e}")
        finally:
            if added and sstv_dir in _sys.path:
                _sys.path.remove(sstv_dir)
    import threading
    threading.Thread(target=_preload_radio, daemon=True).start()

    # Accept key presses sent over SSH (echo enter > ~/atlas_keys)
    try:
        from .common import remote_keys
        remote_keys.start()
    except Exception as e:
        print(f"Remote keys unavailable: {e}")

    # Settings > SCREEN SLEEP: HDMI off after a while with no input (battery),
    # any key wakes it. Installed after remote_keys so its flip hook runs first.
    try:
        from .common import screen_power
        screen_power.install(master_settings)
    except Exception as e:
        print(f"Screen sleep unavailable: {e}")

    # Settings > LOCK SCREEN: inactivity timer (after screen_power, so a key
    # that only wakes the screen doesn't count), Jase 2026-11-30
    from .common import lock_screen
    try:
        lock_screen.install(master_settings)
    except Exception as e:
        print(f"Lock screen unavailable: {e}")

    # Settings > SPFX > MALFUNCTION: CRT faults drawn over every program,
    # smack the shock sensor (GPIO22) to fix them (Jase, 2026-12-01).
    # Paused during the intro; the lock screen only gets vertical hold roll.
    from .common import malfunction
    try:
        malfunction.install(master_settings)
        malfunction.set_context('paused')
    except Exception as e:
        print(f"Malfunction unavailable: {e}")

    # Settings > BLUETOOTH: radio on or off as saved (background, takes ~1 s)
    try:
        from .common import bt_audio
        bt_audio.set_enabled(str(master_settings.get('bluetooth', 'off')).lower() == 'on')
    except Exception as e:
        print(f"Bluetooth unavailable: {e}")

    # Display setup - auto-detect fullscreen for round display
    display_info = pygame.display.Info()
    if display_info.current_w <= 800:
        try:
            screen = pygame.display.set_mode(
                (config.SCREEN_WIDTH, config.SCREEN_HEIGHT),
                pygame.FULLSCREEN
            )
        except Exception:
            screen = pygame.display.set_mode(
                (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
            )
    else:
        screen = pygame.display.set_mode(
            (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
        )

    _bt('display mode set')
    pygame.display.set_caption("ATLAS RADIOVISION")
    # No mouse (Jase, 2026-12-05): no pointer on screen and mouse / trackpad
    # events never reach any program (a Bluetooth mouse is also refused when
    # pairing, see common/bt_audio.py)
    try:
        pygame.mouse.set_visible(False)
        pygame.event.set_blocked([pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN,
                                  pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL])
    except Exception as e:
        print(f"Mouse block failed: {e}")
    # A keyboard can't leave Atlas (Jase, 2026-12-05): the console keyboard is
    # switched off, so Ctrl+Alt+F-keys / Ctrl+Alt+Del do nothing. Atlas still
    # gets every key. atlas.service switches it back on when Atlas closes.
    if sys.platform.startswith('linux'):
        def _console_lock():
            import subprocess
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  'common', 'console_lock.py')
            try:
                r = subprocess.run(['sudo', '-n', 'python3', '-I', script, 'lock'],
                                   capture_output=True, text=True, timeout=15)
                print(f"[keys] console keyboard {(r.stdout or r.stderr).strip()}", flush=True)
            except Exception as e:
                print(f"[keys] console lock failed: {e}", flush=True)
        import threading as _thl
        _thl.Thread(target=_console_lock, daemon=True).start()
    clock = pygame.time.Clock()
    if boot_static:
        from .common.crt_effects import draw_round_mask as _mask
        screen.fill((0, 0, 0))
        screen.blit(boot_static[0], (0, 0))
        _mask(screen, config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
        pygame.display.flip()
        _bt('first static frame shown')

    # Input handler (GPIO on Pi, keyboard on desktop)
    input_handler = create_input_handler()
    # Rotary phone dial (GPIO 23 pulses, 24 off-normal): digits as key presses
    from .common import rotary_dial
    rotary_dial.start()
    # PTT button (GPIO25): radio, or the shutter on the camera screen. Here too,
    # so it also takes photos with BLUETOOTH off (Jase, 2026-12-24)
    try:
        from .common import radio_modem
        radio_modem.start_button()
    except Exception as e:
        print(f"PTT button unavailable: {e}")
    # Settings > HAPTIC: coin motor on GPIO12 buzzes per knob click / dialled
    # digit (Jase, 2026-12-15). After the input handler, whose setup failure
    # path runs GPIO.cleanup(). No motor fitted = no effect, no error.
    try:
        from .common import haptic
        haptic.install(master_settings)
    except Exception as e:
        print(f"Haptic unavailable: {e}")

    # Run dot-matrix intro animation (from the boot static at power-on)
    def _logo_start():
        # static (picture and sound) hands over to the logo and its sound.
        # In the background, so the picture never pauses (it froze for a
        # moment when the logo sound started - Jase, 2026-11-28)
        _bt('logo starts')
        t_logo = time.time()

        def work():
            _stop_boot_static()
            # the logo sound comes in once the vertical-hold distortion has
            # settled (Jase, 2026-11-28)
            try:
                from .intro import ROLL_TIME
            except Exception:
                ROLL_TIME = 2.4
            time.sleep(max(0.0, ROLL_TIME - (time.time() - t_logo)))
            try:
                from .common import bootsound
                bootsound.play('logo')
                _bt('logo sound started')
            except Exception:
                pass
        import threading as _th2
        _th2.Thread(target=work, daemon=True).start()

    if updater:
        updater.mark_started()   # display is up: the start-up watchdog stands down
    boot_pad = lock_screen.LockPad() if lock_screen.enabled() else None
    malfunction.set_context('lock' if boot_pad else 'paused')
    from .common import knob_abs     # hold the knob on the logo = centre it
    knob_abs.on_logo = True
    try:
        intro_ok = run_intro(screen, clock, input_handler,
                             dict(master_settings, intro_on_boot=True) if boot_pad else master_settings,
                             boot_static=boot_static, on_logo_start=_logo_start,
                             lock_pad=boot_pad)
    finally:
        knob_abs.on_logo = False
    if boot_pad:
        lock_screen.unlocked()
    malfunction.set_context('normal')
    _stop_boot_static()      # in case the intro was off or skipped early

    # Boot sounds ran at full volume; now use the VOLUME from Settings
    def _apply_volume():
        time.sleep(3.0)      # let the logo sound finish loud
        try:
            from .common import bootsound
            vol = master_settings.get('volume', 100)
            ok = bootsound.set_volume(vol)
            print(f"[sound] volume set to {vol}% after intro (ok={ok})", flush=True)
        except Exception as e:
            print(f"[sound] volume after intro failed: {e}", flush=True)
    import threading as _th
    _th.Thread(target=_apply_volume, daemon=True).start()
    if not intro_ok:
        # User quit during intro
        input_handler.cleanup()
        pygame.quit()
        sys.exit(0)

    # Capture intro's last frame for transition
    intro_surface = screen.copy()

    # Create state manager (starts at main menu)
    state_mgr = LauncherStateManager(screen, master_settings)

    # CRT transition from intro to main menu
    menu_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
    state_mgr.get_current_screen().render()
    menu_surface.blit(screen, (0, 0))
    state_mgr.transition.start(intro_surface, menu_surface, 'on', state_mgr._on_transition_complete)

    def _title_then_menu(start_surface=None):
        """Title screen (the intro), asking for the code when LOCK SCREEN is
        on, then the main menu. False = the app was closed from the title."""
        pad = lock_screen.LockPad() if lock_screen.enabled() else None
        intro_settings = dict(state_mgr.master_settings, intro_on_boot=True)
        malfunction.set_context('lock' if pad else 'paused')
        from .common import knob_abs     # hold the knob on the logo = centre it
        knob_abs.on_logo = True
        try:
            if not run_intro(screen, clock, input_handler, intro_settings, lock_pad=pad):
                return False
        finally:
            knob_abs.on_logo = False
            malfunction.set_context('normal')
        if pad:
            lock_screen.unlocked()
        intro_surface = screen.copy()
        state_mgr.current_state = config.STATE_MAIN_MENU
        state_mgr.pending_state = None
        state_mgr._create_screen(config.STATE_MAIN_MENU)
        menu_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        state_mgr.get_current_screen().render()
        menu_surface.blit(screen, (0, 0))
        state_mgr.transition.start(intro_surface, menu_surface,
                                   state_mgr.master_settings.get('transition_effect', 'on'))
        return True

    def _lock_now():
        """LOCK SCREEN timer ran out (or the knob button was held): keep any
        unsaved Settings changes, then the locked title screen."""
        cur = state_mgr.get_current_screen()
        if state_mgr.current_state == config.STATE_SETTINGS and getattr(cur, 'dirty', False):
            config.save_master_settings(cur.settings)
            state_mgr.master_settings.update(cur.settings)
            state_mgr.shared_state['master_settings'] = state_mgr.master_settings
        state_mgr.transition.active = False
        return _title_then_menu()

    # Main loop
    last_time = time.time()
    running = True
    secret = ['', 0.0]      # hidden-code digits so far, time of the last one
    # a just-installed update is kept once Atlas has reached the menu and run
    # a while (a timer, so it also happens while a program is open)
    if updater and updater.pending():
        import threading as _th3
        _upd_timer = _th3.Timer(updater.CONFIRM_AFTER_S, updater.confirm)
        _upd_timer.daemon = True
        _upd_timer.start()

    while running:
        # Delta time
        now = time.time()
        dt = now - last_time
        last_time = now

        # Process events
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
                break
            # Typing (e.g. a Wi-Fi password in Settings): the screen gets the
            # raw keys instead of knob/button actions
            cur = state_mgr.get_current_screen()
            if getattr(cur, 'wants_text', False) and not state_mgr.transition.active:
                cur.handle_text_event(event)
                continue
            # Dial (or typed) 1-4 on the main menu opens that item (Jase, 2026-11-30)
            digit = rotary_dial.event_digit(event)
            if digit is not None:
                on_menu = (state_mgr.current_state == config.STATE_MAIN_MENU
                           and not state_mgr.transition.active
                           and not getattr(cur, 'select_flash_active', False))
                # hidden codes (911 / 999): silently collect the digits
                now_t = time.time()
                if now_t - secret[1] > SECRET_GAP_S:
                    secret[0] = ''
                trial = secret[0] + str(digit)
                if on_menu and any(c.startswith(trial) for c in SECRET_CODES):
                    secret[0], secret[1] = trial, now_t
                    target = SECRET_CODES.get(trial)
                    if target is not None:
                        secret[0] = ''
                        ready = target in MODULE_LAUNCHERS
                        if target == config.STATE_MODULE_EMD:
                            from .modules.emd_wrapper import available as _emd_ok
                            ready = ready and _emd_ok()   # nothing happens until installed
                        if ready:
                            print("[menu] hidden code", flush=True)
                            state_mgr.pending_state = target
                    continue
                secret[0] = ''
                if (on_menu
                        and 1 <= digit <= len(getattr(cur, 'menu_items', []))):
                    if hasattr(cur, 'dial_select'):
                        cur.dial_select(digit - 1)   # top-level item (COMM TERMINAL unfolds)
                    else:
                        cur.selected_index = digit - 1
                        cur.render_in_time = time.time()
                        cur.render_in_active = True
                        cur.handle_select()
                continue
            input_handler.process_keyboard_event(event)

        if not running:
            break

        # Poll input
        rotation, select, hold, back = input_handler.poll()

        # Route input to state manager
        if rotation != 0:
            state_mgr.handle_rotary(rotation)
        if select:
            state_mgr.handle_select()
        if hold:
            state_mgr.handle_hold()
        if back:
            # Back from the main menu replays the intro (Jase, 2026-11-28).
            # Holding Back for 13 s during the intro closes the app (to the console).
            if state_mgr.current_state == config.STATE_MAIN_MENU:
                cur = state_mgr.get_current_screen()
                if getattr(cur, 'collapse_on_back', None) and cur.collapse_on_back():
                    continue          # Back folds COMM TERMINAL's programs first
                if not state_mgr.transition.active:
                    # with LOCK SCREEN on, the title asks for the code too
                    if not _title_then_menu():
                        running = False
                        break
                    last_time = time.time()
                continue
            state_mgr.handle_back()

        # LOCK SCREEN: no input for LOCK AFTER, or knob button held
        if lock_screen.due() and not state_mgr.transition.active:
            if not _lock_now():
                running = False
                break
            last_time = time.time()
            continue

        # Poll background services (mesh radio, etc.)
        state_mgr.poll_background_services()

        # Update
        result = state_mgr.update(dt)
        if result == '__quit__':
            running = False
            break

        # Intercept module launches - skip placeholder transition
        if (state_mgr.pending_state is not None and
                state_mgr.pending_state in MODULE_LAUNCHERS):
            target = state_mgr.pending_state
            state_mgr.transition.active = False
            state_mgr.pending_state = None

            malfunction.set_menu(False)      # test mode runs on the main menu only
            # CRT transition out (menu -> black)
            pre_surface = screen.copy()
            post_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
            post_surface.fill((0, 0, 0))
            mode = state_mgr.master_settings.get('transition_effect', 'on')
            state_mgr.transition.start(pre_surface, post_surface, mode)
            while state_mgr.transition.active:
                state_mgr.transition.update()
                state_mgr.transition.render()
                pygame.display.flip()
                clock.tick(config.FPS)

            # Launch module with shared_state. A module may hand over to
            # another one (e.g. SSTV "Add Text" opens Teletype) instead of
            # returning to the menu.
            should_quit = False
            while True:
                state_mgr.shared_state.pop('next_module', None)
                launcher = MODULE_LAUNCHERS[target]
                # no notification sound anywhere in SSTV / TELETYPE (Jase, 2026-12-19)
                from atlas_mini.common import notify
                notify.hold('program', target in (config.STATE_MODULE_SSTV, config.STATE_MODULE_TELETYPE))
                try:
                    should_quit = launcher(screen, state_mgr.shared_state)
                finally:
                    notify.hold('program', False)
                _memory.release()   # free the closed program now, give the memory back
                if should_quit:
                    break
                nxt = state_mgr.shared_state.get('next_module')
                if not nxt or MODULE_NAMES.get(nxt[0]) not in MODULE_LAUNCHERS:
                    break
                target = MODULE_NAMES[nxt[0]]
                pre_surface = screen.copy()
                post_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
                post_surface.fill((0, 0, 0))
                state_mgr.transition.start(pre_surface, post_surface, mode)
                while state_mgr.transition.active:
                    state_mgr.transition.update()
                    state_mgr.transition.render()
                    pygame.display.flip()
                    clock.tick(config.FPS)
                # keep the request so the next module can read its options
                state_mgr.shared_state['module_options'] = nxt[1] if len(nxt) > 1 else {}

            if should_quit:
                running = False
                break

            if lock_screen.due():
                # the program closed itself to lock (Jase, 2026-11-30)
                if not _lock_now():
                    running = False
                    break
                last_time = time.time()
                continue
            module_surface = screen.copy()
            state_mgr.return_from_module(module_surface)
            last_time = time.time()
            continue

        # Render
        malfunction.set_menu(state_mgr.current_state == config.STATE_MAIN_MENU
                             and not state_mgr.transition.active)
        state_mgr.render()
        pygame.display.flip()
        clock.tick(config.FPS)

    # Cleanup
    print("ATLAS Launcher shutting down...")
    state_mgr.cleanup()
    input_handler.cleanup()
    pygame.quit()
    sys.exit(0)


if __name__ == "__main__":
    main()
