"""Tests for unified Image Library, multi-ref prompt normalization, and standalone Face-Swap engine."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


class TestImageLibraryAndNormalize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_imglib_")
        import img_library
        self.orig = (img_library.LIB_FILE, img_library.DIR, img_library.THUMBS, img_library.LEGACY_IMG)
        img_library.LIB_FILE = os.path.join(self.tmp, "image_library.json")
        img_library.DIR = os.path.join(self.tmp, "img_library")
        img_library.THUMBS = os.path.join(img_library.DIR, "thumbs")
        img_library.LEGACY_IMG = os.path.join(self.tmp, "legacy")
        os.makedirs(img_library.LEGACY_IMG, exist_ok=True)
        img_library.STATE["items"] = []
        img_library.STATE["categories"] = [dict(c) for c in img_library.BUILTIN_CATEGORIES]
        img_library.STATE["rev"] = 0

    def tearDown(self):
        import img_library
        img_library.LIB_FILE, img_library.DIR, img_library.THUMBS, img_library.LEGACY_IMG = self.orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_v1_migration_and_categories(self):
        import img_library
        from PIL import Image
        legacy_png = os.path.join(img_library.LEGACY_IMG, "old_1.png")
        Image.new("RGB", (128, 128), (10, 20, 30)).save(legacy_png, "PNG")
        with open(img_library.LIB_FILE, "w", encoding="utf8") as f:
            json.dump([{"id": "old1", "file": "old_1.png", "w": 128, "h": 128, "prompt": "Test old", "seed": 7}], f)

        img_library.load()
        data = img_library.list_all()
        self.assertEqual(data["version"], 2)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["category"], "generated")
        self.assertTrue(os.path.isfile(os.path.join(img_library.DIR, "old_1.png")))
        self.assertTrue(os.path.isfile(os.path.join(img_library.THUMBS, "old1.webp")))

        cat = img_library.category_create("Portraits", "#ff00aa")
        img_library.update_item("old1", name="Hero", category=cat["id"], tags="face, hero", rating=1)
        it = img_library.get_item("old1")
        self.assertEqual(it["name"], "Hero")
        self.assertEqual(it["category"], cat["id"])
        self.assertEqual(it["tags"], ["face", "hero"])
        self.assertEqual(it["rating"], 1)

        img_library.category_delete(cat["id"])
        self.assertEqual(img_library.get_item("old1")["category"], "generated")

    def test_image_gen_normalize_refs_and_faceswap(self):
        import image_gen
        p = image_gen.normalize({
            "prompt": "[1] wearing [2]",
            "ref_ids": ["a", "b"],
            "sigmas": "1.0, 0.7, 0.4",
            "max_sequence_length": 768,
            "text_encoder_out_layers": "9, 18, 27",
            "lora1": "style.safetensors",
            "lora1_strength": 0.85,
            "faceswap": {"enabled": True, "source_ids": ["s1"], "faces_index": "0, 2", "restore_visibility": 0.8},
        })
        self.assertEqual(p["ref_ids"], ["a", "b"])
        self.assertEqual(p["sigmas_list"], [1.0, 0.7, 0.4])
        self.assertNotIn("max_sequence_length", p)            # old drafts still send these; ComfyUI does not use them
        self.assertNotIn("text_encoder_out_layers_list", p)
        self.assertEqual(p["lora1"], "style.safetensors")
        self.assertEqual(p["lora1_strength"], 0.85)
        self.assertEqual(p["faceswap"]["faces_index"], [0, 2])
        self.assertEqual(p["faceswap"]["restore_visibility"], 0.8)

        p_all = image_gen.normalize({
            "prompt": "test",
            "faceswap": {"enabled": True, "source_ids": ["s1"], "faces_index": "all"},
        })
        self.assertEqual(p_all["faceswap"]["faces_index"], [-1])


class TestFaceSwapModelPlacement(unittest.TestCase):
    """The installer tells users to put face swap models into <ComfyUI>\\models\\<comfy_subdir>: the engine must find them there."""

    def test_engine_finds_models_where_the_installer_places_them(self):
        import faceswap_engine as fe
        with open(os.path.join(HERE, "installer", "manifest.json"), encoding="utf8") as fh:
            man = json.load(fh)
        models = {m["id"]: m for m in man["models"]}
        keys = {"faceswap_inswapper": "swapper", "faceswap_det": "det", "faceswap_rec": "rec",
                "faceswap_gfpgan": "gfpgan", "faceswap_codeformer": "codeformer", "image_realesrgan": "upscalers"}
        tmp = tempfile.mkdtemp(prefix="vs_test_fsplace_")
        comfy = os.path.join(tmp, "ComfyUI")
        for mid in keys:
            m = models[mid]
            d = os.path.join(comfy, "models", *m["comfy_subdir"].split("/"))
            os.makedirs(d, exist_ok=True)
            open(os.path.join(d, m["filenames"][0]), "wb").close()
        clear = [k for k in os.environ if k.startswith("VIDEO_STUDIO_") and k.endswith("_MODEL")]
        clear += ["FACESWAP_MODEL_DIRS", "MODEL_SEARCH_PATHS"]
        saved = {k: os.environ.get(k) for k in clear + ["COMFYUI_DIR", "USERPROFILE", "HOME"]}
        old_here = fe.HERE
        try:
            for k in clear:
                os.environ.pop(k, None)
            os.environ["COMFYUI_DIR"] = comfy
            os.environ["USERPROFILE"] = os.environ["HOME"] = os.path.join(tmp, "home")
            fe.HERE = os.path.join(tmp, "studio")
            found = fe.discover_models()
        finally:
            fe.HERE = old_here
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            shutil.rmtree(tmp, ignore_errors=True)
        root = os.path.join(comfy, "models")
        for mid, key in keys.items():
            got = found[key]
            if isinstance(got, dict):
                got = got.get(models[mid]["filenames"][0], "")
            self.assertTrue(got and os.path.normcase(got).startswith(os.path.normcase(root)),
                            "%s not found under ComfyUI\\models\\%s (got %r)" % (mid, models[mid]["comfy_subdir"], got))


class TestFaceSwapPixelDiff(unittest.TestCase):
    def test_swap_changes_main_face_significantly(self):
        import faceswap_engine as fe
        if not fe.model_status()["available"]:
            self.skipTest("FaceSwap ONNX models not present")
        import importlib.util
        if importlib.util.find_spec("onnxruntime") is None:
            self.skipTest("onnxruntime is not installed in this Python (face swap runs in the Image Studio's Python)")
        src_p = os.path.join(HERE, "img_library", "lib_d746bbbef6d9_5dc1.jpg")
        tgt_p = os.path.join(HERE, "img_library", "genera_431c827e7f.png")
        if not (os.path.isfile(src_p) and os.path.isfile(tgt_p)):
            self.skipTest("Sample library images not present")

        import numpy as np
        from PIL import Image
        eng = fe.FaceSwapEngine()
        tgt = Image.open(tgt_p)
        faces = eng.detect_faces(tgt)
        self.assertGreaterEqual(len(faces), 1)
        # Largest face must be #0
        b0 = faces[0]["bbox"]
        area0 = (b0[2] - b0[0]) * (b0[3] - b0[1])
        for f in faces[1:]:
            bf = f["bbox"]
            self.assertGreaterEqual(area0, (bf[2] - bf[0]) * (bf[3] - bf[1]))

        out, info = eng.swap_faces([Image.open(src_p)], tgt, faces_index=[0], restore_visibility=0.7)
        self.assertEqual(info["swapped"], 1)
        x1, y1, x2, y2 = [int(v) for v in b0]
        diff_roi = np.abs(np.asarray(tgt, dtype=np.float32)[y1:y2, x1:x2] - np.asarray(out, dtype=np.float32)[y1:y2, x1:x2])
        self.assertGreater(float(diff_roi.mean()), 5.0)
        self.assertGreater(float(diff_roi.max()), 100.0)


if __name__ == "__main__":
    unittest.main()
