"""
Typing on a real keyboard into the knob slot editors (Jase, 2026-12-05):
PSK, mesh SEARCH, ADD ID, node / owner names. A typed letter goes into the
slot under the cursor and the cursor moves on, the same as picking that
letter with the knob. The knob keeps working exactly as before.

Space, rotary-dial digits and keys whose character the slot can't hold are
left alone (space is the knob hold, the dial keeps its own meaning).
"""


def typed_char(event, allowed):
    """The character a keyboard key types into a slot that takes `allowed`,
    or None (not a typing key / not allowed in this slot)."""
    if getattr(event, 'dial', False):
        return None
    ch = getattr(event, 'unicode', '') or ''
    if len(ch) != 1 or ch == ' ' or not ch.isprintable():
        return None
    if ch in allowed:
        return ch
    if ch.upper() in allowed:
        return ch.upper()
    return None


def type_into(event, allowed, slots, cursor):
    """Put a typed character into slots[cursor]. Returns the new cursor
    (moved on one, or kept on the last slot) or None if nothing was typed."""
    if not 0 <= cursor < len(slots):
        return None
    ch = typed_char(event, allowed)
    if ch is None:
        return None
    slots[cursor] = ch
    return cursor + 1 if cursor < len(slots) - 1 else cursor
