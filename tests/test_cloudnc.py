"""CloudNC engine (Vantaan ja Keravan hyvinvointialue): meetings, item panels, roll calls."""

import unittest

from kuntapaatokset import cloudnc, cloudncvotes

MEETING_PAGE = """
<h1>
    Aluevaltuusto, kokous 9.12.2024
</h1>
<h2> Pöytäkirja <span>…</span></h2>
<ul>
<li><a href="/fi-FI/content/18259/13103">§ 73 Kokouksen laillisuus ja päätösvaltaisuus</a></li>
<li><a href="/fi-FI/content/18293/13103">§ 82 Talousarvion 2025 hyväksyminen</a></li>
<li><a href="/fi-FI/content/18293/13103">§ 82 Talousarvion 2025 hyväksyminen</a></li>
</ul>
"""

ITEM_PAGE = """
<h2>§ 82 Talousarvio</h2>
<div id="history-topics-accordion">
<div id="Content_Content_ucTopicHistoryDefaultOrder_lvHistoryTopics_pnlHistoryDescription_0">
<h3>Perustelut</h3><p>Taustaa aiemmasta käsittelystä.</p></div>
<div id="Content_Content_ucTopicHistoryDefaultOrder_lvHistoryTopics_pnlHistoryDecision_0">
<h3>Päätös</h3><p>Aluehallitus esitti hyväksyttäväksi.</p></div>
</div>
<div id="Content_Content_pnlDecisionproposal" class="sortablediv"><h3>Ehdotus</h3>
<p>Aluevaltuusto hyväksyy talousarvion.</p></div>
<div id="Content_Content_pnlDecision" class="sortablediv"><h3>Päätös</h3>
<p>Aluevaltuusto hyväksyi talousarvion.</p></div>
<div id="Content_Content_pnlEventhandling" class="sortablediv"><h3>Kokouskäsittely</h3>
<p>Jokainen muutosesitys äänestetään erikseen.</p>
<p>Äänestys 1:</p><p>Ensin suoritettiin äänestys pohjaehdotuksen ja Funda Demirin 1. muutosesityksen
välillä (S.14). JAA merkitsi pohjaehdotuksen kannattamista ja EI Funda Demirin muutosesityksen
kannattamista.</p>
<p>JAA äänesti 2 aluevaltuutettua, EI äänesti 1 aluevaltuutettua ja 1 aluevaltuutettua äänesti
tyhjää, joten aluevaltuusto hyväksyi pohjaehdotuksen äänin 2-1.</p>
<p>Äänestysluettelo:</p>
<ul><li>JAA:&nbsp;Soile Eriksson, Lauri Kaira</li><li>EI:&nbsp;Suvi Karhu</li>
<li>TYHJÄÄ:&nbsp;Otto Aalto</li></ul>
<p>Äänestys 2:</p><p>Puheenjohtaja totesi: JAA merkitsi sitä, että hyväksytään 5400 euroa.
Ei merkitsi sitä, että ei hyväksytä 5400 euroa.</p>
<p>JAA äänesti 1 aluevaltuutettua ja EI äänesti 2 aluevaltuutettua, joten hylättiin.</p>
<p>Äänestysluettelo:</p>
<ul><li>JAA:&nbsp;Soile Eriksson</li><li>EI:&nbsp;Suvi Karhu ja Lauri Kaira</li></ul>
</div>
<div class="attachments"><h2>Liitteet</h2>
<a href="/download/noname/{abc}/50881" target="_blank">Talousarvio.pdf <span>(pdf,&nbsp;1450 kt)</span></a>
</div>
"""


class CloudncTest(unittest.TestCase):
    def test_meeting_page(self):
        meeting = cloudnc.parse_meeting(MEETING_PAGE)
        self.assertEqual(meeting["body"], "Aluevaltuusto")
        self.assertEqual(meeting["date"], "2024-12-09")
        self.assertEqual(meeting["doctype"], "Pöytäkirja")
        self.assertEqual([i["id"] for i in meeting["items"]], ["13103-18259", "13103-18293"])
        self.assertEqual(meeting["items"][1]["ordinal"], "82")
        self.assertEqual(cloudnc.meeting_id_of(MEETING_PAGE), "13103")

    def test_agenda_heading_carries_a_section_sign(self):
        page = MEETING_PAGE.replace("<h2> Pöytäkirja ", "<h2>\n    § Esityslista\n    ")
        self.assertEqual(cloudnc.parse_meeting(page)["doctype"], "Esityslista")

    def test_item_sections_skip_history(self):
        item = cloudnc.parse_item(ITEM_PAGE)
        self.assertEqual(item["sections"]["paatos"], "Aluevaltuusto hyväksyi talousarvion.")
        # No own Perustelut: the earlier stage's background, never its decision.
        self.assertEqual(item["sections"]["selostus"], "Taustaa aiemmasta käsittelystä.")
        self.assertNotIn("Aluehallitus esitti", item["text"])
        self.assertEqual(item["attachments"][0]["href"], "/download/noname/{abc}/50881")
        self.assertEqual(item["attachments"][0]["size"], "pdf, 1450 kt")

    def test_roll_calls_and_orders(self):
        item = cloudnc.parse_item(ITEM_PAGE)
        first, second = item["votes"]
        self.assertEqual(first["jaa"], ["Soile Eriksson", "Lauri Kaira"])
        self.assertEqual((first["ei"], first["tyhja"]), (["Suvi Karhu"], ["Otto Aalto"]))
        self.assertEqual(first["totals"], {"jaa": 2, "ei": 1, "tyhja": 1})
        self.assertEqual(second["ei"], ["Suvi Karhu", "Lauri Kaira"])
        d1, d2 = item["directions"]
        self.assertEqual((d1["jaa_kind"], d1["ei_kind"]), ("pohjaehdotus", "vastaehdotus"))
        self.assertTrue(d1["evidence"].startswith("Äänestys 1:"))
        self.assertEqual(d2["jaa_label"], "hyväksytään 5400 euroa")
        self.assertEqual(d2["ei_label"], "ei hyväksytä 5400 euroa")
        self.assertEqual(d2["winner"], "ei")

    def test_board_names_in_tally_parentheses(self):
        html = (
            "<p>JAA merkitsi että asian käsittelyä jatketaan ja EI merkitsi X:n esitystä asian "
            "palauttamisesta.</p>"
            "<p>JAA äänesti 2 aluehallituksen jäsentä (Marja Ahava, Juha Suoniemi) ja EI äänesti "
            "1 aluehallituksen jäsentä (Antero Eerola), joten aluehallitus hyväksyi pohjaehdotuksen "
            "äänin 2-1.</p>"
        )
        (vote,), (direction,) = cloudncvotes.parse(html, None)
        self.assertEqual(vote["jaa"], ["Marja Ahava", "Juha Suoniemi"])
        self.assertEqual(vote["ei"], ["Antero Eerola"])
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 1, "tyhja": 0})
        self.assertEqual(direction["jaa_label"], "asian käsittelyä jatketaan")
        self.assertEqual(direction["ei_kind"], "jatkokasittely")

    def test_board_order_forms(self):
        tally = "<p>JAA äänesti 1 aluehallituksen jäsentä (A B) ja EI äänesti 1 aluehallituksen jäsentä (C D).</p>"
        no_ja = "<p>JAA merkitsi pohjaehdotuksen kannattamista EI Antero Eerolan muutosesityksen kannattamista.</p>"
        (_,), (d,) = cloudncvotes.parse(no_ja + tally, None)
        self.assertEqual((d["jaa_kind"], d["ei_kind"]), ("pohjaehdotus", "vastaehdotus"))
        eq = "<p>JAA = Neuvottelusta lähtenyt versio ”X.”</p><p>EI = Pirkko Leton muutosehdotus: ”Ei.”</p>"
        (_,), (d,) = cloudncvotes.parse(eq + tally, None)
        self.assertEqual(d["ei_label"], "Pirkko Leton muutosehdotus: ”Ei.”")
        self.assertEqual(d["ei_kind"], "vastaehdotus")

    def test_order_label_keeps_numbered_subitems(self):
        html = (
            "<p>JAA merkitsi pohjaehdotuksen kannattamista EI Pirkko Leton esityksen kannattamista "
            "(päätökseen 29.1.2025 § 3, Osa- alue 2. Yhteisömuotoinen hätämajoitus.)</p>"
            "<p>JAA äänesti 1 jäsentä (A B) ja EI äänesti 1 jäsentä (C D).</p>"
        )
        _, (d,) = cloudncvotes.parse(html, None)
        self.assertTrue(d["ei_label"].endswith("Osa- alue 2. Yhteisömuotoinen hätämajoitus"))
        self.assertIn("Yhteisömuotoinen hätämajoitus.)", d["evidence"])

    def test_panels_end_at_their_own_div(self):
        page = (
            '<div id="Content_Content_pnlDecision" class="sortablediv"><h3>Päätös</h3>'
            "<div><p>Hyväksyttiin.</p></div></div>"
            '<div class="right-content"><h2>Käsitellyt asiat</h2><a>§ 157 Muu asia</a></div>'
            "<h2> Liitteet suomeksi </h2>"
            '<a href="/download/noname/{x}/1">Liite.pdf</a>'
        )
        item = cloudnc.parse_item(page)
        self.assertEqual(item["sections"]["paatos"], "Hyväksyttiin.")
        self.assertEqual([a["href"] for a in item["attachments"]], ["/download/noname/{x}/1"])

    def test_count_before_colon_and_empty_side(self):
        html = (
            "<p>JAA merkitsi pohjaehdotuksen kannattamista ja EI X:n muutosesityksen kannattamista.</p>"
            "<p>JAA äänesti 0 aluevaltuutettua ja EI äänesti 2 aluevaltuutettua.</p>"
            "<p>Äänestysluettelo:</p><ul><li>JAA 0: -</li><li>EI 2: Suvi Karhu, Otto Aalto</li></ul>"
        )
        (vote,), _ = cloudncvotes.parse(html, None)
        self.assertEqual((vote["jaa"], vote["ei"]), ([], ["Suvi Karhu", "Otto Aalto"]))

    def test_tally_without_list_has_no_names_and_one_order_only(self):
        html = (
            "<p>JAA merkitsi pohjaehdotuksen kannattamista ja EI X:n muutosesityksen kannattamista.</p>"
            "<p>JAA merkitsi pohjaehdotuksen kannattamista ja EI Y:n muutosesityksen kannattamista.</p>"
            "<p>JAA äänesti 3 jäsentä ja EI äänesti 2 jäsentä.</p>"
        )
        votes, directions = cloudncvotes.parse(html, None)
        self.assertEqual(votes[0]["totals"], {"jaa": 3, "ei": 2, "tyhja": 0})
        self.assertEqual(votes[0]["jaa"], [])
        self.assertIsNone(directions[0])  # two orders before one tally: not guessed


if __name__ == "__main__":
    unittest.main()
