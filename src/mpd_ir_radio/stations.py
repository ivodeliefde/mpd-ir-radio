"""Station list stored as TOML: [timing] plus one [[stations]] block per station."""
import glob
import json
import os
import re
import shutil
import tempfile
import tomllib
from datetime import datetime

COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
KEEP_BACKUPS = 10
DEFAULT_TIMING = {"idle_timeout_min": 30, "idle_level": 0.35}


class StationError(Exception):
    pass


def load(path):
    """Return (stations, timing). A missing file is an empty list."""
    try:
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
    except FileNotFoundError:
        return [], dict(DEFAULT_TIMING)
    timing = {**DEFAULT_TIMING, **cfg.get("timing", {})}
    stations_list = cfg.get("stations", [])
    validate(stations_list)
    return stations_list, timing


def validate(stations):
    seen = set()
    for s in stations:
        name = s.get("name", "").strip()
        if not name:
            raise StationError("station without a name")
        if name.lower() in seen:
            raise StationError(f"duplicate name: {name}")
        seen.add(name.lower())
        if not re.match(r"^https?://", s.get("url", "")):
            raise StationError(f"bad URL for {name}: {s.get('url')}")
        if not COLOR_RE.match(s.get("color", "")):
            raise StationError(f"bad colour for {name}: {s.get('color')}")


def render(stations, timing):
    def q(value):
        return json.dumps(value, ensure_ascii=False)
    lines = [
        "# Station list for mpd-ir-radio. Written by the tool; comments are not kept.",
        "",
        "[timing]",
        f"idle_timeout_min = {int(timing['idle_timeout_min'])}",
        f"idle_level = {float(timing['idle_level'])}",
    ]
    for s in stations:
        lines += ["", "[[stations]]", f"name = {q(s['name'])}",
                  f"url = {q(s['url'])}", f"color = {q(s['color'])}"]
    return "\n".join(lines) + "\n"


def index_of_url(stations, url):
    return next((i for i, s in enumerate(stations) if s["url"] == url), None)


def backup(path):
    dest = f"{path}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    shutil.copy2(path, dest)
    for old in sorted(glob.glob(f"{path}.bak-*"))[:-KEEP_BACKUPS]:
        os.remove(old)
    return dest


def save(path, stations, timing):
    """Validate, back up the old file, then replace it atomically."""
    validate(stations)
    text = render(stations, timing)
    tomllib.loads(text)
    write_atomic(path, text)


def write_atomic(path, text, keep_backup=True):
    """Write text to path through a temp file and rename, so readers never see half a file."""
    try:
        _write_atomic(path, text, keep_backup)
    except PermissionError as exc:  # name the file the user asked for, not a temp or backup file
        raise PermissionError(exc.errno, exc.strerror, path) from None


def _write_atomic(path, text, keep_backup):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    if keep_backup and os.path.exists(path):
        backup(path)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".{os.path.basename(path)}-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def find(stations, target):
    """Index of a station by 1-based number or by name (case-insensitive)."""
    if target.isdigit():
        index = int(target) - 1
        if not 0 <= index < len(stations):
            raise StationError(f"no station number {target}")
        return index
    for i, s in enumerate(stations):
        if s["name"].lower() == target.lower():
            return i
    raise StationError(f"no station named {target}")
