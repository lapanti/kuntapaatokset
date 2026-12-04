"""Tests for the KTweb (Vantaa) engine's text parsers, on text shaped like `pdftotext -layout`
output of a paatokset.vantaa.fi item document."""

import re
import unittest

from kuntapaatokset import ktweb, prosevotes
from kuntapaatokset.config import Municipality

MUNI = Municipality(slug="vantaa", engine="ktweb", host="paatokset.vantaa.fi")
MEETING = {"body": "Kaupunginvaltuusto", "date": "2026-09-21"}

ITEM = """\
             Maankäyttösopimus, Technopolis

VD/1234/10.00.00/2026

PT/JK

Asemakaavan muutoksen nro 002565 ehdotus on ollut kaupunginhallituksen päätöksen 26.1.2026 § 16
mukaisesti nähtävillä. Sopimuksessa sovitaan ICT-
taidot ja takauk-
sen ehdot. Kunnallistekniikan rakentamissopimus liitteenä.

_____

Kaupunginhallitus 7.9.2026 § 20

Kaupunginjohtajan esitys:
Päätetään esittää valtuustolle sopimuksen hyväksymistä.

Käsittely:
Asian käsittelyn aikana jäsen Heli Hakala teki jäsen Mika Kasosen kannattamana seuraavan
muutosesityksen: Sopimuksesta poistetaan kohta 3.

Puheenjohtaja totesi, että asiasta joudutaan äänestämään ja teki seuraavan äänestysesityksen: he, jotka
kannattavat kaupunginjohtajan esitystä, äänestävät jaa ja he, jotka kannattavat Hakalan
muutosesitystä, äänestävät ei. Äänestysesitys hyväksyttiin.

Äänestyksessä annettiin 8 jaa-ääntä (Karinen, Abdi, Tammi, Strohm, Räsänen, Kaukola, Tuomainen,
Rämö) ja 7 ei-ääntä (Hakala, Kasonen, Kivimäki, Niikko, Roininen, Snellman, Vacker). Puheenjohtaja
totesi muutosesityksen tulleen hylätyksi.

Päätös:
Esityksen mukaan.

_____

Kaupunginvaltuusto 21.9.2026 § 5

Kaupunginhallituksen esitys:
Päätetään hyväksyä sopimus.

Käsittely:
Valtuutettu Chau Nguyen teki valtuutettu Minttu Sillanpään kannattamana seuraavan muutosesityksen:
Sopimukseen lisätään kohta 7. Keskustelun aikana valtuutettu
Kasosen esitys: ei kannatettu.

Äänestyksessä annettiin 53 jaa-ääntä, 12 ei-ääntä ja yksi tyhjä-ääni, joten puheenjohtaja totesi
muutosesityksen tulleen hylätyksi.

Päätös:
Hyväksyttiin esitys.

Liitteet
     - Liite 1: Sopimus

Muutoksenhakuohje:       1. Valitusosoitus
"""


class ItemTextTest(unittest.TestCase):
    def test_soft_hyphens_join_but_compound_hyphens_stay(self):
        text = ktweb.item_text(ITEM.encode("utf-8"))
        self.assertIn("takauksen ehdot", text)
        self.assertIn("ICT-taidot", text)


class StageTest(unittest.TestCase):
    def test_dated_prose_is_not_a_stage_header(self):
        preamble, own = ktweb._own_stage(ITEM, MEETING)
        self.assertIn("Kunnallistekniikan rakentamissopimus", preamble)
        self.assertTrue(own.lstrip().startswith("Kaupunginhallituksen esitys:"))

    def test_own_stage_is_the_meetings_date_else_the_last(self):
        _, own = ktweb._own_stage(ITEM, {"date": "2026-09-07"})
        self.assertIn("Kaupunginjohtajan esitys:", own)
        _, own = ktweb._own_stage(ITEM, {"date": "2000-01-01"})
        self.assertIn("Kaupunginhallituksen esitys:", own)

    def test_header_without_section_number(self):
        # Kaupunginhallitus 2.6.2025 (3164072): the lautakunta's stage, then one without "§ n".
        text = (
            "Kaupunkiympäristölautakunta 13.5.2025 § 7\n\nKäsittely:\nÄänestyksessä annettiin 12 jaa-ääntä "
            "(Ahokas) ja 4 ei-ääntä (Karhu).\n\nPäätös:\nHyväksyttiin.\n\n_____\n\n"
            "Kaupunginhallitus 2.6.2025\n\nKaupunginjohtajan esitys:\nPäätetään hyväksyä.\n\nPäätös:\nHyväksyttiin.\n"
        )
        _, own = ktweb._own_stage(text, {"date": "2025-06-02"})
        self.assertNotIn("annettiin", own)
        self.assertEqual(ktweb.parse_item(text, {"date": "2025-06-02"}, [])["votes"], [])

    def test_quoted_document_before_a_label_is_not_a_stage(self):
        # Kaupunginhallitus 1.11.2021 (2341230): a quoted minutes title, then "Päätös:".
        text = (
            "Kaupunginhallitus 1.11.2021 § 4\n\nKaupunginjohtajan esitys:\nPäätetään.\nKäsittely:\n"
            "Merkittiin päätös:\nTarkastuslautakunta pöytäkirja 06.10.2021\nPäätös:\nHyväksyttiin.\n"
        )
        _, own = ktweb._own_stage(text, {"date": "2021-11-01"})
        self.assertIn("Kaupunginjohtajan esitys", own)
        self.assertEqual(ktweb.parse_item(text, {"date": "2021-11-01"}, [])["decision"], "Hyväksyttiin")

    def test_header_that_lost_its_section_sign(self):
        text = (
            "Kaupunginhallitus 18.11.2024 § 24\n\nPäätös:\nHyväksyttiin.\n_____\n\n"
            "Kaupunginvaltuusto 16.12.2024 30\n\nKaupunginhallituksen esitys:\nMerkitään.\n\nPäätös:\nMerkittiin.\n"
        )
        _, own = ktweb._own_stage(text, {"date": "2024-12-16"})
        self.assertIn("Kaupunginhallituksen esitys", own)

    def test_dated_title_without_section_number_is_not_a_stage(self):
        text = "Numera Palvelut Oy:n varsinainen yhtiökokous 21.5.2026\n\nYhtiön kokous pidetään.\n\nPäätös:\nMerkittiin."
        preamble, own = ktweb._own_stage(text, {"date": "2026-05-12"})
        self.assertEqual(preamble, "")
        self.assertIn("Numera Palvelut", own)

    def test_no_header_means_whole_text(self):
        preamble, own = ktweb._own_stage("Päätös:\nTodettiin.\n", MEETING)
        self.assertEqual(preamble, "")
        self.assertIn("Todettiin", own)


class ParseItemTest(unittest.TestCase):
    def test_sections_votes_directions_and_proposals(self):
        p = ktweb.parse_item(ktweb.item_text(ITEM.encode("utf-8")), MEETING, [])
        s = p["sections"]
        self.assertEqual(s["paatosehdotus"], "Päätetään hyväksyä sopimus")
        self.assertEqual(s["paatos"], "Hyväksyttiin esitys")
        self.assertEqual(p["decision"], "Hyväksyttiin esitys")
        # The wrapped "Kasosen esitys:" is prose inside kasittely, not a label.
        self.assertIn("Kasosen esitys: ei kannatettu", s["kasittely"])
        self.assertIn("Sopimus", s["liitteet"])
        self.assertIn("Maankäyttösopimus", s["selostus"])
        self.assertEqual(p["lang"], "fi")
        self.assertTrue(p["prefer_attachment_votes"])
        (vote,) = p["votes"]
        self.assertEqual(vote["totals"], {"jaa": 53, "ei": 12, "tyhja": 1})
        self.assertEqual(vote["jaa"], [])
        self.assertEqual(
            [(x["proposer"], x["kind"]) for x in p["proposals"]],
            [("Chau Nguyen", "vastaehdotus")],
        )

    def test_hallitus_stage_inline_surnames_and_direction(self):
        p = ktweb.parse_item(ktweb.item_text(ITEM.encode("utf-8")), {"date": "2026-09-07"}, [])
        (vote,) = p["votes"]
        self.assertEqual(vote["totals"], {"jaa": 8, "ei": 7, "tyhja": 0})
        self.assertEqual(vote["jaa"][:2], ["Karinen", "Abdi"])
        self.assertEqual(vote["ei"][-1], "Vacker")
        (d,) = p["directions"]
        self.assertEqual(d["jaa_label"], "kaupunginjohtajan esitystä")
        self.assertEqual(d["jaa_kind"], "pohjaehdotus")
        self.assertEqual(d["ei_kind"], "vastaehdotus")
        self.assertIn("annettiin 8 JAA ja 7 EI", d["evidence"])
        # The introduction names the proposer; the order sentence repeats it in the genitive
        # (`source: "order"`), which `crawl` folds into the introduced one via the roster.
        self.assertEqual(
            [(x["proposer"], x["kind"], x["source"]) for x in p["proposals"]],
            [("Heli Hakala", "vastaehdotus", "introduction"), ("Hakalan", "vastaehdotus", "order")],
        )


class MeetingPageTest(unittest.TestCase):
    PAGE = """\
<caption colspan="3"> Kokouksen tiedot: Kaupunginvaltuusto Kaupunginvaltuusto TS, Pöytäkirja 17.11.2025 13:00 </caption>
<tr class="data0"><td class="data" ></td><td class="data" ><a  href="/ktwebscr/fileshow?doctype=3&docid=1">Pöytäkirjan kansilehti</a></td><td class="data" >-</td></tr>
<tr class="data1"><td class="data" >9</td><td class="data" ><a  href="/ktwebscr/fileshow?doctype=3&docid=3263227">Talousarvio 2026</a></td>
<td class="data" ><a href="/ktwebscr/pk_attn_tweb.htm?id=3263227">5 kpl</a></td></tr>
"""

    def test_caption_rows_and_attachment_links(self):
        m = ktweb.parse_meeting(MUNI, self.PAGE)
        self.assertEqual((m["body"], m["doctype"], m["date"]), ("Kaupunginvaltuusto", "Pöytäkirja", "2025-11-17"))
        (item,) = m["items"]  # the cover page has no § and is not an item
        self.assertEqual((item["id"], item["ordinal"], item["title"]), ("3263227", "9", "Talousarvio 2026"))
        self.assertTrue(item["attachments_url"].endswith("pk_attn_tweb.htm?id=3263227"))

    def test_dedupe_body(self):
        self.assertEqual(ktweb._dedupe_body("Kaupunginvaltuusto Kaupunginvaltuusto"), "Kaupunginvaltuusto")
        self.assertEqual(ktweb._dedupe_body("Kaupunginvaltuusto Kaupunginvaltuusto TS"), "Kaupunginvaltuusto")
        self.assertEqual(ktweb._dedupe_body("Svenska kommittén Svenska kommittén"), "Svenska kommittén")
        self.assertEqual(ktweb._dedupe_body("Kaupunginhallitus Iltakoulu"), "Kaupunginhallitus Iltakoulu")
        self.assertEqual(
            ktweb._dedupe_body("Tarkastuslautakunta Tarkastuslautakunnan kokous 7/2022 22.4.2022"),
            "Tarkastuslautakunta",
        )
        self.assertEqual(
            ktweb._dedupe_body(
                "Kaupunkikulttuurin ja hyvinvoinnin lautakunta Kaupunkikulttuurin ja hyvinvoinnin "
                "lautakunnan kokous"
            ),
            "Kaupunkikulttuurin ja hyvinvoinnin lautakunta",
        )
        self.assertEqual(
            ktweb._dedupe_body(
                "Vantaan Suun terveydenhuollon liikelaitoksen johtokunta Suun terveydenhuollon "
                "liikelaitoksen johtokunta"
            ),
            "Vantaan Suun terveydenhuollon liikelaitoksen johtokunta",
        )
        self.assertEqual(
            ktweb._dedupe_body("Kaupunkiympäristölautakunnan lupajaosto Kaupunkiympäristölautakunnan lupajaosto"),
            "Kaupunkiympäristölautakunnan lupajaosto",
        )

    def test_meeting_body_from_stored_caption(self):
        meeting = {"title": "Kokouksen tiedot: Tarkastuslautakunta Tarkastuslautakunnan kokous "
                            "7/2022 22.4.2022, Pöytäkirja 22.4.2022 14:00"}
        self.assertEqual(ktweb.Engine().meeting_body(meeting), "Tarkastuslautakunta")
        self.assertIsNone(ktweb.Engine().meeting_body({"title": None}))

    def test_cover_docid(self):
        self.assertEqual(ktweb.cover_docid(self.PAGE), "1")
        self.assertIsNone(ktweb.cover_docid(self.PAGE.replace("Pöytäkirjan kansilehti", "Kooste")))

    KOOSTE_PAGE = """\
<caption colspan="3"> Kokouksen tiedot: Konsernijaosto Konsernijaosto, Pöytäkirja 4.3.2024 13:00 </caption>
<tr class="data1"><td class="data" colspan="3">Kooste (PDF) » <a href="/ktwebscr/fileshow?doctype=3&docid=777">Konsernijaosto pöytäkirja 04.03.2024 13:00 (J)</a></td></tr>
<tr class="data0"><td class="data" >1</td><td class="data" ><a  href="/ktwebscr/fileshow?doctype=3&docid=12">Kokouksen laillisuus</a></td><td class="data" >-</td></tr>
"""

    def test_participants_fall_back_to_the_kooste_prefix(self):
        from unittest import mock

        from kuntapaatokset.http import prefix_key

        self.assertEqual(ktweb.kooste_docid(self.KOOSTE_PAGE), "777")
        meeting = {"id": "9", "url": "agenda"}
        url = ktweb.file_url(MUNI, "777")
        small, large = (prefix_key(url, n) for n in ktweb.KOOSTE_PREFIXES)
        engine = ktweb.Engine()
        read_text = {"agenda": self.KOOSTE_PAGE}.get
        # Neither prefix cached: unknown, not empty.
        self.assertIsNone(engine.participants(MUNI, meeting, read_text, {}.get))
        # The small prefix lacks the table and the large one has it.
        texts = {b"small": "Sisällysluettelo", b"large": LAUTAKUNTA_COVER}
        with mock.patch.object(ktweb, "kooste_text", lambda data: texts[data]):
            ktweb._KOOSTE_ROWS.clear()
            rows = engine.participants(MUNI, meeting, read_text, {small: b"small", large: b"large"}.get)
            self.assertEqual(rows[0], ("Kähärä Sirkka-Liisa", "puheenjohtaja"))
            ktweb._KOOSTE_ROWS.clear()
            self.assertEqual(engine.participants(MUNI, meeting, read_text, {small: b"small"}.get), [])
        ktweb._KOOSTE_ROWS.clear()

    def test_prefix_pdf_keeps_complete_objects_and_adds_a_page_tree(self):
        data = (b"%PDF-1.6\n1 0 obj <</Type /Page/Contents 2 0 R>> endobj\n"
                b"2 0 obj <</Length 3>> stream\nabc\nendstream endobj\n3 0 obj <</Type /Pa")
        pdf = ktweb.prefix_pdf(data)
        self.assertNotIn(b"3 0 obj", pdf)
        self.assertIn(b"/Kids[1 0 R]/Count 1", pdf)
        self.assertIn(b"/Type/Catalog", pdf)

    def test_page_objects_match_the_single_pattern(self):
        pattern = re.compile(rb"(\d+) 0 obj\s*<<(?:(?!endobj).)*?/Type\s*/Page(?![s\w])", re.DOTALL)
        cases = [
            b"",
            b"1 0 obj<</Type/Page>>endobj",
            b"12 0 obj <</Type /Pages>> endobj 3 0 obj<</Type/Page/X>>endobj",
            b"9 0 obj<</A 1>>stream 5 0 obj<</Type/Page>> endstream endobj",  # header in a stream
            b"7 0 obj<</Type/Pagendobj",  # "/Pag" + "endobj" is no page
            b"7 0 obj<</Type/Pag endobj 8 0 obj<</Type/Page",
            b"x123456 0 obj<</Type/Page>>",
            b"0 0 obj<</Type/Page>>",
            b"1 0 obj<<2 0 obj<</Type/Page>>endobj",
            b"4 0 obj<</Type/Page>>17 0 obj<</Type\n/Page>>endobj 99 0 objx 5 0 obj\n<</Type/Page>>",
        ]
        for data in cases:
            self.assertEqual(ktweb._page_objects(data), pattern.findall(data), data)

    def test_page_objects_linear_in_a_long_digit_run(self):
        # A Kooste stream holds runs of 190 000 digits; the single pattern is quadratic there.
        data = b"1 0 obj<</Length 9>>stream\n" + b"7" * 200_000 + b"\nendstream endobj\n2 0 obj<</Type/Page>>endobj"
        self.assertEqual(ktweb._page_objects(data), [b"2"])


# `pdftotext -layout` of a lautakunta kansilehti (Kaupunkiympäristölautakunta 6.10.2026),
# shortened: presence notes that wrap, an absent member, deputies present in the right
# column, the non-voting rows, a page break inside "Muut osallistujat", then the signatures.
LAUTAKUNTA_COVER = """\
                                                                                Nro 9/2026

  Kaupunkiympäristölautakunnan kokous
  Aika           6.10.2026 klo 16.30–20.19
  Paikka         Lauri Korpisen katu 9, kokoushuone Joki, Tikkurila

  Osallistujat                             Paikalla

Jäsenet                                                       Varajäsenet
Kähärä Sirkka-Liisa, puheenjohtaja                 x          Laaksonen Saija
Lahti Timo, varapuheenjohtaja                      x          Alanne Irina
Ahava Marja                                 x (klo 16.40–     Lepistö Matti
                                          20.19, §:t 3–17)
Ahokas Siri                               x (etäyhteys, klo   Lundström Kenneth               x (klo 18.26–
                                         16.30–18.26, §:t 1                                  20.19, §:t 9–17)
                                                  –9)
Jääskeläinen Jari                                  -          Suursalmi-Seppälä Riikka              x

Kaupunginhallituksen edustaja                                 Kaupunginhallituksen varaedustaja
Kivimäki Otso                                     x           Nummela Nina
Kaupunginhallituksen puheenjohtaja
Kaukola Ulla                                      x
Nuorisovaltuuston edustaja                                    Nuorisovaltuuston varaedustaja
Pyrrö Annika                                      -           Lehtovirta Elmeri                     x

Muut osallistujat
Anttila Tero, apulaiskaupunginjohtaja                     x (klo 16.51–20.19, §:t 3–17)
Perttula Sampo, kaupunkisuunnittelujohtaja, vs.                         x
apulaiskaupunginjohtaja (§:t 1–2)

                                                                                Nro 9/2026

Kotiranta Laura, hallintoasiantuntija, pöytäkirjanpitäjä                x

  Kokouksen laillisuus ja päätösvaltaisuus

  Todettiin.

  Allekirjoitukset

  Puheenjohtaja              Sirkka-Liisa Kähärä
"""

# The hallitus' layout: Roman-numbered vice-chairs, "Läsnä" per column, and a "Varajäsenet"
# column beside the youth council's row.
HALLITUS_COVER = """\
  Osallistujat

Jäsenet                                  Läsnä            Varajäsenet                  Läsnä
Kaukola Ulla, puheenjohtaja              x                Laakso Päivi
Kasonen Mika, I varapuheenjohtaja        x                Forsblom-Prittinen Frida
Tuomainen Anni Juulia                    x                Valtanen Hanna

Nuorisovaltuuston edustaja                                Varajäsenet
Pannu Pravjot                            x                Lehtovirta Elmeri            x

Muut osallistujat                                                                      Läsnä
Rokkanen Sakari, valtuuston puheenjohtaja                                              x (klo 14.27–15.55)
"""

# The valtuusto's layout: members in two "Jäsenet" columns, a lower-case surname particle,
# then a "Varajäsenet" list of its own.
VALTUUSTO_COVER = """\
  Osallistujat

Jäsenet                                Läsnä                Jäsenet                                Läsnä
Tamminen Ida, I varapuheenjohtaja        x (pj klo 22.10-   Lehmuskallio Paula                             x
                                         23.18 § 10-27)
Ahava Marja                                      -          Nguyen Chau                                     x
el Issaoui Naima                                x           Sainio Jari                                     x
Varajäsenet                                                     Läsnä
Heidi Blomberg                                                     x (klo 19.05-23.18 § 5-27)
"""


class ParticipantsTest(unittest.TestCase):
    def test_lautakunta_present_rows_and_roles(self):
        rows = ktweb.parse_participants(LAUTAKUNTA_COVER)
        self.assertEqual(rows[:6], [
            ("Kähärä Sirkka-Liisa", "puheenjohtaja"),
            ("Lahti Timo", "varapuheenjohtaja"),
            ("Ahava Marja", "jäsen"),
            ("Ahokas Siri", "jäsen"),
            ("Lundström Kenneth", "varajäsen"),
            ("Suursalmi-Seppälä Riikka", "varajäsen"),
        ])
        names = [n for n, _ in rows]
        # Absent ("-") and unmarked deputies did not attend.
        for absent in ("Jääskeläinen Jari", "Laaksonen Saija", "Pyrrö Annika", "Nummela Nina"):
            self.assertNotIn(absent, names)
        self.assertIn(("Kivimäki Otso", "kaupunginhallituksen edustaja"), rows)
        self.assertIn(("Kaukola Ulla", "kaupunginhallituksen puheenjohtaja"), rows)
        self.assertIn(("Lehtovirta Elmeri", "nuorisovaltuuston varaedustaja"), rows)
        self.assertIn(("Perttula Sampo", "kaupunkisuunnittelujohtaja, vs. (muu osallistuja)"), rows)
        # Past a page break, and nothing from the signatures.
        self.assertEqual(
            rows[-1], ("Kotiranta Laura", "hallintoasiantuntija, pöytäkirjanpitäjä (muu osallistuja)")
        )

    def test_guest_chairs_are_not_this_bodys_chairs(self):
        # Konsernijaosto: upper-case marks, a "Lisäjäsen" row, and the valtuusto's chairs as guests.
        rows = ktweb.parse_participants("""\
Osallistujat
  Jäsenet                                                             Varajäsenet
  Kasonen Mika, puheenjohtaja                              X          Forsblom-Pirttinen Frida
                                                   (§:t 1-7 & 9-16,
  Eriksson Soile, 1. varapuheenjohtaja                     X          Koskelin Kia

  Lisäjäsen
  Vanhanen Tuomas                                          X          Jääskeläinen Pietari

  Kaupunginvaltuuston puheenjohtajisto
  Rokkanen Sakari, puheenjohtaja                          X
""")
        self.assertEqual(rows, [
            ("Kasonen Mika", "puheenjohtaja"),
            ("Eriksson Soile", "1. varapuheenjohtaja"),
            ("Vanhanen Tuomas", "lisäjäsen"),
            ("Rokkanen Sakari", "puheenjohtaja (kaupunginvaltuuston puheenjohtajisto)"),
        ])
        self.assertEqual(prosevotes.voting_pool(rows), ["Kasonen Mika", "Eriksson Soile"])

    def test_voting_pool_is_members_and_deputies_only(self):
        pool = prosevotes.voting_pool(ktweb.parse_participants(LAUTAKUNTA_COVER))
        self.assertEqual(pool, [
            "Kähärä Sirkka-Liisa", "Lahti Timo", "Ahava Marja", "Ahokas Siri",
            "Lundström Kenneth", "Suursalmi-Seppälä Riikka",
        ])

    def test_hallitus_roman_vice_chair_and_youth_deputy(self):
        rows = ktweb.parse_participants(HALLITUS_COVER)
        self.assertIn(("Kasonen Mika", "I varapuheenjohtaja"), rows)
        self.assertIn(("Lehtovirta Elmeri", "nuorisovaltuuston edustaja (varajäsen)"), rows)
        pool = prosevotes.voting_pool(rows)
        self.assertEqual(pool, ["Kaukola Ulla", "Kasonen Mika", "Tuomainen Anni Juulia"])

    def test_wrapped_deputy_name_is_not_a_header(self):
        # Kaupunginhallitus 8.6.2026: "Frida" wraps onto a line of its own.
        rows = ktweb.parse_participants("""\
  Osallistujat

Jäsenet                                      Läsnä          Varajäsenet           Läsnä
Kasonen Mika, I varapuheenjohtaja                    X      Forsblom-Prittinen
                                                            Frida
Abdi Faysal                                          X      Koskelin Kia
""")
        self.assertEqual(rows, [("Kasonen Mika", "I varapuheenjohtaja"), ("Abdi Faysal", "jäsen")])

    def test_times_as_presence_and_wrapped_roles(self):
        # Tarkastuslautakunta 9.4.2025 (Kooste): times instead of "x", "poissa", roles wrapped.
        rows = ktweb.parse_participants("""\
  Osallistujat

Jäsenet                                      Läsnä            Varajäsenet                         Läsnä
Kaimio Tuire,                                  x              Kauppinen Sirpa
puheenjohtaja
Weckman Markku,                        klo 17.00–18.24,       Aidanjuuri Tanja
varapuheenjohtaja                      klo 18.27–21.10
Mutanen Tuomas                                  -             Friman Reija                          x
Phull Manav                                 poissa            Multala Sari
""")
        self.assertEqual(rows, [
            ("Kaimio Tuire", "puheenjohtaja"),
            ("Weckman Markku", "varapuheenjohtaja"),
            ("Friman Reija", "varajäsen"),
        ])

    def test_abbreviated_chair_roles(self):
        rows = ktweb.parse_participants(
            "Osallistujat\nJäsenet                Varajäsenet\nPalmu Hannu, pj      x\nPirjetä Matti, vpj   x\n"
        )
        self.assertEqual(rows, [("Palmu Hannu", "puheenjohtaja"), ("Pirjetä Matti", "varapuheenjohtaja")])

    def test_valtuusto_two_member_columns(self):
        rows = ktweb.parse_participants(VALTUUSTO_COVER)
        self.assertEqual(rows, [
            ("Tamminen Ida", "I varapuheenjohtaja"),
            ("Lehmuskallio Paula", "jäsen"),
            ("Nguyen Chau", "jäsen"),
            ("el Issaoui Naima", "jäsen"),
            ("Sainio Jari", "jäsen"),
            ("Heidi Blomberg", "varajäsen"),
        ])

    def test_no_table(self):
        self.assertEqual(ktweb.parse_participants("Kokouksen laillisuus\nTodettiin."), [])

    def test_inline_names_resolve_against_the_cover(self):
        (vote,) = ktweb.parse_inline_votes(
            "Äänestyksessä annettiin 1 jaa-ääni (Suursalmi-Seppälä) ja 3 ei-ääntä "
            "(Ahava, Lahti ja Lundström)."
        )
        self.assertEqual(vote["named_by"], "surname")
        prosevotes.resolve_surnames(vote, ktweb.parse_participants(LAUTAKUNTA_COVER))
        self.assertEqual(vote["jaa"], ["Suursalmi-Seppälä Riikka"])
        self.assertEqual(vote["ei"], ["Ahava Marja", "Lahti Timo", "Lundström Kenneth"])
        self.assertEqual(vote["unresolved"], [])

    def test_spaced_hyphen_and_unhyphenated_counts(self):
        # Kasvatuksen ja oppimisen lautakunta 24.1.2022 § 4: four rounds, two written "ei -ääntä".
        votes = ktweb.parse_inline_votes(
            "Äänestys 1: Äänestyksessä annettiin 8 jaa-ääntä ja 7 ei -ääntä. "
            "Äänestys 2: Äänestyksessä annettiin 8 jaa-ääntä ja 7 ei-ääntä. "
            "Äänestys 3: Äänestyksessä annettiin 10 jaa ääntä ja 5 eiääntä."
        )
        self.assertEqual(
            [(v["totals"]["jaa"], v["totals"]["ei"]) for v in votes], [(8, 7), (8, 7), (10, 5)]
        )

    def test_unclosed_voter_list_ends_at_the_sentence(self):
        # Kaupunkiympäristölautakunta 17.1.2023 § 2: the EI list has no closing parenthesis.
        (vote,) = ktweb.parse_inline_votes(
            "Äänestyksessä annettiin 3 jaa-ääntä (Ahokas, Eklund, Aura) ja 2 ei-ääntä "
            "(Hartikainen, Karhu. Puheenjohtaja totesi palautusesityksen tulleen hylätyksi "
            "(ks. liite 2)."
        )
        self.assertEqual(vote["jaa"], ["Ahokas", "Eklund", "Aura"])
        self.assertEqual(vote["ei"], ["Hartikainen", "Karhu"])

    def test_label_first_form(self):
        # Sosiaali- ja terveyslautakunta 14.12.2021.
        (vote,) = ktweb.parse_inline_votes(
            "JAA-ääniä annettiin 3 (Orpana, Hakala, Friman) ja Ei-ääniä 2 (Ibrahim, Letto), "
            "joten pohjaesitys jäi voimaan"
        )
        self.assertEqual(vote["totals"], {"jaa": 3, "ei": 2, "tyhja": 0})
        self.assertEqual(vote["jaa"], ["Orpana", "Hakala", "Friman"])
        self.assertEqual(vote["ei"], ["Ibrahim", "Letto"])
        self.assertEqual(vote["named_by"], "surname")

    def test_closed_list_keeps_an_initial(self):
        (vote,) = ktweb.parse_inline_votes(
            "annettiin 3 jaa-ääntä (Laakso V. Rahkala, Kotiranta) ja 1 ei-ääni (Ahava)."
        )
        self.assertEqual(vote["jaa"], ["Laakso V. Rahkala", "Kotiranta"])
        self.assertEqual(vote["ei"], ["Ahava"])

    def test_another_bodys_fallback_stage_yields_no_votes(self):
        text = (
            "Kaupunkiympäristölautakunta 13.5.2025 § 7\n\nKäsittely:\nÄänestyksessä annettiin 12 jaa-ääntä "
            "(Ahokas) ja 4 ei-ääntä (Karhu).\n\nPäätös:\nHyväksyttiin.\n"
        )
        p = ktweb.parse_item(text, {"date": "2025-06-02", "body": "Kaupunginhallitus"}, [])
        self.assertEqual(p["votes"], [])
        self.assertEqual(p["decision"], "Hyväksyttiin")
        same_body = ktweb.parse_item(text, {"date": "2025-06-02", "body": "Kaupunkiympäristölautakunta"}, [])
        self.assertEqual(len(same_body["votes"]), 1)

    def test_attachments_page_404_keeps_the_item(self):
        import requests

        resp = requests.Response()
        resp.status_code = 404

        def read_text(url):
            raise requests.HTTPError("404", response=resp)

        sources = ktweb.Engine().item_sources(MUNI, {"id": "5", "attachments_url": "a"}, read_text, lambda u: b"%PDF-")
        self.assertEqual(sources, {"document": b"%PDF-", "attachments_page": None})

    def test_named_sides_carry_their_own_direction(self):
        # Tarkastuslautakunta 9.4.2025.
        text = (
            "Juha Järä teki muutosesityksen. Äänestysesitys hyväksyttiin. Pohjaesitys sai 3 ääntä "
            "(Kaimio, Weckman, Friman) ja muutosesitys 2 ääntä (Ahokas, Järä). Puheenjohtaja "
            "totesi pohjaesityksen tulleen hyväksytyksi.\n\nPäätös:\nHyväksyttiin esitys."
        )
        p = ktweb.parse_item(text, {"date": "2025-04-09"}, [])
        (vote,) = p["votes"]
        self.assertEqual((vote["jaa"], vote["ei"], vote["totals"]),
                         (["Kaimio", "Weckman", "Friman"], ["Ahokas", "Järä"], {"jaa": 3, "ei": 2, "tyhja": 0}))
        self.assertTrue(vote["sides_named"])
        self.assertNotIn("direction", vote)  # moved to the positional `directions`
        (d,) = p["directions"]
        self.assertEqual((d["jaa_label"], d["ei_label"], d["winner"], d["source"]),
                         ("Pohjaesitys", "muutosesitys", "jaa", "named_sides"))
        self.assertEqual((d["jaa_kind"], d["ei_kind"]), ("pohjaehdotus", "vastaehdotus"))
        self.assertIn("Pohjaesitys sai 3 ääntä", d["evidence"])

    def test_count_only_tally_is_not_a_surname_vote(self):
        (vote,) = ktweb.parse_inline_votes("annettiin 53 jaa-ääntä, 12 ei-ääntä ja yksi tyhjä-ääni")
        self.assertNotIn("named_by", vote)


if __name__ == "__main__":
    unittest.main()
