#!/usr/bin/env python3
"""Headless checks: no Raspberry Pi, DRM device, TV, ALSA device or network needed.

  python3 tests/test_headless.py            (tests/run-headless.sh also builds what it needs)

Needs: Python 3.10+, a C compiler, ffmpeg/ffprobe with libx264. Generates its own demo assets.
They say nothing about the picture on a real TV.
"""
import ctypes
from collections import Counter
import grp
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
BUILD = Path(os.environ.get('CRT_TEST_BUILD', ROOT / 'build'))
DEMO = BUILD / 'demo'
GROUP = grp.getgrgid(os.getgid()).gr_name


def setUpModule():
    BUILD.mkdir(exist_ok=True)
    for c in ('filter', 'blend'):
        subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-o', BUILD / f'{c}.so',
                        ROOT / 'renderer' / f'{c}-576i.c'], check=True)
    if not (DEMO / 'films' / 'Demo Film (2026)' / 'crt.json').is_file():
        subprocess.run([sys.executable, ROOT / 'tools' / 'make-demo-assets.py', DEMO], check=True)


def short_tmp():
    # AF_UNIX paths are limited to about 104 bytes on macOS.
    return Path(tempfile.mkdtemp(prefix='crt', dir='/tmp' if Path('/tmp').is_dir() else None))


class FlickerFilterAndBlend(unittest.TestCase):
    def test_filter_rows_matches_121_reference(self):
        lib = ctypes.CDLL(str(BUILD / 'filter.so'))
        w, h, stride = 5, 6, 5 * 4 + 12
        src = bytes((x * 37 + y * 101) % 256 for y in range(h) for x in range(w * 4))
        dst = (ctypes.c_ubyte * (stride * h))()
        lib.filter_rows(src, dst, stride, w, h)
        row = w * 4
        for y in range(h):
            for x in range(row):
                if y in (0, h - 1):
                    want = src[y * row + x]
                else:
                    want = (src[(y - 1) * row + x] + 2 * src[y * row + x] + src[(y + 1) * row + x] + 2) >> 2
                self.assertEqual(dst[y * stride + x], want, (x, y))

    def test_blend_endpoints_and_midpoint(self):
        lib = ctypes.CDLL(str(BUILD / 'blend.so'))
        a, b = bytes([0, 100, 255, 10]), bytes([255, 200, 0, 10])
        out = (ctypes.c_ubyte * 4)()
        for alpha, want in ((0, list(a)), (256, list(b)), (128, [128, 150, 128, 10])):
            lib.blend(a, b, out, 4, alpha)
            self.assertEqual(list(out), want, alpha)


class Slideshow(unittest.TestCase):
    def test_decode_hold_and_crossfade(self):
        sys.path.insert(0, str(ROOT / 'renderer'))
        os.environ['CRT_FFMPEG'] = shutil.which('ffmpeg')
        import importlib
        import idle_slideshow
        importlib.reload(idle_slideshow)
        show = idle_slideshow.Slideshow(DEMO / 'slides', BUILD / 'blend.so')
        size = idle_slideshow.SIZE
        dest = bytearray(size)
        out = (ctypes.c_ubyte * size).from_buffer(dest)
        try:
            deadline = time.monotonic() + 10
            while not show.tick(0.0, dest, out):
                self.assertLess(time.monotonic(), deadline, 'first slide not decoded')
                time.sleep(0.05)
            first = bytes(dest)
            self.assertLessEqual(max(first), 192, 'slides are dimmed to 75%')
            self.assertFalse(show.tick(30.0, dest, out), 'no change while holding')
            deadline = time.monotonic() + 10
            while show.following is None:
                show.tick(30.0, dest, out)
                self.assertLess(time.monotonic(), deadline, 'second slide not decoded')
                time.sleep(0.05)
            self.assertTrue(show.tick(61.5, dest, out), 'crossfade step')
            self.assertNotEqual(bytes(dest), first)
            self.assertTrue(show.tick(63.1, dest, out))
            self.assertEqual(show.index, 1, 'advanced after the fade')
        finally:
            show.close()


class Cinema(unittest.TestCase):
    """The real player daemon, the real FilmSource, a simulated 50 Hz renderer and a silent aplay."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = short_tmp()
        state = cls.tmp / 'state'
        state.mkdir()
        cls.video = cls.tmp / 'film' / 'video.sock'
        cls.control = cls.tmp / 'c.sock'
        env = dict(os.environ, PATH=f'{ROOT / "tests" / "bin"}:{os.environ["PATH"]}',
                   CRT_CINEMA_LIBRARY=str(DEMO / 'films'), CRT_CINEMA_STATE=str(state / 'state.json'),
                   CRT_CINEMA_CONTROL=str(cls.control), CRT_CINEMA_VIDEO=str(cls.video),
                   CRT_CINEMA_WORK=str(cls.tmp), CRT_CINEMA_CONTROL_GROUP=GROUP, PYTHONUNBUFFERED='1')
        env.pop('CRT_CINEMA_BT_ADDRESS', None)
        cls.renderer_log = open(cls.tmp / 'renderer.log', 'w+')
        cls.renderer = subprocess.Popen([sys.executable, ROOT / 'tests' / 'fake_renderer.py', cls.video, GROUP,
                                         '120', ROOT / 'renderer'], stdout=cls.renderer_log, stderr=subprocess.STDOUT)
        cls.player_log = open(cls.tmp / 'player.log', 'w+')
        cls.player = subprocess.Popen([sys.executable, ROOT / 'cinema' / 'crt-cinema.py'], env=env,
                                      stdout=cls.player_log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 10
        while not (cls.video.exists() and cls.control.exists()):
            if time.monotonic() > deadline:
                raise RuntimeError('player or fake renderer did not start')
            time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        for proc in (cls.player, cls.renderer):
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def rpc(cls, cmd, **fields):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(cls.control))
            s.sendall(json.dumps(dict(cmd=cmd, **fields)).encode() + b'\n')
            return json.loads(s.makefile('rb').readline())

    def wait_for(self, predicate, seconds, what):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            status = self.rpc('status')
            if predicate(status):
                return status
            time.sleep(0.25)
        self.fail(f'timed out waiting for {what}: {status.get("current")}')

    def test_1_library_listing(self):
        status = self.rpc('status')
        ids = sorted(f['id'] for f in status['films'])
        self.assertEqual(ids, ['Demo Film (2026)', 'Demo Series/S01E01', 'Demo Series/S01E02'])
        self.assertEqual(status['outputs'], [{'id': 'tv', 'name': 'TV speaker'}], 'no Bluetooth configured')
        self.assertIsNone(status['network'])

    def test_2_play_pause_seek_tracks_stop(self):
        reply = self.rpc('play', film='Demo Film (2026)', position=0, audio=0, subtitles=-1)
        self.assertTrue(reply['ok'], reply)
        playing = lambda s: (s['current'] or {}).get('state') == 'playing'  # noqa: E731
        self.wait_for(lambda s: playing(s) and s['current']['position'] > 2, 10, 'playback')
        self.assertTrue(self.rpc('pause')['ok'])
        held = self.wait_for(lambda s: s['current']['state'] == 'paused', 5, 'pause')['current']['position']
        time.sleep(1)
        self.assertAlmostEqual(self.rpc('status')['current']['position'], held, delta=0.2)
        self.assertTrue(self.rpc('resume')['ok'])
        self.assertTrue(self.rpc('seek', position=31)['ok'])
        self.wait_for(lambda s: playing(s) and s['current']['position'] > 31.5, 10, 'seek')
        self.assertTrue(self.rpc('tracks', audio=1, subtitles=-1)['ok'])
        self.wait_for(lambda s: playing(s) and s['current']['audio'] == 1, 10, 'track change')
        self.assertFalse(self.rpc('play', film='No Such Film')['ok'])
        self.assertTrue(self.rpc('stop')['ok'])
        status = self.rpc('status')
        self.assertIsNone(status['current'])
        film = next(f for f in status['films'] if f['id'] == 'Demo Film (2026)')
        self.assertEqual(film['tracks'], [1, -1], 'track choice remembered')
        # Resume points are not kept within two minutes of the end, so a 40 s clip never has one.
        self.assertIsNone(film['resume'])
        self.assertIsNotNone(film['last'], 'watched more than 30 s, so it is on the counter')

    def test_3_series_continues_to_next_episode(self):
        self.assertTrue(self.rpc('play', film='Demo Series/S01E01', position=0)['ok'])
        self.wait_for(lambda s: (s['current'] or {}).get('film') == 'Demo Series/S01E02', 30, 'next episode')
        self.rpc('stop')

    def test_4_every_film_frame_held_two_fields(self):
        # The fake renderer logs each session; pacing must hold frames for exactly two 20 ms fields.
        self.renderer_log.flush()
        text = (self.tmp / 'renderer.log').read_text()
        lines = [line for line in text.splitlines() if 'session ended' in line]
        self.assertTrue(lines, text)
        late = sum(int(line.split(';')[1].split()[2]) for line in lines)
        frames = sum(int(line.split(';')[1].split()[0]) for line in lines)
        self.assertGreater(frames, 150)
        # A cold start or seek may hold one frame longer; anything more is a pacing fault.
        self.assertLessEqual(late, len(lines) * 2, text)


class Controller(unittest.TestCase):
    """The controller's socket server with approved/unapproved clients, against the running player."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = short_tmp()
        (cls.tmp / 'run').mkdir()
        (cls.tmp / 'peers').write_text('# approved\n192.0.2.10\n198.51.100.0/24  # a LAN range\nfd00::1\n')
        cls.cinema = cls.tmp / 'cinema.sock'
        env = dict(os.environ, CRT_CONTROL_ORIGIN='http://crt.test:8080', CRT_CONTROL_PEERS=str(cls.tmp / 'peers'),
                   CRT_CONTROL_RUN=str(cls.tmp / 'run'),
                   CRT_CINEMA_CONTROL=str(cls.cinema), CRT_CINEMA_LIBRARY=str(DEMO / 'films'),
                   CRT_CONTROL_SOCKET_GROUP=GROUP)
        cls.proc = subprocess.Popen([sys.executable, ROOT / 'controller' / 'crt-control.py'], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.sock = cls.tmp / 'run' / 'control.sock'
        deadline = time.monotonic() + 5
        while not cls.sock.exists():
            if time.monotonic() > deadline:
                raise RuntimeError('controller did not start')
            time.sleep(0.05)
        # A stand-in media daemon answering status, so the proxy path is exercised.
        cls.fake = socket.socket(socket.AF_UNIX)
        cls.fake.bind(str(cls.cinema))
        cls.fake.listen(8)
        import threading

        def serve():
            while True:
                try:
                    conn, _ = cls.fake.accept()
                except OSError:
                    return
                with conn:
                    req = json.loads(conn.makefile('rb').readline())
                    films = [{'id': 'Demo Film (2026)'}]
                    conn.sendall(json.dumps({'ok': True, 'echo': req, 'films': films, 'current': None}).encode() + b'\n')
        threading.Thread(target=serve, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=8)
        cls.fake.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def request(self, method, path, headers=None, body=None):
        class Conn(http.client.HTTPConnection):
            def connect(conn):
                conn.sock = socket.socket(socket.AF_UNIX)
                conn.sock.settimeout(5)
                conn.sock.connect(str(self.sock))
        c = Conn('localhost')
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r.headers

    def test_socket_mode_for_group_proxy(self):
        self.assertEqual(self.sock.stat().st_mode & 0o777, 0o660)
        self.assertEqual(self.sock.stat().st_gid, grp.getgrnam(GROUP).gr_gid)

    def test_peers(self):
        for xff, want in (('192.0.2.10', 200), ('198.51.100.77', 200), ('fd00::1', 200), ('192.0.2.11', 403),
                          ('not-an-ip', 403), (None, 403)):
            headers = {'X-Forwarded-For': xff} if xff else {}
            self.assertEqual(self.request('GET', '/', headers)[0], want, xff)
        two = self.request('GET', '/', {'X-Forwarded-For': '192.0.2.10', 'x-forwarded-for': '192.0.2.10'})
        self.assertEqual(two[0], 403, 'more than one hop')
        funnel = self.request('GET', '/', {'X-Forwarded-For': '192.0.2.10', 'Tailscale-Funnel-Request': '?1'})
        self.assertEqual(funnel[0], 403, 'public Funnel requests refused')

    def test_assets_catalog_art_and_security_headers(self):
        ok = {'X-Forwarded-For': '192.0.2.10'}
        status, body, headers = self.request('GET', '/', ok)
        self.assertIn(b'CRT Video', body)
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        for path in ('/app.js', '/app.css', '/manifest.webmanifest', '/icon.png', '/fonts/archivo.woff2',
                     '/fonts/nunito.woff2', '/soft/rocker.webp', '/soft/library.webp', '/soft/ruler.webp',
                     '/soft/previous.webp', '/soft/next.webp', '/soft/sound.webp',
                     '/soft/library-shell.webp', '/soft/library-blank.webp'):
            self.assertEqual(self.request('GET', path, ok)[0], 200, path)
        catalog = json.loads(self.request('GET', '/api/catalog', ok)[1])
        self.assertEqual({c['title'] for c in catalog}, {'Demo Film', 'Demo Series'})
        self.assertEqual(self.request('GET', f'/art/{catalog[0]["art"]}.jpg', ok)[0], 200)
        self.assertEqual(self.request('GET', '/art/../../etc/passwd.jpg', ok)[0], 404)
        self.assertEqual(self.request('GET', '/cinema/still/Demo%20Film%20(2026)', ok)[0], 200)
        self.assertEqual(self.request('GET', '/cinema/still/..%2F..%2Fetc', ok)[0], 404)

    def test_posts_need_origin_json_and_valid_commands(self):
        base = {'X-Forwarded-For': '192.0.2.10', 'Content-Type': 'application/json'}
        good = dict(base, Origin='http://crt.test:8080')
        body = json.dumps({'cmd': 'play', 'film': 'Demo Film (2026)'})
        self.assertEqual(self.request('POST', '/api/cinema', base, body)[0], 403, 'no Origin')
        self.assertEqual(self.request('POST', '/api/cinema', dict(base, Origin='https://evil.test'), body)[0], 403)
        status, data, _ = self.request('POST', '/api/cinema', good, body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)['echo'], {'cmd': 'play', 'film': 'Demo Film (2026)'})
        for bad in ({'cmd': 'rm'}, {'cmd': 'skip', 'delta': 99999}, {'cmd': 'picture', 'saturation': 300, 'film': 'x'},
                    {'cmd': 'play', 'film': 'x', 'extra': 1}, {'cmd': 'seek', 'position': True}):
            self.assertEqual(self.request('POST', '/api/cinema', good, json.dumps(bad))[0], 400, bad)
        self.assertEqual(self.request('POST', '/api/config', good, '{}')[0], 404, 'no other POST endpoints')
        self.assertEqual(self.request('GET', '/api/config', {'X-Forwarded-For': '192.0.2.10'})[0], 404)


class Encoder(unittest.TestCase):
    def test_dry_run_layout_tracks_and_speed(self):
        env = dict(os.environ, CRT_ENCODER='local', CRT_LIB=str(DEMO / 'source'), CRT_OUT=str(BUILD / 'encoded'))
        out = subprocess.run([sys.executable, ROOT / 'cinema' / 'crt-cinema-encode.py', '--dry-run',
                              DEMO / 'source' / 'Film' / 'Demo Source (2026)'],
                             env=env, capture_output=True, text=True, check=True).stdout
        meta = json.loads(out[out.index('\n{') + 1:])
        self.assertAlmostEqual(meta['speed'], 25 / (24000 / 1001), places=5)
        self.assertEqual(meta['source_crop'][1], 804, 'baked-in letterbox found')
        self.assertEqual(meta['picture']['w'], 640)
        self.assertEqual(meta['picture']['x'], 38)
        self.assertEqual([a['source_channels'] for a in meta['audio']], [6])
        self.assertEqual([s['kind'] for s in meta['subtitles']], ['text'])
        self.assertAlmostEqual(meta['duration'], 10 / meta['speed'], delta=0.1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
