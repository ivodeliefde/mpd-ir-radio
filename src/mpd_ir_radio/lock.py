"""One lock file shared by every process that changes playback or the station list."""
import contextlib
import fcntl
import os
import tempfile

LOCK_PATH = os.path.join(tempfile.gettempdir(), "mpd-ir-radio.lock")


@contextlib.contextmanager
def exclusive(path=LOCK_PATH):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        try:
            os.fchmod(fd, 0o666)  # the root daemon creates this file; let every user open it
        except PermissionError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing the file releases the lock
