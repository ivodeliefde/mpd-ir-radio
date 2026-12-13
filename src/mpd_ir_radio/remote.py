"""Optional IR remote: maps key codes from an evdev input device to player commands.

remote.toml example:

    device_name = "gpio_ir_recv"          # or device = "/dev/input/by-path/..."

    [buttons]
    "0x6D" = "next"
    "0x70" = "pause"

Needs the optional evdev dependency: pip install "mpd-ir-radio[remote]".
"""
import sys
import time
import tomllib

COMMANDS = {"next", "prev", "pause", "play", "toggle", "stop"}
DEBOUNCE = 0.3


def load(path):
    """Return (device_path, device_name, {scancode: command})."""
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    mapping = {}
    for key, command in cfg.get("buttons", {}).items():
        if command not in COMMANDS:
            raise ValueError(f"unknown command for {key}: {command} (use one of {sorted(COMMANDS)})")
        mapping[int(key, 0)] = command
    if not cfg.get("device") and not cfg.get("device_name"):
        raise ValueError("remote.toml needs device or device_name")
    return cfg.get("device"), cfg.get("device_name"), mapping


def _find_device(evdev, path, name):
    if path:
        try:
            return evdev.InputDevice(path)
        except OSError:
            pass
    for device_path in evdev.list_devices():
        try:
            device = evdev.InputDevice(device_path)
        except OSError:
            continue
        if name and device.name == name:
            return device
        device.close()
    return None


def dispatch(player, mapping, scancode):
    """Run the command mapped to a key code. Errors are logged, never raised."""
    command = mapping.get(scancode)
    if command is None:
        return False
    try:
        getattr(player, command)()
    except Exception as exc:  # one bad press must not stop the listener
        print(f"remote: {command} failed: {exc!r}", file=sys.stderr, flush=True)
    return True


def run(player, path):
    """Listen forever, dispatching mapped buttons to the player."""
    import evdev

    try:
        device_path, device_name, mapping = load(path)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"remote: config not usable: {exc}", file=sys.stderr, flush=True)
        return
    last_press = 0.0
    while True:
        device = _find_device(evdev, device_path, device_name)
        if device is None:
            print("remote: input device not found, retrying", file=sys.stderr, flush=True)
            time.sleep(2)
            continue
        print(f"remote: listening on {device.path}", file=sys.stderr, flush=True)
        try:
            for event in device.read_loop():
                if event.type != evdev.ecodes.EV_MSC or event.code != evdev.ecodes.MSC_SCAN:
                    continue
                if event.value not in mapping or time.time() - last_press < DEBOUNCE:
                    continue
                last_press = time.time()
                dispatch(player, mapping, event.value)
        except OSError as exc:
            print(f"remote: device error: {exc}, reopening", file=sys.stderr, flush=True)
        finally:
            device.close()
        time.sleep(2)
