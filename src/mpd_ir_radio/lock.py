"""One lock file shared by every process that changes playback or the station list."""
import contextlib
import fcntl
import os
import tempfile

LOCK_PATH = os.path.join(tempfile.gettempdir(), "mpd-ir-radio.lock")


@contextlib.contextmanager
def exclusive(path=LOCK_PATH):
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
