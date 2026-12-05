"""
Is a real typing keyboard plugged in or paired? (Jase, 2026-12-05)

When one is (USB or Bluetooth), text boxes skip the T9 ring and take typed
letters straight away; the knob and dial keep working as before.

Read from /proc/bus/input/devices: a device counts as a keyboard when it
has a keyboard handler AND the letter keys A-Z, Space and Enter. That leaves
out things that only look like keyboards to Linux: the HDMI CEC remote
("vc4-hdmi"), the sound card's volume buttons, the Pi's power button.

Not on Linux (PC testing): set ATLAS_FAKE_KEYBOARD=1 to pretend one is there.
"""
import os
import struct
import time

_PROC = '/proc/bus/input/devices'
_WORD_BITS = struct.calcsize('P') * 8          # 'B: KEY=' words are C longs
# KEY_Q..KEY_P, KEY_A..KEY_L, KEY_Z..KEY_M (linux/input-event-codes.h)
_LETTERS = list(range(16, 26)) + list(range(30, 39)) + list(range(44, 51))
_NEEDED = _LETTERS + [28, 57]                   # + KEY_ENTER, KEY_SPACE

_cache = [0.0, None]


def _has_keys(bitmap_words):
    """bitmap_words: the hex words of 'B: KEY=', most significant first."""
    try:
        words = [int(w, 16) for w in bitmap_words]
    except ValueError:
        return False
    words.reverse()                              # words[0] = keys 0..63
    for code in _NEEDED:
        i, b = divmod(code, _WORD_BITS)
        if i >= len(words) or not (words[i] >> b) & 1:
            return False
    return True


def keyboards():
    """Names of the connected typing keyboards ([] if none)."""
    if os.environ.get('ATLAS_FAKE_KEYBOARD') == '1':
        return ['TEST KEYBOARD']
    try:
        with open(_PROC) as f:
            text = f.read()
    except OSError:
        return []
    found = []
    for block in text.split('\n\n'):
        name, handlers, keys = '', '', None
        for line in block.splitlines():
            if line.startswith('N: Name='):
                name = line[8:].strip().strip('"')
            elif line.startswith('H: Handlers='):
                handlers = line[12:]
            elif line.startswith('B: KEY='):
                keys = line[7:].split()
        if 'kbd' in handlers.split() and keys and _has_keys(keys):
            found.append(name)
    return found


def keyboard_connected(max_age=1.0):
    """True while a typing keyboard is there (checked at most every second)."""
    now = time.monotonic()
    if _cache[1] is None or now - _cache[0] > max_age:
        _cache[0], _cache[1] = now, bool(keyboards())
    return _cache[1]


if __name__ == '__main__':
    print(keyboards() or 'no keyboard')
