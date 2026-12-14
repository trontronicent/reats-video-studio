"""Import from the music models in ComfyUI: what is listed, that the originals are only read, and that importing copies."""
import hashlib, os, shutil, subprocess, sys, tempfile, unittest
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
        self.tmp = tempfile.mkdtemp(prefix="vs music ")                      # a space in the path must not matter
        t = lambda *a: os.path.join(self.tmp, *a)
        self.comfy = t("output", "audio")
        tone(t("output", "audio", "audio_minimax_music3_00001.mp3"), 300, 2.0)
        tone(t("output", "audio", "YuE2", "cover_00001.flac"), 400)
        tone(t("output", "audio", "plain_00001.wav"), 500)
        with open(t("output", "audio", "notes.npz"), "w") as fh:
            fh.write("x")
        self.patches = [mock.patch.object(MI, "COMFY_AUDIO", self.comfy),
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
        for root, _d, files in os.walk(os.path.join(self.tmp, "output")):
            for n in files:
                with open(os.path.join(root, n), "rb") as fh:
                    out[os.path.join(root, n)] = hashlib.sha1(fh.read()).hexdigest()
        return out

    def test_listing(self):
        r = MI.listing(force=True)
        self.assertEqual((r["total"], r["errors"], r["where"]), (3, {}, self.comfy))             # the .npz is no audio
        self.assertEqual({i["caption"] for i in r["items"]}, {"MiniMax Music", "YuE2", "ComfyUI"})
        self.assertAlmostEqual(max(i["duration"] for i in r["items"]), 2.0, delta=0.1)
        self.assertEqual([i["name"] for i in MI.listing(q="yue2")["items"]], ["cover_00001"])
        page = MI.listing(offset=2, limit=2)
        self.assertEqual((len(page["items"]), page["total"]), (1, 3))
        self.assertNotIn("path", page["items"][0])

    def test_import_copies_and_marks(self):
        keys = [i["key"] for i in MI.listing(force=True)["items"]]
        r = MI.import_items(keys + ["nope"])
        self.assertEqual((len(r["items"]), len(r["errors"])), (3, 1))
        it = next(i for i in r["items"] if i["origin"]["generator"] == "MiniMax Music")
        self.assertEqual(it["source"], "generated")
        self.assertTrue(os.path.isfile(os.path.join(AL.DIR, it["file"])))
        self.assertTrue(all(i["imported"] for i in MI.listing()["items"]))
        self.assertEqual([x["id"] for x in MI.import_items(keys)["items"]], [x["id"] for x in r["items"]])     # no duplicates
        self.assertEqual(len(AL.list_all()["items"]), 3)
        self.assertEqual(self.digest(), self.sources)                                    # the originals are untouched

    def test_only_listed_files_and_a_missing_folder(self):
        k = MI.listing(force=True)["items"][0]["key"]
        self.assertTrue(os.path.isfile(MI.file_path(k)))
        self.assertIsNone(MI.file_path("../../etc/passwd"))
        self.assertRaises(Msg, MI.import_items, [])
        self.assertRaises(Msg, MI.import_items, [str(n) for n in range(101)])
        shutil.rmtree(self.comfy)
        self.assertEqual(MI.listing(force=True), {"items": [], "total": 0, "offset": 0, "errors": {}, "where": self.comfy})


if __name__ == "__main__":
    unittest.main()
