"""Tests for the äänestyslista PDF reader, on text as `pdftotext -layout` emits it.

Fixtures are trimmed from real Espoo Valtuusto reports (June–September 2026) and keep the
three layouts the record has: header on the line before "Äänestys:", header after
"Äänestys:" with labels before the outcome word, and two numbered votes in one report.
"""

import unittest

from kuntapaatokset.votepdf import is_vote_attachment, parse_vote_pdf

SINGLE_LABEL_AFTER = """\
Cloudmeeting                              Äänestystulosraportti

Äänestystulosraportti

Toimielin               Valtuusto - Fullmäktige
Kokous                  Valtuusto 08.06.2026

§ 84                    Tuloveroprosentti ja kiinteistöveroprosentit vuodelle
                        2027

                        Jaa: Kh / Ei: Saarentaus 6.1/ Tyhjä

Äänestys:

                        Annettuja ääniä yhteensä   5

                        Äänet vaihtoehdoittain

                        Jaa                        3
                        Ei                         2
                        Tyhjä                      0

                        Äänet äänestäjittäin

                        Rodriguez Elina            Ei
                        Saarentaus Elina           Ei
                        Paldanius Martti           Jaa
af Hällström Nina        Jaa
Särkijärvi Jouni J.      Jaa
"""

SINGLE_LABEL_BEFORE = """\
§ 130                   Valtuustoaloite melun ja rauhattomuuden
                        vähentämiseksi

                        Palautus Jaa / käsittely jatkuu Ei / Tyhjä

                        Annettuja ääniä yhteensä   3

                        Äänet vaihtoehdoittain

                        Jaa                        1
                        Ei                         1
                        Tyhjä                      1

                        Äänet äänestäjittäin

                        Rodriguez Elina            Jaa
                        Limnell Jarno              Ei
                        Aro Olli                   Tyhjä
"""

MULTI = """\
§ 118                   Valtuustoaloite Espoon nuorisotilojen pakollisesta
                        jäsenkorttikäytännöstä

1. Äänestys:            Jaa: Värmälä / Ei: vastaan/ Tyhjä

                        Annettuja ääniä yhteensä   2

                        Äänet vaihtoehdoittain

                        Jaa                        1
                        Ei                         1
                        Tyhjä                      0

                        Äänet äänestäjittäin

                        Cederlöf Karin             Ei
                        Värmälä Johanna            Jaa

2. Äänestys:   Jaa: Kajava / Ei: vastaan / Tyhjä

               Annettuja ääniä yhteensä   2

               Äänet vaihtoehdoittain

               Jaa                        0
               Ei                         1
               Tyhjä                      1

               Äänet äänestäjittäin

Gestrin Christina        Ei
Ali Habiba    Tyhjä
"""


class VotePdfTest(unittest.TestCase):
    def test_attachment_titles(self):
        for title in ("Äänestyslista § 85", "Äänestyslistat § 118", "Äänestysraportti § 84",
                      "Äänestyslista § 85 Saarentaus"):
            self.assertTrue(is_vote_attachment(title), title)
        for title in ("Liite 1 kaava", "Äänestysjärjestys", None, ""):
            self.assertFalse(is_vote_attachment(title), title)

    def test_header_before_aanestys_line(self):
        (vote,) = parse_vote_pdf(SINGLE_LABEL_AFTER)
        self.assertEqual(vote["totals"], {"jaa": 3, "ei": 2, "tyhja": 0})
        self.assertEqual(vote["ei"], ["Rodriguez Elina", "Saarentaus Elina"])
        self.assertEqual(vote["jaa"], ["Paldanius Martti", "af Hällström Nina", "Särkijärvi Jouni J."])
        self.assertEqual(vote["section"], "§ 84")
        self.assertEqual(vote["source"], "aanestyslista")
        d = vote["direction"]
        self.assertEqual((d["jaa_label"], d["ei_label"]), ("Kh", "Saarentaus 6.1"))
        self.assertEqual(d["jaa_kind"], "pohjaehdotus")
        self.assertEqual(d["kind"], "substantive")
        self.assertEqual(d["winner"], "jaa")
        self.assertEqual(d["source"], "aanestyslista")
        self.assertIn("Jaa: Kh / Ei: Saarentaus 6.1", d["evidence"])
        self.assertIn("§ 84", d["evidence"])

    def test_label_before_outcome_word(self):
        (vote,) = parse_vote_pdf(SINGLE_LABEL_BEFORE)
        self.assertEqual(vote["tyhja"], ["Aro Olli"])
        d = vote["direction"]
        self.assertEqual((d["jaa_label"], d["ei_label"]), ("Palautus", "käsittely jatkuu"))
        self.assertEqual(d["jaa_kind"], "jatkokasittely")
        self.assertEqual(d["kind"], "procedural_plain")
        self.assertIsNone(d["winner"])  # 1-1: no side has more votes

    def test_header_without_colons(self):
        text = SINGLE_LABEL_BEFORE.replace(
            "Palautus Jaa / käsittely jatkuu Ei / Tyhjä", "Jaa Pohja / Ei Nevanlinna / Tyhjä"
        )
        (vote,) = parse_vote_pdf(text)
        d = vote["direction"]
        self.assertEqual((d["jaa_label"], d["ei_label"]), ("Pohja", "Nevanlinna"))
        self.assertEqual(d["jaa_kind"], "pohjaehdotus")

    def test_mixed_header_forms(self):
        for header, labels in (
            ("Jaa esittelijä/ Partanen Ei / Tyhjä", ("esittelijä", "Partanen")),
            ("Jaa Esittelijä / Partanen 2. Ei / Tyhjä", ("Esittelijä", "Partanen 2")),
            ("Jaa pöydälle / vastaan Ei / Tyhjä", ("pöydälle", "vastaan")),
            ("KH Jaa / Kajava EI / Tyhjä", ("KH", "Kajava")),
        ):
            text = SINGLE_LABEL_BEFORE.replace("Palautus Jaa / käsittely jatkuu Ei / Tyhjä", header)
            (vote,) = parse_vote_pdf(text)
            d = vote["direction"]
            self.assertEqual((d["jaa_label"], d["ei_label"]), labels, header)

    def test_two_votes_in_one_report(self):
        first, second = parse_vote_pdf(MULTI)
        self.assertEqual(first["totals"], {"jaa": 1, "ei": 1, "tyhja": 0})
        self.assertEqual(first["jaa"], ["Värmälä Johanna"])
        self.assertEqual(first["direction"]["jaa_label"], "Värmälä")
        self.assertEqual(second["totals"], {"jaa": 0, "ei": 1, "tyhja": 1})
        self.assertEqual(second["ei"], ["Gestrin Christina"])
        self.assertEqual(second["tyhja"], ["Ali Habiba"])
        self.assertEqual(second["direction"]["jaa_label"], "Kajava")
        # The second block never inherits the first block's header or voters.
        self.assertEqual(second["jaa"], [])

    def test_substitutes_page_breaks_and_uppercase_header(self):
        text = """\
7                          Rasismin vastainen sitoumus
JAA: Palautus / EI: Jatkuu / Tyhjää
Annettuja ääniä yhteensä   3
Ei äänestänyt              1
Äänet vaihtoehdoittain
Ei                         2
Jaa                        1
Tyhjä                      0
Äänet äänestäjittäin
Laiho Mia          (Ei äänestänyt)
Hellström Martti (Guzenina Jaa
Maria)
Kling Eero (Nores Mia)     Ei
Hertell Sirpa              Ei
(Sammallahti Tere)
\x0c2. Äänestys:   Jaa Keronen 7.4 / Ei vastaan / Tyhjä
               Annettuja ääniä yhteensä    1
               Äänet vaihtoehdoittain
               Ei                          1
               Jaa                         0
               Tyhjä                       0
               Äänet äänestäjittäin
               Limnéll Jarno               Ei
"""
        first, second = parse_vote_pdf(text)
        self.assertEqual(first["jaa"], ["Hellström Martti"])
        self.assertEqual(first["ei"], ["Kling Eero", "Hertell Sirpa"])
        self.assertEqual(first["totals"], {"jaa": 1, "ei": 2, "tyhja": 0})
        self.assertEqual(first["direction"]["jaa_label"], "Palautus")
        self.assertEqual(first["direction"]["ei_label"], "Jatkuu")
        self.assertIsNone(first.get("section"))
        self.assertEqual(second["ei"], ["Limnéll Jarno"])
        self.assertEqual(second["direction"]["jaa_label"], "Keronen 7.4")

    def test_no_anchor_means_no_votes(self):
        self.assertEqual(parse_vote_pdf("Kokousasia PDF-muodossa\n"), [])


if __name__ == "__main__":
    unittest.main()
