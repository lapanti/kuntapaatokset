"""The oncloudos meeting page: body, document type and date from the page title."""

import unittest

from kuntapaatokset.parse import parse_meeting


def _page(title: str) -> str:
    return f"<html><head><title>{title}</title></head><body></body></html>"


class MeetingTitleTest(unittest.TestCase):
    def test_minutes(self):
        m = parse_meeting(_page(
            "Kunnanvaltuusto Pöytäkirja 07.09.2026 klo 18:00 - Kirkkonummen kunnantalo | Dynasty"
        ))
        self.assertEqual((m["body"], m["doctype"], m["date"]), ("Kunnanvaltuusto", "Pöytäkirja", "2026-09-07"))

    def test_agenda_with_a_supplementary_list(self):
        # Kuntakehityksen lautakunta 24.9.2026 (20262403): "(+ lisälista)" with no-break spaces
        # sits between the doctype and the date.
        m = parse_meeting(_page(
            "Kuntakehityksen lautakunta Esityslista\xa0(+\xa0lisälista) 24.09.2026 klo 17:00 - "
            "Kirkkonummen kunnantalo, Kirkkonummi-sali | Dynasty tietopalvelu : Kirkkonummen kunta"
        ))
        self.assertEqual(m["body"], "Kuntakehityksen lautakunta")
        self.assertEqual((m["doctype"], m["date"]), ("Esityslista", "2026-09-24"))

    def test_unreadable_title_gives_nothing(self):
        m = parse_meeting(_page("Dynasty tietopalvelu"))
        self.assertEqual((m["body"], m["doctype"], m["date"]), (None, None, None))


if __name__ == "__main__":
    unittest.main()
