#!/usr/bin/env python3
"""Example RGB LED front-end for mpd-ir-radio (gpiozero, common-cathode LED on GPIO 17/27/22).

Runs `mpd-ir-radio watch` and lights the LED from its event stream. The LED is
dark between pulses; each pulse shows that playback is still alive:
  station/cast -> pulse in the station colour (white for cast)
  playing      -> rainbow sweep plus pulse when playback starts, pulse on resume
  title        -> pulse again: one heartbeat per track
  paused       -> off; soft blip when pausing, amber blink every minute when
                  the idle stop is near
  stopped      -> slow goodnight fade to dark, but not when the stop is just
                  the pause inside a station switch
Pulses run at full brightness by day and dimmed between 23:00 and 07:00.
"""
import colorsys
import datetime
import json
import queue
import subprocess
import sys
import threading
import time

from gpiozero import RGBLED

from mpd_ir_radio import stations

STATIONS_FILE = "/etc/ir-mpd.toml"
WATCH_CMD = [sys.executable, "-m", "mpd_ir_radio", "--stations", STATIONS_FILE, "watch"]
PINS = {"red": 17, "green": 27, "blue": 22}
WHITE = (1, 1, 1)
AMBER = (1, 0.55, 0)
EVENT_VERSION = 1
NIGHT_START = 23  # pulses dim between 23:00 and 07:00 so the LED doesn't light a dark room
NIGHT_END = 7
NIGHT_PEAK = 0.3


def hex_to_rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def scale(color, level):
    return tuple(c * level for c in color)


def load_config():
    """Station colours and idle timeout (minutes). A bad config falls back to white, not a crash loop."""
    try:
        station_list, timing = stations.load(STATIONS_FILE)
        colours = {s["url"]: hex_to_rgb(s["color"]) for s in station_list}
        return colours, int(timing["idle_timeout_min"])
    except Exception as exc:  # any config problem: keep the LED working
        print(f"config not usable, using white: {exc}", file=sys.stderr, flush=True)
        return {}, 30


class Led:
    def __init__(self, colours, idle_timeout_min, device=None):
        self.colours = colours
        self.idle_min = idle_timeout_min
        self.device = device if device is not None else RGBLED(**PINS)
        self.play = "stopped"
        self.kind_colour = None  # colour of what is loaded: station colour, WHITE for cast
        self.paused_since = None  # monotonic time of the last `paused` event, for the idle warning
        self.pulsed = False  # a pulse happened since boot or goodnight: gates the goodnight fade
        self.goodnight_pending = False  # stop seen; fires on the next quiet tick unless playback resumes at once
        self.stop_transient = False  # the last stop was a station switch: no sweep on its `playing`

    def _write(self, colour):
        if colour is None:
            self.device.off()
        else:
            self.device.color = colour

    def _ramp(self, colour, start, end, seconds, steps=10):
        for i in range(steps + 1):
            self._write(scale(colour, start + (end - start) * i / steps))
            time.sleep(seconds / steps)

    def _peak(self):
        """Full brightness by day, dimmed at night."""
        hour = datetime.datetime.now().hour
        return NIGHT_PEAK if (hour >= NIGHT_START or hour < NIGHT_END) else 1.0

    def pulse(self, colour):
        """Fade in, hold, fade out: one heartbeat for the track that just started."""
        peak = self._peak()
        self._ramp(colour, 0, peak, 0.8)
        time.sleep(1.0)
        self._ramp(colour, peak, 0, 0.6)
        self._write(None)
        self.pulsed = True

    def _warn(self):
        """Amber blink: paused playback is about to be stopped by the daemon."""
        peak = self._peak()
        self._ramp(AMBER, 0, peak, 0.4)
        time.sleep(0.4)
        self._ramp(AMBER, peak, 0, 0.4)
        self._write(None)

    def _echo(self, colour):
        """Soft half-brightness blip: feedback for pause without a full heartbeat."""
        peak = self._peak() * 0.5
        self._ramp(colour, 0, peak, 0.4)
        time.sleep(0.4)
        self._ramp(colour, peak, 0, 0.4)
        self._write(None)

    def goodnight(self):
        """Slow fade-out after a deliberate stop: shutting down on purpose, not crashing."""
        self._ramp(WHITE, 0.3, 0, 5.0, steps=20)
        self._write(None)

    def tick(self, now):
        """Called when no events arrive; fires the pending goodnight, then the idle warning."""
        if self.goodnight_pending:
            self.goodnight_pending = False
            self.goodnight()
            self.pulsed = False
            return
        if self.play != "paused" or self.paused_since is None:
            return
        warn_min = max(1, self.idle_min - 5)
        if now - self.paused_since >= warn_min * 60:
            self._warn()

    def on_event(self, event):
        kind = event["event"]
        fresh = False
        if kind == "station":
            self.kind_colour = self.colours.get(event["url"], WHITE)
        elif kind == "cast":
            self.kind_colour = WHITE
        elif kind == "stopped":
            self.play = kind
            self.paused_since = None
            self.kind_colour = None
            if self.pulsed:  # not right after boot: the snapshot `stopped` is not a goodbye
                self.goodnight_pending = True
        elif kind in ("playing", "paused"):
            if self.goodnight_pending:  # playback follows at once: a station switch, not a goodbye
                self.goodnight_pending = False
                self.stop_transient = True
            fresh = kind == "playing" and self.play == "stopped" and not self.stop_transient
            self.stop_transient = False  # consumed: only the `playing` right after the stop cares
            self.play = kind
            self.paused_since = time.monotonic() if kind == "paused" else None
            if kind == "paused" and self.kind_colour:
                self._echo(self.kind_colour)
        # station/cast while stopped wait for `playing`; title only pulses while playing
        if kind in ("station", "cast", "playing", "title") and self.play == "playing" and self.kind_colour:
            if fresh:
                self.sweep()
            self.pulse(self.kind_colour)

    def sweep(self):
        """Rainbow sweep when playback starts: one turn of the colour wheel."""
        for i in range(37):
            self._write(colorsys.hsv_to_rgb(i / 36, 1, 1))
            time.sleep(0.02)
        self._write(None)


def _pump(proc, lines):
    for line in proc.stdout:
        lines.put(line)
    lines.put(None)  # watch exited


def main():
    colours, idle_min = load_config()
    led = Led(colours, idle_min)
    lines = queue.Queue()
    while True:
        try:
            proc = subprocess.Popen(WATCH_CMD, stdout=subprocess.PIPE, text=True)
        except OSError as exc:
            print(f"watch failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(2)
            continue
        threading.Thread(target=_pump, args=(proc, lines), daemon=True).start()
        while True:
            try:
                # a pending goodnight only waits 2s for a follow-up event: a station switch
                # stops and plays again at once, a real stop stays quiet
                line = lines.get(timeout=2 if led.goodnight_pending else 60)
            except queue.Empty:
                led.tick(time.monotonic())  # no events: timers still run (goodnight, idle warning)
                continue
            if line is None:
                proc.wait()
                break
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("v") == EVENT_VERSION:
                led.on_event(event)
        print("watch exited, restarting in 2s", file=sys.stderr, flush=True)
        time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
