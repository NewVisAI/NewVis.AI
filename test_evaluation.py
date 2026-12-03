"""Evaluation scorer is checked against hand-computed answers: the scorer must be right before any
accuracy number it produces is trusted. Metric tests ported from police-investigation-platform."""

import csv
import os
import tempfile
import unittest

from evaluation.metrics import Breakdown, Counts, iou, match_events, match_frame, reid_metrics, temporal_iou, wilson
from evaluation.score_events import load_ground_truth, load_predictions_csv, score


class MetricsTest(unittest.TestCase):
    def test_counts_precision_recall_f1(self):
        c = Counts(tp=8, fp=2, fn=4)
        self.assertEqual(c.precision, 0.8)
        self.assertAlmostEqual(c.recall, 8 / 12)
        self.assertAlmostEqual(c.f1, 2 * 0.8 * (8 / 12) / (0.8 + 8 / 12))
        self.assertIsNone(Counts().precision)  # undefined, not 0 or 1
        self.assertIsNone(Counts().recall)
        lo, hi = wilson(8, 10)
        self.assertTrue(lo < 0.8 < hi and 0.44 < lo < 0.5)  # small n -> wide interval

    def test_detection_matching_one_to_one_and_ignore_regions(self):
        gt = [[0, 0, 10, 10], [20, 20, 30, 30]]
        pred = [([0, 0, 10, 10], 0.9), ([1, 1, 10, 10], 0.8), ([50, 50, 60, 60], 0.7), ([100, 0, 110, 10], 0.6)]
        c = match_frame(gt, pred, 0.5, ignore=[[95, 0, 120, 20]])
        self.assertEqual((c.tp, c.fp, c.fn), (1, 2, 1))
        self.assertAlmostEqual(iou([0, 0, 10, 10], [5, 0, 15, 10]), 1 / 3)

    def test_event_matching_temporal(self):
        c = match_events([(10.0, 14.0), (100.0, 103.0)], [(11.0, 12.0), (11.5, 13.0), (200.0, 201.0)])
        self.assertEqual((c.tp, c.fp, c.fn), (1, 2, 1))  # repeat alert on one incident is an FP
        self.assertEqual(temporal_iou((0, 10), (5, 15)), 5 / 15)

    def test_reid_cmc_map_and_thresholds(self):
        q = [{"query_identity": "A", "ranked_identities": ["B", "A", "A"], "scores": [0.9, 0.8, 0.4], "gallery_positives": 2},
             {"query_identity": "C", "ranked_identities": ["C", "B"], "scores": [0.95, 0.3], "gallery_positives": 1},
             {"query_identity": "D", "ranked_identities": ["B"], "scores": [0.7], "gallery_positives": 0}]
        m = reid_metrics(q)
        self.assertEqual(m["queries_with_positives"], 2)
        self.assertEqual((m["rank1"], m["rank5"]), (0.5, 1.0))
        self.assertAlmostEqual(m["mAP"], 0.7917, places=4)
        t = m["at_threshold"]["0.7"]
        self.assertEqual((t["tp"], t["fp"], t["fn"]), (2, 2, 1))

    def test_breakdown_per_camera_and_overall(self):
        bd = Breakdown()
        bd.add("detection", "person", "cam1", Counts(5, 1, 2))
        bd.add("detection", "person", "cam2", Counts(3, 3, 0))
        rows = {(r["label"], r["camera"]): r for r in bd.report()}
        self.assertEqual(rows[("person", "cam1")]["tp"], 5)
        self.assertEqual(rows[("person", "*")]["tp"], 8)
        self.assertEqual(rows[("*", "*")]["fp"], 4)
        self.assertEqual(rows[("person", "cam2")]["precision"], 0.5)


class ScoreEventsTest(unittest.TestCase):
    def _csv(self, rows, header):
        fh = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, newline="", encoding="utf-8")
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
        fh.close()
        self.addCleanup(os.remove, fh.name)
        return fh.name

    def test_scores_and_gate(self):
        gt = self._csv([
            ["fall_a.mp4", "fall", 10, 14, 60, "gym"],
            ["fall_a.mp4", "fall", 40, 42, "", "gym"],
            ["normal.mp4", "", "", "", 7200, "corridor"],   # 2 h of normal footage
        ], ["video", "event_type", "start_s", "end_s", "duration_s", "camera"])
        pred = self._csv([
            ["fall_a.mp4", "fall_detected", 11, ""],          # hit (alert_type is mapped to 'fall')
            ["fall_a.mp4", "fall", 12, ""],                    # duplicate of the same fall -> FP
            ["normal.mp4", "fall", 500, ""],                   # false alarm on normal footage
            ["normal.mp4", "fall", 900, ""],                   # false alarm on normal footage
            ["other.mp4", "fall", 1, ""],                      # unlabelled video -> ignored
        ], ["video", "event_type", "start_s", "end_s"])
        events, videos = load_ground_truth(gt)
        r = score(events, videos, load_predictions_csv(pred))
        fall = r["event_types"]["fall"]
        e = fall["event_level"]
        self.assertEqual((e["tp"], e["fp"], e["fn"]), (1, 3, 1))
        self.assertEqual(fall["clip_level"]["tp"], 1)
        self.assertEqual(fall["clip_level"]["fp"], 1)
        # 2 false alarms in 2 h of negative footage -> 1/h -> 24 per camera-day
        self.assertEqual(fall["false_alarms_per_hour"], 1.0)
        self.assertEqual(fall["false_alarms_per_camera_day"], 24.0)
        self.assertEqual(r["unlabelled_prediction_videos"], ["other.mp4"])
        # 2 labelled falls is far below the 30-event minimum: never "pass" on thin data
        self.assertEqual(fall["gate"]["status"], "insufficient_data")

    def test_missing_duration_is_an_error(self):
        gt = self._csv([["a.mp4", "fall", 1, 2, ""]], ["video", "event_type", "start_s", "end_s", "duration_s"])
        with self.assertRaises(ValueError):
            load_ground_truth(gt)


if __name__ == "__main__":
    unittest.main()
