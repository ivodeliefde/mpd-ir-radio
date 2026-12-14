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
```

Every change is validated, backed up (the last 10 backups are kept), and written atomically. See `examples/stations.toml`.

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

## Daemon: idle timer and IR remote

```sh
mpd-ir-radio daemon
```

A CLI call can't wait 30 minutes, so the idle timer lives in the daemon. If playback stays paused for `idle_timeout_min` (default 30), the daemon stops it. The daemon also runs the IR remote, if `remote.toml` exists. Send SIGHUP to reload the station list without a restart.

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
ExecStart=/usr/bin/env mpd-ir-radio --stations /etc/ir-mpd.toml --remote /etc/mpd-ir-radio/remote.toml daemon
Restart=always
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Only one daemon should run at a time, or two processes will fight over the IR device.

## LEDs and other front-ends

This package doesn't drive LEDs. Build a front-end on top of `mpd-ir-radio watch`, which gives everything an LED wrapper needs: the station, cast and pause state, and title changes.

`examples/rgb_led.py` is a working example for an RGB LED on a Raspberry Pi (needs `gpiozero`, so create the venv with `--system-site-packages` or install it). Copy it to `/usr/local/bin/rgb_led.py` and install `examples/rgb-led.service` to run it next to the daemon. A station fades on in its `color`, cast playback shows white, pause turns the LED off and a title change gives a short white flash. If the station file can't be read, the LED falls back to white instead of crashing.

## Tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -t tests
```

The tests use a fake `mpc`, so they don't need an MPD server.

## Licence

MIT. See [LICENSE](LICENSE).
