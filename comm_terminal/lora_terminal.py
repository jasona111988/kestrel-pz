"""
LoRa Terminal - Main Application Class
Long Range Communications via Meshtastic

Features: Curved menu, centered contact directory, unified chat area,
          right-side conversation menu (CONV toggle), voice-to-text
          with T9 keyboard overlay, delivery confirmation,
          device identity editing, radio configuration, channel privacy
          management, pinned contacts, active time filter for node count

Navigation cycle: TALK→KEY→MESH→CONV→CFG→[CONV_MENU]→CHAT→(wrap)
(TALK = speech-to-text, back 2026-12-07: message ring opens listening)

Persistence:
  - Chat history saved to SQLite
  - Radio config + both pin lists + filter + last_sent + predictive + t9_speed saved to JSON

v3: CRT transitions when entering/leaving MESH, ID, CFG fullscreen modes.
    return_to_main() method provides consistent transition back.
    Default run_in_background=True (DISCONNECT ON EXIT defaults OFF).
v5: BTN_SEND → BTN_KEY for T9 keyboard overlay.
    T9Keyboard screen class for message composition via rotary encoder.
    Predictive text toggle added to CFG.
v6: T9 commit speed configurable via CFG.
    T9 default lowercase with three-state caps (OFF/SHIFT/LOCK).
v7: Real ACK detection via ROUTING_APP packets. Pending messages pulse
    while awaiting delivery confirmation. TX>/RX direction indicators.
    Message-by-message browsing with SELECT to open info popup.
    Info popup shows metadata (hops, SNR, delivery status, sender).
    RESEND option for failed messages from info popup.
"""

import json
import logging
import math
import os
import pygame
# Keyboard test mode: fold Up/Down and Left/Right onto one axis so either
# pair acts as "turn the knob" (see common/input_handler.remap_arrows).
try:
    from atlas_mini.common.input_handler import remap_arrows as _remap_arrows
except ImportError:
    def _remap_arrows(event, vertical=True):
        return event
import sqlite3
import threading
import time
from datetime import datetime

from . import config
from .ui.components import (
    CRTEffects, LinedTextArea, StatusBox, MessageEntry,
    draw_round_mask, draw_text_centered
)
from .ui.curved_menu import CurvedMenu
from .ui.conv_menu import ConvMenu, ConvMenuItem
from .lora import (
    MeshtasticInterface, MeshMessage,
    DELIVERY_PENDING, DELIVERY_SENT, DELIVERY_DELIVERED, DELIVERY_FAILED,
    CHANNEL_PUBLIC, CHANNEL_PRIVATE,
    room_conv_id, room_code_from_conv, ROOM_MAX,
)

from .lora.constants import (
    MODE_MAIN, MODE_MESH, MODE_MESH_ACTION, MODE_MESH_SEARCH,
    MODE_MESH_ADD_ID, MODE_NODE_ID,
    MODE_CFG, MODE_CFG_EDIT, MODE_PSK, MODE_T9,
    MODE_CONV_BROWSE, MODE_CONV_ACTION, MODE_MSG_INFO, MODE_ROOMS,
    MODE_INVITE, MODE_INVITE_RX, MODE_MEMBERS, MODE_TALK,
    BTN_TALK, BTN_KEY, BTN_MESH, BTN_CONV, BTN_CFG,
    BTN_CONV_MENU, BTN_AREA_CHAT,
    NUM_SELECTIONS_BASE, NUM_SELECTIONS_CONV,
    SEND_IDLE, SEND_SENDING, SEND_RESULT,
    CONV_BROADCAST,
    CONV_ACT_CHAT, CONV_ACT_DEL_CHAT, CONV_ACT_DELETE, CONV_ACT_PIN, CONV_ACT_BACK,
    CONV_NUM_ACTIONS,
    T9_SPEED_DEFAULT,
)
from .lora.screens import (
    ContactPanel, NodeIdScreen,
    ConfigScreen, PskScreen, RoomsScreen, InviteScreen,
)
from .lora.screens.t9_keyboard import T9Keyboard
from .lora.screens import t9_ring as _t9_ring
from .lora.screens.t9_ring import T9Ring

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from atlas_mini.common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

from .lora.screens.keyboard_entry import KeyboardEntry

try:  # USB / Bluetooth keyboard connected -> keyboard box instead of the ring
    from atlas_mini.common.keyboard_detect import keyboard_connected as _keyboard_connected
except ImportError:
    def _keyboard_connected():
        return False


def _make_text_entry(terminal):
    """Pick the message-entry screen (config.TEXT_ENTRY: 'keyboard' or 't9')."""
    if getattr(config, 'TEXT_ENTRY', 'keyboard') == 't9':
        return T9Ring(terminal)          # shared with Teletype's draft ring
    return KeyboardEntry(terminal)

# CRT screen transition (only available when running inside launcher)
try:
    from ..screens.crt_transition import CRTTransition
    _HAS_CRT_TRANSITION = True
except ImportError:
    _HAS_CRT_TRANSITION = False

log = logging.getLogger("lora_terminal")


class LoRaTerminal:
    """Main LoRa communication terminal application"""

    def __init__(self, screen=None, shared_state=None, mesh=None):
        self._quit_app = False

        if screen is not None:
            self.screen = screen
            self._owns_display = False
        else:
            pygame.display.set_caption("ATLAS LORA TERMINAL")
            self.screen = pygame.display.set_mode(
                (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
            )
            self._owns_display = True

        self.clock = pygame.time.Clock()

        # Fonts
        self.font_large = pygame.font.Font(None, config.FONT_LARGE)
        self.font_medium = pygame.font.Font(None, config.FONT_MEDIUM)
        self.font_small = pygame.font.Font(None, config.FONT_SMALL)
        self.font_label = pygame.font.Font(None, config.FONT_LABEL)
        self.font_timestamp = pygame.font.Font(None, config.FONT_TIMESTAMP)
        self.font_node = pygame.font.Font(None, 20)
        self.font_hex = pygame.font.Font(None, 48)
        self.font_value = pygame.font.Font(None, 22)
        self.font_chat_name = pygame.font.Font(None, 18)

        # Core systems
        self.crt = CRTEffects(config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
        self.shared_state = shared_state

        if mesh is not None:
            self.mesh = mesh
            self._mesh_reused = True
        else:
            self.mesh = MeshtasticInterface()
            self._mesh_reused = False

        # State
        self.screen_mode = MODE_MAIN
        self.send_state = SEND_IDLE
        self.composed_text = ""
        self.pulse_time = 0
        self.run_in_background = True  # Default: stay connected (DISCONNECT ON EXIT=OFF)
        self.predictive_text = True    # Default: predictive text enabled
        self.t9_commit_speed = T9_SPEED_DEFAULT  # Default T9 auto-commit timeout

        # Last sent message (for resend)
        self.last_sent_text = ""

        # Delivery result display
        self.send_result_text = ""
        self.send_result_time = 0
        self.send_result_duration = 2.0

        # --- Conversation tracking ---
        # Always start on BROADCAST regardless of saved state
        self.active_chat = CONV_BROADCAST
        self.conversations = {}
        self.unread = {}
        self.pinned_users = []
        self.conv_pinned_users = []

        # --- Conv menu (right side) ---
        self.conv_menu_visible = False
        self.conv_menu = ConvMenu(config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
        self.conv_action_cursor = 0
        self._conv_action_is_broadcast = False

        # --- Message info popup ---
        self._msg_info_entry = None     # MessageEntry being viewed
        self._msg_info_cursor = 0       # 0=CLOSE, 1=RESEND (if available)
        self._msg_info_has_resend = False

        # UI Components
        self.status_box = StatusBox(
            config.SCREEN_CENTER_X, config.STATUS_BOX_Y,
            config.STATUS_BOX_WIDTH, config.STATUS_BOX_HEIGHT
        )

        self.chat_area = LinedTextArea(
            "BROADCAST", config.CHAT_AREA_Y,
            config.NUM_CHAT_LINES, config.MENU_EDGE_BUFFER
        )

        menu_buttons = ['TALK', 'KEY', 'MESH', 'CONV', 'CFG']
        self.menu = CurvedMenu(config.SCREEN_WIDTH, config.SCREEN_HEIGHT, menu_buttons)
        self.menu.selected_button = BTN_KEY

        self.current_selection = BTN_KEY
        self.area_scroll_mode = False

        self.flash_timer = 0
        self._last_rx_count = 0

        # Screen objects
        self.contact_panel = ContactPanel(self)
        self.node_id_screen = NodeIdScreen(self)
        self.cfg_screen = ConfigScreen(self)
        self.psk_screen = PskScreen(self)
        self.rooms_screen = RoomsScreen(self)
        self.invite_screen = InviteScreen(self)
        self.talk_box = None            # TALK (voice message), made on first use
        self._invite_rx_cursor = 0
        # Message entry screen (attribute name kept from the T9 days)
        self.t9_keyboard = _make_text_entry(self)
        self.t9_ring = self.t9_keyboard if isinstance(self.t9_keyboard, T9Ring) else None
        self.kb_entry = KeyboardEntry(self) if self.t9_ring is not None else self.t9_keyboard
        if self.t9_ring is not None:
            if hasattr(self.t9_ring, 'set_mic'):
                self.t9_ring.set_mic(True)     # MIC sector (speech-to-text)
            # ring frames load in the background so KEY opens straight away
            threading.Thread(target=lambda: _t9_ring.preload_frames(self.screen, mic=True),
                             daemon=True).start()
        # speech-to-text: the recognizer loads in its own process only when
        # MIC / TALK is pressed (~12 s) and unloads after use (common/speech.py)
        try:
            from atlas_mini.common import speech as _speech
            _speech.acquire('comm')
        except Exception as e:
            log.warning(f"speech unavailable: {e}")

        # CRT screen transition (for MESH/CFG fullscreen mode changes)
        self._crt_transition = None
        if _HAS_CRT_TRANSITION:
            self._crt_transition = CRTTransition(self.screen)

        # Persistence
        self._init_db()
        self._load_chat_history()
        self._load_lora_config()

        # Start with no chat selected (neutral state)
        self.active_chat = None
        self.mesh.set_destination(None)
        self.chat_area.label = ""

        if self._mesh_reused and self.mesh.connected:
            self.mesh_connecting = False
            self._last_rx_count = len(self.mesh.rx_messages)
            # Transfer per-conversation unread counts from background service
            if self.shared_state:
                bg_unread = self.shared_state.get('lora_unread_convs', {})
                for conv_id, count in bg_unread.items():
                    self.unread[conv_id] = self.unread.get(conv_id, 0) + count
                self.shared_state['lora_unread_convs'] = {}
        else:
            self.mesh_connecting = True
            self.mesh.connect(callback=self._on_mesh_connected)

        self._update_menu_info()

    # =========================================================================
    # CRT SCREEN TRANSITIONS (MESH / CFG)
    # =========================================================================
    def _render_frame(self):
        """Render current state to self.screen WITHOUT pygame.display.flip().
        Used to capture surfaces for CRT transitions."""
        self.screen.fill(config.COLOR_BG)

        self.pulse_time += 0.033
        self._check_send_result_timeout()

        fullscreen_modes = {
            MODE_MESH: self.contact_panel,
            MODE_MESH_ACTION: self.contact_panel,
            MODE_MESH_SEARCH: self.contact_panel,
            MODE_MESH_ADD_ID: self.contact_panel,
            MODE_NODE_ID: self.node_id_screen,
            MODE_CFG: self.cfg_screen,
            MODE_CFG_EDIT: self.cfg_screen,
            MODE_PSK: self.psk_screen,
            MODE_ROOMS: self.rooms_screen,
            MODE_INVITE: self.invite_screen,
        }

        ring = self.t9_ring if (self.screen_mode == MODE_T9
                                and self.t9_keyboard is self.t9_ring) else None
        active_fullscreen = fullscreen_modes.get(self.screen_mode)
        if ring is not None and ring.fast():
            # T9 ring open: the screen behind it is frozen, only the ring is
            # drawn (snappy knob, Jase 2026-11-30)
            ring.draw()
        elif active_fullscreen:
            active_fullscreen.draw()
        else:
            draw_text_centered(self.screen, "LORA TERMINAL", config.TITLE_Y,
                               self.font_large, config.COLOR_BRIGHT)
            self._draw_main_screen()

        self.crt.apply_all(self.screen)
        draw_round_mask(self.screen, config.SCREEN_WIDTH, config.SCREEN_HEIGHT)

    def _run_blocking_transition(self, pre_surface, post_surface):
        """Run a blocking CRT glitch-line transition between two surfaces."""
        if self._crt_transition is None:
            return  # No transition support — instant switch

        self._crt_transition.start(pre_surface, post_surface, 'on')
        while self._crt_transition.active:
            self._crt_transition.update()
            self._crt_transition.render()
            pygame.display.flip()
            # Keep polling mesh during transition so messages aren't lost
            self.mesh.poll()
            self.clock.tick(config.FPS)

    def _transition_to_fullscreen(self, new_mode, screen_obj):
        """CRT transition from main screen into a fullscreen mode (MESH/CFG)."""
        # Capture current main screen
        pre_surface = self.screen.copy()

        # Enter the target screen and render it
        screen_obj.enter()
        self.screen_mode = new_mode
        self._render_frame()
        post_surface = self.screen.copy()

        # Run blocking transition
        self._run_blocking_transition(pre_surface, post_surface)

    def return_to_main(self):
        """CRT transition from any fullscreen mode back to main screen.
        Called by sub-screens (mesh, cfg) instead of setting
        screen_mode = MODE_MAIN directly."""
        # Capture current fullscreen
        pre_surface = self.screen.copy()

        # Switch to main and render it
        self.screen_mode = MODE_MAIN
        self._render_frame()
        post_surface = self.screen.copy()

        # Run blocking transition
        self._run_blocking_transition(pre_surface, post_surface)

    # =========================================================================
    # NAVIGATION
    # =========================================================================
    def _num_selections(self):
        n = NUM_SELECTIONS_CONV if self.conv_menu_visible else NUM_SELECTIONS_BASE
        return n + (1 if self._room_code() else 0)   # + MEMBERS box

    def _room_code(self):
        return room_code_from_conv(self.active_chat)

    def _is_members_selected(self):
        return bool(self._room_code()) and self.current_selection == self._num_selections() - 1

    def _is_chat_selected(self):
        if self.conv_menu_visible:
            return self.current_selection == BTN_AREA_CHAT
        else:
            return self.current_selection == BTN_CONV_MENU

    def _is_conv_menu_selected(self):
        return self.conv_menu_visible and self.current_selection == BTN_CONV_MENU

    # =========================================================================
    # PERSISTENCE — SQLite
    # =========================================================================
    def _init_db(self):
        config.ensure_data_dir()
        try:
            self._db = sqlite3.connect(config.CHAT_HISTORY_DB, check_same_thread=False)
            self._db.execute('''
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    direction TEXT NOT NULL,
                    display_text TEXT NOT NULL,
                    from_id TEXT DEFAULT '',
                    from_name TEXT DEFAULT '',
                    to_id TEXT DEFAULT '',
                    delivery TEXT DEFAULT '',
                    timestamp TEXT NOT NULL,
                    is_broadcast INTEGER DEFAULT 0,
                    conversation_id TEXT DEFAULT '^broadcast'
                )
            ''')
            self._db.commit()
            self._migrate_db()
        except Exception as e:
            log.error(f"Error initializing chat DB: {e}")
            self._db = None

    def _migrate_db(self):
        if not self._db:
            return
        try:
            cursor = self._db.execute("PRAGMA table_info(messages)")
            columns = [row[1] for row in cursor]
            if 'conversation_id' not in columns:
                self._db.execute(
                    "ALTER TABLE messages ADD COLUMN conversation_id TEXT DEFAULT '^broadcast'"
                )
                self._db.execute("""
                    UPDATE messages SET conversation_id =
                    CASE
                        WHEN is_broadcast = 1 THEN '^broadcast'
                        WHEN direction = 'tx' AND to_id != '' AND to_id != '^all'
                            THEN to_id
                        WHEN direction = 'rx' AND from_id != ''
                            THEN from_id
                        ELSE '^broadcast'
                    END
                """)
                self._db.commit()
        except Exception as e:
            log.error(f"DB migration error: {e}")

    def _load_chat_history(self):
        if not self._db:
            return
        try:
            cursor = self._db.execute(
                'SELECT direction, display_text, timestamp, conversation_id, '
                'delivery, from_id, from_name, to_id, is_broadcast '
                'FROM messages ORDER BY id DESC LIMIT 500'
            )
            for row in cursor:
                direction, text, ts_str, conv_id, delivery, from_id, \
                    from_name, to_id, is_broadcast = row
                if not conv_id:
                    conv_id = CONV_BROADCAST
                try:
                    ts = datetime.fromisoformat(ts_str)
                except (ValueError, TypeError):
                    ts = datetime.now()
                entry = MessageEntry(
                    text, ts,
                    direction=direction or None,
                    delivery=delivery or None,
                    from_id=from_id or '',
                    from_name=from_name or '',
                    to_id=to_id or '',
                    is_broadcast=bool(is_broadcast),
                )
                if conv_id not in self.conversations:
                    self.conversations[conv_id] = []
                self.conversations[conv_id].append(entry)
        except Exception as e:
            log.error(f"Error loading chat history: {e}")

    def _get_conversation_id(self, msg, direction):
        if msg and msg.is_broadcast and getattr(msg, 'room', None):
            return room_conv_id(msg.room)
        if msg and msg.is_broadcast:
            return CONV_BROADCAST
        if direction == 'tx':
            return msg.to_id if (msg and msg.to_id and msg.to_id != '^all') else CONV_BROADCAST
        else:
            return msg.from_id if (msg and msg.from_id) else CONV_BROADCAST

    def _save_message(self, direction, display_text, msg=None):
        if not self._db:
            return
        try:
            from_id = msg.from_id if msg else ''
            from_name = msg.from_name if msg else ''
            to_id = msg.to_id if msg else ''
            delivery = msg.delivery if msg else ''
            is_broadcast = 1 if (msg and msg.is_broadcast) else 0
            ts = msg.timestamp.isoformat() if msg else datetime.now().isoformat()
            conv_id = self._get_conversation_id(msg, direction)

            self._db.execute(
                'INSERT INTO messages '
                '(direction, display_text, from_id, from_name, to_id, '
                ' delivery, timestamp, is_broadcast, conversation_id) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (direction, display_text, from_id, from_name,
                 to_id, delivery, ts, is_broadcast, conv_id)
            )
            self._db.commit()
        except Exception as e:
            log.error(f"Error saving message: {e}")

    def _update_message_delivery(self, entry, new_delivery, new_text=None):
        """Update delivery status (and optionally text) for an existing message in DB."""
        if not self._db:
            return
        try:
            ts_str = entry.timestamp.isoformat()
            if new_text is not None:
                self._db.execute(
                    'UPDATE messages SET delivery = ?, display_text = ? '
                    'WHERE timestamp = ? AND direction = ?',
                    (new_delivery, new_text, ts_str, 'tx')
                )
            else:
                self._db.execute(
                    'UPDATE messages SET delivery = ? '
                    'WHERE timestamp = ? AND direction = ?',
                    (new_delivery, ts_str, 'tx')
                )
            self._db.commit()
        except Exception as e:
            log.error(f"Error updating message delivery: {e}")

    def _add_to_conversation(self, conv_id, entry):
        if conv_id not in self.conversations:
            self.conversations[conv_id] = []
        self.conversations[conv_id].insert(0, entry)

    def delete_all_chats(self):
        for conv_id in self.conversations:
            self.conversations[conv_id] = []
        self._last_rx_count = 0
        self.mesh.rx_messages.clear()
        self.mesh.tx_messages.clear()
        self.unread.clear()
        self.last_sent_text = ""
        self.chat_area.history = []
        self.chat_area.invalidate_cache()
        if self._db:
            try:
                self._db.execute('DELETE FROM messages')
                self._db.commit()
            except Exception as e:
                log.error(f"Error deleting chat history: {e}")

    def delete_conversation(self, conv_id):
        if conv_id in self.conversations:
            del self.conversations[conv_id]
        self.unread.pop(conv_id, None)
        if conv_id in self.conv_pinned_users:
            self.conv_pinned_users.remove(conv_id)
        if self._db:
            try:
                self._db.execute(
                    'DELETE FROM messages WHERE conversation_id = ?', (conv_id,)
                )
                self._db.commit()
            except Exception as e:
                log.error(f"Error deleting conversation: {e}")
        if self.active_chat == conv_id:
            self.switch_chat(None)

    def delete_chat_messages(self, conv_id):
        """Clear messages for a conversation but keep the person in conv menu."""
        if conv_id in self.conversations:
            self.conversations[conv_id] = []
        self.unread.pop(conv_id, None)
        if self._db:
            try:
                self._db.execute(
                    'DELETE FROM messages WHERE conversation_id = ?', (conv_id,)
                )
                self._db.commit()
            except Exception as e:
                log.error(f"Error deleting chat messages: {e}")
        self.chat_area.history = []
        self.chat_area.invalidate_cache()

    # =========================================================================
    # PERSISTENCE — JSON
    # =========================================================================
    def _load_lora_config(self):
        if not os.path.exists(config.LORA_CONFIG_FILE):
            return
        try:
            with open(config.LORA_CONFIG_FILE, 'r') as f:
                saved = json.load(f)
            # The background mesh already read these from the radio itself:
            # the radio is the truth, a saved copy must not hide it (CFG
            # showed the old name instead of the V4's, Jase 2026-12-07)
            if self._mesh_reused and not getattr(self.mesh, 'stub_mode', False):
                for k in ('hop_limit', 'tx_power', 'modem_preset', 'device_role',
                          'region', 'channel_mode', 'channel_name',
                          'device_long_name', 'device_short_name'):
                    saved.pop(k, None)
            if 'hop_limit' in saved:
                self.mesh.hop_limit = saved['hop_limit']
            if 'tx_power' in saved:
                self.mesh.tx_power = saved['tx_power']
            if 'modem_preset' in saved:
                self.mesh.modem_preset = saved['modem_preset']
            if 'device_role' in saved:
                self.mesh.device_role = saved['device_role']
            if 'region' in saved:
                self.mesh.region = saved['region']
            if 'channel_mode' in saved:
                self.mesh.channel_mode = saved['channel_mode']
            if 'channel_name' in saved:
                self.mesh.channel_name = saved['channel_name']
            if 'dest_node_id' in saved:
                self.mesh.set_destination(saved['dest_node_id'])
            if 'device_long_name' in saved:
                self.mesh.device_long_name = saved['device_long_name']
            if 'device_short_name' in saved:
                self.mesh.device_short_name = saved['device_short_name']
            if 'run_in_background' in saved:
                self.run_in_background = saved['run_in_background']
            if 'predictive_text' in saved:
                self.predictive_text = saved['predictive_text']
            if 't9_commit_speed' in saved:
                self.t9_commit_speed = saved['t9_commit_speed']
            if 'pinned_users' in saved:
                self.pinned_users = saved['pinned_users']
            if 'conv_pinned_users' in saved:
                self.conv_pinned_users = saved['conv_pinned_users']
            if 'conv_menu_visible' in saved:
                self.conv_menu_visible = saved['conv_menu_visible']
                if self.conv_menu_visible:
                    self.chat_area.right_margin = config.CHAT_RIGHT_MARGIN_CONV
            if 'active_filter_index' in saved:
                self.contact_panel.active_filter_index = saved['active_filter_index']
            if 'last_sent_text' in saved:
                self.last_sent_text = saved['last_sent_text']
            if 'atlas_nodes' in saved:
                self.mesh.atlas_nodes.update(saved['atlas_nodes'])
            # NOTE: active_chat intentionally NOT restored — always start on BROADCAST
        except Exception as e:
            log.error(f"Error loading LoRa config: {e}")

    def _save_lora_config(self):
        config.ensure_data_dir()
        try:
            data = {
                'hop_limit': self.mesh.hop_limit,
                'tx_power': self.mesh.tx_power,
                'modem_preset': self.mesh.modem_preset,
                'device_role': self.mesh.device_role,
                'region': self.mesh.region,
                'channel_mode': self.mesh.channel_mode,
                'channel_name': self.mesh.channel_name,
                'dest_node_id': self.mesh.dest_node_id,
                'run_in_background': self.run_in_background,
                'predictive_text': self.predictive_text,
                't9_commit_speed': self.t9_commit_speed,
                'device_long_name': self.mesh.device_long_name,
                'device_short_name': self.mesh.device_short_name,
                'pinned_users': self.pinned_users,
                'conv_pinned_users': self.conv_pinned_users,
                'conv_menu_visible': self.conv_menu_visible,
                'active_filter_index': self.contact_panel.active_filter_index,
                'last_sent_text': self.last_sent_text,
                'atlas_nodes': sorted(self.mesh.atlas_nodes),
            }
            with open(config.LORA_CONFIG_FILE, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            log.error(f"Error saving LoRa config: {e}")

    # =========================================================================
    # CONVERSATION HELPERS
    # =========================================================================
    def get_active_chat_label(self):
        if self.active_chat is None:
            return ""
        if self.active_chat == CONV_BROADCAST:
            return "BROADCAST"
        room = room_code_from_conv(self.active_chat)
        if room:
            return ""      # shown big in the top ROOM box instead
        with self.mesh._lock:
            node = self.mesh.nodes.get(self.active_chat)
        if node:
            return node.long_name[:16].upper()
        return self.active_chat[:10].upper()

    def get_active_chat_short_name(self):
        if self.active_chat is None:
            return ""
        if self.active_chat == CONV_BROADCAST:
            return "ALL"
        room = room_code_from_conv(self.active_chat)
        if room:
            return room
        with self.mesh._lock:
            node = self.mesh.nodes.get(self.active_chat)
        if node:
            return node.short_name[:4].upper()
        return self.active_chat[-4:].upper()

    def get_active_chat_messages(self):
        if self.active_chat is None:
            return []
        return self.conversations.get(self.active_chat, [])

    def switch_chat(self, conv_id):
        self.active_chat = conv_id
        if self.current_selection >= self._num_selections():
            self.current_selection = BTN_KEY
            self._update_selection_visuals()
        if conv_id is None:
            self.mesh.set_destination(None)
            self.chat_area.label = ""
            self.chat_area.invalidate_cache()
            return
        self.unread[conv_id] = 0
        room = room_code_from_conv(conv_id)
        if conv_id == CONV_BROADCAST:
            self.mesh.set_destination(None)
        elif room:
            self.mesh.set_room(room)
        else:
            self.mesh.set_destination(conv_id)
        self.chat_area.label = self.get_active_chat_label()
        self.chat_area.invalidate_cache()

    def toggle_pin(self, node_id):
        if node_id in self.pinned_users:
            self.pinned_users.remove(node_id)
        else:
            self.pinned_users.append(node_id)

    def toggle_conv_pin(self, conv_id):
        if conv_id in self.conv_pinned_users:
            self.conv_pinned_users.remove(conv_id)
        else:
            self.conv_pinned_users.append(conv_id)

    def is_pinned(self, node_id):
        return node_id in self.pinned_users

    def is_conv_pinned(self, conv_id):
        return conv_id in self.conv_pinned_users

    def get_unread_count(self, conv_id):
        return self.unread.get(conv_id, 0)

    def get_total_unread(self):
        return sum(self.unread.values())

    def get_active_conversations(self):
        convs = []
        for conv_id, messages in self.conversations.items():
            if conv_id != CONV_BROADCAST and not room_code_from_conv(conv_id):
                if not messages:
                    latest_ts = datetime(2000, 1, 1)
                else:
                    latest_ts = messages[0].timestamp
                is_pinned = conv_id in self.conv_pinned_users
                convs.append((conv_id, latest_ts, is_pinned))

        pinned_order = {cid: i for i, cid in enumerate(self.conv_pinned_users)}
        convs.sort(key=lambda x: (
            0 if x[2] else 1,
            pinned_order.get(x[0], 999) if x[2] else 0,
            -x[1].timestamp() if not x[2] else 0
        ))
        return [c[0] for c in convs]

    # =========================================================================
    # CONV MENU
    # =========================================================================
    def _build_conv_menu_items(self):
        items = []
        has_unread_bc = self.get_unread_count(CONV_BROADCAST) > 0
        items.append(ConvMenuItem("BROAD", 'broadcast', has_unread=has_unread_bc))

        # Chat rooms right after BROAD (Jase, 2026-12-07)
        for code in self.mesh.room_codes():
            rid = room_conv_id(code)
            item = ConvMenuItem("#" + code, 'conversation', node_id=rid,
                                has_unread=self.get_unread_count(rid) > 0)
            item.is_room = True
            items.append(item)
        if len(self.mesh.room_codes()) < ROOM_MAX:
            # join a room by code (Jase, 2026-12-07)
            items.append(ConvMenuItem("+ROOM", 'join_room'))

        for conv_id in self.get_active_conversations():
            with self.mesh._lock:
                node = self.mesh.nodes.get(conv_id)
            if node:
                label = node.short_name[:4].upper()
            else:
                label = conv_id[-4:].upper()
            has_unread = self.get_unread_count(conv_id) > 0
            is_pinned = self.is_conv_pinned(conv_id)
            items.append(ConvMenuItem(label, 'conversation',
                                      node_id=conv_id,
                                      has_unread=has_unread,
                                      is_pinned=is_pinned))
        self.conv_menu.set_items(items)
        self.conv_menu.active_conv_id = self.active_chat

    def _toggle_conv_menu(self):
        self.conv_menu_visible = not self.conv_menu_visible
        if self.conv_menu_visible:
            self.conv_menu.replay_plotter()
            self._build_conv_menu_items()
            self.chat_area.right_margin = config.CHAT_RIGHT_MARGIN_CONV
        else:
            self.chat_area.right_margin = 0
            self.conv_menu.focused = False
            self.conv_menu.highlighted = False
            if self.current_selection == BTN_CONV_MENU:
                self.current_selection = BTN_CFG
                self._update_selection_visuals()
            elif self.current_selection == BTN_AREA_CHAT:
                self.current_selection = BTN_CONV_MENU
                self._update_selection_visuals()
        self.chat_area.invalidate_cache()

    # =========================================================================
    # CONNECT
    # =========================================================================
    def _on_mesh_connected(self, success):
        self.mesh_connecting = False

    def _update_menu_info(self):
        label = self.get_active_chat_short_name()
        self.menu.set_info(0, label[:4])

        # N:XX uses filtered node count from contact panel
        if self.mesh.connected:
            count = self.contact_panel.get_filtered_node_count()
            self.menu.set_info(1, f"N:{count}")
        else:
            self.menu.set_info(1, "----")

        if getattr(self.mesh, 'stub_mode', False):
            self.menu.set_info(2, "DEMO")
        elif self.mesh.connected:
            if room_code_from_conv(self.active_chat):
                self.menu.set_info(2, "ROOM")
            elif self.mesh.channel_mode == CHANNEL_PRIVATE:
                self.menu.set_info(2, "PRI")
            else:
                self.menu.set_info(2, "PUB")
        elif self.mesh_connecting:
            self.menu.set_info(2, "LINK")
        else:
            self.menu.set_info(2, "OFF")

    def _get_status_text(self):
        if self.send_state == SEND_RESULT:
            return self.send_result_text
        if self.mesh_connecting:
            return "CONNECTING..."
        if not self.mesh.connected or getattr(self.mesh, 'stub_mode', False):
            # Stub mode = no radio found; the UI runs on demo data
            return "NO DEVICE"
        if self.send_state == SEND_SENDING:
            return "LEAVING..." if getattr(self, '_leaving_room', None) else "SENDING..."
        status_map = {
            MODE_MESH: "CONTACTS",
            MODE_MESH_ACTION: "CONTACTS",
            MODE_MESH_SEARCH: "SEARCH",
            MODE_MESH_ADD_ID: "ADD NODE ID",
            MODE_NODE_ID: "ENTER NODE ID",
            MODE_CFG_EDIT: "DEVICE CONFIG",
            MODE_CFG: "RADIO CONFIG",
            MODE_PSK: "CHANNEL KEY",
            MODE_ROOMS: "JOIN ROOM",
            MODE_INVITE: "INVITE",
            MODE_INVITE_RX: "ROOM INVITE",
            MODE_MEMBERS: "MEMBERS",
            MODE_T9: "KEYBOARD",
            MODE_TALK: "TALK",
            MODE_CONV_BROWSE: "CONVERSATIONS",
            MODE_CONV_ACTION: "CONVERSATIONS",
            MODE_MSG_INFO: "MESSAGE INFO",
        }
        return status_map.get(self.screen_mode, "READY")

    def _is_status_active(self):
        return (self.send_state != SEND_IDLE or self.mesh_connecting)

    def _sync_chat_area(self):
        messages = self.get_active_chat_messages()
        self.chat_area.label = self.get_active_chat_label()
        self.chat_area.history = messages
        self.chat_area.current_text = ""


        # Ensure right_margin matches conv_menu state every frame
        expected_margin = config.CHAT_RIGHT_MARGIN_CONV if self.conv_menu_visible else 0
        if self.chat_area.right_margin != expected_margin:
            self.chat_area.right_margin = expected_margin

        self.chat_area.invalidate_cache()

    def _check_mesh_messages(self):
        current_count = len(self.mesh.rx_messages)
        if current_count > self._last_rx_count:
            new_count = current_count - self._last_rx_count
            for i in range(new_count - 1, -1, -1):
                mesh_msg = self.mesh.rx_messages[i]
                display_text = f"RX {mesh_msg.get_display_str()}"
                entry = MessageEntry(
                    display_text, mesh_msg.timestamp,
                    direction='rx',
                    delivery=None,
                    from_id=mesh_msg.from_id,
                    from_name=mesh_msg.from_name,
                    to_id=mesh_msg.to_id,
                    hops=mesh_msg.hops,
                    snr=mesh_msg.snr,
                    is_broadcast=mesh_msg.is_broadcast,
                )
                conv_id = self._get_conversation_id(mesh_msg, 'rx')
                self._add_to_conversation(conv_id, entry)
                try:   # names / words people use come up in WORD (Jase)
                    from .lora.screens import word_bank as _wb
                    _wb.learn(mesh_msg.text, 1)
                except Exception:
                    pass
                self._save_message('rx', display_text, mesh_msg)
                if conv_id != self.active_chat:
                    self.unread[conv_id] = self.unread.get(conv_id, 0) + 1
            self._last_rx_count = current_count

    def _check_send_result_timeout(self):
        if self.send_state == SEND_RESULT:
            if time.time() - self.send_result_time > self.send_result_duration:
                self.send_state = SEND_IDLE
                self.send_result_text = ""

    # =========================================================================
    # DRAWING
    # =========================================================================
    def draw(self):
        self._render_frame()
        pygame.display.flip()

    def _draw_main_screen(self):
        self.status_box.text = self._get_status_text()
        self.status_box.active = self._is_status_active()
        self.status_box.draw(self.screen, self.font_label)
        if self._room_code():
            self._draw_room_boxes()

        self._update_menu_info()
        self._check_mesh_messages()
        self._sync_chat_area()

        # Chat area
        self.chat_area.draw(self.screen, self.font_label,
                            self.font_medium, self.font_timestamp)

        # Bottom curved menu
        self.menu.set_level(0)
        button_states = [
            self.screen_mode == MODE_TALK,       # TALK box open
            self.screen_mode == MODE_T9,         # KEY button active when T9 open
            False,
            self.conv_menu_visible or self._conv_unread_blink(),   # CONV
            False,
        ]
        button_disabled = [
            False,                               # TALK always available
            False,                               # KEY always available
            not self.mesh.connected,
            False,
            False,
        ]
        self.menu.draw(self.screen, button_states, button_disabled)

        # Right-side conv menu
        if self.conv_menu_visible:
            self._build_conv_menu_items()
            self.conv_menu.draw(self.screen)

        # T9 keyboard overlay
        if self.screen_mode == MODE_T9:
            if self.t9_keyboard is self.t9_ring and self.t9_ring.needs_background():
                self.t9_ring.set_background(self.screen.copy())
            self.t9_keyboard.draw()

        # TALK box overlay (voice message)
        if self.screen_mode == MODE_TALK and self.talk_box is not None:
            self.talk_box.draw(self.screen)

        # Conv action popup overlay
        if self.screen_mode == MODE_CONV_ACTION:
            self._draw_conv_action_menu()

        # Message info popup overlay
        if self.screen_mode == MODE_MSG_INFO:
            self._draw_msg_info_popup()

        # Room invite arrived (Jase, 2026-12-07)
        if self.screen_mode == MODE_MAIN and self.mesh.pending_invites:
            self._invite_rx_cursor = 0
            self.screen_mode = MODE_INVITE_RX
        if self.screen_mode == MODE_INVITE_RX:
            self._draw_invite_rx()
        if self.screen_mode == MODE_MEMBERS:
            self._draw_members()

    def _draw_conv_action_menu(self):
        items = self.conv_menu.items
        sel = self.conv_menu.selected_index
        if sel >= len(items):
            return
        item = items[sel]

        if getattr(self, '_conv_action_is_broadcast', False):
            actions = ["CHAT", "CLR CHAT", "CANCEL"]   # CLR = clear messages
        elif getattr(item, 'is_room', False):
            leave = "CONFIRM?" if getattr(self, '_room_leave_armed', False) else "LEAVE"
            actions = ["CHAT", "INVITE", "CLR CHAT", leave]
        else:
            is_pinned = self.is_conv_pinned(item.node_id) if item.node_id else False
            pin_label = "UNPIN" if is_pinned else "PIN"
            # CLR CHAT = clear messages, DEL CHAT = remove the chat (Jase, 2026-12-07)
            actions = ["CHAT", "CLR CHAT", "DEL CHAT", pin_label]  # no BACK: holding the knob goes back (Jase, 2026-12-02)

        # curved submenu fanning out of the side menu (Jase, 2026-12-07)
        self.conv_menu.draw_submenu(self.screen, actions, self.conv_action_cursor)

    # =========================================================================
    # MESSAGE INFO POPUP
    # =========================================================================
    def _open_msg_info(self):
        """Open the message info popup for the currently selected message."""
        entry = self.chat_area.get_selected_entry()
        if entry is None:
            return
        self._msg_info_entry = entry
        self._msg_info_cursor = 0
        self._msg_info_has_resend = (
            entry.direction == 'tx' and
            entry.delivery == DELIVERY_FAILED
        )
        self.screen_mode = MODE_MSG_INFO

    def _draw_msg_info_popup(self):
        """Draw centered message info popup with metadata."""
        entry = self._msg_info_entry
        if entry is None:
            self.screen_mode = MODE_MAIN
            return

        # Popup dimensions
        popup_w = 260
        line_h = 20
        lines = []

        # Build info lines based on direction
        ts_str = entry.get_timestamp_str() if isinstance(entry, MessageEntry) else "??:??:??"

        # Message preview (first 28 chars)
        msg_text = entry.text if isinstance(entry, MessageEntry) else str(entry)
        # Strip TX>/RX prefix for cleaner preview
        preview = msg_text
        if preview.startswith("TX> "):
            preview = preview[4:]
        elif preview.startswith("RX "):
            preview = preview[3:]
        if len(preview) > 28:
            preview = preview[:25] + "..."

        if entry.direction == 'tx':
            lines.append(("", f"TX > {preview}", config.COLOR_BRIGHT))
            lines.append(("TIME", ts_str, config.COLOR_TEXT))

            # Delivery status
            if entry.delivery == DELIVERY_DELIVERED:
                lines.append(("STATUS", "DELIVERED", config.COLOR_BRIGHT))
            elif entry.delivery == DELIVERY_FAILED:
                lines.append(("STATUS", "FAILED", config.COLOR_ALERT))
            elif entry.delivery == DELIVERY_SENT:
                lines.append(("STATUS", "SENT", config.COLOR_TEXT))
            elif entry.delivery == DELIVERY_PENDING:
                lines.append(("STATUS", "PENDING...", config.COLOR_DIM))
            else:
                lines.append(("STATUS", "SENT", config.COLOR_TEXT))

            # Hops (if available, from ACK)
            if entry.hops is not None:
                lines.append(("HOPS", str(entry.hops), config.COLOR_TEXT))

            # Destination
            room = room_code_from_conv(self.active_chat)
            if entry.is_broadcast and room:
                lines.append(("TO", f"ROOM {room}", config.COLOR_TEXT))
            elif entry.is_broadcast:
                lines.append(("TO", "BROADCAST", config.COLOR_DIM))
            elif entry.to_id:
                dest_name = entry.to_id
                with self.mesh._lock:
                    node = self.mesh.nodes.get(entry.to_id)
                if node:
                    dest_name = node.long_name[:16].upper()
                lines.append(("TO", dest_name, config.COLOR_TEXT))

        else:
            # RX message
            lines.append(("", f"RX < {preview}", config.COLOR_BRIGHT))
            lines.append(("TIME", ts_str, config.COLOR_TEXT))

            # Sender
            sender = entry.from_name or entry.from_id or "UNKNOWN"
            if entry.from_id:
                sender_display = f"{sender[:12]} ({entry.from_id[-4:]})"
            else:
                sender_display = sender[:16]
            lines.append(("FROM", sender_display, config.COLOR_TEXT))

            # SNR
            if entry.snr is not None:
                lines.append(("SNR", f"{entry.snr:.1f} dB", config.COLOR_TEXT))

            # Hops
            if entry.hops is not None:
                lines.append(("HOPS", str(entry.hops), config.COLOR_TEXT))

            # Type
            room = room_code_from_conv(self.active_chat)
            if entry.is_broadcast and room:
                lines.append(("TYPE", f"ROOM {room}", config.COLOR_TEXT))
            elif entry.is_broadcast:
                lines.append(("TYPE", "BROADCAST", config.COLOR_DIM))
            else:
                lines.append(("TYPE", "DIRECT", config.COLOR_TEXT))

        # Add action buttons
        action_lines = []
        action_lines.append("CLOSE")
        if self._msg_info_has_resend:
            action_lines.append("RESEND")

        # Calculate popup height
        content_h = len(lines) * line_h + 8
        separator_h = 6
        actions_h = len(action_lines) * line_h + 4
        popup_h = content_h + separator_h + actions_h + 8

        # Center popup in chat area
        popup_x = (config.SCREEN_WIDTH - popup_w) // 2
        popup_y = config.CHAT_AREA_Y + 10

        # Background
        bg = pygame.Surface((popup_w, popup_h), pygame.SRCALPHA)
        bg.fill(_tc((10, 5, 0, 230)))
        self.screen.blit(bg, (popup_x, popup_y))
        pygame.draw.rect(self.screen, config.COLOR_DIM,
                         (popup_x, popup_y, popup_w, popup_h), 1)

        # Draw info lines
        y = popup_y + 4
        for label, value, color in lines:
            if label:
                label_surf = self.font_timestamp.render(f"{label}:", True, config.COLOR_DIM)
                self.screen.blit(label_surf, (popup_x + 8, y))
                val_surf = self.font_medium.render(value, True, color)
                self.screen.blit(val_surf, (popup_x + 70, y))
            else:
                # Header line (no label)
                val_surf = self.font_medium.render(value, True, color)
                self.screen.blit(val_surf, (popup_x + 8, y))
            y += line_h

        # Separator
        y += 2
        sep_x1 = popup_x + 8
        sep_x2 = popup_x + popup_w - 8
        pygame.draw.line(self.screen, config.COLOR_FAINT, (sep_x1, y), (sep_x2, y), 1)
        y += separator_h

        # Action buttons
        for i, action_label in enumerate(action_lines):
            is_sel = (i == self._msg_info_cursor)
            color = config.COLOR_HIGHLIGHT if is_sel else config.COLOR_DIM
            if is_sel:
                ind = self.font_label.render(">", True, color)
                self.screen.blit(ind, (popup_x + 8, y))
            surf = self.font_label.render(action_label, True, color)
            self.screen.blit(surf, (popup_x + 22, y))
            y += line_h

    def _handle_msg_info(self, event):
        """Handle input for message info popup."""
        num_actions = 2 if self._msg_info_has_resend else 1

        if event.key == pygame.K_UP:
            self._msg_info_cursor = (self._msg_info_cursor - 1) % num_actions
        elif event.key == pygame.K_DOWN:
            self._msg_info_cursor = (self._msg_info_cursor + 1) % num_actions
        elif event.key == pygame.K_RETURN:
            if self._msg_info_cursor == 0:
                # CLOSE
                self.screen_mode = MODE_MAIN
                self._msg_info_entry = None
                self.chat_area.exit_browse_mode()
                self.area_scroll_mode = False
            elif self._msg_info_cursor == 1 and self._msg_info_has_resend:
                # RESEND
                self._resend_from_popup()

        elif event.key == pygame.K_ESCAPE:
            self.screen_mode = MODE_MAIN
            self._msg_info_entry = None
            self.chat_area.exit_browse_mode()
            self.area_scroll_mode = False

        return None

    def _resend_from_popup(self):
        """Resend the failed message from the info popup."""
        entry = self._msg_info_entry
        if entry is None:
            return
        # Extract the original text (strip TX> prefix and [FAILED] suffix)
        raw_text = entry.text
        if raw_text.startswith("TX> "):
            raw_text = raw_text[4:]
        if raw_text.endswith(" [FAILED]"):
            raw_text = raw_text[:-9]

        # Close popup and return to main
        self.screen_mode = MODE_MAIN
        self.chat_area.exit_browse_mode()
        self.area_scroll_mode = False
        self._msg_info_entry = None

        # Send the message
        self._send_message(text=raw_text)

    # =========================================================================
    # INPUT
    # =========================================================================
    def handle_input(self, event):
        event = _remap_arrows(event, vertical=True)
        if event.type == pygame.KEYDOWN:
            return self._handle_key(event)
        elif event.type == pygame.KEYUP:
            # T9 long-press detection needs KEYUP events
            if self.screen_mode == MODE_T9:
                self.t9_keyboard.handle_keyup(event)
        return None

    def _handle_key(self, event):
        screen_map = {
            MODE_MESH: self.contact_panel,
            MODE_MESH_ACTION: self.contact_panel,
            MODE_MESH_SEARCH: self.contact_panel,
            MODE_MESH_ADD_ID: self.contact_panel,
            MODE_NODE_ID: self.node_id_screen,
            MODE_CFG: self.cfg_screen,
            MODE_CFG_EDIT: self.cfg_screen,
            MODE_PSK: self.psk_screen,
            MODE_ROOMS: self.rooms_screen,
            MODE_INVITE: self.invite_screen,
            MODE_T9: self.t9_keyboard,
        }

        if self.screen_mode == MODE_TALK and self.talk_box is not None:
            self.talk_box.handle_key(event)
            return None

        if (self.screen_mode == MODE_T9 and self.t9_ring is not None
                and self.t9_keyboard is self.t9_ring):
            ch = getattr(event, 'unicode', '') or ''
            if getattr(event, 'dial', False) and len(ch) == 1:
                self.t9_ring.type_char(ch)   # rotary dial digit (Jase, 2026-11-30)
                return None
            if (len(ch) == 1 and ch.isprintable() and ch != ' '
                    and event.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)
                    and not getattr(self.t9_ring, '_speech_busy', lambda: False)()):
                # a USB keyboard is being used: carry on in the keyboard box
                text = self.t9_ring.text_so_far()
                self.kb_entry.enter()
                self.t9_keyboard = self.kb_entry
                self.kb_entry.composed_text = text
                return self.kb_entry.handle_key(event)

        active_screen = screen_map.get(self.screen_mode)
        if active_screen:
            return active_screen.handle_key(event)

        if self.screen_mode == MODE_CONV_BROWSE:
            return self._handle_conv_browse(event)
        if self.screen_mode == MODE_CONV_ACTION:
            return self._handle_conv_action(event)
        if self.screen_mode == MODE_MSG_INFO:
            return self._handle_msg_info(event)
        if self.screen_mode == MODE_INVITE_RX:
            return self._handle_invite_rx(event)
        if self.screen_mode == MODE_MEMBERS:
            return self._handle_members(event)

        return self._handle_key_main(event)

    def _handle_key_main(self, event):
        if self.area_scroll_mode:
            if event.key == pygame.K_UP:
                self.chat_area.scroll_up()
            elif event.key == pygame.K_DOWN:
                self.chat_area.scroll_down()
            elif event.key == pygame.K_RETURN:
                # SELECT on a message opens info popup
                self._open_msg_info()
            elif event.key == pygame.K_ESCAPE:
                self.chat_area.exit_browse_mode()
                self.area_scroll_mode = False
            return None

        num_sel = self._num_selections()
        if self.current_selection >= num_sel:   # room / side panel just closed
            self.current_selection = BTN_KEY

        if event.key == pygame.K_UP:
            self._clear_area_selection()
            self.current_selection = (self.current_selection - 1) % num_sel
            self._update_selection_visuals()
        elif event.key == pygame.K_DOWN:
            self._clear_area_selection()
            self.current_selection = (self.current_selection + 1) % num_sel
            self._update_selection_visuals()
        elif event.key == pygame.K_RETURN:
            if self._is_members_selected():
                self._members_scroll = 0
                self.screen_mode = MODE_MEMBERS
            elif self.current_selection <= BTN_CFG:
                self._activate_button(self.current_selection)
            elif self._is_conv_menu_selected():
                self.conv_menu.focused = True
                self.conv_menu.highlighted = False
                self.conv_menu.selected_index = 0
                self.screen_mode = MODE_CONV_BROWSE
            elif self._is_chat_selected():
                if self.get_active_chat_messages():
                    self.chat_area.enter_browse_mode()
                    self.area_scroll_mode = True
        elif event.key == pygame.K_ESCAPE:
            return 'quit'
        return None

    def _clear_area_selection(self):
        self.chat_area.selected = False
        self.chat_area.exit_browse_mode()
        self.conv_menu.focused = False
        self.conv_menu.highlighted = False

    def _update_selection_visuals(self):
        if self._is_members_selected():
            self.menu.selected_button = -1
            self.chat_area.selected = False
            self.conv_menu.focused = False
            self.conv_menu.highlighted = False
            return
        if self.current_selection <= BTN_CFG:
            self.menu.selected_button = self.current_selection
            self.chat_area.selected = False
            self.conv_menu.focused = False
            self.conv_menu.highlighted = False
        elif self._is_conv_menu_selected():
            self.menu.selected_button = -1
            self.chat_area.selected = False
            self.conv_menu.focused = False
            self.conv_menu.highlighted = True
        elif self._is_chat_selected():
            self.menu.selected_button = -1
            self.chat_area.selected = True
            self.conv_menu.focused = False
            self.conv_menu.highlighted = False

    # ─── TALK: voice message without T9 (Jase, 2026-12-07) ──────────────────
    def _open_talk(self):
        if self.active_chat is None:
            return  # Need active conversation
        try:
            if self.talk_box is None:
                from atlas_mini.common.talk_box import TalkBox
                self.talk_box = TalkBox(self.screen, config, 'SEND')
            try:
                dest = self.get_active_chat_label() or "BROADCAST"
            except Exception:
                dest = "BROADCAST"
            self.talk_box.open(f"TALK TO: {dest}", self._talk_send, self._talk_edit,
                               self._talk_cancel)
            self.screen_mode = MODE_TALK
        except Exception as e:
            log.warning(f"TALK unavailable: {e}")

    def _talk_send(self, text):
        self.screen_mode = MODE_MAIN
        if text:
            self._send_message(text)

    def _talk_edit(self, text):
        """EDIT: the words go into the T9 ring (keyboard box with a keyboard)."""
        entry = self.kb_entry if (_keyboard_connected() or self.t9_ring is None) else self.t9_ring
        self.t9_keyboard = entry
        if entry is self.t9_ring:
            entry.enter(text + ' ' if text else '')
        else:
            entry.enter()
            entry.composed_text = text
        self.screen_mode = MODE_T9

    def _talk_cancel(self):
        self.screen_mode = MODE_MAIN

    def _activate_button(self, button):
        if button == BTN_TALK:
            self._open_talk()
            return
        if button == BTN_KEY:
            # Open T9 keyboard overlay
            if self.active_chat is None:
                return  # Need active conversation
            if self.t9_ring is not None:
                self.t9_keyboard = self.t9_ring
                # keyboard connected (USB / Bluetooth): straight to the
                # keyboard box, no T9 ring (Jase, 2026-12-05)
                if _keyboard_connected():
                    self.t9_keyboard = self.kb_entry
            self.t9_keyboard.enter()
            self.screen_mode = MODE_T9
        elif button == BTN_MESH:
            if not self.mesh.connected:
                return
            self._transition_to_fullscreen(MODE_MESH, self.contact_panel)
        elif button == BTN_CONV:
            self._toggle_conv_menu()
        elif button == BTN_CFG:
            self._transition_to_fullscreen(MODE_CFG, self.cfg_screen)

    # =========================================================================
    # CONV BROWSE / ACTION
    # =========================================================================
    def _handle_conv_browse(self, event):
        items = self.conv_menu.items
        total = len(items)
        if total == 0:
            self.screen_mode = MODE_MAIN
            self.conv_menu.focused = False
            return None

        if event.key == pygame.K_UP:
            self.conv_menu.selected_index = (self.conv_menu.selected_index - 1) % total
        elif event.key == pygame.K_DOWN:
            self.conv_menu.selected_index = (self.conv_menu.selected_index + 1) % total
        elif event.key == pygame.K_RETURN:
            sel = self.conv_menu.selected_index
            if sel < total:
                item = items[sel]
                if item.item_type == 'join_room':
                    if self.mesh.connected:
                        self.conv_menu.focused = False
                        self._transition_to_fullscreen(MODE_ROOMS, self.rooms_screen)
                    return None
                self.conv_action_cursor = 0
                self._room_leave_armed = False
                self._conv_action_is_broadcast = (item.item_type == 'broadcast')
                self.screen_mode = MODE_CONV_ACTION
                self.conv_menu.open_submenu()
        elif event.key == pygame.K_ESCAPE:
            self.screen_mode = MODE_MAIN
            self.conv_menu.focused = False
        return None

    def _handle_conv_action(self, event):
        is_bcast = getattr(self, '_conv_action_is_broadcast', False)
        num_actions = 3 if is_bcast else CONV_ACT_BACK   # BACK removed
        _items = self.conv_menu.items
        _sel = self.conv_menu.selected_index
        is_room = (not is_bcast and _sel < len(_items)
                   and getattr(_items[_sel], 'is_room', False))
        if is_room:
            num_actions = 4   # room: CHAT / INVITE / DEL CHAT / LEAVE

        if event.key == pygame.K_UP:
            self.conv_action_cursor = (self.conv_action_cursor - 1) % num_actions
            self._room_leave_armed = False
        elif event.key == pygame.K_DOWN:
            self.conv_action_cursor = (self.conv_action_cursor + 1) % num_actions
            self._room_leave_armed = False
        elif event.key == pygame.K_RETURN:
            items = self.conv_menu.items
            sel = self.conv_menu.selected_index
            if sel < len(items):
                item = items[sel]
                idx = self.conv_action_cursor

                if is_room:
                    code = room_code_from_conv(item.node_id)
                    if idx == 0:                      # CHAT
                        self.switch_chat(item.node_id)
                        self.screen_mode = MODE_MAIN
                        self.conv_menu.focused = False
                    elif idx == 1:                    # INVITE
                        self.conv_menu.focused = False
                        self.invite_screen.enter(code)
                        self._transition_to_fullscreen(MODE_INVITE, self.invite_screen)
                    elif idx == 2:                    # DEL CHAT
                        self.delete_chat_messages(item.node_id)
                        self.screen_mode = MODE_CONV_BROWSE
                    elif not getattr(self, '_room_leave_armed', False):
                        self._room_leave_armed = True # LEAVE: press again
                    else:
                        self._room_leave_armed = False
                        self._leave_room(code)
                        self.screen_mode = MODE_CONV_BROWSE
                    return None

                if is_bcast:
                    # Broadcast: CHAT=0, DELETE=1, CANCEL=2
                    if idx == 0:  # CHAT
                        self.switch_chat(CONV_BROADCAST)
                        self.screen_mode = MODE_MAIN
                        self.conv_menu.focused = False
                    elif idx == 1:  # DELETE (clear broadcast messages)
                        self.delete_conversation(CONV_BROADCAST)
                        self.screen_mode = MODE_CONV_BROWSE
                    elif idx == 2:  # CANCEL
                        self.switch_chat(None)
                        self.screen_mode = MODE_MAIN
                        self.conv_menu.focused = False
                        self.conv_menu.highlighted = False
                        self.current_selection = BTN_MESH
                        self._update_selection_visuals()
                else:
                    # Conversation: CHAT=0, DELETE=1, PIN=2, BACK=3
                    if idx == CONV_ACT_CHAT:
                        if item.node_id:
                            self.switch_chat(item.node_id)
                        self.screen_mode = MODE_MAIN
                        self.conv_menu.focused = False
                    elif idx == CONV_ACT_DEL_CHAT:
                        if item.node_id:
                            self.delete_chat_messages(item.node_id)
                        self._build_conv_menu_items()
                        self.screen_mode = MODE_CONV_BROWSE
                    elif idx == CONV_ACT_DELETE:
                        if item.node_id:
                            self.delete_conversation(item.node_id)
                        self._build_conv_menu_items()
                        self.screen_mode = MODE_CONV_BROWSE
                    elif idx == CONV_ACT_PIN:
                        if item.node_id:
                            self.toggle_conv_pin(item.node_id)
                        self._build_conv_menu_items()
                        self.screen_mode = MODE_CONV_BROWSE
                    elif idx == CONV_ACT_BACK:
                        self.screen_mode = MODE_CONV_BROWSE
        elif event.key == pygame.K_ESCAPE:
            self.screen_mode = MODE_CONV_BROWSE
        return None

    # =========================================================================
    # ROOM INVITES (Jase, 2026-12-07)
    # =========================================================================
    # ---- top boxes for a room: [ROOM 1234][STATUS][MEMBERS] (Jase) ----
    def _draw_room_boxes(self):
        code = self._room_code()
        sb = self.status_box
        h = sb.height
        y = sb.y
        left = sb.x - sb.width // 2
        right = sb.x + sb.width // 2
        room_w, mem_w = 112, 96
        line = config.COLOR_BRIGHT if sb.active else config.COLOR_DIM
        # ROOM box (left, shares the status box's edge)
        rr = pygame.Rect(left - room_w, y - 3, room_w + 1, h + 6)
        pygame.draw.rect(self.screen, config.COLOR_BG, rr)
        pygame.draw.rect(self.screen, config.COLOR_TEXT, rr, 1)
        surf = self.font_value.render(f"ROOM {code}", True, config.COLOR_HIGHLIGHT)
        self.screen.blit(surf, surf.get_rect(center=rr.center))
        # MEMBERS box (right), selectable with the knob
        sel = self._is_members_selected()
        mr = pygame.Rect(right - 1, y, mem_w, h)
        n = len(self.mesh.room_member_list(code)) + 1   # + this unit
        if sel:
            pulse = 0.85 + 0.15 * math.sin(self.pulse_time * 2.5)
            col = tuple(int(c * pulse) for c in config.COLOR_HIGHLIGHT)
        else:
            col = config.COLOR_DIM
        pygame.draw.rect(self.screen, col, mr, 2 if sel else 1)
        surf = self.font_label.render(f"MEMBERS {n}", True, col)
        self.screen.blit(surf, surf.get_rect(center=mr.center))
        # re-draw the status box outline on top so the joins look clean
        pygame.draw.rect(self.screen, line, (left, y, sb.width, h), 1)

    def _draw_members(self):
        code = self._room_code()
        if not code:
            self.screen_mode = MODE_MAIN
            return
        members = self.mesh.room_member_list(code)
        rows = [(self.mesh.device_short_name or "ME", "THIS ATLAS", "YOU")]
        now = time.time()
        for nid, short, long_, ts in members:
            secs = int(now - ts)
            age = (f"{secs}s" if secs < 60 else f"{secs // 60}m" if secs < 3600
                   else f"{secs // 3600}h" if secs < 86400 else f"{secs // 86400}d")
            rows.append((short[:4], long_[:14], age))
        visible = 6
        scroll = max(0, min(getattr(self, '_members_scroll', 0), len(rows) - visible))
        shown = rows[scroll:scroll + visible]
        w, row_h = 280, 20
        h = 44 + len(shown) * row_h + 26
        x = (config.SCREEN_WIDTH - w) // 2
        y = config.CHAT_AREA_Y + 14
        bg = pygame.Surface((w, h), pygame.SRCALPHA)
        bg.fill(_tc((10, 5, 0, 235)))
        self.screen.blit(bg, (x, y))
        pygame.draw.rect(self.screen, config.COLOR_DIM, (x, y, w, h), 1)
        draw_text_centered(self.screen, f"ROOM {code} MEMBERS", y + 14,
                           self.font_label, config.COLOR_BRIGHT)
        draw_text_centered(self.screen, "ATLAS UNITS SEEN IN THIS ROOM", y + 30,
                           self.font_small, config.COLOR_FAINT)
        yy = y + 44
        for short, long_, age in shown:
            c = config.COLOR_TEXT
            self.screen.blit(self.font_label.render(short, True, c), (x + 14, yy))
            self.screen.blit(self.font_label.render(long_, True, config.COLOR_DIM), (x + 70, yy))
            a = self.font_label.render(age, True, config.COLOR_FAINT)
            self.screen.blit(a, (x + w - 14 - a.get_width(), yy))
            yy += row_h
        if len(rows) > visible:
            more = f"{scroll + 1}-{scroll + len(shown)} OF {len(rows)}"
            draw_text_centered(self.screen, more, y + h - 14, self.font_small, config.COLOR_FAINT)
        else:
            draw_text_centered(self.screen, "PRESS TO CLOSE", y + h - 14,
                               self.font_small, config.COLOR_FAINT)

    def _handle_members(self, event):
        if event.key == pygame.K_UP:
            self._members_scroll = max(0, getattr(self, '_members_scroll', 0) - 1)
        elif event.key == pygame.K_DOWN:
            self._members_scroll = getattr(self, '_members_scroll', 0) + 1
        elif event.key in (pygame.K_RETURN, pygame.K_ESCAPE):
            self.screen_mode = MODE_MAIN
        return None

    def flash_status(self, text, seconds=2.5):
        """Show a short result in the status box."""
        self.send_result_text = text
        self.send_result_duration = seconds
        self.send_state = SEND_RESULT
        self.send_result_time = time.time()

    def _draw_invite_rx(self):
        if not self.mesh.pending_invites:
            self.screen_mode = MODE_MAIN
            return
        inv = self.mesh.pending_invites[0]
        w, h = 280, 112
        x = (config.SCREEN_WIDTH - w) // 2
        y = config.CHAT_AREA_Y + 40
        bg = pygame.Surface((w, h), pygame.SRCALPHA)
        bg.fill(_tc((10, 5, 0, 235)))
        self.screen.blit(bg, (x, y))
        pulse = 0.75 + 0.25 * math.sin(self.pulse_time * 3)
        edge = tuple(int(c * pulse) for c in config.COLOR_BRIGHT)
        pygame.draw.rect(self.screen, edge, (x, y, w, h), 2)
        draw_text_centered(self.screen, "ROOM INVITE", y + 16,
                           self.font_label, config.COLOR_BRIGHT)
        draw_text_centered(self.screen, f"{inv['from_name']} INVITES YOU TO",
                           y + 40, self.font_medium, config.COLOR_TEXT)
        draw_text_centered(self.screen, f"ROOM {inv['code']}", y + 60,
                           self.font_medium, config.COLOR_HIGHLIGHT)
        for k, label in enumerate(("JOIN", "IGNORE")):
            bw = 80
            bx = config.SCREEN_CENTER_X - bw - 8 + k * (bw + 16)
            by = y + h - 32
            sel = (k == self._invite_rx_cursor)
            color = config.COLOR_HIGHLIGHT if sel else config.COLOR_DIM
            pygame.draw.rect(self.screen, color, (bx, by, bw, 24), 2 if sel else 1)
            surf = self.font_label.render(label, True, color)
            self.screen.blit(surf, surf.get_rect(center=(bx + bw // 2, by + 12)))

    def _handle_invite_rx(self, event):
        if not self.mesh.pending_invites:
            self.screen_mode = MODE_MAIN
            return None
        if event.key in (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT):
            self._invite_rx_cursor = 1 - self._invite_rx_cursor
        elif event.key == pygame.K_ESCAPE:
            self.mesh.pending_invites.pop(0)
            self.screen_mode = MODE_MAIN
        elif event.key == pygame.K_RETURN:
            inv = self.mesh.pending_invites.pop(0)
            self.screen_mode = MODE_MAIN
            if self._invite_rx_cursor == 0:
                self._join_from_invite(inv['code'])
        return None

    def _join_from_invite(self, code):
        if self.mesh.room_index(code) is not None:
            self.switch_chat(room_conv_id(code))
            return
        self.flash_status(f"JOINING ROOM {code}...", 30)

        def work():
            result = self.mesh.join_room(code)
            if result in ('ok', 'already'):
                self.switch_chat(room_conv_id(code))
                self.flash_status(f"JOINED ROOM {code}")
            elif result == 'full':
                self.flash_status("ROOMS FULL (MAX 7)")
            else:
                self.flash_status("JOIN FAILED")

        threading.Thread(target=work, daemon=True).start()

    def _leave_room(self, code):
        """Leave a chat room (radio write runs in a thread; the status box
        shows LEAVING... then the result). Its history stays in the DB."""
        if not code or self.send_state != SEND_IDLE:
            return
        if self.active_chat == room_conv_id(code):
            self.switch_chat(None)
        self.send_state = SEND_SENDING
        self.send_result_text = ""
        self._leaving_room = code

        def work():
            ok = self.mesh.leave_room(code)
            self.send_result_text = f"LEFT ROOM {code}" if ok else "LEAVE FAILED"
            self._leaving_room = None
            self.send_state = SEND_RESULT
            self.send_result_time = time.time()

        threading.Thread(target=work, daemon=True).start()

    # =========================================================================
    # SEND
    # =========================================================================
    def _send_message(self, text=None):
        """Send a message. If no text, resend the last one."""
        if text is None:
            if self.last_sent_text and self.send_state == SEND_IDLE:
                text = self.last_sent_text
            else:
                return

        if not self.mesh.connected:
            return
        if self.active_chat is None:
            return
        if self.send_state != SEND_IDLE:
            return

        self.composed_text = text
        self.last_sent_text = text
        self.send_state = SEND_SENDING
        self.send_result_duration = 2.0

        # Create pending message entry immediately
        is_broadcast = (self.mesh.dest_node_id is None)
        display_text = f"TX> {text}"
        conv_id = self.active_chat
        room = room_code_from_conv(conv_id)
        if room and self.mesh.room_index(room) is None:
            return   # room was left

        sent_at = datetime.now()   # same stamp in memory + DB, so the
                                   # delivery result updates the saved row
        pending_entry = MessageEntry(
            display_text, sent_at,
            direction='tx',
            delivery=DELIVERY_PENDING,
            from_id=self.mesh.my_node_id or '',
            from_name=self.mesh.device_long_name,
            to_id=self.mesh.dest_node_id or '^all',
            is_broadcast=is_broadcast,
            pending_ack=not is_broadcast,  # Only DMs await ACK
        )
        self._add_to_conversation(conv_id, pending_entry)

        # Save to DB as pending
        tx_msg = MeshMessage(
            text=text,
            from_id=self.mesh.my_node_id or '',
            from_name=self.mesh.device_long_name,
            to_id=self.mesh.dest_node_id or '^all',
            is_broadcast=is_broadcast,
            delivery=DELIVERY_PENDING,
            direction='tx',
            room=room,
            timestamp=sent_at,
        )
        self._save_message('tx', display_text, tx_msg)

        self.mesh.send_text(text)

        def _wait_send():
            while self.mesh.is_sending:
                time.sleep(0.05)

            result = self.mesh.last_send_result

            # Update the pending entry in-place
            pending_entry.pending_ack = False

            if result == DELIVERY_DELIVERED:
                pending_entry.delivery = DELIVERY_DELIVERED
                pending_entry.hops = self.mesh._ack_hops
                self.send_result_text = "DELIVERED"
            elif result == DELIVERY_FAILED:
                pending_entry.delivery = DELIVERY_FAILED
                pending_entry.text = f"TX> {text} [FAILED]"
                self.send_result_text = "NO ACK"
            elif result == DELIVERY_SENT:
                pending_entry.delivery = DELIVERY_SENT
                # no "BROADCAST SENT" / "ROOM SENT" notice: superfluous (Jase)
                self.send_result_text = ""
            else:
                pending_entry.delivery = DELIVERY_SENT
                self.send_result_text = "SENT"

            # Update DB record
            self._update_message_delivery(
                pending_entry,
                pending_entry.delivery,
                new_text=pending_entry.text
            )

            self.composed_text = ""

            if self.send_result_text:
                self.send_state = SEND_RESULT
                self.send_result_time = time.time()
            else:
                self.send_state = SEND_IDLE

            # Invalidate chat display
            self.chat_area.invalidate_cache()

        thread = threading.Thread(target=_wait_send, daemon=True)
        thread.start()

    def _conv_unread_blink(self):
        """Side menu hidden + unseen messages: the CONV button blinks
        (Jase, 2026-12-07)."""
        if self.conv_menu_visible or not any(self.unread.values()):
            return False
        return int(time.time() * 2) % 2 == 0

    def _cleanup(self):
        # unseen messages stay unseen: hand the counts back so the side
        # menu still flashes them next time COMM opens (Jase, 2026-12-07)
        if self.shared_state is not None:
            left = self.shared_state.get('lora_unread_convs', {}) or {}
            for cid, n in self.unread.items():
                if n:
                    left[cid] = left.get(cid, 0) + n
            self.shared_state['lora_unread_convs'] = left
        try:   # speech-to-text: stop recording, free the recognizer's memory
            if self.talk_box is not None:
                self.talk_box.close()
            for entry in (self.t9_ring, self.kb_entry):
                if entry is not None and hasattr(entry, 'cancel_speech'):
                    entry.cancel_speech()
            from atlas_mini.common import speech as _speech
            _speech.release('comm')
        except Exception:
            pass
        self._save_lora_config()
        if self._db:
            try:
                self._db.close()
            except Exception:
                pass
        # run_in_background=True (default) means keep mesh alive for background service
        # run_in_background=False means disconnect on exit
        if self.run_in_background and self.shared_state is not None:
            pass  # Don't disconnect — comm_wrapper will handle handoff
        else:
            self.mesh.disconnect()

    # =========================================================================
    # MAIN LOOP
    # =========================================================================
    def run(self):
        running = True
        while running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self._quit_app = True
                    running = False
                else:
                    result = self.handle_input(event)
                    if result == 'quit':
                        running = False

            self.mesh.poll()
            try:  # LOCK SCREEN (Jase, 2026-11-30)
                from ..common import lock_screen as _lock
                if _lock.due():
                    running = False
            except Exception:
                pass
            self.draw()
            ring_open = self.screen_mode == MODE_T9 and self.t9_keyboard is self.t9_ring
            self.clock.tick(_t9_ring.FAST_FPS if ring_open else config.FPS)

        self._cleanup()
        if self._owns_display:
            pygame.quit()
