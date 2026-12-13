"""Playback control for MPD, driven through the mpc command."""
import functools
import subprocess
from dataclasses import dataclass

from .lock import exclusive
from .stations import index_of_url


class MpcError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlayerState:
    state: str  # "playing", "paused" or "stopped"
    url: str | None
    title: str | None


def locked(method):
    """Run a public command under the shared lock. Internal helpers must not use it."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with exclusive():
            return method(self, *args, **kwargs)
    return wrapper


class Player:
    """Plays stations from a list of dicts with a "url" key.

    stop() keeps the queue, so play() resumes the same station.
    """

    def __init__(self, stations, mpc="mpc", timeout=10):
        self.stations = stations
        self.mpc = mpc
        self.timeout = timeout
        self.last_index = None

    def _run(self, *args):
        try:
            result = subprocess.run([self.mpc, *args], timeout=self.timeout,
                                    text=True, capture_output=True)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise MpcError(f"mpc {' '.join(args)}: {exc}") from exc
        if result.returncode != 0:
            raise MpcError(result.stderr.strip() or f"mpc {' '.join(args)} failed")
        return result.stdout

    def status(self):
        state = "stopped"
        for line in self._run("status").splitlines():
            if line.startswith("[playing]"):
                state = "playing"
                break
            if line.startswith("[paused]"):
                state = "paused"
                break
        if state == "stopped":
            return PlayerState("stopped", None, None)
        url, _, title = self._run("current", "-f", "%file%\t%title%").rstrip("\n").partition("\t")
        return PlayerState(state, url or None, title or None)

    def station_index(self, url):
        return index_of_url(self.stations, url)

    @locked
    def play_station(self, index):
        self._play_station(index)

    def _play_station(self, index):
        if not self.stations:
            raise MpcError("no stations in the list")
        self._run("stop")
        self._run("clear")
        self._run("add", self.stations[index]["url"])
        self._run("play")
        self.last_index = index

    @locked
    def play(self):
        self._play()

    def _play(self):
        state = self.status().state
        if state == "paused":
            self._run("play")
        elif state == "stopped":
            if self._run("playlist", "-f", "%file%").strip():
                self._run("play")
            else:
                self._play_station(0 if self.last_index is None else self.last_index)

    @locked
    def next(self):
        self._step(+1)

    @locked
    def prev(self):
        self._step(-1)

    def _step(self, direction):
        if not self.stations:
            raise MpcError("no stations in the list")
        current = self.status()
        if current.state == "paused":
            self._run("play")
            return
        base = self.station_index(current.url)
        if base is None:
            base = self.last_index
        if base is None:
            index = 0 if direction > 0 else len(self.stations) - 1
        else:
            index = (base + direction) % len(self.stations)
        self._play_station(index)

    @locked
    def pause(self):
        if self.status().state == "playing":
            self._run("pause")

    @locked
    def toggle(self):
        state = self.status().state
        if state == "playing":
            self._run("pause")
        elif state == "paused":
            self._run("play")
        else:
            self._play()

    @locked
    def stop(self):
        self._run("stop")
