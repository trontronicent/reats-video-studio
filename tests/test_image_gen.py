"""image_gen.py without FLUX, a GPU or a running ComfyUI.

Lookups (Comfy model files, LoRAs, version, Face Swap Python) in temp folders, normalize, reference pre-scaling, the API
graph, the queue, and _run_job against a fake ComfyUI: C.api answers /prompt and /history and "renders" a PNG into a
temp output folder, so every branch (refs, pose, LoRAs, Face Swap, errors, cancel) runs in milliseconds.
The Face Swap CLI is called with a mocked subprocess.run, faceswap_engine's swap_batch op with a fake engine."""
import contextlib, io, json, os, shutil, sys, tempfile, types, unittest
from unittest import mock

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C
import platform_compat as PC
import image_gen as IG
import img_library
import pose
from common import Msg

FILES = {"diffusion_models": "flux-2-klein-4b.safetensors", "text_encoders": "qwen_3_4b.safetensors", "vae": "flux2-vae.safetensors"}


def png(path, size=(40, 30), color=(10, 200, 30)):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def img_size(path):
    with Image.open(path) as im:
        return im.size


def img_pixel(path):
    with Image.open(path) as im:
        return im.convert("RGB").getpixel((0, 0))


def touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, True)

    def p(self, *parts):
        return os.path.join(self.td, *parts)

    def patch(self, obj, name, *a, **kw):
        p = mock.patch.object(obj, name, *a, **kw)
        m = p.start()
        self.addCleanup(p.stop)
        return m


# ---------------------------------------------------------------- lookups
class TestLookups(TmpCase):
    def test_faceswap_python(self):
        exe = touch(self.p("python.exe"))
        venv = self.p("venv")
        touch(PC.venv_python(venv))
        env = {"STUDIO_FLUX_PYTHON": "", "VIDEO_STUDIO_FLUX_PYTHON": ""}
        with mock.patch.dict(os.environ, env), mock.patch.object(C, "PY", exe):
            self.assertEqual(IG._faceswap_python(), exe)                  # default: the studio venv
        with mock.patch.dict(os.environ, {**env, "STUDIO_FLUX_PYTHON": '"%s"' % venv}), mock.patch.object(C, "PY", exe):
            self.assertEqual(IG._faceswap_python(), PC.venv_python(venv))   # old key still overrides
        os.makedirs(self.p("empty"))
        with mock.patch.dict(os.environ, {**env, "VIDEO_STUDIO_FLUX_PYTHON": self.p("empty")}), mock.patch.object(C, "PY", self.p("none.exe")):
            self.assertEqual(IG._faceswap_python(), "")

    def comfy(self):
        comfy = self.p("comfy")
        touch(os.path.join(comfy, "models", "diffusion_models", "flux-2-klein-4b.safetensors"))
        touch(os.path.join(comfy, "models", "clip", "flux", "qwen_3_4b.safetensors"))          # alias folder + subfolder
        touch(os.path.join(comfy, "models", "loras", "b.safetensors"))
        touch(os.path.join(comfy, "models", "loras", "sub", "a.safetensors"))
        touch(os.path.join(comfy, "models", "loras", "notes.txt"))
        self.patch(C, "COMFY", comfy)
        self.patch(IG.CFG, "get_model_search_paths", return_value=[])
        return comfy

    def test_model_files_and_loras(self):
        comfy = self.comfy()
        meta = IG.KLEIN_MODELS["klein-4b"]
        self.assertEqual(IG._model_files(meta), {"diffusion_models": "flux-2-klein-4b.safetensors",
                                                  "text_encoders": os.path.join("flux", "qwen_3_4b.safetensors"), "vae": ""})
        touch(os.path.join(comfy, "models", "vae", "FLUX2-VAE.safetensors"))                  # case does not matter
        self.assertEqual(IG._model_files(meta)["vae"], "FLUX2-VAE.safetensors")
        self.assertEqual(IG._scan_loras(), ["b.safetensors", os.path.join("sub", "a.safetensors")])
        sub = os.path.join("sub", "a.safetensors")                      # exactly as ComfyUI lists it (its combo check is literal)
        self.assertEqual((IG._resolve_lora("sub\\a.safetensors"), IG._resolve_lora("SUB/a.safetensors")), (sub, sub))
        self.assertEqual((IG._resolve_lora(""), IG._resolve_lora("zz.safetensors")), ("", ""))

    def test_component_overrides(self):
        comfy = self.comfy()
        touch(os.path.join(comfy, "models", "vae", "flux2-vae.safetensors"))
        touch(os.path.join(comfy, "models", "text_encoders", "qwen_3_4b_custom.safetensors"))
        touch(os.path.join(comfy, "models", "text_encoders", "gemma_3_12b.safetensors"))       # unrelated encoder ignored
        self.assertEqual(IG._scan_text_encoders(), [os.path.join("flux", "qwen_3_4b.safetensors"), "qwen_3_4b_custom.safetensors"])
        meta = IG.KLEIN_MODELS["klein-4b"]
        resolved = IG._resolve_model_files(meta, {"text_encoder": "qwen_3_4b_custom.safetensors"})
        self.assertEqual(resolved["text_encoders"], "qwen_3_4b_custom.safetensors")
        self.assertEqual(resolved["diffusion_models"], "flux-2-klein-4b.safetensors")
        # Unknown override falls back to default
        fallback = IG._resolve_model_files(meta, {"text_encoder": "missing.safetensors"})
        self.assertEqual(fallback["text_encoders"], os.path.join("flux", "qwen_3_4b.safetensors"))

    def test_comfy_version(self):
        comfy = self.comfy()
        self.assertEqual(IG.comfy_version(), "")
        with open(os.path.join(comfy, "comfyui_version.py"), "w") as f:
            f.write('# generated\n__version__ = "0.42.0"\n')
        self.assertEqual(IG.comfy_version(), "0.42.0")

    def test_options(self):
        comfy = self.comfy()
        touch(os.path.join(comfy, "main.py"))
        self.patch(C, "current_resources", return_value={"ram_avail": 16.0})
        self.patch(IG, "comfy_version", return_value="0.42.0")
        self.patch(pose, "availability", return_value={"ok": True})
        with mock.patch.dict(sys.modules, {"faceswap_engine": types.SimpleNamespace(model_status=lambda: {"swap": True})}):
            o = IG.options()
        self.assertTrue(o["available"])
        self.assertEqual((o["backend"], o["comfy_version"]), ("comfyui", "0.42.0"))
        self.assertEqual([(m["key"], m["cached"], m.get("pending", False), m["low_ram"]) for m in o["models"]],
                         [("klein-4b", False, False, False), ("klein-9b", False, True, True)])
        self.assertEqual(o["models"][0]["missing"], ["flux2-vae.safetensors"])
        self.assertEqual((o["faceswap"], o["pose"]), ({"swap": True}, {"ok": True}))
        self.assertNotIn("max_sequence_length", o["defaults"])
        os.remove(os.path.join(comfy, "main.py"))
        with mock.patch.dict(sys.modules, {"faceswap_engine": types.SimpleNamespace(model_status=lambda: {})}):
            self.assertEqual((IG.options()["available"], IG.options()["comfy_version"]), (False, ""))


# ---------------------------------------------------------------- normalize, refs, graph
class TestNormalize(unittest.TestCase):
    def test_faces_index(self):
        f = IG._parse_faces_index
        self.assertEqual([f([1, "x", 2]), f([0, -1]), f([-5]), f("all"), f("*"), f("1, 2, x"), f("3,-1"), f(""), f(None), f("-4")],
                         [[1, 2], [-1], [0], [-1], [-1], [1, 2], [-1], [0], [0], [0]])

    def test_defaults_and_clamps(self):
        p = IG.normalize({"prompt": "  a fox ", "model": "klein-9b", "width": 3000, "height": 10, "count": 99, "steps": 0, "guidance": 99,
                          "sigmas": "1.0, x, 200, 0.5,", "max_sequence_length": 5000,
                          "lora1": " l ", "lora1_strength": 9, "lora2_strength": -9, "ref_ids": ["a", " ", "b", "c", "d", "e", "f", "g"]})
        self.assertEqual((p["prompt"], p["model"], p["width"], p["height"], p["count"], p["steps"], p["guidance"]),
                         ("a fox", "klein-4b", 2048, 256, 16, 1, 15.0))                  # 9B is open: falls back to 4B
        self.assertEqual((p["sigmas"], p["sigmas_list"]), ("1.0, 0.5", [1.0, 0.5]))
        self.assertNotIn("max_sequence_length", p)                                       # old drafts: ignored
        self.assertEqual((p["lora1"], p["lora1_strength"], p["lora2_strength"]), ("l", 2.0, -2.0))
        self.assertEqual(p["ref_ids"], ["a", "b", "c", "d", "e", "f"])
        self.assertFalse(p["faceswap"]["enabled"])
        self.assertEqual(IG.normalize({"prompt": "x"})["sigmas_list"], [])
        self.assertEqual([IG.normalize({"prompt": "x", "seed": s})["seed"] for s in (-1, 5, 2 ** 70)], [2 ** 32 - 1, 5, 2 ** 64 - 17])
        with self.assertRaises(Msg) as cm:
            IG.normalize({"prompt": "  "})
        self.assertEqual(cm.exception.key, "err.prompt_empty")

    def test_faceswap_block(self):
        with self.assertRaises(Msg) as cm:
            IG.normalize({"prompt": "x", "faceswap": {"enabled": True, "source_ids": [" "]}})
        self.assertEqual(cm.exception.key, "err.faceswap_no_source")
        fs = IG.normalize({"prompt": "x", "faceswap": {"enabled": True, "source_ids": list("abcde"), "faces_index": "all", "face_order": "left_to_right",
                                                      "face_restorer": "CodeFormer", "restore_visibility": 5, "upscale_scale": 9,
                                                      "keep_original": False}})["faceswap"]
        self.assertEqual((fs["source_ids"], fs["faces_index"], fs["face_order"], fs["face_restorer"], fs["restore_visibility"], fs["upscale_scale"],
                          fs["keep_original"]), (list("abcd"), [-1], "left_to_right", "CodeFormer", 1.0, 4.0, False))
        fs = IG.normalize({"prompt": "x", "faceswap": {"face_order": "bad", "face_restorer": "bad", "model_name": ""}})["faceswap"]
        self.assertEqual((fs["face_order"], fs["face_restorer"], fs["model_name"]), ("largest", "GFPGAN", "inswapper_128.onnx"))
        self.assertFalse(IG.normalize({"prompt": "x", "faceswap": "junk"})["faceswap"]["enabled"])

    def test_ref_prompt(self):
        f = IG.normalize_ref_prompt
        self.assertEqual(f("the man from [1] and [Image 2] near [3]", {1, 2}), "the man from image 1 and image 2 near [3]")
        self.assertEqual(f("keep [1]", set()), "keep [1]")


class TestPrepareRef(TmpCase):
    def test_scaling_matches_the_old_pipeline(self):
        for size, want in (((3000, 2000), None), ((40, 30), (32, 16)), ((1024, 1024), (1024, 1024)), ((2000, 600), None)):
            with self.subTest(size=size):
                src = png(self.p("src_%d.png" % size[0]), size)
                w, h = IG.prepare_ref_image(src, self.p("out.png"))
                with Image.open(self.p("out.png")) as im:
                    self.assertEqual(im.size, (w, h))
                self.assertEqual((w % 16, h % 16), (0, 0))
                self.assertLessEqual(max(w, h), 1536)
                self.assertLessEqual(w * h, 1024 * 1024)
                if want:
                    self.assertEqual((w, h), want)
                if min(size) >= 256:
                    self.assertAlmostEqual(w / h, size[0] / size[1], delta=0.15)

    def test_rgba_and_exif(self):
        src = self.p("rgba.png")
        Image.new("RGBA", (64, 32), (1, 2, 3, 0)).save(src)
        IG.prepare_ref_image(src, self.p("o.png"))
        with Image.open(self.p("o.png")) as im:
            self.assertEqual(im.mode, "RGB")


class TestGraph(unittest.TestCase):
    def test_full_graph(self):
        g, ids = IG.build_graph(FILES, "a cat", 7, 768, 448, 4, refs=["r0.png", "r1.png"], loras=[("a.safetensors", 0.5), ("b.safetensors", 1)])
        self.assertEqual(ids, {"sampler": "11", "save": "13"})
        self.assertEqual(g["1"]["inputs"]["unet_name"], FILES["diffusion_models"])
        self.assertEqual(g["2"]["inputs"], {"clip_name": FILES["text_encoders"], "type": "flux2", "device": "default"})
        self.assertEqual((g["20"]["inputs"]["lora_name"], g["21"]["inputs"]["model"], g["6"]["inputs"]["model"]), ("a.safetensors", ["20", 0], ["21", 0]))
        self.assertEqual(g["6"]["inputs"]["cfg"], 1.0)
        # both reference latents chained on positive and negative, in order
        self.assertEqual([g[n]["inputs"]["image"] for n in ("40", "44")], ["r0.png", "r1.png"])
        self.assertEqual((g["42"]["inputs"]["conditioning"], g["46"]["inputs"]["conditioning"], g["6"]["inputs"]["positive"]), (["4", 0], ["42", 0], ["46", 0]))
        self.assertEqual((g["43"]["inputs"]["conditioning"], g["47"]["inputs"]["conditioning"], g["6"]["inputs"]["negative"]), (["5", 0], ["43", 0], ["47", 0]))
        self.assertEqual(g["8"]["class_type"], "Flux2Scheduler")
        self.assertEqual((g["10"]["inputs"]["noise_seed"], g["7"]["inputs"]["width"], g["13"]["inputs"]["filename_prefix"]), (7, 768, "studio_img/klein"))
        for node in g.values():                                   # every link points at a node of the graph
            for v in node["inputs"].values():
                if isinstance(v, list):
                    self.assertIn(v[0], g)

    def test_plain_and_manual_sigmas(self):
        g, _ = IG.build_graph(FILES, "x", 1, 512, 512, 4, sigmas=[1.0, 0.5, 0.0])
        self.assertEqual(g["8"], {"class_type": "ManualSigmas", "inputs": {"sigmas": "1.0, 0.5, 0.0"}})
        self.assertEqual((g["6"]["inputs"]["positive"], g["6"]["inputs"]["model"]), (["4", 0], ["1", 0]))
        self.assertFalse([n for n in g.values() if n["class_type"] in ("LoadImage", "LoraLoaderModelOnly")])


# ---------------------------------------------------------------- queue
class QueueCase(TmpCase):
    def setUp(self):
        super().setUp()
        self._jobs, self._busy, self._watch = list(IG.IMG_JOBS), dict(C.BUSY), dict(C.WATCH)
        IG.IMG_JOBS[:] = []
        C.BUSY["owner"] = None
        self.patch(IG, "log", lambda *a, **k: None)
        self.patch(C, "record_error", lambda *a, **k: None)

    def tearDown(self):
        IG.IMG_JOBS[:] = self._jobs
        C.BUSY.clear()
        C.BUSY.update(self._busy)
        C.WATCH.clear()
        C.WATCH.update(self._watch)


class TestSubmit(QueueCase):
    def test_submit(self):
        self.patch(IG, "_comfy_present", return_value=False)
        with self.assertRaises(Msg) as cm:
            IG.submit({"prompt": "x"})
        self.assertEqual(cm.exception.key, "err.flux_venv_missing")
        IG._comfy_present.return_value = True
        self.patch(IG, "_model_files", return_value={**FILES, "vae": ""})
        with self.assertRaises(Msg) as cm:
            IG.submit({"prompt": "x"})
        self.assertEqual((cm.exception.key, cm.exception.params["model"], cm.exception.params["files"]),
                         ("err.flux_model_missing", "FLUX.2 Klein 4B", "flux2-vae.safetensors"))
        IG._model_files.return_value = dict(FILES)
        C.BUSY["owner"] = "tester"
        with self.assertRaises(Msg) as cm:
            IG.submit({"prompt": "x"})
        self.assertEqual(cm.exception.key, "err.tester_busy")
        C.BUSY["owner"] = None
        for _ in range(32):
            r = IG.submit({"prompt": "x", "count": 3})
        self.assertEqual((len(IG.IMG_JOBS), IG.IMG_JOBS[-1]["id"], IG.IMG_JOBS[-1]["count"]), (32, r["id"], 3))     # waiting jobs all stay
        for j in IG.IMG_JOBS:
            j["status"] = "ok"
        r = IG.submit({"prompt": "x"})
        self.assertEqual((len(IG.IMG_JOBS), IG.IMG_JOBS[-1]["id"]), (30, r["id"]))

    def jobs(self, *statuses):
        IG.IMG_JOBS[:] = [{"id": "j%d" % i, "status": s, "label": ""} for i, s in enumerate(statuses)]

    def test_cancel(self):
        intr = self.patch(C, "interrupt")
        self.jobs("running", "queued", "ok")
        IG.cancel("queued")
        self.assertEqual([j["status"] for j in IG.IMG_JOBS], ["running", "cancelled", "ok"])
        intr.assert_not_called()
        IG.cancel("j0")
        self.assertTrue(IG.IMG_JOBS[0]["cancel"])
        intr.assert_called_once()                                 # a running job: ComfyUI is interrupted right away
        self.jobs("ok", "queued")
        IG.cancel()
        self.assertEqual(IG.IMG_JOBS[1]["status"], "cancelled")
        self.assertEqual(intr.call_count, 1)

    def test_state(self):
        self.patch(img_library, "STATE", {"rev": 7})
        p = {"width": 512, "height": 256, "model": "klein-4b", "prompt": "p" * 200}
        base = {"label": "", "pct": 0, "img_idx": 0, "count": 1, "step": 0, "steps": 4, "items": [], "wall_s": 0, "vram_peak": 1.0, "ram_peak": 2.0,
                "t0": None, "t1": None, "error": "", "error_key": "", "error_params": {}, "hint_key": "", "detail": "", "params": p}
        IG.IMG_JOBS[:] = [{**base, "id": "a", "status": "ok"}, {**base, "id": "b", "status": "running"}, {**base, "id": "c", "status": "queued"}]
        C.WATCH["cur"] = {"active": True, "vram_peak": 9.876, "ram_peak": 5.55}
        s = IG.state()
        self.assertEqual((s["running"], s["queued"], s["lib_rev"]), ("b", 1, 7))
        self.assertEqual([(j["id"], j["vram_peak"]) for j in s["jobs"]], [("c", 1.0), ("b", 9.88), ("a", 1.0)])
        self.assertEqual(len(s["jobs"][0]["prompt"]), 120)

    def test_worker(self):
        class Stop(BaseException):
            pass
        IG.IMG_JOBS[:] = [{"id": "a", "status": "queued"}]
        acq = iter([False, True])
        self.patch(IG.IMG_COND, "wait")
        rel = self.patch(C, "release")
        with mock.patch.object(C, "acquire", side_effect=lambda o: next(acq)), mock.patch.object(IG.time, "sleep") as sl, \
                mock.patch.object(IG, "_run_job", side_effect=Stop), self.assertRaises(Stop):
            IG.worker()
        sl.assert_called_once_with(1.5)
        rel.assert_called_once_with("image")
        IG.IMG_JOBS[:] = []
        IG.IMG_COND.wait.side_effect = lambda timeout: IG.IMG_JOBS.append({"id": "late", "status": "queued"})
        with mock.patch.object(C, "acquire", return_value=True), mock.patch.object(IG, "_run_job", side_effect=Stop), self.assertRaises(Stop):
            IG.worker()


# ---------------------------------------------------------------- _run_job against a fake ComfyUI
class FakeComfy:
    """C.api stand in: /prompt stores the graph and writes the SaveImage output, /history answers on the next poll."""

    def __init__(self, out_dir, fail=None, on_prompt=None):
        self.out, self.fail, self.on_prompt = out_dir, fail, on_prompt
        self.graphs, self.calls, self.n = [], [], 0

    def __call__(self, path, data=None, timeout=10, port=None):
        self.calls.append(path)
        if path == "/prompt":
            g = data["prompt"]
            self.graphs.append(g)
            self.n += 1
            pid = "pid%d" % self.n
            prefix = g["13"]["inputs"]["filename_prefix"]
            sub, name = prefix.rsplit("/", 1)
            png(os.path.join(self.out, sub, name + "_00001_.png"), (g["7"]["inputs"]["width"] // 8, g["7"]["inputs"]["height"] // 8))
            self.last = (pid, sub, name + "_00001_.png")
            if self.on_prompt:
                self.on_prompt(self.n)
            return {"prompt_id": pid}
        if path.startswith("/history/"):
            pid, sub, fn = self.last
            if self.fail:
                return {pid: {"status": {"status_str": "error", "messages": [["execution_start", {}],
                              ["execution_error", {"node_type": "SamplerCustomAdvanced", "exception_type": "torch.OutOfMemoryError",
                                                   "exception_message": self.fail}]]}, "outputs": {}}}
            return {pid: {"status": {"status_str": "success", "messages": []},
                          "outputs": {"13": {"images": [{"filename": fn, "subfolder": sub, "type": "output"}]}}}}
        if path == "/queue":
            return {"queue_running": []}
        return {}


class TestRunJob(QueueCase):
    def setUp(self):
        super().setUp()
        self.out, self.inp = self.p("comfy_out"), self.p("comfy_in")
        self.patch(C, "OUT", self.out)
        self.patch(C, "INP", self.inp)
        self.patch(C, "current_resources", return_value={"vram_used": 1.0, "ram_avail": 30.0})
        self.alive = self.patch(C, "server_alive", return_value=True)
        self.ensure = self.patch(C, "ensure_server", return_value=False)
        self.free = self.patch(C, "free_comfy_vram", return_value=True)
        self.patch(C, "ws_reset")
        self.intr = self.patch(C, "interrupt")
        self.stop = self.patch(C, "stop_server")
        self.patch(C, "tail_server_log", return_value="log tail")
        self.patch(IG.time, "sleep")
        self.patch(IG, "_model_files", return_value=dict(FILES))
        self.patch(IG, "comfy_version", return_value="0.42.0")
        self.patch(IG, "_studio_version", return_value="0.8.5")
        self.patch(C, "SRV", {**C.SRV, "port": 8189, "args": "--lowvram"})
        self.added = []

        def add(src, **kw):
            self.assertTrue(os.path.isfile(src))
            self.added.append(dict(kw, src=src))
            if kw.get("move"):
                os.remove(src)
            return {"id": "lib%d" % len(self.added), "source": kw["source"]}
        self.patch(img_library, "add_from_file", side_effect=add)
        png(self.p("r1.png"), (3000, 1000))
        png(self.p("s1.png"))
        items = {"r1": {"file": "r1.png", "name": "Ref"}, "bad": {"file": "../x"}, "s1": {"file": "s1.png"}, "sbad": {"file": "../y"}}
        self.patch(img_library, "get_item", side_effect=items.get)

        def safe(name):
            if name.startswith(".."):
                raise Msg("err.bad", "bad")
            return self.p(name)
        self.patch(img_library, "safe_file_path", side_effect=safe)
        self.tmp = self.p("job_tmp")
        os.makedirs(self.tmp)
        self.patch(IG.tempfile, "mkdtemp", return_value=self.tmp)

    def job(self, **raw):
        p = IG.normalize({"prompt": "a [1] fox", "seed_random": False, "count": 1, **raw})
        return {"id": "jid", "params": p, "status": "queued", "label": "", "pct": 0, "img_idx": 0, "step": 0, "items": [], "t0": None,
                "vram_peak": 0, "ram_peak": 0, "error": "", "cancel": False}

    def go(self, j, comfy=None):
        comfy = comfy or FakeComfy(self.out)
        with mock.patch.object(C, "api", side_effect=comfy):
            IG._run_job(j)
        return comfy

    def staged_left(self):
        return os.listdir(self.inp) if os.path.isdir(self.inp) else []

    def test_ok_with_refs_pose_and_loras(self):
        self.patch(IG, "_resolve_lora", side_effect=lambda n: n if n == "mine.safetensors" else "")
        self.patch(pose, "people_at", return_value=[])
        self.patch(pose, "render", return_value=Image.new("RGB", (64, 48)))
        self.patch(pose, "reference_prompt", side_effect=lambda pr, i, refs: "%s, pose from [%d]" % (pr, i))
        staged_sizes = []
        j = self.job(ref_ids=["r1", "bad", "missing"], lora1="mine.safetensors", lora2="gone.safetensors", lora2_strength=0.3,
                     count=2, seed=41, width=768, height=448)
        j["params"]["pose"] = {**pose.CTRL_DEF, "on": True, "doc": {"w": 100, "h": 100}}
        comfy = FakeComfy(self.out, on_prompt=lambda n: staged_sizes.extend(
            img_size(os.path.join(self.inp, f)) for f in sorted(os.listdir(self.inp))) if n == 1 else None)
        self.go(j, comfy)
        self.assertEqual((j["status"], j["label"], j["pct"], j["img_idx"], len(j["items"])), ("ok", "job.done", 100, 2, 2))
        self.assertEqual(len(comfy.graphs), 2)                      # one prompt per image
        g = comfy.graphs[0]
        self.assertEqual([comfy.graphs[k]["10"]["inputs"]["noise_seed"] for k in (0, 1)], [41, 42])
        self.assertEqual(g["4"]["inputs"]["text"], "a image 1 fox, pose from image 2")
        self.assertEqual([g[n]["inputs"]["image"] for n in ("40", "44")], ["studio_img_jid_0.png", "studio_img_jid_1.png"])
        self.assertEqual((g["20"]["inputs"]["lora_name"], "21" in g), ("mine.safetensors", False))     # unknown LoRA skipped
        self.assertEqual(staged_sizes[0], (1536, 512))              # 3000x1000 -> longest side 1536, /16, <= 1 MP
        self.assertEqual(self.staged_left(), [])                    # staged inputs removed afterwards
        self.assertEqual(self.ensure.call_args.args, (8189, "--lowvram"))
        self.assertEqual(self.free.call_count, 2)                   # before (LTX out) and after the batch (Klein out)
        self.assertEqual([a["source"] for a in self.added], ["generated", "generated"])
        meta = self.added[0]["meta"]
        self.assertEqual((meta["backend"], meta["backend_version"], meta["studio_version"], meta["seed"]), ("comfyui", "0.42.0", "0.8.5", 41))
        self.assertEqual((meta["refs"][0]["name"], meta["loras"]), ("Ref", [{"name": "mine.safetensors", "strength": 1.0}]))
        self.assertIn("pose", meta)
        self.assertTrue(all(a["move"] for a in self.added))
        self.assertFalse(os.path.exists(self.tmp))                  # temp folder cleaned up
        self.stop.assert_not_called()

    def test_pose_from_picture_random_seed_and_sigmas(self):
        self.patch(IG.drafts, "img_path", return_value="/x/p.png")
        fit = self.patch(pose, "fit_picture", return_value=Image.new("RGB", (32, 32)))
        self.patch(pose, "reference_prompt", return_value="posed [1]")
        self.patch(IG.random, "randint", return_value=987654)
        self.alive.return_value = False                             # cold: nothing to free before the start
        j = self.job(seed_random=True, sigmas="1.0, 0.4, 0.0")
        j["params"]["pose"] = {**pose.CTRL_DEF, "on": True, "source": "image", "image": "p.png"}
        comfy = FakeComfy(self.out)
        self.alive.side_effect = [False] + [True] * 50
        self.go(j, comfy)
        fit.assert_called_once_with("/x/p.png", 960, 544)
        g = comfy.graphs[0]
        self.assertEqual((g["10"]["inputs"]["noise_seed"], g["8"]["class_type"], g["4"]["inputs"]["text"]), (987654, "ManualSigmas", "posed image 1"))
        self.assertEqual(self.added[0]["meta"]["sigmas"], "1.0, 0.4, 0.0")
        self.assertEqual(self.free.call_count, 1)

    def test_faceswap_in_generated_drops_originals(self):
        def cli(payload, timeout=120):
            self.assertEqual(payload["op"], "swap_batch")
            self.assertEqual((payload["device"], payload["source_paths"]), ("auto", [self.p("s1.png")]))
            res = []
            for t in payload["targets"]:
                png(t["out_path"])
                res.append({"ok": True, "out_path": t["out_path"], "swapped": 1, "detected": 1})
            return {"ok": True, "results": res}
        self.patch(IG, "_run_faceswap_cli", side_effect=cli)
        j = self.job(count=2, faceswap={"enabled": True, "source_ids": ["s1", "sbad", "nope"], "keep_original": False})
        self.go(j)
        self.assertEqual(j["status"], "ok")
        self.assertEqual([a["source"] for a in self.added], ["faceswap", "faceswap"])
        self.assertEqual(self.added[0]["meta"]["faceswap"]["info"], {"swapped": 1, "detected": 1})
        self.assertEqual([f for _, _, fs in os.walk(self.out) for f in fs], [])          # originals gone from ComfyUI's output

    def test_faceswap_keeps_originals_and_survives_a_failing_swap(self):
        calls = []

        def cli(payload, timeout=120):
            calls.append(payload)
            if len(calls) == 1:                                     # references first (swap_in_source), on the CPU
                self.assertEqual(payload["device"], "cpu")
                png(payload["targets"][0]["out_path"], (64, 64), (200, 0, 0))
                return {"ok": True, "results": [{"ok": True, "swapped": 1}]}
            raise Msg("err.faceswap_failed", "Face Swap failed")
        self.patch(IG, "_run_faceswap_cli", side_effect=cli)
        seen = []
        comfy = FakeComfy(self.out, on_prompt=lambda n: seen.append(img_pixel(os.path.join(self.inp, "studio_img_jid_0.png"))))
        j = self.job(ref_ids=["r1"], faceswap={"enabled": True, "source_ids": ["s1"], "swap_in_source": True})
        self.go(j, comfy)
        self.assertEqual(seen, [(200, 0, 0)])                       # the swapped reference went to ComfyUI
        self.assertEqual((j["status"], [a["source"] for a in self.added]), ("ok", ["generated"]))
        self.assertEqual(j["detail"], "Face Swap failed")

    def test_faceswap_partial_result(self):
        def cli(payload, timeout=120):
            png(payload["targets"][0]["out_path"])
            return {"ok": True, "results": [{"ok": True}, {"ok": False, "error": "no face"}]}
        self.patch(IG, "_run_faceswap_cli", side_effect=cli)
        j = self.job(count=2, faceswap={"enabled": True, "source_ids": ["s1"], "keep_original": False})
        self.go(j)
        self.assertEqual([a["source"] for a in self.added], ["faceswap", "generated"])      # the failed one keeps its original

    def test_cancel_during_batch_keeps_finished_images(self):
        j = self.job(count=3, faceswap={"enabled": True, "source_ids": ["s1"], "keep_original": False})
        cli = self.patch(IG, "_run_faceswap_cli")
        self.go(j, FakeComfy(self.out, on_prompt=lambda n: j.update(cancel=True) if n == 2 else None))
        self.assertEqual((j["status"], [a["source"] for a in self.added]), ("cancelled", ["generated"]))   # image 1 kept, unswapped
        cli.assert_not_called()
        self.assertEqual([f for _, _, fs in os.walk(self.out) for f in fs if f.startswith("jid_1")], ["jid_1_00001_.png"])   # comfy's own
        j = self.job(count=1, faceswap={"enabled": True, "source_ids": ["s1"]})

        def swap_then_cancel(payload, timeout=120):
            j["cancel"] = True                                      # clicked while the swap process runs
            png(payload["targets"][0]["out_path"])
            return {"ok": True, "results": [{"ok": True}]}
        IG._run_faceswap_cli.side_effect = swap_then_cancel
        self.added.clear()
        self.go(j)
        self.assertEqual((j["status"], [a["source"] for a in self.added]), ("cancelled", ["generated", "faceswap"]))
        j = self.job(count=1, faceswap={"enabled": True, "source_ids": ["s1"]})
        self.added.clear()

        class CancelAfter(FakeComfy):
            def __call__(self, path, data=None, **kw):
                r = super().__call__(path, data, **kw)
                if path.startswith("/history/"):
                    j["cancel"] = True                              # done generating, cancel before the swap starts
                return r
        IG._run_faceswap_cli.reset_mock()
        self.go(j, CancelAfter(self.out))
        self.assertEqual((j["status"], [a["source"] for a in self.added]), ("cancelled", ["generated"]))
        IG._run_faceswap_cli.assert_not_called()

    def test_comfy_execution_error(self):
        j = self.job()
        self.go(j, FakeComfy(self.out, fail="CUDA out of memory. Tried to allocate"))
        self.assertEqual((j["status"], j["error_key"], j["label"]), ("error", "err.vram_oom", "job.failed"))
        self.assertIn("SamplerCustomAdvanced", j["detail"] + j["error"])
        self.assertEqual(self.free.call_count, 2)                   # freed again although the job failed
        self.assertEqual(self.staged_left(), [])

    def test_error_keeps_images_waiting_for_the_face_swap(self):
        cli = self.patch(IG, "_run_faceswap_cli")
        j = self.job(count=3, faceswap={"enabled": True, "source_ids": ["s1"], "keep_original": False})
        comfy = FakeComfy(self.out)
        comfy.on_prompt = lambda n: setattr(comfy, "fail", "CUDA out of memory" if n == 3 else None)
        self.go(j, comfy)
        self.assertEqual((j["status"], [a["source"] for a in self.added]), ("error", ["generated", "generated"]))
        self.assertEqual(len(j["items"]), 2)
        cli.assert_not_called()

    def test_comfy_exits(self):
        self.alive.side_effect = [True] + [False] * 10
        j = self.job()
        self.go(j)
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.comfy_exited"))

    def test_missing_output_and_missing_model(self):
        class NoOut(FakeComfy):
            def __call__(self, path, data=None, **kw):
                r = super().__call__(path, data, **kw)
                if path.startswith("/history/"):
                    for v in r.values():
                        v["outputs"] = {}
                return r
        j = self.job()
        self.go(j, NoOut(self.out))
        self.assertEqual(j["error_key"], "err.output_missing")
        IG._model_files.return_value = {**FILES, "text_encoders": ""}
        j = self.job()
        comfy = self.go(j)
        self.assertEqual((j["status"], j["error_key"], comfy.calls), ("error", "err.flux_model_missing", []))
        self.ensure.assert_called_once()                            # only by the first job

    def test_cancel_while_waiting(self):
        j = self.job(ref_ids=["r1"])
        comfy = FakeComfy(self.out, on_prompt=lambda n: j.update(cancel=True))
        self.go(j, comfy)
        self.assertEqual((j["status"], j["label"]), ("cancelled", "job.cancelled"))
        self.intr.assert_called()
        self.assertIn("/queue", comfy.calls)
        self.assertEqual(self.staged_left(), [])
        self.assertEqual(self.added, [])

    def test_cancel_before_start_and_stuck_queue(self):
        j = self.job()
        j["cancel"] = True
        comfy = self.go(j)
        self.assertEqual((j["status"], comfy.calls), ("cancelled", []))
        self.ensure.assert_not_called()

        class Stuck(FakeComfy):
            def __call__(self, path, data=None, **kw):
                if path == "/queue" and data is None:
                    return {"queue_running": [1]}
                return super().__call__(path, data, **kw)
        j = self.job()
        self.go(j, Stuck(self.out, on_prompt=lambda n: j.update(cancel=True)))
        self.assertEqual(j["status"], "cancelled")
        self.stop.assert_called_once()                              # ComfyUI ignored the interrupt for 6 s

    def test_timeout(self):
        clock = iter(range(0, 100000, 1000))
        self.patch(IG.time, "time", side_effect=lambda: next(clock))

        class Never(FakeComfy):
            def __call__(self, path, data=None, **kw):
                r = super().__call__(path, data, **kw)
                return {} if path.startswith("/history/") else r
        j = self.job()
        self.go(j, Never(self.out))
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.timeout"))

    def test_progress_from_websocket(self):
        j = self.job(count=2)
        snaps = []

        class Prog(FakeComfy):
            polls = 0

            def __call__(self, path, data=None, **kw):
                if path.startswith("/history/"):
                    Prog.polls += 1
                    if Prog.polls == 1:
                        return {}
                    snaps.append((j["label"], j["step"], j["pct"]))
                return super().__call__(path, data, **kw)
        with mock.patch.dict(C.WS, {"node": "11", "value": 2, "max": 4}):
            self.go(j, Prog(self.out))
        self.assertEqual(snaps[0][:2], ("img.phase_generating", 2))
        self.assertAlmostEqual(snaps[0][2], round(10 + 0.25 * 85, 1))


# ---------------------------------------------------------------- Face Swap CLI
class TestFaceswap(QueueCase):
    def run_cli(self, stdout="", stderr="", py="py.exe"):
        res = types.SimpleNamespace(stdout=stdout, stderr=stderr)
        self.patch(IG, "_faceswap_python", return_value=py)
        return self.patch(IG.subprocess, "run", return_value=res)

    def test_cli(self):
        run = self.run_cli('noise\n{"ok": true, "faces": 2}\n')
        self.assertEqual(IG._run_faceswap_cli({"op": "detect"}), {"ok": True, "faces": 2})
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), {"op": "detect"})
        self.assertEqual((run.call_args.args[0], run.call_args.kwargs["timeout"]), (["py.exe", IG.FACESWAP_SCRIPT], 120))
        mock.patch.stopall()
        for out, err, key, msg in (('{"ok": false, "error": "no face"}', "", "err.faceswap_failed_reason", "Face Swap failed: no face"),
                                   ('{"ok": false}', "", "err.faceswap_failed", "Face Swap failed"),
                                   ("not json", "trace", "err.faceswap_failed", "Face Swap failed"), ("", "", "err.faceswap_failed", "Face Swap failed")):
            with self.subTest(out=out):
                self.run_cli(out, err)
                with self.assertRaises(Msg) as cm:
                    IG._run_faceswap_cli({})
                self.assertEqual((cm.exception.key, cm.exception.text), (key, msg))
                if key == "err.faceswap_failed_reason":
                    self.assertEqual(cm.exception.params, {"reason": "no face"})
        self.run_cli(py="")
        with self.assertRaises(Msg) as cm:
            IG._run_faceswap_cli({})
        self.assertEqual(cm.exception.key, "err.faceswap_python_missing")

    def test_batch_payload(self):
        cli = self.patch(IG, "_run_faceswap_cli", return_value={"ok": True, "results": [{"ok": True}]})
        self.assertEqual(IG._run_faceswap_batch({}, []), [])
        cli.assert_not_called()
        res = IG._run_faceswap_batch({"source_paths": ["s"], "faces_index": [1], "upscaler": "x4"}, [("t1", "o1"), ("t2", "o2")], device="cpu")
        self.assertEqual(res, [{"ok": True}])
        pl = cli.call_args.args[0]
        self.assertEqual((pl["op"], pl["targets"], pl["faces_index"], pl["upscaler"], pl["device"], cli.call_args.kwargs["timeout"]),
                         ("swap_batch", [{"target_path": "t1", "out_path": "o1"}, {"target_path": "t2", "out_path": "o2"}], [1], "x4", "cpu", 240))

    def test_detect(self):
        self.patch(img_library, "item_file_path", return_value="/img/a.png")
        cli = self.patch(IG, "_run_faceswap_cli", return_value={"ok": True})
        IG.faceswap_detect("a", "left_to_right")
        cli.assert_called_once_with({"op": "detect", "image_path": "/img/a.png", "face_order": "left_to_right"})

    def test_run(self):
        items = {"t": {"id": "t", "file": "t.png", "name": "Pic", "category": "people", "tags": ["x"], "meta": {"k": 1}},
                 "s": {"id": "s", "file": "s.png"}}
        self.patch(img_library, "get_item", side_effect=items.get)
        self.patch(img_library, "safe_file_path", side_effect=lambda n: "/lib/" + n)
        added = self.patch(img_library, "add_from_file", return_value={"id": "new"})
        outs = []

        def cli(payload):
            outs.append(payload)
            self.assertTrue(os.path.isfile(payload["out_path"]))
            return {"ok": True, "swapped": 1}
        self.patch(IG, "_run_faceswap_cli", side_effect=cli)
        r = IG.faceswap_run("t", ["s", "zz"], faces_index="1", face_order="weird", face_restorer="x", restore_visibility=3, upscale_scale=0)
        self.assertEqual(r, {"item": {"id": "new"}, "info": {"ok": True, "swapped": 1}})
        pl = outs[0]
        self.assertEqual((pl["source_paths"], pl["faces_index"], pl["face_order"], pl["face_restorer"], pl["restore_visibility"], pl["upscale_scale"]),
                         (["/lib/s.png"], [1], "largest", "GFPGAN", 1.0, 1.0))
        kw = added.call_args.kwargs
        self.assertEqual((kw["category"], kw["name"], kw["meta"]["k"], kw["meta"]["faceswap"]["source_ids"]), ("people", "Pic (Face Swap)", 1, ["s"]))
        self.assertFalse(os.path.exists(pl["out_path"]))           # temp output removed
        IG._run_faceswap_cli.side_effect = lambda payload: {"ok": True, "swapped": 0}
        with self.assertRaises(Msg) as cm:
            IG.faceswap_run("t", ["s"])
        self.assertEqual(cm.exception.key, "err.faceswap_no_target_face")
        with self.assertRaises(Msg) as cm:
            IG.faceswap_run("t", ["zz"])
        self.assertEqual(cm.exception.key, "err.faceswap_no_source")
        with self.assertRaises(Msg) as cm:
            IG.faceswap_run("missing", ["s"])
        self.assertEqual(cm.exception.key, "err.not_found")


class TestFaceswapEngineBatch(TmpCase):
    """faceswap_engine's swap_batch op with a fake engine: one model load for every target, per target errors."""

    def run_main(self, req, engine):
        import faceswap_engine as FE
        out = io.StringIO()
        with mock.patch.object(FE, "FaceSwapEngine", return_value=engine), mock.patch.object(FE.sys, "stdin", io.StringIO(json.dumps(req))), \
                contextlib.redirect_stdout(out):
            try:
                FE._cli_main()
            except SystemExit:
                pass
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def test_swap_batch(self):
        calls = []

        class Eng:
            def swap_faces(self, srcs, tgt, **kw):
                calls.append(kw["device"])
                if tgt.size == (9, 9):
                    raise ValueError("no face")
                return tgt, {"swapped": 1}

            def unload_gfpgan(self):
                calls.append("unload")
        src, t1, t2 = png(self.p("s.png")), png(self.p("t1.png")), png(self.p("t2.png"), (9, 9))
        req = {"op": "swap_batch", "source_paths": [src, self.p("nope.png")], "device": "cpu",
               "targets": [{"target_path": t1, "out_path": self.p("o", "1.png")}, {"target_path": t2, "out_path": self.p("o", "2.png")}]}
        res = self.run_main(req, Eng())
        self.assertTrue(res["ok"])
        self.assertEqual([r["ok"] for r in res["results"]], [True, False])
        self.assertEqual((res["results"][0]["swapped"], res["results"][1]["error"]), (1, "ValueError: no face"))
        self.assertTrue(os.path.isfile(self.p("o", "1.png")))
        self.assertEqual(calls, ["cpu", "cpu", "unload"])
        os.remove(t1)                                               # the file was not left open
        res = self.run_main({**req, "source_paths": []}, Eng())
        self.assertFalse(res["ok"])

    def test_auto_device(self):
        import faceswap_engine as FE
        devs = []

        class Eng:
            def swap_faces(self, srcs, tgt, **kw):
                devs.append(kw["device"])
                return tgt, {}

            def unload_gfpgan(self):
                pass
        req = {"op": "swap_batch", "source_paths": [png(self.p("s.png"))], "device": "auto",
               "targets": [{"target_path": png(self.p("t.png")), "out_path": self.p("o.png")}]}
        fake = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
        with mock.patch.dict(sys.modules, {"torch": fake}):
            self.run_main(req, Eng())
        with mock.patch.dict(sys.modules, {"torch": None}):           # no torch at all: CPU
            self.run_main(req, Eng())
        self.assertEqual(devs, ["cuda", "cpu"])


if __name__ == "__main__":
    unittest.main()
