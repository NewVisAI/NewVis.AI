"""The AI activity summary is rejected when it states facts the alerts don't support."""

import unittest

from summary_grounding import verify_summary

INCIDENTS = [
    {"timestamp": "17:59:06", "global_id": 12, "type": "restricted_zone_entry",
     "description": "Person (GID 12) entered 'Server Room' on camera 2"},
    {"timestamp": "18:03:40", "global_id": 7, "type": "fall_detected", "description": "Possible fall"},
]


class GroundingTest(unittest.TestCase):
    def test_faithful_summary_passes(self):
        text = ("At 17:59 GID 12 entered the restricted Server Room. "
                "A possible fall involving GID 7 was flagged at 6:03 PM. No weapons were seen.")
        r = verify_summary(text, INCIDENTS)
        self.assertTrue(r["passed"], r)

    def test_invented_time_rejected(self):
        r = verify_summary("GID 12 entered the restricted area at 17:45.", INCIDENTS)
        self.assertFalse(r["passed"])
        self.assertEqual(r["times_not_in_alerts"], ["17:45"])

    def test_invented_person_rejected(self):
        r = verify_summary("GID 99 entered the restricted area.", INCIDENTS)
        self.assertEqual(r["ids_not_in_alerts"], ["99"])

    def test_invented_incident_type_rejected(self):
        r = verify_summary("A fight broke out near the Server Room.", INCIDENTS)
        self.assertFalse(r["passed"])
        self.assertEqual(r["unsupported_incident_types"][0]["type"], "violence")

    def test_guilt_and_identity_language_rejected(self):
        self.assertFalse(verify_summary("GID 12 deliberately entered the restricted room.", INCIDENTS)["passed"])
        self.assertFalse(verify_summary("GID 7 was identified as a Grade 9 student.", INCIDENTS)["passed"])


if __name__ == "__main__":
    unittest.main()
