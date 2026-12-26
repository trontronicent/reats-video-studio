r"""Editor backend: project store, normalisation, filter graph, numpy mix and a tiny real render.
Run:  venv\Scripts\python.exe -I video_studio\tests\test_editor.py"""
import json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import numpy as np

import common as C
import editor
import editor_export as EX


def proj(**kw):
    p = editor.new_project("T", 320, 240, 24)
    p.update(kw)
    return editor.normalize(p)


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._dir, editor.DIR = editor.DIR, self.tmp

    def tearDown(self):
        editor.DIR = self._dir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_crud_and_conflict(self):
        p = editor.create("Mein Schnitt", {"w": 1281, "h": 704, "fps": 25})
        self.assertEqual((p["settings"]["w"], p["settings"]["fps"], p["rev"]), (1280, 25, 1))
        self.assertEqual([x["id"] for x in editor.list_projects()], [p["id"]])
        p["name"] = "Neu"
        r = editor.save(p, base_rev=1)
        self.assertEqual(r["rev"], 2)
        stale = editor.save(dict(p, name="Alt"), base_rev=1)
        self.assertTrue(stale["conflict"])
        self.assertEqual(stale["project"]["name"], "Neu")
        # a window's own newer save is no conflict, an older one or another window's is
        self.assertEqual(editor.save(p, base_rev=2, by=["w1", 1])["rev"], 3)
        self.assertEqual(editor.save(dict(p, name="Neuer"), base_rev=2, by=["w1", 3])["rev"], 4)
        self.assertTrue(editor.save(p, base_rev=2, by=["w1", 2])["conflict"])
        self.assertTrue(editor.save(p, base_rev=2, by=["w2", 9])["conflict"])
        self.assertTrue(editor.save(p, base_rev=2, by="w1")["conflict"])
        self.assertEqual(editor.get(p["id"])["name"], "Neuer")
        editor.rename(p["id"], "Umbenannt")                        # by any window: older pages must not undo it
        self.assertTrue(editor.save(p, base_rev=2, by=["w1", 4])["conflict"])
        d = editor.duplicate(p["id"])
        self.assertNotEqual(d["id"], p["id"])
        editor.rename(d["id"], "Kopie")
        self.assertEqual(editor.get(d["id"])["name"], "Kopie")
        editor.delete(p["id"])
        self.assertEqual(len(editor.list_projects()), 1)

    def test_a_project_of_a_newer_studio_is_refused_and_left_alone(self):
        p = editor.create("Neu")
        f = editor._path(p["id"])
        raw = dict(p, schema=editor.SCHEMA + 1, future={"x": 1})
        with open(f, "w", encoding="utf8") as fh:
            json.dump(raw, fh)
        for call in (lambda: editor.get(p["id"]), lambda: editor.save(p, base_rev=1), lambda: editor.save(raw, base_rev=1),
                     lambda: editor.rename(p["id"], "x"), lambda: editor.duplicate(p["id"])):
            with self.assertRaises(C.Msg) as e:
                call()
            self.assertEqual(e.exception.key, "err.ed_project_newer")
        self.assertEqual(editor.peek(p["id"]), raw)
        self.assertTrue(editor.list_projects()[0]["newer"])

    def test_the_same_save_twice(self):
        p = editor.create("Neu")
        mark = lambda q, x: dict(q, markers=[{"t": 5, "label": x}])
        sent = (mark(p, "last"), p["rev"])
        editor.save(*sent, by=["win", 4])
        again = editor.save(*sent, by=["win", 4])                    # arrived, handed over once more
        self.assertEqual((again.get("conflict"), again["rev"]), (None, editor.get(p["id"])["rev"]))
        self.assertTrue(editor.save(dict(p, name="Alt"), p["rev"], by=["win", 3])["conflict"])      # an older one that was overtaken
        q = editor.get(p["id"])
        editor.save(mark(q, "newer"), q["rev"], by=["other", 1])
        editor.save(*sent, by=["win", 4])
        self.assertEqual(editor.get(p["id"])["markers"][0]["label"], "newer")
        self.assertTrue(editor.save(*sent, by=["third", 1])["conflict"])       # never seen: a real conflict

    def test_the_same_save_after_a_restart(self):
        p = editor.create("Neu")
        sent = (dict(p, markers=[{"t": 5, "label": "last"}]), p["rev"])
        editor.save(*sent, by=["win", 4])
        C.WRITERS.clear(); C.SEEN.clear()
        self.assertNotIn("conflict", editor.save(*sent, by=["win", 4]))
        editor.save(dict(editor.get(p["id"]), markers=[]), by=["other", 1])
        C.WRITERS.clear(); C.SEEN.clear()
        self.assertTrue(editor.save(*sent, by=["win", 4])["conflict"])         # unknown: kept as a copy, never dropped

    def test_a_refused_save_does_not_count_as_received(self):
        p = editor.create("Neu")
        editor.save(dict(p, markers=[]), p["rev"], by=["other", 1])
        sent = (dict(p, markers=[{"t": 5, "label": "last"}]), 0)
        self.assertTrue(editor.save(*sent, by=["win", 4])["conflict"])
        self.assertTrue(editor.save(*sent, by=["win", 4])["conflict"])

    def test_a_damaged_project_stays_in_the_list_and_the_open_page_replaces_it(self):
        good, p = editor.create("Good"), editor.create("Song \u00e4")
        f = editor._path(p["id"])
        with open(f, encoding="utf8") as fh:
            text = fh.read()
        with open(f, "w", encoding="utf8") as fh:
            fh.write(text[:len(text) // 2])                                  # cut off by a power cut
        bad = next(x for x in editor.list_projects() if x["id"] == p["id"])
        self.assertEqual((bad["name"], bad["unreadable"]), ("Song \u00e4", "damaged"))
        self.assertNotIn("unreadable", next(x for x in editor.list_projects() if x["id"] == good["id"]))
        with mock.patch.object(editor.libstore, "write", side_effect=OSError("disk full")):
            for _ in range(3):
                self.assertRaises(OSError, editor.save, dict(p, markers=[]), p["rev"], by=["win", 0])
        r = editor.save(dict(p, markers=[{"t": 5, "label": "mine"}]), p["rev"], by=["win", 1])      # tried again: works
        self.assertEqual(r["rev"], p["rev"] + 1)
        self.assertEqual(editor.get(p["id"])["markers"][0]["label"], "mine")
        self.assertEqual(editor.get(p["id"])["created"], p["created"])
        kept = [n for n in os.listdir(editor.DIR) if ".damaged-" in n]
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(editor.list_projects()), 2)                     # the kept file is no project of its own

    def test_a_locked_project_is_not_written_over(self):
        p = editor.create("Neu")
        f, real = editor._path(p["id"]), open

        def held(name, *a, **k):
            if name == f:
                raise PermissionError(13, "in use")
            return real(name, *a, **k)
        editor._list_cache.clear()
        with mock.patch("builtins.open", held), mock.patch.object(editor.time, "sleep", lambda s: None):
            self.assertEqual(editor.list_projects()[0]["unreadable"], "locked")
            with self.assertRaises(C.Msg) as e:
                editor.save(dict(p, markers=[{"t": 5, "label": "x"}]), p["rev"])
            self.assertEqual(e.exception.key, "err.lib_blocked")
        self.assertEqual(editor.get(p["id"])["markers"], [])

    def test_files_that_are_no_project_are_damaged_not_a_crash(self):
        p = editor.create("Neu")
        for text in ("[]", "null", "5", "{", ""):
            with open(editor._path(p["id"]), "w", encoding="utf8") as fh:
                fh.write(text)
            with self.assertRaises(C.Msg) as e:
                editor.get(p["id"])
            self.assertEqual(e.exception.key, "err.ed_project_damaged")
            self.assertEqual(editor.list_projects()[0]["unreadable"], "damaged")
        os.remove(editor._path(p["id"]))
        with self.assertRaises(C.Msg) as e:
            editor.get(p["id"])
        self.assertEqual(e.exception.key, "err.ed_project_missing")

    def test_bad_ids(self):
        for bad in ("../x", "p_zz", "", None):
            with self.assertRaises(C.Msg):
                editor.get(bad)


class Normalize(unittest.TestCase):
    def test_clamps_and_drops(self):
        p = editor.normalize({"id": "p_000000000000", "settings": {"w": 99999, "h": 3, "fps": 23.9},
                              "tracks": [{"id": "v1", "kind": "video"}, {"id": "v1", "kind": "video"}, {"id": "a1", "kind": "audio", "gain_db": 99},
                                         {"id": "x", "kind": "nope"}],
                              "clips": [{"id": "c1", "track": "v1", "asset": {"type": "video", "id": "v"}, "src_in": 10, "src_out": 5, "start": -4},
                                        {"id": "c2", "track": "v1", "asset": {"type": "audio", "id": "a"}},          # wrong kind for track
                                        {"id": "c3", "track": "a1", "asset": {"type": "audio", "id": "a"}, "src_in": 0, "src_out": 48, "fade_in": 500}]})
        s = p["settings"]
        self.assertEqual((s["w"], s["h"], s["fps"]), (3840, 64, 23.976))
        self.assertEqual([t["id"] for t in p["tracks"]], ["v1", "a1"])
        self.assertEqual(p["tracks"][1]["gain_db"], 12)
        self.assertEqual([c["id"] for c in p["clips"]], ["c1", "c3"])
        c1 = p["clips"][0]
        self.assertEqual((c1["src_in"], c1["src_out"], c1["start"]), (10, 11, 0))
        self.assertEqual(p["clips"][1]["fade_in"], 48)

    def test_overlaps_and_end(self):
        p = proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 24, "start": 0},
                        {"id": "b", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 24, "start": 20}])
        self.assertEqual(editor.overlaps(p), [("v1", "a", "b")])
        self.assertEqual(editor.end_frame(p), 44)


class Fields(unittest.TestCase):
    """The fields a project may have. A new one belongs into this list AND raises editor.SCHEMA: an older studio then
    refuses the project instead of dropping the field."""
    SCHEMA = 1
    KNOWN = {
        "project": "clips created export_range grid id markers name range rev schema settings tracks transitions updated",
        "settings": "bg fps gap h sample_rate w",
        "track": "gain_db id kind lock mute name pan solo",
        "clip": "asset border_color border_w crop_b crop_l crop_r crop_t curves fade_in fade_out fit gain_db id link name opacity pan "
                "radius rot scale shadow shadow_blur shadow_x shadow_y src_in src_out start title track x y",
        "title": "box color pos size text wrap",
        "transition": "a b dur id link track type",
        "marker": "label t",
        "grid": "clip mode ruler snap",
    }

    def test_new_fields_raise_the_schema(self):
        look = {k: v for k, v in dict(opacity=.5, scale=2, x=1, y=1, crop_l=1, crop_r=1, crop_t=1, crop_b=1, rot=5, radius=4, border_w=2,
                                      shadow=.5, shadow_blur=9, shadow_x=3, shadow_y=3, border_color="#112233").items()}
        p = proj(range=[0, 9], export_range=[0, 9], markers=[{"t": 1, "label": "m"}], grid={"mode": "follow", "snap": "bar", "ruler": "bars"},
                 tracks=[{"id": "v1", "kind": "video"}, {"id": "a1", "kind": "audio"}],
                 clips=[{"id": "c1", "track": "v1", "asset": {"type": "title"}, "src_in": 0, "src_out": 48, "start": 0, "link": "l", "name": "n",
                         "title": {"text": "T"}, "curves": {"opacity": [{"t": 0, "v": 0}, {"t": 9, "v": 1}]}, **look},
                        {"id": "c2", "track": "a1", "asset": {"type": "audio", "id": "x"}, "src_in": 0, "src_out": 48, "start": 0}],
                 transitions=[{"id": "t", "track": "v1", "a": "c1", "b": None, "type": "fade", "dur": 5, "link": "l"}])
        keys = lambda *ds: " ".join(sorted(set().union(*ds)))  # noqa: E731
        found = {"project": keys(p), "settings": keys(p["settings"]), "track": keys(*p["tracks"]), "clip": keys(*p["clips"]),
                 "title": keys(p["clips"][0]["title"]), "transition": keys(*p["transitions"]), "marker": keys(*p["markers"]), "grid": keys(p["grid"])}
        self.assertEqual(found, self.KNOWN, "new project field: raise editor.SCHEMA, then update SCHEMA and KNOWN here")
        self.assertEqual(editor.SCHEMA, self.SCHEMA)


class Graph(unittest.TestCase):
    def test_gaps_tracks_and_overlay(self):
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}, {"id": "a1", "kind": "audio"}],
                 clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 12, "src_out": 36, "start": 24},
                        {"id": "b", "track": "v2", "asset": {"type": "image", "id": "y"}, "src_in": 0, "src_out": 24, "start": 0, "fit": "fill"}])
        assets = {"a": {"path": "a.mp4", "kind": "video"}, "b": {"path": "b.png", "kind": "image"}}
        args, g, T = EX.build(p, assets)
        self.assertEqual(T, 48)
        self.assertEqual(args, ["-ss", "0.500000", "-t", "1.083333", "-i", "a.mp4", "-loop", "1", "-framerate", "24", "-t", "1.083333", "-i", "b.png"])
        self.assertIn("color=c=0x000000:s=320x240:r=24:d=1.041667,format=yuv420p,trim=end_frame=24,setsar=1,settb=1/24[t0s0]", g)
        self.assertIn("[0:v]setpts=PTS-STARTPTS,fps=24,trim=end_frame=24,", g)
        self.assertIn("[t0s0][t0s1]concat=n=2:v=1:a=0,settb=1/24[t0j0]", g)
        self.assertIn("crop=320:240", g)                          # fill
        self.assertIn("color=c=black@0", g)                       # transparent gap on the upper track
        self.assertIn("[trk0][trk1]overlay=0:0", g)
        self.assertTrue(g.rstrip().endswith("[vout]"))
        self.assertEqual(EX.build(p, assets), (args, g, T))       # deterministic

    def test_muted_and_empty(self):
        p = proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 10, "start": 0}])
        p["tracks"][0]["mute"] = True
        args, g, T = EX.build(p, {"a": {"path": "a.mp4", "kind": "video"}})
        self.assertEqual(args, [])
        self.assertIn("[trk0]format=yuv420p[vout]", g)
        with self.assertRaises(C.Msg):
            EX.build(proj(), {})

    def test_transition_handles_and_offsets(self):
        # A uses source 0..48 of a 60-frame clip (12 frames of handle), B starts at source 0 (no handle -> frozen frames)
        p = proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 48, "start": 0},
                        {"id": "b", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 48, "start": 48}],
                 transitions=[{"id": "t", "track": "v1", "a": "a", "b": "b", "type": "wipeleft", "dur": 12}])
        assets = {k: {"path": k + ".mp4", "kind": "video", "dur": 2.5} for k in "ab"}
        args, g, T = EX.build(p, assets)
        self.assertEqual(T, 96)
        self.assertIn("trim=end_frame=54,", g)                                   # A: 48 + 6 real handle frames
        self.assertIn("trim=end_frame=48,setpts=PTS-STARTPTS,tpad=start=6:stop=0:start_mode=clone", g)   # B: 6 frozen frames
        self.assertIn("xfade=transition=wipeleft:duration=0.500000:offset=1.750000", g)                    # (54 - 12) / 24
        self.assertEqual(args[:2], ["-ss", "0.000000"])

    def test_fractional_fps(self):
        self.assertEqual(EX.fps_expr(23.976), "24000/1001")
        self.assertEqual(EX.fps_expr(25), "25")


class Transitions(unittest.TestCase):
    def clips(self):
        return [{"id": "a", "track": "v1", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 10, "start": 0},
                {"id": "b", "track": "v1", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 10, "start": 10},
                {"id": "c", "track": "v1", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 10, "start": 20}]

    def test_prune(self):
        x = lambda i, a, b, d, tr="v1": {"id": i, "track": tr, "a": a, "b": b, "type": "fade", "dur": d}
        p = proj(clips=self.clips(), transitions=[x("1", "a", "b", 8), x("2", "b", "c", 40), x("3", "a", "c", 4), x("4", "a", "b", 4)])
        self.assertEqual([(t["id"], t["dur"]) for t in p["transitions"]], [("1", 8), ("2", 12)])    # b keeps 6 frames after 1 took 4
        big = proj(clips=self.clips(), transitions=[x("1", "a", "b", 40), x("2", "b", "c", 40)])
        self.assertEqual([(t["id"], t["dur"]) for t in big["transitions"]], [("1", 20)])         # 1 uses all of b: no room for 2
        q = proj(clips=self.clips(), transitions=[x("1", "a", "gone", 6), {"id": "z", "track": "v1", "a": "a", "b": "b", "type": "bogus", "dur": 6}])
        self.assertEqual([(t["id"], t["type"]) for t in q["transitions"]], [("z", "fade")])
        p["clips"][1]["start"] = 11                                                              # gap -> transition gone
        self.assertEqual([t["id"] for t in editor.prune(p)], [])

    def test_equal_power_crossfade(self):
        clip = lambda cid, st: {"id": cid, "track": "a1", "asset": {"type": "audio", "id": "s"}, "src_in": 24, "src_out": 72, "start": st}
        p = proj(tracks=[{"id": "a1", "kind": "audio"}], clips=[clip("x", 0), clip("y", 48)],
                 transitions=[{"id": "t", "track": "a1", "a": "x", "b": "y", "type": "crossfade", "dur": 24}])
        src = np.ones((2, EX.SR * 4), dtype=np.float32)
        out = EX.mix(p, {"x": {"path": "s"}, "y": {"path": "s"}}, lambda _p: src, editor.end_frame(p))
        sr = EX.SR
        self.assertAlmostEqual(float(out[0, int(sr * 2.0)]), np.cos(np.pi / 4) + np.sin(np.pi / 4), places=3)   # middle of the cut
        self.assertAlmostEqual(float(out[0, int(sr * 0.25)]), 1.0, places=5)
        self.assertAlmostEqual(float(out[0, int(sr * 3.0)]), 1.0, places=5)
        sp = editor.spans(p)
        e = EX.envelope(p["clips"][0], np.array([-1, 0, 36, 48, 59.99, 60]), sp["x"])
        self.assertEqual(list(np.round(e, 4)), [0.0, 1.0, 1.0, round(float(np.cos(np.pi / 4)), 4), 0.0007, 0.0])


class Mix(unittest.TestCase):
    def setUp(self):
        self.src = np.ones((2, EX.SR * 4), dtype=np.float32) * 0.5

    def mixp(self, clips, tracks=None):
        p = proj(tracks=tracks or [{"id": "a1", "kind": "audio"}, {"id": "a2", "kind": "audio"}], clips=clips)
        assets = {c["id"]: {"path": "s.wav"} for c in p["clips"]}
        return EX.mix(p, assets, lambda _p: self.src, editor.end_frame(p))

    def test_place_gain_fades(self):
        out = self.mixp([{"id": "c", "track": "a1", "asset": {"type": "audio", "id": "s"}, "src_in": 0, "src_out": 24, "start": 24,
                          "gain_db": -6.0206, "fade_in": 12, "fade_out": 12}])
        self.assertEqual(out.shape, (2, EX.SR * 2))
        self.assertTrue(np.all(out[:, :EX.SR] == 0))
        self.assertAlmostEqual(float(out[0, EX.SR]), 0.0, places=6)                 # fade-in starts at 0
        self.assertAlmostEqual(float(out[0, EX.SR + EX.SR // 2 - 1]), 0.25, places=2)  # -6 dB of 0.5 after the fade-in
        self.assertLess(float(out[0, -1]), 0.001)                                    # fade-out ends at ~0

    def test_sum_mute_solo_pan(self):
        clip = lambda cid, tr: {"id": cid, "track": tr, "asset": {"type": "audio", "id": "s"}, "src_in": 0, "src_out": 24, "start": 0}
        self.assertAlmostEqual(float(self.mixp([clip("x", "a1"), clip("y", "a2")])[0, 100]), 1.0, places=5)
        tr = [{"id": "a1", "kind": "audio", "mute": True}, {"id": "a2", "kind": "audio"}]
        self.assertAlmostEqual(float(self.mixp([clip("x", "a1"), clip("y", "a2")], tr)[0, 100]), 0.5, places=5)
        tr = [{"id": "a1", "kind": "audio", "solo": True}, {"id": "a2", "kind": "audio"}]
        self.assertAlmostEqual(float(self.mixp([clip("x", "a1"), clip("y", "a2")], tr)[0, 100]), 0.5, places=5)
        c = clip("x", "a1")
        c["pan"] = -1
        out = self.mixp([c])
        self.assertAlmostEqual(float(out[1, 100]), 0.0, places=5)
        self.assertAlmostEqual(float(out[0, 100]), 0.5 * np.sqrt(2), places=4)


class Render(unittest.TestCase):
    """Real ffmpeg render through editor_export.run with lavfi sources; library writes are redirected."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        ff = C.find_bin("ffmpeg")
        self.v = os.path.join(self.tmp, "v.mp4")
        self.i = os.path.join(self.tmp, "i.png")
        self.a = os.path.join(self.tmp, "a.wav")
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", self.v], check=True)
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=200x200", "-frames:v", "1", self.i], check=True)
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=3", self.a], check=True)
        import create
        self.create = create
        self._saved = (C.OUT, create._lib_save, create.make_thumb, editor.get, editor.resolve, list(create.LIB["items"]))
        C.OUT = self.tmp
        create._lib_save = lambda: None
        create.make_thumb = lambda rel, tid: False
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}, {"id": "a1", "kind": "audio"}, {"id": "a2", "kind": "audio"}],
                 clips=[{"id": "c1", "track": "v1", "asset": {"type": "video", "id": "v"}, "src_in": 6, "src_out": 30, "start": 0, "link": "L"},
                        {"id": "c2", "track": "a1", "asset": {"type": "video_audio", "id": "v"}, "src_in": 6, "src_out": 30, "start": 0, "link": "L"},
                        {"id": "c3", "track": "v1", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 24, "start": 36},
                        {"id": "c4", "track": "v2", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 12, "start": 6},
                        {"id": "c5", "track": "a2", "asset": {"type": "audio", "id": "a"}, "src_in": 0, "src_out": 60, "start": 0, "fade_out": 24}])
        p["id"] = "p_aaaaaaaaaaaa"
        self.p = p
        paths = {"video": self.v, "video_audio": self.v, "image": self.i, "audio": self.a}
        editor.get = lambda pid: p
        editor.resolve = lambda a: {"path": paths[a["type"]], "kind": a["type"]}

    def tearDown(self):
        C.OUT, self.create._lib_save, self.create.make_thumb, editor.get, editor.resolve, items = self._saved
        self.create.LIB["items"][:] = items
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_render(self):
        j = {"id": "abcdef1234", "project": self.p, "project_id": self.p["id"], "crf": 30, "preset": "veryfast", "cancel": False, "pct": 0, "t0": 0}
        EX.run(j)
        e = self.create.LIB["items"][-1]
        self.assertEqual((e["id"], e["mode"], e["frames"], e["w"], e["h"]), ("abcdef1234", "edit", 60, 320, 240))
        out = os.path.join(self.tmp, e["file"])
        info = json.loads(subprocess.check_output([C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-count_frames",
                                                   "-show_streams", "-show_format", out]))
        vs = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((vs["width"], vs["height"], vs["r_frame_rate"], vs["nb_read_frames"]), (320, 240, "24/1", "60"))
        self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))
        self.assertAlmostEqual(float(info["format"]["duration"]), 2.5, delta=0.06)
        self.assertFalse([f for f in os.listdir(EX.CACHE) if f.startswith("exp_abcdef1234")])

    def test_export_title_and_range_into_library(self):
        """the real (non-preview) export: a title clip, keyframes and an in/out range end up as a library item"""
        p = self.p
        p["tracks"].insert(0, {"id": "v3", "kind": "video", "name": "V3", "mute": False, "lock": False})
        p["clips"].append({"id": "t1", "track": "v3", "asset": {"type": "title", "id": "title"}, "src_in": 0, "src_out": 36, "start": 12,
                           "title": {"text": "Range"}, "curves": {"opacity": [{"t": 0, "v": 0}, {"t": 12, "v": 1}]}})
        paths = {"video": self.v, "video_audio": self.v, "image": self.i, "audio": self.a}
        editor.resolve = lambda a: {"path": None, "kind": "title"} if a["type"] == "title" else {"path": paths[a["type"]], "kind": a["type"]}
        cache, EX.CACHE = EX.CACHE, os.path.join(self.tmp, "cache")
        try:
            j = {"id": "0123456789", "project": p, "project_id": p["id"], "crf": 30, "preset": "veryfast", "cancel": False, "pct": 0, "t0": 0,
                 "range": [10, 40], "preview": False}
            EX.run(j)
            e = self.create.LIB["items"][-1]
            self.assertEqual((e["id"], e["mode"], e["frames"], e["sec"]), ("0123456789", "edit", 30, 1.25))
            self.assertEqual(j["out_id"], "0123456789")
            info = json.loads(subprocess.check_output([C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-count_frames", "-show_streams",
                                                       os.path.join(self.tmp, e["file"])]))
            self.assertEqual(next(s for s in info["streams"] if s["codec_type"] == "video")["nb_read_frames"], "30")
            self.assertTrue([f for f in os.listdir(EX.CACHE) if f.startswith("title_") and f.endswith(".png")])
        finally:
            EX.CACHE = cache

    def test_render_with_transitions(self):
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}, {"id": "a1", "kind": "audio"}],
                 clips=[{"id": "v", "track": "v1", "asset": {"type": "video", "id": "v"}, "src_in": 0, "src_out": 30, "start": 0},
                        {"id": "i", "track": "v1", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 24, "start": 30},
                        {"id": "u1", "track": "v2", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 10, "start": 4},
                        {"id": "u2", "track": "v2", "asset": {"type": "image", "id": "i"}, "src_in": 0, "src_out": 10, "start": 14},
                        {"id": "x", "track": "a1", "asset": {"type": "audio", "id": "a"}, "src_in": 0, "src_out": 27, "start": 0},
                        {"id": "y", "track": "a1", "asset": {"type": "audio", "id": "a"}, "src_in": 0, "src_out": 27, "start": 27}],
                 transitions=[{"id": "t1", "track": "v1", "a": "v", "b": "i", "type": "fade", "dur": 12},
                              {"id": "t2", "track": "v2", "a": "u1", "b": "u2", "type": "circleopen", "dur": 6},
                              {"id": "t3", "track": "a1", "a": "x", "b": "y", "type": "crossfade", "dur": 10}])
        self.assertEqual(len(p["transitions"]), 3)
        p["id"] = "p_bbbbbbbbbbbb"
        editor.get = lambda pid: p
        j = {"id": "fedcba4321", "project": p, "project_id": p["id"], "crf": 30, "preset": "veryfast", "cancel": False, "pct": 0, "t0": 0}
        EX.run(j)
        out = os.path.join(self.tmp, self.create.LIB["items"][-1]["file"])
        info = json.loads(subprocess.check_output([C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-count_frames", "-show_streams", out]))
        vs = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual(vs["nb_read_frames"], "54")


    def test_preview_stays_in_the_cache_and_keeps_the_newest_four(self):
        cache, EX.CACHE = EX.CACHE, os.path.join(self.tmp, "cache")
        os.makedirs(EX.CACHE)
        try:
            for k in range(5):                                           # older previews, oldest first
                f = os.path.join(EX.CACHE, "preview_old%07d.mp4" % k)
                open(f, "wb").close()
                os.utime(f, (1000 + k, 1000 + k))
            n = len(self.create.LIB["items"])
            j = {"id": "a1b2c3d4e5", "project": self.p, "project_id": self.p["id"], "crf": 30, "preset": "veryfast", "cancel": False, "pct": 0, "t0": 0,
                 "range": [0, 24], "preview": True}
            EX.run(j)
            self.assertEqual(len(self.create.LIB["items"]), n)           # a preview is no library item
            f = EX.preview_file("a1b2c3d4e5")
            self.assertTrue(f and os.path.getsize(f) > 0)
            left = sorted(x for x in os.listdir(EX.CACHE) if x.startswith("preview_"))
            self.assertEqual(left, ["preview_a1b2c3d4e5.mp4"] + ["preview_old%07d.mp4" % k for k in (2, 3, 4)])
            for bad in ("", None, "../x", "A1B2C3D4E5", "a1b2c3d4e"):
                self.assertIsNone(EX.preview_file(bad))
            self.assertIsNone(EX.preview_file("ffffffffff"))              # well formed, but never rendered
        finally:
            EX.CACHE = cache

    def test_cancel_before_rendering_leaves_nothing(self):
        cache, EX.CACHE = EX.CACHE, os.path.join(self.tmp, "cache")
        os.makedirs(EX.CACHE)
        try:
            j = {"id": "c0c0c0c0c0", "project": self.p, "project_id": self.p["id"], "crf": 30, "preset": "veryfast", "cancel": True, "pct": 0, "t0": 0}
            with self.assertRaises(C.Msg) as e:
                EX.run(j)
            self.assertEqual(e.exception.key, "ed.cancelled")
            self.assertEqual(os.listdir(EX.CACHE), [])
            self.assertFalse(os.path.isdir(os.path.join(self.tmp, "studio")) and os.listdir(os.path.join(self.tmp, "studio")))
        finally:
            EX.CACHE = cache

    def test_range_behind_the_end_and_empty_timeline(self):
        j = {"id": "d0d0d0d0d0", "project": self.p, "project_id": self.p["id"], "crf": 30, "preset": "veryfast", "cancel": False, "pct": 0, "t0": 0,
             "range": [500, 600]}
        with self.assertRaises(C.Msg) as e:
            EX.run(j)
        self.assertEqual(e.exception.key, "err.ed_range")
        self.p["clips"] = []
        with self.assertRaises(C.Msg) as e:
            EX.run(dict(j, range=None))
        self.assertEqual(e.exception.key, "err.ed_empty")


class Jobs(unittest.TestCase):
    """The export queue without ffmpeg: submit, state, cancel, and how process() records each outcome."""
    def setUp(self):
        self.keep = (EX.JOBS, editor.get, EX.run, dict(C.BUSY))
        EX.JOBS = []
        editor.get = lambda pid: {"name": "Song " + pid}

    def tearDown(self):
        EX.JOBS, editor.get, EX.run, busy = self.keep
        C.BUSY.clear()
        C.BUSY.update(busy)

    def test_submit_cleans_its_options(self):
        jid = EX.submit("p1", {"crf": 99, "preset": "ultrafast", "range": [40, 10], "preview": 1})["id"]
        j = EX.JOBS[-1]
        self.assertEqual((j["id"], j["name"], j["status"], j["crf"], j["preset"], j["range"], j["preview"]),
                         (jid, "Song p1", "queued", 35, "medium", None, True))
        EX.submit("p2", {"crf": "x", "preset": "slow", "range": [10, 40]})
        j2 = EX.JOBS[-1]
        self.assertEqual((j2["crf"], j2["preset"], j2["range"], j2["preview"]), (18, "slow", [10, 40], False))

    def test_queue_keeps_waiting_jobs_and_state_shows_ten_newest_first(self):
        ids = [EX.submit("p", None)["id"] for _ in range(33)]
        self.assertEqual([j["id"] for j in EX.JOBS], ids)
        self.assertEqual([j["id"] for j in EX.state()["jobs"]], ids[::-1])
        for j in EX.JOBS:
            j["status"] = "ok"
        ids.append(EX.submit("p", None)["id"])
        self.assertEqual([j["id"] for j in EX.JOBS], ids[4:])            # thirty entries, only finished ones were dropped
        self.assertEqual([j["id"] for j in EX.state()["jobs"]], ids[-1:-11:-1])

    def test_cancel_queued_and_running(self):
        q = EX.submit("p", None)["id"]
        r = EX.submit("p", None)["id"]
        done = EX.submit("p", None)["id"]

        class Proc:
            stopped = False
            def terminate(self):
                Proc.stopped = True
        EX.JOBS[1].update(status="running", proc=Proc())
        EX.JOBS[2].update(status="ok")
        for jid in (q, r, done, "nothere"):
            EX.cancel(jid)
        a, b, c = EX.JOBS
        self.assertEqual((a["status"], a["cancel"]), ("cancelled", True))
        self.assertEqual((b["status"], b["cancel"], Proc.stopped), ("running", True, True))
        self.assertEqual((c["status"], c["cancel"]), ("ok", False))
        EX.JOBS[1]["proc"] = type("Broken", (), {"terminate": lambda self: 1 / 0})()
        EX.cancel(r)                                                    # a process that fails to stop is not an error

    def test_a_waiting_export_keeps_the_project_as_it_was(self):
        stored = {"id": "p1", "name": "then"}
        editor.get = lambda pid: dict(stored)
        a, b = EX.submit("p1")["id"], EX.submit("p1")["id"]
        stored["name"] = "changed later"
        seen = []

        def look(p):
            seen.append(p["name"])
            raise C.Msg("err.ed_overlap", "stop here")
        with mock.patch.object(editor, "overlaps", look):
            self.assertRaises(C.Msg, EX.run, EX.JOBS[0])
        self.assertEqual(seen, ["then"])
        self.assertNotIn("project", EX.state()["jobs"][0])
        EX.cancel(b)
        self.assertIsNone(EX.JOBS[1]["project"])                          # not kept longer than needed
        self.assertTrue(C.acquire("editor"))                              # the worker had just taken it
        EX.process(EX.JOBS[1])
        self.assertEqual(EX.JOBS[1]["status"], "cancelled")
        self.assertTrue(C.acquire("editor"))
        EX.run = lambda j: None
        EX.process(EX.JOBS[0])
        self.assertIsNone(EX.JOBS[0]["project"])
        self.assertEqual((EX.JOBS[0]["id"], EX.JOBS[0]["status"]), (a, "ok"))

    def run_job(self, effect, cancel=False):
        def fake(j):
            if effect:
                raise effect
        EX.run = fake
        j = {"id": "j", "name": "n", "cancel": cancel, "proc": object()}
        self.assertTrue(C.acquire("editor"))
        EX.process(j)
        self.assertIsNone(C.BUSY["owner"])                              # the slot is always given back
        self.assertIsNone(j["proc"])
        self.assertIn("wall_s", j)
        return j

    def test_process_records_every_outcome(self):
        j = self.run_job(None)
        self.assertEqual((j["status"], j["pct"]), ("ok", 100))
        j = self.run_job(C.Msg("err.ed_render", "Render failed: {m}", m="x"))
        self.assertEqual((j["status"], j["error"]["key"], j["error"]["params"]), ("error", "err.ed_render", {"m": "x"}))
        j = self.run_job(C.Msg("ed.cancelled", "Cancelled"), cancel=True)
        self.assertEqual(j["status"], "cancelled")
        j = self.run_job(RuntimeError("disk full"))
        self.assertEqual((j["status"], j["error"]["key"], j["error"]["params"]["m"]), ("error", "err.generic", "disk full"))


KEYS = [{"t": 0, "v": 0.0, "ease": "linear"}, {"t": 10, "v": 1.0, "ease": "in"}, {"t": 20, "v": 0.0, "ease": "inout"},
        {"t": 30, "v": 1.0, "ease": "hold"}, {"t": 40, "v": 0.5, "ease": "out"}, {"t": 50, "v": 0.0}]
# the same table is checked in editor_model.test.cjs (EdModel.curveAt)
CURVE_FIXTURE = [(-5, 0.0), (0, 0.0), (5, 0.5), (10, 1.0), (15, 0.75), (20, 0.0), (22.5, 0.15625), (30, 1.0), (39, 1.0), (40, 0.5), (45, 0.125), (60, 0.0)]


BEZ_KEYS = [{"t": 0, "v": 0.0, "ease": "bezier", "cp": [0.25, 0.1, 0.25, 1]}, {"t": 100, "v": 1.0, "ease": "bezier", "cp": [0.34, 1.56, 0.64, 1]},
            {"t": 200, "v": 0.0}]
BEZ_FIXTURE = [(0, 0.0), (25, 0.408511), (50, 0.802403), (100, 1.0), (150, -0.087401), (200, 0.0)]      # same as editor_model.test.cjs


class Curves(unittest.TestCase):
    def test_bezier(self):
        ts = np.array([t for t, _ in BEZ_FIXTURE], dtype=float)
        got = [editor.curve_at(BEZ_KEYS, t, 9.0) for t in ts]
        np.testing.assert_allclose(got, [v for _, v in BEZ_FIXTURE], atol=2e-6)
        np.testing.assert_allclose(EX.curve_np(BEZ_KEYS, ts, 9.0), got, atol=1e-12)
        self.assertEqual(editor.curve_at(BEZ_KEYS, 150, 9.0, (0.0, 1.0)), 0.0)
        self.assertEqual(float(EX.curve_np(BEZ_KEYS, np.array([150.0]), 9.0, (0.0, 1.0))[0]), 0.0)
        p = proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "title", "id": "title"}, "src_in": 0, "src_out": 24, "start": 0,
                         "curves": {"x": [{"t": 0, "v": 0, "ease": "bezier", "cp": [-3, 99, 0.5, 1]}, {"t": 20, "v": 5, "ease": "bezier"}]}}])
        self.assertEqual([k["cp"] for k in p["clips"][0]["curves"]["x"]], [[0.0, 10.0, 0.5, 1.0], list(editor.BEZ_DEF)])

    def test_fixture(self):
        got = [editor.curve_at(KEYS, t, 9.0) for t, _ in CURVE_FIXTURE]
        np.testing.assert_allclose(got, [v for _, v in CURVE_FIXTURE], atol=1e-9)
        np.testing.assert_allclose(EX.curve_np(KEYS, np.array([t for t, _ in CURVE_FIXTURE], dtype=float), 9.0), got, atol=1e-9)
        self.assertEqual(editor.curve_at([], 3, 9.0), 9.0)

    def test_normalize(self):
        p = proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "title", "id": "title"}, "src_in": 0, "src_out": 24, "start": 0,
                         "scale": 1, "opacity": 0.5, "title": {"text": "Hi", "size": 99, "color": "red"},
                         "curves": {"x": [{"t": 5, "v": 99999}, {"t": -3, "v": 1, "ease": "nope"}], "volume": [{"t": 0, "v": 1}]}}],
                 markers=[{"t": 9}, {"t": 3}], range=[30, 10])
        c = p["clips"][0]
        self.assertEqual((c.get("scale"), c["opacity"]), (None, 0.5))
        self.assertEqual((c["title"]["size"], c["title"]["color"]), (40, "#ffffff"))
        self.assertEqual(c["curves"], {"x": [{"t": -3, "v": 1.0, "ease": "linear"}, {"t": 5, "v": 4000.0, "ease": "linear"}]})
        self.assertEqual([m["t"] for m in p["markers"]], [3, 9])
        self.assertNotIn("range", p)
        self.assertEqual(proj(range=[10, 30])["range"], [10, 30])

    def test_tile_look_params(self):
        p = editor.normalize(proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 24, "start": 0,
                                          "radius": 900, "border_w": 4, "border_color": "#FF0000", "shadow": 0.5, "shadow_blur": 24, "shadow_x": -500}]))
        c = p["clips"][0]
        self.assertEqual((c["radius"], c["border_w"], c["border_color"], c["shadow"], c["shadow_x"]), (400, 4, "#ff0000", 0.5, -200))
        self.assertNotIn("shadow_blur", c)                                 # the default is not stored
        p = editor.normalize(proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "x"}, "src_in": 0, "src_out": 24, "start": 0,
                                          "border_color": "red", "curves": {"radius": [{"t": 0, "v": 1}, {"t": 4, "v": 9}]}}]))
        self.assertNotIn("border_color", p["clips"][0])
        self.assertNotIn("curves", p["clips"][0])                          # not animatable
        self.assertIsNone(editor.decor(p["clips"][0]))

    def test_crop_and_rotation_params(self):
        p = proj(clips=[{"id": "a", "track": "v1", "asset": {"type": "video", "id": "a"}, "src_in": 0, "src_out": 24, "start": 0,
                         "crop_l": 20, "crop_r": 200, "crop_t": 0, "rot": 10, "curves": {"crop_b": [{"t": 0, "v": 0}, {"t": 10, "v": 50}]}}])
        c = p["clips"][0]
        self.assertEqual((c["crop_l"], c["crop_r"], c["rot"]), (20.0, 95.0, 10.0))
        self.assertNotIn("crop_t", c)
        self.assertEqual(p["settings"]["gap"], 0)
        self.assertEqual(proj(settings={"w": 320, "h": 240, "fps": 24, "gap": 999})["settings"]["gap"], editor.GAP_MAX)
        # the second edge of a pair gives way; same numbers in editor_model.test.cjs
        self.assertEqual(editor.crop_at(c, 0), {"l": 0.2, "r": 0.75, "t": 0.0, "b": 0.0})
        self.assertEqual(editor.crop_at({"crop_l": 60, "crop_r": 60}, 0), {"l": 0.6, "r": 0.35, "t": 0.0, "b": 0.0})
        self.assertEqual(editor.crop_at(c, 5)["b"], 0.25)

    def test_volume_and_pan_curves_in_mix(self):
        p = proj(tracks=[{"id": "a1", "kind": "audio"}],
                 clips=[{"id": "c", "track": "a1", "asset": {"type": "audio", "id": "s"}, "src_in": 0, "src_out": 48, "start": 0,
                         "curves": {"volume": [{"t": 0, "v": 0}, {"t": 24, "v": -6.0206}], "pan": [{"t": 24, "v": 0}, {"t": 36, "v": -1}]}}])
        out = EX.mix(p, {"c": {"path": "s"}}, lambda _p: np.ones((2, EX.SR * 2), dtype=np.float32), 48)
        self.assertAlmostEqual(float(out[0, 0]), 1.0, places=4)
        self.assertAlmostEqual(float(out[0, EX.SR]), 0.5, places=4)
        self.assertAlmostEqual(float(out[1, int(EX.SR * 1.75)]), 0.0, places=5)
        self.assertAlmostEqual(float(out[0, int(EX.SR * 1.75)]), 0.5 * np.sqrt(2), places=4)


class OneSidedEffects(unittest.TestCase):
    def test_server_keeps_effects_with_one_clip(self):
        clips = [{"id": "a", "track": "v1", "asset": {"type": "image", "id": "a"}, "src_in": 0, "src_out": 20, "start": 0}]
        p = proj(clips=clips, transitions=[
            {"id": "i", "track": "v1", "a": None, "b": "a", "type": "fade", "dur": 12},
            {"id": "o", "track": "v1", "a": "a", "b": None, "type": "wipeup", "dur": 40},
            {"id": "n", "track": "v1", "a": None, "b": None, "type": "fade", "dur": 4},
            {"id": "g", "track": "v1", "a": "gone", "b": None, "type": "fade", "dur": 4}])
        self.assertEqual([(x["id"], x["a"], x["b"], x["dur"]) for x in p["transitions"]], [("i", None, "a", 12), ("o", "a", None, 8)])
        sp = editor.spans(p)["a"]
        self.assertEqual((sp["pre"], sp["post"], sp["tin"]["id"], sp["tout"]["id"]), (0, 0, "i", "o"))
        k = np.array([0, 6, 12, 16])
        g = EX.envelope(p["clips"][0], k, sp)
        self.assertAlmostEqual(g[0], 0)
        self.assertAlmostEqual(g[1], np.sin(np.pi / 4))
        self.assertAlmostEqual(g[3], np.cos(np.pi / 4))


class ComposeRender(unittest.TestCase):
    """Transforms, opacity keyframes, titles and ranges really rendered and checked pixel by pixel."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        ff = C.find_bin("ffmpeg")
        self.red = os.path.join(self.tmp, "red.mp4")
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=320x240:r=24:d=3", "-pix_fmt", "yuv420p", self.red], check=True)
        self.blue = os.path.join(self.tmp, "blue.mp4")
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=3", "-pix_fmt", "yuv420p", self.blue], check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def frames(self, p, assets, rng=None):
        args, graph, n = EX.build(p, assets, None, rng)
        gf = os.path.join(self.tmp, "g.txt")
        with open(gf, "w", encoding="utf8") as fh:
            fh.write(graph)
        ff = C.find_bin("ffmpeg")
        r = subprocess.run([ff, "-v", "error"] + args + [C.filter_script_opt(ff), gf, "-map", "[vout]", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf8", "replace")[-1500:])
        a = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 240, 320, 3)
        self.assertEqual(len(a), n)
        return a

    def clip(self, cid, tr="v1", n=24, start=0, typ="video", **kw):
        return dict({"id": cid, "track": tr, "asset": {"type": typ, "id": cid}, "src_in": 0, "src_out": n, "start": start}, **kw)

    def test_transparent_image_on_base_track_shows_background(self):
        from PIL import Image
        png = os.path.join(self.tmp, "half.png")
        im = Image.new("RGBA", (320, 240), (0, 0, 0, 0))
        im.paste((255, 0, 0, 255), (0, 0, 160, 240))
        im.save(png)
        p = proj(clips=[self.clip("a", n=6, typ="image")])
        p["settings"]["bg"] = "#000080"
        f = self.frames(p, {"a": {"path": png, "kind": "image"}})
        self.assertGreater(f[0, 120, 40, 0], 230)
        self.assertAlmostEqual(int(f[0, 120, 280, 2]), 128, delta=8)

    def test_effects_on_a_single_clip_against_the_background(self):
        p = proj(clips=[self.clip("a", n=48)])
        p["settings"]["bg"] = "#000080"
        p["transitions"] = [{"id": "i", "track": "v1", "a": None, "b": "a", "type": "fade", "dur": 12},
                            {"id": "o", "track": "v1", "a": "a", "b": None, "type": "wipeleft", "dur": 12}]
        f = self.frames(p, {"a": {"path": self.red, "kind": "video"}}).astype(int)
        self.assertEqual(len(f), 48)
        self.assertAlmostEqual(f[0, 120, 160, 2], 128, delta=10)          # starts as the background
        self.assertLess(f[0, 120, 160, 0], 12)
        self.assertAlmostEqual(f[6, 120, 160, 0], 127, delta=14)
        self.assertGreater(f[24, 120, 160, 0], 240)
        self.assertGreater(f[42, 120, 20, 0], 230)                        # wipe: left still red, right already background
        self.assertLess(f[42, 120, 300, 0], 20)
        self.assertLess(f[47, 120, 40, 0], 60)

    def test_effects_on_an_upper_track_uncover_the_tracks_below(self):
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=48), self.clip("top", "v2", n=48)])
        p["transitions"] = [{"id": "i", "track": "v2", "a": None, "b": "top", "type": "fade", "dur": 12},
                            {"id": "o", "track": "v2", "a": "top", "b": None, "type": "fadeblack", "dur": 12}]
        f = self.frames(p, {"base": {"path": self.blue, "kind": "video"}, "top": {"path": self.red, "kind": "video"}}).astype(int)
        self.assertEqual(len(f), 48)
        self.assertGreater(f[0, 120, 160, 2], 235)                        # only the base at first
        self.assertLess(f[0, 120, 160, 0], 20)
        mid = f[6, 120, 160]
        self.assertAlmostEqual(mid[0], 127, delta=20)
        self.assertAlmostEqual(mid[2], 127, delta=20)
        self.assertGreater(f[24, 120, 160, 0], 240)
        mid = f[42, 120, 160]                                             # "fade to black" on top is a plain fade
        self.assertGreater(mid[0] + mid[2], 225)

    def test_slide_and_wipe_effects_on_an_upper_track(self):
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=48), self.clip("top", "v2", n=48)])
        p["transitions"] = [{"id": "i", "track": "v2", "a": None, "b": "top", "type": "slideleft", "dur": 12},
                            {"id": "o", "track": "v2", "a": "top", "b": None, "type": "wiperight", "dur": 12}]
        f = self.frames(p, {"base": {"path": self.blue, "kind": "video"}, "top": {"path": self.red, "kind": "video"}}).astype(int)
        self.assertGreater(f[6, 120, 20, 2], 235)                         # sliding in from the right
        self.assertGreater(f[6, 120, 300, 0], 235)
        self.assertGreater(f[42, 120, 300, 0] + f[42, 120, 20, 0], 230)   # one side red, the other base
        self.assertGreater(f[42, 120, 300, 2] + f[42, 120, 20, 2], 230)

    def test_effect_in_a_range_render_cut_short(self):
        p = proj(clips=[self.clip("a", n=48)])
        p["transitions"] = [{"id": "o", "track": "v1", "a": "a", "b": None, "type": "fade", "dur": 24}]
        f = self.frames(p, {"a": {"path": self.red, "kind": "video"}}, (30, 36)).astype(int)
        self.assertEqual(len(f), 6)
        self.assertAlmostEqual(f[0, 120, 160, 0], 191, delta=16)          # a quarter into the fade-out
        f = self.frames(p, {"a": {"path": self.red, "kind": "video"}}, (0, 6)).astype(int)
        self.assertGreater(f[:, 120, 160, 0].min(), 240)                  # the fade-out begins later: not part of it

    def test_opacity_curve_on_base(self):
        p = proj(clips=[self.clip("a", curves={"opacity": [{"t": 0, "v": 0}, {"t": 20, "v": 1}]})])
        f = self.frames(p, {"a": {"path": self.red, "kind": "video"}})
        r = f[:, 120, 160, 0].astype(int)
        self.assertLess(r[0], 8)
        self.assertAlmostEqual(r[10], 127, delta=10)
        self.assertGreater(r[20], 240)

    def test_scale_position_on_upper_track(self):
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base"), self.clip("pip", "v2", scale=0.5, curves={"x": [{"t": 0, "v": -80}, {"t": 20, "v": 80}]})])
        f = self.frames(p, {"base": {"path": self.blue, "kind": "video"}, "pip": {"path": self.red, "kind": "video"}})
        at = lambda n, x, y: "r" if f[n, y, x, 0] > 180 else "b" if f[n, y, x, 2] > 180 else "?"
        self.assertEqual((at(0, 20, 120), at(0, 175, 120), at(0, 160, 20)), ("r", "b", "b"))          # left half, vertically centred
        self.assertEqual((at(20, 20, 120), at(20, 300, 120), at(20, 240, 200)), ("b", "r", "b"))

    def two(self, **top):
        """blue base, red clip on V2 with the given fields -> frames"""
        n, xs = top.pop("n", 24), top.pop("_x", [])
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=n), self.clip("top", "v2", n=n, **top)], transitions=xs)
        f = self.frames(p, {"base": {"path": self.blue, "kind": "video"}, "top": {"path": self.red, "kind": "video"}})
        return lambda i, x, y: "r" if f[i, y, x, 0] > 180 and f[i, y, x, 2] < 80 else "b" if f[i, y, x, 2] > 180 and f[i, y, x, 0] < 80 else "?"

    def test_static_crop_keeps_the_picture_in_place(self):
        at = self.two(crop_l=50)
        self.assertEqual((at(0, 100, 120), at(0, 220, 120), at(0, 158, 20)), ("b", "r", "b"))
        _, graph, _ = EX.build(proj(clips=[self.clip("a", crop_l=50)]), {"a": {"path": self.red, "kind": "video"}})
        self.assertIn("crop=160:240:160:0", graph)

    def test_animated_crop(self):
        at = self.two(curves={"crop_r": [{"t": 0, "v": 0}, {"t": 20, "v": 50}]})
        self.assertEqual((at(0, 300, 120), at(10, 300, 120), at(10, 200, 120), at(20, 200, 120), at(20, 100, 120)), ("r", "b", "r", "b", "r"))

    def test_rotation_and_its_pivot(self):
        at = self.two(scale=0.5, rot=90)                                  # 160 x 120 turned upright: 120 x 160
        self.assertEqual((at(0, 160, 50), at(0, 90, 120), at(0, 160, 190)), ("r", "b", "r"))
        # left half cut away, then turned about the visible centre (200, 120): 120 wide, 80 high
        for kw in ({"crop_l": 50}, {"curves": {"crop_l": [{"t": 0, "v": 50}, {"t": 10, "v": 50}]}}):
            at = self.two(scale=0.5, rot=90, **kw)
            self.assertEqual((at(0, 145, 120), at(0, 255, 120), at(0, 200, 70), at(0, 200, 150), at(0, 130, 120)), ("r", "r", "b", "r", "b"), kw)

    def test_effects_run_inside_the_tile(self):
        x = [{"id": "i", "track": "v2", "a": None, "b": "top", "type": "wipeleft", "dur": 12}]
        at = self.two(n=24, scale=0.5, x=-80, _x=x)                       # the tile covers x 0..160, y 60..180
        self.assertEqual(sorted((at(6, 40, 120), at(6, 120, 120))), ["b", "r"])       # half way through, inside the tile
        self.assertEqual((at(14, 40, 120), at(14, 120, 120), at(14, 240, 120), at(14, 80, 30)), ("r", "r", "b", "b"))

    def test_transition_between_two_clips_of_one_tile(self):
        green = os.path.join(self.tmp, "green.mp4")
        subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=lime:s=320x240:r=24:d=3", "-pix_fmt", "yuv420p", green], check=True)
        half = {"crop_r": 50}                                             # the left half of the frame, in place
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=48), self.clip("a", "v2", n=24, **half), self.clip("b", "v2", n=24, start=24, **half)],
                 transitions=[{"id": "x", "track": "v2", "a": "a", "b": "b", "type": "wipeleft", "dur": 12}])
        assets = {"base": {"path": self.blue, "kind": "video"}, "a": {"path": self.red, "kind": "video"}, "b": {"path": green, "kind": "video"}}
        self.assertTrue(EX.same_tile(p["clips"][1], p["clips"][2], assets["a"], assets["b"]))
        f = self.frames(p, assets).astype(int)
        col = lambda i, x: "r" if f[i, 120, x, 0] > 180 and f[i, 120, x, 1] < 90 else "g" if f[i, 120, x, 1] > 180 and f[i, 120, x, 0] < 90 else "b" if f[i, 120, x, 2] > 180 else "?"
        self.assertEqual(sorted((col(24, 40), col(24, 120))), ["g", "r"])         # half way: both halves of the tile
        self.assertEqual((col(24, 240), col(10, 40), col(10, 120), col(36, 40), col(36, 120)), ("b", "r", "r", "g", "g"))

    def test_dip_to_black_of_a_moved_base_clip_covers_the_picture(self):
        p = proj(clips=[self.clip("a", n=48, scale=0.5)], transitions=[{"id": "o", "track": "v1", "a": "a", "b": None, "type": "fadeblack", "dur": 24}])
        p["settings"]["bg"] = "#000080"
        f = self.frames(p, {"a": {"path": self.red, "kind": "video"}}).astype(int)
        self.assertAlmostEqual(f[0, 10, 10, 2], 128, delta=10)           # the background around the small picture
        self.assertLess(f[36, 10, 10, 2], 30)                              # half way: everything dips to black
        self.assertLess(f[36, 120, 160, 0], 30)

    def test_corners_border_and_shadow(self):
        old = EX.CACHE
        EX.CACHE = self.tmp
        try:
            look = {"scale": 0.5, "radius": 30, "border_w": 6, "border_color": "#00ff00", "shadow": 1, "shadow_blur": 0, "shadow_x": 20, "shadow_y": 20}
            p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                     clips=[self.clip("base", n=6), self.clip("top", "v2", n=6, **look)])
            f = self.frames(p, {"base": {"path": self.blue, "kind": "video"}, "top": {"path": self.red, "kind": "video"}}).astype(int)
            px = lambda x, y: tuple(f[3, y, x])                           # the tile covers x 80..240, y 60..180
            self.assertGreater(px(82, 62)[2], 180)                        # rounded corner: the base shows
            self.assertTrue(px(82, 120)[1] > 180 and px(82, 120)[0] < 90)   # border, inside the tile
            self.assertTrue(px(160, 120)[0] > 180 and px(160, 120)[2] < 80)  # the picture
            self.assertLess(max(px(230, 192)), 40)                         # shadow 20 px right and down
            self.assertGreater(px(90, 192)[2], 180)                        # ... not on the other side
            self.assertGreater(px(60, 120)[2], 180)
            # the look counts as a tile even without any move, and two clips with different looks are not one tile
            self.assertTrue(EX.tiled({"radius": 10}))
            a = {"kind": "video", "w": 320, "h": 240}
            self.assertFalse(EX.same_tile({"crop_r": 50}, {"crop_r": 50, "radius": 8}, a, a))
            self.assertTrue(EX.same_tile({"crop_r": 50, "radius": 8}, {"crop_r": 50, "radius": 8}, a, a))
        finally:
            EX.CACHE = old

    def test_look_follows_the_settled_size(self):
        """a zoom-in starts tiny: corners and shadow are sized for where the clip settles, not for its first frame"""
        d = editor.decor({"radius": 20, "shadow": 0.5, "shadow_blur": 10, "shadow_y": 10})
        g = EX.look_geometry({"curves": {"scale": [{"t": 0, "v": 0.05}, {"t": 12, "v": 0.5}]}}, d, 320, 240)
        self.assertAlmostEqual(g["r"], 40)
        self.assertAlmostEqual(g["oy"], 20)
        self.assertLess(g["m"], 60)
        g = EX.look_geometry({"rot": 90, "scale": 0.5}, d, 320, 240)      # turned a quarter: the shadow still falls down
        self.assertAlmostEqual(g["ox"], 20)
        self.assertAlmostEqual(g["oy"], 0, places=6)
        self.assertIsNone(EX.look({"radius": 20, "curves": {"crop_l": [{"t": 0, "v": 0}, {"t": 5, "v": 20}]}}))
        big = {"scale": 0.05, "shadow": 1, "shadow_blur": 200, "shadow_x": 200, "shadow_y": 200}
        self.assertLessEqual(EX.look_geometry(big, editor.decor(big), 320, 240)["m"], 324)      # margin capped by the tile size

    def test_moved_title_lands_where_it_was_moved(self):
        old = EX.CACHE
        EX.CACHE = self.tmp
        try:
            def bright(x):
                p = proj(clips=[self.clip("t", n=4, typ="title", title={"text": "HI", "size": 20}, x=x)])
                f = self.frames(p, EX._assets(p))
                cols = np.where((f[0].astype(int).sum(axis=2) > 600).any(axis=0))[0]
                return cols.min(), cols.max()
            a, b = bright(0), bright(60)
            self.assertTrue(EX.tiled({"x": 60}))
            self.assertAlmostEqual(b[0] - a[0], 60, delta=2)
            self.assertAlmostEqual(b[1] - a[1], 60, delta=2)
        finally:
            EX.CACHE = old

    def test_bezier_position_rendered(self):
        """a strongly bent segment plus a very long one (the largest expression we write) land where curve_at says"""
        keys = [{"t": 0, "v": 0.0, "ease": "bezier", "cp": [0.9, 0.0, 1.0, 0.6]}, {"t": 20, "v": 120.0, "ease": "bezier", "cp": [0.2, 1.8, 0.4, 1.0]},
                {"t": 5000, "v": -120.0}]
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=48), self.clip("pip", "v2", n=48, scale=0.25, curves={"x": keys})])
        f = self.frames(p, {"base": {"path": self.blue, "kind": "video"}, "pip": {"path": self.red, "kind": "video"}})
        for n in (0, 8, 16, 20, 40, 47):
            xs = np.where((f[n, 120, :, 0] > 150) & (f[n, 120, :, 2] < 100))[0]
            self.assertAlmostEqual(xs.min(), 120 + editor.curve_at(keys, n, 0.0, (-4000, 4000)), delta=2, msg="frame %d" % n)

    def test_animation_hits_the_exact_frame(self):
        """position and size at timeline frame n are the curve values of frame n, also for a clip that starts later"""
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=72), self.clip("pip", "v2", n=40, start=24, scale=0.25, curves={"x": [{"t": 0, "v": -80}, {"t": 40, "v": 80}]})])
        a = {"base": {"path": self.blue, "kind": "video"}, "pip": {"path": self.red, "kind": "video"}}
        f = self.frames(p, a)
        red = lambda n: np.where((f[n, 120, :, 0] > 150) & (f[n, 120, :, 2] < 100))[0]
        for n in (24, 25, 34, 44, 63):
            self.assertAlmostEqual(red(n).min(), 40 + 4 * (n - 24), delta=1, msg="x, frame %d" % n)
        p["clips"][1] = self.clip("pip", "v2", n=40, start=24, curves={"scale": [{"t": 0, "v": 0.1}, {"t": 40, "v": 0.9}]})
        f = self.frames(p, a)
        for n in (24, 34, 44, 54):
            self.assertAlmostEqual(len(red(n)), 320 * (0.1 + 0.02 * (n - 24)), delta=2.5, msg="scale, frame %d" % n)

    def test_scale_curve_and_transition(self):
        p = proj(clips=[self.clip("a", curves={"scale": [{"t": 0, "v": 0.25}, {"t": 23, "v": 1, "ease": "inout"}]}), self.clip("b", start=24)],
                 transitions=[{"id": "t", "track": "v1", "a": "a", "b": "b", "type": "fade", "dur": 12}])
        f = self.frames(p, {"a": {"path": self.red, "kind": "video", "dur": 3}, "b": {"path": self.blue, "kind": "video", "dur": 3}})
        self.assertEqual(len(f), 48)
        self.assertLess(int(f[0, 5, 5, 0]), 20)                     # small picture: corner shows the background
        self.assertGreater(int(f[0, 120, 160, 0]), 200)
        self.assertGreater(int(f[22, 10, 10, 0]), 100)              # grown to (almost) full frame, mostly still A
        self.assertGreater(int(f[40, 5, 5, 2]), 200)

    def test_title_and_range(self):
        import editor_titles
        png = editor_titles.cache_file({"text": "HI", "size": 40, "color": "#00ff00"}, 320, 240, self.tmp)
        p = proj(tracks=[{"id": "v2", "kind": "video"}, {"id": "v1", "kind": "video"}],
                 clips=[self.clip("base", n=48), self.clip("t", "v2", n=12, start=24, typ="title", title={"text": "HI", "size": 40, "color": "#00ff00"})])
        assets = {"base": {"path": self.blue, "kind": "video"}, "t": {"path": png, "kind": "image"}}
        f = self.frames(p, assets)
        green = lambda fr: int(((fr[..., 1] > 180) & (fr[..., 2] < 80)).sum())
        self.assertEqual((green(f[10]), green(f[40])), (0, 0))
        self.assertGreater(green(f[30]), 500)
        self.assertGreater(int(f[30, 5, 5, 2]), 200)                # around the text the picture below shows through
        cut = self.frames(p, assets, rng=(20, 30))
        self.assertEqual(len(cut), 10)
        self.assertEqual(green(cut[3]), 0)
        self.assertGreater(green(cut[4]), 500)

    def test_title_on_base_track_uses_background(self):
        import editor_titles
        png = editor_titles.cache_file({"text": "A"}, 320, 240, self.tmp)
        p = proj(clips=[self.clip("t", typ="title", n=6, title={"text": "A"})], settings={"w": 320, "h": 240, "fps": 24, "bg": "#000080"})
        f = self.frames(p, {"t": {"path": png, "kind": "image"}})
        self.assertAlmostEqual(int(f[0, 5, 5, 2]), 128, delta=8)


class A2vSource(unittest.TestCase):
    """Range of the timeline -> input files for LTX audio-to-video."""
    def setUp(self):
        import drafts, wave
        self.drafts = drafts
        self.tmp = tempfile.mkdtemp()
        import lineage
        self.keep = (drafts.AUD, drafts.IMG, EX.CACHE, editor.resolve, lineage.ORIGINS)
        drafts.AUD, drafts.IMG, EX.CACHE = os.path.join(self.tmp, "a"), os.path.join(self.tmp, "i"), os.path.join(self.tmp, "c")
        lineage.ORIGINS = os.path.join(self.tmp, "origins.json")         # a2v_source records where its files came from
        self.tone = os.path.join(self.tmp, "t.wav")
        x = np.full((48000 * 4, 2), int(0.25 * 32767), dtype="<i2")
        x[:48000] = 0                                                    # first second silent
        with wave.open(self.tone, "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(x.tobytes())
        self.pic = os.path.join(self.tmp, "p.png")
        from PIL import Image
        Image.new("RGB", (320, 240), (0, 0, 255)).save(self.pic)
        editor.resolve = lambda a: {"path": self.pic, "kind": "image", "dur": None, "audio": False} if a["type"] == "image" \
            else {"path": self.tone, "kind": "audio", "dur": 4.0, "audio": True}

    def tearDown(self):
        import lineage
        self.drafts.AUD, self.drafts.IMG, EX.CACHE, editor.resolve, lineage.ORIGINS = self.keep
        shutil.rmtree(self.tmp, ignore_errors=True)

    def project(self):
        return proj(clips=[{"id": "s", "track": "a1", "asset": {"type": "audio", "id": "t"}, "src_in": 0, "src_out": 96, "start": 0},
                           {"id": "i", "track": "v1", "asset": {"type": "image", "id": "p"}, "src_in": 0, "src_out": 48, "start": 24}])

    def samples(self, name):
        import wave
        with wave.open(os.path.join(self.drafts.AUD, name)) as w:
            return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2)

    def test_audio_and_first_picture(self):
        r = EX.a2v_source(self.project(), [24, 72], 24, 49)
        x = self.samples(r["audio"]["file"])
        self.assertEqual(len(x), round(49 / 24 * 48000))
        self.assertAlmostEqual(int(x[10, 0]), int(0.25 * 32767), delta=40)     # starts at the In point, not at 0
        from PIL import Image
        im = Image.open(os.path.join(self.drafts.IMG, r["image"]["file"])).convert("RGB")
        self.assertEqual(im.size, (320, 240))
        self.assertGreater(im.getpixel((160, 120))[2], 200)

    def test_pads_past_the_end_and_skips_empty_picture(self):
        r = EX.a2v_source(self.project(), [72, 96], 25, 33)
        x = self.samples(r["audio"]["file"])
        self.assertEqual(len(x), round(33 / 25 * 48000))
        self.assertEqual(int(np.abs(x[-100:]).max()), 0)
        self.assertIsNone(r["image"])

    def test_rejects_silence_and_bad_lengths(self):
        for rng, fps, n, key in (([0, 24], 24, 25, "err.ed_a2v_silent"), ([24, 48], 24, 24, "err.ed_a2v_range"),
                                 ([48, 48], 24, 25, "err.ed_a2v_range"), ([24, 48], 30, 25, "err.ed_a2v_range")):
            with self.assertRaises(C.Msg) as e:
                EX.a2v_source(self.project(), rng, fps, n)
            self.assertEqual(e.exception.key, key)

    def test_playhead_keeps_leading_silence_before_audio(self):
        r = EX.playhead_source(self.project(), 0, 24, 49, True)
        x = self.samples(r["audio"]["file"])
        self.assertEqual(len(x), round(49 / 24 * 48000))
        self.assertEqual(int(np.abs(x[:47900]).max()), 0)
        self.assertAlmostEqual(int(x[48010, 0]), int(0.25 * 32767), delta=40)
        self.assertIsNone(r["image"])

    def test_playhead_without_audio(self):
        r = EX.playhead_source(self.project(), 24, 24, 49, False)
        self.assertIsNone(r["audio"])
        self.assertIsNotNone(r["image"])


class Titles(unittest.TestCase):
    """The size of a title is the height of its text; old titles are converted without changing their look."""
    W, H = 1088, 1920
    LONG = "with my forehead on the glass"

    def box(self, title, w=W, h=H):
        import editor_titles
        return editor_titles.render(title, w, h).getbbox()

    def test_same_size_same_height_and_long_text_wraps(self):
        short = self.box({"text": "Hg", "size": 8, "wrap": True})
        long = self.box({"text": self.LONG, "size": 8, "wrap": True})
        two = self.box({"text": "Hg\nHg", "size": 8, "wrap": True})
        self.assertLessEqual(long[2] - long[0], self.W)
        self.assertGreater(long[3] - long[1], 1.8 * (short[3] - short[1]))          # more lines, not smaller letters
        self.assertGreater(two[3] - two[1], 1.8 * (short[3] - short[1]))
        word = self.box({"text": "x" * 80, "size": 8, "wrap": True})
        self.assertTrue(word[0] >= 0 and word[2] <= self.W)

    def shown(self, clip):
        """where the text appears: the picture zoomed about the frame centre, then moved by y"""
        b, s, y = self.box(clip["title"]), clip.get("scale", 1.0), clip.get("y", 0)
        return [self.W / 2 + s * (b[0] - self.W / 2), self.H / 2 + y + s * (b[1] - self.H / 2),
                self.W / 2 + s * (b[2] - self.W / 2), self.H / 2 + y + s * (b[3] - self.H / 2)]

    def test_upgrade_keeps_the_look(self):
        import editor_titles
        for pos in ("top", "center", "bottom"):
            for text, scale in (("fell asleep", 0.5087), (self.LONG, None), ("fell asleep", None), ("Hi", 1.5)):
                clip = {"asset": {"type": "title"}, "title": {"text": text, "size": 12, "pos": pos}, "y": -105}
                if scale:
                    clip["scale"] = scale
                before = self.shown(clip)
                self.assertTrue(editor_titles.upgrade(clip, self.W, self.H))
                self.assertTrue(clip["title"]["wrap"])
                self.assertNotIn("scale", clip, (pos, text, scale))
                for a, b in zip(before, self.shown(clip)):
                    self.assertAlmostEqual(a, b, delta=6, msg=(pos, text, scale, before, self.shown(clip)))
                self.assertFalse(editor_titles.upgrade(clip, self.W, self.H))

    def test_upgrade_keeps_an_animated_zoom(self):
        import editor_titles
        clip = {"asset": {"type": "title"}, "title": {"text": self.LONG, "size": 12}, "curves": {"scale": [{"t": 0, "v": 0.5}]}}
        editor_titles.upgrade(clip, self.W, self.H)
        self.assertLess(clip["title"]["size"], 5)
        self.assertEqual(clip["curves"]["scale"][0]["v"], 0.5)

    def test_stored_projects_are_converted_when_read(self):
        old, tmp = editor.DIR, tempfile.mkdtemp()
        editor.DIR = tmp
        try:
            p = editor.create("t", {"w": self.W, "h": self.H, "fps": 24})
            p["clips"] = [{"id": "t1", "track": "v1", "asset": {"type": "title", "id": "title"}, "src_in": 0, "src_out": 24, "start": 0,
                           "scale": 0.5, "title": {"text": "fell asleep", "size": 12}}]
            editor.save(p, force=True)
            c = editor.get(p["id"])["clips"][0]
            self.assertTrue(c["title"]["wrap"])
            self.assertNotIn("scale", c)
            self.assertLess(c["title"]["size"], 6)
        finally:
            editor.DIR = old
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
