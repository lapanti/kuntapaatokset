"""Tests for the KTweb (Vantaa) engine's text parsers, on text shaped like `pdftotext -layout`
output of a paatokset.vantaa.fi item document."""

import unittest

from kuntapaatokset import ktweb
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


if __name__ == "__main__":
    unittest.main()
