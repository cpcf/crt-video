"""Film frames for the CRT receiver: one player connection on a Unix socket.

The CRT Cinema player connects to SOCKET and writes raw 720x576 BGRx frames back
to back. A connection is one playback session; closing it hands the screen back
to AirPlay/idle. The renderer paces presentation from the display: each film
frame is held for exactly two 50 Hz fields (25 fps), so the player only has to
keep the socket fed. While a session is open with no new frame (paused), the
last frame stays on screen.
"""
import grp
import os
import socket
import stat

SIZE = 720 * 576 * 4
DIR = '/run/crt-film'
SOCKET = DIR + '/video.sock'
GROUP = 'crt-cinema'


class FilmSource:
    def __init__(self, path=SOCKET, group=GROUP):
        gid = grp.getgrnam(group).gr_gid
        directory = os.path.dirname(path)
        os.makedirs(directory, mode=0o750, exist_ok=True)
        st = os.lstat(directory)
        if not stat.S_ISDIR(st.st_mode):
            raise RuntimeError(f'{directory} is not a directory')
        if os.geteuid() == 0:
            os.chown(directory, 0, gid)
        os.chmod(directory, 0o750)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.path = path
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(path)
        if os.geteuid() == 0:
            os.chown(path, 0, gid)
        os.chmod(path, 0o660)
        self.listener.listen(1)
        self.listener.setblocking(False)
        self.conn = None
        self.buf = bytearray(SIZE)
        self.view = memoryview(self.buf)
        self.offset = 0
        self.ready = False
        self.frames = 0
        self.late = 0
        self.last_flip = None

    # --- select() integration -------------------------------------------------
    def fds(self):
        fds = [self.listener]
        if self.conn is not None and not self.ready:
            fds.append(self.conn)
        return fds

    @property
    def active(self):
        return self.conn is not None

    def handle(self, ready):
        """Process readable sockets from select(); returns True when a session ended."""
        ended = False
        if self.listener in ready:
            try:
                conn, _ = self.listener.accept()
            except BlockingIOError:
                conn = None
            if conn is not None:
                if self.conn is not None:
                    ended = self._close('replaced by a new session')
                conn.setblocking(False)
                self.conn = conn
                self.offset = 0
                self.ready = False
                self.frames = self.late = 0
                self.last_flip = None
                print('CRT Cinema: player connected', flush=True)
        if self.conn is not None and self.conn in ready and not self.ready:
            ended = self._read() or ended
        return ended

    def _read(self):
        # Drain as much of the current frame as is available without blocking.
        while self.offset < SIZE:
            try:
                n = self.conn.recv_into(self.view[self.offset:], SIZE - self.offset)
            except BlockingIOError:
                return False
            except OSError as exc:
                return self._close(f'socket error: {exc}')
            if n == 0:
                return self._close('player closed the session')
            self.offset += n
        self.ready = True
        return False

    def _close(self, why):
        if self.conn is not None:
            self.conn.close()
        self.conn = None
        self.offset = 0
        self.ready = False
        print(f'CRT Cinema: session ended ({why}); {self.frames} frames, {self.late} held longer than two fields',
              flush=True)
        return True

    # --- presentation -----------------------------------------------------------
    def take(self, dest):
        """Copy the complete frame into dest and arm reading of the next one."""
        dest[:] = self.buf
        self.ready = False
        self.offset = 0

    def pace(self, wait_after):
        """Block until a flip issued now will latch two fields after the previous film flip.

        The previous flip completed at vblank sequence S (field N). A flip issued
        during field N would latch at N+1, one field too early, so first wait for
        the vblank after S; drmWaitVBlank returns at once if it has already passed.
        A flip issued during field N+1 then latches at N+2.
        """
        if self.last_flip is not None:
            wait_after(self.last_flip[0])

    def flipped(self, sequence, stamp):
        """Record the completed flip (vblank sequence, kernel timestamp in seconds)."""
        if self.last_flip is not None:
            held = stamp - self.last_flip[1]
            if not 0.038 < held < 0.042:
                self.late += 1
                if self.late <= 5 or self.late % 100 == 0:
                    print(f'CRT Cinema: frame {self.frames} held {held * 1000:.1f} ms', flush=True)
        self.last_flip = (sequence, stamp)
        self.frames += 1

    def close(self):
        if self.conn is not None:
            self.conn.close()
        self.listener.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass
