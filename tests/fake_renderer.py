#!/usr/bin/env python3
"""Headless stand-in for the 576i renderer's film path (no DRM, no TV).

Uses the real FilmSource and the renderer's pacing rule against a simulated
50 Hz vblank clock, then reports how long each frame stayed on "screen".
  fake_renderer.py <socket path> <group> <seconds>
"""
from collections import Counter
import select
import sys
import time

sys.path.insert(0, sys.argv[4] if len(sys.argv) > 4 else '.')
from film_source import FilmSource, SIZE  # noqa: E402

path, group, seconds = sys.argv[1], sys.argv[2], float(sys.argv[3])
fs = FilmSource(path=path, group=group)
t0 = time.monotonic()


def field():
    return int((time.monotonic() - t0) / 0.02)


def wait_after(seq):
    while field() <= seq:
        time.sleep(0.001)


def present():
    f = field() + 1                    # a flip latches at the next vblank
    time.sleep(max(0, t0 + f * 0.02 - time.monotonic()))
    return f, t0 + f * 0.02


holds, last, frames, sessions = Counter(), None, 0, 0
buf = bytearray(SIZE)
end = time.monotonic() + seconds
while time.monotonic() < end:
    ready = select.select(fs.fds(), [], [], 0.15)[0]
    if ready and fs.handle(ready):
        sessions += 1
        last = None
    if fs.ready:
        fs.take(buf)
        fs.pace(wait_after)
        seq, stamp = present()
        fs.flipped(seq, stamp)
        if last is not None:
            holds[seq - last] += 1
        last = seq
        frames += 1
fs.close()
print(f'frames={frames} sessions_ended={sessions} fields_per_frame={dict(sorted(holds.items()))}', flush=True)
