"""No wrong person: proposer, seconder and side attributions the review of PR #3 found false.

Each fixture is the minutes' own text, whitespace and PDF breaks included; the item it comes
from is named beside it. The rule throughout: a miss is acceptable, a wrong person is not."""

import unittest

from kuntapaatokset import person
from kuntapaatokset.parse import parse_proposals
from tests.test_person import _direction
from tests.test_proposals import _apply

# 20221158-5, yhdyskuntatekniikan lautakunta: proposals numbered (8), (9), (10); the vote
# labels and the adoption sentence repeat the genitive with the number.
YTL_20221158_5 = (
    'Lausunnon 2.sivu ensimmäisen kappaleen loppu. Ronja Karkinen ja Saara Brax kannattivat '
    "Sanni Jäppisen lisäysehdotusta . Yhdyskuntatekniikan lautakunta hyväksyi yksimielisesti "
    "Sanni Jäppisen lisäysehdotuksen ( 8). 9. Ronja Karki s en lisäysehdotus : Kirkkonummi on "
    "hiilineutraalit kunnat -verkoston jäsen ja sitoutunut vähentämään hiilidioksidipäästöjään. "
    "Sanni Jäppinen ja Pekka Jäppinen kannattivat Karkisen ehdotusta. Puheenjohtaja totesi, että "
    "ehdotusta (9) oli kannatettu, mutta koska lautakunta ei kannattanut sitä yk simielisesti, "
    "ehdotuksesta pitää äänestää. Puheenjohtaja ehdotti seuraavan äänestysjärjestyksen: JAA = "
    "pohjaehdotus , EI = Ronja Karkisen muutosehdotus ( 9 ) . Lautakunta hyväksyi "
    "äänestysjärjestyksen. Sähköisesti toimitetussa äänestyksessä annettiin 5 JAA -ääntä"
)

# 20241829-3, yhdyskuntatekniikan lautakunta: numbered amendments, the seconder by surname
# before the verb and the proposer in the genitive after it.
YTL_20241829_3 = (
    "Puheenjohtaja totesi kysyttäessä, että muutosesitys hyväksyttiin yksimielisesti. nro. 6 Kim "
    "Åströmin muutosesitys: Sundsbergin osayleiskaava: Hankekorttiin termimuutos "
    "”pikkukaupunki”=>”asuinalue” (esiintyy kahdesti kertaa) Valtanen kannatti Åströmin "
    "muutosesitystä. Puheenjohtaja totesi kysyttäessä, että muutosesitys hyväksyttiin "
    "yksimielisesti. nro. 7 Kim Åströmin muutosesitys: Hankekortti, toinen sarake, alin kappale, "
    "ensimmäinen lause muotoon. Valtanen kannatti Kim Åströmin muutosesitystä. Puheenjohtaja totesi "
    "kysyttäessä, että muutosesitys hyväksyttiin yksimielisesti."
)


class GenitiveHeaderTest(unittest.TestCase):
    def test_narrative_and_vote_label_are_not_headers(self):
        proposals = [p for p in parse_proposals(YTL_20221158_5) if p["source"] != "order"]
        # "hyväksyi yksimielisesti Sanni Jäppisen lisäysehdotuksen ( 8). 9. Ronja Karki s en
        # lisäysehdotus :" gave Karkinen's text to Sanni Jäppinen, and "EI = Ronja Karkisen
        # muutosehdotus ( 9 ) . Lautakunta hyväksyi …" made a proposal of the narrative.
        # Karkinen's header is split by the PDF ("Karki s en"): missed, never misattributed.
        self.assertEqual(proposals, [])

    def test_numbered_headers_keep_their_own_texts(self):
        proposals = [p for p in parse_proposals(YTL_20241829_3) if p["source"] != "order"]
        self.assertEqual([(p["proposer"], p["source"]) for p in proposals],
                         [("Kim Åströmin", "header"), ("Kim Åströmin", "header")])
        self.assertTrue(proposals[0]["text"].startswith("Sundsbergin osayleiskaava"))
        self.assertTrue(proposals[1]["text"].startswith("Hankekortti"))

    def test_role_word_marks_a_header_after_a_roll_call(self):
        # 20221236-3: the header follows the "Poissa:" list with no period in between.
        text = ("JAA äänestivät Jäntti Maija , Björk Tony ja Frantsi-Lankia Marjut Poissa: Kari Marko "
                "Jäsen Saara Huhmarniemen muutosehdotus: Pieni muutos: Killinmäki Killinmäen "
                "asemakaavahanke siirretään odotuskoriin. Puheenjohtaja totesi …")
        proposals = [p for p in parse_proposals(text) if p["source"] != "order"]
        self.assertEqual([(p["proposer"], p["source"]) for p in proposals],
                         [("Saara Huhmarniemen", "header")])
        # The same words as a vote label are not a header.
        self.assertEqual([p for p in parse_proposals("EI = Jäsen Saara Huhmarniemen muutosehdotus: x")
                          if p["source"] != "order"], [])


class SubjectSeconderTest(unittest.TestCase):
    def test_surname_subject_is_the_seconder_and_the_genitive_the_proposer(self):
        proposals = [p for p in parse_proposals(YTL_20241829_3) if p["source"] != "order"]
        # "Valtanen kannatti Kim Åströmin muutosesitystä": Åström never seconds his own proposal.
        self.assertEqual([p["seconders"] for p in proposals], [["Valtanen"], ["Valtanen"]])

    def test_seconder_resolves_from_the_meeting_or_is_unresolved(self):
        participants = [("Åström Kim", "jäsen"), ("Valtanen Hannu", "jäsen"), ("Salonen Antti", "jäsen")]
        proposals = _apply(YTL_20241829_3, {"Åström Kim": "kok"}, participants=participants)["proposals"]
        self.assertEqual([(p["proposer"], p["seconders"]) for p in proposals], [("Kim Åström", ["Hannu Valtanen"])] * 2)
        proposals = _apply(YTL_20241829_3, {"Åström Kim": "kok"})["proposals"]
        self.assertEqual((proposals[0]["seconders"], proposals[0]["unresolved"]), ([], ["Valtanen"]))


class SeconderNamesTest(unittest.TestCase):
    def test_role_word_is_not_part_of_the_name(self):
        # 2022102-9, Länsi-Uusimaa aluevaltuusto.
        text = (
            "Käsittelyn aikana puheenjohtaja Jarno Limnéll teki seuraavan muutosehdotuksen: "
            '"Poistetaan liitteestä 1 kohta." Valtuutettu Partanen kannatti puheenjohtajan '
            "muutosehdotusta. Puheenjohtaja tiedusteli kokoukselta, voidaanko tehty muutosehdotus "
            "hyväksyä yksimielisesti."
        )
        (p,) = [p for p in parse_proposals(text) if p["source"] != "order"]
        self.assertEqual(p["seconders"], ["Partanen"])

    def test_name_broken_by_the_pdf_is_dropped_into_unresolved(self):
        # 20221242-5, kunnanhallitus: "San ni Jäppinen".
        text = (
            "Käsittelyn aikana Saara Huhmarniemi teki seuraavan evästysehdotuksen: Kaavan "
            'edistämisen keskeisenä perusteena on ollut " ekoälykylä " . Evästysehdotusta '
            "kannattivat San ni Jäppinen ja Anna Aintila. Evästysehdotusta ei hyväksytty "
            "yksimielisesti joten puheenjohtaja ilmoitti että siitä on äänestettävä."
        )
        roster = {"Huhmarniemi Saara": "vihr", "Aintila Anna": "kok", "Jäppinen Sanni": "vihr"}
        (p,) = _apply(text, roster)["proposals"]
        self.assertEqual((p["seconders"], p["unresolved"]), (["Anna Aintila"], ["San"]))

    def test_the_body_seconding_names_nobody(self):
        # 20252216-3, toimitilapalvelujen lautakunta.
        text = (
            "Käsittelyn aikana Elina Utriainen teki seuraavan vastaesityksen: Liikekeskuksen "
            "tilojen vuokrasopimus jatketaan. Lisäksi puheenjohtaja totesi, että lautakunta "
            "kannatti yksimielisesti Elina Utriaisen vastaesitystä."
        )
        (p,) = _apply(text, {"Utriainen Elina": "kok"})["proposals"]
        self.assertEqual(p["seconders"], [])


class ThatClauseTest(unittest.TestCase):
    def test_return_word_inside_an_amendment_is_not_a_return(self):
        # Vantaa 2641326, konsernijaosto.
        text = (
            "Konsernijaoston jäsen Minna Kuusela esitti, että d-kohta siirretään e-kohdaksi ja "
            "päätösesitykseen lisätään uusi d-kohta: ”edellyttää HSL:ää seuraamaan "
            "asiakaspalautetta ja tekemään tarvittavat korjaustoimenpiteet”"
        )
        self.assertEqual(parse_proposals(text), [])

    def test_partial_tabling_inside_an_amendment_is_not_a_tabling(self):
        # Vantaa 2534031, konsernijaosto.
        text = (
            "Käsittelyn aikana konsernijaoston puheenjohtaja Säde Tahvanainen esitti, että a-kohta "
            "muutetaan kuulumaan seuraavasti: ”hyväksyä konserniomistusten kokonaissuunnitelma, pois "
            "lukien Kiinteistö Oy Korson Toimistokeskusta koskeva osa, jonka osalta asia jätetään pöydälle.”"
        )
        self.assertEqual(parse_proposals(text), [])


class HeaderOrderTest(unittest.TestCase):
    def test_bracketed_surname_first_name_is_turned_round(self):
        # 20262270-5: "Palautusesitys (Sahiluoma Anna)".
        text = "Palautusesitys (Sahiluoma Anna): Kunnanhallitus palauttaa selvityksen uudelleen valmisteltavaksi."
        (p,) = _apply(text, {"Sahiluoma Anna": "kok"})["proposals"]
        self.assertEqual((p["proposer"], p["proposer_written"]), ("Anna Sahiluoma", "Sahiluoma Anna"))


class NegatedLabelTest(unittest.TestCase):
    def test_without_label_is_the_opposing_side(self):
        # 20252056-3: "ne jotka kannattavat pohjaehdotusta ilman Matti Kaurilan evästystä
        # äänestävät JAA, ja ne jotka kannattavat Matti Kaurilan evästysehdotuksen hyväksymistä
        # äänestävät EI" — 2 JAA, 9 EI: the evästys won.
        mine = {"proposer": "Matti Kaurila", "kind": "evastysehdotus", "text": "Kunnanhallitus evästää"}
        vote = {"totals": {"jaa": 2, "ei": 9, "tyhja": 0},
                "direction": _direction(jaa_label="pohjaehdotusta ilman Matti Kaurilan evästystä",
                                        ei_label="Matti Kaurilan evästysehdotuksen hyväksymistä")}
        item = {"id": "20252056-3", "sections": {}, "proposals": [mine], "votes": [vote]}
        surname_re, full_re = person.name_patterns("Kaurila", "Matti")
        outcome, evidence = person.proposal_outcome(item, mine, full_re, surname_re)
        self.assertEqual((outcome, evidence["side"]), ("won_vote", "EI"))
        # Only the negated label: still the other side.
        vote["direction"]["ei_label"] = "evästyksen hyväksymistä"
        outcome, evidence = person.proposal_outcome(item, mine, full_re, surname_re)
        self.assertEqual((outcome, evidence["side"]), ("won_vote", "EI"))


if __name__ == "__main__":
    unittest.main()
