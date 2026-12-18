# mpd-ir-radio

Radio control for [MPD](https://www.musicpd.org/): a station list you manage from the command line, playback commands, a JSON event stream for other programs (LEDs, Home Assistant, scripts), and an optional infrared remote.

It works with any MPD server you can reach through `mpc`. Nothing here depends on specific hardware. The IR remote is optional.

## Requirements

- Python 3.11 or newer
- `mpc` (the MPD command-line client), with access to your MPD server
- Optional, for the IR remote: `evdev` (`pip install "mpd-ir-radio[remote]"`) and a Linux input device

## Install

```sh
pip install .            # or: pip install ".[remote]" for the IR remote
```

## Stations

Stations live in `~/.config/mpd-ir-radio/stations.toml` (override with `--stations`). Manage them with the CLI:

```sh
mpd-ir-radio list
mpd-ir-radio add "Example FM" https://example.com/stream.mp3 "#E2007A"
mpd-ir-radio add "Other" https://example.org/live --at 1     # insert at position 1
mpd-ir-radio move 3 1                                        # reorder
mpd-ir-radio remove "Other"                                  # by name or number
mpd-ir-radio search "jazz"                                   # find stream URLs (Radio Browser)
mpd-ir-radio check                                           # which station URLs still stream
```

Every change is validated, backed up (the last 10 backups are kept), and written atomically. See `examples/stations.toml`.

`check` connects to every station for up to 5 seconds and prints `ok`, `warn` (the server answers with a web page instead of a stream) or `fail` with the reason. It exits with 1 if any station failed. It doesn't decode audio, so a server that sends data that isn't audio still counts as `ok`.

`search` uses the [Radio Browser](https://www.radio-browser.info/) community database. Its results are not checked for licensing, so use streams you are allowed to listen to.

## Playback

```sh
mpd-ir-radio play "Example FM"   # or a number; no argument resumes
mpd-ir-radio next                # next station; resumes if paused
mpd-ir-radio prev
mpd-ir-radio toggle              # pause or resume
mpd-ir-radio pause
mpd-ir-radio stop                # stops; the station stays queued, so play resumes it
mpd-ir-radio status
```

Anything that plays through MPD (for example a cast from another app) still works with these commands. It just isn't a station from the list.

## Schedules and sleep timer

The daemon runs schedules, so it must be running. Each schedule has its own number and does one thing: `play` (resume, or switch to a station) or `stop`.

```sh
mpd-ir-radio schedule add 1 "30 6 * * mon-fri" play "Example FM"   # weekday alarm
mpd-ir-radio schedule add 2 17:00 play                             # every day, resume
mpd-ir-radio schedule add 3 "0 23 * * *" stop
mpd-ir-radio schedule list                                         # with the next run time
mpd-ir-radio schedule remove 2
```

The time is `HH:MM` for every day, or the five cron fields `MIN HOUR DAY MONTH WEEKDAY` in local time. Fields take `*`, numbers, ranges (`1-5`), lists (`1,3`), steps (`*/15`) and names (`mon-fri`, `sat,sun`, `jan`). As in cron, if both DAY and WEEKDAY are set, either one matching is enough. Adding a schedule with an existing number replaces it.

A `play` with a station that is already playing does nothing, so there's no interruption. If the station has been removed from the list since, the schedule resumes playback instead. The daemon picks up changes to the schedule file by itself. A schedule that falls in a time when the daemon isn't running is skipped, not caught up later.

```sh
mpd-ir-radio sleep 30      # stop in 30 minutes; also 90m, 2h, 1h30
mpd-ir-radio sleep         # show when it stops
mpd-ir-radio sleep off
```

Schedules live in `~/.config/mpd-ir-radio/schedule.toml` (override with `--schedule`); the sleep timer is the file `sleep-until` in the same folder. See `examples/schedule.toml`.

On a machine without a real-time clock, such as a Raspberry Pi, the time is only right once it has synced over the network. A schedule that is due before then can be missed.

## Event stream

```sh
mpd-ir-radio watch
```

Prints one JSON object per line. A snapshot comes first, then changes as they happen.

```json
{"v": 1, "event": "station", "index": 0, "name": "Example FM", "url": "https://example.com/stream.mp3"}
{"v": 1, "event": "playing"}
{"v": 1, "event": "title", "url": "https://example.com/stream.mp3", "title": "Artist - Song"}
{"v": 1, "event": "paused"}
{"v": 1, "event": "cast", "url": "http://192.0.2.10/track.flac", "title": "Cast track"}
{"v": 1, "event": "stopped"}
```

| Event | Fields | Meaning |
|---|---|---|
| `station` | `index`, `name`, `url` | A station from the list started playing |
| `cast` | `url`, `title` | Something else is playing |
| `playing`, `paused`, `stopped` | none | Play state changed |
| `title` | `url`, `title` | Track title changed on the same URL |

`v` is the schema version. It only changes when a field is removed or changes meaning; new events and new fields can be added. Consumers should ignore events they don't know.

## Daemon: idle timer, schedules and IR remote

```sh
mpd-ir-radio daemon
```

A CLI call can't wait 30 minutes, so the idle timer lives in the daemon. If playback stays paused for `idle_timeout_min` (default 30), the daemon stops it. The daemon also runs the schedules and the sleep timer, and the IR remote if `remote.toml` exists. Send SIGHUP to reload the station list without a restart.

The daemon is the only process that reads the IR input device. Other programs should read the `watch` stream, not the device.

## IR remote (optional)

Copy `examples/remote.toml` to `~/.config/mpd-ir-radio/remote.toml`:

```toml
device_name = "gpio_ir_recv"

[buttons]
"0x6D" = "next"
"0x70" = "pause"
```

Commands: `next`, `prev`, `pause`, `play`, `toggle`, `stop`. The scancodes depend on your remote. Read them from the input device with `evtest`, or from `MSC_SCAN` events. Holding a button usually sends only one code, so long presses can't be detected.

## Running as a service

Run the daemon under systemd so it starts with the machine:

```ini
[Unit]
Description=mpd-ir-radio daemon
After=mpd.service
Wants=mpd.service

[Service]
ExecStart=/usr/bin/env mpd-ir-radio --stations /etc/ir-mpd.toml --remote /etc/mpd-ir-radio/remote.toml --schedule /etc/mpd-ir-radio/schedule.toml daemon
Restart=always
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Only one daemon should run at a time, or two processes will fight over the IR device.

## LEDs and other front-ends

This package doesn't drive LEDs. Build a front-end on top of `mpd-ir-radio watch`, which gives everything an LED wrapper needs: the station, cast and pause state, and title changes.

`examples/rgb_led.py` is a working example for an RGB LED on a Raspberry Pi (needs `gpiozero`, so create the venv with `--system-site-packages` or install it). Copy it to `/usr/local/bin/rgb_led.py` and install `examples/rgb-led.service` to run it next to the daemon. The LED is dark between pulses: a station pulses on in its `color` (cast pulses white), and every track title change pulses again, so each pulse shows playback is still alive. A rainbow sweep plays when playback starts fresh; pausing gets a soft half-brightness blip; while paused it blinks amber every minute during the last five minutes before the daemon's idle stop; a stop ends with a slow goodnight fade (unless the stop was just the pause inside a station switch); between 23:00 and 07:00 all pulses run dimmed. If the station file can't be read, the LED falls back to white instead of crashing.

## Tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -t tests
```

The tests use a fake `mpc`, so they don't need an MPD server.

## Licence

MIT. See [LICENSE](LICENSE).
