"""Local slideshow for the CRT receiver. Does not own DRM or AirPlay.

The folder holds manifest.json ([{"file": "001.jpg"}, ...]) and 720x576 JPEGs named with
three or more digits. Slides hold for 60 s, crossfade over 3 s and are dimmed to 75%.
"""
import concurrent.futures
import ctypes
import json
import os
import re
import subprocess

WIDTH, HEIGHT = 720, 576
SIZE = WIDTH * HEIGHT * 4
HOLD, FADE, FPS = 60, 3, 25
DIM = bytes((v * 75 + 50) // 100 for v in range(256))
# Absolute path by default: the renderer runs as root. Override only from a root-owned env file.
FFMPEG = os.environ.get('CRT_FFMPEG', '/usr/bin/ffmpeg')


def has_peer(pid):
    """Keep an idle/paused Mac desktop on screen while its receiver sockets are open."""
    try:
        command = ['/usr/bin/ss', '-Htnp', 'state', 'established']
        peers = subprocess.check_output(command, timeout=0.35)
        return f'pid={pid},'.encode() in peers
    except (OSError, subprocess.SubprocessError):
        return True  # Fail in favour of AirPlay.


class Slideshow:
    def __init__(self, media, lib):
        manifest = json.loads((media / 'manifest.json').read_text())
        names = [item['file'] for item in manifest]
        if len(names) < 2 or len(set(names)) != len(names) or not all(
            re.fullmatch(r'\d{3,}\.jpg', name, re.ASCII) for name in names
        ):
            raise ValueError('Invalid slideshow manifest')
        self.files = [media / name for name in names]
        self.blend = ctypes.CDLL(str(lib)).blend
        self.blend.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_size_t, ctypes.c_uint]
        self.blend.restype = None
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.index = 0
        self.current = self.following = None
        self.pending = self.executor.submit(self.decode, 0)
        self.since = None
        self.step = 0

    def decode(self, index):
        frame = subprocess.check_output([
            FFMPEG, '-nostdin', '-v', 'error', '-threads', '1',
            '-i', str(self.files[index]), '-frames:v', '1', '-threads', '1',
            '-f', 'rawvideo', '-pix_fmt', 'bgr0', 'pipe:1',
        ], timeout=4)
        if len(frame) != SIZE:
            raise ValueError('Unexpected slide frame size')
        return frame.translate(DIM)

    def pause(self):
        self.since = None
        self.step = 0

    def is_fading(self, now):
        return self.since is not None and now - self.since >= HOLD

    def tick(self, now, dest, pointer):
        """Copy a new frame only when needed; RGB input/output stride is packed."""
        if self.pending is not None and self.pending.done():
            frame = self.pending.result()
            self.pending = None
            if self.current is None:
                self.current = frame
            else:
                self.following = frame
        if self.current is None:
            return False
        if self.since is None:
            self.since = now
            if self.pending is None and self.following is None:
                self.pending = self.executor.submit(self.decode, (self.index + 1) % len(self.files))
            dest[:] = self.current
            print(f'Slide Projector: {self.index + 1}/{len(self.files)}', flush=True)
            return True
        elapsed = now - self.since - HOLD
        if elapsed <= 0 or self.following is None:
            return False
        step = min(FADE * FPS, int(elapsed * FPS))
        if step <= self.step:
            return False
        self.step = step
        fraction = step / (FADE * FPS)
        alpha = round(256 * fraction * fraction * (3 - 2 * fraction))
        self.blend(self.current, self.following, pointer, SIZE, alpha)
        if step == FADE * FPS:
            self.index = (self.index + 1) % len(self.files)
            self.current, self.following = self.following, None
            self.since = now
            self.step = 0
            self.pending = self.executor.submit(self.decode, (self.index + 1) % len(self.files))
            print(f'Slide Projector: {self.index + 1}/{len(self.files)}', flush=True)
        return True

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)
