r"""Lineage graph.  Run: venv\Scripts\python.exe -m unittest tests.test_lineage"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lineage  # noqa: E402


def vid(i, mode, params=None, **extra):
    return {"id": i, "title": i, "file": "studio/%s.mp4" % i, "mode": mode, "params": params or {}, "fps": 24, "sec": 7.7, **extra}


def img(i, file, **extra):
    return {"id": i, "file": file, "thumb": i + ".webp", "name": i, "source": "generated", "meta": {}, **extra}


class T(unittest.TestCase):
    def parents(self, g, key):
        return sorted((e["role"], e["p"]) for e in g["edges"] if e["c"] == key)

    def test_a_take_with_start_keyframe_end_and_audio(self):
        v = vid("a" * 10, "a2v", {"image_start": "genera_1.png", "image_end": "u_x.png", "audio_file": "a_0123456789abcdef.mp3",
                                  "keyframes": [{"image": "genera_2.png", "idx": 80, "strength": 0.8}], "source_video": "stale00000"},
                inputs={"start": {"orig": "genera_1.png", "kept": "k.png"}})
        g = lineage.build([v], [img("i1", "genera_1.png"), img("i2", "genera_2.png")],
                          [{"id": "au_1", "file": "au_0123456789abcdef.mp3", "name": "song"}], [])
        self.assertEqual(self.parents(g, "video:" + v["id"]),
                         [("audio", "audio:au_1"), ("end", "upload:u_x.png"), ("keyframe", "image:i2"), ("start", "image:i1")])
        kf = next(e for e in g["edges"] if e["role"] == "keyframe")
        self.assertEqual((round(kf["sec"], 2), kf["frame"], kf["index"]), (3.33, 80, 1))
        self.assertEqual(next(e for e in g["edges"] if e["role"] == "start")["used"], "/libimg/k.png")
        self.assertNotIn("video:stale00000", g["nodes"])

    def test_stale_form_fields_do_not_count(self):
        v = vid("b" * 10, "t2v", {"image_start": "genera_1.png", "audio_file": "a_1.wav", "source_video": "x", "pose": {"on": False, "source": "image", "image": "genera_1.png"}})
        self.assertEqual(lineage.build([v], [img("i1", "genera_1.png")], [], [])["edges"], [])

    def test_chains_deleted_sources_and_editor(self):
        a, b = "a" * 10, "c" * 10
        videos = [vid(b, "cont", cont={"source_id": a}), vid("e" * 10, "edit", editor={"project_id": "p1", "assets": [["video", b]]})]
        grab = img("f1", "lib_f.png", source="frame_grab", meta={"original_name": "frame_%s_3500ms.png" % b})
        swap = img("s1", "facesw_1.png", meta={"faceswap": {"target_id": "f1", "source_ids": ["nope"]}})
        proj = {"id": "p1", "name": "P", "clips": [{"asset": {"type": "video_audio", "id": b}}, {"asset": {"type": "video", "id": b}},
                                                    {"asset": {"type": "title", "id": "title"}}]}
        g = lineage.build(videos, [grab, swap], [], [proj])
        self.assertEqual(self.parents(g, "video:" + b), [("continued", "video:" + a)])
        self.assertTrue(g["nodes"]["video:" + a]["missing"])
        self.assertEqual(self.parents(g, "image:f1"), [("frame", "video:" + b)])
        self.assertEqual(self.parents(g, "image:s1"), [("fs_source", "image:nope"), ("fs_target", "image:f1")])
        self.assertEqual(self.parents(g, "project:p1"), [("clip", "video:" + b)])
        self.assertEqual(self.parents(g, "video:" + "e" * 10), [("clip", "video:" + b), ("export", "project:p1")])

    def test_remembered_origin_of_a_draft_upload(self):
        v = vid("d" * 10, "i2v", {"image_start": "u_f.png"})
        g = lineage.build([v], [], [], [], origins={"u_f.png": {"video": "a" * 10, "sec": 1.5}})
        self.assertEqual(self.parents(g, "upload:u_f.png"), [("frame", "video:" + "a" * 10)])
        self.assertEqual(lineage.frame_origin("frame_%s_1500ms.png" % ("a" * 10)), {"video": "a" * 10, "sec": 1.5})
        self.assertIsNone(lineage.frame_origin("clipboard.png"))

    def test_an_upload_taken_into_the_library_is_that_picture(self):
        v = vid("d" * 10, "i2v", {"image_start": "u_0123456789abcdef.png"})
        g = lineage.build([v], [img("i9", "lib_0123456789ab_beef.png")], [], [],
                          origins={"u_0123456789abcdef.png": {"video": "a" * 10, "sec": 2.0}})
        self.assertEqual(self.parents(g, "video:" + "d" * 10), [("start", "image:i9")])
        self.assertEqual(self.parents(g, "image:i9"), [("frame", "video:" + "a" * 10)])
        self.assertNotIn("upload:u_0123456789abcdef.png", g["nodes"])

    def test_origins_of_deleted_uploads_are_forgotten(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as td, mock.patch.object(lineage, "ORIGINS", os.path.join(td, "origins.json")):
            lineage.record_origin("u_a.png", {"video": "a" * 10, "sec": 1.0})
            lineage.record_origin("u_b.png", {"project": "p1", "sec": 2.0})
            t = lineage.read_origins()["u_a.png"]["t"]
            lineage.record_origin("u_a.png", {"video": "a" * 10, "sec": 1.0})       # same again: file untouched
            self.assertEqual(lineage.read_origins()["u_a.png"]["t"], t)
            self.assertEqual(lineage.prune_origins(lambda name: name == "u_b.png"), 1)
            self.assertEqual(list(lineage.read_origins()), ["u_b.png"])
            self.assertEqual(lineage.prune_origins(lambda name: True), 0)

    def test_odd_entries_are_left_out_instead_of_failing(self):
        good = vid("g" * 10, "i2v", {"image_start": "genera_1.png"})
        odd = [vid("h" * 10, "cont", cont="not a dict"), vid("k" * 10, "i2v", {"keyframes": ["oops"]}), "junk", {"no": "id"}]
        g = lineage.build([good, *odd], [img("i1", "genera_1.png"), {"id": "bad"}], [{"id": "a1"}], [{"id": "p1", "clips": [None]}])
        self.assertEqual(self.parents(g, "video:" + "g" * 10), [("start", "image:i1")])
        self.assertIn("video:" + "h" * 10, g["nodes"])
        self.assertNotIn("image:bad", g["nodes"])


    def test_upscale_pose_and_inputs_still_on_disk(self):
        up = vid("u" * 10, "upscale", upscaled_from="a" * 10)
        pv = vid("p" * 10, "i2v", {"image_start": "studio_in.png", "proc": {"start": "studio_proc.png"},
                                    "pose": {"on": True, "source": "video", "video": "a" * 10, "strength": 0.7}})
        pi = vid("q" * 10, "t2v", {"pose": {"on": True, "source": "image", "image": "genera_p.png"}}, inputs={"pose": {"kept": "pk.png"}})
        disk = {("input", "studio_in.png"), ("input", "studio_proc.png"), ("libimg", "pk.png")}
        g = lineage.build([vid("a" * 10, "t2v"), up, pv, pi], [img("ip", "genera_p.png")], [], [],
                          has_file=lambda kind, name: (kind, name) in disk)
        self.assertEqual(self.parents(g, "video:" + "u" * 10), [("upscaled", "video:" + "a" * 10)])
        self.assertEqual(self.parents(g, "video:" + "p" * 10), [("pose_video", "video:" + "a" * 10), ("start", "upload:studio_in.png")])
        start = g["nodes"]["upload:studio_in.png"]
        self.assertEqual((start["url"], start["missing"]), ("/input/studio_in.png", False))
        self.assertEqual(next(e for e in g["edges"] if e["role"] == "start")["used"], "/input/studio_proc.png")
        pose = next(e for e in g["edges"] if e["role"] == "pose_image")
        self.assertEqual((pose["c"], pose["p"], pose["used"]), ("video:" + "q" * 10, "image:ip", "/libimg/pk.png"))

    def test_images_and_sounds_with_their_sources(self):
        ref = img("r1", "genera_r.png", meta={"refs": [{"id": "i0", "index": 2}], "pose": {"image": "u_pose.png"}})
        ext = {"id": "ae", "file": "au_ext.wav", "origin": {"video_id": "a" * 10}}
        loop = {"id": "al", "file": "au_loop.wav", "origin": {"draft_audio": "a_gone.wav", "start": 4.0}}
        g = lineage.build([vid("a" * 10, "t2v")], [img("i0", "genera_0.png"), ref], [ext, loop], [],
                          origins={"a_gone.wav": {"project": "p9", "sec": 12.0}}, has_file=lambda kind, name: False)
        self.assertEqual(self.parents(g, "image:r1"), [("pose_image", "upload:u_pose.png"), ("ref", "image:i0")])
        self.assertEqual(next(e for e in g["edges"] if e["role"] == "ref")["index"], 2)
        self.assertEqual(self.parents(g, "audio:ae"), [("extracted", "video:" + "a" * 10)])
        self.assertEqual(self.parents(g, "audio:al"), [("loop", "sound:a_gone.wav")])
        snd = g["nodes"]["sound:a_gone.wav"]
        self.assertEqual((snd["url"], snd["missing"]), ("", True))
        self.assertEqual(self.parents(g, "sound:a_gone.wav"), [("timeline", "project:p9")])
        self.assertTrue(g["nodes"]["project:p9"]["missing"])
        self.assertEqual(g["nodes"]["upload:u_pose.png"]["url"], "")

    def test_entries_with_broken_fields_are_reported_once(self):
        from unittest import mock
        bad_v = vid("x" * 10, "t2v", "not a dict")
        bad_i = img("bi", "genera_b.png", meta="not a dict")
        lineage._reported.discard("video:" + "x" * 10)
        lineage._reported.discard("image:bi")
        with mock.patch.object(lineage.C, "log") as log:
            g = lineage.build([bad_v, bad_v], [bad_i], [], [])
            lineage.build([bad_v], [bad_i], [], [])
        self.assertNotIn("video:" + "x" * 10, g["nodes"])
        self.assertNotIn("image:bi", g["nodes"])
        said = [c.args[0] for c in log.call_args_list]
        self.assertEqual(len(said), 2, said)
        self.assertTrue(any("video:" + "x" * 10 in m for m in said) and any("image:bi" in m for m in said))
        with mock.patch.object(lineage.C, "log", side_effect=RuntimeError("log closed")):
            lineage._skipped("audio", "junk", ValueError("x"))           # a failing log never breaks the graph

    def test_origin_file_trouble_never_fails_an_upload(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "origins.json")
            with mock.patch.object(lineage, "ORIGINS", path):
                with open(path, "w", encoding="utf8") as fh:
                    fh.write("[1, 2]")                                    # valid JSON, wrong shape
                self.assertEqual(lineage.read_origins(), {})
                with open(path, "w", encoding="utf8") as fh:
                    fh.write("{broken")
                self.assertEqual(lineage.read_origins(), {})
                with mock.patch.object(lineage, "_write_origins", side_effect=OSError("disk full")), \
                        mock.patch.object(lineage.C, "log") as log:
                    lineage.record_origin("u_a.png", {"video": "a" * 10})
                    self.assertEqual(lineage.prune_origins(lambda n: False), 0)
                own = [c for c in log.call_args_list if c.args[0].startswith("lineage:")]
                self.assertEqual(len(own), 1)                             # prune found nothing to write
                self.assertFalse(os.path.exists(path))                    # the damaged one was kept aside, not written over
                self.assertEqual(len(lineage.libstore.damaged_copies(path)), 1)
                real_stat = os.stat

                def stat_fails_for_origins(p, *a, **k):
                    if p == path:
                        raise OSError("gone")
                    return real_stat(p, *a, **k)
                with mock.patch.object(lineage.os, "stat", side_effect=stat_fails_for_origins):
                    lineage._write_origins({"u_b.png": {}})
                self.assertIsNone(lineage._origins_cache["key"])          # cache dropped, file read again next time
                self.assertEqual(list(lineage.read_origins()), ["u_b.png"])

    def test_graph_reads_the_live_libraries(self):
        import tempfile
        from unittest import mock
        import audio_library, create, drafts, editor, img_library
        import common as C
        with tempfile.TemporaryDirectory() as td:
            for d in ("img", "inp", "aud", "lib"):
                os.makedirs(os.path.join(td, d))
            open(os.path.join(td, "inp", "studio_s.png"), "wb").close()

            def get(pid):
                if pid == "gone":
                    raise C.Msg("err.x", "gone")
                return {"id": pid, "name": "P", "clips": [{"asset": {"type": "image", "id": "i1"}}]}
            with mock.patch.dict(create.LIB, {"items": [vid("a" * 10, "i2v", {"image_start": "studio_s.png"})]}), \
                    mock.patch.dict(img_library.STATE, {"items": [img("i1", "genera_1.png")]}), \
                    mock.patch.dict(audio_library.STATE, {"items": []}), \
                    mock.patch.object(editor, "list_projects", return_value=[{"id": "p1"}, {"id": "gone"}]), \
                    mock.patch.object(editor, "peek", side_effect=get), \
                    mock.patch.object(drafts, "IMG", os.path.join(td, "img")), mock.patch.object(drafts, "AUD", os.path.join(td, "aud")), \
                    mock.patch.object(drafts, "LIBIMG", os.path.join(td, "lib")), mock.patch.object(C, "INP", os.path.join(td, "inp")), \
                    mock.patch.object(lineage, "ORIGINS", os.path.join(td, "origins.json")):
                g = lineage.graph()
        self.assertEqual(self.parents(g, "project:p1"), [("clip", "image:i1")])
        self.assertNotIn("project:gone", g["nodes"])
        self.assertFalse(g["nodes"]["upload:studio_s.png"]["missing"])


if __name__ == "__main__":
    unittest.main()
