"""Roll-call name lists the comma splitter cannot read alone: merged names and run-on lists.

Fixtures are cut from Kirkkonummi minutes (item ids in the comments)."""

import unittest

from kuntapaatokset import crawl
from kuntapaatokset.parse import parse_item
from kuntapaatokset.roster import Roster


def _page(title: str, body: str) -> str:
    return (
        f"<html><head><title>{title} Pöytäkirja 05.09.2022</title></head><body>"
        f'<div class="data">{body}</div><div class="footer"></div></body></html>'
    )


class MergedNamesTest(unittest.TestCase):
    # 20221190-7: "… Salminen Ville , Seppälä Ulla Sahiluoma Anna , Kajanti Carl-Johan …" and
    # "Kilappa Antti Järvinen Johanna ja Männikkö Kim": 26 names parsed against 28 JAA stated.
    BODY = (
        "Käsittely Äänestyksessä annettiin 7 JAA ääntä ja 1 ääntä. Asian jatkokäsittely sai "
        "enemmän ääniä. JAA äänestivät: Salminen Ville , Seppälä Ulla Sahiluoma Anna , "
        "Pekka M. Sinisalo , Kilappa Antti Järvinen Johanna ja Männikkö Kim EI äänestivät: "
        "Gustafsson Stefan"
    )
    ROSTER = (
        "Salminen Ville", "Seppälä Ulla", "Sahiluoma Anna", "Sinisalo Pekka M.",
        "Kilappa Antti", "Järvinen Johanna", "Männikkö Kim", "Gustafsson Stefan",
    )

    def _apply(self, names: tuple) -> dict:
        roster = {name: "x" for name in names}
        page = _page("Kunnanvaltuusto", self.BODY)
        item = crawl.apply_item({"id": "1-1", "title": "Asia"}, parse_item(page), "u", Roster(roster))
        return item["votes"][0]

    def test_merged_names_split_where_the_roster_knows_both(self):
        vote = self._apply(self.ROSTER)
        self.assertEqual(len(vote["jaa"]), 7)
        self.assertIn("Sahiluoma Anna", vote["jaa"])
        self.assertIn("Järvinen Johanna", vote["jaa"])
        # A middle initial is not the end of the list.
        self.assertIn("Pekka M. Sinisalo", vote["jaa"])
        self.assertEqual(
            vote["names_split"],
            [{"outcome": "jaa", "from": "Seppälä Ulla Sahiluoma Anna", "to": ["Seppälä Ulla", "Sahiluoma Anna"]},
             {"outcome": "jaa", "from": "Kilappa Antti Järvinen Johanna", "to": ["Kilappa Antti", "Järvinen Johanna"]}],
        )
        self.assertNotIn("suspect", vote)
        self.assertTrue(vote["totals_ei_unlabelled"])

    def test_seat_pair_is_not_split(self):
        # Vantaa 2325848: a seat grid names "member / deputy"; `seatgrid` resolves the pair.
        vote = {"jaa": ["Aidanjuuri-Niemi Tanja / Heikkinen Minna"], "ei": [], "tyhja": []}
        crawl._split_merged_names(vote, Roster({"Aidanjuuri-Niemi Tanja": "x", "Heikkinen Minna": "y"}))
        self.assertEqual(vote["jaa"], ["Aidanjuuri-Niemi Tanja / Heikkinen Minna"])
        self.assertNotIn("names_split", vote)

    def test_unknown_halves_stay_merged_and_the_round_is_flagged(self):
        vote = self._apply(())
        self.assertEqual(len(vote["jaa"]), 5)
        self.assertNotIn("names_split", vote)
        self.assertTrue(vote["suspect"])
        self.assertEqual(vote["count_mismatch"]["names"]["jaa"], 5)


class RunOnListTest(unittest.TestCase):
    def test_list_running_on_into_narrative_is_trimmed(self):
        # 20221242-3: the EI list ends without a period and runs into the next paragraph.
        body = (
            "Käsittely Äänestyksessä annettiin 1 JAA ääntä ja 2 EI ääntä. JAA äänestivät: "
            "Salminen Ville EI äänestivät: Harinen Ari ja Kaihlaranta Kati Puheenjohtaja Timo "
            "Haapaniemi palasi kokoukseen, varajäsen Marko Kari poistui kokouksesta pykälän käsittelyn"
        )
        roster = Roster({"Salminen Ville": "x", "Harinen Ari": "x", "Kaihlaranta Kati": "x"})
        page = _page("Kunnanhallitus", body)
        (vote,) = crawl.apply_item({"id": "1-1", "title": "Asia"}, parse_item(page), "u", roster)["votes"]
        self.assertEqual(vote["ei"], ["Harinen Ari", "Kaihlaranta Kati"])
        self.assertEqual(vote["names_trimmed"][0]["to"], "Kaihlaranta Kati")
        self.assertEqual(len(vote["names_trimmed"][0]["from"]), 2)
        self.assertNotIn("suspect", vote)


if __name__ == "__main__":
    unittest.main()
