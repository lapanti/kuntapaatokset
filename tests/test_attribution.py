"""Report-printed party fill, call names, and the Kyllä-as-JAA check."""

import unittest

from kuntapaatokset.crawl import _verify_kylla
from kuntapaatokset.roster import Roster


class AttributedTest(unittest.TestCase):
    def test_roster_wins_report_fills_gaps(self):
        roster = Roster({"Abdi Faysal": "sdp", "Alasuutari Jenni": "vihr"})
        vote = {
            "jaa": ["Abdi Faysal", "Lundell", "Tuntematon"],
            "ei": ["Jenni Alasuutari"],
            "tyhja": [],
            "recorded_parties": {"jaa": ["kok", "ps", None], "ei": ["ja"], "tyhja": []},
        }
        self.assertEqual(
            roster.attributed(vote, "jaa"),
            [("sdp", "roster"), ("ps", "report"), (None, None)],
        )
        # The report's "ja" never overrides the roster's party.
        self.assertEqual(roster.attributed(vote, "ei"), [("vihr", "roster")])
        self.assertEqual(roster.tally_vote(vote, "jaa"), {"sdp": 1, "ps": 1, "tuntematon": 1})

    def test_call_name_matches_reversed(self):
        roster = Roster({"Kauppinen Sirpa (Siru)": "vihr", "Kauppinen Siru": "kok"})
        self.assertEqual(roster.party("Siru Kauppinen"), "kok")  # an exact entry wins
        roster = Roster({"Kauppinen Sirpa (Siru)": "vihr"})
        self.assertEqual(roster.party("Siru Kauppinen"), "vihr")
        # Provenance points at the candidate-file entry, also through the call name.
        self.assertEqual(roster.raw_name("Siru Kauppinen"), "Kauppinen Sirpa (Siru)")
        self.assertIsNone(roster.raw_name("Nobody"))


class VerifyKyllaTest(unittest.TestCase):
    def _report(self, jaa, ei):
        return {
            "totals": {"jaa": jaa, "ei": ei, "tyhja": 0},
            "kylla_means_jaa": "unverified",
            "direction": {"jaa_label": "pohja"},
        }

    def _text(self, jaa, ei):
        return {"totals": {"jaa": jaa, "ei": ei, "tyhja": 0}, "jaa": [], "ei": [], "tyhja": []}

    def test_verified_when_minutes_state_the_same_counts(self):
        vote = self._report(12, 3)
        _verify_kylla("x", [vote], [self._text(12, 3)])
        self.assertEqual(vote["kylla_means_jaa"], "verified")
        self.assertIn("direction", vote)

    def test_reversed_or_missing_tally_withholds_direction(self):
        vote = self._report(12, 3)
        _verify_kylla("x", [vote], [self._text(3, 12)])
        self.assertEqual(vote["kylla_means_jaa"], "no matching tally in the minutes")
        self.assertNotIn("direction", vote)

    def test_tie_cannot_be_verified(self):
        vote = self._report(7, 7)
        _verify_kylla("x", [vote], [self._text(7, 7)])
        self.assertTrue(vote["kylla_means_jaa"].startswith("tie"))
        self.assertNotIn("direction", vote)

    def test_both_orders_in_the_minutes_is_ambiguous(self):
        vote = self._report(12, 3)
        _verify_kylla("x", [vote], [self._text(12, 3), self._text(3, 12)])
        self.assertTrue(vote["kylla_means_jaa"].startswith("ambiguous"))
        self.assertNotIn("direction", vote)


if __name__ == "__main__":
    unittest.main()
