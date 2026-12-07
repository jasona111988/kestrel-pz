"""
Base Screen class with shared CRT effects
All screens inherit from this
"""
import pygame
import random
import time
from .. import config

class BaseScreen:
    """Base class for all ATLAS screens"""
    
    def __init__(self, screen):
        self.screen = screen
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        self.center_x = config.SCREEN_CENTER_X
        self.center_y = config.SCREEN_CENTER_Y
        
        # Fonts
        self.font_large = pygame.font.Font(None, 32)
        self.font_medium = pygame.font.Font(None, 24)
        self.font_small = pygame.font.Font(None, 18)
        
        # CRT effect state
        self.scan_line_pos = 0
        self.phosphor_frames = []
        self.frame_count = 0
        self.white_bars = []
        self.white_bar_timer = time.time()
        
        # Next screen to transition to (None = stay on current)
        self.next_state = None
        self.transition_data = {}  # Data to pass to next screen
        
    def handle_input(self, event):
        """
        Handle input events. Override in subclasses.
        Returns: True if event was handled
        """
        return False
    
    def handle_rotary(self, direction):
        """
        Handle rotary encoder rotation.
        direction: 1 = clockwise, -1 = counter-clockwise
        Override in subclasses.
        """
        pass
    
    def handle_rotary_press(self):
        """
        Handle rotary encoder button press.
        Override in subclasses.
        """
        pass
    
    def update(self, dt):
        """
        Update screen state. Override in subclasses.
        dt: delta time in seconds
        """
        pass
    
    def render(self):
        """
        Render screen content. Override in subclasses.
        Should NOT call pygame.display.flip() - that's done in main loop.
        """
        self.screen.fill(config.COLOR_BG)
    
    def apply_crt_effects(self):
        """Apply CRT visual effects - call at end of render()"""
        # Scan line
        scan_y = int(self.scan_line_pos) % self.height
        scan_surface = pygame.Surface((self.width, config.CRT_SCANLINE_HEIGHT), pygame.SRCALPHA)
        scan_surface.fill((*config.COLOR_BRIGHT[:3], config.CRT_SCANLINE_ALPHA))
        self.screen.blit(scan_surface, (0, scan_y))
        self.scan_line_pos += config.CRT_SCANLINE_SPEED
        
        # Phosphor glow (ghosting effect)
        if len(self.phosphor_frames) > 0:
            for i, frame in enumerate(self.phosphor_frames[-config.CRT_PHOSPHOR_FRAMES:]):
                if frame is not None:
                    alpha = max(10, 30 - (i * 10))
                    frame.set_alpha(alpha)
                    self.screen.blit(frame, (0, 0))
        
        # Snow/static
        num_pixels = int(self.width * self.height * config.CRT_SNOW_INTENSITY * 0.001)
        for _ in range(num_pixels):
            x = random.randint(0, self.width - 1)
            y = random.randint(0, self.height - 1)
            brightness = random.randint(150, 255)
            self.screen.set_at((x, y), (brightness, int(brightness * 0.7), 0))
        
        # Occasional white bars (interference)
        current_time = time.time()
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
        
        # Draw active white bars
        active_bars = []
        for bar in self.white_bars:
            age = current_time - bar['start_time']
            if age < bar['duration']:
                alpha = int(150 * (1.0 - age / bar['duration']))
                bar_surface = pygame.Surface((self.width, bar['height']), pygame.SRCALPHA)
                bar_surface.fill((*config.COLOR_TEXT[:3], alpha))
                self.screen.blit(bar_surface, (0, bar['y']))
                active_bars.append(bar)
        self.white_bars = active_bars
        
        # Store frame for phosphor effect
        if self.frame_count % 3 == 0:
            self.phosphor_frames.append(self.screen.copy())
            if len(self.phosphor_frames) > config.CRT_PHOSPHOR_FRAMES:
                self.phosphor_frames.pop(0)
        
        self.frame_count += 1
    
    def draw_text_centered(self, text, y, font=None, color=None):
        """Draw text centered horizontally"""
        if font is None:
            font = self.font_medium
        if color is None:
            color = config.COLOR_TEXT
        
        surface = font.render(text, True, color)
        rect = surface.get_rect(center=(self.center_x, y))
        self.screen.blit(surface, rect)
    
    def draw_menu_item(self, text, y, selected=False, font=None):
        """Draw a menu item, highlighted if selected"""
        if font is None:
            font = self.font_medium
        
        color = config.COLOR_HIGHLIGHT if selected else config.COLOR_TEXT
        prefix = "> " if selected else "  "
        
        surface = font.render(prefix + text, True, color)
        rect = surface.get_rect(center=(self.center_x, y))
        self.screen.blit(surface, rect)
    
    def draw_button(self, text, x, y, width, height, selected=False):
        """Draw a button box"""
        color = config.COLOR_HIGHLIGHT if selected else config.COLOR_DIM
        rect = pygame.Rect(x - width // 2, y - height // 2, width, height)
        
        # Border
        pygame.draw.rect(self.screen, color, rect, 2)
        
        # Text
        surface = self.font_small.render(text, True, color)
        text_rect = surface.get_rect(center=(x, y))
        self.screen.blit(surface, text_rect)
        
        return rect
    
    def draw_round_mask(self):
        """Apply circular mask for round display"""
        # Create mask surface
        mask = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        mask.fill((0, 0, 0, 255))
        pygame.draw.circle(mask, (0, 0, 0, 0), (self.center_x, self.center_y), config.SCREEN_RADIUS)
        
        # Invert: fill outside circle with black
        self.screen.blit(mask, (0, 0))