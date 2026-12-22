"""A library that is damaged or cannot be read is never overwritten, uploads survive an unreadable settings.json or
library, and trimming a job list only forgets finished jobs."""
import builtins, json, os, shutil, sys, tempfile, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import audio_library
import cleanup
import common as C
import create
import drafts
import editor_export
import image_gen
import img_library
import libstore
import pose
import settings
import video_import

REAL_OPEN = builtins.open


class Case(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_libstore_")
        self.addCleanup(shutil.rmtree, self.td, ignore_errors=True)
        p = lambda *a: os.path.join(self.td, *a)
        self.patch(C, "HERE", self.td)
        self.patch(C, "ERRORS", [])
        self.patch(C, "log", lambda *a: None)
        self.patch(libstore, "BLOCKED", set())
        self.patch(libstore.time, "sleep", lambda s: None)
        self.patch(create, "LIB_FILE", p("library.json"))
        self.patch(create, "LIB", {"items": [], "rev": 0})
        self.patch(img_library, "LIB_FILE", p("image_library.json"))
        self.patch(img_library, "DIR", p("img"))
        self.patch(img_library, "THUMBS", p("img", "thumbs"))
        self.patch(img_library, "STATE", {"version": 2, "categories": [], "items": [], "rev": 0})
        self.patch(audio_library, "LIB_FILE", p("audio_library.json"))
        self.patch(audio_library, "DIR", p("aud"))
        self.patch(audio_library, "PEAKS", p("aud", "peaks"))
        self.patch(audio_library, "STATE", {"items": [], "rev": 0})
        self.patch(pose, "LIB_FILE", p("poses.json"))

    def patch(self, obj, name, val):
        m = mock.patch.object(obj, name, val)
        m.start()
        self.addCleanup(m.stop)

    def put(self, path, data):
        with REAL_OPEN(path, "w", encoding="utf8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def get(self, path):
        with REAL_OPEN(path, encoding="utf8") as f:
            return json.load(f)

    def locked(self, path):
        def fake(f, *a, **k):
            if f == path:
                raise PermissionError(13, "in use")
            return REAL_OPEN(f, *a, **k)
        return mock.patch.object(builtins, "open", fake)

    def error_keys(self):
        return [e["key"] for e in C.ERRORS]


class TestLibraries(Case):
    def libs(self):
        item = lambda i: {"id": i, "file": i + ".x", "category": "generated", "thumb": "t"}
        return (
            (create.LIB_FILE, create._lib_load, create._lib_save, create.LIB, item, lambda d: d, lambda x: x),
            (img_library.LIB_FILE, img_library.load, img_library._save, img_library.STATE, item, lambda d: d["items"], lambda x: {"items": x}),
            (audio_library.LIB_FILE, audio_library.load, audio_library._save, audio_library.STATE, item, lambda d: d["items"], lambda x: {"items": x}),
        )

    def test_damaged_file_is_kept(self):
        for path, load, save, state, item, items_of, wrap in self.libs():
            with self.subTest(os.path.basename(path)):
                text = json.dumps(wrap([item("a"), item("b")]))[:-9]
                self.put(path, text)
                load()
                state["items"].append(item("new"))
                save()
                copies = libstore.damaged_copies(path)
                self.assertEqual(len(copies), 1)
                with REAL_OPEN(copies[0], encoding="utf8") as f:
                    self.assertEqual(f.read(), text)
                self.assertEqual([i["id"] for i in items_of(self.get(path))], ["new"])
                self.assertIn("err.lib_damaged", self.error_keys())

    def test_locked_file_is_not_overwritten_and_merged_later(self):
        for path, load, save, state, item, items_of, wrap in self.libs():
            with self.subTest(os.path.basename(path)):
                self.put(path, wrap([item("a"), item("b")]))
                before = self.get(path)
                C.ERRORS.clear()
                with self.locked(path):
                    load()
                    state["items"].append(item("new"))
                    save()
                    save()
                self.assertEqual(self.get(path), before)
                self.assertEqual(self.error_keys(), ["err.lib_blocked"])       # told once, not on every save
                self.assertEqual([i["id"] for i in state["items"]], ["new"])
                save()
                self.assertEqual([i["id"] for i in items_of(self.get(path))], ["a", "b", "new"])
                self.assertEqual([i["id"] for i in state["items"]], ["a", "b", "new"])

    def test_image_categories_survive_a_lock(self):
        self.put(img_library.LIB_FILE, {"categories": [{"id": "mine", "name": "Mine"}], "items": []})
        with self.locked(img_library.LIB_FILE):
            img_library.load()
            img_library._save()
        img_library._save()
        self.assertIn("mine", [c["id"] for c in self.get(img_library.LIB_FILE)["categories"]])

    def test_short_lock_and_wrong_content(self):
        path = create.LIB_FILE
        self.put(path, [{"id": "a"}])
        tries = []

        def fake(f, *a, **k):
            if f == path and len(tries) < 2:
                tries.append(1)
                raise PermissionError(13, "in use")
            return REAL_OPEN(f, *a, **k)
        with mock.patch.object(builtins, "open", fake):
            create._lib_load()
        self.assertEqual((create.LIB["items"], C.ERRORS), ([{"id": "a"}], []))
        self.put(path, {"not": "a list"})
        create._lib_load()
        self.assertEqual((create.LIB["items"], len(libstore.damaged_copies(path))), ([], 1))

    def test_damaged_file_that_cannot_be_moved_stays(self):
        self.put(create.LIB_FILE, "{half")
        with mock.patch.object(libstore.os, "replace", side_effect=PermissionError(13, "in use")):
            create._lib_load()
            create._lib_save()
        with REAL_OPEN(create.LIB_FILE) as f:
            self.assertEqual(f.read(), "{half")

    def test_poses(self):
        self.put(pose.LIB_FILE, [{"id": "a", "name": "A", "doc": {}}])
        with self.locked(pose.LIB_FILE), self.assertRaises(C.Msg) as e:
            pose.lib_delete("x")
        self.assertEqual(e.exception.key, "err.lib_blocked")
        self.assertEqual([i["id"] for i in pose.library()["items"]], ["a"])
        self.put(pose.LIB_FILE, "[{")
        self.assertEqual(pose.library()["items"], [])
        self.assertEqual(len(libstore.damaged_copies(pose.LIB_FILE)), 1)


class TestCleanup(Case):
    def setUp(self):
        super().setUp()
        d = os.path.join(self.td, "drafts")
        for name, val in (("IMG", os.path.join(d, "images")), ("AUD", os.path.join(d, "audio")), ("HIST", os.path.join(d, "history")),
                          ("NAMED", os.path.join(d, "named"))):
            self.patch(drafts, name, val)
            os.makedirs(val)
        self.patch(drafts, "CUR", os.path.join(d, "current.json"))
        self.patch(settings, "FILE", os.path.join(self.td, "settings.json"))
        self.patch(settings, "STATE", {"broken": False})
        self.up = os.path.join(drafts.IMG, "u_old.png")
        self.put(self.up, "x")
        old = time.time() - 400 * 86400
        os.utime(self.up, (old, old))

    def planned(self, values=None):
        return [e["path"] for e in cleanup.plan(values, rules=("uploads", "history"))]

    def test_unreadable_settings_delete_nothing(self):
        self.assertEqual(self.planned(), [self.up])                    # no file at all: the defaults apply
        for text in ('{"uploads_days": 0,', "[]", '{"uploads_days": "0"}', '{"uploads_days": 0}'):
            self.put(settings.FILE, text)
            self.assertEqual(self.planned(), [], text)
        self.put(settings.FILE, "{broken")
        with self.locked(settings.FILE):
            self.assertEqual(self.planned(), [])
            self.assertEqual(set(settings.limits().values()), {0})          # every rule, the trash expiry included
        self.assertEqual(self.planned({"uploads_days": 14}), [self.up])     # what the settings page asks to confirm

    def test_history_is_not_cut_with_unreadable_settings(self):
        for n in range(70):
            self.put(os.path.join(drafts.HIST, "20200101_000000_%04d.json" % n), "{}")
        self.put(settings.FILE, "{broken")
        drafts.snapshot({"prompt": "p"})
        self.assertEqual(len(os.listdir(drafts.HIST)), 71)
        os.remove(settings.FILE)
        drafts.snapshot({"prompt": "p"})
        self.assertEqual(len(os.listdir(drafts.HIST)), 60)

    def test_uploads_used_by_projects_and_poses_stay(self):
        os.makedirs(os.path.join(self.td, "editor_projects"))
        for f in (os.path.join("editor_projects", "p_1.json"), "poses.json", "audio_library.json"):
            f = os.path.join(self.td, f)
            self.put(f, {"x": "/img/u_old.png"})
            self.assertEqual(self.planned(), [], f)
            os.remove(f)
        self.assertEqual(self.planned(), [self.up])

    def test_uploads_stay_while_a_library_is_damaged_or_locked(self):
        self.put(create.LIB_FILE, "[{")
        create._lib_load()
        self.assertEqual(self.planned(), [])
        os.remove(libstore.damaged_copies(create.LIB_FILE)[0])
        self.assertEqual(self.planned(), [self.up])
        self.put(create.LIB_FILE, [])
        with self.locked(create.LIB_FILE):
            self.assertEqual(self.planned(), [])


class TestJobLists(unittest.TestCase):
    def test_trim_and_recent(self):
        jobs = [{"id": 0, "status": "running"}] + [{"id": n, "status": "ok" if n < 6 else "queued"} for n in range(1, 11)]
        C.trim_jobs(jobs, 8)
        self.assertEqual([j["id"] for j in jobs], [0, 4, 5, 6, 7, 8, 9, 10])
        C.trim_jobs(jobs, 3)
        self.assertEqual([j["id"] for j in jobs], [0, 6, 7, 8, 9, 10])
        self.assertEqual([j["id"] for j in C.recent_jobs(jobs, 2)], [0, 6, 7, 8, 9, 10])
        for j in jobs[:4]:
            j["status"] = "error"
        self.assertEqual([j["id"] for j in C.recent_jobs(jobs, 1)], [9, 10])

    def test_every_state_lists_a_long_queue(self):
        waiting = [{"id": str(n), "status": "queued", "kind": "video", "params": {}} for n in range(80)]
        with mock.patch.object(create, "JOBS", waiting), mock.patch.object(create, "_summary", lambda j: j["id"]):
            self.assertEqual(len(create.state()["jobs"]), 80)
        for mod in (editor_export, video_import):
            with mock.patch.object(mod, "JOBS", waiting), mock.patch.object(mod, "_summary", lambda j: j["id"]):
                self.assertEqual(len(mod.state()["jobs"]), 80, mod.__name__)

    def test_submit_keeps_waiting_exports(self):
        jobs = []
        with mock.patch.object(editor_export, "JOBS", jobs), mock.patch.object(editor_export.editor, "get", return_value={"name": "P"}):
            ids = [editor_export.submit("p")["id"] for _ in range(35)]
        self.assertEqual([j["id"] for j in jobs], ids)


class TestGfpgan(unittest.TestCase):
    """The layers must do the arithmetic of the original "clean" network: with an extra scale the weights still load,
    but the restored face comes out dark and flat."""

    def setUp(self):
        try:
            import torch
        except ImportError:
            self.skipTest("torch is not installed")
        self.torch = torch

    def test_layer_arithmetic(self):
        import gfpgan_clean as G
        t = self.torch
        with t.inference_mode():
            style, x = t.ones(1, 4), t.full((1, 2, 3, 3), 2.0)
            rgb = G._ToRGB(2, 4, upsample=False)
            rgb.modulated_conv.weight.fill_(0.5)
            rgb.modulated_conv.modulation.weight.fill_(0.25)
            rgb.modulated_conv.modulation.bias.fill_(1.0)
            rgb.bias.fill_(0.1)
            # style = 4 * 0.25 + 1 = 2; two channels * 2.0 * 0.5 * 2 = 4
            self.assertTrue(t.allclose(rgb(x, style), t.full((1, 3, 3, 3), 4.1)))
            conv = G._StyleConv(2, 1, 1, 4)
            conv.modulated_conv.weight.fill_(0.5)
            conv.modulated_conv.modulation.weight.fill_(0.25)
            conv.modulated_conv.modulation.bias.fill_(1.0)
            conv.bias.fill_(0.3)
            conv.weight.fill_(2.0)
            # demodulated weights 1/sqrt(2) each: 2 * 2.0 / sqrt(2) * sqrt(2) = 4, plus noise 2 * 0.5 and bias
            self.assertTrue(t.allclose(conv(x, style, noise=t.full((1, 1, 3, 3), 0.5)), t.full((1, 1, 3, 3), 5.3)))

    def test_codeformer_layout(self):
        """Fusion right after the first residual block of a size, no activation after the final norms."""
        import codeformer_clean as K
        t, order = self.torch, []
        net = K.CodeFormer().eval()

        class Fuse(t.nn.Module):
            def forward(self, enc, dec, w=1.0):
                order.append(("fuse", enc.shape == dec.shape))
                return dec
        for k in net.connect_list:
            net.fuse_convs_dict[k] = Fuse()
        norms = []
        for part in (net.encoder, net.generator):
            for n, b in enumerate(part.blocks):
                if part is net.generator:
                    b.register_forward_hook(lambda m, i, o, n=n: order.append(n))
                if isinstance(b, t.nn.GroupNorm):
                    b.register_forward_hook(lambda m, i, o: norms.append(o))
                    part.blocks[n + 1].register_forward_pre_hook(lambda m, i: norms.append(i[0]))
        with t.inference_mode():
            net(t.zeros(1, 3, 512, 512), w=0.5)
        self.assertEqual([order[i - 1] for i, x in enumerate(order) if x == ("fuse", True)], [9, 12, 15, 18])
        self.assertTrue(t.equal(norms[0], norms[1]) and t.equal(norms[2], norms[3]))


if __name__ == "__main__":
    unittest.main()
