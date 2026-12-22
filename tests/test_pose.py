r"""Pose control: model, rendering <-> reading pose pictures, interpolation (Python and JS agree), job graphs.
Run:  venv\Scripts\python.exe video_studio\tests\test_pose.py"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C
import create
import image_gen
import pose
from common import Msg


def js(expr):
    """Evaluate an expression with PoseModel (static/pose_model.js) in node."""
    code = "const M=require(%s);process.stdout.write(JSON.stringify(%s))" % (json.dumps(os.path.join(HERE, "static", "pose_model.js")), expr)
    return json.loads(subprocess.check_output(["node", "-e", code], encoding="utf-8"))


def person(name, w=768, h=768):
    return js("M.preset(%s,%d,%d)" % (json.dumps(name), w, h))


def doc(*keys, w=768, h=768):
    return {"w": w, "h": h, "keys": [{"sec": s, "people": [p]} for s, p in keys]}


class TempDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = (C.INP, pose.LIB_FILE)
        C.INP, pose.LIB_FILE = os.path.join(self.tmp, "input"), os.path.join(self.tmp, "poses.json")
        os.makedirs(C.INP)

    def tearDown(self):
        C.INP, pose.LIB_FILE = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)


@unittest.skipUnless(shutil.which("node"), "node is needed for the presets")
class TestPose(TempDirs):
    def test_render_and_read_back(self):
        p = person("wave")
        p["rhand"] = js("(()=>{const p=M.preset('wave',768,768);M.makeHand(p,'rhand','open');return p.rhand})()")
        r = pose.parse_picture(pose.render([pose.norm_person(p)], 768, 768, 768, 768))
        self.assertEqual(len(r["people"]), 1)
        got = r["people"][0]
        errors = [math.dist(a, b) for a, b in zip(p["body"], got["body"]) if a and b]
        self.assertGreaterEqual(len(errors), 16)
        self.assertLess(max(errors), 8)
        self.assertIsNotNone(got["rhand"])

    def test_not_a_pose_picture(self):
        from PIL import Image
        with self.assertRaises(Msg):
            pose.parse_picture(Image.new("RGB", (256, 256), (128, 90, 60)))

    def test_interpolation_matches_the_editor(self):
        d = doc((0, person("stand")), (2, person("arms_up")))
        for sec in (0.3, 1.0, 1.7, 5.0):
            py = pose.people_at(pose.norm_doc(d), sec)[0]
            ed = js("M.peopleAt(M.normDoc(%s),%s)" % (json.dumps(d), sec))[0]
            for a, b in zip(py["body"], ed["body"]):
                if a or b:
                    self.assertLess(math.dist(a, b), 0.1, "sec %s" % sec)

    def test_control_block(self):
        with self.assertRaises(Msg):
            pose.norm_control({"on": True, "doc": {"w": 512, "h": 512, "people": []}})
        with self.assertRaises(Msg):
            pose.norm_control({"on": True, "source": "image"})
        c = pose.norm_control({"on": False, "source": "video", "strength": "nan"}, video=False)
        self.assertEqual((c["source"], c["strength"]), ("editor", 1.0))

    def test_control_video_has_the_requested_frames(self):
        import av
        d = pose.norm_doc(doc((0, person("stand")), (0.5, person("tpose"))))
        name = pose.control_video(d, 320, 192, 17, 24, True, True)
        with av.open(os.path.join(C.INP, name)) as c:
            frames = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
        self.assertEqual(len(frames), 17)
        self.assertEqual(frames[0].shape, (192, 320, 3))
        self.assertTrue((frames[0] != frames[-1]).any())

    def test_head_switch(self):
        d = pose.norm_doc({"w": 320, "h": 192, "keys": [{"sec": 0, "people": [{"body": [[160, 30], [160, 60], [130, 60], [115, 95], [105, 130],
             [190, 60], [205, 95], [215, 130], [140, 125], [138, 150], [136, 180], [180, 125], [182, 150], [184, 180], [150, 22], [170, 22], [138, 28], [182, 28]],
             "face": [[150 + i, 40] for i in range(20)]}]}]})
        p = d["keys"][0]["people"]
        bare = json.loads(json.dumps(p))
        for j in pose.HEAD_JOINTS:
            bare[0]["body"][j] = None
        bare[0]["face"] = []
        full = pose.render(p, 320, 192, 320, 192)
        off = pose.render(p, 320, 192, 320, 192, True, True, False)
        self.assertEqual(off.tobytes(), pose.render(bare, 320, 192, 320, 192).tobytes())
        self.assertNotEqual(off.tobytes(), full.tobytes())
        self.assertEqual(off.getpixel((160, 60)), pose.COLORS[1])          # the neck stays
        self.assertTrue(pose.norm_control({})["head"])                     # older settings keep their head
        self.assertFalse(pose.norm_control({"head": False})["head"])
        names = {pose.control_video(d, 320, 192, 9, 24, True, True, h) for h in (True, False)}
        self.assertEqual(len(names), 2)

    def test_motion_video_without_head(self):
        d = pose.norm_doc(doc((0, person("stand"))))
        p, _ = create.normalize({"prompt": "a dancer", "mode": "t2v", "seconds": 2, "pose": {"on": True, "doc": d}})
        p["pose"].update(source="video", head=False)
        p["proc"] = {"kf": [], "pose": "motion.mp4", "pose_crop": [0, 0, p["width"], p["height"]]}
        draw = next(n["inputs"] for n in create.build_graph(p)[0].values() if n["class_type"] == "SDPoseDrawKeypoints")
        self.assertEqual((draw["draw_head"], draw["draw_face"], draw["draw_body"]), (False, False, True))

    def test_keyframe_anchors_without_legs(self):
        d = doc((0, person("stand")), (1.0, person("tpose")), (9.0, person("stand")))
        p, _ = create.normalize({"prompt": "a dancer", "mode": "t2v", "seconds": 2, "pose": {"on": True, "doc": d, "anchors": True, "legs": False}})
        create.prepare_pose(p, pr := {"kf": []})
        p["proc"] = pr
        self.assertEqual([a["idx"] for a in pr["pose_anchors"]], [0, 24])        # the keyframe after the end is left out
        graph = create.build_graph(p)[0]
        classes = [n["class_type"] for n in graph.values()]
        self.assertNotIn("LoadVideo", classes)
        guides = [n["inputs"] for n in graph.values() if n["class_type"] == "LTXVAddGuide"]
        self.assertEqual([g["frame_idx"] for g in guides], [0, 24])
        self.assertTrue(all("iclora_parameters" in g for g in guides))
        from PIL import Image
        with Image.open(os.path.join(C.INP, pr["pose_anchors"][0]["file"])) as im:
            n = pose.norm_doc(d)
            self.assertEqual(im.convert("RGB").tobytes(), pose.render(pose.people_at(n, 0), n["w"], n["h"], p["width"], p["height"], legs=False).tobytes())

    def test_hand_tracks(self):
        import numpy as np
        a, b = [None] * 18, [None] * 18
        a[4], b[4] = [40, 200], [200, 40]
        d = {"w": 256, "h": 256, "keys": [{"sec": 0, "people": [{"body": a}]}, {"sec": 1, "people": [{"body": b}]}]}
        p, _ = create.normalize({"prompt": "a dancer", "mode": "t2v", "seconds": 1, "width": 256, "height": 256,
                                 "pose": {"on": True, "doc": d, "tracks": True, "anchors": True}})
        self.assertTrue(p["pose"]["tracks"])
        self.assertFalse(p["pose"]["anchors"])
        frames = list(pose.track_frames(p["pose"]["doc"], 256, 256, 25, 24))
        first, last = np.array(frames[0]), np.array(frames[-1])
        self.assertEqual(first[:, :, 0].max(), 0)                     # channels swapped: the newest (red) dot is blue
        self.assertGreater(first[196:205, 36:45, 2].max(), 200)
        self.assertGreater(last[36:45, 196:205, 2].max(), 200)
        self.assertGreater(last[150:210, 30:90].max(), 0)             # the tail still shows where the hand came from
        pr = {}
        create.prepare_pose(p, pr)
        self.assertTrue(pr["pose"].startswith("posetrack_"))
        g = create.build_graph(dict(p, proc=dict(pr, start="", end="", kf=[], audio="")))[0]
        self.assertIn(pose.LORA_TRACK, [n["inputs"].get("lora_name") for n in g.values()])
        self.assertNotIn(pose.LORA, [n["inputs"].get("lora_name") for n in g.values()])
        self.assertFalse(pose.norm_control({"tracks": True}, video=False)["tracks"])
        self.assertFalse(pose.norm_control({"tracks": True, "source": "video"})["tracks"])
        a[4], b[4] = None, None
        a[1] = [128, 128]
        with self.assertRaises(pose.Msg):
            pose.norm_control({"on": True, "tracks": True, "doc": d})

    def test_anchors_and_legs_only_where_they_work(self):
        d = doc((0, person("stand")))
        self.assertFalse(pose.norm_control({})["anchors"])
        self.assertFalse(pose.norm_control({"anchors": True, "source": "video"})["anchors"])
        self.assertFalse(pose.norm_control({"anchors": True}, video=False)["anchors"])
        names = []
        for legs in (True, False):                      # continuous guidance ignores the legs switch
            p, _ = create.normalize({"prompt": "x", "mode": "t2v", "seconds": 1, "pose": {"on": True, "doc": d, "legs": legs}})
            create.prepare_pose(p, pr := {"kf": []})
            names.append(pr["pose"])
        self.assertEqual(names[0], names[1])

    def test_video_job_graph(self):
        d = doc((0, person("stand")))
        p, notes = create.normalize({"prompt": "a dancer", "mode": "t2v", "width": 770, "height": 450, "upscale": True,
                                     "seconds": 2, "pose": {"on": True, "doc": d}})
        self.assertFalse(p["upscale"])
        self.assertEqual((p["width"] % 64, p["height"] % 64), (0, 0))
        self.assertIn("note.pose_no_upscale", [n["key"] for n in notes])
        create.prepare_pose(p, pr := {"kf": []})
        p["proc"] = pr
        graph = create.build_graph(p)[0]
        by = {}
        for n in graph.values():
            by.setdefault(n["class_type"], []).append(n["inputs"])
        self.assertEqual(by["LoraLoaderModelOnly"][0]["lora_name"], pose.LORA)
        self.assertIn("iclora_parameters", by["LTXVAddGuide"][0])
        self.assertIn("LTXVCropGuides", by)
        self.assertNotIn("SDPoseKeypointExtractor", by)
        self.assertTrue(os.path.isfile(os.path.join(C.INP, pr["pose_still"])))

    def test_pose_off_leaves_the_graph_alone(self):
        p = create.normalize({"prompt": "x", "mode": "t2v"})[0]
        classes = {n["class_type"] for n in create.build_graph(p)[0].values()}
        self.assertFalse(classes & {"LTXVAddGuide", "GetICLoRAParameters", "LoraLoaderModelOnly"})

    def test_image_job_keeps_the_pose(self):
        p = image_gen.normalize({"prompt": "a knight", "pose": {"on": True, "doc": doc((0, person("kneel")))}})
        p = p[0] if isinstance(p, tuple) else p
        self.assertTrue(p["pose"]["on"])
        text = pose.reference_prompt("a knight", 2, True)
        self.assertIn("image 2", text)
        self.assertEqual(pose.reference_prompt("pose as in [image 2]", 2, True), "pose as in [image 2]")

    def test_detection_results(self):
        self.assertEqual(pose.detection_canvas(300, 400), (300, 400, 0, 0))
        W, H, left, top = pose.detection_canvas(800, 400)
        self.assertEqual((W, left, top), (800, 0, (H - 400) // 2))
        flat = [v for i in range(18) for v in (100 + i, 200 + i, 0.9 if i < 14 else 0.1)]
        people = pose.from_openpose({"people": [{"pose_keypoints_2d": flat}]}, 10, 20)
        self.assertEqual(people[0]["body"][0], [90, 180])
        self.assertIsNone(people[0]["body"][17])

    def test_saved_poses(self):
        d = doc((0, person("sit")))
        a = pose.lib_save("Sitzen", d)
        b = pose.lib_save("sitzen", d)
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(len(pose.library()["items"]), 1)
        pose.lib_delete(a["id"])
        self.assertEqual(pose.library()["items"], [])

    def test_full_library_never_drops_a_pose(self):
        d = doc((0, person("sit")))
        with mock.patch.object(pose, "LIB_MAX", 2):
            pose.lib_save("one", d)
            pose.lib_save("two", d)
            with self.assertRaises(C.Msg) as e:
                pose.lib_save("three", d)
            self.assertEqual((e.exception.key, e.exception.params), ("err.pose_full", {"n": 2}))
            pose.lib_save("ONE", d)                                 # an existing one can still be changed
        self.assertEqual(sorted(i["name"] for i in pose.library()["items"]), ["one", "two"])

    def test_availability_and_optional_manifest(self):
        av_none = pose.availability([], [])
        self.assertFalse(av_none["lora"])
        self.assertFalse(av_none["track_lora"])
        self.assertFalse(av_none["detector"])
        av_all = pose.availability([pose.LORA, pose.LORA_TRACK], [pose.DETECTOR])
        self.assertTrue(av_all["lora"] and av_all["track_lora"] and av_all["detector"])
        with open(os.path.join(HERE, "installer", "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        by_id = {m["id"]: m for m in manifest["models"]}
        for mid in ("ltx23_pose_lora", "ltx23_motion_track_lora", "sdpose_wholebody"):
            self.assertIn(mid, by_id)
            self.assertEqual(by_id[mid]["category"], "pose_control")
            self.assertFalse(by_id[mid]["required"])
            self.assertFalse(by_id[mid].get("recommended", False))


if __name__ == "__main__":
    unittest.main()
