"""The person-level join table: every voter in the record, linked to their vaalit.fi candidacy.

`an external dataset` holds what each candidate *said* (vaalikone answers, keyed by
`candidates.result_id` = `election_results.id`, e.g. `kunta-2025:257:2`). This repo holds how
they *voted*. `persons` writes `data/<muni>/persons.json`: one row per distinct voter name per
council term, with the candidacy ids that name resolves to and **how** it resolved, so the join
never has to re-derive or guess it.

`match` mirrors the precedence `crawl.load_rosters` attributes party with:

- `override`  — `roster_overrides` in the config names the party. A party-only correction (a
                spelling variant, a mid-term switch); it carries **no** candidacy, because the
                config records a party, not which candidate the name is.
- `own`       — the meeting term's own candidate file.
- `fallback`  — another term's candidate file (someone serving across a term boundary). The id
                is that other election's candidacy: the same person, a different campaign.
- `tuntematon`— no match. Includes surnames left `unresolved` by `prosevotes`.

`ambiguous` is true when the matched name has more than one candidacy in that file (two
candidates with one name); the join must then not pick one.

Only names that voted in an in-term roll call are listed. Votes stay keyed by name in the
meeting files; this table is the bridge, rebuilt offline from them.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .config import Municipality
from .crawl import DATA_ROOT, _write_json, is_in_term, load_candidates, load_term_maps
from .roster import Roster


def build(muni: Municipality) -> dict:
    maps = load_term_maps(muni)
    candidates = load_candidates(muni)
    overrides = Roster(muni.roster_overrides)
    own = {e: Roster(maps[e], candidates[e]) for e in maps}

    seen: dict[str, dict[str, dict]] = defaultdict(dict)  # election -> name -> row
    for path in sorted((DATA_ROOT / muni.slug / "meetings").glob("*/*.json")):
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if not is_in_term(meeting, muni):
            continue
        election = muni.term_for_date(meeting["date"]).election
        for item in meeting.get("items", []):
            for vote in item.get("votes", []):
                for outcome in ("jaa", "ei", "tyhja"):
                    for name in vote.get(outcome, []):
                        row = seen[election].get(name)
                        if row is None:
                            row = _resolve(name, election, muni, overrides, own)
                            row["votes"] = 0
                            row["bodies"] = set()
                            seen[election][name] = row
                        row["votes"] += 1
                        row["bodies"].add(path.parent.name)

    terms = {}
    counts: dict[str, int] = defaultdict(int)
    for election in (t.election for t in muni.terms):
        rows = []
        for name, row in sorted(seen.get(election, {}).items()):
            row["bodies"] = sorted(row["bodies"])
            rows.append({"name": name, **row})
            counts[row["match"]] += 1
            counts["ambiguous"] += row["ambiguous"]
        terms[election] = rows
    return {
        "_meta": {
            "municipality": muni.slug,
            "join_key": "candidates[].id = an external dataset election_results.id",
            "counts": dict(sorted(counts.items())),
            "caller_must": (
                "Join only rows with match own/fallback and ambiguous false. override rows "
                "have a party but no candidacy; tuntematon rows have neither. A vote's "
                "meaning comes from votes[].direction in the meeting file, never from the "
                "raw JAA/EI."
            ),
        },
        "terms": terms,
    }


def _resolve(name: str, election: str, muni: Municipality, overrides: Roster, own: dict) -> dict:
    party = overrides.party(name)
    if party:
        return {"party": party, "match": "override", "candidates": [], "ambiguous": False}
    order = [election] + [t.election for t in muni.terms if t.election != election]
    for e in order:
        roster = own[e]
        party = roster.party(name)
        if party:
            cands = roster.candidate(name) or []
            return {
                "party": party,
                "match": "own" if e == election else "fallback",
                "election": e,
                "candidates": [{"id": c["id"], "number": c["number"], "party": c["party"]} for c in cands],
                "ambiguous": len(cands) > 1,
            }
    return {"party": None, "match": "tuntematon", "candidates": [], "ambiguous": False}


def write(muni: Municipality) -> Path:
    path = DATA_ROOT / muni.slug / "persons.json"
    _write_json(path, build(muni))
    return path
