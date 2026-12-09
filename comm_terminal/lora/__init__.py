"""
Meshtastic Interface for ATLAS LoRa Terminal
Wraps the Meshtastic Python API for serial communication with Heltec V3

Real mode: Uses meshtastic pip package over serial UART
Stub mode: Fake nodes/messages for UI development without hardware

v4: Startup sync guard prevents _on_receive from overwriting firmware
    lastHeard timestamps during initial nodeDB dump. MeshNode extended
    with hops_away. Future timestamp clamping (clock skew protection).
v5: Real ACK detection via ROUTING_APP packets. Captures requestId from
    sendText(), matches against incoming routing packets with threading
    Event for efficient blocking. Returns hop count from ACK packets.
    MeshMessage extended with hops, snr, direction fields.
"""

import hashlib
import threading
import time
import logging
import secrets
from datetime import datetime, timedelta

try:
    from .. import config
except ImportError:
    import config

# Check for meshtastic package
try:
    import meshtastic
    import meshtastic.serial_interface
    from pubsub import pub
    HAS_MESHTASTIC = True
except ImportError:
    HAS_MESHTASTIC = False

log = logging.getLogger("lora")

# Delivery status constants
DELIVERY_PENDING = 'pending'
DELIVERY_SENT = 'sent'          # Broadcast sent (no ACK expected)
DELIVERY_DELIVERED = 'delivered' # ACK received from destination
DELIVERY_FAILED = 'failed'      # No ACK within timeout

# Modem presets (display name -> meshtastic config enum)
MODEM_PRESETS = [
    'LONG_FAST',
    'LONG_MODERATE',
    'LONG_SLOW',
    'MEDIUM_FAST',
    'MEDIUM_SLOW',
    'SHORT_FAST',
    'SHORT_SLOW',
]
DEFAULT_MODEM_PRESET = 'LONG_FAST'

# Device roles
DEVICE_ROLES = [
    'CLIENT',
    'CLIENT_MUTE',
    'ROUTER',
    'REPEATER',
    'CLIENT_HIDDEN',
    'LOST_AND_FOUND',
    'SENSOR',
    'TAK',
    'TAK_TRACKER',
]
DEFAULT_DEVICE_ROLE = 'CLIENT'

# LoRa regions (Meshtastic config enum names)
LORA_REGIONS = [
    'UNSET',
    'US',
    'EU_433',
    'EU_868',
    'CN',
    'JP',
    'ANZ',
    'KR',
    'TW',
    'RU',
    'IN',
    'NZ_865',
    'TH',
    'LORA_24',
    'UA_433',
    'UA_868',
    'MY_433',
    'MY_919',
    'SG_923',
]
DEFAULT_REGION = 'UNSET'

# Channel modes
CHANNEL_PUBLIC = 'PUBLIC'
CHANNEL_PRIVATE = 'PRIVATE'

# The default Meshtastic PSK is a single byte 0x01.
# Any PSK that is exactly b'\x01' (or empty/zero-length) = public/default.
# Any other PSK (16 or 32 bytes) = private/custom.
DEFAULT_PSK = b'\x01'

# ---- Atlas chat rooms (Jase, 2026-12-07) ----
# A room is a Meshtastic SECONDARY channel whose name and key both come
# from a 4-digit code, so every Atlas that dials the same code lands in
# the same room. The key is derived with an Atlas-only salt: phones and
# other radios can't join without Atlas's derivation. The primary channel
# (PUBLIC / PRIVATE passphrase) is left alone.
ROOM_CODE_LEN = 4
ROOM_NAME_PREFIX = 'ATL'          # channel name on the radio: ATL1234
ROOM_SALT = b'ATLAS_ROOM_v1'
ROOM_CONV_PREFIX = '^room:'       # conversation id: ^room:1234
ROOM_MAX = 7                      # channels 1..7 (0 is the primary)


def room_key(code):
    """32-byte AES key for a room code (same on every Atlas)."""
    return hashlib.pbkdf2_hmac('sha256', code.encode('ascii'), ROOM_SALT,
                               100000, dklen=32)


def room_channel_name(code):
    return f"{ROOM_NAME_PREFIX}{code}"


def room_code_from_name(name):
    """'ATL1234' -> '1234', anything else -> None."""
    if (name and name.startswith(ROOM_NAME_PREFIX)
            and len(name) == len(ROOM_NAME_PREFIX) + ROOM_CODE_LEN
            and name[len(ROOM_NAME_PREFIX):].isdigit()):
        return name[len(ROOM_NAME_PREFIX):]
    return None


# ---- Atlas-to-Atlas control messages (Jase, 2026-12-07) ----
# Sent on Meshtastic's PRIVATE_APP port, which phones and other radios
# ignore. HELLO marks a radio as an Atlas unit (so only Atlas units are
# offered as invitees); INV carries a room invite as a direct message
# (Meshtastic encrypts direct messages to the receiving radio).
ATLAS_PORT = 256                  # PRIVATE_APP
ATLAS_MAGIC = b'ATL1|'
HELLO_INTERVAL = 1800             # re-announce every 30 min
HELLO_REPLY_GAP = 600             # answer one unit's HELLO at most every 10 min


def room_conv_id(code):
    return f"{ROOM_CONV_PREFIX}{code}"


def room_code_from_conv(conv_id):
    if conv_id and conv_id.startswith(ROOM_CONV_PREFIX):
        return conv_id[len(ROOM_CONV_PREFIX):]
    return None

# How often (seconds) to re-sync node database from device.
# The Meshtastic device hears position/telemetry packets continuously and
# updates its internal node DB, but the Python pubsub 'node.updated' event
# does NOT fire for most of those.  Without periodic re-sync the Python-side
# last_heard timestamps go stale and the active filter ages nodes out.
NODE_RESYNC_INTERVAL = 60

# How often (seconds) to force a serial reconnect to get fresh nodeDB.
# The firmware tracks lastHeard for nodes heard at the radio level
# (multi-hop relays, encrypted traffic from other channels, etc.) but
# does NOT forward all of those over serial.  The only way to get the
# firmware's true nodeDB is a fresh serial connection, which triggers a
# full nodeDB dump.  Brief ~1-2s gap during reconnect.
RECONNECT_INTERVAL = 900  # 15 minutes

# How long (seconds) after connect/reconnect to suppress _on_receive
# last_heard overrides.  During the initial firmware nodeDB dump, the
# device sends nodeinfo packets for every known node — _on_receive fires
# for each one and would stamp them all with datetime.now(), wiping out
# the correct firmware lastHeard timestamps from _sync_nodes_from_device().
# This guard prevents that for the first N seconds after connect.
INITIAL_SYNC_GUARD = 15

# Radio connection: give up on one attempt after CONNECT_TIMEOUT s (the
# library default is 300 s), then try again every CONNECT_RETRY_S s.
CONNECT_TIMEOUT = 90
CONNECT_RETRY_S = 30


def _position_of(d):
    """(lat, lon, alt) from a Meshtastic position dict; (None, None, None)
    when missing or the 0,0 'no fix' value."""
    pos = (d or {}).get('position') or {}
    lat, lon = pos.get('latitude'), pos.get('longitude')
    if lat is None and pos.get('latitudeI') is not None:
        lat = pos['latitudeI'] * 1e-7
    if lon is None and pos.get('longitudeI') is not None:
        lon = pos['longitudeI'] * 1e-7
    if lat is None or lon is None or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None, None, None
    return lat, lon, pos.get('altitude')


class MeshNode:
    """Represents a node on the mesh network"""

    def __init__(self, node_id, long_name="", short_name="",
                 last_heard=None, snr=0.0, battery=0,
                 hops_away=0, latitude=None, longitude=None, altitude=None):
        self.node_id = node_id          # String "!hex" format
        self.long_name = long_name or node_id
        self.short_name = short_name or "????"
        self.last_heard = last_heard or datetime.now()
        self.snr = snr
        self.battery = battery
        self.hops_away = hops_away      # 0 = direct
        # Position from the node's own GPS (mesh position packets / nodeDB),
        # restored from V6 for SAT/NAV + MESH distances, Jase 2026-12-07
        self.latitude = latitude
        self.longitude = longitude
        self.altitude = altitude        # metres above sea level, or None

    def time_since_heard(self):
        """Seconds since last heard (clamped to 0 for future timestamps)"""
        return max(0, (datetime.now() - self.last_heard).total_seconds())

    def is_recent(self, timeout=600):
        """Was this node heard within timeout seconds"""
        return self.time_since_heard() < timeout

    def last_heard_str(self):
        """Human-readable last heard time"""
        secs = int(self.time_since_heard())
        if secs < 60:
            return f"{secs}s"
        elif secs < 3600:
            return f"{secs // 60}m"
        elif secs < 86400:
            return f"{secs // 3600}h"
        else:
            return f"{secs // 86400}d"


class MeshMessage:
    """A received or sent message"""

    def __init__(self, text, from_id="", from_name="", to_id="",
                 timestamp=None, is_broadcast=False,
                 delivery=DELIVERY_PENDING, hops=None, snr=None,
                 direction='tx', room=None):
        self.text = text
        self.from_id = from_id
        self.from_name = from_name or from_id
        self.to_id = to_id
        self.timestamp = timestamp or datetime.now()
        self.is_broadcast = is_broadcast
        self.delivery = delivery
        self.hops = hops            # Hop count from ACK or packet
        self.snr = snr              # SNR for received messages
        self.direction = direction  # 'tx' or 'rx'
        self.room = room            # chat room code ('1234') or None

    def get_timestamp_str(self):
        return self.timestamp.strftime("%H:%M:%S")

    def get_display_str(self):
        """Format for display: [name] message"""
        prefix = self.from_name[:8]
        return f"[{prefix}] {self.text}"

    def get_delivery_tag(self):
        """Short delivery status tag for display"""
        tags = {
            DELIVERY_PENDING: "",
            DELIVERY_SENT: "SENT",
            DELIVERY_DELIVERED: "DLVD",
            DELIVERY_FAILED: "FAIL",
        }
        return tags.get(self.delivery, "")


def _node_num_to_id(node_num):
    """Convert meshtastic integer node number to !hex string"""
    return f"!{node_num:08x}"


def _id_to_node_num(node_id):
    """Convert !hex string to meshtastic integer node number"""
    if node_id and node_id.startswith("!"):
        try:
            return int(node_id[1:], 16)
        except ValueError:
            return None
    return None


class MeshtasticInterface:
    """
    Interface to Meshtastic device via serial.
    Falls back to stub mode if meshtastic package not installed
    or device not found.
    """

    def __init__(self, port=None):
        self.port = port or config.lora_port()
        self.connected = False
        self.stub_mode = False
        self.interface = None

        # Node database
        self.nodes = {}          # node_id (str) -> MeshNode
        self.my_node_id = None   # This device's !hex ID
        self.my_position = None  # (lat, lon, alt, time) from our own radio GPS
        self.my_node_num = None  # This device's integer node number

        # Messages
        self.rx_messages = []    # MeshMessage list, newest first
        self.tx_messages = []    # Sent MeshMessage list, newest first

        # Destination
        self.dest_node_id = None # None = broadcast
        self.dest_name = "BCAST"

        # Status
        self.is_connecting = False
        self.is_sending = False
        self.last_send_result = None
        self.last_error = ""

        # Device config (read from device on connect)
        self.device_long_name = config.LORA_NODE_LONG_NAME
        self.device_short_name = config.LORA_NODE_SHORT_NAME
        self.hop_limit = 7         # Atlas default: max reach (Jase, 2026-12-07)
        self.tx_power = 0          # 0 = board default (max)
        self.modem_preset = DEFAULT_MODEM_PRESET
        self.device_role = DEFAULT_DEVICE_ROLE
        self.region = DEFAULT_REGION

        # Channel config
        self.channel_mode = CHANNEL_PUBLIC    # PUBLIC or PRIVATE
        self.channel_name = ""               # Channel name (empty = default)

        # Chat rooms: channel index (1..7) -> 4-digit code
        self.rooms = {}
        self.dest_room = None    # room code being talked in, or None
        self.room_busy = False   # a join/leave is being written

        # Other Atlas units (node ids) and room invites waiting for an answer
        self.atlas_nodes = set()
        self.pending_invites = []      # dicts: from_id, from_name, code, time
        self._last_hello = 0.0
        self._hello_replied = {}       # node id -> monotonic time
        # Room members seen: code -> {node id: unix time last seen}
        self.room_members = {}
        self._here_sent = {}           # code -> monotonic time of our last HERE

        # ACK tracking for pending sends
        self._pending_ack_id = None
        self._ack_event = threading.Event()
        self._ack_result = None
        self._ack_hops = None

        # Periodic node resync timer
        self._last_resync = 0.0

        # Periodic reconnect timer for fresh firmware nodeDB
        self._last_reconnect = 0.0
        self._is_reconnecting = False

        # Startup sync guard — suppress _on_receive and _on_node_update_event
        # overrides during initial firmware nodeDB dump.
        # Initialized to now so guard is active from object creation.
        self._initial_sync_time = time.monotonic()

        # Clock offset between firmware and Pi (seconds, positive = firmware ahead)
        self._clock_offset = 0.0

        # Callbacks (set by terminal)
        self.on_message = None
        self.on_node_update = None

        # Lock for thread-safe node/message access
        self._lock = threading.Lock()

        # Connection retries (radio not answering -> try again)
        self._connect_callbacks = []
        self._stopped = False
        self._retry_timer = None

    # =========================================================================
    # CONNECTION
    # =========================================================================
    def _open_interface(self):
        """Open the radio and wait for its node list, max CONNECT_TIMEOUT s.
        If that fails the port is closed again, so the next try isn't
        refused with 'Could not exclusively lock port' (Jase saw NO DEVICE
        after a garbled start-up left the port held, 2026-12-08)."""
        iface = meshtastic.serial_interface.SerialInterface(
            devPath=self.port, connectNow=False, timeout=CONNECT_TIMEOUT)
        try:
            iface.connect()
        except Exception:
            try:
                iface.close()
            except Exception:
                pass
            raise
        return iface

    def connect(self, callback=None):
        """Connect to Meshtastic device (runs in thread). If the radio
        doesn't answer, Atlas shows NO DEVICE and keeps trying every
        CONNECT_RETRY_S seconds in the background."""
        if callback:
            self._connect_callbacks.append(callback)
        if self.is_connecting:          # one attempt at a time
            return
        self.is_connecting = True
        self._stopped = False

        def _connect():
            try:
                if not HAS_MESHTASTIC:
                    log.warning("meshtastic package not installed, using stub mode")
                    self._start_stub_mode()
                    return

                log.info(f"Connecting to Meshtastic on {self.port}...")
                self.interface = self._open_interface()
                if self.stub_mode:        # was showing demo data: drop it
                    with self._lock:
                        self.nodes.clear()
                    self.atlas_nodes.discard("!22222222")

                # Get our node info
                my_info = self.interface.myInfo
                if my_info:
                    self.my_node_num = my_info.my_node_num
                    self.my_node_id = _node_num_to_id(self.my_node_num)
                    log.info(f"Connected as {self.my_node_id}")

                # Arm the sync guard BEFORE subscribing — events will
                # fire during the firmware dump and must be suppressed
                self._initial_sync_time = time.monotonic()

                # Subscribe to events
                pub.subscribe(self._on_receive, "meshtastic.receive")
                pub.subscribe(self._on_connection, "meshtastic.connection.established")
                pub.subscribe(self._on_node_update_event, "meshtastic.node.updated")

                # Populate initial node list and config from device
                self._sync_nodes_from_device()
                self._read_device_config()
                self._read_channel_config()
                self._read_rooms()
                self._apply_display_settings()
                self._set_radio_clock()
                self.send_hello()
                for code in self.room_codes():
                    self.send_here(code)

                self.connected = True
                self.stub_mode = False

                # Initialise timers so first periodic sync is one
                # interval from now, not immediately
                self._last_resync = time.monotonic()
                self._last_reconnect = time.monotonic()

            except Exception as e:
                log.error(f"Meshtastic connection failed: {e}")
                self.last_error = str(e)
                self.interface = None
                if not self.stub_mode:
                    log.info("Falling back to stub mode")
                    self._start_stub_mode()
                self._schedule_retry()
            finally:
                self.is_connecting = False
                callbacks, self._connect_callbacks = self._connect_callbacks, []
                for cb in callbacks:
                    try:
                        cb(self.connected and not self.stub_mode)
                    except Exception:
                        pass

        thread = threading.Thread(target=_connect, daemon=True)
        thread.start()

    def _schedule_retry(self):
        if self._stopped or not HAS_MESHTASTIC:
            return
        t = threading.Timer(CONNECT_RETRY_S, self._retry_connect)
        t.daemon = True
        self._retry_timer = t
        t.start()

    def _retry_connect(self):
        if self._stopped or (self.connected and not self.stub_mode):
            return
        if self.port != config.lora_port():      # radio moved to USB / back
            self.port = config.lora_port()
        log.info("Retrying radio connection...")
        self.connect()

    def _start_stub_mode(self):
        """Initialize stub mode for UI development"""
        self.stub_mode = True
        self.connected = True
        self.my_node_id = "!a1b2c3d4"
        self.my_node_num = 0xa1b2c3d4
        self.device_long_name = config.LORA_NODE_LONG_NAME
        self.device_short_name = config.LORA_NODE_SHORT_NAME
        self.hop_limit = 7         # Atlas default: max reach (Jase, 2026-12-07)
        self.tx_power = 0          # 0 = board default (max)
        self.modem_preset = DEFAULT_MODEM_PRESET
        self.device_role = DEFAULT_DEVICE_ROLE
        self.region = 'US'
        self.channel_mode = CHANNEL_PUBLIC
        self.channel_name = ""
        self._add_stub_nodes()
        self.atlas_nodes.add("!22222222")     # demo Atlas unit
        log.info("Running in stub mode with fake nodes")

    def _add_stub_nodes(self):
        """Add stub nodes for UI development"""
        with self._lock:
            self.nodes["!11111111"] = MeshNode(
                "!11111111", "BASE STATION", "BASE",
                last_heard=datetime.now(), snr=8.5, battery=100,
                latitude=34.0522, longitude=-118.2437, altitude=71.0
            )
            self.nodes["!22222222"] = MeshNode(
                "!22222222", "MOBILE ONE", "MOB1",
                last_heard=datetime.now(), snr=3.2, battery=72,
                latitude=34.0580, longitude=-118.2500, altitude=85.0
            )
            self.nodes["!33333333"] = MeshNode(
                "!33333333", "RELAY NORTH", "RLY1",
                last_heard=datetime.now(), snr=-1.0, battery=45,
                latitude=34.0700, longitude=-118.2300, altitude=120.0
            )

    # =========================================================================
    # DEVICE CONFIG SYNC
    # =========================================================================
    def _read_device_config(self):
        """Read current device configuration"""
        if not self.interface:
            return
        try:
            node = self.interface.getNode('^local')

            # Read names from node info
            my_node_info = self.interface.nodes.get(self.my_node_id)
            if my_node_info:
                user = my_node_info.get('user', {})
                self.device_long_name = user.get('longName', config.LORA_NODE_LONG_NAME)
                self.device_short_name = user.get('shortName', config.LORA_NODE_SHORT_NAME)

            # Read LoRa config
            lora_config = node.localConfig.lora
            self.hop_limit = lora_config.hop_limit if lora_config.hop_limit else 3
            self._default_hops_once(node)
            self.tx_power = lora_config.tx_power   # 0 = board default (max legal)

            # Modem preset - enum value to string
            preset_val = lora_config.modem_preset
            preset_map = {
                0: 'LONG_FAST', 1: 'LONG_SLOW', 2: 'MEDIUM_SLOW',
                3: 'MEDIUM_FAST', 4: 'SHORT_SLOW', 5: 'SHORT_FAST',
                6: 'LONG_MODERATE',
            }
            self.modem_preset = preset_map.get(preset_val, 'LONG_FAST')

            # Device role - enum value to string
            role_val = node.localConfig.device.role
            role_map = {
                0: 'CLIENT', 1: 'CLIENT_MUTE', 2: 'ROUTER',
                3: 'REPEATER', 4: 'CLIENT_HIDDEN', 5: 'LOST_AND_FOUND',
                6: 'SENSOR', 7: 'TAK', 8: 'TAK_TRACKER',
            }
            self.device_role = role_map.get(role_val, 'CLIENT')

            # Region - enum value to string
            region_val = lora_config.region
            region_map = {
                0: 'UNSET', 1: 'US', 2: 'EU_433', 3: 'EU_868',
                4: 'CN', 5: 'JP', 6: 'ANZ', 7: 'KR', 8: 'TW',
                9: 'RU', 10: 'IN', 11: 'NZ_865', 12: 'TH',
                13: 'LORA_24', 14: 'UA_433', 15: 'UA_868',
                16: 'MY_433', 17: 'MY_919', 18: 'SG_923',
            }
            self.region = region_map.get(region_val, 'UNSET')

            log.info(f"Config: region={self.region} hops={self.hop_limit} "
                     f"power={self.tx_power} preset={self.modem_preset} "
                     f"role={self.device_role}")

        except Exception as e:
            log.error(f"Error reading device config: {e}")

    def _read_channel_config(self):
        """Read primary channel config to determine PUB/PRI"""
        if not self.interface:
            return
        try:
            node = self.interface.getNode('^local')
            channels = node.channels

            if channels and len(channels) > 0:
                ch = channels[0]
                psk = ch.settings.psk
                name = ch.settings.name

                if self._is_default_psk(psk):
                    self.channel_mode = CHANNEL_PUBLIC
                else:
                    self.channel_mode = CHANNEL_PRIVATE

                self.channel_name = name or ""

                log.info(f"Channel: mode={self.channel_mode} name='{self.channel_name}' "
                         f"psk_len={len(psk) if psk else 0}")

        except Exception as e:
            log.error(f"Error reading channel config: {e}")

    def _read_rooms(self):
        """Rebuild self.rooms from the radio's secondary channels."""
        if not self.interface:
            return
        try:
            node = self.interface.getNode('^local')
            rooms = {}
            for ch in (node.channels or []):
                if ch.index == 0 or ch.role != 2:   # 2 = SECONDARY
                    continue
                code = room_code_from_name(ch.settings.name)
                if code:
                    rooms[ch.index] = code
            self.rooms = rooms
            log.info(f"Rooms on radio: {sorted(rooms.values())}")
        except Exception as e:
            log.error(f"Error reading rooms: {e}")

    def _default_hops_once(self, node):
        """Atlas's default RELAY is 7 hops (Jase, 2026-12-07). Applied once
        per radio, so a lower value chosen later in CFG is kept."""
        import os
        mark = os.path.join(config._DATA_DIR, f'.hops7_{self.my_node_id}')
        if os.path.exists(mark):
            return
        try:
            if self.hop_limit < 7:
                node.localConfig.lora.hop_limit = 7
                node.writeConfig('lora')
                self.hop_limit = 7
                log.info("RELAY set to the Atlas default of 7 hops")
            config.ensure_data_dir()
            open(mark, 'w').close()
        except Exception as e:
            log.error(f"Error setting default hops: {e}")

    def _dm_hop_limit(self, target):
        """Hops for a direct message: the RELAY setting, raised so it
        always reaches the person (their distance in hops + 1 spare, max 7).
        Unknown distance -> 7. A DM never fails just because of RELAY."""
        with self._lock:
            node = self.nodes.get(target)
        away = getattr(node, 'hops_away', None) if node else None
        need = 7 if away is None else min(7, int(away) + 1)
        return max(self.hop_limit or 3, need)

    def _set_radio_clock(self):
        """Give the radio the Pi's time. The Heltec V4 has no GPS or
        clock, so without this it stamps every node it hears with a
        1970 'last heard' time and the MESH time filters hide them all
        (N:0, Jase 2026-12-07). Only when the Pi's own clock is real."""
        if not self.interface:
            return
        now = int(time.time())
        if now < 1735689600:          # before 2025: Pi clock not synced yet
            log.info("Pi clock not set yet, radio clock left alone")
            return
        try:
            self.interface.getNode('^local').setTime(now)
            log.info(f"Radio clock set to {now}")
        except Exception as e:
            log.error(f"Error setting radio clock: {e}")

    def _is_default_psk(self, psk):
        """Check if PSK is the default (publicly known) key"""
        if not psk or len(psk) == 0:
            return True
        if psk == DEFAULT_PSK:
            return True
        if psk == b'\x00':
            return True
        return False

    def _apply_display_settings(self):
        """Turn off Heltec OLED after 1 second. Saves power and prevents
        burn-in since the Pi display is the primary UI."""
        if not self.interface:
            return
        try:
            node = self.interface.getNode('^local')
            if node.localConfig.display.screen_on_secs != 1:
                node.localConfig.display.screen_on_secs = 1
                node.writeConfig('display')
                log.info("Set Heltec OLED screenOnSecs=1")
        except Exception as e:
            log.error(f"Error setting display config: {e}")
        # Board LED off: the V4's white LED otherwise stays lit / blinks
        # inside the Atlas case (Jase 2026-12-07)
        try:
            node = self.interface.getNode('^local')
            if not node.localConfig.device.led_heartbeat_disabled:
                node.localConfig.device.led_heartbeat_disabled = True
                node.writeConfig('device')
                log.info("Board LED heartbeat disabled")
        except Exception as e:
            log.error(f"Error setting LED config: {e}")
        # Radio Bluetooth always off: Atlas talks to the radio over the
        # serial wires, and a phone on its Bluetooth fights Atlas for it
        # (Jase 2026-12-09). Every unit gets this when Atlas connects.
        # To use the phone app again, turn it back on over USB.
        try:
            node = self.interface.getNode('^local')
            if node.localConfig.bluetooth.enabled:
                node.localConfig.bluetooth.enabled = False
                node.writeConfig('bluetooth')
                log.info("Radio Bluetooth turned off")
        except Exception as e:
            log.error(f"Error turning radio Bluetooth off: {e}")

    def _sync_nodes_from_device(self):
        """Pull current node database from device.

        interface.nodes is keyed by string IDs like '!02e5ec14'.
        Each node dict has 'num' (int) at top level and 'user' sub-dict
        with 'longName', 'shortName', etc.

        Converts each node's firmware timestamp directly to Pi time.
        Future timestamps (from GPS-clocked nodes ahead of Pi) clamped to now.
        """
        try:
            if not self.interface or not self.interface.nodes:
                return

            device_nodes = self.interface.nodes
            with self._lock:
                for node_key, node in device_nodes.items():
                    node_num_raw = node.get('num', None)
                    if node_num_raw is None:
                        continue

                    node_id = _node_num_to_id(int(node_num_raw))

                    lat, lon, alt = _position_of(node)
                    if node_id == self.my_node_id:
                        if lat is not None:     # our own radio's GPS (e.g. V4)
                            self.my_position = (lat, lon, alt, time.time())
                        continue

                    user = node.get('user', {})
                    long_name = user.get('longName', node_id)
                    short_name = user.get('shortName', '????')

                    last_heard_ts = node.get('lastHeard', 0)
                    if last_heard_ts and last_heard_ts > 0:
                        # Clamp future timestamps to now
                        pi_ts = datetime.now().timestamp()
                        if last_heard_ts > pi_ts:
                            last_heard = datetime.now()
                        else:
                            last_heard = datetime.fromtimestamp(last_heard_ts)
                    else:
                        last_heard = datetime.fromtimestamp(0)

                    snr = node.get('snr', 0.0)
                    device_metrics = node.get('deviceMetrics', {})
                    battery = device_metrics.get('batteryLevel', 0)
                    hops = node.get('hopsAway', 0)

                    old = self.nodes.get(node_id)
                    if lat is None and old is not None:     # keep last known
                        lat, lon, alt = old.latitude, old.longitude, old.altitude
                    self.nodes[node_id] = MeshNode(
                        node_id, long_name, short_name,
                        last_heard=last_heard, snr=snr, battery=battery,
                        hops_away=hops, latitude=lat, longitude=lon, altitude=alt
                    )

            log.info(f"Synced {len(self.nodes)} nodes from device "
                     f"(firmware reported {len(device_nodes)} total)")

        except Exception as e:
            log.error(f"Error syncing nodes: {e}")

    # =========================================================================
    # EVENT HANDLERS (real Meshtastic mode)
    # =========================================================================
    def _on_connection(self, interface, topic=pub.AUTO_TOPIC):
        """Called when connection is established"""
        log.info("Meshtastic connection established")

    def _on_receive(self, packet, interface):
        """Called when ANY packet is received (text, position, telemetry, etc).

        Updates last_heard for the sender on EVERY packet type so that
        position broadcasts and telemetry keep nodes fresh in real-time.

        Checks for ROUTING_APP packets to detect ACK/NAK for pending sends.

        Only TEXT_MESSAGE_APP packets are processed further into messages.

        During the first INITIAL_SYNC_GUARD seconds after connect/reconnect,
        the last_heard override is suppressed to avoid stamping all nodes
        with datetime.now() during the firmware's initial nodeDB dump.
        """
        try:
            # ---- Universal last_heard update for ALL packet types ----
            # This fires for position, telemetry, nodeinfo, traceroute,
            # text, and every other portnum.  Keeps nodes alive between
            # the 60-second periodic resyncs.
            from_raw = packet.get('fromId', packet.get('from', None))
            if from_raw is not None:
                if isinstance(from_raw, int):
                    sender_id = _node_num_to_id(from_raw)
                else:
                    sender_id = str(from_raw)

                # Don't update self
                if sender_id != self.my_node_id:
                    rx_snr = packet.get('rxSnr', None)
                    with self._lock:
                        if sender_id in self.nodes:
                            # Don't override firmware timestamps during
                            # initial nodeDB dump (~15s after connect/reconnect)
                            if time.monotonic() - self._initial_sync_time > INITIAL_SYNC_GUARD:
                                self.nodes[sender_id].last_heard = datetime.now()
                            if rx_snr is not None:
                                self.nodes[sender_id].snr = rx_snr
                        else:
                            # Auto-add previously unknown node from any
                            # packet type (position, telemetry, etc.)
                            self.nodes[sender_id] = MeshNode(
                                sender_id, sender_id, sender_id[-4:],
                                last_heard=datetime.now(),
                                snr=rx_snr if rx_snr is not None else 0.0
                            )
                            log.info(
                                f"Auto-added node {sender_id} from "
                                f"{packet.get('decoded', {}).get('portnum', 'unknown')} packet"
                            )

            # ---- Decode packet ----
            decoded = packet.get('decoded', {})
            portnum = decoded.get('portnum', '')

            # ---- Position broadcasts: keep node positions live ----
            if portnum == 'POSITION_APP' and from_raw is not None:
                lat, lon, alt = _position_of(decoded)
                if lat is not None:
                    if sender_id == self.my_node_id:
                        self.my_position = (lat, lon, alt, time.time())
                    else:
                        with self._lock:
                            n = self.nodes.get(sender_id)
                            if n is not None:
                                n.latitude, n.longitude, n.altitude = lat, lon, alt

            # ---- Atlas control messages (HELLO / room invites) ----
            if portnum == 'PRIVATE_APP':
                self._on_atlas_packet(packet, decoded)
                return

            # ---- ACK/NAK detection via ROUTING_APP ----
            if portnum == 'ROUTING_APP':
                request_id = decoded.get('requestId', None)
                if request_id is not None and request_id == self._pending_ack_id:
                    # Extract routing error reason
                    routing = decoded.get('routing', {})
                    if isinstance(routing, dict):
                        error_reason = routing.get('errorReason', None)
                    else:
                        # Protobuf object fallback
                        error_reason = getattr(routing, 'errorReason', None)

                    # Normalize: could be int 0, string 'NONE', or enum
                    is_success = (
                        error_reason is None or  # some versions omit on success
                        error_reason == 0 or
                        str(error_reason).upper() == 'NONE'
                    )

                    # Extract hop count from packet envelope
                    # hopStart is set by sender to their hop_limit
                    # Each relay decrements hopLimit
                    # Hops taken = hopStart - hopLimit
                    hop_start = packet.get('hopStart', 0)
                    hop_limit = packet.get('hopLimit', 0)
                    if hop_start > 0:
                        hops_taken = max(0, hop_start - hop_limit)
                    else:
                        hops_taken = None

                    if is_success:
                        self._ack_result = DELIVERY_DELIVERED
                    else:
                        self._ack_result = DELIVERY_FAILED

                    self._ack_hops = hops_taken
                    self._ack_event.set()

                    log.info(f"ACK for request {request_id}: "
                             f"error={error_reason} success={is_success} "
                             f"hops={hops_taken}")
                return  # Don't process routing packets as text

            # ---- Text message processing ----
            if portnum == 'TEXT_MESSAGE_APP':
                text = decoded.get('text', '')
                from_raw = packet.get('fromId', packet.get('from', 0))
                to_raw = packet.get('toId', packet.get('to', 0))

                # Normalize from_id to !hex string
                if isinstance(from_raw, int):
                    from_id = _node_num_to_id(from_raw)
                else:
                    from_id = str(from_raw)

                # Normalize to_id to !hex string
                if isinstance(to_raw, int):
                    to_id = _node_num_to_id(to_raw)
                else:
                    to_id = str(to_raw)

                from_name = from_id
                with self._lock:
                    if from_id in self.nodes:
                        from_name = self.nodes[from_id].short_name

                # Detect broadcast: Meshtastic uses ^all (string) or
                # !ffffffff / 0xFFFFFFFF (int) for broadcast destination
                is_broadcast = (
                    to_id == '^all' or
                    to_id == '!ffffffff' or
                    (isinstance(to_raw, int) and
                     (to_raw == 0xFFFFFFFF or to_raw == 0))
                )

                # Extract SNR and hops for received message metadata
                rx_snr = packet.get('rxSnr', None)
                hop_start = packet.get('hopStart', 0)
                hop_limit = packet.get('hopLimit', 0)
                if hop_start > 0:
                    rx_hops = max(0, hop_start - hop_limit)
                else:
                    rx_hops = None

                # Room broadcast? (channel index > 0 that holds a room)
                ch_index = packet.get('channel', 0) or 0
                room = self.rooms.get(ch_index) if is_broadcast else None
                if room:
                    self._mark_member(room, from_id)

                msg = MeshMessage(
                    text=text,
                    from_id=from_id,
                    from_name=from_name,
                    to_id=to_id,
                    is_broadcast=is_broadcast,
                    direction='rx',
                    snr=rx_snr,
                    hops=rx_hops,
                    room=room,
                )

                with self._lock:
                    self.rx_messages.insert(0, msg)

                log.info(f"RX from {from_name}: {text}"
                         f" (snr={rx_snr} hops={rx_hops})")

                if self.on_message:
                    self.on_message(msg)

        except Exception as e:
            log.error(f"Error handling received packet: {e}")

    def _on_node_update_event(self, node, interface):
        """Called when a node is updated.

        The node dict has 'num' at the top level, not inside 'user'.
        Structure: {'num': 48622612, 'user': {'longName': '...', ...}, ...}

        During the initial sync guard period, skip updates entirely —
        _sync_nodes_from_device() already set correct timestamps.
        Future timestamps from the device clock are clamped to now.
        """
        try:
            # Skip during initial nodeDB dump — sync already handled these
            if time.monotonic() - self._initial_sync_time <= INITIAL_SYNC_GUARD:
                return
            node_num_raw = node.get('num', None)
            if node_num_raw is None:
                return

            node_id = _node_num_to_id(int(node_num_raw))

            lat, lon, alt = _position_of(node)
            if node_id == self.my_node_id:
                if lat is not None:
                    self.my_position = (lat, lon, alt, time.time())
                return

            user = node.get('user', {})
            long_name = user.get('longName', node_id)
            short_name = user.get('shortName', '????')

            last_heard_ts = node.get('lastHeard', 0)
            if last_heard_ts and last_heard_ts > 0:
                # Clamp future timestamps to now
                pi_ts = datetime.now().timestamp()
                if last_heard_ts > pi_ts:
                    last_heard = datetime.now()
                else:
                    last_heard = datetime.fromtimestamp(last_heard_ts)
            else:
                last_heard = datetime.fromtimestamp(0)

            snr = node.get('snr', 0.0)
            device_metrics = node.get('deviceMetrics', {})
            battery = device_metrics.get('batteryLevel', 0)
            hops = node.get('hopsAway', 0)

            with self._lock:
                old = self.nodes.get(node_id)
                if lat is None and old is not None:         # keep last known
                    lat, lon, alt = old.latitude, old.longitude, old.altitude
                self.nodes[node_id] = MeshNode(
                    node_id, long_name, short_name,
                    last_heard=last_heard, snr=snr, battery=battery,
                    hops_away=hops, latitude=lat, longitude=lon, altitude=alt
                )

            log.info(f"Node updated: {short_name} ({node_id})")

            if self.on_node_update:
                self.on_node_update(node_id)

        except Exception as e:
            log.error(f"Error handling node update: {e}")

    # =========================================================================
    # PUBLIC API
    # =========================================================================
    def disconnect(self):
        """Disconnect from device"""
        self._stopped = True
        t = getattr(self, '_retry_timer', None)
        if t is not None:
            t.cancel()
        if self.interface:
            try:
                pub.unsubscribe(self._on_receive, "meshtastic.receive")
                pub.unsubscribe(self._on_connection, "meshtastic.connection.established")
                pub.unsubscribe(self._on_node_update_event, "meshtastic.node.updated")
            except Exception:
                pass
            try:
                self.interface.close()
            except Exception:
                pass
        self.interface = None
        self.connected = False

    def send_text(self, text, dest_id=None):
        """
        Send a text message. Returns immediately.
        Check last_send_result after is_sending becomes False.
        """
        if not self.connected:
            return False

        target = dest_id or self.dest_node_id
        is_broadcast = target is None
        room = self.dest_room if is_broadcast else None
        ch_index = self.room_index(room) if room else 0
        if room and ch_index is None:
            log.error(f"TX to room {room}: not joined")
            self.last_send_result = DELIVERY_FAILED
            return False

        self.is_sending = True
        self.last_send_result = None

        def _send():
            try:
                if self.stub_mode:
                    self._send_stub(text, target, is_broadcast, room)
                    return

                if is_broadcast:
                    self.interface.sendText(text, channelIndex=ch_index or 0)
                    delivery = DELIVERY_SENT
                    log.info(f"TX broadcast (ch {ch_index}): {text}")
                else:
                    target_num = _id_to_node_num(target)
                    if target_num is None:
                        log.error(f"Invalid destination: {target}")
                        self.last_send_result = DELIVERY_FAILED
                        return

                    # Prepare ACK tracking BEFORE send
                    self._ack_event.clear()
                    self._ack_result = None
                    self._ack_hops = None
                    self._pending_ack_id = None

                    # sendData returns the MeshPacket with .id = requestId;
                    # hops raised as needed to reach them (Jase, 2026-12-07)
                    mesh_packet = self.interface.sendData(
                        text.encode('utf-8'),
                        destinationId=target_num,
                        portNum=1,          # TEXT_MESSAGE_APP
                        wantAck=True,
                        hopLimit=self._dm_hop_limit(target),
                    )

                    # Capture request ID for ACK matching
                    if mesh_packet is not None:
                        self._pending_ack_id = getattr(mesh_packet, 'id', None)
                        log.info(f"TX to {target}: {text} "
                                 f"(requestId={self._pending_ack_id})")
                    else:
                        log.warning(f"TX to {target}: sendText returned None")

                    delivery = self._wait_for_ack(timeout=60)
                    log.info(f"TX to {target}: delivery={delivery} "
                             f"hops={self._ack_hops}")

                msg = MeshMessage(
                    text=text,
                    from_id=self.my_node_id or "",
                    from_name=self.device_long_name,
                    to_id=target or "^all",
                    is_broadcast=is_broadcast,
                    delivery=delivery,
                    direction='tx',
                    hops=self._ack_hops if not is_broadcast else None,
                    room=room,
                )
                with self._lock:
                    self.tx_messages.insert(0, msg)
                self.last_send_result = delivery

            except Exception as e:
                log.error(f"Send error: {e}")
                self.last_error = str(e)
                self.last_send_result = DELIVERY_FAILED
            finally:
                self._pending_ack_id = None
                self.is_sending = False

        thread = threading.Thread(target=_send, daemon=True)
        thread.start()
        return True

    def _send_stub(self, text, target, is_broadcast, room=None):
        """Stub send with simulated ACK"""
        import random
        time.sleep(0.3)

        if is_broadcast:
            delivery = DELIVERY_SENT
            hops = None
        else:
            time.sleep(0.5)
            if random.random() < 0.8:
                delivery = DELIVERY_DELIVERED
                hops = random.randint(0, 3)
            else:
                delivery = DELIVERY_FAILED
                hops = None

        self._ack_hops = hops

        msg = MeshMessage(
            text=text,
            from_id=self.my_node_id or "",
            from_name=self.device_long_name,
            to_id=target or "^all",
            is_broadcast=is_broadcast,
            delivery=delivery,
            direction='tx',
            hops=hops,
            room=room,
        )
        with self._lock:
            self.tx_messages.insert(0, msg)
        self.last_send_result = delivery

    def _wait_for_ack(self, timeout=60):
        """
        Wait for ACK/NAK routing packet matching the pending request ID.

        The Meshtastic firmware sends a ROUTING_APP packet when the
        destination acknowledges (or the message times out). The
        _on_receive handler detects these, matches the requestId, and
        signals the _ack_event.

        Returns DELIVERY_DELIVERED on success, DELIVERY_FAILED on
        NAK/timeout. Also sets self._ack_hops with hop count from the
        ACK packet (if available).
        """
        if self._pending_ack_id is None:
            log.warning("No pending ACK ID from sendText — cannot track delivery")
            # Fall back to a short wait as best effort
            time.sleep(5)
            return DELIVERY_SENT

        # Wait for the routing callback to signal the event
        acked = self._ack_event.wait(timeout=timeout)

        if acked and self._ack_result is not None:
            result = self._ack_result
            log.info(f"ACK resolved: {result} "
                     f"(hops={self._ack_hops})")
            return result
        else:
            log.warning(f"ACK timeout after {timeout}s "
                        f"for request {self._pending_ack_id}")
            self._ack_hops = None
            return DELIVERY_FAILED

    def set_destination(self, node_id):
        """Set DM destination. None = broadcast."""
        self.dest_node_id = node_id
        self.dest_room = None
        with self._lock:
            if node_id and node_id in self.nodes:
                self.dest_name = self.nodes[node_id].short_name
            elif node_id:
                self.dest_name = node_id[:8]
            else:
                self.dest_name = "BCAST"

    def get_node_list(self):
        """Get sorted list of nodes (most recent first)"""
        with self._lock:
            nodes = list(self.nodes.values())
        nodes.sort(key=lambda n: n.last_heard, reverse=True)
        return nodes

    def get_positioned_nodes(self, max_age=7200):
        """Nodes with a known position heard within max_age seconds (None =
        any age), as dicts for SAT/NAV (restored from V6, 2026-12-07)."""
        out = []
        with self._lock:
            nodes = list(self.nodes.values())
        for n in nodes:
            if n.latitude is None or n.longitude is None:
                continue
            age = n.time_since_heard()
            if max_age is not None and age > max_age:
                continue
            out.append({
                'node_id': n.node_id, 'long_name': n.long_name,
                'short_name': n.short_name, 'lat': n.latitude, 'lon': n.longitude,
                'alt': n.altitude, 'last_heard': n.last_heard.timestamp(),
                'snr': n.snr, 'battery': n.battery, 'hops': n.hops_away,
            })
        return out

    def get_my_position(self, max_age=None):
        """(lat, lon) from our own radio's GPS, or None."""
        p = getattr(self, 'my_position', None)
        if not p:
            return None
        if max_age is not None and time.time() - p[3] > max_age:
            return None
        return p[0], p[1]

    def get_node_count(self):
        """Number of recently heard nodes"""
        with self._lock:
            return sum(1 for n in self.nodes.values() if n.is_recent())

    def _reconnect_for_node_refresh(self):
        """Silently reconnect serial to get fresh nodeDB from firmware.

        The Meshtastic firmware updates lastHeard for nodes it hears at
        the radio level (multi-hop relays, encrypted traffic, etc.) but
        doesn't always forward those updates over serial to the Python
        library.  The only way to get the firmware's true, current nodeDB
        is a fresh serial connection — the firmware dumps the complete
        database on connect.

        Runs in a background thread.  Brief ~1-2s gap during which
        incoming text messages could be missed (radio still buffers them
        on the device, but Python won't see the event).
        """
        if self._is_reconnecting:
            return

        self._is_reconnecting = True
        log.info("Reconnecting serial for fresh nodeDB...")

        try:
            # Unsubscribe from old interface events
            try:
                pub.unsubscribe(self._on_receive, "meshtastic.receive")
                pub.unsubscribe(self._on_connection, "meshtastic.connection.established")
                pub.unsubscribe(self._on_node_update_event, "meshtastic.node.updated")
            except Exception:
                pass

            # Close old interface
            old_interface = self.interface
            self.interface = None
            try:
                old_interface.close()
            except Exception as e:
                log.warning(f"Error closing old interface: {e}")

            # Brief pause to let serial port fully release
            time.sleep(0.5)

            # Open fresh connection (blocks until nodeDB received)
            new_interface = self._open_interface()
            self.interface = new_interface

            # Verify our node identity (should be same device)
            my_info = self.interface.myInfo
            if my_info:
                self.my_node_num = my_info.my_node_num
                self.my_node_id = _node_num_to_id(self.my_node_num)

            # Arm sync guard BEFORE resubscribing
            self._initial_sync_time = time.monotonic()

            # Resubscribe to events on new interface
            pub.subscribe(self._on_receive, "meshtastic.receive")
            pub.subscribe(self._on_connection, "meshtastic.connection.established")
            pub.subscribe(self._on_node_update_event, "meshtastic.node.updated")

            # Fresh nodeDB sync — this is the whole point
            self._sync_nodes_from_device()
            self._read_rooms()
            self._set_radio_clock()

            self.connected = True
            self._last_resync = time.monotonic()
            self._last_reconnect = time.monotonic()

            log.info(f"Reconnect complete, {len(self.nodes)} nodes synced")

        except Exception as e:
            log.error(f"Reconnect failed: {e}")
            self.last_error = str(e)
            # If reconnect fails, try to keep going — next cycle will retry
            if self.interface is None:
                self.connected = False

        finally:
            self._is_reconnecting = False

    def poll(self):
        """Poll for updates. Call from main loop.

        Two maintenance tasks:
        1. Every NODE_RESYNC_INTERVAL seconds, re-read interface.nodes
           (handles Python-side staleness from missed pubsub events)
        2. Every RECONNECT_INTERVAL seconds, force a serial reconnect
           to get the firmware's true nodeDB (handles packets the firmware
           never forwarded over serial at all)
        """
        if not self.connected:
            return

        if self.stub_mode:
            return

        if self._is_reconnecting:
            return

        now = time.monotonic()

        if now - self._last_hello >= HELLO_INTERVAL:
            threading.Thread(target=self.send_hello, daemon=True).start()
            for code in self.room_codes():
                threading.Thread(target=self.send_here, args=(code,),
                                 daemon=True).start()

        # Periodic full reconnect for firmware-level nodeDB refresh
        if now - self._last_reconnect >= RECONNECT_INTERVAL:
            thread = threading.Thread(
                target=self._reconnect_for_node_refresh, daemon=True
            )
            thread.start()
            return  # Skip resync this cycle, reconnect does its own

        # Periodic resync from Python-side interface.nodes cache
        if now - self._last_resync >= NODE_RESYNC_INTERVAL:
            self._last_resync = now
            try:
                self._sync_nodes_from_device()
            except Exception as e:
                log.error(f"Periodic node resync failed: {e}")

    # =========================================================================
    # DEVICE CONFIGURATION
    # =========================================================================
    def set_long_name(self, name):
        """Set this device's long name"""
        if not self.connected:
            return False
        self.device_long_name = name
        if self.stub_mode:
            return True
        try:
            self.interface.getNode('^local').setOwner(long_name=name)
            log.info(f"Set long name: {name}")
            return True
        except Exception as e:
            log.error(f"Error setting long name: {e}")
            return False

    def set_short_name(self, name):
        """Set this device's short name (max 4 chars)"""
        if not self.connected:
            return False
        name = name[:4]
        self.device_short_name = name
        if self.stub_mode:
            return True
        try:
            self.interface.getNode('^local').setOwner(short_name=name)
            log.info(f"Set short name: {name}")
            return True
        except Exception as e:
            log.error(f"Error setting short name: {e}")
            return False

    def set_hop_limit(self, hops):
        """Set relay hop limit (1-7)"""
        hops = max(1, min(7, hops))
        self.hop_limit = hops
        if self.stub_mode:
            return True
        try:
            node = self.interface.getNode('^local')
            node.localConfig.lora.hop_limit = hops
            node.writeConfig('lora')
            log.info(f"Set hop limit: {hops}")
            return True
        except Exception as e:
            log.error(f"Error setting hop limit: {e}")
            return False

    def set_tx_power(self, power):
        """Set TX power in dBm (1-30, 0 = the board's default max)"""
        power = max(0, min(30, power))
        self.tx_power = power
        if self.stub_mode:
            return True
        try:
            node = self.interface.getNode('^local')
            node.localConfig.lora.tx_power = power
            node.writeConfig('lora')
            log.info(f"Set TX power: {power} dBm")
            return True
        except Exception as e:
            log.error(f"Error setting TX power: {e}")
            return False

    def set_modem_preset(self, preset_name):
        """Set modem preset by name"""
        if preset_name not in MODEM_PRESETS:
            return False
        self.modem_preset = preset_name
        if self.stub_mode:
            return True
        try:
            preset_map = {
                'LONG_FAST': 0, 'LONG_SLOW': 1, 'MEDIUM_SLOW': 2,
                'MEDIUM_FAST': 3, 'SHORT_SLOW': 4, 'SHORT_FAST': 5,
                'LONG_MODERATE': 6,
            }
            node = self.interface.getNode('^local')
            node.localConfig.lora.modem_preset = preset_map[preset_name]
            node.writeConfig('lora')
            log.info(f"Set modem preset: {preset_name}")
            return True
        except Exception as e:
            log.error(f"Error setting modem preset: {e}")
            return False

    def set_device_role(self, role_name):
        """Set device role by name"""
        if role_name not in DEVICE_ROLES:
            return False
        self.device_role = role_name
        if self.stub_mode:
            return True
        try:
            role_map = {
                'CLIENT': 0, 'CLIENT_MUTE': 1, 'ROUTER': 2,
                'REPEATER': 3, 'CLIENT_HIDDEN': 4, 'LOST_AND_FOUND': 5,
                'SENSOR': 6, 'TAK': 7, 'TAK_TRACKER': 8,
            }
            node = self.interface.getNode('^local')
            node.localConfig.device.role = role_map[role_name]
            node.writeConfig('device')
            log.info(f"Set device role: {role_name}")
            return True
        except Exception as e:
            log.error(f"Error setting device role: {e}")
            return False

    def set_region(self, region_name):
        """Set LoRa region. CRITICAL — device will not TX if UNSET."""
        if region_name not in LORA_REGIONS:
            return False
        self.region = region_name
        if self.stub_mode:
            return True
        try:
            region_map = {
                'UNSET': 0, 'US': 1, 'EU_433': 2, 'EU_868': 3,
                'CN': 4, 'JP': 5, 'ANZ': 6, 'KR': 7, 'TW': 8,
                'RU': 9, 'IN': 10, 'NZ_865': 11, 'TH': 12,
                'LORA_24': 13, 'UA_433': 14, 'UA_868': 15,
                'MY_433': 16, 'MY_919': 17, 'SG_923': 18,
            }
            node = self.interface.getNode('^local')
            node.localConfig.lora.region = region_map[region_name]
            node.writeConfig('lora')
            log.info(f"Set region: {region_name}")
            return True
        except Exception as e:
            log.error(f"Error setting region: {e}")
            return False

    # =========================================================================
    # CHANNEL CONFIGURATION
    # =========================================================================
    def set_channel_private(self):
        """
        Switch primary channel to private with random AES256 key.
        Channel name set to ATLAS. Only nodes sharing this key can read traffic.
        Share key with others via CLI: meshtastic --qr
        """
        self.channel_mode = CHANNEL_PRIVATE
        self.channel_name = "ATLAS"
        if self.stub_mode:
            return True
        try:
            node = self.interface.getNode('^local')
            ch = node.channels[0]
            ch.settings.psk = secrets.token_bytes(32)  # AES-256 random key
            ch.settings.name = "ATLAS"
            node.writeChannel(0)
            log.info("Set channel to PRIVATE (AES256 random key, name='ATLAS')")
            return True
        except Exception as e:
            log.error(f"Error setting private channel: {e}")
            return False

    def set_channel_private_passphrase(self, passphrase):
        """
        Switch primary channel to private with a passphrase-derived key.
        Uses PBKDF2-HMAC-SHA256 so all terminals with the same passphrase
        derive the same 32-byte AES key and can communicate.
        """
        self.channel_mode = CHANNEL_PRIVATE
        self.channel_name = "ATLAS"

        # Derive 32-byte key from passphrase using PBKDF2
        # Fixed salt so all ATLAS devices with same passphrase get same key
        salt = b'ATLAS_MESH_PSK_v1'
        key = hashlib.pbkdf2_hmac(
            'sha256',
            passphrase.encode('utf-8'),
            salt,
            iterations=100000,
            dklen=32
        )

        if self.stub_mode:
            log.info(f"Stub: derived PSK from passphrase '{passphrase}'")
            return True
        try:
            node = self.interface.getNode('^local')
            ch = node.channels[0]
            ch.settings.psk = key
            ch.settings.name = "ATLAS"
            node.writeChannel(0)
            log.info(f"Set channel to PRIVATE (PBKDF2 from passphrase, name='ATLAS')")
            return True
        except Exception as e:
            log.error(f"Error setting private channel with passphrase: {e}")
            return False

    def set_channel_public(self):
        """
        Switch primary channel back to the default public key.
        All Meshtastic devices on same modem preset can hear traffic.
        """
        self.channel_mode = CHANNEL_PUBLIC
        self.channel_name = ""
        if self.stub_mode:
            return True
        try:
            node = self.interface.getNode('^local')
            ch = node.channels[0]
            ch.settings.psk = DEFAULT_PSK
            ch.settings.name = ""
            node.writeChannel(0)
            log.info("Set channel to PUBLIC (default PSK)")
            return True
        except Exception as e:
            log.error(f"Error setting public channel: {e}")
            return False

    # =========================================================================
    # CHAT ROOMS (Jase, 2026-12-07)
    # =========================================================================
    def room_index(self, code):
        """Channel index holding room `code`, or None."""
        for idx, c in self.rooms.items():
            if c == code:
                return idx
        return None

    def room_codes(self):
        """Joined room codes in channel order."""
        return [self.rooms[i] for i in sorted(self.rooms)]

    def set_room(self, code):
        """Talk in room `code` (broadcasts go out on its channel)."""
        self.dest_node_id = None
        self.dest_room = code
        self.dest_name = code

    def join_room(self, code):
        """Add room `code` to a free channel. Returns 'ok', 'already',
        'full', 'bad' or 'error'. Blocking (key derivation + radio write):
        call from a thread."""
        if not (isinstance(code, str) and len(code) == ROOM_CODE_LEN
                and code.isdigit()):
            return 'bad'
        if self.room_index(code) is not None:
            return 'already'
        if len(self.rooms) >= ROOM_MAX:
            return 'full'
        self.room_busy = True
        try:
            key = room_key(code)
            if self.stub_mode or not self.interface:
                free = [i for i in range(1, ROOM_MAX + 1) if i not in self.rooms]
                self.rooms[free[0]] = code
                self.room_members.setdefault(code, {})['!22222222'] = time.time()
                log.info(f"Stub: joined room {code} on ch {free[0]}")
                return 'ok'
            node = self.interface.getNode('^local')
            ch = node.getDisabledChannel()
            if ch is None:
                return 'full'
            ch.settings.CopyFrom(type(ch.settings)())
            ch.settings.name = room_channel_name(code)
            ch.settings.psk = key
            ch.role = 2   # SECONDARY
            node.writeChannel(ch.index)
            self.rooms[ch.index] = code
            log.info(f"Joined room {code} on channel {ch.index}")
            time.sleep(1.0)
            self.send_here(code)
            return 'ok'
        except Exception as e:
            log.error(f"Error joining room {code}: {e}")
            self.last_error = str(e)
            return 'error'
        finally:
            self.room_busy = False

    def leave_room(self, code):
        """Remove room `code` from the radio. Returns True on success.
        Blocking: call from a thread."""
        idx = self.room_index(code)
        if idx is None:
            return True
        self.room_busy = True
        try:
            self._send_atlas(b'BYE', channel=idx)
            self.room_members.pop(code, None)
            if self.stub_mode or not self.interface:
                self.rooms.pop(idx, None)
            else:
                node = self.interface.getNode('^local')
                # deleteChannel keeps the secondary channels contiguous
                # (later rooms move down one index), so re-read the map
                node.deleteChannel(idx)
                self._read_rooms()
            if self.dest_room == code:
                self.dest_room = None
            log.info(f"Left room {code}")
            return True
        except Exception as e:
            log.error(f"Error leaving room {code}: {e}")
            self.last_error = str(e)
            return False
        finally:
            self.room_busy = False

    # =========================================================================
    # ATLAS UNITS + ROOM INVITES (Jase, 2026-12-07)
    # =========================================================================
    def is_atlas(self, node_id):
        return node_id in self.atlas_nodes

    def atlas_node_list(self):
        """Known Atlas units (MeshNode), most recently heard first."""
        with self._lock:
            nodes = [n for nid, n in self.nodes.items() if nid in self.atlas_nodes]
        nodes.sort(key=lambda n: n.last_heard, reverse=True)
        return nodes

    def _send_atlas(self, body, dest=None, channel=0):
        if self.stub_mode or not self.interface:
            log.info(f"Stub: atlas msg {body!r} -> {dest or 'all'} ch {channel}")
            return True
        try:
            self.interface.sendData(
                ATLAS_MAGIC + body,
                destinationId=_id_to_node_num(dest) if dest else '^all',
                portNum=ATLAS_PORT, wantAck=bool(dest), channelIndex=channel)
            return True
        except Exception as e:
            log.error(f"Atlas msg send failed: {e}")
            return False

    def send_hello(self, dest=None):
        """Tell other Atlas units this radio is an Atlas."""
        if dest is None:
            self._last_hello = time.monotonic()
        return self._send_atlas(b'HELLO', dest)

    def send_invite(self, node_id, code):
        """Invite one Atlas unit to room `code` (direct message)."""
        return self._send_atlas(f"INV|{code}".encode('ascii'), node_id)

    def _on_atlas_packet(self, packet, decoded):
        payload = decoded.get('payload', b'') or b''
        if isinstance(payload, str):           # some library versions: base64
            import base64
            try:
                payload = base64.b64decode(payload)
            except Exception:
                payload = payload.encode('latin-1', 'ignore')
        if not payload.startswith(ATLAS_MAGIC):
            return
        body = payload[len(ATLAS_MAGIC):].decode('ascii', 'ignore')
        from_raw = packet.get('fromId', packet.get('from'))
        from_id = _node_num_to_id(from_raw) if isinstance(from_raw, int) else str(from_raw)
        if not from_id or from_id == self.my_node_id:
            return
        new_unit = from_id not in self.atlas_nodes
        self.atlas_nodes.add(from_id)
        if new_unit:
            log.info(f"Atlas unit found: {from_id}")
        to_raw = packet.get('toId', packet.get('to'))
        to_bcast = to_raw in ('^all', '!ffffffff', 0xFFFFFFFF)

        if body == 'HELLO':
            if to_bcast:
                last = self._hello_replied.get(from_id, -1e9)
                if time.monotonic() - last > HELLO_REPLY_GAP:
                    self._hello_replied[from_id] = time.monotonic()
                    threading.Thread(target=self.send_hello, args=(from_id,),
                                     daemon=True).start()
            return

        if body in ('HERE', 'BYE'):
            room = self.rooms.get(packet.get('channel', 0) or 0)
            if room:
                if body == 'BYE':
                    self.room_members.get(room, {}).pop(from_id, None)
                else:
                    new_member = from_id not in self.room_members.get(room, {})
                    self._mark_member(room, from_id)
                    if new_member:     # let the newcomer see us too
                        threading.Thread(target=self.send_here, args=(room, 60),
                                         daemon=True).start()
            return

        if body.startswith('INV|'):
            code = body[4:8]
            if len(code) == ROOM_CODE_LEN and code.isdigit() and not to_bcast:
                with self._lock:
                    node = self.nodes.get(from_id)
                name = node.short_name if node else from_id[-4:]
                if not any(i['code'] == code and i['from_id'] == from_id
                           for i in self.pending_invites):
                    self.pending_invites.append({
                        'from_id': from_id, 'from_name': name,
                        'code': code, 'time': time.time()})
                log.info(f"Room invite {code} from {name}")

    # ---- room members (Jase, 2026-12-07) ----
    def _mark_member(self, code, node_id):
        if node_id and node_id != self.my_node_id:
            self.room_members.setdefault(code, {})[node_id] = time.time()

    def send_here(self, code, min_gap=0):
        """Announce ourselves inside room `code` (on its channel)."""
        idx = self.room_index(code)
        if idx is None:
            return False
        last = self._here_sent.get(code, -1e9)
        if min_gap and time.monotonic() - last < min_gap:
            return False
        self._here_sent[code] = time.monotonic()
        return self._send_atlas(b'HERE', channel=idx)

    def room_member_list(self, code):
        """[(node_id, short, long, last_seen_unix)] newest first, without us."""
        out = []
        for nid, ts in self.room_members.get(code, {}).items():
            with self._lock:
                node = self.nodes.get(nid)
            out.append((nid, node.short_name if node else nid[-4:],
                        node.long_name if node else nid, ts))
        out.sort(key=lambda r: r[3], reverse=True)
        return out
