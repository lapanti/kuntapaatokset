"""A Dynasty item handled twice by the same body keeps only this meeting's stage."""

import unittest

from kuntapaatokset.parse import _own_stage_start

NB = "\xa0"
TWO_STAGES = (
    f"Hinnaston päivittäminen {NB} Kirkkonummen Vesi-liikelaitoksen johtokunta 21.09.2022 § 34 {NB} {NB} "
    f"korvaa 6.10.2021 § 48 hyväksytyn hinnaston. Äänestyksessä annettiin 2 JAA-ääntä … "
    f"Päätös poistettu virheen korjaamiseksi 19.10.2022 § 42. {NB} {NB} "
    f"Kirkkonummen Vesi-liikelaitoksen johtokunta 19.10.2022 § 44 {NB} {NB} annettiin 3 JAA-ääntä …"
)


class OwnStageTest(unittest.TestCase):
    def test_cut_at_this_meetings_header_after_an_earlier_one(self):
        start = _own_stage_start(TWO_STAGES, "2022-10-19")
        self.assertTrue(TWO_STAGES[start:].lstrip().startswith("Kirkkonummen Vesi-liikelaitoksen johtokunta 19.10.2022 § 44"))
        self.assertNotIn("2 JAA", TWO_STAGES[start:])

    def test_single_stage_and_earlier_meeting_read_whole(self):
        self.assertEqual(_own_stage_start(TWO_STAGES, "2022-09-21"), 0)  # its own header is first
        self.assertEqual(_own_stage_start(TWO_STAGES, None), 0)
        one = f"Otsikko {NB} Sivistys- ja vapaa-aikalautakunta 20.05.2025 § 28 {NB} teksti"
        self.assertEqual(_own_stage_start(one, "2025-05-20"), 0)

    def test_another_bodys_earlier_stage_stays(self):
        valtuusto = (
            f"Otsikko {NB} Kunnanhallitus 10.10.2022 § 5 {NB} annettiin 9 JAA-ääntä … {NB} "
            f"Kunnanvaltuusto 24.10.2022 § 3 {NB} annettiin 30 JAA-ääntä …"
        )
        self.assertEqual(_own_stage_start(valtuusto, "2022-10-24"), 0)

    def test_prose_references_are_not_headers(self):
        # "§ 42." runs into a full stop, "§ 48 hyväksytyn" into prose: neither is a header.
        self.assertEqual(_own_stage_start(TWO_STAGES.replace("19.10.2022 § 44", "x"), "2022-10-19"), 0)


if __name__ == "__main__":
    unittest.main()
