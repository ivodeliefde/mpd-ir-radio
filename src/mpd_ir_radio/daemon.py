"""Long-running process: idle-stop timer, schedules, sleep timer, optional IR remote.

The idle timer lives here, not in the CLI, because a CLI call can't wait
30 minutes. Run `mpd-ir-radio daemon` under systemd or in a terminal.
Only this process reads the IR input device. SIGHUP reloads the station
list; the schedule file is reloaded by itself when it changes.
"""
import os
import signal
import sys
import threading
import time
import tomllib

from datetime import datetime

from . import remote, schedule, stations
from .core import MpcError

CHECK_INTERVAL = 30


def _log(text):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}", file=sys.stderr, flush=True)


def idle_step(player, paused_since, timeout_s, now):
    """Return the new paused_since. Stops playback once paused for timeout_s seconds."""
    if player.status().state != "paused":
        return None
    if paused_since is None:
        return now
    if now - paused_since >= timeout_s:
        _log(f"paused for {timeout_s // 60:g} minutes: stopping")
        player.stop()
        return None
    return paused_since


def run(player, stations_path, remote_path=None, schedule_path=None):
    reload_requested = threading.Event()
    signal.signal(signal.SIGHUP, lambda signum, frame: reload_requested.set())

    if remote_path and os.path.exists(remote_path):
        threading.Thread(target=remote.run, args=(player, remote_path), daemon=True).start()
        _log(f"remote enabled from {remote_path}")
    else:
        _log("no remote config: IR buttons disabled, idle timer only")

    timing = _reload(player, stations_path, dict(stations.DEFAULT_TIMING))
    schedules = schedule.ScheduleFile(schedule_path, _log) if schedule_path else None
    sleep_file = schedule.sleep_path(schedule_path) if schedule_path else None
    last_minute = None
    paused_since = None
    last_check = 0.0
    while True:
        time.sleep(1)
        if reload_requested.is_set():
            reload_requested.clear()
            timing = _reload(player, stations_path, timing)
        if schedules is not None:
            now = datetime.now()
            if now.replace(second=0, microsecond=0) != last_minute:
                schedules.refresh()
                last_minute = schedule.schedule_step(player, schedules.entries, now, last_minute, _log)
                schedule.sleep_step(player, sleep_file, now, _log)
        if time.time() - last_check < CHECK_INTERVAL:
            continue
        last_check = time.time()
        try:
            paused_since = idle_step(player, paused_since,
                                     timing["idle_timeout_min"] * 60, time.time())
        except MpcError as exc:
            _log(f"idle check failed: {exc}")


def _reload(player, stations_path, timing):
    """Load the station list. On a bad file, keep the old list and timing."""
    try:
        station_list, new_timing = stations.load(stations_path)
    except (OSError, tomllib.TOMLDecodeError, stations.StationError) as exc:
        _log(f"config not reloaded, keeping previous settings: {exc}")
        return timing
    player.stations = station_list
    _log(f"loaded {len(station_list)} stations from {stations_path}")
    return new_timing
