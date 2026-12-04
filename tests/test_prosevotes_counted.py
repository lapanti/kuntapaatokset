"""Kirkkonummi committees' counted roll calls: "äänet jakautuivat seuraavasti: 6 Jaa-ääntä (…)".

Fixtures are trimmed from the minutes; the item each comes from is named beside it.
"""

import unittest

from kuntapaatokset import crawl, prosevotes
from kuntapaatokset.parse import parse_item
from kuntapaatokset.roster import Roster


def _page(body: str) -> str:
    return (
        "<html><head><title>Lautakunta Pöytäkirja 16.04.2026</title></head><body>"
        f'<div class="data">{body}</div><div class="footer"></div></body></html>'
    )


def _apply(body: str, participants, aliases=None, roster=None) -> dict:
    """`crawl.apply_item` on a page, with the meeting's Osallistujat rows."""
    ctx = {"meeting": participants, "term": [], "aliases": aliases or {}}
    return crawl.apply_item(
        {"id": "1-1", "title": "Asia"},
        parse_item(_page(body)),
        "https://example.invalid/1-1",
        roster or Roster({}),
        participants=lambda: ctx,
    )


def _one(text: str) -> tuple[dict, dict | None]:
    votes, directions = prosevotes.parse_counted(text)
    assert len(votes) == 1, votes
    return votes[0], directions[0]


# 20241746-3, toimitilapalvelujen lautakunta: Jaa/Ei/Tyhjä, a space before ")".
NISSNIKU = (
    "Käsittely Marko Kari kannatti Noora Piilin muutosehdotusta. Puheenjohtaja käynnisti "
    "äänestyksen: Ne, jotka kannattavat esittelijän päätösehdotusta, äänestävät Jaa, ja ne, "
    "jotka kannattavat Noora Piilin muutosehdotusta kohtaan 2, äänestävät Ei. Puheenjohtaja "
    "päätti äänestyksen ja totesi, että äänet jakautuivat seuraavasti: 6 Jaa-ääntä (Lavanti, "
    "Jeremejew, Björkqvist, Granström, Hedberg ja Salomaa ) ja 4 Ei-ääntä (Piili, Oksanen, Kari "
    "ja Ekman) ja 1 Tyhjä-ääni (Utriainen), jolloin päätösehdotus voitti. Päätös "
    "Toimitilapalvelujen lautakunta päätti päätösehdotuksen mukaisesti."
)
NISSNIKU_PRESENT = [
    ("Piili Noora", "puheenjohtaja"), ("Ekman Jani", "varapuheenjohtaja"),
    ("Björkqvist Matilda", "jäsen"), ("Granström Anneli", "jäsen"), ("Hedberg Hans", "jäsen"),
    ("Jeremejew Miisa", "jäsen"), ("Kari Marko", "jäsen"), ("Oksanen Pekka", "jäsen"),
    ("Utriainen Elina", "jäsen"), ("Lavanti Lauri", "varajäsen"), ("Salomaa Leena", "varajäsen"),
    ("Kauppinen Anna-Kaisa", "esittelijä"),
]

# 20262339-3, kuntakehityksen lautakunta: a palautus, the Tyhjä side left out.
PALAUTUS = (
    "Käsittely Käsittelyn aikana Matti Kaurila teki seuraavan palautusehdotuksen: ”Asia "
    "palautetaan uuteen valmisteluun. Palautuksen aikana tehdään edistämisohjelmasta tiivistelmä.” "
    "Sami Ragnell kannatti ehdotusta. Puheenjohtaja totesi, että palautusehdotusta ei kannateta "
    "yksimielisesti, joten asiasta tulee äänestää. Puheenjohtaja käynnisti äänestyksen. Ne, jotka "
    "kannattavat asian käsittelyn jatkamista, äänestävät JAA ja ne, jotka kannattavat "
    "palautusehdotusta, äänestävät EI. Puheenjohtaja päätti äänestyksen. Äänet jakautuivat "
    "seuraavasti: 4 JAA-ääntä (Pekkarniemi, Ronkainen, Lavanti, Lahti) 6 EI- ääntä (Granström, "
    "Dannbäck, Castrén, Kaurila, Vasenius, Ragnell), jolloin puheenjohtajan palautusehdotus "
    "voitti. Päätös Kuntakehityksen lautakunta päätti palauttaa asian uudelleen valmisteluun."
)

# 20241616-4, yhdyskuntatekniikan lautakunta: a 5-5 tie the minutes settle only as "hänen
# lisäysehdotuksensa voitti", and initials after the surname.
TIE = (
    "Käsittely Sanni Jäppinen ja Kim Åström tekivät lisäysehdotukset. ÄÄNESTYS Puheenjohtaja "
    "käynnisti äänestyksen. Ne, jotka kannattavat Sanni Jäppisen ehdotusta äänestävät JAA, ja ne, "
    "jotka kannattavat Kim Åströmin ehdotusta, äänestävät EI. Puheenjohtaja päätti äänestyksen. "
    "Äänet jakautuivat seuraavasti: 5 JAA-ääntä (Munther, Jäppinen P., Jäppinen S., Salonen, "
    "Scheinin) 5 EI-ääntä (Åström, Valtanen, Sved, Snellman, Polkko). Puheenjohtaja totesi, että "
    "kun äänet menevät tasan, puheenjohtajan ääni ratkaisee, joten hänen lisäysehdotuksensa "
    "voitti. Päätös Yhdyskuntatekniikan lautakunta päätti yksimielisesti hyväksyä voittaneen esityksen."
)
TIE_PRESENT = [
    ("Åström Kim", "puheenjohtaja"), ("Snellman Jenny", "varapuheenjohtaja"),
    ("Jäppinen Pekka", "jäsen"), ("Jäppinen Sanni", "jäsen"), ("Polkko Aleksander", "jäsen"),
    ("Salonen Antti", "jäsen"), ("Valtanen Hannu", "varajäsen"), ("Scheinin Henry", "varajäsen"),
    ("Sved Ann-Christine", "varajäsen"), ("Munther Reijo", "varajäsen"),
    ("Luomajärvi Tero", "kunnanarkkitehti"),
]


class CountedRoundTest(unittest.TestCase):
    def test_jaa_ei_tyhja_round(self):
        vote, direction = _one(NISSNIKU)
        self.assertEqual(
            vote["jaa"], ["Lavanti", "Jeremejew", "Björkqvist", "Granström", "Hedberg", "Salomaa"]
        )
        self.assertEqual(vote["ei"], ["Piili", "Oksanen", "Kari", "Ekman"])
        self.assertEqual(vote["tyhja"], ["Utriainen"])
        self.assertEqual(vote["totals"], {"jaa": 6, "ei": 4, "tyhja": 1})
        self.assertEqual(vote["named_by"], "surname")
        self.assertEqual(direction["jaa_label"], "esittelijän päätösehdotusta")
        self.assertEqual(direction["ei_label"], "Noora Piilin muutosehdotusta kohtaan 2")
        self.assertEqual((direction["jaa_kind"], direction["ei_kind"]), ("pohjaehdotus", "vastaehdotus"))
        self.assertEqual((direction["kind"], direction["winner"]), ("substantive", "jaa"))
        self.assertIn("6 Jaa-ääntä (Lavanti", direction["evidence"])
        self.assertNotIn("winner_by", direction)

    def test_variants(self):
        cases = [
            # 20231565-3: "2 kpl Jaa-ääniä".
            (("äänet jakautuivat seuraavasti: 2 kpl Jaa-ääniä (Kari ja Hedberg) ja 7 kpl Ei-ääniä "
             "(Utriainen, Piili, Jeremejew, Oksanen, Järvinen, Kärkimaa ja Björkqvist) ja 1 Tyhjä-ääni "
             "(Ekman), jolloin Elina Utriaisen evästys hyväksyttiin."),
             {"jaa": 2, "ei": 7, "tyhja": 1}, "Björkqvist"),
            # 20241623-3: "8 kpl Jaa-ääniä", "2 kpl ei-ääniä".
            (("äänet jakautuivat seuraavasti: 8 kpl Jaa-ääniä (Oksanen, Ekman, Piili, Hedberg, "
             "Björkqvist, Kari, Järvinen ja Utriainen) ja 2 kpl ei-ääniä (Jeremejew ja Kärkimaa), "
             "jolloin esittelijän päätösehdotus voitti."),
             {"jaa": 8, "ei": 2, "tyhja": 0}, "Kärkimaa"),
            # 20231523-3: the count after the side, "Jaa-ääniä 2 kpl".
            (("äänet jakautuivat seuraavasti: Jaa-ääniä 2 kpl (Karkinen ja Ketola) ja 8 kpl Ei- ääniä "
             "(Polkko, Valtanen, Salonen, Liljequist, Kelkka, Åström, Jäppinen ja Frimodig) ja 1 Tyhjä "
             "-ääni (Lindholm), jolloin Hannu Valtasen vastaesitys voitti."),
             {"jaa": 2, "ei": 8, "tyhja": 1}, "Frimodig"),
            # 20241919-3: bare "2 JAA (", and the EI list's ")" missing before "jolloin".
            (("Äänet jakautuivat seuraavasti: 2 JAA (Karkinen, Jäppinen S.) 8 EI (Kelkka, Åström, "
             "Frimodig, Liljequist, Snellman, Valtanen, Salonen, Jäppinen P., jolloin evästystä ei "
             "hyväksytty"),
             {"jaa": 2, "ei": 8, "tyhja": 0}, "Jäppinen P"),
            # 20262340-4: the JAA list's ")" missing before the next side.
            (("Äänet jakautuivat seuraavasti. 7 JAA-ääntä (Polkko, Lindström, Tuominen, Vasenius, "
             "Ragnell, Kaurila, Dannbäck 4 EI- ääntä (Pekkarniemi, Somervuori, Lahti, Ronkainen), "
             "jolloin puheenjohtajan evästysehdotus voitti."),
             {"jaa": 7, "ei": 4, "tyhja": 0}, "Ronkainen"),
            # 20252220-8: "3 TYHJÄÄ (" between JAA and EI.
            (("Äänet jakautuivat seuraavasti: 1 JAA-ääni (Granström) 3 TYHJÄÄ (Kaurila, Pekkarniemi, "
             "Hakapää) 7 EI-ääntä (Ragnell, Castrén, Vasenius, Lahti, Somervuori, Dannbäck, "
             "Ronkainen), jolloin Jukka Lahden ehdotus voitti."),
             {"jaa": 1, "ei": 7, "tyhja": 3}, "Ronkainen"),
            # 20231603-11: "JAA 1 (", and a voter's note in nested parentheses.
            (("Äänet jakautuivat seuraavasti: JAA 1 (Åström) EI 8 (P. Jäppinen(ei koneella), "
             "Jäppinen S., Kelkka, Salonen, Polkko, Valtanen, Liljequist, Karkinen), jolloin "
             "Jäppisen evästys lisätään päätökseen."),
             {"jaa": 1, "ei": 8, "tyhja": 0}, "Karkinen"),
            # 20262246-3: EI first.
            (("Äänet jakautuivat seuraavasti: 8 EI- ääntä (Polkko, Rönnberg, Somervuori, Lindström, "
             "Pekkarniemi, Kaurila, Vasenius, Ragnell) 2 JAA-ääntä (Lahti, Ronkainen) 1 TYHJÄ "
             "(Granström), jolloin Ragnellin evästysehdotus voitti."),
             {"jaa": 2, "ei": 8, "tyhja": 1}, "Ragnell"),
            # 20241799-4: no space in "2JAA-ääntä".
            (("Äänet jakautuivat seuraavasti: 2JAA-ääntä (Ketola, Karkinen) 7 EI-ääntä (Salonen, "
             "Valtanen, Polkko, Jäppinen P., Liljequist, Åström, Frimodig) 1 TYHJÄ (Kelkka), jolloin "
             "muutosehdotus voitti."),
             {"jaa": 2, "ei": 7, "tyhja": 1}, "Frimodig"),
        ]
        for text, totals, last_ei in cases:
            with self.subTest(text=text[:60]):
                vote, _ = _one(text)
                self.assertEqual(vote["totals"], totals)
                self.assertEqual({k: len(vote[k]) for k in totals}, totals)
                self.assertEqual(vote["ei"][-1], last_ei)
                self.assertEqual(vote["named_by"], "surname")

    def test_nested_note_and_split_initial(self):
        vote, _ = _one(
            "Äänet jakautuivat seuraavasti: JAA 1 (Åström) EI 2 (P. Jäppinen(ei koneella), "
            "Jäppinen S.), jolloin evästys lisätään päätökseen."
        )
        self.assertEqual(vote["ei"], ["P. Jäppinen", "Jäppinen S"])
        # 20251986-6: a comma between surname and initial.
        vote, _ = _one(
            "äänet jakautuivat seuraavasti: 4 JAA-ääntä (Kelkka, Valtanen, Åström, Sved) 4 Ei- ääntä "
            "(Jäppinen, P., Jäppinen S., Polkko, Salonen) 2 TYHJÄ (Liljequist, Karkinen) Puheenjohtaja "
            "totesi"
        )
        self.assertEqual(vote["ei"], ["Jäppinen P", "Jäppinen S", "Polkko", "Salonen"])
        self.assertEqual(vote["totals"], {"jaa": 4, "ei": 4, "tyhja": 2})

    def test_colon_lists_with_full_names(self):
        # 20221158-3 (and 20221238-5's quote of it): lists after a colon, an absentee group, and
        # the converter's "TYHJÄ Ä". Every name has a first name, so no surname resolution.
        vote, direction = _one(
            "Sähköisesti toimitetussa äänestyksessä annettiin 4 JAA -ääntä : Sanni Jäppinen, "
            "Aleksander Polkko, Henry Scheinin ja Matti Kaurila 6 EI-ääntä: Josephine Frimodig, Pekka "
            "Jäppinen, Teemu Kelkka, Antti Salonen, Jenny Snellman ja Hannu Valtanen 0 TYHJÄ Ä 1 "
            "POISSA: Kim Liljequist Puheenjohtaja totesi, että EI-äänet voittivat."
        )
        self.assertEqual(vote["jaa"], ["Sanni Jäppinen", "Aleksander Polkko", "Henry Scheinin", "Matti Kaurila"])
        self.assertEqual(vote["ei"][-1], "Hannu Valtanen")
        self.assertEqual((vote["tyhja"], vote["totals"]), ([], {"jaa": 4, "ei": 6, "tyhja": 0}))
        self.assertNotIn("named_by", vote)
        self.assertIsNone(direction)  # "JAA = jatkokäsittely, EI = …" is not a parse._ORDER_RE order

    def test_names_listed_after_the_tally(self):
        # 20262267-5, sivistys- ja hyvinvointilautakunta: counts in words, names after.
        vote, direction = _one(
            "Puheenjohtaja ehdotti, että asiasta äänestetään siten, että ne, jotka kannattavat "
            "päätösehdotusta, äänestävät JAA ja ne, jotka kannattavat lisäysesitystä, äänestävät EI. "
            "Sähköisessä äänestyksessä annettiin kaksi (2) ’JAA’ -ääntä ja seitsemän (7) ’EI’ -ääntä. "
            "JAA: Lankinen Arttu, Piili Noora EI: Furu Pia, Kock Fredrik, Oittinen Paula, Rantala Sami, "
            "Siivonen Tarja, Suominen Tero, Virtanen Kari Päätös Sivistys- ja hyvinvointilautakunta päätti"
        )
        self.assertEqual(vote["jaa"], ["Lankinen Arttu", "Piili Noora"])
        self.assertEqual(vote["ei"][-1], "Virtanen Kari")
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 7, "tyhja": 0})
        self.assertNotIn("named_by", vote)
        self.assertEqual(direction["winner"], "ei")

    def test_omitted_and_zero_sides(self):
        vote, _ = _one(PALAUTUS)
        self.assertEqual((vote["tyhja"], vote["totals"]["tyhja"]), ([], 0))
        # 20262287-10: "ja 0 JAA-ääntä." with no list.
        vote, _ = _one(
            "Puheenjohtaja päätti äänestyksen ja totesi äänten jakautuvan seuraavasti: 9 EI-ääntä "
            "(Toni Lehtinen, Marja Manninen, Pekka Mutanen, Nadia Korkman, Ossi Kaihua, Roope Rasi, "
            "Oona Ylitolonen, Saara Huhmarniemi ja Minna Elo) ja 0 JAA-ääntä. Puheenjohtaja totesi "
            "vastaesityksen voittaneen."
        )
        self.assertEqual((vote["jaa"], vote["totals"]), ([], {"jaa": 0, "ei": 9, "tyhja": 0}))

    def test_a_restated_tally_is_no_second_round(self):
        # 20221158-5: the chair restates the round with no names, and the converter splits words.
        votes, _ = prosevotes.parse_counted(
            "Sähköisesti toimitetussa äänestyksessä annettiin 5 JAA -ääntä ( Josephine Frimodig, Kim "
            "Liljequist, Antti Salonen, Jenny Snellman ja Matti Kaurila ) 5 E I-ääntä ( Saara Brax, "
            "Pekka Jäppinen, Sanni Jäppinen, Ronja Karkinen ja Teemu Kelkka ) 0 TYHJ Ä 1 POISSA "
            "(Aleksander Polkko) Puheenjohtaja totesi, että koska äänestyksessä annettiin 5 JAA-ääntä "
            "ja 5 EI-ääntä, puheenjohtajan ääni ratkaisee ja pohjaehdotus voitti."
        )
        self.assertEqual(len(votes), 1)
        self.assertEqual(votes[0]["totals"], {"jaa": 5, "ei": 5, "tyhja": 0})
        self.assertEqual(len(votes[0]["ei"]), 5)

    def test_palautus_is_procedural_substantive(self):
        _vote, direction = _one(PALAUTUS)
        self.assertEqual((direction["jaa_kind"], direction["ei_kind"]), ("other", "jatkokasittely"))
        self.assertEqual(direction["kind"], "procedural_substantive")
        self.assertIn("Asia palautetaan uuteen valmisteluun", direction["rationale"])
        self.assertEqual(direction["winner"], "ei")

    def test_an_order_is_never_borrowed_from_the_previous_round(self):
        # 20231452-3, reversed: round 2's order says "kannattivat", which parse._ORDER_RE does not
        # read, so round 2 has no direction rather than round 1's.
        votes, directions = prosevotes.parse_counted(
            "Käsittely Ne, jotka kannattavat Pekka Jäppisen palautusehdotusta äänestävät JAA ja ne, "
            "jotka kannattavat Ronja Karkisen palautusehdotusta äänestävät EI. Äänet jakautuivat "
            "seuraavasti: 8 JAA-ääntä (Frimodig, Salonen, Snellman, Valtanen, Liljequist, Kaurila, "
            "Jäppinen P., Kelkka) 2 EI-ääntä (Karkinen, Jäppinen S.), jolloin Pekka Jäppisen "
            "palautusehdotus voitti. Ne, jotka kannattivat asian jatkokäsittelyä, äänestävät JAA ja ne, "
            "jotka kannattivat palautusehdotusta, äänestävät EI. Äänet jakautuivat seuraavasti: 1 "
            "JAA-ääni (Karkinen) 9 EI-ääntä (Jäppinen P., Salonen, Kelkka, Jäppinen S., Snellman, "
            "Valtanen, Liljequist, Kaurila, Frimodig), jolloin palautusehdotus voitti."
        )
        self.assertEqual(len(votes), 2)
        self.assertEqual(directions[0]["ei_label"], "Ronja Karkisen palautusehdotusta")
        self.assertIsNone(directions[1])

    def test_a_tie_the_minutes_settle(self):
        # 20262237-7 (its "ännestävät" typo corrected so the order reads).
        _vote, direction = _one(
            "Käsittely Puheenjohtaja käynnisti äänestyksen. Ne, jotka kannattavat pohjaehdotusta, "
            "äänestävät JAA ja ne, jotka kannattavat puheenjohtajan muutosehdotusta, äänestävät EI. "
            "Puheenjohtaja päätti äänestyksen. Äänet jakautuivat seuraavasti: 5 JAA-ääntä (Halme, "
            "Somervuori, Hakapää, Lahti, Pekkarniemi) 5 EI- ääntä (Castrén, Kaurila, Ragnell, "
            "Granström, Dannbäck) 1 TYHJÄ (Kämpe-Hellenius), jolloin puheenjohtajan muutosehdotus voitti."
        )
        self.assertEqual((direction["winner"], direction["winner_by"]), ("ei", "minutes"))

    def test_a_tie_the_chairs_casting_vote_settles(self):
        _, direction = _one(TIE)
        self.assertEqual((direction["winner"], direction["winner_by"]), (None, "casting_vote"))
        item = _apply(TIE, TIE_PRESENT)
        (vote,) = item["votes"]
        self.assertIn("Åström Kim", vote["ei"])
        self.assertEqual((vote["direction"]["winner"], vote["direction"]["winner_by"]), ("ei", "casting_vote"))
        # No chair in the table: the tie stays undecided, and says nothing about how.
        item = _apply(TIE, [row for row in TIE_PRESENT if row[1] != "puheenjohtaja"])
        self.assertIsNone(item["votes"][0]["direction"]["winner"])
        self.assertNotIn("winner_by", item["votes"][0]["direction"])

    def test_trailing_initials_resolve(self):
        item = _apply(TIE, TIE_PRESENT)
        (vote,) = item["votes"]
        self.assertEqual(vote["jaa"][:3], ["Munther Reijo", "Jäppinen Pekka", "Jäppinen Sanni"])
        self.assertEqual(vote["as_written"]["jaa"][1:3], ["Jäppinen P", "Jäppinen S"])
        self.assertEqual(vote["unresolved"], [])

    def test_two_lavantis_stay_unresolved(self):
        roster = Roster({"Lavanti Lauri": "vihr"})
        # A second Lavanti (fictional) among the deputies: "Lavanti" is no longer one person.
        present = NISSNIKU_PRESENT + [("Lavanti Liisa", "varajäsen")]
        (vote,) = _apply(NISSNIKU, present, roster=roster)["votes"]
        self.assertEqual(vote["jaa"][0], "Lavanti")
        self.assertEqual(vote["unresolved"], ["Lavanti"])
        self.assertIsNone(vote["parties"]["jaa"].get("vihr"))  # never guessed to be Lauri
        (vote,) = _apply(NISSNIKU, NISSNIKU_PRESENT, roster=roster)["votes"]
        self.assertEqual(vote["jaa"][0], "Lavanti Lauri")
        self.assertEqual(vote["parties"]["jaa"].get("vihr"), 1)

    def test_a_count_mismatch_is_suspect(self):
        # 20241833-7: seven EI votes, six names.
        body = (
            "Käsittely ÄÄNESTYS Puheenjohtaja käynnisti äänestyksen. Ne, jotka kannattavat "
            "esittelijän pohjaesitystä äänestävät JAA ja ne, jotka kannattavat Kelkan muutosesitystä, "
            "äänestävät EI. Puheenjohtaja päätti äänestyksen. Äänet jakautuivat seuraavasti: 2 "
            "JAA-ääntä (Polkko, Salonen) 7 EI- ääntä (Åström, Jäppinen P., Valtanen, Karkinen, Kelkka, "
            "Frimodig), jolloin Teemu Kelkan muutosehdotus voitti."
        )
        (vote,) = _apply(body, TIE_PRESENT)["votes"]
        self.assertTrue(vote.get("suspect"))
        (vote,) = _apply(NISSNIKU, NISSNIKU_PRESENT)["votes"]
        self.assertNotIn("suspect", vote)

    def test_an_alias_corrects_only_a_name_the_meeting_lacks(self):
        body = NISSNIKU.replace("Hedberg ja Salomaa", "Hedbergh ja Salomaa")
        (vote,) = _apply(body, NISSNIKU_PRESENT, aliases={"Hedbergh": "Hedberg"})["votes"]
        self.assertIn("Hedberg Hans", vote["jaa"])
        self.assertEqual(vote["as_written"]["jaa"][4], "Hedbergh")
        # A Hedbergh in the meeting's own list is that person, whatever the alias says.
        present = NISSNIKU_PRESENT + [("Hedbergh Olli", "varajäsen")]
        (vote,) = _apply(body, present, aliases={"Hedbergh": "Hedberg"})["votes"]
        self.assertIn("Hedbergh Olli", vote["jaa"])

    def test_a_council_item_quoting_a_committee_round_gains_nothing(self):
        # 20221238-5, kunnanvaltuusto: its own Käsittely quotes the yhdyskuntatekniikan
        # lautakunta's counted round before its own "JAA äänestivät" roll call.
        page = _page(
            "Käsittely Yhdyskuntatekniikan lautakunta 25.08.2022: Sähköisesti toimitetussa "
            "äänestyksessä annettiin 4 JAA-ääntä: Sanni Jäppinen, Aleksander Polkko, Henry Scheinin ja "
            "Matti Kaurila 6 EI-ääntä: Josephine Frimodig, Pekka Jäppinen, Teemu Kelkka, Antti Salonen, "
            "Jenny Snellman ja Hannu Valtanen 0 TYHJÄÄ 1 POISSA: Kim Liljequist Puheenjohtaja totesi, "
            "että EI-äänet voittivat. Kunnanvaltuusto: Äänestyksessä annettiin 2 JAA ääntä ja 10 EI "
            "ääntä. JAA äänestivät: Hakapää Minna ja Harinen Ari EI äänestivät: Huhmarniemi Saara, "
            "Aallonharja Piia, Aintila Anna, Myllyniemi Markus, Granström Anneli, Åström Kim, Kajanti "
            "Carl-Johan, Jäntti Maija, Björk Tony ja Frantsi-Lankia Marjut Päätös Valtuusto päätti."
        )
        votes = parse_item(page)["votes"]
        self.assertEqual(len(votes), 1)
        self.assertEqual(votes[0]["jaa"], ["Hakapää Minna", "Harinen Ari"])
        self.assertNotIn("named_by", votes[0])


if __name__ == "__main__":
    unittest.main()
