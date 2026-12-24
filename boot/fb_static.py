#!/usr/bin/env python3
"""
Boot static player (atlas-bootstatic.service). Starts as early in boot as the
screen exists and loops the static frames straight into the framebuffer
(/dev/fb0, 480x480 RGB565) in the colour of the saved THEME, with the static
sound on the USB sound card once that card shows up. Atlas stops it (by creating
/run/atlas/stop) when the logo starts, so there is no black
gap between boot and Atlas (Jase, 2026-11-28).

Kept tiny on purpose (no numpy/pygame) so it starts in a fraction of a second.
"""
import glob
import json
import os
import signal
import sys
import threading
import time

SETTINGS = '/home/atlasmini/atlas_mini/config/master.json'
FRAMES = '/usr/share/atlas-boot-static'
PIDS = '/run/atlas/bootstatic.pids'
STOP = '/run/atlas/stop'          # Atlas creates this to stop us

FPS = 16

try:
    settings = json.load(open(SETTINGS))
    theme = settings.get('color_scheme', 'amber')
except Exception:
    settings, theme = {}, 'amber'
if theme not in ('amber', 'green', 'bw'):
    theme = 'amber'
frames = [open(f, 'rb').read() for f in sorted(glob.glob(os.path.join(FRAMES, theme, 'static-*.rgb565')))]
if not frames:
    raise SystemExit('no boot static frames')
try:                              # the screen is mounted on its side
    from rotate_frame import angle, turn
    degrees = angle(settings)
except Exception as e:
    print(f"static not turned: {e}", flush=True)
    degrees, turn = 0, None

pids = {'player': os.getpid(), 'sound': None}


def write_pids():
    try:
        with open(PIDS, 'w') as f:
            f.write(f"{pids['player']} {pids['sound'] or ''}" + chr(10))
    except Exception:
        pass


def hold_full_volume():
    """Keep the USB card at full volume while the boot static runs.
    A few seconds into boot, ALSA's own restore (udev + alsa-restore.service)
    resets the card's mixer, which used to drop the static sound to about
    -20 dB part-way through (Jase, 2026-11-30). Put it straight back."""
    try:
        sys.path.insert(0, '/home/atlasmini')
        from atlas_mini.common import bootsound
        t0 = time.monotonic()
        while time.monotonic() - t0 < 60:
            if bootsound.usb_card() is not None and not bootsound.at_full_volume():
                bootsound.set_volume(100)
            time.sleep(0.2)
    except Exception as e:
        print(f"hold volume: {e}", flush=True)


def sound():
    """Static sound at full volume as soon as the USB sound card appears."""
    try:
        sys.path.insert(0, '/home/atlasmini')
        from atlas_mini.common import bootsound
        t0 = time.monotonic()
        while bootsound.usb_card() is None and time.monotonic() - t0 < 25:
            time.sleep(0.25)
        threading.Thread(target=hold_full_volume, daemon=True).start()
        # the early static (boot/early_static.py) may have started the
        # sound already: adopt it rather than starting it twice
        for pid in os.listdir('/proc'):
            if pid.isdigit():
                try:
                    with open(f'/proc/{pid}/cmdline', 'rb') as f:
                        cmd = f.read()
                    if cmd.startswith(b'aplay') and b'static.wav' in cmd:
                        pids['sound'] = int(pid)
                        write_pids()
                        return
                except Exception:
                    pass
        bootsound.set_volume(100)          # boot sounds at full volume (Jase)
        p = bootsound.play('static', retry_s=4.0)
        if p is not None:
            pids['sound'] = p.pid
            write_pids()
    except Exception as e:
        print(f"static sound: {e}", flush=True)


def stop(*a):
    if pids['sound']:
        try:
            os.kill(pids['sound'], signal.SIGTERM)
        except Exception:
            pass
    os._exit(0)                  # last frame stays on screen


signal.signal(signal.SIGTERM, stop)
try:
    os.remove(STOP)
except OSError:
    pass
write_pids()

# the screen driver may still be loading
t0 = time.monotonic()
while not os.path.exists('/dev/fb0') and time.monotonic() - t0 < 20:
    time.sleep(0.05)
fd = os.open('/dev/fb0', os.O_WRONLY)
threading.Thread(target=sound, daemon=True).start()
# take over from the early static (boot/early_static.py; same frames, so no
# visible change)
for pid in os.listdir('/proc'):
    if pid.isdigit() and int(pid) != os.getpid():
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                if b'early_static.py' in f.read():
                    os.kill(int(pid), signal.SIGTERM)
        except Exception:
            pass
i = 0
t = time.monotonic()
while not os.path.exists(STOP):
    if degrees and i < len(frames):      # first time round: turn each frame as it
        frames[i] = turn(frames[i], degrees)   # comes up, so nothing waits (20 ms each)
    os.pwrite(fd, frames[i % len(frames)], 0)
    i += 1
    t += 1.0 / FPS
    time.sleep(max(0.0, t - time.monotonic()))
stop()
