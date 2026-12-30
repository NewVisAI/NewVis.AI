import os
import unittest

import inference_config
from fall_detector import (
    check_fall,
    is_currently_fallen,
    reset_fall_state,
    stillness_status,
)


def _standing_bbox(x_offset=0, y=100):
    # w=50, h=150 -> aspect ratio 0.33 (upright)
    return (100 + x_offset, y, 150 + x_offset, y + 150)


def _fallen_bbox(y=300, x_offset=0):
    # w=150, h=50 -> aspect ratio 3.0 (horizontal), centroid far below standing
    return (80 + x_offset, y, 230 + x_offset, y + 50)


def _sitting_bbox(x_offset=0, y=200):
    # w=80, h=100 -> aspect ratio 0.8 (borderline; a sitting person is not "clearly upright")
    return (100 + x_offset, y, 180 + x_offset, y + 100)


class FallDetectorTests(unittest.TestCase):
    def setUp(self):
        reset_fall_state()
        # Force POSE_VERIFY off for the bbox-only tests so pose_verify.verify_fall
        # is never invoked (there's no real model available in this environment).
        os.environ["POSE_VERIFY"] = "0"
        inference_config.reload()

    def tearDown(self):
        os.environ.pop("POSE_VERIFY", None)
        inference_config.reload()
        reset_fall_state()

    def test_normal_standing_and_walking_does_not_trigger(self):
        track_key = (1, 101)
        video_time = 0.0

        for i in range(10):
            details = check_fall(
                track_key=track_key,
                global_id=1,
                bbox=_standing_bbox(x_offset=i * 5),
                video_time=video_time,
            )
            self.assertIsNone(details)
            self.assertFalse(is_currently_fallen(global_id=1, video_time=video_time))
            video_time += 0.04

    def test_rapid_fall_triggers_fall_detected(self):
        track_key = (1, 102)
        video_time = 0.0

        # Standing phase
        for _ in range(4):
            self.assertIsNone(check_fall(track_key, 2, _standing_bbox(), video_time))
            video_time += 0.04

        # Sudden fall: box flips horizontal and centroid drops well below
        details = None
        for _ in range(6):
            result = check_fall(track_key, 2, _fallen_bbox(), video_time)
            if result:
                details = result
            video_time += 0.04

        self.assertIsNotNone(details, "Fall was not detected after standing→fallen transition")
        self.assertGreater(details["vertical_drop_ratio"], 0.5)
        self.assertIn(details["confidence_class"], ("medium", "high"))
        self.assertTrue(is_currently_fallen(global_id=2, video_time=video_time))

    def test_cooldown_suppresses_immediate_retrigger(self):
        track_key = (1, 103)
        video_time = 0.0

        for _ in range(4):
            check_fall(track_key, 3, _standing_bbox(), video_time)
            video_time += 0.04

        detections = 0
        for _ in range(20):
            if check_fall(track_key, 3, _fallen_bbox(), video_time):
                detections += 1
            video_time += 0.04

        self.assertEqual(detections, 1, "Sustained lying bboxes should alert only once within cooldown")

    def test_already_lying_person_does_not_trigger(self):
        # No standing→fallen transition: person enters the frame horizontal.
        track_key = (1, 104)
        video_time = 0.0

        for _ in range(10):
            self.assertIsNone(check_fall(track_key, 4, _fallen_bbox(), video_time))
            video_time += 0.04

    def test_sitting_person_bbox_flicker_does_not_trigger(self):
        # A sitting person whose bbox momentarily narrows (borderline aspect ratio)
        # must NOT satisfy the was-standing gate. The tightened check requires a
        # MAJORITY of the pre-transition samples to be clearly upright, not just one.
        track_key = (1, 106)
        video_time = 0.0

        # Feed mostly-sitting frames with a single narrow frame in the middle.
        boxes = [
            _sitting_bbox(),
            _sitting_bbox(x_offset=2),
            _standing_bbox(),           # one lone upright sample
            _sitting_bbox(x_offset=-1),
        ]
        for b in boxes:
            self.assertIsNone(check_fall(track_key, 6, b, video_time))
            video_time += 0.04

        # Now flip horizontal. Old logic (earliest-only) could have fired; new
        # majority-gate must not.
        details = None
        for _ in range(6):
            r = check_fall(track_key, 6, _fallen_bbox(), video_time)
            if r:
                details = r
            video_time += 0.04

        self.assertIsNone(details, "Sitting → fallen without a clearly-standing majority must not fire")

    def test_reset_clears_history(self):
        track_key = (1, 105)
        check_fall(track_key, 5, _standing_bbox(), 0.0)
        reset_fall_state()
        self.assertFalse(is_currently_fallen(5, 0.0))


class StillnessConfirmationTests(unittest.TestCase):
    """Post-fall stillness augments the alert: still = confirmed high, moved = low."""

    def setUp(self):
        reset_fall_state()
        os.environ["POSE_VERIFY"] = "0"
        inference_config.reload()

    def tearDown(self):
        os.environ.pop("POSE_VERIFY", None)
        inference_config.reload()
        reset_fall_state()

    def _drive_fall(self, gid=301):
        track_key = (1, gid)
        t = 0.0
        for _ in range(4):
            check_fall(track_key, gid, _standing_bbox(), t)
            t += 0.04
        for _ in range(6):
            check_fall(track_key, gid, _fallen_bbox(), t)
            t += 0.04
        return track_key, gid, t

    def test_stillness_pending_returns_none_before_window(self):
        _, gid, t = self._drive_fall(301)
        # Immediately after: window hasn't elapsed, so result is None.
        self.assertIsNone(stillness_status(gid, t + 0.5))

    def test_stillness_confirmed_when_person_stays_down(self):
        track_key, gid, t = self._drive_fall(302)
        # Continue feeding roughly the same fallen bbox for 4 seconds > window (3s default).
        for _ in range(30):
            check_fall(track_key, gid, _fallen_bbox(), t)
            t += 0.15
        status = stillness_status(gid, t)
        self.assertIsNotNone(status)
        self.assertTrue(status["stillness_confirmed"])
        self.assertEqual(status["confidence_class"], "high")

    def test_stillness_refuted_when_person_gets_up(self):
        track_key, gid, t = self._drive_fall(303)
        # Person walks away quickly — centroid moves several body-heights.
        for step in range(30):
            # y jumps back up by 250 pixels (way more than a body-height allowance)
            bbox = _standing_bbox(x_offset=step * 20, y=80)
            check_fall(track_key, gid, bbox, t)
            t += 0.15
        status = stillness_status(gid, t)
        self.assertIsNotNone(status)
        self.assertFalse(status["stillness_confirmed"])
        self.assertEqual(status["confidence_class"], "low")



def _in_place_fall_boxes(hz, fall_s=0.8, H=200.0, floor=400.0):
    """Physically realistic sideways fall: feet stay on the floor line, the box
    collapses from 60x200 (upright) to 190x55 (lying). 3 s standing first."""
    out = []
    for i in range(int(6 * hz)):
        t = i / hz
        p = 0.0 if t < 3.0 else min(1.0, (t - 3.0) / fall_s)
        h = H + (55.0 - H) * p
        w = 60.0 + (190.0 - 60.0) * p
        out.append((t, (100, floor - h, 100 + w, floor)))
    return out


class FallDetectorV2Tests(unittest.TestCase):
    """FALL_DETECTOR=v2: time-based window + height collapse + head drop."""

    def setUp(self):
        reset_fall_state()
        os.environ["POSE_VERIFY"] = "0"
        inference_config.reload()

    def tearDown(self):
        os.environ.pop("POSE_VERIFY", None)
        os.environ.pop("FALL_DETECTOR", None)
        inference_config.reload()
        reset_fall_state()

    def _count(self, mode, boxes):
        os.environ["FALL_DETECTOR"] = mode
        inference_config.reload()
        reset_fall_state()
        return sum(1 for t, b in boxes if check_fall((9, 1), 9, b, t))

    def test_v1_misses_in_place_fall_documents_the_bug(self):
        # Centroid of an in-place fall drops (H - h_lying)/2 < H/2, so v1 can't fire.
        self.assertEqual(self._count("v1", _in_place_fall_boxes(15)), 0)

    def test_v2_detects_in_place_fall_once_at_any_sample_rate(self):
        for hz in (5, 10, 15, 30):
            with self.subTest(hz=hz):
                self.assertEqual(self._count("v2", _in_place_fall_boxes(hz)), 1)

    def test_v2_sitting_down_does_not_trigger(self):
        boxes = []
        for i in range(90):
            t = i / 15
            p = 0.0 if t < 3.0 else min(1.0, (t - 3.0) / 1.0)
            h = 200 - 70 * p      # 200 -> 130 tall
            w = 60 + 40 * p       # 60 -> 100 wide (ratio 0.77, never horizontal)
            boxes.append((t, (100, 400 - h, 100 + w, 400)))
        self.assertEqual(self._count("v2", boxes), 0)

    def test_v2_slow_deliberate_lie_down_does_not_trigger(self):
        boxes = []
        for i in range(150):
            t = i / 15
            p = 0.0 if t < 3.0 else min(1.0, (t - 3.0) / 4.0)   # 4 s to lie down
            h = 200 - 145 * p
            w = 60 + 130 * p
            boxes.append((t, (100, 400 - h, 100 + w, 400)))
        self.assertEqual(self._count("v2", boxes), 0)

    def test_v2_survives_tracker_id_switch_mid_fall(self):
        # Seen on UR Fall fall-01: ByteTrack drops the track as the box turns
        # horizontal and re-spawns a new track id; Re-ID keeps the same GID.
        os.environ["FALL_DETECTOR"] = "v2"
        inference_config.reload()
        reset_fall_state()
        hits = 0
        for t, b in _in_place_fall_boxes(15):
            track_id = 1 if t < 3.4 else 2
            if check_fall((9, track_id), 11, b, t):
                hits += 1
        self.assertEqual(hits, 1)

    def test_v2_details_report_detector_and_ratios(self):
        os.environ["FALL_DETECTOR"] = "v2"
        inference_config.reload()
        reset_fall_state()
        hits = [r for t, b in _in_place_fall_boxes(15) if (r := check_fall((9, 2), 10, b, t))]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["detector"], "v2")
        self.assertLessEqual(hits[0]["height_ratio"], 0.6)
        self.assertGreaterEqual(hits[0]["top_drop_ratio"], 0.3)


if __name__ == "__main__":
    unittest.main()


class FallDetectorV3Tests(unittest.TestCase):
    """FALL_DETECTOR=v3: v2 + pose-confirmed collapse + bottom-edge exit."""

    FRAME_H = 240

    def setUp(self):
        os.environ["FALL_DETECTOR"] = "v3"
        os.environ["FALL_V3_POSE"] = "1"   # the pose path is opt-in; these tests cover it
        os.environ["POSE_VERIFY"] = "0"
        inference_config.reload()
        reset_fall_state()
        import numpy as np
        self.frame = np.zeros((self.FRAME_H, 320, 3), dtype=np.uint8)

    def tearDown(self):
        os.environ.pop("FALL_DETECTOR", None)
        os.environ.pop("FALL_V3_POSE", None)
        os.environ.pop("POSE_VERIFY", None)
        inference_config.reload()
        reset_fall_state()

    def test_pose_path_is_off_by_default(self):
        os.environ.pop("FALL_V3_POSE")
        inference_config.reload()
        fired, calls = self._run(self._seated_fall(), pose_conf=0.9)
        self.assertEqual((fired, calls), ([], []))

    def test_slow_controlled_descent_to_bottom_edge_is_not_a_fall(self):
        # adl-32: deliberately getting down to the floor reaches the edge in ~0.8 s.
        boxes = []
        for i in range(60):
            t = i / 15
            p = 0.0 if t < 1.0 else min(1.0, (t - 1.0) / 0.9)
            boxes.append((t, (100, int(80 + 75 * p), int(140 + 20 * p), int(min(239, 200 + 45 * p)))))
        fired, _ = self._run(boxes)
        self.assertEqual(fired, [])

    def _run(self, boxes, pose_conf=0.0):
        import pose_verify
        orig = pose_verify.verify_fall
        calls = []

        def fake(frame, bbox, thresh=None):
            calls.append(bbox)
            return {"pose_verified": pose_conf >= (thresh or 0.5), "pose_confidence": pose_conf, "pose_reason": "test"}
        pose_verify.verify_fall = fake
        try:
            fired = [d for t, b in boxes if (d := check_fall((3, 1), 5, b, t, frame=self.frame))]
        finally:
            pose_verify.verify_fall = orig
        return fired, calls

    @staticmethod
    def _toward_camera(hz=15):
        # UR Fall fall-19: standing h~120 with feet near the bottom; falls forward, the
        # head drops ~70 px in 0.4 s and the box bottom hits the frame edge. The box
        # never turns horizontal (w/h ~0.9), so v2 can't fire.
        out = []
        for i in range(int(3 * hz)):
            t = i / hz
            p = 0.0 if t < 1.2 else min(1.0, (t - 1.2) / 0.5)
            top = 80 + 90 * p
            bot = 200 + 40 * p
            w = 40 + 25 * p
            out.append((t, (100, int(top), int(100 + w), int(min(bot, 239)))))
        return out

    @staticmethod
    def _seated_fall(hz=15):
        # UR Fall fall-14: seated (h 140, ratio ~0.6, NOT upright), falls off the chair.
        out = []
        for i in range(int(4 * hz)):
            t = i / hz
            p = 0.0 if t < 1.5 else min(1.0, (t - 1.5) / 0.6)
            h = 140 - 60 * p      # forward onto hands and knees: 140 -> 80 tall
            w = 85 + 5 * p        # ratio ends ~1.1, never "horizontal" (> 1.2) for v2
            out.append((t, (100, int(220 - h), int(100 + w), 220)))
        return out

    def test_bottom_exit_fall_detected_once_where_v2_misses(self):
        fired, _ = self._run(self._toward_camera())
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["fired_by"], "v3_bottom_exit")
        os.environ["FALL_DETECTOR"] = "v2"
        inference_config.reload()
        reset_fall_state()
        self.assertEqual(sum(1 for t, b in self._toward_camera() if check_fall((3, 1), 5, b, t, frame=self.frame)), 0)

    def test_walking_toward_camera_off_the_bottom_is_not_a_fall(self):
        # Person grows as they approach (top moves UP) and leaves through the bottom.
        boxes = [(i / 15, (100, int(80 - 2 * i), 140 + i, min(239, 200 + 2 * i))) for i in range(40)]
        fired, _ = self._run(boxes)
        self.assertEqual(fired, [])

    def test_slow_crouch_at_bottom_edge_is_not_a_fall(self):
        boxes = []
        for i in range(75):
            t = i / 15
            p = 0.0 if t < 1.0 else min(1.0, (t - 1.0) / 1.5)    # 1.5 s crouch
            boxes.append((t, (100, int(110 + 70 * p), 140, 239)))
        fired, _ = self._run(boxes, pose_conf=0.0)
        self.assertEqual(fired, [])

    def test_seated_fall_needs_pose_confirmation(self):
        fired, calls = self._run(self._seated_fall(), pose_conf=0.9)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["fired_by"], "v3_pose")
        self.assertLessEqual(len(calls), 10, "pose runs only on a candidate, bounded")
        reset_fall_state()
        fired, _ = self._run(self._seated_fall(), pose_conf=0.2)   # torso upright -> no fall
        self.assertEqual(fired, [])

    def test_sitting_down_is_rejected_by_upright_pose_at_bounded_cost(self):
        # Box geometry can't separate a 1 s sit-down from a fall off a chair (both
        # shrink to ~65% in ~0.6 s), so pose decides; its cost per event is capped.
        boxes = []
        for i in range(90):
            t = i / 15
            p = 0.0 if t < 3.0 else min(1.0, (t - 3.0) / 1.0)
            h = 200 - 70 * p
            boxes.append((t, (100, int(400 - h), int(160 + 40 * p), 400)))
        fired, calls = self._run(boxes, pose_conf=0.1)
        self.assertEqual(fired, [])
        self.assertLessEqual(len(calls), 10)

    def test_v2_falls_still_fire_under_v3(self):
        fired, _ = self._run(_in_place_fall_boxes(15))
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["fired_by"], "v2")
