"""drafts.py: autosave, history, named drafts, prefs, uploads, image fitting and audio helpers.
Every folder of the module points into a temp directory; ffmpeg, ffprobe and lineage are mocked."""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C  # noqa: E402
import drafts  # noqa: E402
import settings  # noqa: E402
from PIL import Image  # noqa: E402

PATHS = ("DIR", "IMG", "AUD", "HIST", "NAMED", "LIBIMG", "CUR", "PREFS", "UI_STATE")


def png_url(w=40, h=20, color=(200, 30, 30), fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, fmt)
    mime = "jpeg" if fmt == "JPEG" else fmt.lower()
    return "data:image/%s;base64,%s" % (mime, base64.b64encode(buf.getvalue()).decode())


def wav_bytes(sec=0.5, sr=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x01\x00" * int(sec * sr))
    return buf.getvalue()


class DraftsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_drafts_")
        self.saved = {k: getattr(drafts, k) for k in PATHS}
        self.saved_d = dict(drafts.D)
        self.saved_inp, self.saved_settings = C.INP, settings.FILE
        d = os.path.join(self.tmp, "drafts")
        drafts.DIR, drafts.IMG, drafts.AUD = d, os.path.join(d, "images"), os.path.join(d, "audio")
        drafts.HIST, drafts.NAMED = os.path.join(d, "history"), os.path.join(d, "named")
        drafts.LIBIMG = os.path.join(self.tmp, "lib_images")
        drafts.CUR, drafts.PREFS = os.path.join(d, "current.json"), os.path.join(d, "prefs.json")
        drafts.UI_STATE = os.path.join(d, "ui_state.json")
        C.INP = os.path.join(self.tmp, "input")
        settings.FILE = os.path.join(self.tmp, "settings.json")
        drafts.D.update(rev=0, data={}, saved=0.0, snap_t=0.0, snap_sig="")

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(drafts, k, v)
        drafts.D.clear()
        drafts.D.update(self.saved_d)
        C.INP, settings.FILE = self.saved_inp, self.saved_settings
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestAutosave(DraftsCase):
    def test_put_get_and_reload(self):
        r = drafts.put({"prompt": "", "mode": "t2v"})
        self.assertEqual((r["stale"], r["rev"]), (False, 1))
        self.assertEqual(drafts.get()["data"], {"prompt": "", "mode": "t2v"})
        drafts.D.update(rev=0, data={})
        drafts.load()
        self.assertEqual((drafts.D["rev"], drafts.D["data"]["mode"]), (1, "t2v"))

    def test_load_without_file_keeps_state(self):
        drafts.load()
        self.assertEqual(drafts.D["rev"], 0)

    def test_stale_and_force(self):
        drafts.put({"a": 1})
        self.assertTrue(drafts.put({"a": 2}, base_rev=0)["stale"])
        self.assertEqual(drafts.get()["data"], {"a": 1})
        self.assertFalse(drafts.put({"a": 3}, base_rev=0, force=True)["stale"])
        self.assertEqual(drafts.get()["data"], {"a": 3})

    def test_the_last_save_of_a_closed_window_twice(self):
        drafts.put({"prompt": "", "n": 1}, by=["a", 1])
        drafts.put({"prompt": "", "n": 2}, base_rev=1, by=["b", 1])
        for _ in range(3):                                            # outdated: into the history, once
            drafts.put({"prompt": "", "n": 3}, base_rev=0, by=["c", 1], closing=True)
        self.assertEqual(len(drafts.history()), 1)
        drafts.put({"prompt": "", "n": 4}, by=["a", 2])
        self.assertFalse(drafts.put({"prompt": "", "n": 2}, base_rev=1, by=["b", 1], closing=True)["stale"])
        self.assertEqual((drafts.get()["data"]["n"], len(drafts.history())), (4, 1))

    def test_closing_window(self):
        drafts.put({"prompt": "", "n": 1}, by=["a", 1])
        self.assertFalse(drafts.put({"prompt": "", "n": 2}, base_rev=0, by=["a", 2], closing=True)["stale"])      # its own earlier save
        self.assertEqual(drafts.get()["data"]["n"], 2)
        r = drafts.put({"prompt": "", "n": 3}, base_rev=0, by=["b", 1], closing=True)                     # an outdated window
        self.assertTrue(r["stale"])
        self.assertEqual(drafts.get()["data"]["n"], 2)
        h = drafts.history()
        self.assertEqual([x["label"] for x in h], ["closed"])
        self.assertEqual(drafts.history_get(h[0]["id"])["n"], 3)
        drafts.put({"prompt": "", "n": 2}, base_rev=0, by=["b", 2], closing=True)                         # nothing of its own: no entry
        self.assertEqual(len(drafts.history()), 1)

    def test_bad_draft(self):
        with self.assertRaises(C.Msg):
            drafts.put(["no"])

    def test_auto_snapshot_only_with_prompt_and_change(self):
        drafts.put({"prompt": "  "})
        self.assertEqual(drafts.history(), [])
        drafts.put({"prompt": "a cat", "seed": 1})
        self.assertEqual(len(drafts.history()), 1)
        drafts.D["snap_t"] = 0.0
        drafts.put({"prompt": "a cat", "seed": 2})                 # only the seed changed: same signature
        self.assertEqual(len(drafts.history()), 1)
        drafts.D["snap_t"] = time.time()
        drafts.put({"prompt": "a dog"})                            # within SNAP_EVERY of the last snapshot
        self.assertEqual(len(drafts.history()), 1)
        drafts.D["snap_t"] = 0.0
        drafts.put({"prompt": "a dog"})                            # changed and old enough
        self.assertEqual(len(drafts.history()), 2)


class TestHistory(DraftsCase):
    def test_trim_to_history_keep(self):
        settings.save({"history_keep": 5})
        for i in range(7):
            with mock.patch.object(drafts.time, "strftime", return_value="20260101_0000%02d" % i):
                drafts.snapshot({"prompt": "p%d" % i, "mode": "i2v", "image_start": "x.png", "width": 64})
        h = drafts.history()
        self.assertEqual(len(h), 5)
        self.assertEqual(h[0]["title"], "p6")
        self.assertEqual((h[0]["mode"], h[0]["images"], h[0]["w"]), ("i2v", True, 64))

    def test_never_keeps_every_entry(self):
        settings.save({"history_keep": 0})
        for i in range(7):
            with mock.patch.object(drafts.time, "strftime", return_value="20260101_0000%02d" % i):
                drafts.snapshot({"prompt": "p%d" % i})
        self.assertEqual(len(drafts.history()), 7)

    def test_trim_ignores_files_it_cannot_remove(self):
        settings.save({"history_keep": 5})
        with mock.patch.object(drafts.os, "remove", side_effect=OSError):
            for i in range(6):
                with mock.patch.object(drafts.time, "strftime", return_value="20260101_0000%02d" % i):
                    drafts.snapshot({"prompt": "p"})
        self.assertEqual(len(drafts.history()), 6)

    def test_get_delete_and_bad_ids(self):
        sid = drafts.snapshot({"prompt": "x"})
        self.assertEqual(drafts.history_get(sid), {"prompt": "x"})
        drafts.history_delete(sid)
        drafts.history_delete(sid)                                 # already gone: no error
        with self.assertRaises(C.Msg):
            drafts.history_get(sid)
        for bad in ("../etc", "", None, "a b"):
            with self.assertRaises(C.Msg):
                drafts.history_get(bad)

    def test_unreadable_entry_is_skipped(self):
        os.makedirs(drafts.HIST)
        with open(os.path.join(drafts.HIST, "broken.json"), "w") as f:
            f.write("{nope")
        self.assertEqual(drafts.history(), [])


class TestNamed(DraftsCase):
    def test_save_list_get_rename_delete(self):
        iid = drafts.named_save("  My draft  ", {"prompt": "hello\nworld"})
        lst = drafts.named_list()
        self.assertEqual((lst[0]["id"], lst[0]["name"], lst[0]["title"]), (iid, "My draft", "hello"))
        self.assertEqual(drafts.named_get(iid), {"prompt": "hello\nworld"})
        drafts.named_rename(iid, "Other")
        self.assertEqual(drafts.named_list()[0]["name"], "Other")
        drafts.named_delete(iid)
        drafts.named_delete(iid)
        self.assertEqual(drafts.named_list(), [])
        with self.assertRaises(C.Msg):
            drafts.named_get(iid)
        with self.assertRaises(C.Msg):
            drafts.named_rename(iid, "x")

    def test_empty_name_and_long_name(self):
        with self.assertRaises(C.Msg):
            drafts.named_save("   ", {})
        iid = drafts.named_save("n" * 200, {})
        self.assertEqual(len(drafts.named_list()[0]["name"]), 80)
        self.assertTrue(iid)

    def test_unreadable_named_entry_is_skipped(self):
        os.makedirs(drafts.NAMED)
        with open(os.path.join(drafts.NAMED, "bad.json"), "w") as f:
            f.write("")
        self.assertEqual(drafts.named_list(), [])


class TestPrefs(DraftsCase):
    def test_defaults_set_and_sanitise(self):
        self.assertEqual(drafts.prefs_get(), {"lang": "en", "loop": False, "update_check": True})
        self.assertEqual(drafts.prefs_set({"lang": "de", "loop": 1, "update_check": 0, "other": 5}),
                         {"lang": "de", "loop": True, "update_check": False})
        self.assertEqual(drafts.prefs_set({"lang": "<script>"})["lang"], "en")
        self.assertEqual(drafts.prefs_set({"lang": "pt-BR"})["lang"], "pt-BR")
        self.assertEqual(drafts.prefs_get()["lang"], "pt-BR")


class TestImages(DraftsCase):
    def upload(self, **kw):
        with mock.patch("lineage.frame_origin", return_value=None):
            return drafts.save_upload("pic.png", png_url(**kw))

    def test_upload_png_and_jpeg(self):
        r = self.upload(w=40, h=20)
        self.assertEqual((r["w"], r["h"], r["name"]), (40, 20, "pic.png"))
        self.assertTrue(r["file"].startswith("u_") and r["file"].endswith(".png"))
        self.assertEqual(self.upload(w=40, h=20)["file"], r["file"])          # same bytes: same file, not rewritten
        with mock.patch("lineage.frame_origin", return_value=None):
            j = drafts.save_upload("p.jpg", png_url(fmt="JPEG"))
        self.assertTrue(j["file"].endswith(".jpg"))
        self.assertEqual(drafts.image_info(r["file"]), {"file": r["file"], "w": 40, "h": 20})

    def test_upload_records_frame_origin(self):
        with mock.patch("lineage.frame_origin", return_value={"video": "v1", "sec": 2.0}), \
                mock.patch("lineage.record_origin") as rec:
            r = drafts.save_upload("frame.png", png_url())
        rec.assert_called_once_with(r["file"], {"video": "v1", "sec": 2.0})

    def test_upload_rejects_bad_input(self):
        for url in ("", "data:image/gif;base64,AAAA", "data:text/plain;base64,AAAA"):
            with self.assertRaises(C.Msg):
                drafts.save_upload("x", url)
        with self.assertRaises(C.Msg) as cm:
            drafts.save_upload("x", "data:image/png;base64," + base64.b64encode(b"not an image").decode())
        self.assertEqual(cm.exception.key, "err.upload_type")
        big = "data:image/png;base64," + base64.b64encode(b"\0" * (30 * 2 ** 20 + 1)).decode()
        with self.assertRaises(C.Msg) as cm:
            drafts.save_upload("x", big)
        self.assertEqual(cm.exception.key, "err.upload_size")

    def test_img_path_lookup(self):
        with self.assertRaises(C.Msg) as cm:
            drafts.img_path("../x.png")
        self.assertEqual(cm.exception.key, "err.bad_image")
        with self.assertRaises(C.Msg) as cm:
            drafts.img_path("missing.png")
        self.assertEqual(cm.exception.key, "err.image_missing")
        os.makedirs(C.INP)
        Image.new("RGB", (4, 4)).save(os.path.join(C.INP, "studio_x.png"))
        self.assertEqual(drafts.img_path("studio_x.png"), os.path.join(C.INP, "studio_x.png"))

    def test_norm_fit(self):
        f = drafts.norm_fit({"mode": "zoom", "pad": "red", "rot": 100, "color": "red", "x": 2, "y": -1, "w": 5, "h": 0})
        self.assertEqual((f["mode"], f["pad"], f["rot"], f["color"]), ("fill", "blur", 90, "#000000"))
        self.assertEqual((f["x"], f["y"]), (0.99, 0.0))
        self.assertAlmostEqual(f["w"], 0.01)
        self.assertEqual(f["h"], 0.01)
        self.assertEqual(drafts.norm_fit(None), drafts.FIT_DEF)
        self.assertEqual(drafts.norm_fit({"rot": -90})["rot"], 270)

    def test_process_every_mode(self):
        name = self.upload(w=60, h=30)["file"]
        fits = [{"mode": "fill"}, {"mode": "stretch"}, {"mode": "fit", "pad": "blur"},
                {"mode": "fit", "pad": "color", "color": "#00ff00"}, {"mode": "fit", "pad": "black", "rot": 90},
                {"mode": "fill", "x": 0.5, "w": 0.0}]
        outs = set()
        for fit in fits:
            out = drafts.process(name, fit, 32, 32)
            with Image.open(os.path.join(C.INP, out)) as im:
                self.assertEqual(im.size, (32, 32))
            outs.add(out)
        self.assertEqual(len(outs), len(fits))
        with Image.open(os.path.join(C.INP, drafts.process(name, {"mode": "fit", "pad": "color", "color": "#00ff00"}, 32, 32))) as im:
            self.assertEqual(im.getpixel((0, 0)), (0, 255, 0))                  # letterbox in the picked colour
        with mock.patch.object(C, "touch") as touch:                          # second call: cached file, only touched
            drafts.process(name, {"mode": "fill"}, 32, 32)
        touch.assert_called_once()

    def test_keep_for_library(self):
        name = self.upload()["file"]
        out = drafts.process(name, {}, 16, 16)
        self.assertEqual(drafts.keep_for_library(out, "tag1"), "tag1.png")
        self.assertTrue(os.path.isfile(os.path.join(drafts.LIBIMG, "tag1.png")))
        self.assertEqual(drafts.keep_for_library("gone.png", "tag2"), "")

    def test_studio_input_files_only_exact_helper_names(self):
        self.assertEqual(drafts.studio_input_files(), [])                       # no input folder
        os.makedirs(C.INP)
        names = ["studio_p_0123456789abcdef.png", "a2v_0123456789ab.wav", "pose_0123456789abcd.mp4",
                 "posetrack_0123456789abcd.png.n", "cont_0123456789ab.mp4",
                 "pose_reference.png", "studio_p_xyz.png", "mine.wav"]
        for n in names:
            open(os.path.join(C.INP, n), "w").close()
        os.makedirs(os.path.join(C.INP, "up_0123456789ab.dir"))                 # a folder with a helper name is not a file
        got = sorted(os.path.basename(p) for p in drafts.studio_input_files())
        self.assertEqual(got, sorted(names[:5]))


class TestGc(DraftsCase):
    def test_runs_cleanup_and_prunes_origins(self):
        with mock.patch("trash.repair") as repair, mock.patch("cleanup.plan", return_value=["e"]) as plan, \
                mock.patch("cleanup.execute", return_value=2), mock.patch("lineage.prune_origins") as prune, \
                mock.patch("trash.holds", return_value=False), mock.patch.object(drafts, "log") as log:
            drafts.gc()
        repair.assert_called_once()
        self.assertEqual(plan.call_args.kwargs["rules"], ("uploads", "input", "trash"))
        log.assert_called_once_with("cleanup: 2 unused media files removed")
        keep = prune.call_args.args[0]
        os.makedirs(drafts.IMG)
        open(os.path.join(drafts.IMG, "u_1.png"), "w").close()
        self.assertTrue(keep("u_1.png"))
        self.assertFalse(keep("gone.png"))
        self.assertFalse(keep("sub/u_1.png"))

    def test_nothing_removed_logs_nothing_and_errors_are_logged(self):
        with mock.patch("trash.repair"), mock.patch("cleanup.plan", return_value=[]), \
                mock.patch("cleanup.execute", return_value=0), mock.patch("lineage.prune_origins"), \
                mock.patch.object(drafts, "log") as log:
            drafts.gc()
        log.assert_not_called()
        with mock.patch("trash.repair", side_effect=RuntimeError("boom")), mock.patch.object(drafts, "log") as log:
            drafts.gc()
        log.assert_called_once_with("cleanup failed: boom")


class TestAudio(DraftsCase):
    def wav_url(self, mime="audio/wav"):
        return "data:%s;base64,%s" % (mime, base64.b64encode(wav_bytes()).decode())

    def test_upload_real_wav(self):
        r = drafts.save_audio_upload("song.wav", self.wav_url())
        self.assertTrue(r["file"].startswith("a_") and r["file"].endswith(".wav"))
        self.assertAlmostEqual(r["duration"], 0.5, places=2)
        self.assertEqual((r["sample_rate"], r["channels"], r["name"]), (8000, 1, "song.wav"))
        self.assertEqual(drafts.audio_info(r["file"])["sample_rate"], 8000)

    def test_extension_from_name_when_mime_is_unknown(self):
        r = drafts.save_audio_upload("song.wav", self.wav_url("application/octet-stream"))
        self.assertTrue(r["file"].endswith(".wav"))

    def test_rejected_uploads(self):
        for name, url in (("a.txt", "data:application/octet-stream;base64,AAAA"), ("a.wav", ""), ("a.wav", "data:text/plain;base64,AA")):
            with self.assertRaises(C.Msg):
                drafts.save_audio_upload(name, url)
        big = "data:audio/wav;base64," + base64.b64encode(b"\0" * (100 * 2 ** 20 + 1)).decode()
        with self.assertRaises(C.Msg) as cm:
            drafts.save_audio_upload("a.wav", big)
        self.assertEqual(cm.exception.key, "err.audio_size")

    def test_unreadable_audio_is_removed_again(self):
        url = "data:audio/mpeg;base64," + base64.b64encode(b"definitely not audio").decode()
        with mock.patch.object(drafts, "_probe_audio", side_effect=ValueError("no")):
            with self.assertRaises(C.Msg) as cm:
                drafts.save_audio_upload("x.mp3", url)
        self.assertEqual(cm.exception.key, "err.audio_type")
        self.assertEqual(os.listdir(drafts.AUD), [])

    def test_probe_falls_back_to_ffprobe(self):
        out = json.dumps({"streams": [{"sample_rate": "44100", "channels": 2}], "format": {"duration": "3.25"}})
        with mock.patch.dict(sys.modules, {"av": None}), mock.patch.object(drafts.subprocess, "check_output", return_value=out):
            self.assertEqual(drafts._probe_audio("x.wav"), {"duration": 3.25, "sample_rate": 44100, "channels": 2})
        with mock.patch.dict(sys.modules, {"av": None}), mock.patch.object(drafts.subprocess, "check_output", return_value="{}"):
            self.assertEqual(drafts._probe_audio("x.wav"), {"duration": 0.0, "sample_rate": 48000, "channels": 2})

    def test_probe_with_fake_av(self):
        class St:
            sample_rate, channels, duration, time_base = 16000, 2, None, None

        class Frame:
            samples = 8000

        class Cont:
            def __init__(self, audio):
                self.streams = type("S", (), {"audio": audio})()
                self.duration = None

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def decode(self, audio=0):
                return [Frame(), Frame()]

        fake = type("AV", (), {"time_base": 1000000})
        fake.open = staticmethod(lambda p: Cont([St()]))
        with mock.patch.dict(sys.modules, {"av": fake}):
            self.assertEqual(drafts._probe_audio("x"), {"duration": 1.0, "sample_rate": 16000, "channels": 2})
        fake.open = staticmethod(lambda p: Cont([]))                          # no audio stream: ffprobe decides
        with mock.patch.dict(sys.modules, {"av": fake}), \
                mock.patch.object(drafts.subprocess, "check_output", side_effect=subprocess.CalledProcessError(1, "ffprobe")):
            with self.assertRaises(subprocess.CalledProcessError):
                drafts._probe_audio("x")

    def test_audio_path(self):
        with self.assertRaises(C.Msg) as cm:
            drafts.audio_path("x.exe")
        self.assertEqual(cm.exception.key, "err.bad_audio")
        with self.assertRaises(C.Msg) as cm:
            drafts.audio_path("gone.wav")
        self.assertEqual(cm.exception.key, "err.audio_missing")

    def test_prepare_audio(self):
        src = drafts.save_audio_upload("s.wav", self.wav_url())["file"]

        def fake_run(cmd, **kw):
            open(cmd[-1], "wb").close()
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(drafts.subprocess, "run", side_effect=fake_run) as run, \
                mock.patch.object(C, "find_bin", return_value="ffmpeg"):
            out = drafts.prepare_audio(src, -3, 0)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[cmd.index("-ss") + 1], "0.0000")            # negative start clamps to 0
            self.assertEqual(cmd[cmd.index("-t") + 1], "0.1000")             # minimum length
            self.assertEqual(drafts.prepare_audio(src, -3, 0), out)          # cached: ffmpeg runs once
            self.assertEqual(run.call_count, 1)
        self.assertRegex(out, r"^a2v_[0-9a-f]{12}\.wav$")

    def test_prepare_audio_failure(self):
        src = drafts.save_audio_upload("s.wav", self.wav_url())["file"]
        with mock.patch.object(drafts.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "bad input")), \
                mock.patch.object(C, "find_bin", return_value="ffmpeg"), mock.patch.object(C, "touch"):
            with self.assertRaises(C.Msg) as cm:
                drafts.prepare_audio(src, 0, 1)
        self.assertEqual(cm.exception.key, "err.audio_trim")


if __name__ == "__main__":
    unittest.main()
