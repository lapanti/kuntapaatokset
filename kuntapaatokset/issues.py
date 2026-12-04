"""Issue/topic scaffold for the "what each party drives" report.

This is a *deterministic scaffold only*. It computes what can be had without judgment and marks it
as such; the directional reading ("what did JAA mean here?") is left to whoever writes a report
on top of it, from `votes[].direction` and the minutes, because JAA/EI is framing-dependent (pohjaehdotus vs vastaehdotus) and a raw
vote is never "for"/"against" in itself.

Two things this module produces, both framing-independent:
  1. A *machine-suggested* theme tag per contested item and per initiative, from keywords over the
     title + decision text. First matching rule wins; every tag is flagged `theme_suggested` so the
     report author knows to review and may reassign or multi-tag.
  2. A theme x party *participation* matrix (how many roll calls on a theme a party took part in) and
     normalized initiative authorship — counts only, no direction.

It never infers vote direction. Reuses `analysis.build_report` for the vote/initiative backbone so
the numbers reconcile with `<muni>-party-behavior.json`.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .analysis import REPORTS_ROOT, build_report
from .config import Municipality

# Cross-term code split: Pro Kirkkonummi is `prok` in the 2025 candidate file, `pro yl` in 2021.
# Same party — merge so it is one row. Extend as other municipalities surface split codes.
PARTY_ALIASES = {"pro yl": "prok"}


def norm_party(p: str) -> str:
    return PARTY_ALIASES.get(p, p)


# Ordered theme ruleset over lowercased "title + decision". First match wins; this is a *suggestion*
# the report author reviews. Order puts the more specific / more salient theme first so, e.g., a
# kotoutuminen item lands in arvot rather than talous, and a metsä item in ympäristö rather than
# kaavoitus. Finnish is agglutinative, so these are stems matched as substrings (no word boundaries).
THEME_RULES: list[tuple[str, str]] = [
    ("arvot/yhdenvertaisuus",
     (r"pride|liputus|liputt|tasa-arvo|yhdenvertais|syrjin|rasismi|antirasi|kotoutu|maahanmuutt|"
     r"monikulttuur|kuukautisvälin|vähemmist|saamelais|ihmisoikeu|ihmiskaup|hyväksikäyt|"
     r"siirtokun|israel|ruotsinkiel|kaksikielis|kielikylp")),
    ("ympäristö/luonto/metsä",
     (r"metsä|luonto|luontovii|ympärist|ilmasto|energia|energian|hiili|kierrätys|muovi|vieraslaj|"
     r"aurinkopan|aurinkopuisto|ekologi|kompensaatio|järvien|vesist|virtaves|ranta.{0,20}kunnost|"
     r"melu|ylijäämäma|monimuotoisu|lumo-ohjel")),
    ("kaavoitus/maankäyttö",
     (r"kaava|asemakaav|yleiskaav|maankäyt|tonttij|maanhankin|käynnistämissopimu|hankesuunnitel|"
     r"kiinteistö.{0,20}(myyn|myyt|osto)|rakennuttajaorgan|nähtäville|kaavoitusohjel|"
     r"alueidenkäyttöla|rakennusjärjesty|asuntomessu")),
    ("talous/verotus",
     (r"talousarvi|taloussuunnitel|veroprosent|kiinteistövero|tilinpää|osavuosikatsau|määräraha|"
     r"kestäv.{0,15}kuntatalou|talouden tasapain|kannustinjärjest|lisämäärärah|budjet")),
    ("sivistys/koulutus/varhaiskasvatus",
     (r"koulu|opetus|varhaiskasvatu|päiväkot|oppilas|toisen asteen|kirjasto|lukio|"
     r"iltapäivätoimin|iltapäiväkäyt|aamupala|kouluruo|kasvisruo|omnia|someturv|monitoimitalo")),
    ("sote/hyvinvointi",
     (r"hyvinvoin|terveyt|terveys|sosiaali|vanhus|ikäänty|omaishoi|vammais|hyvinvointialue|"
     r"kaikukort|asunnottom|toimintakyv|esteet")),
    ("liikenne/infra",
     (r"liiken|\btie\b|teiden|tienpito|tienpid|katu|jalkakäytäv|suojatie|risteys|joukkoliiken|"
     r"pyöräi|kunnossapit|auraus|talvikunnossa|vessa|käymälä|\bsilta\b|väylä|oppilaskulje|"
     r"koulukulje|länsirata|\braide|\brata\b")),
    ("elinkeino/yrittäjyys/työllisyys",
     (r"yrittäj|elinkein|elinvoima|työllisy|työpaik|kesätyö|matkailu|parenteesikesku|"
     r"te-palvelu|työvoimapalvelu|yritysneuvon|aluekehity")),
    ("henkilöstö/hankinnat",
     (r"henkilöst|rekrytoin|\bvirka|viran.{0,10}(täyt|hoit)|hankinnoi|hankinta|kilpailut|"
     r"määräaikai.{0,15}työsuhde|työsuhtei|robottipoh|siivou")),
    ("hallinto/avoimuus",
     (r"avoimuu|osallistuv.{0,10}budjet|tiedonsaan|läpinäky|korruptio|sisäisen tarkast|"
     r"hallintosään|johtosään|tarkastaj|selvity.{0,15}riippumat|järjestöystäväl|otto-oikeu|"
     r"valtuutettujen lukumäär|valtuustopaik|yhteistoimintasopimu|osakassopimu|västra")),
    ("kulttuuri/vapaa-aika",
     (r"kulttuur|liikun|urheilu|jalkapallo|hiihto|\blatu\b|ladun|jääkent|jääratoj|frisbeegolf|"
     r"graffiti|uimaran|uimahal|vesijump|puisto|leikkipaik|nuoriso|walkers|kirsikkapui|merellin")),
]
_THEME_RES = [(name, re.compile(pat, re.IGNORECASE)) for name, pat in THEME_RULES]
UNCLASSIFIED = "luokittelematon"


def classify_theme(title: str | None, decision: str | None) -> str:
    text = f"{title or ''} {decision or ''}"
    for name, rx in _THEME_RES:
        if rx.search(text):
            return name
    return UNCLASSIFIED


def build_issues(muni: Municipality) -> dict:
    report = build_report(muni)

    # --- tag contested items + build the framing-independent participation matrix ---
    contested = []
    matrix: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    votes_per_theme: dict[str, int] = defaultdict(int)
    parties_seen: set[str] = set()
    for c in report["contested"]:
        theme = classify_theme(c.get("title"), c.get("decision"))
        row = {**c, "theme": theme, "theme_suggested": True}
        # normalize party labels in the per-vote breakdown
        by_party = defaultdict(lambda: {"jaa": 0, "ei": 0, "tyhja": 0})
        for p, counts in c.get("by_party", {}).items():
            np = norm_party(p)
            for o in ("jaa", "ei", "tyhja"):
                by_party[np][o] += counts.get(o, 0)
        row["by_party"] = {p: dict(v) for p, v in by_party.items()}
        contested.append(row)
        # participation matrix: non-suspect votes only, count each party that took part
        if not c.get("suspect"):
            votes_per_theme[theme] += 1
            for p, counts in by_party.items():
                if sum(counts.values()) > 0:
                    matrix[theme][p] += 1
                    parties_seen.add(p)

    # --- tag initiatives + normalized authorship ---
    initiatives = []
    init_theme_party: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    init_by_party: dict[str, int] = defaultdict(int)
    init_per_theme: dict[str, int] = defaultdict(int)
    for rec in report["initiatives"]:
        theme = classify_theme(rec.get("title"), None)
        party = norm_party(rec.get("party") or "tuntematon")
        initiatives.append({**rec, "party": party, "theme": theme, "theme_suggested": True})
        init_by_party[party] += 1
        init_per_theme[theme] += 1
        init_theme_party[theme][party] += 1

    # --- normalized voting profile + agreements (cohesion cannot be re-averaged across a merge,
    #     so where an alias merge would combine two rows we keep them and note it) ---
    parties = _merge_party_rows(report["parties"])
    agreements = _merge_agreements(report["agreements"])

    theme_order = [name for name, _ in THEME_RULES] + [UNCLASSIFIED]
    party_order = sorted(parties_seen, key=lambda p: (p == "tuntematon", p))

    return {
        "municipality": muni.slug,
        "date_range": report.get("date_range"),
        "roll_call_votes": report.get("roll_call_votes"),
        "suspect_votes_excluded": report.get("suspect_votes_excluded"),
        "coverage": report.get("coverage"),
        "theme_taxonomy": theme_order,
        "themes_are_machine_suggested": True,
        "party_order": party_order,
        "matrix": {t: dict(matrix[t]) for t in theme_order if t in matrix},
        "votes_per_theme": {t: votes_per_theme[t] for t in theme_order if t in votes_per_theme},
        "initiatives_per_theme": {t: init_per_theme[t] for t in theme_order if t in init_per_theme},
        "initiatives_by_party": dict(sorted(init_by_party.items(), key=lambda kv: -kv[1])),
        "initiatives_theme_party": {t: dict(init_theme_party[t]) for t in theme_order if t in init_theme_party},
        "parties": parties,
        "agreements": agreements,
        "initiatives": initiatives,
        "contested": contested,
    }


def _merge_party_rows(rows: list[dict]) -> list[dict]:
    """Merge alias rows (e.g. pro yl -> prok): sum cast + roll_calls; cohesion is a weighted mean.

    Caveat: `roll_calls` is a naive sum, so it slightly *overcounts* a merged party in the rare vote
    where both codes appear at once (own-term `prok` + a cross-boundary member attributed via the
    2021 `pro yl` fallback). The theme matrix normalizes *before* counting participation and so is the
    exact distinct-vote figure; prefer it (`matrix` column sums) for the report's participation counts.
    `cast` is per-name and unaffected."""
    acc: dict[str, dict] = {}
    for r in rows:
        p = norm_party(r["party"])
        a = acc.setdefault(p, {"party": p, "roll_calls": 0, "cast": {"jaa": 0, "ei": 0, "tyhja": 0},
                              "_coh_sum": 0.0, "_coh_n": 0})
        a["roll_calls"] += r["roll_calls"]
        for o in ("jaa", "ei", "tyhja"):
            a["cast"][o] += r["cast"].get(o, 0)
        if r.get("cohesion") is not None:
            a["_coh_sum"] += r["cohesion"] * r["roll_calls"]
            a["_coh_n"] += r["roll_calls"]
    out = []
    for p, a in acc.items():
        cohesion = round(a["_coh_sum"] / a["_coh_n"], 3) if a["_coh_n"] else None
        out.append({"party": p, "roll_calls": a["roll_calls"], "cast": a["cast"], "cohesion": cohesion})
    return sorted(out, key=lambda r: (r["party"] == "tuntematon", r["party"]))


def _merge_agreements(rows: list[dict]) -> list[dict]:
    """Sum same/total over alias-normalized pairs; drop self-pairs created by the merge."""
    acc: dict[tuple, dict] = {}
    for r in rows:
        a, b = sorted((norm_party(r["pair"][0]), norm_party(r["pair"][1])))
        if a == b:
            continue
        rec = acc.setdefault((a, b), {"pair": [a, b], "same": 0, "total": 0})
        rec["same"] += r["same"]
        rec["total"] += r["total"]
    out = [{**v, "rate": round(v["same"] / v["total"], 3) if v["total"] else 0.0} for v in acc.values()]
    return sorted(out, key=lambda r: -r["total"])


def render_worksheet(scaffold: dict) -> str:
    L: list[str] = []
    rng = scaffold.get("date_range")
    L.append(f"# Aiheet — koneistettu luonnos ({scaffold['municipality']})\n")
    L.append(
        "> **Koneen ehdottamat aihetunnisteet.** Jokainen `theme` on avainsanapohjainen ehdotus "
        "otsikosta + päätöstekstistä (ensimmäinen osuma voittaa) ja vaatii tarkistuksen. Suunta "
        "(mitä JAA/EI tarkoitti) EI ole tässä — se luetaan pöytäkirjasta erikseen. Tämä tiedosto on "
        "raportin työpohja, ei julkaistava raportti.\n"
    )
    if rng:
        L.append(f"Kattavuus: {rng[0]}–{rng[1]}, {scaffold['roll_call_votes']} nimenhuutoäänestystä "
                 f"({scaffold['suspect_votes_excluded']} epävarmaa jätetty koontimatriisista).\n")

    L.append("## Aihe × puolue — osallistumismatriisi\n")
    L.append("Montako (ei-epävarmaa) nimenhuutoäänestystä kustakin aiheesta puolue oli mukana. "
             "Kehyksestä riippumaton osallistumisluku, EI kanta.\n")
    parties = scaffold["party_order"]
    L.append("| Aihe | Äänestyksiä | " + " | ".join(parties) + " |")
    L.append("|---|--:|" + "--:|" * len(parties))
    for theme in scaffold["theme_taxonomy"]:
        row = scaffold["matrix"].get(theme)
        if not row:
            continue
        n = scaffold["votes_per_theme"].get(theme, 0)
        cells = " | ".join(str(row.get(p, 0)) for p in parties)
        L.append(f"| {theme} | {n} | {cells} |")
    L.append("")

    L.append("## Aloitteet aiheittain (kuka jättää)\n")
    L.append("| Aihe | Aloitteita | Puolueittain |")
    L.append("|---|--:|---|")
    for theme in scaffold["theme_taxonomy"]:
        tp = scaffold["initiatives_theme_party"].get(theme)
        if not tp:
            continue
        n = scaffold["initiatives_per_theme"].get(theme, 0)
        by = ", ".join(f"{p} {c}" for p, c in sorted(tp.items(), key=lambda kv: -kv[1]))
        L.append(f"| {theme} | {n} | {by} |")
    L.append("")

    L.append("## Äänestykset aiheittain — suunta luettavaksi\n")
    L.append("Täytä `SUUNTA` lukemalla pöytäkirjan äänestysjärjestys (pohja- vs vastaehdotus). "
             "`⚠` = epävarma (jätetty matriisista).\n")
    by_theme: dict[str, list[dict]] = defaultdict(list)
    for c in scaffold["contested"]:
        by_theme[c["theme"]].append(c)
    for theme in scaffold["theme_taxonomy"]:
        items = by_theme.get(theme)
        if not items:
            continue
        L.append(f"### {theme}\n")
        for c in items:
            flag = " ⚠" if c.get("suspect") else ""
            vi = f" (äänestys {c['vote_index']})" if c.get("vote_index", 1) > 1 else ""
            t = c.get("totals") or {}
            L.append(f"- **{c['date']} · {c['body']} · § {c['section']}{vi}{flag}** — "
                     f"{(c['title'] or '').strip()}")
            bd = ", ".join(f"{p}: {'/'.join(str(v[o]) for o in ('jaa','ei','tyhja'))}"
                           for p, v in sorted(c["by_party"].items()))
            L.append(f"  - JAA {t.get('jaa')} / EI {t.get('ei')} / Tyhjä {t.get('tyhja')} — {bd}")
            if c.get("decision"):
                L.append(f"  - Päätös: {c['decision'][:300]}")
            if c.get("url"):
                L.append(f"  - [Lähde]({c['url']}) · SUUNTA: _______")
        L.append("")
    return "\n".join(L) + "\n"


def write_scaffold(muni: Municipality) -> tuple[dict, Path]:
    scaffold = build_issues(muni)
    REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    json_path = REPORTS_ROOT / f"{muni.slug}-issues-scaffold.json"
    md_path = REPORTS_ROOT / f"{muni.slug}-issues-scaffold.md"
    json_path.write_text(json.dumps(scaffold, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_worksheet(scaffold), encoding="utf-8")
    return scaffold, md_path
