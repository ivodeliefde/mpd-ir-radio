"""Fake mpc for tests: keeps playback state in a JSON file (argv[1]).

Implements the subset mpd-ir-radio uses: status, current, add, clear, play,
pause, stop. Output format matches real mpc closely enough for the parser.
"""
import json
import sys

state_path = sys.argv[1]
args = sys.argv[2:]
with open(state_path) as f:
    st = json.load(f)


def save():
    with open(state_path, "w") as f:
        json.dump(st, f)


command = args[0] if args else ""
if command == "status":
    if st["state"] == "playing":
        print(f"{st['title'] or 'NAME - TITLE'}\n[playing] #1/1   0:01/0:00 (0%)")
    elif st["state"] == "paused":
        print(f"{st['title'] or 'NAME - TITLE'}\n[paused]  #1/1   0:01/0:00 (0%)")
    else:
        print("volume: n/a   repeat: off")
elif command == "playlist":
    print(st["file"])
elif command == "current":
    if st["state"] == "stopped":
        print("")
    elif "-f" in args:
        fmt = args[args.index("-f") + 1]
        print(st["file"] + "\t" + st["title"] if "%title%" in fmt else st["file"])
    else:
        print(st["title"] or st["file"])
elif command == "add":
    st["file"] = args[1]
elif command == "clear":
    st["file"] = ""
elif command == "play":
    if st["file"]:
        st["state"] = "playing"
elif command == "pause":
    if st["state"] == "playing":
        st["state"] = "paused"
elif command == "stop":
    st["state"] = "stopped"
else:
    print(f"fake_mpc: unsupported command {command}", file=sys.stderr)
    sys.exit(2)
save()
