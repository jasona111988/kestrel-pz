"""
Screen sleep (Settings > SCREEN SLEEP), added 2026-11-29 for battery life.

After the chosen time with no key press / knob turn, the HDMI output is
switched off (DRM "DPMS" off on the connector Atlas is already driving), so
the round screen loses its signal and turns its backlight off. Atlas keeps
running underneath: mesh radio, SSTV / Teletype receive and everything else
carry on, only drawing to the screen stops (and the frame rate drops, which
saves CPU too).

Any key press or knob/button input wakes the screen. That first press only
wakes it; it is not passed on to the program.

How it hooks in (no changes needed in the programs):
  * pygame.event.get is wrapped: input events count as activity and are
    swallowed while asleep.
  * pygame.display.flip is wrapped: it checks the timeout and, while asleep,
    shows nothing and slows the loop down.
  * common/input_handler.py calls gpio_input() for knob/button interrupts.
  * remote keys: `echo sleep > ~/atlas_keys` / `echo wake > ~/atlas_keys`.
"""
import ctypes
import ctypes.util
import os
import threading
import time

import pygame

# Settings value -> seconds (0 = never)
TIMEOUTS = {
    'off': 0,
    '30 sec': 30,
    '1 min': 60,
    '2 min': 120,
    '5 min': 300,
    '10 min': 600,
    '30 min': 1800,
}
OPTIONS = list(TIMEOUTS.keys())
DEFAULT = '5 min'

ASLEEP_FRAME_DELAY = 0.1     # seconds per loop while the screen is off (~10 fps)

_INPUT_TYPES = {pygame.KEYDOWN, pygame.KEYUP, pygame.MOUSEBUTTONDOWN,
                pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL}
_INPUT_TYPES.add(pygame.USEREVENT + 21)      # rotary dial pulse (common/rotary_dial.DIAL_PULSE)
for _n in ('FINGERDOWN', 'FINGERUP', 'JOYBUTTONDOWN', 'JOYAXISMOTION'):
    if hasattr(pygame, _n):
        _INPUT_TYPES.add(getattr(pygame, _n))

_lock = threading.Lock()
_timeout = TIMEOUTS[DEFAULT]
_last_activity = time.monotonic()
_asleep = False
_want = None                 # 'sleep' / 'wake' requested from another thread
_swallowed_keys = set()      # keys pressed to wake; their KEYUP is dropped too
_installed = False
_real_get = None
_real_flip = None
_drm = None                  # _Dpms instance once found


# ─── settings ──────────────────────────────────────────────────────────────

def set_timeout(value):
    """value: a Settings option ('5 min', 'off', ...) or seconds."""
    global _timeout
    if isinstance(value, (int, float)):
        _timeout = max(0, int(value))
    else:
        _timeout = TIMEOUTS.get(str(value).lower(), TIMEOUTS[DEFAULT])
    activity()


def apply_settings(settings):
    set_timeout((settings or {}).get('screen_sleep', DEFAULT))


def is_asleep():
    return _asleep


def activity():
    global _last_activity
    _last_activity = time.monotonic()


# ─── requests from other threads ───────────────────────────────────────────

def request_sleep():
    global _want
    _want = 'sleep'


def request_wake():
    global _want
    _want = 'wake'
    activity()


def gpio_input():
    """Called from the knob/button interrupt. Returns True if the screen was
    asleep, so the caller drops this input (it only wakes the screen)."""
    activity()
    if _asleep:
        request_wake()
        return True
    return False


# ─── DRM DPMS (HDMI signal off/on) ─────────────────────────────────────────

class _DrmModeRes(ctypes.Structure):
    _fields_ = [('count_fbs', ctypes.c_int), ('fbs', ctypes.POINTER(ctypes.c_uint32)),
                ('count_crtcs', ctypes.c_int), ('crtcs', ctypes.POINTER(ctypes.c_uint32)),
                ('count_connectors', ctypes.c_int),
                ('connectors', ctypes.POINTER(ctypes.c_uint32)),
                ('count_encoders', ctypes.c_int), ('encoders', ctypes.POINTER(ctypes.c_uint32)),
                ('min_width', ctypes.c_uint32), ('max_width', ctypes.c_uint32),
                ('min_height', ctypes.c_uint32), ('max_height', ctypes.c_uint32)]


class _DrmObjProps(ctypes.Structure):
    _fields_ = [('count_props', ctypes.c_uint32),
                ('props', ctypes.POINTER(ctypes.c_uint32)),
                ('prop_values', ctypes.POINTER(ctypes.c_uint64))]


class _DrmProp(ctypes.Structure):
    _fields_ = [('prop_id', ctypes.c_uint32), ('flags', ctypes.c_uint32),
                ('name', ctypes.c_char * 32)]   # (rest of the struct not needed)


_OBJ_CONNECTOR = 0xc0c0c0c0
DPMS_ON, DPMS_OFF = 0, 3


class _Dpms:
    """DPMS on the connected HDMI connector, using the DRM file Atlas (SDL)
    already holds as display master."""

    def __init__(self):
        name = ctypes.util.find_library('drm') or 'libdrm.so.2'
        lib = ctypes.CDLL(name)
        lib.drmModeGetResources.restype = ctypes.POINTER(_DrmModeRes)
        lib.drmModeGetResources.argtypes = [ctypes.c_int]
        lib.drmModeFreeResources.argtypes = [ctypes.POINTER(_DrmModeRes)]
        lib.drmModeObjectGetProperties.restype = ctypes.POINTER(_DrmObjProps)
        lib.drmModeObjectGetProperties.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32]
        lib.drmModeFreeObjectProperties.argtypes = [ctypes.POINTER(_DrmObjProps)]
        lib.drmModeGetProperty.restype = ctypes.POINTER(_DrmProp)
        lib.drmModeGetProperty.argtypes = [ctypes.c_int, ctypes.c_uint32]
        lib.drmModeFreeProperty.argtypes = [ctypes.POINTER(_DrmProp)]
        lib.drmModeConnectorSetProperty.restype = ctypes.c_int
        lib.drmModeConnectorSetProperty.argtypes = [ctypes.c_int, ctypes.c_uint32,
                                                    ctypes.c_uint32, ctypes.c_uint64]
        self.lib = lib
        self.targets = []     # (fd, connector_id, dpms_prop_id)
        for fd in self._card_fds():
            res = lib.drmModeGetResources(fd)
            if not res:
                continue
            try:
                r = res.contents
                for i in range(r.count_connectors):
                    cid = r.connectors[i]
                    pid = self._dpms_prop(fd, cid)
                    if pid:
                        self.targets.append((fd, cid, pid))
            finally:
                lib.drmModeFreeResources(res)
        if not self.targets:
            raise RuntimeError('no DRM connector with DPMS found')

    @staticmethod
    def _card_fds():
        fds = []
        for n in os.listdir('/proc/self/fd'):
            try:
                if os.readlink(f'/proc/self/fd/{n}').startswith('/dev/dri/card'):
                    fds.append(int(n))
            except OSError:
                pass
        return fds

    def _dpms_prop(self, fd, cid):
        lib = self.lib
        props = lib.drmModeObjectGetProperties(fd, cid, _OBJ_CONNECTOR)
        if not props:
            return 0
        try:
            p = props.contents
            for i in range(p.count_props):
                prop = lib.drmModeGetProperty(fd, p.props[i])
                if not prop:
                    continue
                try:
                    if prop.contents.name == b'DPMS':
                        return prop.contents.prop_id
                finally:
                    lib.drmModeFreeProperty(prop)
        finally:
            lib.drmModeFreeObjectProperties(props)
        return 0

    def set(self, state):
        ok = False
        for fd, cid, pid in self.targets:
            rc = self.lib.drmModeConnectorSetProperty(fd, cid, pid, state)
            if rc == 0:
                ok = True
        return ok


def _dpms(state):
    global _drm
    try:
        if _drm is None:
            _drm = _Dpms()
        ok = _drm.set(state)
        print(f"[screen] HDMI {'off' if state == DPMS_OFF else 'on'}"
              f"{'' if ok else ' FAILED'}")
        return ok
    except Exception as e:
        print(f"[screen] DPMS unavailable: {e}")
        return False


# ─── sleep / wake (main thread only) ───────────────────────────────────────

def _go_sleep():
    global _asleep
    if _asleep:
        return
    # leave a black frame up, in case the screen ignores the signal loss
    try:
        surf = pygame.display.get_surface()
        if surf is not None:
            surf.fill((0, 0, 0))
            _real_flip()
            _real_flip()
    except Exception:
        pass
    _asleep = True
    _dpms(DPMS_OFF)


def _go_wake():
    global _asleep
    if not _asleep:
        return
    _dpms(DPMS_ON)
    _asleep = False
    activity()


def _service():
    global _want
    w, _want = _want, None
    if w == 'sleep':
        _go_sleep()
    elif w == 'wake':
        _go_wake()
    elif (not _asleep and _timeout > 0
          and time.monotonic() - _last_activity > _timeout):
        _go_sleep()


# ─── pygame hooks ──────────────────────────────────────────────────────────

def _get(*args, **kwargs):
    events = _real_get(*args, **kwargs)
    if not events:
        return events
    out = []
    for e in events:
        if e.type in _INPUT_TYPES:
            key = getattr(e, 'key', None)
            if _asleep or _want == 'wake':
                if e.type == pygame.KEYDOWN:
                    _swallowed_keys.add(key)
                request_wake()
                _service()
                continue
            if e.type == pygame.KEYUP and key in _swallowed_keys:
                _swallowed_keys.discard(key)
                continue
            activity()
        out.append(e)
    return out


def _flip(*args, **kwargs):
    _service()
    if _asleep:
        time.sleep(ASLEEP_FRAME_DELAY)
        return None
    return _real_flip(*args, **kwargs)


def install(settings=None):
    """Wrap pygame's event.get and display.flip. Call once, after any other
    flip hook (remote_keys) so this one runs first."""
    global _installed, _real_get, _real_flip
    if settings is not None:
        apply_settings(settings)
    if _installed:
        return
    _real_get = pygame.event.get
    _real_flip = pygame.display.flip
    pygame.event.get = _get
    pygame.display.flip = _flip
    _installed = True
    activity()
