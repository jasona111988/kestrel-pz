"""
Band for the IMPORTANT UPDATES notice (Jase 2026-12-18): two bands only.
Outer: < PREV · DISMISS · NEXT >. Inner: one SHOW ME LATER cell right above
DISMISS, as wide as DISMISS; nothing left or right of it, and no sound-wave
line. Built on the shared CurvedMenu, which stays as it is for every other screen.
"""
from curved_menu import CurvedMenu, _tc


class NoticeMenu(CurvedMenu):
    LATER = 'SHOW ME LATER'

    def __init__(self, width, height, buttons):
        super().__init__(width, height, buttons, info_segments=1)
        self.info_values = [self.LATER]
        # the shared code fills the band down to the meter's inner edge: end
        # that fill at the outer band, the inner cell gets its own (below)
        self.BAND_METER = -self.BAND_INFO

    def _info_bounds(self):
        return [self.button_boundaries[1]]

    def _build_pen_path(self):
        super()._build_pen_path()
        self.pen_path = self.pen_path[:-4]          # no meter outline
        self.path_lengths = self.path_lengths[:-4]
        self.total_path_length = sum(self.path_lengths)

    def _draw_pen_path_incremental(self, progress):
        # called after the fills and before the lines and labels
        mid = (self.width // 2 - self.EDGE_BUFFER - self.BAND_BUTTONS) * self.SS
        a0, a1 = self._info_bounds()[0]
        k = min(1.0, progress * 1.5)
        col = _tc((20, 12, 0))
        if self.selected_info == 0 and progress > 0.3 and int(self.pulse_time * 4) % 2 == 0:
            col = _tc((50, 32, 0))
        self._draw_segment_fill(self.menu_surface, a0, a1, mid - self.BAND_INFO * self.SS, mid,
                                tuple(int(c * k) for c in col[:3]))
        super()._draw_pen_path_incremental(progress)

    # no sound-wave line and no progress bar on this screen
    def _draw_waveform_meter(self, surface):
        pass

    def _draw_waveform_screen(self, screen, jx=0, jy=0):
        pass

    def _draw_progress_screen(self, screen, jx=0, jy=0):
        pass
