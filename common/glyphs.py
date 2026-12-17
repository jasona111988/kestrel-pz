"""
Retro emoji glyphs (Jase, 2026-12-17): every emoji is drawn as a one-bit
16x16 pixel glyph in the theme colour, never a colour emoji.

Data: common/glyphs/atlas_emoji_glyphs.tsv (CODE<TAB>ROWS<TAB>NAME, drawn from
Noto Emoji, SIL OFL 1.1: keep AtlasGlyphs_OFL.txt with it). The protocol is in
common/glyphs/Emoji_for_Atlas.txt (from the phone app).

Inside Atlas an emoji is kept as its CODE WORD, e.g. ':1F602:' (what the
EMOJI picker on the T9 ring inserts). On the air:
  * Teletype / ComRad (Contestia, Olivia, MFSK) carry the code word as it is,
    the same as the phone app sends and understands;
  * LoRa (Meshtastic) carries real emoji characters (to_unicode() just
    before sending), so phones on the mesh see normal emoji.
  * raw audio that anyone may hear - Teletype on the air, SSTV picture
    text, cassette recordings - carries ASCII: a classic emoticon for the
    emoji that have a clear one (:) <3 :D), else the emoji's name as a word
    (:PIZZA:) (Jase, 2026-12-17). to_air() before encoding.
Text to draw may hold code words, real emoji characters (a LoRa message from
a phone) or those on-air forms: render() / size() / tokens() show them all as
glyphs. Emoticons only count when they stand on their own (spaces round
them), and :WORD: only when WORD is an emoji's name, so times like 10:30:00
and words like I/O are never touched.
"""
import os
import re

import pygame

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'glyphs')
TSV = os.path.join(HERE, 'atlas_emoji_glyphs.tsv')

CODE_RE = re.compile(r':([0-9A-Fa-f]{2,6}(?:[-+][0-9A-Fa-f]{2,6})*):')
_SKIN = re.compile(r'[-+]?(?:1F3F[B-F]|1F9B[0-3])(?=[-+]|$)')

# picker page 1: the 60 most used (Emoji_for_Atlas.txt section 5), most used first
TOP60 = ['1F602', '2764', '1F923', '1F44D', '1F62D', '1F64F', '1F618', '1F970', '1F60D', '1F60A',
         '1F389', '1F601', '1F495', '1F97A', '1F605', '1F525', '1F926', '1F937', '1F644', '1F606',
         '1F917', '1F609', '1F382', '1F914', '1F44F', '1F642', '1F633', '1F973', '1F60E', '1F44C',
         '1F4AA', '2728', '1F440', '1F60B', '1F60F', '1F622', '1F4AF', '1F339', '1F603', '1F621',
         '1F61C', '1F648', '1F91E', '1F604', '1F64C', '1F480', '1F494', '1F631', '1F634', '1F610',
         '1F607', '1F608', '1F3B6', '270C', '1F61E', '1F4A9', '2705', '1F44B', '1F62E', '1F92C']

# where each group starts in the TSV (Unicode group order)
GROUP_STARTS = [('SMILEYS', '1F600'), ('PEOPLE', '1F44B'), ('ANIMALS', '1F435'),
                ('FOOD', '1F347'), ('TRAVEL', '1F30D'), ('ACTIVITIES', '1F383'),
                ('OBJECTS', '1F453'), ('SYMBOLS', '1F3E7'), ('FLAGS', '1F3C1')]

# on-air ASCII look-alikes (Emoji_for_Atlas.txt section 5), only those that
# survive Contestia (no ^ _ \ [ ] | ~) and can't be mistaken for plain text;
# every other emoji goes on the air as :NAME:
AIR_ASCII = {
    '1F602': 'XD', '2764': '<3', '1F923': 'XXD', '1F44D': '(Y)', '1F62D': ":'(((",
    '1F618': ':-*', '1F970': '<3:)', '1F60A': '=)', '1F601': ':D', '1F495': '<3<3',
    '1F606': '>W<', '1F609': ';)', '1F914': ':-/', '1F44F': '*CLAP*', '1F642': ':)',
    '1F973': '<:D', '1F60E': 'B-)', '1F4AA': 'C(:', '2728': '*.*', '1F440': 'O.O',
    '1F60B': ':P', '1F622': ":'(", '1F339': '@}->--', '1F603': ':-D', '1F621': '>:(',
    '1F61C': ';P', '1F604': '=D', '1F480': '8-X', '1F494': '</3', '1F631': ':-O',
    '1F610': ':|', '1F607': 'O:)', '1F608': '>:)', '1F61E': ':-(', '1F4A9': '(@)',
    '1F44B': 'O/', '1F62E': ':O', '1F92C': '#@$%!',
}
_ASCII_CODE = {v: k for k, v in AIR_ASCII.items()}
_EMOTICON_RE = re.compile(
    r'(?<!\S)(' + '|'.join(re.escape(a) for a in sorted(_ASCII_CODE, key=len, reverse=True))
    + r')(?=$|\s|[.,!?](?:\s|$))', re.IGNORECASE)
_WORD_RE = re.compile(r':([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*):')
_WORDS = None        # NAME-WORD -> code

_G = None            # code -> 16 row ints
_NAMES = {}
_ORDER = []          # TSV order (no UNKNOWN, no single regional indicators)
_MAXLEN = 1          # longest emoji in characters


def _load():
    global _G, _ORDER, _MAXLEN
    if _G is not None:
        return _G
    g = {}
    order = []
    try:
        with open(TSV, encoding='utf-8') as f:
            for line in f:
                if line.startswith('#') or not line.strip():
                    continue
                code, rows, name = line.rstrip('\n').split('\t', 2)
                g[code] = [int(rows[i:i + 4], 16) for i in range(0, 64, 4)]
                _NAMES[code] = name
                if code != 'UNKNOWN' and not ('1F1E6' <= code <= '1F1FF' and len(code) == 5):
                    order.append(code)
                _MAXLEN = max(_MAXLEN, code.count('-') + code.count('+') * 2 + 1)
    except OSError as e:
        print(f'[glyphs] table missing: {e}', flush=True)
    _G, _ORDER = g, order
    return g


def name(code):
    _load()
    return _NAMES.get(code, '').upper()


def order():
    _load()
    return _ORDER


def groups():
    """[(group name, index into order())]"""
    o = order()
    pos = {c: i for i, c in enumerate(o)}
    return [(n, pos[c]) for n, c in GROUP_STARTS if c in pos]


# ─── codes ────────────────────────────────────────────────────────────────

def code_of(emoji):
    """Real emoji characters -> code (no colons): FE0F dropped, '+' = ZWJ."""
    out = ''
    for ch in emoji:
        cp = ord(ch)
        if cp == 0xFE0F:
            continue
        if cp == 0x200D:
            out += '+'
            continue
        if out and not out.endswith('+'):
            out += '-'
        out += '%X' % cp
    return out


def glyph_for(code):
    g = _load()
    code = code.upper()
    if code in g:
        return g[code]
    plain = _SKIN.sub('', code).lstrip('-+')
    if plain in g:
        return g[plain]
    # an emoji not in the table: '?' glyph; a code word that can't be a
    # character at all (e.g. :1F999F:) stays as text (Teletype spec 2026-12-17)
    if re.match(r'1F[0-9A-F]{3}', code) and all(
            p and int(p, 16) <= 0x10FFFF for p in re.split(r'[-+]', code)):
        return g.get('UNKNOWN')
    return None


def to_unicode(text):
    """Code words -> real emoji characters (for LoRa / Meshtastic)."""
    def rep(m):
        if glyph_for(m.group(1)) is None:
            return m.group(0)
        out = ''
        for part in re.split(r'([-+])', m.group(1).upper()):
            if part == '+':
                out += '‍'
            elif part and part != '-':
                out += chr(int(part, 16))
        if len(out) == 1 and ord(out) < 0x1F000:
            out += '️'          # e.g. a heart: ask for the emoji look
        return out
    return CODE_RE.sub(rep, text)


def _word(code):
    nm = re.sub(r'[^A-Z0-9]+', '-', name(code)).strip('-')
    return nm or code


def _words():
    global _WORDS
    if _WORDS is None:
        _load()
        _WORDS = {_word(c): c for c in _NAMES if c != 'UNKNOWN'}
    return _WORDS


def to_air(text):
    """Code words / real emoji -> plain ASCII for raw audio (Teletype on the
    air, SSTV picture text, cassette): an emoticon (:) <3) where there is a
    clear one, else :NAME: (e.g. :PIZZA:). Spaces are added round them where
    needed so the far end reads them back as emoji."""
    if not has_emoji(text):
        return text
    toks = tokens(text)
    s = ''
    for k, t in enumerate(toks):
        if not isinstance(t, tuple):
            s += t
            continue
        code = t[2] if len(t) > 2 else 'UNKNOWN'
        a = '?' if code == 'UNKNOWN' else (AIR_ASCII.get(code) or ':' + _word(code) + ':')
        if s and not s[-1].isspace():
            s += ' '
        s += a
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        if nxt is not None and not (isinstance(nxt, str) and (nxt[0].isspace() or nxt[0] in '.,!?')):
            s += ' '
    return s


_air_cache = {}


def from_air(text):
    """Emoticons and :NAME: words heard on the air -> code words (drawn as glyphs)."""
    hit = _air_cache.get(text)
    if hit is not None:
        return hit
    out = text
    if ':' in out:
        w = _words()
        out = _WORD_RE.sub(lambda m: (':' + w[m.group(1).upper()] + ':') if m.group(1).upper() in w
                           and any(ch.isalpha() for ch in m.group(1)) else m.group(0), out)
    out = _EMOTICON_RE.sub(lambda m: ':' + _ASCII_CODE.get(m.group(1).upper(), _ASCII_CODE.get(m.group(1), '')) + ':'
                           if (_ASCII_CODE.get(m.group(1).upper()) or _ASCII_CODE.get(m.group(1))) else m.group(0), out)
    if len(_air_cache) > 3000:
        _air_cache.clear()
    _air_cache[text] = out
    return out


def has_emoji(text):
    if not text:
        return False
    if ':' in text and CODE_RE.search(text):
        return True
    if any(ord(c) >= 0x203C for c in text):
        return True
    return from_air(text) != text


def _emoji_at(text, i):
    """(length, rows) of a real emoji starting at text[i], or None."""
    if ord(text[i]) < 0x203C:
        return None
    g = _load()
    for n in range(min(len(text) - i, _MAXLEN + 4), 0, -1):
        seq = text[i:i + n]
        code = code_of(seq)
        if code in g or _SKIN.sub('', code).lstrip('-+') in g:
            # take a trailing FE0F along
            while i + n < len(text) and text[i + n] == '️':
                n += 1
            return n, glyph_for(code)
    if 0x1F000 <= ord(text[i]) <= 0x1FAFF:
        return 1, g.get('UNKNOWN')
    return None


_tok_cache = {}


def tokens(text):
    """text -> list of str runs and ('G', rows) glyphs."""
    hit = _tok_cache.get(text)
    if hit is not None:
        return hit
    key = text
    text = from_air(text)
    out = []
    run = ''
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == ':':
            m = CODE_RE.match(text, i)
            if m:
                rows = glyph_for(m.group(1))
                if rows is not None:
                    if run:
                        out.append(run)
                        run = ''
                    out.append(('G', rows, _known(m.group(1))))
                    i = m.end()
                    continue
        elif ord(ch) >= 0x203C:
            e = _emoji_at(text, i)
            if e:
                if run:
                    out.append(run)
                    run = ''
                out.append(('G', e[1], _known(code_of(text[i:i + e[0]]))))
                i += e[0]
                continue
        run += ch
        i += 1
    if run:
        out.append(run)
    if len(_tok_cache) > 2000:
        _tok_cache.clear()
    _tok_cache[key] = out
    return out


def _known(code):
    """The table code a glyph came from (skin tones dropped), or UNKNOWN."""
    g = _load()
    code = code.upper()
    if code in g:
        return code
    plain = _SKIN.sub('', code).lstrip('-+')
    return plain if plain in g else 'UNKNOWN'


def safe_cut(text, n):
    """n moved back so a cut never lands inside a code word / emoji."""
    for m in CODE_RE.finditer(text):
        if m.start() < n < m.end():
            return m.start()
    return n


def last_token_len(text):
    """Characters of the last emoji at the end of text (0 if none): DEL
    removes a whole emoji at once."""
    if text.endswith(':'):
        m = re.search(r':([0-9A-Fa-f]{2,6}(?:[-+][0-9A-Fa-f]{2,6})*):$', text)
        if m and glyph_for(m.group(1)) is not None:
            return len(m.group(0))
    return 0


# ─── drawing ──────────────────────────────────────────────────────────────

_surf_cache = {}


def glyph_surface(rows, scale, color):
    key = (id(rows), scale, tuple(color[:3]))
    s = _surf_cache.get(key)
    if s is None:
        s = pygame.Surface((16 * scale, 16 * scale), pygame.SRCALPHA)
        col = tuple(color[:3])
        for gy, r in enumerate(rows):
            gx = 0
            while gx < 16:
                if r & (0x8000 >> gx):
                    w = 1
                    while gx + w < 16 and r & (0x8000 >> (gx + w)):
                        w += 1
                    s.fill(col, (gx * scale, gy * scale, w * scale, scale))
                    gx += w
                else:
                    gx += 1
        if len(_surf_cache) > 600:
            _surf_cache.clear()
        _surf_cache[key] = s
    return s


def scale_for(height):
    """Integer glyph scale for a line of text this tall (pixels stay crisp)."""
    return 2 if height >= 28 else 1


def glyph_w(height):
    return 16 * scale_for(height) + 2


def size(font, text):
    """Like font.size(), with emoji drawn as glyphs."""
    if not has_emoji(text):
        return font.size(text)
    h = font.get_height()
    w = 0
    for t in tokens(text):
        w += glyph_w(h) if isinstance(t, tuple) else font.size(t)[0]
    return w, max(h, 16 * scale_for(h))


def render(font, text, aa, color, background=None):
    """Like font.render(), with emoji drawn as glyphs in the text colour."""
    if not has_emoji(text):
        return font.render(text, aa, color) if background is None else font.render(text, aa, color, background)
    h = font.get_height()
    sc = scale_for(h)
    w, hh = size(font, text)
    surf = pygame.Surface((max(1, w), hh), pygame.SRCALPHA)
    if background is not None:
        surf.fill(background)
    x = 0
    for t in tokens(text):
        if isinstance(t, tuple):
            g = glyph_surface(t[1], sc, color)
            surf.blit(g, (x + 1, (hh - g.get_height()) // 2))
            x += glyph_w(h)
        else:
            s = font.render(t, aa, color)
            surf.blit(s, (x, (hh - s.get_height()) // 2))
            x += s.get_width()
    return surf
