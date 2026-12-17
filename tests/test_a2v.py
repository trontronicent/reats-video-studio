"""Unit tests for Audio-to-Video (a2v) backend: audio upload/probe/trim, normalize, and ComfyUI graph building."""
import base64
import io
import os
import shutil
import sys
import tempfile
import unittest
import wave
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C
import create
import drafts


def _make_wav_data_url(duration_s=2.0, sr=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * int(duration_s * sr))
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class TestAudioToVideo(unittest.TestCase):
    def setUp(self):
        # uploads and trimmed audio go to temporary folders, never into the real drafts/ or ComfyUI/input
        td = tempfile.mkdtemp(prefix="vs_a2v_")
        self.addCleanup(shutil.rmtree, td, ignore_errors=True)
        for obj, attr, sub in ((C, "INP", "input"), (C, "OUT", "output"), (drafts, "AUD", "audio")):
            os.makedirs(os.path.join(td, sub))
            patcher = mock.patch.object(obj, attr, os.path.join(td, sub))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_upload_probe_and_trim(self):
        info = drafts.save_audio_upload("test_tone.wav", _make_wav_data_url(2.0, 24000))
        self.assertTrue(info["file"].startswith("a_") and info["file"].endswith(".wav"))
        self.assertAlmostEqual(info["duration"], 2.0, delta=0.05)
        self.assertEqual(info["sample_rate"], 24000)

        got = drafts.audio_info(info["file"])
        self.assertAlmostEqual(got["duration"], 2.0, delta=0.05)

        trimmed = drafts.prepare_audio(info["file"], 0.5, 1.0)
        self.assertTrue(trimmed.startswith("a2v_") and trimmed.endswith(".wav"))
        out_path = os.path.join(C.INP, trimmed)
        self.assertTrue(os.path.isfile(out_path))
        t_info = drafts._probe_audio(out_path)
        self.assertAlmostEqual(t_info["duration"], 1.0, delta=0.05)
        self.assertEqual(t_info["sample_rate"], 48000)
        self.assertEqual(t_info["channels"], 2)


    def test_normalize_a2v(self):
        with self.assertRaises(C.Msg):
            create.normalize({"mode": "a2v", "prompt": "singing", "audio_file": ""})

        p, _notes = create.normalize({
            "mode": "a2v",
            "prompt": "talking portrait",
            "audio_file": "a_test.wav",
            "audio": False,
            "audio_start": -1.5,
            "audio_strength": 3.5,
        })
        self.assertEqual(p["mode"], "a2v")
        self.assertTrue(p["audio"])
        self.assertEqual(p["audio_start"], 0.0)
        self.assertEqual(p["audio_strength"], 2.0)
        self.assertEqual(p["image_start"], "")

    def test_build_graph_a2v(self):
        p, _ = create.normalize({
            "mode": "a2v",
            "prompt": "singer performing on stage",
            "audio_file": "a_test.wav",
            "audio_strength": 1.5,
            "image_start": "portrait.png",
        })
        p["proc"] = {"start": "proc_portrait.png", "end": "", "kf": [], "cont": "", "audio": "a2v_test.wav"}
        graph, _lab, ids = create.build_graph(p)
        classes = [n["class_type"] for n in graph.values()]
        self.assertIn("LoadAudio", classes)
        self.assertIn("LTXVAudioVAEEncode", classes)
        self.assertIn("SolidMask", classes)
        self.assertIn("SetLatentNoiseMask", classes)
        self.assertIn("LTXVModalityGuidance", classes)
        self.assertIn("LTXVImgToVideoInplace", classes)
        self.assertIn("LTXVConcatAVLatent", classes)
        self.assertNotIn("LTXVAudioVAEDecode", classes)

        la_id = next(k for k, n in graph.items() if n["class_type"] == "LoadAudio")
        cv_node = next(n for n in graph.values() if n["class_type"] == "CreateVideo")
        self.assertEqual(cv_node["inputs"]["audio"], [la_id, 0])
        self.assertIn("save", ids)

    def test_a2v_gen_frames_ceil(self):
        # Always smallest 8n+1 covering the requested seconds
        self.assertEqual(create._a2v_gen_frames(5.0, 24), 121)
        self.assertEqual(create._a2v_gen_frames(7.680, 24), 185)
        self.assertEqual(create._a2v_gen_frames(7.500, 24), 185)
        self.assertEqual(create._a2v_gen_frames(7.800, 24), 193)
        p, _ = create.normalize({"mode": "a2v", "prompt": "dance", "audio_file": "a_test.wav", "seconds": 7.8, "fps": 24})
        self.assertEqual(p["frames"], 193)
        self.assertAlmostEqual(p["seconds"], 7.8, places=4)

    def test_trim_a2v_output_exact_duration_and_metadata(self):
        import json, subprocess, tempfile
        info = drafts.save_audio_upload("loop_src.wav", _make_wav_data_url(3.0, 48000))
        td = tempfile.mkdtemp(prefix="a2v_trim_test_")
        vid = os.path.join(td, "clip.mp4")
        try:
            # Synthesize a 49-frame (2.0417 s @ 24fps) video with ComfyUI prompt metadata tag
            subprocess.run([
                C.find_bin("ffmpeg"), "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=24",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-frames:v", "49", "-t", "2.042",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-metadata", 'prompt={"test": 1}', "-movflags", "+use_metadata_tags",
                vid,
            ], check=True, timeout=30)
            v_frames = create._trim_a2v_output(vid, info["file"], 0.25, 1.680, 24, crf=18)
            self.assertEqual(v_frames, 40)
            out = subprocess.check_output([
                C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", vid,
            ], text=True, timeout=15)
            data = json.loads(out)
            vs = next(s for s in data["streams"] if s["codec_type"] == "video")
            aus = next(s for s in data["streams"] if s["codec_type"] == "audio")
            self.assertEqual(int(vs["nb_frames"]), 40)
            self.assertEqual(vs["r_frame_rate"], "24/1")
            self.assertAlmostEqual(float(aus["duration"]), 1.680, delta=0.005)
            self.assertAlmostEqual(float(data["format"]["duration"]), 1.680, delta=0.005)
            self.assertEqual(data["format"]["tags"].get("prompt"), '{"test": 1}')
        finally:
            for p in (vid, os.path.join(drafts.AUD, info["file"])):
                if os.path.isfile(p):
                    os.remove(p)
            if os.path.isdir(td):
                os.rmdir(td)

    def test_trim_a2v_output_copies_video_without_b_frames(self):
        import json, subprocess, tempfile
        from unittest import mock
        info = drafts.save_audio_upload("loop_src.wav", _make_wav_data_url(3.0, 48000))
        td = tempfile.mkdtemp(prefix="a2v_trim_copy_test_")
        vid = os.path.join(td, "clip.mp4")
        try:
            for bf, copied in ((0, True), (3, False)):
                subprocess.run([
                    C.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x64:r=24",
                    "-frames:v", "49", "-c:v", "libx264", "-bf", str(bf), "-pix_fmt", "yuv420p", vid,
                ], check=True, timeout=30)
                with mock.patch.object(create.subprocess, "run", wraps=subprocess.run) as run:
                    self.assertEqual(create._trim_a2v_output(vid, info["file"], 0.25, 1.680, 24), 40)
                ff = next(c.args[0] for c in run.call_args_list if c.args[0][-1].endswith(".trim.mp4"))
                self.assertEqual("copy" in ff, copied)
                out = json.loads(subprocess.check_output([
                    C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-count_frames", "-show_streams", vid,
                ], text=True, timeout=15))
                vs = next(s for s in out["streams"] if s["codec_type"] == "video")
                self.assertEqual(int(vs["nb_read_frames"]), 40)
        finally:
            for p in (vid, os.path.join(drafts.AUD, info["file"])):
                if os.path.isfile(p):
                    os.remove(p)
            if os.path.isdir(td):
                os.rmdir(td)

    def test_extract_last_frame(self):
        import subprocess
        rel = "test_lf_clip.mp4"
        vid = os.path.join(C.OUT, rel)
        os.makedirs(C.OUT, exist_ok=True)
        saved_img = None
        try:
            subprocess.run([
                C.find_bin("ffmpeg"), "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=red:s=64x64:r=24",
                "-frames:v", "12", "-c:v", "libx264", "-pix_fmt", "yuv420p", vid,
            ], check=True, timeout=30)
            res = create.extract_last_frame(rel)
            self.assertTrue(res["file"].startswith("u_") and res["file"].endswith(".png"))
            self.assertEqual((res["w"], res["h"]), (64, 64))
            saved_img = os.path.join(drafts.IMG, res["file"])
            self.assertTrue(os.path.isfile(saved_img))
        finally:
            for p in (vid, saved_img):
                if p and os.path.isfile(p):
                    os.remove(p)

    def test_extract_frame_by_number(self):
        """A continuation of a trimmed timeline clip starts from the last frame the clip shows, not the file's last one."""
        import subprocess
        from PIL import Image
        rel = "test_nf_clip.mp4"
        vid = os.path.join(C.OUT, rel)
        os.makedirs(C.OUT, exist_ok=True)
        made = []
        try:
            subprocess.run([                     # brightness 20 * frame number: every frame tells which one it is
                C.find_bin("ffmpeg"), "-y", "-v", "error",
                "-f", "lavfi", "-i", "nullsrc=s=64x64:r=24,geq=lum='N*20':cb=128:cr=128",
                "-frames:v", "12", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", vid,
            ], check=True, timeout=30)
            luma = {}
            for k in (5, None, 99):
                res = create.extract_last_frame(rel, k)
                made.append(os.path.join(drafts.IMG, res["file"]))
                with Image.open(made[-1]) as im:
                    px = im.convert("L").getdata()
                    luma[k] = sum(px) / len(px)
            full = lambda k: (20 * k - 16) * 255 / 219              # limited range Y of frame k as a full range PNG
            self.assertAlmostEqual(luma[5], full(5), delta=5)
            self.assertAlmostEqual(luma[None], full(11), delta=5)
            self.assertAlmostEqual(luma[99], full(11), delta=5)      # past the end: the last frame
        finally:
            for p in [vid] + made:
                if p and os.path.isfile(p):
                    os.remove(p)


if __name__ == "__main__":
    unittest.main()
