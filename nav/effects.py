"""
ATLAS CRT Effects
Visual effects for authentic CRT display look
"""

import pygame
import random
import time
from . import config


class CRTEffects:
    """Manages all CRT visual effects"""
    
    def __init__(self, screen):
        self.screen = screen
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        
        # Scanline
        self.scan_line_pos = 0
        
        # Phosphor persistence
        self.phosphor_frames = []
        self.frame_count = 0
        
        # White interference bars
        self.white_bars = []
        self.white_bar_timer = 0
    
    def apply_all(self):
        """Apply all CRT effects to screen"""
        self.apply_scanline()
        self.apply_phosphor_glow()
        self.apply_snow()
        self.apply_white_bars()
        
        # Store frame for phosphor effect
        if self.frame_count % 3 == 0:
            self.phosphor_frames.append(self.screen.copy())
            if len(self.phosphor_frames) > config.CRT_PHOSPHOR_FRAMES:
                self.phosphor_frames.pop(0)
        
        self.frame_count += 1
    
    def apply_scanline(self):
        """Moving horizontal scanline"""
        scan_y = int(self.scan_line_pos) % self.height
        scan_surface = pygame.Surface(
            (self.width, config.CRT_SCANLINE_HEIGHT), 
            pygame.SRCALPHA
        )
        scan_surface.fill((255, 200, 80, config.CRT_SCANLINE_ALPHA))
        self.screen.blit(scan_surface, (0, scan_y))
        self.scan_line_pos += config.CRT_SCANLINE_SPEED
    
    def apply_phosphor_glow(self):
        """Phosphor persistence / ghosting effect"""
        if len(self.phosphor_frames) > 0:
            for i, frame in enumerate(self.phosphor_frames[-3:]):
                if frame is not None:
                    alpha = max(10, 30 - (i * 10))
                    frame.set_alpha(alpha)
                    self.screen.blit(frame, (0, 0))
    
    def apply_snow(self):
        """Static/snow noise effect"""
        intensity = config.CRT_SNOW_INTENSITY
        if intensity <= 0:
            return
        
        num_pixels = int(self.width * self.height * intensity * 0.001)
        for _ in range(num_pixels):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(150, 255)
            self.screen.set_at((x, y), (brightness, int(brightness * 0.7), 0))
    
    def apply_white_bars(self):
        """Horizontal interference bars"""
        current_time = time.time()
        
        # Possibly spawn new bar
        min_interval, max_interval = config.CRT_WHITE_BAR_INTERVAL
        if current_time - self.white_bar_timer > random.uniform(min_interval, max_interval):
            if random.random() < config.CRT_WHITE_BAR_CHANCE:
                bar_y = random.randint(0, self.height - 20)
                bar_height = random.randint(1, 8)
                self.white_bars.append({
                    'y': bar_y,
                    'height': bar_height,
                    'start_time': current_time,
                    'duration': random.uniform(0.08, 0.2)
                })
                self.white_bar_timer = current_time
        
        # Draw active bars
        active_bars = []
        for bar in self.white_bars:
            age = current_time - bar['start_time']
            if age < bar['duration']:
                alpha = int(150 * (1.0 - age / bar['duration']))
                bar_surface = pygame.Surface(
                    (self.width, bar['height']), 
                    pygame.SRCALPHA
                )
                bar_surface.fill((255, 176, 0, alpha))
                self.screen.blit(bar_surface, (0, bar['y']))
                active_bars.append(bar)
        
        self.white_bars = active_bars
    
    def reset(self):
        """Reset all effect states"""
        self.scan_line_pos = 0
        self.phosphor_frames = []
        self.white_bars = []
        self.frame_count = 0
