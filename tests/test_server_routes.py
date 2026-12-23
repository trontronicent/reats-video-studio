"""server.py routing: every route reaches the right function with the right arguments, errors map to the right status,
static files support Range and HEAD, raw uploads stream to disk. The functions behind the routes are mocked, so no
ComfyUI, GPU or media work happens here."""
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import common as C  # noqa: E402
import server  # noqa: E402
from server import (advisor, audio_library, cleanup, create, diag, drafts, editor, editor_export, editor_proxy,  # noqa: E402
                    editor_titles, envedit, image_gen, img_library, lineage, loop_detector, music_import, pose, settings,
                    tester, trash, video_import)

OK = {"ok": True}

# (path, body, module, function, return value, expected positional args or None, expected kwargs or None)
POSTS = [
    ("/api/advisor", {"aspect": "1:1", "fps": "30", "current": {"w": 1}}, advisor, "recommend", {"r": 1}, ("1:1", 30), {"current": {"w": 1}}),
    ("/api/editor/project/create", {"name": "N", "settings": {"fps": 24}}, editor, "create", {"id": "p"}, ("N", {"fps": 24}), None),
    ("/api/editor/project/save", {"project": {"id": "p"}, "base_rev": 3, "force": 1}, editor, "save", OK, ({"id": "p"}, 3, True, None), None),
    ("/api/editor/project/rename", {"id": "p", "name": "x"}, editor, "rename", OK, ("p", "x"), None),
    ("/api/editor/project/duplicate", {"id": "p"}, editor, "duplicate", OK, ("p", None), None),
    ("/api/editor/project/delete", {"id": "p"}, editor, "delete", None, ("p",), None),
    ("/api/editor/a2v_source", {"project": {}, "range": [0, 9], "fps": 24, "frames": 97}, editor_export, "a2v_source", OK, ({}, [0, 9], 24, 97), None),
    ("/api/editor/playhead_source", {"project": {}, "frame": 5, "fps": 24, "frames": 97, "with_audio": 0}, editor_export, "playhead_source", OK, ({}, 5, 24, 97, False), None),
    ("/api/editor/playhead_source", {"project": {}, "frame": 5}, editor_export, "playhead_source", OK, ({}, 5, None, None, True), None),
    ("/api/editor/export", {"id": "p", "opts": {"q": 1}}, editor_export, "submit", OK, ("p", {"q": 1}), None),
    ("/api/video/import/cancel", {"id": "j"}, video_import, "cancel", None, ("j",), None),
    ("/api/video/import/clear", {}, video_import, "clear_done", None, (), None),
    ("/api/music/import", {"keys": ["k"]}, music_import, "import_items", OK, (["k"],), None),
    ("/api/editor/proxy", {"ids": ["a"], "h": 360, "retry": 1}, editor_proxy, "ensure", {"a": "ok"}, (["a"], 360, True), None),
    ("/api/editor/proxy/clear", {}, editor_proxy, "clear", OK, (), None),
    ("/api/editor/export/cancel", {"id": "e"}, editor_export, "cancel", None, ("e",), None),
    ("/api/audio_lib/update", {"id": "a", "name": "n", "rating": 3}, audio_library, "update_item", {}, ("a",), {"name": "n", "category": None, "tags": None, "rating": 3, "bpm": None}),
    ("/api/audio_lib/bulk", {"action": "delete", "ids": ["a"]}, audio_library, "remove_many", 1, (["a"],), None),
    ("/api/audio_lib/bulk", {"ids": ["a"], "rating": 2}, audio_library, "bulk_update", 1, (["a"],), {"category": None, "add_tags": None, "rating": 2}),
    ("/api/audio_lib/delete", {"id": "a"}, audio_library, "remove_many", 1, (["a"],), None),
    ("/api/audio_lib/delete", {"ids": ["a", "b"]}, audio_library, "remove_many", 2, (["a", "b"],), None),
    ("/api/audio_lib/extract", {"video_id": "v"}, audio_library, "extract_from_video", {}, ("v",), None),
    ("/api/audio_lib/analyze", {"id": "a", "force": 1}, audio_library, "analyze", {}, ("a",), {"force": True}),
    ("/api/grid/save", {"kind": "video", "id": "v", "grid": {"bpm": 120}}, audio_library, "set_grid", {}, ("video", "v", {"bpm": 120}), None),
    ("/api/grid/analyze", {"kind": "x", "id": "a", "t0": 1, "t1": 2}, audio_library, "analyze_grid", {}, ("audio", "a", 1, 2), None),
    ("/api/audio_lib/import_drafts", {}, audio_library, "import_drafts", OK, (), None),
    ("/api/audio_lib/save_loop", {"file": "f.wav", "start": 1, "length": 2}, audio_library, "save_loop", {}, ("f.wav", 1, 2), {"bpm": None, "name": ""}),
    ("/api/images/submit", {"prompt": "p"}, image_gen, "submit", OK, ({"prompt": "p"},), None),
    ("/api/images/cancel", {}, image_gen, "cancel", None, ("all",), None),
    ("/api/images/upload", {"name": "n", "data": "d"}, img_library, "add_upload", {}, ("n", "d"), {"category": "characters", "tags": None, "source": "upload"}),
    ("/api/images/update", {"id": "i", "tags": ["t"]}, img_library, "update_item", {}, ("i",), {"name": None, "category": None, "tags": ["t"], "rating": None}),
    ("/api/images/bulk", {"action": "delete", "ids": ["i"]}, img_library, "remove_many", 1, (["i"],), None),
    ("/api/images/bulk", {"ids": ["i"], "category": "c"}, img_library, "bulk_update", 1, (["i"],), {"category": "c", "add_tags": None, "rating": None}),
    ("/api/images/delete", {"ids": ["i"]}, img_library, "remove_many", 1, (["i"],), None),
    ("/api/images/delete", {"id": "i"}, img_library, "remove", None, ("i",), None),
    ("/api/images/categories/create", {"name": "c"}, img_library, "category_create", {}, ("c", "#8e877b"), None),
    ("/api/images/categories/rename", {"id": "c", "name": "d"}, img_library, "category_rename", {}, ("c",), {"name": "d", "color": None}),
    ("/api/images/categories/delete", {"id": "c"}, img_library, "category_delete", None, ("c",), None),
    ("/api/faceswap/detect", {"id": "i"}, image_gen, "faceswap_detect", {}, ("i",), {"face_order": "largest"}),
    ("/api/tester/start", {"a": 1}, tester, "start", None, ({"a": 1},), None),
    ("/api/tester/stop", {}, tester, "stop", None, (), None),
    ("/api/tester/load", {"id": "r"}, tester, "load_run", None, ("r",), None),
    ("/api/tester/clear", {}, tester, "clear", None, (), None),
    ("/api/create/submit", {"prompt": "p"}, create, "submit", {"ids": ["x"]}, ({"prompt": "p"},), None),
    ("/api/create/cancel", {"id": "j"}, create, "cancel", None, ("j",), None),
    ("/api/create/move", {"id": "j"}, create, "move", None, ("j", "up"), None),
    ("/api/create/preview", {"a": 1}, create, "submit_preview", OK, ({"a": 1},), None),
    ("/api/pose/save", {"name": "n", "doc": {}}, pose, "lib_save", OK, ("n", {}), None),
    ("/api/pose/delete", {"id": "p"}, pose, "lib_delete", None, ("p",), None),
    ("/api/pose/parse", {"file": "f"}, pose, "parse_upload", OK, ("f",), None),
    ("/api/pose/detect", {"a": 1}, create, "submit_detect", OK, ({"a": 1},), None),
    ("/api/pose/render", {"a": 1}, pose, "render_data", OK, ({"a": 1},), None),
    ("/api/create/upscale", {"a": 1}, create, "submit_upscale", OK, ({"a": 1},), None),
    ("/api/settings/save", {"values": {}}, cleanup, "save_settings", (200, OK), ({"values": {}},), None),
    ("/api/trash/restore", {"ids": ["a", 5]}, cleanup, "restore", OK, (["a"],), None),
    ("/api/trash/empty", {}, trash, "empty", 0, (None,), None),
    ("/api/trash/empty", {"ids": "abc"}, trash, "empty", 0, ([],), None),
    ("/api/prefs", {"lang": "de"}, drafts, "prefs_set", OK, ({"lang": "de"},), None),
    ("/api/ui_state", {"ts": 1, "values": {}}, drafts, "ui_state_set", OK, ({"ts": 1, "values": {}},), None),
    ("/api/draft", {"data": {"a": 1}, "base_rev": 2}, drafts, "put", OK, ({"a": 1}, 2, False, None, False), None),
    ("/api/draft/history/load", {"id": "h"}, drafts, "history_get", {"a": 1}, ("h",), None),
    ("/api/draft/history/delete", {"id": "h"}, drafts, "history_delete", None, ("h",), None),
    ("/api/draft/snapshot", {}, drafts, "snapshot", "sid", ({}, "manual"), None),
    ("/api/draft/named/save", {"name": "n"}, drafts, "named_save", "nid", ("n", {}, None), None),
    ("/api/draft/named/load", {"id": "n"}, drafts, "named_get", {}, ("n",), None),
    ("/api/draft/named/delete", {"id": "n"}, drafts, "named_delete", None, ("n",), None),
    ("/api/draft/named/rename", {"id": "n", "name": "m"}, drafts, "named_rename", None, ("n", "m"), None),
    ("/api/image/info", {"file": "f.png"}, drafts, "image_info", {}, ("f.png",), None),
    ("/api/upload", {"name": "n", "data": "d"}, drafts, "save_upload", {}, ("n", "d"), None),
    ("/api/audio/info", {"file": "a.wav"}, drafts, "audio_info", {}, ("a.wav",), None),
    ("/api/upload_audio", {"name": "n", "data": "d"}, drafts, "save_audio_upload", {}, ("n", "d"), None),
    ("/api/library/delete", {"ids": ["a"]}, create, "lib_remove_many", None, (["a"],), None),
    ("/api/library/delete", {"id": "a"}, create, "lib_remove", None, ("a",), None),
    ("/api/library/rate", {"id": "a", "rating": 4}, create, "lib_rate", None, ("a", 4), None),
    ("/api/library/rename", {"id": "a", "title": "t"}, create, "lib_rename", "t", ("a", "t"), None),
    ("/api/library/update", {"id": "a", "tags": ["x"]}, create, "lib_update", {}, ("a", None, None, ["x"]), None),
    ("/api/library/bulk", {"ids": ["a"], "action": "rate", "rating": 5}, create, "lib_bulk", {}, (["a"], "rate", None, None, 5), None),
]

GETS = [
    ("/api/options", create, "options", ["o"]),
    ("/api/advisor?aspect=9:16&fps=30", advisor, "recommend", {"r": 1}),
    ("/api/images/options", image_gen, "options", {}),
    ("/api/images/state", image_gen, "state", {}),
    ("/api/editor/projects", editor, "list_projects", []),
    ("/api/editor/project?id=p1", editor, "get", {"id": "p1"}),
    ("/api/video/import/state", video_import, "state", {}),
    ("/api/editor/export/state", editor_export, "state", {}),
    ("/api/music/list?q=x&offset=5&limit=500&force=1", music_import, "listing", {"items": []}),
    ("/api/editor/proxy/info", editor_proxy, "info", {}),
    ("/api/audio_lib/library", audio_library, "list_all", {}),
    ("/api/grid?kind=video&id=v", audio_library, "get_grid", None),
    ("/api/images/library", img_library, "list_all", {}),
    ("/api/faceswap/status", image_gen, "_faceswap_status", {}),
    ("/api/create/source?id=s", create, "source_info", {}),
    ("/api/lineage", lineage, "graph", {}),
    ("/api/library", create, "library", {}),
    ("/api/library/probe?id=a", create, "probe_item", {}),
    ("/api/tester/runs", tester, "list_runs", []),
    ("/api/trash", trash, "summary", {}),
    ("/api/settings/env", envedit, "load", {}),
    ("/api/pose/library", pose, "library", []),
    ("/api/draft/history", drafts, "history", []),
    ("/api/draft/named", drafts, "named_list", []),
]


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(("127.0.0.1", 0), server.H)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        hdrs = {"Content-Type": "application/json", **(headers or {})}
        c.request(method, path, body=data, headers=hdrs)
        r = c.getresponse()
        out = r.read()
        c.close()
        return r.status, dict(r.getheaders()), out

    def json(self, method, path, body=None):
        code, _, out = self.call(method, path, body)
        return code, (json.loads(out) if out else None)


class TestPostRoutes(ServerCase):
    def test_every_post_route_passes_its_arguments(self):
        for path, body, mod, fn, ret, args, kwargs in POSTS:
            with self.subTest(path=path, body=body), mock.patch.object(mod, fn, return_value=ret) as m:
                code, _ = self.json("POST", path, body)
                self.assertEqual(code, 200)
                m.assert_called_once()
                if args is not None:
                    self.assertEqual(m.call_args.args, args)
                if kwargs is not None:
                    self.assertEqual(m.call_args.kwargs, kwargs)

    def test_faceswap_run_defaults(self):
        with mock.patch.object(image_gen, "faceswap_run", return_value=OK) as m:
            self.assertEqual(self.json("POST", "/api/faceswap/run", {"target_id": "t"})[0], 200)
        self.assertEqual(m.call_args.args, ("t", []))
        self.assertEqual(m.call_args.kwargs["face_restorer"], "GFPGAN")
        self.assertIs(m.call_args.kwargs["color_match"], True)

    def test_missing_field_is_a_bad_request(self):
        code, d = self.json("POST", "/api/editor/project/rename", {})
        self.assertEqual((code, d["key"]), (400, "err.bad_request"))

    def test_user_message_is_400_and_crash_is_500(self):
        with mock.patch.object(create, "submit", side_effect=C.Msg("err.x", "nope")):
            self.assertEqual(self.json("POST", "/api/create/submit", {})[0], 400)
        with mock.patch.object(create, "submit", side_effect=RuntimeError("boom")), mock.patch.object(C, "record_error") as rec, \
                mock.patch.object(C, "log"):
            code, d = self.json("POST", "/api/create/submit", {})
        self.assertEqual(code, 500)
        rec.assert_called_once()

    def test_bad_json_and_non_object(self):
        self.assertEqual(self.call("POST", "/api/prefs", raw=b"{nope")[0], 400)
        self.assertEqual(self.call("POST", "/api/prefs", raw=b"[1]")[0], 400)
        self.assertEqual(self.json("POST", "/api/nowhere", {})[0], 404)

    def test_body_limit_fits_largest_data_url_upload(self):
        # drafts.save_audio_upload takes 100 MB of audio as a base64 data URL inside the JSON body
        largest = len(json.dumps({"name": "x.wav", "data": "data:audio/wav;base64,"})) + 4 * -(-100 * 2 ** 20 // 3)
        self.assertGreater(server.MAX_BODY, largest)

    def test_errors_clear(self):
        with C.LK:
            C.ERRORS.append({"x": 1})
        self.assertEqual(self.json("POST", "/api/errors/clear", {})[0], 200)
        self.assertEqual(len(C.ERRORS), 0)

    def test_server_free_refuses_while_busy(self):
        with mock.patch.dict(C.BUSY, {"owner": "create"}):
            self.assertEqual(self.json("POST", "/api/server/free", {})[0], 400)
        with mock.patch.dict(C.BUSY, {"owner": None}), mock.patch.object(C, "free_comfy_vram", return_value=True), \
                mock.patch.object(C, "current_resources", return_value={"vram": 1}):
            self.assertEqual(self.json("POST", "/api/server/free", {}), (200, {"ok": True, "resources": {"vram": 1}}))

    def test_tester_plan_counts_runs(self):
        with mock.patch.object(tester, "make_axes", return_value={"outer": [1, 2], "inner": [1, 2, 3]}):
            self.assertEqual(self.json("POST", "/api/tester/plan", {})[1]["runs"], 6)

    def test_create_check(self):
        prm = {"frames": 97, "width": 640, "height": 352, "mode": "cont", "new_frames": 48, "src_frames": 49, "cont_overlap": 8, "fps": 24}
        with mock.patch.object(create, "normalize", return_value=(prm, ["n"])), mock.patch.object(create, "build_graph", return_value=({"1": {}, "2": {}},)):
            code, d = self.json("POST", "/api/create/check", {})
        self.assertEqual((code, d["nodes"], d["cont"]["overlap"]), (200, 2, 8))
        with mock.patch.object(create, "normalize", return_value=({**prm, "mode": "t2v"}, [])), mock.patch.object(create, "build_graph", return_value=({},)):
            self.assertIsNone(self.json("POST", "/api/create/check", {})[1]["cont"])

    def test_settings_preview(self):
        self.assertEqual(self.json("POST", "/api/settings/preview", {"values": {"uploads_days": -1}})[1]["preview"]["count"], 0)
        with mock.patch.object(cleanup, "preview", return_value=[]) as pv:
            self.json("POST", "/api/settings/preview", {"values": "x"})
        pv.assert_called_once_with({})

    def test_env_preview_and_save(self):
        with mock.patch.object(envedit, "preview", return_value=OK) as pv, mock.patch.object(envedit, "save", return_value=OK) as sv:
            self.json("POST", "/api/settings/env/preview", {"base": 5, "changes": {"A": "1"}})
            self.json("POST", "/api/settings/env/save", {"base": "b"})
        pv.assert_called_once_with("", {"A": "1"})
        sv.assert_called_once_with("b", {})
        self.assertEqual(self.json("POST", "/api/settings/env/save", {"changes": [1]})[0], 400)

    @unittest.skipUnless(os.name == "nt", "Windows desktop detection and cmd start; Linux is covered in test_envedit")
    def test_open_installer(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Windows\system32\config\systemprofile"}):
            self.assertEqual(self.json("POST", "/api/settings/open_installer", {})[1]["key"], "err.installer_no_desktop")
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\x"}), mock.patch.object(server.subprocess, "Popen") as po:
            self.assertEqual(self.json("POST", "/api/settings/open_installer", {})[0], 200)
        self.assertTrue(po.call_args.args[0][-1].endswith("install.bat"))

    def test_extract_loops(self):
        res = {"loops": [{"start": 0}]}
        with mock.patch.object(drafts, "audio_path", return_value="a.wav"), \
                mock.patch.object(loop_detector, "detect_file", return_value=res) as det, \
                mock.patch.object(loop_detector, "export_loops", return_value=["l.wav"]) as exp:
            d = self.json("POST", "/api/audio/extract-loops", {"file": "a.wav", "export": True})[1]
        det.assert_called_once_with("a.wav", 8.0, 24, 12)
        exp.assert_called_once()
        self.assertEqual(d["exported"], ["l.wav"])

    def test_server_start_and_stop(self):
        with mock.patch.object(server, "server_start") as st:
            self.json("POST", "/api/server/start", {"port": "9000", "args": "--x"})
        st.assert_called_once_with(9000, "--x")
        with mock.patch.object(server, "server_stop") as sp:
            self.assertEqual(self.json("POST", "/api/server/stop", {})[0], 200)
        sp.assert_called_once()


class TestGetRoutes(ServerCase):
    def test_every_get_route_answers(self):
        for path, mod, fn, ret in GETS:
            with self.subTest(path=path), mock.patch.object(mod, fn, return_value=ret) as m:
                code, d = self.json("GET", path)
                self.assertEqual(code, 200)
                m.assert_called_once()

    def test_query_arguments(self):
        with mock.patch.object(advisor, "recommend", return_value={}) as m:
            self.json("GET", "/api/advisor")
        m.assert_called_once_with("16:9", 24)
        with mock.patch.object(music_import, "listing", return_value={}) as m:
            self.json("GET", "/api/music/list?q=x&offset=5&limit=500&force=1")
        m.assert_called_once_with("x", 5, 100, True)

    def test_status_settings_prefs_ui_state_draft(self):
        for p in ("/api/status", "/api/settings", "/api/prefs", "/api/ui_state", "/api/draft", "/api/errors"):
            with self.subTest(p=p):
                self.assertEqual(self.json("GET", p)[0], 200)
        self.assertEqual(self.json("GET", "/api/status")[1]["version"], C.VERSION)
        st = self.json("GET", "/api/status")[1]
        self.assertEqual((len(st["build"]), st["stale"], st["update"]), (16, False, ""))

    def test_update_routes(self):
        with mock.patch.object(server.update_check, "state", return_value={"version": ""}):
            self.assertEqual(self.json("GET", "/api/update")[1], {"version": ""})
        with mock.patch.object(server.update_check, "check", return_value={"version": "1"}) as m:
            self.assertEqual(self.json("POST", "/api/update/check", {})[1], {"version": "1"})
        m.assert_called_once_with(force=True)

    def test_state_routes_merge_samples_and_log(self):
        with mock.patch.object(create, "state", return_value={"jobs": []}):
            d = self.json("GET", "/api/create/state")[1]
        self.assertIn("samples", d)
        with mock.patch.object(tester, "state", return_value={"runs": []}):
            d = self.json("GET", "/api/tester/state")[1]
            self.assertIn("vram_total", d)
            code, h, _ = self.call("GET", "/api/tester/export.json")
        self.assertIn("ltx_limits.json", h["Content-Disposition"])
        with mock.patch.object(tester, "csv_export", return_value="a,b\n"):
            code, h, out = self.call("GET", "/api/tester/export.csv")
        self.assertEqual((code, out), (200, b"a,b\n"))

    def test_peaks_and_onset(self):
        with mock.patch.object(audio_library, "peaks", return_value=(np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32), 2.0)):
            d = self.json("GET", "/api/audio/peaks?id=a&n=2&fmt=json")[1]
            self.assertEqual((d["n"], d["duration"]), (2, 2.0))
            code, _, out = self.call("GET", "/api/audio/peaks?id=a")
        self.assertEqual(len(out), 16)
        with mock.patch.object(audio_library, "onset", return_value=([1, 2], 1.5)):
            self.assertEqual(self.json("GET", "/api/grid/onset?id=a")[1], {"n": 2, "duration": 1.5, "onset": [1, 2]})

    def test_title_png(self):
        with mock.patch.object(editor_titles, "png_bytes", return_value=b"PNG") as m:
            code, h, out = self.call("GET", "/api/editor/title.png?text=Hi&w=10&h=99999&box=1")
        self.assertEqual((code, h["Content-Type"], out), (200, "image/png", b"PNG"))
        self.assertEqual(m.call_args.args[1:], (64, 3840))
        self.assertTrue(m.call_args.args[0]["box"])

    def test_diagnostics_download(self):
        with mock.patch.object(diag, "build", return_value=(b"PK", "d.zip")):
            code, h, out = self.call("GET", "/api/diagnostics")
        self.assertEqual((code, h["Content-Type"], out), (200, "application/zip", b"PK"))
        self.assertIn('filename="d.zip"', h["Content-Disposition"])

    def test_file_routes_404_and_messages(self):
        with mock.patch.object(editor_export, "preview_file", return_value=None):
            self.assertEqual(self.json("GET", "/api/editor/export/preview?id=x")[0], 404)
        with mock.patch.object(music_import, "file_path", return_value=None):
            self.assertEqual(self.json("GET", "/api/music/file?key=x")[0], 404)
        with mock.patch.object(editor_proxy, "file_path", return_value=None):
            self.assertEqual(self.json("GET", "/api/editor/proxy/file?name=x")[0], 404)
        for p in ("/out/../server.py", "/libimg/x.png", "/input/x.png", "/thumb/x.jpg", "/static/../server.py", "/nothing"):
            with self.subTest(p=p):
                self.assertEqual(self.json("GET", p)[0], 404)
        self.assertEqual(self.json("GET", "/img/missing.png")[0], 404)                # err.image_missing
        self.assertEqual(self.json("GET", "/aud/x.exe")[0], 404)                      # err.bad_audio
        self.assertEqual(self.json("GET", "/img/..%2Fx.png")[0], 400)                 # err.bad_image
        with mock.patch.object(editor, "get", side_effect=RuntimeError("x")), mock.patch.object(C, "record_error"), \
                mock.patch.object(C, "log"):
            self.assertEqual(self.json("GET", "/api/editor/project?id=p")[0], 500)
        self.assertEqual(self.call("GET", "/favicon.ico")[0], 204)


class TestFiles(ServerCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_srvfiles_")
        self.f = os.path.join(self.td, "clip.mp4")
        with open(self.f, "wb") as fh:
            fh.write(bytes(range(100)))
        self.p = mock.patch.object(drafts, "img_path", return_value=self.f)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.td, ignore_errors=True)

    def test_whole_file_and_ranges(self):
        code, h, out = self.call("GET", "/img/x.png")
        self.assertEqual((code, len(out), h["Cache-Control"]), (200, 100, "public, max-age=3600"))
        code, h, out = self.call("GET", "/img/x.png", headers={"Range": "bytes=10-19"})
        self.assertEqual((code, out, h["Content-Range"]), (206, bytes(range(10, 20)), "bytes 10-19/100"))
        code, h, out = self.call("GET", "/img/x.png", headers={"Range": "bytes=95-"})
        self.assertEqual(out, bytes(range(95, 100)))
        code, h, out = self.call("GET", "/img/x.png", headers={"Range": "bytes=-3"})
        self.assertEqual(out, bytes([97, 98, 99]))
        code, h, out = self.call("GET", "/img/x.png", headers={"Range": "bytes=10-5000"})
        self.assertEqual(h["Content-Range"], "bytes 10-99/100")
        code, h, _ = self.call("GET", "/img/x.png", headers={"Range": "bytes=200-"})
        self.assertEqual((code, h["Content-Range"]), (416, "bytes */100"))

    def test_content_types(self):
        for ext, want in ((".js", "text/javascript; charset=utf-8"), (".svg", "image/svg+xml"), (".css", "text/css; charset=utf-8"),
                          (".flac", "audio/flac"), (".zzz", "application/octet-stream")):
            f = os.path.join(self.td, "f" + ext)
            open(f, "wb").close()
            with self.subTest(ext=ext), mock.patch.object(drafts, "img_path", return_value=f):
                code, h, out = self.call("GET", "/img/x.png")
                self.assertEqual((code, h["Content-Type"], out), (200, want, b""))

    def test_head(self):
        code, h, out = self.call("HEAD", "/")
        self.assertEqual((code, out), (200, b""))
        self.assertGreater(int(h["Content-Length"]), 0)
        self.assertEqual(self.call("HEAD", "/static/app.js")[0], 200)
        self.assertEqual(self.call("HEAD", "/static/nope.js")[0], 404)
        self.assertEqual(self.call("HEAD", "/out/nope.mp4")[0], 404)
        self.assertEqual(self.call("HEAD", "/thumb/nope.jpg")[0], 404)
        self.assertEqual(self.call("HEAD", "/elsewhere")[0], 404)
        with mock.patch.object(img_library, "safe_file_path", return_value=self.f):
            self.assertEqual(self.call("HEAD", "/imglib/x")[0], 200)
        with mock.patch.object(img_library, "safe_thumb_path", side_effect=C.Msg("err.not_found", "x")):
            self.assertEqual(self.call("HEAD", "/imgthumb/x")[0], 404)
        with mock.patch.object(audio_library, "safe_file_path", return_value=self.f):
            self.assertEqual(self.call("HEAD", "/audlib/x")[0], 200)

    def test_library_file_routes(self):
        with mock.patch.object(img_library, "safe_file_path", return_value=self.f), \
                mock.patch.object(img_library, "safe_thumb_path", return_value=self.f), \
                mock.patch.object(audio_library, "safe_file_path", return_value=self.f), \
                mock.patch.object(drafts, "audio_path", return_value=self.f):
            for p in ("/imglib/x", "/imgthumb/x", "/audlib/x", "/aud/x.wav"):
                with self.subTest(p=p):
                    self.assertEqual(self.call("GET", p)[0], 200)
        with mock.patch.object(editor_export, "preview_file", return_value=self.f):
            self.assertEqual(self.call("GET", "/api/editor/export/preview?id=x")[0], 200)


class TestRawUploads(ServerCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_upl_")
        self.dest = os.path.join(self.td, "up.tmp")

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def test_audio_upload_streams_the_body(self):
        seen = {}

        def add(tmp, name, category=""):
            with open(tmp, "rb") as f:
                seen.update(data=f.read(), name=name, category=category)
            return {"id": "a"}

        with mock.patch.object(audio_library, "upload_tmp_path", return_value=self.dest), \
                mock.patch.object(audio_library, "add_upload", side_effect=add):
            code, _, out = self.call("POST", "/api/audio_lib/upload?name=song.mp3&category=music", raw=b"x" * 3000,
                                     headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(code, 200)
        self.assertEqual((len(seen["data"]), seen["name"], seen["category"]), (3000, "song.mp3", "music"))

    def recv(self, length, body=b"", limit=10):
        """_recv_to_file on a bare handler: the size checks without a socket (over a real one the server closes on the
        unread body, which Windows turns into a connection reset)."""
        h = server.H.__new__(server.H)
        h.headers = {} if length is None else {"Content-Length": str(length)}
        h.rfile = io.BytesIO(body)
        h.close_connection = False
        return h, lambda: h._recv_to_file(self.dest, limit)

    def test_upload_limits(self):
        for length, key in ((11, "err.audio_lib_size"), (None, "err.upload_length"), ("abc", "err.upload_length"), (0, "err.upload_length")):
            h, run = self.recv(length)
            with self.subTest(length=length), self.assertRaises(C.Msg) as cm:
                run()
            self.assertEqual(cm.exception.key, key)
            self.assertTrue(h.close_connection)
        h, run = self.recv(5, b"hello")
        self.assertEqual(run(), 5)
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"hello")
        with mock.patch.object(audio_library, "upload_tmp_path", return_value=self.dest):
            code, _, out = self.call("POST", "/api/audio_lib/upload", raw=b"")
        self.assertEqual(json.loads(out)["key"], "err.upload_length")

    def test_write_error_removes_the_partial_file(self):
        h, run = self.recv(5, b"hello")
        with mock.patch("builtins.open", side_effect=OSError("disk full")), mock.patch.object(audio_library, "_rm") as rm:
            with self.assertRaises(OSError):
                run()
        rm.assert_called_once_with(self.dest)
        self.assertTrue(h.close_connection)

    def test_interrupted_upload_is_removed(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        with mock.patch.object(audio_library, "upload_tmp_path", return_value=self.dest):
            c.putrequest("POST", "/api/audio_lib/upload")
            c.putheader("Content-Length", "1000")
            c.endheaders(b"x" * 10)
            c.sock.shutdown(1)                                                # half close: the server sees EOF early
            r = c.getresponse()
            out = r.read()
        c.close()
        self.assertEqual(json.loads(out)["key"], "err.upload_incomplete")
        self.assertFalse(os.path.exists(self.dest))

    def test_video_upload(self):
        with mock.patch.object(video_import, "tmp_path", return_value=self.dest), \
                mock.patch.object(video_import, "submit", return_value="job1") as sub:
            code, _, out = self.call("POST", "/api/video/upload?name=v.mp4", raw=b"v" * 50)
        self.assertEqual((code, json.loads(out)), (200, {"job": "job1"}))
        self.assertEqual(sub.call_args.args, (self.dest, "v.mp4"))
        with mock.patch.object(video_import, "tmp_path", return_value=self.dest), mock.patch.object(video_import, "_rm") as rm:
            self.assertEqual(self.call("POST", "/api/video/upload", raw=b"")[0], 400)
        rm.assert_called_once_with(self.dest)


class TestHelpers(unittest.TestCase):
    def test_status_asks_comfyui_without_the_lock(self):
        got = []

        def online():
            def other():
                got.append(C.LK.acquire(timeout=1))
                if got[-1]:
                    C.LK.release()
            th = threading.Thread(target=other)
            th.start()
            th.join()
            return True
        with mock.patch.object(C, "server_alive", return_value=True), mock.patch.object(C, "server_online", side_effect=online):
            self.assertTrue(server.status()["server"]["online"])
        self.assertEqual(got, [True])

    def test_status_shape(self):
        st = server.status()
        for k in ("server", "busy", "version", "lib_rev", "errors_count"):
            self.assertIn(k, st)
        # the page checks uploads against exactly the limits the upload routes enforce
        self.assertEqual(st["upload_max"], {"audio": audio_library.MAX_UPLOAD, "video": video_import.MAX_UPLOAD})

    def test_samples(self):
        with mock.patch.object(C, "SAMPLES", [{"t": 1.234, "vram": 1, "ram": 2, "util": 3.6, "rss": 4, "swap": 5, "avail": 6}]):
            self.assertEqual(server.samples(), [[1.23, 1, 2, 4, 4, 5, 6]])

    def test_server_stop_refuses_while_busy(self):
        with mock.patch.dict(C.BUSY, {"owner": "tester"}):
            with self.assertRaises(C.Msg):
                server.server_stop()
        with mock.patch.dict(C.BUSY, {"owner": None}), mock.patch.object(C, "stop_server") as st, mock.patch.object(C, "log"):
            server.server_stop()
        st.assert_called_once()

    def run_start(self, **patches):
        done = threading.Event()
        real_thread = threading.Thread

        def thread(target, daemon):
            def run():
                try:
                    target()
                finally:
                    done.set()
            return real_thread(target=run, daemon=daemon)

        with mock.patch.object(server.threading, "Thread", side_effect=thread), mock.patch.object(C, "log"), \
                mock.patch.multiple(C, **patches):
            server.server_start(8189, "")
            self.assertTrue(done.wait(5))
        return dict(server.STARTING)

    def test_server_start_paths(self):
        ens = mock.Mock()
        st = self.run_start(acquire=mock.Mock(return_value=True), release=mock.Mock(), ensure_server=ens)
        self.assertEqual((st["on"], st["error"]), (False, ""))
        ens.assert_called_once_with(8189, "")
        with mock.patch.dict(C.BUSY, {"owner": "create"}):
            st = self.run_start(acquire=mock.Mock(return_value=False))
        self.assertEqual(st["error_key"], "err.comfy_busy")
        st = self.run_start(acquire=mock.Mock(return_value=True), release=mock.Mock(),
                            ensure_server=mock.Mock(side_effect=C.Msg("err.comfy_not_found", "No ComfyUI")))
        self.assertEqual(st["error_key"], "err.comfy_not_found")

    def test_err_payload_keeps_hint_and_detail(self):
        d = server.err_payload(C.Msg("err.x", "t", hint_key="err.hint", detail="trace"))
        self.assertEqual((d["key"], d["hint_key"], d["detail"]), ("err.x", "err.hint", "trace"))

    def test_trash_ids_and_safe_join(self):
        self.assertEqual(server.trash_ids(["a", 1, None]), ["a"])
        self.assertEqual(server.trash_ids("abc"), [])
        base = os.path.realpath(C.STATIC)
        self.assertTrue(server.safe_join(base, "app.js"))
        self.assertIsNone(server.safe_join(base, "../server.py"))
        self.assertIsNone(server.safe_join(base, urllib.parse.quote("../server.py")))
        self.assertEqual(server._hostname("[::1]:8190"), "::1")
        self.assertEqual(server._hostname("[bad"), "")


if __name__ == "__main__":
    unittest.main()
