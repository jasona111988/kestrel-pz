"""
Device Configuration Screen (merged identity + radio config)
Long name, short name, region, channel mode, relay hops, TX power,
modem preset, device role, T9 speed, delete all chats, reboot,
disconnect on exit.
Includes character-entry sub-screen for name editing.

v4: Merged identity.py into cfg.py. Single screen for all device settings.
v5: Added REGION (mandatory for TX) and REBOOT DEVICE.
    Fixed name editor rendering (color assignment bug).
    CFG_NUM_ITEMS = 12.
v6: Added T9_SPEED configurable commit timeout.
    CFG_NUM_ITEMS = 13. Row height 20px.
"""

import math
import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
from ..constants import (
    MODE_MAIN, MODE_CFG, MODE_CFG_EDIT, MODE_PSK, MODE_ROOMS,
    CFG_ITEM_LONG_NAME, CFG_ITEM_SHORT_NAME, CFG_ITEM_REGION,
    CFG_ITEM_CHANNEL, CFG_ITEM_ROOMS, CFG_ITEM_RELAY, CFG_ITEM_POWER,
    CFG_ITEM_PRESET, CFG_ITEM_ROLE, CFG_ITEM_T9_SPEED,
    CFG_ITEM_DEL_CHATS, CFG_ITEM_REBOOT,
    CFG_ITEM_BACKGROUND, CFG_ITEM_BACK,
    CFG_NUM_ITEMS,
    T9_SPEED_OPTIONS, T9_SPEED_DEFAULT,
)
from .. import (
    MODEM_PRESETS, DEVICE_ROLES, LORA_REGIONS,
    CHANNEL_PUBLIC, CHANNEL_PRIVATE,
)

# Confirmation states for destructive actions
CONFIRM_NONE = 0
CONFIRM_PENDING = 1
CONFIRM_DONE = 2

# Which confirm target is active
CONFIRM_TARGET_NONE = 0
CONFIRM_TARGET_DELETE = 1
CONFIRM_TARGET_REBOOT = 2

# Name entry alphabet (space first so blank = index 0)
NAME_CHARS = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_'


from .slot_typing import type_into  # keyboard typing into slots

class ConfigScreen:
    """Device configuration: identity, region, radio, channel, T9, utilities"""

    def __init__(self, terminal):
        self.t = terminal
        self.cursor = 0
        self.editing = False
        self.confirm_state = CONFIRM_NONE
        self.confirm_target = CONFIRM_TARGET_NONE
        self.confirm_timer = 0
        if not hasattr(self.t, 'run_in_background'):
            self.t.run_in_background = True

        # Identity fields (loaded on enter)
        self.long_name = ""
        self.short_name = ""

        # Name edit sub-screen state
        self.edit_field = ""
        self.edit_chars = []
        self.edit_max = 12
        self.edit_cursor = 0
        self.edit_editing = False
        self.edit_char_index = 0

    def enter(self):
        self.cursor = 0
        self.editing = False
        self.confirm_state = CONFIRM_NONE
        self.confirm_target = CONFIRM_TARGET_NONE
        self.long_name = self.t.mesh.device_long_name
        self.short_name = self.t.mesh.device_short_name

    # =========================================================================
    # MAIN CONFIG VIEW
    # =========================================================================
    def draw(self):
        if self.t.screen_mode == MODE_CFG_EDIT:
            self._draw_name_edit()
        else:
            self._draw_config()

    def _draw_config(self):
        t = self.t
        draw_text_centered(t.screen, "DEVICE CONFIG", 78,
                           t.font_large, config.COLOR_BRIGHT)

        # Read-only info line
        node_id = t.mesh.my_node_id or "----"
        port = t.mesh.port or "----"
        info_text = f"NODE: {node_id}   PORT: {port}"
        info_surf = t.font_small.render(info_text, True, config.COLOR_FAINT)
        info_rect = info_surf.get_rect(center=(config.SCREEN_CENTER_X, 100))
        t.screen.blit(info_surf, info_rect)

        y_start = 114
        row_height = 20
        label_x = 65
        value_x = 200

        # Channel mode display
        if t.mesh.channel_mode == CHANNEL_PRIVATE:
            chan_display = "PRIVATE"
            if t.mesh.channel_name:
                chan_display += f" ({t.mesh.channel_name})"
        else:
            chan_display = "PUBLIC"

        # Region display
        region = getattr(t.mesh, 'region', 'UNSET')
        if region == 'UNSET':
            region_display = "UNSET (!)"
        else:
            region_display = region

        # T9 speed display
        t9_speed = getattr(t, 't9_commit_speed', T9_SPEED_DEFAULT)
        t9_display = f"{t9_speed:.1f}s"

        # Disconnect on exit display
        disc_display = "OFF" if t.run_in_background else "ON"

        items = [
            ("LONG NAME",  self.long_name or "(none)"),
            ("SHORT NAME", self.short_name or "(none)"),
            ("REGION",     region_display),
            ("CHANNEL",    chan_display),
            ("ROOMS",      self._rooms_display()),
            ("RELAY",      f"{t.mesh.hop_limit} HOPS"),
            ("POWER",      f"{t.mesh.tx_power} dBm" if t.mesh.tx_power else "DEFAULT (MAX)"),
            ("PRESET",     t.mesh.modem_preset.replace('_', ' ')),
            ("ROLE",       t.mesh.device_role.replace('_', ' ')),
            ("T9 SPEED",   t9_display),
        ]

        # Draw config items (name + radio + T9)
        for i, (label, value) in enumerate(items):
            y = y_start + i * row_height
            is_selected = (self.cursor == i)

            # Items with inline editing: region through role + T9 speed
            is_inline = (CFG_ITEM_REGION <= i <= CFG_ITEM_T9_SPEED
                         and i != CFG_ITEM_ROOMS)
            is_editing_this = is_selected and self.editing and is_inline

            if is_editing_this:
                pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 4)
                label_color = config.COLOR_BRIGHT
                val_color = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
            elif is_selected:
                pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 2.5)
                label_color = tuple(int(c * pulse) for c in config.COLOR_BRIGHT)
                val_color = config.COLOR_HIGHLIGHT
                ind = t.font_label.render(">", True, label_color)
                t.screen.blit(ind, (label_x - 15, y))
            else:
                label_color = config.COLOR_DIM
                val_color = config.COLOR_TEXT

            # Highlight UNSET region in alert color
            if i == CFG_ITEM_REGION and region == 'UNSET' and not is_selected:
                val_color = config.COLOR_ALERT

            label_surf = t.font_label.render(f"{label}:", True, label_color)
            t.screen.blit(label_surf, (label_x, y))

            val_surf = t.font_label.render(str(value), True, val_color)
            t.screen.blit(val_surf, (value_x, y))

        # Utility items below config items
        util_y = y_start + len(items) * row_height + 4

        # DELETE ALL CHATS
        self._draw_confirm_item(
            t, "DELETE ALL CHATS", "CONFIRM DELETE?", "CHATS DELETED",
            CFG_ITEM_DEL_CHATS, CONFIRM_TARGET_DELETE,
            label_x, util_y
        )

        # REBOOT DEVICE
        reboot_y = util_y + row_height
        self._draw_confirm_item(
            t, "REBOOT DEVICE", "CONFIRM REBOOT?", "REBOOTING...",
            CFG_ITEM_REBOOT, CONFIRM_TARGET_REBOOT,
            label_x, reboot_y
        )

        # DISCONNECT ON EXIT
        disc_y = util_y + row_height * 2
        is_disc_sel = (self.cursor == CFG_ITEM_BACKGROUND)
        if is_disc_sel:
            pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 2.5)
            disc_color = tuple(int(c * pulse) for c in config.COLOR_BRIGHT)
            disc_val_color = config.COLOR_HIGHLIGHT
            ind = t.font_label.render(">", True, disc_color)
            t.screen.blit(ind, (label_x - 15, disc_y))
        else:
            disc_color = config.COLOR_DIM
            disc_val_color = config.COLOR_TEXT

        disc_label_surf = t.font_label.render("DISCONNECT ON EXIT:", True, disc_color)
        t.screen.blit(disc_label_surf, (label_x, disc_y))
        disc_val_surf = t.font_label.render(disc_display, True, disc_val_color)
        t.screen.blit(disc_val_surf, (value_x + 90, disc_y))

        # BACK button: removed (Jase, 2026-12-02), hold = back
        return
        back_y = util_y + row_height * 3 + 4
        is_back_sel = (self.cursor == CFG_ITEM_BACK)
        if is_back_sel:
            pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 2.5)
            back_color = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
        else:
            back_color = config.COLOR_DIM

        btn_w = 80
        btn_x = config.SCREEN_CENTER_X - btn_w // 2
        pygame.draw.rect(t.screen, back_color,
                         (btn_x, back_y, btn_w, 24),
                         2 if is_back_sel else 1)
        back_surf = t.font_label.render("BACK", True, back_color)
        back_rect = back_surf.get_rect(center=(btn_x + btn_w // 2, back_y + 12))
        t.screen.blit(back_surf, back_rect)

    def _rooms_display(self):
        codes = self.t.mesh.room_codes()
        if not codes:
            return "NONE  (JOIN >)"
        text = " ".join(codes)
        return text if len(text) <= 19 else f"{len(codes)} ROOMS"

    def _draw_confirm_item(self, t, normal_label, pending_label, done_label,
                           item_idx, target_id, label_x, y):
        """Draw a two-press confirmation item (DELETE, REBOOT)."""
        is_sel = (self.cursor == item_idx)
        is_this_target = (self.confirm_target == target_id)

        if self.confirm_state == CONFIRM_PENDING and is_sel and is_this_target:
            pulse = 0.7 + 0.3 * math.sin(t.pulse_time * 6)
            color = tuple(int(c * pulse) for c in config.COLOR_ALERT)
            label = pending_label
        elif self.confirm_state == CONFIRM_DONE and is_sel and is_this_target:
            color = config.COLOR_DIM
            label = done_label
        else:
            if is_sel:
                pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 2.5)
                color = tuple(int(c * pulse) for c in config.COLOR_BRIGHT)
                ind = t.font_label.render(">", True, color)
                t.screen.blit(ind, (label_x - 15, y))
            else:
                color = config.COLOR_DIM
            label = normal_label

        surf = t.font_label.render(label, True, color)
        t.screen.blit(surf, (label_x, y))

    # =========================================================================
    # INPUT — MAIN CONFIG
    # =========================================================================
    def handle_key(self, event):
        if self.t.screen_mode == MODE_CFG_EDIT:
            return self._handle_key_name_edit(event)
        return self._handle_key_config(event)

    def _handle_key_config(self, event):
        if self.editing:
            return self._handle_editing(event)

        if event.key == pygame.K_UP:
            self.cursor = (self.cursor - 1) % CFG_ITEM_BACK  # no BACK: holding the knob goes back (Jase, 2026-12-02)
            self.confirm_state = CONFIRM_NONE
            self.confirm_target = CONFIRM_TARGET_NONE
        elif event.key == pygame.K_DOWN:
            self.cursor = (self.cursor + 1) % CFG_ITEM_BACK
            self.confirm_state = CONFIRM_NONE
            self.confirm_target = CONFIRM_TARGET_NONE
        elif event.key == pygame.K_RETURN:
            self._select_item()
        elif event.key == pygame.K_ESCAPE:
            self._save_identity()
            self.t.return_to_main()
        return None

    def _select_item(self):
        if self.cursor == CFG_ITEM_LONG_NAME:
            self._start_name_edit('long', self.long_name, 12)
        elif self.cursor == CFG_ITEM_SHORT_NAME:
            self._start_name_edit('short', self.short_name, 4)
        elif self.cursor == CFG_ITEM_ROOMS:
            self.t.rooms_screen.enter()
            self.t.screen_mode = MODE_ROOMS
        elif self.cursor in (CFG_ITEM_REGION, CFG_ITEM_CHANNEL, CFG_ITEM_RELAY,
                             CFG_ITEM_POWER, CFG_ITEM_PRESET, CFG_ITEM_ROLE,
                             CFG_ITEM_T9_SPEED):
            self.editing = True
        elif self.cursor == CFG_ITEM_DEL_CHATS:
            self._handle_confirm_action(CONFIRM_TARGET_DELETE)
        elif self.cursor == CFG_ITEM_REBOOT:
            self._handle_confirm_action(CONFIRM_TARGET_REBOOT)
        elif self.cursor == CFG_ITEM_BACKGROUND:
            self.t.run_in_background = not self.t.run_in_background
        elif self.cursor == CFG_ITEM_BACK:
            self._save_identity()
            self.t.return_to_main()

    def _handle_editing(self, event):
        if event.key in (pygame.K_LEFT, pygame.K_UP):
            self._adjust(-1)
        elif event.key in (pygame.K_RIGHT, pygame.K_DOWN):
            self._adjust(1)
        elif event.key == pygame.K_RETURN:
            self._commit()
            self.editing = False
        elif event.key == pygame.K_ESCAPE:
            self.editing = False
        return None

    def _adjust(self, direction):
        mesh = self.t.mesh
        if self.cursor == CFG_ITEM_REGION:
            current = getattr(mesh, 'region', 'UNSET')
            idx = LORA_REGIONS.index(current) if current in LORA_REGIONS else 0
            idx = (idx + direction) % len(LORA_REGIONS)
            mesh.region = LORA_REGIONS[idx]
        elif self.cursor == CFG_ITEM_CHANNEL:
            if mesh.channel_mode == CHANNEL_PUBLIC:
                mesh.channel_mode = CHANNEL_PRIVATE
            else:
                mesh.channel_mode = CHANNEL_PUBLIC
        elif self.cursor == CFG_ITEM_RELAY:
            mesh.hop_limit = max(1, min(7, mesh.hop_limit + direction))
        elif self.cursor == CFG_ITEM_POWER:
            mesh.tx_power = max(0, min(30, mesh.tx_power + direction))  # 0 = DEFAULT
        elif self.cursor == CFG_ITEM_PRESET:
            idx = MODEM_PRESETS.index(mesh.modem_preset) if mesh.modem_preset in MODEM_PRESETS else 0
            idx = (idx + direction) % len(MODEM_PRESETS)
            mesh.modem_preset = MODEM_PRESETS[idx]
        elif self.cursor == CFG_ITEM_ROLE:
            idx = DEVICE_ROLES.index(mesh.device_role) if mesh.device_role in DEVICE_ROLES else 0
            idx = (idx + direction) % len(DEVICE_ROLES)
            mesh.device_role = DEVICE_ROLES[idx]
        elif self.cursor == CFG_ITEM_T9_SPEED:
            current = getattr(self.t, 't9_commit_speed', T9_SPEED_DEFAULT)
            # Find closest option
            idx = 0
            min_diff = abs(T9_SPEED_OPTIONS[0] - current)
            for i, opt in enumerate(T9_SPEED_OPTIONS):
                d = abs(opt - current)
                if d < min_diff:
                    min_diff = d
                    idx = i
            idx = (idx + direction) % len(T9_SPEED_OPTIONS)
            self.t.t9_commit_speed = T9_SPEED_OPTIONS[idx]

    def _commit(self):
        mesh = self.t.mesh
        if self.cursor == CFG_ITEM_REGION:
            mesh.set_region(mesh.region)
        elif self.cursor == CFG_ITEM_CHANNEL:
            if mesh.channel_mode == CHANNEL_PRIVATE:
                self.t.psk_screen.enter()
                self.t.screen_mode = MODE_PSK
            else:
                mesh.set_channel_public()
        elif self.cursor == CFG_ITEM_RELAY:
            mesh.set_hop_limit(mesh.hop_limit)
        elif self.cursor == CFG_ITEM_POWER:
            mesh.set_tx_power(mesh.tx_power)
        elif self.cursor == CFG_ITEM_PRESET:
            mesh.set_modem_preset(mesh.modem_preset)
        elif self.cursor == CFG_ITEM_ROLE:
            mesh.set_device_role(mesh.device_role)
        elif self.cursor == CFG_ITEM_T9_SPEED:
            pass  # Already applied in _adjust(), persisted on save

    def _handle_confirm_action(self, target):
        """Two-press confirmation for destructive actions."""
        if self.confirm_state == CONFIRM_NONE or self.confirm_target != target:
            self.confirm_state = CONFIRM_PENDING
            self.confirm_target = target
        elif self.confirm_state == CONFIRM_PENDING and self.confirm_target == target:
            # Execute the action
            if target == CONFIRM_TARGET_DELETE:
                self.t.delete_all_chats()
            elif target == CONFIRM_TARGET_REBOOT:
                self._reboot_device()
            self.confirm_state = CONFIRM_DONE
            self.confirm_timer = self.t.pulse_time

    def _reboot_device(self):
        """Send reboot command to Meshtastic device."""
        mesh = self.t.mesh
        if mesh.stub_mode or not mesh.interface:
            return
        try:
            node = mesh.interface.getNode('^local')
            node.reboot(10)  # Reboot after 10 seconds
        except Exception:
            pass

    def _save_identity(self):
        """Apply name changes to device if modified"""
        mesh = self.t.mesh
        if self.long_name and self.long_name != mesh.device_long_name:
            mesh.set_long_name(self.long_name)
        if self.short_name and self.short_name != mesh.device_short_name:
            mesh.set_short_name(self.short_name)

    # =========================================================================
    # NAME EDIT SUB-SCREEN
    # =========================================================================
    def _start_name_edit(self, field, current_value, max_chars):
        """Enter name character editing sub-screen"""
        self.edit_field = field
        self.edit_max = max_chars
        self.edit_chars = [''] * max_chars
        for i, c in enumerate(current_value[:max_chars]):
            self.edit_chars[i] = c.upper()
        self.edit_cursor = 0
        self.edit_editing = False
        self.edit_char_index = 1  # Start at 'A'
        self.t.screen_mode = MODE_CFG_EDIT

    def _draw_name_edit(self):
        t = self.t
        field_label = "LONG NAME" if self.edit_field == 'long' else "SHORT NAME"
        draw_text_centered(t.screen, f"EDIT {field_label}", 80,
                           t.font_large, config.COLOR_BRIGHT)

        max_chars = self.edit_max
        slot_width = 32 if max_chars > 6 else 38
        slot_gap = 3
        total_width = max_chars * slot_width + (max_chars - 1) * slot_gap
        start_x = (config.SCREEN_WIDTH - total_width) // 2
        y = 120

        for i in range(max_chars):
            x = start_x + i * (slot_width + slot_gap)

            is_selected = (self.edit_cursor == i)
            is_editing = is_selected and self.edit_editing

            # Determine color for this slot
            if is_editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT,
                                 (x, y, slot_width, 45))
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                char_val = self.edit_chars[i] if i < len(self.edit_chars) else ''
                color = config.COLOR_DIM if not char_val or char_val == ' ' else config.COLOR_TEXT

            # Draw slot border
            pygame.draw.rect(t.screen, color, (x, y, slot_width, 45), 2)

            # Determine character to display
            if is_editing:
                char = NAME_CHARS[self.edit_char_index]
                if char == ' ':
                    char = '_'
            else:
                char_val = self.edit_chars[i] if i < len(self.edit_chars) else ''
                char = char_val if char_val and char_val != ' ' else '_'

            # Draw character
            font = t.font_hex if max_chars <= 6 else t.font_label
            char_surf = font.render(char, True, color)
            char_rect = char_surf.get_rect(center=(x + slot_width // 2, y + 22))
            t.screen.blit(char_surf, char_rect)

        # Preview
        preview = ''.join(c for c in self.edit_chars if c and c != ' ').strip()
        if not preview:
            preview = "(empty)"
        draw_text_centered(t.screen, preview, 185,
                           t.font_medium, config.COLOR_TEXT)

        # Bottom buttons: DONE / CLEAR / BACK
        menu_y = 215
        menu_items = ['DONE', 'CLEAR']  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        btn_base = max_chars  # DONE index
        menu_width = 70
        menu_spacing = 15
        total_menu_width = len(menu_items) * menu_width + (len(menu_items) - 1) * menu_spacing
        menu_start_x = (config.SCREEN_WIDTH - total_menu_width) // 2

        for i, item in enumerate(menu_items):
            menu_idx = btn_base + i
            x = menu_start_x + i * (menu_width + menu_spacing)

            is_selected = (self.edit_cursor == menu_idx)
            color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_DIM

            pygame.draw.rect(t.screen, color,
                             (x, menu_y, menu_width, 26),
                             2 if is_selected else 1)

            label_surf = t.font_label.render(item, True, color)
            label_rect = label_surf.get_rect(center=(x + menu_width // 2, menu_y + 13))
            t.screen.blit(label_surf, label_rect)

    def _handle_key_name_edit(self, event):
        # keyboard typing goes straight into the slot (Jase, 2026-12-05)
        _c = type_into(event, NAME_CHARS, self.edit_chars, self.edit_cursor)
        if _c is not None:
            self.edit_cursor, self.edit_editing = _c, False
            return None
        max_chars = self.edit_max
        total_items = max_chars + 2  # chars + DONE + CLEAR

        if self.edit_editing:
            if event.key == pygame.K_UP:
                self.edit_char_index = (self.edit_char_index - 1) % len(NAME_CHARS)
            elif event.key == pygame.K_DOWN:
                self.edit_char_index = (self.edit_char_index + 1) % len(NAME_CHARS)
            elif event.key == pygame.K_RETURN:
                char = NAME_CHARS[self.edit_char_index]
                self.edit_chars[self.edit_cursor] = char if char != ' ' else ''
                self.edit_editing = False
                # Auto-advance to next slot
                if self.edit_cursor < max_chars - 1:
                    self.edit_cursor += 1
            elif event.key == pygame.K_ESCAPE:
                self.edit_editing = False
        else:
            if event.key == pygame.K_UP:
                self.edit_cursor = (self.edit_cursor - 1) % total_items
            elif event.key == pygame.K_DOWN:
                self.edit_cursor = (self.edit_cursor + 1) % total_items
            elif event.key == pygame.K_RETURN:
                if self.edit_cursor < max_chars:
                    # Enter edit mode on this slot
                    self.edit_editing = True
                    current = self.edit_chars[self.edit_cursor]
                    if current and current in NAME_CHARS:
                        self.edit_char_index = NAME_CHARS.index(current)
                    else:
                        self.edit_char_index = 1  # 'A'
                elif self.edit_cursor == max_chars:
                    # DONE — save to working copy and return to config view
                    name = ''.join(c for c in self.edit_chars if c).strip()
                    if self.edit_field == 'long':
                        self.long_name = name
                    else:
                        self.short_name = name[:4]
                    self.t.screen_mode = MODE_CFG
                elif self.edit_cursor == max_chars + 1:
                    # CLEAR
                    self.edit_chars = [''] * max_chars
                elif self.edit_cursor == max_chars + 2:
                    # BACK — discard and return to config view
                    self.t.screen_mode = MODE_CFG
            elif event.key == pygame.K_ESCAPE:
                self.t.screen_mode = MODE_CFG
        return None
