"""The person-level join table: every voter in the record, linked to their vaalit.fi candidacy.

Roll calls name voters as written ("Lavanti Lauri" in one round, "Lauri Lavanti" in another);
the candidacy id (`elections.candidate_id`, e.g. `kunta-2025:257:2`) names a person across
spellings and terms, and joins this record to anything else keyed by the vaalit.fi candidacy.
`persons` writes `data/<muni>/persons.json`: one row per distinct voter name per council term,
with the candidacy ids that name resolves to and **how** it resolved, so a join never has to
re-derive or guess it.

`match` mirrors the precedence `crawl.load_rosters` attributes party with:

- `override`  — `roster_overrides` in the config names the party. A party-only correction (a
                spelling variant, a mid-term switch); it carries **no** candidacy, because the
                config records a party, not which candidate the name is.
- `own`       — the meeting term's own candidate file.
- `fallback`  — another term's candidate file (someone serving across a term boundary). The id
                is that other election's candidacy: the same person, a different campaign.
- `report`    — no roster match, but the roll-call report itself printed a party beside the
                name (Vantaa's surname-only 2022 reports). Party only, never joinable:
                `report_parties` lists what was printed, and two different ones assert none.
- `tuntematon`— no match. Includes surnames left `unresolved` by `prosevotes`.

`ambiguous` is true when the matched name has more than one candidacy in that file (two
candidates with one name); the join must then not pick one. `joinable` is the only flag a
consumer needs: exactly one candidacy with an id. An `override` row becomes joinable only
through a `candidate_aliases` config entry naming the candidate-file spelling, and only to a
candidacy of the override's party (`candidate_alias` records it).

Resolution goes through the very roster `crawl.load_rosters` builds, so a name's person here
is the person its party was attributed from.

Only names that voted in an in-term roll call are listed. Votes stay keyed by name in the
meeting files; this table is the bridge, rebuilt offline from them.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .config import Municipality
from .crawl import DATA_ROOT, _write_json, is_in_term, load_candidates, load_term_maps
from .roster import Roster, normalize


def _layered(muni: Municipality, maps: dict, election: str) -> tuple[Roster, dict[str, tuple]]:
    """The roster `crawl.load_rosters` attributes party with for `election`, built from the same
    `{**every term, **own term, **overrides}` merge in the same order, plus the source of each
    raw entry: `(match, election or None, raw name)`. Resolving through this one roster, and
    reading the source by `Roster.raw_name`, is what keeps `persons` and the party attribution
    from ever disagreeing about who a name is (call-name alternates included)."""
    merged: dict[str, str] = {}
    origin: dict[str, tuple] = {}
    for term in reversed(muni.terms):  # oldest first, newer terms win, as in load_rosters
        for raw, party in maps[term.election].items():
            merged[raw], origin[raw] = party, ("fallback", term.election, raw)
    for raw, party in maps[election].items():
        merged[raw], origin[raw] = party, ("own", election, raw)
    for raw, party in muni.roster_overrides.items():
        merged[raw], origin[raw] = party, ("override", None, raw)
    return Roster(merged), origin


def _candidate_index(candidates: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """{normalized name: candidacies}, merging names that normalize alike ("Limnéll" and
    "Limnell") so two such people stay two entries and read as ambiguous."""
    index: dict[str, list[dict]] = {}
    for raw, entries in candidates.items():
        index.setdefault(normalize(raw), []).extend(entries)
    return index


def build(muni: Municipality) -> dict:
    maps = load_term_maps(muni)
    candidates = load_candidates(muni)
    missing = [t.election for t in muni.terms if not candidates[t.election]]
    if missing:
        raise FileNotFoundError(
            f"{muni.slug}: no candidates file for {', '.join(missing)}; "
            f"run `python -m kuntapaatokset roster -m {muni.slug}` first"
        )
    index = {e: _candidate_index(c) for e, c in candidates.items()}
    layered = {t.election: _layered(muni, maps, t.election) for t in muni.terms}

    seen: dict[str, dict[str, dict]] = defaultdict(dict)  # election -> name -> row
    for path in sorted((DATA_ROOT / muni.slug / "meetings").glob("*/*.json")):
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if not is_in_term(meeting, muni):
            continue
        election = muni.term_for_date(meeting["date"]).election
        for item in meeting.get("items", []):
            for vote in item.get("votes", []):
                for outcome in ("jaa", "ei", "tyhja"):
                    attributed = layered[election][0].attributed(vote, outcome)
                    for name, (party, how) in zip(vote.get(outcome, []), attributed):
                        row = seen[election].get(name)
                        if row is None:
                            row = _resolve(name, election, muni, layered[election], index)
                            row["votes"] = 0
                            row["bodies"] = set()
                            row["report_parties"] = set()
                            seen[election][name] = row
                        row["votes"] += 1
                        row["bodies"].add(path.parent.name)
                        if how == "report":
                            row["report_parties"].add(party)

    terms = {}
    counts: dict[str, int] = defaultdict(int)
    for election in (t.election for t in muni.terms):
        rows = []
        for name, row in sorted(seen.get(election, {}).items()):
            row["bodies"] = sorted(row["bodies"])
            printed = sorted(row.pop("report_parties"))
            if row["match"] == "tuntematon" and printed:
                # The roll-call report printed a party beside this name (a surname-only report)
                # but no roster entry matches it. The party is the record's; who the person is
                # is not, so the row is never joinable. Two printed parties for one surname
                # mean two people or a switch, and no party is asserted.
                row.update(
                    match="report",
                    party=printed[0] if len(printed) == 1 else None,
                    report_parties=printed,
                )
            rows.append({"name": name, **row})
            counts[row["match"]] += 1
            counts["ambiguous"] += row["ambiguous"]
            counts["joinable"] += row["joinable"]
        terms[election] = rows
    return {
        "_meta": {
            "municipality": muni.slug,
            "join_key": "candidates[0].id = vaalit.fi candidacy {kunta|alue}-{year}:{area}:{number}",
            "counts": dict(sorted(counts.items())),
            "caller_must": (
                "Join only rows with joinable true: exactly one candidacy with an id. An "
                "override row is joinable only through a config `candidate_aliases` entry; "
                "report and tuntematon rows never are. A vote's meaning comes from votes[].direction in "
                "the meeting file, never from the raw JAA/EI."
            ),
        },
        "terms": terms,
    }


def _resolve(name: str, election: str, muni: Municipality, layered: tuple, index: dict) -> dict:
    roster, source = layered
    raw_entry = roster.raw_name(name)
    row: dict = {"party": None, "match": "tuntematon", "election": None, "candidates": []}
    if raw_entry is not None:
        match, source_election, raw = source[raw_entry]
        key = normalize(raw)  # the candidate file's own entry, also for a call-name match
        row.update(party=roster.party(name), match=match, election=source_election)
        if match == "override":
            row["candidates"], row["election"] = _alias_candidacies(muni, raw, row["party"], election, index)
            if row["candidates"]:
                row["candidate_alias"] = muni.candidate_aliases[raw]
        else:
            row["candidates"] = index[source_election].get(key, [])
    row["candidates"] = [{"id": c["id"], "number": c["number"], "party": c["party"]} for c in row["candidates"]]
    row["ambiguous"] = len(row["candidates"]) > 1
    row["joinable"] = len(row["candidates"]) == 1 and bool(row["candidates"][0]["id"])
    return row


def _alias_candidacies(
    muni: Municipality, raw: str, party: str, election: str, index: dict
) -> tuple[list[dict], str | None]:
    """An overridden name's candidacies through its `candidate_aliases` entry: the meeting
    term's file first, then the other terms newest first. Only candidacies of the override's
    own party are accepted, so a stale alias cannot link a different person."""
    alias = muni.candidate_aliases.get(raw)
    if not alias:
        return [], None
    for e in [election] + [t.election for t in muni.terms if t.election != election]:
        hits = [c for c in index[e].get(normalize(alias), []) if c["party"] == party]
        if hits:
            return hits, e
    return [], None


def write(muni: Municipality) -> tuple[Path, dict]:
    path = DATA_ROOT / muni.slug / "persons.json"
    data = build(muni)
    _write_json(path, data)
    return path, data
