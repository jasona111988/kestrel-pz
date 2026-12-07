"""
Shared constants for LoRa terminal screens.

  - Conv menu: 7 cells (1 frozen BROADCAST + 6 scrollable)
  - Mesh menu: SEARCH / ADD ID / ACTIVE / BACK
  - Conv actions: CHAT/DELETE/PIN/BACK
  - CFG: 13 items (identity + region + radio config + T9 speed + utilities)

v4: BTN_ID → BTN_MAP for SAT NAV map integration.
    CFG absorbs identity screen (LONG NAME, SHORT NAME).
    Added MODE_CFG_EDIT.
v5: Added CFG_ITEM_REGION and CFG_ITEM_REBOOT. CFG_NUM_ITEMS = 12.
v6: Added CFG_ITEM_T9_SPEED. CFG_NUM_ITEMS = 13.
v7: Added MODE_MSG_INFO for message detail popup.
mini: MAP button and MODE_MAP removed (no GPS / map in Atlas Mini).
      Buttons renumbered: CFG=4, CONV_MENU=5, CHAT=6.
v8: Talk popup redesigned with curved menu (7 buttons), text editing,
    sentence/char browsing, punctuation multi-tap, Up/Lo caps toggle.
    T9 sectors reordered: numbers 1-0 continuous, actions grouped.
"""

# Screen modes
MODE_MAIN = 'main'
MODE_MESH = 'mesh'
MODE_MESH_ACTION = 'mesh_action'
MODE_MESH_SEARCH = 'mesh_search'
MODE_MESH_ADD_ID = 'mesh_add_id'
MODE_NODE_ID = 'node_id'
MODE_CFG = 'cfg'
MODE_CFG_EDIT = 'cfg_edit'
MODE_PSK = 'psk'
MODE_CONV_BROWSE = 'conv_browse'
MODE_CONV_ACTION = 'conv_action'
MODE_T9 = 't9'
MODE_MSG_INFO = 'msg_info'
MODE_ROOMS = 'rooms'           # chat rooms (Jase, 2026-12-07)
MODE_INVITE = 'invite'         # pick Atlas units to invite to a room
MODE_INVITE_RX = 'invite_rx'   # an invite arrived: JOIN / IGNORE
MODE_MEMBERS = 'members'       # who is in the open room
MODE_TALK = 'talk'             # TALK: voice message without T9 (common/talk_box.py)

# Menu button indices (bottom curved menu — 5 buttons). TALK is back
# (speech-to-text, Jase 2026-12-07): it opens the message ring already
# listening (common/speech.py). Was 4 buttons KEY/MESH/CONV/CFG.
BTN_TALK = 0
BTN_KEY = 1
BTN_MESH = 2
BTN_CONV = 3
BTN_CFG = 4

# Extended focusable areas
BTN_CONV_MENU = 5
BTN_AREA_CHAT = 6
NUM_SELECTIONS_BASE = 6   # Without conv menu (5 buttons + chat at slot 5)
NUM_SELECTIONS_CONV = 7   # With conv menu (5 buttons + conv_menu + chat)

# Send states
SEND_IDLE = 'idle'
SEND_SENDING = 'sending'
SEND_RESULT = 'result'

# Conv menu: 7 cells, 1 frozen (BROADCAST) + 6 scrollable
CONV_TOTAL_CELLS = 7
CONV_FROZEN_CELLS = 1
CONV_SCROLL_CELLS = 6
CONV_CELL_BROADCAST = 0
CONV_CELL_FIRST_CONV = 1

# Conv action submenu: CHAT / DELETE / PIN / BACK
CONV_ACT_CHAT = 0
CONV_ACT_DEL_CHAT = 1
CONV_ACT_DELETE = 2
CONV_ACT_PIN = 3
CONV_ACT_BACK = 4
CONV_NUM_ACTIONS = 5

# MESH directory action submenu (on a contact)
MESH_ACT_CHAT = 0
MESH_ACT_PIN = 1
MESH_ACT_CANCEL = 2

# MESH base menu: SEARCH / ADD ID / ACTIVE / BACK
MESH_MENU_SEARCH = 0
MESH_MENU_MANUAL = 1
MESH_MENU_ACTIVE = 2
MESH_MENU_BACK = 3
MESH_MENU_COUNT = 3   # BACK removed (Jase, 2026-12-02); MESH_MENU_BACK kept unreachable

# Broadcast conversation ID
CONV_BROADCAST = '^broadcast'

# Search characters (PSK-style slot entry)
SEARCH_CHARS = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
SEARCH_MAX_CHARS = 12

# CFG screen item indices (identity + region + radio config + T9 + utilities)
CFG_ITEM_LONG_NAME = 0
CFG_ITEM_SHORT_NAME = 1
CFG_ITEM_REGION = 2
CFG_ITEM_CHANNEL = 3
CFG_ITEM_RELAY = 4
CFG_ITEM_POWER = 5
CFG_ITEM_PRESET = 6
CFG_ITEM_ROLE = 7
CFG_ITEM_T9_SPEED = 8
CFG_ITEM_DEL_CHATS = 9
CFG_ITEM_REBOOT = 10
CFG_ITEM_BACKGROUND = 11
CFG_ITEM_BACK = 12
CFG_NUM_ITEMS = 13
# Chat rooms are joined / left from the CONV side panel (+ROOM, LEAVE),
# not CFG (Jase, 2026-12-07)

# T9 commit speed options (seconds)
T9_SPEED_OPTIONS = [0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.5, 2.0]
T9_SPEED_DEFAULT = 0.8

# T9 caps states
CAPS_OFF = 0
CAPS_SHIFT = 1    # One-shot uppercase, reverts after one char
CAPS_LOCK = 2     # Stays uppercase until disengaged
