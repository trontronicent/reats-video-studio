"""Unit tests for Audio-to-Video (a2v) backend: audio upload/probe/trim, normalize, and ComfyUI graph building."""
import base64
import io
import os
import sys
import unittest
import wave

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

        # Clean up test artifacts
        for p in (os.path.join(drafts.AUD, info["file"]), out_path):
            if os.path.isfile(p):
                os.remove(p)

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


if __name__ == "__main__":
    unittest.main()
