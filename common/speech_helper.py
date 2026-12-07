"""
SPEECH HELPER - speech-to-text in its own process (Jase, 2026-12-07).

Atlas (common/speech.py) starts this as a child process when the LoRa chat
or Teletype opens and stops it when you leave them. It loads the sherpa-onnx
streaming zipformer model (~12 s, ~127 MB) and then turns clips into text.
Running it apart from Atlas means a memory problem can only ever kill this
helper (its oom_score_adj is 1000, so the kernel picks it first), never
freeze or kill Atlas.

Protocol (one line each, stdin / stdout):
  Atlas  -> helper:  "<id> <path>"   path = raw 16 kHz mono int16 PCM file
                                     (the helper deletes it after reading)
  helper -> Atlas:   {"ready": true, "load_s": 11.8}
                     {"id": 3, "text": "hello 23, over"}
                     {"id": 3, "error": "..."}
                     {"fatal": "..."}          (then exits)

The model drops the first words unless there is silence in front, so 0.5 s
of silence is put before every clip (Jase's test clip was perfect with it).

Run by hand to test a WAV:  python3 speech_helper.py --wav file.wav
"""
import json
import os
import sys
import time

MODEL_DIR = os.path.expanduser(
    '~/atlas_models/sherpa-onnx-streaming-zipformer-en-20M-2023-02-17')
THREADS = 2            # 4 is slower: Atlas itself keeps ~85% of one core busy
RATE = 16000
LEAD_S = 0.5           # silence in front (else the first words are dropped)
TAIL_S = 0.66          # silence after, so the last word is finished

# ============================================================================
# WORD-TO-NUMBER / PUNCTUATION (ported from atlas_launcherV6
# comm_terminal/speech/recognizer.py)
# ============================================================================
_ONES = {
    'zero': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4,
    'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9,
    'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13,
    'fourteen': 14, 'fifteen': 15, 'sixteen': 16, 'seventeen': 17,
    'eighteen': 18, 'nineteen': 19,
}
_TENS = {
    'twenty': 20, 'thirty': 30, 'forty': 40, 'fifty': 50,
    'sixty': 60, 'seventy': 70, 'eighty': 80, 'ninety': 90,
}


def words_to_numbers(text):
    """Number words 0-100 -> digits: "twenty three" -> "23",
    "one hundred" -> "100", "i have five dogs" -> "i have 5 dogs"."""
    words = text.split()
    result = []
    i = 0
    while i < len(words):
        word = words[i]
        if i + 1 < len(words) and words[i + 1] == 'hundred' and word in ('one', 'a'):
            result.append('100')
            i += 2
            continue
        if word == 'hundred':
            result.append('100')
            i += 1
            continue
        if word in _TENS:
            tens_val = _TENS[word]
            if i + 1 < len(words) and words[i + 1] in _ONES:
                ones_val = _ONES[words[i + 1]]
                if 1 <= ones_val <= 9:
                    result.append(str(tens_val + ones_val))
                    i += 2
                    continue
            result.append(str(tens_val))
            i += 1
            continue
        if word in _ONES:
            result.append(str(_ONES[word]))
            i += 1
            continue
        result.append(word)
        i += 1
    return ' '.join(result)


_PUNCT_WORDS = {
    'comma': ',',
    'period': '.',
    'dot': '.',
    'question mark': '?',
    'exclamation': '!',
    'exclamation mark': '!',
    'exclamation point': '!',
    'colon': ':',
    'semicolon': ';',
}
_PUNCT_TWO = {k: v for k, v in _PUNCT_WORDS.items() if ' ' in k}
_PUNCT_ONE = {k: v for k, v in _PUNCT_WORDS.items() if ' ' not in k}


def words_to_punctuation(text):
    """Spoken punctuation -> symbols, attached to the word before:
    "hello comma how are you" -> "hello, how are you"."""
    for phrase, symbol in _PUNCT_TWO.items():
        while phrase in text:
            idx = text.find(phrase)
            text = text[:idx].rstrip() + symbol + text[idx + len(phrase):]
    result = []
    for word in text.split():
        if word in _PUNCT_ONE:
            if result:
                result[-1] = result[-1] + _PUNCT_ONE[word]
            else:
                result.append(_PUNCT_ONE[word])
        else:
            result.append(word)
    return ' '.join(result)


def tidy(text):
    """Model output (upper case) -> lower case with digits and punctuation."""
    text = ' '.join((text or '').lower().split())
    return words_to_punctuation(words_to_numbers(text))


# ============================================================================
# RECOGNIZER
# ============================================================================
def _model_files():
    def pick(name):
        for f in (f'{name}-epoch-99-avg-1.int8.onnx', f'{name}-epoch-99-avg-1.onnx'):
            p = os.path.join(MODEL_DIR, f)
            if os.path.exists(p):
                return p
        raise FileNotFoundError(f'no {name} model in {MODEL_DIR}')
    tokens = os.path.join(MODEL_DIR, 'tokens.txt')
    if not os.path.exists(tokens):
        raise FileNotFoundError(f'no tokens.txt in {MODEL_DIR}')
    return tokens, pick('encoder'), pick('decoder'), pick('joiner')


def load():
    import sherpa_onnx
    tokens, enc, dec, join = _model_files()
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=tokens, encoder=enc, decoder=dec, joiner=join,
        num_threads=THREADS, sample_rate=RATE, feature_dim=80,
        decoding_method='greedy_search')


def transcribe(rec, samples):
    """samples: float sequence at 16 kHz, -1..1 (no numpy in the serving
    path: it would cost ~13 MB of the Pi's memory)."""
    from array import array
    s = rec.create_stream()
    s.accept_waveform(RATE, array('f', bytes(4 * int(LEAD_S * RATE))))
    s.accept_waveform(RATE, samples)
    s.accept_waveform(RATE, array('f', bytes(4 * int(TAIL_S * RATE))))
    s.input_finished()
    while rec.is_ready(s):
        rec.decode_stream(s)
    r = rec.get_result(s)
    return tidy(r if isinstance(r, str) else getattr(r, 'text', ''))


def _say(obj):
    sys.stdout.write(json.dumps(obj) + '\n')
    sys.stdout.flush()


def _mem_available_mb():
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


def _guard(floor_mb):
    """Own memory guard (2026-12-07 freeze): leave at once, before the Pi
    starts thrashing in swap, when MemAvailable drops under floor_mb.
    Exit code 3 = low memory."""
    import threading

    def run():
        while True:
            m = _mem_available_mb()
            if m is not None and m < floor_mb:
                try:
                    sys.stdout.write(json.dumps({'fatal': f'low memory ({m} MB free)'}) + chr(10))
                    sys.stdout.flush()
                except Exception:
                    pass
                os._exit(3)
            time.sleep(0.1)
    threading.Thread(target=run, daemon=True).start()


def _be_expendable():
    """Kernel / earlyoom kill this first when memory runs out; lower CPU
    priority so the screen stays smooth while it loads / decodes."""
    try:
        import ctypes      # process name "atlas_speech" (earlyoom --prefer)
        ctypes.CDLL('libc.so.6').prctl(15, b'atlas_speech', 0, 0, 0)
    except Exception:
        pass
    try:
        with open('/proc/self/oom_score_adj', 'w') as f:
            f.write('1000')
    except Exception:
        pass
    try:
        os.nice(10)
    except Exception:
        pass


def serve(floor_mb=None):
    _be_expendable()
    if floor_mb:
        _guard(floor_mb)
    from array import array
    t0 = time.time()
    try:
        rec = load()
    except Exception as e:
        _say({'fatal': f'{type(e).__name__}: {e}'})
        return 1
    _say({'ready': True, 'load_s': round(time.time() - t0, 1)})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        rid, _, path = line.partition(' ')
        try:
            rid = int(rid)
        except ValueError:
            continue
        try:
            with open(path, 'rb') as f:
                pcm = array('h', f.read())
            t1 = time.time()
            text = transcribe(rec, array('f', [v / 32768.0 for v in pcm]))
            _say({'id': rid, 'text': text,
                  'audio_s': round(len(pcm) / RATE, 2), 'decode_s': round(time.time() - t1, 2)})
        except Exception as e:
            _say({'id': rid, 'error': f'{type(e).__name__}: {e}'})
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    return 0


def _test_wav(paths):
    import wave
    import numpy as np
    _be_expendable()
    t0 = time.time()
    rec = load()
    print(f'load {time.time() - t0:.1f} s')
    for p in paths:
        with wave.open(p) as w:
            rate, ch = w.getframerate(), w.getnchannels()
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if ch > 1:
            pcm = pcm[::ch]
        x = pcm.astype(np.float32) / 32768.0
        if rate != RATE:
            n = int(len(x) * RATE / rate)
            x = np.interp(np.arange(n) * rate / RATE, np.arange(len(x)), x).astype(np.float32)
        t1 = time.time()
        text = transcribe(rec, x)
        print(f'{os.path.basename(p)}: {len(x) / RATE:.2f} s audio, decode {time.time() - t1:.2f} s')
        print('  ' + text)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--wav':
        _test_wav(sys.argv[2:])
    else:
        floor = None
        if len(sys.argv) > 2 and sys.argv[1] == '--floor':
            floor = int(sys.argv[2])
        sys.exit(serve(floor))
