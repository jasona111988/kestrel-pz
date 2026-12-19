"""
ATLAS Launcher State Manager
Handles screen transitions, shared state, and module lifecycle.
Adapted from ATLAS GPS state_manager.py

v3: Auto-starts Meshtastic mesh service on launcher boot.
    The radio connects immediately and begins receiving messages,
    incrementing lora_unread and saving to SQLite in the background.
mini: GPS / SAT NAV shared state and node-position polling removed.
"""
import json
import time
import logging
import os
import sqlite3
import pygame
from .common import config
from .screens import MainMenuScreen, SettingsScreen, ModulePlaceholderScreen
from .screens.crt_transition import CRTTransition

log = logging.getLogger(__name__)

# Paths to COMM terminal data (for background mesh service)
_COMM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'comm_terminal')
_DATA_DIR = os.path.join(_COMM_DIR, 'data')
_CHAT_DB = os.path.join(_DATA_DIR, 'chat_history.db')
_LORA_CONFIG = os.path.join(_DATA_DIR, 'lora_config.json')


def _make_bg_callback(shared_state):
    """Create a background message callback for when LoRa terminal is not active.
    Increments unread count and saves message to SQLite.
    """
    def _on_bg_message(msg):
        # Increment unread counter
        shared_state['lora_unread'] = shared_state.get('lora_unread', 0) + 1
        try:
            from atlas_mini.common import notify
            notify.play('lora')
        except Exception:
            pass

        # Track per-conversation unread for conv menu pulse
        is_broadcast = getattr(msg, 'is_broadcast', False)
        from_id = getattr(msg, 'from_id', '')
        room = getattr(msg, 'room', None)
        if is_broadcast and room:
            conv_id = '^room:' + room       # chat room (Jase, 2026-12-07)
        elif is_broadcast:
            conv_id = '^broadcast'
        elif from_id:
            conv_id = from_id
        else:
            conv_id = '^broadcast'

        unread_convs = shared_state.get('lora_unread_convs', {})
        unread_convs[conv_id] = unread_convs.get(conv_id, 0) + 1
        shared_state['lora_unread_convs'] = unread_convs

        # Save to SQLite (same DB the terminal uses)
        try:
            os.makedirs(_DATA_DIR, exist_ok=True)
            conn = sqlite3.connect(_CHAT_DB)
            c = conn.cursor()
            c.execute('''CREATE TABLE IF NOT EXISTS messages (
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
            )''')
            from datetime import datetime
            display_text = msg.get_display_str() if hasattr(msg, 'get_display_str') else str(msg)

            c.execute(
                '''INSERT INTO messages
                   (direction, display_text, from_id, from_name, to_id,
                    delivery, timestamp, is_broadcast, conversation_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                ('rx', display_text,
                 from_id,
                 getattr(msg, 'from_name', ''),
                 getattr(msg, 'to_id', ''),
                 '',
                 datetime.now().isoformat(),
                 1 if is_broadcast else 0,
                 conv_id)
            )
            conn.commit()
            conn.close()
        except Exception as e:
            log.error(f"Background message save failed: {e}")

    return _on_bg_message


class LauncherStateManager:
    """Manages launcher screens, module handoff, and shared state"""

    def __init__(self, screen, master_settings):
        self.screen = screen
        self.master_settings = master_settings

        # CRT transition
        self.transition = CRTTransition(screen)
        self.pending_state = None
        self.pending_data = None

        # Shared state bus - all modules can read/write
        self.shared_state = {
            # Master settings reference
            'master_settings': master_settings,

            # Active module tracking
            'active_module': None,

            # LoRa background service
            # Auto-started on launcher boot. LoRa terminal takes over when active.
            'mesh_service': None,

            # Unread LoRa message count (incremented by background callback,
            # reset to 0 when user enters LoRa terminal)
            'lora_unread': 0,

            # Per-conversation unread counts (background callback populates,
            # terminal reads on startup to restore conv menu pulse state)
            'lora_unread_convs': {},
        }

        # Screen instances
        self.screens = {}
        self.current_state = config.STATE_MAIN_MENU

        # Create initial screen
        self._create_screen(self.current_state)

        # Auto-start Meshtastic mesh service
        self._start_background_mesh()

        # ComRad: inbox poller, ON AIR heartbeat and offline outbox run in the
        # background whenever Atlas is on (Jase, 2026-12-17)
        self._start_background_comrad()

    def _start_background_comrad(self):
        import threading

        def work():
            try:
                from .comrad.service import Service
                svc = Service()

                def changed(svc=svc):
                    try:
                        self.shared_state['comrad_unread'] = svc.unread()
                    except Exception:
                        pass
                svc.on_change = changed
                self.shared_state['comrad_service'] = svc
                svc.start()
                changed()
                log.info("ComRad service started")
            except Exception as e:
                log.warning(f"ComRad service not started: {e}")
        threading.Thread(target=work, daemon=True).start()

    # =========================================================================
    # BACKGROUND MESH AUTO-START
    # =========================================================================
    def _start_background_mesh(self):
        """Start Meshtastic mesh service on launcher boot.
        Loads saved radio config and connects to the device.
        Messages are saved to SQLite and unread count is tracked.
        """
        try:
            from .comm_terminal.lora import MeshtasticInterface
        except ImportError:
            log.warning("Could not import MeshtasticInterface, skipping auto-start")
            return

        log.info("Auto-starting Meshtastic mesh service...")

        mesh = MeshtasticInterface()

        # Load saved radio config to apply correct settings
        self._apply_saved_config(mesh)

        # Wire up background message callback
        mesh.on_message = _make_bg_callback(self.shared_state)

        # Store in shared state before connect (poll needs it)
        self.shared_state['mesh_service'] = mesh

        # Connect asynchronously (thread)
        def _on_connected(success):
            if success:
                log.info("Background mesh service connected")
            else:
                log.warning("Background mesh service failed to connect (stub mode)")

        mesh.connect(callback=_on_connected)

    def _apply_saved_config(self, mesh):
        """Load lora_config.json and apply saved settings to mesh interface"""
        if not os.path.exists(_LORA_CONFIG):
            return
        try:
            with open(_LORA_CONFIG, 'r') as f:
                saved = json.load(f)
            if 'hop_limit' in saved:
                mesh.hop_limit = saved['hop_limit']
            if 'tx_power' in saved:
                mesh.tx_power = saved['tx_power']
            if 'modem_preset' in saved:
                mesh.modem_preset = saved['modem_preset']
            if 'device_role' in saved:
                mesh.device_role = saved['device_role']
            if 'region' in saved:
                mesh.region = saved['region']
            if 'channel_mode' in saved:
                mesh.channel_mode = saved['channel_mode']
            if 'channel_name' in saved:
                mesh.channel_name = saved['channel_name']
            if 'device_long_name' in saved:
                mesh.device_long_name = saved['device_long_name']
            if 'device_short_name' in saved:
                mesh.device_short_name = saved['device_short_name']
            log.info("Applied saved radio config to background mesh")
        except Exception as e:
            log.error(f"Error loading saved LoRa config: {e}")

    # =========================================================================
    # SCREEN MANAGEMENT
    # =========================================================================
    def _create_screen(self, state, data=None):
        """Create or recreate a screen for the given state"""
        if state == config.STATE_MAIN_MENU:
            self.screens[state] = MainMenuScreen(self.screen, self.master_settings)

        elif state == config.STATE_SETTINGS:
            self.screens[state] = SettingsScreen(self.screen, self.master_settings)
            # Settings > UPDATE checks the mesh radio isn't mid-send
            self.screens[state].shared_state = self.shared_state

        elif state in (config.STATE_MODULE_SSTV, config.STATE_MODULE_COMM,
                       config.STATE_MODULE_RADIO, config.STATE_MODULE_TELETYPE,
                       config.STATE_MODULE_NAV, config.STATE_MODULE_COMRAD):
            # Placeholder shown during CRT transition before module launches
            self.screens[state] = ModulePlaceholderScreen(
                self.screen, state, self.master_settings
            )

        else:
            print(f"Warning: Unknown state '{state}'")
            return

        # Pass shared state if screen supports it
        screen_obj = self.screens[state]
        if hasattr(screen_obj, 'set_shared_data'):
            screen_obj.set_shared_data(self.shared_state)

    def get_current_screen(self):
        """Get current screen instance"""
        if self.current_state not in self.screens:
            self._create_screen(self.current_state)
        return self.screens.get(self.current_state)

    def handle_rotary(self, direction):
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen:
            screen.handle_rotary(direction)

    def handle_select(self):
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen:
            screen.handle_select()

    def handle_hold(self):
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen and hasattr(screen, 'handle_hold'):
            screen.handle_hold()

    def handle_back(self):
        if self.transition.active:
            return
        screen = self.get_current_screen()
        if screen:
            screen.handle_back()

    def update(self, dt):
        """Update current screen and handle transitions"""
        if self.transition.active:
            self.transition.update()
            return

        screen = self.get_current_screen()
        if screen:
            screen.update(dt)

            # Check if screen wants to transition
            if screen.next_state is not None:
                target = screen.next_state
                data = screen.transition_data
                screen.next_state = None
                screen.transition_data = {}

                if target == '__quit__':
                    return '__quit__'

                self._transition_to(target, data)

        return None

    def _transition_to(self, new_state, data=None):
        """Start CRT transition to a new screen"""
        # Handle settings updates
        if data and data.get('_settings_updated'):
            new_settings = data.get('_new_settings', {})
            self.master_settings.update(new_settings)
            self.shared_state['master_settings'] = self.master_settings

        # Capture current screen
        pre_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        current_screen = self.get_current_screen()
        if current_screen:
            current_screen.render()
            pre_surface.blit(self.screen, (0, 0))

        self.pending_state = new_state

        # Create new screen and capture it
        self._create_screen(new_state, data)
        post_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        new_screen = self.screens.get(new_state)
        if new_screen:
            new_screen.render()
            post_surface.blit(self.screen, (0, 0))

        # Get transition mode
        mode = self.master_settings.get('transition_effect', 'on')

        # Start transition
        self.transition.start(pre_surface, post_surface, mode, self._on_transition_complete)

    def _on_transition_complete(self):
        """Called when transition finishes"""
        if self.pending_state is not None:
            self.current_state = self.pending_state
            self.pending_state = None

    def return_from_module(self, module_surface):
        """Return to main menu after a module exits, with CRT transition"""
        self.current_state = config.STATE_MAIN_MENU
        self._create_screen(config.STATE_MAIN_MENU)

        # Render main menu to get the post-transition surface
        post_surface = pygame.Surface((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
        new_screen = self.screens.get(config.STATE_MAIN_MENU)
        if new_screen:
            new_screen.render()
            post_surface.blit(self.screen, (0, 0))

        mode = self.master_settings.get('transition_effect', 'on')
        self.transition.start(module_surface, post_surface, mode)

    def poll_background_services(self):
        """Poll background services each frame (called from main loop).
        Currently handles the LoRa mesh radio when running in background mode.
        """
        mesh = self.shared_state.get('mesh_service')
        if mesh is not None:
            try:
                mesh.poll()
            except Exception:
                # If mesh dies in background, clean up gracefully
                self.shared_state['mesh_service'] = None

    def cleanup(self):
        """Clean up all background services on shutdown"""
        mesh = self.shared_state.get('mesh_service')
        if mesh is not None:
            try:
                mesh.disconnect()
            except Exception:
                pass
            self.shared_state['mesh_service'] = None

    def render(self):
        """Render current screen or transition"""
        if self.transition.active:
            self.transition.render()
        else:
            screen = self.get_current_screen()
            if screen:
                screen.render()
