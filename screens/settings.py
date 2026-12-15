"""
ATLAS Master Settings Screen
Controls shared settings: CRT effects, transitions, colour theme, plus
WIFI (scan / pick / password / connect) and DEVICE INFO.

Layout (Jase, 2026-11-28): big outlined title, then a rolodex list that wraps
around forever. The selected row always sits on the centre line, larger, with
the main menu's lettering and render-in effect; every value sits to the right
of its name on the same line.
"""
import pygame
import math
import time
import threading
from .base_screen import BaseScreen
from ..common import config
from ..common import netinfo
from ..common import updater
from .main_menu import MainMenuScreen

try:  # colour theme (AMBER / GREEN / B/W), see common/theme.py
    from ..common.theme import c as _tc
except ImportError:
    def _tc(rgb):
        return rgb

try:  # USB / Bluetooth keyboard connected -> no T9 ring for typing
    from ..common.keyboard_detect import keyboard_connected as _keyboard_connected
except ImportError:
    def _keyboard_connected():
        return False


VIEW_LIST, VIEW_WIFI, VIEW_WIFI_PW, VIEW_WIFI_MSG, VIEW_INFO, VIEW_PROC, VIEW_BT, VIEW_BT_MSG, VIEW_BT_DEV, VIEW_BT_ASK, VIEW_LOCK_CODE, VIEW_UPDATE, VIEW_RADIO = range(13)
# saved Wi-Fi network menu + FORGET confirm (Jase, 2026-12-07)
VIEW_WIFI_NET, VIEW_WIFI_ASK = 13, 14


class SettingsScreen(BaseScreen):
    """Master settings editor"""

    TITLE_Y = 78
    LIST_TOP = 112
    LIST_BOTTOM = 408
    FOOTER_Y = 428
    CENTER_OFFSET = 18      # centre line of the list (below the title)
    ROW_SPACING = 42
    SELECTED_GAP = 8        # extra room above/below the bigger selected row
    ROW_HALF_MAX = 175      # half width of a row at the widest part of the circle

    # Setting definitions: (key, display_name, type, options_or_range)
    # Top level (Jase, 2026-12-01): VOLUME, then groups that open their own
    # list (same rolling list). Every setting kept, just one click deeper.
    SETTING_DEFS = [
        ('volume', 'VOLUME', 'range', (0, 100, 10)),
        # coin motor buzz per cursor move (common/haptic.py), Jase 2026-12-15
        ('_g_haptic', 'HAPTIC', 'group', None),
        ('_g_display', 'DISPLAY', 'group', None),
        ('_g_spfx', 'SPFX', 'group', None),
        ('_g_bt', 'BLUETOOTH', 'group', None),
        ('_g_security', 'SECURITY', 'group', None),
        ('_g_sstv', 'SSTV', 'group', None),
        ('_g_network', 'NETWORK', 'group', None),
        # software update from GitHub over Wi-Fi (Jase, 2026-12-03)
        ('_g_update', 'UPDATE', 'group', None),
        # KNOB row removed (Jase, 2026-12-01): knob type is fixed in
        # common/input_handler.py KNOB_MODE, not a setting
    ]

    # Setting definitions: (key, display_name, type, options_or_range)
    GROUPS = {
        # STRENGTH shown only when HAPTIC is ON (Jase, 2026-12-15)
        '_g_haptic': ('HAPTIC', [
            ('haptic', 'HAPTIC', 'cycle', ['on', 'off']),
            ('haptic_strength', 'STRENGTH', 'cycle', ['low', 'medium', 'high', 'max']),
        ]),
        '_g_display': ('DISPLAY', [
            ('color_scheme', 'THEME', 'cycle', ['amber', 'green', 'bw']),
            # HDMI off after this long with no input, any key wakes (battery), Jase 2026-11-29
            ('screen_sleep', 'SCREEN SLEEP', 'cycle', ['off', '30 sec', '1 min', '2 min', '5 min', '10 min', '30 min']),
            ('transition_effect', 'TRANSITIONS', 'cycle', ['off', 'on']),
            ('intro_on_boot', 'INTRO ON BOOT', 'toggle', None),
        ]),
        '_g_spfx': ('SPFX', [
            ('crt_enabled', 'CRT EFFECTS', 'toggle', None),
            ('crt_on_images', 'EFFECTS ON IMAGES', 'toggle', None),
            # what moves down the screen: scan line or hum bar, Jase 2026-12-01
            ('crt_scan_style', 'SCAN EFFECT', 'cycle', ['scan line', 'hum bar']),
            # intensity / width / speed of whichever it is, in its own submenu
            # named after it (SCAN LINE or HUM BAR), Jase 2026-12-01
            ('_g_scan', 'SCAN LINE', 'group', None),
            ('crt_snow_intensity', 'STATIC INTENSITY', 'range_float', (0.0, 0.05, 0.005)),
            # how often a bar flashes across, in words (was a bare 0.00-0.50 chance), Jase 2026-12-01
            ('crt_bar_rate', 'INTERFERENCE BARS', 'cycle', ['off', 'rare', 'sometimes', 'often', 'constant']),
            # CRT faults fixed by smacking the shock sensor (common/malfunction.py),
            # FREQUENCY / SEVERITY shown only when ON, Jase 2026-12-01
            ('malfunction', 'MALFUNCTION', 'cycle', ['off', 'on']),
            ('malfunction_freq', 'FREQUENCY', 'cycle', ['rare', 'occasional', 'frequent', 'demo']),
            ('malfunction_severity', 'SEVERITY', 'cycle', ['light', 'medium', 'heavy', 'escalating']),
            # each fault on/off in its own submenu (Jase, 2026-12-01)
            ('_g_faults', 'FAULT TYPES', 'group', None),
        ]),
        # opened from SPFX > SCAN LINE / HUM BAR; names follow SCAN EFFECT (_scan_name)
        '_g_scan': ('SCAN LINE', [
            ('crt_scanline_alpha', 'INTENSITY', 'range', (0, 80, 10)),
            ('crt_scanline_height', 'WIDTH', 'range', (2, 40, 2)),
            ('crt_scanline_speed', 'SPEED', 'range_float', (0.5, 6.0, 0.5)),
        ]),
        # opened from SPFX > FAULT TYPES (a group inside a group)
        '_g_faults': ('FAULT TYPES', [
            ('mf_roll', 'VERTICAL HOLD', 'cycle', ['on', 'off']),
            ('mf_collapse', 'VERT COLLAPSE', 'cycle', ['on', 'off']),
            ('mf_ghost', 'GHOSTING', 'cycle', ['on', 'off']),
            ('mf_jitter', 'SYNC JITTER', 'cycle', ['on', 'off']),
            ('mf_humbar', 'HUM BAR', 'cycle', ['on', 'off']),
            ('mf_bright', 'BRIGHTNESS', 'cycle', ['on', 'off']),
            ('mf_arc', 'FLYBACK ARC', 'cycle', ['on', 'off']),
            ('mf_dropout', 'SIGNAL DROPOUT', 'cycle', ['on', 'off']),
        ]),
        # Bluetooth radio + device pairing (BT DEVICE shown only when ON), Jase 2026-11-29
        # Order (Jase, 2026-12-06): BLUETOOTH, CASSETTE MEMORY, KEYBOARD,
        # RADIO MODEM, GENERAL (GENERAL = the old BT DEVICE list, everything)
        '_g_bt': ('BLUETOOTH', [
            ('bluetooth', 'BLUETOOTH', 'cycle', ['off', 'on']),
            # cassette players (QFX RETRO-1980 ...): audio devices only
            ('_cas', 'CASSETTE MEMORY', 'action', None),
            # pair a Bluetooth keyboard (mice refused), Jase 2026-12-05
            ('_kb', 'KEYBOARD', 'action', None),
            # walkie-talkie fob as the radio link (common/radio_modem.py)
            ('_radio', 'RADIO MODEM', 'action', None),
            ('_bt', 'GENERAL', 'action', None),
        ]),
        # Lock screen (CODE / LOCK AFTER shown only when ON), Jase 2026-11-30
        '_g_security': ('SECURITY', [
            ('lock_screen', 'LOCK SCREEN', 'cycle', ['off', 'on']),
            ('_lock_code', 'LOCK CODE', 'action', None),
            ('lock_after', 'LOCK AFTER', 'cycle', ['manual', '1 min', '2 min', '5 min', '10 min', '30 min']),
        ]),
        # SSTV picture processing master switch; its settings show only when ON
        '_g_sstv': ('SSTV', [
            ('rx_adv_proc', 'ADV PICTURE PROC', 'cycle', ['on', 'off']),
            # SSTV receive picture sharpness (decoder pixel smoothing), Jase 2026-11-29
            ('rx_sharpness', 'RX SHARPNESS', 'cycle', ['max', 'high', 'normal', 'soft']),
            # Robot 36 colour cleanup at the end of each picture (raw = off), Jase 2026-11-29
            ('rx_color', 'RX COLOR', 'cycle', ['clean', 'raw']),
            # Robot 36 line timing: new (end-of-sync reference + offset fix) or old, Jase 2026-11-30
            ('rx_timing', 'RX TIMING', 'cycle', ['new', 'old']),
        ]),
        '_g_network': ('NETWORK', [
            ('_wifi', 'WIFI', 'action', None),
            ('_device', 'DEVICE INFO', 'action', None),
        ]),
        # common/updater.py: manual only, never during RX/TX, auto-rollback.
        # RESTORE PREVIOUS shows only when a backup is kept.
        '_g_update': ('UPDATE', [
            ('_upd_version', 'VERSION', 'info', None),
            ('_upd_check', 'CHECK FOR UPDATES', 'action', None),
            # UPDATE FROM USB removed (Jase, 2026-12-03: never needed)
            ('_upd_restore', 'RESTORE PREVIOUS', 'action', None),
        ]),
    }

    def _group_defs(self):
        """Rows of the open group, hiding rows whose master switch is off."""
        hide = set()
        if str(self.settings.get('rx_adv_proc', 'on')).lower() != 'on':
            hide.update(('rx_sharpness', 'rx_color', 'rx_timing'))
        if str(self.settings.get('bluetooth', 'off')).lower() != 'on':
            hide.update(('_bt', '_kb', '_cas', '_radio'))
        if str(self.settings.get('lock_screen', 'off')).lower() != 'on':
            hide.update(('_lock_code', 'lock_after'))
        if str(self.settings.get('haptic', 'on')).lower() != 'on':
            hide.add('haptic_strength')
        if str(self.settings.get('malfunction', 'off')).lower() != 'on':
            hide.update(('malfunction_freq', 'malfunction_severity', '_g_faults'))
        if self.group == '_g_update' and not updater.has_backup():
            hide.add('_upd_restore')
        _, defs = self.GROUPS.get(self.group, ('', []))
        return [self._scan_label(d) for d in defs if d[0] not in hide]

    def _scan_name(self):
        """'SCAN LINE' or 'HUM BAR', whichever SCAN EFFECT is set to."""
        return 'HUM BAR' if str(self.settings.get('crt_scan_style', 'scan line')).lower() == 'hum bar' else 'SCAN LINE'

    def _scan_label(self, d):
        """Row names that follow SCAN EFFECT (Jase): the submenu row is called
        SCAN LINE or HUM BAR, and so are its rows (HUM BAR SPEED ...)."""
        key, name, stype, opts = d
        if key == '_g_scan':
            return (key, self._scan_name(), stype, opts)
        if key in ('crt_scanline_alpha', 'crt_scanline_height', 'crt_scanline_speed'):
            return (key, f"{self._scan_name()} {name}", stype, opts)
        return d

    def _group_title(self):
        if self.group == '_g_scan':
            return self._scan_name()
        return self.GROUPS.get(self.group, ('SETTINGS', []))[0]

    ROLODEX_WRAP_MIN = 7     # lists this long show repeating rows as they wrap

    def _proc_anchor(self):
        """Keep the group selection valid after the list changed length,
        without the wrapped scroll position jumping."""
        n = max(1, len(self._group_defs()))
        sel = max(0, min(self.proc_sel, n - 1))
        shift = sel - self.proc_target
        self.proc_sel = sel
        self.proc_target = sel
        self.proc_scroll += shift

    def _back_to_group(self):
        self.view = VIEW_PROC if self.group else VIEW_LIST

    def _defs(self):
        if self.view == VIEW_PROC:
            return self._group_defs()
        return self.SETTING_DEFS

    def __init__(self, screen, master_settings=None):
        super().__init__(screen, master_settings)

        # Copy settings so we can edit without saving immediately
        self.settings = dict(master_settings) if master_settings else dict(config.DEFAULT_MASTER_SETTINGS)
        self.selected_index = 0
        self.target = 0          # unwrapped position (the list wraps around)
        self.pulse_time = 0
        self.dirty = False  # Track if settings changed
        self._theme_at_open = self.settings.get('color_scheme', 'amber')

        self.font_title_big = pygame.font.Font(None, 48)
        self.font_value = pygame.font.Font(None, 28)
        self.font_row = pygame.font.Font(None, 25)
        self._sel_fonts = {}
        self.scroll = 0.0
        self.letter_spacing = 2
        self.box_pad_x = 14
        self.box_pad_y = 6
        self.outline_color = _tc((150, 90, 0))
        self.fill_color = config.COLOR_TEXT
        self.fill_alpha = 160
        self.pulse_speed = 6.8
        self.pulse_amount = 0.10
        self.render_in_time = 0.0
        self.render_in_duration = 0.75
        self.render_in_active = False

        # sub views (WIFI, DEVICE INFO)
        self.view = VIEW_LIST
        self.group = None            # open group (key in GROUPS)
        self.proc_sel = 0            # selection inside the open group
        self.proc_target = 0         # unwrapped position (the group list wraps too)
        self.group_stack = []        # parent groups of a nested group (FAULT TYPES)
        self.proc_scroll = 0.0
        self.wants_text = False      # main.py sends raw key events while True
        self.net = {'ssid': None, 'ip': None, 'host': netinfo.hostname(),
                    'user': netinfo.username()}
        self.networks = []
        self.scanning = False
        self.wifi_sel = 0
        self.wifi_scroll = 0.0
        self.saved = []              # saved Wi-Fi networks (netinfo.saved_networks)
        self.wifi_net = None         # saved network whose menu is open
        self.wifi_net_sel = 0
        self.wifi_ask_sel = 0
        self.pw_ssid = ''
        self.pw_text = ''
        self.msg = ''
        self.busy = False
        self._last_net = 0.0
        self._refresh_net()
        # Bluetooth (common/bt_audio.py)
        self.bt_devices = []
        self.bt_pcms = {}
        self.bt_scanning = False
        self.bt_sel = 0
        self.bt_dev = None           # device whose CONNECT / FORGET menu is open
        self.bt_dev_sel = 0
        self.bt_ask_sel = 0
        self.bt_scroll = 0.0
        self.bt_busy = False
        self.bt_msg = ''
        self.kb_mode = False         # BT list opened from KEYBOARD: keyboards only
        self.cas_mode = False        # BT list opened from CASSETTE MEMORY: players only
        self.rm = {}                 # RADIO MODEM view state (see _rm_*)
        self._last_bt = 0.0
        self.shared_state = None     # set by the state manager (mesh radio busy check)
        self.upd = {}                # UPDATE view state (see _upd_*)
        if str(self.settings.get('bluetooth', 'off')).lower() == 'on':
            self._refresh_bt()

    # ─── background helpers ─────────────────────────────────────────────────

    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _refresh_net(self):
        self._last_net = time.time()

        def work():
            self.net['ssid'] = netinfo.current_ssid()
            self.net['ip'] = netinfo.ip_address()
        self._bg(work)

    def _start_scan(self):
        if self.scanning:
            return
        self.scanning = True

        def work():
            self.saved = netinfo.saved_networks()
            self.networks = netinfo.scan()
            self.saved = netinfo.saved_networks()
            self.scanning = False
            self.wifi_sel = min(self.wifi_sel, len(self._wifi_rows()))
        self._bg(work)

    def _refresh_saved(self):
        def work():
            self.saved = netinfo.saved_networks()
            if self.wifi_net:
                # keep the open menu in step (AUTO RECONNECT / connected)
                for n in self.saved:
                    if n['uuid'] == self.wifi_net['uuid']:
                        self.wifi_net = dict(n)
        self._bg(work)

    def _wifi_rows(self):
        """WIFI list rows after RESCAN: networks in range (strongest first),
        then saved networks that are out of range.
        Each row: (ssid, signal or None, secured, saved dict or None)."""
        by_ssid = {}
        for n in self.saved:
            # the connected / auto-reconnecting profile wins if two share a name
            if n['ssid'] not in by_ssid or n['active'] or (n['auto'] and not by_ssid[n['ssid']]['active']):
                by_ssid[n['ssid']] = n
        rows, seen = [], set()
        for ssid, sig, secured in self.networks:
            rows.append((ssid, sig, secured, by_ssid.get(ssid)))
            seen.add(ssid)
        for n in self.saved:
            if n['ssid'] not in seen and by_ssid.get(n['ssid']) is n:
                rows.append((n['ssid'], None, True, n))
                seen.add(n['ssid'])
        return rows

    def _wifi_actions(self):
        n = self.wifi_net or {}
        connected = n.get('active') or (self.net.get('ssid') and self.net.get('ssid') == n.get('ssid'))
        # (no BACK row: holding the knob goes back)
        return [('_wconn', 'DISCONNECT' if connected else 'CONNECT'),
                ('_wauto', 'AUTO RECONNECT: ' + ('ON' if n.get('auto') else 'OFF')),
                ('_wforget', 'FORGET')]

    WIFI_ASK_ITEMS = [('_no', 'NO'), ('_yes', 'YES, FORGET')]

    def _wifi_job(self, start_msg, fn, done_msg=None):
        """Run a saved-network action in the background on the message view."""
        self.view = VIEW_WIFI_MSG
        self.busy = True
        self.msg = start_msg

        def work():
            ok, m = fn()
            self.msg = (done_msg or m) if ok else m
            self.saved = netinfo.saved_networks()
            self.busy = False
            self._refresh_net()
        self._bg(work)

    def _wifi_net_select(self):
        acts = self._wifi_actions()
        act = acts[self.wifi_net_sel % len(acts)][0]
        n = self.wifi_net or {}
        if act == '_wconn':
            if 'DISCONNECT' == acts[0][1]:
                self._wifi_job("DISCONNECTING...", netinfo.disconnect,
                               "DISCONNECTED" + (" UNTIL RESTART" if any(s['auto'] for s in self.saved) else ""))
            else:
                ssid = n.get('ssid', '')
                self._wifi_job(f"CONNECTING TO {ssid[:16]}...", lambda: netinfo.connect_saved(n['uuid']),
                               f"CONNECTED TO {ssid[:16]}")
        elif act == '_wauto':
            on = not n.get('auto')
            ok, m = netinfo.set_autoconnect(n['uuid'], on)
            if ok:
                n['auto'] = on
                for s in self.saved:
                    if s['uuid'] == n['uuid']:
                        s['auto'] = on
            else:
                self.msg, self.busy = m, False
                self.view = VIEW_WIFI_MSG
        elif act == '_wforget':
            self.wifi_ask_sel = 0
            self.view = VIEW_WIFI_ASK

    def _connect(self, ssid, password):
        self.view = VIEW_WIFI_MSG
        self.wants_text = False
        self.busy = True
        self.msg = f"CONNECTING TO {ssid}..."

        def work():
            ok, m = netinfo.connect(ssid, password)
            self.msg = m if not ok else f"CONNECTED TO {ssid}"
            self.saved = netinfo.saved_networks()
            self.busy = False
            self._refresh_net()
        self._bg(work)

    def _refresh_bt(self, trust=False):
        self._last_bt = time.time()

        def work():
            from ..common import bt_audio
            if trust:
                bt_audio.trust_new()
            self.bt_devices = bt_audio.devices()
            self.bt_pcms = bt_audio.pcms(max_age=0)
            self.bt_sel = min(self.bt_sel, len(self._bt_list()))
        self._bg(work)

    def _bt_scan(self):
        if self.bt_scanning:
            return
        self.bt_scanning = True

        def work():
            from ..common import bt_audio
            self.bt_devices = bt_audio.scan(10)
            self.bt_scanning = False
            self.bt_sel = min(self.bt_sel, len(self._bt_list()))
        self._bg(work)

    def _bt_actions(self):
        d = self.bt_dev or {}
        acts = [('_conn', 'DISCONNECT' if d.get('connected') else 'CONNECT')]
        dual = self._bt_is_dual(d)
        if d.get('paired') or d.get('connected') or dual:
            if d.get('kind') != 'keyboard':
                acts.append(('_dual', '2-SIDED: ' + ('YES' if dual else 'NO')))
            acts.append(('_forget', 'FORGET'))
        # (no BACK row: holding the knob goes back, Jase 2026-12-02)
        return acts

    @staticmethod
    def _bt_is_dual(d):
        try:
            from ..common import bt_audio
            return bt_audio.is_dual(d.get('mac', ''))
        except Exception:
            return False

    # "2-SIDED DEVICE?" asked when pairing a NEW device (Jase 2026-11-30):
    # YES = one address with two sides that pair separately (QFX RETRO-1980)
    ASK_ITEMS = [('_no', 'NO'), ('_yes', 'YES')]     # BACK row removed (Jase, 2026-12-02)

    def _bt_set_dual(self, d, on):
        from ..common import bt_audio
        bt_audio.set_dual(d['mac'], d.get('name', ''), on)

    def _bt_forget(self, dev):
        """Unpair a device so it can be paired fresh (or not at all)."""
        self.view = VIEW_BT_MSG
        self.bt_busy = True
        name = dev['label'][:18].upper()
        self.bt_msg = f"FORGETTING {name}..."

        def work():
            from ..common import bt_audio
            ok = bt_audio.forget(dev['mac'])
            self.bt_msg = f"FORGOT {name}" if ok else "FORGET FAILED"
            self.bt_busy = False
            self._refresh_bt()
        self._bg(work)

    @staticmethod
    def _bt_role_note(dev):
        """What the device does for Atlas, in the QFX's own switch words too."""
        role = dev.get('role')
        if role == 'tx':
            return "RX: ATLAS SENDS TO IT (QFX BLUE)"
        if role == 'rx':
            return "TX: IT SENDS TO ATLAS (QFX GREEN)"
        return ""

    def _bt_pick(self, dev):
        """Connect (pairing first if needed) or disconnect a device."""
        self.view = VIEW_BT_MSG
        self.bt_busy = True
        name = dev['name'][:16].upper()
        self.bt_msg = (f"DISCONNECTING {name}..." if dev['connected']
                       else f"CONNECTING TO {name}...")

        def show_code(code):
            # the keyboard wants this number typed on it (then Enter)
            self.bt_msg = f"TYPE {code} THEN ENTER\nON THE KEYBOARD"

        def work():
            from ..common import bt_audio
            if dev['connected']:
                bt_audio.disconnect(dev['mac'])
                self.bt_msg = f"DISCONNECTED {name}"
            elif dev.get('kind') == 'keyboard':
                ok, m = bt_audio.pair_keyboard(dev['mac'], on_code=show_code)
                self.bt_msg = f"{m}\n{name}" if ok else m
            else:
                ok, m = bt_audio.connect(dev['mac'])
                self.bt_msg = f"{m} {name}" if ok else m
            self.bt_busy = False
            self._refresh_bt()
        self._bg(work)

    # Labels follow the DEVICE's own switch names (Jase, 2026-11-29), the
    # reverse of Atlas's direction: TX = the device transmits to Atlas
    # (Atlas receives; QFX TX/green), RX = the device receives from Atlas
    # (Atlas sends; QFX RX/blue). Label only, routing is unchanged.
    _ROLE_LABEL = {'rx': 'TX', 'tx': 'RX'}

    def _bt_dir(self, mac):
        """TX (device sends audio to Atlas), RX (Atlas plays into it) or ''."""
        p = self.bt_pcms or {}
        if p.get('capture_mac') == mac:
            return 'TX'
        if p.get('playback_mac') == mac:
            return 'RX'
        return ''

    def _bt_tag(self, d):
        return self._bt_dir(d['mac']) or self._ROLE_LABEL.get(d.get('role') or '', '')

    def _bt_idle_hint(self):
        """Nothing connected. With a two-sided player (QFX) known, say what
        each switch position needs: TX connects by itself, RX needs CONNECT."""
        try:
            from ..common import bt_audio
            if bt_audio._dual():
                return "TX: AUTO   RX: PRESS CONNECT"
        except Exception:
            pass
        return "NOT CONNECTED"

    def _bt_list(self):
        """Devices in the BT list: KEYBOARD shows keyboards (and mice, which
        are refused), BT DEVICE shows everything as before."""
        if self.kb_mode:
            return [d for d in self.bt_devices if d.get('kind') in ('keyboard', 'pointer')]
        if self.cas_mode:
            # players: not keyboards / mice, not the radio modem fob, not
            # headset-type devices (the radio modem's earpiece)
            return [d for d in self.bt_devices
                    if d.get('kind') not in ('keyboard', 'pointer')
                    and not self._is_radio_dev(d)]
        return self.bt_devices

    @staticmethod
    def _is_radio_dev(d):
        try:
            from ..common import radio_modem
            c = radio_modem.config() or {}
            return (d.get('mac') in (radio_modem._state.get('fob'), c.get('ear_mac'))
                    or d.get('name', '').upper().startswith(('YHD_BTA', 'KST_')))
        except Exception:
            return False

    def _bt_title(self):
        if self.kb_mode:
            return "KEYBOARD"
        if self.cas_mode:
            return "CASSETTE MEMORY"
        return "BLUETOOTH"

    def _kb_connected_label(self):
        for d in self.bt_devices:
            if d['connected'] and d.get('kind') == 'keyboard':
                return d['name'][:14].upper()
        return 'NONE'

    def _cas_connected_label(self):
        for d in self.bt_devices:
            if (d['connected'] and d.get('kind') not in ('keyboard', 'pointer')
                    and not self._is_radio_dev(d)):
                tag = self._bt_tag(d)
                return (d['name'][:10] + (' ' + tag if tag else '')).upper()
        return 'NONE'

    def _bt_connected_label(self):
        for d in self.bt_devices:
            if d['connected'] and d.get('kind') != 'keyboard':
                tag = self._bt_tag(d)
                return (d['name'][:10] + (' ' + tag if tag else '')).upper()
        return 'NONE'

    # ─── input ──────────────────────────────────────────────────────────────

    def handle_rotary(self, direction):
        if self.view == VIEW_LIST:
            self.target += direction
            self.selected_index = self.target % len(self._defs())
            self.render_in_time = time.time()
            self.render_in_active = True
        elif self.view == VIEW_PROC:
            # every list wraps around (Jase, 2026-12-01)
            n = max(1, len(self._group_defs()))
            self.proc_target += direction
            self.proc_sel = self.proc_target % n
            if n < self.ROLODEX_WRAP_MIN and not 0 <= self.proc_target < n:
                # short list (no repeating rows on screen): come round from
                # the other end, sliding in from beyond it
                self.proc_target = self.proc_sel
                self.proc_scroll = float(self.proc_sel - direction)
            self.render_in_time = time.time()
            self.render_in_active = True
        elif self.view == VIEW_WIFI:
            n = len(self._wifi_rows()) + 1      # +1 = RESCAN
            self.wifi_sel = (self.wifi_sel + direction) % n
        elif self.view == VIEW_WIFI_NET:
            self.wifi_net_sel = (self.wifi_net_sel + direction) % len(self._wifi_actions())
        elif self.view == VIEW_WIFI_ASK:
            self.wifi_ask_sel = (self.wifi_ask_sel + direction) % len(self.WIFI_ASK_ITEMS)
        elif self.view == VIEW_BT:
            n = len(self._bt_list()) + 1        # +1 = SCAN
            self.bt_sel = (self.bt_sel + direction) % n
        elif self.view == VIEW_BT_DEV:
            self.bt_dev_sel = (self.bt_dev_sel + direction) % len(self._bt_actions())
        elif self.view == VIEW_BT_ASK:
            self.bt_ask_sel = (self.bt_ask_sel + direction) % len(self.ASK_ITEMS)
        elif self.view == VIEW_RADIO and self.rm.get('items'):
            self.rm['sel'] = (self.rm['sel'] + direction) % len(self.rm['items'])
        elif self.view == VIEW_UPDATE and self.upd.get('items'):
            self.upd['sel'] = (self.upd['sel'] + direction) % len(self.upd['items'])

    def handle_select(self):
        if self.view == VIEW_WIFI:
            if self.wifi_sel == 0:
                self._start_scan()
                return
            rows = self._wifi_rows()
            if self.wifi_sel - 1 < len(rows):
                ssid, _, secured, saved = rows[self.wifi_sel - 1]
                if saved:
                    # saved network: CONNECT/DISCONNECT, AUTO RECONNECT, FORGET
                    self.wifi_net = dict(saved)
                    self.wifi_net_sel = 0
                    self.view = VIEW_WIFI_NET
                elif secured:
                    self.pw_ssid, self.pw_text = ssid, ''
                    self.view = VIEW_WIFI_PW
                    self.wants_text = True
                    self._open_pw_ring()
                else:
                    self._connect(ssid, None)
            return
        if self.view == VIEW_WIFI_MSG:
            if not self.busy:
                self.view = VIEW_WIFI
            return
        if self.view == VIEW_WIFI_NET:
            self._wifi_net_select()
            return
        if self.view == VIEW_WIFI_ASK:
            act = self.WIFI_ASK_ITEMS[self.wifi_ask_sel % len(self.WIFI_ASK_ITEMS)][0]
            if act == '_no':
                self.view = VIEW_WIFI_NET
                return
            n = self.wifi_net or {}
            self.wifi_net = None
            self.wifi_sel = 0
            self._wifi_job("FORGETTING...", lambda: netinfo.forget(n['uuid']),
                           f"FORGOT {n.get('ssid', '')[:18]}")
            return
        if self.view == VIEW_BT:
            if self.bt_sel == 0:
                self._bt_scan()
            elif self.bt_sel - 1 < len(self._bt_list()):
                dev = dict(self._bt_list()[self.bt_sel - 1])
                if dev.get('kind') == 'pointer':
                    # mice / trackpads are not allowed (Jase, 2026-12-05)
                    self.bt_msg = "MICE ARE NOT ALLOWED"
                    self.bt_busy = False
                    self.view = VIEW_BT_MSG
                    return
                # device menu: CONNECT / DISCONNECT, FORGET, BACK
                self.bt_dev = dev
                self.bt_dev_sel = 0
                self.view = VIEW_BT_DEV
            return
        if self.view == VIEW_BT_DEV:
            act = self._bt_actions()[self.bt_dev_sel % len(self._bt_actions())][0]
            d = self.bt_dev or {}
            if (act == '_conn' and not d.get('connected') and not d.get('paired')
                    and not self._bt_is_dual(d) and d.get('kind') != 'keyboard'):
                # new device: ask once whether it is 2-sided
                self.bt_ask_sel = 0
                self.view = VIEW_BT_ASK
            elif act == '_conn':
                self._bt_pick(self.bt_dev)
            elif act == '_dual':
                self._bt_set_dual(d, not self._bt_is_dual(d))
            elif act == '_forget':
                self._bt_forget(self.bt_dev)
            else:
                self.view = VIEW_BT
            return
        if self.view == VIEW_BT_MSG:
            if not self.bt_busy:
                self.view = VIEW_BT
            return
        if self.view == VIEW_BT_ASK:
            act = self.ASK_ITEMS[self.bt_ask_sel % len(self.ASK_ITEMS)][0]
            if act == '_back':
                self.view = VIEW_BT_DEV
                return
            self._bt_set_dual(self.bt_dev, act == '_yes')
            self._bt_pick(self.bt_dev)
            return
        if self.view == VIEW_INFO:
            self._back_to_group()
            return
        if self.view == VIEW_UPDATE:
            self._upd_select()
            return
        if self.view == VIEW_RADIO:
            self._rm_select()
            return

        if self.view == VIEW_PROC:
            gdefs = self._group_defs()
            self._proc_anchor()
            key, _, stype, options = gdefs[self.proc_sel]
        else:
            defs = self._defs()
            self.selected_index %= len(defs)
            key, _, stype, options = defs[self.selected_index]

        if stype == 'info':
            return

        if stype == 'group':
            if key == '_g_update':
                self._upd_show_result()
            if self.view == VIEW_PROC and self.group:
                # a group inside a group: remember where to come back to
                self.group_stack.append((self.group, self.proc_sel))
            self.group = key
            self.proc_sel = 0
            self.proc_target = 0
            self.proc_scroll = 0.0
            self.view = VIEW_PROC
            self.render_in_time = time.time()
            self.render_in_active = True
            return

        if stype == 'action':
            if key == '_lock_code':
                from ..common.lock_screen import LockPad
                self.lock_pad = LockPad(mode='set', y=250)
                self.lock_pad.show()
                self.view = VIEW_LOCK_CODE
                self.wants_text = True        # raw keys + dial pulses come here
                return
            if key == '_kb':
                # keyboards only; Atlas connects to them, so no need to be
                # discoverable (Jase, 2026-12-05)
                self.kb_mode = True
                self.view = VIEW_BT
                self.bt_sel = 0
                self._refresh_bt()
                if not any(d.get('kind') == 'keyboard' for d in self.bt_devices):
                    self._bt_scan()
                return
            if key == '_radio':
                self._rm_open()
                return
            if key in ('_bt', '_cas'):
                from ..common import bt_audio
                self.kb_mode = False
                self.cas_mode = key == '_cas'
                self.view = VIEW_BT
                self.bt_sel = 0
                bt_audio.set_discoverable(True)   # so the player can find Atlas too
                self._refresh_bt()
                if not self.bt_devices:
                    self._bt_scan()
                return
            if key in ('_upd_check', '_upd_restore'):
                self._upd_start(key)
                return
            if key == '_wifi':
                self.view = VIEW_WIFI
                self.wifi_sel = 0
                self._preload_ring_frames()
                self._refresh_net()
                self._refresh_saved()
                if not self.networks:
                    self._start_scan()
            elif key == '_device':
                self.view = VIEW_INFO
                self._refresh_net()
            return

        if stype == 'toggle':
            self.settings[key] = not self.settings.get(key, False)
            self.dirty = True

        elif stype == 'cycle':
            current = self.settings.get(key, options[0])
            idx = options.index(current) if current in options else 0
            self.settings[key] = options[(idx + 1) % len(options)]
            self.dirty = True
            if self.view == VIEW_PROC:
                # the group list grows/shrinks with its master switch
                self._proc_anchor()
            if key in ('bluetooth', 'rx_adv_proc', 'lock_screen') and self.view == VIEW_LIST:
                # the list grows/shrinks (BT DEVICE / SSTV PICTURE PROC rows):
                # re-anchor the wrapped position so the knob keeps its place
                shift = self.selected_index - self.target
                self.target += shift
                self.scroll += shift
            if key == 'bluetooth':
                from ..common import bt_audio
                bt_audio.set_enabled(self.settings[key] == 'on')
                self.bt_devices, self.bt_pcms = [], {}
                if self.settings[key] == 'on':
                    self._refresh_bt()
            if key == 'color_scheme':
                from ..common import theme
                theme.set_theme(self.settings[key])   # preview right away
            if key in ('haptic', 'haptic_strength'):
                # feel the new strength straight away
                try:
                    from ..common import haptic
                    haptic.apply_settings(self.settings)
                    if self.settings.get('haptic', 'on') == 'on':
                        haptic.test()
                except Exception:
                    pass

        elif stype == 'range':
            lo, hi, step = options
            current = self.settings.get(key, lo)
            new_val = current + step
            if new_val > hi:
                new_val = lo
            self.settings[key] = new_val
            self.dirty = True

        elif stype == 'range_float':
            lo, hi, step = options
            current = self.settings.get(key, lo)
            new_val = round(current + step, 4)
            if new_val > hi:
                new_val = lo
            self.settings[key] = new_val
            self.dirty = True
        self._preview()

    # ─── T9 ring for the Wi-Fi password (Jase, 2026-11-30) ──────────────────
    # The same ring as Comm / Teletype (comm_terminal/lora/screens/t9_ring.py),
    # SEND labelled DONE = connect, CNCL = back to the network list. Typing a
    # letter on a USB keyboard switches to the plain keyboard box as before.

    def _preload_ring_frames(self):
        def work():
            try:
                from ..teletype import t9_draft
                self._ring_frames = t9_draft.preload_frames(self.screen)
            except Exception as e:
                print(f"[SETTINGS] T9 ring preload failed: {e}")
        if not getattr(self, '_ring_frames', None):
            self._bg(work)

    def _open_pw_ring(self):
        self.pw_ring_open = False
        if _keyboard_connected():
            return      # keyboard connected: type in the plain box, no ring (Jase, 2026-12-05)
        try:
            if getattr(self, 'pw_ring', None) is None:
                from ..teletype.t9_draft import DraftRing
                self.pw_ring = DraftRing(self.screen, self._pw_ring_done, self._pw_ring_cancel)
            self.pw_ring.use_frames(getattr(self, '_ring_frames', None))
            self.pw_ring.open(self.pw_text)
            self.pw_ring_open = True
        except Exception as e:           # ring unavailable: keyboard only
            print(f"[SETTINGS] T9 ring unavailable: {e}")

    def _pw_ring_done(self, text):
        self.pw_ring_open = False
        self.pw_text = text
        self._connect(self.pw_ssid, self.pw_text)

    def _pw_ring_cancel(self):
        self.pw_ring_open = False
        self.view = VIEW_WIFI
        self.wants_text = False

    def _pw_ring_event(self, event):
        from ..common.input_handler import remap_arrows
        ring = self.pw_ring
        event = remap_arrows(event, vertical=True)
        if event.type == pygame.KEYUP:
            ring.handle_keyup(event)
            return
        if event.type != pygame.KEYDOWN:
            return
        ch = getattr(event, 'unicode', '') or ''
        if getattr(event, 'dial', False) and len(ch) == 1:
            ring.type_char(ch)              # rotary dial digit
            return
        if (len(ch) == 1 and ch.isprintable() and ch != ' '
                and event.key not in (pygame.K_RETURN, pygame.K_KP_ENTER)):
            # a USB keyboard is being used: carry on in the keyboard box
            self.pw_text = ring.text_so_far() + ch
            self.pw_ring_open = False
            return
        if event.key == pygame.K_BACKSPACE:
            ring.delete()
            return
        ring.handle_key(event)

    def handle_text_event(self, event):
        """Raw keyboard events while typing a Wi-Fi password (or the dial /
        keys while setting the LOCK CODE)."""
        if self.view == VIEW_RADIO:
            self._rm_text(event)
            return
        if self.view == VIEW_LOCK_CODE:
            pad = self.lock_pad
            if (event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE)
                    and not pad.digits and pad.anim is None and pad.live is None):
                self._back_to_group()          # nothing entered: code unchanged
                self.wants_text = False
                return
            pad.handle_event(event)
            return
        if self.view == VIEW_WIFI_PW and getattr(self, 'pw_ring_open', False):
            self._pw_ring_event(event)
            return
        if event.type != pygame.KEYDOWN:
            return
        if event.key == pygame.K_ESCAPE:
            self.view = VIEW_WIFI
            self.wants_text = False
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._connect(self.pw_ssid, self.pw_text)
        elif event.key == pygame.K_BACKSPACE:
            self.pw_text = self.pw_text[:-1]
        else:
            ch = getattr(event, 'unicode', '') or ''
            if len(ch) == 1 and ch.isprintable() and len(self.pw_text) < 63:
                self.pw_text += ch

    def _preview(self):
        """Show CRT changes right away, here and in every program."""
        if self.view == VIEW_LIST and self._defs()[self.selected_index % len(self._defs())][0] == 'volume':
            from ..common import bootsound
            self._bg(lambda: bootsound.set_volume(self.settings.get('volume', 100)))
        from ..common import theme
        theme.apply_crt(self.settings)
        try:
            from ..common import screen_power
            screen_power.apply_settings(self.settings)
        except Exception:
            pass
        try:
            from ..common import lock_screen
            lock_screen.apply_settings(self.settings)
        except Exception:
            pass
        try:
            from ..common import malfunction
            malfunction.apply_settings(self.settings)
        except Exception:
            pass
        try:
            from ..common import haptic
            haptic.apply_settings(self.settings)
        except Exception:
            pass
        if hasattr(self, 'crt') and hasattr(self.crt, 'update_settings'):
            self.crt.update_settings(self.settings)

    def handle_back(self):
        if self.view == VIEW_RADIO:
            self._rm_back()
            return
        if self.view == VIEW_UPDATE:
            self._upd_back()
            return
        if self.view == VIEW_PROC and self.group_stack:
            self.group, self.proc_sel = self.group_stack.pop()   # back to SPFX
            self.proc_target = self.proc_sel
            self.proc_scroll = float(self.proc_sel)
            self.render_in_time = time.time()
            self.render_in_active = True
            return
        if self.view == VIEW_PROC:
            self.view = VIEW_LIST          # back to Settings at the same row
            self.group = None
            return
        if self.view in (VIEW_WIFI, VIEW_INFO):
            self._back_to_group()
            return
        if self.view == VIEW_BT:
            from ..common import bt_audio
            if not self.kb_mode:
                bt_audio.set_discoverable(False)
            self.kb_mode = False
            self.cas_mode = False
            self._back_to_group()
            return
        if self.view == VIEW_BT_MSG:
            if not self.bt_busy:
                self.view = VIEW_BT
            return
        if self.view == VIEW_BT_DEV:
            self.view = VIEW_BT
            return
        if self.view == VIEW_BT_ASK:
            self.view = VIEW_BT_DEV
            return
        if self.view == VIEW_WIFI_MSG:
            if not self.busy:
                self.view = VIEW_WIFI
            return
        if self.view == VIEW_WIFI_NET:
            self.view = VIEW_WIFI
            return
        if self.view == VIEW_WIFI_ASK:
            self.view = VIEW_WIFI_NET
            return
        if self.view == VIEW_WIFI_PW:
            self.view = VIEW_WIFI
            self.wants_text = False
            return
        """Return to main menu, saving if changed"""
        if self.dirty:
            config.save_master_settings(self.settings)
            if self.settings.get('color_scheme') != self._theme_at_open:
                self._switch_boot_static(self.settings.get('color_scheme', 'amber'))
        self.transition_data = {'_settings_updated': True, '_new_settings': self.settings}
        self.next_state = config.STATE_MAIN_MENU

    def _switch_boot_static(self, theme_name):
        """The power-on static matches THEME. Rebuilding the boot image takes
        a minute or two on the Pi, so it runs in the background."""
        import os
        import subprocess
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              'boot', 'apply_boot_theme.sh')
        if not os.path.exists(script):
            return
        try:
            subprocess.Popen(['sudo', '-n', script, theme_name], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception as e:
            print(f"[SETTINGS] boot static switch failed: {e}")

    def get_settings(self):
        """Return current settings dict"""
        return self.settings

    def update(self, dt):
        self.pulse_time += dt
        if self.view == VIEW_UPDATE:
            self._upd_update()
        if self.view == VIEW_RADIO:
            self._rm_update()
        if self.view == VIEW_LOCK_CODE and self.lock_pad.update() == 'done':
            self.settings['lock_code'] = self.lock_pad.entered
            self.dirty = True
            self._back_to_group()
            self.wants_text = False
            self._preview()
        k = min(1.0, dt * 12.0)
        self.scroll += (self.target - self.scroll) * k
        if abs(self.target - self.scroll) < 0.01:
            self.scroll = float(self.target)
        self.wifi_scroll += (self.wifi_sel - self.wifi_scroll) * k
        self.proc_scroll += (self.proc_target - self.proc_scroll) * k
        self.bt_scroll += (self.bt_sel - self.bt_scroll) * k
        if (self.view in (VIEW_LIST, VIEW_PROC, VIEW_BT) and not self.bt_scanning and not self.bt_busy
                and str(self.settings.get('bluetooth', 'off')).lower() == 'on'
                and time.time() - self._last_bt > 3.0):
            self._refresh_bt(trust=self.view == VIEW_BT)
        if self.render_in_active and time.time() - self.render_in_time > self.render_in_duration:
            self.render_in_active = False
        if time.time() - self._last_net > 6.0 and self.view in (VIEW_LIST, VIEW_PROC, VIEW_INFO, VIEW_WIFI):
            self._refresh_net()

    # Main menu look (outlined spaced letters + CRT render-in on the selected
    # row), borrowed from MainMenuScreen so both screens match.
    _draw_outlined_text = MainMenuScreen._draw_outlined_text
    _draw_render_in_text = MainMenuScreen._draw_render_in_text
    _spaced_text_width = MainMenuScreen._spaced_text_width
    _line_pulse = MainMenuScreen._line_pulse
    _pulsed_fill = MainMenuScreen._pulsed_fill

    # ─── drawing ────────────────────────────────────────────────────────────

    def _value_str(self, key, stype, value):
        if key == '_upd_version':
            return updater.show_tag(updater.installed_tag())
        if key == '_upd_restore':
            return updater.show_tag(updater.backup_tag())
        if key == '_upd_check':
            return ''
        if key == '_wifi':
            return (self.net.get('ssid') or 'OFF')[:14].upper()
        if key == '_device':
            return self.net.get('ip') or 'NO IP'
        if key == '_bt':
            return self._bt_connected_label()
        if key == '_kb':
            return self._kb_connected_label()
        if key == '_cas':
            return self._cas_connected_label()
        if key == '_radio':
            return self._rm_label()
        if stype == 'group':
            return '>'
        if key == '_lock_code':
            return '****'
        if stype == 'toggle':
            return "ON" if value else "OFF"
        if key == 'color_scheme':
            return {'amber': 'AMBER', 'green': 'GREEN', 'bw': 'B/W'}.get(value, str(value).upper())
        if stype == 'cycle':
            return str(value).upper()
        if key == 'volume':
            return f"{int(value)}%"
        if stype == 'range':
            return str(int(value))
        if key == 'crt_scanline_speed':
            return f"{float(value):.1f}"
        if stype == 'range_float':
            return f"{value:.3f}"
        return str(value)

    def _sel_font(self, size):
        f = self._sel_fonts.get(size)
        if f is None:
            f = self._sel_fonts[size] = pygame.font.Font(None, size)
        return f

    def _half_width(self, y):
        return min(self.ROW_HALF_MAX, int(math.sqrt(max(0, 232 ** 2 - (y - self.center_y) ** 2))) - 28)

    def _draw_title(self, text, font=None):
        self._draw_outlined_text(text, self.center_x, self.TITLE_Y, font or self.font_title_big,
                                 pulse=self._line_pulse(0), spaced=True)

    def _draw_rolodex(self, items, scroll, selected, render_in=False):
        """items: [(name, value)]; scroll: float position; selected: index.
        Wraps around when there are enough items to fill the window."""
        n = len(items)
        if n == 0:
            return
        cy = self.center_y + self.CENTER_OFFSET
        wrap = n >= self.ROLODEX_WRAP_MIN
        base = int(math.floor(scroll))
        for k in range(base - 4, base + 6):
            if wrap:
                i = k % n
            elif 0 <= k < n:
                i = k
            else:
                continue
            d = k - scroll
            y = cy + d * self.ROW_SPACING + self.SELECTED_GAP * max(-1.0, min(1.0, d))
            name, value = items[i]
            half = self._half_width(y)
            if i == selected and abs(d) < 0.5:
                # selected row: big outlined name on the left, value on the right
                vs = self.font_value.render(value, True, config.COLOR_BRIGHT)
                room = 2 * half - vs.get_width() - 24
                size = 30
                while size > 20 and self._spaced_text_width(name, self._sel_font(size)) > room:
                    size -= 2
                font = self._sel_font(size)
                w = self._spaced_text_width(name, font)
                h = font.get_height()
                name_cx = self.center_x - half + w // 2
                if render_in and self.render_in_active:
                    self._draw_render_in_text(name, name_cx, int(y), font,
                                              w + self.box_pad_x * 2, h + self.box_pad_y * 2)
                else:
                    self._draw_outlined_text(name, name_cx, int(y), font,
                                             pulse=self._line_pulse(i + 1), spaced=True)
                self.screen.blit(vs, vs.get_rect(midright=(self.center_x + half, int(y))))
                box = pygame.Rect(self.center_x - half - self.box_pad_x, int(y) - h // 2 - self.box_pad_y,
                                  2 * half + 2 * self.box_pad_x, h + 2 * self.box_pad_y)
                pygame.draw.rect(self.screen, self.outline_color, box, 1)
                continue
            fade = max(0.35, 1.0 - 0.22 * abs(d))
            edge = min((y - 12 - self.LIST_TOP) / 26.0, (self.LIST_BOTTOM - y - 12) / 26.0)
            if edge <= 0:
                continue
            fade *= min(1.0, edge)
            name_c = tuple(int(c * fade) for c in config.COLOR_DIM)
            val_c = tuple(int(c * fade) for c in config.COLOR_TEXT)
            ns = self.font_row.render(name, True, name_c)
            vs = self.font_row.render(value, True, val_c)
            self.screen.blit(ns, ns.get_rect(midleft=(self.center_x - half, int(y))))
            self.screen.blit(vs, vs.get_rect(midright=(self.center_x + half, int(y))))

    def _footer(self, text):
        return   # (on-screen instructions removed, Jase 2026-11-29)

    def _knob90(self):
        """90-degree knob over the Settings lists (common/knob_abs.py,
        Jase 2026-12-08): the list and each group follow the knob's angle
        inside the fence; other Settings pages keep one click = one row."""
        try:
            from ..common import knob_abs
        except Exception:
            return
        if self.view == VIEW_LIST:
            n = len(self._defs())
            knob_abs.claim(n, lambda: self.selected_index % n, 'settings',
                           set_index=lambda i: self.handle_rotary(i - self.selected_index % n))
        elif self.view == VIEW_PROC:
            n = len(self._group_defs())
            knob_abs.claim(n, lambda: self.proc_sel, f'settings:{self.group}',
                           set_index=lambda i: self.handle_rotary(i - self.proc_sel))

    def render(self):
        self._knob90()
        self.screen.fill(config.COLOR_BG)
        self.fill_color = config.COLOR_TEXT
        self.outline_color = _tc((150, 90, 0))

        if self.view == VIEW_LIST:
            self._draw_title("SETTINGS")
            defs = self._defs()
            items = [(name, self._value_str(key, stype, self.settings.get(key)))
                     for key, name, stype, _ in defs]
            self.screen.set_clip(pygame.Rect(0, self.LIST_TOP, self.width, self.LIST_BOTTOM - self.LIST_TOP))
            self._draw_rolodex(items, self.scroll, self.selected_index % len(defs), render_in=True)
            self.screen.set_clip(None)
            self._footer("SELECT: CHANGE  |  BACK: SAVE & EXIT")
        elif self.view == VIEW_LOCK_CODE:
            self._draw_title("LOCK CODE")
            self.lock_pad.draw(self.screen)
        elif self.view == VIEW_PROC:
            self._draw_title(self._group_title())
            items = [(name, self._value_str(key, stype, self.settings.get(key, (opts or [''])[0])))
                     for key, name, stype, opts in self._group_defs()]
            self.screen.set_clip(pygame.Rect(0, self.LIST_TOP, self.width, self.LIST_BOTTOM - self.LIST_TOP))
            self._draw_rolodex(items, self.proc_scroll, self.proc_sel, render_in=True)
            self.screen.set_clip(None)
        elif self.view == VIEW_WIFI:
            self._draw_title("WIFI")
            cur = self.net.get('ssid')
            status = f"CONNECTED: {cur}" if cur else "NOT CONNECTED"
            if self.scanning:
                status = "SCANNING..."
            s = self.font_row.render(status, True, config.COLOR_DIM)
            self.screen.blit(s, s.get_rect(center=(self.center_x, 112)))
            items = [("RESCAN", "")]
            for ssid, sig, secured, saved in self._wifi_rows():
                mark = '*' if ssid == cur else ''
                if saved:
                    # saved networks: no lock mark (password already stored)
                    val = ('ON ' if ssid == cur else 'SAVED ') + (f"{sig}%" if sig is not None else '')
                else:
                    val = f"{sig}%{' L' if secured else ''}"
                items.append((mark + ssid[:18], val.strip()))
            self.screen.set_clip(pygame.Rect(0, 128, self.width, self.LIST_BOTTOM - 128))
            self._draw_rolodex(items, self.wifi_scroll, self.wifi_sel)
            self.screen.set_clip(None)
            self._footer("SELECT: JOIN  |  L = LOCKED  |  BACK")
        elif self.view == VIEW_BT:
            self._draw_title(self._bt_title())
            if self.kb_mode:
                conn = self._kb_connected_label()
                idle = "NO KEYBOARD CONNECTED"
            else:
                conn = self._bt_connected_label()
                idle = self._bt_idle_hint()
            status = "SCANNING..." if self.bt_scanning else (
                "CONNECTED: " + conn if conn != 'NONE' else idle)
            s = self.font_row.render(status, True, config.COLOR_DIM)
            self.screen.blit(s, s.get_rect(center=(self.center_x, 112)))
            items = [("SCAN", "")]
            for d in self._bt_list():
                # value: the device's own side (TX = it sends to Atlas,
                # RX = Atlas plays into it) + connected / paired
                if d.get('kind') == 'pointer':
                    items.append((d['label'][:19].upper(), 'NO MICE'))
                    continue
                role = 'KEYB' if d.get('kind') == 'keyboard' else self._bt_tag(d)
                state = 'ON' if d['connected'] else ('PAIRED' if d['paired'] else '')
                items.append((d['label'][:19].upper(), ' '.join(x for x in (role, state) if x)))
            self.screen.set_clip(pygame.Rect(0, 128, self.width, self.LIST_BOTTOM - 128))
            self._draw_rolodex(items, self.bt_scroll, self.bt_sel)
            self.screen.set_clip(None)
        elif self.view == VIEW_WIFI_NET:
            n = self.wifi_net or {}
            self._draw_title("WIFI")
            self._text_c(n.get('ssid', '')[:22].upper(), 118, self.font_value, config.COLOR_BRIGHT)
            is_cur = n.get('active') or (self.net.get('ssid') == n.get('ssid'))
            self._text_c("CONNECTED" if is_cur else "SAVED", 146, self.font_small, config.COLOR_DIM)
            items = [(name, '') for _, name in self._wifi_actions()]
            self.screen.set_clip(pygame.Rect(0, 160, self.width, self.LIST_BOTTOM - 160))
            self._draw_rolodex(items, float(self.wifi_net_sel), self.wifi_net_sel)
            self.screen.set_clip(None)
        elif self.view == VIEW_WIFI_ASK:
            n = self.wifi_net or {}
            self._draw_title("FORGET NETWORK?", self._sel_font(40))
            self._text_c(n.get('ssid', '')[:22].upper(), 118, self.font_value, config.COLOR_BRIGHT)
            self._text_c("PASSWORD WILL BE ERASED", 146, self.font_small, config.COLOR_DIM)
            items = [(name, '') for _, name in self.WIFI_ASK_ITEMS]
            self.screen.set_clip(pygame.Rect(0, 160, self.width, self.LIST_BOTTOM - 160))
            self._draw_rolodex(items, float(self.wifi_ask_sel), self.wifi_ask_sel)
            self.screen.set_clip(None)
        elif self.view == VIEW_BT_DEV:
            d = self.bt_dev or {}
            self._draw_title(self._bt_title())
            self._text_c(d.get('label', '')[:22].upper(), 118, self.font_value, config.COLOR_BRIGHT)
            note = self._bt_role_note(d)
            if note:
                self._text_c(note, 146, self.font_small, config.COLOR_DIM)
            items = [(name, '') for _, name in self._bt_actions()]
            self.screen.set_clip(pygame.Rect(0, 160, self.width, self.LIST_BOTTOM - 160))
            self._draw_rolodex(items, float(self.bt_dev_sel), self.bt_dev_sel)
            self.screen.set_clip(None)
        elif self.view == VIEW_BT_ASK:
            d = self.bt_dev or {}
            self._draw_title("2-SIDED DEVICE?", self._sel_font(40))
            self._text_c(d.get('label', '')[:22].upper(), 118, self.font_value, config.COLOR_BRIGHT)
            items = [(name, '') for _, name in self.ASK_ITEMS]
            self.screen.set_clip(pygame.Rect(0, 160, self.width, self.LIST_BOTTOM - 160))
            self._draw_rolodex(items, float(self.bt_ask_sel), self.bt_ask_sel)
            self.screen.set_clip(None)
        elif self.view == VIEW_BT_MSG:
            self._draw_title(self._bt_title())
            col = config.COLOR_HIGHLIGHT if self.bt_busy else config.COLOR_BRIGHT
            lines = self.bt_msg.split('\n')
            for i, line in enumerate(lines):
                self._text_c(line, int(240 + (i - (len(lines) - 1) / 2) * 34), self.font_value, col)
        elif self.view == VIEW_WIFI_PW and getattr(self, 'pw_ring_open', False):
            ring = self.pw_ring
            if ring.needs_background():
                # password screen frozen behind the ring
                self.pw_ring_open = False
                self.render()
                self.pw_ring_open = True
                ring.set_background(self.screen.copy())
            ring.draw()
        elif self.view == VIEW_WIFI_PW:
            self._draw_title("WIFI")
            self._text_c(f"PASSWORD FOR {self.pw_ssid[:20]}", 160, self.font_row, config.COLOR_DIM)
            box = pygame.Rect(self.center_x - 170, 195, 340, 50)
            pygame.draw.rect(self.screen, (0, 0, 0), box)
            pygame.draw.rect(self.screen, self.outline_color, box, 1)
            shown = self.pw_text[-24:]
            t = self.font_value.render(shown, True, config.COLOR_BRIGHT)
            self.screen.blit(t, t.get_rect(midleft=(box.x + 10, box.centery)))
            if int(self.pulse_time * 2.5) % 2 == 0:
                pygame.draw.rect(self.screen, config.COLOR_BRIGHT,
                                 (box.x + 12 + t.get_width(), box.centery - 9, 8, 18))
            if getattr(self, 'pw_ring', None) is None or not self.pw_ring.needs_background():
                self._text_c("TYPE ON THE KEYBOARD", 280, self.font_small, config.COLOR_FAINT)
            self._footer("ENTER: CONNECT  |  ESC: CANCEL")
        elif self.view == VIEW_WIFI_MSG:
            self._draw_title("WIFI")
            col = config.COLOR_HIGHLIGHT if self.busy else config.COLOR_BRIGHT
            self._text_c(self.msg, 240, self.font_value, col)
            if not self.busy:
                self._footer("SELECT OR BACK: CONTINUE")
        elif self.view == VIEW_UPDATE:
            self._upd_render()
        elif self.view == VIEW_RADIO:
            self._rm_render()
        elif self.view == VIEW_INFO:
            self._draw_title("DEVICE INFO")
            rows = [("DEVICE NAME", self.net.get('host') or '?'),
                    ("USER", self.net.get('user') or '?'),
                    ("IP ADDRESS", self.net.get('ip') or 'NO IP'),
                    ("WIFI", self.net.get('ssid') or 'OFF')]
            y = 160
            for name, value in rows:
                half = self._half_width(y)
                ns = self.font_row.render(name, True, config.COLOR_DIM)
                vs = self.font_value.render(str(value)[:18], True, config.COLOR_BRIGHT)
                self.screen.blit(ns, ns.get_rect(midleft=(self.center_x - half, y)))
                self.screen.blit(vs, vs.get_rect(midright=(self.center_x + half, y)))
                y += 52
            self._footer("BACK: SETTINGS")

        self.apply_crt_and_mask()

    # ─── RADIO MODEM (common/radio_modem.py), Jase 2026-12-06 ───────────────
    # One view with phases: 'menu' (status + choices), 'busy' (one line while
    # something runs), 'msg' (lines; SELECT returns to the menu / goes on),
    # 'pick' (earpieces found by the scan).

    def _rm_label(self):
        try:
            from ..common import radio_modem
            if not radio_modem.configured():
                return 'NOT SET UP'
            return 'ON' if radio_modem.connected_cached() else 'FOB OFF'
        except Exception:
            return ''

    def _rm_open(self):
        self.view = VIEW_RADIO
        self._rm_menu()

    def _rm_menu(self):
        from ..common import radio_modem
        if radio_modem.configured():
            # set up stays hidden while a fob is set up; only FORGET (with a
            # warning) brings SET UP back (Jase, 2026-12-06)
            items = []
            if radio_modem.connected():
                items += [('test', 'TEST BEEP'), ('disc', 'DISCONNECT')]
            elif radio_modem.fob_mac():
                items.append(('conn', 'CONNECT'))
            items.append(('forget', 'FORGET'))
        else:
            items = [('setup', 'SET UP')]
        self.rm = {'phase': 'menu', 'items': items, 'sel': 0, 'lines': [], 'next': None,
                   'conn': radio_modem.connected(), 'blocked': radio_modem.blocked()}

    def _rm_msg(self, lines, nxt=None):
        self.rm.update(phase='msg', lines=list(lines), items=[], sel=0, next=nxt)

    def _rm_busy(self, line, work):
        self.rm.update(phase='busy', lines=[line], items=[], sel=0)
        self._bg(work)

    def _rm_select(self):
        rm = self.rm
        ph = rm.get('phase')
        if ph == 'busy':
            return
        if ph == 'msg':
            nxt = rm.get('next')
            if nxt == 'scan':
                self._rm_scan()
            elif nxt == 'addr':
                self._rm_addr_start()
            else:
                self._rm_menu()
            return
        if not rm.get('items'):
            return
        act = rm['items'][rm['sel'] % len(rm['items'])][0]
        if ph == 'pick':
            self._rm_adopt(rm['found'][rm['sel'] % len(rm['found'])])
        elif ph == 'ask':
            if act == 'both':
                self._rm_msg(["SET UP THE RADIO MODEM", "1. TURN THE FOB OFF",
                              "2. TURN THE EARPIECE ON", "   (IT FLASHES: PAIRING)",
                              "3. THEN PRESS SELECT"], nxt='scan')
            else:
                self._rm_fob_only()
        elif ph == 'saved':
            if act == 'enter':
                self._rm_addr_start()
            else:
                e = rm['saved'][rm['sel'] % len(rm['saved'])]
                self._rm_adopt({'mac': e['ear_mac'], 'name': e.get('ear_name') or 'KST_vEAR025'},
                               fob_only=True)
        elif ph == 'name':
            self._rm_adopt({'mac': rm['addr'], 'name': act}, fob_only=True)
        elif ph == 'confirm':
            if act == 'yes':
                self._rm_select_remove()
            else:
                self._rm_menu()
        elif act == 'forget':
            self.rm.update(phase='confirm', sel=0, items=[('no', 'NO'), ('yes', 'YES, FORGET')],
                           lines=["THIS PROPRIETARY FOB CANNOT", "BE RECONNECTED WITHOUT ITS",
                                  "ORIGINAL EARPIECE IF YOU", "FORGET THIS DEVICE.", "ARE YOU SURE?"])
        elif act == 'setup':
            # walk the user through whichever they have (Jase, 2026-12-06)
            self.rm.update(phase='ask', sel=0, items=[('fob', 'FOB ONLY'), ('both', 'BOTH AVAILABLE')],
                           lines=["DO YOU HAVE THE ORIGINAL", "EARPIECE, OR ONLY THE",
                                  "WALKIE TALKIE FOB?"])
        elif act == 'disc':
            def work():
                from ..common import radio_modem
                ok, m = radio_modem.disconnect_fob()
                self._rm_msg([m, "CONNECT BRINGS IT BACK" if ok else ""])
            self._rm_busy("DISCONNECTING...", work)
        elif act == 'conn':
            def work():
                from ..common import radio_modem
                ok, m = radio_modem.connect_fob()
                self._rm_msg([m])
            self._rm_busy("CONNECTING TO THE FOB...", work)
        elif act == 'test':
            def work():
                from ..common import radio_modem
                ok, m = radio_modem.test_beep()
                self._rm_msg([m, "LISTEN ON ANOTHER RADIO" if ok else ""])
            self._rm_busy("TRANSMITTING TEST BEEP...", work)

    def _rm_fob_only(self):
        """No earpiece: use a saved address if this unit has one, else the
        address + name from the kit's instructions."""
        from ..common import radio_modem
        saved = radio_modem.saved_earpieces()
        if saved:
            self.rm.update(phase='saved', sel=0, saved=saved,
                           items=[(e['ear_mac'], f"{e.get('ear_name', '')[:12].upper()} {e['ear_mac'][-8:]}")
                                  for e in saved] + [('enter', 'ENTER ADDRESS')],
                           lines=["SAVED EARPIECE FOUND", "PICK IT, OR ENTER", "THE ADDRESS BY HAND"])
        else:
            self._rm_msg(["NO SAVED EARPIECE", "ENTER THE ADDRESS AND", "NAME FROM THE INSTRUCTIONS",
                          "PRESS SELECT"], nxt='addr')

    HEX = '0123456789ABCDEF'

    def _rm_addr_start(self):
        self.rm.update(phase='addr', hex='', cur=0, items=[], sel=0)
        self.wants_text = True          # knob, dial digits and keyboard come here raw

    def _rm_text(self, event):
        """Address entry: turn the knob for 0-F, press to take it; dial or
        keyboard digits / A-F type directly; hold (Back) / Backspace deletes."""
        rm = self.rm
        if rm.get('phase') != 'addr' or event.type != pygame.KEYDOWN:
            return
        hx = rm.get('hex', '')
        k = event.key
        ch = (getattr(event, 'unicode', '') or '').upper()
        if k in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
            if hx:
                rm['hex'] = hx[:-1]
            else:
                self.wants_text = False
                self._rm_menu()
            return
        if k == pygame.K_DOWN:
            rm['cur'] = (rm.get('cur', 0) + 1) % 16
            return
        if k == pygame.K_UP:
            rm['cur'] = (rm.get('cur', 0) - 1) % 16
            return
        if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            ch = self.HEX[rm.get('cur', 0)]
        if len(ch) == 1 and ch in self.HEX:
            hx += ch
            rm['hex'] = hx
            rm['cur'] = 0
            if len(hx) == 12:
                self.wants_text = False
                mac = ':'.join(hx[i:i + 2] for i in range(0, 12, 2))
                from ..common import radio_modem
                names = []
                for e in radio_modem.saved_earpieces():
                    if e.get('ear_name') and e['ear_name'] not in names:
                        names.append(e['ear_name'])
                for n in radio_modem.KNOWN_NAMES:
                    if n not in names:
                        names.append(n)
                self.rm.update(phase='name', addr=mac, sel=0,
                               items=[(n, n.upper()) for n in names],
                               lines=[mac, "PICK THE EARPIECE NAME", "(IN THE INSTRUCTIONS)"])

    def _rm_select_remove(self):
        def work():
            from ..common import radio_modem
            radio_modem.remove()
            self._rm_msg(["RADIO MODEM FORGOTTEN", "ATLAS HAS ITS OWN", "BLUETOOTH ADDRESS AGAIN"])
        self._rm_busy("FORGETTING...", work)

    def _rm_scan(self):
        def work():
            from ..common import bt_audio, radio_modem
            devs = bt_audio.scan(12)
            found = radio_modem.earpieces(devs)
            if not found:
                self._rm_msg(["NO EARPIECE FOUND", "IS IT ON AND FLASHING?", "SELECT: BACK"])
                return
            self.rm.update(phase='pick', found=found, sel=0,
                           items=[(d['mac'], d['name'][:20].upper()) for d in found],
                           lines=["PICK THE EARPIECE"])
        self._rm_busy("LOOKING FOR THE EARPIECE...", work)

    def _rm_adopt(self, d, fob_only=False):
        def work():
            from ..common import radio_modem
            ok = radio_modem.adopt(d['mac'], d['name'])
            if ok and fob_only:
                self._rm_msg(["ATLAS IS NOW " + d['name'][:16].upper(),
                              "TURN THE FOB ON", "(OFF AND ON AGAIN IF", "IT WAS ALREADY ON)",
                              "IT CONNECTS BY ITSELF"])
            elif ok:
                self._rm_msg(["ATLAS IS NOW " + d['name'][:16].upper(),
                              "1. TURN THE EARPIECE OFF", "2. TURN THE FOB ON",
                              "IT CONNECTS BY ITSELF", "(PAIR OTHER BT DEVICES AGAIN)"])
            else:
                self._rm_msg(["COULD NOT TAKE THE", "EARPIECE'S ADDRESS", "TRY AGAIN"])
        self._rm_busy("COPYING THE EARPIECE...", work)

    def _rm_back(self):
        ph = self.rm.get('phase')
        if ph == 'busy':
            return
        if ph in ('msg', 'pick', 'confirm', 'ask', 'saved', 'name'):
            self._rm_menu()
            return
        self._back_to_group()

    def _rm_update(self):
        # menu follows the fob coming and going
        if self.rm.get('phase') == 'menu' and time.time() - self.rm.get('t', 0) > 2.0:
            self.rm['t'] = time.time()
            def work():
                from ..common import radio_modem
                c = radio_modem.connected()
                if c != self.rm.get('conn') and self.rm.get('phase') == 'menu':
                    sel = self.rm.get('sel', 0)
                    self._rm_menu()
                    self.rm['sel'] = min(sel, len(self.rm['items']) - 1)
            self._bg(work)

    def _rm_render(self):
        rm = self.rm
        ph = rm.get('phase')
        self._draw_title("WARNING!" if ph == 'confirm' else "RADIO MODEM")
        if ph == 'addr':
            self._text_c("EARPIECE ADDRESS", 130, self.font_value, config.COLOR_BRIGHT)
            hx = rm.get('hex', '')
            shown = hx + (self.HEX[rm.get('cur', 0)] if len(hx) < 12 else '')
            shown = shown.ljust(12, '_')
            txt = ':'.join(shown[i:i + 2] for i in range(0, 12, 2))
            surf = self._sel_font(40).render(txt, True, config.COLOR_TEXT)
            r = surf.get_rect(center=(self.center_x, 220))
            self.screen.blit(surf, r)
            # the character being picked: underline it
            if len(hx) < 12:
                pos = len(hx) + len(hx) // 2
                pre = self._sel_font(40).size(txt[:pos])[0]
                w = self._sel_font(40).size(txt[pos])[0]
                if int(self.pulse_time * 3) % 2 == 0:
                    pygame.draw.rect(self.screen, config.COLOR_BRIGHT, (r.x + pre, r.bottom + 2, w, 3))
            self._text_c("TURN: 0-F   PRESS: NEXT", 290, self.font_row, config.COLOR_DIM)
            self._text_c("HOLD: DELETE", 316, self.font_row, config.COLOR_DIM)
            return
        if ph == 'menu':
            from ..common import radio_modem
            c = radio_modem.config()
            if c:
                self._text_c(f"{c.get('ear_name', '')[:16].upper()}  {c.get('ear_mac', '')}", 118,
                             self.font_row, config.COLOR_DIM)
                st = "FOB CONNECTED" if rm.get('conn') else (
                    "FOB DISCONNECTED" if rm.get('blocked') else "FOB OFF: TURN IT ON")
                if rm.get('conn') and radio_modem.transmitting():
                    st = "TRANSMITTING"
                elif rm.get('conn') and radio_modem.receiving():
                    st = "RECEIVING"
                self._text_c(st, 146, self.font_value, config.COLOR_BRIGHT)
            else:
                self._text_c("NOT SET UP", 130, self.font_value, config.COLOR_BRIGHT)
        if ph in ('confirm', 'ask', 'saved', 'name'):
            for i, line in enumerate(rm.get('lines', [])):
                self._text_c(line, 114 + i * 24, self.font_row, config.COLOR_BRIGHT)
            items = [(name, '') for _, name in rm.get('items', [])]
            self.screen.set_clip(pygame.Rect(0, 230, self.width, self.LIST_BOTTOM - 230))
            self._draw_rolodex(items, float(rm.get('sel', 0)), rm.get('sel', 0))
            self.screen.set_clip(None)
            return
        if ph in ('menu', 'pick'):
            if ph == 'pick':
                self._text_c(rm['lines'][0], 130, self.font_value, config.COLOR_BRIGHT)
            items = [(name, '') for _, name in rm.get('items', [])]
            self.screen.set_clip(pygame.Rect(0, 170, self.width, self.LIST_BOTTOM - 170))
            self._draw_rolodex(items, float(rm.get('sel', 0)), rm.get('sel', 0))
            self.screen.set_clip(None)
            return
        lines = [l for l in rm.get('lines', [])]
        col = config.COLOR_HIGHLIGHT if ph == 'busy' else config.COLOR_BRIGHT
        y0 = 240 - (len(lines) - 1) * 17
        for i, line in enumerate(lines):
            if line:
                self._text_c(line, int(y0 + i * 34), self.font_row if len(line) > 18 else self.font_value, col)

    # ─── UPDATE (common/updater.py), Jase 2026-12-03 ────────────────────────
    # One view with phases: 'working' (stage + progress bar), 'ask' (lines +
    # a short choice list), 'message' (lines; SELECT or BACK returns).

    def _upd_set(self, phase, lines=(), items=(), kind='', job=None, found=None, label=''):
        self.upd = {'phase': phase, 'lines': list(lines), 'items': list(items), 'sel': 0,
                    'kind': kind, 'job': job, 'found': found, 'label': label}
        self.view = VIEW_UPDATE

    def _upd_message(self, *lines):
        self._upd_set('message', lines=lines)

    def _upd_show_result(self):
        """Opening UPDATE right after an update: say how it went, once."""
        r = updater.take_result()
        if r:
            self._upd_result = r

    def _upd_result_view(self):
        r = getattr(self, '_upd_result', None)
        self._upd_result = None
        if not r:
            return
        if r.get('kind') == 'rolled_back':
            self._upd_message(('UPDATE FAILED TO START', 'hi'),
                              (f"{updater.show_tag(r.get('tag'))} REMOVED", 'text'),
                              (f"BACK ON {updater.show_tag(r.get('from'))}", 'text'))
        else:
            self._upd_message(('UPDATE COMPLETE', 'hi'),
                              (f"NOW ON {updater.show_tag(r.get('tag'))}", 'text'))

    def _upd_start(self, key):
        if key == '_upd_restore':
            if not updater.has_backup():
                self._upd_message(('NO BACKUP KEPT', 'hi'))
                return
            self._upd_set('ask', kind='restore',
                          lines=[('RESTORE PREVIOUS', 'dim'),
                                 (updater.show_tag(updater.backup_tag()), 'big'),
                                 (f"NOW ON {updater.show_tag(updater.installed_tag())}", 'dim')],
                          items=[('_restore', 'RESTORE'), ('_cancel', 'CANCEL')])
            return
        busy = updater.radio_busy(self.shared_state)
        if busy:
            self._upd_message(('RADIO BUSY', 'hi'), (busy, 'text'), ('TRY AGAIN LATER', 'dim'))
            return
        self._upd_set('working', kind='check', job=updater.Job(updater.check_online),
                      label='CHECKING')

    def _upd_update(self):
        if self.view == VIEW_PROC and self.group == '_g_update' and getattr(self, '_upd_result', None):
            self._upd_result_view()
            return
        u = self.upd
        job = u.get('job')
        if u.get('phase') != 'working' or job is None or not job.done:
            return
        if job.error:
            if u['kind'] in ('install', 'restore'):
                self._upd_message(('UPDATE STOPPED', 'hi'), (job.error, 'text'),
                                  ('NOTHING CHANGED' if 'RESTORED' not in job.error
                                   else 'OLD VERSION KEPT', 'dim'))
            else:
                self._upd_message((job.error, 'hi'))
            return
        if u['kind'] in ('install', 'restore'):
            # only reached when Atlas isn't running as a service (PC test)
            self._upd_message(('INSTALLED', 'hi'), ('RESTART ATLAS', 'text'))
            return
        found = job.result
        cur = updater.show_tag(updater.installed_tag())
        if found.get('newer'):
            self._upd_set('ask', kind='offer', found=found,
                          lines=[('NEW VERSION', 'dim'),
                                 (updater.show_tag(found['tag']), 'big'),
                                 (f"NOW ON {cur}", 'dim')],
                          items=[('_install', 'INSTALL'), ('_cancel', 'CANCEL')])
        else:
            self._upd_message(('UP TO DATE', 'hi'), (cur, 'text'))

    def _upd_select(self):
        u = self.upd
        if u.get('phase') == 'message':
            self._back_to_group()
            return
        if u.get('phase') != 'ask':
            return
        act = u['items'][u['sel'] % len(u['items'])][0]
        if act == '_cancel':
            self._back_to_group()
            return
        busy = updater.radio_busy(self.shared_state)
        if busy:
            self._upd_message(('RADIO BUSY', 'hi'), (busy, 'text'), ('TRY AGAIN LATER', 'dim'))
            return
        if act == '_install':
            self._upd_set('working', kind='install', found=u.get('found'), label='STARTING',
                          job=updater.Job(self._upd_install_job, u.get('found'), with_progress=True))
        elif act == '_restore':
            self._upd_set('working', kind='restore', label='RESTORING',
                          job=updater.Job(self._upd_restore_job, with_progress=True))

    def _upd_back(self):
        u = self.upd
        if u.get('phase') == 'working' and u.get('kind') in ('install', 'restore'):
            return                       # can't stop half way
        self._back_to_group()

    def _upd_save(self):
        """Keep unsaved Settings changes across the restart."""
        if self.dirty:
            try:
                config.save_master_settings(self.settings)
                self.dirty = False
            except Exception as e:
                print(f"[SETTINGS] save before restart failed: {e}")

    def _upd_install_job(self, found, progress):
        ok = updater.install(found, self.shared_state, progress=progress)
        progress('RESTARTING', 1.0, 0)
        self._upd_save()
        time.sleep(1.5)
        return updater.restart_atlas() if ok else ok

    def _upd_restore_job(self, progress):
        progress('RESTORING', None, 0)
        updater.restore_previous()
        progress('RESTARTING', 1.0, 0)
        self._upd_save()
        time.sleep(1.5)
        return updater.restart_atlas()

    def _upd_color(self, style):
        return {'hi': config.COLOR_HIGHLIGHT, 'big': config.COLOR_BRIGHT, 'text': config.COLOR_TEXT,
                'dim': config.COLOR_DIM}.get(style, config.COLOR_TEXT)

    def _upd_render(self):
        self._draw_title("UPDATE")
        u = self.upd
        phase = u.get('phase')
        if phase == 'working':
            job = u.get('job')
            stage = (job.stage if job and job.stage else u.get('label', '')) or ''
            dots = '.' * (int(self.pulse_time * 3) % 4)
            s = self.font_value.render(stage, True, config.COLOR_HIGHLIGHT)
            d = self.font_value.render(dots, True, config.COLOR_HIGHLIGHT)
            r = s.get_rect(center=(self.center_x, 180))
            self.screen.blit(s, r)
            self.screen.blit(d, (r.right + 2, r.y))
            # progress bar (theme colours only)
            bar = pygame.Rect(self.center_x - 150, 222, 300, 24)
            pygame.draw.rect(self.screen, self.outline_color, bar, 2)
            inner = bar.inflate(-8, -8)
            frac = job.fraction if job else None
            if frac is None:
                # size unknown: a block sweeps back and forth
                w = 60
                x = inner.x + int((inner.w - w) * (0.5 + 0.5 * math.sin(self.pulse_time * 3.0)))
                pygame.draw.rect(self.screen, config.COLOR_TEXT, (x, inner.y, w, inner.h))
            else:
                pygame.draw.rect(self.screen, config.COLOR_TEXT,
                                 (inner.x, inner.y, int(inner.w * max(0.0, min(1.0, frac))), inner.h))
            if frac is not None:
                info = f"{int(frac * 100)}%"
            elif job and job.bytes:
                info = f"{job.bytes / 1e6:.1f} MB"
            else:
                info = ''
            if info:
                self._text_c(info, 272, self.font_row, config.COLOR_DIM)
            if u.get('kind') in ('install', 'restore'):
                self._text_c("DO NOT TURN OFF", 312, self.font_row, config.COLOR_DIM)
            return
        lines = u.get('lines', [])
        if phase == 'message':
            y = 240 - (len(lines) - 1) * 18
            for text, style in lines:
                font = self.font_value if style in ('hi', 'big') else self.font_row
                self._text_c(text, y, font, self._upd_color(style))
                y += 36
            return
        # ask: lines at the top, the choice list on the centre line
        y = 122
        for text, style in lines:
            font = self._sel_font(40) if style == 'big' else self.font_row
            self._text_c(text, y, font, self._upd_color(style))
            y += 38 if style == 'big' else 28
        items = [(name, '') for _, name in u.get('items', [])]
        self.screen.set_clip(pygame.Rect(0, 206, self.width, self.LIST_BOTTOM - 206))
        self._draw_rolodex(items, float(u['sel']), u['sel'])
        self.screen.set_clip(None)
        self._text_c("ATLAS WILL RESTART", 352, self.font_small, config.COLOR_DIM)

    def _text_c(self, text, y, font, color):
        s = font.render(text, True, color)
        self.screen.blit(s, s.get_rect(center=(self.center_x, y)))
