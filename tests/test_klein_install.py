"""FLUX.2 Klein in ComfyUI, installer side: snapshot discovery for the conversion, the model scan, the soft image node
check of probe_comfyui, and installer/klein_convert.py on tiny tensors in temp folders (no ComfyUI import, no GPU)."""
import json, os, shutil, sys, tempfile, unittest
from unittest import mock

STUDIO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, STUDIO)
from installer import klein_convert as KC, models as M, probes as P


class Tmp(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_klein_")
        self.addCleanup(shutil.rmtree, self.td, True)
        p = mock.patch.object(os.path, "expanduser", side_effect=lambda x: self.p("home"))     # never the real ~/.cache
        p.start()
        self.addCleanup(p.stop)

    def p(self, *parts):
        return os.path.join(self.td, *parts)

    def mk(self, *parts, data=b"x"):
        f = self.p(*parts)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as fh:
            fh.write(data)
        return f


SPEC = {"id": "flux2_klein_4b", "name": "Klein", "comfy_subdir": "diffusion_models", "filenames": ["flux-2-klein-4b.safetensors"],
        "min_bytes": 1, "convert_from": {"hf_repo": "black-forest-labs/FLUX.2-klein-4B", "part": "transformer"}}


class TestSnapshotDiscovery(Tmp):
    def snapshot(self, root, name="abc", parts=("transformer",)):
        base = os.path.join(root, "models--black-forest-labs--FLUX.2-klein-4B", "snapshots", name)
        for part in parts:
            self.mk(base, M.CONVERT_PART_FILES[part])
        return base

    def test_find(self):
        hub = self.p("hf", "hub")
        self.assertEqual(M.find_convert_snapshot(SPEC, self.p("hf")), "")
        snap = self.snapshot(hub)
        self.assertEqual(M.find_convert_snapshot(SPEC, self.p("hf")), snap)               # HF_HOME/hub
        self.assertEqual(M.find_convert_snapshot(SPEC, "", [hub]), snap)                  # a model search path
        self.assertEqual(M.find_convert_snapshot({**SPEC, "convert_from": {"hf_repo": "x/y", "part": "transformer"}}, self.p("hf")), "")
        self.assertEqual(M.find_convert_snapshot({**SPEC, "convert_from": {"hf_repo": "black-forest-labs/FLUX.2-klein-4B", "part": "vae"}},
                                                 self.p("hf")), "")                      # that part is not in the snapshot
        self.assertEqual(M.find_convert_snapshot({**SPEC, "convert_from": {}}, self.p("hf")), "")
        default = self.snapshot(os.path.join(self.p("home"), ".cache", "huggingface", "hub"), parts=("vae",))
        vae = {**SPEC, "convert_from": {"hf_repo": "black-forest-labs/FLUX.2-klein-4B", "part": "vae"}}
        self.assertEqual(M.find_convert_snapshot(vae, ""), default)                       # ~/.cache/huggingface/hub

    def test_scan_reports_convert_source(self):
        snap = self.snapshot(self.p("hf", "hub"))
        man = {"models": [SPEC, {**SPEC, "id": "other", "convert_from": None, "filenames": ["o.safetensors"]}]}
        res = {m["id"]: m for m in M.scan_models([], "", self.p("hf"), man)["models"]}
        self.assertEqual((res["flux2_klein_4b"]["found"], res["flux2_klein_4b"]["convert_source"]), (False, snap))
        self.assertEqual(res["other"]["convert_source"], "")
        comfy = self.p("comfy")
        self.mk("comfy", "models", "diffusion_models", "flux-2-klein-4b.safetensors", data=b"x" * 64)
        with mock.patch.object(M, "model_file_problem", return_value=""):
            res = {m["id"]: m for m in M.scan_models([], comfy, self.p("hf"), man)["models"]}
        self.assertEqual((res["flux2_klein_4b"]["found"], res["flux2_klein_4b"]["convert_source"]), (True, ""))   # found: nothing to convert


class TestImageNodeProbe(Tmp):
    def comfy(self, clip_types='"ltxv", "flux2"', extra_nodes=("Flux2Scheduler", "EmptyFlux2LatentImage")):
        self.mk("comfy", "main.py")
        os.makedirs(self.p("comfy", "comfy"), exist_ok=True)
        self.mk("comfy", "nodes.py", data=('class UNETLoader:\n    "type": ([%s],)\nNODE_CLASS_MAPPINGS = {"CLIPLoader": 1}\n' % clip_types).encode())
        self.mk("comfy", "comfy_extras", "nodes_flux.py", data="".join('class %s(io.ComfyNode):\n' % n for n in extra_nodes).encode())
        return self.p("comfy")

    def man(self):
        return {"comfyui": {"required_native_nodes": [], "custom_nodes": [], "image_known_good_version": "0.42.0",
                            "image_native_nodes": ["UNETLoader", "CLIPLoader", "Flux2Scheduler", "EmptyFlux2LatentImage"],
                            "image_clip_type": "flux2"}}

    def test_all_there(self):
        res = P.probe_comfyui(self.comfy(), manifest=self.man())
        self.assertTrue(res["ok"])
        self.assertEqual((res["image_nodes_ok"], res["missing_image_nodes"], res["image_known_good_version"]), (True, [], "0.42.0"))

    def test_old_comfy_is_only_a_warning(self):
        res = P.probe_comfyui(self.comfy(clip_types='"ltxv"', extra_nodes=("EmptyFlux2LatentImage",)), manifest=self.man())
        self.assertTrue(res["ok"])                                   # video still works: never a blocker
        self.assertEqual(res["missing_image_nodes"], ["Flux2Scheduler", "CLIPLoader type flux2"])
        self.assertFalse(res["image_nodes_ok"])
        self.assertFalse(P._clip_type_known(self.p("nowhere"), "flux2"))

    def test_real_manifest_lists_core_nodes_only(self):
        man = P.load_manifest()["comfyui"]
        self.assertIn("ReferenceLatent", man["image_native_nodes"])
        self.assertEqual(man["image_clip_type"], "flux2")
        self.assertFalse([c for c in man["custom_nodes"] if "flux" in c["id"].lower()])     # nothing to fetch for Klein


class TestEnvKeepsFluxPython(Tmp):
    def test_installer_no_longer_writes_but_keeps_it(self):
        from installer import envfile
        env = self.mk("studio", ".env", data=b'STUDIO_FLUX_PYTHON=F:\\venv\\Scripts\\python.exe\nCOMFYUI_PORT=8189\n')
        envfile.write_env_file(env, {"COMFYUI_PORT": "8190"}, installer_version="1", studio_version="0", preserve_unknown=True,
                               create_backup=False)
        vals = envfile.read_env_file(env)[0]
        self.assertEqual((vals["STUDIO_FLUX_PYTHON"], vals["COMFYUI_PORT"]), ("F:\\venv\\Scripts\\python.exe", "8190"))


class TestConverter(Tmp):
    def setUp(self):
        super().setUp()
        import torch
        self.torch = torch

    def test_key_mapping_and_fused_parts(self):
        t = self.torch
        sd = {"x.w": t.ones(2), "q": t.full((2, 3), 1.0), "k": t.full((2, 3), 2.0), "v": t.full((2, 3), 3.0), "scale": t.tensor([1.0, 2.0])}
        key_map = {"x.w": "img_in.weight", "k": ("qkv", (0, 2, 2)), "q": ("qkv", (0, 0, 2)), "v": ("qkv", (0, 4, 2)),
                   "scale": ("final.scale", None, lambda w: w * 10)}
        out = KC.convert_transformer_sd(list(sd), sd.__getitem__, key_map)
        self.assertEqual(sorted(out), ["final.scale", "img_in.weight", "qkv"])
        self.assertEqual(out["qkv"][:, 0].tolist(), [1.0, 1.0, 2.0, 2.0, 3.0, 3.0])          # concatenated in offset order
        self.assertEqual(out["final.scale"].tolist(), [10.0, 20.0])
        with self.assertRaises(ValueError):
            KC.convert_transformer_sd(["nope"], sd.__getitem__, key_map)
        self.assertEqual(KC.count_blocks(["transformer_blocks.0.a", "transformer_blocks.1.b", "transformer_blocks.3.c"], "transformer_blocks.{}."), 2)
        self.assertEqual(KC.EXTRA_KEYS["time_guidance_embed.timestep_embedder.linear_1.weight"], "time_in.in_layer.weight")

    def snapshot(self):
        from safetensors.torch import save_file
        t = self.torch
        snap = self.p("snap")
        os.makedirs(os.path.join(snap, "transformer"))
        save_file({"x_embedder.weight": t.zeros(4, 2), "q": t.ones(2, 2)}, os.path.join(snap, "transformer", "diffusion_pytorch_model.safetensors"))
        os.makedirs(os.path.join(snap, "text_encoder"))
        save_file({"a": t.ones(1)}, os.path.join(snap, "text_encoder", "model-00001-of-00002.safetensors"))
        save_file({"b": t.zeros(1)}, os.path.join(snap, "text_encoder", "model-00002-of-00002.safetensors"))
        with open(os.path.join(snap, "text_encoder", "model.safetensors.index.json"), "w") as f:
            json.dump({"weight_map": {"a": "model-00001-of-00002.safetensors", "b": "model-00002-of-00002.safetensors"}}, f)
        os.makedirs(os.path.join(snap, "vae"))
        save_file({"v": t.ones(1)}, os.path.join(snap, "vae", "diffusion_pytorch_model.safetensors"))
        return snap

    def test_main_end_to_end(self):
        from safetensors import safe_open
        snap = self.snapshot()
        self.assertEqual(KC.header(os.path.join(snap, "transformer", "diffusion_pytorch_model.safetensors"))["q"]["shape"], [2, 2])
        out = self.p("models")
        old_path = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), old_path))
        with mock.patch.object(KC, "build_map", return_value={"x_embedder.weight": "img_in.weight", "q": "double_blocks.0.q"}) as bm:
            self.assertEqual(KC.main(["--comfy", self.p("comfy"), "--snapshot", snap, "--out", out]), 0)
        self.assertEqual(bm.call_args.args[1], 4)                                          # hidden size from x_embedder
        names = {sub: os.listdir(os.path.join(out, sub)) for sub in ("diffusion_models", "text_encoders", "vae")}
        self.assertEqual(names, {"diffusion_models": ["flux-2-klein-4b.safetensors"], "text_encoders": ["qwen_3_4b.safetensors"],
                                 "vae": ["flux2-vae.safetensors"]})                       # no .tmp left behind
        with safe_open(os.path.join(out, "diffusion_models", "flux-2-klein-4b.safetensors"), "pt") as f:
            self.assertEqual(sorted(f.keys()), ["double_blocks.0.q", "img_in.weight"])
        with safe_open(os.path.join(out, "text_encoders", "qwen_3_4b.safetensors"), "pt") as f:
            self.assertEqual(sorted(f.keys()), ["a", "b"])
        self.assertIn(os.path.abspath(self.p("comfy")), sys.path)

    def test_single_part_and_missing_part(self):
        snap = self.snapshot()
        out = self.p("models")
        old_path = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), old_path))
        self.assertEqual(KC.main(["--comfy", self.td, "--snapshot", snap, "--out", out, "--part", "vae"]), 0)
        self.assertEqual(os.listdir(out), ["vae"])
        shutil.rmtree(os.path.join(snap, "text_encoder"))
        self.assertEqual(KC.snapshot_parts(snap), {"transformer": True, "text_encoder": False, "vae": True})
        with self.assertRaises(SystemExit):
            KC.main(["--comfy", self.td, "--snapshot", snap, "--out", out, "--part", "text_encoder"])


if __name__ == "__main__":
    unittest.main()
