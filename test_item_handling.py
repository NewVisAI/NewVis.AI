"""Item-handling awareness fires on 'feet still, hands busy' and stays quiet otherwise."""

import unittest

import numpy as np

import item_handling as ih

BOX = (100, 100, 160, 260)  # 160 px tall person


def frame_with(upper_noise: float, lower_noise: float, rng) -> np.ndarray:
    f = np.full((400, 400, 3), 120, dtype=np.uint8)
    x1, y1, x2, y2 = BOX
    split = y1 + int(0.6 * (y2 - y1))
    if upper_noise:
        f[y1:split, x1:x2] = rng.integers(0, int(255 * upper_noise) + 1, (split - y1, x2 - x1, 3))
    if lower_noise:
        f[split:y2, x1:x2] = rng.integers(0, int(255 * lower_noise) + 1, (y2 - split, x2 - x1, 3))
    return f


class ItemHandlingTest(unittest.TestCase):
    def setUp(self):
        ih.reset_item_handling_state()
        self.rng = np.random.default_rng(0)

    def run_for(self, seconds, upper, lower, bbox_fn=lambda t: BOX, key=(1, 7)):
        fired = []
        t = 0.0
        while t <= seconds:
            d = ih.check_item_handling(key, 7, bbox_fn(t), t, frame_with(upper, lower, self.rng))
            if d:
                fired.append(d)
            t += 0.2
        return fired

    def test_hands_busy_feet_still_fires_once(self):
        fired = self.run_for(20, upper=0.5, lower=0.0)
        self.assertEqual(len(fired), 1)  # one alert per stay, not one per frame
        self.assertGreaterEqual(fired[0]["dwell_s"], ih.DWELL_S)
        self.assertGreater(fired[0]["upper_motion"], fired[0]["lower_motion"])

    def test_still_person_does_not_fire(self):
        self.assertEqual(self.run_for(20, upper=0.0, lower=0.0), [])

    def test_whole_body_motion_does_not_fire(self):
        # e.g. someone fidgeting/walking on the spot: lower body moves as much as upper
        self.assertEqual(self.run_for(20, upper=0.5, lower=0.5), [])

    def test_short_stay_does_not_fire(self):
        self.assertEqual(self.run_for(ih.DWELL_S - 2, upper=0.5, lower=0.0), [])

    def test_walking_away_resets_the_stay(self):
        # moves 1 body-height every 5 s: never 8 s in one spot
        walk = lambda t: (100 + 160 * int(t // 5), 100, 160 + 160 * int(t // 5), 260)
        self.assertEqual(self.run_for(30, upper=0.5, lower=0.0, bbox_fn=walk), [])

    def test_off_by_default(self):
        import os
        import inference_config
        os.environ.pop("ITEM_HANDLING", None)
        self.assertFalse(inference_config.item_handling())


if __name__ == "__main__":
    unittest.main()
