"""
Word bank for the T9 ring's WORD suggestions (Jase, 2026-12-07).

Suggestions used to come from a small alphabetical list, so common words
and any place name were missing or buried. Now:

  * COMMON  - everyday English in rough order of how often it is used,
  * RADIO   - radio / mesh / outdoor words,
  * PLACES  - US states and cities (Inland Empire and SoCal first), plus
              big world cities, with capitals kept ("Riverside"),
  * LEARNED - every word you send, and words in messages you receive, are
              counted (comm_terminal/data/learned_words.json); the words you
              use most come first, so names, call signs and slang you use
              show up after a letter or two.

predict(prefix) gives the best matches: your own words first (most used
first), then the built-in list in its usage order.
"""

import json
import os
import re
import threading

COMMON = """
the be to of and a in that have i it for not on with he as you do at this but
his by from they we say her she or an will my one all would there their what so
up out if about who get which go me when make can like time no just him know
take people into year your good some could them see other than then now look
only come its over think also back after use two how our work first well way
even new want because any these give day most us is are was were has had been
am did does doing said got going yes yeah ok okay thanks thank please sorry hi
hello hey bye goodbye morning night afternoon evening today tomorrow tonight
yesterday soon later now here there where why how what when who which whose
very really much many more less few lot little big small long short high low
right left up down in out on off under over near far around through between
before after during while until since again still already never always often
sometimes maybe probably sure fine great nice cool awesome bad sad happy glad
tired hungry cold hot warm wet dry fast slow early late ready busy free open
closed home house work school store car truck road street way place area town
city state country north south east west back front side top bottom middle end
start stop wait leave stay find keep let put tell ask need feel try call help
show turn move live play run walk drive ride bring buy pay send hear listen talk
read write watch meet eat drink sleep wake check fix test lost found coming
went gone come came see saw seen know knew think thought want wanted need
needed got get getting make made take took give gave tell told say said
something nothing anything everything someone anyone everyone nobody somewhere
anywhere everywhere thing things stuff people person man woman kid kids family
friend friends guy guys dad mom brother sister son daughter wife husband
minute minutes hour hours second seconds week weeks month months year years
day days time times last next first second third once twice half full empty
one two three four five six seven eight nine ten hundred thousand
monday tuesday wednesday thursday friday saturday sunday weekend
water food coffee lunch dinner breakfast gas fuel money phone light power
should could would might must shall may can will cant wont dont didnt doesnt
isnt arent wasnt werent im ive ill id youre theyre were thats whats lets
also just only even still too very quite pretty enough else instead though
because although unless whether either neither both each every all any some
yes no maybe not
"""

RADIO = """
copy roger over out standby standing affirmative negative wilco received
receiving signal strong weak loud clear static noise check radio check
mesh node nodes relay repeater router antenna battery charge charging solar
channel frequency range distance hops hop message messages text broadcast
direct private public room rooms code key invite join leave member members
location position gps map coordinates grid heading bearing miles mile feet
north south east west trail camp base station tower hill ridge canyon valley
river lake creek mountain peak summit desert beach coast forest road highway
freeway exit gate parking lot rally point meetup meet arrived arriving leaving
eta delayed delay emergency help medical injured safe okay status update net
weather rain snow wind storm fire smoke power outage cell service offline
online connected connection lost found headed heading returning return
atlas sstv teletype picture image photo transmit receive transmitting
callsign ham amateur operator band vhf uhf lora meshtastic heltec
"""

PLACES = """
Riverside Corona Norco Eastvale Jurupa Moreno Valley Perris Menifee Murrieta
Temecula Lake Elsinore Wildomar Hemet San Jacinto Beaumont Banning Yucaipa
Redlands Loma Linda Colton Grand Terrace Highland San Bernardino Rialto Fontana
Ontario Upland Rancho Cucamonga Chino Hills Montclair Claremont Pomona
Diamond Bar Calimesa Palm Springs Cathedral City Palm Desert Indio Coachella
La Quinta Rancho Mirage Twentynine Palms Yucca Joshua Tree Victorville
Hesperia Apple Valley Barstow Big Bear Lake Arrowhead Idyllwild
Anaheim Irvine Santa Ana Orange Fullerton Huntington Beach Newport Costa Mesa
Garden Grove Tustin Mission Viejo Laguna Niguel Dana Point San Clemente
Long Beach Los Angeles Pasadena Glendale Burbank Santa Monica Malibu Torrance
Hollywood Downey Whittier Ventura Oxnard Santa Barbara Bakersfield Fresno
San Diego Oceanside Carlsbad Escondido Encinitas Chula Vista El Cajon
San Francisco Oakland Berkeley San Jose Sacramento Stockton Modesto Monterey
Santa Cruz Napa Redding Eureka Reno Tahoe Las Vegas Henderson Phoenix Tucson
Mesa Scottsdale Flagstaff Sedona Yuma Albuquerque Santa Fe Denver Boulder
Salt Lake Provo Boise Portland Seattle Spokane Tacoma Anchorage Honolulu
Dallas Houston Austin San Antonio El Paso Fort Worth Oklahoma Tulsa Kansas
Wichita Omaha Lincoln Minneapolis Saint Paul Chicago Milwaukee Detroit
Cleveland Columbus Cincinnati Indianapolis Louisville Nashville Memphis
Atlanta Miami Orlando Tampa Jacksonville Charlotte Raleigh Richmond
Washington Baltimore Philadelphia Pittsburgh Boston New York Brooklyn Newark
Buffalo Albany Hartford Providence Portland Burlington New Orleans
Birmingham Little Rock Jackson Saint Louis Des Moines Fargo Billings Cheyenne
Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware
Florida Georgia Hawaii Idaho Illinois Indiana Iowa Kansas Kentucky Louisiana
Maine Maryland Massachusetts Michigan Minnesota Mississippi Missouri Montana
Nebraska Nevada Hampshire Jersey Mexico Carolina Dakota Ohio Oklahoma Oregon
Pennsylvania Rhode Island Tennessee Texas Utah Vermont Virginia Wisconsin
Wyoming America USA SoCal Inland Empire Orange County Coachella Mojave
Canada Toronto Vancouver Montreal Tijuana Ensenada Mexico London Paris Berlin
Madrid Rome Dublin Amsterdam Tokyo Osaka Seoul Beijing Shanghai Sydney
Melbourne Auckland Manila Singapore Bangkok Mumbai Delhi Dubai Cairo
"""

_LEARN_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'data', 'learned_words.json')
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z']{1,23}")

_lock = threading.Lock()
_learned = None          # word (lower) -> [count, spelling as used]
_ranked = None           # built-in list: [(lower, spelling)] in usage order
_save_timer = None


def _build_ranked():
    seen = set()
    out = []
    for block in (COMMON, RADIO, PLACES):
        for w in block.split():
            key = w.lower()
            if key not in seen and len(key) > 1:
                seen.add(key)
                out.append((key, w))
    return out


def _load():
    global _learned, _ranked
    if _ranked is None:
        _ranked = _build_ranked()
        try:   # the older alphabetical list stays as a last resort
            from .t9_keyboard import WORD_DICT
            have = {k for k, _ in _ranked}
            _ranked += [(w, w) for w in WORD_DICT if w not in have and len(w) > 1]
        except Exception:
            pass
    if _learned is None:
        try:
            with open(_LEARN_FILE) as f:
                _learned = {k: list(v) for k, v in json.load(f).items()}
        except Exception:
            _learned = {}


def predict(prefix, limit=20):
    """Best words starting with `prefix` (not the prefix itself)."""
    p = (prefix or '').lower()
    if not p:
        return []
    with _lock:
        _load()
        mine = sorted(((v[0], k, v[1]) for k, v in _learned.items()
                       if k.startswith(p) and k != p), reverse=True)
        out = [spell for _, _, spell in mine]
        used = {s.lower() for s in out}
        for key, spell in _ranked:
            if len(out) >= limit:
                break
            if key.startswith(p) and key != p and key not in used:
                out.append(spell)
                used.add(key)
    return out[:limit]


def learn(text, weight=1):
    """Count the words in a message (sent: weight 2, received: 1)."""
    words = _WORD_RE.findall(text or '')
    if not words:
        return
    with _lock:
        _load()
        for w in words:
            key = w.lower()
            entry = _learned.get(key)
            # keep a capital if the word is usually written with one
            spell = w if (w[0].isupper() and not w.isupper()) else key
            if entry is None:
                _learned[key] = [weight, spell]
            else:
                entry[0] += weight
                if spell != key:
                    entry[1] = spell
        if len(_learned) > 5000:      # keep the file small: drop the rarest
            for k, _ in sorted(_learned.items(), key=lambda kv: kv[1][0])[:500]:
                _learned.pop(k, None)
    _save_soon()


def _save_soon():
    global _save_timer
    if _save_timer is not None:
        return

    def save():
        global _save_timer
        _save_timer = None
        with _lock:
            data = dict(_learned)
        try:
            os.makedirs(os.path.dirname(_LEARN_FILE), exist_ok=True)
            tmp = _LEARN_FILE + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(data, f)
            os.replace(tmp, _LEARN_FILE)
        except Exception as e:
            print(f"[T9] learned words not saved: {e}")

    _save_timer = threading.Timer(3.0, save)
    _save_timer.daemon = True
    _save_timer.start()
