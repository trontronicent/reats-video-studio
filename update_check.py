"""Is there a newer release on GitHub? Asked at most once a day in the background, and only while the user allows it.

The request carries nothing about the studio or its user. /releases/latest is no use here: it leaves out pre-releases."""
import json
import os
import re
import threading
import time
import urllib.request

import common as C
import drafts

API = "https://api.github.com/repos/trontronicent/reats-video-studio/releases?per_page=20"
PAGE = "https://github.com/trontronicent/reats-video-studio/releases"
FILE = os.path.join(C.HERE, "drafts", "update_check.json")
DAY = 86400
MAX_NOTES = 8000
LK = threading.Lock()
S = {"loaded": False, "checked": 0.0, "ok": True, "version": "", "notes": ""}


def number(v):
    """"v0.9.10" -> (0, 9, 10); None for anything that is not a plain version."""
    m = re.fullmatch(r"v?(\d{1,6}(?:\.\d{1,6}){0,3})", v.strip()) if isinstance(v, str) else None
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newest(releases):
    """(version, notes) of the highest published release, or ("", "")."""
    best = None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        n = number(r.get("tag_name"))
        if n and (best is None or n > best[0]):
            best = (n, str(r.get("body") or "")[:MAX_NOTES])
    return (".".join(map(str, best[0])), best[1]) if best else ("", "")


def allowed():
    """False in test copies (STUDIO_UPDATE_CHECK=0): they never ask, whatever the page says."""
    return C.CFG.get_str("STUDIO_UPDATE_CHECK", "1") != "0"


def enabled():
    return allowed() and drafts.prefs_get()["update_check"]


def _load():
    if S["loaded"]:
        return
    d = drafts._read(FILE)
    if isinstance(d, dict) and isinstance(d.get("checked"), (int, float)):
        S.update(checked=d["checked"], ok=bool(d.get("ok")), version=str(d.get("version") or ""), notes=str(d.get("notes") or ""))
    S["loaded"] = True


def _fetch():
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json", "User-Agent": "video-studio"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read(2 * 2 ** 20).decode("utf-8"))


def check(force=False):
    """Ask GitHub when a day has passed (or the user pressed the button). A failure waits a day as well."""
    if not allowed() or not (force or enabled()):
        return state()
    with LK:
        _load()
        now = time.time()
        if force or not 0 <= now - S["checked"] < DAY:
            S["checked"] = now
            try:
                version, notes = newest(_fetch())
                S.update(ok=True, version=version, notes=notes)
            except Exception as e:  # noqa: BLE001  (offline, rate limit, unexpected answer: never the user's problem)
                S["ok"] = False
                C.log("update check: no answer (%s)" % e)
            try:
                drafts._write(FILE, {k: S[k] for k in ("checked", "ok", "version", "notes")})
            except OSError as e:
                C.log("update check: result not stored (%s)" % e)
    return state()


NESTED = {"t": 0.0, "found": None}


def nested():
    """{"name", "version"} of a newer studio in a direct subfolder, or None: the archive holds a folder, so unpacking it here
    puts the new version one level too deep and the old one keeps running. Looked up every 30 s at most."""
    now = time.monotonic()
    if NESTED["t"] and now - NESTED["t"] < 30:
        return NESTED["found"]
    best, mine = None, number(C.VERSION)
    try:
        with os.scandir(C.HERE) as it:
            for e in it:
                try:                         # (installer/ has a server.py, an index.html and a VERSION of its own)
                    if not e.is_dir() or not all(os.path.isfile(os.path.join(e.path, *f)) for f in (("server.py",), ("editor.py",), ("static", "editor.js"))):
                        continue
                    with open(os.path.join(e.path, "VERSION"), encoding="utf-8-sig") as f:
                        v = f.read(40).strip()
                except (OSError, ValueError):
                    continue
                n = number(v)
                if n and mine and n > mine and (best is None or n > best[0]):
                    best = (n, {"name": e.name, "version": v})
    except OSError:
        pass
    NESTED.update(t=now, found=best and best[1])
    return NESTED["found"]


def available():
    """The newer version, or ""."""
    if not S["version"] or not allowed():
        return ""
    new, mine = number(S["version"]), number(C.VERSION)
    return S["version"] if new and mine and new > mine else ""


def badge():
    """available() for the page's dot: nothing while the user has switched the search off."""
    return available() if S["version"] and enabled() else ""


def state():
    v = available()
    return {"enabled": enabled(), "allowed": allowed(), "checked": S["checked"], "ok": S["ok"], "version": v,
            "notes": S["notes"] if v else "", "url": PAGE, "git": os.path.isdir(os.path.join(C.HERE, ".git"))}


def worker():
    with LK:
        _load()
    time.sleep(20)                       # the start has more important things to do
    while True:
        try:
            check()
        except Exception as e:  # noqa: BLE001
            C.log("update check failed: %s" % e)
        time.sleep(3600)
