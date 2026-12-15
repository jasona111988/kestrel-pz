"""
HAPTIC buzz (Settings > HAPTIC), Jase 2026-12-15.

A coin vibration motor gives a short buzz each time the cursor moves to a
new item: every knob click (Up/Down key the knob posts, so every menu and
list in every program) and every digit dialled on the rotary dial.

Wiring (motor module with its own MOSFET driver, 3 pins):
    GND -> physical pin 6
    VCC -> physical pin 2 (5 V, module draws < 60 mA)
    IN  -> GPIO12 (physical pin 32)
GPIO12 was free: knob 17/18/27, shock sensor 22, dial 23/24, PTT 25,
Heltec serial 14/15, touch strip I2C 2/3.

No motor fitted = the pin just switches with nothing on it: no error, no
effect. Off a Pi (no RPi.GPIO) everything here does nothing.

Coin (ERM) motors need ~30-50 ms to spin up, so a pulse starts with a short
full-power kick, then runs at the STRENGTH duty for the rest of the pulse.
Buzzes never queue: a click that arrives while a pulse is running leaves at
most ONE more pulse waiting, so fast scrolling can't build up a backlog.
"""

import threading
import time

try:
    import RPi.GPIO as GPIO
    HAS_GPIO = True
except ImportError:
    HAS_GPIO = False

PIN_HAPTIC = 12             # BCM; physical pin 32

# ── tunables ──
KICK_MS = 15                # full power at the start of every pulse (spin-up)
PWM_HZ = 200                # PWM frequency for strengths under 100 %
MIN_GAP_MS = 30             # motor off at least this long between pulses
# STRENGTH -> (whole pulse length ms, duty % after the kick)
STRENGTHS = {
    'low':    (35, 55),
    'medium': (45, 75),
    'high':   (60, 100),
    'max':    (80, 100),
}
STRENGTH_ORDER = ['low', 'medium', 'high', 'max']
DEFAULT_STRENGTH = 'medium'

_enabled = True
_strength = DEFAULT_STRENGTH
_ready = False              # GPIO pin set up
_failed = False             # setup failed once: stay quiet
_pwm = None
_want = threading.Event()
_thread = None
_lock = threading.Lock()


def _log(msg):
    print(time.strftime("%H:%M:%S ") + f"[haptic] {msg}", flush=True)


def apply_settings(settings):
    """Pick up Settings > HAPTIC / STRENGTH (also called after every save)."""
    global _enabled, _strength
    if not settings:
        return
    _enabled = str(settings.get('haptic', 'on')).lower() == 'on'
    s = str(settings.get('haptic_strength', DEFAULT_STRENGTH)).lower()
    _strength = s if s in STRENGTHS else DEFAULT_STRENGTH
    if not _enabled:
        _want.clear()


def _setup():
    global _ready, _failed, _pwm
    if _ready or _failed or not HAS_GPIO:
        return _ready
    try:
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        GPIO.setup(PIN_HAPTIC, GPIO.OUT, initial=GPIO.LOW)
        try:
            _pwm = GPIO.PWM(PIN_HAPTIC, PWM_HZ)
        except Exception as e:
            _pwm = None
            _log(f"no PWM ({e}): strengths under 100% run at full power")
        _ready = True
        _log(f"motor output on GPIO{PIN_HAPTIC}")
    except Exception as e:
        _failed = True
        _log(f"unavailable: {e}")
    return _ready


def _off():
    try:
        if _pwm is not None:
            _pwm.stop()
    except Exception:
        pass
    try:
        GPIO.output(PIN_HAPTIC, GPIO.LOW)
    except Exception:
        pass


def _pulse(strength):
    length_ms, duty = STRENGTHS.get(strength, STRENGTHS[DEFAULT_STRENGTH])
    try:
        GPIO.output(PIN_HAPTIC, GPIO.HIGH)
        kick = min(KICK_MS, length_ms)
        time.sleep(kick / 1000.0)
        rest = length_ms - kick
        if rest > 0:
            if duty < 100 and _pwm is not None:
                _pwm.start(duty)
            time.sleep(rest / 1000.0)
    except Exception as e:
        _log(f"pulse failed: {e}")
    finally:
        _off()


def _loop():
    while True:
        _want.wait()
        _want.clear()
        if not _enabled:
            continue
        with _lock:
            _pulse(_strength)
        time.sleep(MIN_GAP_MS / 1000.0)


def install(settings=None):
    """Set up the pin and the buzz thread. Safe with no motor and off a Pi."""
    global _thread
    apply_settings(settings)
    try:
        from . import config as _cfg
        if apply_settings not in _cfg.settings_listeners:
            _cfg.settings_listeners.append(apply_settings)
    except Exception:
        pass
    if not HAS_GPIO or _thread is not None:
        return
    if _setup():
        _thread = threading.Thread(target=_loop, name='haptic', daemon=True)
        _thread.start()


def tick():
    """Cursor moved to a new item: one buzz (never queued up)."""
    if _enabled and _thread is not None:
        _want.set()


def test():
    """One buzz at the current strength even if one just ran (Settings)."""
    if _thread is not None:
        _want.set()
