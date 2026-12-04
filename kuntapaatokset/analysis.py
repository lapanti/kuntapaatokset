"""Party-behavior analysis over crawled roll-call votes.

Honesty constraint: in these minutes JAA/EI is defined per vote by the äänestysjärjestys
(often pohjaehdotus vs vastaehdotus), so a raw "JAA" is NOT "in favor" in any global sense.
Metrics here are therefore framing-independent:

  - cohesion: how unified a party votes (share on its own majority side).
  - agreement: how often two parties land on the *same* side — same-side is same-side
    whatever JAA meant that day, so this reveals coalitions without interpreting the question.

The contested-items list carries each decision's text and a permalink so the raw record can be
read directly. Initiative (aloite) authorship — the other half of "what a party drove" — is
not attributed yet (proposer parsing is future work); only voted items are analyzed here.
"""

from __future__ import annotations

import json
from collections import defaultdict
from itertools import combinations
from pathlib import Path

from .config import Municipality
from .crawl import (
    DATA_ROOT,
    is_in_term,
    load_rosters,
    load_term_maps,
)
from .roster import Roster

REPORTS_ROOT = Path(__file__).resolve().parent.parent / "analysis" / "reports"


# Coalition percentages below this many shared votes are statistically meaningless.
MIN_AGREE_N = 10


def _load_meetings(muni: Municipality) -> tuple[list[dict], int]:
    """In-term Pöytäkirja meetings, plus a count of meetings skipped as out-of-term.

    Excludes agendas (Esityslista — no votes) and pre-term minutes (the roster is one
    election's candidates, so party attribution outside its term would misattribute)."""
    meetings, skipped = [], 0
    for path in sorted((DATA_ROOT / muni.slug / "meetings").rglob("*.json")):
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if is_in_term(meeting, muni):
            meetings.append(meeting)
        elif meeting.get("doctype") == "Pöytäkirja":
            skipped += 1  # real minutes, but outside this roster's term
    return meetings, skipped


def _vote_by_party(attributed: dict[str, list[tuple]]) -> dict[str, dict[str, int]]:
    """{party: {jaa, ei, tyhja}} for one vote, from `Roster.attributed` per outcome."""
    by_party: dict[str, dict[str, int]] = defaultdict(lambda: {"jaa": 0, "ei": 0, "tyhja": 0})
    for outcome, rows in attributed.items():
        for party, _ in rows:
            by_party[party or "tuntematon"][outcome] += 1
    return dict(by_party)


def _side(counts: dict[str, int]) -> str | None:
    """A party's majority side, ignoring blanks. None if tied or blanks-only."""
    if counts["jaa"] > counts["ei"]:
        return "JAA"
    if counts["ei"] > counts["jaa"]:
        return "EI"
    return None


def build_report(muni: Municipality) -> dict:
    rosters = load_rosters(muni)  # layered: own term + cross-term fallback
    # Own-term-only rosters (with overrides) to distinguish confident own-term matches from
    # fallback inference in the coverage breakdown.
    term_maps = load_term_maps(muni)
    own_rosters = {e: Roster({**m, **muni.roster_overrides}) for e, m in term_maps.items()}
    meetings, skipped_out_of_term = _load_meetings(muni)

    party_cast: dict[str, dict[str, int]] = defaultdict(lambda: {"jaa": 0, "ei": 0, "tyhja": 0})
    party_votes = defaultdict(int)          # roll calls a party took part in
    cohesion_sum: dict[str, float] = defaultdict(float)
    cohesion_n: dict[str, int] = defaultdict(int)
    agree_same: dict[tuple, int] = defaultdict(int)
    agree_total: dict[tuple, int] = defaultdict(int)
    contested: list[dict] = []
    # `report`: no roster match, party taken from the roll-call report's own printed party.
    coverage = {"own": 0, "fallback": 0, "report": 0, "tuntematon": 0}
    # How many roll calls have a sourced äänestysjärjestys. Reported alongside every directional
    # output so a reader can see how much of the record supports a directional reading at all.
    direction_coverage = {"parsed": 0, "agent": 0, "unresolved": 0}
    direction_kinds: dict[str, int] = defaultdict(int)

    n_votes = n_suspect = 0
    for m in meetings:
        term = muni.term_for_date(m.get("date"))
        roster = rosters.get(term.election) if term else None
        own = own_rosters.get(term.election) if term else None
        for item in m["items"]:
            for vi, vote in enumerate(item["votes"], 1):
                n_votes += 1
                attributed = {
                    o: (roster or Roster({})).attributed(vote, o) for o in ("jaa", "ei", "tyhja")
                }
                by_party = _vote_by_party(attributed)
                # coverage split: own-term match vs cross-term fallback vs unresolved
                for outcome in ("jaa", "ei", "tyhja"):
                    for name, (_, how) in zip(vote.get(outcome, []), attributed[outcome]):
                        if how == "roster" and own and own.party(name):
                            coverage["own"] += 1
                        elif how == "roster":
                            coverage["fallback"] += 1
                        elif how == "report":
                            coverage["report"] += 1
                        else:
                            coverage["tuntematon"] += 1
                direction = vote.get("direction")
                if direction:
                    direction_coverage[
                        "agent" if direction.get("source") == "agent" else "parsed"
                    ] += 1
                    direction_kinds[direction.get("kind") or "unknown"] += 1
                else:
                    direction_coverage["unresolved"] += 1
                contested.append({
                    "date": m.get("date"), "body": m.get("body"),
                    "section": item.get("ordinal"), "title": item.get("title"),
                    "decision": item.get("decision"), "url": item.get("url"),
                    "totals": vote.get("totals"), "vote_index": vi,
                    "suspect": bool(vote.get("suspect")), "by_party": by_party,
                    "direction": direction,
                })
                # A suspect vote has a name list that failed its own count check (a run-together
                # name, a leaked fragment) — keep it browsable above, but exclude it from the
                # aggregate party statistics it would distort.
                if vote.get("suspect"):
                    n_suspect += 1
                    continue
                sides: dict[str, str] = {}
                for party, counts in by_party.items():
                    total = sum(counts.values())
                    party_votes[party] += 1
                    for o in ("jaa", "ei", "tyhja"):
                        party_cast[party][o] += counts[o]
                    if total >= 2:  # cohesion is meaningless for a lone voter
                        cohesion_sum[party] += max(counts.values()) / total
                        cohesion_n[party] += 1
                    side = _side(counts)
                    if side and party != "tuntematon":
                        sides[party] = side
                for a, b in combinations(sorted(sides), 2):
                    agree_total[(a, b)] += 1
                    agree_same[(a, b)] += sides[a] == sides[b]

    # --- initiatives (valtuustoaloitteet): who drives, not just how they vote ---
    # Distinct by reference (an aloite recurs at filing and at response); keep the first
    # attribution. Party from the named valtuustoryhmä, else the proposer's roster party.
    initiatives: dict[str, dict] = {}
    for m in meetings:
        term = muni.term_for_date(m.get("date"))
        roster = rosters.get(term.election) if term else None
        for item in m["items"]:
            ini = item.get("initiative")
            if not ini or not ini.get("ref"):
                continue
            party = ini.get("party") or (roster.party(ini["name"]) if roster and ini.get("name") else None)
            ref = ini["ref"]
            if ref not in initiatives or (party and not initiatives[ref]["party"]):
                initiatives[ref] = {
                    "ref": ref, "party": party, "proposer": ini.get("name") or ini.get("proposer"),
                    "date": m.get("date"), "title": item.get("title"), "url": item.get("url"),
                }
    init_by_party: dict[str, int] = defaultdict(int)
    init_by_year: dict[str, int] = defaultdict(int)
    for rec in initiatives.values():
        init_by_party[rec["party"] or "tuntematon"] += 1
        year = (rec["ref"] or "/").split("/")[-1]
        if year.isdigit():
            init_by_year[year] += 1
    crawl_start_year = min((m["date"] for m in meetings if m.get("date")), default="0000")[:4]
    init_in_window = sum(n for y, n in init_by_year.items() if y >= crawl_start_year)

    parties = sorted(party_votes, key=lambda p: (p == "tuntematon", p))
    party_rows = []
    for p in parties:
        n = cohesion_n[p]
        # "tuntematon" is a bag of unrelated unresolved voters — a cohesion figure is meaningless.
        cohesion = None if p == "tuntematon" else (round(cohesion_sum[p] / n, 3) if n else None)
        party_rows.append({
            "party": p,
            "roll_calls": party_votes[p],
            "cast": party_cast[p],
            "cohesion": cohesion,
        })
    agreements = [
        {"pair": pair, "same": agree_same[pair], "total": agree_total[pair],
         "rate": round(agree_same[pair] / agree_total[pair], 3)}
        for pair in sorted(agree_total, key=lambda k: -agree_total[k])
    ]

    dates = [m["date"] for m in meetings if m.get("date")]
    return {
        "municipality": muni.slug,
        "terms": [{"election": t.election, "start": t.start} for t in muni.terms],
        "meetings": len(meetings),
        "skipped_out_of_term": skipped_out_of_term,
        "date_range": [min(dates), max(dates)] if dates else None,
        "roll_call_votes": n_votes,
        "suspect_votes_excluded": n_suspect,
        "coverage": coverage,
        "direction_coverage": direction_coverage,
        "direction_kinds": dict(sorted(direction_kinds.items())),
        "parties": party_rows,
        "agreements": agreements,
        "initiatives": sorted(initiatives.values(), key=lambda r: (r["date"] or "", r["ref"])),
        "initiatives_by_party": dict(sorted(init_by_party.items(), key=lambda kv: -kv[1])),
        "initiatives_by_year": dict(sorted(init_by_year.items())),
        "initiatives_in_window": init_in_window,
        "crawl_start_year": crawl_start_year,
        "contested": contested,
    }


def render_markdown(report: dict) -> str:
    L: list[str] = []
    rng = report["date_range"]
    L.append(f"# Puoluekäyttäytyminen — {report['municipality']}\n")
    L.append(
        f"{report['meetings']} pöytäkirjaa"
        + (f" ({rng[0]}–{rng[1]})" if rng else "")
        + f", {report['roll_call_votes']} nimenhuutoäänestystä.\n"
    )
    terms = report.get("terms") or []
    term_str = ", ".join(f"{t['election']} ({t['start']}–)" for t in terms) or "ei rosteria"
    scope = f"Puolueet osoitettu kunkin kokouksen valtuustokauden rosterista: {term_str}."
    if report.get("skipped_out_of_term"):
        scope += (f" {report['skipped_out_of_term']} pöytäkirjaa jätetty pois "
                  "(edeltää tunnettuja valtuustokausia).")
    L.append("> " + scope + "\n")
    L.append(
        "> JAA/EI määräytyy äänestyskohtaisesti (usein pohja- vs. vastaehdotus), joten "
        "yksittäinen JAA ei tarkoita \"puolesta\". Koheesio ja samanpuolisuus ovat "
        "kehyksestä riippumattomia; tulkitse yksittäiset päätökset alla olevista linkeistä.\n"
    )
    cov = report.get("coverage") or {}
    cov_tot = sum(cov.values()) or 1
    L.append(
        f"> Puolueosuvuus: {cov.get('own',0)} omalta kaudelta ({100*cov.get('own',0)/cov_tot:.0f}%), "
        f"{cov.get('fallback',0)} kausirajan yli päätellen ({100*cov.get('fallback',0)/cov_tot:.0f}%, "
        f"kausien vaihdoksen yli palvelevat), "
        + (
            f"{cov['report']} äänestysraportin ilmoittamasta puolueesta, kun rosteri ei "
            f"tunnista pelkkää sukunimeä ({100*cov['report']/cov_tot:.0f}%), "
            if cov.get("report") else ""
        )
        + f"{cov.get('tuntematon',0)} tuntematon "
        f"({100*cov.get('tuntematon',0)/cov_tot:.0f}%, mm. lautakuntien ei-ehdokkaat). "
        f"{report.get('suspect_votes_excluded',0)} epävarmaa äänestystä jätetty pois "
        "koontiluvuista (mukana alla, merkitty ⚠).\n"
    )

    dcov = report.get("direction_coverage") or {}
    dtot = sum(dcov.values())
    if dtot:
        kinds = report.get("direction_kinds") or {}
        kind_str = ", ".join(f"{k} {v}" for k, v in kinds.items()) or "–"
        L.append(
            f"> Äänestysjärjestys luettu {dcov.get('parsed',0)} äänestyksestä koneellisesti ja "
            f"{dcov.get('agent',0)} tarkistettuna; {dcov.get('unresolved',0)} jäi auki "
            f"({100*dcov.get('unresolved',0)/dtot:.0f}%). Vain luetut kertovat, mitä JAA ja EI "
            f"kyseisessä äänestyksessä tarkoittivat — auki jääneistä suuntaa ei voi päätellä. "
            f"Laji: {kind_str}.\n"
        )

    L.append("## Puolueiden äänestysprofiili\n")
    L.append("| Puolue | Äänestyksiä | JAA | EI | Tyhjä | Koheesio |")
    L.append("|---|--:|--:|--:|--:|--:|")
    for r in report["parties"]:
        c = r["cast"]
        coh = "—" if r["cohesion"] is None else f"{r['cohesion']:.2f}"
        L.append(f"| {r['party']} | {r['roll_calls']} | {c['jaa']} | {c['ei']} | {c['tyhja']} | {coh} |")
    L.append("")

    if report["agreements"]:
        L.append("## Puolueparien samanpuolisuus\n")
        L.append("Kuinka usein kaksi puoluetta äänestivät samalle puolelle (kehyksestä riippumaton). "
                 f"† = alle {MIN_AGREE_N} yhteistä äänestystä, tilastollisesti epäluotettava. "
                 "Menettelytapa-äänestykset (jatkokäsittely/palautus) lasketaan mukaan.\n")
        L.append("| Pari | Sama / yht. | Osuus |")
        L.append("|---|--:|--:|")
        for a in report["agreements"]:
            flag = " †" if a["total"] < MIN_AGREE_N else ""
            L.append(f"| {a['pair'][0]}–{a['pair'][1]}{flag} | {a['same']}/{a['total']} | {a['rate']:.0%} |")
        L.append("")

    inits = report.get("initiatives") or []
    if inits:
        by_party = report.get("initiatives_by_party") or {}
        start = report.get("crawl_start_year")
        in_win = report.get("initiatives_in_window", 0)
        years = report.get("initiatives_by_year") or {}
        yrs = sorted(years)
        L.append("## Valtuustoaloitteet — kuka ajaa\n")
        L.append(
            f"{len(inits)} aloitetta aineistossa (jätetty {yrs[0] if yrs else '?'}–{yrs[-1] if yrs else '?'}). "
            "Kuka jätti — nimetty valtuustoryhmä tai jättäjän puolue. Menettelytapa-"
            "äänestyksistä riippumaton mittari sille, mitä puolue *ajaa*.\n"
        )
        L.append(
            f"> Kattavuusvaroitus: crawl kattaa kokoukset {start}– . {in_win} aloitetta jätetty "
            f"tässä ikkunassa; {len(inits) - in_win} vanhempaa näkyy vain myöhäisen vastauksen "
            "kautta, joten varhaiset vuodet aliarvioituvat (täydellinen vasta vuodesta "
            f"{int(start)+1 if str(start).isdigit() else start}). Jos jättäjä oli vain nimellä ja "
            "vaihtoi puoluetta jättämisen ja vastauksen välillä, puolue voi olla vastauskauden mukainen.\n"
        )
        L.append("| Puolue | Aloitteita |")
        L.append("|---|--:|")
        for party, n in by_party.items():
            L.append(f"| {party} | {n} |")
        L.append("")
        L.append("Jättövuosittain: " + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())) + "\n")
        L.append("<details><summary>Aloitteet listana</summary>\n")
        for r in inits:
            who = f"{r['party'] or 'tuntematon'}" + (f", {r['proposer']}" if r.get("proposer") else "")
            link = f" [[lähde]]({r['url']})" if r.get("url") else ""
            L.append(f"- **{r['ref']}** ({r['date']}, {who}): {(r['title'] or '').strip()}{link}")
        L.append("\n</details>\n")

    L.append("## Äänestetyt asiat\n")
    for c in report["contested"]:
        head = f"### {c['date']} · {c['body']} · § {c['section']}"
        if c["vote_index"] and c["vote_index"] > 1:
            head += f" (äänestys {c['vote_index']})"
        if c.get("suspect"):
            head += " ⚠"
        L.append(head)
        L.append(f"**{(c['title'] or '').strip()}**\n")
        t = c["totals"] or {}
        L.append(f"Äänet: JAA {t.get('jaa')} · EI {t.get('ei')} · Tyhjä {t.get('tyhja')}\n")
        breakdown = ", ".join(
            f"{p}: {'/'.join(str(cc[o]) for o in ('jaa','ei','tyhja'))}"
            for p, cc in sorted(c["by_party"].items())
        )
        L.append(f"Puolueittain (JAA/EI/Tyhjä): {breakdown}\n")
        if c["decision"]:
            L.append(f"Päätös: {c['decision']}\n")
        if c["url"]:
            L.append(f"[Lähde]({c['url']})\n")
    return "\n".join(L) + "\n"


def write_report(muni: Municipality) -> tuple[dict, Path]:
    report = build_report(muni)
    REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    md_path = REPORTS_ROOT / f"{muni.slug}-party-behavior.md"
    json_path = REPORTS_ROOT / f"{muni.slug}-party-behavior.json"
    md_path.write_text(render_markdown(report), encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report, md_path
