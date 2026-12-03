"""
Boot / logo sounds (Jase, 2026-11-28): boot/sounds/static.wav plays with the
boot static, boot/sounds/logo.wav when the logo starts building. They play on
the USB sound card through `aplay` and are silently skipped when no USB sound
card is plugged in (the Pi's one USB port is shared with the keyboard).
"""
import os
import re
import shutil
import subprocess

SOUNDS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'boot', 'sounds')


def usb_card():
    """ALSA card number of the USB sound card, or None."""
    try:
        with open('/proc/asound/cards') as f:
            for line in f:
                m = re.match(r'\s*(\d+)\s+\[.*\]:\s*(.*)', line)
                if m and 'usb' in m.group(2).lower():
                    return int(m.group(1))
    except Exception:
        pass
    return None


def play(name, retry_s=1.5):
    """Start playing boot/sounds/<name>.wav; returns the process or None.
    The USB card plays one sound at a time, so if it is still busy (the
    static sound being stopped) this retries for up to retry_s seconds."""
    import time
    path = os.path.join(SOUNDS, name + '.wav')
    card = usb_card()
    if card is None or not os.path.exists(path) or not shutil.which('aplay'):
        print(f"[sound] {name}: skipped (card={card})", flush=True)
        return None
    t0 = time.monotonic()
    while True:
        try:
            p = subprocess.Popen(['aplay', '-q', '-D', f'plughw:{card},0', path],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except Exception as e:
            print(f"[sound] {name}: {e}", flush=True)
            return None
        time.sleep(0.12)
        if p.poll() is None or p.returncode == 0:
            print(f"[sound] {name}: playing on card {card}", flush=True)
            import threading
            threading.Thread(target=p.wait, daemon=True).start()   # no zombie when done
            return p
        err = (p.stderr.read() or b'').decode(errors='replace').strip()
        if time.monotonic() - t0 > retry_s:
            print(f"[sound] {name}: failed: {err[:120]}", flush=True)
            return None
        time.sleep(0.1)


def at_full_volume():
    """True if the USB card's playback level reads 100% (or can't be read)."""
    card = usb_card()
    if card is None or not shutil.which('amixer'):
        return True
    for ctl in ('Speaker', 'PCM', 'Master', 'Headphone'):
        try:
            r = subprocess.run(['amixer', '-c', str(card), 'sget', ctl],
                               capture_output=True, text=True, timeout=2)
        except Exception:
            continue
        if r.returncode == 0:
            levels = re.findall(r'\[(\d+)%\]', r.stdout)
            return all(lv == '100' for lv in levels)
    return True


def set_volume(percent):
    """Speaker volume on the USB card (all sound output), 0-100."""
    card = usb_card()
    if card is None or not shutil.which('amixer'):
        return False
    percent = max(0, min(100, int(percent)))
    ok = False
    for ctl in ('Speaker', 'PCM', 'Master', 'Headphone'):
        r = subprocess.run(['amixer', '-q', '-c', str(card), 'sset', ctl, f'{percent}%', 'unmute'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ok = ok or r.returncode == 0
    return ok
