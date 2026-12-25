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

    def test_outcomes_in_capitals(self):
        text = SINGLE_LABEL_BEFORE
        for name, outcome in (("Rodriguez Elina", "Jaa"), ("Limnell Jarno", "Ei"), ("Aro Olli", "Tyhjä")):
            line = next(x for x in text.splitlines() if name in x)
            text = text.replace(line, line.replace(outcome, outcome.upper()))
        (vote,) = parse_vote_pdf(text)
        self.assertEqual(vote["jaa"], ["Rodriguez Elina"])
        self.assertEqual(vote["ei"], ["Limnell Jarno"])
        self.assertEqual(vote["tyhja"], ["Aro Olli"])

    def test_an_unread_order_header_is_not_a_voter(self):
        for header in (
            "Jaapohja / Ei Aaltonen 369.12. (tiemaksuja koskevin\n               osin)/ Tyhjä",
            "Jaapohja / Ei\n               Aaltonen 369.12. (tiemaksuja koskevin osin)/ Tyhjä",
            "Jaa lisäys Rodriguez 369.4. Ei vastaan / Tyhjä",
        ):
            first, second = parse_vote_pdf(MULTI.replace("Jaa: Kajava / Ei: vastaan / Tyhjä", header))
            self.assertEqual((first["jaa"], first["ei"]), (["Värmälä Johanna"], ["Cederlöf Karin"]))
            self.assertEqual(first["tyhja"], [], header)
            self.assertEqual(second["tyhja"], ["Ali Habiba"])
            self.assertNotIn("direction", second)  # never guessed

    def test_a_voter_line_with_a_slash_in_the_name_is_kept(self):
        text = SINGLE_LABEL_BEFORE.replace("Aro Olli      ", "Aro Olli / Nores Mia")
        (vote,) = parse_vote_pdf(text)
        self.assertEqual(vote["tyhja"], ["Aro Olli / Nores Mia"])

    def test_no_anchor_means_no_votes(self):
        self.assertEqual(parse_vote_pdf("Kokousasia PDF-muodossa\n"), [])


if __name__ == "__main__":
    unittest.main()


VANTAA_REPORT = """\
Vote name:        JAA=käsittelyn jatkaminen EI=palautus

Vote subject:

Meeting:                        Vantaan valtuuston kokous 17.11.2025
Agenda name:                    § 9 Talousarvio 2026 ja taloussuunnitelma 2026–2029
Total Voting Results

Votes: 4

JAA                                            2           50%
EI                                             1           25%
Tyhjää                                         1           25%
Group Voting Results
kok
JAA                                            1
EI                                             0
Tyhjää                                         1
Individual Voting Results

JAA
Riku Aalto                  sdp
Sirpa Siru Kauppinen        vihr

EI
Juha Järä                   ps
\x0cTyhjää
Paula Lehmuskallio   kok
Vote name:             JAA= pohja EI= Kasonen

Agenda name:           § 6 Talousarvio 2026 / PT
Total Voting Results

Votes: 2

JAA                                   1            50%
EI                                    1            50%
Tyhjää                                0            0%
Individual Voting Results

JAA
Faysal Abdi                 sdp

EI
Mika Kasonen                kok

Not Voted
Tanja Aidanjuuri            ps
"""


VANTAA_FI_REPORT = """\
                                        Äänestys Raportti
                      Kaupunginhallituksen kokous 25.4.2022

Äänestyksen tiedot

Kokous:                           Kaupunginhallituksen kokous 25.4.2022
Aiheen nimi:                  § 13 Vantaan kaupungin
luottamushenkilötoiminnan eettiset periaatteet
Äänestyksen nimi:                 JAA=pohjaesitys EI=Lundell

Äänestyksen kokonais tulokset

                             Kyllä                             2         50%
                             Ei                                2         50%
                             Tyhjää                            0          0%
                             DNPV                              0          0%

Puolueiden äänestys tulokset

     sdp.
                          Kyllä                               1
                          Ei                                  0

Henkilökohtaiset Äänestys tulokset

Kyllä
Abdi                                                      sdp.
Karinen                                                   vas.

Ei
Kärki                                                     ps.
                                        Äänestys Raportti
                      Kaupunginhallituksen kokous 25.4.2022
                                             Sivu 2 / 2
Lundell                                                   .
                                                          ps.
"""

VANTAA_FI_REPORT_VARIANT = """\
Äänestyksen nimi:   Asia 24 JAA=hyväksyminen EI=hylkäys
Aiheen nimi:        § 24 Esimerkki
Äänestyksen kokonaistulokset
Jaa                1     50%
Ei                 1     50%
Tyhjää             0      0%
Puolueiden äänestystulokset
Henkilökohtaiset Äänestystulokset
Jaa
Abdi                      sdp.
Ei
Kärki                     ps.
"""


class VantaaReportTest(unittest.TestCase):
    """Vantaa's KTweb report: `Vote name: JAA=… EI=…`, names "Etunimi Sukunimi" with party."""

    def test_two_votes_with_recorded_parties(self):
        first, second = parse_vote_pdf(VANTAA_REPORT)
        self.assertEqual(first["totals"], {"jaa": 2, "ei": 1, "tyhja": 1})
        self.assertEqual(first["jaa"], ["Riku Aalto", "Sirpa Siru Kauppinen"])
        self.assertEqual(first["ei"], ["Juha Järä"])
        self.assertEqual(first["tyhja"], ["Paula Lehmuskallio"])  # after a page break
        # Positional, aligned with each outcome's names.
        self.assertEqual(first["recorded_parties"]["jaa"], ["sdp", "vihr"])
        self.assertEqual(first["recorded_parties"]["tyhja"], ["kok"])
        self.assertEqual(first["section"], "§ 9")
        d = first["direction"]
        self.assertEqual((d["jaa_label"], d["ei_label"]), ("käsittelyn jatkaminen", "palautus"))
        self.assertEqual(d["ei_kind"], "jatkokasittely")
        self.assertEqual(d["kind"], "procedural_plain")
        self.assertEqual(d["winner"], "jaa")
        self.assertEqual(d["source"], "aanestyslista")
        self.assertIn("äänestysraportti", d["evidence"])
        # The second block never inherits the first block's voters, and 1-1 has no winner.
        self.assertEqual(second["jaa"], ["Faysal Abdi"])
        self.assertEqual(second["ei"], ["Mika Kasonen"])  # "Not Voted" closes the EI list
        self.assertEqual(second["tyhja"], [])
        self.assertEqual(second["recorded_parties"]["ei"], ["kok"])  # not the Not Voted name
        self.assertEqual(second["direction"]["jaa_kind"], "pohjaehdotus")
        self.assertIsNone(second["direction"]["winner"])
        self.assertNotIn("kylla_means_jaa", first)

    def test_finnish_report_surnames_and_party_wrap(self):
        (vote,) = parse_vote_pdf(VANTAA_FI_REPORT)
        self.assertEqual(vote["jaa"], ["Abdi", "Karinen"])
        self.assertEqual(vote["ei"], ["Kärki", "Lundell"])  # page title and page number skipped
        self.assertEqual(vote["recorded_parties"]["jaa"], ["sdp", "vas"])
        self.assertEqual(vote["recorded_parties"]["ei"], ["ps", "ps"])  # "." then "ps." joined
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 2, "tyhja": 0})  # not the "Kyllä 1" per party
        self.assertEqual(vote["section"], "§ 13")
        self.assertEqual(vote["kylla_means_jaa"], "unverified")
        self.assertEqual(vote["direction"]["ei_label"], "Lundell")

    def test_finnish_report_unspaced_headings_jaa_word_and_prefixed_order(self):
        (vote,) = parse_vote_pdf(VANTAA_FI_REPORT_VARIANT)
        self.assertEqual(vote["jaa"], ["Abdi"])
        self.assertEqual(vote["ei"], ["Kärki"])
        self.assertEqual(vote["totals"], {"jaa": 1, "ei": 1, "tyhja": 0})
        self.assertNotIn("kylla_means_jaa", vote)  # printed "Jaa", nothing to verify
        self.assertEqual(vote["direction"]["jaa_label"], "hyväksyminen")

    def test_english_yes_no_report_needs_verifying(self):
        report = (
            "Meeting Report\nKaupunginhallituksen kokous 9.5.2022\n"
            "Vote name:   JAA=muutettu pohjaesitys EI=Rokkasen esitys\n"
            "Total Voting Results\n   Yes     2    50%\n   No      1   25%\n   Abstain  0  0%\n"
            "Individual Voting Results\nYes\nAbdi          sdp.\nKarinen       vas.\n"
            "Meeting Report\nNo\nKasonen       kok.\n"
        )
        (vote,) = parse_vote_pdf(report)
        self.assertEqual((vote["jaa"], vote["ei"]), (["Abdi", "Karinen"], ["Kasonen"]))
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 1, "tyhja": 0})
        self.assertEqual(vote["kylla_means_jaa"], "unverified")

    def test_outcome_words_any_case_and_late_page_titles(self):
        report = (
            "Vote name:   JAA=pohja EI=Saimen\n"
            "Äänestystulokset\n   JAA   1  50%\n   EI    1  50%\n   TYHJÄ  1  0%\n"
            "Äänestystulos ryhmittäin\n"
            "Yksilöidyt äänestystulokset\njaa\nAbdi          sdp.\n"
            "Meeting Report\nKaupunginvaltuuston kokous 27.2.2023\nEI\nKasonen       kok.\n"
            "TYHJÄ\nNiikko        ps.\n"
        )
        (vote,) = parse_vote_pdf(report)
        self.assertEqual(vote["jaa"], ["Abdi"])
        self.assertEqual(vote["ei"], ["Kasonen"])  # the late page title is not a voter
        self.assertEqual(vote["tyhja"], ["Niikko"])
        self.assertEqual(vote["totals"], {"jaa": 1, "ei": 1, "tyhja": 1})
        self.assertNotIn("kylla_means_jaa", vote)

    def test_note_after_the_party(self):
        report = VANTAA_REPORT.replace(
            "Sirpa Siru Kauppinen        vihr\n",
            "Sirpa Siru Kauppinen        vihr (ilmoitti äänen suullisesti)\n",
        )
        first, _ = parse_vote_pdf(report)
        self.assertEqual(first["jaa"], ["Riku Aalto", "Sirpa Siru Kauppinen"])
        self.assertEqual(first["recorded_parties"]["jaa"], ["sdp", "vihr"])

    def test_a_note_that_the_member_did_not_vote(self):
        for note in ("(ei äänestänyt)", "(Poissa)"):
            report = VANTAA_REPORT.replace(
                "Sirpa Siru Kauppinen        vihr\n", f"Sirpa Siru Kauppinen        vihr {note}\n"
            )
            first, _ = parse_vote_pdf(report)
            self.assertEqual(first["jaa"], ["Riku Aalto"], note)

    def test_party_codes(self):
        from kuntapaatokset.votepdf import _party_code

        self.assertEqual(_party_code("sdp."), "sdp")
        self.assertEqual(_party_code("sd"), "sdp")
        self.assertEqual(_party_code("SFP"), "rkp")
        self.assertEqual(_party_code("vkk"), "vkk")
        self.assertIsNone(_party_code("."))

    def test_report_title_is_a_vote_attachment(self):
        self.assertTrue(is_vote_attachment("Äänestysraportti kv 17.11.2025 § 9"))
        self.assertTrue(is_vote_attachment("Äänestysraportti KH 4.11.2025 § 6 Kasonen"))
        self.assertTrue(is_vote_attachment("§ 6 äänestykset"))
        self.assertTrue(is_vote_attachment("§ 15 äänestysraportti"))
        self.assertFalse(is_vote_attachment("Äänestysalueet 2027"))
        self.assertFalse(is_vote_attachment("Talousohjelman hyväksyminen pöytäkirjalausumat"))
