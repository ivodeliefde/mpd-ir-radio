#!/usr/bin/env python3
"""Example RGB LED front-end for mpd-ir-radio (gpiozero, common-cathode LED on GPIO 17/27/22).

Runs `mpd-ir-radio watch` and lights the LED from its event stream:
  station  -> fade on in the station colour, hold 1 s, settle to idle level
  cast     -> fade on in white, same pattern
  paused   -> off
  stopped  -> fade off
  title    -> brief white flash over the current colour
"""
import json
import subprocess
import sys
import time

from gpiozero import RGBLED

from mpd_ir_radio import stations

STATIONS_FILE = "/etc/ir-mpd.toml"
WATCH_CMD = [sys.executable, "-m", "mpd_ir_radio", "--stations", STATIONS_FILE, "watch"]
PINS = {"red": 17, "green": 27, "blue": 22}
WHITE = (1, 1, 1)
EVENT_VERSION = 1


def hex_to_rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def scale(color, level):
    return tuple(c * level for c in color)


def load_colours():
    """Station colours and idle level. A bad config falls back to white, not a crash loop."""
    try:
        station_list, timing = stations.load(STATIONS_FILE)
    except Exception as exc:  # any config problem: keep the LED working
        print(f"config not usable, using white: {exc}", file=sys.stderr, flush=True)
        return {}, 0.35
    colours = {s["url"]: hex_to_rgb(s["color"]) for s in station_list}
    return colours, timing["idle_level"]


class Led:
    def __init__(self, colours, idle_level, device=None):
        self.colours = colours
        self.idle = idle_level
        self.device = device if device is not None else RGBLED(**PINS)
        self.play = "stopped"
        self.kind_colour = None  # colour of what is loaded: station colour, WHITE for cast
        self.shown = None  # colour currently lit at idle level, None when off
        self.level_colour = None  # colour last written to the device, for fades

    def _write(self, colour):
        if colour is None:
            self.device.off()
        else:
            self.device.color = colour

    def _hold(self, colour, level):
        self.level_colour = colour
        self._write(scale(colour, level))

    def _ramp(self, colour, start, end, seconds, steps=10):
        for i in range(steps + 1):
            self._write(scale(colour, start + (end - start) * i / steps))
            time.sleep(seconds / steps)

    def _fade_in(self, colour):
        self._ramp(colour, 0, 1, 0.8)
        self._hold(colour, 1)
        time.sleep(1.0)
        self._ramp(colour, 1, self.idle, 0.6)
        self._hold(colour, self.idle)

    def _fade_out(self, colour):
        self._ramp(colour, self.idle, 0, 0.6)
        self._write(None)
        self.level_colour = None

    def _flash(self):
        base = self.level_colour
        self._write(WHITE)
        time.sleep(0.25)
        self._hold(base, self.idle)

    def sync(self):
        wanted = self.kind_colour if self.play == "playing" else None
        if wanted == self.shown:
            return
        if wanted is None:
            if self.shown is not None:
                self._fade_out(self.shown)
        else:
            self._fade_in(wanted)
        self.shown = wanted

    def on_event(self, event):
        kind = event["event"]
        if kind == "station":
            self.kind_colour = self.colours.get(event["url"], WHITE)
        elif kind == "cast":
            self.kind_colour = WHITE
        elif kind in ("playing", "paused", "stopped"):
            self.play = kind
            if kind == "stopped":
                self.kind_colour = None
        elif kind == "title":
            if self.shown is not None:
                self._flash()
            return
        self.sync()

    def startup(self):
        self._write(WHITE)
        time.sleep(0.15)
        self._write(None)


def main():
    colours, idle_level = load_colours()
    led = Led(colours, idle_level)
    led.startup()
    while True:
        try:
            proc = subprocess.Popen(WATCH_CMD, stdout=subprocess.PIPE, text=True)
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("v") == EVENT_VERSION:
                    led.on_event(event)
            proc.wait()
        except OSError as exc:
            print(f"watch failed: {exc}", file=sys.stderr, flush=True)
        print("watch exited, restarting in 2s", file=sys.stderr, flush=True)
        time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
