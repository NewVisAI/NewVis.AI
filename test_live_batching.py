"""Cross-camera batching must never hand a camera an empty detection list by
accident: empty means "nobody in frame" downstream, i.e. a missed fall."""

import os
import tempfile
import threading
import time
import unittest

os.environ.setdefault("SENTINEL_DB_PATH", os.path.join(tempfile.mkdtemp(), "batch_test.db"))

import live_analytics as la  # noqa: E402


class _Det:
    def __init__(self, batch_delay=0.0):
        self.batch_delay = batch_delay

    def detect(self, frame):
        return [("direct", frame)]

    def detect_batch(self, frames):
        time.sleep(self.batch_delay)
        return [[("batch", f)] for f in frames]


class BatchManagerTests(unittest.TestCase):
    def test_idle_gap_between_submits_is_not_dropped(self):
        # Old loop exited when the queue emptied; a submit in that window waited
        # 2 s and got []. Now the loop lives on.
        mgr, det = la.BatchInferenceManager(), _Det()
        self.assertEqual(mgr.submit(det, 1), [("batch", 1)])
        for gap in (0.0, 0.001, 0.02, 0.1):
            time.sleep(gap)
            t = time.time()
            self.assertEqual(mgr.submit(det, 2), [("batch", 2)])
            self.assertLess(time.time() - t, 0.5)

    def test_timeout_falls_back_to_direct_detect_not_empty(self):
        mgr = la.BatchInferenceManager()
        self.assertEqual(mgr.submit(_Det(batch_delay=3.0), 7), [("direct", 7)])

    def test_concurrent_cameras_each_get_their_own_result(self):
        mgr, det, bad = la.BatchInferenceManager(), _Det(batch_delay=0.005), []

        def cam(cid):
            for i in range(50):
                r = mgr.submit(det, (cid, i))
                if r != [("batch", (cid, i))]:
                    bad.append(r)
        ts = [threading.Thread(target=cam, args=(c,)) for c in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
