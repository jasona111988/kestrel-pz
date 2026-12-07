"""
Keyboard Entry - message composition with a physical (USB) keyboard.

Drop-in replacement for the T9 ring keyboard. Any text-entry screen used by
the LoRa terminal provides the same small interface:

    enter()              called when the KEY button opens it
    draw()               draws the overlay on top of the main screen
    handle_key(event)    KEYDOWN events while it is open
    handle_keyup(event)  KEYUP events while it is open

Which screen is used is chosen by TEXT_ENTRY in comm_terminal/config.py
('keyboard' or 't9'). A capacitive touch keyboard can be added later as a
third option with the same interface.

Keys:
    letters / numbers / symbols  type
    BACKSPACE                    delete last character
    ENTER                        send
    ESC                          cancel (discard the draft)

TALK with a keyboard connected (speech-to-text, Jase 2026-12-07): the box
opens listening; ENTER stops, ESC cancels the recording, the words are
added to the text (common/speech.py).
"""
import math

import pygame

try:
    from ... import config
except ImportError:
    import config

from ..constants import MODE_MAIN

# Meshtastic text payloads are limited to roughly 200 bytes
MAX_MESSAGE_BYTES = 200

PANEL_W = 360
PANEL_H = 210
LINE_HEIGHT = 22
TEXT_PAD_X = 12


class KeyboardEntry:
    """Overlay for typing a message on a physical keyboard."""

    def __init__(self, terminal):
        self.t = terminal
        self.width = config.SCREEN_WIDTH
        self.height = config.SCREEN_HEIGHT
        self.cx = self.width // 2
        self.cy = self.height // 2

        self.font_title = pygame.font.Font(None, 18)
        self.font_text = pygame.font.Font(None, 22)
        self.font_hint = pygame.font.Font(None, 15)

        self.composed_text = ""
        self.pulse_time = 0.0
        self.dictation = None         # speech-to-text while TALK is used

        self._overlay = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        self._overlay.fill((0, 0, 0, 160))

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def enter(self):
        self.cancel_speech()
        self.composed_text = ""
        self.pulse_time = 0.0

    # ------------------------------------------------------------------
    # Speech-to-text (TALK)
    # ------------------------------------------------------------------
    def start_listening(self):
        try:
            if self.dictation is None:
                from atlas_mini.common.speech import Dictation
                self.dictation = Dictation()
            self.dictation.start()
        except Exception as e:
            print(f"[KEYBOARD] speech unavailable: {e}")

    def cancel_speech(self):
        if self.dictation is not None:
            self.dictation.cancel()

    def _poll_speech(self):
        d = self.dictation
        if d is None:
            return
        text = d.poll()
        if text:
            if self.composed_text and not self.composed_text.endswith(' '):
                text = ' ' + text
            candidate = self.composed_text + text + ' '
            while len(candidate.encode('utf-8')) > MAX_MESSAGE_BYTES:
                candidate = candidate[:-1]
            self.composed_text = candidate

    def _send(self):
        text = self.composed_text.strip()
        if text:
            self.t._send_message(text)
        self.composed_text = ""
        self.t.screen_mode = MODE_MAIN

    def _cancel(self):
        self.composed_text = ""
        self.t.screen_mode = MODE_MAIN

    # ------------------------------------------------------------------
    # Input
    # ------------------------------------------------------------------
    def handle_key(self, event):
        if event.type != pygame.KEYDOWN:
            return None
        key = event.key
        d = self.dictation
        if d is not None and d.busy():      # listening / decoding
            if key == pygame.K_ESCAPE:
                d.cancel()
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER) and d.state == 'listening':
                d.stop()
            return None
        if key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._send()
        elif key == pygame.K_ESCAPE:
            self._cancel()
        elif key == pygame.K_BACKSPACE:
            self.composed_text = self.composed_text[:-1]
        else:
            ch = getattr(event, 'unicode', '') or ''
            if key == pygame.K_TAB:
                ch = ' '
            if len(ch) == 1 and ch.isprintable():
                candidate = self.composed_text + ch
                if len(candidate.encode('utf-8')) <= MAX_MESSAGE_BYTES:
                    self.composed_text = candidate
        return None

    def handle_keyup(self, event):
        return None

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------
    def _wrap(self, text, max_w):
        lines, line = [], ""
        for word in text.split(" "):
            trial = word if not line else line + " " + word
            if self.font_text.size(trial)[0] <= max_w:
                line = trial
                continue
            if line:
                lines.append(line)
            # Hard-break words longer than a line
            while self.font_text.size(word)[0] > max_w:
                cut = len(word)
                while cut > 1 and self.font_text.size(word[:cut])[0] > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
        if text.endswith(" ") and lines:
            lines[-1] += " "
        return lines

    def draw(self):
        screen = self.t.screen
        self.pulse_time += 0.033
        self._poll_speech()

        screen.blit(self._overlay, (0, 0))

        x0 = self.cx - PANEL_W // 2
        y0 = self.cy - PANEL_H // 2 - 20
        panel = pygame.Rect(x0, y0, PANEL_W, PANEL_H)
        pygame.draw.rect(screen, (0, 0, 0), panel)
        pygame.draw.rect(screen, config.COLOR_DIM, panel, 1)

        # Title: destination
        try:
            dest = self.t.get_active_chat_label() or "BROADCAST"
        except Exception:
            dest = "BROADCAST"
        title = self.font_title.render(f"TO: {dest}", True, config.COLOR_BRIGHT)
        screen.blit(title, (x0 + TEXT_PAD_X, y0 + 8))
        pygame.draw.line(screen, config.COLOR_FAINT,
                         (x0 + 6, y0 + 28), (x0 + PANEL_W - 6, y0 + 28), 1)

        # Notebook lines
        text_top = y0 + 34
        num_lines = (PANEL_H - 34 - 26) // LINE_HEIGHT
        pulse = 0.7 + 0.3 * math.sin(self.pulse_time * 1.2)
        line_color = tuple(int(c * 0.35 * pulse) for c in config.COLOR_FAINT)
        for i in range(num_lines):
            ly = text_top + (i + 1) * LINE_HEIGHT
            pygame.draw.line(screen, line_color,
                             (x0 + 8, ly), (x0 + PANEL_W - 8, ly), 1)

        # Text (scrolls to keep the end visible)
        max_w = PANEL_W - TEXT_PAD_X * 2 - 6
        wrapped = self._wrap(self.composed_text, max_w) if self.composed_text else [""]
        visible = wrapped[-num_lines:]
        for i, text_line in enumerate(visible):
            if text_line:
                surf = self.font_text.render(text_line, True, config.COLOR_TEXT)
                screen.blit(surf, (x0 + TEXT_PAD_X, text_top + i * LINE_HEIGHT + 4))

        # Blinking cursor after the last character
        if int(self.pulse_time * 2.5) % 2 == 0:
            li = len(visible) - 1
            cx = x0 + TEXT_PAD_X + self.font_text.size(visible[-1])[0] + 1
            cy = text_top + li * LINE_HEIGHT + 4
            pygame.draw.line(screen, config.COLOR_BRIGHT, (cx, cy), (cx, cy + 15), 2)

        # Footer: byte count and key hints
        used = len(self.composed_text.encode('utf-8'))
        count_color = config.COLOR_ALERT if used >= MAX_MESSAGE_BYTES else config.COLOR_FAINT
        count = self.font_hint.render(f"{used}/{MAX_MESSAGE_BYTES}", True, count_color)
        screen.blit(count, (x0 + PANEL_W - TEXT_PAD_X - count.get_width(), y0 + PANEL_H - 18))

        # Speech-to-text status (TALK): LISTENING / DECODING / NO SPEECH
        lab = self.dictation.label() if self.dictation is not None else None
        if lab:
            text = lab[0] + (("  " + lab[1]) if lab[1] else "")
            blink = int(self.pulse_time * 4) % 2 == 0
            col = config.COLOR_HIGHLIGHT if (blink or self.dictation.state != 'listening') else config.COLOR_DIM
            st = self.font_hint.render(text, True, col)
            screen.blit(st, (x0 + TEXT_PAD_X, y0 + PANEL_H - 18))
