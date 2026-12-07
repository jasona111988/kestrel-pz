"""
Contact Panel — Centered fullscreen contact directory ("ACTIVE MESH NODES")

Features:
  - Full-width columns: pin, name, short name (ID), last heard, SNR
  - Base menu below list: SEARCH / ADD ID / ACTIVE / BACK
  - ACTIVE cycles time filter: 5m/15m/30m/1hr/2hr/4hr/8hr/12hr/24hr/ALL
  - Cursor starts on SEARCH, scrolling past BACK enters node list
  - Search uses PSK-style character slot entry with live filtering
  - MANUAL ADD enters hex node ID
  - Action submenu on contact: CHAT / PIN (UNPIN) / CANCEL
  - No help text

v3: Renamed to "ACTIVE MESH NODES", shifted down 30px, removed BATT column,
    bigger font for node names (font_node/20pt), bigger HEARD/SNR (font_label/16pt).
v4: Added short name (ID) column between NAME and HEARD.
"""

import math
import time
import pygame

try:
    from ... import config
except ImportError:
    import config

from ...ui.components import draw_text_centered
try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

from ..constants import (
    MODE_MAIN, MODE_MESH, MODE_MESH_ACTION, MODE_MESH_SEARCH,
    MODE_MESH_ADD_ID,
    MESH_ACT_CHAT, MESH_ACT_PIN, MESH_ACT_CANCEL,
    MESH_MENU_SEARCH, MESH_MENU_MANUAL, MESH_MENU_ACTIVE, MESH_MENU_BACK,
    MESH_MENU_COUNT,
    CONV_BROADCAST, SEARCH_CHARS, SEARCH_MAX_CHARS,
)

# Layout (reads updated config values)
Y_START = config.MESH_DIR_Y_START
LINE_H = config.MESH_DIR_LINE_H
MAX_VIS = config.MESH_DIR_VISIBLE
COL_NAME = config.MESH_DIR_COL_NAME
COL_SHORT = config.MESH_DIR_COL_SHORT
COL_HEARD = config.MESH_DIR_COL_HEARD
COL_SNR = config.MESH_DIR_COL_SNR
COL_DIST = getattr(config, 'MESH_DIR_COL_DIST', 310)
_MY_POS_TTL = 5.0     # re-read our own position (radio GPS / nav HOME) this often

# Search popup geometry
SP_X = config.SEARCH_POPUP_X
SP_Y = config.SEARCH_POPUP_Y
SP_W = config.SEARCH_POPUP_W
SP_H = config.SEARCH_POPUP_H

HEX_CHARS = '0123456789ABCDEF'


from .slot_typing import type_into  # keyboard typing into slots

class ContactPanel:
    """Centered fullscreen contact directory with base menu and active filter"""

    def __init__(self, terminal):
        self.t = terminal

        # Cursor: 0..MENU_COUNT-1 = base menu, MENU_COUNT+ = node list
        self.cursor = 0
        self.scroll_offset = 0
        self._nodes = []

        # Active time filter
        self.active_filter_index = config.MESH_ACTIVE_FILTER_DEFAULT

        # Search filter
        self.search_filter = ""
        self.search_active = False

        # PSK-style search slot entry
        self.search_chars = [''] * SEARCH_MAX_CHARS
        self.search_cursor = 0
        self.search_editing = False
        self.search_char_index = 1

        # Manual hex ID entry
        self.hex_chars = [''] * 8
        self.hex_cursor = 0
        self.hex_editing = False
        self.hex_char_index = 0

        # Action submenu
        self.action_cursor = 0

    def enter(self):
        self.cursor = MESH_MENU_SEARCH
        self.scroll_offset = 0
        self.action_cursor = 0
        self.search_active = False
        self.search_filter = ""
        self._rebuild_nodes()

    def _get_active_filter(self):
        """Get current filter (seconds or None for ALL)"""
        opts = config.MESH_ACTIVE_FILTER_OPTIONS
        if self.active_filter_index < len(opts):
            return opts[self.active_filter_index]
        return (None, "ALL")

    def _get_active_filter_label(self):
        return self._get_active_filter()[1]

    def _get_active_filter_seconds(self):
        return self._get_active_filter()[0]

    def get_filtered_node_count(self):
        """Return count of nodes passing the active filter (for N:XX display)"""
        filter_sec = self._get_active_filter_seconds()
        if filter_sec is None:
            with self.t.mesh._lock:
                return len(self.t.mesh.nodes)
        now_ts = time.time()
        count = 0
        with self.t.mesh._lock:
            for node in self.t.mesh.nodes.values():
                age = (now_ts - node.last_heard.timestamp())
                if age <= filter_sec:
                    count += 1
        return count

    def _rebuild_nodes(self):
        """Build node list: apply active filter, then pinned first, then regular, filtered if search active"""
        t = self.t
        filter_sec = self._get_active_filter_seconds()
        now_ts = time.time()

        all_nodes = t.mesh.get_node_list()

        # Apply active time filter
        if filter_sec is not None:
            all_nodes = [n for n in all_nodes
                         if (now_ts - n.last_heard.timestamp()) <= filter_sec]

        pinned = []
        for pin_id in t.pinned_users:
            for node in all_nodes:
                if node.node_id == pin_id:
                    pinned.append({'type': 'pinned', 'node': node, 'id': pin_id})
                    break
            else:
                # Pinned node might be outside time filter — still show if known
                with t.mesh._lock:
                    node = t.mesh.nodes.get(pin_id)
                if node:
                    pinned.append({'type': 'pinned', 'node': node, 'id': pin_id})
                else:
                    pinned.append({'type': 'pinned', 'node': None, 'id': pin_id})

        regular = []
        pinned_ids = set(t.pinned_users)
        for node in all_nodes:
            if node.node_id not in pinned_ids:
                regular.append({'type': 'user', 'node': node, 'id': node.node_id})

        # Apply search filter
        if self.search_active and self.search_filter:
            filt = self.search_filter.upper()

            def matches(item):
                node = item.get('node')
                if not node:
                    return item['id'].upper().startswith(filt)
                return (filt in node.long_name.upper() or
                        filt in node.short_name.upper())

            matched_p = [i for i in pinned if matches(i)]
            unmatched_p = [i for i in pinned if not matches(i)]
            matched_r = [i for i in regular if matches(i)]
            unmatched_r = [i for i in regular if not matches(i)]
            self._nodes = matched_p + matched_r + unmatched_p + unmatched_r
        else:
            self._nodes = pinned + regular

    def _node_count(self):
        return len(self._nodes)

    def _total_items(self):
        return MESH_MENU_COUNT + self._node_count()

    def _is_on_menu(self):
        return self.cursor < MESH_MENU_COUNT

    def _node_index(self):
        return self.cursor - MESH_MENU_COUNT

    # =========================================================================
    # DRAWING
    # =========================================================================
    def draw(self):
        t = self.t

        if t.screen_mode == MODE_MESH_SEARCH:
            self._draw_list(dimmed=True)
            self._draw_search_popup()
            return

        if t.screen_mode == MODE_MESH_ADD_ID:
            self._draw_hex_entry()
            return

        self._draw_list(dimmed=False)

        if t.screen_mode == MODE_MESH_ACTION:
            self._draw_action_menu()

    def _draw_list(self, dimmed=False):
        t = self.t
        self._rebuild_nodes()

        # Title
        title_color = config.COLOR_DIM if dimmed else config.COLOR_BRIGHT
        draw_text_centered(t.screen, "ACTIVE MESH NODES", 85, t.font_large, title_color)

        # Node count — above NAME column, left-aligned, with filter label
        node_count = self._node_count()
        count_color = config.COLOR_FAINT if dimmed else config.COLOR_TEXT
        filter_label = self._get_active_filter_label()
        if filter_label == "ALL":
            count_text = f"NODES: {node_count}"
        else:
            count_text = f"NODES: {node_count}  ({filter_label})"
        count_surf = t.font_label.render(count_text, True, count_color)
        t.screen.blit(count_surf, (COL_NAME, Y_START - 28))

        # Filter indicator
        if self.search_active:
            filt_surf = t.font_small.render(
                f"FILTER: {self.search_filter}", True,
                config.COLOR_FAINT if dimmed else config.COLOR_ALERT)
            t.screen.blit(filt_surf, (COL_NAME, Y_START - 14))

        # Column headers — use font_label (16pt) for bigger headers
        if node_count > 0:
            hdr_y = Y_START - 14 if not self.search_active else Y_START
            hdr_color = config.COLOR_FAINT if dimmed else config.COLOR_TIMESTAMP
            t.screen.blit(t.font_label.render("NAME", True, hdr_color), (COL_NAME, hdr_y))
            t.screen.blit(t.font_label.render("ID", True, hdr_color), (COL_SHORT, hdr_y))
            t.screen.blit(t.font_label.render("HEARD", True, hdr_color), (COL_HEARD, hdr_y))
            t.screen.blit(t.font_label.render("MI", True, hdr_color), (COL_DIST, hdr_y))
            t.screen.blit(t.font_label.render("SNR", True, hdr_color), (COL_SNR, hdr_y))

        # Node list
        list_y_start = Y_START + (0 if not self.search_active else 14)
        if node_count > 0:
            node_sel = self._node_index() if not self._is_on_menu() else -1
            if node_sel >= 0:
                if node_sel < self.scroll_offset:
                    self.scroll_offset = node_sel
                elif node_sel >= self.scroll_offset + MAX_VIS:
                    self.scroll_offset = node_sel - MAX_VIS + 1
            self.scroll_offset = max(0, min(self.scroll_offset,
                                            max(0, node_count - MAX_VIS)))

            vis_start = self.scroll_offset
            vis_end = min(vis_start + MAX_VIS, node_count)

            for vi, idx in enumerate(range(vis_start, vis_end)):
                item = self._nodes[idx]
                y = list_y_start + vi * LINE_H
                is_sel = (not self._is_on_menu() and
                          self._node_index() == idx and not dimmed)
                self._draw_node_item(item, y, is_sel, dimmed)

            # Scroll arrows
            arrow_color = config.COLOR_FAINT if dimmed else config.COLOR_DIM
            if vis_start > 0:
                draw_text_centered(t.screen, "^", list_y_start - 4,
                                   t.font_small, arrow_color)
            if vis_end < node_count:
                draw_text_centered(t.screen, "v",
                                   list_y_start + MAX_VIS * LINE_H + 4,
                                   t.font_small, arrow_color)

        elif not dimmed:
            draw_text_centered(t.screen, "NO NODES", list_y_start + 40,
                               t.font_medium, config.COLOR_FAINT)

        # Base menu below list
        visible_nodes = min(node_count, MAX_VIS)
        menu_y = list_y_start + visible_nodes * LINE_H + 16
        if node_count == 0:
            menu_y = list_y_start + 80

        self._draw_base_menu(menu_y, dimmed)

    def _draw_node_item(self, item, y, is_sel, dimmed):
        t = self.t
        itype = item['type']
        node = item.get('node')
        is_pinned = (itype == 'pinned')

        if is_sel:
            pulse = 0.7 + 0.3 * math.sin(t.pulse_time * 3)
            ind_color = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
            ind_surf = t.font_label.render(">", True, ind_color)
            t.screen.blit(ind_surf, (COL_NAME - 15, y))

        if dimmed:
            name_color = config.COLOR_FAINT
        elif is_sel:
            name_color = config.COLOR_HIGHLIGHT
        elif node and node.is_recent(120):
            name_color = config.COLOR_BRIGHT
        elif node and node.is_recent(600):
            name_color = config.COLOR_TEXT
        else:
            name_color = config.COLOR_DIM

        x = COL_NAME
        if is_pinned:
            pin_surf = t.font_label.render("*", True,
                config.COLOR_ALERT if not dimmed else config.COLOR_FAINT)
            t.screen.blit(pin_surf, (x, y + 1))
            x += 14

        # Node name — use font_node (20pt), truncated for ID column
        if node:
            name = node.long_name[:14]
        else:
            name = item['id'][:14]
        name_surf = t.font_node.render(name, True, name_color)
        t.screen.blit(name_surf, (x, y + 1))

        if not node:
            return

        # Short name (ID) — 4 char abbreviation
        short_color = config.COLOR_FAINT if dimmed else config.COLOR_DIM
        short_surf = t.font_label.render(node.short_name[:4], True, short_color)
        t.screen.blit(short_surf, (COL_SHORT, y + 3))

        # HEARD — use font_label (16pt) instead of font_small (12pt)
        info_color = config.COLOR_FAINT if dimmed else config.COLOR_TIMESTAMP
        heard_surf = t.font_label.render(node.last_heard_str(), True, info_color)
        t.screen.blit(heard_surf, (COL_HEARD, y + 3))

        # MI — miles to the node when both positions are known, else '?'
        dist_text = self._distance_text(node)
        dist_c = config.COLOR_FAINT if (dimmed or dist_text == '?') else config.COLOR_TEXT
        t.screen.blit(t.font_label.render(dist_text, True, dist_c), (COL_DIST, y + 3))

        # SNR — use font_label (16pt) instead of font_small (12pt)
        snr_text = f"{node.snr:+.1f}"
        snr_c = config.COLOR_FAINT if dimmed else (
            config.COLOR_BRIGHT if node.snr > 0 else config.COLOR_DIM)
        snr_surf = t.font_label.render(snr_text, True, snr_c)
        t.screen.blit(snr_surf, (COL_SNR, y + 3))

    def _my_pos(self):
        """Our position (radio GPS, else nav HOME), cached a few seconds."""
        now = time.time()
        cache = getattr(self, '_my_pos_cache', None)
        if cache is None or now - cache[0] > _MY_POS_TTL:
            pos = None
            try:
                from ....nav.position import my_position
                pos = my_position(getattr(self.t, 'shared_state', None),
                                  mesh=getattr(self.t, 'mesh', None))
            except Exception:
                pos = None
            cache = (now, pos)
            self._my_pos_cache = cache
        return cache[1]

    def _distance_text(self, node):
        lat = getattr(node, 'latitude', None)
        lon = getattr(node, 'longitude', None)
        me = self._my_pos()
        if lat is None or lon is None or not me:
            return '?'
        from ....nav.position import distance_miles, short_distance
        return short_distance(distance_miles(me[0], me[1], lat, lon))

    def _draw_base_menu(self, y, dimmed):
        """Draw SEARCH / ADD ID / ACTIVE / BACK menu"""
        t = self.t

        # Build labels — SEARCH becomes CLEAR when filter active
        # ACTIVE shows current filter value
        labels = []
        if self.search_active:
            labels.append("CLEAR")
        else:
            labels.append("SEARCH")
        labels.append("ADD ID")
        labels.append(self._get_active_filter_label())
        # (BACK removed, Jase 2026-12-02: hold = back)

        btn_w = 80
        btn_spacing = 8
        total_w = len(labels) * btn_w + (len(labels) - 1) * btn_spacing
        start_x = (config.SCREEN_WIDTH - total_w) // 2

        for i, label in enumerate(labels):
            bx = start_x + i * (btn_w + btn_spacing)
            is_sel = (self._is_on_menu() and self.cursor == i and not dimmed)

            if is_sel:
                pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 3)
                color = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
                pygame.draw.rect(t.screen, color, (bx, y, btn_w, 24), 2)
            elif dimmed:
                color = config.COLOR_FAINT
                pygame.draw.rect(t.screen, color, (bx, y, btn_w, 24), 1)
            else:
                color = config.COLOR_DIM
                pygame.draw.rect(t.screen, color, (bx, y, btn_w, 24), 1)

            lbl = t.font_label.render(label, True, color)
            lbl_rect = lbl.get_rect(center=(bx + btn_w // 2, y + 12))
            t.screen.blit(lbl, lbl_rect)

    # =========================================================================
    # ACTION MENU — CHAT / PIN / CANCEL
    # =========================================================================
    def _draw_action_menu(self):
        t = self.t
        ni = self._node_index()
        if ni < 0 or ni >= self._node_count():
            return
        item = self._nodes[ni]

        is_pinned = t.is_pinned(item['id'])
        pin_label = "UNPIN" if is_pinned else "PIN"
        actions = ["CHAT", pin_label, "CANCEL"]

        popup_x = config.SCREEN_CENTER_X - 45
        popup_y = 215       # shifted down to match new layout
        popup_w = 90
        popup_h = len(actions) * 24 + 8

        bg = pygame.Surface((popup_w, popup_h), pygame.SRCALPHA)
        bg.fill(_tc((15, 8, 0, 220)))
        t.screen.blit(bg, (popup_x, popup_y))
        pygame.draw.rect(t.screen, config.COLOR_DIM,
                         (popup_x, popup_y, popup_w, popup_h), 1)

        for i, label in enumerate(actions):
            ay = popup_y + 4 + i * 24
            is_s = (i == self.action_cursor)
            color = config.COLOR_HIGHLIGHT if is_s else config.COLOR_DIM

            if is_s:
                ind = t.font_label.render(">", True, color)
                t.screen.blit(ind, (popup_x + 5, ay))
            surf = t.font_label.render(label, True, color)
            t.screen.blit(surf, (popup_x + 16, ay))

    # =========================================================================
    # SEARCH POPUP — PSK-style character slots
    # =========================================================================
    def _draw_search_popup(self):
        t = self.t

        bg = pygame.Surface((SP_W, SP_H), pygame.SRCALPHA)
        bg.fill(_tc((15, 8, 0, 230)))
        t.screen.blit(bg, (SP_X, SP_Y))
        pygame.draw.rect(t.screen, config.COLOR_DIM, (SP_X, SP_Y, SP_W, SP_H), 2)

        title_surf = t.font_label.render("SEARCH NODES", True, config.COLOR_BRIGHT)
        title_rect = title_surf.get_rect(center=(SP_X + SP_W // 2, SP_Y + 16))
        t.screen.blit(title_surf, title_rect)

        slot_w = 24
        slot_gap = 3
        total_slot_w = SEARCH_MAX_CHARS * slot_w + (SEARCH_MAX_CHARS - 1) * slot_gap
        slot_start_x = SP_X + (SP_W - total_slot_w) // 2
        slot_y = SP_Y + 34

        for i in range(SEARCH_MAX_CHARS):
            x = slot_start_x + i * (slot_w + slot_gap)
            is_selected = (self.search_cursor == i)
            is_editing = is_selected and self.search_editing

            if is_editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT,
                                 (x, slot_y, slot_w, 32))
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_DIM if not self.search_chars[i] else config.COLOR_TEXT

            pygame.draw.rect(t.screen, color, (x, slot_y, slot_w, 32), 2)

            if is_editing:
                char = SEARCH_CHARS[self.search_char_index]
                if char == ' ':
                    char = '_'
            else:
                char = self.search_chars[i] if self.search_chars[i] else '_'

            char_surf = t.font_label.render(char, True, color)
            char_rect = char_surf.get_rect(center=(x + slot_w // 2, slot_y + 16))
            t.screen.blit(char_surf, char_rect)

        preview = ''.join(c for c in self.search_chars if c).strip()
        if preview:
            prev_surf = t.font_medium.render(f"SEARCH: {preview}", True, config.COLOR_TEXT)
        else:
            prev_surf = t.font_medium.render("(enter search term)", True, config.COLOR_DIM)
        prev_rect = prev_surf.get_rect(center=(SP_X + SP_W // 2, slot_y + 46))
        t.screen.blit(prev_surf, prev_rect)

        btn_labels = ["SEARCH", "CLEAR"]  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        btn_indices = [SEARCH_MAX_CHARS, SEARCH_MAX_CHARS + 1]
        btn_w = 75
        btn_spacing = 15
        total_btn_w = len(btn_labels) * btn_w + (len(btn_labels) - 1) * btn_spacing
        btn_start_x = SP_X + (SP_W - total_btn_w) // 2
        btn_y = SP_Y + SP_H - 34

        for i, label in enumerate(btn_labels):
            bx = btn_start_x + i * (btn_w + btn_spacing)
            btn_idx = btn_indices[i]
            is_s = (self.search_cursor == btn_idx)

            if is_s:
                pulse = 0.85 + 0.15 * math.sin(t.pulse_time * 3)
                color = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
                pygame.draw.rect(t.screen, color, (bx, btn_y, btn_w, 24), 2)
            else:
                color = config.COLOR_DIM
                pygame.draw.rect(t.screen, color, (bx, btn_y, btn_w, 24), 1)

            lbl = t.font_label.render(label, True, color)
            lbl_rect = lbl.get_rect(center=(bx + btn_w // 2, btn_y + 12))
            t.screen.blit(lbl, lbl_rect)

    # =========================================================================
    # HEX ID ENTRY
    # =========================================================================
    def _draw_hex_entry(self):
        t = self.t
        draw_text_centered(t.screen, "ADD BY NODE ID", 110,
                           t.font_large, config.COLOR_BRIGHT)

        prefix_surf = t.font_hex.render("!", True, config.COLOR_DIM)
        prefix_x = (config.SCREEN_WIDTH - (9 * 38 + 7 * 4)) // 2
        t.screen.blit(prefix_surf, (prefix_x, 155))

        slot_width = 38
        slot_gap = 4
        start_x = prefix_x + 30
        y = 150

        for i in range(8):
            x = start_x + i * (slot_width + slot_gap)
            is_selected = (self.hex_cursor == i)
            is_editing = is_selected and self.hex_editing

            if is_editing:
                color = config.COLOR_BRIGHT
                pygame.draw.rect(t.screen, config.COLOR_FAINT,
                                 (x, y, slot_width, 50))
            elif is_selected:
                color = config.COLOR_HIGHLIGHT
            else:
                color = config.COLOR_DIM if not self.hex_chars[i] else config.COLOR_TEXT

            pygame.draw.rect(t.screen, color, (x, y, slot_width, 50), 2)

            if is_editing:
                char = HEX_CHARS[self.hex_char_index]
            else:
                char = self.hex_chars[i] if self.hex_chars[i] else '_'

            char_surf = t.font_hex.render(char, True, color)
            char_rect = char_surf.get_rect(center=(x + slot_width // 2, y + 25))
            t.screen.blit(char_surf, char_rect)

        preview = ''.join(c if c else '_' for c in self.hex_chars)
        draw_text_centered(t.screen, f"!{preview}", 225,
                           t.font_medium, config.COLOR_TEXT)

        menu_y = 260
        menu_items = ['SET DEST', 'CLEAR']  # no BACK: holding the knob goes back (Jase, 2026-12-02)
        menu_indices = [8, 9, 10]
        menu_width = 80
        menu_spacing = 15
        total_menu_width = len(menu_items) * menu_width + (len(menu_items) - 1) * menu_spacing
        menu_start_x = (config.SCREEN_WIDTH - total_menu_width) // 2

        for i, item_label in enumerate(menu_items):
            menu_idx = menu_indices[i]
            x = menu_start_x + i * (menu_width + menu_spacing)
            is_selected = (self.hex_cursor == menu_idx)
            color = config.COLOR_HIGHLIGHT if is_selected else config.COLOR_DIM

            pygame.draw.rect(t.screen, color,
                             (x, menu_y, menu_width, 26),
                             2 if is_selected else 1)

            label_surf = t.font_label.render(item_label, True, color)
            label_rect = label_surf.get_rect(center=(x + menu_width // 2, menu_y + 13))
            t.screen.blit(label_surf, label_rect)

    # =========================================================================
    # INPUT HANDLING
    # =========================================================================
    def handle_key(self, event):
        t = self.t

        if t.screen_mode == MODE_MESH_SEARCH:
            return self._handle_search_key(event)

        if t.screen_mode == MODE_MESH_ADD_ID:
            return self._handle_hex_key(event)

        if t.screen_mode == MODE_MESH_ACTION:
            return self._handle_action_key(event)

        # Normal directory browsing — menu + node list
        total = self._total_items()
        if total == 0:
            if event.key == pygame.K_ESCAPE:
                t.return_to_main()
            return None

        if event.key == pygame.K_UP:
            self.cursor = (self.cursor - 1) % total
        elif event.key == pygame.K_DOWN:
            self.cursor = (self.cursor + 1) % total
        elif event.key == pygame.K_RETURN:
            self._select_current()
        elif event.key == pygame.K_ESCAPE:
            t.return_to_main()
        return None

    def _select_current(self):
        t = self.t

        if self._is_on_menu():
            if self.cursor == MESH_MENU_SEARCH:
                if self.search_active:
                    self.search_filter = ""
                    self.search_active = False
                    self.cursor = MESH_MENU_SEARCH
                    self._rebuild_nodes()
                else:
                    self._open_search_popup()
            elif self.cursor == MESH_MENU_MANUAL:
                self._open_hex_entry()
            elif self.cursor == MESH_MENU_ACTIVE:
                self._cycle_active_filter()
            elif self.cursor == MESH_MENU_BACK:
                t.return_to_main()
        else:
            self.action_cursor = MESH_ACT_CHAT
            t.screen_mode = MODE_MESH_ACTION

    def _cycle_active_filter(self):
        """Cycle to next active filter option"""
        opts = config.MESH_ACTIVE_FILTER_OPTIONS
        self.active_filter_index = (self.active_filter_index + 1) % len(opts)
        self._rebuild_nodes()

    # =========================================================================
    # ACTION MENU HANDLER
    # =========================================================================
    def _handle_action_key(self, event):
        t = self.t
        if event.key == pygame.K_UP:
            self.action_cursor = (self.action_cursor - 1) % 3
        elif event.key == pygame.K_DOWN:
            self.action_cursor = (self.action_cursor + 1) % 3
        elif event.key == pygame.K_RETURN:
            ni = self._node_index()
            if ni < 0 or ni >= self._node_count():
                t.screen_mode = MODE_MESH
                return None

            item = self._nodes[ni]
            node_id = item['id']

            if self.action_cursor == MESH_ACT_CHAT:
                t.switch_chat(node_id)
                self.search_filter = ""
                self.search_active = False
                t.return_to_main()
            elif self.action_cursor == MESH_ACT_PIN:
                t.toggle_pin(node_id)
                t.screen_mode = MODE_MESH
                self._rebuild_nodes()
            elif self.action_cursor == MESH_ACT_CANCEL:
                t.screen_mode = MODE_MESH
        elif event.key == pygame.K_ESCAPE:
            t.screen_mode = MODE_MESH
        return None

    # =========================================================================
    # SEARCH — PSK-style slot entry
    # =========================================================================
    def _open_search_popup(self):
        self.search_chars = [''] * SEARCH_MAX_CHARS
        self.search_cursor = 0
        self.search_editing = False
        self.search_char_index = 1
        self.t.screen_mode = MODE_MESH_SEARCH

    def _handle_search_key(self, event):
        # keyboard typing goes straight into the slot (Jase, 2026-12-05)
        _c = type_into(event, SEARCH_CHARS, self.search_chars, self.search_cursor)
        if _c is not None:
            self.search_cursor, self.search_editing = _c, False
            return None
        t = self.t
        total_items = SEARCH_MAX_CHARS + 2

        if self.search_editing:
            if event.key == pygame.K_UP:
                self.search_char_index = (self.search_char_index - 1) % len(SEARCH_CHARS)
            elif event.key == pygame.K_DOWN:
                self.search_char_index = (self.search_char_index + 1) % len(SEARCH_CHARS)
            elif event.key == pygame.K_RETURN:
                char = SEARCH_CHARS[self.search_char_index]
                self.search_chars[self.search_cursor] = char if char != ' ' else ''
                self.search_editing = False
                if self.search_cursor < SEARCH_MAX_CHARS - 1:
                    self.search_cursor += 1
            elif event.key == pygame.K_ESCAPE:
                self.search_editing = False
        else:
            if event.key == pygame.K_UP:
                self.search_cursor = (self.search_cursor - 1) % total_items
            elif event.key == pygame.K_DOWN:
                self.search_cursor = (self.search_cursor + 1) % total_items
            elif event.key == pygame.K_RETURN:
                if self.search_cursor < SEARCH_MAX_CHARS:
                    self.search_editing = True
                    current = self.search_chars[self.search_cursor]
                    if current and current in SEARCH_CHARS:
                        self.search_char_index = SEARCH_CHARS.index(current)
                    else:
                        self.search_char_index = 1
                elif self.search_cursor == SEARCH_MAX_CHARS:
                    search_str = ''.join(c for c in self.search_chars if c).strip()
                    if search_str:
                        self.search_filter = search_str
                        self.search_active = True
                    t.screen_mode = MODE_MESH
                    self.cursor = MESH_MENU_SEARCH
                    self._rebuild_nodes()
                elif self.search_cursor == SEARCH_MAX_CHARS + 1:
                    self.search_chars = [''] * SEARCH_MAX_CHARS
                    self.search_cursor = 0
                elif self.search_cursor == SEARCH_MAX_CHARS + 2:
                    self.search_chars = [''] * SEARCH_MAX_CHARS
                    t.screen_mode = MODE_MESH
                    self._rebuild_nodes()
            elif event.key == pygame.K_ESCAPE:
                self.search_chars = [''] * SEARCH_MAX_CHARS
                t.screen_mode = MODE_MESH
                self._rebuild_nodes()
        return None

    # =========================================================================
    # HEX ID ENTRY
    # =========================================================================
    def _open_hex_entry(self):
        self.hex_chars = [''] * 8
        self.hex_cursor = 0
        self.hex_editing = False
        self.hex_char_index = 0
        self.t.screen_mode = MODE_MESH_ADD_ID

    def _handle_hex_key(self, event):
        # keyboard typing goes straight into the slot (Jase, 2026-12-05)
        _c = type_into(event, HEX_CHARS, self.hex_chars, self.hex_cursor)
        if _c is not None:
            self.hex_cursor, self.hex_editing = _c, False
            return None
        t = self.t
        total_items = 10      # 8 hex + SET DEST + CLEAR (BACK removed)

        if self.hex_editing:
            if event.key == pygame.K_UP:
                self.hex_char_index = (self.hex_char_index - 1) % len(HEX_CHARS)
            elif event.key == pygame.K_DOWN:
                self.hex_char_index = (self.hex_char_index + 1) % len(HEX_CHARS)
            elif event.key == pygame.K_RETURN:
                self.hex_chars[self.hex_cursor] = HEX_CHARS[self.hex_char_index]
                self.hex_editing = False
                if self.hex_cursor < 7:
                    self.hex_cursor += 1
            elif event.key == pygame.K_ESCAPE:
                self.hex_editing = False
        else:
            if event.key == pygame.K_UP:
                self.hex_cursor = (self.hex_cursor - 1) % total_items
            elif event.key == pygame.K_DOWN:
                self.hex_cursor = (self.hex_cursor + 1) % total_items
            elif event.key == pygame.K_RETURN:
                if self.hex_cursor < 8:
                    self.hex_editing = True
                    current = self.hex_chars[self.hex_cursor]
                    if current and current in HEX_CHARS:
                        self.hex_char_index = HEX_CHARS.index(current)
                    else:
                        self.hex_char_index = 0
                elif self.hex_cursor == 8:
                    self._hex_confirm()
                elif self.hex_cursor == 9:
                    self.hex_chars = [''] * 8
                elif self.hex_cursor == 10:
                    t.screen_mode = MODE_MESH
            elif event.key == pygame.K_ESCAPE:
                t.screen_mode = MODE_MESH
        return None

    def _hex_confirm(self):
        hex_str = ''.join(c if c else '0' for c in self.hex_chars)
        if hex_str and hex_str != '00000000':
            node_id = f"!{hex_str.lower()}"
            self.t.mesh.set_destination(node_id)
            self.t.switch_chat(node_id)
            self.t.return_to_main()
