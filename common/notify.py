"""
Notification sound for ComRad and LoRa (Jase, 2026-12-19).

Plays common/sounds/notify.wav once through the sound card's own speaker
(never Bluetooth or the radio modem). SILENT, not postponed, while:
  - SSTV or TELETYPE is open (hold(), set by main.py round the program),
  - ComRad plays / decodes a transmission (hold(), set by its screen),
  - the sound card's mic or speaker is in use by anything, or the radio is keyed.
Switch: NOTIFY SOUND in ComRad's SETTINGS ("notify_sound": on / off), for both.
"""
import os
import shutil
import subprocess
import threading
import time

WAV = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sounds', 'notify.wav')
MIN_GAP_S = 10.0            # several at once, or a busy mesh channel: one sound

_lock = threading.Lock()
_holds = set()
_proc = None
_last = -1e9


def hold(who, on=True):
    """No sound while anyone holds; a sound already playing is cut."""
    with _lock:
        if not on:
            _holds.discard(who)
            return
        _holds.add(who)
    stop()


def stop():
    """Cut the sound at once and free the sound card."""
    with _lock:
        _stop_locked()


def _stop_locked():
    global _proc
    p, _proc = _proc, None
    if p is not None and p.poll() is None:
        try:
            p.kill()
            p.wait(timeout=1)
        except Exception:
            pass


def enabled():
    try:
        from atlas_mini.comrad import store
        return str(store.settings().get('notify_sound', 'on')) == 'on'
    except Exception:
        return True


def _card_busy(card):
    """The card's mic or speaker is open in any program."""
    for d in ('pcm0c', 'pcm0p'):
        try:
            with open(f'/proc/asound/card{card}/{d}/sub0/status') as f:
                if f.readline().strip() != 'closed':
                    return True
        except OSError:
            pass
    return False


def _radio_keyed():
    try:
        from atlas_mini.common import radio_modem
        return bool(radio_modem.transmitting())
    except Exception:
        return False


def play(why=''):
    """Something new lit a light. Returns at once."""
    threading.Thread(target=_play, args=(why,), daemon=True, name='notify').start()


def _play(why):
    global _proc, _last
    try:
        if not enabled() or not os.path.exists(WAV) or not shutil.which('aplay'):
            return
        from atlas_mini.common import bootsound
        card = bootsound.usb_card()
        if card is None:
            return
        with _lock:
            now = time.monotonic()
            if _holds or now - _last < MIN_GAP_S or _card_busy(card) or _radio_keyed():
                print(f'[notify] {why}: silent (busy)', flush=True)
                return
            _last = now
            p = _proc = subprocess.Popen(['aplay', '-q', '-D', f'plughw:{card},0', WAV],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f'[notify] {why}: sound', flush=True)
        p.wait()
    except Exception as e:
        print(f'[notify] {e!r}', flush=True)
