"""
Base Screen class for ATLAS Launcher
All launcher screens inherit from this.
Adapted from ATLAS GPS base_screen.py
"""
import pygame
import time
from ..common import config
from ..common.crt_effects import CRTEffects, draw_round_mask


class BaseScreen:
    """Base class for all ATLAS launcher screens"""
    
    def __init__(self, screen, master_settings=None):
        self.screen = screen
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        self.center_x = config.SCREEN_CENTER_X
        self.center_y = config.SCREEN_CENTER_Y
        
        # Master settings reference
        self.master_settings = master_settings or {}
        
        # Fonts
        self.font_large = pygame.font.Font(None, 36)
        self.font_medium = pygame.font.Font(None, 24)
        self.font_small = pygame.font.Font(None, 18)
        self.font_title = pygame.font.Font(None, 32)
        
        # CRT effects (configured from master settings)
        self.crt = CRTEffects(self.width, self.height, self.master_settings)
        
        # State transition
        self.next_state = None
        self.transition_data = {}
    
    def handle_rotary(self, direction):
        """Handle rotary encoder rotation. Override in subclasses."""
        pass
    
    def handle_select(self):
        """Handle select button press. Override in subclasses."""
        pass
    
    def handle_hold(self):
        """Handle hold action. Override in subclasses."""
        pass
    
    def handle_back(self):
        """Handle back button. Override in subclasses."""
        pass
    
    def update(self, dt):
        """Update screen state. Override in subclasses."""
        pass
    
    def render(self):
        """Render screen. Override in subclasses. Do NOT call pygame.display.flip()."""
        self.screen.fill(config.COLOR_BG)
    
    def apply_crt_and_mask(self):
        """Apply CRT effects and round mask - call at end of render()"""
        self.crt.apply_all(self.screen)
        draw_round_mask(self.screen, self.width, self.height)
    
    def draw_text_centered(self, text, y, font=None, color=None):
        """Draw text centered horizontally"""
        if font is None:
            font = self.font_medium
        if color is None:
            color = config.COLOR_TEXT
        surface = font.render(text, True, color)
        rect = surface.get_rect(center=(self.center_x, y))
        self.screen.blit(surface, rect)
    
    def draw_separator(self, y, width=200):
        """Draw a horizontal separator line"""
        x_start = self.center_x - width // 2
        x_end = self.center_x + width // 2
        pygame.draw.line(self.screen, config.COLOR_FAINT, (x_start, y), (x_end, y), 1)
