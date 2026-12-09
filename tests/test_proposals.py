"""Proposals made during handling: the forms the minutes use, and what must not count.

Fixtures are trimmed from the minutes; the item each comes from is named beside it."""

import unittest

from kuntapaatokset import crawl
from kuntapaatokset.parse import parse_item, parse_proposals
from kuntapaatokset.roster import Roster


def _one(kasittely: str) -> dict:
    proposals = parse_proposals(kasittely)
    assert len(proposals) == 1, proposals
    return proposals[0]


def _apply(kasittely: str, roster: dict | None = None, participants=None) -> dict:
    page = (
        "<html><head><title>Kunnanhallitus Pöytäkirja 30.03.2026</title></head><body>"
        f'<div class="data">Käsittely {kasittely}</div><div class="footer"></div></body></html>'
    )
    ctx = {"meeting": participants or [], "term": [], "aliases": {}}
    return crawl.apply_item(
        {"id": "1-1", "title": "Asia"}, parse_item(page), "u", Roster(roster or {}), participants=lambda: ctx
    )


# 20262270-5, kunnanhallitus 30.3.2026.
KH_20262270_5 = (
    "Puheenjohtaja julisti keskustelun päättyneeksi ja teki seuraavan palautusehdotuksen: "
    "Palautusesitys (Sahiluoma Anna): Kunnanhallitus palauttaa selvityksen uudelleen "
    "valmisteltavaksi. Palautuksen aikana selvityksen sisältö tarkastetaan. Palautusesitystä "
    "kannattivat Ulf Kjerin, Linda Basilier, Viveca Lindgren, Kim Åström, Urho Blom, Jani "
    "Kähkönen, Outi Saloranta-Eriksson, Sanni Jäppinen, Jaakko Kallio ja Kim Liljequist. "
    "Puheenjohtajan tiedustellessa palautusesitys hyväksyttiin yksimielisesti"
)
# 20221270-5, kunnanhallitus 7.11.2022.
KH_20221270_5 = (
    "Keskustelun aikana jäsen Anna Sahiluoma jätti seuraavan pöydällejättö ehdotuksen: Esitän, "
    "että pöydätään ja käsitellään rekrytoinnit osana talousarvioneuvotteluja. Anna Sahiluoman "
    "ehdotusta kannattivat Timo Haapaniemi, Antti Kilappa, Kim Åström ja Piia Aallonharja. "
    "Ehdotusta ei hyväksytty yksimielisesti joten puheenjohtaja ilmoitti että asiasta on "
    "äänestettävä. Puheenjohtaja ehdotti, että asiasta äänestetään niin, että ne jotka kannattavat "
    "asian jatkokäsittelyä äänestävät JAA, ja ne jotka kannattavat Anna Sahiluoman ehdotusta "
    "että asia jätetään pöydälle äänestävät EI."
)
# 20262386-10, kunnanhallitus 31.8.2026: no stop word within 900 characters of the text.
KH_20262386_10 = (
    "Kunnanjohtaja Virpi Sailas esitteli asiaa. Keskustelun aikana puheenjohtaja Anna Sahiluoma "
    "teki seuraavan muutosehdotuksen päätösehdotuksen 1 kohdan osalta: Kunnanhallitus päättää: "
    "1. hyväksyä liitteen mukaiset tavoitteet kärkien 1 ja 4 osalta 2. olla hyväksymättä "
    + "tavoitteita kärkien 2 ja 3 osalta, koska ne eivät vastaa yhdessä sopimia painopisteitä " * 12
    + "Muutosehdotusta kannattivat Sanni Jäppinen, Kim Åström, Viveca Lindgren, Jani Kähkönen ja "
    "Urho Blom. Kunnanhallitus hyväksyi yksimielisesti puheenjohtajan Anna Sahiluoman tekemän "
    "muutosehdotuksen."
)
# 20251944-3, kunnanvaltuusto 3.2.2025: a passive introduction, then the header.
KV_20251944_3 = (
    "Puheenjohtaja julisti keskustelun päättyneeksi ja totesi, että keskustelun aikana on jätetty "
    "palautusehdotus, muutos- ja evästysehdotuksia seuraavasti: Palautusesitys (Purra Riikka): "
    "Ohjelma palautetaan valmisteluun niin, että se korostaa enemmän kotouttamisen velvoittavuutta. "
    "Palautusehdotusta kannattivat Jani Ekman, Piia Aallonharja ja Kim Åström. Palautusehdotusta "
    "ei hyväksytty yksimielisesti, joten puheenjohtaja ilmoitti että asiasta on äänestettävä."
)
# 2023199-19, Länsi-Uusimaa aluehallitus 29.5.2023: surnames only.
AH_2023199_19 = (
    "Käsittelyn aikana jäsen Sahiluoma ehdotti, että asia palautetaan valmisteluun. Jäsen "
    "Rehn-Kivi kannatti jäsen Sahiluoman palautusehdotusta. Puheenjohtaja julisti keskustelun "
    "päättyneeksi."
)
AH_PARTICIPANTS = [("Laiho Mia", "puheenjohtaja"), ("Sahiluoma Anna", "jäsen"), ("Rehn-Kivi Satu", "jäsen")]


class ProposalFormsTest(unittest.TestCase):
    def test_bracketed_name_header(self):
        p = _one(KH_20262270_5)
        self.assertEqual((p["proposer"], p["kind"]), ("Sahiluoma Anna", "palautusehdotus"))
        self.assertTrue(p["text"].startswith("Kunnanhallitus palauttaa selvityksen"))
        self.assertNotIn("kannattivat", p["text"])

    def test_header_after_passive_introduction(self):
        p = _one(KV_20251944_3)
        self.assertEqual((p["proposer"], p["kind"]), ("Purra Riikka", "palautusehdotus"))
        self.assertTrue(p["text"].startswith("Ohjelma palautetaan valmisteluun"))

    def test_split_tabling_noun(self):
        proposals = parse_proposals(KH_20221270_5)
        p = next(p for p in proposals if p["source"] == "introduction")
        self.assertEqual((p["proposer"], p["kind"]), ("Anna Sahiluoma", "poydallepanoehdotus"))
        self.assertTrue(p["text"].startswith("Esitän, että pöydätään"))

    def test_long_text_is_cut_not_dropped(self):
        p = _one(KH_20262386_10)
        self.assertEqual((p["proposer"], p["kind"]), ("Anna Sahiluoma", "vastaehdotus"))
        self.assertLessEqual(len(p["text"]), 900)

    def test_esitti_etta_return(self):
        # 20262412-7, kunnanvaltuusto 19.10.2026.
        p = _one("Kunnanhallituksen puheenjohtaja Anna Sahiluoma esitti, että kunnanhallitus pyytää asian palauttamista")
        self.assertEqual((p["proposer"], p["kind"]), ("Anna Sahiluoma", "palautusehdotus"))

    def test_genitive_header_ponsi(self):
        # 20221238-5, kunnanvaltuusto 24.10.2022.
        text = (
            "Puheenjohtajan Anders Adlercreutzin ponsiehdotus: Luoman OYK palautetaan toteutuskoriin "
            "heti kun kaavoitusresurssit sen sallivat. Ponsiehdotusta kannattivat Kim Åström ja Ulf Kjerin."
        )
        item = _apply(text, {"Adlercreutz Anders": "rkp"})
        (p,) = item["proposals"]
        self.assertEqual((p["proposer"], p["kind"], p["party"]), ("Anders Adlercreutz", "ponsiehdotus", "rkp"))
        self.assertEqual(p["proposer_written"], "Anders Adlercreutzin")

    def test_genitive_header_with_gradation_and_number(self):
        # 20221291-8: "Anneli Granströmin muutosehdotus (109.1)" with no colon; Kilappa -> Kilapan.
        text = (
            "Anneli Granströmin muutosehdotus (109.1) Maahanmuuttokoordinaattorin virkaa ei perusteta. "
            "Muutosehdotusta kannattivat Riikka Purra ja Matti Kaurila. Antti Kilapan ponsiehdotus: "
            "Koulujen väistötilat selvitetään."
        )
        item = _apply(text, {"Granström Anneli": "ps", "Kilappa Antti": "kok"})
        self.assertEqual([p["proposer"] for p in item["proposals"]], ["Anneli Granström", "Antti Kilappa"])

    def test_surname_only_resolved_from_participants(self):
        (p,) = _apply(AH_2023199_19, participants=AH_PARTICIPANTS)["proposals"]
        self.assertEqual((p["proposer"], p["proposer_written"], p["kind"]), ("Sahiluoma Anna", "Sahiluoma", "palautusehdotus"))

    def test_two_texts_by_one_proposer_are_two_proposals(self):
        # 20262403-6: Kaurila's separate budget amendments.
        text = (
            "Matti Kaurila teki seuraavan muutosehdotuksen: ”Muutetaan tonttien määrä 20 tavoitteeseen 50.” "
            "Ehdotusta kannattivat Kim Åström ja Piia Aallonharja. Matti Kaurila teki seuraavan "
            "muutosehdotuksen: ”Avustusmäärärahoista kohdistetaan VPK-kiinteistöille 30 000 euroa.” "
            "Ehdotusta kannatti Urho Blom."
        )
        self.assertEqual(len(parse_proposals(text)), 2)


class NotAProposalTest(unittest.TestCase):
    def test_nomination(self):
        # 20221193-6.
        self.assertEqual(parse_proposals("Keskustelun aikana jäsen Kim Åström ehdotti että uudeksi varajäseneksi valitaan Leena Virkki"), [])

    def test_voting_order(self):
        text = (
            "Puheenjohtaja ehdotti, että asiasta äänestetään niin, että ne jotka kannattavat asian "
            "jatkokäsittelyä äänestävät JAA, ja ne jotka kannattavat asian palauttamista äänestävät EI."
        )
        self.assertEqual([p for p in parse_proposals(text) if p["source"] != "order"], [])

    def test_nomination_header(self):
        self.assertEqual(parse_proposals("Nimeämisesitys (Kok / Urho Blom): Urho Blom"), [])


if __name__ == "__main__":
    unittest.main()
