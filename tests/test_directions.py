import unittest

from kuntapaatokset.parse import parse_directions


def _order(name: str) -> str:
    return (f"Puheenjohtaja teki äänestysesityksen: he, jotka kannattavat kaupunginhallituksen "
            f"esitystä, äänestävät jaa, ja he, jotka kannattavat valtuutettu {name} esitystä, "
            f"äänestävät ei. Äänestysesitys hyväksyttiin. ")


def _vote(jaa: int, ei: int) -> dict:
    return {"totals": {"jaa": jaa, "ei": ei, "tyhja": 0}}


class TallyWindowTest(unittest.TestCase):
    def test_unhyphenated_tally_is_read(self):
        text = _order("Viilon") + "Äänestyksessä annettiin 53 jaa-ääntä ja 14 eiääntä, joten esitys hylättiin. "
        (d,) = parse_directions(text, [_vote(53, 14)])
        self.assertEqual(d["ei_label"], "valtuutettu Viilon esitystä")

    def test_order_never_takes_the_next_rounds_tally(self):
        # Vantaa 2375663: Viilo's tally unreadable must not hand Viilo's meaning to Karhu's round.
        text = (_order("Viilon") + "Äänestyksessä annettiin 53 jaa-ääntä ja 14 ei_ääntä. "
                + _order("Karhun") + "Äänestyksessä annettiin 54 jaa-ääntä ja 13 ei-ääntä. ")
        d6, d7 = parse_directions(text, [_vote(53, 14), _vote(54, 13)])
        self.assertEqual(d7["ei_label"], "valtuutettu Karhun esitystä")
        self.assertTrue(d6 is None or d6["ei_label"] == "valtuutettu Viilon esitystä")


if __name__ == "__main__":
    unittest.main()
