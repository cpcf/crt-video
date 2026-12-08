#!/usr/bin/env python3
"""CRT Video controller: the phone remote's web page and API, on a Unix socket.

A reverse proxy in front of the socket (Tailscale Serve, Caddy, nginx) handles TLS
and must set X-Forwarded-For to the client's address. Requests are only answered
for approved client addresses; POSTs must also carry the configured Origin.

Environment:
  CRT_CONTROL_ORIGIN   the page's origin as phones see it, e.g. https://crt.example.net:11443
                       or http://192.0.2.10:8080 for a LAN-only proxy (required)
  CRT_CONTROL_PEERS    file of approved client addresses or CIDR ranges, one per line
                       (default /etc/crt-control/peers)
  CRT_CONTROL_RUN      runtime directory for the socket (default /run/crt-control)
  CRT_CINEMA_CONTROL   media player control socket (default /run/crt-cinema/control.sock)
  CRT_CINEMA_LIBRARY   prepared media folder (default /var/lib/crt-cinema/films)
  CRT_CONTROL_WEB      the phone page's static files (default: web/ next to this script)
  CRT_CONTROL_SOCKET_GROUP  let this group's proxy (e.g. caddy) connect: socket mode 0660
                       instead of 0600. The service must be a member (SupplementaryGroups=).
"""
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from ipaddress import ip_address, ip_network
import grp
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import threading
from urllib.parse import unquote

CINEMA = os.environ.get('CRT_CINEMA_CONTROL', '/run/crt-cinema/control.sock')
FILMS = Path(os.environ.get('CRT_CINEMA_LIBRARY', '/var/lib/crt-cinema/films'))
CINEMA_COMMANDS = {
    'play': {'film': str, 'position': (int, float), 'audio': int, 'subtitles': int},
    'pause': {}, 'resume': {}, 'stop': {},
    'skip': {'delta': (int, float)}, 'seek': {'position': (int, float)},
    'tracks': {'audio': int, 'subtitles': int},
    'output': {'output': str},
    'picture': {'saturation': int, 'film': str},
}
REQUIRED = {'play': {'film'}, 'skip': {'delta'}, 'seek': {'position'}, 'tracks': {'audio', 'subtitles'},
            'output': {'output'}, 'picture': {'saturation', 'film'}}
ROOT = Path(__file__).resolve().parent
RUN = Path(os.environ.get('CRT_CONTROL_RUN', '/run/crt-control'))
PEERS = Path(os.environ.get('CRT_CONTROL_PEERS', '/etc/crt-control/peers'))
WEB = Path(os.environ.get('CRT_CONTROL_WEB', Path(__file__).resolve().parent / 'web'))
CATALOG = FILMS / '.catalog'        # optional titles, synopses and posters (cinema/build-catalog.sh)
ART = re.compile(r'/art/([0-9a-f]{32})\.jpg')
ASSETS = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/app.css': ('app.css', 'text/css; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/manifest.webmanifest': ('manifest.webmanifest', 'application/manifest+json'),
          '/icon.png': ('icon.png', 'image/png'),
          '/fonts/nunito.woff2': ('fonts/nunito.woff2', 'font/woff2'),
          '/fonts/archivo.woff2': ('fonts/archivo.woff2', 'font/woff2')}
ASSETS.update({f'/soft/{name}.webp': (f'soft/{name}.webp', 'image/webp')
               for name in ('library', 'ruler', 'rocker', 'previous', 'next', 'sound',
                            'library-shell', 'library-blank')})
CACHEABLE = ('/fonts/', '/icon.png')


def cinema(request):
    """One request to the CRT Cinema daemon; returns its JSON reply."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(8)
        s.connect(CINEMA)
        s.sendall(json.dumps(request).encode() + b'\n')
        data = b''
        while not data.endswith(b'\n'):
            part = s.recv(65536)
            if not part:
                break
            data += part
            if len(data) > 1 << 20:
                raise ValueError('Reply too large')
    return json.loads(data)


def valid_cinema_request(data):
    if not isinstance(data, dict) or data.get('cmd') not in CINEMA_COMMANDS:
        return False
    fields = CINEMA_COMMANDS[data['cmd']]
    extra = set(data) - {'cmd'}
    if not extra <= set(fields) or not REQUIRED.get(data['cmd'], set()) <= extra:
        return False
    for key in extra:
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, fields[key]):
            return False
        if isinstance(value, str) and (not value or len(value) > 200):
            return False
        if isinstance(value, (int, float)) and not -1 <= value <= 6 * 3600 and key != 'delta':
            return False
        if key == 'saturation' and not 70 <= value <= 115:
            return False
        if key == 'delta' and not -3600 <= value <= 3600:
            return False
    return True


class ControlServer(ThreadingMixIn, HTTPServer):
    # The remote loads a page of posters at once; serve them concurrently with room to queue.
    address_family = socket.AF_UNIX
    daemon_threads = True
    request_queue_size = 64
    peers: tuple
    origin: str

    def server_bind(self):
        self.socket.bind(self.server_address)
        self.server_name = 'crt-control'
        self.server_port = 0

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(3)
        return conn, addr


class Handler(BaseHTTPRequestHandler):
    server: ControlServer
    def address_string(self):
        return 'serve'

    def reply(self, status, data, content_type='application/json', cache=False):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'private, max-age=86400' if cache else 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'none'; img-src 'self' data:; style-src 'self'; script-src 'self'; font-src 'self'; manifest-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        sources = self.headers.get_all('X-Forwarded-For', [])
        # Exactly one hop, an approved address, and never a public Tailscale Funnel request.
        if len(sources) == 1 and 'Tailscale-Funnel-Request' not in self.headers:
            try:
                client = ip_address(sources[0].strip())
            except ValueError:
                client = None
            if client is not None and any(client in net for net in self.server.peers):
                return True
        self.reply(403, {'error': 'Open CRT Video from an approved device.'})
        return False

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == '/api/cinema':
            try:
                return self.reply(200, cinema({'cmd': 'status'}))
            except (OSError, ValueError):
                return self.reply(503, {'error': 'CRT Cinema is not running.'})
        if self.path == '/api/catalog':
            try:
                return self.reply(200, (CATALOG / 'catalog.json').read_bytes())
            except OSError:
                return self.reply(200, b'[]')
        art = ART.fullmatch(self.path)
        if art:
            with suppress(OSError):
                return self.reply(200, (CATALOG / 'art' / f'{art[1]}.jpg').read_bytes(), 'image/jpeg', cache=True)
            return self.reply(404, {'error': 'Not found.'})
        if self.path.startswith('/cinema/still/'):
            film = unquote(self.path[len('/cinema/still/'):])
            with suppress(OSError, ValueError):
                ids = {f['id'] for f in cinema({'cmd': 'status'})['films']}
                # Only IDs the daemon itself listed (films, or <series>/<episode>).
                if film in ids and '..' not in film.split('/'):
                    return self.reply(200, (FILMS / film / 'still.jpg').read_bytes(), 'image/jpeg')
            return self.reply(404, {'error': 'Not found.'})
        entry = ASSETS.get(self.path)
        if entry:
            with suppress(FileNotFoundError):
                return self.reply(200, (WEB / entry[0]).read_bytes(), entry[1],
                                  cache=self.path.startswith(CACHEABLE))
        self.reply(404, {'error': 'Not found.'})

    def do_POST(self):
        if not self.authorized():
            return
        if self.path != '/api/cinema':
            return self.reply(404, {'error': 'Not found.'})
        if self.headers.get_all('Origin') != [self.server.origin]:
            return self.reply(403, {'error': 'Request must come from CRT Control.'})
        if self.headers.get_content_type() != 'application/json' or 'Transfer-Encoding' in self.headers:
            return self.reply(415, {'error': 'Expected JSON.'})
        try:
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) != 1 or not 0 < int(lengths[0]) <= 256:
                raise ValueError
            data = json.loads(self.rfile.read(int(lengths[0])))
            if not valid_cinema_request(data):
                raise ValueError
        except (ValueError, TimeoutError, RecursionError):
            return self.reply(400, {'error': 'That film control is not available.'})
        try:
            reply = cinema(data)
        except (OSError, ValueError):
            return self.reply(503, {'error': 'CRT Cinema is not running.'})
        return self.reply(200 if reply.get('ok') else 409, reply)

    def log_request(self, code='-', size='-'):
        pass


def main():
    entries = [line.split('#', 1)[0].strip() for line in PEERS.read_text().splitlines()]
    peers = tuple(ip_network(entry, strict=False) for entry in entries if entry)
    origin = os.environ.get('CRT_CONTROL_ORIGIN', '')
    if not peers or not origin.startswith(('https://', 'http://')):
        raise SystemExit(f'CRT Video needs approved peers in {PEERS} and CRT_CONTROL_ORIGIN')
    path = RUN / 'control.sock'
    if path.exists() and stat.S_ISSOCK(path.stat().st_mode):
        path.unlink()
    with ControlServer(str(path), Handler) as server:  # type: ignore[arg-type]  # AF_UNIX address
        group = os.environ.get('CRT_CONTROL_SOCKET_GROUP')
        if group:
            os.chown(path, -1, grp.getgrnam(group).gr_gid)
        path.chmod(0o660 if group else 0o600)
        server.peers, server.origin = peers, origin
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
        try:
            server.serve_forever()
        finally:
            path.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
