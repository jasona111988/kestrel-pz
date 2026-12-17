"""
Receiving a ComRad transmission on Atlas (Jase, 2026-12-16):

  The transmission is PLAYED OUT LOUD through the speaker, and the very same
  samples are DECODED INSIDE ATLAS in step with the sound (not from the mic).
  The photo builds up line by line / the text types out while it plays.

Speaker: always the sound card's own speaker (plain aplay on the USB card),
never the radio modem or Bluetooth, so a ComRad message can never go out
over the air by accident (open question 14.1, suggested answer).

Decoders are Atlas's own (imported read-only): SSTVDecoder + VISDetector for
photos (Robot 36 colour clean-up at the end, like RX COLOR = CLEAN), the
teletype DecoderWorker for texts (also the text after a photo), and the FAST
SCAN decoder for videos.
"""
import shutil
import subprocess
import threading
import time

import numpy as np

import config as sstv_config

FS = sstv_config.SAMPLE_RATE
TAIL_S = 2.5            # keep decoding this long after the sound ends
SPEAKER_LATENCY_S = 0.15


# ─── speaker ───────────────────────────────────────────────────────────────

def _card():
    try:
        from audio_io import find_alsa_card
        return find_alsa_card()
    except Exception:
        return None


class Speaker:
    """Plays int16 11025 Hz mono through the USB sound card's speaker."""

    def __init__(self):
        self.proc = None
        self.playing = False
        self.t0 = None
        self.ok = False

    def play(self, samples):
        self.stop()
        card = _card()
        self.t0 = time.time()
        if card is None or not shutil.which('aplay'):
            print('[COMRAD] no sound card speaker: decoding silently', flush=True)
            self.ok = False
            return False
        try:
            self.proc = subprocess.Popen(
                ['aplay', '-q', '-D', f'plughw:{card},0', '-f', 'S16_LE', '-r', str(FS), '-c', '1',
                 '-t', 'raw', '--buffer-time=200000'],
                stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as e:
            print(f'[COMRAD] speaker failed: {e}', flush=True)
            self.ok = False
            return False
        self.ok = True
        self.playing = True
        data = np.asarray(samples, dtype=np.int16).tobytes()
        proc = self.proc
        self.t0 = time.time() + SPEAKER_LATENCY_S

        def run():
            step = FS // 4 * 2
            try:
                for i in range(0, len(data), step):
                    if not self.playing:
                        break
                    proc.stdin.write(data[i:i + step])
                proc.stdin.close()
                proc.wait()
            except Exception:
                pass
            self.playing = False
        threading.Thread(target=run, daemon=True).start()
        return True

    def stop(self):
        self.playing = False
        p = self.proc
        self.proc = None
        if p is not None and p.poll() is None:
            try:
                p.kill()
                p.wait(timeout=1)
            except Exception:
                pass


# ─── receiver ──────────────────────────────────────────────────────────────

class Picture:
    """A photo as it builds up."""

    def __init__(self, mode, w, h):
        self.mode, self.w, self.h = mode, w, h
        self.arr = np.zeros((h, w, 3), dtype=np.uint8)
        self.lines = 0
        self.y_offset = 0
        self.unsynced = set()
        self.r36_lines = None
        self.version = 0

    def set_line(self, y, rgb):
        n = min(self.w, len(rgb))
        self.arr[y, :n] = rgb[:n]
        self.lines = max(self.lines, y + 1)
        self.version += 1


class Receiver:
    """kind: 'picture' | 'video' | 'text'. mode: the server's mode field."""

    def __init__(self, samples, kind, mode=''):
        self.samples = np.asarray(samples, dtype=np.int16)
        self.kind = kind
        self.mode = mode or ''
        self.total = len(self.samples) + int(TAIL_S * FS)
        self.pos = 0
        self.speaker = Speaker()
        self.started = False
        self.done = False
        self.stopped = False
        self.picture = None          # Picture
        self.text = ''
        self.text_mode = ''
        self.clip = None             # video: FastScanDecoder while it comes in
        self.clip_frames = None      # finished video frames
        self.clip_sound = None
        self.clip_fps = None
        self.level = 0.0
        self._worker = None
        self._dec = None
        self._vis = None
        self._vis_line0 = None
        self._fs_pending = None
        self._fs_base = 0
        self._txt_from = None        # sample where the text decoder starts (photo: after the picture)
        if kind == 'text':
            self._txt_from = 0

    # ── life ──
    def start(self):
        self.started = True
        self.speaker.play(self.samples)
        self._t_start = self.speaker.t0 or time.time()

    def stop(self):
        """STOP pressed: sound off, keep what was decoded so far."""
        self.stopped = True
        self.speaker.stop()
        self._finish()

    def close(self):
        self.speaker.stop()
        if self._worker is not None:
            try:
                self._worker.close()
            except Exception:
                pass
            self._worker = None

    @property
    def progress(self):
        return min(1.0, self.pos / float(max(1, len(self.samples))))

    # ── per frame ──
    def update(self):
        """Feed the decoders everything the speaker has played so far."""
        if not self.started or self.done:
            self._poll_text()
            return
        target = int((time.time() - self._t_start) * FS)
        target = max(0, min(self.total, target))
        # never more than ~0.5 s at once (keeps the screen smooth)
        target = min(target, self.pos + FS // 2)
        if target > self.pos:
            if self.pos < len(self.samples):
                chunk = self.samples[self.pos:min(target, len(self.samples))]
                if target > len(self.samples):
                    chunk = np.concatenate((chunk, np.zeros(target - len(self.samples), np.int16)))
            else:
                chunk = np.zeros(target - self.pos, np.int16)
            start = self.pos
            self.pos = target
            self.level = min(1.0, float(np.max(np.abs(chunk))) / 16000.0) if len(chunk) else 0.0
            self._feed(chunk, start)
        self._poll_text()
        if self.pos >= self.total:
            self._finish()

    def _feed(self, x, start):
        if self.kind == 'picture':
            self._feed_picture(x, start)
        elif self.kind == 'video':
            self._feed_video(x, start)
        if self._txt_from is not None:
            if self._worker is None:
                self._open_text()
            a = max(0, self._txt_from - start)
            if a < len(x):
                self._worker.feed(x[a:])

    # ── text ──
    def _open_text(self):
        from atlas_mini.teletype import modem as tty
        names = [self.mode] if (self.kind == 'text' and self.mode in tty.MODE_NAMES) else tty.MODE_NAMES
        self._worker = tty.DecoderWorker(names, FS)

    def _poll_text(self):
        if self._worker is None:
            return
        for name, txt in self._worker.poll():
            if self.text_mode and name != self.text_mode:
                continue
            self.text_mode = name
            self.text = _clean(self.text + txt)

    # ── photo ──
    def _feed_picture(self, x, start):
        if self._dec is None:
            from sstv_decoder import SSTVDecoder
            from atlas_mini.teletype.vis_detect import VISDetector
            self._dec = SSTVDecoder(FS)
            self._dec.missed_sync_limit = sstv_config.RX_MISSED_SYNC_LIMIT
            self._vis = VISDetector(FS)
        if self._txt_from is not None and self.picture is None:
            return
        if self._vis.process(x):
            self._vis_line0 = self._vis.line0_sample
        if self._txt_from is not None:
            return                    # picture finished: only the text decoder listens now
        for r in self._dec.process_block(x):
            if r.get('complete'):
                self._picture_done(start + len(x))
                return
            if r.get('line_rgb') is None:
                continue
            y, w, h = r['y'], r['width'], r['height']
            pic = self.picture
            if pic is None or pic.mode != r['mode'] or pic.w != w or pic.h != h:
                if pic is not None and pic.lines > 10:
                    self._picture_done(start + len(x))
                    return
                pic = Picture(r['mode'], w, h)
                pic.y_offset = self._line_offset(r['mode'])
                pic.r36_lines = getattr(self._dec, 'r36_lines', None)
                self.picture = pic
            ys = y + pic.y_offset
            if not 0 <= ys < pic.h:
                if ys >= pic.h:
                    self._picture_done(start + len(x))
                    return
                continue
            line = r['line_rgb'][:w]
            crop = sstv_config.RX_RIGHT_CROP
            if crop > 0 and w > crop * 2:
                cut = line[:w - crop]
                line = cut[np.linspace(0, len(cut) - 1, w).astype(int)]
            pic.set_line(ys, line)
            m = self._dec.modes[self._dec.decode_mode]
            spl = m.samples_per_line / float(self._dec.scale)
            if r.get('sample', 0) - getattr(self._dec, 'last_good_sync', 0) > 1.5 * spl:
                pic.unsynced.add(ys)
            else:
                pic.unsynced.clear()
            if ys >= pic.h - 1:
                self._picture_done(start + len(x))
                return

    def _line_offset(self, mode):
        """Same as SSTV's _line_offset: put the first decoded line in its place."""
        line0 = self._vis_line0
        if line0 is None:
            return 0
        d = self._dec
        m = d.modes[d.decode_mode]
        spl = m.samples_per_line / float(d.scale)
        k = (d.confirmed_sync_sample - line0) / spl if spl > 0 else -1
        self._vis_line0 = None
        if not 0 <= k < 14:
            return 0
        return int(round(k)) * (2 if mode.upper().startswith('PD') else 1)

    def _picture_done(self, at):
        pic = self.picture
        if pic is None:
            return
        if self._txt_from is None:
            self._txt_from = at       # the text (if any) comes after the picture
            if pic.lines < pic.h * 0.97 and pic.unsynced:
                keep = min(pic.unsynced)
                pic.arr[keep:] = 0
                pic.lines = keep
            self._clean_colour(pic)

    def _clean_colour(self, pic):
        """RX COLOR = CLEAN for Robot 36 (as SSTV does at the end of a picture)."""
        if pic.mode != 'Robot 36' or not pic.r36_lines or pic.lines < 8:
            return
        try:
            from sstv_decoder import robot36_color_cleanup
            try:
                from sstv_decoder import robot36_chroma_align
                lines = robot36_chroma_align(pic.r36_lines)[0]
            except Exception:
                lines = pic.r36_lines
            crop = sstv_config.RX_RIGHT_CROP
            for y, row in robot36_color_cleanup(lines).items():
                ys = y + pic.y_offset
                if not (0 <= ys < pic.h) or ys >= pic.lines:
                    continue
                w = len(row)
                if crop > 0 and w > crop * 2:
                    cut = row[:w - crop]
                    row = cut[np.linspace(0, len(cut) - 1, w).astype(int)]
                pic.set_line(ys, row)
        except Exception as e:
            print(f'[COMRAD] colour clean-up skipped: {e}', flush=True)

    # ── video ──
    def _feed_video(self, x, start):
        import fastscan as fsx
        if self._vis is None:
            from atlas_mini.teletype.vis_detect import VISDetector
            self._vis = VISDetector(FS)
        if self.clip is None:
            if self._vis.process(x):
                self._fs_pending = self._vis.line0_sample
            if self._fs_pending is None:
                return
            line0 = self._fs_pending
            ext = int(round(fsx.EXT_MS * FS / 1000.0))
            if start + len(x) < line0 + ext + 40:
                return
            self._fs_pending = None
            start_bit = line0 - int(0.300 * FS)
            code = fsx.read_vis_code(self.samples, start_bit) if start_bit >= 0 else None
            mode = fsx.MODE_FROM_VIS.get(code)
            if mode is None:
                return
            spec = fsx.read_spec(self.samples, line0, mode)
            if spec is not None:
                line0 += ext
            back = int(fsx.LEAD_MS * FS / 1000)
            self.clip = fsx.FastScanDecoder(spec or mode, t0=back)
            self._fs_base = max(0, line0 - back)
            end = start + len(x)
            self.clip.feed(self._pad(self._fs_base, end))
            return
        if not self.clip.done:
            self.clip.feed(x)
        if self.clip.done:
            self._finish()

    def _pad(self, a, b):
        x = self.samples[a:min(b, len(self.samples))]
        if b > len(self.samples):
            x = np.concatenate((x, np.zeros(b - max(a, len(self.samples)), np.int16)))
        return x

    def video_frame(self):
        if self.clip_frames:
            n = len(self.clip_frames)
            fps = self.clip_fps or 10
            return self.clip_frames[int(time.time() * fps) % n]
        if self.clip is None:
            return None
        return self.clip.frames[self.clip.current_frame()]

    # ── end ──
    def _finish(self):
        if self.done:
            return
        self.done = True
        self.speaker.stop() if self.stopped else None
        if self.kind == 'picture' and self.picture is not None and self._txt_from is None:
            self._picture_done(self.pos)
        if self.kind == 'video' and self.clip is not None:
            import fastscan as fsx
            dec = self.clip
            self.clip_frames = dec.clip()
            self.clip_fps = dec.spec.fps
            if dec.sound_at is not None:
                a0 = self._fs_base + dec.sound_at
                cut = self.samples[a0:a0 + dec.sound_len]
                if len(cut) > 0.25 * FS:
                    try:
                        self.clip_sound = fsx.sound_from_air(cut, dec.spec, speed=dec.speed)
                    except Exception as e:
                        print(f'[COMRAD] clip sound skipped: {e}', flush=True)
        # last text pieces
        if self._worker is not None:
            t_end = time.time() + 0.6
            while time.time() < t_end:
                self._poll_text()
                time.sleep(0.05)

    def got_anything(self):
        if self.kind == 'picture':
            return self.picture is not None and self.picture.lines >= 8
        if self.kind == 'video':
            return bool(self.clip_frames)
        return bool(self.text.strip())


def _clean(t):
    """Printable text only (as Teletype keeps it)."""
    return ''.join(ch for ch in t if ch == '\n' or ch.isprintable())
