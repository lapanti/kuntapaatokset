"""Roll-call tallies: which tally belongs to which name list, and tolerant tally sentences.

Fixtures are cut from Kirkkonummi minutes (item ids in the test names' comments)."""

import unittest

from kuntapaatokset import crawl
from kuntapaatokset.parse import parse_item, parse_votes
from kuntapaatokset.roster import Roster

# A committee round quoted earlier in a council item: name lists, no tally sentence.
_QUOTED_COMMITTEE_ROUND = (
    "Kunnanhallitus 10.10.2022 § 400 Äänestys JAA äänestivät: Aallonharja Piia, Åström Kim "
    "EI äänestivät: Huhmarniemi Saara, Myllyniemi Markus ja Aintila Anna. "
)


def _council_round(jaa: int, ei: int, tally: str | None = None) -> str:
    tally = tally or f"Äänestyksessä annettiin {jaa} JAA ääntä ja {ei} EI ääntä."
    jaa_names = ", ".join(f"Jaa{chr(65 + i % 26)}{i} Etu" for i in range(jaa))
    ei_names = ", ".join(f"Ei{chr(65 + i % 26)}{i} Etu" for i in range(ei))
    return f"{tally} Pohjaehdotus sai enemmän ääniä. JAA äänestivät: {jaa_names} EI äänestivät: {ei_names}. "


class TallyPairingTest(unittest.TestCase):
    def test_quoted_round_without_tally_takes_no_council_tally(self):
        # 20221238-5: four committee rounds quoted before the council's own rounds took the
        # council's first four tallies, and the last council rounds got none.
        text = _QUOTED_COMMITTEE_ROUND + _council_round(3, 2) + _council_round(4, 1)
        quoted, first, second = parse_votes(text)
        self.assertNotIn("totals", quoted)
        self.assertEqual(first["totals"], {"jaa": 3, "ei": 2, "tyhja": 0})
        self.assertEqual(second["totals"], {"jaa": 4, "ei": 1, "tyhja": 0})

    def test_tally_after_its_list_still_pairs_when_counts_agree(self):
        text = "JAA äänestivät: Aa Bb EI äänestivät: Cc Dd ja Ee Ff. Äänestyksessä annettiin 1 JAA ääntä ja 2 EI ääntä."
        (vote,) = parse_votes(text)
        self.assertEqual(vote["totals"], {"jaa": 1, "ei": 2, "tyhja": 0})


class TolerantTallyTest(unittest.TestCase):
    def test_missing_ei_label(self):
        # 20221190-7: "Äänestyksessä annettiin 28 JAA ääntä ja 23 ääntä."
        (vote,) = parse_votes(_council_round(2, 1, "Äänestyksessä annettiin 2 JAA ääntä ja 1 ääntä."))
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 1, "tyhja": 0})
        self.assertTrue(vote["totals_ei_unlabelled"])

    def test_sum_stated_first(self):
        # 20231341-3: "annettiin yhteensä 50 ääntä (yksi poissa), 20 JAA ääntä ja 30 EI ääntä"
        tally = "Äänestyksessä annettiin yhteensä 3 ääntä (yksi poissa), 2 JAA ääntä ja 1 EI ääntä."
        (vote,) = parse_votes(_council_round(2, 1, tally))
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 1, "tyhja": 0})
        self.assertNotIn("totals_ei_unlabelled", vote)

    def test_tyhjaa_without_count_word(self):
        # 20221238-5: "annettiin 40 JAA ääntä, 8 EI ääntä ja 3 tyhjää."
        tally = "Äänestyksessä annettiin 2 JAA ääntä, 1 EI ääntä ja 3 tyhjää."
        (vote,) = parse_votes(_council_round(2, 1, tally))
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 1, "tyhja": 3})


def _apply(body: str) -> dict:
    page = (
        "<html><head><title>Kunnanvaltuusto Pöytäkirja 05.09.2022</title></head><body>"
        f'<div class="data">{body}</div><div class="footer"></div></body></html>'
    )
    return crawl.apply_item({"id": "1-1", "title": "Asia"}, parse_item(page), "https://example.invalid/1-1", Roster({}))


class CountFlagsTest(unittest.TestCase):
    def test_round_without_tally_says_so(self):
        item = _apply("Käsittely " + _QUOTED_COMMITTEE_ROUND)
        self.assertTrue(item["votes"][0]["totals_missing"])
        self.assertNotIn("count_mismatch", item["votes"][0])

    def test_mismatch_names_its_counts(self):
        # Two names run together by a missing comma: 2 named against 3 stated.
        body = ("Käsittely Äänestyksessä annettiin 3 JAA ääntä ja 1 EI ääntä. JAA äänestivät: "
                "Aa Bb Cc Dd, Ee Ff EI äänestivät: Gg Hh.")
        (vote,) = _apply(body)["votes"]
        self.assertTrue(vote["suspect"])
        self.assertEqual(vote["count_mismatch"]["names"]["jaa"], 2)
        self.assertEqual(vote["count_mismatch"]["totals"]["jaa"], 3)
        self.assertNotIn("totals_missing", vote)


if __name__ == "__main__":
    unittest.main()
