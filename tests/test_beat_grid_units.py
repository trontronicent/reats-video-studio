"""beat_grid helpers on hand-made inputs: the tempo hint, repairing close beats, the on-beat phase check, the decision
for one constant grid, and re-analysing a stretch with locked anchors. test_beat_grid.py covers whole songs."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import beat_grid as BG  # noqa: E402

FR = BG.SR / BG.HOP


def onset_track(secs, beat_times, width=5):
    """an onset envelope with a short bump at every time in beat_times (seconds)"""
    on = np.zeros(int(secs * FR))
    for t in beat_times:
        i = int(round(t * FR))
        if 0 <= i < len(on):
            on[i] = 1.0
    return np.convolve(on, np.hanning(width), mode="same")


def grid(*pairs):
    return {"anchors": [{"beat": b, "t": t, "lock": False} for b, t in pairs], "meter": [{"beat": 0, "num": 4}]}


class TempoHint(unittest.TestCase):
    def setUp(self):
        # half time for the first 30 s, full time (124 BPM) after: the tracker could read either octave
        p = 60.0 / 124.0
        ts, t = [], 0.0
        while t < 60:
            ts.append(t)
            t += 2 * p if t < 30 else p
        self.on = onset_track(60, ts)

    def bpms(self, hint):
        _, per = BG.tempo_curve(self.on, FR, hint_bpm=hint)
        return 60 * FR / np.array(per)

    def test_hint_picks_the_octave_for_the_whole_song(self):
        for hint, want in ((62.0, 62.0), (124.0, 124.0)):
            b = self.bpms(hint)
            self.assertLess(float(np.max(np.abs(b - want))), 1.0, (hint, b))

    def test_hint_outside_the_range_is_ignored(self):
        np.testing.assert_allclose(self.bpms(500.0), self.bpms(None))


class Repair(unittest.TestCase):
    period = staticmethod(lambda x: 10.0)

    def test_close_beats_keep_the_stronger_one(self):
        on = np.zeros(200)
        on[50], on[54] = 0.2, 1.0                   # 54 is 0.4 periods after 50 and stronger: it replaces 50
        out = BG.repair(np.array([40.0, 50.0, 54.0, 64.0]), self.period, on)
        self.assertEqual(list(out), [40.0, 54.0, 64.0])

    def test_close_beats_keep_the_first_without_onsets(self):
        out = BG.repair(np.array([40.0, 50.0, 54.0, 64.0]), self.period)
        self.assertEqual(list(out), [40.0, 50.0, 64.0])

    def test_gaps_get_beats_inserted(self):
        out = BG.repair(np.array([0.0, 10.0, 40.0]), self.period)
        np.testing.assert_allclose(out, [0.0, 10.0, 20.0, 30.0, 40.0])


class PreferOnbeat(unittest.TestCase):
    spb, ph = 0.5, 1.0

    def test_moves_to_the_half_beat_when_the_hits_are_there(self):
        on = onset_track(20, [self.ph + (k + 0.5) * self.spb for k in range(36)])
        self.assertAlmostEqual(BG._prefer_onbeat(None, BG.SR, self.ph, self.spb, 1.0, 18.0, on), self.ph + 0.25)

    def test_stays_when_the_hits_are_on_the_beat(self):
        on = onset_track(20, [self.ph + k * self.spb for k in range(36)])
        self.assertEqual(BG._prefer_onbeat(None, BG.SR, self.ph, self.spb, 1.0, 18.0, on), self.ph)

    def test_too_short_a_stretch_changes_nothing(self):
        on = onset_track(20, [self.ph + (k + 0.5) * self.spb for k in range(36)])
        self.assertEqual(BG._prefer_onbeat(None, BG.SR, self.ph, self.spb, 1.0, 2.0, on), self.ph)

    def test_computes_the_onsets_itself_when_not_given(self):
        y = np.zeros(BG.SR * 4, np.float32)
        self.assertEqual(BG._prefer_onbeat(y, BG.SR, self.ph, self.spb, 0.5, 3.5), self.ph)


class UseConstant(unittest.TestCase):
    spb, ph = 0.5, 0.0

    def regular(self, n=64):
        return self.ph + self.spb * np.arange(n, dtype=float)

    def test_clear_share_wins(self):
        t = self.regular()
        g = grid((0, 0.0), (63, 31.5))
        self.assertTrue(BG._use_constant(g, t, np.ones(len(t), bool), self.spb, self.ph, 0.95))

    def test_low_share_loses(self):
        t = self.regular()
        self.assertFalse(BG._use_constant(grid((0, 0.0), (63, 31.5)), t, np.ones(len(t), bool), self.spb, self.ph, 0.7))

    def test_steady_intervals_with_off_beat_slips_win(self):
        t = self.regular()
        t[20:26] += self.spb / 2                    # a breakdown where the tracker locked to the off-beat
        g = grid((0, 0.0), (20, 10.0), (40, 20.0))
        self.assertTrue(BG._use_constant(g, t, np.ones(len(t), bool), self.spb, self.ph, 0.8))

    def test_sections_agreeing_with_the_tempo_win(self):
        rng = np.random.default_rng(3)
        t = np.cumsum(self.spb * (1 + rng.uniform(-0.2, 0.2, 64)))      # ragged intervals: no steady-tempo proof
        g = grid((0, 0.0), (21, 10.5), (42, 21.2), (63, 31.6))          # but every section runs at about 120 BPM
        self.assertTrue(BG._use_constant(g, t, np.ones(len(t), bool), self.spb, self.ph, 0.85))

    def test_a_real_tempo_step_loses(self):
        rng = np.random.default_rng(3)
        t = np.cumsum(self.spb * (1 + rng.uniform(-0.2, 0.2, 64)))
        g = grid((0, 0.0), (32, 16.0), (63, 28.4))                       # second half is 20 % faster
        self.assertFalse(BG._use_constant(g, t, np.ones(len(t), bool), self.spb, self.ph, 0.85))


class Helpers(unittest.TestCase):
    def test_one_anchor_grids_use_their_bpm(self):
        g = {"anchors": [{"beat": 4, "t": 2.0}], "bpm": 120}
        self.assertEqual(BG.section_spb(g), 0.5)
        self.assertEqual(BG.time_of(g, 8), 4.0)
        self.assertEqual(BG.beat_of(g, 4.0), 8.0)
        self.assertEqual(BG.mean_bpm(g), 120.0)
        self.assertEqual(BG.section_spb({"anchors": [{"beat": 0, "t": 0}]}), 0.5)      # no bpm: 120

    def test_empty_grids_answer_none(self):
        self.assertIsNone(BG.time_of({"anchors": []}, 3))
        self.assertIsNone(BG.beat_of({"anchors": []}, 3.0))
        self.assertIsNone(BG.mean_bpm({"anchors": []}))

    def test_beat_of_walks_through_sections(self):
        g = grid((0, 0.0), (8, 4.0), (16, 6.0))
        self.assertEqual(BG.beat_of(g, 5.0), 12.0)


class StretchWithLockedAnchors(unittest.TestCase):
    def test_redoing_a_stretch_keeps_the_locked_tempo(self):
        from test_beat_grid import render                       # the drum-ish test song of the song-level tests
        truth = list(np.arange(0.5, 30.5, 0.5))
        y = render(truth, 31.0)
        old = {"anchors": [{"beat": 0, "t": 0.5, "lock": True}, {"beat": 40, "t": 20.5, "lock": False},
                           {"beat": 56, "t": 28.5, "lock": True}], "meter": [{"beat": 0, "num": 4}]}
        g = BG.analyze(y, BG.SR, old=old, t0=8.0, t1=16.0)
        self.assertIsNotNone(g)
        self.assertNotIn("warn", g)
        self.assertAlmostEqual(BG.mean_bpm(g), 120.0, delta=0.5)
        locked = [a for a in g["anchors"] if a["lock"]]
        self.assertEqual([a["beat"] for a in locked], [0, 56])


if __name__ == "__main__":
    unittest.main()
