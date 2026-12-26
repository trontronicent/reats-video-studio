"""Settings page backend: thresholds, cleanup plan and preview, studio trash, save with confirmation."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C  # noqa: E402
import settings  # noqa: E402


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_settings_")
        self.saved = settings.FILE
        settings.FILE = os.path.join(self.tmp, "settings.json")

    def tearDown(self):
        settings.FILE = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_defaults_without_file(self):
        self.assertEqual(settings.current(), {"uploads_days": 14, "input_days": 7, "history_keep": 60, "proxy_days": 30, "trash_days": 14})
        self.assertFalse(settings.STATE["broken"])

    def test_save_and_read(self):
        settings.save({"uploads_days": 3})
        self.assertEqual(settings.get("uploads_days"), 3)
        self.assertEqual(settings.get("input_days"), 7)

    def test_validate(self):
        e = settings.validate({"uploads_days": -1, "input_days": "x", "history_keep": 4.5, "nope": 1, "proxy_days": True})
        self.assertEqual(e["uploads_days"]["key"], "set.err_range")
        self.assertEqual(e["uploads_days"]["params"], {"min": 1, "max": 365})
        self.assertEqual(e["input_days"]["key"], "set.err_int")
        self.assertEqual(e["history_keep"]["key"], "set.err_int")
        self.assertEqual(e["proxy_days"]["key"], "set.err_int")
        self.assertEqual(e["nope"]["key"], "set.err_unknown")
        self.assertEqual(settings.validate({"trash_days": 365}), {})
        with self.assertRaises(C.Msg):
            settings.save({"uploads_days": -1})
        self.assertEqual(settings.validate({"uploads_days": 0, "history_keep": 0, "trash_days": 0}), {})   # 0: never

    def test_broken_file_falls_back_to_defaults(self):
        with open(settings.FILE, "w") as f:
            f.write("{nope")
        self.assertEqual(settings.get("uploads_days"), 14)
        self.assertTrue(settings.STATE["broken"])
        settings.save({"uploads_days": 5})
        self.assertFalse(settings.STATE["broken"])
        self.assertEqual(settings.get("uploads_days"), 5)

    def test_out_of_range_value_in_file_is_ignored(self):
        with open(settings.FILE, "w") as f:
            json.dump({"uploads_days": 9999, "input_days": 3}, f)
        self.assertEqual(settings.current()["uploads_days"], 14)
        self.assertEqual(settings.current()["input_days"], 3)


import trash  # noqa: E402


class TrashSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_trash_")
        self.saved = (trash.DIR, trash.INDEX)
        trash.DIR = os.path.join(self.tmp, "trash")
        trash.INDEX = os.path.join(trash.DIR, "index.json")
        self.src = os.path.join(self.tmp, "src")
        os.makedirs(self.src)

    def tearDown(self):
        trash.DIR, trash.INDEX = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, name, data=b"abc"):
        p = os.path.join(self.src, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def entry(self, p, rule="uploads"):
        return {"path": p, "rule": rule, "size": os.path.getsize(p), "mtime": os.path.getmtime(p)}


class TestTrash(TrashSandbox):
    def test_move_and_restore(self):
        p = self.put("u_1.png")
        r = trash.move([self.entry(p)])
        self.assertEqual(len(r["moved"]), 1)
        self.assertFalse(os.path.exists(p))
        self.assertTrue(trash.holds("u_1.png"))
        s = trash.summary()
        self.assertEqual(s["count"], 1)
        self.assertEqual(s["items"][0]["name"], "u_1.png")
        self.assertEqual(s["items"][0]["rule"], "uploads")
        res = trash.restore(r["moved"])
        self.assertEqual(res["restored"], r["moved"])
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(trash.summary()["count"], 0)

    def test_restored_file_gets_a_fresh_date(self):
        p = self.put("u_4.png")
        os.utime(p, (time.time() - 30 * 86400,) * 2)
        tid = trash.move([self.entry(p)])["moved"][0]
        trash.restore([tid])
        self.assertLess(time.time() - os.path.getmtime(p), 60)

    def test_restore_never_overwrites(self):
        p = self.put("u_2.png", b"old")
        tid = trash.move([self.entry(p)])["moved"][0]
        self.put("u_2.png", b"new")                    # the studio made it again meanwhile
        res = trash.restore([tid])
        self.assertEqual(res["conflict"], [tid])
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"new")
        self.assertEqual(trash.summary()["count"], 1)

    def test_empty(self):
        a, b = self.put("a.png"), self.put("b.png")
        ids = trash.move([self.entry(a), self.entry(b)])["moved"]
        self.assertEqual(trash.empty([ids[0]]), 1)
        self.assertEqual(trash.summary()["count"], 1)
        self.assertEqual(trash.empty(), 1)
        self.assertEqual(os.listdir(trash.DIR), ["index.json"])

    def test_missing_source_is_reported(self):
        r = trash.move([{"path": os.path.join(self.src, "gone.png"), "rule": "input", "size": 0, "mtime": 0}])
        self.assertEqual(r["moved"], [])
        self.assertEqual(len(r["failed"]), 1)

    def test_repair(self):
        p = self.put("u_3.png")
        tid = trash.move([self.entry(p)])["moved"][0]
        with open(trash.INDEX, "w") as f:
            f.write("{broken")
        stray = os.path.join(trash.DIR, "abcdef0123_x_y.wav")
        with open(stray, "wb") as f:
            f.write(b"1")
        trash.repair()
        names = sorted(e["name"] for e in trash.entries())
        self.assertEqual(names, ["u_3.png", "x_y.wav"])
        self.assertTrue(all(e["orig"] == "" for e in trash.entries()))   # origin unknown: restore refused
        self.assertEqual(trash.restore([tid])["failed"], [tid])
        os.remove(stray)
        trash.repair()
        self.assertEqual([e["name"] for e in trash.entries()], ["u_3.png"])

    def old(self, name, days=100):
        p = self.put(name)
        os.utime(p, (time.time() - days * 86400,) * 2)
        return p

    def damage(self):
        """the index as a power cut may leave it: the last entry is cut off"""
        with open(trash.INDEX, encoding="utf8") as f:
            text = f.read()
        with open(trash.INDEX, "w", encoding="utf8") as f:
            f.write(text[:text.rindex('"name"')])

    def test_damaged_index_keeps_the_origins_when_more_is_moved(self):
        a, b, c = self.old("u_a.png"), self.old("u_b.png"), self.old("u_c.png")
        ids = trash.move([self.entry(a), self.entry(b)])["moved"]
        self.damage()
        trash.move([self.entry(c)])
        self.assertEqual({e["name"]: e["orig"] for e in trash.entries()}, {"u_a.png": a, "u_b.png": "", "u_c.png": c})
        self.assertEqual(trash.restore(ids[:1])["restored"], ids[:1])
        self.assertTrue(os.path.isfile(a))
        self.assertTrue([n for n in os.listdir(trash.DIR) if n.startswith("index.json.damaged-")])

    def test_files_taken_in_again_are_not_expired(self):
        trash.move([self.entry(self.old("u_a.png"))])
        with open(trash.INDEX, "w") as f:
            f.write("{broken")
        trash.repair()
        self.assertLess(time.time() - trash.entries()[0]["trashed"], 60)      # not the 100 days of the file
        self.assertEqual(cleanup.plan(rules=("trash",)), [])

    def test_index_that_cannot_be_written_moves_nothing(self):
        p = self.put("u_a.png")
        with mock.patch.object(trash.libstore, "write", side_effect=OSError("disk full")):
            self.assertRaises(OSError, trash.move, [self.entry(p)])
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(trash.entries(), [])

    def test_stopped_while_moving_knows_every_origin(self):
        a, b = self.put("u_a.png"), self.put("u_b.png")
        real, n = shutil.move, []

        def stop(src, dst):
            if n:
                raise KeyboardInterrupt
            n.append(1)
            return real(src, dst)
        with mock.patch.object(trash.shutil, "move", stop):
            self.assertRaises(KeyboardInterrupt, trash.move, [self.entry(a), self.entry(b)])
        trash.repair()                                                        # the next start
        self.assertEqual([(e["name"], e["orig"]) for e in trash.entries()], [("u_a.png", a)])
        self.assertTrue(os.path.isfile(b))

    def test_index_that_cannot_be_read_is_left_alone(self):
        a, b = self.put("u_a.png"), self.put("u_b.png")
        tid = trash.move([self.entry(a)])["moved"][0]
        with mock.patch.object(trash, "_load", side_effect=PermissionError("locked")):
            for call in (lambda: trash.move([self.entry(b)]), lambda: trash.restore([tid]), trash.empty, trash.repair, trash.summary,
                         lambda: trash.forget(tid)):
                with self.assertRaises(C.Msg) as cm:
                    call()
                self.assertEqual(cm.exception.key, "err.lib_blocked")
            self.assertTrue(trash.holds("anything"))                          # unknown: nothing about it may be forgotten
        self.assertTrue(os.path.isfile(b))
        self.assertEqual([e["orig"] for e in trash.entries()], [a])

    def test_failed_move_leaves_no_entry_and_no_half_copy(self):
        a, b = self.put("u_a.png"), self.put("u_b.png")
        real = shutil.move

        def half(src, dst):                                                   # another drive: copied, original is in use
            if src == a:
                shutil.copy2(src, dst)
                raise PermissionError("in use")
            return real(src, dst)
        with mock.patch.object(trash.shutil, "move", half):
            r = trash.move([self.entry(a), self.entry(b)])
        self.assertEqual(r["failed"], [a])
        self.assertTrue(os.path.isfile(a))
        self.assertEqual([e["name"] for e in trash.entries()], ["u_b.png"])
        self.assertEqual(len(os.listdir(trash.DIR)), 2)


import cleanup  # noqa: E402
import drafts  # noqa: E402
import editor_proxy  # noqa: E402
import lineage  # noqa: E402

OLD = time.time() - 40 * 86400


class StudioSandbox(TrashSandbox):
    """Every folder the cleanup reads or writes points into the temp dir."""

    def setUp(self):
        super().setUp()
        d = os.path.join(self.tmp, "drafts")
        self.saved2 = (C.INP, C.HERE, drafts.DIR, drafts.IMG, drafts.AUD, drafts.HIST, drafts.NAMED, drafts.CUR,
                       lineage.ORIGINS, settings.FILE, editor_proxy.editor_export.CACHE)
        C.INP, C.HERE = os.path.join(self.tmp, "input"), self.tmp
        drafts.DIR, drafts.IMG, drafts.AUD = d, os.path.join(d, "images"), os.path.join(d, "audio")
        drafts.HIST, drafts.NAMED, drafts.CUR = os.path.join(d, "history"), os.path.join(d, "named"), os.path.join(d, "current.json")
        lineage.ORIGINS = os.path.join(d, "origins.json")
        settings.FILE = os.path.join(self.tmp, "settings.json")
        editor_proxy.editor_export.CACHE = os.path.join(self.tmp, "editor_cache")
        for p in (C.INP, drafts.IMG, drafts.AUD, drafts.HIST, drafts.NAMED, editor_proxy.folder()):
            os.makedirs(p)

    def tearDown(self):
        (C.INP, C.HERE, drafts.DIR, drafts.IMG, drafts.AUD, drafts.HIST, drafts.NAMED, drafts.CUR,
         lineage.ORIGINS, settings.FILE, editor_proxy.editor_export.CACHE) = self.saved2
        super().tearDown()

    def file(self, folder, name, age=OLD, text="x"):
        p = os.path.join(folder, name)
        with open(p, "w", encoding="utf8") as f:
            f.write(text)
        os.utime(p, (age, age))
        return p

    def names(self, entries):
        return sorted((e["rule"], os.path.basename(e["path"])) for e in entries)


class TestCleanupPlan(StudioSandbox):
    def test_plan_by_rule(self):
        now = time.time()
        self.file(drafts.IMG, "u_%s.png" % ("1" * 16))                          # unused, old
        self.file(drafts.IMG, "u_%s.png" % ("2" * 16), age=now)                 # unused, new
        used = "u_%s.png" % ("3" * 16)
        self.file(drafts.IMG, used)
        with open(drafts.CUR, "w") as f:
            json.dump({"image_start": used}, f)
        self.file(C.INP, "a2v_%s.wav" % ("a" * 12))
        self.file(C.INP, "pose_reference.png")                                   # the user's own: never
        self.file(editor_proxy.folder(), "p1.mp4")
        self.file(editor_proxy.folder(), "p2.mp4.part", age=now)
        got = self.names(cleanup.plan(now=now))
        self.assertEqual(got, [("input", "a2v_%s.wav" % ("a" * 12)), ("proxy", "p1.mp4"), ("proxy", "p2.mp4.part"),
                               ("uploads", "u_%s.png" % ("1" * 16))])
        self.assertEqual(self.names(cleanup.plan(now=now, rules=("input",))), [("input", "a2v_%s.wav" % ("a" * 12))])

    def test_history_rule_and_cascade(self):
        now = time.time()
        for i in range(8):
            self.file(drafts.HIST, "2026120%d_000000_abcd.json" % i, text=json.dumps({"data": {"img": "u_%s.png" % (str(i) * 16)}}))
            self.file(drafts.IMG, "u_%s.png" % (str(i) * 16))
        self.assertEqual(cleanup.plan(now=now), [])                              # 60 kept: all referenced
        new = cleanup.preview({"history_keep": 5}, now=now)
        self.assertEqual(self.names(new), sorted(
            [("history", "2026120%d_000000_abcd.json" % i) for i in range(3)] + [("uploads", "u_%s.png" % (str(i) * 16)) for i in range(3)]))

    def test_preview_only_shows_what_is_new(self):
        now = time.time()
        self.file(drafts.IMG, "u_%s.png" % ("1" * 16), age=now - 20 * 86400)
        self.file(drafts.IMG, "u_%s.png" % ("2" * 16), age=now - 5 * 86400)
        self.assertEqual(self.names(cleanup.preview({"uploads_days": 3}, now=now)), [("uploads", "u_%s.png" % ("2" * 16))])
        self.assertEqual(cleanup.preview({"uploads_days": 30}, now=now), [])

    def test_never_deletes_nothing(self):
        now = time.time()
        self.file(drafts.IMG, "u_%s.png" % ("1" * 16), age=now - 400 * 86400)
        self.file(C.INP, "a2v_%s.wav" % ("a" * 12), age=now - 400 * 86400)
        self.file(editor_proxy.folder(), "p1.mp4", age=now - 400 * 86400)
        for i in range(8):
            self.file(drafts.HIST, "2026120%d_000000_abcd.json" % i, text="{}")
        p = self.file(self.src, "old.png")
        trash.move([self.entry(p)])
        e = trash.entries()[0]
        e["trashed"] = now - 400 * 86400
        trash._save([e])
        never = {"uploads_days": 0, "input_days": 0, "history_keep": 0, "proxy_days": 0, "trash_days": 0}
        self.assertEqual(len(cleanup.plan(now=now)), 4)
        self.assertEqual(cleanup.plan(values={**never, "history_keep": 5}, now=now)[0]["rule"], "history")
        self.assertEqual(cleanup.plan(values=never, now=now), [])
        settings.save(never)
        self.assertEqual(cleanup.plan(now=now), [])
        for i in range(3):
            drafts.snapshot({"n": i})
        self.assertEqual(len(os.listdir(drafts.HIST)), 11)                        # history_keep 0: keep every entry

    def test_trash_rule(self):
        now = time.time()
        p = self.file(self.src, "old.png")
        trash.move([self.entry(p)])
        e = trash.entries()[0]
        e["trashed"] = now - 20 * 86400
        trash._save([e])
        got = cleanup.plan(now=now, rules=("trash",))
        self.assertEqual([(x["rule"], x["name"], x["trash_id"]) for x in got], [("trash", "old.png", e["id"])])
        self.assertEqual(cleanup.execute(got), 1)
        self.assertEqual(trash.entries(), [])

    def test_summary_and_signature(self):
        now = time.time()
        for i in range(7):
            self.file(C.INP, "a2v_%s.wav" % (str(i) * 12), text="x" * 2 ** 19)
        s = cleanup.summary(cleanup.plan(now=now))
        self.assertEqual(s["rules"]["input"]["count"], 7)
        self.assertEqual(s["rules"]["input"]["mb"], 3.5)
        self.assertEqual(len(s["rules"]["input"]["examples"]), 5)
        self.assertEqual(s["count"], 7)
        a = cleanup.signature(cleanup.plan(now=now))
        self.assertEqual(a, cleanup.signature(list(reversed(cleanup.plan(now=now)))))
        self.assertNotEqual(a, cleanup.signature(cleanup.plan(now=now)[1:]))

    def test_history_restore_only_when_it_fits(self):
        settings.save({"history_keep": 5})
        for i in range(5):
            self.file(drafts.HIST, "2026120%d_000000_abcd.json" % (i + 2), text="{}")
        old = self.file(drafts.HIST, "20261201_000000_abcd.json", text="{}")
        tid = trash.move([self.entry(old, rule="history")])["moved"][0]
        res = cleanup.restore([tid])
        self.assertEqual((res["restored"], res["history_full"]), ([], [tid]))
        self.assertTrue(trash.holds(os.path.basename(old)))
        settings.save({"history_keep": 10})
        self.assertEqual(cleanup.restore([tid])["restored"], [tid])
        drafts.snapshot({"n": 1})                                                  # the next snapshot keeps it
        self.assertTrue(os.path.exists(old))

    def test_busy(self):
        import create
        self.assertFalse(cleanup.busy())
        create.JOBS.append({"id": "t", "status": "queued"})
        try:
            self.assertTrue(cleanup.busy())
        finally:
            create.JOBS.pop()
        self.assertFalse(cleanup.busy())

    def test_save_needs_confirmation_for_new_deletions(self):
        now = time.time()
        p = self.file(drafts.IMG, "u_%s.png" % ("1" * 16), age=now - 5 * 86400)
        code, body = cleanup.save_settings({"values": {"uploads_days": 3}})
        self.assertEqual((code, body["key"]), (409, "err.settings_confirm"))
        self.assertEqual(body["preview"]["count"], 1)
        self.assertEqual(settings.get("uploads_days"), 14)                       # nothing saved yet
        code, body2 = cleanup.save_settings({"values": {"uploads_days": 3}, "confirm": True, "expect": "stale"})
        self.assertEqual(code, 409)                                               # preview changed: ask again
        code, res = cleanup.save_settings({"values": {"uploads_days": 3}, "confirm": True, "expect": body["preview"]["expect"]})
        self.assertEqual(code, 200)
        self.assertEqual(res["result"]["trashed"], 1)
        self.assertFalse(os.path.exists(p))
        self.assertTrue(trash.holds(os.path.basename(p)))
        self.assertEqual(settings.get("uploads_days"), 3)

    def test_save_without_new_deletions_needs_no_dialog(self):
        self.assertEqual(cleanup.save_settings({"values": {"uploads_days": 30}})[0], 200)
        self.assertEqual(cleanup.save_settings({"values": {"uploads_days": -1}})[0], 400)

    def test_save_is_blocked_while_a_job_runs(self):
        import create
        self.file(drafts.IMG, "u_%s.png" % ("1" * 16), age=time.time() - 5 * 86400)
        create.JOBS.append({"id": "t", "status": "running"})
        try:
            code, body = cleanup.save_settings({"values": {"uploads_days": 3}, "confirm": True, "expect": "x"})
        finally:
            create.JOBS.pop()
        self.assertEqual((code, body["key"]), (409, "err.settings_busy"))


class TestStartupCleanup(StudioSandbox):
    def test_gc_runs_the_plan_and_keeps_origins_of_trashed_uploads(self):
        now = time.time()
        old_upload = self.file(drafts.IMG, "u_%s.png" % ("1" * 16))
        helper = self.file(C.INP, "a2v_%s.wav" % ("a" * 12))
        mine = self.file(C.INP, "pose_reference.png")
        hist = [self.file(drafts.HIST, "2026120%d_000000_abcd.json" % i, text="{}") for i in range(7)]
        trashed = self.file(drafts.IMG, "u_%s.png" % ("9" * 16), age=now)
        lineage.record_origin(os.path.basename(trashed), {"video": "abc", "sec": 1.0})
        trash.move([self.entry(trashed)])
        drafts.gc()
        self.assertFalse(os.path.exists(old_upload))
        self.assertFalse(os.path.exists(helper))
        self.assertTrue(os.path.exists(mine))
        self.assertTrue(all(os.path.exists(h) for h in hist))                     # history is snapshot's job
        self.assertIn(os.path.basename(trashed), lineage.read_origins())           # trashed: origin kept for restore

    def test_snapshot_reads_history_keep(self):
        settings.save({"history_keep": 5})
        for i in range(7):
            drafts.snapshot({"n": i})
            time.sleep(0.01)
        self.assertEqual(len(os.listdir(drafts.HIST)), 5)

    def test_proxy_sweep_reads_proxy_days(self):
        p = self.file(editor_proxy.folder(), "x.mp4", age=time.time() - 10 * 86400)
        editor_proxy.sweep_old()
        self.assertTrue(os.path.exists(p))
        settings.save({"proxy_days": 5})
        editor_proxy.sweep_old()
        self.assertFalse(os.path.exists(p))


import http.client  # noqa: E402
import threading  # noqa: E402


class TestEndpoints(StudioSandbox):
    @classmethod
    def setUpClass(cls):
        import server
        cls.srv = server.Server(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None, origin=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        h = {"Content-Type": "application/json"}
        if origin:
            h["Origin"] = origin
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {"_text": raw.decode("utf8", "replace")}                       # the request guard answers in text
        return r.status, data

    def test_settings_roundtrip(self):
        code, d = self.call("GET", "/api/settings")
        self.assertEqual(code, 200)
        self.assertEqual(d["values"]["uploads_days"], 14)
        self.assertEqual(d["schema"]["history_keep"]["min"], 5)
        self.assertIn("busy", d)
        self.file(drafts.IMG, "u_%s.png" % ("1" * 16), age=time.time() - 5 * 86400)
        code, pv = self.call("POST", "/api/settings/preview", {"values": {"uploads_days": 3}})
        self.assertEqual((code, pv["preview"]["count"]), (200, 1))
        code, d = self.call("POST", "/api/settings/save", {"values": {"uploads_days": 3}})
        self.assertEqual(code, 409)
        code, d = self.call("POST", "/api/settings/save", {"values": {"uploads_days": 3}, "confirm": True, "expect": d["preview"]["expect"]})
        self.assertEqual(code, 200)
        code, t = self.call("GET", "/api/trash")
        self.assertEqual(t["count"], 1)
        code, r = self.call("POST", "/api/trash/restore", {"ids": [t["items"][0]["id"]]})
        self.assertEqual(len(r["restored"]), 1)
        self.assertEqual(self.call("POST", "/api/trash/empty", {})[1]["deleted"], 0)
        p = self.file(self.src, "keep.png")
        trash.move([self.entry(p)])
        tid = trash.entries()[0]["id"]
        self.assertEqual(self.call("POST", "/api/trash/empty", {"ids": tid[2:6]})[1]["deleted"], 0)   # string: nothing
        self.assertEqual(trash.entries()[0]["id"], tid)
        self.assertEqual(self.call("POST", "/api/settings/save", {"values": {"uploads_days": 3}}, origin="https://evil.example")[0], 403)


class TestUiState(unittest.TestCase):
    """GUI layout values mirrored from the page's localStorage, so they survive another browser or cleared data."""

    def setUp(self):
        import drafts
        self.d = drafts
        self.tmp = tempfile.mkdtemp(prefix="vs_test_ui_")
        self.saved = drafts.UI_STATE
        drafts.UI_STATE = os.path.join(self.tmp, "ui_state.json")

    def tearDown(self):
        self.d.UI_STATE = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip_keeps_only_layout_keys(self):
        self.assertEqual(self.d.ui_state_get(), {"ts": 0, "values": {}})
        r = self.d.ui_state_set({"ts": 5, "values": {"vs_panel_r": '{"w":500}', "other": "x", "vs_BAD": "y",
                                                      "vs_num": 3, "vs_big": "x" * 30000}})
        self.assertEqual(r["values"], {"vs_panel_r": '{"w":500}'})
        self.assertEqual(self.d.ui_state_get(), {"ts": 5, "values": {"vs_panel_r": '{"w":500}'}})

    def test_older_tab_does_not_overwrite(self):
        self.d.ui_state_set({"ts": 10, "values": {"vs_tab": "editor"}})
        self.assertEqual(self.d.ui_state_set({"ts": 9, "values": {"vs_tab": "create"}})["values"], {"vs_tab": "editor"})
        self.assertEqual(self.d.ui_state_get()["values"], {"vs_tab": "editor"})

    def test_bad_shapes_are_refused(self):
        for bad in ({}, {"ts": 1}, {"ts": True, "values": {}}, {"ts": "1", "values": {}}, {"ts": 1, "values": []}):
            with self.assertRaises(C.Msg):
                self.d.ui_state_set(bad)
        with self.assertRaises(C.Msg) as cm:
            self.d.ui_state_set({"ts": 1, "values": {"vs_k%d" % i: "1" for i in range(201)}})
        self.assertEqual(cm.exception.key, "err.ui_state_too_many")


if __name__ == "__main__":
    unittest.main()
