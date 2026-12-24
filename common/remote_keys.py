"""
Remote key presses for ATLAS (no keyboard attached).

A background thread reads key names from a named pipe and posts them to
pygame as if they were typed on a keyboard. From an SSH session:

    echo enter > ~/atlas_keys          # press Enter
    echo "down down enter" > ~/atlas_keys
    echo "type:hello mesh" > ~/atlas_keys   # type text

Key names: up down left right enter esc space backspace tab, single
characters (a-z, 0-9, punctuation), or type:<text>.
`shot` saves the next frame shown on screen to ~/atlas_shot.png.
`rotate:0` / `rotate:90` / 180 / 270 turns the picture (common/screen_rotate.py).
`mem` / `memwhy` log live program objects / what keeps them alive.
`smack` / `fault:<name>` test the CRT malfunction (common/malfunction.py).
"""
import os
import stat
import threading
import time

import pygame

FIFO_PATH = os.path.expanduser('~/atlas_keys')

_NAMED = {
    'up': pygame.K_UP, 'down': pygame.K_DOWN,
    'left': pygame.K_LEFT, 'right': pygame.K_RIGHT,
    'enter': pygame.K_RETURN, 'return': pygame.K_RETURN, 'select': pygame.K_RETURN,
    'esc': pygame.K_ESCAPE, 'escape': pygame.K_ESCAPE, 'back': pygame.K_ESCAPE,
    'space': pygame.K_SPACE, 'hold': pygame.K_SPACE,
    'backspace': pygame.K_BACKSPACE, 'tab': pygame.K_TAB,
}


def _post_key(key, char=''):
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0,
                                         unicode=char, scancode=0))
    time.sleep(0.06)
    pygame.event.post(pygame.event.Event(pygame.KEYUP, key=key, mod=0,
                                         unicode=char, scancode=0))
    time.sleep(0.12)


def _post_char(ch):
    key = ord(ch.lower()) if ch.isascii() else 0
    if ch == ' ':
        key = pygame.K_SPACE
    _post_key(key, ch)


_shot_requested = threading.Event()
SHOT_PATH = os.path.expanduser('~/atlas_shot.png')


def _install_shot_hook():
    """Wrap pygame.display.flip so a requested screenshot is taken on the
    main thread, right before the frame is shown."""
    real_flip = pygame.display.flip

    def flip(*args, **kwargs):
        if _shot_requested.is_set():
            _shot_requested.clear()
            try:
                pygame.image.save(pygame.display.get_surface(), SHOT_PATH)
            except Exception as e:
                print(f"[remote_keys] screenshot failed: {e}")
        return real_flip(*args, **kwargs)

    pygame.display.flip = flip


def _mem_report():
    """`mem`: log how many program / ring objects are alive and how many MB
    of pygame surfaces exist, to find what keeps memory after leaving a
    program. Read-only."""
    import gc
    try:
        counts, surf_bytes, nsurf = {}, 0, 0
        for o in gc.get_objects():
            name = type(o).__name__
            if name in ('LoRaTerminal', 'TeletypeApp', 'SSTVApp', 'T9Ring', 'DraftRing',
                        'TalkBox', 'Dictation', 'KeyboardEntry', 'CRTEffects', 'SettingsScreen'):
                counts[name] = counts.get(name, 0) + 1
            if isinstance(o, pygame.Surface):
                try:
                    surf_bytes += o.get_width() * o.get_height() * o.get_bytesize()
                    nsurf += 1
                except Exception:
                    pass
        proc = ''
        try:
            with open('/proc/self/status') as f:
                proc = ' ' + ' '.join(l.split()[0] + l.split()[1] for l in f
                                      if l.startswith(('VmRSS', 'VmSwap'))) + ' kB'
        except Exception:
            pass
        print(time.strftime("%H:%M:%S ") + f"[mem]{proc} objects {counts} surfaces {nsurf} = "
              f"{surf_bytes / 1048576:.1f} MB, gc objects {len(gc.get_objects())}", flush=True)
    except Exception as e:
        print(f"[mem] failed: {e}", flush=True)


def _mem_why():
    """`memwhy`: for every COMM / Teletype / SSTV program object still alive,
    log the chain of objects keeping it in memory, and every thread's stack.
    Read-only diagnostic (memory leak hunt 2026-12-07)."""
    import gc, sys, types, traceback
    names = ('LoRaTerminal', 'TeletypeApp', 'SSTVApp')
    out = [time.strftime("%H:%M:%S ") + "[memwhy] start"]
    try:
        gc.collect()
        objs = [o for o in gc.get_objects() if type(o).__name__ in names]
        me = sys._getframe()
        ignore = {id(objs), id(me)}

        def desc(r, child):
            t = type(r).__name__
            if isinstance(r, types.FrameType):
                return f"frame {r.f_code.co_name} {os.path.basename(r.f_code.co_filename)}:{r.f_lineno}"
            if isinstance(r, dict):
                ks = [k for k, v in r.items() if v is child][:3]
                owner = ''
                for o2 in gc.get_referrers(r):
                    if getattr(o2, '__dict__', None) is r:
                        owner = f" (__dict__ of {type(o2).__name__})"
                        break
                    if isinstance(o2, types.ModuleType):
                        owner = f" (module {o2.__name__})"
                        break
                return f"dict keys={ks}{owner}"
            if isinstance(r, types.MethodType):
                return f"bound method {r.__func__.__qualname__}"
            if isinstance(r, types.FunctionType):
                return f"function {r.__qualname__}"
            if isinstance(r, types.CellType):
                return "closure cell"
            if isinstance(r, (list, tuple, set)):
                return f"{t} len={len(r)}"
            return t

        def walk(o, depth, seen):
            if depth > 7:
                return
            refs = gc.get_referrers(o)
            ignore.add(id(refs))
            for r in refs:
                if id(r) in ignore or id(r) in seen or type(r).__name__.endswith('iterator'):
                    continue
                if isinstance(r, types.FrameType) and r.f_code is me.f_code:
                    continue
                seen.add(id(r))
                out.append('  ' * depth + '<- ' + desc(r, o)[:200])
                if isinstance(r, (types.ModuleType, types.FrameType, type, types.FunctionType, threading.Thread)) or '(module ' in out[-1]:
                    continue
                walk(r, depth + 1, seen)

        for i, o in enumerate(objs):
            out.append(f"[memwhy] {type(o).__name__} #{i} id={id(o):x}")
            walk(o, 1, {id(o)})
        del objs
        frames = sys._current_frames()
        for t in threading.enumerate():
            f = frames.get(t.ident)
            where = ''
            if f is not None:
                st = traceback.extract_stack(f)[-3:]
                where = ' | '.join(f"{os.path.basename(s.filename)}:{s.lineno} {s.name}" for s in st)
            out.append(f"[memwhy] thread {t.name}: {where}")
    except Exception as e:
        out.append(f"[memwhy] failed: {e}")
    print('\n'.join(out), flush=True)


def _handle_line(line):
    line = line.strip()
    if not line:
        return
    if line.lower() == 'shot':
        _shot_requested.set()
        return
    if line.lower() in ('sleep', 'wake'):      # screen off / on (common/screen_power.py)
        try:
            from . import screen_power
            if line.lower() == 'sleep':
                screen_power.request_sleep()
            else:
                screen_power.request_wake()
        except Exception as e:
            print(f"[remote_keys] {e}")
        return
    if line.lower().startswith('rotate:'):     # picture turned to match how the screen is mounted
        try:
            from . import screen_rotate
            want = line[7:].strip()
            if want in ('0', '90', '180', '270'):
                screen_rotate.set_angle(want)
            else:
                print(f"[remote_keys] rotate: 0, 90, 180 or 270, not {want!r}")
        except Exception as e:
            print(f"[remote_keys] {e}")
        return
    if line.lower() == 'memwhy':               # what keeps leaked program objects alive
        threading.Thread(target=_mem_why, daemon=True).start()
        return
    if line.lower() == 'mem':                  # memory check: live objects (2026-12-07 leak hunt)
        threading.Thread(target=_mem_report, daemon=True).start()
        return
    if line.lower() == 'lock':                 # same as holding the knob button 1.5 s
        try:
            from . import lock_screen
            lock_screen.request_lock()
        except Exception as e:
            print(f"[remote_keys] {e}")
        return
    if line.lower() == 'smack' or line.lower().startswith('fault:'):
        try:                                   # CRT MALFUNCTION (common/malfunction.py)
            from . import malfunction
            if line.lower() == 'smack':
                malfunction.smack()
            else:
                malfunction.force(line[6:].strip().lower())
        except Exception as e:
            print(f"[remote_keys] {e}")
        return
    if line.lower().startswith('dial:'):       # rotary dial: echo dial:7 or dial:0425
        try:
            from . import rotary_dial
            for ch in line[5:].strip():
                if ch.isdigit():
                    d = int(ch)
                    rotary_dial.simulate(d)
                    time.sleep((10 if d == 0 else d) * rotary_dial.SIM_PULSE_S + 0.6)
        except Exception as e:
            print(f"[remote_keys] {e}")
        return
    if line.lower().startswith('type:'):
        for ch in line[5:]:
            _post_char(ch)
        return
    for tok in line.split():
        name = tok.lower()
        if name in _NAMED:
            _post_key(_NAMED[name])
        elif len(tok) == 1:
            _post_char(tok)
        else:
            print(f"[remote_keys] unknown key: {tok}")


def _reader():
    while True:
        try:
            with open(FIFO_PATH, 'r') as f:  # blocks until a writer opens it
                for line in f:
                    _handle_line(line)
        except Exception as e:
            print(f"[remote_keys] {e}")
            time.sleep(1)


def start():
    """Create the named pipe (if needed) and start listening. Safe to call once."""
    try:
        if os.path.exists(FIFO_PATH) and not stat.S_ISFIFO(os.stat(FIFO_PATH).st_mode):
            os.remove(FIFO_PATH)
        if not os.path.exists(FIFO_PATH):
            os.mkfifo(FIFO_PATH)
    except (AttributeError, OSError) as e:  # e.g. Windows has no mkfifo
        print(f"[remote_keys] disabled: {e}")
        return False
    _install_shot_hook()
    threading.Thread(target=_reader, daemon=True).start()
    print(f"[remote_keys] listening on {FIFO_PATH}")
    return True
