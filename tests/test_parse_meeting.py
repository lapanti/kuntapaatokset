"""The oncloudos meeting page: body, document type and date from the page title."""

import unittest
from collections.abc import Sequence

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


def _agenda(rows: Sequence[tuple[str, str]], layout: str = "2026") -> str:
    """A meeting page whose Kokousasiat table holds `(number, title cell)` rows."""
    if layout == "2026":
        table = "<table class='data-part-table' cellSpacing='0'><caption class='data-part-table-caption'>Kokousasiat</caption>"
        row = "<tr class='trDat '><td tabindex='0' class='txtLeft tcDat ' colspan='1' >{n}</td><td class='txtLeft tcDat '>&nbsp;</td><td class='txtLeft tcDat text-wrap' colspan='2' >{cell}</td>"
    else:
        table = "<table class='tbl meetingitems' cellSpacing='0'><caption class='caption meetingitems hidden'>Kokousasiat</caption>"
        row = "<tr class='trDat trDat'><td class='tcDat txtLeft ' style='' colspan=1>{n}</td><td class='tcDat txtLeft '>&nbsp;</td><td class='tcDat txtLeft ' style='' colspan=3>{cell}</td>"
    body = table + "".join(row.format(n=n, cell=cell) for n, cell in rows) + "</table>"
    title = "Testilautakunta Esityslista 01.02.2026 klo 17:00 | Dynasty"
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>"


def _link(item_id: str, title: str) -> str:
    return f"<a aria-label=' {title}' href='../cgi/DREQUEST.PHP?page=meetingitem&id={item_id}'>{title}</a>"


class NonpublicItemsTest(unittest.TestCase):
    ROWS = (
        ("11", _link("900-1", "Kokouksen laillisuus")),
        ("12", "Kuvitteellinen hankinta, salassapitoperuste: Laki viranomaisten toiminnan julkisuudesta (621&frasl;1999)"),
        ("13", _link("900-2", "Talousarvio")),
    )

    def test_an_unlinked_row_is_kept_apart_from_items(self):
        for layout in ("2026", "tbl"):
            with self.subTest(layout=layout):
                m = parse_meeting(_agenda(self.ROWS, layout))
                self.assertEqual([i["id"] for i in m["items"]], ["900-1", "900-2"])
                self.assertEqual(m["nonpublic_items"], [{
                    "number": "12",
                    "after": "900-1",
                    "title": "Kuvitteellinen hankinta",
                    "ground": "Laki viranomaisten toiminnan julkisuudesta (621⁄1999)",
                }])

    def test_ground_forms(self):
        cases = {
            "Hankintapäätös, salassapitoperuste Laki X (1/2000)": ("Hankintapäätös", "Laki X (1/2000)"),
            "Asia (salassapitoperuste: laki X 22 §)": ("Asia", "laki X 22 §"),
            "Asia (salassapitoperuste: laki X 1/2000).": ("Asia", "laki X 1/2000"),
            "Salassa pidettävä asia": ("Salassa pidettävä asia", None),
        }
        for cell, (title, ground) in cases.items():
            with self.subTest(cell=cell):
                row = parse_meeting(_agenda([("1", cell)]))["nonpublic_items"][0]
                self.assertEqual((row["after"], row["title"], row["ground"]), (None, title, ground))

    def test_an_all_public_agenda_has_no_key(self):
        self.assertNotIn("nonpublic_items", parse_meeting(_agenda([self.ROWS[0]])))


if __name__ == "__main__":
    unittest.main()
