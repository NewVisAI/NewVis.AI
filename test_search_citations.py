"""Search answers cite their records and admit what wasn't filtered."""

import unittest

from search_citations import assign_citations, build_answer


class CitationTest(unittest.TestCase):
    def rows(self):
        return assign_citations([
            {"id": 12, "alert_type": "fall_detected", "camera_id": 3},
            {"id": 15, "alert_type": "fall_detected", "camera_id": 3},
            {"event_type": "entering", "camera_id": 1},
        ])

    def test_ids_and_answer(self):
        r = self.rows()
        self.assertEqual([x["cite_id"] for x in r], ["A12", "A15", "E1"])
        a = build_answer("show falls", {"event": "fall_detected"}, r)
        self.assertIn("3 matching records", a["text"])
        self.assertIn("[A12] [A15] [E1]", a["text"])
        self.assertEqual(a["not_applied"], [])

    def test_time_ignored_on_alerts_is_reported(self):
        r = assign_citations([{"id": 1, "alert_type": "fall_detected", "camera_id": 2}])
        # even if the parser saw a time, the alerts path cannot filter by it
        a = build_answer("falls this morning", {"time": "morning"}, r)
        self.assertEqual(a["not_applied"], ["time of day / date"])
        self.assertIn("not filtered by time", a["text"])

    def test_colour_not_applied(self):
        a = build_answer("person in red shirt", {}, [])
        self.assertEqual(a["not_applied"], ["colour"])
        self.assertTrue(a["text"].startswith("No matching records"))

    def test_time_applied_on_events_is_not_flagged(self):
        r = assign_citations([{"event_type": "entering", "camera_id": 1}])
        self.assertEqual(build_answer("entries after 3pm", {"time": [15, 23]}, r)["not_applied"], [])


if __name__ == "__main__":
    unittest.main()
