"""Limit tester: sweeps resolution / duration upwards until a stop rule hits (error, OOM, RAM guard, soft limits)."""
import csv, datetime, glob, io, json, os, re, threading, time

import common as C
import config as CFG
import modelpaths
from common import LK, log

T = {
    "status": "idle", "cfg": None, "axes": None, "steps": [], "cur": None, "base": None, "t_start": None,
    "stop": False, "run_id": None, "note": None,
}

CK = "ltx-2.3-22b-distilled-fp8.safetensors"
TE = "gemma_3_12B_it_fp8_scaled.safetensors"
SIGMAS = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
NEG = "blurry, low quality, distorted, cartoon, silence, out of sync audio"


def text_encoder():
    """The default Gemma encoder, or another Gemma quantization when only that one is installed."""
    have = modelpaths.gemma_encoders(C.COMFY, CFG.get_model_search_paths())
    return TE if TE in have or not have else have[0]


# ---------------------------------------------------------------- plan
def snap32(x):
    return max(64, int(round(float(x) / 32.0)) * 32)


def frames_for(sec, fps):
    n = max(1, int(round(sec * fps / 8.0)))
    return 8 * n + 1


def parse_res(txt, orient="as_entered"):
    """Resolutions from free text. orient: as_entered | landscape | portrait | both (adds the transposed variant of every size).
    Sorted ascending by pixel count (landscape before portrait at equal count), because the sweep logic relies on that order."""
    out = []
    for tok in str(txt).replace(";", ",").replace("\n", ",").split(","):
        tok = tok.strip().lower().replace("×", "x")
        if "x" not in tok:
            continue
        try:
            w, h = tok.split("x")
            w, h = snap32(w), snap32(h)
        except ValueError:
            continue
        lo, hi = min(w, h), max(w, h)
        variants = {"landscape": [(hi, lo)], "portrait": [(lo, hi)], "both": [(hi, lo), (lo, hi)]}.get(orient, [(w, h)])
        for wh in variants:
            if wh not in out:
                out.append(wh)
    out.sort(key=lambda r: (r[0] * r[1], 0 if r[0] >= r[1] else 1))
    return out


def make_axes(cfg):
    fps = float(cfg["fps"])
    res = parse_res(cfg["resolutions"], cfg.get("orient", "as_entered"))
    start, step, mx = float(cfg["dur_start"]), max(0.1, float(cfg["dur_step"])), float(cfg["dur_max"])
    durs, seen, x = [], set(), start
    while x <= mx + 1e-9:
        f = frames_for(x, fps)
        if f not in seen:
            seen.add(f)
            durs.append({"sec": round(f / fps, 2), "frames": f})
        x += step
    if not res or not durs:
        raise C.Msg("err.no_axes", "No resolution or duration defined")
    ores = [{"w": w, "h": h, "label": "%dx%d" % (w, h), "portrait": h > w} for w, h in res]
    odur = [{"sec": d["sec"], "frames": d["frames"], "label": "%.1f s" % d["sec"]} for d in durs]
    if cfg["outer"] == "res":
        return {"outer_kind": "res", "outer": ores, "inner": odur}
    return {"outer_kind": "dur", "outer": odur, "inner": ores}


def combo(axes, oi, ii):
    o, i = axes["outer"][oi], axes["inner"][ii]
    r, d = (o, i) if axes["outer_kind"] == "res" else (i, o)
    return {"w": r["w"], "h": r["h"], "sec": d["sec"], "frames": d["frames"]}


def graph(cfg, c, tag):
    L, fps = c["frames"], float(cfg["fps"])
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CK}},
        "2": {"class_type": "LTXAVTextEncoderLoader", "inputs": {"text_encoder": text_encoder(), "ckpt_name": CK, "device": "default"}},
        "3": {"class_type": "LTXVAudioVAELoader", "inputs": {"ckpt_name": CK}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": cfg["prompt"], "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": NEG, "clip": ["2", 0]}},
        "6": {"class_type": "LTXVConditioning", "inputs": {"positive": ["4", 0], "negative": ["5", 0], "frame_rate": fps}},
        "7": {"class_type": "EmptyLTXVLatentVideo", "inputs": {"width": c["w"], "height": c["h"], "length": L, "batch_size": 1}},
        "8": {"class_type": "LTXVEmptyLatentAudio", "inputs": {"frames_number": L, "frame_rate": fps, "batch_size": 1, "audio_vae": ["3", 0]}},
        "9": {"class_type": "LTXVConcatAVLatent", "inputs": {"video_latent": ["7", 0], "audio_latent": ["8", 0]}},
        "10": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["6", 0], "negative": ["6", 1], "cfg": 1.0}},
        "11": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(cfg["seed"])}},
        "12": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "13": {"class_type": "ManualSigmas", "inputs": {"sigmas": SIGMAS}},
        "14": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["11", 0], "guider": ["10", 0], "sampler": ["12", 0], "sigmas": ["13", 0], "latent_image": ["9", 0]}},
        "15": {"class_type": "LTXVSeparateAVLatent", "inputs": {"av_latent": ["14", 0]}},
        "16": {"class_type": "VAEDecodeTiled", "inputs": {"samples": ["15", 0], "vae": ["1", 2], "tile_size": int(cfg.get("tile_size") or 768), "overlap": 64, "temporal_size": 4096, "temporal_overlap": 4}},
        "17": {"class_type": "LTXVAudioVAEDecode", "inputs": {"samples": ["15", 1], "audio_vae": ["3", 0]}},
        "18": {"class_type": "CreateVideo", "inputs": {"images": ["16", 0], "fps": fps, "audio": ["17", 0]}},
        "19": {"class_type": "SaveVideo", "inputs": {"video": ["18", 0], "filename_prefix": "limittest/" + tag, "format": "auto", "format.codec": "auto"}},
    }


# ---------------------------------------------------------------- one step
def run_step(cfg, axes, oi, ii, idx):
    c = combo(axes, oi, ii)
    tag = "%dx%d_%ss_%s" % (c["w"], c["h"], ("%g" % c["sec"]), T["run_id"][-6:])
    cur = {"active": True, "idx": idx, "oi": oi, "ii": ii, "t0": time.time(), "vram_peak": 0, "ram_peak": 0, "rss_peak": 0, "swap_peak": 0, **c}
    with LK:
        T["cur"] = cur
        C.WATCH["cur"] = cur
    log("step %d: %dx%d, %.1f s (%d frames)" % (idx + 1, c["w"], c["h"], c["sec"], c["frames"]))
    status, err, ek, hist = "error", "", None, None
    try:
        pid = C.api("/prompt", {"prompt": graph(cfg, c, tag), "client_id": C.CLIENT_ID})["prompt_id"]
    except Exception as e:
        pid, err, ek = None, "submit: %s" % e, ("err.generic", {"m": "submit: %s" % e})
    while pid:
        if T["stop"]:
            C.interrupt()
            status, err, ek = "stopped", "stopped by user", ("tst.err.user_stop", {})
            break
        if not C.server_alive():
            rc = C.SRV["proc"].returncode if C.SRV["proc"] else "?"
            status, err, ek = "error", "ComfyUI process exited (exit %s)" % rc, ("err.comfy_exited_code", {"code": rc})
            break
        el = time.time() - cur["t0"]
        if el > float(cfg["step_timeout"]):
            C.interrupt()
            status, err, ek = "timeout", "Timeout > %s s" % cfg["step_timeout"], ("err.timeout", {"s": cfg["step_timeout"]})
            break
        if cur.get("guard") and time.time() - cur.get("guard_t", time.time()) > 45 and C.server_alive():
            log("!! interrupt had no effect after 45 s - killing ComfyUI")
            C.kill_tree(C.SRV["proc"])
        try:
            h = C.api("/history/" + pid, timeout=5)
            if pid in h:
                hist = h[pid]
                break
        except Exception:
            pass
        time.sleep(1)
    t1 = time.time()
    with LK:
        cur["active"] = False
        C.WATCH["cur"] = None
        res = {k: cur.get(k) for k in ("idx", "oi", "ii", "w", "h", "sec", "frames", "t0")}
        res.update(t1=t1, wall_s=round(t1 - cur["t0"], 1), vram_peak=round(cur["vram_peak"], 2), ram_peak=round(cur["ram_peak"], 1),
                   rss_peak=round(cur["rss_peak"], 1), swap_peak=round(cur["swap_peak"], 1),
                   util_avg=round(cur["util_sum"] / cur["util_n"]) if cur.get("util_n") else 0)
    if hist is not None:
        st = hist["status"]
        msgs = {m[0]: m[1] for m in st["messages"] if isinstance(m[1], dict)}
        if st["status_str"] == "success":
            status = "ok"
            if "execution_start" in msgs and "execution_success" in msgs:
                res["exec_s"] = round((msgs["execution_success"]["timestamp"] - msgs["execution_start"]["timestamp"]) / 1000, 1)
            try:
                o = list(hist["outputs"].values())[0]["images"][0]
                rel = (o["subfolder"] + "/" + o["filename"]) if o.get("subfolder") else o["filename"]
                res["file"] = rel
                res["file_mb"] = round(os.path.getsize(os.path.join(C.OUT, rel)) / 2 ** 20, 1)
            except Exception:
                pass
        else:
            e = msgs.get("execution_error")
            if e:
                err = ("%s: %s" % (e.get("exception_type", ""), str(e.get("exception_message", ""))[:300])).strip()
                ek = ("err.generic", {"m": err})
                status = "oom" if "out of memory" in err.lower() or _memory_error(err) else "error"
            else:
                status, err, ek = "error", "interrupted", ("err.interrupted", {})
    if cur.get("guard") and status != "ok":
        status, err, ek = "guard", "RAM guard (available < %.2f GiB)" % float(cfg["ram_guard"]), ("tst.err.guard", {"g": "%.2f" % float(cfg["ram_guard"])})
    if status == "ok":
        slow, sv, sr = float(cfg.get("slow_s") or 0), float(cfg.get("soft_vram") or 0), float(cfg.get("soft_ram") or 0)
        if slow > 0 and res["wall_s"] > slow:
            status, err, ek = "limit", "Duration %.0f s > %.0f s" % (res["wall_s"], slow), ("tst.err.slow", {"a": "%.0f" % res["wall_s"], "b": "%.0f" % slow})
        elif sv > 0 and res["vram_peak"] >= sv:
            status, err, ek = "limit", "VRAM peak %.1f >= %.1f GiB" % (res["vram_peak"], sv), ("tst.err.vram", {"a": "%.1f" % res["vram_peak"], "b": "%.1f" % sv})
        elif sr > 0 and res["ram_peak"] >= sr:
            status, err, ek = "limit", "RAM peak %.1f >= %.1f GiB" % (res["ram_peak"], sr), ("tst.err.ram", {"a": "%.1f" % res["ram_peak"], "b": "%.1f" % sr})
    res["status"], res["error"] = status, err
    if ek:
        res["error_key"], res["error_params"] = ek
    if cfg.get("_warmup"):
        res["warmup"] = True
    with LK:
        T["steps"].append(res)
        T["cur"] = None
    log("  -> %s  %.1f s  VRAM %.1f  RAM %.1f %s" % (status, res["wall_s"], res["vram_peak"], res["ram_peak"], err))
    save_results()
    return res


def skipped(axes, oi, ii, idx, why, key="tst.err.pruned"):
    c = combo(axes, oi, ii)
    with LK:
        T["steps"].append({"idx": idx, "oi": oi, "ii": ii, **c, "status": "skipped", "error": why, "error_key": key, "error_params": {}, "t0": time.time(), "t1": time.time()})


def warmup(cfg):
    """Small throw-away job after every (re)start: ComfyUI's first job loads all models and peaks at ~60 GiB RAM at any size.
    Running it first keeps that one-off cost out of the measured steps. Not recorded in the results."""
    c = {"w": 512, "h": 320, "frames": 25}
    log("warm-up job (not recorded)")
    t0, rc = time.time(), None
    try:
        pid = C.api("/prompt", {"prompt": graph(cfg, c, "warmup"), "client_id": C.CLIENT_ID})["prompt_id"]
        while time.time() - t0 < float(cfg["step_timeout"]) and not T["stop"] and C.server_alive():
            h = C.api("/history/" + pid, timeout=5)
            if pid in h:
                rc = h[pid]["status"]["status_str"]
                break
            time.sleep(1)
    except Exception as e:
        rc = "error: %s" % e
    log("warm-up finished after %.0f s: %s" % (time.time() - t0, rc))


def _boot(cfg):
    C.start_server(cfg["port"], cfg.get("server_args"))
    if cfg.get("warmup") and not cfg.get("restart_each"):
        warmup(cfg)


# ---------------------------------------------------------------- sweep
def run_sweep(cfg):
    """Both axes are ascending. When a step fails, `next_outer` moves on to the next outer value, but only tests inner values that are
    strictly shorter/smaller than the one that failed (the failed one is not retried). If nothing is left, the sweep ends.
    The status stays "running" until ComfyUI is down: otherwise a new sweep could start and lose its lock and server here."""
    status = "failed"
    try:
        axes = make_axes(cfg)
        with LK:
            T["axes"] = axes
        C.free_port(int(cfg["port"]))
        C.WATCH["guard"] = float(cfg["ram_guard"])
        C.stop_server()
        T["base"] = C.baseline()
        log("baseline without ComfyUI: VRAM %.2f GiB, RAM %.1f GiB" % (T["base"]["vram"], T["base"]["ram"]))
        _boot(cfg)
        t_start, done, idx = time.time(), 0, 0
        fail_at, stop_all, cap = {}, False, len(axes["inner"])
        for oi in range(len(axes["outer"])):
            if stop_all or T["stop"]:
                break
            if cfg["on_fail"] == "next_outer" and cap <= 0:
                T["note"] = {"key": "tst.note.nothing_shorter", "params": {"label": axes["outer"][oi]["label"]}}
                log("no shorter value left for %s - sweep ends" % axes["outer"][oi]["label"])
                break
            for ii in range(len(axes["inner"])):
                if T["stop"]:
                    break
                if float(cfg["max_total_min"]) > 0 and time.time() - t_start > float(cfg["max_total_min"]) * 60:
                    log("total time limit reached")
                    T["note"] = {"key": "tst.note.max_total", "params": {}}
                    stop_all = True
                    break
                if int(cfg["max_steps"]) > 0 and done >= int(cfg["max_steps"]):
                    log("max steps reached")
                    T["note"] = {"key": "tst.note.max_steps", "params": {}}
                    stop_all = True
                    break
                if cfg["on_fail"] == "next_outer" and ii >= cap:
                    skipped(axes, oi, ii, idx, "skipped (failed at a shorter value)", "tst.err.exclusive")
                    idx += 1
                    continue
                if cfg["prune"] and fail_at and ii >= min(fail_at.values()):
                    skipped(axes, oi, ii, idx, "skipped (pruning)")
                    idx += 1
                    continue
                if (not C.server_alive()) or (cfg["restart_each"] and done > 0):
                    _boot(cfg)
                r = run_step(cfg, axes, oi, ii, idx)
                idx += 1
                done += 1
                if r["status"] == "stopped":
                    break
                if r["status"] != "ok":
                    fail_at.setdefault(oi, ii)
                    if r["status"] in ("error", "oom", "guard", "timeout") and cfg["restart_on_fail"]:
                        log("restarting ComfyUI after the error")
                        _boot(cfg)
                    if cfg["on_fail"] == "stop_all":
                        stop_all = True
                        break
                    if cfg["on_fail"] == "next_outer":
                        cap = min(cap, ii)               # exclusive: the failed value itself is not tested again
                        break
        status = "finished" if not T["stop"] else "stopped"
        log("sweep finished (%d steps)" % done)
    except Exception as e:
        status = "failed"
        T["note"] = {"key": getattr(e, "key", "err.generic"), "params": getattr(e, "params", None) or {"m": str(e)}}
        log("ERROR: %s" % e)
    finally:
        try:
            C.stop_server()
        finally:
            C.WATCH["cur"] = None
            C.WATCH["guard"] = 0.0
            T["cur"] = None
            save_results(status)
            with LK:
                T["status"] = status
                C.release("tester")


def save_results(status=None):
    try:
        os.makedirs(C.RESULTS, exist_ok=True)
        with LK:
            data = {"run_id": T["run_id"], "cfg": T["cfg"], "base": T["base"], "axes": T["axes"], "status": status or T["status"], "steps": list(T["steps"]), "note": T["note"]}
        with open(os.path.join(C.RESULTS, "run_%s.json" % T["run_id"]), "w", encoding="utf8") as f:
            json.dump(data, f, indent=1)
    except Exception:
        pass


_run_cache = {}
_steps_cache = {}


def _memory_error(text):
    return C.classify_error(text)["category"] in ("vram_oom", "ram_oom")


def _hard_fail(s):
    """True when a step failed on the hardware. A missing model, a refused job or a cancel says nothing about the size."""
    st = s.get("status")
    if st == "error":
        return s.get("error_key") == "err.comfy_exited_code" or _memory_error(s.get("error"))
    return st in ("oom", "guard", "timeout")


def _run_path(run_id):
    rid = str(run_id or "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", rid):
        raise C.Msg("err.bad_request", "Invalid run id")
    base = os.path.realpath(C.RESULTS)
    f = os.path.realpath(os.path.join(base, "run_%s.json" % rid))
    if not f.startswith(base + os.sep):
        raise C.Msg("err.bad_request", "Invalid run id")
    return f


def _read_run_cached(f):
    st = os.stat(f)
    key = (st.st_mtime_ns, st.st_size)
    with LK:
        cached = _run_cache.get(f)
        if cached and cached[0] == key:
            return cached[1], cached[2]
    with open(f, encoding="utf8") as fh:
        d = json.load(fh)
    cfg = d.get("cfg") or {}
    summary = {"id": d["run_id"], "status": d.get("status"), "steps": len(d.get("steps", [])), "res": cfg.get("resolutions", "")}
    steps = [s for s in (d.get("steps") or []) if isinstance(s, dict) and s.get("w") and s.get("h") and s.get("frames")]
    with LK:
        _run_cache[f] = (key, summary, steps)
    return summary, steps


def list_runs():
    """Saved sweeps, newest first. Results live on disk (run_<id>.json), the UI state in memory is only a view of one run."""
    out = []
    seen = set()
    for f in sorted(glob.glob(os.path.join(C.RESULTS, "run_*.json")), reverse=True)[:40]:
        seen.add(f)
        try:
            summary, _ = _read_run_cached(f)
            out.append(dict(summary))
        except (OSError, ValueError, KeyError):
            continue
    with LK:
        for k in list(_run_cache):
            if k not in seen:
                del _run_cache[k]
    return out


def measured_limits():
    """Aggregate conservative hardware boundaries from saved Limit Tester runs and active steps."""
    fails, limits, oks = [], [], []
    seen_runs = set()
    all_steps = []
    for f in sorted(glob.glob(os.path.join(C.RESULTS, "run_*.json")), reverse=True)[:20]:
        try:
            summary, steps = _read_run_cached(f)
            seen_runs.add(summary["id"])
            all_steps.extend(steps)
        except (OSError, ValueError, KeyError):
            continue
    with LK:
        if T["run_id"] not in seen_runs or T["status"] == "running":
            all_steps.extend(s for s in T["steps"] if isinstance(s, dict))
    for s in all_steps:
        if s.get("warmup"):
            continue
        st = s.get("status")
        w, h, frames = int(s.get("w") or 0), int(s.get("h") or 0), int(s.get("frames") or 0)
        if w <= 0 or h <= 0 or frames <= 0:
            continue
        rec = {
            "w": w, "h": h, "px": w * h, "frames": frames,
            "ram_peak": float(s.get("ram_peak") or 0.0),
            "vram_peak": float(s.get("vram_peak") or 0.0),
            "status": st,
        }
        if _hard_fail(s):
            fails.append(rec)
        elif st == "limit":
            limits.append(rec)
        elif st == "ok":
            oks.append(rec)
    return {"fails": fails, "limits": limits, "oks": oks}


def safe_max_frames(w, h):
    """Conservative upper frame bound below any measured hard failure at >= this pixel count, or None."""
    px = int(w) * int(h)
    lim = measured_limits()
    caps = [max(9, f["frames"] - 8) for f in lim["fails"] if f["px"] <= px * 1.02]
    return min(caps) if caps else None


def assess_target(w, h, frames, ram_ceiling_gb, eff_vram_gb=24.0):
    """Conservatively check (w, h, frames) against Limit Tester measurements. Returns {risk, reasons, note}."""
    px = int(w) * int(h)
    fr = int(frames)
    lim = measured_limits()
    risk = "ok"
    reasons = []
    note = None

    def _bump(to_risk, reason):
        nonlocal risk
        order = {"ok": 0, "tight": 1, "risky": 2}
        if order[to_risk] > order[risk]:
            risk = to_risk
        if reason and reason not in reasons:
            reasons.append(reason)

    for f in lim["fails"]:
        if px >= f["px"] * 0.98 and fr >= f["frames"] * 0.98:
            _bump("risky", "adv.reason_tester_fail")
            note = "%dx%d/%df" % (f["w"], f["h"], f["frames"])
            break
        if px >= f["px"] * 0.85 and fr >= f["frames"] * 0.85:
            _bump("tight", "adv.reason_tester_tight")
            note = note or ("%dx%d/%df" % (f["w"], f["h"], f["frames"]))

    if risk == "ok":
        for l in lim["limits"]:
            if px >= l["px"] * 0.98 and fr >= l["frames"] * 0.98:
                _bump("tight", "adv.reason_tester_tight")
                note = note or ("%dx%d/%df" % (l["w"], l["h"], l["frames"]))
                break

    for ok in lim["oks"]:
        if ok["ram_peak"] <= 0:
            continue
        if ok["px"] <= px * 1.05 and ok["frames"] <= fr * 1.05:
            if ok["ram_peak"] > ram_ceiling_gb:
                _bump("risky", "adv.reason_ram_high")
            elif ok["ram_peak"] >= ram_ceiling_gb - 3.0:
                _bump("tight", "adv.reason_ram_tight")

    return {"risk": risk, "reasons": reasons, "note": note}


def load_run(run_id):
    if T["status"] == "running":
        raise C.Msg("tst.err.running", "A sweep is running")
    with open(_run_path(run_id), encoding="utf8") as fh:
        d = json.load(fh)
    # a file still saying "running" means the server was stopped mid-sweep
    status = "stopped" if d.get("status") == "running" else d.get("status", "finished")
    with LK:
        T.update(status=status, cfg=d.get("cfg"), steps=d.get("steps", []), axes=d.get("axes"), base=d.get("base"),
                 run_id=d["run_id"], cur=None, stop=False, t_start=None, note=d.get("note"))


def restore_latest():
    """On server start show the newest saved sweep with steps instead of an empty page."""
    for r in list_runs():
        if r["steps"] > 0:
            load_run(r["id"])
            log("restored last sweep: %s (%d steps)" % (r["id"], r["steps"]))
            return


def start(cfg):
    with LK:
        if T["status"] == "running":
            raise C.Msg("tst.err.running", "A sweep is running")
        make_axes(cfg)
        if not C.acquire("tester"):
            raise C.Msg("err.create_busy", "ComfyUI is being used by the Create tab - finish or cancel its queue first")
        T.update(status="running", cfg=cfg, steps=[], cur=None, stop=False, base=None, axes=None, t_start=time.time(), note=None,
                 run_id=datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    threading.Thread(target=run_sweep, args=(cfg,), daemon=True).start()


def stop():
    T["stop"] = True
    if T["status"] == "running":
        log("stop requested")
        C.interrupt()


def clear():
    """Only empties the view; the saved run file stays on disk and can be loaded again from the run list."""
    if T["status"] != "running":
        with LK:
            T.update(steps=[], cur=None, axes=None, base=None, status="idle", note=None)


def state():
    with LK:
        cur = None
        if T["cur"]:
            c = T["cur"]
            cur = {k: c.get(k) for k in ("idx", "oi", "ii", "w", "h", "sec", "frames", "t0", "vram_peak", "ram_peak", "rss_peak", "swap_peak", "guard")}
        return {"status": T["status"], "cfg": T["cfg"], "axes": T["axes"], "steps": list(T["steps"]), "cur": cur, "base": T["base"],
                "t_start": T["t_start"], "run_id": T["run_id"], "note": T["note"]}


def csv_export():
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    cols = ["idx", "w", "h", "sec", "frames", "status", "wall_s", "exec_s", "vram_peak", "ram_peak", "rss_peak", "swap_peak", "util_avg", "file_mb", "file", "error"]
    w.writerow(cols)
    with LK:
        for s in T["steps"]:
            w.writerow([s.get(c, "") for c in cols])
    return buf.getvalue().encode("utf-8-sig")
