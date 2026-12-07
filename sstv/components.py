"""
UI Components for SSTV Terminal
CRT effects, round mask - ATLAS GPS styling
"""

import pygame
import random
import time
import math
from datetime import datetime
import config

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb



try:  # SCAN EFFECT: scan line or hum bar (common/scan_bar.py)
    from atlas_mini.common import scan_bar as _scan_bar
except ImportError:
    _scan_bar = None


def _speech_quiet():
    """Speech-to-text listening / loading / decoding: SPFX pause to give the
    recognizer the CPU (Jase, 2026-12-07). Never imports speech itself."""
    import sys
    m = sys.modules.get('atlas_mini.common.speech')
    try:
        return m is not None and m.active()
    except Exception:
        return False

class CRTEffects:
    """CRT visual effects matching ATLAS GPS"""
    
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.scan_line_pos = 0
        self.frame_count = 0
        self.white_bars = []
        self.white_bar_timer = time.time()
    
    def set_exclude_rect(self, rect):
        """Legacy no-op, kept for API compatibility"""
        pass
    
    def apply_all(self, screen):
        if not getattr(config, 'CRT_ENABLED', True):   # Settings > CRT EFFECTS
            return
        if _speech_quiet():          # speech-to-text busy: effects pause
            return
        self._apply_scanline(screen)
        self._apply_snow(screen)
        self._apply_white_bars(screen)
        self.frame_count += 1
    
    def _apply_scanline(self, screen):
        self.scan_line_pos += config.CRT_SCANLINE_SPEED
        if self.scan_line_pos >= self.height:
            self.scan_line_pos = 0
        scan_y = int(self.scan_line_pos)
        if _scan_bar is not None:
            _scan_bar.draw(screen, scan_y, config.CRT_SCANLINE_HEIGHT,
                           config.CRT_SCANLINE_ALPHA, config.COLOR_BRIGHT)
            return
        scan_surface = pygame.Surface(
            (self.width, config.CRT_SCANLINE_HEIGHT), 
            pygame.SRCALPHA
        )
        scan_surface.fill((*config.COLOR_BRIGHT[:3], config.CRT_SCANLINE_ALPHA))
        screen.blit(scan_surface, (0, scan_y))
    
    def _apply_snow(self, screen):
        num_pixels = int(self.width * self.height * config.CRT_SNOW_INTENSITY * 0.001)
        for _ in range(num_pixels):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(150, 255)
            screen.set_at((x, y), _tc((brightness, int(brightness * 0.7), 0)))
    
    def _apply_white_bars(self, screen):
        current_time = time.time()
        min_interval, max_interval = config.CRT_WHITE_BAR_INTERVAL
        if current_time - self.white_bar_timer > random.uniform(min_interval, max_interval):
            if random.random() < config.CRT_WHITE_BAR_CHANCE:
                bar_y = random.randint(0, self.height - 20)
                self.white_bars.append({
                    'y': bar_y,
                    'height': random.randint(1, 4),
                    'start': current_time,
                    'duration': random.uniform(0.05, 0.1)
                })
            self.white_bar_timer = current_time
        active = []
        for bar in self.white_bars:
            age = current_time - bar['start']
            if age < bar['duration']:
                alpha = int(100 * (1.0 - age / bar['duration']))
                bar_surface = pygame.Surface(
                    (self.width, bar['height']), 
                    pygame.SRCALPHA
                )
                bar_surface.fill((*config.COLOR_TEXT[:3], alpha))
                screen.blit(bar_surface, (0, bar['y']))
                active.append(bar)
        self.white_bars = active


_ROUND_MASK_CACHE = {}


def draw_round_mask(screen, width, height):
    """Draw circular mask for round display (blacks out the corners).

    PERF: the mask is built once and cached. It is a plain surface with a
    colorkey (fully opaque black corners, fully transparent circle), which is
    pixel-identical to the old per-pixel-alpha version but much cheaper to blit.
    """
    key = (width, height)
    mask = _ROUND_MASK_CACHE.get(key)
    if mask is None:
        mask = pygame.Surface((width, height))
        mask.fill((0, 0, 0))
        hole = (255, 0, 255)
        pygame.draw.circle(mask, hole, (width // 2, height // 2), min(width, height) // 2)
        mask.set_colorkey(hole)
        if pygame.display.get_surface() is not None:
            mask = mask.convert()
            mask.set_colorkey(hole)
        _ROUND_MASK_CACHE[key] = mask
    screen.blit(mask, (0, 0))


def draw_text_centered(screen, text, y, font, color):
    """Draw centered text"""
    surf = font.render(text, True, color)
    rect = surf.get_rect(center=(config.SCREEN_CENTER_X, y))
    screen.blit(surf, rect)
