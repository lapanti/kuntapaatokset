"""Seconders (kannattajat) of proposals made during handling.

Fixtures are trimmed from the minutes; the item each comes from is named beside it."""

import unittest

from kuntapaatokset.parse import parse_proposals
from tests.test_proposals import (
    AH_2023199_19,
    AH_PARTICIPANTS,
    KH_20221270_5,
    KH_20262270_5,
    KV_20251944_3,
    _apply,
)


def _intro(kasittely: str) -> list[dict]:
    return [p for p in parse_proposals(kasittely) if p["source"] != "order"]


class SecondersTest(unittest.TestCase):
    def test_object_first_list(self):
        (p,) = _intro(KH_20262270_5)
        self.assertEqual(len(p["seconders"]), 10)
        self.assertIn("Sanni Jäppinen", p["seconders"])
        self.assertEqual(p["seconders"][-1], "Kim Liljequist")

    def test_genitive_names_the_proposal(self):
        (p,) = _intro(KH_20221270_5)
        self.assertEqual(p["seconders"], ["Timo Haapaniemi", "Antti Kilappa", "Kim Åström", "Piia Aallonharja"])

    def test_voting_order_is_not_seconding(self):
        # "ne jotka kannattavat …" (present tense) is the voting order, never a seconding.
        (p,) = _intro(KV_20251944_3)
        self.assertEqual(p["seconders"], ["Jani Ekman", "Piia Aallonharja", "Kim Åström"])

    def test_subject_first_surname_resolved(self):
        (p,) = _apply(AH_2023199_19, participants=AH_PARTICIPANTS)["proposals"]
        self.assertEqual(p["seconders"], ["Rehn-Kivi Satu"])

    def test_relative_clause_in_the_introduction(self):
        # 2022125-6, Länsi-Uusimaa aluehallitus.
        text = (
            "Käsittelyn aikana 1. varapuheenjohtaja Räsänen teki seuraavan muutosehdotuksen, jota "
            'jäsen Myllyniemi kannatti: "Päätösehdotuksen kohta 1 muutetaan muotoon."'
        )
        (p,) = _intro(text)
        self.assertEqual((p["proposer"], p["seconders"]), ("Räsänen", ["Myllyniemi"]))
        self.assertTrue(p["text"].startswith('"Päätösehdotuksen kohta 1'))

    def test_prose_voting_order_is_not_seconding(self):
        # Länsi-Uusimaa: "Niiden, jotka kannattivat …, tuli äänestää" is the voting order.
        text = (
            'Käsittelyn aikana jäsen Laakso teki seuraavan muutosehdotuksen: "Kohta 2 poistetaan." '
            "Jäsen Uusitalo kannatti muutosehdotusta. Niiden, jotka kannattivat pohjaehdotusta, tuli "
            'äänestää "JAA". Niiden, jotka kannattivat jäsen Laakson muutosehdotusta, tuli äänestää "EI".'
        )
        (p,) = _intro(text)
        self.assertEqual(p["seconders"], ["Uusitalo"])

    def test_misspelt_object_is_not_a_seconder(self):
        text = (
            "Valtuutettu Kim Männikön muutosehdotus: Hauklampi lisätään toteutuskoriin "
            "Muutosehdostusta kannattivat: Ville Salminen ja Ulf Kjerin."
        )
        (p,) = _intro(text)
        self.assertEqual(p["seconders"], ["Ville Salminen", "Ulf Kjerin"])
        self.assertEqual(p["text"], "Hauklampi lisätään toteutuskoriin")

    def test_vantaa_genitive_seconder_after_the_noun(self):
        # Vantaa 2860452: "… teki seuraavan muutosesityksen kaupunginhallituksen jäsen Minna
        # Räsäsen kannattamana. Muutettu lausunto …"; the roster gives the nominative.
        text = (
            "Asian käsittelyn aikana kaupunginhallituksen jäsen Ulla Kaukola teki seuraavan "
            "muutosesityksen kaupunginhallituksen jäsen Minna Räsäsen kannattamana. Muutettu "
            "lausunto kuuluisi seuraavasti: Kohta 1 poistetaan."
        )
        (p,) = _intro(text)
        self.assertEqual((p["proposer"], p["seconders"]), ("Ulla Kaukola", ["Minna Räsäsen"]))
        (q,) = _apply(text, {"Kaukola Ulla": "vas", "Räsänen Minna": "sdp"})["proposals"]
        self.assertEqual(q["seconders"], ["Minna Räsänen"])

    def test_seconding_far_from_any_proposal_is_left_alone(self):
        # A nomination's seconder must not attach to an earlier proposal.
        text = (
            'Jäsen Laakso teki seuraavan muutosehdotuksen: "Kohta 2 poistetaan." Puheenjohtajan '
            "tiedustellessa muutosehdotus hyväksyttiin yksimielisesti. Keskustelun aikana jäsen Kim "
            "Åström ehdotti, että edustajaksi nimetään Urho Blom. Matti Kaurila kannatti ehdotusta."
        )
        (p,) = _intro(text)
        self.assertEqual(p["seconders"], [])


if __name__ == "__main__":
    unittest.main()
