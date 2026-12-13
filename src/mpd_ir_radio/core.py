"""Playback control for MPD, driven through the mpc command."""
import subprocess
from dataclasses import dataclass


class MpcError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlayerState:
    state: str  # "playing", "paused" or "stopped"
    url: str | None
    title: str | None


class Player:
    """Plays stations from a list of dicts with a "url" key.

    The last station played is remembered, so next/prev continue from it.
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
        text = self._run("status")
        if "[playing]" in text:
            state = "playing"
        elif "[paused]" in text:
            state = "paused"
        else:
            return PlayerState("stopped", None, None)
        url = self._run("current", "-f", "%file%").strip() or None
        title = self._run("current").strip() or None
        return PlayerState(state, url, title)

    def station_index(self, url):
        for i, station in enumerate(self.stations):
            if station["url"] == url:
                return i
        return None

    def play_station(self, index):
        self._run("stop")
        self._run("clear")
        self._run("add", self.stations[index]["url"])
        self._run("play")
        self.last_index = index

    def play(self):
        """Resume a paused queue, or start the last station (or the first)."""
        state = self.status().state
        if state == "paused":
            self._run("play")
        elif state == "stopped":
            index = 0 if self.last_index is None else self.last_index
            self.play_station(index)

    def next(self):
        """Resume when paused, otherwise move to the next station."""
        self._step(+1)

    def prev(self):
        self._step(-1)

    def _step(self, direction):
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
        self.play_station(index)

    def pause(self):
        if self.status().state == "playing":
            self._run("pause")

    def toggle(self):
        state = self.status().state
        if state == "playing":
            self._run("pause")
        elif state == "paused":
            self._run("play")
        else:
            self.play()

    def stop(self):
        self._run("stop")
        self._run("clear")
