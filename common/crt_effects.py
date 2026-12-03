"""
ATLAS Unified CRT Effects
Merged from intro animation CRTEffects, GPS base_screen, and SSTV components.
All modules use this single implementation, configured via master settings.
"""
import pygame
import random
import time

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb



class CRTEffects:
    """CRT visual effects overlay - scanline, snow, white bars, phosphor flicker"""
    
    def __init__(self, width, height, settings=None):
        self.width = width
        self.height = height
        
        # Load settings or use defaults
        s = settings or {}
        self.enabled = s.get('crt_enabled', True)
        self.scanline_speed = s.get('crt_scanline_speed', 1.5)
        self.scanline_height = s.get('crt_scanline_height', 6)
        self.scanline_alpha = s.get('crt_scanline_alpha', 40)
        self.snow_intensity = s.get('crt_snow_intensity', 0.02)
        self.white_bar_chance = s.get('crt_white_bar_chance', 0.25)
        self.white_bar_interval = s.get('crt_white_bar_interval', (3, 7))
        self.phosphor_frames_count = s.get('crt_phosphor_frames', 3)
        self._apply_bar_rate(s)
        
        # Internal state
        self.scan_line_pos = 0
        self.white_bars = []
        self.white_bar_timer = time.time()
        self.frame_count = 0
        self.phosphor_frames = []
        
        # Glow color (derived from theme - amber by default)
        self.glow_color = s.get('glow_color', (255, 200, 80))
        self.text_color = s.get('text_color', (255, 176, 0))
    
    def update_settings(self, settings):
        """Update CRT settings at runtime (e.g., from master settings screen)"""
        self.enabled = settings.get('crt_enabled', self.enabled)
        self.scanline_speed = settings.get('crt_scanline_speed', self.scanline_speed)
        self.scanline_alpha = settings.get('crt_scanline_alpha', self.scanline_alpha)
        self.snow_intensity = settings.get('crt_snow_intensity', self.snow_intensity)
        self.white_bar_chance = settings.get('crt_white_bar_chance', self.white_bar_chance)
        self.scanline_height = settings.get('crt_scanline_height', self.scanline_height)
        self._apply_bar_rate(settings)

    def _apply_bar_rate(self, settings):
        """Settings > INTERFERENCE BARS (OFF / RARE / SOMETIMES / OFTEN / CONSTANT)."""
        try:
            from .theme import bar_rate
            rate = bar_rate(settings)
        except Exception:
            rate = None
        if rate is not None:
            self.white_bar_chance, self.white_bar_interval = rate
    
    def apply_scanline(self, screen):
        """Moving horizontal scanline"""
        scan_y = int(self.scan_line_pos) % self.height
        from . import scan_bar   # SCAN EFFECT: scan line or hum bar
        scan_bar.draw(screen, scan_y, self.scanline_height, self.scanline_alpha,
                      _tc(self.glow_color))
        self.scan_line_pos += self.scanline_speed

    def apply_snow(self, screen):
        """Light static/snow noise"""
        num_pixels = int(self.width * self.height * self.snow_intensity * 0.001)
        for _ in range(num_pixels):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(150, 255)
            screen.set_at((x, y), _tc((brightness, int(brightness * 0.7), 0)))
    
    def apply_white_bars(self, screen):
        """Occasional horizontal interference bars"""
        current_time = time.time()
        min_interval, max_interval = self.white_bar_interval
        
        if current_time - self.white_bar_timer > random.uniform(min_interval, max_interval):
            if random.random() < self.white_bar_chance:
                bar_y = random.randint(0, self.height - 20)
                bar_height = random.randint(1, 8)
                self.white_bars.append({
                    'y': bar_y,
                    'height': bar_height,
                    'start_time': current_time,
                    'duration': random.uniform(0.08, 0.2)
                })
            self.white_bar_timer = current_time
        
        active_bars = []
        for bar in self.white_bars:
            age = current_time - bar['start_time']
            if age < bar['duration']:
                alpha = int(150 * (1.0 - age / bar['duration']))
                bar_surface = pygame.Surface((self.width, bar['height']), pygame.SRCALPHA)
                bar_surface.fill((*_tc(self.text_color)[:3], alpha))
                screen.blit(bar_surface, (0, bar['y']))
                active_bars.append(bar)
        self.white_bars = active_bars
    
    def apply_phosphor(self, screen):
        """Phosphor ghosting / persistence effect"""
        if len(self.phosphor_frames) > 0:
            for i, frame in enumerate(self.phosphor_frames[-self.phosphor_frames_count:]):
                if frame is not None:
                    alpha = max(10, 30 - (i * 10))
                    frame.set_alpha(alpha)
                    screen.blit(frame, (0, 0))
        
        # Store frame for phosphor (every 3rd frame to save memory)
        if self.frame_count % 3 == 0:
            self.phosphor_frames.append(screen.copy())
            if len(self.phosphor_frames) > self.phosphor_frames_count:
                self.phosphor_frames.pop(0)
    
    def apply_all(self, screen):
        """Apply all CRT effects as overlay"""
        if not self.enabled:
            return
        
        self.apply_scanline(screen)
        self.apply_snow(screen)
        self.apply_white_bars(screen)
        # Phosphor is expensive - only use when explicitly wanted
        self.frame_count += 1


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
