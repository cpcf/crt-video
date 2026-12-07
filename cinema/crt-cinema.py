#!/usr/bin/env python3
"""CRT Cinema: plays prepared films and episodes on the CRT.

Films are prepared by crt-cinema-encode.py (720x576, 25 fps, stereo AAC,
original subtitle tracks) and copied to LIBRARY/<name>/ with a crt.json
sidecar, or read from a mounted network library (CRT_CINEMA_NETWORK_LIBRARY).
This daemon decodes one film at a time with ffmpeg, writes raw BGRx
frames to the 576i renderer's film socket (the renderer paces them at exactly
two fields per frame) and plays audio through ALSA, keeping the two within
about 60 ms by holding or dropping single frames.

Control: one JSON request per connection on CONTROL (used by the CRT Video controller).

Optional features, all configured by environment variables:
  CRT_CINEMA_NETWORK_LIBRARY   mounted folder with the same layout as LIBRARY
  CRT_CINEMA_NETWORK_NAME      how messages name that source (default "the media server")
  CRT_CINEMA_DIRECT_FILE       EXPERIMENTAL: one original 4:3 SD file played without
                               preparation (needs the network library)
  CRT_CINEMA_BT_ADDRESS        bonded Bluetooth A2DP headphones via BlueALSA
  CRT_CINEMA_BT_NAME           their display name (default "Headphones")
"""
from collections import deque
import errno
import fcntl
import grp
import json
import os
from pathlib import Path
import queue
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

LIBRARY = Path(os.environ.get('CRT_CINEMA_LIBRARY', '/var/lib/crt-cinema/films'))
NETWORK = os.environ.get('CRT_CINEMA_NETWORK_LIBRARY')
NETWORK_NAME = os.environ.get('CRT_CINEMA_NETWORK_NAME', 'the media server')
# Experimental direct play of one original SD file: scaled live into the safe area and sped
# up from 23.976 to 25 fps (PAL speed-up, pitch kept by atempo). Verified for one SD episode only.
DIRECT_FILE = os.environ.get('CRT_CINEMA_DIRECT_FILE')
DIRECT_TITLE = os.environ.get('CRT_CINEMA_DIRECT_TITLE') or (Path(DIRECT_FILE).stem if DIRECT_FILE else '')
DIRECT_ID = f'{DIRECT_TITLE} · direct play'
DIRECT_SPEED = float(os.environ.get('CRT_CINEMA_DIRECT_SPEED', str(1001 / 960)))
STATE = Path(os.environ.get('CRT_CINEMA_STATE', '/var/lib/crt-cinema/state/state.json'))
CONTROL = os.environ.get('CRT_CINEMA_CONTROL', '/run/crt-cinema/control.sock')
CONTROL_GROUP = os.environ.get('CRT_CINEMA_CONTROL_GROUP', 'crt-control')
VIDEO = os.environ.get('CRT_CINEMA_VIDEO', '/run/crt-film/video.sock')
ALSA = os.environ.get('CRT_CINEMA_ALSA', 'default')
# Extra delay of Bluetooth headphones (SBC via BlueALSA) on top of the ALSA buffer.
BT_LATENCY = float(os.environ.get('CRT_CINEMA_BT_LATENCY', '0.20'))
WORK = Path(os.environ.get('CRT_CINEMA_WORK', '/run/crt-cinema'))

W, H = 720, 576
SIZE = W * H * 4
FPS = 25
RATE = 48000
BPS = RATE * 4                  # s16le stereo
CHUNK = BPS // 50               # 20 ms of audio
ALSA_BUFFER_US = 150000
AUDIO_LATENCY = ALSA_BUFFER_US / 1e6 + 0.02
SYNC_WINDOW = 0.06
# A frame handed to the renderer reaches the screen about one frame later.
VIDEO_LEAD = float(os.environ.get('CRT_CINEMA_AV_OFFSET', '0.05'))
SAFE_BOTTOM, CENTRE_X = 14 + 544, 358   # visible area verified on the reference TV (640x544 at 38,14)
SUB_SCALE = float(os.environ.get('CRT_CINEMA_SUB_SCALE', '1.3'))
F_SETPIPE_SZ = 1031


def log(msg):
    print(msg, flush=True)


# --- library ------------------------------------------------------------------

def _load(d, ident):
    try:
        meta = json.loads((d / 'crt.json').read_text())
        path = d / meta['file']
        if not path.is_file() or Path(meta['file']).name != meta['file']:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    meta['id'] = ident
    meta['path'] = str(path)
    return meta


def scan_library(root=LIBRARY):
    """Films are LIBRARY/<film>/crt.json; episodes are LIBRARY/<series>/<SxxEyy>/crt.json."""
    films = {}
    if not root.is_dir():
        return films
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith('.'):
            continue
        if (d / 'crt.json').is_file():
            meta = _load(d, d.name)
            if meta:
                films[d.name] = meta
            continue
        for e in sorted(d.iterdir()):
            if e.is_dir() and not e.name.startswith('.') and (e / 'crt.json').is_file():
                meta = _load(e, f'{d.name}/{e.name}')
                if meta:
                    meta.setdefault('series', d.name)
                    films[meta['id']] = meta
    return films


def next_episode(films, meta):
    """The following episode of the same series, if it is in the library."""
    if not meta.get('series'):
        return None
    eps = sorted((m for m in films.values() if m.get('series') == meta['series']),
                 key=lambda m: (m.get('season') or 0, m.get('episode') or 0, m['id']))
    ids = [m['id'] for m in eps]
    i = ids.index(meta['id']) if meta['id'] in ids else -1
    return eps[i + 1] if 0 <= i < len(eps) - 1 else None


_bt_cache = [0.0, None]


BT_ADDRESS = os.environ.get('CRT_CINEMA_BT_ADDRESS', '').upper()   # e.g. 00:11:22:33:44:55
BT_NAME = os.environ.get('CRT_CINEMA_BT_NAME', 'Headphones')
BT_PATH = "/org/bluez/hci0/dev_" + BT_ADDRESS.replace(":", "_")
A2DP_SINK = "0000110b-0000-1000-8000-00805f9b34fb"


def bluetooth_sink():
    """(device string, name) of a connected Bluetooth A2DP sink via BlueALSA, else None."""
    if not BT_ADDRESS:
        return None
    now = time.monotonic()
    if now - _bt_cache[0] < 5:
        return _bt_cache[1]
    found = None
    try:
        out = subprocess.run(['bluealsa-aplay', '-L'], capture_output=True, text=True, timeout=0.5).stdout
        lines = out.splitlines()
        for i, line in enumerate(lines[:-1]):
            if (line.startswith('bluealsa:') and f'DEV={BT_ADDRESS},' in line
                    and 'PROFILE=a2dp' in line and 'playback' in lines[i + 1]):
                found = (line.strip(), BT_NAME)
                break
    except (OSError, subprocess.SubprocessError):
        pass
    _bt_cache[:] = [now, found]
    return found


def connect_headphones():
    """Reconnect only the known, bonded playback device, never pair or scan."""
    if not BT_ADDRESS:
        raise ValueError('No Bluetooth headphones are configured.')
    _bt_cache[0] = float('-inf')
    if bluetooth_sink():
        return
    base = ['busctl', '--system']
    device = ['org.bluez', BT_PATH, 'org.bluez.Device1']
    try:
        bonded = subprocess.run(base + ['--timeout=0.5', 'get-property'] + device + ['Bonded'],
                                capture_output=True, text=True, timeout=0.8, check=True)
        if bonded.stdout.strip() != 'b true':
            raise ValueError(f'{BT_NAME} is not paired with the Pi.')
        result = subprocess.run(base + ['--timeout=3', 'call'] + device + ['ConnectProfile', 's', A2DP_SINK],
                                capture_output=True, text=True, timeout=3.25)
        if result.returncode:
            log(f'Headphone reconnect: {result.stderr.strip()}')
    except (OSError, subprocess.SubprocessError) as exc:
        log(f'Headphone reconnect: {exc}')
    _bt_cache[0] = float('-inf')
    if not bluetooth_sink():
        raise ValueError(f'Could not connect to {BT_NAME}. Turn them on nearby and try again. If they are busy on another device, disconnect them there first.')


def default_tracks(meta):
    audio = 0
    langs = [a.get('language') for a in meta.get('audio', [])]
    subs = -1
    if meta.get('subtitles') and (not langs or langs[audio] != 'eng'):
        subs = 0
    return audio, subs


# --- state --------------------------------------------------------------------

class State:
    def __init__(self):
        try:
            self.data = json.loads(STATE.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault('resume', {})
        self.data.setdefault('tracks', {})
        self.data.setdefault('last', {})     # id -> unix time it was last watched
        self.lock = threading.Lock()
        self.data.setdefault('saturation_by_title', {})

    @staticmethod
    def picture_key(meta):
        return f"series:{meta['series']}" if meta.get('series') else f"film:{meta['id']}"

    def saturation(self, meta):
        return self.data['saturation_by_title'].get(self.picture_key(meta), 100)

    def save(self):
        with self.lock:
            STATE.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=STATE.parent)
            try:
                with os.fdopen(fd, 'w') as f:
                    json.dump(self.data, f)
                os.replace(name, STATE)
            finally:
                if os.path.exists(name):
                    os.unlink(name)


# --- playback -------------------------------------------------------------------

class Session:
    """One playback run from a start position; seeking or track changes start a new one."""

    def __init__(self, meta, start, audio, subs, output='tv', saturation=100):
        self.meta, self.start, self.audio, self.subs = meta, max(0.0, start), audio, subs
        self.saturation = saturation
        self.output = 'tv'
        self.device, self.latency = ALSA, AUDIO_LATENCY
        bt = bluetooth_sink() if output == 'headphones' else None
        if bt:
            self.output, self.device, self.latency = 'headphones', bt[0], AUDIO_LATENCY + BT_LATENCY
        self.vq = queue.Queue(maxsize=12)        # ~0.5 s of frames (1.6 MB each)
        self.aq = queue.Queue(maxsize=250)       # ~5 s of audio
        self.paused = threading.Event()
        self.stopping = threading.Event()
        self.finished = False
        self.error = None
        self.sent = 0           # frames sent to the renderer
        self.dropped = 0
        self.held = 0
        self.audio_bytes = 0    # bytes of PCM handed to ALSA
        self.audio_eof = False
        self.state = 'starting'
        self.procs = []
        self.aplay = None
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.run, daemon=True)

    # media time of the frame currently on screen
    @property
    def position(self):
        return self.start + max(0, self.sent - 1) / FPS

    def picture_filter(self):
        return '' if self.saturation == 100 else f'hue=s={self.saturation / 100:.2f},'

    def filter_graph(self):
        if self.subs is None or self.subs < 0 or self.subs >= len(self.meta.get('subtitles', [])):
            return None, False
        sub = self.meta['subtitles'][self.subs]
        if sub['kind'] == 'bitmap':
            cw = (sub.get('canvas') or [1920, 1080])[0]
            k = self.meta['picture']['w'] / cw * SUB_SCALE
            return (f'[0:s:{self.subs}]scale=iw*{k:.4f}:ih*{k:.4f}[s];'
                    f'[0:v:0]{self.picture_filter()}null[picture];[picture][s]overlay=x={CENTRE_X}-w/2:y={SAFE_BOTTOM - 4}-h:eof_action=pass,'
                    f'format=bgr0[v]'), False
        # Text subtitles: libass via a link with a filter-safe name. force_style sizes are in
        # the script's own coordinates, so scale them from its PlayResY (libass default 288).
        link = WORK / 'current.mkv'
        play_y = 288
        try:
            head = subprocess.run(['ffmpeg', '-v', 'error', '-i', self.meta['path'], '-map', f'0:s:{self.subs}',
                                   '-t', '1', '-f', 'ass', '-'], capture_output=True, text=True, timeout=10).stdout
            for line in head.splitlines():
                if line.startswith('PlayResY:'):
                    play_y = int(line.split(':', 1)[1])
                    break
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        unit = play_y / H                       # script units per output line
        style = (f'FontName=DejaVu Sans,FontSize={round(24 * unit)},Outline={1.5 * unit:.1f},Shadow=0,'
                 f'MarginV={round((H - SAFE_BOTTOM + 14) * unit)},BorderStyle=1,PrimaryColour=&H00F0F0F0')
        return (f"[0:v:0]{self.picture_filter()}subtitles=filename={link}:si={self.subs}:original_size={W}x{H}"
                f":force_style='{style}',format=bgr0[v]"), True

    def direct_cmd(self, vfd, afd):
        """Experimental: decode an original 4:3 SD file live (scale, pad, PAL speed-up)."""
        path = self.meta['path']
        vf = ('scale=640:524:flags=lanczos:in_color_matrix=bt601:out_color_matrix=bt601,'
              'setsar=59/54,pad=720:576:38:24,' + self.picture_filter())
        if self.subs >= 0:
            link = WORK / 'direct.mkv'
            link.unlink(missing_ok=True)
            link.symlink_to(path)
            vf += f'subtitles={link}:si=0,'
        vf += 'settb=1/25,setpts=N,format=bgr0'
        return ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-filter_threads', '2',
                '-copyts', '-ss', f'{self.start * DIRECT_SPEED:.3f}', '-i', path,
                '-map', '0:v:0', '-vf', vf, '-r', '25', '-fps_mode', 'passthrough',
                '-f', 'rawvideo', f'pipe:{vfd}', '-map', '0:a:0', '-af', f'atempo={DIRECT_SPEED}',
                '-f', 's16le', '-ar', str(RATE), '-ac', '2', f'pipe:{afd}']

    def ffmpeg_cmd(self, vfd, afd):
        if self.meta.get('direct'):
            return self.direct_cmd(vfd, afd)
        path = self.meta['path']
        graph, copyts = self.filter_graph()
        if copyts:
            link = WORK / 'current.mkv'
            link.unlink(missing_ok=True)
            link.symlink_to(path)
        cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2']
        if copyts:
            cmd += ['-copyts']
        cmd += ['-ss', f'{self.start:.3f}', '-i', path]
        if graph:
            cmd += ['-filter_complex', graph, '-map', '[v]']
        else:
            cmd += ['-map', '0:v:0', '-vf', f'{self.picture_filter()}format=bgr0']
        cmd += ['-f', 'rawvideo', '-pix_fmt', 'bgr0', f'pipe:{vfd}']
        if self.meta.get('audio'):
            cmd += ['-map', f'0:a:{self.audio}', '-f', 's16le', '-ar', str(RATE), '-ac', '2', f'pipe:{afd}']
        return cmd

    def run(self):
        try:
            self._run()
        except Exception as exc:  # report and end the session
            self.error = str(exc)
            log(f'Playback error: {exc}')
        finally:
            self.cleanup()
            self.state = 'ended'

    def _reader(self, fd, q, size):
        with os.fdopen(fd, 'rb', buffering=0) as f:
            while not self.stopping.is_set():
                buf = bytearray(size)
                view, got = memoryview(buf), 0
                while got < size:
                    n = f.readinto(view[got:])
                    if not n:
                        break
                    got += n
                if got < size:
                    if q is self.aq and got:
                        q.put(bytes(buf[:got - got % 4]))
                    break
                while not self.stopping.is_set():
                    try:
                        q.put(buf, timeout=0.2)
                        break
                    except queue.Full:
                        continue
        while not self.stopping.is_set():
            try:
                q.put(None, timeout=0.2)
                break
            except queue.Full:
                continue

    def _start_audio(self):
        self.aplay = subprocess.Popen(
            ['aplay', '-q', '-D', self.device, '-t', 'raw', '-f', 'S16_LE', '-r', str(RATE), '-c', '2',
             '-B', str(ALSA_BUFFER_US)], stdin=subprocess.PIPE)
        try:
            fcntl.fcntl(self.aplay.stdin.fileno(), F_SETPIPE_SZ, 4096)
        except OSError:
            pass

    def _stop_audio(self):
        p, self.aplay = self.aplay, None
        if p is not None:
            try:
                p.stdin.close()
            except OSError:
                pass
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()

    def _audio_writer(self):
        pending = None
        while not self.stopping.is_set():
            if self.paused.is_set() or self.aplay is None:
                time.sleep(0.02)
                continue
            if pending is None:
                try:
                    pending = self.aq.get(timeout=0.2)
                except queue.Empty:
                    continue
                if pending is None:
                    self.audio_eof = True
                    return
            p = self.aplay
            try:
                p.stdin.write(pending)
                p.stdin.flush()
            except (BrokenPipeError, ValueError, AttributeError, OSError):
                if self.stopping.is_set() or self.paused.is_set():
                    continue
                raise
            with self.lock:
                self.audio_bytes += len(pending)
            pending = None

    def audible(self):
        """Media time now audible, or None before audio starts."""
        if not self.meta.get('audio') or self.audio_eof:
            return None         # no audio to follow: the renderer's cadence sets the pace
        with self.lock:
            played = self.audio_bytes / BPS
        if played == 0:
            return None
        return self.start + played - self.latency

    def _run(self):
        vr, vw = os.pipe()
        ar, aw = os.pipe()
        try:
            fcntl.fcntl(vw, F_SETPIPE_SZ, 1 << 20)
        except OSError:
            pass
        ff = subprocess.Popen(self.ffmpeg_cmd(vw, aw), pass_fds=(vw, aw), stdin=subprocess.DEVNULL)
        self.procs.append(ff)
        os.close(vw)
        os.close(aw)
        threading.Thread(target=self._reader, args=(vr, self.vq, SIZE), daemon=True).start()
        threading.Thread(target=self._reader, args=(ar, self.aq, CHUNK), daemon=True).start()

        # Prebuffer half a second so playback starts cleanly.
        deadline = time.monotonic() + 15
        while (self.vq.qsize() < 6 and time.monotonic() < deadline and ff.poll() is None
               and not self.stopping.is_set()):
            time.sleep(0.02)
        if self.vq.empty() and ff.poll() is not None:
            raise RuntimeError(f'ffmpeg exited ({ff.returncode}) before the first frame')

        if self.stopping.is_set():
            return
        try:
            frame = self.vq.get_nowait()
        except queue.Empty:
            raise RuntimeError(f'{NETWORK_NAME.capitalize()} did not deliver video in time.' if self.meta.get('network') else 'No video received')
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(2)
        self.sock.connect(VIDEO)
        if frame is None:
            raise RuntimeError('No video')
        self.sock.sendall(frame)          # first frame on screen
        self.sent = 1
        if self.meta.get('audio'):
            self._start_audio()
            threading.Thread(target=self._audio_writer, daemon=True).start()
        self.state = 'playing'
        log(f'Playing {self.meta["id"]} from {self.start:.1f}s (audio {self.audio}, subtitles {self.subs})')

        frame = None
        was_paused = False
        last_frame = time.monotonic()
        while not self.stopping.is_set():
            if self.paused.is_set():
                if not was_paused:
                    self._stop_audio()
                    self.state = 'paused'
                    was_paused = True
                last_frame = time.monotonic()
                time.sleep(0.05)
                continue
            if was_paused:
                was_paused = False
                # Audio resumes from the next queued chunk; the dropped ALSA
                # buffer is absorbed by the sync check (a few held/dropped frames).
                if self.meta.get('audio') and not self.audio_eof:
                    self._start_audio()
                self.state = 'playing'
            if frame is None:
                try:
                    frame = self.vq.get(timeout=0.5)
                except queue.Empty:
                    if self.meta.get('network') and time.monotonic() - last_frame > 7:
                        raise RuntimeError(f'Streaming from {NETWORK_NAME} stalled. Try again when it is reachable.')
                    continue
                if frame is None:
                    if self.meta.get('network') and self.position < self.meta['duration'] - 5:
                        raise RuntimeError(f'The stream from {NETWORK_NAME} ended early.')
                    self.finished = True
                    break
            t = self.start + self.sent / FPS - VIDEO_LEAD   # media time vs when it will show
            now = self.audible()
            if now is not None:
                if t > now + SYNC_WINDOW:
                    self.held += 1
                    time.sleep(0.02)            # renderer keeps the previous frame
                    continue
                if t < now - SYNC_WINDOW and self.sent > 1:
                    self.dropped += 1
                    self.sent += 1
                    frame = None
                    continue
            self.sock.sendall(frame)
            last_frame = time.monotonic()
            self.sent += 1
            frame = None
        if self.finished:
            # Let the last audio play out.
            end = time.monotonic() + AUDIO_LATENCY + 0.3
            while time.monotonic() < end and not self.stopping.is_set():
                time.sleep(0.05)

    def cleanup(self):
        self.stopping.set()
        self._stop_audio()
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
        sock = getattr(self, 'sock', None)
        if sock is not None:
            sock.close()
        # Unblock readers.
        for q in (self.vq, self.aq):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        log(f'Stopped {self.meta["id"]} at {self.position:.1f}s; '
            f'{self.dropped} frames dropped, {self.held} waits for audio')


class Cinema:
    def __init__(self):
        self.state = State()
        self.films = scan_library()
        self.local = self.films
        self.remote = {}
        self.network_state = 'checking' if NETWORK else None
        self.session = None
        self.lock = threading.RLock()
        threading.Thread(target=self.housekeeping, daemon=True).start()
        threading.Thread(target=self.refresh_local, daemon=True).start()
        if NETWORK:
            threading.Thread(target=self.refresh_network, daemon=True).start()

    def refresh_local(self):
        while True:
            time.sleep(5)
            try:
                local = scan_library()
            except OSError as exc:
                log(f'Local library: {exc}')
                continue
            with self.lock:
                self.local = local
                self.films = ({**self.local, **self.remote} if self.network_state == 'online'
                              else {**self.remote, **self.local})

    def refresh_network(self):
        # Run network discovery in a subprocess. Even a wedged filesystem
        # must not block status, Stop, or playback of a local copy.
        while True:
            child = None
            try:
                child = subprocess.Popen([sys.executable, __file__, 'scan-network'],
                                         stdout=subprocess.PIPE, text=True)
                out, _ = child.communicate(timeout=4)
                if child.returncode:
                    raise ValueError('network scan failed')
                remote = json.loads(out)
                if not remote:
                    raise ValueError('no readable CRT media in the network library')
                with self.lock:
                    self.remote = remote
                    self.films = {**self.local, **remote}
                    self.network_state = 'online'
            except (OSError, ValueError, subprocess.TimeoutExpired):
                if child is not None and child.poll() is None:
                    child.kill()
                with self.lock:
                    self.network_state = 'offline'
                    self.films = {**self.remote, **self.local}
                # Reap before starting another scan (a kernel I/O wait may linger).
                if child is not None:
                    child.wait()
                    child.stdout.close()
            time.sleep(5)

    def status(self):
        with self.lock:
            s = self.session
            current = None
            if s is not None:
                title = s.meta['title']
                if s.meta.get('series'):
                    title = (f"{s.meta['series']} · S{s.meta.get('season') or 0:02d}E{s.meta.get('episode') or 0:02d}"
                             + (f" · {s.meta['episode_title']}" if s.meta.get('episode_title') else ''))
                current = {'film': s.meta['id'], 'title': title, 'state': s.state, 'output': s.output,
                           'position': round(s.position, 1), 'duration': round(s.meta['duration'], 1),
                           'audio': s.audio, 'subtitles': s.subs, 'error': s.error,
                           'saturation': None if s.meta.get('picture_test') else s.saturation,
                           'picture_scope': s.meta.get('series') or s.meta['title']}
            films = []
            for fid, m in self.films.items():
                films.append({'id': fid, 'title': m.get('title', fid), 'year': m.get('year'),
                              'series': m.get('series'), 'season': m.get('season'),
                              'episode': m.get('episode'), 'episode_title': m.get('episode_title', ''),
                              'duration': round(m.get('duration', 0)),
                              'audio': [{'language': a.get('language'), 'title': a.get('title', '')}
                                        for a in m.get('audio', [])],
                              'subtitles': [{'title': x.get('title', '')} for x in m.get('subtitles', [])],
                              'source': 'network' if m.get('network') else 'local',
                              'available': fid in self.local or self.network_state == 'online',
                              'resume': self.state.data['resume'].get(fid),
                              'last': self.state.data['last'].get(fid),
                              'tracks': self.state.data['tracks'].get(fid) or list(default_tracks(m))})
            bt = bluetooth_sink()
            outputs = [{'id': 'tv', 'name': 'TV speaker'}]
            if bt:
                outputs.append({'id': 'headphones', 'name': bt[1]})
            return {'current': current, 'films': films, 'outputs': outputs,
                    'output': self.state.data.get('output', 'tv'), 'network': self.network_state}

    def _remember(self, s):
        fid = s.meta['id']
        pos = s.position
        if s.finished or pos > s.meta['duration'] - 120:
            self.state.data['resume'].pop(fid, None)
        elif pos > 30:
            self.state.data['resume'][fid] = round(pos, 1)
        self.state.data['tracks'][fid] = [s.audio, s.subs]
        if pos > 30 or s.finished:
            self.state.data['last'][fid] = int(time.time())

    def _stop_current(self):
        s = self.session
        if s is None:
            return
        s.stopping.set()
        s.thread.join(timeout=5)
        self._remember(s)
        self.state.save()
        self.session = None

    def play(self, fid, position=None, audio=None, subs=None):
        with self.lock:
            meta = self.films.get(fid)
            if meta is None:
                raise ValueError('Unknown film')
            if fid not in self.local and self.network_state != 'online':
                raise ValueError(f'{NETWORK_NAME.capitalize()} is unavailable. Choose a title with a copy on the Pi.')
            da, ds = self.state.data['tracks'].get(fid) or default_tracks(meta)
            audio = da if audio is None else audio
            subs = ds if subs is None else subs
            if not 0 <= audio < max(1, len(meta.get('audio', []))):
                raise ValueError('Unknown audio track')
            if not -1 <= subs < len(meta.get('subtitles', [])):
                raise ValueError('Unknown subtitle track')
            if position is None:
                position = self.state.data['resume'].get(fid, 0)
            position = min(max(0.0, float(position)), max(0.0, meta['duration'] - 5))
            self._stop_current()
            self.session = Session(meta, position, audio, subs, self.state.data.get('output', 'tv'),
                                   100 if meta.get('picture_test') else self.state.saturation(meta))
            self.session.thread.start()

    def command(self, req):
        cmd = req.get('cmd')
        if cmd == 'status':
            return self.status()
        if cmd == 'play':
            self.play(req['film'], req.get('position'), req.get('audio'), req.get('subtitles'))
        elif cmd == 'picture':
            value = req.get('saturation')
            if type(value) is not int or not 70 <= value <= 115:
                raise ValueError('Saturation must be a whole number from 70 to 115')
            with self.lock:
                s = self.session
                if s is None or s.state == 'ended' or s.meta.get('picture_test'):
                    raise ValueError('Play a film or episode to change its picture')
                if req.get('film') != s.meta['id']:
                    raise ValueError('The title changed. Check the picture setting and try again.')
                if value != self.state.saturation(s.meta):
                    self.state.data['saturation_by_title'][self.state.picture_key(s.meta)] = value
                    self.state.save()
                    was_paused = s.paused.is_set()
                    self.play(s.meta['id'], s.position, s.audio, s.subs)
                    if was_paused:
                        self.session.paused.set()
        elif cmd == 'output':
            if req.get('output') not in ('tv', 'headphones'):
                raise ValueError('Unknown output')
            if req['output'] == 'headphones' and not bluetooth_sink():
                connect_headphones()
            with self.lock:
                self.state.data['output'] = req['output']
                self.state.save()
                s = self.session
                if s is not None and s.state != 'ended' and s.output != req['output']:
                    was_paused = s.paused.is_set()
                    self.play(s.meta['id'], s.position, s.audio, s.subs)
                    if was_paused:
                        self.session.paused.set()
        elif cmd in ('pause', 'resume', 'stop', 'seek', 'skip', 'tracks'):
            with self.lock:
                s = self.session
                if s is None or s.state == 'ended':
                    raise ValueError('Nothing is playing')
                if cmd == 'pause':
                    s.paused.set()
                elif cmd == 'resume':
                    s.paused.clear()
                elif cmd == 'stop':
                    self._stop_current()
                else:
                    pos = s.position
                    if cmd == 'seek':
                        pos = float(req['position'])
                    elif cmd == 'skip':
                        pos += float(req['delta'])
                    audio = req.get('audio', s.audio) if cmd == 'tracks' else s.audio
                    subs = req.get('subtitles', s.subs) if cmd == 'tracks' else s.subs
                    was_paused = s.paused.is_set()
                    self.play(s.meta['id'], pos, audio, subs)
                    if was_paused:
                        self.session.paused.set()
        else:
            raise ValueError('Unknown command')
        return self.status()

    def housekeeping(self):
        while True:
            time.sleep(10)
            with self.lock:
                s = self.session
                if s is None:
                    continue
                self._remember(s)
                if s.state == 'ended' and not s.error:
                    self.session = None
                    nxt = next_episode(self.films, s.meta) if s.finished and not s.error else None
                    if nxt is not None:
                        # Carry on with the next episode, keeping the audio/subtitle choice.
                        log(f'Next episode: {nxt["id"]}')
                        self.state.data['tracks'].setdefault(nxt['id'], [s.audio, s.subs])
                        if nxt['id'] in self.local or self.network_state == 'online':
                            self.play(nxt['id'], 0)
                self.state.save()


def serve(cinema):
    path = Path(CONTROL)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    try:
        os.chown(path, -1, grp.getgrnam(CONTROL_GROUP).gr_gid)
    except (KeyError, PermissionError):
        pass
    os.chmod(path, 0o660)
    srv.listen(4)
    log(f'CRT Cinema ready: {len(cinema.films)} films in {LIBRARY}')
    while True:
        conn, _ = srv.accept()
        conn.settimeout(5)
        try:
            data = b''
            while not data.endswith(b'\n') and len(data) < 4096:
                part = conn.recv(4096)
                if not part:
                    break
                data += part
            try:
                req = json.loads(data)
                if not isinstance(req, dict):
                    raise ValueError('Expected an object')
                reply = {'ok': True, **cinema.command(req)}
            except (ValueError, KeyError, TypeError) as exc:
                reply = {'ok': False, 'error': str(exc), **cinema.status()}
            conn.sendall(json.dumps(reply).encode() + b'\n')
        except OSError as exc:
            if exc.errno not in (errno.EPIPE, errno.ECONNRESET):
                log(f'Control connection error: {exc}')
        finally:
            conn.close()


def main():
    if sys.argv[1:] == ['scan-network']:
        root = Path(NETWORK)
        # A missing mount must not replace the last successful listing with [].
        root.stat()
        films = scan_library(root)
        for meta in films.values():
            meta['network'] = True
        if DIRECT_FILE:
            path = Path(DIRECT_FILE)
            try:
                if path.is_file():
                    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                            '-of', 'csv=p=0', str(path)], capture_output=True, text=True, timeout=3)
                    films[DIRECT_ID] = {
                        'id': DIRECT_ID, 'title': DIRECT_ID,
                        'path': str(path), 'network': True, 'direct': True,
                        'duration': float(probe.stdout.strip()) / DIRECT_SPEED,
                        'audio': [{'language': os.environ.get('CRT_CINEMA_DIRECT_LANGUAGE', 'und')}],
                        'subtitles': ([{'kind': 'text', 'title': 'Subtitles'}]
                                      if os.environ.get('CRT_CINEMA_DIRECT_SUBTITLES') == '1' else []),
                    }
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        print(json.dumps(films))
        return
    cinema = Cinema()

    def shutdown(*_):
        with cinema.lock:
            cinema._stop_current()
        sys.exit(0)
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    if len(sys.argv) > 1 and sys.argv[1] == 'play':
        # Direct test: crt-cinema.py play <film id> [position] [audio] [subs] [seconds]
        args = sys.argv[2:]
        cinema.play(args[0], float(args[1]) if len(args) > 1 else 0,
                    int(args[2]) if len(args) > 2 else None, int(args[3]) if len(args) > 3 else None)
        limit = float(args[4]) if len(args) > 4 else 1e9
        t0 = time.monotonic()
        while time.monotonic() - t0 < limit:
            s = cinema.session
            if s is None or s.state == 'ended':
                break
            time.sleep(1)
            log(f'  {s.state} pos={s.position:.2f} sent={s.sent} dropped={s.dropped} waits={s.held} '
                f'audio={s.audio_bytes / BPS:.2f}s vq={s.vq.qsize()} aq={s.aq.qsize()}')
        shutdown()
    serve(cinema)


if __name__ == '__main__':
    main()
