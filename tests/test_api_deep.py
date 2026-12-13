"""Deep integration & edge-case tests for Image Library, Klein Multi-Ref, Sampling, and Face-Swap."""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _make_data_url(w=128, h=128, color=(100, 150, 200), fmt="PNG"):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, fmt)
    mime = "jpeg" if fmt == "JPEG" else fmt.lower()
    return f"data:image/{mime};base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class TestDeepImageLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_deep_lib_")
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

    def test_upload_formats_bulk_and_cleanup(self):
        import img_library
        from common import Msg

        it_png = img_library.add_upload("a.png", _make_data_url(160, 90, fmt="PNG"), category="characters", tags="t1, t1, t2")
        it_jpg = img_library.add_upload("b.jpg", _make_data_url(90, 160, fmt="JPEG"), category="styles")
        it_webp = img_library.add_upload("c.webp", _make_data_url(120, 120, fmt="WEBP"), category="scenes")

        self.assertEqual(it_png["tags"], ["t1", "t2"])
        self.assertTrue(os.path.isfile(os.path.join(img_library.THUMBS, it_png["thumb"])))
        self.assertTrue(os.path.isfile(os.path.join(img_library.DIR, it_jpg["file"])))
        self.assertTrue(os.path.isfile(os.path.join(img_library.DIR, it_webp["file"])))

        # Invalid upload rejected
        with self.assertRaises(Msg):
            img_library.add_upload("bad.txt", "data:text/plain;base64,aGVsbG8=")

        # Duplicate category slug gets disambiguated, builtin cannot be deleted
        c1 = img_library.category_create("My Style", "#112233")
        c2 = img_library.category_create("My Style", "#445566")
        self.assertNotEqual(c1["id"], c2["id"])
        with self.assertRaises(Msg):
            img_library.category_delete("generated")

        # Bulk move & tag
        moved = img_library.bulk_update([it_png["id"], it_jpg["id"]], category=c1["id"], add_tags=["batch1"])
        self.assertEqual(moved, 2)
        self.assertEqual(img_library.get_item(it_png["id"])["category"], c1["id"])
        self.assertIn("batch1", img_library.get_item(it_png["id"])["tags"])

        # Bulk delete removes files and thumbnails from disk
        removed = img_library.remove_many([it_png["id"], it_jpg["id"]])
        self.assertEqual(removed, 2)
        self.assertFalse(os.path.isfile(os.path.join(img_library.DIR, it_png["file"])))
        self.assertFalse(os.path.isfile(os.path.join(img_library.THUMBS, it_png["thumb"])))

        # Path traversal blocked
        with self.assertRaises(Msg):
            img_library.safe_file_path("../secret.png")


class TestDeepNormalize(unittest.TestCase):
    def test_clamping_and_validation(self):
        import image_gen
        from common import Msg

        with self.assertRaises(Msg):
            image_gen.normalize({"prompt": "   "})

        with self.assertRaises(Msg):
            image_gen.normalize({"prompt": "ok", "faceswap": {"enabled": True, "source_ids": []}})

        p = image_gen.normalize({
            "prompt": "test",
            "width": 1000,
            "height": 500,
            "steps": 99,
            "guidance": -5,
            "max_sequence_length": 4096,
            "lora1_strength": 5.0,
        })
        self.assertEqual(p["width"] % 32, 0)
        self.assertEqual(p["height"] % 32, 0)
        self.assertEqual(p["steps"], 12)
        self.assertEqual(p["guidance"], 0.0)
        self.assertNotIn("max_sequence_length", p)            # the ComfyUI graph has a fixed text encoder setup
        self.assertEqual(p["lora1_strength"], 2.0)


class TestDeepFaceSwap(unittest.TestCase):
    def test_edge_cases_and_gfpgan_quality(self):
        import faceswap_engine as fe
        if not fe.model_status()["available"]:
            self.skipTest("FaceSwap ONNX models not present")
        import importlib.util
        if importlib.util.find_spec("onnxruntime") is None:
            self.skipTest("onnxruntime is not installed in this Python (face swap runs in the Image Studio's Python)")

        import numpy as np
        from PIL import Image

        eng = fe.FaceSwapEngine()
        blank = Image.new("RGB", (256, 256), (40, 50, 60))

        # 1. No face in source -> ValueError
        with self.assertRaises(ValueError):
            eng.swap_faces([blank], blank)

        src_p = os.path.join(HERE, "img_library", "lib_d746bbbef6d9_5dc1.jpg")
        tgt_p = os.path.join(HERE, "img_library", "genera_431c827e7f.png")
        src2_p = os.path.join(HERE, "img_library", "genera_88f59029c5.png")
        if not (os.path.isfile(src_p) and os.path.isfile(tgt_p) and os.path.isfile(src2_p)):
            self.skipTest("Sample images missing")

        src1 = Image.open(src_p)
        src2 = Image.open(src2_p)
        tgt = Image.open(tgt_p)

        # 2. No face in target -> graceful swapped=0
        out_blank, info_blank = eng.swap_faces([src1], blank)
        self.assertEqual(info_blank["swapped"], 0)
        self.assertEqual(out_blank.size, (256, 256))

        # 3. Multi-source averaging + all faces (-1) + GFPGAN 1.0
        out_all, info_all = eng.swap_faces([src1, src2], tgt, faces_index=[-1], restore_visibility=1.0, color_match=True)
        self.assertEqual(info_all["swapped"], info_all["detected"])
        self.assertGreaterEqual(info_all["swapped"], 2)

        # Verify no extreme over-saturation / GFPGAN explosion
        arr_t = np.asarray(tgt, dtype=np.float32)
        arr_o = np.asarray(out_all, dtype=np.float32)
        mean_diff = float(np.abs(arr_t - arr_o).mean())
        self.assertGreater(mean_diff, 2.0)
        self.assertLess(mean_diff, 35.0)

        # 4. CodeFormer + RealESRGAN_x2plus (scale=1.0 visibility blend) + left_to_right order
        if fe.model_status()["codeformer_available"]:
            out_cf, info_cf = eng.swap_faces(
                [src1], tgt, faces_index=[1], face_order="left_to_right",
                face_restorer="CodeFormer", restore_visibility=0.7, codeformer_weight=0.5,
                upscaler="RealESRGAN_x2plus.pth" if "RealESRGAN_x2plus.pth" in fe.model_status()["upscalers"] else "None",
                upscale_scale=1.0, upscale_visibility=0.5,
            )
            self.assertEqual(info_cf["swapped"], 1)
            self.assertEqual(out_cf.size, tgt.size)


if __name__ == "__main__":
    unittest.main()
