"""
ATLAS Shared Input Handler
Manages rotary encoder (KY-040), select button, hold action, and dedicated back button
Keyboard fallback works on both Pi and desktop for testing

Adopted from ATLAS GPS project - this is the shared input system for all modules.
All modules receive this handler instead of reading raw pygame events directly.
"""
import threading
import time

import pygame

from . import knob_abs as _knob_abs     # 90-degree knob (Jase 2026-12-08)

# Try to import GPIO for Raspberry Pi
try:
    import RPi.GPIO as GPIO
    HAS_GPIO = True
except ImportError:
    HAS_GPIO = False
    print("GPIO not available - using keyboard fallback")


# ─── Knob (EC11 rotary encoder with push switch) ─────────────────────────────
# Wiring (Jase, 2026-11-30), all inputs use the Pi's internal pull-ups:
#   encoder A  -> GPIO17 (physical pin 11)
#   encoder B  -> GPIO18 (physical pin 12)
#   encoder C (middle leg) -> GND (physical pin 9)
#   push switch, one leg -> GPIO27 (physical pin 13), other leg -> GND (pin 14)
#   (no separate BACK button: holding the knob is Back. GPIO22 / pin 15 is
#   the MALFUNCTION shock sensor now, common/malfunction.py, Jase 2026-12-01)
# The knob does not drive the menus directly: it posts the same key presses a
# USB keyboard would (Up/Down arrows, Enter, Esc), so it works in every
# program (launcher, SSTV, COMM, Teletype) and the keyboard keeps working.
#
# Settings > KNOB:
#   DIAL  - plain knob turned by hand: one click = one cursor step.
#   SWIPE - knob inside the spring-return thumb wheel (~60 deg sweep):
#           the position at boot is centre. Clicks away from centre move the
#           cursor that way; holding the wheel off centre repeats, faster the
#           further out it is. Clicks back toward centre (the spring) are
#           ignored. Once the wheel has started back and then sits still for
#           SWIPE_RECENTER_S, that spot becomes the new centre.

ENCODER_QS_PER_CLICK = 4      # quarter-steps per detent click (4 = most EC11s;
                              # 2 for encoders that click twice per cycle)
CW_KEY = pygame.K_UP          # reversed for Jase's KY-040, 2026-11-30
CCW_KEY = pygame.K_DOWN

KNOB_HOLD_BACK_S = 0.4        # hold the knob button this long = Back (Esc), Jase 2026-11-30
KNOB_HOLD_LOCK_S = 1.0        # keep holding this long = lock now (title screen), when
                              # Settings > LOCK SCREEN is on (common/lock_screen.py), Jase 2026-11-30
KNOB_DEBOUNCE_S = 0.03        # ignore switch contact bounce shorter than this

SWIPE_RECENTER_S = 0.5       # still this long after springing back -> new centre
SWIPE_REPEAT_DELAY_S = 0.45   # hold off centre this long before repeating
SWIPE_REPEAT_S = {1: 0.30, 2: 0.15, 3: 0.07}   # clicks from centre -> repeat interval
SWIPE_HOLD_MAX_S = 10.0       # safety: stop repeating if held this long with no
                              # movement (e.g. SWIPE chosen but no spring fitted)

# Gray-code transition table: (old_state << 2 | new_state) -> quarter-step
_QDEC = {0b0001: 1, 0b0111: 1, 0b1110: 1, 0b1000: 1,
         0b0010: -1, 0b1011: -1, 0b1101: -1, 0b0100: -1}


def _post_key(key):
    """Post a key press as if typed (thread safe in pygame 2)."""
    if key in (CW_KEY, CCW_KEY):
        # knob click = cursor to the next item: Settings > HAPTIC buzz
        try:
            from . import haptic
            haptic.tick()
        except Exception:
            pass
    try:
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0,
                                             unicode='', scancode=0))
        pygame.event.post(pygame.event.Event(pygame.KEYUP, key=key, mod=0,
                                             unicode='', scancode=0))
    except Exception as e:
        print(f"[knob] post failed: {e}", flush=True)


# Knob type is fixed for the build, not a setting (Jase, 2026-12-01: "once i
# build it, it wont be a changing feature"): 'dial' = hand-turned knob,
# 'swipe' = knob inside the spring-return thumb wheel (code kept below).
KNOB_MODE = 'dial'


def _saved_knob_mode():
    return KNOB_MODE


class InputHandler:
    """Rotary knob + push + optional back button on GPIO, plus keyboard."""

    # Default GPIO pins (BCM numbers)
    PIN_CLK = 17   # encoder A   (physical pin 11)
    PIN_DT = 18    # encoder B   (physical pin 12)
    PIN_SW = 27    # push switch (physical pin 13)
    PIN_BACK = None  # no back button; GPIO22 is the shock sensor (Jase, 2026-12-01)

    def __init__(self, clk_pin=None, dt_pin=None, sw_pin=None, back_pin=None,
                 mode=None):
        self.clk_pin = clk_pin or self.PIN_CLK
        self.dt_pin = dt_pin or self.PIN_DT
        self.sw_pin = sw_pin or self.PIN_SW
        self.back_pin = back_pin or self.PIN_BACK

        # Keyboard-driven state (USB keyboard, remote keys, the knob's posted keys)
        self.select_pressed = False
        self.hold_pressed = False
        self.back_pressed = False
        self.rotation_queue = []

        # Knob decoder state
        self._lock = threading.Lock()
        self._qstate = 0b11
        self._qacc = 0
        self.mode = 'dial'
        self._pos = 0               # SWIPE: clicks from centre
        self._returning = False
        self._last_move = time.time()
        self._next_repeat = 0.0
        self.debug = False          # True: print every click (wiring test)
        # Knob push state (click = Enter, hold = Esc)
        self._sw_down = False
        self._sw_fired = False
        self._sw_ignore = False
        self._sw_id = 0
        self._sw_last_edge = 0.0
        self._sw_lock = threading.RLock()
        self.set_mode(mode or _saved_knob_mode())

        if HAS_GPIO:
            self._setup_gpio()
            threading.Thread(target=self._swipe_loop, daemon=True,
                             name='knob-swipe').start()
        try:
            from . import config as _cfg
            _cfg.settings_listeners.append(
                lambda st: self.set_mode(KNOB_MODE))
        except Exception:
            pass

    def set_mode(self, mode):
        mode = mode if mode in ('dial', 'swipe') else 'dial'
        with self._lock:
            if mode != self.mode:
                print(f"[knob] mode {mode}", flush=True)
            self.mode = mode
            self._pos = 0
            self._returning = False

    def _setup_gpio(self):
        """Initialize GPIO pins (internal pull-ups, switches pull to GND)"""
        GPIO.setmode(GPIO.BCM)
        for pin in (self.clk_pin, self.dt_pin, self.sw_pin, self.back_pin):
            if pin is None:
                continue
            GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        self._qstate = self._read_ab()
        # both encoder lines, both edges: full quadrature decode (contact
        # bounce just steps back and forth and cancels out)
        GPIO.add_event_detect(self.clk_pin, GPIO.BOTH, callback=self._edge_callback)
        GPIO.add_event_detect(self.dt_pin, GPIO.BOTH, callback=self._edge_callback)
        GPIO.add_event_detect(self.sw_pin, GPIO.BOTH,
                              callback=self._select_callback)
        if self.back_pin is not None:
            GPIO.add_event_detect(self.back_pin, GPIO.FALLING,
                                  callback=self._back_callback, bouncetime=200)
        print(f"[knob] GPIO A={self.clk_pin} B={self.dt_pin} SW={self.sw_pin} "
              f"BACK={self.back_pin} mode={self.mode}", flush=True)

    def _read_ab(self):
        return (GPIO.input(self.clk_pin) << 1) | GPIO.input(self.dt_pin)

    @staticmethod
    def _wakes_screen():
        """Any knob/button input wakes a sleeping screen; that input is dropped."""
        try:
            from . import screen_power
            return screen_power.gpio_input()
        except Exception:
            return False

    # ── encoder decoding ──
    def _edge_callback(self, channel):
        with self._lock:
            new = self._read_ab()
            step = _QDEC.get((self._qstate << 2) | new, 0)   # 0 = no change / missed edge
            # Both lines changed since the last edge we saw = an edge was
            # missed (the callback ran late). For the 90-degree knob that lost
            # steps, so the 90 degrees stretched to ~120 (Jase 2026-12-08):
            # count it as two steps the way the knob was already turning.
            abs_step = step
            if step:
                self._last_dir = step
            elif (self._qstate ^ new) == 0b11 and getattr(self, '_last_dir', 0):
                abs_step = 2 * self._last_dir
                self._missed = getattr(self, '_missed', 0) + 1
                if self._missed % 20 == 1:
                    print(f"[knob] missed edges recovered: {self._missed}", flush=True)
            self._qstate = new
        # 90-degree knob (common/knob_abs.py): a screen that follows the
        # knob's angle (main menu, T9 ring) takes every quarter step itself
        taken = False
        if abs_step and self.mode != 'swipe':
            try:
                taken = _knob_abs.quarter(-abs_step if CW_KEY == pygame.K_UP else abs_step)
            except Exception as e:
                print(f"[knob] 90 deg: {e}", flush=True)
        with self._lock:
            if taken:
                self._qacc = 0
                return
            self._qacc += step
            # a click is counted when the encoder settles in a rest state:
            # both lines high (and also both low for 2-per-cycle encoders)
            rest = (0b11,) if ENCODER_QS_PER_CLICK >= 4 else (0b00, 0b11)
            if new not in rest:
                return
            if abs(self._qacc) < max(1, ENCODER_QS_PER_CLICK // 2):
                self._qacc = 0          # wobbled and came back: no click
                return
            clicks = int(round(self._qacc / ENCODER_QS_PER_CLICK)) or (1 if self._qacc > 0 else -1)
            self._qacc = 0
        self._on_clicks(clicks)

    def _on_clicks(self, clicks):
        if self.debug:
            print(f"[knob] click {clicks:+d}", flush=True)
        woke = self._wakes_screen()
        if self.mode != 'swipe':
            if woke:
                return
            key = CW_KEY if clicks > 0 else CCW_KEY
            for _ in range(abs(clicks)):
                _post_key(key)
            return
        now = time.time()
        with self._lock:
            old = self._pos
            new = old + clicks
            if old == 0 or (new > 0) == (old > 0):
                outward = max(0, abs(new) - abs(old))
            else:
                outward = abs(new)            # swung through centre
            self._pos = new
            self._last_move = now
            if outward:
                self._returning = False
                self._next_repeat = now + SWIPE_REPEAT_DELAY_S
            else:
                self._returning = True        # spring pulling back: ignored
        if outward and not woke:
            key = CW_KEY if new > 0 else CCW_KEY
            for _ in range(outward):
                _post_key(key)

    def _swipe_loop(self):
        """SWIPE mode: hold-to-repeat and re-centring."""
        while True:
            time.sleep(0.02)
            if self.mode != 'swipe':
                continue
            now = time.time()
            key = None
            with self._lock:
                if self._pos == 0:
                    self._returning = False
                    continue
                still = now - self._last_move
                if self._returning:
                    if still >= SWIPE_RECENTER_S:
                        self._pos = 0              # wheel is back: new centre here
                        self._returning = False
                    continue
                if still >= SWIPE_HOLD_MAX_S:
                    self._pos = 0                  # no spring? stop repeating
                    continue
                if now >= self._next_repeat:
                    d = min(abs(self._pos), max(SWIPE_REPEAT_S))
                    self._next_repeat = now + SWIPE_REPEAT_S[d]
                    key = CW_KEY if self._pos > 0 else CCW_KEY
            if key is not None:
                _post_key(key)

    # ── buttons ──
    def _select_callback(self, channel):
        """Knob push: a click = Select (Enter, sent on release); holding it
        for KNOB_HOLD_BACK_S = Back (Esc, sent as soon as the time is up)."""
        now = time.time()
        down = GPIO.input(self.sw_pin) == 0
        if now - self._sw_last_edge < KNOB_DEBOUNCE_S:
            return
        self._sw_last_edge = now
        # Re-read once the contacts have settled: if the level read during
        # the bounce was wrong (or the real edge fell inside the debounce
        # window) the press/release would be lost and a fast tap missed
        # (T9 multi-tap, Jase 2026-11-30)
        threading.Timer(KNOB_DEBOUNCE_S + 0.005, self._sw_settle).start()
        self._sw_apply(down)

    def _sw_settle(self):
        with self._sw_lock:
            down = GPIO.input(self.sw_pin) == 0
        if down != self._sw_down:
            self._sw_last_edge = time.time()
            self._sw_apply(down)

    def _sw_apply(self, down):
        with self._sw_lock:
            self._sw_apply_locked(down)

    def _sw_apply_locked(self, down):
        if down:
            if self._sw_down:
                return
            self._sw_down = True
            self._sw_ignore = self._wakes_screen()
            self._sw_fired = False
            self._sw_id += 1
            if not self._sw_ignore:
                threading.Timer(KNOB_HOLD_BACK_S, self._hold_check,
                                args=(self._sw_id,)).start()
                threading.Timer(KNOB_HOLD_LOCK_S, self._lock_check,
                                args=(self._sw_id,)).start()
        else:
            if not self._sw_down:
                return
            self._sw_down = False
            if not self._sw_ignore and not self._sw_fired:
                _post_key(pygame.K_RETURN)

    def _hold_check(self, press_id):
        if press_id == self._sw_id and self._sw_down and not self._sw_fired:
            if GPIO.input(self.sw_pin) == 0:
                self._sw_fired = True
                try:   # hold on the logo screen = the knob is at dead centre (Jase 2026-12-08)
                    from . import knob_abs
                    if knob_abs.on_logo:
                        knob_abs.recentre()
                except Exception as e:
                    print(f"[knob] centre: {e}", flush=True)
                _post_key(pygame.K_ESCAPE)

    def _lock_check(self, press_id):
        if press_id == self._sw_id and self._sw_down and GPIO.input(self.sw_pin) == 0:
            try:
                from . import lock_screen
                lock_screen.request_lock()
            except Exception as e:
                print(f"[knob] lock: {e}", flush=True)

    def _back_callback(self, channel):
        if self._wakes_screen():
            return
        _post_key(pygame.K_ESCAPE)

    def get_rotation(self):
        if self.rotation_queue:
            return self.rotation_queue.pop(0)
        return 0
    
    def get_select_press(self):
        if self.select_pressed:
            self.select_pressed = False
            return True
        return False
    
    def get_hold_press(self):
        if self.hold_pressed:
            self.hold_pressed = False
            return True
        return False
    
    def get_back_press(self):
        if self.back_pressed:
            self.back_pressed = False
            return True
        return False
    
    def process_keyboard_event(self, event):
        """Allow keyboard input for testing"""
        if event.type == pygame.KEYDOWN:
            # Knob turn: Up/Left = counter-clockwise, Down/Right = clockwise
            if event.key in (pygame.K_UP, pygame.K_LEFT):
                self.rotation_queue.append(-1)
            elif event.key in (pygame.K_DOWN, pygame.K_RIGHT):
                self.rotation_queue.append(1)
            # Knob press
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.select_pressed = True
            # Knob long-press (hold)
            elif event.key in (pygame.K_SPACE, pygame.K_h):
                self.hold_pressed = True
            # Back button
            elif event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self.back_pressed = True
    
    def poll(self):
        """Poll all inputs. Returns: (rotation, select, hold, back)"""
        rotation = self.get_rotation()
        select = self.get_select_press()
        hold = self.get_hold_press()
        back = self.get_back_press()
        return rotation, select, hold, back
    
    def cleanup(self):
        if HAS_GPIO:
            GPIO.cleanup()


class MockInputHandler:
    """Mock input handler for desktop testing (no GPIO)"""
    
    def __init__(self):
        self.rotation_queue = []
        self.select_pressed = False
        self.hold_pressed = False
        self.back_pressed = False
    
    def get_rotation(self):
        if self.rotation_queue:
            return self.rotation_queue.pop(0)
        return 0
    
    def get_select_press(self):
        if self.select_pressed:
            self.select_pressed = False
            return True
        return False
    
    def get_hold_press(self):
        if self.hold_pressed:
            self.hold_pressed = False
            return True
        return False
    
    def get_back_press(self):
        if self.back_pressed:
            self.back_pressed = False
            return True
        return False
    
    def process_keyboard_event(self, event):
        if event.type == pygame.KEYDOWN:
            # Knob turn: Up/Left = counter-clockwise, Down/Right = clockwise
            if event.key in (pygame.K_UP, pygame.K_LEFT):
                self.rotation_queue.append(-1)
            elif event.key in (pygame.K_DOWN, pygame.K_RIGHT):
                self.rotation_queue.append(1)
            # Knob press
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.select_pressed = True
            # Knob long-press (hold)
            elif event.key in (pygame.K_SPACE, pygame.K_h):
                self.hold_pressed = True
            # Back button
            elif event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self.back_pressed = True
    
    def poll(self):
        rotation = self.get_rotation()
        select = self.get_select_press()
        hold = self.get_hold_press()
        back = self.get_back_press()
        return rotation, select, hold, back
    
    def cleanup(self):
        pass


def create_input_handler():
    """Factory function to create appropriate input handler"""
    if HAS_GPIO:
        try:
            return InputHandler()
        except Exception as e:
            # e.g. knob not wired yet, or edge detection unsupported on this kernel
            print(f"GPIO setup failed ({e}) - using keyboard only")
            try:
                GPIO.cleanup()
            except Exception:
                pass
    return MockInputHandler()


# Arrow-key remapping so Up/Down and Left/Right both act as "turn the knob"
# in every module (SSTV was written for Left/Right, COMM for Up/Down).
_TO_VERTICAL = {pygame.K_LEFT: pygame.K_UP, pygame.K_RIGHT: pygame.K_DOWN}
_TO_HORIZONTAL = {pygame.K_UP: pygame.K_LEFT, pygame.K_DOWN: pygame.K_RIGHT}


def remap_arrows(event, vertical=True):
    """Return a copy of a KEYDOWN/KEYUP event with arrows folded onto one axis."""
    if event.type not in (pygame.KEYDOWN, pygame.KEYUP):
        return event
    table = _TO_VERTICAL if vertical else _TO_HORIZONTAL
    new_key = table.get(event.key)
    if new_key is None:
        return event
    attrs = dict(event.dict)
    attrs['key'] = new_key
    attrs['scancode'] = pygame.key.get_scancode_from_key(new_key) if hasattr(pygame.key, 'get_scancode_from_key') else attrs.get('scancode', 0)
    return pygame.event.Event(event.type, attrs)
