"""create.py without ComfyUI: parameter handling, every graph builder, the video library, the job queue and run_job against a
scripted fake of the ComfyUI API. Files live in temp folders, ffprobe / PyAV / joiner are mocked."""
import json, os, shutil, sys, tempfile, threading, types, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C
import create
import drafts
import pose
from common import Msg


class Stop(BaseException):
    """Ends the endless worker / idle loops: not an Exception, so their own error handling lets it through."""


def classes(g):
    return [n["class_type"] for n in g.values()]


def nodes(g, cls):
    return [n for n in g.values() if n["class_type"] == cls]


def key_of(g, cls):
    return next(k for k, n in g.items() if n["class_type"] == cls)


class CreateCase(unittest.TestCase):
    """Temp OUT / INP / library / thumbs, an empty queue and library, saved and restored common state."""

    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.out, self.inp = os.path.join(self.td, "out"), os.path.join(self.td, "inp")
        os.makedirs(self.out)
        os.makedirs(self.inp)
        self.libimg = os.path.join(self.td, "libimg")
        os.makedirs(self.libimg)
        for obj, attr, val in ((C, "OUT", self.out), (C, "INP", self.inp), (C, "COMFY", os.path.join(self.td, "comfy")),
                               (create, "LIB_FILE", os.path.join(self.td, "library.json")), (create, "THUMBS", os.path.join(self.td, "thumbs")),
                               (drafts, "LIBIMG", self.libimg), (create, "log", lambda *a, **k: None), (C, "record_error", lambda *a, **k: None)):
            p = mock.patch.object(obj, attr, val)
            p.start()
            self.addCleanup(p.stop)
        self._jobs, self._lib = list(create.JOBS), dict(create.LIB)
        self._ws, self._watch, self._busy = dict(C.WS), dict(C.WATCH), dict(C.BUSY)
        create.JOBS[:] = []
        create.LIB.update(items=[], rev=0)
        C.BUSY["owner"] = None

    def tearDown(self):
        create.JOBS[:] = self._jobs
        create.LIB.clear()
        create.LIB.update(self._lib)
        C.WS.clear()
        C.WS.update(self._ws)
        C.WATCH.clear()
        C.WATCH.update(self._watch)
        C.BUSY.clear()
        C.BUSY.update(self._busy)
        shutil.rmtree(self.td, ignore_errors=True)

    def put(self, rel, data=b"x" * 2048):
        f = os.path.join(self.out, rel)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as fh:
            fh.write(data)
        return f

    def links_ok(self, g):
        for k, n in g.items():
            for v in n["inputs"].values():
                if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int):
                    self.assertIn(v[0], g, "node %s %s links to missing %s" % (k, n["class_type"], v))
                    self.assertLess(int(v[0]), int(k), "node %s links forward" % k)


SRC = {"rel": "studio/src.mp4", "frames": 97, "fps": 25.0, "w": 1280, "h": 704, "audio": True}


def P(**raw):
    """normalized params plus an empty processed-files block, as prepare_images would leave it"""
    with mock.patch.object(create, "source_info", return_value=dict(SRC)):
        p, _n = create.normalize({"prompt": "a cat", **raw})
    p["proc"] = {"start": "s.png" if p["image_start"] else "", "end": "e.png" if p["image_end"] else "",
                 "kf": ["kf%d.png" % i for i in range(len(p["keyframes"]))], "cont": "cont.mp4", "audio": "a.wav" if p["audio_file"] else ""}
    return p


# ---------------------------------------------------------------- normalize
class TestNormalize(unittest.TestCase):
    def norm(self, **raw):
        with mock.patch.object(create, "source_info", return_value=dict(SRC)):
            return create.normalize({"prompt": "a cat", **raw})

    def keys(self, notes):
        return [n["key"] for n in notes]

    def test_defaults(self):
        p, notes = self.norm()
        self.assertEqual((p["width"], p["height"], p["frames"], p["length_mode"]), (1280, 704, 121, "seconds"))
        self.assertEqual(notes, [])
        self.assertIsInstance(p["keyframes"], list)
        self.assertIsNot(p["fit_start"], create.DEF["fit_start"])     # defaults are copied, never shared

    def test_refusals(self):
        cases = [({"mode": "x"}, "err.bad_mode"), ({"prompt": "  "}, "err.prompt_empty"), ({"mode": "i2v"}, "err.start_missing"),
                 ({"mode": "flf", "image_start": "a.png"}, "err.end_missing"), ({"mode": "a2v"}, "err.audio_none"),
                 ({"sigmas": "1.0"}, "err.sigmas"), ({"up_sigmas": "a, b"}, "err.sigmas")]
        for raw, key in cases:
            with self.subTest(raw=raw), self.assertRaises(Msg) as cm:
                self.norm(**raw)
            self.assertEqual(cm.exception.key, key)

    def test_prompt_optional(self):
        p, _ = create.normalize({"prompt": ""}, need_prompt=False)
        self.assertEqual(p["prompt"], "")

    def test_a2v_clamps(self):
        p, _ = self.norm(mode="a2v", audio_file="s.wav", audio=False, audio_start=-3, audio_strength=9, audio_bpm=-1)
        self.assertEqual((p["audio"], p["audio_start"], p["audio_strength"], p["audio_bpm"]), (True, 0.0, 2.0, 0.0))

    def test_legacy_overlap_field(self):
        p, _ = self.norm(overlap=25)
        self.assertEqual((p["overlap"], p["cont_overlap"]), (64, 25))
        p, _ = self.norm(mode="cont", source_video="v1", overlap=17)
        self.assertEqual((p["overlap"], p["cont_overlap"]), (64, 17))

    def test_continuation(self):
        p, notes = self.norm(mode="cont", source_video="v1", fps=24, upscale=True, cont_overlap=30, seconds=2)
        self.assertEqual(self.keys(notes)[:2], ["note.cont_fps", "note.cont_no_upscale"])
        self.assertIn("note.cont_overlap", self.keys(notes))
        self.assertEqual((p["fps"], p["upscale"], p["src_rel"], p["src_frames"]), (25, False, "studio/src.mp4", 97))
        self.assertEqual(p["cont_overlap"], 33)
        self.assertEqual(p["new_frames"], 48)
        self.assertEqual(p["frames"], 33 + 48)
        p, _ = self.norm(mode="cont", source_video="v1", fps=25, length_mode="frames", frames_in=40, cont_overlap=200)
        self.assertEqual((p["cont_overlap"], p["new_frames"]), (65, 40))

    def test_keyframes(self):
        kf = [{"image": "k1.png", "sec": 1.0, "strength": 3}, {"sec": 2}, "junk", {"image": "k2.png", "sec": 99}]
        p, notes = self.norm(keyframes=kf, upscale=True)
        self.assertEqual(len(p["keyframes"]), 2)
        self.assertEqual(p["keyframes"][0]["strength"], 1.0)
        self.assertEqual(p["keyframes"][0]["idx"], 24)
        self.assertEqual(p["keyframes"][1]["idx"], p["frames"] - 1)        # clamped to the last frame
        self.assertFalse(p["upscale"])
        self.assertIn("note.kf_no_upscale", self.keys(notes))
        with self.assertRaises(Msg) as cm:
            self.norm(keyframes=[{"image": "a", "sec": 1.0}, {"image": "b", "sec": 1.01}])
        self.assertEqual(cm.exception.key, "err.kf_duplicate")
        p, _ = self.norm(mode="flf", image_start="a", image_end="b", keyframes=[{"image": "k", "sec": 0}, {"image": "k", "sec": 99}])
        self.assertEqual([k["idx"] for k in p["keyframes"]], [8, p["frames"] - 9])

    def test_first_last_turns_upscale_off(self):
        for raw in ({"mode": "flf", "image_start": "a", "image_end": "b"}, {"mode": "a2v", "audio_file": "s.wav", "image_end": "b"}):
            p, notes = self.norm(upscale=True, **raw)
            self.assertFalse(p["upscale"])
            self.assertIn("note.flf_no_upscale", self.keys(notes))

    def test_pose_switches(self):
        fake = lambda c: {**pose.CTRL_DEF, **(c or {})}
        with mock.patch.object(create.pose, "norm_control", side_effect=fake):
            p, notes = self.norm(mode="cont", source_video="v1", pose={"on": True})
            self.assertFalse(p["pose"]["on"])
            self.assertIn("note.pose_no_cont", self.keys(notes))
            p, notes = self.norm(upscale=True, pose={"on": True})
            self.assertFalse(p["upscale"])
            self.assertIn("note.pose_no_upscale", self.keys(notes))
            p, _ = self.norm(pose={"on": True, "source": "video", "video": "v1"}, width=1000)
            self.assertEqual(p["pose_src_rel"], "studio/src.mp4")
            self.assertEqual(p["width"] % 64, 0)

    def test_size_frames_and_output(self):
        p, notes = self.norm(width=1000, height=10, upscale=True)
        self.assertEqual((p["width"], p["height"]), (1024, 64))
        self.assertIn("note.size_rounded", self.keys(notes))
        p, notes = self.norm(length_mode="frames", frames_in=100)
        self.assertEqual((p["frames"], p["seconds"]), (97, round(97 / 24, 3)))
        self.assertIn("note.frames_snapped", self.keys(notes))
        p, _ = self.norm(length_mode="frames", frames_in=3)
        self.assertEqual(p["frames"], 9)
        p, _ = self.norm(length_mode="bogus", seconds=99)
        self.assertEqual((p["length_mode"], p["seconds"]), ("seconds", 20.0))
        p, notes = self.norm(container="webm", codec="h264", crf=99, sampler="nope", count=99, cfg=-1, prefix="  ../a b/", fps=200,
                             sigmas="1.0\n0.5,0")
        self.assertEqual((p["codec"], p["crf"], p["sampler"], p["count"], p["cfg"], p["fps"]), ("av1", 63, "euler", 16, 0.0, 60))
        self.assertIn("note.webm_av1", self.keys(notes))
        self.assertEqual(p["prefix"], "__/a_b")            # dots become "_": no way out of the output folder
        self.assertEqual(p["sigmas"], "1.0, 0.5, 0.0")
        p, _ = self.norm(container="avi", codec="vp9", crf=99, prefix="///")
        self.assertEqual((p["container"], p["codec"], p["crf"], p["prefix"]), ("auto", "auto", 51, "studio/ltx"))


# ---------------------------------------------------------------- image / pose preparation
class TestPrepare(CreateCase):
    def test_prepare_images_every_input(self):
        p = P(mode="a2v", audio_file="s.wav", image_start="a.png", image_end="b.png", keyframes=[{"image": "k.png", "sec": 1}])
        with mock.patch.object(drafts, "process", side_effect=lambda n, fit, w, h: "proc_" + n) as pr, \
                mock.patch.object(drafts, "prepare_audio", return_value="cut.wav") as pa:
            create.prepare_images(p)
        self.assertEqual(p["proc"], {"start": "proc_a.png", "end": "proc_b.png", "kf": ["proc_k.png"], "cont": "", "audio": "cut.wav"})
        self.assertEqual(pr.call_count, 3)
        pa.assert_called_once_with("s.wav", 0.0, p["frames"] / 24.0)

    def test_prepare_images_copies_continuation_source_once(self):
        self.put("studio/src.mp4")
        p = P(mode="cont", source_video="v1")
        create.prepare_images(p)
        dst = os.path.join(self.inp, p["proc"]["cont"])
        self.assertTrue(p["proc"]["cont"].startswith("cont_") and os.path.isfile(dst))
        with mock.patch.object(drafts.shutil, "copyfile") as cp:
            create.prepare_images(p)
        cp.assert_not_called()

    def test_prepare_images_calls_pose(self):
        p = P()
        p["pose"] = {**pose.CTRL_DEF, "on": True}
        with mock.patch.object(create, "prepare_pose") as pp:
            create.prepare_images(p)
        pp.assert_called_once()

    def pose_p(self, **c):
        p = P()
        p["pose"] = {**pose.CTRL_DEF, "on": True, "doc": {"w": 100, "h": 100}, **c}
        return p

    def test_prepare_pose_editor_variants(self):
        still = mock.MagicMock()
        with mock.patch.object(pose, "track_video", return_value="track.mp4"), \
                mock.patch.object(pose, "anchor_pictures", return_value=[{"file": "a0.png", "idx": 0}]) as ap, \
                mock.patch.object(pose, "control_video", return_value="ctl.mp4"), \
                mock.patch.object(pose, "people_at", return_value=[]), mock.patch.object(pose, "render", return_value=still) as rd:
            pr = {}
            create.prepare_pose(self.pose_p(tracks=True), pr)
            self.assertEqual((pr["pose"], pr["pose_still"]), ("track.mp4", "track.mp4.png"))
            still.save.assert_called_with(os.path.join(self.inp, "track.mp4.png"), "PNG")
            pr = {}
            create.prepare_pose(self.pose_p(anchors=True, legs=False), pr)
            self.assertEqual(pr["pose"], "a0.png")
            self.assertFalse(ap.call_args.args[-1])            # legs really left out with anchors
            pr = {}
            create.prepare_pose(self.pose_p(legs=False), pr)
            self.assertEqual(pr["pose"], "ctl.mp4")
            self.assertTrue(rd.call_args.args[-1])             # without anchors the legs stay

    def test_prepare_pose_image_and_video(self):
        still = mock.MagicMock()
        with mock.patch.object(drafts, "img_path", return_value="/x/p.png"), \
                mock.patch.object(pose, "control_picture_video", return_value="pic.mp4"), mock.patch.object(pose, "fit_picture", return_value=still):
            pr = {}
            create.prepare_pose(self.pose_p(source="image", image="p.png"), pr)
            self.assertEqual(pr["pose"], "pic.mp4")
            still.save.assert_called_once()
        p = self.pose_p(source="video")
        p["pose_src_rel"] = "v.mp4"
        with mock.patch.object(pose, "motion_source", return_value={"file": "m.mp4", "crop": (1, 2, 3, 4), "frames": 500}):
            pr = {}
            create.prepare_pose(p, pr)
            self.assertEqual((pr["pose"], pr["pose_crop"], pr["pose_frames"]), ("m.mp4", (1, 2, 3, 4), p["frames"]))
            self.assertNotIn("pose_still", pr)
        with mock.patch.object(pose, "motion_source", return_value={"file": "m.mp4", "crop": None, "frames": 3}), self.assertRaises(Msg) as cm:
            create.prepare_pose(p, {})
        self.assertEqual(cm.exception.key, "err.pose_video_short")

    def test_require_pose_models(self):
        p = {"pose": {**pose.CTRL_DEF}}
        create._require_pose_models(p)                       # off: nothing to check
        p["pose"].update(on=True, source="video")
        with mock.patch.object(create, "_models", return_value=[]), self.assertRaises(Msg) as cm:
            create._require_pose_models(p)
        self.assertEqual(cm.exception.key, "err.pose_lora_missing")
        with mock.patch.object(create, "_models", side_effect=lambda c: [pose.LORA] if c == "loras" else []), self.assertRaises(Msg) as cm:
            create._require_pose_models(p)
        self.assertEqual(cm.exception.key, "err.pose_detector_missing")
        with mock.patch.object(create, "_models", side_effect=lambda c: [pose.LORA, pose.LORA_TRACK, pose.DETECTOR]):
            create._require_pose_models(p)
        self.assertEqual(create._pose_lora({"tracks": True}), pose.LORA_TRACK)

    def test_enh_seed(self):
        self.assertEqual(create._enh_seed({"seed": 7, "enh_seed_follow": True, "enh_seed": 3}), 7)
        self.assertEqual(create._enh_seed({"seed": 7, "enh_seed_follow": False, "enh_seed": 3}), 3)


# ---------------------------------------------------------------- graphs
class TestBuildGraph(CreateCase):
    def build(self, p):
        g, lab, ids = create.build_graph(p)
        self.links_ok(g)
        self.assertEqual(set(g), set(lab))
        self.assertEqual(g[ids["save"]]["class_type"], "SaveVideo")
        return g, ids

    def test_text_to_video(self):
        g, ids = self.build(P(codec="h264", crf=20))
        cl = classes(g)
        self.assertNotIn("LoadImage", cl)
        self.assertIn("LTXVEmptyLatentAudio", cl)
        self.assertIn("LTXVAudioVAEDecode", cl)
        self.assertNotIn("LTXVCropGuides", cl)
        save = g[ids["save"]]["inputs"]
        self.assertEqual((save["format.codec.encoding"], save["format.codec.encoding.crf"]), ("re-encode", 20.0))
        g, _ = self.build(P(audio=False))
        self.assertNotIn("LTXVAudioVAEDecode", classes(g))
        self.assertNotIn("format.codec.encoding", nodes(g, "SaveVideo")[0]["inputs"])

    def test_image_to_video_with_upscale_and_loras(self):
        g, _ = self.build(P(mode="i2v", image_start="a.png", upscale=True, lora1="l1.safetensors", lora2="l2.safetensors"))
        cl = classes(g)
        self.assertEqual(cl.count("LTXVImgToVideoInplace"), 2)
        self.assertEqual(cl.count("SamplerCustomAdvanced"), 2)
        self.assertEqual(cl.count("LoraLoaderModelOnly"), 2)
        self.assertIn("LatentUpscaleModelLoader", cl)
        lat = nodes(g, "EmptyLTXVLatentVideo")[0]["inputs"]
        self.assertEqual((lat["width"], lat["height"]), (640, 352))

    def test_first_last_and_keyframes(self):
        g, _ = self.build(P(mode="flf", image_start="a", image_end="b", keyframes=[{"image": "k", "sec": 2}]))
        guides = nodes(g, "LTXVAddGuide")
        self.assertEqual([x["inputs"]["frame_idx"] for x in guides], [0, -1, 48])
        self.assertIn("LTXVCropGuides", classes(g))

    def test_audio_to_video(self):
        g, _ = self.build(P(mode="a2v", audio_file="s.wav", image_start="a", image_end="b", audio_strength=1.5, upscale=False))
        cl = classes(g)
        self.assertIn("LTXVModalityGuidance", cl)
        self.assertEqual(nodes(g, "SolidMask")[0]["inputs"]["value"], 0.0)
        self.assertNotIn("LTXVAudioVAEDecode", cl)
        cv = nodes(g, "CreateVideo")[0]["inputs"]
        self.assertEqual(g[cv["audio"][0]]["class_type"], "LoadAudio")
        self.assertEqual(len(nodes(g, "LTXVAddGuide")), 1)
        g, _ = self.build(P(mode="a2v", audio_file="s.wav", image_start="a", upscale=True))       # start only: upscale stays, start image twice
        self.assertEqual(classes(g).count("LTXVImgToVideoInplace"), 2)

    def test_continuation(self):
        p = P(mode="cont", source_video="v1", cont_overlap=17)
        g, _ = self.build(p)
        ib = nodes(g, "ImageFromBatch")[0]["inputs"]
        self.assertEqual((ib["batch_index"], ib["length"]), (97 - 17, 17))
        self.assertEqual(nodes(g, "LoadVideo")[0]["inputs"]["file"], "cont.mp4")

    def test_enhance(self):
        g, ids = self.build(P(mode="i2v", image_start="a", enhance=True))
        tg = nodes(g, "TextGenerateLTX2Prompt")[0]["inputs"]
        self.assertIn("image", tg)
        self.assertEqual(g[ids["text"]]["class_type"], "PreviewAny")
        enc = nodes(g, "CLIPTextEncode")[0]["inputs"]["text"]
        self.assertEqual(g[enc[0]]["class_type"], "TextGenerateLTX2Prompt")
        g, _ = self.build(P(enhance=True))
        self.assertNotIn("image", nodes(g, "TextGenerateLTX2Prompt")[0]["inputs"])

    def posed(self, proc=None, **c):
        p = P()
        p["pose"] = {**pose.CTRL_DEF, "on": True, **c}
        p["proc"].update(proc or {})
        return p

    def test_pose_variants(self):
        g, _ = self.build(self.posed({"pose_anchors": [{"file": "a0.png", "idx": 0}, {"file": "a1.png", "idx": 40}]}, anchors=True))
        self.assertEqual(nodes(g, "LoraLoaderModelOnly")[0]["inputs"]["lora_name"], pose.LORA)
        guides = nodes(g, "LTXVAddGuide")
        self.assertEqual([x["inputs"]["frame_idx"] for x in guides], [0, 40])
        self.assertTrue(all("iclora_parameters" in x["inputs"] for x in guides))
        self.assertIn("LTXVCropGuides", classes(g))
        g, _ = self.build(self.posed({"pose": "track.mp4"}, tracks=True))
        self.assertEqual(nodes(g, "LoraLoaderModelOnly")[0]["inputs"]["lora_name"], pose.LORA_TRACK)
        self.assertNotIn("SDPoseKeypointExtractor", classes(g))
        g, _ = self.build(self.posed({"pose": "m.mp4", "pose_crop": (8, 0, 1264, 704)}, source="video", head=False))
        dr = nodes(g, "SDPoseDrawKeypoints")[0]["inputs"]
        self.assertFalse(dr["draw_face"])
        self.assertEqual(nodes(g, "ImageCrop")[0]["inputs"]["x"], 8)
        g, _ = self.build(self.posed({"pose": "m.mp4"}, source="video"))
        self.assertEqual(nodes(g, "ImageCrop")[0]["inputs"]["width"], 1280)

    def test_upscale_graph(self):
        p = {"src_inp": "up.mp4", "seedvr2_model": "m7b.safetensors", "seedvr2_blocks_to_swap": 12, "seed": 1, "up_target_res": 2160,
             "seedvr2_batch": 5, "audio": True, "prefix": "studio/ltx", "container": "mp4", "codec": "av1", "crf": 30}
        g, lab, ids = create.build_upscale_graph(p)
        self.links_ok(g)
        dit = nodes(g, "SeedVR2LoadDiTModel")[0]["inputs"]
        self.assertEqual((dit["offload_device"], dit["attention_mode"]), ("cpu", "sdpa"))
        vae = nodes(g, "SeedVR2LoadVAEModel")[0]["inputs"]
        self.assertEqual((vae["encode_tile_size"], vae["encode_tile_overlap"]), (768, 64))
        self.assertIn("audio", nodes(g, "CreateVideo")[0]["inputs"])
        save = g[ids["save"]]["inputs"]
        self.assertEqual((save["filename_prefix"], save["format.codec.encoding.crf"]), ("studio/ltx_up", 30.0))
        p.update(seedvr2_blocks_to_swap=0, audio=False, codec="auto", seedvr2_vae_tile=1024)
        g, _, ids = create.build_upscale_graph(p)
        self.assertEqual(nodes(g, "SeedVR2LoadDiTModel")[0]["inputs"]["offload_device"], "none")
        self.assertEqual(nodes(g, "SeedVR2LoadVAEModel")[0]["inputs"]["decode_tile_overlap"], 128)
        self.assertNotIn("audio", nodes(g, "CreateVideo")[0]["inputs"])
        self.assertNotIn("format.codec.encoding", g[ids["save"]]["inputs"])

    def test_preview_graph(self):
        g, _, ids = create.build_preview_graph(P(mode="i2v", image_start="a"))
        self.links_ok(g)
        self.assertEqual(classes(g), ["LTXAVTextEncoderLoader", "LoadImage", "ImageScale", "TextGenerateLTX2Prompt", "PreviewAny"])
        self.assertEqual(g[ids["text"]]["class_type"], "PreviewAny")
        g, _, _ = create.build_preview_graph(P())
        self.assertNotIn("LoadImage", classes(g))

    def test_detect_graph_and_result(self):
        g, _, ids = create.build_detect_graph({"det_input": "d.png"})
        self.links_ok(g)
        self.assertEqual(g[ids["pose"]]["class_type"], "PreviewAny")
        person = {"body": [[10.0, 20.0]] + [None] * 17, "face": [], "lhand": None, "rhand": [[4.0, 4.0]]}
        p = {"det_offset": [0, 0], "det_scale": 0.5, "width": 200, "height": 100}
        with mock.patch.object(pose, "from_openpose", return_value=[person]) as fo, mock.patch.object(pose, "norm_person", side_effect=lambda x: x):
            r = create._detect_result(p, json.dumps([{"people": []}]))
        fo.assert_called_once_with({"people": []}, 0, 0)
        self.assertEqual(r["people"][0]["body"][0], [20.0, 40.0])
        self.assertEqual(r["people"][0]["rhand"], [[8.0, 8.0]])
        self.assertIsNone(r["people"][0]["lhand"])
        with mock.patch.object(pose, "from_openpose", return_value=[]), self.assertRaises(Msg) as cm:
            create._detect_result({**p, "det_scale": 1.0}, "[{}]")
        self.assertEqual(cm.exception.key, "err.pose_nobody")


# ---------------------------------------------------------------- sources and probing
FFPROBE = {"format": {"format_name": "mov,mp4,m4a", "duration": "5.04", "bit_rate": "8000000"},
           "streams": [{"codec_type": "video", "codec_name": "h264", "profile": "High", "pix_fmt": "yuv420p", "r_frame_rate": "30000/1001", "bit_rate": "7000000"},
                       {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2}]}


class TestSources(CreateCase):
    def test_source_info(self):
        with self.assertRaises(Msg) as cm:
            create.source_info("")
        self.assertEqual(cm.exception.key, "err.source_missing")
        with self.assertRaises(Msg) as cm:
            create.source_info("../../etc/passwd")
        self.assertEqual(cm.exception.key, "err.source_unknown")
        self.put("studio/clip.mp4")
        create.LIB["items"] = [{"id": "v1", "file": "studio\\clip.mp4"}]           # written on Windows, also found on Linux
        with mock.patch.object(create.joiner, "probe", return_value={"frames": 9, "fps": 24.0}):
            self.assertEqual(create.source_info("v1"), {"frames": 9, "fps": 24.0, "rel": "studio/clip.mp4"})
        with mock.patch.object(create.joiner, "probe", side_effect=RuntimeError("bad")), self.assertRaises(Msg) as cm:
            create.source_info("studio/clip.mp4")
        self.assertEqual(cm.exception.key, "err.source_unreadable")

    def test_ffprobe_info(self):
        with mock.patch.object(create.subprocess, "check_output", return_value=json.dumps(FFPROBE).encode()), \
                mock.patch.object(C, "find_bin", return_value="ffprobe"):
            info = create.ffprobe_info("x.mp4")
        self.assertEqual(info, {"format": "mov", "duration": 5.04, "bitrate_kbps": 8000, "vcodec": "h264 (High)", "pix_fmt": "yuv420p",
                                "v_fps": 29.97, "v_bitrate_kbps": 7000, "acodec": "aac", "sample_rate": 48000, "channels": 2})
        bare = {"format": {}, "streams": [{"codec_type": "video", "avg_frame_rate": "25"}, {"codec_type": "audio"}]}
        with mock.patch.object(create.subprocess, "check_output", return_value=json.dumps(bare).encode()):
            info = create.ffprobe_info("x.mp4")
        self.assertEqual((info["format"], info["duration"], info["vcodec"], info["v_fps"], info["sample_rate"]), (None, None, None, 25.0, None))
        with mock.patch.object(create.subprocess, "check_output", return_value=json.dumps({"streams": [{"codec_type": "video"}]}).encode()):
            self.assertIsNone(create.ffprobe_info("x.mp4")["v_fps"])
        with mock.patch.object(create.subprocess, "check_output", side_effect=OSError("no ffprobe")):
            self.assertIsNone(create.ffprobe_info("x.mp4"))

    def test_probe_item(self):
        with self.assertRaises(Msg):
            create.probe_item("nope")
        create.LIB["items"] = [{"id": "c", "file": "c.mp4", "ffprobe": {"format": "mp4"}}, {"id": "gone", "file": "gone.mp4"},
                               {"id": "v", "file": "v.mp4"}]
        self.assertEqual(create.probe_item("c"), {"format": "mp4"})
        self.assertIsNone(create.probe_item("gone"))
        self.put("v.mp4")
        with mock.patch.object(create, "ffprobe_info", return_value={"format": "mp4"}):
            self.assertEqual(create.probe_item("v"), {"format": "mp4"})
        self.assertEqual(create.LIB["items"][2]["ffprobe"], {"format": "mp4"})
        self.assertEqual(create.LIB["rev"], 1)
        with open(create.LIB_FILE, encoding="utf8") as f:
            self.assertEqual(json.load(f)[2]["ffprobe"], {"format": "mp4"})


class TestAttentionAndOptions(CreateCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(create, "_ATTN_CAPS", None)
        p.start()
        self.addCleanup(p.stop)

    def test_nothing_installed(self):
        with mock.patch.object(create.importlib.util, "find_spec", return_value=None):
            caps = create._attention_caps()
        self.assertEqual(caps, {"sdpa": True, "sageattn_2": False, "flash_attn_2": False})
        self.assertIs(create._attention_caps(), caps)          # cached
        self.assertEqual(create._resolve_attention("sageattn_2"), "sdpa")
        self.assertEqual(create._resolve_attention("bogus"), "sdpa")
        self.assertEqual(create._resolve_attention(None), "sdpa")

    def test_sage_works_flash_broken(self):
        sage = types.SimpleNamespace(sageattn_varlen=1, sageattn=1)
        with mock.patch.object(create.importlib.util, "find_spec", return_value=object()), \
                mock.patch.dict(sys.modules, {"sageattention": sage, "flash_attn": None}):
            caps = create._attention_caps()
        self.assertEqual((caps["sageattn_2"], caps["flash_attn_2"]), (True, False))
        self.assertEqual(create._resolve_attention(None), "sageattn_2")
        self.assertEqual(create._resolve_attention("flash_attn_2"), "sdpa")

    def test_sage_without_kernels(self):
        with mock.patch.object(create.importlib.util, "find_spec", return_value=object()), \
                mock.patch.dict(sys.modules, {"sageattention": types.SimpleNamespace(), "flash_attn": types.SimpleNamespace()}):
            caps = create._attention_caps()
        self.assertEqual((caps["sageattn_2"], caps["flash_attn_2"]), (False, True))

    def test_sage_import_crash(self):
        class Boom(types.ModuleType):
            def __getattr__(self, k):
                raise RuntimeError("dll")
        with mock.patch.object(create.importlib.util, "find_spec", side_effect=lambda n: object() if n == "sageattention" else None), \
                mock.patch.dict(sys.modules, {"sageattention": Boom("sageattention")}):
            self.assertFalse(create._attention_caps()["sageattn_2"])

    def test_require_gemma(self):
        gemma = "gemma_3_12B_it_fp8_scaled.safetensors"
        with mock.patch.object(create, "_models", return_value=[gemma, "t5.safetensors"]):
            create._require_gemma({"text_encoder": gemma})
            for name in ("t5.safetensors", "gemma_other.safetensors"):
                with self.subTest(name=name), self.assertRaises(Msg) as cm:
                    create._require_gemma({"text_encoder": name})
                self.assertEqual(cm.exception.key, "err.gemma_missing")

    def test_options(self):
        lists = {"text_encoders": ["gemma_a.safetensors", "t5.safetensors"], "checkpoints": ["ltx.safetensors", pose.DETECTOR],
                 "loras": ["mine.safetensors", pose.LORA, pose.LORA_TRACK], "latent_upscale_models": ["up.safetensors"]}
        with mock.patch.object(create, "_models", side_effect=lambda c: lists[c]), mock.patch.object(pose, "availability", return_value={"ok": 1}), \
                mock.patch.object(create, "_attention_caps", return_value={"sdpa": True, "sageattn_2": True, "flash_attn_2": False}):
            o = create.options()
        self.assertEqual(o["checkpoints"], ["ltx.safetensors"])
        self.assertEqual(o["loras"], ["mine.safetensors"])
        self.assertEqual(o["gemma_encoders"], ["gemma_a.safetensors"])
        self.assertEqual((o["default_attention"], o["pose"], o["max_keyframes"]), ("sageattn_2", {"ok": 1}, create.MAX_KEYFRAMES))
        with mock.patch.object(create.modelpaths, "list_models", return_value=["m"]) as lm:
            self.assertEqual(create._models("loras"), ["m"])
        self.assertEqual(lm.call_args.args[0], "loras")


# ---------------------------------------------------------------- library
class TestLibrary(CreateCase):
    def items(self):
        create.LIB["items"] = [{"id": "a", "file": "a.mp4", "title": "A"}, {"id": "b", "file": "b.mp4", "title": "B", "tags": ["x"]},
                               {"id": "c", "file": "c.mp4", "title": "C", "category": "old"}]

    def test_load_and_save(self):
        create._lib_load()
        self.assertEqual(create.LIB["items"], [])
        with open(create.LIB_FILE, "w") as f:
            f.write("{broken")
        create._lib_load()
        self.assertEqual(create.LIB["items"], [])
        self.items()
        create._lib_save()
        self.assertFalse(os.path.exists(create.LIB_FILE + ".tmp"))
        create.LIB["items"] = []
        create._lib_load()
        self.assertEqual([i["id"] for i in create.LIB["items"]], ["a", "b", "c"])
        lib = create.library()
        self.assertEqual(([i["id"] for i in lib["items"]], lib["rev"]), (["c", "b", "a"], 1))

    def test_remove_deletes_side_files(self):
        self.items()
        os.makedirs(create.THUMBS)
        side = [os.path.join(create.THUMBS, "a.jpg"), os.path.join(self.libimg, "a_start.png"), os.path.join(self.libimg, "a_kf3.png")]
        for f in side:
            open(f, "w").close()
        with mock.patch("video_import.remove_files") as rf:
            create.lib_remove("a")
        self.assertEqual([i["id"] for i in rf.call_args.args[0]], ["a"])
        self.assertEqual([i["id"] for i in create.LIB["items"]], ["b", "c"])
        self.assertFalse(any(os.path.exists(f) for f in side))

    def test_remove_only_touches_library_ids(self):
        self.items()
        os.makedirs(create.THUMBS)
        other = os.path.join(os.path.dirname(create.THUMBS), "other.jpg")
        open(other, "w").close()
        with mock.patch("video_import.remove_files"):
            create.lib_remove_many(["../other", "..\\other", os.path.splitext(other)[0], "a"])
        self.assertTrue(os.path.isfile(other))
        self.assertEqual([i["id"] for i in create.LIB["items"]], ["b", "c"])

    def test_rate_rename(self):
        self.items()
        create.lib_rate("a", 5)
        self.assertEqual(create.LIB["items"][0]["rating"], 1)
        create.lib_rate("a", -9)
        self.assertEqual(create.LIB["items"][0]["rating"], -1)
        create.lib_rate("a", None)
        self.assertNotIn("rating", create.LIB["items"][0])
        self.assertEqual(create.lib_rename("b", "  New name  "), "New name")
        for fn, args, key in ((create.lib_rate, ("zz", 1), "err.lib_missing"), (create.lib_rename, ("b", "  "), "err.bad_request"),
                              (create.lib_rename, ("zz", "t"), "err.lib_missing"), (create.lib_update, ("zz",), "err.lib_missing")):
            with self.subTest(fn=fn.__name__, args=args), self.assertRaises(Msg) as cm:
                fn(*args)
            self.assertEqual(cm.exception.key, key)

    def test_clean_tags(self):
        self.assertEqual(create._clean_tags("a, B ,b,, c"), ["a", "B", "c"])
        self.assertEqual(create._clean_tags(None), [])
        self.assertEqual(create._clean_tags(["x" * 50, None]), ["x" * 40])

    def test_update(self):
        self.items()
        r = create.lib_update("c", title="  ", category=" ", tags="")
        self.assertEqual(r, {"title": "C", "category": "", "tags": []})
        r = create.lib_update("b", title="T", category="Cat", tags=["n", "N"])
        self.assertEqual(r, {"title": "T", "category": "Cat", "tags": ["n"]})
        r = create.lib_update("b")
        self.assertEqual(r["tags"], ["n"])

    def test_bulk(self):
        self.items()
        self.assertEqual(create.lib_bulk([], "delete"), {"ok": True, "count": 0})
        self.assertEqual(create.lib_bulk(["a", "b", "zz"], "category", category="New")["count"], 2)
        self.assertEqual([i.get("category") for i in create.LIB["items"]], ["New", "New", "old"])
        create.lib_bulk(["a", "c"], "category", category="")
        self.assertEqual([i.get("category") for i in create.LIB["items"]], [None, "New", None])
        create.lib_bulk(["a", "b"], "tag", tags="X, y")
        self.assertEqual([i.get("tags") for i in create.LIB["items"]], [["X", "y"], ["x", "y"], None])
        create.lib_bulk(["c"], "tag", tags="")
        self.assertNotIn("tags", create.LIB["items"][2])
        create.lib_bulk(["a", "b"], "rate", rating=1)
        create.lib_bulk(["b"], "rate", rating=0)
        self.assertEqual([i.get("rating") for i in create.LIB["items"]], [1, None, None])
        create.lib_bulk(["a"], "unknown")
        with mock.patch("video_import.remove_files"):
            self.assertEqual(create.lib_bulk(["a", "b"], "delete"), {"ok": True, "count": 2})
        self.assertEqual([i["id"] for i in create.LIB["items"]], ["c"])

    def test_make_thumb(self):
        img = mock.MagicMock()
        frame = mock.MagicMock()
        frame.to_image.return_value = img
        cont = mock.MagicMock()
        cont.decode.return_value = iter([frame])
        av = types.SimpleNamespace(open=mock.MagicMock(return_value=cont))
        with mock.patch.dict(sys.modules, {"av": av}):
            self.assertTrue(create.make_thumb("v.mp4", "t1"))
            img.thumbnail.assert_called_once_with((360, 360))
            self.assertEqual(img.save.call_args.args[0], os.path.join(create.THUMBS, "t1.jpg"))
            cont.decode.return_value = iter([])
            self.assertFalse(create.make_thumb("v.mp4", "t2"))
            av.open.side_effect = OSError("unreadable")
            self.assertFalse(create.make_thumb("v.mp4", "t3"))


# ---------------------------------------------------------------- queue
class TestQueue(CreateCase):
    def setUp(self):
        super().setUp()
        for obj, attr in ((drafts, "snapshot"), (create, "_require_gemma"), (create, "_require_pose_models")):
            p = mock.patch.object(obj, attr)
            self.addCleanup(p.stop)
            setattr(self, attr, p.start())

        def prep(p):
            p["proc"] = {"start": "", "end": "", "kf": [], "pose_frames": 50}
            return p
        p = mock.patch.object(create, "prepare_images", side_effect=prep)
        p.start()
        self.addCleanup(p.stop)

    def test_submit(self):
        r = create.submit({"prompt": "a", "count": 3, "seed": 10, "seed_random": False, "enhance": True})
        self.assertEqual(len(r["ids"]), 3)
        self.assertEqual([j["params"]["seed"] for j in create.JOBS], [10, 11, 12])
        self._require_gemma.assert_called_once()
        self.snapshot.assert_called_once()
        r = create.submit({"prompt": "a", "count": 2})
        self.assertEqual(len(create.JOBS), 5)
        with mock.patch.object(create.pose, "norm_control", side_effect=lambda c: {**pose.CTRL_DEF, **c}):
            r = create.submit({"prompt": "a", "pose": {"on": True}})
        self.assertEqual(r["notes"][-1]["key"], "note.pose_short")
        for _ in range(4):
            create.submit({"prompt": "a", "count": 16})
        self.assertEqual(len(create.JOBS), 70)                     # waiting jobs are never dropped
        C.BUSY["owner"] = "tester"
        with self.assertRaises(Msg) as cm:
            create.submit({"prompt": "a"})
        self.assertEqual(cm.exception.key, "err.tester_busy")

    def test_submit_preview(self):
        with mock.patch.object(create.pose, "norm_control", side_effect=lambda c: {**pose.CTRL_DEF, **c}):
            r = create.submit_preview({"prompt": "a", "seed": 5, "seed_random": False, "pose": {"on": True}, "enh_seed_follow": False, "enh_seed": 9})
        j = create.JOBS[-1]
        self.assertEqual((r["id"], r["seed"], j["kind"]), (j["id"], 5, "preview"))
        self.assertTrue(j["params"]["enhance"])
        self.assertFalse(j["params"]["pose"]["on"])
        self.assertEqual(j["params"]["enh_seed_used"], 9)
        create.submit_preview({"prompt": "a"})
        self.assertLess(create.JOBS[-1]["params"]["seed"], 2 ** 32)
        C.BUSY["owner"] = "tester"
        with self.assertRaises(Msg):
            create.submit_preview({"prompt": "a"})

    def test_submit_detect(self):
        from PIL import Image
        src = os.path.join(self.td, "photo.png")
        Image.new("RGB", (3072, 1000), (200, 10, 10)).save(src)
        with mock.patch.object(create, "_models", return_value=[pose.DETECTOR]), mock.patch.object(drafts, "img_path", return_value=src), \
                mock.patch.object(pose, "detection_canvas", side_effect=lambda w, h: (w + 64, h + 64, 32, 32)) as dc:
            r = create.submit_detect({"file": "photo.png", "name": "Me", "port": 8300})
        j = create.JOBS[-1]
        self.assertEqual((r["id"], j["kind"]), (j["id"], "pose"))
        dc.assert_called_once_with(1536, 500)
        p = j["params"]
        self.assertEqual((p["width"], p["height"], p["det_scale"], p["det_offset"], p["port"], p["prompt"]), (3072, 1000, 0.5, [32, 32], 8300, "Me"))
        with Image.open(os.path.join(self.inp, p["det_input"])) as im:
            self.assertEqual(im.size, (1600, 564))
        with mock.patch.object(create, "_models", return_value=[]), self.assertRaises(Msg) as cm:
            create.submit_detect({"file": "photo.png"})
        self.assertEqual(cm.exception.key, "err.pose_detector_missing")
        C.BUSY["owner"] = "tester"
        with self.assertRaises(Msg):
            create.submit_detect({"file": "photo.png"})

    def test_submit_upscale(self):
        self.put("studio/v.mp4")
        create.LIB["items"] = [{"id": "v1", "file": "studio/v.mp4", "title": "Nice"}]
        info = {"rel": "studio/v.mp4", "w": 1280, "h": 704, "frames": 121, "fps": 24.0, "audio": True}
        with mock.patch.object(create, "source_info", return_value=info), mock.patch.object(create, "_resolve_attention", return_value="sdpa"):
            create.submit_upscale({"source_video": "v1", "seedvr2_model": "seedvr2_ema_7b_fp16.safetensors", "resolution": 2161})
            p = create.JOBS[-1]["params"]
            self.assertEqual((p["up_target_res"], p["seedvr2_blocks_to_swap"], p["seedvr2_batch"], p["prompt"], p["seedvr2_vae_overlap"]),
                             (2162, 12, 5, "Nice", 64))
            self.assertTrue(os.path.isfile(os.path.join(self.inp, p["src_inp"])))
            with mock.patch.object(drafts.shutil, "copyfile") as cp:
                create.submit_upscale({"source_video": "v1", "blocks_to_swap": 99, "batch_size": 8, "vae_tile_size": 1024, "temporal_overlap": 0,
                                       "offload_device": "tpu", "color_correction": "sepia", "seed": 3})
            cp.assert_not_called()
            p = create.JOBS[-1]["params"]
            self.assertEqual((p["seedvr2_blocks_to_swap"], p["seedvr2_batch"], p["seedvr2_vae_overlap"], p["seedvr2_temporal_overlap"],
                              p["seedvr2_offload"], p["seedvr2_color"], p["seed"]), (36, 5, 128, 0, "cpu", "lab", 3))
            create.submit_upscale({"source_video": "other"})
            p = create.JOBS[-1]["params"]
            self.assertEqual((p["seedvr2_blocks_to_swap"], p["seedvr2_batch"], p["prompt"]), (0, 13, "v.mp4"))
        C.BUSY["owner"] = "tester"
        with self.assertRaises(Msg):
            create.submit_upscale({"source_video": "v1"})

    def jobs(self, *statuses):
        create.JOBS[:] = [{"id": "j%d" % i, "status": s, "label": "", "params": {}} for i, s in enumerate(statuses)]

    def test_cancel(self):
        ran = threading.Event()
        with mock.patch.object(C, "interrupt", side_effect=lambda: ran.set()):
            self.jobs("running", "queued", "queued", "ok")
            create.cancel("queued")
            self.assertEqual([j["status"] for j in create.JOBS], ["running", "cancelled", "cancelled", "ok"])
            self.assertNotIn("cancel", create.JOBS[0])
            create.cancel("j0")
            self.assertTrue(create.JOBS[0]["cancel"])
            self.assertTrue(ran.wait(5))
            self.jobs("queued", "running")
            create.cancel("all")
            self.assertEqual(create.JOBS[0]["status"], "cancelled")
            self.assertTrue(create.JOBS[1]["cancel"])

    def test_move(self):
        self.jobs("ok", "queued", "running", "queued", "queued")
        ids = lambda: [j["id"] for j in create.JOBS]
        create.move("j4", "top")
        self.assertEqual(ids(), ["j0", "j4", "j1", "j2", "j3"])
        create.move("j1", "up")
        self.assertEqual(ids(), ["j0", "j1", "j4", "j2", "j3"])
        create.move("j1", "down")
        self.assertEqual(ids(), ["j0", "j4", "j1", "j2", "j3"])
        create.move("j3", "down")                          # already last: stays
        create.move("j4", "up")
        self.assertEqual(ids(), ["j0", "j4", "j1", "j2", "j3"])
        with self.assertRaises(Msg) as cm:
            create.move("j2", "up")
        self.assertEqual(cm.exception.key, "err.job_not_queued")

    def test_state_and_summary(self):
        p = P()
        create.JOBS[:] = [{"id": "a", "kind": "video", "status": "running", "params": p}, {"id": "b", "kind": "video", "status": "queued", "params": p}]
        create.LIB["rev"] = 4
        s = create.state()
        self.assertEqual((s["running"], s["queued"], s["lib_rev"]), ("a", 1, 4))
        self.assertEqual([j["id"] for j in s["jobs"]], ["b", "a"])
        self.assertEqual((s["jobs"][0]["sec"], s["jobs"][0]["posed"]), (round(121 / 24, 2), False))
        create.JOBS[:] = []
        self.assertIsNone(create.state()["running"])


# ---------------------------------------------------------------- run_job against a fake ComfyUI
def ok_hist(outputs):
    return {"status": {"status_str": "success", "messages": []}, "outputs": outputs}


def err_hist(**ee):
    return {"status": {"status_str": "error", "messages": [["execution_start", {}], ["execution_error", ee], ["x", "not a dict"]]}, "outputs": {}}


class FakeApi:
    """Scripted ComfyUI: /prompt hands out p1, p2 ...; the first /history poll of each prompt is empty, the next one answers
    script(graph, attempt) (None = keeps running). /queue answers self.queue."""

    def __init__(self, script, queue=None):
        self.script, self.queue = script, queue if queue is not None else {"queue_running": []}
        self.graphs, self.polls, self.calls = [], {}, []

    def __call__(self, path, data=None, timeout=10, port=None):
        self.calls.append(path)
        if path == "/prompt":
            self.graphs.append(data["prompt"])
            return {"prompt_id": "p%d" % len(self.graphs)}
        if path.startswith("/history/"):
            pid = path.rsplit("/", 1)[1]
            self.polls[pid] = self.polls.get(pid, 0) + 1
            if self.polls[pid] == 1:
                raise OSError("first poll fails")
            h = self.script(self.graphs[-1], len(self.graphs))
            return {pid: h} if h is not None else {}
        if path == "/queue":
            if isinstance(self.queue, Exception):
                raise self.queue
            return self.queue
        raise AssertionError(path)


class TestRunJob(CreateCase):
    def setUp(self):
        super().setUp()
        self.m = {}
        for name, kw in (("ensure_server", {}), ("ws_reset", {"side_effect": C.ws_reset}), ("server_alive", {"return_value": True}),
                         ("interrupt", {}), ("stop_server", {}), ("free_port", {}), ("free_comfy_vram", {}), ("kill_tree", {}),
                         ("tail_server_log", {"return_value": "log tail"})):
            p = mock.patch.object(C, name, **kw)
            self.m[name] = p.start()
            self.addCleanup(p.stop)
        for obj, name, kw in ((create, "make_thumb", {"return_value": True}), (create, "ffprobe_info", {"return_value": {"format": "mp4"}}),
                              (drafts, "keep_for_library", {"side_effect": lambda f, tag: tag + ".png"}), (create.time, "sleep", {})):
            p = mock.patch.object(obj, name, **kw)
            self.m[name] = p.start()
            self.addCleanup(p.stop)
        C.SRV.setdefault("proc", None)

    def job(self, p, kind="video", **kw):
        return {"id": "jid", "kind": kind, "params": p, "status": "queued", "label": "", "pct": 0, "notes": [], **kw}

    def saved(self, rel="studio/ltx_0001.mp4"):
        self.put(rel)
        sub, fn = rel.rsplit("/", 1)

        def script(g, attempt):
            return ok_hist({key_of(g, "SaveVideo"): {"images": [{"filename": fn, "subfolder": sub}]}})
        return script

    def go(self, j, api):
        with mock.patch.object(C, "api", api):
            create.run_job(j)
        return j

    def test_video_ok_goes_to_library(self):
        p = P(mode="a2v", audio_file="s.wav", image_start="a.png", image_end="b.png", audio_bpm=120.0, enhance=True,
              keyframes=[{"image": "k.png", "sec": 1}], prompt="first line\nsecond")
        p["pose"] = {**pose.CTRL_DEF, "on": True}
        p["proc"].update(pose="ctl.mp4", pose_still="ctl.mp4.png")

        def script(g, attempt):
            h = self.saved()(g, attempt)
            h["outputs"][key_of(g, "PreviewAny")] = {"text": ["better prompt"]}
            return h

        def progress(path, *a, **k):
            if path.startswith("/history/"):
                C.WS.update(node=key_of(api.graphs[-1], "SaveVideo"), value=3, max=8)
                C.WS["outputs"] = {key_of(api.graphs[-1], "PreviewAny"): {"text": ["live text"]}}
            return api(path, *a, **k)
        api = FakeApi(script)
        j = self.job(p)
        with mock.patch.object(C, "api", progress):
            create.run_job(j)
        self.assertEqual((j["status"], j["label"], j["pct"], j["file"]), ("ok", "job.done", 100, "studio/ltx_0001.mp4"))
        self.assertEqual(j["final_prompt"], "better prompt")
        e = create.LIB["items"][0]
        self.assertEqual((e["id"], e["title"], e["bpm"], e["thumb"], e["ffprobe"]), ("jid", "first line", 120.0, True, {"format": "mp4"}))
        self.assertEqual(set(e["inputs"]), {"start", "end", "audio", "kf", "pose"})
        self.assertEqual(e["inputs"]["kf"][0]["kept"], "jid_kf0.png")
        self.assertEqual(e["inputs"]["pose"]["kept"], "jid_pose.png")
        self.assertEqual(e["enh_seed"], p["seed"])
        self.assertIsNone(C.WATCH["cur"])
        self.m["ws_reset"].assert_called_once_with("p1")

    def test_preview_and_pose_jobs(self):
        p = P(enhance=True)
        j = self.go(self.job(p, "preview"), FakeApi(lambda g, a: ok_hist({key_of(g, "PreviewAny"): {"text": ["rich prompt"]}})))
        self.assertEqual((j["status"], j["final_prompt"]), ("ok", "rich prompt"))
        self.assertEqual(create.LIB["items"], [])
        dp = {"det_input": "d.png", "det_offset": [0, 0], "det_scale": 1.0, "width": 10, "height": 10, "ram_guard": 0.5, "port": 1,
              "server_args": "", "timeout": 60, "mode": "pose"}
        with mock.patch.object(create, "_detect_result", return_value={"people": [1]}):
            j = self.go(self.job(dp, "pose"), FakeApi(lambda g, a: ok_hist({key_of(g, "PreviewAny"): {"text": ["[]"]}})))
        self.assertEqual((j["status"], j["pose"]), ("ok", {"people": [1]}))
        with mock.patch.object(create, "_detect_result", side_effect=Msg("err.pose_nobody", "No person")):
            j = self.go(self.job(dp, "pose"), FakeApi(lambda g, a: ok_hist({key_of(g, "PreviewAny"): {"text": ["[]"]}})))
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.pose_nobody"))

    def test_output_missing(self):
        j = self.go(self.job(P()), FakeApi(lambda g, a: ok_hist({})))
        self.assertEqual((j["status"], j["error_key"], j["label"]), ("error", "err.output_missing", "job.failed"))

    def test_continuation_joins_and_survives_a_join_error(self):
        p = P(mode="cont", source_video="v1")
        with mock.patch.object(create.joiner, "join", side_effect=lambda src, new, ov, out: open(out, "wb").close() or 150):
            j = self.go(self.job(p), FakeApi(self.saved()))
        self.assertEqual((j["file"], j["part_file"], j["total_frames"]), ("studio/ltx_0001_joined.mp4", "studio/ltx_0001.mp4", 150))
        e = create.LIB["items"][-1]
        self.assertEqual((e["frames"], e["cont"]["joined"], e["cont"]["source_file"]), (150, True, "studio/src.mp4"))
        with mock.patch.object(create.joiner, "join", side_effect=RuntimeError("ffmpeg")):
            j = self.go(self.job(p), FakeApi(self.saved()))
        self.assertTrue(j["join_failed"])
        self.assertEqual(j["file"], "studio/ltx_0001.mp4")
        e = create.LIB["items"][-1]
        self.assertEqual((e["frames"], e["cont"]["joined"]), (p["new_frames"], False))

    def up_params(self, **kw):
        return {"mode": "upscale", "prompt": "Clip", "width": 1280, "height": 704, "frames": 121, "fps": 24, "audio": True, "upscale": False,
                "enhance": False, "seed": 1, "source_video": "v1", "src_rel": "studio/v.mp4", "src_inp": "up.mp4", "up_target_res": 2160,
                "seedvr2_model": "m", "seedvr2_blocks_to_swap": 0, "seedvr2_batch": 5, "seedvr2_attention": "sageattn_2", "container": "auto",
                "codec": "auto", "crf": 18, "prefix": "studio/ltx", "port": 1, "server_args": "", "ram_guard": 0.5, "timeout": 60, **kw}

    def test_upscale_falls_back_to_sdpa(self):
        good = self.saved("studio/ltx_up_0001.mp4")
        api = FakeApi(lambda g, a: err_hist(exception_type="RuntimeError", exception_message="SageAttn kernel failed") if a == 1 else good(g, a))
        with mock.patch.object(create.joiner, "probe", return_value={"w": 3840, "h": 2112, "frames": 121, "fps": 23.98}):
            j = self.go(self.job(self.up_params(), "upscale"), api)
        self.assertEqual(j["status"], "ok")
        self.assertEqual([nodes(g, "SeedVR2LoadDiTModel")[0]["inputs"]["attention_mode"] for g in api.graphs], ["sageattn_2", "sdpa"])
        e = create.LIB["items"][-1]
        self.assertEqual((e["title"], e["w"], e["fps"], e["upscaled_from"], e["notes"]), ("[4K] Clip", 3840, 24, "v1", ["attention fallback -> sdpa"]))
        with mock.patch.object(create.joiner, "probe", side_effect=OSError("x")):
            j = self.go(self.job(self.up_params(up_target_res=1440, seedvr2_attention="sdpa"), "upscale"), FakeApi(good))
        self.assertEqual((create.LIB["items"][-1]["title"], create.LIB["items"][-1]["w"]), ("[1440p] Clip", 1280))
        self.assertNotIn("notes", create.LIB["items"][-1])

    def test_upscale_other_error_is_not_retried(self):
        api = FakeApi(lambda g, a: err_hist(exception_type="ValueError", exception_message="bad input", node_type="SeedVR2VideoUpscaler"))
        j = self.go(self.job(self.up_params(), "upscale"), api)
        self.assertEqual((len(api.graphs), j["status"], j["error_key"]), (1, "error", "err.generic"))
        self.assertIn("[SeedVR2VideoUpscaler] ValueError: bad input", j["error"])

    def test_progress_and_download_label(self):
        sdir = os.path.join(C.COMFY, "models", "SEEDVR2")
        os.makedirs(sdir)
        with open(os.path.join(sdir, "model.safetensors.download"), "wb") as f:
            f.write(b"x" * 1024)
        j = {"kind": "upscale", "label": "job.starting", "dl_gb": 9}
        C.WS.update(node=None, done={"1", "2"}, value=0, max=0, outputs={})
        create._progress(j, {"1": "node.a"}, 4, {"vram_peak": 1.234, "ram_peak": 5.55}, {})
        self.assertEqual((j["label"], j["dl_file"], j["pct"], j["vram_peak"]), ("job.downloading", "model.safetensors", 50, 1.23))
        C.WS.update(node="3", value=2, max=8, outputs={"9": {"text": ["live"]}})
        create._progress(j, {"3": "node.c"}, 4, {"vram_peak": 0, "ram_peak": 0}, {"text": "9"})
        self.assertEqual((j["label"], j["pct"], j["final_prompt"], "dl_gb" in j), ("node.c", 75, "live", False))
        shutil.rmtree(sdir)
        C.WS.update(max=0)
        create._progress(j, {}, 4, {"vram_peak": 0, "ram_peak": 0}, {})          # folder gone: no crash
        self.assertEqual(j["label"], "job.starting")

    def test_err_keeps_text_when_params_do_not_fit(self):
        j = {}
        create._err(j, "k", "Bad {x} {y}", x=1)
        self.assertEqual((j["error"], j["error_params"]), ("Bad {x} {y}", {"x": 1}))

    def test_cancel_before_comfy_is_up(self):
        j = self.job(P(), cancel=True)
        j = self.go(j, FakeApi(lambda g, a: None))
        self.assertEqual((j["status"], j["label"], j["error_key"]), ("cancelled", "job.cancelled", "job.cancelled"))
        self.m["free_comfy_vram"].assert_called_once_with(unload_models=True, free_memory=True)

    def test_cancel_while_running(self):
        j = self.job(P())
        self.m["ws_reset"].side_effect = lambda pid: j.update(cancel=True)
        j = self.go(j, FakeApi(lambda g, a: None))
        self.assertEqual(j["status"], "cancelled")
        self.m["stop_server"].assert_not_called()
        # ComfyUI keeps running after the interrupt: stopped hard after the wait
        j = self.job(P())
        self.m["ws_reset"].side_effect = lambda pid: j.update(cancel=True)
        j = self.go(j, FakeApi(lambda g, a: None, queue={"queue_running": [1]}))
        self.m["stop_server"].assert_called()
        self.m["free_port"].assert_called()
        self.assertEqual(j["status"], "cancelled")
        # /queue itself fails and then the server goes away
        self.m["stop_server"].reset_mock()
        alive = iter([True, False])
        self.m["server_alive"].side_effect = lambda: next(alive, False)
        j = self.job(P())
        self.m["ws_reset"].side_effect = lambda pid: j.update(cancel=True)
        j = self.go(j, FakeApi(lambda g, a: None, queue=OSError("down")))
        self.assertEqual(j["status"], "cancelled")
        self.m["stop_server"].assert_not_called()

    def test_comfy_exits(self):
        self.m["server_alive"].return_value = False
        j = self.go(self.job(P()), FakeApi(lambda g, a: None))
        self.assertEqual((j["status"], j["error_key"], j["detail"], j["hint_key"]), ("error", "err.comfy_exited", "log tail", "err.hint_comfy_exited"))

    def test_timeout(self):
        p = P()
        p["timeout"] = -1
        j = self.go(self.job(p), FakeApi(lambda g, a: None))
        self.assertEqual((j["status"], j["error_key"], j["error"]), ("error", "err.timeout", "Timeout > -1 s"))
        self.m["interrupt"].assert_called()

    def test_execution_errors(self):
        j = self.go(self.job(P()), FakeApi(lambda g, a: err_hist(exception_type="torch.OutOfMemoryError", exception_message="CUDA out of memory")))
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.vram_oom"))
        self.m["stop_server"].assert_called_once()            # fresh ComfyUI for the next job after a memory error
        interrupted = {"status": {"status_str": "error", "messages": []}, "outputs": {}}
        j = self.go(self.job(P()), FakeApi(lambda g, a: interrupted))
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.interrupted"))
        j = self.job(P())
        j = self.go(j, FakeApi(lambda g, a: j.update(cancel=True) or interrupted))
        self.assertEqual(j["status"], "cancelled")

    def test_setup_errors(self):
        self.m["ensure_server"].side_effect = Msg("err.comfy_not_found", "ComfyUI not found: {dir}", dir="X")
        j = self.go(self.job(P()), FakeApi(lambda g, a: None))
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.comfy_not_found"))
        self.m["ensure_server"].side_effect = RuntimeError("connection refused")
        j = self.go(self.job(P()), FakeApi(lambda g, a: None))
        self.assertEqual(j["error_key"], "err.comfy_unreachable")
        self.assertIsNone(C.WATCH["cur"])
        self.assertEqual(C.WATCH["guard"], 0.0)

    def test_ram_guard(self):
        def script(g, a):
            C.WATCH["cur"].update(guard=True, guard_t=0)
            return None if a == 1 and script.n < 1 else err_hist(exception_type="", exception_message="")
        script.n = 0

        def counted(g, a):
            r = script(g, a)
            script.n += 1
            return r
        j = self.go(self.job(P()), FakeApi(counted))
        self.assertEqual((j["status"], j["error_key"], j["hint_key"]), ("error", "err.ram_guard", "err.hint_ram_oom"))
        self.m["kill_tree"].assert_called()                   # the interrupt had no effect for 45 s
        self.m["stop_server"].assert_called()

    def test_generic_error_when_nothing_was_set(self):
        # an error status with no message at all still says something
        j = self.job(P())
        with mock.patch.object(create, "_err_classified"), mock.patch.object(C, "api", side_effect=RuntimeError("x")):
            create.run_job(j)
        self.assertEqual((j["status"], j["error_key"]), ("error", "err.generic"))


# ---------------------------------------------------------------- background loops
class TestLoops(CreateCase):
    def test_worker(self):
        create.JOBS[:] = [{"id": "a", "status": "queued", "params": {}}, {"id": "b", "status": "queued", "params": {}}]
        runs = []

        def run(job):
            runs.append(job["id"])
            job["status"] = "done"
            if job["id"] == "a":
                raise ValueError("boom")
            raise Stop()
        acq = iter([False, True, True])
        with mock.patch.object(create, "run_job", side_effect=run), mock.patch.object(C, "acquire", side_effect=lambda o: next(acq)), \
                mock.patch.object(C, "release") as rel, mock.patch.object(create.time, "sleep") as sl, self.assertRaises(Stop):
            create.worker()
        self.assertEqual(runs, ["a", "b"])
        sl.assert_called_once_with(2)
        self.assertEqual((create.JOBS[0]["status"], create.JOBS[0]["error"]), ("error", "boom"))
        self.assertEqual(rel.call_count, 1)                    # released only once the queue was empty

    def test_worker_waits_for_a_job(self):
        create.JOBS[:] = []
        waits = []

        def wait(timeout):
            waits.append(timeout)
            create.JOBS.append({"id": "late", "status": "queued", "params": {}})
        with mock.patch.object(create.COND, "wait", side_effect=wait), mock.patch.object(C, "acquire", return_value=True), \
                mock.patch.object(create, "run_job", side_effect=Stop), mock.patch.object(C, "release"), self.assertRaises(Stop):
            create.worker()
        self.assertEqual(waits, [2.0])

    def test_idle_watch(self):
        create.JOBS[:] = [{"params": {"idle_stop_min": 1}}]
        create.LAST["activity"] = 0
        ticks = iter([None, None, Stop()])

        def sleep(s):
            t = next(ticks)
            if isinstance(t, Stop):
                raise t
            if create.JOBS and create.JOBS[0].get("params", {}).get("idle_stop_min") == 1 and stop.call_count:
                create.JOBS[:] = [{"broken": True}]           # second round: the loop swallows the KeyError
        with mock.patch.object(create.time, "sleep", side_effect=sleep), mock.patch.object(C, "server_alive", return_value=True), \
                mock.patch.object(C, "stop_server") as stop, self.assertRaises(Stop):
            create.idle_watch()
        stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
