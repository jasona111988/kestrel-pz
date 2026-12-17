"""
UI Components for Comm Terminal
CRT effects, lined text areas, status box - ATLAS GPS styling

Updated: LinedTextArea supports right_margin to shrink lines
when the right-side conversation menu is visible.

v7: MessageEntry carries metadata (direction, delivery, hops, snr, etc).
    LinedTextArea supports message-by-message browsing with highlight.
    Pending ACK messages pulse while awaiting delivery confirmation.
"""

import pygame
import random
import time
import math
from datetime import datetime

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb


try:
    from .. import config
except ImportError:
    import config

try:  # retro emoji glyphs in chat lines (Jase, 2026-12-17)
    from atlas_mini.common import glyphs as _glyphs
    _gsize, _grender = _glyphs.size, _glyphs.render
except Exception:
    _glyphs = None

    def _gsize(font, text):
        return font.size(text)

    def _grender(font, text, aa, color):
        return font.render(text, aa, color)


try:  # SCAN EFFECT: scan line or hum bar (common/scan_bar.py)
    from atlas_mini.common import scan_bar as _scan_bar
except ImportError:
    _scan_bar = None

class CRTEffects:
    """CRT visual effects matching ATLAS GPS"""
    
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.scan_line_pos = 0
        self.frame_count = 0
        self.white_bars = []
        self.white_bar_timer = time.time()
    
    def apply_all(self, screen):
        if not getattr(config, 'CRT_ENABLED', True):   # Settings > CRT EFFECTS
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
                self.white_bars.append({
                    'y': random.randint(0, self.height - 20),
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


class StatusBox:
    """Centered status display box"""
    
    def __init__(self, x, y, width, height):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.text = "READY"
        self.active = False
    
    def draw(self, screen, font):
        color = config.COLOR_BRIGHT if self.active else config.COLOR_DIM
        rect = pygame.Rect(self.x - self.width // 2, self.y, self.width, self.height)
        pygame.draw.rect(screen, color, rect, 1)
        text_surf = font.render(self.text, True, color)
        text_rect = text_surf.get_rect(center=(self.x, self.y + self.height // 2))
        screen.blit(text_surf, text_rect)


class MessageEntry:
    """A message with timestamp and optional metadata for info popup."""
    def __init__(self, text, timestamp=None, direction=None, delivery=None,
                 from_id='', from_name='', to_id='', hops=None, snr=None,
                 is_broadcast=False, pending_ack=False):
        self.text = text
        self.timestamp = timestamp or datetime.now()
        # Metadata for message info popup
        self.direction = direction      # 'tx' or 'rx'
        self.delivery = delivery        # DELIVERY_* constant or None
        self.from_id = from_id
        self.from_name = from_name
        self.to_id = to_id
        self.hops = hops                # Hop count from ACK or node data
        self.snr = snr                  # SNR for received messages
        self.is_broadcast = is_broadcast
        self.pending_ack = pending_ack  # True while waiting for ACK (flashing clock)
    
    def get_timestamp_str(self):
        return self.timestamp.strftime("%H:%M:%S")


class LinedTextArea:
    """Text area with notebook-style lines extending to circular screen edge.
    
    right_margin: when > 0, the right edge of each line is pulled in
    by that many pixels (used when conv menu is visible on right side).
    
    v7: Message-by-message browsing with highlight. Pending ACK pulse.
    """
    
    def __init__(self, label, y_start, num_lines, edge_buffer):
        self.label = label
        self.y_start = y_start
        self.num_lines = num_lines
        self.edge_buffer = edge_buffer
        self.right_margin = 0
        self.history = []
        self.scroll_offset = 0
        self.selected = False
        self.browsing = False
        self.current_text = ""
        self._cache_valid = False
        self._cached_lines = []     # [(text, is_current, msg_index, entry), ...]
        self._last_right_margin = 0
        self.pulse_time = 0
        # Message-by-message browsing
        self.selected_msg = 0       # Index into history (0 = newest)
    
    def _get_line_x_extent(self, y, screen_width, screen_height):
        """Calculate x start and end for a line at given y, respecting circular mask.
        Applies right_margin to shrink x_end when conv menu is visible.
        """
        center_x = screen_width // 2
        center_y = screen_height // 2
        radius = screen_width // 2 - self.edge_buffer
        
        dy = abs(y - center_y)
        if dy >= radius:
            return None, None
        
        dx = math.sqrt(radius * radius - dy * dy)
        x_start = int(center_x - dx)
        x_end = int(center_x + dx)
        
        # Shrink right edge for conv menu
        if self.right_margin > 0:
            x_end = min(x_end, screen_width - self.right_margin)
        
        return x_start, x_end
    
    def add_message(self, message, timestamp=None):
        if message and message.strip():
            entry = MessageEntry(message.strip(), timestamp)
            self.history.insert(0, entry)
            self._cache_valid = False
            if not self.browsing:
                self.scroll_offset = 0
    
    def invalidate_cache(self):
        self._cache_valid = False
    
    def scroll_up(self):
        """Move to older message (higher index)."""
        if self.browsing and self.history:
            if self.selected_msg < len(self.history) - 1:
                self.selected_msg += 1
            self._scroll_to_selected()
    
    def scroll_down(self):
        """Move to newer message (lower index)."""
        if self.browsing:
            if self.selected_msg > 0:
                self.selected_msg -= 1
            self._scroll_to_selected()
    
    def _scroll_to_selected(self):
        """Adjust scroll_offset so the selected message is visible."""
        if not self._cached_lines:
            return
        # Find the first line of the selected message
        first_line = None
        last_line = None
        for idx, (_, _, msg_idx, _) in enumerate(self._cached_lines):
            if msg_idx == self.selected_msg:
                if first_line is None:
                    first_line = idx
                last_line = idx
        if first_line is None:
            return
        # Ensure first line is visible
        if first_line < self.scroll_offset:
            self.scroll_offset = first_line
        elif first_line >= self.scroll_offset + self.num_lines:
            self.scroll_offset = first_line - self.num_lines + 1
        # Also try to show last line if possible
        if last_line is not None and last_line >= self.scroll_offset + self.num_lines:
            self.scroll_offset = max(0, last_line - self.num_lines + 1)
    
    def enter_browse_mode(self):
        self.browsing = True
        self.selected_msg = 0
        self.scroll_offset = 0
    
    def exit_browse_mode(self):
        self.browsing = False
        self.selected_msg = 0
        self.scroll_offset = 0
    
    def get_selected_entry(self):
        """Return the MessageEntry for the currently selected message, or None."""
        if not self.browsing or not self.history:
            return None
        if 0 <= self.selected_msg < len(self.history):
            entry = self.history[self.selected_msg]
            if isinstance(entry, MessageEntry):
                return entry
        return None
    
    def _wrap_text(self, text, font, max_width):
        """Wrap text to fit within max_width"""
        text = ''.join(c for c in text if c == '\n' or (ord(c) >= 32 and ord(c) < 127) or ord(c) > 127)
        words = text.split(' ')
        lines = []
        current_line = ""
        for word in words:
            test_line = current_line + (" " if current_line else "") + word
            test_width = _gsize(font, test_line)[0]
            if test_width <= max_width:
                current_line = test_line
            else:
                if current_line:
                    lines.append(current_line)
                if _gsize(font, word)[0] > max_width:
                    while word:
                        for i in range(len(word), 0, -1):
                            if _glyphs and _glyphs.safe_cut(word, i) != i:
                                continue           # never split an emoji
                            if _gsize(font, word[:i])[0] <= max_width:
                                lines.append(word[:i])
                                word = word[i:]
                                break
                        else:
                            lines.append(word[0])
                            word = word[1:]
                else:
                    current_line = word
        if current_line:
            lines.append(current_line)
        return lines if lines else [""]
    
    def _build_line_cache(self, font_text, font_timestamp, content_width):
        """Build cache of all lines with message index tracking.
        
        Each cached line: (text_string, is_current, msg_index, entry_ref)
          msg_index: -1 = current_text preview, 0+ = index into self.history
          entry_ref: MessageEntry or None
        """
        lines = []
        
        if self.current_text:
            ts_str = datetime.now().strftime("%H:%M:%S") + " "
            wrapped = self._wrap_text(self.current_text, font_text, content_width - font_timestamp.size(ts_str)[0] - 10)
            for i, line in enumerate(wrapped):
                if i == 0:
                    lines.append((ts_str + line, False, -1, None))
                else:
                    lines.append(("         " + line, False, -1, None))
        
        for msg_idx, entry in enumerate(self.history):
            ts_str = entry.get_timestamp_str() + " " if isinstance(entry, MessageEntry) else ""
            msg_text = entry.text if isinstance(entry, MessageEntry) else str(entry)
            wrapped = self._wrap_text(msg_text, font_text, content_width - font_timestamp.size(ts_str)[0] - 10)
            for i, line in enumerate(wrapped):
                if i == 0:
                    lines.append((ts_str + line, False, msg_idx, entry))
                else:
                    lines.append(("         " + line, False, msg_idx, entry))
        
        self._cached_lines = lines
        self._cache_valid = True
        self._last_right_margin = self.right_margin
    
    def draw(self, screen, font_label, font_text, font_timestamp):
        """Draw the lined text area"""
        screen_width = config.SCREEN_WIDTH
        screen_height = config.SCREEN_HEIGHT
        line_height = config.LINE_HEIGHT
        
        # Invalidate cache if right_margin changed
        if self.right_margin != self._last_right_margin:
            self._cache_valid = False
        
        self.pulse_time += 0.033
        pulse = 0.85 + 0.15 * math.sin(self.pulse_time * 1.5)
        
        if self.browsing:
            line_color = config.COLOR_DIM
            label_color = config.COLOR_BRIGHT
            text_color = config.COLOR_TEXT
        elif self.selected:
            line_color = tuple(int(c * 0.6 * pulse) for c in config.COLOR_DIM)
            label_color = config.COLOR_HIGHLIGHT
            text_color = config.COLOR_TEXT
        else:
            line_color = tuple(int(c * 0.5 * pulse) for c in config.COLOR_FAINT)
            label_color = config.COLOR_DIM
            text_color = config.COLOR_DIM
        
        label_x, label_x_end = self._get_line_x_extent(self.y_start - 5, screen_width, screen_height)
        if label_x:
            if self.label:   # rooms show their name in the top boxes instead
                label_surf = font_label.render(self.label + ":", True, label_color)
                screen.blit(label_surf, (label_x + 5, self.y_start - 18))
            pygame.draw.line(screen, line_color, (label_x, self.y_start - 2), 
                           (label_x_end, self.y_start - 2), 1)
        
        mid_y = self.y_start + (self.num_lines // 2) * line_height
        x_start, x_end = self._get_line_x_extent(mid_y, screen_width, screen_height)
        content_width = (x_end - x_start - 20) if x_start and x_end else 300
        
        if not self._cache_valid:
            self._build_line_cache(font_text, font_timestamp, content_width)
        
        for i in range(self.num_lines):
            line_y = self.y_start + i * line_height
            x_start, x_end = self._get_line_x_extent(line_y + line_height - 2, screen_width, screen_height)
            
            if x_start is None:
                continue
            
            pygame.draw.line(screen, line_color, (x_start, line_y + line_height - 2), 
                           (x_end, line_y + line_height - 2), 1)
            
            text_idx = self.scroll_offset + i
            if text_idx < len(self._cached_lines):
                text, _, msg_index, entry = self._cached_lines[text_idx]
                
                # Determine text color for this line
                line_text_color = text_color
                
                # Highlight selected message in browse mode
                is_selected_msg = (self.browsing and msg_index >= 0 and
                                   msg_index == self.selected_msg)
                if is_selected_msg:
                    # Draw amber highlight band
                    band_w = x_end - x_start
                    if band_w > 0:
                        highlight = pygame.Surface((band_w, line_height), pygame.SRCALPHA)
                        highlight.fill((*config.COLOR_DIM[:3], 50))
                        screen.blit(highlight, (x_start, line_y))
                    line_text_color = config.COLOR_BRIGHT
                
                # Pending ACK: pulse the message text
                if entry and getattr(entry, 'pending_ack', False):
                    flash = 0.3 + 0.7 * abs(math.sin(self.pulse_time * 4.0))
                    line_text_color = tuple(
                        int(c * flash) for c in config.COLOR_BRIGHT
                    )
                
                text_surf = _grender(font_text, text, True, line_text_color)
                screen.blit(text_surf, (x_start + 5, line_y + 2))
        
        total_lines = len(self._cached_lines)
        if total_lines > self.num_lines:
            _, x_end_top = self._get_line_x_extent(self.y_start, screen_width, screen_height)
            _, x_end_bot = self._get_line_x_extent(self.y_start + (self.num_lines - 1) * line_height, 
                                                    screen_width, screen_height)
            
            arrow_color = config.COLOR_BRIGHT if self.browsing else config.COLOR_DIM
            arrow_x = min(x_end_top, x_end_bot) - 8 if x_end_top and x_end_bot else screen_width - 20
            
            if self.scroll_offset > 0:
                pygame.draw.polygon(screen, arrow_color, [
                    (arrow_x - 4, self.y_start + 8),
                    (arrow_x, self.y_start + 2),
                    (arrow_x + 4, self.y_start + 8)
                ])
            
            if self.scroll_offset + self.num_lines < total_lines:
                bot_y = self.y_start + self.num_lines * line_height - 5
                pygame.draw.polygon(screen, arrow_color, [
                    (arrow_x - 4, bot_y - 6),
                    (arrow_x, bot_y),
                    (arrow_x + 4, bot_y - 6)
                ])


# Legacy components kept for compatibility
class ScrollableBox(LinedTextArea):
    """Backwards compatible wrapper"""
    def __init__(self, title, x, y, width, height, visible_lines=3):
        super().__init__(title.replace(":", ""), y, visible_lines, config.MENU_EDGE_BUFFER)


class LevelMeter:
    """Audio level meter"""
    def __init__(self, x, y, width, height):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.level = 0
        self.threshold = 0.15
    
    def draw(self, screen):
        pygame.draw.rect(screen, config.COLOR_DIM, 
                        (self.x, self.y, self.width, self.height), 1)
        fill_width = int(self.width * self.level)
        if fill_width > 0:
            color = config.COLOR_BRIGHT if self.level > self.threshold else config.COLOR_TEXT
            pygame.draw.rect(screen, color,
                           (self.x + 1, self.y + 1, fill_width - 2, self.height - 2))


class Button:
    """Simple button with ATLAS styling"""
    def __init__(self, text, x, y, width, height):
        self.text = text
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.selected = False
        self.active = False
        self.editing = False
        self.disabled = False
    
    @property
    def rect(self):
        return pygame.Rect(self.x - self.width // 2, self.y - self.height // 2,
                          self.width, self.height)
    
    def draw(self, screen, font):
        if self.disabled:
            color = config.COLOR_FAINT
        elif self.active:
            color = config.COLOR_BRIGHT
        elif self.editing:
            color = config.COLOR_HIGHLIGHT
        elif self.selected:
            color = config.COLOR_TEXT
        else:
            color = config.COLOR_DIM
        
        rect = self.rect
        pygame.draw.rect(screen, color, rect, 2 if self.selected else 1)
        text_surf = font.render(self.text, True, color)
        text_rect = text_surf.get_rect(center=(self.x, self.y))
        screen.blit(text_surf, text_rect)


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
