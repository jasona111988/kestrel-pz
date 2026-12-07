"""
ATLAS UI
User interface elements - buttons, info box, overlays
"""

import pygame
from . import config
from . import projection


class UI:
    """Manages all UI elements"""
    
    def __init__(self, screen):
        self.screen = screen
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        
        # Fonts
        try:
            self.font = pygame.font.Font(None, 18)
            self.small_font = pygame.font.Font(None, 16)
        except:
            self.font = pygame.font.SysFont("monospace", 18)
            self.small_font = pygame.font.SysFont("monospace", 16)
        
        # Button rectangles (calculated once)
        self._setup_buttons()
    
    def _setup_buttons(self):
        """Calculate button positions"""
        # Info box position (centered near bottom)
        box_x = config.SCREEN_CENTER_X - config.UI_BOX_WIDTH // 2
        box_y = config.UI_BOX_Y
        self.info_box_rect = pygame.Rect(box_x, box_y, config.UI_BOX_WIDTH, config.UI_BOX_HEIGHT)
        
        # Dest view button (above info box)
        button_x = config.SCREEN_CENTER_X - config.UI_BUTTON_WIDTH // 2
        button_y = box_y - config.UI_BUTTON_HEIGHT - 10
        self.dest_button_rect = pygame.Rect(button_x, button_y, 
                                            config.UI_BUTTON_WIDTH, config.UI_BUTTON_HEIGHT)
    
    def draw(self, center_lat, center_lon, zoom, render_progress, is_rendering,
             user_pos=None, dest_pos=None, dest_view_mode=False):
        """Draw all UI elements"""
        self._draw_info_box(center_lat, center_lon, zoom, render_progress, 
                           is_rendering, user_pos, dest_pos)
        self._draw_dest_button(dest_view_mode)
    
    def _draw_info_box(self, center_lat, center_lon, zoom, render_progress,
                       is_rendering, user_pos, dest_pos):
        """Draw the info box at bottom"""
        # Black background with border
        pygame.draw.rect(self.screen, (0, 0, 0), self.info_box_rect)
        pygame.draw.rect(self.screen, config.COLOR_TEXT, self.info_box_rect, 1)
        
        x = self.info_box_rect.x + 5
        y = self.info_box_rect.y + 5
        line_height = 16
        
        # Rendering status
        if is_rendering and render_progress < 1.0:
            text = self.small_font.render(f"Rendering {int(render_progress * 100)}%", 
                                         True, config.COLOR_ALERT)
        else:
            text = self.small_font.render("Ready", True, config.COLOR_DIM)
        self.screen.blit(text, (x, y))
        y += line_height
        
        # Zoom level
        text = self.small_font.render(f"Z{zoom}", True, config.COLOR_TEXT)
        self.screen.blit(text, (x, y))
        y += line_height
        
        # Coordinates
        text = self.small_font.render(f"{center_lat:.4f},{center_lon:.4f}", 
                                     True, config.COLOR_TEXT)
        self.screen.blit(text, (x, y))
        y += line_height
        
        # Distance to destination (if set)
        if dest_pos and user_pos:
            dist = projection.haversine_distance(
                user_pos[0], user_pos[1], dest_pos[0], dest_pos[1]
            )
            if dist < 1:
                dist_text = f"DEST: {int(dist * 1000)}m"
            else:
                dist_text = f"DEST: {dist:.1f}km"
            text = self.small_font.render(dist_text, True, config.COLOR_BRIGHT)
            self.screen.blit(text, (x, y))
    
    def _draw_dest_button(self, active=False):
        """Draw the destination view toggle button"""
        color = config.COLOR_BRIGHT if active else config.COLOR_DIM
        
        # Background and border
        pygame.draw.rect(self.screen, (0, 0, 0), self.dest_button_rect)
        pygame.draw.rect(self.screen, color, self.dest_button_rect, 2)
        
        # Label
        text = self.small_font.render("DEST VIEW", True, color)
        text_rect = text.get_rect(center=self.dest_button_rect.center)
        self.screen.blit(text, text_rect)
    
    def handle_click(self, pos):
        """Handle mouse/touch click, return which button was clicked"""
        if self.dest_button_rect.collidepoint(pos):
            return 'dest_view'
        return None
    
    def get_dest_button_rect(self):
        """Get destination button rectangle for external hit testing"""
        return self.dest_button_rect
