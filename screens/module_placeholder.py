"""
Module Placeholder Screen
Shown when a module is selected but not yet integrated.
Will be replaced by actual module launches once programs are wired in.
"""
import pygame
import math
import time
from .base_screen import BaseScreen
from ..common import config


# Module display info
MODULE_INFO = {
    config.STATE_MODULE_SSTV: {
        'name': 'SSTV TRANSCEIVER',
        'desc': 'Slow-Scan Television',
        'status': 'READY FOR INTEGRATION',
    },
    config.STATE_MODULE_COMM: {
        'name': 'COMM TERMINAL',
        'desc': 'Morse / LoRa Communications',
        'status': 'READY FOR INTEGRATION',
    },
    config.STATE_MODULE_TELETYPE: {
        'name': 'TELETYPE',
        'desc': 'Text over audio',
        'status': 'READY',
    },
    config.STATE_MODULE_NAV: {
        'name': 'SAT/NAV',
        'desc': 'Maps and navigation',
        'status': 'READY',
    },
    config.STATE_MODULE_RADIO: {
        'name': 'RADIO',
        'desc': 'SA818 Transceiver Control',
        'status': 'NOT YET WRITTEN',
    },
}


class ModulePlaceholderScreen(BaseScreen):
    """Placeholder for modules not yet integrated"""
    
    def __init__(self, screen, module_state, master_settings=None):
        super().__init__(screen, master_settings)
        self.module_state = module_state
        self.info = MODULE_INFO.get(module_state, {
            'name': 'UNKNOWN',
            'desc': '',
            'status': 'NOT AVAILABLE',
        })
        self.pulse_time = 0
        self.boot_time = time.time()
    
    def handle_back(self):
        """Return to main menu"""
        self.next_state = config.STATE_MAIN_MENU
    
    def handle_select(self):
        """Also return to main menu"""
        self.next_state = config.STATE_MAIN_MENU
    
    def update(self, dt):
        self.pulse_time += dt
    
    def render(self):
        self.screen.fill(config.COLOR_BG)
        
        elapsed = time.time() - self.boot_time
        
        # Module name
        self.draw_text_centered(self.info['name'], 150,
                                font=self.font_title, color=config.COLOR_TEXT)
        
        # Separator
        self.draw_separator(175, width=250)
        
        # Description
        if self.info['desc']:
            self.draw_text_centered(self.info['desc'], 210,
                                    font=self.font_medium, color=config.COLOR_DIM)
        
        # Status with pulse
        pulse = 0.6 + 0.4 * math.sin(self.pulse_time * 2)
        status_color = (
            int(config.COLOR_ALERT[0] * pulse),
            int(config.COLOR_ALERT[1] * pulse),
            int(config.COLOR_ALERT[2] * pulse),
        )
        self.draw_text_centered(self.info['status'], 270,
                                font=self.font_medium, color=status_color)
        
        # Decorative box around status
        box_width = 280
        box_height = 36
        box_rect = pygame.Rect(
            self.center_x - box_width // 2,
            270 - box_height // 2,
            box_width, box_height
        )
        pygame.draw.rect(self.screen, config.COLOR_FAINT, box_rect, 1)
        
        # Footer
        
        self.apply_crt_and_mask()
