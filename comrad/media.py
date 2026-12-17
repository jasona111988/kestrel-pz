"""
ComRad's sound files and albums (handoff sections 3 and 7).

A transmission is exactly what Atlas would play over the air, as a WAV:
mono, 16-bit, 11025 Hz.
  picture (PHOTO)  SSTV audio, then 1.0 s silence + the teletype burst of its
                   text + 0.3 s silence (Atlas's own sstv/main.py _text_burst)
  video            FAST SCAN audio (its text goes as its own text transmission)
  text             teletype only, resampled 8000 -> 11025 Hz

Atlas's encoders are imported read-only (sstv/ must be on sys.path, as for
Teletype). Received and sent items land in Atlas's shared albums so the SSTV
gallery's RECEIVED / SENT filters show them.
"""
import io
import os
import time
import wave

import numpy as np

import config as sstv_config                      # sstv/config.py
from atlas_mini.common import albums_store as A

FS = sstv_config.SAMPLE_RATE                      # 11025
PHOTO_MODES = ['Robot 36', 'Robot 72', 'Robot 24', 'Martin M1', 'Martin M2',
               'Scottie S1', 'Scottie S2', 'Scottie DX', 'PD 50', 'PD 90', 'PD 120',
               'PD 180', 'B&W 8', 'B&W 12', 'B&W 24', 'B&W 36']
TEXT_MODES = ['CONTESTIA', 'OLIVIA', 'MFSK16']
MAX_TEXT = 300                                    # the chat box limit (phone: 300)


# ─── WAV bytes ─────────────────────────────────────────────────────────────

def wav_bytes(samples, rate=FS):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(samples, dtype=np.int16).tobytes())
    return buf.getvalue()


def read_wav(data):
    """int16 samples at 11025 Hz from WAV bytes (any rate / width / channels)."""
    with wave.open(io.BytesIO(data), 'rb') as w:
        nch, sw, fr = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        x = np.frombuffer(raw, dtype=np.int16)
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.int16) - 128) * 256
    elif sw == 4:
        x = (np.frombuffer(raw, dtype=np.int32) >> 16).astype(np.int16)
    else:
        raise ValueError('UNSUPPORTED SOUND FILE')
    if nch > 1:
        x = x.reshape(-1, nch)[:, 0]
    if fr != FS and len(x):
        n = int(len(x) * FS / fr)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x.astype(np.float32))
    return np.asarray(x, dtype=np.int16)


def seconds(samples):
    return max(0.1, len(samples) / float(FS))


# ─── encoding ──────────────────────────────────────────────────────────────

def _tty():
    from atlas_mini.teletype import modem
    return modem


def text_audio(text, mode):
    m = _tty()
    md = m.make_modem(mode)
    a = m.loud(md.encode(text))
    a = m.resample(a, m.FS, FS)
    return np.clip(a * 32767.0, -32767, 32767).astype(np.int16)


def text_burst(text, mode):
    """The text after a photo: 1.0 s gap, burst, 0.3 s tail (as SSTV sends it)."""
    a = text_audio(text, mode).astype(np.float32)
    gap = np.zeros(int(FS * sstv_config.TX_TEXT_GAP), np.float32)
    tail = np.zeros(int(FS * 0.3), np.float32)
    return np.concatenate((gap, a, tail)).astype(np.int16)


def photo_audio(arr, mode, text='', text_mode='CONTESTIA', progress=None):
    from sstv_encoder import SSTVEncoder, TX_MODE_FROM_NAME
    enc = SSTVEncoder(FS)
    cb = (lambda row, total: progress(row / float(max(1, total)))) if progress else None
    x = enc.encode(np.asarray(arr)[..., :3], TX_MODE_FROM_NAME[mode], progress_callback=cb)
    if text and text.strip():
        x = np.concatenate((x, text_burst(text, text_mode)))
    return x.astype(np.int16)


def video_audio(frames, color='B/W', sound=None):
    """FAST SCAN, phone SIMPLE look: SHARP, the clip's length; VOICE +
    SCRAMBLE when the clip has sound."""
    import fastscan as fsx
    mode = fsx.MODE_CLR if color == 'CLR' else fsx.MODE_BW
    spec = fsx.Spec(mode=mode, quality='SHARP', frames=len(frames),
                    sound='VOICE' if sound is not None and len(sound) else '',
                    scramble=sound is not None and len(sound) > 0)
    return fsx.encode(frames, spec, sound), spec


def load_photo(path):
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        return np.array(im.convert('RGB'))


def load_clip(path):
    import fastscan as fsx
    frames = fsx.load_gif(path)
    try:
        sound = fsx.load_sound(path)
    except Exception:
        sound = None
    return frames, sound


# ─── albums ────────────────────────────────────────────────────────────────

def _ts():
    return time.strftime('%Y%m%d_%H%M%S')


def _unique(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f'{stem}_{n}{ext}'):
        n += 1
    return f'{stem}_{n}{ext}'


def _png_bytes(arr):
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(np.asarray(arr)[..., :3]).astype(np.uint8)).save(buf, format='PNG')
    return buf.getvalue()


def save_rx_photo(album, mode, arr, text=''):
    A.ensure_album(album)
    path = _unique(os.path.join(A.album_dir(album), f"rx_{(mode or 'img').replace(' ', '_')}_{_ts()}.png"))
    A.write_bytes(path, _png_bytes(arr))
    if text:
        A.write_bytes(os.path.splitext(path)[0] + '.txt', text.encode('utf-8'))
    return path


def save_sent_photo(album, arr, text=''):
    A.ensure_album(album)
    path = _unique(os.path.join(A.album_dir(album), f"img_{_ts()}.png"))
    A.write_bytes(path, _png_bytes(arr))
    if text:
        A.write_bytes(os.path.splitext(path)[0] + '.txt', text.encode('utf-8'))
    A.mark_sent(album, os.path.basename(path))
    return path


def save_clip(album, frames, mode, tag, sound=None, fps=None):
    """tag 'RCVD' or 'SENT' -> clip_<tag>_<FSBW|FSCLR>_<ts>.gif (+ .wav sound)."""
    import fastscan as fsx
    A.ensure_album(album)
    path = _unique(os.path.join(A.album_dir(album), fsx.clip_name(tag, mode)))
    if sound is not None and len(sound):
        fsx.save_sound(path, sound)
    fsx.save_gif(frames, path, fps=fps or fsx.CLIP_FPS)
    return path


def save_text(album, text, mode, direction, peer):
    """Texts go in Teletype's text albums (never the picture gallery)."""
    return A.save_text(album, 'DRAFT', {'text': text, 'time': time.strftime('%Y-%m-%d %H:%M'),
                                        'source': f"comrad {'rx' if direction == 'in' else 'tx'} {peer}",
                                        'mode': mode})


def item_text(path):
    """The words kept with an album item (photo .txt, or a text record)."""
    if not path:
        return ''
    try:
        if path.endswith('.tty'):
            return A.read_text(path).get('text', '')
        side = os.path.splitext(path)[0] + '.txt'
        if os.path.exists(side):
            with open(side, 'r', encoding='utf-8') as f:
                return f.read()
    except Exception:
        pass
    return ''


def album_media(album):
    """Photos and videos of one picture album, newest first."""
    try:
        paths = A.items(album)
    except Exception:
        return []
    out = [p for p in paths if A.kind_of(p) in ('pic', 'flick')]
    out.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return out
