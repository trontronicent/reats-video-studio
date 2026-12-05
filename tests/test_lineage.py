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


if __name__ == "__main__":
    unittest.main()
