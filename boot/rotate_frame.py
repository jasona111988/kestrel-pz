"""
Turns the boot static frames (480x480 RGB565) to match the turned screen; see
common/screen_rotate.py. Standard library only and quick to load, because the
boot static runs before most of the system is up.
"""
from array import array

SIZE = 480


def angle(settings):
    """'screen_rotate' from master.json: degrees clockwise, 90 when missing."""
    try:
        value = int(settings.get('screen_rotate', 90)) % 360
    except (TypeError, ValueError):
        return 90
    return value if value in (0, 90, 180, 270) else 90


def turn(frame, degrees):
    if degrees == 0 or len(frame) != SIZE * SIZE * 2:
        return frame
    src = array('H', frame)
    if degrees == 180:
        return src[::-1].tobytes()
    out = array('H')
    last = SIZE * (SIZE - 1)
    if degrees == 90:                 # each new row = an old column, bottom to top
        for x in range(SIZE):
            out.extend(src[last + x::-SIZE])
    else:                             # 270: columns right to left, top to bottom
        for x in range(SIZE - 1, -1, -1):
            out.extend(src[x::SIZE])
    return out.tobytes()
