"""
T9 ring for the Teletype draft (Jase, 2026-11-30).

Teletype uses the same T9 ring program as the Comm Terminal
(comm_terminal/lora/screens/t9_ring.py), so changes to the ring apply to
both. The only differences here:
  * the ring opens with the current draft already in it,
  * SEND is labelled DONE: it puts the text back in the draft (nothing is
    transmitted); CNCL closes the ring and leaves the draft as it was.
"""
from atlas_mini.comm_terminal.lora.screens.t9_ring import (
    T9Ring, ring_sectors, preload_frames, FAST_FPS)  # noqa: F401
from atlas_mini.comm_terminal.lora.constants import T9_SPEED_DEFAULT


class _Host:
    """The few things the ring reads from the program that owns it."""

    def __init__(self, screen):
        self.screen = screen
        self.predictive_text = True
        self.t9_commit_speed = T9_SPEED_DEFAULT
        self.screen_mode = None


class DraftRing(T9Ring):
    SECTOR_LIST = ring_sectors('DONE')
    FAST_FPS = FAST_FPS

    def __init__(self, screen, on_done, on_cancel):
        super().__init__(_Host(screen))
        self._on_done = on_done
        self._on_cancel = on_cancel

    def open(self, text):
        self.enter(text)

    def symbol_ok(self, ch):
        """GLYPH > SYMBOL: grey out what the Teletype mode can't send
        (Jase, 2026-12-17). Contestia: capitals, digits and the punctuation
        below 'Z' only; Olivia / MFSK16: plain ASCII."""
        c = ord(ch)
        if c > 126:
            return False
        try:
            from . import store
            mode = store.get_mode()
        except Exception:
            mode = 'CONTESTIA'
        if mode == 'CONTESTIA':
            return c == 32 or 33 <= c <= 90
        return True

    # DONE keeps the text as the draft; CNCL leaves the draft unchanged
    def _send_composed(self):
        self._finish_word()
        if self._creating is not None:          # SAVE a new phrase
            self._save_new_phrase()
            return
        self.learn_sent()
        self._on_done(self.composed_text)

    def _cancel(self):
        self.pending_char = ''
        self._word = None
        if self._creating is not None:          # CNCL a new phrase
            self.composed_text, self._creating = self._creating, None
            return
        self._on_cancel()
