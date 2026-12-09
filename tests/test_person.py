"""The `person` command over a temporary data dir and cache: identity join by candidacy id,
presence from the Osallistujat tables, roll-call judgements, proposal outcomes, initiatives by
reference, dissents, mentions, the percentile summary and the dq log."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kuntapaatokset import __main__ as cli
from kuntapaatokset import crawl, person
from kuntapaatokset.config import Municipality, Term
from kuntapaatokset.http import cache_path
from kuntapaatokset.roster import Roster

ROSTER_2025 = {
    "Lavanti Lauri": "vihr", "Toinen Tiina": "vihr", "Kolmas Kalle": "vihr",
    "Muu Matti": "kok", "Neljäs Nelli": "kok", "Viides Ville": "sdp",
}
ROSTER_2021 = {"Lavanti Lauri": "vihr", "Muu Matti": "kok", "Toinen Tiina": "vihr"}
ID_2025, ID_2021 = "kunta-2025:999:1", "kunta-2021:999:9"

PARTICIPANTS_PAGE = """<html><body>
<table class='tbl participants'><caption>Osallistujat</caption>
<tr class='trDat1'><td>{name}</td><td>{role}</td></tr>
<tr class='trDat2'><td>Muu Matti</td><td>jäsen</td></tr>
</table></body></html>"""


def _muni() -> Municipality:
    return Municipality(
        slug="testi", subdomain="testi", municipality_code="999",
        terms=[Term("KV-2025", "2025-06-01"), Term("KV-2021", "2021-08-01")],
    )


def _vote(roster: Roster, jaa=(), ei=(), tyhja=(), direction=None, **extra) -> dict:
    vote = {"jaa": list(jaa), "ei": list(ei), "tyhja": list(tyhja),
            "totals": {"jaa": len(jaa), "ei": len(ei), "tyhja": len(tyhja)},
            "parties": {o: roster.tally(list(v)) for o, v in (("jaa", jaa), ("ei", ei), ("tyhja", tyhja))}}
    if direction:
        vote["direction"] = direction
    vote.update(extra)
    return vote


def _direction(jaa_label="pohjaehdotusta", ei_label="vastaehdotusta", winner=None, **extra) -> dict:
    return {"jaa_label": jaa_label, "ei_label": ei_label, "jaa_kind": "pohjaehdotus",
            "ei_kind": "vastaehdotus", "kind": "substantive", "winner": winner, "source": "parsed",
            "evidence": f"ne jotka kannattavat {jaa_label} äänestävät JAA ja ne jotka kannattavat {ei_label} äänestävät EI",
            **extra}


def _item(mid: str, n: int, title: str, **fields) -> dict:
    return {"id": f"{mid}-{n}", "ordinal": str(n), "title": title,
            "url": f"https://testi.oncloudos.com/cgi/DREQUEST.PHP?page=meetingitem&id={mid}-{n}",
            "sections": {}, "votes": [], "proposals": [], **fields}


def _meeting(mid: str, body: str, date: str, items: list, doctype="Pöytäkirja") -> dict:
    return {"id": mid, "body": body, "doctype": doctype, "date": date, "items": items,
            "url": f"https://testi.oncloudos.com/cgi/DREQUEST.PHP?page=meeting&id={mid}"}


def _write(root: Path, rel: str, obj) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _persons_row(name, term, cid, votes) -> dict:
    return {"name": name, "party": "vihr", "match": "own", "election": term,
            "candidates": [{"id": cid, "number": 1, "party": "vihr"}],
            "ambiguous": False, "joinable": True, "votes": votes, "bodies": ["kunnanvaltuusto"]}


def build_fixture(root: Path, cache: Path) -> None:
    data = root / "testi"
    _write(data, "roster-KV-2025.json", ROSTER_2025)
    _write(data, "roster-KV-2021.json", ROSTER_2021)
    _write(data, "persons.json", {"_meta": {}, "terms": {
        "KV-2025": [_persons_row("Lauri Lavanti", "KV-2025", ID_2025, 1),
                    _persons_row("Lavanti Lauri", "KV-2025", ID_2025, 6)],
        "KV-2021": [_persons_row("Lavanti Lauri", "KV-2021", ID_2021, 1)],
    }})
    r25 = Roster(ROSTER_2025)
    r21 = Roster(ROSTER_2021)
    L, T, K, M, N, V = "Lavanti Lauri", "Toinen Tiina", "Kolmas Kalle", "Muu Matti", "Neljäs Nelli", "Viides Ville"

    m1 = _meeting("M1", "Kunnanvaltuusto", "2025-10-01", [
        _item("M1", 1, "Viisi kierrosta", votes=[
            _vote(r25, jaa=[L, T, K, M], ei=[N, V], direction=_direction()),
            _vote(r25, jaa=[M, N, V, K], ei=[L, T], direction=_direction()),
            _vote(r25, jaa=[L, M, N, V], ei=[T, K], direction=_direction(winner="jaa")),
            _vote(r25, jaa=[M, T, K, N], ei=[V], tyhja=[L], direction=_direction()),
            _vote(r25, jaa=[L, T, K], ei=[M, N, V]),
        ]),
        _item("M1", 2, "Yksimielinen asia", sections={"paatos": "Kunnanvaltuusto päätti ehdotuksen mukaisesti."}),
        _item("M1", 3, "Evästys",
              sections={"kasittely": "Käsittelyn aikana Lauri Lavanti teki seuraavan evästysehdotuksen: Selvitetään kustannukset. Matti Muu kannatti evästysehdotusta. Evästystä kannatettiin yksimielisesti."},
              proposals=[{"proposer": "Lauri Lavanti", "kind": "evastysehdotus", "text": "Selvitetään kustannukset", "source": "introduction", "party": "vihr"}]),
        _item("M1", 4, "Hävitty vastaehdotus",
              sections={"kasittely": "Lauri Lavanti jätti seuraavan vastaehdotuksen: Sopimusta ei hyväksytä. Vastaehdotusta ei hyväksytty yksimielisesti joten asiasta on äänestettävä. Äänestyksessä annettiin 4 JAA ääntä ja 2 EI ääntä."},
              proposals=[{"proposer": "Lauri Lavannin", "kind": "vastaehdotus", "text": None, "source": "order", "party": "vihr"}],
              votes=[_vote(r25, jaa=[M, N, V, K], ei=[L, T], direction=_direction(ei_label="Lauri Lavannin vastaehdotusta", winner="jaa"))]),
        _item("M1", 5, "Rauennut ehdotus",
              sections={"kasittely": "Lauri Lavanti teki seuraavan muutosehdotuksen: Lisätään kohta 3. Ehdotus raukesi kannattamattomana."},
              proposals=[{"proposer": "Lauri Lavanti", "kind": "vastaehdotus", "text": "Lisätään kohta 3", "source": "introduction", "party": "vihr"}]),
        _item("M1", 6, "Tuntematon lopputulos",
              sections={"kasittely": "Lauri Lavanti teki seuraavan muutosehdotuksen: Poistetaan kohta 2. Keskustelu jatkui."},
              proposals=[{"proposer": "Lauri Lavanti", "kind": "vastaehdotus", "text": "Poistetaan kohta 2", "source": "introduction", "party": "vihr"}]),
        _item("M1", 7, "Eriävä mielipide",
              sections={"paatos": "Kunnanvaltuusto päätti ehdotuksen mukaisesti. Valtuutetut Lauri Lavanti (vihreät) ja Tiina Toinen (vihreät) jättivät päätöksestä eriävän mielipiteen."}),
        _item("M1", 8, "Valtuustoaloite 10/2025: Pride-liputus",
              sections={"selostus": "Lauri Lavanti (Vihreät) jätti kunnanvaltuuston kokouksessa seuraavan aloitteen."},
              initiative={"ref": "10/2025", "proposer": "Selostus Lauri Lavanti (Vihreät)", "party": "vihr", "name": None}),
        _item("M1", 9, "Valtuustoaloite 13/2025: koulujen pihat",
              sections={"selostus": "Ronja Karkinen, Lauri Lavanti, Veera Väisänen jättivät aloitteen."},
              initiative={"ref": "13/2025", "proposer": "Ronja Karkinen, Lauri Lavanti, Veera Väisänen", "party": None, "name": "Veera Väisänen"}),
        _item("M1", 10, "Nimikaima", sections={"selostus": "Laurea-ammattikorkeakoulu Oy:n yhtiökokous. Jäsen Lauri Valli saapui."}),
        _item("M1", 11, "Genetiivi", sections={"paatos": "Kunnanvaltuusto päätti valita Lauri Lavannin uudeksi varajäseneksi."}),
    ])
    m2 = _meeting("M2", "Kunnanhallitus", "2026-02-01", [
        _item("M2", 1, "Vastaus valtuustoaloitteeseen 10/2025: Pride-liputus",
              sections={"selostus": "Lauri Lavanti jätti aloitteen."},
              initiative={"ref": "10/2025", "proposer": "Selostus Lauri Lavanti", "party": None, "name": "Lauri Lavanti"}),
    ])
    m3 = _meeting("M3", "Kunnanvaltuusto", "2026-03-01", [
        _item("M3", 1, "Esityslistan äänestys", votes=[_vote(r25, jaa=[L, T], ei=[M], direction=_direction())]),
        _item("M3", 2, "Esityslistan evästys",
              sections={"kasittely": "Lauri Lavanti teki seuraavan evästysehdotuksen: Selvitetään. Evästystä kannatettiin yksimielisesti."},
              proposals=[{"proposer": "Lauri Lavanti", "kind": "evastysehdotus", "text": "Selvitetään", "source": "introduction", "party": "vihr"}]),
        _item("M3", 3, "Esityslistan tiedoksianto", sections={"paatos": "Merkittiin tiedoksi."}),
    ], doctype="Esityslista")
    # An agenda of his body that never names him: read with --provisional, nothing of his in it.
    m7 = _meeting("M7", "Kunnanvaltuusto", "2026-04-01", [
        _item("M7", 1, "Toisten äänestys", votes=[_vote(r25, jaa=[T, K], ei=[M], direction=_direction())]),
    ], doctype="Esityslista")
    m4 = _meeting("M4", "Toimitilapalvelujen lautakunta", "2024-03-01", [
        _item("M4", 1, "Varajäsenenä", votes=[_vote(r21, jaa=[L, T], ei=[M], direction=_direction(), named_by="surname", unresolved=["Tuntematon"])]),
    ])
    m5 = _meeting("M5", "Kunnanvaltuusto", "2025-11-01", [
        _item("M5", 1, "Etunimi ensin", votes=[_vote(r25, jaa=["Lauri Lavanti", T, K], ei=[M, N, V], direction=_direction(winner="ei"))]),
        # Seconded, not made: Matti Muu's proposal, lost in the second round after winning the first.
        _item("M5", 2, "Kannatettu",
              sections={"kasittely": "Matti Muu teki seuraavan vastaehdotuksen: Hylätään. Vastaehdotusta kannattivat Lauri Lavanti ja Tiina Toinen."},
              proposals=[{"proposer": "Matti Muu", "kind": "vastaehdotus", "text": "Hylätään", "source": "introduction", "party": "kok",
                          "seconders": ["Lauri Lavanti", "Tiina Toinen"]}],
              # Rounds without him, so the roll-call fixtures above keep their counts.
              votes=[_vote(r25, jaa=[M, N, V, K], ei=[T], direction=_direction(jaa_label="Matti Muun vastaehdotusta", ei_label="Kalle Kolmannen vastaehdotusta")),
                     _vote(r25, jaa=[T, K, N], ei=[M, V], direction=_direction(ei_label="Matti Muun vastaehdotusta"))]),
        _item("M5", 3, "Valtuustoaloite 14/2025: penkit",
              sections={"selostus": "Ronja Karkinen jätti aloitteen."},
              initiative={"ref": "14/2025", "proposer": "Ronja Karkinen", "party": None, "name": "Ronja Karkinen",
                          "first_signers": ["Ronja Karkinen"], "cosigners": ["Tiina Toinen", "Lauri Lavanti"]}),
    ])
    _write(data, "meetings/kunnanvaltuusto/M1.json", m1)
    _write(data, "meetings/kunnanhallitus/M2.json", m2)
    _write(data, "meetings/kunnanvaltuusto/M3.json", m3)
    _write(data, "meetings/toimitilapalvelujen-lautakunta/M4.json", m4)
    _write(data, "meetings/kunnanvaltuusto/M5.json", m5)
    _write(data, "meetings/kunnanvaltuusto/M7.json", m7)
    cache.mkdir(parents=True, exist_ok=True)
    cache_path(cache, m1["url"]).write_text(PARTICIPANTS_PAGE.format(name="Lavanti Lauri", role="jäsen"), encoding="utf-8")
    cache_path(cache, m4["url"]).write_text(PARTICIPANTS_PAGE.format(name="Lavanti Lauri", role="varajäsen"), encoding="utf-8")
    cache_path(cache, m2["url"]).write_text("<html><body>no table</body></html>", encoding="utf-8")
    # M5's page is not cached: unknown attendance, never fetched.


class PersonFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.cache = root / "cache"
        build_fixture(self.data, self.cache)
        self.patch = patch.object(crawl, "DATA_ROOT", self.data)
        self.patch.start()
        self.muni = _muni()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def build(self, **kw):
        return person.build(self.muni, cache_dir=self.cache, **kw)


class IdentityTest(PersonFixture):
    def test_name_seeds_ids_and_joins_every_spelling_and_term(self):
        rec = self.build(name="Lavanti Lauri")
        ids = [(i["term"], i["name"], i["result_ids"]) for i in rec["_meta"]["identities"]]
        self.assertEqual(ids, [("KV-2025", "Lauri Lavanti", [ID_2025]), ("KV-2025", "Lavanti Lauri", [ID_2025]),
                               ("KV-2021", "Lavanti Lauri", [ID_2021])])
        self.assertEqual(rec["_meta"]["terms"], ["KV-2021", "KV-2025"])
        # The first-name-first spelling is a row of the same candidacy, so M5's round is his.
        self.assertIn("M5-1-v1", [v["id"] for v in rec["votes"]])

    def test_result_id_restricts_to_its_terms(self):
        rec = self.build(result_ids=(ID_2025,))
        self.assertEqual({i["term"] for i in rec["_meta"]["identities"]}, {"KV-2025"})
        self.assertNotIn("M4-1-v1", [v["id"] for v in rec["votes"]])
        skipped = next(d for d in rec["dq"] if d["code"] == "rounds_outside_identity_terms")
        self.assertEqual(skipped["ids"], ["M4-1-v1"])
        both = self.build(result_ids=(ID_2025, ID_2021))
        self.assertIn("M4-1-v1", [v["id"] for v in both["votes"]])

    def test_unknown_result_id_is_an_error_and_unknown_name_is_not(self):
        with self.assertRaises(KeyError):
            self.build(result_ids=("kunta-2025:999:404",))
        rec = self.build(name="Eiole Erkki")
        self.assertEqual(rec["_meta"]["identities"], [])
        self.assertIn("no_persons_row", [d["code"] for d in rec["dq"]])
        self.assertEqual(rec["votes"], [])


class PresenceTest(PersonFixture):
    def test_presence_counts_and_substitutions(self):
        rec = self.build(name="Lavanti Lauri")
        self.assertEqual(rec["presence"], [
            {"body": "Toimitilapalvelujen lautakunta", "role_at_meeting": "varajäsen", "meetings": 1, "substitution": True},
            {"body": "Kunnanvaltuusto", "role_at_meeting": "jäsen", "meetings": 1, "substitution": False},
        ])
        self.assertEqual([(r["body"], r["role"], r["first"], r["last"]) for r in rec["roles"]],
                         [("Toimitilapalvelujen lautakunta", "varajäsen", "2024-03-01", "2024-03-01"),
                          ("Kunnanvaltuusto", "jäsen", "2025-10-01", "2025-10-01")])
        att = rec["_meta"]["attendance"]
        self.assertEqual((att["meetings_checked"], att["pages_uncached"], att["meetings_with_table"], att["from"]),
                         (4, 1, 2, "2024-03-01"))
        self.assertNotIn("rate", json.dumps(rec["presence"]))

    def test_participated_lists_every_item_of_an_attended_meeting(self):
        rec = self.build(name="Lavanti Lauri")
        by_item = {p["item"]: p for p in rec["participated"]}
        self.assertEqual(len(by_item), 12)  # 11 of M1 + 1 of M4; M5 (uncached page) is unknown
        self.assertEqual((by_item["M1-1"]["decided_by"], by_item["M1-1"]["voted"]), ("vote", True))
        self.assertEqual((by_item["M1-2"]["decided_by"], by_item["M1-2"]["voted"]), ("consensus", False))
        self.assertEqual(by_item["M1-4"]["decided_by"], "vote")
        self.assertNotIn("M5-1", by_item)


class VotesTest(PersonFixture):
    def test_rounds_are_judged_without_naming_a_position(self):
        rec = self.build(name="Lavanti Lauri")
        v = {r["id"]: r for r in rec["votes"]}
        self.assertEqual(len(v), 8)
        r1, r2, r3, r4, r5 = (v[f"M1-1-v{n}"] for n in range(1, 6))
        self.assertEqual((r1["his_side"], r1["with_group"], r1["with_winner"], r1["solo"]), ("JAA", True, True, False))
        self.assertEqual((r2["his_side"], r2["with_group"], r2["with_winner"]), ("EI", True, False))
        self.assertEqual((r3["his_side"], r3["own_group"]["majority"], r3["with_group"], r3["solo"]), ("JAA", "EI", False, True))
        self.assertEqual((r4["his_side"], r4["with_group"], r4["with_winner"]), ("TYHJÄ", None, None))
        self.assertEqual((r5["direction"], r5["winning_side"], r5["with_winner"], r5["with_group"]), (None, None, None, True))
        self.assertEqual(r1["own_group"], {"party": "vihr", "jaa": 3, "ei": 0, "tyhja": 0, "majority": "JAA"})
        self.assertEqual(r1["groups"]["kok"], {"jaa": 1, "ei": 1, "tyhja": 0, "majority": None})
        self.assertEqual(r3["winning_side"], "JAA")
        self.assertEqual(v["M5-1-v1"]["winning_side"], "EI")  # the stated winner, not the count
        self.assertEqual((v["M4-1-v1"]["term"], v["M4-1-v1"]["named_by"], v["M4-1-v1"]["unresolved"]),
                         ("KV-2021", "surname", ["Tuntematon"]))
        self.assertNotIn("M3-1-v1", v)

    def test_summary_rates_and_percentiles(self):
        rec = self.build(name="Lavanti Lauri")
        s = rec["summary"]
        # Judged: M1-1 r1 T, r2 T, r3 F, r5 T; M1-4 T; M4 T; M5 T -> 6/7 with the group.
        self.assertEqual((s["votes"], s["rounds_judged"], s["with_group_n"], s["with_group_rate"]), (8, 8, 7, 0.857))
        # Winner known: r1 T, r2 F, r3 T, M1-4 F, M4 T, M5 F -> 3/6.
        self.assertEqual((s["with_winner_n"], s["with_winner_rate"], s["solo_dissents"], s["low_n"]), (6, 0.5, 1, False))
        b = s["benchmark"]
        self.assertEqual(b["pool_n"], 6)  # every M1 voter has >= 5 rounds across KV-2021 + KV-2025
        self.assertIsNotNone(b["with_group_rate"]["percentile"])
        self.assertEqual(b["solo_dissents"]["median"], 0)
        self.assertEqual(person._percentile(0.5, [0.2, 0.5, 0.9, 1.0]), 37.5)
        self.assertIsNone(person._percentile(None, [1.0]))

    def test_unresolved_surname_is_not_a_pool_member(self):
        # Five rounds naming a bare "Paljas" that no participant list resolved.
        r25 = Roster(ROSTER_2025)
        rounds = [_vote(r25, jaa=["Muu Matti", "Paljas"], ei=["Neljäs Nelli"], direction=_direction(),
                        named_by="surname", unresolved=["Paljas"]) for _ in range(5)]
        _write(self.data / "testi", "meetings/kunnanvaltuusto/M8.json",
               _meeting("M8", "Kunnanvaltuusto", "2025-12-01", [_item("M8", 1, "Pelkät sukunimet", votes=rounds)]))
        self.assertEqual(self.build(name="Lavanti Lauri")["summary"]["benchmark"]["pool_n"], 6)


class ProposalsTest(PersonFixture):
    def test_outcomes_read_from_the_handling_text_and_rounds(self):
        rec = self.build(name="Lavanti Lauri")
        out = {p["item"]: p for p in rec["proposals"]}
        self.assertEqual({k: v["outcome"] for k, v in out.items()},
                         {"M1-3": "adopted_unanimously", "M1-4": "lost_vote", "M1-5": "lapsed", "M1-6": "unknown"})
        self.assertIn("yksimielisesti", out["M1-3"]["evidence"]["sentence"])
        self.assertEqual((out["M1-4"]["evidence"]["vote"], out["M1-4"]["evidence"]["side"]), ("M1-4-v1", "EI"))
        self.assertEqual(out["M1-4"]["proposer"], "Lauri Lavannin")  # matched through resolve_proposer
        self.assertEqual([d["ids"] for d in rec["dq"] if d["code"] == "proposal_outcome_unknown"], [["M1-6"]])

    def test_surname_only_label_counts_unless_a_namesake_proposed_too(self):
        surname_re, full_re = person.name_patterns("Lavanti", "Lauri")
        mine = {"proposer": "Lauri Lavanti", "kind": "vastaehdotus", "text": "Lisätään"}
        palautus = {"proposer": "Lauri Lavanti", "kind": "palautusehdotus", "text": "Palautetaan"}
        other = {"proposer": "Matti Muu", "kind": "vastaehdotus", "text": "Poistetaan"}
        rounds = [
            {"totals": {"jaa": 6, "ei": 4, "tyhja": 0}, "direction": _direction(ei_label="Lavannin palautusehdotusta", winner="jaa")},
            {"totals": {"jaa": 4, "ei": 6, "tyhja": 0}, "direction": _direction(ei_label="Lavannin muutosehdotusta")},
        ]
        item = {"id": "X-1", "sections": {}, "proposals": [mine, palautus, other], "votes": rounds}
        # The label's kind noun keeps the palautus round for the palautusehdotus only.
        self.assertEqual(person.proposal_outcome(item, palautus, full_re, surname_re)[0], "lost_vote")
        outcome, evidence = person.proposal_outcome(item, mine, full_re, surname_re)
        self.assertEqual((outcome, evidence["vote"]), ("won_vote", "X-1-v2"))
        # A namesake among the proposers: the surname alone no longer names this person.
        namesake = {**item, "proposals": [mine, other, {"proposer": "Liisa Lavanti", "kind": "evastysehdotus", "text": "x"}]}
        self.assertEqual(person.proposal_outcome(namesake, mine, full_re, surname_re)[0], "unknown")
        # The full name still does.
        named = {**namesake, "votes": [{"totals": {"jaa": 4, "ei": 6, "tyhja": 0}, "direction": _direction(ei_label="Lauri Lavannin muutosehdotusta")}]}
        self.assertEqual(person.proposal_outcome(named, mine, full_re, surname_re)[0], "won_vote")


    def test_seconded_proposals_are_listed_apart_with_the_final_outcome(self):
        rec = self.build(name="Lavanti Lauri")
        self.assertNotIn("M5-2", [p["item"] for p in rec["proposals"]])
        (s,) = rec["seconded"]
        self.assertEqual((s["item"], s["proposer"], s["kind"]), ("M5-2", "Matti Muu", "vastaehdotus"))
        # Won round 1, lost round 2: the outcome is the last round's (audit P17).
        self.assertEqual(s["outcome"], "lost_vote")
        self.assertEqual([(r["vote"], r["won"]) for r in s["evidence"]["rounds"]], [("M5-2-v1", True), ("M5-2-v2", False)])
        self.assertEqual(rec["_meta"]["counts"]["seconded"], 1)

    def test_outcome_walks_every_round(self):
        # 20251992-5: Mäkinen's counter-proposal wins round 1 (4-2) against Kari's and loses
        # round 2 (3-5) against Salminen's, which then wins round 3 against the pohjaehdotus.
        surname_re, full_re = person.name_patterns("Mäkinen", "Jenny")
        mine = {"proposer": "Jenny Mäkinen", "kind": "vastaehdotus", "text": "x"}
        others = [{"proposer": "Ville Salminen", "kind": "vastaehdotus", "text": "y"},
                  {"proposer": "Marko Kari", "kind": "vastaehdotus", "text": "z"}]
        rounds = [
            {"totals": {"jaa": 4, "ei": 2, "tyhja": 3}, "direction": _direction(jaa_label="Jenny Mäkisen vastaehdotusta", ei_label="Marko Karin vastaehdotusta")},
            {"totals": {"jaa": 5, "ei": 3, "tyhja": 1}, "direction": _direction(jaa_label="Ville Salmisen vastaehdotusta", ei_label="Jenny Mäkisen vastaehdotusta")},
            {"totals": {"jaa": 1, "ei": 7, "tyhja": 1}, "direction": _direction(ei_label="Ville Salmisen vastaehdotusta", winner="ei")},
        ]
        item = {"id": "20251992-5", "sections": {}, "proposals": [others[0], others[1], mine], "votes": rounds}
        outcome, evidence = person.proposal_outcome(item, mine, full_re, surname_re)
        self.assertEqual((outcome, evidence["vote"]), ("lost_vote", "20251992-5-v2"))
        self.assertEqual([r["won"] for r in evidence["rounds"]], [True, False])
        s_surname, s_full = person.name_patterns("Salminen", "Ville")
        outcome, evidence = person.proposal_outcome(item, others[0], s_full, s_surname)
        self.assertEqual((outcome, evidence["vote"]), ("won_vote", "20251992-5-v3"))

    def test_return_round_read_from_the_label_wording(self):
        # 20251944-3: "asian jatkokäsittelyä | asian palauttamista"; both sides parse as procedural.
        mine = {"proposer": "Purra Riikka", "kind": "palautusehdotus", "text": "Ohjelma palautetaan"}
        vote = {"totals": {"jaa": 29, "ei": 21, "tyhja": 1},
                "direction": _direction(jaa_label="asian jatkokäsittelyä", ei_label="asian palauttamista",
                                        jaa_kind="jatkokasittely", ei_kind="jatkokasittely")}
        item = {"id": "20251944-3", "sections": {}, "proposals": [mine], "votes": [vote]}
        surname_re, full_re = person.name_patterns("Purra", "Riikka")
        outcome, evidence = person.proposal_outcome(item, mine, full_re, surname_re)
        self.assertEqual((outcome, evidence["side"]), ("lost_vote", "EI"))


class InitiativesDissentsMentionsTest(PersonFixture):
    def test_initiatives_are_one_per_reference_in_date_order(self):
        rec = self.build(name="Lavanti Lauri")
        self.assertEqual([(i["ref"], i["named_as"], i["party"], [(r["date"], r["stage"]) for r in i["items"]]) for i in rec["initiatives"]], [
            ("10/2025", "proposer", "vihr", [("2025-10-01", "filed"), ("2026-02-01", "response")]),
            ("13/2025", "signatory", None, [("2025-10-01", "filed")]),
            ("14/2025", "cosigner", None, [("2025-11-01", "filed")]),
        ])
        self.assertEqual(rec["initiatives"][0]["title"], "Valtuustoaloite 10/2025: Pride-liputus")

    def test_dissent_names_the_person(self):
        rec = self.build(name="Lavanti Lauri")
        self.assertEqual([(d["item"], d["parties"]) for d in rec["dissents"]], [("M1-7", ["vihr"])])
        self.assertIn("Lauri Lavanti", rec["dissents"][0]["names"])

    def test_mentions_follow_inflection_and_skip_namesakes(self):
        rec = self.build(name="Lavanti Lauri")
        hits = {(m["item"], m["section"]): m["form"] for m in rec["mentions"]}
        self.assertEqual(hits[("M1-11", "paatos")], "full")
        self.assertNotIn(("M1-10", "selostus"), hits)
        self.assertIn(("M1-7", "paatos"), hits)
        self.assertEqual(rec["_meta"]["counts"]["mentioned_items"], len({k[0] for k in hits}))


class PatternTest(unittest.TestCase):
    def test_surname_stems_and_patterns(self):
        self.assertEqual(person.surname_stems("Lavanti"), {"Lavanti", "Lavanni", "Lavante", "Lavanne"})
        self.assertIn("Mäkise", person.surname_stems("Mäkinen"))
        self.assertIn("Lahde", person.surname_stems("Lahti"))
        surname_re, full_re = person.name_patterns("Lavanti", "Lauri")
        for text in ("Lauri Lavannin vastaehdotusta", "Lavanti Lauri", "Lauri Lavantia"):
            self.assertTrue(full_re.search(text), text)
        for text in ("Laurea-ammattikorkeakoulu", "Lauri Valli", "lavantauti"):
            self.assertIsNone(surname_re.search(text), text)
        self.assertTrue(surname_re.search("(Pekkarniemi, Lavanti, Lahti)"))


class ProvisionalTest(PersonFixture):
    def test_default_output_carries_no_provisional_rows(self):
        rec = self.build(name="Lavanti Lauri")
        self.assertFalse(any("provisional" in row for key in ("votes", "proposals", "participated") for row in rec[key]))
        self.assertEqual(rec["_meta"]["provisional"]["enabled"], False)
        self.assertEqual(rec["_meta"]["provisional"]["meetings"], [])

    def test_flag_adds_flagged_rows_from_agendas_of_his_bodies(self):
        rec = self.build(name="Lavanti Lauri", provisional=True)
        v = {r["id"]: r for r in rec["votes"]}
        self.assertEqual(len(v), 9)
        self.assertEqual((v["M3-1-v1"]["provisional"], v["M3-1-v1"]["his_side"], v["M3-1-v1"]["with_winner"]), (True, "JAA", True))
        self.assertNotIn("provisional", v["M1-1-v1"])
        prop = next(p for p in rec["proposals"] if p["item"] == "M3-2")
        self.assertEqual((prop["provisional"], prop["outcome"]), (True, "adopted_unanimously"))
        part = {p["item"]: p for p in rec["participated"] if p.get("provisional")}
        self.assertEqual(sorted(part), ["M3-1", "M3-2", "M3-3"])
        self.assertEqual((part["M3-3"]["decided_by"], part["M3-3"]["presence_from"]), ("consensus", "named_in_meeting"))
        self.assertEqual(len(rec["participated"]), 15)
        # M7 is his body's agenda but names him nowhere: read, listed, nothing counted.
        meta = rec["_meta"]["provisional"]
        self.assertEqual([(m["id"], m["doctype"], m["roll_calls"], m["names_person"]) for m in meta["meetings"]],
                         [("M3", "Esityslista", 1, True), ("M7", "Esityslista", 1, False)])
        self.assertEqual((meta["votes"], meta["proposals"], meta["participated"]), (1, 1, 3))
        self.assertNotIn("M7-1", {p["item"] for p in rec["participated"]})
        excluded = next(d for d in rec["dq"] if d["code"] == "excluded_meetings")["meetings"]
        self.assertEqual([(m["id"], m.get("provisional")) for m in excluded], [("M3", True), ("M7", True)])
        self.assertEqual(rec["summary"]["votes"], 9)


class DqTest(PersonFixture):
    def test_excluded_meetings(self):
        rec = self.build(name="Lavanti Lauri")
        codes = {d["code"]: d for d in rec["dq"]}
        self.assertEqual(codes["excluded_meetings"]["meetings"], [
            {"id": "M3", "date": "2026-03-01", "body": "Kunnanvaltuusto", "doctype": "Esityslista",
             "roll_calls": 1, "names_person": 1, "reason": "doctype"},
            {"id": "M7", "date": "2026-04-01", "body": "Kunnanvaltuusto", "doctype": "Esityslista",
             "roll_calls": 1, "names_person": 0, "reason": "doctype"}])
        self.assertEqual(codes["attendance_from"]["date"], "2024-03-01")
        self.assertEqual(codes["attendance_pages_uncached"]["count"], 1)
        self.assertEqual(codes["no_direction"]["ids"], ["M1-1-v5"])
        self.assertEqual(codes["unresolved_surnames"]["ids"], ["M4-1-v1"])


class CliTest(PersonFixture):
    def test_person_exits_before_a_fetcher_is_built(self):
        yaml_path = Path(self.tmp.name) / "testi.yaml"
        yaml_path.write_text(
            "slug: testi\nsubdomain: testi\nmunicipality_code: '999'\nterms:\n"
            "  - election: KV-2025\n    start: '2025-06-01'\n  - election: KV-2021\n    start: '2021-08-01'\n",
            encoding="utf-8",
        )
        out = io.StringIO()
        with patch.object(cli, "Fetcher", side_effect=AssertionError("Fetcher built")), contextlib.redirect_stdout(out):
            code = cli.main(["person", "-m", str(yaml_path), "--cache-dir", str(self.cache),
                             "--name", "Lavanti Lauri", "--json"])
        self.assertEqual(code, 0)
        rec = json.loads(out.getvalue())
        self.assertEqual(rec["_meta"]["counts"]["votes"], 8)
        self.assertEqual(rec["_meta"]["attendance"]["meetings_with_table"], 2)
        text = io.StringIO()
        with patch.object(cli, "Fetcher", side_effect=AssertionError("Fetcher built")), contextlib.redirect_stdout(text):
            self.assertEqual(cli.main(["person", "-m", str(yaml_path), "--cache-dir", str(self.cache),
                                       "--result-id", ID_2025, ID_2021]), 0)
        self.assertIn("Roll calls (his_side is raw", text.getvalue())
        prov = io.StringIO()
        with patch.object(cli, "Fetcher", side_effect=AssertionError("Fetcher built")), contextlib.redirect_stdout(prov):
            self.assertEqual(cli.main(["person", "-m", str(yaml_path), "--cache-dir", str(self.cache),
                                       "--name", "Lavanti Lauri", "--provisional", "--json"]), 0)
        self.assertEqual(json.loads(prov.getvalue())["_meta"]["counts"]["votes"], 9)
        err = io.StringIO()
        with patch.object(cli, "Fetcher", side_effect=AssertionError("Fetcher built")), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["person", "-m", str(yaml_path), "--result-id", "kunta-2025:999:404"]), 2)


if __name__ == "__main__":
    unittest.main()
