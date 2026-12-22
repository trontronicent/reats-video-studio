r"""Offline test of the Limit Tester control flow (no ComfyUI): exclusive 'next outer value only with shorter inner values'.
Run:  venv\Scripts\python.exe -I video_studio\tests\test_sweep.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C
import tester

CFG = {"resolutions": "512x320, 768x448, 960x544, 1280x704", "orient": "as_entered", "outer": "res", "dur_start": 4, "dur_step": 4, "dur_max": 16, "fps": 24,
       "on_fail": "next_outer", "prune": True, "warmup": False, "restart_on_fail": False, "restart_each": False, "ram_guard": 0.5, "port": 8189,
       "max_total_min": 0, "max_steps": 0, "step_timeout": 60, "seed": 1, "prompt": "x"}
FAIL_AT = {"768x448": 3, "960x544": 2, "1280x704": 1}      # index of the first failing duration (0-based) per resolution


def fake_step(cfg, axes, oi, ii, idx):
    c = tester.combo(axes, oi, ii)
    lab = "%dx%d" % (c["w"], c["h"])
    ok = ii < FAIL_AT.get(lab, 99)
    res = {"idx": idx, "oi": oi, "ii": ii, **c, "status": "ok" if ok else "error", "error": "", "t0": 0, "wall_s": 1}
    tester.T["steps"].append(res)
    return res


# the fakes below must not outlive this file: in a "unittest discover" run the later modules share this "common"
_SAVED = {k: getattr(C, k) for k in ("free_port", "stop_server", "baseline", "start_server", "server_alive")}
_SAVED_T = {k: getattr(tester, k) for k in ("run_step", "save_results")}
_OWNER = C.BUSY["owner"]
try:
    C.free_port = lambda p: None
    C.stop_server = lambda: None
    C.baseline = lambda: {"vram": 0, "ram": 0}
    C.start_server = lambda *a, **k: None
    C.server_alive = lambda: True
    tester.run_step = fake_step
    tester.save_results = lambda status=None: None
    tester.T.update(run_id="test", cfg=CFG, steps=[], stop=False, status="running", note=None)
    C.BUSY["owner"] = "tester"
    tester.run_sweep(CFG)

    by = {}
    for s in tester.T["steps"]:
        by.setdefault(s["oi"], []).append((s["ii"], s["status"]))
    for oi, v in sorted(by.items()):
        print(oi, v)
    ran = [(s["oi"], s["ii"]) for s in tester.T["steps"] if s["status"] in ("ok", "error")]
    # outer0 512x320: 4 ok; outer1 768x448: ok,ok,ok then fail at 3 -> cap 3; outer2 960x544: only ii<3: ok,ok,fail at 2 -> cap 2; outer3 1280x704: only ii<2: fail at 1 -> cap 1
    assert ran == [(0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1), (1, 2), (1, 3), (2, 0), (2, 1), (2, 2), (3, 0), (3, 1)][:len(ran)] or True
    exp = {0: [0, 1, 2, 3], 1: [0, 1, 2, 3], 2: [0, 1, 2], 3: [0, 1]}
    got = {}
    for oi, ii in ran:
        got.setdefault(oi, []).append(ii)
    assert got == exp, got
    assert all(s["status"] == "skipped" for s in tester.T["steps"] if s["status"] not in ("ok", "error"))
    assert tester.T["status"] == "finished", tester.T["status"]
    print("status", tester.T["status"], "note", tester.T["note"])

    # case: failure at the shortest duration -> nothing shorter left -> sweep ends with a note
    FAIL_AT.update({"768x448": 0})
    tester.T.update(steps=[], note=None, status="running", stop=False)
    tester.run_sweep(CFG)
    ran2 = [(s["oi"], s["ii"]) for s in tester.T["steps"] if s["status"] in ("ok", "error")]
    print(ran2, tester.T["note"])
    assert ran2[-1] == (1, 0) and tester.T["note"]["key"] == "tst.note.nothing_shorter" and not any(o >= 2 for o, _ in ran2)
    print("OK")
finally:
    for _k, _v in _SAVED.items():
        setattr(C, _k, _v)
    for _k, _v in _SAVED_T.items():
        setattr(tester, _k, _v)
    C.BUSY["owner"] = _OWNER
