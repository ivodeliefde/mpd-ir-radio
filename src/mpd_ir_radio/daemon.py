"""Long-running process: idle-stop timer, optional IR remote, and reload on SIGHUP.

The idle timer lives here, not in the CLI, because a CLI call can't wait
30 minutes. Run `mpd-ir-radio daemon` under systemd or in a terminal.
Only this process reads the IR input device.
"""
import os
import signal
import sys
import threading
import time

from . import remote, stations
from .core import MpcError

CHECK_INTERVAL = 30


def _log(text):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}", file=sys.stderr, flush=True)


def run(player, stations_path, remote_path=None):
    reload_requested = threading.Event()
    signal.signal(signal.SIGHUP, lambda signum, frame: reload_requested.set())

    if remote_path and os.path.exists(remote_path):
        threading.Thread(target=remote.run, args=(player, remote_path), daemon=True).start()
        _log(f"remote enabled from {remote_path}")
    else:
        _log("no remote config: IR buttons disabled, idle timer only")

    timing = _reload(player, stations_path)
    paused_since = None
    last_check = 0.0
    while True:
        time.sleep(1)
        if reload_requested.is_set():
            reload_requested.clear()
            timing = _reload(player, stations_path)
        if time.time() - last_check < CHECK_INTERVAL:
            continue
        last_check = time.time()
        try:
            state = player.status().state
        except MpcError as exc:
            _log(f"status failed: {exc}")
            continue
        if state != "paused":
            paused_since = None
            continue
        if paused_since is None:
            paused_since = time.time()
        elif time.time() - paused_since >= timing["idle_timeout_min"] * 60:
            _log(f"paused for {timing['idle_timeout_min']} minutes: stopping")
            try:
                player.stop()
            except MpcError as exc:
                _log(f"stop failed: {exc}")
            paused_since = None


def _reload(player, stations_path):
    station_list, timing = stations.load(stations_path)
    player.stations = station_list
    _log(f"loaded {len(station_list)} stations from {stations_path}")
    return timing
