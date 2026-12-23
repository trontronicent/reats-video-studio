"""Shared infrastructure for Reat's Video Studio: paths, ComfyUI process control,
resource sampling (VRAM / RAM / RSS / swap), RAM guard, progress events via ComfyUI's websocket.

Only one job (limit-test sweep OR create job) may own the ComfyUI server at a time (see BUSY).
"""
import asyncio, collections, glob, json, os, subprocess, threading, time, urllib.error, urllib.request, uuid

import psutil

import config as CFG
import platform_compat as PC

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
COMFY = CFG.get_str("COMFYUI_DIR", os.path.join(ROOT, "ComfyUI"))
PY = CFG.get_str("STUDIO_PYTHON", PC.venv_python(os.path.join(ROOT, "venv")))
OUT = os.path.realpath(CFG.get_str("STUDIO_OUTPUT_DIR", os.path.join(COMFY, "output")))
INP = os.path.realpath(os.path.join(COMFY, "input"))
RESULTS = os.path.join(HERE, "results")
STATIC = os.path.join(HERE, "static")
try:
    with open(os.path.join(HERE, "VERSION"), encoding="utf-8-sig") as _f:
        VERSION = _f.read().strip()          # raised only when the owner says so
except OSError:
    VERSION = ""                             # a missing label must not keep the studio from starting
G = 2 ** 30
NOWIN = PC.NOWIN
CLIENT_ID = uuid.uuid4().hex

LK = threading.RLock()
LOG = collections.deque(maxlen=500)
ERRORS = collections.deque(maxlen=40)
SAMPLES = collections.deque(maxlen=1500)   # dict per sample, see sampler()
# vram_total is a display placeholder until nvidia-smi answers (the UI divides by it); gpu_ok tells whether it is real
MON = {"vram_total": 24.0, "ram_total": psutil.virtual_memory().total / 2 ** 30, "gpu_ok": True, "gpu_error": ""}
SRV = {"proc": None, "port": CFG.get_int("COMFYUI_PORT", 8189), "args": CFG.get_str("COMFYUI_EXTRA_ARGS", ""), "startup_s": None, "since": None, "run_tag": "idle", "log_file": ""}
BUSY = {"owner": None}
WATCH = {"cur": None, "guard": 0.0}        # job dict receiving peak updates + RAM guard threshold (GiB)
WS = {"connected": False, "prompt_id": None, "node": None, "value": 0, "max": 0, "done": set(), "error": None,
      "stop": False, "thread": None, "events": 0, "outputs": {}}


class Msg(Exception):
    """User-facing message with a translation key. str() is the English text; the UI translates `key` with `params`."""
    def __init__(self, key, text="", hint_key="", hint_params=None, detail="", **params):
        self.key, self.params = key, params
        self.hint_key = hint_key or ""
        self.hint_params = hint_params or {}
        self.detail = detail or ""
        try:
            self.text = text.format(**params)
        except (KeyError, IndexError, ValueError):
            self.text = text
        super().__init__(self.text)


# FFmpeg guesses a file's format from its first bytes. Some valid files fool that guess: a 48 kHz WAV that opens with
# a loud tone is read as another format and fails with "End of file". Naming the format by the extension fixes it.
_AV_FORMAT = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".opus": "ogg", ".m4a": "mp4", ".aac": "aac"}


def av_open(path):
    """av.open for reading audio, with a second try that names the format when the guess fails."""
    import av
    try:
        return av.open(path)
    except (av.error.EOFError, av.error.InvalidDataError):
        fmt = _AV_FORMAT.get(os.path.splitext(str(path))[1].lower())
        if not fmt:
            raise
        try:
            return av.open(path, format=fmt)
        except av.error.FFmpegError:
            pass
        raise


def log(msg):
    with LK:
        LOG.append("%s  %s" % (time.strftime("%H:%M:%S"), msg))
    print(msg, flush=True)


WRITERS = {}                         # draft / project -> (window, number of its save) that wrote it last, in this run


def _by(by):
    if isinstance(by, list) and len(by) == 2 and isinstance(by[0], str) and isinstance(by[1], int):
        return by[0][:40], by[1]
    return None


def own_save(key, by):
    """True when the same window wrote `key` last: its newer save is no conflict, even with an old base revision (a
    window that closes while an earlier save is still under way)."""
    by, last = _by(by), WRITERS.get(key)
    return bool(by and last and by[0] == last[0] and by[1] > last[1])


def wrote(key, by=None):
    WRITERS[key] = _by(by)
    seen(key, by)


SEEN_LK = threading.Lock()
SEEN = {}                            # (draft / project, window) -> number of the newest save of that window we have


def seen(key, by):
    by = _by(by)
    if not by:
        return
    with SEEN_LK:                        # (projects and drafts hold different locks)
        SEEN.pop((key, by[0]), None)          # (to the end: the oldest go first)
        SEEN[(key, by[0])] = by[1]
        while len(SEEN) > 1000:
            del SEEN[next(iter(SEEN))]


def already_have(key, by):
    """True for the very save that came before. A closing window sends its last save and keeps it in the browser too, since it
    cannot know whether it arrived; the kept one is handed over later and must not undo what happened in between."""
    by = _by(by)
    return bool(by and by[1] == SEEN.get((key, by[0])))


def _active(j):
    return j["status"] in ("queued", "running")


def trim_jobs(jobs, keep):
    """Forget the oldest finished jobs beyond `keep` entries. Waiting and running ones always stay."""
    extra = len(jobs) - keep
    if extra > 0:
        old = [id(j) for j in jobs if not _active(j)][:extra]
        jobs[:] = [j for j in jobs if id(j) not in old]


def recent_jobs(jobs, n):
    """The last n jobs plus every older one that is still waiting or running, in order."""
    first = len(jobs) - n
    return [j for i, j in enumerate(jobs) if i >= first or _active(j)]


def touch(*paths):
    """Mark files that are reused (same content, same name) as used now: the cleanup goes by modification time."""
    for p in paths:
        try:
            if os.path.isfile(p):
                os.utime(p)
        except OSError:
            pass


def find_bin(name):
    """Locate ffmpeg/ffprobe via .env override, PATH, imageio-ffmpeg, or the usual install folders outside PATH."""
    import glob, shutil
    env_key = "FFMPEG_PATH" if name == "ffmpeg" else ("FFPROBE_PATH" if name == "ffprobe" else "")
    if env_key:
        cfg_bin = CFG.get_str(env_key, "")
        if cfg_bin and os.path.isfile(cfg_bin):
            return cfg_bin
    hit = shutil.which(name)
    if hit:
        return hit
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg
            p = imageio_ffmpeg.get_ffmpeg_exe()
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
    for pat in PC.ffmpeg_patterns(name):
        for p in glob.glob(pat, recursive=True):
            if os.path.isfile(p):
                return p
    return name


_FILTER_OPT = {}


def filter_script_opt(ffmpeg):
    """The option that reads a filter graph from a file. FFmpeg 7 and newer take "-/filter_complex"; 6.x and older
    (Ubuntu 24.04 and Debian 12 ship 6.1 and 5.1) only know -filter_complex_script. Git builds without a version
    number are taken as new."""
    opt = _FILTER_OPT.get(ffmpeg)
    if opt is None:
        import re
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=20, creationflags=NOWIN)
            m = re.search(r"version\s+n?(\d+)\.", r.stdout)
            opt = "-filter_complex_script" if m and int(m.group(1)) < 7 else "-/filter_complex"
        except (OSError, subprocess.SubprocessError):
            opt = "-/filter_complex"
        _FILTER_OPT[ffmpeg] = opt
    return opt


def record_error(source, info):
    """Store a structured error in the ring buffer for UI diagnostics."""
    with LK:
        ERRORS.append({
            "t": time.time(),
            "source": source,
            "key": info.get("key", "err.generic"),
            "params": info.get("params") or {},
            "text": info.get("text") or info.get("error") or "",
            "hint_key": info.get("hint_key", ""),
            "hint_params": info.get("hint_params") or {},
            "detail": (info.get("detail") or "")[:1200],
            "category": info.get("category", "unknown"),
        })


def classify_error(err, context=""):
    """Classify a raw exception or error string into a structured, actionable payload."""
    if isinstance(err, Msg):
        return {
            "key": err.key, "params": err.params, "text": err.text,
            "hint_key": err.hint_key, "hint_params": err.hint_params,
            "detail": err.detail, "category": "app",
        }
    raw = str(err or "").strip()
    low = raw.lower()
    if any(k in low for k in ("cuda out of memory", "outofmemoryerror", "cudnn_status_alloc_failed", "allocation on device", "cublas_status_alloc_failed")):
        return {
            "key": "err.vram_oom", "params": {}, "text": "GPU out of VRAM",
            "hint_key": "err.hint_vram_oom", "hint_params": {},
            "detail": raw[:1000], "category": "vram_oom",
        }
    if any(k in low for k in ("0xc0000005", "torch_cpu.dll", "defaultcpuallocator: not enough memory", "memoryerror", "not enough memory")):
        return {
            "key": "err.ram_oom", "params": {}, "text": "System RAM exhausted or native memory crash",
            "hint_key": "err.hint_ram_oom_image" if context == "image_gen" else "err.hint_ram_oom", "hint_params": {},
            "detail": raw[:1000], "category": "ram_oom",
        }
    # Linux: Triton (part of PyTorch) compiles a module on the first GPU run; "Python.h: No such file" is not a model
    if "failed to find c compiler" in low or "python.h" in low:
        return {
            "key": "err.build_tools", "params": {}, "text": "C compiler or Python headers missing",
            "hint_key": "err.hint_build_tools", "hint_params": {},
            "detail": raw[:1000], "category": "setup",
        }
    if any(k in low for k in ("filenotfounderror", "no such file", "model not found", "does not exist", "value_not_in_list")):
        return {
            "key": "err.model_missing", "params": {"m": raw[:220]}, "text": "Model or file missing: %s" % raw[:220],
            "hint_key": "err.hint_model_missing", "hint_params": {},
            "detail": raw[:1000], "category": "missing",
        }
    if any(k in low for k in ("connection refused", "actively refused", "winerror 10061", "remote disconnected", "connection aborted")):
        return {
            "key": "err.comfy_unreachable", "params": {}, "text": "ComfyUI server is unreachable",
            "hint_key": "err.hint_comfy_unreachable", "hint_params": {},
            "detail": raw[:1000], "category": "connection",
        }
    if "timed out" in low or "timeout" in low:
        return {
            "key": "err.conn_timeout", "params": {}, "text": "Request timed out",
            "hint_key": "err.hint_timeout", "hint_params": {},
            "detail": raw[:1000], "category": "timeout",
        }
    return {
        "key": "err.generic", "params": {"m": raw[:320] or "Unknown error"}, "text": raw[:320] or "Unknown error",
        "hint_key": "", "hint_params": {},
        "detail": raw[:1000] if len(raw) > 320 else "", "category": "unknown",
    }


# ---------------------------------------------------------------- ownership of the server
def acquire(owner):
    with LK:
        if BUSY["owner"] not in (None, owner):
            return False
        BUSY["owner"] = owner
        return True


def release(owner):
    with LK:
        if BUSY["owner"] == owner:
            BUSY["owner"] = None


# ---------------------------------------------------------------- probes
def gpu():
    try:
        res = subprocess.run(
            [PC.nvidia_smi(), "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, creationflags=NOWIN,
        )
        if res.returncode != 0 or not res.stdout.strip():
            raise RuntimeError((res.stderr or "nvidia-smi returned no data").strip())
        line = res.stdout.strip().splitlines()[0]
        o = line.split(",")
        MON["gpu_ok"], MON["gpu_error"] = True, ""
        return float(o[0]) / 1024.0, float(o[1]) / 1024.0, float(o[2])
    except Exception as e:
        MON["gpu_ok"], MON["gpu_error"] = False, str(e)[:160]
        return 0.0, MON.get("vram_total", 24.0), 0.0


def current_resources():
    """Return latest live VRAM/RAM snapshot (used by advisor and orchestration)."""
    with LK:
        s = dict(SAMPLES[-1]) if SAMPLES else None
        vt, rt = MON["vram_total"], MON["ram_total"]
    if s is None:
        v, vt, u = gpu()
        vm = psutil.virtual_memory()
        rt = vm.total / G
        s = {"t": time.time(), "vram": v, "util": u, "ram": (vm.total - vm.available) / G, "avail": vm.available / G,
             "rss": server_rss(), "swap": psutil.swap_memory().used / G}
    return {
        "vram_used": round(s["vram"], 2),
        "vram_total": round(vt, 2),
        "vram_free": round(max(0.0, vt - s["vram"]), 2),
        "ram_used": round(s["ram"], 2),
        "ram_total": round(rt, 2),
        "ram_avail": round(s["avail"], 2),
        "comfy_alive": server_alive(),
        "comfy_rss": round(s["rss"], 2),
        "gpu_util": round(s["util"], 1),
        "gpu_ok": MON["gpu_ok"],
    }


def server_alive():
    p = SRV["proc"]
    return p is not None and p.poll() is None


def server_rss():
    if not server_alive():
        return 0.0
    try:
        pr = psutil.Process(SRV["proc"].pid)
        return sum(x.memory_info().rss for x in [pr] + pr.children(recursive=True)) / G
    except Exception:
        return 0.0


def _parse_comfy_http_error(body_bytes, code):
    """Extract readable validation/node error message from a ComfyUI HTTP error response."""
    raw = (body_bytes or b"").decode("utf-8", errors="replace").strip()
    try:
        j = json.loads(raw)
    except Exception:
        return raw[:400] or ("HTTP %d" % code), raw[:1000]
    parts = []
    err = j.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or err.get("type") or ""
        det = err.get("details") or ""
        if msg:
            parts.append("%s (%s)" % (msg, det) if det else msg)
    elif isinstance(err, str) and err:
        parts.append(err)
    ne = j.get("node_errors")
    if isinstance(ne, dict):
        for nid, info in list(ne.items())[:3]:
            ctype = info.get("class_type", "node " + str(nid)) if isinstance(info, dict) else str(nid)
            errs = info.get("errors") if isinstance(info, dict) else []
            for e in (errs or [])[:2]:
                em = e.get("message", "")
                ed = e.get("details", "")
                parts.append("%s: %s%s" % (ctype, em, (": " + ed) if ed else ""))
    summary = "; ".join(parts) if parts else (raw[:400] or ("HTTP %d" % code))
    return summary, raw[:1000]


def api(path, data=None, timeout=10, port=None):
    base = "http://127.0.0.1:%d" % (port or SRV["port"])
    try:
        if data is None:
            with urllib.request.urlopen(base + path, timeout=timeout) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        req = urllib.request.Request(base + path, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        summary, detail = _parse_comfy_http_error(body, e.code)
        raise Msg(
            "err.comfy_http", "ComfyUI rejected request (HTTP {code}): {m}",
            hint_key="err.hint_comfy_http", detail=detail, code=e.code, m=summary,
        )
    except urllib.error.URLError as e:
        raise Msg(
            "err.comfy_unreachable", "ComfyUI server is unreachable",
            hint_key="err.hint_comfy_unreachable", detail=str(e.reason),
        )
    except TimeoutError as e:
        raise Msg(
            "err.conn_timeout", "Request to ComfyUI timed out",
            hint_key="err.hint_timeout", detail=str(e),
        )


def server_online():
    """True when the process is ours/alive AND answers HTTP (short timeout, see CLAUDE.md: closed ports are slow)."""
    if not server_alive():
        return False
    try:
        api("/system_stats", timeout=2)
        return True
    except Exception:
        return False


def interrupt():
    try:
        api("/interrupt", {})
    except Exception:
        pass


def sampler():
    """Always-on 0.5-1 s sampler; also feeds the running job's peak values and enforces the RAM guard."""
    while True:
        try:
            v, vt, u = gpu()
            vm = psutil.virtual_memory()
            s = {"t": time.time(), "vram": v, "util": u, "ram": (vm.total - vm.available) / G, "avail": vm.available / G,
                 "rss": server_rss(), "swap": psutil.swap_memory().used / G}
            with LK:
                SAMPLES.append(s)
                MON["vram_total"], MON["ram_total"] = vt, vm.total / G
                cur = WATCH["cur"]
                if cur and cur.get("active"):
                    cur["vram_peak"] = max(cur.get("vram_peak", 0), s["vram"])
                    cur["ram_peak"] = max(cur.get("ram_peak", 0), s["ram"])
                    cur["rss_peak"] = max(cur.get("rss_peak", 0), s["rss"])
                    cur["swap_peak"] = max(cur.get("swap_peak", 0), s["swap"])
                    cur["util_sum"] = cur.get("util_sum", 0) + s["util"]
                    cur["util_n"] = cur.get("util_n", 0) + 1
                    g = WATCH["guard"]
                    if g > 0 and s["avail"] < g and not cur.get("guard"):
                        cur["guard"] = True
                        cur["guard_t"] = time.time()
                        log("!! RAM guard: available %.2f GiB < %.2f GiB -> interrupt" % (s["avail"], g))
                        threading.Thread(target=interrupt, daemon=True).start()
        except Exception:
            pass
        time.sleep(0.5 if BUSY["owner"] else 1.0)


# ---------------------------------------------------------------- websocket progress (aiohttp from the ComfyUI venv)
def ws_reset(prompt_id):
    with LK:
        WS.update(prompt_id=prompt_id, node=None, value=0, max=0, error=None, outputs={})
        WS["done"] = set()


def _ws_handle(m):
    t, d = m.get("type"), m.get("data") or {}
    pid = d.get("prompt_id")
    if WS["prompt_id"] and pid and pid != WS["prompt_id"]:
        return
    WS["events"] += 1
    with LK:
        if t == "executing":
            if d.get("node") is not None:
                if WS["node"] not in (None, d["node"]):
                    WS["done"].add(WS["node"])
                WS["node"], WS["value"], WS["max"] = d["node"], 0, 0
        elif t == "progress":
            WS["value"], WS["max"] = d.get("value", 0), d.get("max", 0)
            if d.get("node") is not None:
                WS["node"] = d["node"]
        elif t == "executed":
            if d.get("node") is not None and d.get("output"):
                WS["outputs"][d["node"]] = d["output"]
        elif t == "execution_cached":
            WS["done"].update(d.get("nodes") or [])
        elif t == "execution_error":
            WS["error"] = "%s: %s" % (d.get("exception_type", ""), str(d.get("exception_message", ""))[:300])


async def _ws_main(port):
    import aiohttp
    async with aiohttp.ClientSession() as sess:
        while not WS["stop"] and server_alive() and SRV["port"] == port:
            try:
                async with sess.ws_connect("http://127.0.0.1:%d/ws?clientId=%s" % (port, CLIENT_ID), heartbeat=20) as ws:
                    WS["connected"] = True
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                _ws_handle(json.loads(msg.data))
                            except Exception:
                                pass
                        elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                            break
            except Exception:
                pass
            WS["connected"] = False
            await asyncio.sleep(2)


def start_ws(port):
    WS["stop"] = False
    t = threading.Thread(target=lambda: asyncio.run(_ws_main(port)), daemon=True)
    WS["thread"] = t
    t.start()


# ---------------------------------------------------------------- ComfyUI process control
def kill_tree(proc):
    try:
        pr = psutil.Process(proc.pid)
        for ch in pr.children(recursive=True):
            try:
                ch.kill()
            except Exception:
                pass
        pr.kill()
    except Exception:
        pass


def stop_server():
    WS["stop"] = True
    p = SRV["proc"]
    if p is not None:
        kill_tree(p)
        try:
            p.wait(timeout=20)
        except Exception:
            pass
    SRV.update(proc=None, startup_s=None, since=None)
    WS["connected"] = False


def _is_ours(p):
    """True for our ComfyUI. A venv python.exe is only a launcher on Windows: the listening child reports the *base*
    interpreter as exe(), so the venv path alone is not enough - its working directory is our ComfyUI folder."""
    try:
        if (p.exe() or "").lower().startswith(os.path.join(ROOT, "venv").lower()):
            return True
        return os.path.normcase(os.path.realpath(p.cwd())) == os.path.normcase(os.path.realpath(COMFY))
    except Exception:
        return False


def _listeners(port):
    """Listening sockets on port. Linux shows no pid for sockets of other users, those stay in the list (pid None)."""
    try:
        conns = psutil.net_connections(kind="tcp")
    except psutil.AccessDenied:            # not allowed to look: ComfyUI's own bind error will tell
        return []
    return [c for c in conns if c.laddr and c.laddr.port == port and c.status == "LISTEN"]


def free_port(port):
    """Kill a stale LTX server on the port and wait until it is gone; refuse to touch anything that is not ours."""
    t0 = time.time()
    while True:
        ls = _listeners(port)
        if not ls:
            return
        for c in ls:
            if not c.pid:                  # another user's program (Linux hides its pid)
                raise Msg("err.port_foreign", "Port {port} is used by a foreign process ({exe}) - choose another port", port=port, exe="?")
            p = psutil.Process(c.pid)
            if not _is_ours(p):
                raise Msg("err.port_foreign", "Port {port} is used by a foreign process ({exe}) - choose another port", port=port, exe=(p.exe() or "?"))
            log("stopping stale LTX server on port %d (pid %d)" % (port, c.pid))
            try:
                p.kill()
            except psutil.Error:
                pass
        if time.time() - t0 > 30:
            raise Msg("err.port_busy", "Port {port} does not become free", port=port)
        time.sleep(1)


def split_args(s):
    """Split COMFYUI_EXTRA_ARGS the way people type them on Windows: spaces separate, double or single quotes group
    (and are removed), backslashes stay literal. shlex.split would turn D:\\out into D:out."""
    out, cur, quote, has = [], [], None, False
    for ch in str(s or ""):
        if quote:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in "\"'":
            quote, has = ch, True
        elif ch.isspace():
            if cur or has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(ch)
    if cur or has:
        out.append("".join(cur))
    return out


def start_server(port, args=""):
    # a wrong or empty COMFYUI_DIR would only show up as "can't open file main.py" deep in the server log
    if not os.path.isfile(os.path.join(COMFY, "main.py")):
        raise Msg("err.comfy_not_found", "No ComfyUI found in {dir}", hint_key="err.hint_comfy_not_found", dir=COMFY)
    stop_server()
    SRV.update(port=int(port), args=args or "")
    free_port(int(port))
    extra = split_args(args)
    cmd = [PY, "main.py", "--port", str(int(port))] + extra
    # a custom STUDIO_OUTPUT_DIR must also be where ComfyUI writes, else finished videos are "not found"
    if os.path.normcase(OUT) != os.path.normcase(os.path.realpath(os.path.join(COMFY, "output"))) \
            and not any(a.startswith("--output-directory") for a in extra):
        os.makedirs(OUT, exist_ok=True)
        cmd += ["--output-directory", OUT]
    os.makedirs(RESULTS, exist_ok=True)
    log_path = os.path.join(RESULTS, "server_%s.log" % time.strftime("%Y%m%d_%H%M%S"))
    SRV["log_file"] = log_path
    t0 = time.time()
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8:replace"}
    with open(log_path, "a", encoding="utf-8", errors="replace") as lf:
        SRV["proc"] = subprocess.Popen(cmd, cwd=COMFY, env=env, stdout=lf, stderr=subprocess.STDOUT, creationflags=NOWIN)
    log("starting ComfyUI: %s" % " ".join(cmd[1:]))
    while True:
        if not server_alive():
            tail = tail_server_log(15)
            raise Msg("err.start_failed", "ComfyUI failed to start (see results/server_*.log)",
                      hint_key="err.hint_start_failed", detail=tail)
        try:
            api("/system_stats", timeout=3)
            break
        except Exception:
            if time.time() - t0 > 240:
                stop_server()                         # else it would come up later, unwatched and without live progress
                raise Msg("err.start_timeout", "ComfyUI start timeout", hint_key="err.hint_start_failed")
            time.sleep(1)
    SRV.update(startup_s=round(time.time() - t0, 1), since=time.time())
    log("ComfyUI ready after %.0f s" % (time.time() - t0))
    start_ws(int(port))
    time.sleep(3)


def tail_server_log(lines=20):
    """Return the last N lines of the active or most recent ComfyUI server log."""
    path = SRV.get("log_file")
    if not path or not os.path.isfile(path):
        logs = sorted(glob.glob(os.path.join(RESULTS, "server_*.log")))
        path = logs[-1] if logs else ""
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(collections.deque(f, maxlen=lines)).strip()
    except OSError:
        return ""


def free_comfy_vram(unload_models=True, free_memory=True):
    """Ask a running ComfyUI server to unload all models and release VRAM/RAM."""
    if not server_online():
        return False
    before = current_resources()
    try:
        api("/free", {"unload_models": bool(unload_models), "free_memory": bool(free_memory)}, timeout=15)
        time.sleep(1.5)
        after = current_resources()
        log("orchestration: ComfyUI /free -> VRAM %.1f -> %.1f GiB, RAM avail %.1f -> %.1f GiB"
            % (before["vram_used"], after["vram_used"], before["ram_avail"], after["ram_avail"]))
        return True
    except Exception as e:
        log("orchestration: ComfyUI /free failed: %s" % e)
        return False


def prepare_for_image_gen(min_ram_gb=10.0, min_vram_gb=8.0):
    """Orchestration hook before running Klein-4B: unload ComfyUI models, and stop ComfyUI if RAM/VRAM is still tight."""
    if not server_alive():
        return {"action": "none", "resources": current_resources()}
    log("orchestration: unloading ComfyUI models before image batch")
    free_comfy_vram(unload_models=True, free_memory=True)
    # Wait briefly for Windows / PyTorch allocator to return pages
    res = current_resources()
    for _ in range(6):
        if res["vram_free"] >= min_vram_gb and res["ram_avail"] >= min_ram_gb:
            return {"action": "freed", "resources": res}
        time.sleep(0.5)
        res = current_resources()
    # Still tight while ComfyUI is alive: stop ComfyUI cleanly so Klein-4B has full memory headroom
    log("orchestration: stopping ComfyUI to free memory for image batch (VRAM free %.1f GiB, RAM avail %.1f GiB)"
        % (res["vram_free"], res["ram_avail"]))
    stop_server()
    time.sleep(1.5)
    return {"action": "stopped_comfy", "resources": current_resources()}


def ensure_server(port, args=""):
    """Start ComfyUI if it is not running with the requested port/args. Returns True if (re)started."""
    if server_alive() and SRV["port"] == int(port) and (SRV["args"] or "") == (args or ""):
        return False
    start_server(port, args)
    return True


def baseline(n=6):
    vs, rs = [], []
    for _ in range(n):
        v, _t, _u = gpu()
        vm = psutil.virtual_memory()
        vs.append(v)
        rs.append((vm.total - vm.available) / G)
        time.sleep(0.5)
    return {"vram": round(sum(vs) / len(vs), 2), "ram": round(sum(rs) / len(rs), 1)}
