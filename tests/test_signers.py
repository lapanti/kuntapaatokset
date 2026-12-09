"""Initiative signers: first signers apart from co-signers (audit P4).

Fixtures are trimmed from Kirkkonummi minutes; the item each comes from is named beside it."""

import unittest

from kuntapaatokset import crawl
from kuntapaatokset.parse import parse_signers
from kuntapaatokset.roster import Roster


def _resolved(text: str, roster: dict, name: str | None = None) -> dict:
    initiative = {"name": name, **parse_signers(text)}
    crawl._resolve_signers(initiative, Roster(roster))
    return initiative


class SignersTest(unittest.TestCase):
    def test_genitive_first_signer_then_list(self):
        # 20251951-8: a run-on list with an initial and no closing period.
        out = parse_signers(
            "Vihreä valtuustoryhmä” Aloitteen allekirjoitti Markus Myllyniemen lisäksi seuraavat "
            "valtuutetut ja varavaltuutetut: Anna-Mari Toikka, Maarit Orko, Pekka M. Sinisalo ja "
            "Jani Kähkönen Kunnanhallitus päättää"
        )
        self.assertEqual(out["first_signers_written"], ["Markus Myllyniemen"])
        self.assertEqual(out["cosigners"], ["Anna-Mari Toikka", "Maarit Orko", "Pekka M. Sinisalo", "Jani Kähkönen"])

    def test_several_first_signers_resolved_by_the_roster(self):
        # 20231575-10: seven first signers in the genitive, one with an initial.
        text = (
            "Aloitteen allekirjoittivat Minna Hakapään, Pekka M. Sinisalon ja Antti Kilapan lisäksi "
            "seuraavat valtuutetut: Patrik Lundell, Irja Bergholm ja Sanni Jäppinen."
        )
        roster = {"Hakapää Minna": "kok", "Sinisalo Pekka M.": "kok", "Kilappa Antti": "kok"}
        out = _resolved(text, roster)
        self.assertEqual(out["first_signers"], ["Minna Hakapää", "Pekka M. Sinisalo", "Antti Kilappa"])
        self.assertEqual(out["cosigners"], ["Patrik Lundell", "Irja Bergholm", "Sanni Jäppinen"])

    def test_clause_before_the_noun_and_olivat_forms(self):
        # 20262305-3 and 20252006-4.
        out = parse_signers("Lauri Vallin lisäksi valtuustoaloitteen allekirjoittivat Antti Kilappa ja Minna Hakapää.")
        self.assertEqual((out["first_signers_written"], out["cosigners"]), (["Lauri Vallin"], ["Antti Kilappa", "Minna Hakapää"]))
        out = parse_signers(
            "Aloitteen olivat Matti Kaurilan lisäksi allekirjoittaneet seuraavat valtuutetut: Ulla Seppälä, "
            "Mikko Kara ja Antti Salonen. Esittelijä"
        )
        self.assertEqual((out["first_signers_written"], out["cosigners"]), (["Matti Kaurilan"], ["Ulla Seppälä", "Mikko Kara", "Antti Salonen"]))
        # 20221238-18: singular auxiliary; 20241890-11: "liäksi" typo.
        self.assertEqual(parse_signers("Aloitteen oli allekirjoittanut Kim Liljequistin lisäksi: Anna Aintila, Kari Virtanen.")["cosigners"],
                         ["Anna Aintila", "Kari Virtanen"])
        self.assertEqual(parse_signers("Aloitteen allekirjoittivat Kim Liljequistin ja Martin Valtosen liäksi seuraavat valtuutetut: Reetta Hyvärinen, Anders Adlercreutz.")["first_signers_written"],
                         ["Kim Liljequistin", "Martin Valtosen"])

    def test_plain_list_drops_the_first_signer(self):
        # 20221190-13: "Aloitteen allekirjoittivat:" repeats the first signer.
        out = _resolved("Aloitteen allekirjoittivat: Kim Liljequist, Josephine Frimodig ja Elina Kärkimaa.", {}, name="Kim Liljequist")
        self.assertEqual((out["first_signers"], out["cosigners"]), (["Kim Liljequist"], ["Josephine Frimodig", "Elina Kärkimaa"]))

    def test_group_headings_are_not_signers(self):
        # 20221270-8, 20231341-8, 20231335-8.
        out = parse_signers("Aloitteen allekirjoittivat SDP:n valtuustoryhmä / Johanna Fleming, Pirkko Lehtinen ja Ari Harinen.")
        self.assertEqual(out["cosigners"], ["Johanna Fleming", "Pirkko Lehtinen", "Ari Harinen"])
        out = parse_signers(
            "Aloitteen allekirjoitti Markus Myllyniemen lisäksi seuraavat valtuutetut: Vihreä valtuustoryhmä: "
            "Maarit Orko, Elina Kärkimaa."
        )
        self.assertEqual(out["cosigners"], ["Maarit Orko", "Elina Kärkimaa"])
        out = parse_signers("Aloitteen allekirjoitti Vihreän valtuustoryhmän lisäksi valtuutettu Irja Bergholm ja Linda Basilier Päätös")
        self.assertEqual((out["first_signers_written"], out["cosigners"]), ([], ["Irja Bergholm", "Linda Basilier"]))

    def test_the_initiatives_own_voice_names_nobody(self):
        self.assertEqual(parse_signers("Me allekirjoittaneet valtuutetut esitämme, että kunta selvittää asian."), {})
        self.assertEqual(parse_signers("Me aloitteen allekirjoittaneet valtuutetut esitämmekin, että kunta palkkaa nuoria."), {})


if __name__ == "__main__":
    unittest.main()
