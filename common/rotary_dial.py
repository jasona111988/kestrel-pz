"""
Rotary phone dial for ATLAS (Jase, 2026-11-30).

Wiring (screw terminal board labelled with GPIO numbers), Pi internal pull-ups,
no extra parts:
    pulse contact      -> GPIO23 (physical pin 16) and GND
    off-normal contact -> GPIO24 (physical pin 18) and GND   (optional)

A dial sends one pulse per number as it runs back (0 = 10 pulses). The pulse
contact may be normally closed or normally open, and so may the off-normal
("dialing") contact: the resting level of each line is read at start, and
anything else counts as active. Without the off-normal wire, a digit ends
when no pulse has come for DIGIT_GAP_S.

What the program sees:
  * while the dial runs back, a DIAL_PULSE event per pulse (event.count =
    pulses so far), so screens can count up live (lock screen);
  * then the digit as an ordinary key press (K_0..K_9, unicode '0'..'9',
    event.dial = True), so it types anywhere a keyboard digit would.
Remote test from SSH:  echo dial:7 > ~/atlas_keys
"""
import threading
import time

import pygame

try:
    import RPi.GPIO as GPIO
    HAS_GPIO = True
except ImportError:
    HAS_GPIO = False

PIN_PULSE = 23        # physical pin 16
PIN_OFFNORMAL = 24    # physical pin 18

# Resting level of each line = whatever it has held for REST_LEARN_S with
# no edges (a dial never holds a pulse that long). Learned all the time, not
# just at start-up: a wire that was loose at boot made the dial count up
# endlessly once it was fixed (2026-12-01). Works for NO or NC contacts.
REST_LEARN_S = 1.0
PULSE_MIN_S = 0.012   # a real pulse break lasts ~60 ms (10 pulses/s)
PULSE_MAX_S = 0.35    # longer than this "pulse" = loose wire / stuck contact
PULSE_GAP_MIN_S = 0.015   # closed time between real pulses (~40 ms); less = noise

DIAL_PULSE = pygame.USEREVENT + 21

POLL_S = 0.001        # sampling while a digit is being dialled
STABLE_S = 0.004      # a level must hold this long to count (contact bounce)
DIGIT_GAP_S = 0.25    # no off-normal wire: digit done after this long without a pulse
OFFNORMAL_SETTLE_S = 0.05
MAX_DIGIT_S = 20.0    # safety: give up on a digit that never finishes
SIM_PULSE_S = 0.1     # remote/simulated dial: 10 pulses per second like a real one


def _post(ev_type, **attrs):
    try:
        pygame.event.post(pygame.event.Event(ev_type, **attrs))
    except Exception as e:
        print(f"[dial] post failed: {e}", flush=True)


def post_digit(d):
    """Post a dialled digit as a key press (also used by the simulator)."""
    key = pygame.K_0 + d
    try:
        from . import haptic          # Settings > HAPTIC buzz per digit
        haptic.tick()
    except Exception:
        pass
    _post(pygame.KEYDOWN, key=key, mod=0, unicode=str(d), scancode=0, dial=True)
    _post(pygame.KEYUP, key=key, mod=0, unicode=str(d), scancode=0, dial=True)


def post_pulse(count):
    _post(DIAL_PULSE, count=count)


def event_digit(ev):
    """The digit 0-9 a KEYDOWN event types (dial, USB keyboard, keypad,
    remote keys), else None."""
    if ev.type != pygame.KEYDOWN:
        return None
    ch = getattr(ev, 'unicode', '') or ''
    if len(ch) == 1 and ch in '0123456789':
        return int(ch)
    if ch:
        return None                       # e.g. shift+1 = '!'
    k = getattr(ev, 'key', None)
    if k is not None and pygame.K_0 <= k <= pygame.K_9:
        return k - pygame.K_0
    kp = [getattr(pygame, f'K_KP{i}', None) for i in range(10)]
    if k in kp and k is not None:
        return kp.index(k)
    return None


def simulate(digit):
    """Dial a digit without hardware: pulses at the real speed, then the digit."""
    def run():
        n = 10 if digit == 0 else digit
        for i in range(1, n + 1):
            post_pulse(i)
            time.sleep(SIM_PULSE_S)
        time.sleep(0.05)
        post_digit(digit)
    threading.Thread(target=run, daemon=True, name='dial-sim').start()


class RotaryDial:
    def __init__(self, pulse_pin=PIN_PULSE, offnormal_pin=PIN_OFFNORMAL):
        self.pulse_pin = pulse_pin
        self.off_pin = offnormal_pin
        self.debug = False
        self._wake = threading.Event()
        GPIO.setmode(GPIO.BCM)
        for pin in (self.pulse_pin, self.off_pin):
            GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        time.sleep(0.01)
        self.rest_p = GPIO.input(self.pulse_pin)
        self.rest_o = GPIO.input(self.off_pin)
        self.offnormal_wired = False     # becomes True the first time it moves
        for pin in (self.pulse_pin, self.off_pin):
            GPIO.add_event_detect(pin, GPIO.BOTH, callback=self._edge)
        threading.Thread(target=self._loop, daemon=True, name='rotary-dial').start()
        print(f"[dial] GPIO pulse={self.pulse_pin} (rest {self.rest_p}, now "
              f"{GPIO.input(self.pulse_pin)}) off-normal={self.off_pin} (rest "
              f"{self.rest_o}, now {GPIO.input(self.off_pin)})", flush=True)

    def _edge(self, channel):
        self._wake.set()

    @staticmethod
    def _wakes_screen():
        try:
            from . import screen_power
            return screen_power.gpio_input()
        except Exception:
            return False

    def _loop(self):
        odd_since = None
        while True:
            fired = self._wake.wait(REST_LEARN_S)
            self._wake.clear()
            if not fired:
                # no edges for REST_LEARN_S: these levels are the resting ones
                p = GPIO.input(self.pulse_pin)
                o = GPIO.input(self.off_pin)
                if (p, o) != (self.rest_p, self.rest_o):
                    print(f"[dial] resting levels now pulse {p} off-normal {o} "
                          f"(were {self.rest_p} {self.rest_o})", flush=True)
                    self.rest_p, self.rest_o = p, o
                continue
            odd_since = None
            try:
                self._read_digit()
            except Exception as e:
                print(f"[dial] {e}", flush=True)

    def _drain(self, quiet_s=0.4, max_s=5.0):
        """After noise: wait until the pulse line has been quiet a moment."""
        t0 = time.time()
        while time.time() - t0 < max_s:
            self._wake.clear()
            if not self._wake.wait(quiet_s):
                return

    def _read_digit(self):
        t0 = time.time()
        stable = self.rest_p
        cand, cand_t = None, 0.0
        last_change = t0
        count = 0
        swallow = None              # decided at the first pulse
        off_active = False
        break_t = None              # when the current pulse break began
        make_t = None               # when the last pulse ended
        noise = 0                   # breaks too short / too close together
        breaks = []                 # break lengths in ms (for the log)
        while True:
            time.sleep(POLL_S)
            now = time.time()
            p = GPIO.input(self.pulse_pin)
            off_active = GPIO.input(self.off_pin) != self.rest_o
            if off_active:
                if not self.offnormal_wired:
                    print("[dial] off-normal contact seen", flush=True)
                self.offnormal_wired = True
                last_change = now           # digit can't end while the dial is off rest
            if p != stable:
                if cand != p:
                    cand, cand_t = p, now
                elif now - cand_t >= STABLE_S:
                    stable, cand = p, None
                    if p != self.rest_p:            # pulse break starts
                        if make_t is not None and now - make_t < PULSE_GAP_MIN_S:
                            noise += 1              # too soon after the last one
                        break_t = now
                    elif break_t is not None:       # pulse ends: count it
                        dur = now - break_t
                        break_t = None
                        make_t = now
                        breaks.append(int(dur * 1000))
                        if dur < PULSE_MIN_S:
                            noise += 1
                        elif count >= 10 or noise >= 3:
                            print(f"[dial] noise on the pulse line, digit dropped "
                                  f"(breaks ms {breaks[:24]})", flush=True)
                            self._drain()
                            return
                        else:
                            count += 1
                            if swallow is None:
                                swallow = self._wakes_screen()
                            if not swallow:
                                post_pulse(count)
                            if self.debug:
                                print(f"[dial] pulse {count} ({dur * 1000:.0f} ms)", flush=True)
                    last_change = now
            else:
                cand = None
            if break_t is not None and now - break_t > PULSE_MAX_S:
                # line stays open: not a dial pulse (loose wire / stuck contact)
                print(f"[dial] pulse line held open - digit dropped "
                      f"(breaks ms {breaks[:24]})", flush=True)
                return
            if stable == self.rest_p and not off_active:
                gap = OFFNORMAL_SETTLE_S if self.offnormal_wired else DIGIT_GAP_S
                if now - last_change >= gap:
                    break
            if now - t0 > MAX_DIGIT_S:
                print(f"[dial] digit timed out (breaks ms {breaks[:24]})", flush=True)
                self._drain()
                return
        self._wake.clear()          # edges seen while sampling are handled
        if noise >= 3:
            print(f"[dial] noisy digit dropped ({count} pulses, breaks ms {breaks[:24]})",
                  flush=True)
            return
        if count == 0 or swallow:
            return
        n = min(count, 10)
        digit = n % 10
        print(f"[dial] digit {digit} ({count} pulses)", flush=True)
        post_digit(digit)


_dial = None


def start():
    """Start the dial reader (Pi only). Safe to call once."""
    global _dial
    if _dial is not None or not HAS_GPIO:
        return _dial
    try:
        _dial = RotaryDial()
    except Exception as e:
        print(f"[dial] not available: {e}", flush=True)
    return _dial
