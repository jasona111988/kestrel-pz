"""
Camera Manager for SSTV Transceiver
Uses picamera2 (libcamera) for CSI ribbon camera on Raspberry Pi 5
DORHEA 160 FOV 5MP Fisheye Lens Camera (OV5647 sensor)
"""

import numpy as np
import time

# Try to import picamera2 - will fail gracefully on non-Pi systems
try:
    from picamera2 import Picamera2
    HAS_PICAMERA2 = True
except ImportError:
    HAS_PICAMERA2 = False
    print("[CAMERA] picamera2 not available - camera features disabled")


class CameraManager:
    """Manages CSI camera via picamera2 with dual-stream preview/capture"""

    def __init__(self, preview_size=(640, 480), still_size=(640, 480)):
        self.preview_size = preview_size
        self.still_size = still_size

        self.cam = None
        self.running = False
        self.available = HAS_PICAMERA2

        # Current frames (always RGB after BGR swap)
        self.preview_frame = None   # numpy RGB array, updated each tick
        self.still_frame = None     # numpy RGB array, frozen on capture
        self.bw_mode = False        # B/W filter toggle

        self._dual_stream = False
        self._sub = 1               # single stream: preview = every _sub-th pixel
        self._frame_count = 0

    def start_preview(self):
        """Initialize camera and start preview stream"""
        if not self.available:
            print("[CAMERA] picamera2 not available")
            return False

        if self.running:
            return True

        try:
            # Check if any cameras are detected before trying to open
            cameras = Picamera2.global_camera_info()
            if not cameras:
                print("[CAMERA] No cameras detected by libcamera")
                return False
            print(f"[CAMERA] Detected cameras: {cameras}")

            self.cam = Picamera2()

            # Stills and preview are both 640x480 (Jase, 2026-12-02: lean on the
            # Zero), from a full-field binned sensor mode the ISP scales down,
            # so the whole view is kept (not a cropped sensor mode).
            sensor_kw = None
            sensor_modes = self.cam.sensor_modes
            if sensor_modes:
                print(f"[CAMERA] Sensor modes: {[(m['size'], m.get('fps', '?')) for m in sensor_modes]}")
                big = max(sensor_modes, key=lambda m: m['size'][0] * m['size'][1])['size']
                full = [m for m in sensor_modes
                        if m['size'][0] * big[1] == m['size'][1] * big[0]
                        and m['size'][0] >= 2 * self.preview_size[0]]
                if full:
                    m = min(full, key=lambda m: m['size'][0] * m['size'][1])
                    sensor_kw = {"output_size": m['size']}
                    if 'bit_depth' in m:
                        sensor_kw["bit_depth"] = m['bit_depth']
            self.still_size = self.preview_size
            self._dual_stream = False
            self._sub = 1
            try:
                cfg = self.cam.create_preview_configuration(
                    main={"size": self.preview_size, "format": "RGB888"}, sensor=sensor_kw)
                self.cam.configure(cfg)
            except Exception as e:
                print(f"[CAMERA] full-field mode refused ({e}), default mode")
                cfg = self.cam.create_preview_configuration(
                    main={"size": self.preview_size, "format": "RGB888"})
                self.cam.configure(cfg)
            print(f"[CAMERA] Stream {self.preview_size} from sensor "
                  f"{self.cam.camera_config.get('sensor')}")

            self.cam.start()
            # Give sensor time to stabilize AWB/exposure
            time.sleep(0.3)
            self.running = True
            self.still_frame = None
            self._frame_count = 0
            print("[CAMERA] Started successfully")
            return True
        except Exception as e:
            print(f"[CAMERA] Failed to start: {e}")
            import traceback
            traceback.print_exc()
            if self.cam is not None:
                try:
                    self.cam.close()
                except Exception:
                    pass
            self.cam = None
            self.running = False
            return False

    def stop_preview(self):
        """Stop camera and free resources"""
        if self.cam is not None:
            try:
                self.cam.stop()
                self.cam.close()
            except Exception as e:
                print(f"[CAMERA] Stop error: {e}")
            self.cam = None
        self.running = False
        self.preview_frame = None
        print("[CAMERA] Stopped")

    def update_preview(self):
        """Grab latest preview frame from camera buffer. Call each frame."""
        if not self.running or self.cam is None:
            return
        try:
            if self._dual_stream:
                frame = self.cam.capture_array("lores")
            else:
                frame = self.cam.capture_array("main")
                if self._sub > 1:
                    frame = frame[::self._sub, ::self._sub]
            # BGR to RGB swap (OV5647 via picamera2 delivers BGR despite RGB888 format)
            self.preview_frame = frame[:, :, ::-1].copy()
            self._frame_count += 1
        except Exception:
            pass

    def capture_still(self):
        """Capture full-resolution still image"""
        if not self.running or self.cam is None:
            return False
        try:
            frame = self.cam.capture_array("main")
            # BGR to RGB swap
            self.still_frame = frame[:, :, ::-1].copy()
            print(f"[CAMERA] Captured still: {self.still_frame.shape}")
            return True
        except Exception as e:
            print(f"[CAMERA] Capture failed: {e}")
            return False

    def get_preview_rgb(self):
        """Get current preview frame as RGB numpy array.
        Returns raw frame - caller handles scaling/display.
        B/W applied if toggled.
        """
        frame = self.preview_frame
        if frame is None:
            return None
        if self.bw_mode:
            gray = np.dot(frame[..., :3], [0.299, 0.587, 0.114]).astype(np.uint8)
            return np.stack([gray, gray, gray], axis=-1)
        return frame

    def get_still_rgb(self):
        """Get captured still as RGB numpy array. B/W applied if toggled."""
        frame = self.still_frame
        if frame is None:
            return None
        if self.bw_mode:
            gray = np.dot(frame[..., :3], [0.299, 0.587, 0.114]).astype(np.uint8)
            return np.stack([gray, gray, gray], axis=-1)
        return frame

    def get_still_for_tx(self):
        """Get still for SSTV encoding (full resolution, B/W if toggled)"""
        return self.get_still_rgb()

    def get_still_for_save(self):
        """Get still for saving to disk (full resolution, B/W if toggled)"""
        return self.get_still_rgb()

    def toggle_bw(self):
        """Toggle B/W mode. Non-destructive."""
        self.bw_mode = not self.bw_mode
        print(f"[CAMERA] B/W mode: {self.bw_mode}")
        return self.bw_mode

    def has_still(self):
        return self.still_frame is not None

    def clear_still(self):
        self.still_frame = None

    def cleanup(self):
        self.stop_preview()
