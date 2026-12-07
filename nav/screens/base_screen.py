"""
Base Screen class with shared CRT effects
All screens inherit from this
"""
import math
import pygame
import random
import time
from .. import config

try:
    from ...common.theme import c as _theme_c
except ImportError:
    def _theme_c(rgb):
        return rgb

# On-screen how-to lines ("ROTATE: ... PRESS: ...") are not drawn, as in the
# rest of Atlas (Jase removed them there 2026-11-29). SAT/NAV restyle 2026-12-07.
_HINT_PREFIXES = ('ROTATE:', 'PRESS:', 'ESC:', 'ROTATE ', 'TURN:')

class BaseScreen:
    """Base class for all ATLAS screens"""
    
    def __init__(self, screen):
        self.screen = screen
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        self.center_x = config.SCREEN_CENTER_X
        self.center_y = config.SCREEN_CENTER_Y
        
        # Fonts (Atlas sizes: settings rows 25, values 28, titles 48 outlined)
        self.font_large = pygame.font.Font(None, 30)
        self.font_medium = pygame.font.Font(None, 25)
        self.font_small = pygame.font.Font(None, 20)
        self.font_row = self.font_medium
        self._fonts = {}
        # Atlas outlined text (main menu / settings look)
        self.outline_color = _theme_c((150, 90, 0))
        self.letter_spacing = 3
        self.box_pad_x = 14
        self.box_pad_y = 5
        self.pulse_time = getattr(self, 'pulse_time', 0.0)
        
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
        # (one ghost frame instead of several: each full-screen alpha blit
        # cost ~5 ms on the Pi, 2026-12-07)
        if len(self.phosphor_frames) > 0:
            frame = self.phosphor_frames[-1]
            if frame is not None:
                frame.set_alpha(30)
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
        if isinstance(text, str) and text.lstrip().startswith(_HINT_PREFIXES):
            return          # how-to lines: not shown in Atlas
        if font is None:
            font = self.font_medium
        if color is None:
            color = config.COLOR_TEXT
        
        surface = font.render(text, True, color)
        rect = surface.get_rect(center=(self.center_x, y))
        self.screen.blit(surface, rect)
    
    def draw_menu_item(self, text, y, selected=False, font=None):
        """A one-word row (e.g. BACK) in the Atlas settings look."""
        self.draw_row(text, '', y, selected)
    
    def draw_button(self, text, x, y, width, height, selected=False):
        """Button box in the Atlas look (COMM MESH buttons): theme outline,
        brighter and thicker when selected."""
        color = config.COLOR_HIGHLIGHT if selected else self.outline_color
        rect = pygame.Rect(x - width // 2, y - height // 2, width, height)
        if selected:
            pygame.draw.rect(self.screen, _theme_c((20, 12, 0)), rect)
        pygame.draw.rect(self.screen, color, rect, 2 if selected else 1)
        surface = self.font_small.render(text, True,
                                         config.COLOR_HIGHLIGHT if selected else config.COLOR_TEXT)
        self.screen.blit(surface, surface.get_rect(center=(x, y)))
        return rect

    # ------------------------------------------------------------------
    # Atlas look helpers (screens/settings.py + screens/main_menu.py)
    # ------------------------------------------------------------------
    def _font(self, size):
        f = self._fonts.get(size)
        if f is None:
            f = self._fonts[size] = pygame.font.Font(None, size)
        return f

    def _pulse(self, i):
        t = time.time() * 6.8 + i * 0.7
        return 1.0 + 0.10 * math.sin(t * math.pi * 2)

    def half_width(self, y):
        """Half the usable row width at height y on the round screen."""
        return min(175, int(math.sqrt(max(0, 232 ** 2 - (y - self.center_y) ** 2))) - 28)

    def spaced_width(self, text, font):
        if not text:
            return 0
        return sum(font.size(ch)[0] for ch in text) + self.letter_spacing * (len(text) - 1)

    def draw_outlined(self, text, cx, cy, font, pulse=1.0, left=None):
        """Atlas outlined, letter-spaced text (outline + translucent fill)."""
        fill = tuple(min(255, int(c * pulse)) for c in config.COLOR_TEXT)
        x = (cx - self.spaced_width(text, font) // 2) if left is None else left
        h = font.get_height()
        for ch in text:
            o = font.render(ch, True, self.outline_color)
            for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)):
                self.screen.blit(o, (x + dx, cy - h // 2 + dy))
            f = font.render(ch, True, fill).convert_alpha()
            f.set_alpha(160)
            self.screen.blit(f, (x, cy - h // 2))
            x += font.size(ch)[0] + self.letter_spacing

    def draw_title(self, text, y=78):
        """Screen title like Atlas SETTINGS: outlined, spaced, pulsing,
        shrunk to fit the circle."""
        room = 2 * self.half_width(y) + 40
        size = 48
        while size > 26 and self.spaced_width(text, self._font(size)) > room:
            size -= 2
        self.draw_outlined(text, self.center_x, y, self._font(size), pulse=self._pulse(0))

    def draw_row(self, name, value, y, selected=False, index=0):
        """Settings row like Atlas: name left, value right; the selected
        row has a big outlined name and a box."""
        half = self.half_width(y)
        if selected:
            vs = self._font(28).render(value, True, config.COLOR_BRIGHT) if value else None
            room = 2 * half - (vs.get_width() if vs else 0) - 24
            size = 30
            while size > 18 and self.spaced_width(name, self._font(size)) > room:
                size -= 2
            font = self._font(size)
            self.draw_outlined(name, 0, y, font, pulse=self._pulse(index + 1),
                               left=self.center_x - half)
            if vs:
                self.screen.blit(vs, vs.get_rect(midright=(self.center_x + half, y)))
            h = font.get_height()
            box = pygame.Rect(self.center_x - half - self.box_pad_x, y - h // 2 - self.box_pad_y,
                              2 * half + 2 * self.box_pad_x, h + 2 * self.box_pad_y)
            pygame.draw.rect(self.screen, self.outline_color, box, 1)
            return box
        ns = self.font_row.render(name, True, config.COLOR_DIM)
        self.screen.blit(ns, ns.get_rect(midleft=(self.center_x - half, y)))
        if value:
            vs = self.font_row.render(value, True, config.COLOR_TEXT)
            self.screen.blit(vs, vs.get_rect(midright=(self.center_x + half, y)))
        return None

    def draw_popup_box(self, x, y, w, h):
        """Pop-up panel like Atlas: dark band fill, theme outline."""
        pygame.draw.rect(self.screen, config.COLOR_BG, (x, y, w, h))
        pygame.draw.rect(self.screen, _theme_c((20, 12, 0)), (x + 2, y + 2, w - 4, h - 4))
        pygame.draw.rect(self.screen, self.outline_color, (x, y, w, h), 1)
    
    def draw_round_mask(self):
        """Apply circular mask for round display"""
        # Create mask surface
        mask = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        mask.fill((0, 0, 0, 255))
        pygame.draw.circle(mask, (0, 0, 0, 0), (self.center_x, self.center_y), config.SCREEN_RADIUS)
        
        # Invert: fill outside circle with black
        self.screen.blit(mask, (0, 0))