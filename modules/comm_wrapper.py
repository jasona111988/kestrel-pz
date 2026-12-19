"""
COMM Module Wrapper for ATLAS Launcher
Launches the COMM Terminal (LoRa mesh chat) as a blocking module.
Passes shared_state for background mesh service.

v3: Mesh auto-starts on launcher boot. This wrapper hands the existing
    mesh_service to the LoRa terminal. On exit, respects DISCONNECT ON EXIT
    setting (inverted run_in_background flag).
"""
import os
import sqlite3
import logging


log = logging.getLogger(__name__)

# Path to COMM terminal's chat history DB (for background message saving)
_COMM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'comm_terminal')
_DATA_DIR = os.path.join(_COMM_DIR, 'data')
_CHAT_DB = os.path.join(_DATA_DIR, 'chat_history.db')


def _make_bg_callback(shared_state):
    """Create a background message callback for when LoRa terminal is not active.
    Increments unread count and saves message to SQLite with conversation_id.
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


def run_comm(screen, shared_state=None):
    """
    Launch the COMM (LoRa mesh) terminal. Blocks until the user presses back.
    shared_state: dict from launcher's state manager (or None in standalone)

    Returns True if the whole app should quit (window closed), else False.
    """
    from ..comm_terminal.lora_terminal import LoRaTerminal

    # Reuse the background mesh service (auto-started by launcher) if present
    existing_mesh = None
    if shared_state and shared_state.get('mesh_service'):
        existing_mesh = shared_state['mesh_service']
        # Clear the background callback - terminal takes over
        existing_mesh.on_message = None

    # Reset unread count when entering terminal
    if shared_state:
        shared_state['lora_unread'] = 0

    app = LoRaTerminal(
        screen=screen,
        shared_state=shared_state,
        mesh=existing_mesh
    )
    app.run()

    # After terminal exits: handle disconnect on exit
    # run_in_background=True (default) means KEEP running (DISCONNECT ON EXIT=OFF)
    # run_in_background=False means DISCONNECT (DISCONNECT ON EXIT=ON)
    if shared_state:
        if getattr(app, 'run_in_background', True):
            shared_state['mesh_service'] = app.mesh
            app.mesh.on_message = _make_bg_callback(shared_state)
            log.info("LoRa mesh continuing in background")
        else:
            try:
                app.mesh.disconnect()
            except Exception:
                pass
            shared_state['mesh_service'] = None
            log.info("LoRa mesh disconnected on exit")

    return getattr(app, '_quit_app', False)
