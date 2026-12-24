"""
Keyboard lock-down for the Pi console (Jase, 2026-12-05): a USB or Bluetooth
keyboard must not get the user out of Atlas.

Atlas reads keys straight from the input devices (SDL evdev), so the Linux
console doesn't need them. `lock` switches the console keyboard OFF
(KDSKBMODE K_OFF) on tty1 and the active console: the kernel then ignores
Ctrl+Alt+F1..F12 / Alt+arrow console switching and Ctrl+Alt+Del, and no
keystrokes reach a login prompt. Atlas still gets every key.
`unlock` puts it back to normal (atlas.service runs it when Atlas closes,
before the console login starts, so the 13 s hold-Back door still gives a
working keyboard at the login prompt). It also turns the console text to match
the turned screen ('screen_rotate' in master.json, common/screen_rotate.py).

Needs root:  sudo -n python3 -I console_lock.py lock|unlock
SysRq, Ctrl+Alt+Del and keyboard power/sleep keys are also switched off at
system level by pi_setup/atlas_lockdown.sh.
"""
import fcntl
import os
import sys
import termios

KDGKBMODE = 0x4B44
KDSKBMODE = 0x4B45
K_UNICODE = 0x03
K_OFF = 0x04
VT_GETSTATE = 0x5603


def _ttys():
    names = ['/dev/tty1']
    try:
        import struct
        fd = os.open('/dev/tty0', os.O_RDONLY | os.O_NOCTTY)
        try:
            buf = fcntl.ioctl(fd, VT_GETSTATE, b'\0' * 6)
            active = struct.unpack('HHH', buf)[0]
            if active and f'/dev/tty{active}' not in names:
                names.append(f'/dev/tty{active}')
        finally:
            os.close(fd)
    except OSError:
        pass
    return names


def set_mode(mode):
    done = []
    for name in _ttys():
        try:
            fd = os.open(name, os.O_RDWR | os.O_NOCTTY)
        except OSError:
            continue
        try:
            fcntl.ioctl(fd, KDSKBMODE, mode)
            if mode == K_UNICODE:
                termios.tcflush(fd, termios.TCIFLUSH)    # nothing typed before shows up
            done.append(name)
        except OSError as e:
            print(f"{name}: {e}")
        finally:
            os.close(fd)
    return done


def rotate_console():
    """Turn the text console like Atlas's picture (0-3 quarter turns clockwise)."""
    import json
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'config', 'master.json')
    try:
        with open(path) as f:
            angle = int(json.load(f).get('screen_rotate', 90))
    except Exception:
        angle = 90
    try:
        with open('/sys/class/graphics/fbcon/rotate_all', 'w') as f:
            f.write(str(angle // 90 % 4))
    except OSError as e:
        print(f"console not turned: {e}")


def main(argv):
    if len(argv) != 2 or argv[1] not in ('lock', 'unlock'):
        print("usage: console_lock.py lock|unlock")
        return 2
    done = set_mode(K_OFF if argv[1] == 'lock' else K_UNICODE)
    if argv[1] == 'unlock':
        rotate_console()
    print(f"{argv[1]}ed: {' '.join(done) or 'nothing'}")
    return 0 if done else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
