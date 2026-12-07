"""
GPS Map Node Cycle Controller
Cycles through mesh nodes with rotary encoder in map_view_mode.
Replaces PAN/NAV for COMM terminal map view.

Flow:
  1. LOCATE NODE enters cycling mode (starts on YOUR position)
  2. Rotary cycles through: YOU → Node1 → Node2 → ...
  3. On a node: dot blinks, dashed line from YOU to node, info panel
  4. SELECT on a node → action popup: NAV / CHAT
       NAV  → locks node, line persists, map centers midpoint (existing flow)
       CHAT → exits map, returns to LoRa terminal with chat opened
  5. SELECT on YOU → exits cycling, recenters on user (no popup)
  6. VW → cycles views: overview → locked node → your position
  7. LOCATE NODE again → cancels locked node, clears everything
"""
import math
import time


# Popup action indices
ACTION_NAV = 0
ACTION_CHAT = 1


class NodeCycleController:
    """Manages node-hopping navigation for map_view_mode"""

    STATE_IDLE = 'idle'
    STATE_CYCLING = 'cycling'
    STATE_POPUP_ACTION = 'popup_action'   # NAV / CHAT picker over a selected node
    STATE_LOCKED = 'locked'

    # VW cycle positions (when locked)
    VW_OVERVIEW = 0     # Midpoint of user + node, fit-zoom
    VW_NODE = 1         # Centered on locked node
    VW_USER = 2         # Centered on user position

    def __init__(self, map_screen):
        self.map = map_screen
        self.state = self.STATE_IDLE
        self.nodes = []          # Index 0 = user, rest = mesh nodes
        self.selected_index = 0
        self.blink_time = 0.0

        # Locked node data (persists after SELECT)
        self.locked_node = None  # The selected node dict
        self.locked_lat = None
        self.locked_lon = None

        # VW cycle state
        self.vw_cycle = 0

        # Action popup (shown after SELECT on a non-self node)
        self.popup_node = None        # node dict the popup is acting on
        self.popup_action_cursor = ACTION_NAV
        self.popup_chat_enabled = True  # set by _open_popup based on node_id presence

    def is_active(self):
        """Returns True while the controller owns rotary/select/back input.
        Covers both cycling (browsing nodes) and the action popup."""
        return self.state in (self.STATE_CYCLING, self.STATE_POPUP_ACTION)

    def is_cycling(self):
        """Specifically in node-browsing mode (no popup open)."""
        return self.state == self.STATE_CYCLING

    def is_popup_open(self):
        """Action popup is showing (NAV / CHAT picker)."""
        return self.state == self.STATE_POPUP_ACTION

    def is_locked(self):
        """Check if a node is locked (line persists, VW available)"""
        return self.state == self.STATE_LOCKED

    def is_engaged(self):
        """Check if cycling OR locked (any non-idle state)"""
        return self.state != self.STATE_IDLE

    def start(self):
        """Enter node cycling mode — build node list from mesh data"""
        self.nodes = []

        # Index 0: user's own position
        self.nodes.append({
            '_is_user': True,
            'short_name': 'YOU',
            'long_name': 'YOUR POSITION',
            'lat': self.map.user_lat,
            'lon': self.map.user_lon,
        })

        # Gather positioned mesh nodes from launcher shared state
        launcher_state = None
        if self.map.shared_data:
            launcher_state = self.map.shared_data.get('launcher_shared_state')

        if launcher_state:
            mesh_nodes = launcher_state.get('mesh_nodes', [])
            for node in mesh_nodes:
                lat = node.get('lat')
                lon = node.get('lon')
                if lat is not None and lon is not None:
                    self.nodes.append(node)

        self.selected_index = 0
        self.blink_time = 0.0
        self.state = self.STATE_CYCLING
        self.map.active_button = None

    def cancel(self):
        """Cancel everything — exit popup, locked, or cycling state"""
        self.state = self.STATE_IDLE
        self.nodes = []
        self.selected_index = 0
        self.locked_node = None
        self.locked_lat = None
        self.locked_lon = None
        self.vw_cycle = 0
        self.popup_node = None
        self.popup_action_cursor = ACTION_NAV

    def toggle(self):
        """Toggle behavior for LOCATE NODE button press.
        
        Idle → start cycling
        Locked → cancel (clear locked node, re-center on user)
        Cycling → shouldn't happen (button not reachable during cycling)
        """
        if self.state == self.STATE_LOCKED:
            self.cancel()
            # Re-center on user after canceling
            if self.map.transition_effect_enabled and not self.map.map_transition_active:
                self.map.map_transition_pre_surface = self.map.screen.copy()
                self.map.map_transition_active = True
                self.map.map_transition_start = time.time()
                self.map.map_transition_callback = lambda: self._apply_center(
                    self.map.user_lat, self.map.user_lon)
            else:
                self.map.center_lat = self.map.user_lat
                self.map.center_lon = self.map.user_lon
                self.map.needs_render = True
        elif self.state == self.STATE_IDLE:
            self.start()

    def _apply_center(self, lat, lon):
        """Center the map on the given coordinates"""
        self.map.center_lat = lat
        self.map.center_lon = lon
        self.map.needs_render = True

    def handle_rotary(self, direction):
        """Rotary input: cycle nodes (in cycling) or toggle action (in popup)."""
        if self.state == self.STATE_POPUP_ACTION:
            # Two options NAV/CHAT. If chat is disabled (no node_id), rotary is no-op.
            if self.popup_chat_enabled:
                self.popup_action_cursor = (self.popup_action_cursor + direction) % 2
            return True

        if self.state != self.STATE_CYCLING:
            return False
        if not self.nodes:
            return False
        self.selected_index = (self.selected_index + direction) % len(self.nodes)
        return True

    def handle_press(self):
        """Select press: open popup (in cycling) or activate action (in popup)."""
        if self.state == self.STATE_POPUP_ACTION:
            return self._activate_popup_action()

        if self.state != self.STATE_CYCLING:
            return False

        node = self.get_selected_node()
        if not node:
            return False

        is_user = node.get('_is_user', False)

        if is_user:
            # Selecting yourself just cancels cycling, re-centers on you (no popup)
            self.state = self.STATE_IDLE
            self.nodes = []
            self.selected_index = 0
            if self.map.transition_effect_enabled and not self.map.map_transition_active:
                self.map.map_transition_pre_surface = self.map.screen.copy()
                self.map.map_transition_active = True
                self.map.map_transition_start = time.time()
                self.map.map_transition_callback = lambda: self._apply_center(
                    self.map.user_lat, self.map.user_lon)
            else:
                self.map.center_lat = self.map.user_lat
                self.map.center_lon = self.map.user_lon
                self.map.needs_render = True
            return True

        # Non-self node — open the action popup (NAV / CHAT)
        self._open_popup(node)
        return True

    def handle_back(self):
        """Back: close popup → cycling, or exit cycling → idle."""
        if self.state == self.STATE_POPUP_ACTION:
            # Return to cycling on the same selected_index — popup just dismissed
            self.popup_node = None
            self.popup_action_cursor = ACTION_NAV
            self.state = self.STATE_CYCLING
            return True

        if self.state == self.STATE_CYCLING:
            self.state = self.STATE_IDLE
            self.nodes = []
            self.selected_index = 0
            return True
        return False

    # =========================================================================
    # ACTION POPUP — NAV / CHAT picker
    # =========================================================================

    def _open_popup(self, node):
        """Show the action popup over `node`."""
        self.popup_node = node
        self.popup_action_cursor = ACTION_NAV
        # CHAT requires a usable node_id. In practice get_positioned_nodes always
        # populates it, but defend against a malformed entry.
        node_id = node.get('node_id') or node.get('from_id')
        # CHAT needs the COMM map (it returns to the chat); from SAT/NAV only GO TO
        self.popup_chat_enabled = bool(node_id) and getattr(self.map, 'map_view_mode', False)
        self.state = self.STATE_POPUP_ACTION

    def _activate_popup_action(self):
        """SELECT inside the popup — run NAV or CHAT for the popup_node."""
        node = self.popup_node
        if not node:
            # Defensive: shouldn't happen, but bail to cycling if it does
            self.state = self.STATE_CYCLING
            return True

        if self.popup_action_cursor == ACTION_CHAT and self.popup_chat_enabled:
            # CHAT: stash node_id on launcher shared_state and request map exit.
            # lora_terminal._open_map sees the flag on return and calls switch_chat().
            node_id = node.get('node_id') or node.get('from_id')
            launcher_state = None
            if self.map.shared_data:
                launcher_state = self.map.shared_data.get('launcher_shared_state')
            if launcher_state is not None and node_id:
                launcher_state['_pending_chat_node_id'] = node_id
            # Clear popup state and ask the map_view loop to exit.
            self.popup_node = None
            self.popup_action_cursor = ACTION_NAV
            self.state = self.STATE_IDLE
            self.nodes = []
            self.selected_index = 0
            # Any non-None next_state triggers map_view's run loop to exit.
            self.map.next_state = '_exit_to_chat'
            return True

        # ACTION_NAV (or CHAT-fallback when disabled): run the existing lock flow.
        self._apply_nav(node)
        return True

    def _apply_nav(self, node):
        """Identical to the original cycling-press behavior — locks node,
        centers on midpoint with fit-zoom, draws persistent line."""
        self.locked_node = node
        self.locked_lat = node.get('lat', self.map.user_lat)
        self.locked_lon = node.get('lon', self.map.user_lon)
        self.vw_cycle = 0
        self.state = self.STATE_LOCKED
        self.nodes = []
        self.selected_index = 0
        self.popup_node = None
        self.popup_action_cursor = ACTION_NAV

        if self.map.transition_effect_enabled and not self.map.map_transition_active:
            self.map.map_transition_pre_surface = self.map.screen.copy()
            self.map.map_transition_active = True
            self.map.map_transition_start = time.time()
            self.map.map_transition_callback = self._apply_overview_center
        else:
            self._apply_overview_center()

    # =========================================================================
    # VW — View cycling (when locked)
    # =========================================================================

    def execute_vw(self):
        """Cycle through view positions: OVERVIEW → NODE → USER"""
        if not self.is_locked():
            return

        target_cycle = self.vw_cycle

        if self.map.transition_effect_enabled and not self.map.map_transition_active:
            self.map.map_transition_pre_surface = self.map.screen.copy()
            self.map.map_transition_active = True
            self.map.map_transition_start = time.time()
            self.map.map_transition_callback = lambda c=target_cycle: self._apply_vw(c)
        else:
            self._apply_vw(target_cycle)

        self.vw_cycle = (self.vw_cycle + 1) % 3

    def _apply_vw(self, cycle):
        """Apply the VW view for given cycle position"""
        if cycle == self.VW_OVERVIEW:
            self._apply_overview_center()
        elif cycle == self.VW_NODE:
            self.map.center_lat = self.locked_lat
            self.map.center_lon = self.locked_lon
            self.map.zoom = 15
            self.map.needs_render = True
        else:  # VW_USER
            self.map.center_lat = self.map.user_lat
            self.map.center_lon = self.map.user_lon
            self.map.zoom = 15
            self.map.needs_render = True

    def _apply_overview_center(self):
        """Center map on midpoint of user + locked node, fit-zoom both"""
        mid_lat = (self.map.user_lat + self.locked_lat) / 2
        mid_lon = (self.map.user_lon + self.locked_lon) / 2

        self.map.center_lat = mid_lat
        self.map.center_lon = mid_lon
        self.map.zoom = self._calculate_fit_zoom()
        self.map.needs_render = True

    def _calculate_fit_zoom(self):
        """Calculate zoom to fit user + locked node with padding"""
        from .. import config

        lat_diff = abs(self.map.user_lat - self.locked_lat)
        lon_diff = abs(self.map.user_lon - self.locked_lon)

        avg_lat = (self.map.user_lat + self.locked_lat) / 2
        lon_diff_adjusted = lon_diff * math.cos(math.radians(avg_lat))

        max_diff = max(lat_diff, lon_diff_adjusted)

        if max_diff <= 0:
            return 15

        screen_degrees = 0.5 * self.map.width * 360 / 256
        zoom = math.log2(screen_degrees / max_diff)
        zoom = max(config.MIN_ZOOM, min(config.MAX_ZOOM, zoom))
        return zoom

    # =========================================================================
    # ACCESSORS
    # =========================================================================

    def get_selected_node(self):
        """Get currently selected node during cycling, or None"""
        if self.state == self.STATE_CYCLING and self.nodes:
            if 0 <= self.selected_index < len(self.nodes):
                return self.nodes[self.selected_index]
        return None

    def is_on_user(self):
        """True when cycling and selected index is user's own position"""
        return self.state == self.STATE_CYCLING and self.selected_index == 0

    def get_user_lat_lon(self):
        """Get user position for distance line origin"""
        return self.map.user_lat, self.map.user_lon

    def get_selected_lat_lon(self):
        """Get selected node's lat/lon during cycling"""
        node = self.get_selected_node()
        if node:
            return node.get('lat', self.map.user_lat), node.get('lon', self.map.user_lon)
        return self.map.user_lat, self.map.user_lon

    def get_distance_bearing(self):
        """Distance (km) and bearing from user to selected/locked node"""
        if self.state == self.STATE_CYCLING:
            if self.is_on_user():
                return 0.0, 0.0
            node = self.get_selected_node()
            if not node:
                return 0.0, 0.0
            lat2 = node.get('lat', self.map.user_lat)
            lon2 = node.get('lon', self.map.user_lon)
        elif self.state == self.STATE_POPUP_ACTION and self.popup_node:
            lat2 = self.popup_node.get('lat', self.map.user_lat)
            lon2 = self.popup_node.get('lon', self.map.user_lon)
        elif self.state == self.STATE_LOCKED:
            if self.locked_lat is None:
                return 0.0, 0.0
            lat2 = self.locked_lat
            lon2 = self.locked_lon
        else:
            return 0.0, 0.0

        lat1, lon1 = self.map.user_lat, self.map.user_lon
        dist_km = self.map._haversine_distance(lat1, lon1, lat2, lon2)
        bearing = self.map._calculate_bearing(lat1, lon1, lat2, lon2)
        return dist_km, bearing

    def get_locked_node(self):
        """Get locked node dict, or None"""
        return self.locked_node if self.state == self.STATE_LOCKED else None

    def get_node_count(self):
        """Total number of entries during cycling"""
        return len(self.nodes)

    def update(self, dt):
        """Update blink timer"""
        if self.state != self.STATE_IDLE:
            self.blink_time += dt
