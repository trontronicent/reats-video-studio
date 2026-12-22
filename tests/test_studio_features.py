r"""Unit tests for LTX Advisor, Error Classification, Orchestration, and Klein-4B Image Studio backend.
Run:  venv\Scripts\python.exe -I video_studio\tests\test_studio_features.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import advisor
import common as C
import image_gen

C.RESULTS = tempfile.mkdtemp()             # not the saved Limit Tester runs of this machine


def test_advisor_dimensions_and_vram_scaling():
    orig = C.current_resources
    try:
        # 1. Warm RTX 4090 (24 GB VRAM, 64 GB RAM)
        C.current_resources = lambda: {
            "vram_used": 18.0, "vram_total": 24.0, "vram_free": 6.0,
            "ram_used": 30.0, "ram_total": 63.8, "ram_avail": 33.8,
            "comfy_alive": True, "comfy_rss": 12.0, "gpu_util": 0.0, "gpu_ok": True,
        }
        r = advisor.recommend("16:9", 24, current={"width": 1280, "height": 704, "frames": 121, "fps": 24, "upscale": False})
        assert len(r["presets"]) == 4
        for p in r["presets"]:
            q = 64 if p["upscale"] else 32
            assert p["width"] % q == 0 and p["height"] % q == 0, p
            assert (p["ideal_frames"] - 1) % 8 == 0, p
            assert (p["max_frames"] - 1) % 8 == 0, p
        assert r["resources"]["tile_size_rec"] == 768
        assert r["assessment"]["risk"] == "ok", r["assessment"]

        # 2. Low free VRAM (another app holds 14 GiB while ComfyUI is offline)
        C.current_resources = lambda: {
            "vram_used": 14.5, "vram_total": 24.0, "vram_free": 9.5,
            "ram_used": 40.0, "ram_total": 63.8, "ram_avail": 23.8,
            "comfy_alive": False, "comfy_rss": 0.0, "gpu_util": 0.0, "gpu_ok": True,
        }
        r2 = advisor.recommend("9:16", 24, current={"width": 704, "height": 1280, "frames": 385, "fps": 24, "upscale": False})
        assert r2["resources"]["tile_size_rec"] == 384
        assert r2["assessment"]["risk"] == "risky", r2["assessment"]
        assert "adv.reason_vram_low" in r2["assessment"]["reasons"]
        assert "adv.reason_ram_high" in r2["assessment"]["reasons"]
    finally:
        C.current_resources = orig


def test_error_classification():
    e1 = C.classify_error("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB")
    assert e1["key"] == "err.vram_oom" and e1["hint_key"] == "err.hint_vram_oom", e1

    e2 = C.classify_error("Process crashed with exit code 0xc0000005 in torch_cpu.dll")
    assert e2["key"] == "err.ram_oom" and e2["hint_key"] == "err.hint_ram_oom", e2

    e3 = C.classify_error("ConnectionRefusedError: [WinError 10061] No connection could be made")
    assert e3["key"] == "err.comfy_unreachable" and e3["hint_key"] == "err.hint_comfy_unreachable", e3

    summary, _ = C._parse_comfy_http_error(
        b'{"error":{"message":"Prompt outputs failed validation"},"node_errors":{"1":{"class_type":"CheckpointLoaderSimple","errors":[{"message":"Value not in list","details":"ckpt_name"}]}}}',
        400,
    )
    assert "CheckpointLoaderSimple" in summary and "ckpt_name" in summary, summary


def test_orchestration_unloads_or_stops_comfy():
    orig_alive, orig_free, orig_stop, orig_res = C.server_alive, C.free_comfy_vram, C.stop_server, C.current_resources
    calls = []
    try:
        # Case A: ComfyUI alive, /free frees enough VRAM & RAM -> stays alive
        C.server_alive = lambda: True
        C.free_comfy_vram = lambda **kw: (calls.append("free"), True)[1]
        C.stop_server = lambda: calls.append("stop")
        C.current_resources = lambda: {"vram_free": 20.0, "ram_avail": 32.0}
        res_a = C.prepare_for_image_gen(min_ram_gb=10.0, min_vram_gb=8.0)
        assert res_a["action"] == "freed" and calls == ["free"], (res_a, calls)

        # Case B: Still tight after /free -> stops ComfyUI cleanly
        calls.clear()
        C.current_resources = lambda: {"vram_free": 4.0, "ram_avail": 6.0}
        res_b = C.prepare_for_image_gen(min_ram_gb=10.0, min_vram_gb=8.0)
        assert res_b["action"] == "stopped_comfy" and calls == ["free", "stop"], (res_b, calls)
    finally:
        C.server_alive, C.free_comfy_vram, C.stop_server, C.current_resources = orig_alive, orig_free, orig_stop, orig_res


def test_image_gen_options_and_normalize():
    opts = image_gen.options()
    assert isinstance(opts["available"], bool), opts
    k4 = next(m for m in opts["models"] if m["key"] == "klein-4b")
    assert isinstance(k4["cached"], bool), k4               # whether it is cached depends on the machine
    if not (opts["available"] and k4["cached"]):
        print("note: ComfyUI or the FLUX.2 Klein 4B files not found here, availability not checked")

    p = image_gen.normalize({"prompt": "cinematic neon alley", "width": 1000, "height": 500, "count": 3})
    assert p["width"] % 32 == 0 and p["height"] % 32 == 0, p
    assert p["width"] == 992 and p["height"] == 512, p


def test_flux_python_accepts_venv_folder():
    """STUDIO_FLUX_PYTHON now only picks the Face Swap interpreter; a venv folder still works."""
    import tempfile
    from unittest import mock
    with tempfile.TemporaryDirectory() as td:
        exe = os.path.join(td, "Scripts", "python.exe")
        os.makedirs(os.path.dirname(exe))
        open(exe, "w").close()
        with mock.patch.dict(os.environ, {"STUDIO_FLUX_PYTHON": td, "VIDEO_STUDIO_FLUX_PYTHON": ""}):
            assert image_gen._faceswap_python() == exe
        with mock.patch.dict(os.environ, {"STUDIO_FLUX_PYTHON": '"%s"' % exe, "VIDEO_STUDIO_FLUX_PYTHON": ""}):
            assert image_gen._faceswap_python() == exe


def test_advisor_is_conservative_without_gpu_reading():
    orig = C.current_resources
    base = {"vram_used": 0.5, "vram_total": 24.0, "vram_free": 23.5, "ram_used": 20.0, "ram_total": 63.8, "ram_avail": 43.8,
            "comfy_alive": True, "comfy_rss": 10.0, "gpu_util": 0.0}
    try:
        C.current_resources = lambda: {**base, "gpu_ok": True}
        ok = advisor.recommend("16:9", 24)
        C.current_resources = lambda: {**base, "gpu_ok": False}
        blind = advisor.recommend("16:9", 24)
    finally:
        C.current_resources = orig
    assert blind["resources"]["tile_size_rec"] <= ok["resources"]["tile_size_rec"], (blind["resources"], ok["resources"])
    for a, b in zip(blind["presets"], ok["presets"]):
        assert a["max_frames"] <= b["max_frames"], (a, b)
    assert any(a["max_frames"] < b["max_frames"] for a, b in zip(blind["presets"], ok["presets"])) \
        or blind["resources"]["tile_size_rec"] < ok["resources"]["tile_size_rec"]


def test_start_server_explains_missing_comfyui():
    import tempfile
    orig, stopped = C.COMFY, []
    orig_stop = C.stop_server
    try:
        C.COMFY = tempfile.mkdtemp()            # an empty folder: no main.py
        C.stop_server = lambda: stopped.append(1)
        try:
            C.start_server(8188)
            raise AssertionError("start_server must refuse a folder without main.py")
        except C.Msg as e:
            assert e.key == "err.comfy_not_found" and e.params["dir"] == C.COMFY, (e.key, e.params)
            assert e.hint_key == "err.hint_comfy_not_found"
        assert not stopped, "a running ComfyUI must not be stopped for a start that cannot work"
    finally:
        C.COMFY, C.stop_server = orig, orig_stop


if __name__ == "__main__":
    test_advisor_dimensions_and_vram_scaling()
    test_error_classification()
    test_orchestration_unloads_or_stops_comfy()
    test_image_gen_options_and_normalize()
    test_flux_python_accepts_venv_folder()
    test_advisor_is_conservative_without_gpu_reading()
    test_start_server_explains_missing_comfyui()
    print("ALL TESTS OK")
