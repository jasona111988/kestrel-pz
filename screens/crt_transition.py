"""
CRT Glitch Transition Effect
Vertical hold loss, static burst, horizontal tears between screen changes
Supports modes: off, auto (randomized), on (fixed)
"""
import pygame
import random
import math
import time
from ..common import config

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb



class CRTTransition:
    """Handles CRT glitch transition effects between screens"""
    
    # Duration bounds for auto mode
    MIN_DURATION = 0.3
    MAX_DURATION = 0.9
    
    # Heavy glitch chance (10%)
    HEAVY_GLITCH_CHANCE = 0.10
    
    def __init__(self, screen):
        self.screen = screen
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        
        # Transition state
        self.active = False
        self.start_time = 0
        
        # Effect parameters (defaults for 'on' mode)
        self.duration = 0.7
        self.roll_speed_mult = 1.0
        self.static_mult = 1.0
        self.tear_mult = 1.0
        self.h_bar_count = 8
        self.is_heavy = False
        
        # Captured surfaces
        self.pre_surface = None
        self.post_surface = None
        
        # Callback when transition completes
        self.on_complete = None
    
    def start(self, pre_surface, post_surface, mode='on', on_complete=None):
        """
        Start a transition between two screens.
        
        Args:
            pre_surface: Surface of the screen we're leaving
            post_surface: Surface of the screen we're going to
            mode: 'off', 'auto', or 'on'
            on_complete: Optional callback when transition finishes
        """
        self.on_complete = on_complete
        try:  # Settings > TRANSITIONS applies to every program
            from atlas_mini.common.theme import transitions_on
            if not transitions_on():
                mode = 'off'
        except ImportError:
            pass
        
        # Handle 'off' mode - instant switch
        if mode == 'off':
            self.active = False
            if on_complete:
                on_complete()
            return
        
        self.pre_surface = pre_surface.copy()
        self.post_surface = post_surface.copy()
        
        # Set parameters based on mode
        if mode == 'auto':
            self._randomize_parameters()
        else:
            # 'on' mode - fixed defaults
            self._set_default_parameters()
        
        self.active = True
        self.start_time = time.time()
    
    def _set_default_parameters(self):
        """Set fixed parameters for 'on' mode"""
        self.duration = 0.7
        self.roll_speed_mult = 1.0
        self.static_mult = 1.0
        self.tear_mult = 1.0
        self.h_bar_count = 8
        self.is_heavy = False
    
    def _randomize_parameters(self):
        """Randomize parameters for 'auto' mode"""
        # Check for heavy glitch
        self.is_heavy = random.random() < self.HEAVY_GLITCH_CHANCE
        
        if self.is_heavy:
            # Heavy glitch: longer, more intense
            self.duration = random.uniform(0.7, self.MAX_DURATION)
            self.roll_speed_mult = random.uniform(1.2, 1.8)
            self.static_mult = random.uniform(1.5, 2.5)
            self.tear_mult = random.uniform(1.5, 2.0)
            self.h_bar_count = random.randint(12, 20)
        else:
            # Normal auto: varied but reasonable
            self.duration = random.uniform(self.MIN_DURATION, self.MAX_DURATION)
            self.roll_speed_mult = random.uniform(0.7, 1.4)
            self.static_mult = random.uniform(0.5, 1.5)
            self.tear_mult = random.uniform(0.5, 1.5)
            self.h_bar_count = random.randint(4, 12)
    
    def update(self):
        """Update transition state, returns True if still active"""
        if not self.active:
            return False
        
        elapsed = time.time() - self.start_time
        if elapsed >= self.duration:
            self.active = False
            if self.on_complete:
                self.on_complete()
            return False
        
        return True
    
    def render(self):
        """Render the transition effect"""
        if not self.active:
            return
        
        elapsed = time.time() - self.start_time
        progress = min(1.0, elapsed / self.duration)
        
        self.screen.fill(config.COLOR_BG)
        
        # Phase 1 (0-15%): Initial instability
        if progress < 0.15:
            phase_progress = progress / 0.15
            self._draw_rolling_screen(
                self.pre_surface,
                roll_offset=int(phase_progress * 80 * self.roll_speed_mult),
                h_offset=int(math.sin(phase_progress * 20) * 15 * self.tear_mult),
                tear_intensity=phase_progress * 0.3 * self.tear_mult
            )
            self._draw_static((0.1 + phase_progress * 0.3) * self.static_mult)
        
        # Phase 2 (15-50%): Heavy glitch - fast roll, lots of static
        elif progress < 0.5:
            phase_progress = (progress - 0.15) / 0.35
            roll_speed = (400 + phase_progress * 600) * self.roll_speed_mult
            roll_offset = int((progress - 0.15) * roll_speed) % self.height
            
            self._draw_rolling_blend(
                self.pre_surface,
                self.post_surface,
                roll_offset,
                blend=phase_progress,
                h_offset=int(math.sin(progress * 50) * 25 * self.tear_mult * (1 - phase_progress)),
                tear_intensity=0.5 * self.tear_mult * (1 - phase_progress)
            )
            self._draw_static(0.4 * self.static_mult * (1 - phase_progress * 0.5))
            self._draw_horizontal_bars(self.h_bar_count)
        
        # Phase 3 (50-70%): Slowing down, new content dominant
        elif progress < 0.7:
            phase_progress = (progress - 0.5) / 0.2
            roll_offset = int((1 - phase_progress) * 100 * self.roll_speed_mult)
            h_offset = int(math.sin(progress * 30) * 10 * self.tear_mult * (1 - phase_progress))
            
            self._draw_rolling_screen(
                self.post_surface,
                roll_offset=roll_offset,
                h_offset=h_offset,
                tear_intensity=0.2 * self.tear_mult * (1 - phase_progress)
            )
            self._draw_static(0.15 * self.static_mult * (1 - phase_progress))
        
        # Phase 4 (70-100%): Stabilizing
        else:
            phase_progress = (progress - 0.7) / 0.3
            jitter = int((1 - phase_progress) * 5 * self.tear_mult)
            h_offset = random.randint(-jitter, jitter) if jitter > 0 else 0
            v_offset = random.randint(-jitter, jitter) if jitter > 0 else 0
            
            self.screen.blit(self.post_surface, (h_offset, v_offset))
            self._draw_static(0.05 * self.static_mult * (1 - phase_progress))
    
    def _draw_rolling_screen(self, surface, roll_offset, h_offset=0, tear_intensity=0):
        """Draw screen with vertical roll effect"""
        if roll_offset > 0 and roll_offset < self.height:
            # Top portion (from bottom of source)
            top_rect = pygame.Rect(0, self.height - roll_offset, self.width, roll_offset)
            top_portion = surface.subsurface(top_rect)
            self.screen.blit(top_portion, (h_offset, 0))
            
            # Bottom portion (from top of source)
            bottom_rect = pygame.Rect(0, 0, self.width, self.height - roll_offset)
            bottom_portion = surface.subsurface(bottom_rect)
            self.screen.blit(bottom_portion, (h_offset, roll_offset))
        else:
            self.screen.blit(surface, (h_offset, 0))
        
        # Horizontal tear line at roll boundary
        if tear_intensity > 0 and 0 < roll_offset < self.height:
            tear_y = roll_offset
            
            # Bright tear line
            tear_surface = pygame.Surface((self.width, 3), pygame.SRCALPHA)
            tear_surface.fill((*config.COLOR_BRIGHT[:3], int(200 * tear_intensity)))
            self.screen.blit(tear_surface, (0, tear_y - 1))
            
            # Random horizontal displacement near tear
            if random.random() < tear_intensity:
                for dy in range(-8, 8):
                    if 0 <= tear_y + dy < self.height:
                        offset = random.randint(-15, 15)
                        line = pygame.Surface((self.width, 1))
                        line.blit(self.screen, (-offset, -(tear_y + dy)))
                        self.screen.blit(line, (0, tear_y + dy))
    
    def _draw_rolling_blend(self, surface1, surface2, roll_offset, blend, h_offset=0, tear_intensity=0):
        """Draw blended rolling screens"""
        blended = pygame.Surface((self.width, self.height))
        blended.blit(surface1, (0, 0))
        surface2.set_alpha(int(blend * 255))
        blended.blit(surface2, (0, 0))
        surface2.set_alpha(255)
        
        self._draw_rolling_screen(blended, roll_offset, h_offset, tear_intensity)
    
    def _draw_static(self, intensity):
        """Draw TV static noise"""
        if intensity <= 0:
            return
        
        num_pixels = int(self.width * self.height * intensity * 0.02)
        for _ in range(num_pixels):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(100, 255)
            color = _tc((brightness, int(brightness * 0.6), 0))
            self.screen.set_at((x, y), color)
    
    def _draw_horizontal_bars(self, count):
        """Draw horizontal interference bars"""
        for _ in range(count):
            y = random.randint(0, self.height - 1)
            height = random.randint(1, 4)
            alpha = random.randint(50, 150)
            bar = pygame.Surface((self.width, height), pygame.SRCALPHA)
            bar.fill((*config.COLOR_TEXT[:3], alpha))
            self.screen.blit(bar, (0, y))
