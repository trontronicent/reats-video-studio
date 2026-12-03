"""Import from the music generators: what is listed, that the sources are only read, and that importing copies."""
import hashlib, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import audio_library as AL
import common as C
import music_import as MI
from common import Msg


def tone(path, freq, sec=1.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=%d:d=%s" % (freq, sec), path], check=True)
    return path


class Music(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs music ")                      # a space: the database URI must cope
        t = lambda *a: os.path.join(self.tmp, *a)
        self.comfy = t("output", "audio")
        tone(t("output", "audio", "audio_minimax_music3_00001.mp3"), 300)
        tone(t("output", "audio", "YuE2", "cover_00001.flac"), 400)
        with open(t("output", "audio", "notes.npz"), "w") as fh:
            fh.write("x")
        a, b = tone(t("studio", "a.flac"), 500, 2.0), tone(t("studio", "b.flac"), 600)
        self.db = t("studio", "music.db")
        db = sqlite3.connect(self.db)
        db.execute("create table history (id, timestamp, title, custom_name, caption, audio_file_paths, gen_params, starred, status, deleted_at, archived)")
        rows = [("h1", "2026-05-01T10:00:00+00:00", "Title", "My Song", "deep house", [a, b], {"bpm": 123, "bpmAuto": False}, 1, "completed", None, 0),
                ("h2", "2026-05-02T10:00:00+00:00", "Auto", None, "ambient", [a], {"bpm": 90, "bpmAuto": True}, 0, "failed", None, 0),
                ("h3", "2026-05-03T10:00:00+00:00", "Gone", None, "", [t("studio", "missing.flac")], {}, 0, "completed", None, 0),
                ("h4", "2026-05-04T10:00:00+00:00", "Deleted", None, "", [b], {}, 0, "completed", "2026-05-05", 0)]
        for r in rows:
            db.execute("insert into history values (?,?,?,?,?,?,?,?,?,?,?)", r[:5] + (json.dumps(r[5]), json.dumps(r[6])) + r[7:])
        db.commit()
        db.close()
        self.patches = [mock.patch.object(MI, "MUSIC_DB", self.db), mock.patch.object(MI, "COMFY_AUDIO", self.comfy),
                        mock.patch.object(AL, "DIR", t("lib")), mock.patch.object(AL, "PEAKS", t("lib", "peaks")),
                        mock.patch.object(AL, "LIB_FILE", t("audio_library.json")), mock.patch.dict(AL.STATE, {"items": [], "rev": 0})]
        for p in self.patches:
            p.start()
        MI._scan.update(at=0.0, entries=[], errors={})
        self.sources = self.digest()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        MI._scan.update(at=0.0, entries=[], errors={})
        shutil.rmtree(self.tmp, ignore_errors=True)

    def digest(self):
        out = {}
        for folder in ("output", "studio"):
            for root, _d, files in os.walk(os.path.join(self.tmp, folder)):
                for n in files:
                    with open(os.path.join(root, n), "rb") as fh:
                        out[os.path.join(root, n)] = hashlib.sha1(fh.read()).hexdigest()
        return out

    def test_listing(self):
        r = MI.listing(force=True)
        self.assertEqual((r["total"], r["counts"], r["errors"]), (4, {"musicstudio": 2, "comfy": 2}, {}))
        studio = MI.listing("musicstudio")["items"]
        self.assertEqual(sorted(i["name"] for i in studio), ["My Song (1)", "My Song (2)"])
        self.assertEqual({(i["bpm"], i["starred"]) for i in studio}, {(123.0, True)})
        self.assertAlmostEqual(max(i["duration"] for i in studio), 2.0, delta=0.1)
        self.assertEqual({i["caption"] for i in MI.listing("comfy")["items"]}, {"MiniMax Music", "YuE2"})
        self.assertEqual(MI.listing(q="house song")["total"], 2)
        page = MI.listing(offset=3, limit=2)
        self.assertEqual((len(page["items"]), page["total"]), (1, 4))
        self.assertNotIn("path", page["items"][0])

    def test_import_copies_and_marks(self):
        items = MI.listing("musicstudio", force=True)["items"]
        keys = [i["key"] for i in items]
        r = MI.import_items(keys + ["nope"])
        self.assertEqual((len(r["items"]), len(r["errors"])), (2, 1))
        it = r["items"][0]
        self.assertEqual((it["source"], it["bpm"], it["origin"]["history_id"]), ("generated", 123.0, "h1"))
        self.assertTrue(os.path.isfile(os.path.join(AL.DIR, it["file"])))
        self.assertTrue(all(i["imported"] for i in MI.listing("musicstudio")["items"]))
        self.assertEqual([x["id"] for x in MI.import_items(keys)["items"]], [x["id"] for x in r["items"]])     # no duplicates
        self.assertEqual(len(AL.list_all()["items"]), 2)
        self.assertEqual(self.digest(), self.sources)                                    # database and files untouched

    def test_only_listed_files_and_broken_database(self):
        k = MI.listing(force=True)["items"][0]["key"]
        self.assertTrue(os.path.isfile(MI.file_path(k)))
        self.assertIsNone(MI.file_path("../../etc/passwd"))
        self.assertRaises(Msg, MI.import_items, [])
        self.assertRaises(Msg, MI.import_items, [str(n) for n in range(101)])
        with open(self.db, "wb") as fh:
            fh.write(b"broken")
        r = MI.listing(force=True)
        self.assertIn("musicstudio", r["errors"])
        self.assertEqual(r["counts"]["comfy"], 2)
        os.remove(self.db)
        self.assertEqual(MI.listing(force=True)["errors"], {})                           # not installed is not an error


if __name__ == "__main__":
    unittest.main()
