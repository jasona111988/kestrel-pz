"""
Saved phrases for the T9 ring's PHRASE list (Jase, 2026-12-07).
Shared by the Comm Terminal and Teletype (comm_terminal/data/phrases.json).
The starter phrases can be deleted like any other.
"""

import json
import os

DEFAULT_PHRASES = [
    "COPY THAT",
    "ON MY WAY",
    "STANDING BY",
    "ALL GOOD HERE",
    "WHERE ARE YOU?",
    "NEED ASSISTANCE",
    "RETURNING TO BASE",
    "SIGNAL CHECK, HOW COPY?",
]
MAX_PHRASES = 40

_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'data', 'phrases.json')


def load():
    try:
        with open(_FILE) as f:
            data = json.load(f)
        if isinstance(data, list):
            return [str(p) for p in data]
    except Exception:
        pass
    return list(DEFAULT_PHRASES)


def save(phrases):
    try:
        os.makedirs(os.path.dirname(_FILE), exist_ok=True)
        tmp = _FILE + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(phrases[:MAX_PHRASES], f, indent=1)
        os.replace(tmp, _FILE)
    except Exception as e:
        print(f"[T9] phrases not saved: {e}")


def add(text):
    text = (text or '').strip()
    if not text:
        return False
    items = load()
    if text in items:
        return False
    items.append(text)
    save(items)
    return True


def remove(index):
    items = load()
    if 0 <= index < len(items):
        items.pop(index)
        save(items)
