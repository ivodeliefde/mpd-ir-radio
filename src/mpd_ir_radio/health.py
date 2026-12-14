"""Check that station URLs still stream."""
import http.client
import urllib.error
import urllib.request

from . import __version__

USER_AGENT = f"mpd-ir-radio/{__version__}"


def probe(url, timeout=5):
    """Return (status, detail). status is "ok", "warn" (answers, but with a web page) or "fail".

    Only checks that the server sends data. It doesn't decode audio.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(1024)
            kind = response.headers.get("Content-Type", "no content type")
            detail = f"HTTP {response.status}, {kind}"
    except urllib.error.HTTPError as exc:
        return "fail", f"HTTP {exc.code}"
    except urllib.error.URLError as exc:
        return "fail", str(exc.reason)
    except http.client.HTTPException as exc:
        return "fail", f"not an HTTP answer ({exc.__class__.__name__})"
    except (OSError, ValueError) as exc:
        return "fail", str(exc) or exc.__class__.__name__
    if not data:
        return "fail", f"{detail}, no data"
    if kind.startswith("text/html"):
        return "warn", f"{detail}: a web page, not a stream"
    return "ok", detail
