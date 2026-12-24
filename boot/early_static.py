"""
Earliest part of the boot static, started from the initramfs (see
boot/initramfs-atlas-static.sh) about 5 s after power-on, while the rest of
the system is still starting. The screen is already open as file descriptor 3
(opened before the system's /dev is moved), so this only writes frames to it.
boot/fb_static.py takes over a few seconds later and stops this one (the
static sound started here keeps playing; fb_static adopts it).
"""
import json
import os
import time

FPS = 16
try:
    settings = json.load(open('/home/atlasmini/atlas_mini/config/master.json'))
    theme = settings.get('color_scheme', 'amber')
except Exception:
    settings, theme = {}, 'amber'
if theme not in ('amber', 'green', 'bw'):
    theme = 'amber'
d = '/usr/share/atlas-boot-static/' + theme
frames = []
for i in range(64):
    p = '%s/static-%02d.rgb565' % (d, i)
    if not os.path.exists(p):
        break
    with open(p, 'rb') as f:
        frames.append(f.read())
try:                      # the screen is mounted on its side
    from rotate_frame import angle, turn   # (same folder)
    degrees = angle(settings)
except Exception:
    degrees, turn = 0, None
if frames:
    t = time.monotonic()
    i = 0
    end = t + 60          # safety: never run on its own for more than a minute
    try:
        os.write(4, b'atlas: early boot static on screen' + bytes([10]))   # shows in dmesg
    except OSError:
        pass
    sound_started = False
    next_try = 0.0
    while time.monotonic() < end:
        if degrees and i < len(frames):      # first time round: turn each frame as
            frames[i] = turn(frames[i], degrees)   # it comes up, so nothing waits
        os.pwrite(3, frames[i % len(frames)], 0)
        # static sound as soon as the sound card is visible here (/proc and
        # /dev arrive in this root a moment after we start)
        if not sound_started and time.monotonic() > next_try:
            next_try = time.monotonic() + 0.25
            if os.path.exists('/proc/asound/cards'):
                try:
                    import sys
                    sys.path.insert(0, '/home/atlasmini')
                    from atlas_mini.common import bootsound
                    if bootsound.usb_card() is not None:
                        bootsound.set_volume(100)
                        sound_started = bootsound.play('static', retry_s=0) is not None
                        if sound_started:
                            os.write(4, b'atlas: early static sound playing' + bytes([10]))
                except Exception:
                    pass
        i += 1
        t += 1.0 / FPS
        time.sleep(max(0.0, t - time.monotonic()))
