"""Vantaa's 2021 seat-grid äänestysliite and the resolution of each seat's voter."""

import unittest

from kuntapaatokset import seatgrid, votepdf

# `pdftotext -layout` of Kaupunkikulttuurilautakunta 12.10.2021 § 7, äänestysliite 1, shortened.
GRID = """\
Kaupunkikulttuurilautakunnan äänestysliite 2021–2025

KAUPUNKIKULTTUURILAUTAKUNNAN KOKOUS 12.10.2021 asia 7 / § 7, äänestysliite 1


 Jäsen                   Varajäsen              JAA         EI          TYHJÄ   POISSA

 Aidanjuuri-Niemi,       Heikkinen, Minna       X
 Tanja
 Hall, Anu               Kostiainen, Emilia                 X

 Hoviniemi, Matilda      Partanen, Matti-       X
                         Jussi
 Kaimio, Tuire           Kallio-Ouvinen, Mar-   X
                         jukka
 Kähärä, Sirkka-Liisa,   Uskola, Nina                       X
 pj
 Norres, Lars, vpj       Pylsy, Anniina                                         X

 Yhteensä                                       3           2




JAA = POHJAESITYS
EI = MUUTOSESITYS
"""

# Vapaa-ajan lautakunta 17.8.2021 § 8: first name first, a wrapped surname.
GRID_FIRST_NAME_FIRST = """\
 Jäsen                  Varajäsen          JAA     EI   TYHJÄ   POISSA

 Funda Demiri           Tuomas Suihkonen           X

 Marjukka Kallio-       Tuija Lindfors        X
 Ouvinen
 Yhteensä                                     1    1
JAA = POHJAESITYS
EI = MUUTOSESITYS
"""


class SeatGridTest(unittest.TestCase):
    def test_rows_wraps_totals_and_legend(self):
        (vote,) = votepdf.parse_vote_pdf(GRID)
        self.assertEqual(vote["named_by"], "seat")
        self.assertEqual(vote["totals"], {"jaa": 3, "ei": 2, "tyhja": 0})
        seats = vote["seats"]
        self.assertEqual(seats[0], {"member": "Aidanjuuri-Niemi Tanja", "deputy": "Heikkinen Minna", "outcome": "jaa"})
        self.assertEqual(seats[2]["deputy"], "Partanen Matti-Jussi")
        self.assertEqual(seats[3]["deputy"], "Kallio-Ouvinen Marjukka")
        self.assertEqual(seats[4]["member"], "Kähärä Sirkka-Liisa")  # ", pj" dropped
        self.assertEqual(len(seats), 5)  # the POISSA seat cast no vote
        self.assertEqual(len(vote["jaa"]), 3)
        self.assertEqual(vote["ei"], ["Hall Anu / Kostiainen Emilia", "Kähärä Sirkka-Liisa / Uskola Nina"])
        d = vote["direction"]
        self.assertEqual((d["jaa_label"], d["ei_label"], d["winner"]), ("POHJAESITYS", "MUUTOSESITYS", "jaa"))

    def test_first_name_first_and_wrapped_surname(self):
        (vote,) = votepdf.parse_vote_pdf(GRID_FIRST_NAME_FIRST)
        self.assertEqual([s["member"] for s in vote["seats"]], ["Funda Demiri", "Marjukka Kallio-Ouvinen"])
        self.assertEqual(vote["totals"], {"jaa": 1, "ei": 1, "tyhja": 0})

    def test_grid_states_its_meeting(self):
        self.assertEqual(votepdf.report_meeting_date(GRID), "12.10.2021")

    def test_attachment_titles(self):
        self.assertTrue(votepdf.is_vote_attachment("Kaupunkikulttuurilautakunnan äänestysliite 1 asia 7"))
        self.assertTrue(votepdf.is_vote_attachment("§ 8 Vapaa-ajan lautakunnan äänestysliite_170821"))


class ResolveSeatsTest(unittest.TestCase):
    def test_voter_is_whichever_of_the_two_attended(self):
        (vote,) = votepdf.parse_vote_pdf(GRID)
        present = [
            "Aidanjuuri-Niemi Tanja",          # member only
            "Kostiainen Emilia",               # deputy only
            "Hoviniemi Matilda", "Partanen Matti-Jussi",  # both: one left, one arrived
            # Kaimio and Uskola/Kähärä: neither listed
        ]
        seatgrid.resolve_seats(vote, present)
        self.assertEqual(vote["jaa"][0], "Aidanjuuri-Niemi Tanja")
        self.assertEqual(vote["ei"][0], "Kostiainen Emilia")
        self.assertEqual(vote["unresolved"], [
            "Hoviniemi Matilda / Partanen Matti-Jussi",
            "Kaimio Tuire / Kallio-Ouvinen Marjukka",
            "Kähärä Sirkka-Liisa / Uskola Nina",
        ])
        self.assertEqual(vote["seats"][0]["voter"], "member")
        self.assertEqual(vote["seats"][1]["voter"], "deputy")

    def test_name_order_does_not_matter(self):
        (vote,) = votepdf.parse_vote_pdf(GRID_FIRST_NAME_FIRST)
        seatgrid.resolve_seats(vote, ["Demiri Funda", "Lindfors Tuija"])
        self.assertEqual(vote["ei"], ["Funda Demiri"])
        self.assertEqual(vote["jaa"], ["Tuija Lindfors"])
        self.assertEqual(vote["unresolved"], [])

    def test_no_list_resolves_nothing(self):
        (vote,) = votepdf.parse_vote_pdf(GRID_FIRST_NAME_FIRST)
        seatgrid.resolve_seats(vote, None)
        self.assertEqual(len(vote["unresolved"]), 2)


if __name__ == "__main__":
    unittest.main()
