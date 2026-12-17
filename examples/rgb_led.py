#!/usr/bin/env python3
"""Example RGB LED front-end for mpd-ir-radio (gpiozero, common-cathode LED on GPIO 17/27/22).

Runs `mpd-ir-radio watch` and lights the LED from its event stream. The LED is
dark between pulses; each pulse shows that playback is still alive:
  station/cast -> pulse in the station colour (white for cast)
  playing      -> pulse when playback starts or resumes
  title        -> pulse again: one heartbeat per track
  paused/stopped -> off
"""
import colorsys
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
    """Station colours. A bad config falls back to white, not a crash loop."""
    try:
        station_list, _ = stations.load(STATIONS_FILE)
    except Exception as exc:  # any config problem: keep the LED working
        print(f"config not usable, using white: {exc}", file=sys.stderr, flush=True)
        return {}
    return {s["url"]: hex_to_rgb(s["color"]) for s in station_list}


class Led:
    def __init__(self, colours, device=None):
        self.colours = colours
        self.device = device if device is not None else RGBLED(**PINS)
        self.play = "stopped"
        self.kind_colour = None  # colour of what is loaded: station colour, WHITE for cast

    def _write(self, colour):
        if colour is None:
            self.device.off()
        else:
            self.device.color = colour

    def _ramp(self, colour, start, end, seconds, steps=10):
        for i in range(steps + 1):
            self._write(scale(colour, start + (end - start) * i / steps))
            time.sleep(seconds / steps)

    def pulse(self, colour):
        """Fade in, hold, fade out: one heartbeat for the track that just started."""
        self._ramp(colour, 0, 1, 0.8)
        time.sleep(1.0)
        self._ramp(colour, 1, 0, 0.6)
        self._write(None)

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
        # station/cast while stopped wait for `playing`; title only pulses while playing
        if kind in ("station", "cast", "playing", "title") and self.play == "playing" and self.kind_colour:
            self.pulse(self.kind_colour)

    def startup(self):
        """Rainbow sweep at boot: one turn of the colour wheel, then dark."""
        for i in range(37):
            self._write(colorsys.hsv_to_rgb(i / 36, 1, 1))
            time.sleep(0.02)
        self._write(None)


def main():
    led = Led(load_colours())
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
