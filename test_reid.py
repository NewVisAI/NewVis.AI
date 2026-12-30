import os
import sqlite3
import unittest
from unittest import mock

import numpy as np

from db_schema import connect_db
from event import (
    clear_event_logs,
    finalize_camera_sessions,
    get_playback_segments,
    init_db,
    update_session_event,
)
import reid
from reid import GlobalIdentityManager


def make_frame(bbox, color=(0, 0, 255), shape=(240, 320, 3)):
    frame = np.zeros(shape, dtype=np.uint8)
    x1, y1, x2, y2 = bbox
    frame[y1:y2, x1:x2] = color
    return frame


class FixedEmbedder:
    embedding_size = 4

    def extract(self, frame, bbox):
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)


class LowSimEmbedder:
    embedding_size = 4

    def extract(self, frame, bbox):
        # Resulting dot product with [1, 0, 0, 0] will be 0.6
        return np.array([0.6, 0.8, 0.0, 0.0], dtype=np.float32)


class GlobalIdentityManagerTests(unittest.TestCase):
    def test_same_track_keeps_same_global_id(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8, spatial_threshold=80.0)
        bbox = (20, 40, 80, 100)

        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=make_frame(bbox),
            bbox=bbox,
            object_type="car",
            current_time=1.0,
        )
        second_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=make_frame((25, 42, 85, 102)),
            bbox=(25, 42, 85, 102),
            object_type="car",
            current_time=2.0,
        )

        self.assertEqual(first_global_id, second_global_id)

    def test_nearby_same_car_reuses_existing_global_id_after_track_change(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8, spatial_threshold=80.0)
        first_bbox = (20, 40, 80, 100)
        second_bbox = (35, 42, 95, 102)

        original_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=make_frame(first_bbox),
            bbox=first_bbox,
            object_type="car",
            current_time=1.0,
        )

        manager.clear_camera_track_mappings(camera_id=1)

        reacquired_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=11,
            frame=make_frame(second_bbox),
            bbox=second_bbox,
            object_type="car",
            current_time=2.0,
        )

        self.assertEqual(original_global_id, reacquired_global_id)

    def test_same_looking_car_after_time_window_gets_new_global_id(self):
        manager = GlobalIdentityManager(
            similarity_threshold=0.8, spatial_threshold=80.0, match_window_seconds=3.0
        )
        first_bbox = (20, 40, 80, 100)
        far_bbox = (210, 40, 270, 100)

        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=make_frame(first_bbox),
            bbox=first_bbox,
            object_type="car",
            current_time=1.0,
        )

        manager.clear_camera_track_mappings(camera_id=1)

        second_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=11,
            frame=make_frame(far_bbox),
            bbox=far_bbox,
            object_type="car",
            current_time=7.0,
        )

        self.assertNotEqual(first_global_id, second_global_id)

    def test_same_frame_simultaneous_tracks_do_not_share_global_id(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8, spatial_threshold=120.0)
        left_bbox = (20, 40, 80, 100)
        right_bbox = (90, 40, 150, 100)

        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=make_frame(left_bbox),
            bbox=left_bbox,
            object_type="car",
            current_time=1.0,
        )
        second_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=11,
            frame=make_frame(right_bbox),
            bbox=right_bbox,
            object_type="car",
            current_time=1.0,
        )

        self.assertNotEqual(first_global_id, second_global_id)

    def test_same_object_across_cameras_reuses_global_id(self):
        manager = GlobalIdentityManager(
            similarity_threshold=0.8,
            spatial_threshold=80.0,
            cross_camera_similarity_threshold=0.85,
        )
        bbox = (30, 50, 110, 170)
        frame = make_frame(bbox, color=(0, 255, 0), shape=(360, 480, 3))

        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=1.0,
        )

        manager.clear_camera_track_mappings(camera_id=2)

        second_global_id = manager.assign_global_id(
            camera_id=2,
            track_id=3,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=3.5,
        )

        self.assertEqual(first_global_id, second_global_id)

    def test_cross_camera_match_expires_after_three_seconds(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8, match_window_seconds=3.0)
        bbox = (30, 50, 110, 170)
        frame = make_frame(bbox, color=(0, 255, 0), shape=(360, 480, 3))

        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=1.0,
        )

        manager.clear_camera_track_mappings(camera_id=2)

        second_global_id = manager.assign_global_id(
            camera_id=2,
            track_id=3,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=4.1,
        )

        self.assertNotEqual(first_global_id, second_global_id)

    def test_match_updates_last_seen_time_and_camera(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8)
        bbox = (30, 50, 110, 170)
        frame = make_frame(bbox, color=(0, 255, 0), shape=(360, 480, 3))

        global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=1.0,
        )

        manager.clear_camera_track_mappings(camera_id=2)

        reused_global_id = manager.assign_global_id(
            camera_id=2,
            track_id=3,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=2.5,
        )

        self.assertEqual(global_id, reused_global_id)
        self.assertEqual(manager.identity_store[global_id].last_camera_id, 2)
        self.assertEqual(manager.identity_store[global_id].last_seen_time, 2.5)

    def test_exact_three_second_gap_creates_new_global_id(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8, match_window_seconds=3.0)
        bbox = (30, 50, 110, 170)
        frame = make_frame(bbox, color=(0, 255, 0), shape=(360, 480, 3))

        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=1.0,
        )

        manager.clear_camera_track_mappings(camera_id=2)

        second_global_id = manager.assign_global_id(
            camera_id=2,
            track_id=3,
            frame=frame,
            bbox=bbox,
            object_type="person",
            current_time=4.0,
        )

        self.assertNotEqual(first_global_id, second_global_id)

    def test_different_shirt_color_prevents_close_identity_merge(self):
        manager = GlobalIdentityManager(similarity_threshold=0.8)
        manager.embedder = LowSimEmbedder()
        bbox = (30, 50, 110, 170)

        # First person with specific color
        first_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=10,
            frame=make_frame(bbox, color=(0, 0, 255), shape=(360, 480, 3)),
            bbox=bbox,
            object_type="person",
            current_time=1.0,
        )

        # Clear mappings to force re-match
        manager.clear_camera_track_mappings(camera_id=1)
        # Store the first person's embedding as [1, 0, 0, 0] in history manually for control
        manager.identity_store[first_global_id].embedding = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)

        # Second person with DIFFERENT color (Red vs Blue)
        second_global_id = manager.assign_global_id(
            camera_id=1,
            track_id=11,
            frame=make_frame(bbox, color=(255, 0, 0), shape=(360, 480, 3)),
            bbox=bbox,
            object_type="person",
            current_time=1.2,
        )

        self.assertNotEqual(first_global_id, second_global_id)


class PlaybackSessionTests(unittest.TestCase):
    def setUp(self):
        init_db()
        clear_event_logs()

    def tearDown(self):
        clear_event_logs()

    def test_get_playback_segments_uses_session_window_for_global_id(self):
        conn = connect_db()
        cursor = conn.cursor()
        cursor.executemany(
            """
            INSERT INTO events
            (timestamp, object_type, track_id, global_id, camera_id, video_path,
             frame_number, frame_start, frame_end, video_time, zone_id,
             event_type, entry_time, exit_time, duration, stayed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "2026-04-14T10:00:03",
                    "person",
                    11,
                    77,
                    1,
                    "cam1.mp4",
                    40,
                    10,
                    40,
                    4.0,
                    1,
                    "leaving",
                    "2026-04-14T10:00:00",
                    "2026-04-14T10:00:03",
                    3.0,
                    0,
                ),
                (
                    "2026-04-14T10:00:06",
                    "person",
                    5,
                    77,
                    2,
                    "cam2.mp4",
                    25,
                    5,
                    25,
                    2.5,
                    2,
                    "leaving",
                    "2026-04-14T10:00:04",
                    "2026-04-14T10:00:06",
                    2.0,
                    0,
                ),
                (
                    "2026-04-14T10:01:10",
                    "person",
                    21,
                    77,
                    3,
                    "cam3.mp4",
                    90,
                    70,
                    90,
                    9.0,
                    1,
                    "leaving",
                    "2026-04-14T10:01:00",
                    "2026-04-14T10:01:10",
                    10.0,
                    1,
                ),
            ],
        )
        conn.commit()
        conn.close()

        segments = get_playback_segments(
            video_path="cam1.mp4",
            frame_start=10,
            frame_end=40,
            camera_id=1,
            track_id=11,
            global_id=77,
            entry_time="2026-04-14T10:00:00",
            exit_time="2026-04-14T10:00:03",
        )

        self.assertEqual(
            [(segment["camera_id"], segment["video_path"]) for segment in segments],
            [(1, "cam1.mp4"), (2, "cam2.mp4")],
        )
        self.assertEqual(segments[0]["start_frame"], 10)
        self.assertEqual(segments[0]["end_frame"], 40)
        self.assertEqual(segments[1]["start_frame"], 5)
        self.assertEqual(segments[1]["end_frame"], 25)

    def test_global_event_merges_cameras_for_same_global_id(self):
        zones = [{"id": 1, "x1": 0, "y1": 0, "x2": 200, "y2": 200}]

        update_session_event(
            track_id=10,
            global_id=77,
            object_type="person",
            bbox=(20, 20, 40, 80),
            zones=zones,
            video_time=0.0,
            camera_id=1,
            video_path="cam1.mp4",
            frame_number=0,
            event_mode="multi",
        )
        update_session_event(
            track_id=5,
            global_id=77,
            object_type="person",
            bbox=(30, 30, 40, 80),
            zones=zones,
            video_time=1.5,
            camera_id=2,
            video_path="cam2.mp4",
            frame_number=15,
            event_mode="multi",
        )
        finalize_camera_sessions(camera_id=2, video_path="cam2.mp4")

        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute("SELECT global_id, cameras, video_paths FROM events")
        rows = cursor.fetchall()
        conn.close()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 77)
        self.assertEqual(rows[0][1], "[1, 2]")
        self.assertEqual(rows[0][2], '["cam1.mp4", "cam2.mp4"]')


if __name__ == "__main__":
    unittest.main()


class TopologyGateTests(unittest.TestCase):
    """The cross-camera gate must not depend on whatever cameras.json is live."""

    def _gate(self, topology, a, b, dt):
        from unittest import mock
        import camera_registry
        manager = GlobalIdentityManager(similarity_threshold=0.8)
        with mock.patch.object(camera_registry, "get_topology", return_value=topology):
            return manager._cross_camera_allowed(a, b, dt)

    def test_no_topology_configured_fails_open(self):
        self.assertTrue(self._gate([], 1, 2, 5.0))

    def test_adjacent_cameras_within_transit_allowed(self):
        topo = [{"a": 1, "b": 2, "max_transit_seconds": 20}]
        self.assertTrue(self._gate(topo, 1, 2, 10.0))
        self.assertFalse(self._gate(topo, 1, 2, 25.0))

    def test_non_adjacent_cameras_blocked(self):
        topo = [{"a": 1, "b": 2, "max_transit_seconds": 20}]
        self.assertFalse(self._gate(topo, 1, 3, 1.0))


class MatcherV2Tests(unittest.TestCase):
    """REID_MATCHER=v2: backend-aware thresholds, best strong match, no soft stage
    for the colour fallback."""

    def _manager(self, matcher, backend="onnx"):
        import inference_config
        os.environ["REID_MATCHER"] = matcher
        inference_config.reload()
        with mock.patch.object(reid.NeuralReIDEmbedder, "_build_backend", lambda self: None):
            emb = reid.NeuralReIDEmbedder()
        emb.backend_name, emb.deferred, emb.embedding_size = backend, False, 4
        with mock.patch.object(reid, "NeuralReIDEmbedder", return_value=emb):
            m = reid.GlobalIdentityManager()
        return m

    def tearDown(self):
        import inference_config
        os.environ.pop("REID_MATCHER", None)
        inference_config.reload()

    @staticmethod
    def _unit(*v):
        a = np.array(v, dtype=np.float32)
        return a / np.linalg.norm(a)

    def _store(self, m, gid, vec, t=0.0, cam=1):
        from collections import deque
        m.identity_store[gid] = reid.IdentityRecord(
            global_id=gid, object_type="person", embedding=vec, embedding_history=deque([vec]),
            shirt_color=None, color_history=deque(), last_camera_id=cam, last_seen_time=t,
            camera_history=[cam])

    def test_v2_picks_most_similar_strong_match_not_oldest(self):
        q = self._unit(1, 0, 0, 0)
        for matcher, want in (("v1", 1), ("v2", 2)):
            with self.subTest(matcher=matcher):
                m = self._manager(matcher)
                self._store(m, 1, self._unit(1, 0.6, 0, 0))   # sim 0.86, stored first
                self._store(m, 2, self._unit(1, 0.1, 0, 0))   # sim 0.995
                got = m._match_existing_identity(1, "person", q, None, 1.0)
                self.assertEqual(got, want)

    def test_v2_fallback_needs_097_and_never_soft_matches(self):
        m = self._manager("v2", backend="fallback")
        self.assertAlmostEqual(m.strong_threshold, 0.97)
        self.assertIsNone(m.soft_floor)
        q = self._unit(1, 0, 0, 0)
        self._store(m, 1, self._unit(1, 0.4, 0, 0))           # sim 0.93: v1 would merge
        self.assertIsNone(m._match_existing_identity(1, "person", q, None, 1.0))


class GidConflictTests(unittest.TestCase):
    def test_v2_two_visible_tracks_never_keep_one_gid(self):
        import inference_config
        os.environ["REID_MATCHER"] = "v2"
        inference_config.reload()
        try:
            with mock.patch.object(reid.NeuralReIDEmbedder, "_build_backend", lambda self: None):
                emb = reid.NeuralReIDEmbedder()
            emb.backend_name, emb.deferred, emb.embedding_size = "onnx", False, 4
            same = np.array([1, 0, 0, 0], dtype=np.float32)
            emb.extract = lambda frame, bbox: same          # everyone looks identical
            with mock.patch.object(reid, "NeuralReIDEmbedder", return_value=emb):
                m = reid.GlobalIdentityManager()
            frame = np.zeros((100, 100, 3), np.uint8)
            a1 = m.assign_global_id(1, 1, frame, (0, 0, 10, 20), "person", 0.0)
            # Frame 2: a NEW track (2) is processed before the established track (1).
            b2 = m.assign_global_id(1, 2, frame, (50, 0, 60, 20), "person", 0.1)
            a2 = m.assign_global_id(1, 1, frame, (0, 0, 10, 20), "person", 0.1)
            self.assertEqual(b2, a1, "scenario: the newcomer was matched onto track 1's id")
            self.assertEqual(a2, a1)
            # From the next frame the newcomer has its own id.
            b3 = m.assign_global_id(1, 2, frame, (50, 0, 60, 20), "person", 0.2)
            a3 = m.assign_global_id(1, 1, frame, (0, 0, 10, 20), "person", 0.2)
            self.assertNotEqual(a3, b3)
            self.assertEqual(a3, a1)
        finally:
            os.environ.pop("REID_MATCHER", None)
            inference_config.reload()


class MatcherDefaultTests(unittest.TestCase):
    def test_v2_is_default_and_v1_still_selectable(self):
        import inference_config
        os.environ.pop("REID_MATCHER", None)
        inference_config.reload()
        self.assertEqual(inference_config.reid_matcher(), "v2")
        os.environ["REID_MATCHER"] = "v1"
        inference_config.reload()
        try:
            self.assertEqual(inference_config.reid_matcher(), "v1")
        finally:
            os.environ.pop("REID_MATCHER", None)
            inference_config.reload()
