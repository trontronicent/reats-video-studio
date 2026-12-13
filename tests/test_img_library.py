"""img_library.py in a temp folder: v1 migration, loading and repairing v2 files, uploads, adding generated files,
editing, bulk changes, removal and categories."""
import base64, io, json, os, shutil, sys, tempfile, unittest
from unittest import mock

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import img_library as L
from common import Msg


def png_bytes(size=(50, 40), mode="RGB", fmt="PNG"):
    buf = io.BytesIO()
    Image.new(mode, size, 128 if mode in ("L", "P") else (200, 30, 30)).save(buf, fmt)
    return buf.getvalue()


class LibCase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, True)
        d = os.path.join(self.td, "img_library")
        for name, val in (("LIB_FILE", os.path.join(self.td, "image_library.json")), ("DIR", d), ("THUMBS", os.path.join(d, "thumbs")),
                          ("LEGACY_IMG", os.path.join(self.td, "legacy")), ("log", lambda *a, **k: None)):
            p = mock.patch.object(L, name, val)
            p.start()
            self.addCleanup(p.stop)
        self._state = json.loads(json.dumps(L.STATE))
        L.STATE.update(categories=[dict(c) for c in L.BUILTIN_CATEGORIES], items=[], rev=0)
        os.makedirs(L.LEGACY_IMG)

    def tearDown(self):
        L.STATE.clear()
        L.STATE.update(self._state)

    def write_lib(self, data):
        with open(L.LIB_FILE, "w", encoding="utf8") as f:
            json.dump(data, f)

    def img(self, folder, name, **kw):
        os.makedirs(folder, exist_ok=True)
        f = os.path.join(folder, name)
        with open(f, "wb") as fh:
            fh.write(png_bytes(**kw))
        return f


class TestLoad(LibCase):
    def test_missing_or_broken_file(self):
        L.STATE["items"] = [{"x": 1}]
        L.load()
        self.assertEqual(L.STATE["items"], [])
        with open(L.LIB_FILE, "w") as f:
            f.write("{nope")
        L.load()
        self.assertEqual(len(L.STATE["categories"]), len(L.BUILTIN_CATEGORIES))

    def test_v1_migration(self):
        self.img(L.LEGACY_IMG, "old.png")
        self.img(L.DIR, "here.png", mode="P")
        self.write_lib([{"id": "a", "file": "old.png", "prompt": "a red fox\nsecond line", "ref_image": "r.png", "rating": "1"},
                        {"file": "here.png", "name": "Named", "category": "styles"}, {"file": "gone.png"}, {"no": "file"}, "junk"])
        L.load()
        items = L.STATE["items"]
        self.assertEqual([i["name"] for i in items], ["a red fox", "Named", "gone.png"])
        self.assertTrue(os.path.isfile(os.path.join(L.DIR, "old.png")))         # copied over from the legacy folder
        self.assertEqual(items[0]["meta"]["refs"], [{"index": 1, "file": "r.png"}])
        self.assertTrue(items[0]["thumb"] and items[1]["thumb"])
        self.assertEqual(items[2]["thumb"], "")
        self.assertEqual(L.STATE["rev"], 1)
        with open(L.LIB_FILE, encoding="utf8") as f:
            self.assertEqual(json.load(f)["version"], 2)

    def test_v1_copy_failure(self):
        self.img(L.LEGACY_IMG, "old.png")
        os.makedirs(L.DIR)
        with mock.patch.object(L.shutil, "copy2", side_effect=OSError("locked")):
            it = L._migrate_v1_item({"file": "old.png"})
        self.assertEqual((it["thumb"], it["name"]), ("", "old.png"))

    def test_v2_repairs(self):
        self.img(L.DIR, "a.png")
        self.write_lib({"categories": [{"id": "generated", "name": "Mine"}, {"id": "custom", "name": "C" * 50}, {"no": "id"}],
                        "items": [{"id": "a", "file": "a.png", "category": "deleted_cat"}, {"id": "b", "file": "b.png", "category": "custom", "thumb": "t"},
                                  {"id": "c"}, "junk"]})
        L.load()
        cats = {c["id"]: c for c in L.STATE["categories"]}
        self.assertEqual((cats["generated"]["name"], cats["custom"]["name"], cats["custom"]["color"]), ("Mine", "C" * 40, "#8e877b"))
        self.assertEqual([(i["id"], i["category"]) for i in L.STATE["items"]], [("a", "generated"), ("b", "custom")])
        self.assertTrue(L.STATE["items"][0]["thumb"])
        self.assertEqual(L.STATE["rev"], 1)
        L.STATE["rev"] = 0
        L.load()                                                   # nothing left to repair: not saved again
        self.assertEqual(L.STATE["rev"], 0)

    def test_thumb_failure(self):
        bad = os.path.join(self.td, "bad.png")
        with open(bad, "wb") as f:
            f.write(b"not an image")
        self.assertEqual(L._make_thumb(bad, "x"), "")


class TestFiles(LibCase):
    def test_paths(self):
        self.img(L.LEGACY_IMG, "leg.png")
        self.img(L.DIR, "new.png")
        self.assertEqual(L.safe_file_path("leg.png"), os.path.join(L.LEGACY_IMG, "leg.png"))
        self.assertEqual(L.safe_file_path("new.png"), os.path.join(L.DIR, "new.png"))
        for bad, key in (("../x.png", "err.bad_image"), ("x.exe", "err.bad_image"), ("none.png", "err.image_missing")):
            with self.subTest(bad=bad), self.assertRaises(Msg) as cm:
                L.safe_file_path(bad)
            self.assertEqual(cm.exception.key, key)
        os.makedirs(L.THUMBS)
        self.img(L.THUMBS, "t.webp", fmt="WEBP")
        self.assertTrue(L.safe_thumb_path("t.webp").endswith("t.webp"))
        for bad, key in (("..\\t.webp", "err.bad_image"), ("x.webp", "err.image_missing")):
            with self.assertRaises(Msg) as cm:
                L.safe_thumb_path(bad)
            self.assertEqual(cm.exception.key, key)
        L.STATE["items"] = [{"id": "i", "file": "new.png"}]
        self.assertTrue(L.item_file_path("i").endswith("new.png"))
        with self.assertRaises(Msg):
            L.item_file_path("zz")

    def test_upload(self):
        url = "data:image/jpeg;base64," + base64.b64encode(png_bytes(fmt="JPEG")).decode()
        it = L.add_upload("C:\\pics\\holiday.jpeg", url, category="nope", tags="a, A, b")
        self.assertTrue(it["file"].endswith(".jpg"))
        self.assertEqual((it["category"], it["tags"], it["name"], it["w"]), ("generated", ["a", "b"], "holiday", 50))
        it = L.add_upload("", "data:image/png;base64," + base64.b64encode(png_bytes()).decode())
        self.assertEqual(it["name"], "image")
        for url, key in (("data:text/plain;base64,aGk=", "err.upload_type"), ("data:image/png;base64," + base64.b64encode(b"junk").decode(), "err.upload_type")):
            with self.assertRaises(Msg) as cm:
                L.add_upload("x", url)
            self.assertEqual(cm.exception.key, key)
        with mock.patch.object(L.base64, "b64decode", return_value=b"x" * (30 * 2 ** 20 + 1)), self.assertRaises(Msg) as cm:
            L.add_upload("x", "data:image/png;base64,AAAA")
        self.assertEqual(cm.exception.key, "err.upload_size")

    def test_add_from_file(self):
        src = self.img(self.td, "gen.png")
        it = L.add_from_file(src, category="styles", meta={"prompt": "  \n"}, tags=["x"])
        self.assertTrue(os.path.isfile(src))                       # copied
        self.assertEqual((it["category"], it["name"], it["tags"]), ("styles", it["file"], ["x"]))
        it = L.add_from_file(src, meta={"prompt": "first\nsecond"}, move=True, source="faceswap")
        self.assertFalse(os.path.exists(src))
        self.assertEqual((it["name"], it["file"][:7]), ("first", "facesw_"))
        odd = self.img(self.td, "odd.bmp", fmt="BMP")
        it = L.add_from_file(odd, name="  Named  ")
        self.assertEqual((it["file"][-4:], it["name"]), (".png", "Named"))
        with self.assertRaises(Msg):
            L.add_from_file(os.path.join(self.td, "gone.png"))
        lib = L.list_all()
        self.assertEqual((len(lib["items"]), lib["items"][0]["name"], lib["rev"]), (3, "Named", 3))


class TestEdit(LibCase):
    def setUp(self):
        super().setUp()
        L.STATE["items"] = [{"id": i, "file": "%s.png" % i, "thumb": "%s.webp" % i, "name": i.upper(), "category": "generated", "tags": ["t"], "rating": 0}
                            for i in ("a", "b", "c")]

    def test_update(self):
        r = L.update_item("a", name="  ", category="styles", tags="x,y", rating=5)
        self.assertEqual((r["name"], r["category"], r["tags"], r["rating"]), ("A", "styles", ["x", "y"], 1))
        self.assertEqual(L.update_item("a", name="New", rating=-3)["rating"], -1)
        self.assertEqual(L.update_item("a", rating=0)["rating"], 0)
        self.assertEqual(L.get_item("a")["name"], "New")
        with self.assertRaises(Msg):
            L.update_item("zz")
        self.assertEqual(L._clean_tags(5), [])
        self.assertEqual(len(L._clean_tags(["t%d" % i for i in range(20)])), 15)

    def test_bulk(self):
        self.assertEqual(L.bulk_update([]), 0)
        self.assertEqual(L.bulk_update(["a", "b", "zz"], category="props", add_tags="n, T", rating=-2), 2)
        self.assertEqual([(i["category"], i["tags"], i["rating"]) for i in L.STATE["items"]],
                         [("props", ["t", "n"], -1), ("props", ["t", "n"], -1), ("generated", ["t"], 0)])
        L.bulk_update(["c"], rating=1)
        L.bulk_update(["a"], rating=0)
        self.assertEqual([i["rating"] for i in L.STATE["items"]], [0, -1, 1])
        L.STATE["rev"] = 0
        self.assertEqual(L.bulk_update(["zz"], category="x"), 0)
        self.assertEqual(L.STATE["rev"], 0)

    def test_remove(self):
        a = self.img(L.DIR, "a.png")
        os.makedirs(L.THUMBS)
        ta = self.img(L.THUMBS, "a.webp", fmt="WEBP")
        self.assertEqual(L.remove_many([]), 0)
        with mock.patch.object(L.os, "remove", side_effect=OSError("locked")):
            self.assertEqual(L.remove("b"), 1)
        self.assertEqual(L.remove("a"), 1)
        self.assertFalse(os.path.exists(a) or os.path.exists(ta))
        self.assertEqual(L.remove("zz"), 0)
        self.assertEqual([i["id"] for i in L.STATE["items"]], ["c"])


class TestCategories(LibCase):
    def test_create_rename_delete(self):
        a = L.category_create("  My Faces! ", "red")
        b = L.category_create("My Faces", "#00ff00")
        self.assertEqual((a["id"], a["color"], b["id"], b["color"]), ("my_faces", "#8e877b", "my_faces_2", "#00ff00"))
        self.assertEqual(L.category_create("!!!")["id"], "cat")
        with self.assertRaises(Msg):
            L.category_create(" ")
        r = L.category_rename("my_faces", name="Faces", color="#123456")
        self.assertEqual((r["name"], r["color"]), ("Faces", "#123456"))
        self.assertEqual(L.category_rename("my_faces", color="bad")["color"], "#123456")
        for args, key in ((("zz",), "err.not_found"), (("my_faces", " "), "err.name_empty")):
            with self.assertRaises(Msg) as cm:
                L.category_rename(*args)
            self.assertEqual(cm.exception.key, key)
        L.STATE["items"] = [{"id": "i", "file": "i.png", "category": "my_faces"}, {"id": "j", "file": "j.png", "category": "styles"}]
        L.category_delete("my_faces")
        self.assertEqual([i["category"] for i in L.STATE["items"]], ["generated", "styles"])
        for cat, key in (("zz", "err.not_found"), ("styles", "err.bad_request")):
            with self.assertRaises(Msg) as cm:
                L.category_delete(cat)
            self.assertEqual(cm.exception.key, key)


if __name__ == "__main__":
    unittest.main()
