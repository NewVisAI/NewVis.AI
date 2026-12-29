"""Regression tests for the Production-tier zone features: polygon membership, zone
entry / staying (loitering) sessions, occupancy alerts, line-crossing direction,
and the motion-gate fail-safe. These are sold as Production, so they need tests."""

import os
import tempfile
import unittest

os.environ.setdefault("SENTINEL_DB_PATH", os.path.join(tempfile.mkdtemp(), "zones_test.db"))

import event  # noqa: E402
import motion_gate  # noqa: E402
from line_counter import LineCrossingCounter, build_pixel_lines  # noqa: E402

# A pentagon-ish non-rectangular zone, so bbox-only logic would be wrong.
ZONE = {"id": 1, "name": "Corridor", "polygon": [(100, 100), (300, 100), (300, 300), (200, 380), (100, 300)],
        "x1": 100, "y1": 100, "x2": 300, "y2": 380, "max_occupancy": 2}


def _bbox_centred(cx, cy, w=40, h=100):
    return (int(cx - w / 2), int(cy - h / 2), w, h)  # x, y, w, h as update_session_event expects


class PolygonTests(unittest.TestCase):
    def test_inside_outside_and_concave_corner(self):
        self.assertTrue(event._point_in_polygon((200, 200), ZONE["polygon"]))
        self.assertFalse(event._point_in_polygon((50, 200), ZONE["polygon"]))
        # Inside the bounding box but outside the polygon (bottom-left corner cut).
        self.assertFalse(event._point_in_polygon((110, 370), ZONE["polygon"]))
        self.assertFalse(event._point_inside_zone((110, 370), ZONE))


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        event.init_db()
        from alerts import init_alerts_db
        init_alerts_db()

    def setUp(self):
        event.reset_runtime_state()
        event.sessions.clear()

    def _step(self, gid, cx, cy, t, frame):
        return event.update_session_event(track_id=gid, global_id=gid, object_type="person",
                                          bbox=_bbox_centred(cx, cy), zones=[ZONE], video_time=t,
                                          camera_id=1, video_path="test.mp4", frame_number=frame)

    def test_enter_then_staying_after_threshold(self):
        self.assertIsNone(self._step(1, 50, 200, 0.0, 0))           # outside
        self.assertEqual(self._step(1, 200, 200, 0.5, 1), "entering")
        results = [self._step(1, 205, 200, 0.5 + 0.5 * i, 1 + i) for i in range(1, 24)]
        self.assertTrue(all(r is None for r in results[:18]), results)   # inside, < 10 s
        self.assertEqual(results[-1], "staying")                       # 12 s in the zone

    def test_occupancy_alert_fires_once_and_rearms(self):
        writes = []
        orig = event._write_occupancy_alert_to_db
        event._write_occupancy_alert_to_db = lambda *a, **k: writes.append(a)
        try:
            pz = [ZONE]
            for frame, people in enumerate([[1, 2], [1, 2, 3], [1, 2, 3], [1, 2], [1, 2, 3]]):
                for gid in people:
                    self._step(gid, 200 + gid, 200, float(frame), frame)
                event.check_occupancy_alerts(1, pz, frame, float(frame), "test.mp4")
            # Over the limit (3 > 2) on frames 1-2 = one alert; back to 2 re-arms; frame 4 alerts again.
            self.assertEqual(len(writes), 2)
        finally:
            event._write_occupancy_alert_to_db = orig


    def test_restricted_zone_alert_not_repeated_on_detection_gap(self):
        # 30 % detector recall means people vanish for a few seconds; each return
        # used to open a new session and a NEW restricted-zone alert + snapshot.
        import alerts
        recorded = []
        orig = alerts.record_alert
        alerts.record_alert = lambda alert, frame=None, bbox=None: recorded.append(alert) or len(recorded)
        alerts._zone_alert_last.clear()
        zone = dict(ZONE, restricted=True)
        try:
            t = 0.0
            for burst in range(4):                   # 4 sightings, 5 s apart (gap > 3 s timeout)
                for i in range(3):
                    event.update_session_event(track_id=9, global_id=9, object_type="person",
                                               bbox=_bbox_centred(200, 200), zones=[zone],
                                               video_time=t + 0.3 * i, camera_id=1,
                                               video_path="test.mp4", frame_number=int(t * 10) + i)
                t += 5.0
            self.assertEqual(len(recorded), 1, "one person loitering = one alert per cooldown")
            event.update_session_event(track_id=9, global_id=9, object_type="person",
                                       bbox=_bbox_centred(200, 200), zones=[zone],
                                       video_time=t + alerts.ZONE_ALERT_COOLDOWN_S + 10, camera_id=1,
                                       video_path="test.mp4", frame_number=9999)
            self.assertEqual(len(recorded), 2, "re-alerts after the cooldown")
        finally:
            alerts.record_alert = orig


class LineCrossingTests(unittest.TestCase):
    def test_direction_and_no_double_count(self):
        lines = build_pixel_lines([{"id": 7, "p1": [0.5, 0.0], "p2": [0.5, 1.0],
                                    "in_label": "in", "out_label": "out"}], (100, 200, 3))
        c = LineCrossingCounter(lines)
        for x in (60, 80, 120, 140, 150):            # crosses x=100 once, left -> right
            c.update(1, 5, 5, "person", (x, 50), 0, 0.0, "v.mp4")
        for x in (140, 90):                         # and back once
            c.update(1, 5, 5, "person", (x, 50), 0, 0.0, "v.mp4")
        dirs = [p[5] for p in c._pending]
        self.assertEqual(len(dirs), 2)
        self.assertNotEqual(dirs[0], dirs[1])
        # Standing exactly on the line is not a crossing.
        c2 = LineCrossingCounter(lines)
        for x in (90, 100, 90):
            c2.update(1, 6, 6, "person", (x, 50), 0, 0.0, "v.mp4")
        self.assertEqual(c2._pending, [])


class MotionGateTests(unittest.TestCase):
    def test_fail_safe_and_window(self):
        g = motion_gate.MotionGate(window_s=5.0)
        self.assertTrue(g.is_active(3), "no motion source => always decode (never miss a fall)")
        g.mark_subscribed(3, True)
        self.assertFalse(g.is_active(3))
        g.record_motion(3)
        self.assertTrue(g.is_active(3))
        g.record_motion(3, ts=0.0)                  # motion long ago
        self.assertFalse(g.is_active(3))
        g.mark_subscribed(3, False)                 # source died => fail safe again
        self.assertTrue(g.is_active(3))


if __name__ == "__main__":
    unittest.main()
