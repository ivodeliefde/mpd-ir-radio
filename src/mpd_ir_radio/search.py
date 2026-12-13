"""Search the Radio Browser community directory for stream URLs."""
import json
import urllib.parse
import urllib.request

API = "https://de1.api.radio-browser.info/json/stations/search"
USER_AGENT = "mpd-ir-radio/0.1"


def search(text, limit=10, timeout=15):
    """Return up to `limit` working stations as dicts with name, url, codec, bitrate."""
    query = urllib.parse.urlencode({"name": text, "limit": limit, "hidebroken": "true",
                                    "order": "clickcount", "reverse": "true"})
    request = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        results = json.load(response)
    return [
        {"name": r["name"], "url": r["url_resolved"],
         "codec": r.get("codec", ""), "bitrate": r.get("bitrate", 0)}
        for r in results if r.get("url_resolved")
    ]
