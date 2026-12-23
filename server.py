"""Reat's Video Studio - local web UI for LTX-2.3 on ComfyUI.

Run with the ComfyUI venv python:  venv\\Scripts\\python.exe video_studio\\server.py   ->  http://127.0.0.1:8190
Tabs: Create (prompt ComfyUI with every LTX option, library) and Limit Tester (sweep until VRAM/RAM limits).
"""
import atexit, json, mimetypes, os, re, subprocess, threading, time, traceback, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import advisor
import audio_library
import backup
import build_info
import cleanup
import diag
import platform_compat as PC
import common as C
import create
import drafts
import editor
import editor_export
import editor_proxy
import editor_titles
import envedit
import video_import
import image_gen
import img_library
import lineage
import loop_detector
import music_import
import pose
import settings
import tester
import trash
import update_check

UI_PORT = C.CFG.get_int("STUDIO_PORT", 8190)
# JSON bodies: the largest is an audio data URL (drafts.save_audio_upload allows 100 MB, base64 makes that ~134 MB)
MAX_BODY = 160 * 2 ** 20
STARTING = {"on": False, "error": "", "error_key": "", "error_params": {}}


def status():
    s = C.SAMPLES[-1] if C.SAMPLES else None
    alive = C.server_alive()
    online = C.server_online() if alive else False           # asks ComfyUI (up to 2 s): not while holding the lock
    build = build_info.WATCH.status()                        # looks at the files on disk: not while holding the lock
    nested, newer = update_check.nested(), update_check.badge()
    with C.LK:
        return {
            "server": {"alive": alive, "online": online, "starting": STARTING["on"],
                       "error": STARTING["error"], "error_key": STARTING["error_key"], "error_params": STARTING["error_params"], "port": C.SRV["port"], "args": C.SRV["args"], "startup_s": C.SRV["startup_s"],
                       "since": C.SRV["since"], "ws": C.WS["connected"]},
            "busy": C.BUSY["owner"], "now": time.time(), "vram_total": C.MON["vram_total"], "ram_total": C.MON["ram_total"],
            "gpu_ok": C.MON["gpu_ok"], "gpu_error": C.MON["gpu_error"],
            "sample": ({k: round(v, 2) for k, v in s.items()} if s else None),
            "tester": tester.T["status"], "lib_rev": create.LIB["rev"], "img_lib_rev": img_library.STATE["rev"], "aud_lib_rev": audio_library.STATE["rev"],
            "errors_count": len(C.ERRORS), "version": C.VERSION,
            **build, "update": newer, "nested": nested,
            # the page checks file sizes before it uploads: past these limits the server answers and closes without
            # reading the body, which the browser only sees as a broken connection
            "upload_max": {"audio": audio_library.MAX_UPLOAD, "video": video_import.MAX_UPLOAD},
        }


def samples(n=600):
    with C.LK:
        return [[round(s["t"], 2), round(s["vram"], 2), round(s["ram"], 2), round(s["util"]), round(s["rss"], 2), round(s["swap"], 2), round(s["avail"], 2)]
                for s in list(C.SAMPLES)[-n:]]


def server_start(port, args):
    def go():
        STARTING.update(on=True, error="", error_key="", error_params={})
        try:
            if C.acquire("server"):
                try:
                    C.ensure_server(port, args)
                finally:
                    C.release("server")
            else:
                STARTING.update(error="ComfyUI is busy (%s)" % C.BUSY["owner"], error_key="err.comfy_busy", error_params={"owner": C.BUSY["owner"]})
        except Exception as e:
            STARTING.update(error=str(e), error_key=getattr(e, "key", ""), error_params=getattr(e, "params", {}))
            C.log("server start failed: %s" % e)
        finally:
            STARTING["on"] = False
    threading.Thread(target=go, daemon=True).start()


def server_stop():
    if C.BUSY["owner"] in ("tester", "create", "image"):
        raise C.Msg("err.comfy_busy_cancel", "GPU is busy ({owner}) - cancel first", owner=C.BUSY["owner"])
    C.stop_server()
    C.log("ComfyUI stopped")


def err_payload(e):
    info = C.classify_error(e, context="http")
    d = {"error": info["text"], "key": info["key"], "params": info["params"]}
    if info.get("hint_key"):
        d["hint_key"] = info["hint_key"]
        d["hint_params"] = info.get("hint_params") or {}
    if info.get("detail"):
        d["detail"] = info["detail"]
    return d


AUDIO_MIME = {".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac",
              ".wav": "audio/wav", ".mp3": "audio/mpeg"}       # Windows mimetypes reads the registry and gets some of these wrong


def trash_ids(v):
    """Trash entry ids from a request: a list of strings, else none (never a string, `in` would match substrings)."""
    return [i for i in v if isinstance(i, str)] if isinstance(v, list) else []


def safe_join(base, rel):
    f = os.path.realpath(os.path.join(base, urllib.parse.unquote(rel)))
    return f if (f == base or f.startswith(base + os.sep)) and os.path.isfile(f) else None


LOCAL_NAMES = ("127.0.0.1", "localhost", "::1")


def _hostname(netloc):
    """'localhost:8190' -> 'localhost', '[::1]:8190' -> '::1'; '' when it cannot be read."""
    try:
        return (urllib.parse.urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


def request_allowed(host, origin):
    """Only the studio's own pages may talk to it. The Host check stops DNS rebinding (a foreign name that resolves
    to 127.0.0.1), the Origin check stops other web pages from sending requests. Clients without these headers
    (scripts, tests) are not browsers and pass."""
    if host and _hostname(host) not in LOCAL_NAMES:
        return False
    if origin is None:
        return True
    o = urllib.parse.urlsplit(origin.strip())
    if o.scheme not in ("http", "https") or (o.hostname or "").lower() not in LOCAL_NAMES:
        return False                                  # also "null" (sandboxed frames, file:// pages)
    return not host or o.netloc.lower() == host.strip().lower()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def parse_request(self):
        if not super().parse_request():
            return False
        if request_allowed(self.headers.get("Host"), self.headers.get("Origin")):
            return True
        try:                                          # read a small body away: closing on unread data resets the socket
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 2 ** 20:
                self.rfile.read(n)
        except (ValueError, OSError):
            pass
        self.send_error(403, "Request from a foreign page or host refused")
        return False

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            self.close_connection = True

    def send_file(self, f, immutable=False, head_only=False):
        """Static/media file with Range support (needed for seeking in <video>)."""
        size = os.path.getsize(f)
        ctype = AUDIO_MIME.get(os.path.splitext(f)[1].lower()) or mimetypes.guess_type(f)[0] or "application/octet-stream"
        if f.endswith(".js"):
            ctype = "text/javascript; charset=utf-8"
        elif f.endswith(".svg"):
            ctype = "image/svg+xml"
        elif f.endswith(".html") or f.endswith(".css"):
            ctype += "; charset=utf-8"
        start, end, code = 0, max(0, size - 1), 200
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)) and size > 0:
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
            code = 206
        n = 0 if size == 0 else max(0, end - start + 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(n))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=3600" if immutable else "no-store")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if head_only or n == 0:
            return
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                left = n
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except Exception:
            self.close_connection = True

    def do_HEAD(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            if p == "/":
                self.send_file(os.path.join(C.STATIC, "index.html"), head_only=True)
            elif p.startswith("/static/"):
                f = safe_join(os.path.realpath(C.STATIC), p[8:])
                self.send_file(f, head_only=True) if f else self.send(404, b"")
            elif p.startswith("/out/"):
                f = safe_join(C.OUT, p[5:])
                self.send_file(f, head_only=True) if f else self.send(404, b"")
            elif p.startswith("/imglib/"):
                f = img_library.safe_file_path(urllib.parse.unquote(p[8:]))
                self.send_file(f, immutable=True, head_only=True)
            elif p.startswith("/imgthumb/"):
                f = img_library.safe_thumb_path(urllib.parse.unquote(p[10:]))
                self.send_file(f, immutable=True, head_only=True)
            elif p.startswith("/audlib/"):
                self.send_file(audio_library.safe_file_path(urllib.parse.unquote(p[8:])), immutable=True, head_only=True)
            elif p.startswith("/thumb/"):
                f = safe_join(os.path.realpath(create.THUMBS), p[7:])
                self.send_file(f, immutable=True, head_only=True) if f else self.send(404, b"")
            else:
                self.send(404, b"")
        except Exception:
            self.send(404, b"")

    def body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            raise C.Msg("err.bad_json", "Invalid Content-Length header")
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            raise C.Msg("err.body_too_big", "Request body is larger than {mb} MB", mb=MAX_BODY // 2 ** 20)
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            obj = json.loads(raw or b"{}")
        except ValueError as e:
            raise C.Msg("err.bad_json", "Invalid JSON request body", detail=str(e))
        if not isinstance(obj, dict):
            raise C.Msg("err.bad_json", "Request body must be a JSON object")
        return obj

    def _recv_to_file(self, dest, limit, too_big=("err.audio_lib_size", "Audio file is larger than {mb} MB")):
        """Stream a raw request body (Content-Length required) to `dest` in 1 MB chunks. Returns bytes written."""
        try:
            n = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            n = -1
        if n <= 0:
            self.close_connection = True
            raise C.Msg("err.upload_length", "Upload needs a Content-Length header")
        if n > limit:
            self.close_connection = True
            raise C.Msg(too_big[0], too_big[1], mb=limit // 2 ** 20)
        left = n
        try:
            with open(dest, "wb") as fh:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    fh.write(chunk)
                    left -= len(chunk)
        except Exception:
            self.close_connection = True
            audio_library._rm(dest)
            raise
        if left:
            self.close_connection = True
            audio_library._rm(dest)
            raise C.Msg("err.upload_incomplete", "Upload was interrupted")
        return n

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            if p == "/":
                self.send_file(os.path.join(C.STATIC, "index.html"))
            elif p == "/favicon.ico":
                self.send(204, b"", "image/x-icon")
            elif p.startswith("/static/"):
                f = safe_join(os.path.realpath(C.STATIC), p[8:])
                self.send_file(f) if f else self.send(404, {"error": "not found"})
            elif p == "/api/status":
                self.send(200, status())
            elif p == "/api/options":
                self.send(200, {"options": create.options(), "defaults": create.DEF})
            elif p == "/api/advisor":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self.send(200, advisor.recommend((q.get("aspect") or ["16:9"])[0], int((q.get("fps") or [24])[0])))
            elif p == "/api/images/options":
                self.send(200, image_gen.options())
            elif p == "/api/images/state":
                self.send(200, image_gen.state())
            elif p == "/api/editor/projects":
                self.send(200, {"items": editor.list_projects()})
            elif p == "/api/editor/project":
                self.send(200, editor.get((urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("id") or [""])[0]))
            elif p == "/api/video/import/state":
                self.send(200, video_import.state())
            elif p == "/api/editor/export/state":
                self.send(200, editor_export.state())
            elif p == "/api/editor/export/preview":
                f = editor_export.preview_file((urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("id") or [""])[0])
                self.send_file(f) if f else self.send(404, {"error": "not found"})
            elif p == "/api/music/list":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                g = lambda k, d="": (q.get(k) or [d])[0]
                self.send(200, music_import.listing(g("q"), editor._int(g("offset"), 0, 10 ** 6, 0), editor._int(g("limit"), 1, 100, 40), g("force") == "1"))
            elif p == "/api/music/file":
                f = music_import.file_path((urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("key") or [""])[0])
                self.send_file(f) if f else self.send(404, {"error": "not found"})
            elif p == "/api/editor/proxy/info":
                self.send(200, editor_proxy.info())
            elif p == "/api/editor/proxy/file":
                f = editor_proxy.file_path((urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("name") or [""])[0])
                self.send_file(f) if f else self.send(404, {"error": "not found"})
            elif p == "/api/editor/title.png":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                g = lambda k, d="": (q.get(k) or [d])[0]
                w, h = editor._int(g("w"), 64, 3840, 1280), editor._int(g("h"), 64, 3840, 704)
                png = editor_titles.png_bytes({"text": g("text"), "size": g("size", "12"), "color": g("color"), "pos": g("pos"), "box": g("box") == "1", "wrap": g("wrap") == "1"}, w, h)
                self.send(200, png, "image/png", {})
            elif p == "/api/audio_lib/library":
                self.send(200, audio_library.list_all())
            elif p == "/api/audio/peaks":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                arr, dur = audio_library.peaks((q.get("id") or [""])[0], int((q.get("n") or [2000])[0]), (q.get("kind") or ["audio"])[0])
                if (q.get("fmt") or [""])[0] == "json":
                    self.send(200, {"n": len(arr) // 2, "duration": dur, "peaks": arr.tolist()})
                else:
                    self.send(200, arr.tobytes(), "application/octet-stream")
            elif p in ("/api/grid", "/api/grid/onset"):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                kind = "video" if (q.get("kind") or [""])[0] == "video" else "audio"
                gid = (q.get("id") or [""])[0]
                if p == "/api/grid":
                    self.send(200, {"grid": audio_library.get_grid(kind, gid)})
                else:
                    vals, dur = audio_library.onset(kind, gid, int((q.get("n") or [8000])[0]))
                    self.send(200, {"n": len(vals), "duration": dur, "onset": vals})
            elif p == "/api/images/library":
                self.send(200, img_library.list_all())
            elif p == "/api/faceswap/status":
                self.send(200, image_gen._faceswap_status())
            elif p == "/api/errors":
                with C.LK:
                    self.send(200, {"errors": list(reversed(C.ERRORS))})
            elif p == "/api/create/state":
                with C.LK:
                    logs = list(C.LOG)[-60:]
                self.send(200, {**create.state(), "samples": samples(300), "log": logs})
            elif p == "/api/create/source":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self.send(200, create.source_info((q.get("id") or [""])[0]))
            elif p == "/api/lineage":
                self.send(200, lineage.graph())
            elif p == "/api/library":
                self.send(200, create.library())
            elif p == "/api/library/probe":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                self.send(200, {"ffprobe": create.probe_item((q.get("id") or [""])[0])})
            elif p == "/api/tester/state":
                with C.LK:
                    logs = list(C.LOG)[-120:]
                self.send(200, {**tester.state(), "samples": samples(600), "log": logs, "vram_total": C.MON["vram_total"],
                                "ram_total": C.MON["ram_total"], "now": time.time()})
            elif p == "/api/tester/runs":
                self.send(200, {"runs": tester.list_runs()})
            elif p == "/api/tester/export.csv":
                self.send(200, tester.csv_export(), "text/csv; charset=utf-8", {"Content-Disposition": "attachment; filename=ltx_limits.csv"})
            elif p == "/api/tester/export.json":
                self.send(200, tester.state(), "application/json", {"Content-Disposition": "attachment; filename=ltx_limits.json"})
            elif p.startswith("/out/"):
                f = safe_join(C.OUT, p[5:])
                self.send_file(f) if f else self.send(404, {"error": "not found"})
            elif p == "/api/settings":
                self.send(200, {"values": settings.current(), "schema": settings.schema(), "broken": settings.STATE["broken"],
                                "busy": cleanup.busy()})
            elif p == "/api/trash":
                self.send(200, trash.summary())
            elif p == "/api/settings/env":
                self.send(200, envedit.load())
            elif p == "/api/prefs":
                self.send(200, drafts.prefs_get())
            elif p == "/api/update":
                self.send(200, update_check.state())
            elif p == "/api/platform":                     # the page names the right launcher (install.bat or install.sh)
                self.send(200, {"os": "windows" if PC.IS_WIN else "linux", "launcher": PC.launcher("install")})
            elif p == "/api/ui_state":
                self.send(200, drafts.ui_state_get())
            elif p == "/api/diagnostics":                  # a download the user passes on, or not
                data, name = diag.build(status())
                self.send(200, data, "application/zip", {"Content-Disposition": 'attachment; filename="%s"' % name})
            elif p == "/api/draft":
                self.send(200, drafts.get())
            elif p == "/api/pose/library":
                self.send(200, pose.library())
            elif p == "/api/draft/history":
                self.send(200, {"items": drafts.history()})
            elif p == "/api/draft/named":
                self.send(200, {"items": drafts.named_list()})
            elif p.startswith("/img/"):
                f = drafts.img_path(urllib.parse.unquote(p[5:]))
                self.send_file(f, immutable=True)
            elif p.startswith("/aud/"):
                f = drafts.audio_path(urllib.parse.unquote(p[5:]))
                self.send_file(f, immutable=True)
            elif p.startswith("/imglib/"):
                f = img_library.safe_file_path(urllib.parse.unquote(p[8:]))
                self.send_file(f, immutable=True)
            elif p.startswith("/audlib/"):
                self.send_file(audio_library.safe_file_path(urllib.parse.unquote(p[8:])), immutable=True)
            elif p.startswith("/imgthumb/"):
                f = img_library.safe_thumb_path(urllib.parse.unquote(p[10:]))
                self.send_file(f, immutable=True)
            elif p.startswith("/libimg/"):
                f = safe_join(os.path.realpath(drafts.LIBIMG), p[8:])
                self.send_file(f, immutable=True) if f else self.send(404, {"error": "not found"})
            elif p.startswith("/input/"):
                f = safe_join(C.INP, p[7:])
                self.send_file(f) if f else self.send(404, {"error": "not found"})
            elif p.startswith("/thumb/"):
                f = safe_join(os.path.realpath(create.THUMBS), p[7:])
                self.send_file(f, immutable=True) if f else self.send(404, {"error": "not found"})
            else:
                self.send(404, {"error": "not found"})
        except C.Msg as e:
            self.send(404 if e.key in ("err.not_found", "err.image_missing", "err.audio_missing", "err.bad_audio") else 400, err_payload(e))
        except Exception as e:
            C.log("GET %s error: %s\n%s" % (p, e, traceback.format_exc()[-600:]))
            C.record_error("http", C.classify_error(e, "http"))
            self.send(500, err_payload(e))

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            if p == "/api/video/upload":             # raw body streamed to disk, then imported by a background job
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                tmp = video_import.tmp_path()
                try:
                    self._recv_to_file(tmp, video_import.MAX_UPLOAD, ("err.vu_size", "Video file is larger than {mb} MB"))
                except BaseException:
                    video_import._rm(tmp)
                    raise
                self.send(200, {"job": video_import.submit(tmp, (q.get("name") or ["video"])[0])})
                return
            if p == "/api/audio_lib/upload":         # raw body (no JSON / base64), streamed to disk
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                tmp = audio_library.upload_tmp_path()
                self._recv_to_file(tmp, audio_library.MAX_UPLOAD)
                self.send(200, {"item": audio_library.add_upload(tmp, (q.get("name") or ["audio"])[0], category=(q.get("category") or [""])[0])})
                return
            b = self.body()
            if p == "/api/advisor":
                self.send(200, advisor.recommend(b.get("aspect", "16:9"), int(b.get("fps", 24)), current=b.get("current")))
            elif p == "/api/editor/project/create":
                self.send(200, editor.create(b.get("name", ""), b.get("settings")))
            elif p == "/api/editor/project/save":
                self.send(200, editor.save(b.get("project"), b.get("base_rev"), bool(b.get("force")), b.get("by")))
            elif p == "/api/editor/project/rename":
                self.send(200, editor.rename(b["id"], b.get("name")))
            elif p == "/api/editor/project/duplicate":
                self.send(200, editor.duplicate(b["id"], b.get("name")))
            elif p == "/api/editor/project/delete":
                editor.delete(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/editor/a2v_source":
                self.send(200, editor_export.a2v_source(b.get("project"), b.get("range"), b.get("fps"), b.get("frames")))
            elif p == "/api/editor/playhead_source":
                self.send(200, editor_export.playhead_source(b.get("project"), b.get("frame"), b.get("fps"), b.get("frames"), bool(b.get("with_audio", True))))
            elif p == "/api/editor/export":
                self.send(200, editor_export.submit(b["id"], b.get("opts")))
            elif p == "/api/video/import/cancel":
                video_import.cancel(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/video/import/clear":
                video_import.clear_done()
                self.send(200, {"ok": True})
            elif p == "/api/music/import":
                self.send(200, music_import.import_items(b.get("keys")))
            elif p == "/api/editor/proxy":
                self.send(200, {"states": editor_proxy.ensure(b.get("ids"), b.get("h"), bool(b.get("retry")))})
            elif p == "/api/editor/proxy/clear":
                self.send(200, editor_proxy.clear())
            elif p == "/api/editor/export/cancel":
                editor_export.cancel(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/audio_lib/update":
                self.send(200, {"item": audio_library.update_item(b["id"], name=b.get("name"), category=b.get("category"), tags=b.get("tags"), rating=b.get("rating"), bpm=b.get("bpm"))})
            elif p == "/api/audio_lib/bulk":
                if b.get("action") == "delete":
                    n = audio_library.remove_many(b.get("ids") or [])
                else:
                    n = audio_library.bulk_update(b.get("ids") or [], category=b.get("category"), add_tags=b.get("add_tags"), rating=b.get("rating"))
                self.send(200, {"ok": True, "count": n})
            elif p == "/api/audio_lib/delete":
                self.send(200, {"ok": True, "count": audio_library.remove_many(b["ids"] if "ids" in b else [b["id"]])})
            elif p == "/api/audio_lib/extract":
                self.send(200, {"item": audio_library.extract_from_video(b["video_id"])})
            elif p == "/api/audio_lib/analyze":
                self.send(200, {"item": audio_library.analyze(b["id"], force=bool(b.get("force")))})
            elif p == "/api/grid/save":
                kind = "video" if b.get("kind") == "video" else "audio"
                self.send(200, {"grid": audio_library.set_grid(kind, b["id"], b.get("grid"))})
            elif p == "/api/grid/analyze":
                kind = "video" if b.get("kind") == "video" else "audio"
                self.send(200, {"grid": audio_library.analyze_grid(kind, b["id"], b.get("t0"), b.get("t1"))})
            elif p == "/api/audio_lib/import_drafts":
                self.send(200, audio_library.import_drafts())
            elif p == "/api/audio_lib/save_loop":
                self.send(200, {"item": audio_library.save_loop(b["file"], b["start"], b["length"], bpm=b.get("bpm"), name=b.get("name", ""))})
            elif p == "/api/images/submit":
                self.send(200, image_gen.submit(b))
            elif p == "/api/images/cancel":
                image_gen.cancel(b.get("id", "all"))
                self.send(200, {"ok": True})
            elif p == "/api/images/upload":
                self.send(200, {"item": img_library.add_upload(b.get("name"), b.get("data"), category=b.get("category", "characters"), tags=b.get("tags"), source=b.get("source", "upload"))})
            elif p == "/api/images/update":
                self.send(200, {"item": img_library.update_item(b["id"], name=b.get("name"), category=b.get("category"), tags=b.get("tags"), rating=b.get("rating"))})
            elif p == "/api/images/bulk":
                if b.get("action") == "delete":
                    n = img_library.remove_many(b.get("ids") or [])
                else:
                    n = img_library.bulk_update(b.get("ids") or [], category=b.get("category"), add_tags=b.get("add_tags"), rating=b.get("rating"))
                self.send(200, {"ok": True, "count": n})
            elif p == "/api/images/delete":
                if "ids" in b:
                    img_library.remove_many(b["ids"])
                else:
                    img_library.remove(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/images/categories/create":
                self.send(200, {"category": img_library.category_create(b.get("name"), b.get("color", "#8e877b"))})
            elif p == "/api/images/categories/rename":
                self.send(200, {"category": img_library.category_rename(b["id"], name=b.get("name"), color=b.get("color"))})
            elif p == "/api/images/categories/delete":
                img_library.category_delete(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/faceswap/detect":
                self.send(200, image_gen.faceswap_detect(b["id"], face_order=b.get("face_order", "largest")))
            elif p == "/api/faceswap/run":
                self.send(200, image_gen.faceswap_run(
                    b["target_id"], b.get("source_ids") or [],
                    faces_index=b.get("faces_index"),
                    face_order=b.get("face_order", "largest"),
                    model_name=b.get("model_name"),
                    face_restorer=b.get("face_restorer", "GFPGAN"),
                    restore_visibility=b.get("restore_visibility", 0.7),
                    codeformer_weight=b.get("codeformer_weight", 0.5),
                    upscaler=b.get("upscaler", "None"),
                    upscale_scale=b.get("upscale_scale", 1.0),
                    upscale_visibility=b.get("upscale_visibility", 0.5),
                    blend_visibility=b.get("blend_visibility", 1.0),
                    color_match=b.get("color_match", True),
                ))
            elif p == "/api/errors/clear":
                with C.LK:
                    C.ERRORS.clear()
                self.send(200, {"ok": True})
            elif p == "/api/server/free":
                if C.BUSY["owner"] in ("tester", "create", "image"):
                    raise C.Msg("err.comfy_busy_cancel", "GPU is busy ({owner}) - cancel first", owner=C.BUSY["owner"])
                ok = C.free_comfy_vram(unload_models=True, free_memory=True)
                self.send(200, {"ok": ok, "resources": C.current_resources()})
            elif p == "/api/tester/plan":
                ax = tester.make_axes(b)
                self.send(200, {"axes": ax, "runs": len(ax["outer"]) * len(ax["inner"])})
            elif p == "/api/tester/start":
                tester.start(b)
                self.send(200, {"ok": True})
            elif p == "/api/tester/stop":
                tester.stop()
                self.send(200, {"ok": True})
            elif p == "/api/tester/load":
                tester.load_run(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/tester/clear":
                tester.clear()
                self.send(200, {"ok": True})
            elif p == "/api/create/submit":
                self.send(200, create.submit(b))
            elif p == "/api/create/cancel":
                create.cancel(b.get("id", "all"))
                self.send(200, {"ok": True})
            elif p == "/api/create/move":
                create.move(b["id"], b.get("to", "up"))
                self.send(200, {"ok": True})
            elif p == "/api/create/check":
                prm, notes = create.normalize(b)
                self.send(200, {"frames": prm["frames"], "width": prm["width"], "height": prm["height"], "notes": notes,
                                "nodes": len(create.build_graph({**prm, "seed": 0})[0]),
                                "cont": {"new_frames": prm["new_frames"], "src_frames": prm["src_frames"], "overlap": prm["cont_overlap"], "fps": prm["fps"]} if prm["mode"] == "cont" else None})
            elif p == "/api/create/preview":
                self.send(200, create.submit_preview(b))
            elif p == "/api/pose/save":
                self.send(200, pose.lib_save(b.get("name"), b.get("doc")))
            elif p == "/api/pose/delete":
                pose.lib_delete(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/pose/parse":
                self.send(200, pose.parse_upload(b["file"]))
            elif p == "/api/pose/detect":
                self.send(200, create.submit_detect(b))
            elif p == "/api/pose/render":
                self.send(200, pose.render_data(b))
            elif p == "/api/create/upscale":
                self.send(200, create.submit_upscale(b))
            elif p == "/api/settings/preview":
                vals = b.get("values") if isinstance(b.get("values"), dict) else {}
                errs = settings.validate(vals)
                self.send(200, {"errors": errs, "preview": cleanup.summary([] if errs else cleanup.preview(vals)), "busy": cleanup.busy()})
            elif p == "/api/settings/save":
                code, payload = cleanup.save_settings(b)
                self.send(code, payload)
            elif p in ("/api/settings/env/preview", "/api/settings/env/save"):
                base, changes = b.get("base"), b.get("changes") or {}
                if not isinstance(changes, dict):
                    raise C.Msg("err.env_invalid", "Some values are not valid")
                fn = envedit.preview if p.endswith("/preview") else envedit.save
                self.send(200, fn(base if isinstance(base, str) else "", changes))
            elif p == "/api/settings/open_installer":
                name = PC.launcher("install")
                if not PC.has_desktop():
                    raise C.Msg("err.installer_no_desktop", "The studio runs without a desktop: start {launcher} yourself", launcher=name)
                if PC.IS_WIN:
                    subprocess.Popen(["cmd", "/c", "start", "", os.path.join(C.HERE, name)], cwd=C.HERE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                else:
                    cmd = PC.terminal_command(["bash", os.path.join(C.HERE, name)])
                    if not cmd:
                        raise C.Msg("err.installer_no_terminal", "No terminal program found: start {launcher} yourself", launcher=name)
                    subprocess.Popen(cmd, cwd=C.HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, **PC.detach_kwargs())
                self.send(200, {"ok": True})
            elif p == "/api/trash/restore":
                self.send(200, cleanup.restore(trash_ids(b.get("ids"))))
            elif p == "/api/trash/empty":                     # no "ids": everything; anything but a list: nothing
                self.send(200, {"deleted": trash.empty(None if "ids" not in b else trash_ids(b["ids"]))})
            elif p == "/api/prefs":
                self.send(200, drafts.prefs_set(b))
            elif p == "/api/update/check":
                self.send(200, update_check.check(force=True))
            elif p == "/api/ui_state":
                self.send(200, drafts.ui_state_set(b))
            elif p == "/api/draft":
                self.send(200, drafts.put(b.get("data"), b.get("base_rev"), bool(b.get("force")), b.get("by"), bool(b.get("closing"))))
            elif p == "/api/draft/history/load":
                self.send(200, {"data": drafts.history_get(b["id"])})
            elif p == "/api/draft/history/delete":
                drafts.history_delete(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/draft/snapshot":
                self.send(200, {"id": drafts.snapshot(b.get("data") or {}, b.get("label") or "manual")})
            elif p == "/api/draft/named/save":
                self.send(200, {"id": drafts.named_save(b.get("name"), b.get("data") or {}, b.get("id"))})
            elif p == "/api/draft/named/load":
                self.send(200, {"data": drafts.named_get(b["id"])})
            elif p == "/api/draft/named/delete":
                drafts.named_delete(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/draft/named/rename":
                drafts.named_rename(b["id"], b.get("name"))
                self.send(200, {"ok": True})
            elif p == "/api/image/info":
                self.send(200, drafts.image_info(b["file"]))
            elif p == "/api/upload":
                self.send(200, drafts.save_upload(b.get("name"), b.get("data")))
            elif p == "/api/audio/info":
                self.send(200, drafts.audio_info(b["file"]))
            elif p == "/api/video/last_frame":
                self.send(200, create.extract_last_frame(b["id"], b.get("frame")))
            elif p == "/api/audio/extract-loops":
                f = drafts.audio_path(b["file"])
                res = loop_detector.detect_file(f, float(b.get("max_seconds") or 8.0), int(b.get("fps") or 24), int(b.get("top_n") or 12))
                if b.get("export") and res["loops"]:
                    res = dict(res, exported=loop_detector.export_loops(f, res["loops"], os.path.join(drafts.AUD, "loops")))
                self.send(200, res)
            elif p == "/api/upload_audio":
                self.send(200, drafts.save_audio_upload(b.get("name"), b.get("data")))
            elif p == "/api/library/delete":
                if "ids" in b:
                    create.lib_remove_many(b["ids"])
                else:
                    create.lib_remove(b["id"])
                self.send(200, {"ok": True})
            elif p == "/api/library/rate":
                create.lib_rate(b["id"], b.get("rating", 0))
                self.send(200, {"ok": True})
            elif p == "/api/library/rename":
                self.send(200, {"title": create.lib_rename(b["id"], b.get("title"))})
            elif p == "/api/library/update":
                self.send(200, create.lib_update(b["id"], b.get("title"), b.get("category"), b.get("tags")))
            elif p == "/api/library/bulk":
                self.send(200, create.lib_bulk(b.get("ids") or [], b.get("action"), b.get("category"), b.get("tags"), b.get("rating")))
            elif p == "/api/server/start":
                server_start(int(b.get("port") or C.CFG.get_int("COMFYUI_PORT", 8189)), b.get("args", ""))
                self.send(200, {"ok": True})
            elif p == "/api/server/stop":
                server_stop()
                self.send(200, {"ok": True})
            else:
                self.send(404, {"error": "not found"})
        except KeyError as e:
            self.send(400, err_payload(C.Msg("err.bad_request", "Missing field: {k}", k=str(e))))
        except C.Msg as e:
            self.send(400, err_payload(e))
        except Exception as e:
            C.log("POST %s error: %s\n%s" % (p, e, traceback.format_exc()[-600:]))
            C.record_error("http", C.classify_error(e, "http"))
            self.send(500, err_payload(e))


class Server(ThreadingHTTPServer):
    # HTTPServer sets SO_REUSEADDR, which on Windows lets a second studio bind the same port: both then answer requests,
    # and the stale one overwrites library.json with its old list on the next write. Without it the second start fails.
    # On Linux SO_REUSEADDR never allows a second listener, it only avoids "address in use" for a minute after a restart.
    allow_reuse_address = PC.reuse_address()


if __name__ == "__main__":
    srv = Server(("127.0.0.1", UI_PORT), H)            # bind first: a second instance stops here, before its workers run
    atexit.register(C.stop_server)
    PC.exit_on_term_signals()                          # Linux: kill/closing the terminal must still stop ComfyUI
    backup.before_update(C.VERSION)                    # before anything below converts, cleans up or writes
    tester.restore_latest()
    img_library.load()
    threading.Thread(target=drafts.gc, daemon=True).start()
    threading.Thread(target=C.sampler, daemon=True).start()
    threading.Thread(target=create.worker, daemon=True).start()
    threading.Thread(target=image_gen.worker, daemon=True).start()
    threading.Thread(target=create.idle_watch, daemon=True).start()
    threading.Thread(target=editor_export.worker, daemon=True).start()
    threading.Thread(target=editor_proxy.worker, daemon=True).start()
    threading.Thread(target=video_import.worker, daemon=True).start()
    threading.Thread(target=update_check.worker, daemon=True).start()
    print("Reat's Video Studio %s: http://127.0.0.1:%d" % (C.VERSION, UI_PORT), flush=True)
    srv.serve_forever()
