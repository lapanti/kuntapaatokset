"""One person's record: everything the minutes say a councillor did, as sourced rows.

`python -m kuntapaatokset person -m <muni> (--name "Sukunimi Etunimi" | --result-id ID…) --json`

Offline: reads `data/<muni>/` and the gitignored `.cache/` (meeting pages, for the Osallistujat
tables) and never constructs a Fetcher. Every row carries the item permalink.

Identity is joined on the candidacy id (`persons.json` `candidates[].id`), never on the written
name alone: the minutes write the same person "Lavanti Lauri" in one roll call and
"Lauri Lavanti" in another, and `persons.json` keys its rows by the written name, so one
candidacy can have several rows per term. `--name` finds the rows under that spelling, takes
their candidacy ids, and then every row that shares an id, across terms. The names of those rows
are what the record is searched for.

What is computed and what is not:

- `presence` is a count of meetings whose Osallistujat table lists the person, by body and
  role. The table lists who attended and never who was absent, and it exists only from the
  cached pages (from August 2022 in Kirkkonummi), so no attendance *rate* exists and none is
  printed. A `varajäsen` row is a substitution.
- `participated` is every item of a meeting the person attended: `decided_by: vote` when the
  item has a roll call, else `consensus`. Most decisions are unanimous, so this is the record of
  shared responsibility; it says nothing about what the person argued.
- `votes` keeps the honesty rule of the whole repo: `his_side` is the raw JAA/EI/TYHJÄ and means
  nothing by itself; `direction` (or null) is what the round's äänestysjärjestys said the sides
  meant. `with_group` and `with_winner` are framing-independent (same side as the own group's
  majority, same side as the winner).
- `proposals[].outcome` is read from the handling text after the proposal: "… hyväksyttiin /
  kannatettiin yksimielisesti" → `adopted_unanimously`, "raukesi" → `lapsed`, a round whose
  order sentence names the person's proposal → `won_vote` / `lost_vote`, else `unknown`. Every
  round naming the proposal is read up to the one it loses: the outcome is the last such round,
  and `evidence.rounds` lists them all when there are several (a counter-proposal that wins
  round 1 can still lose round 2).
- `seconded` lists other members' proposals whose `seconders` name the person, with the same
  outcome reading; a seconded proposal is never one of the person's `proposals`.
- `initiatives[].named_as` is `proposer` (the initiative's name or one of its `first_signers`),
  `cosigner` (in its `cosigners`) or `signatory` (only the proposer text matches).
- `summary` rates are over the person's non-suspect, non-TYHJÄ rounds; the percentiles rank
  them among every voter of the same terms with at least `MIN_POOL_VOTES` such rounds.
- `--provisional` also reads the in-term Esityslista meetings of the person's bodies (checked
  minutes not yet published): their roll calls, proposals and, where the agenda itself names
  the person in a roll call or a proposal, participation. Every such row carries
  `provisional: true`, `_meta.provisional` lists the meetings with their doctype, and `dq`
  still lists them as excluded from the record proper. Off by default.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

from . import crawl
from .config import Municipality
from .http import cache_path, cached_bytes
from .issues import norm_party
from .parse import _proposal_kind, parse_dissents
from .roster import normalize

# Fewer roll calls than this and a rate is an anecdote: the pool for percentiles excludes
# such voters, and the person's own rates are flagged `low_n`.
MIN_POOL_VOTES = 5

OUTCOMES = ("adopted_unanimously", "won_vote", "lost_vote", "lapsed", "unknown")

# Proposal kind (parse._PROPOSAL_KINDS) -> the side kind an order sentence gives that proposal.
_KIND_SIDE = {
    "vastaehdotus": "vastaehdotus",
    "palautusehdotus": "jatkokasittely",
    "poydallepanoehdotus": "jatkokasittely",
    "jatkokasittelyehdotus": "jatkokasittely",
    "evastysehdotus": "evastys",
}
# A label naming a proposal as what its side is without or against.
_NEGATED_RE = re.compile(r"\b(?:ilman|ei|eikä|hylkää\w*|hylkäämis\w*|vastaan)\b", re.IGNORECASE)
# The label wording of a procedural move, for rounds whose two kinds do not tell the sides apart.
_MOVE_LABEL = {"palautusehdotus": r"palaut", "poydallepanoehdotus": r"pöydä"}

# Strong -> weak consonant gradation on the last cluster before a final vowel ("Lavanti" ->
# "Lavanni-n", "Lahti" -> "Lahde-n"). Only the common alternations; a miss leaves the
# nominative stem, which still matches the name wherever it is written uninflected.
_GRADATION = {
    "nt": "nn", "lt": "ll", "rt": "rr", "tt": "t", "kk": "k", "pp": "p", "nk": "ng",
    "mp": "mm", "t": "d", "k": "", "p": "v",
}
_GRADATION_RE = re.compile(r"(nt|lt|rt|tt|kk|pp|nk|mp|t|k|p)([aeiouyäö]+)$", re.IGNORECASE)

CALLER_MUST = [
    ("A raw his_side (JAA/EI) means nothing by itself; read votes[].direction, which quotes the"
    " äänestysjärjestys, before saying what the person voted for. direction null means the"
    " record is silent, not that the vote was neutral."),
    ("TYHJÄ and absence are not positions. presence[] is a count of attended meetings only; the"
    " minutes list no absentees, so no attendance rate exists."),
    ("participated[] records shared responsibility for decisions taken while present, not what"
    " the person argued; consensus means no roll call was minuted."),
    "Quote the url of any row you publish.",
]


# --- identity -------------------------------------------------------------


def _name_keys(names) -> set[str]:
    """Normalized forms a written name may take: as given, and with the first and last token
    swapped ("Lavanti Lauri" <-> "Lauri Lavanti")."""
    keys: set[str] = set()
    for name in names:
        n = normalize(name)
        if not n:
            continue
        keys.add(n)
        tokens = n.split()
        if len(tokens) >= 2:
            keys.add(" ".join(tokens[1:] + tokens[:1]))
            keys.add(" ".join(tokens[-1:] + tokens[:-1]))
    return keys


def _is_person(name: str | None, keys: set[str]) -> bool:
    return bool(name) and normalize(name) in keys


def surname_stems(surname: str) -> set[str]:
    """Stems an inflected form of `surname` can start with: the nominative, its weak grade,
    and the -nen -> -se- / final -i -> -e- stem changes, combined."""
    stems = {surname}
    m = _GRADATION_RE.search(surname)
    if m:
        weak = _GRADATION[m.group(1).lower()]
        stems.add(surname[: m.start(1)] + weak + m.group(2))
    for stem in stems.copy():
        if stem.lower().endswith("nen"):
            stems.add(stem[:-3] + "se")
        elif stem.lower().endswith("i"):
            stems.add(stem[:-1] + "e")
    return {s for s in stems if len(s) >= 3}


def name_patterns(surname: str, first: str | None) -> tuple[re.Pattern[str], re.Pattern[str] | None]:
    """`(surname_re, full_re)`: the surname in any inflection, and the full name in either
    order ("Lauri Lavannin", "Lavanti Lauri"). `full_re` is None without a first name."""
    alts = "|".join(re.escape(s) for s in sorted(surname_stems(surname), key=len, reverse=True))
    surname_re = re.compile(rf"\b(?:{alts})\w*", re.IGNORECASE)
    if not first:
        return surname_re, None
    f = re.escape(first)
    full_re = re.compile(rf"\b{f}\s+(?:{alts})\w*|\b(?:{alts})\w*\s+{f}\b", re.IGNORECASE)
    return surname_re, full_re


def load_persons(muni: Municipality) -> dict | None:
    path = crawl.DATA_ROOT / muni.slug / "persons.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def resolve_identity(
    persons: dict | None, *, name: str | None = None, result_ids=()
) -> tuple[list[dict], set[str], list[dict]]:
    """`(identities, names, dq)`: the persons.json rows that share a candidacy id with the
    query, the written names those rows carry, and the data-quality notes raised."""
    dq: list[dict] = []
    rows = [
        {"term": term, **row}
        for term, term_rows in ((persons or {}).get("terms") or {}).items()
        for row in term_rows
    ]
    keys = _name_keys([name]) if name else set()
    seed = [r for r in rows if normalize(r["name"]) in keys]
    ids = {c["id"] for r in seed for c in r.get("candidates") or [] if c.get("id")}
    ids |= {i for i in result_ids if i}
    identities = [
        {
            "term": r["term"],
            "name": r["name"],
            "party": r.get("party"),
            "match": r.get("match"),
            "result_ids": [c["id"] for c in r.get("candidates") or [] if c.get("id")],
            "joinable": bool(r.get("joinable")),
            "ambiguous": bool(r.get("ambiguous")),
            "roll_calls": r.get("votes"),
            "bodies": r.get("bodies") or [],
        }
        for r in rows
        if any(c.get("id") in ids for c in r.get("candidates") or [])
    ]
    # A row found by name but carrying no candidacy id (override, report, tuntematon) still
    # names the person; it is kept as an identity so its term and party are known.
    for r in seed:
        if not any(i["term"] == r["term"] and i["name"] == r["name"] for i in identities):
            identities.append(
                {
                    "term": r["term"], "name": r["name"], "party": r.get("party"),
                    "match": r.get("match"), "result_ids": [], "joinable": False,
                    "ambiguous": bool(r.get("ambiguous")), "roll_calls": r.get("votes"),
                    "bodies": r.get("bodies") or [],
                }
            )
    names = {i["name"] for i in identities}
    if name:
        names.add(name)
    if persons is None:
        dq.append({"code": "persons_missing", "detail": "data/<muni>/persons.json not found; run `persons`"})
    elif name and not seed:
        dq.append({"code": "no_persons_row", "detail": f"{name!r} voted in no in-term roll call; identity by name only"})
    for i in identities:
        if i["ambiguous"]:
            dq.append({"code": "ambiguous_identity", "term": i["term"], "name": i["name"],
                       "detail": "more than one candidacy with this name; the join must not pick one"})
    return identities, names, dq


# --- record ---------------------------------------------------------------


def _meetings(muni: Municipality) -> list[tuple[str, dict]]:
    root = crawl.DATA_ROOT / muni.slug / "meetings"
    out = []
    for path in sorted(root.glob("*/*.json")):
        out.append((path.parent.name, json.loads(path.read_text(encoding="utf-8"))))
    return out


def _cached_reader(cache_dir: str | Path):
    def read(url: str) -> str | None:
        path = cache_path(cache_dir, url)
        return path.read_text(encoding="utf-8") if path.exists() else None
    return read


def _cached_bytes_reader(cache_dir: str | Path):
    return lambda url: cached_bytes(cache_dir, url)


def _attendance(muni: Municipality, meetings, keys: set[str], cache_dir) -> tuple[dict[str, str], dict]:
    """`({meeting id: role}, stats)` from the cached Osallistujat tables. Read-only: a page
    that is not cached counts as `pages_uncached`, it is never fetched."""
    engine = crawl.engine_for(muni)
    stats = {"available": hasattr(engine, "participants"), "cache_dir": str(cache_dir),
             "meetings_checked": 0, "pages_uncached": 0, "meetings_with_table": 0, "from": None}
    present: dict[str, str] = {}
    if not stats["available"]:
        return present, stats
    read = _cached_reader(cache_dir)
    read_bytes = _cached_bytes_reader(cache_dir)  # KTweb's kansilehti is a PDF
    for _body_dir, meeting in meetings:
        if meeting.get("doctype") != "Pöytäkirja":
            continue
        stats["meetings_checked"] += 1
        rows = engine.participants(muni, meeting, read, read_bytes)
        if rows is None:
            stats["pages_uncached"] += 1
            continue
        if not rows:
            continue
        stats["meetings_with_table"] += 1
        date = meeting.get("date") or ""
        if date and (stats["from"] is None or date < stats["from"]):
            stats["from"] = date
        for row_name, role in rows:
            if normalize(row_name) in keys:
                present[meeting["id"]] = role or "?"
                break
    return present, stats


def _named_in(meeting: dict, keys: set[str]) -> bool:
    """Whether the meeting's own text places the person there: a roll call or a proposal."""
    for item in meeting.get("items") or []:
        for vote in item.get("votes") or []:
            for outcome in ("jaa", "ei", "tyhja"):
                if any(normalize(n) in keys for n in vote.get(outcome, [])):
                    return True
        if any(_is_person(p.get("proposer"), keys) for p in item.get("proposals") or []):
            return True
    return False


def _person_bodies(muni: Municipality, meetings, present: dict, keys: set[str]) -> set[str]:
    """Body dirs the minutes record places the person in: an Osallistujat row, or a roll call or
    proposal in an in-term Pöytäkirja."""
    out = {body_dir for body_dir, m in meetings if m["id"] in present}
    for body_dir, m in meetings:
        if body_dir not in out and crawl.is_in_term(m, muni) and _named_in(m, keys):
            out.add(body_dir)
    return out


def _side(counts: dict) -> str | None:
    if counts.get("jaa", 0) > counts.get("ei", 0):
        return "JAA"
    if counts.get("ei", 0) > counts.get("jaa", 0):
        return "EI"
    return None


def _winner(vote: dict) -> str | None:
    """The winning side: the minutes' stated winner where the parser read one (`direction.winner`,
    also a chair's casting vote on a counted tie), else the larger JAA/EI count; a tie stays
    unknown."""
    direction = vote.get("direction") or {}
    if direction.get("winner") in ("jaa", "ei"):
        return direction["winner"].upper()
    return _side(vote.get("totals") or {})


def _groups(vote: dict) -> dict[str, dict]:
    """{party: {jaa, ei, tyhja, majority}} for one round, from the crawl-time tallies."""
    out: dict[str, dict] = {}
    for outcome in ("jaa", "ei", "tyhja"):
        for code, n in ((vote.get("parties") or {}).get(outcome) or {}).items():
            party = norm_party(code)
            out.setdefault(party, {"jaa": 0, "ei": 0, "tyhja": 0})[outcome] += n
    for counts in out.values():
        counts["majority"] = _side(counts)
    return dict(sorted(out.items()))


def _outcome_of(vote: dict, name: str) -> str | None:
    for outcome in ("jaa", "ei", "tyhja"):
        if name in vote.get(outcome, []):
            return outcome.upper().replace("TYHJA", "TYHJÄ")
    return None


def _judge(side: str | None, party: str | None, groups: dict, winner: str | None) -> dict:
    """with_group, with_winner and solo for one voter's side: null where the question has no
    answer (TYHJÄ, no group majority, no winner, unknown party)."""
    own = groups.get(party) if party else None
    if side in (None, "TYHJÄ"):
        return {"with_group": None, "with_winner": None, "solo": False}
    with_group = (side == own["majority"]) if own and own["majority"] else None
    with_winner = (side == winner) if winner else None
    solo = bool(own and own["majority"] and own["majority"] != side and own[side.lower()] == 1)
    return {"with_group": with_group, "with_winner": with_winner, "solo": solo}


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def proposal_outcome(
    item: dict, proposal: dict, full_re: re.Pattern[str] | None, surname_re: re.Pattern[str] | None = None
) -> tuple[str, dict]:
    """`(outcome, evidence)` for one of the person's proposals, read from the handling text
    after it and from the item's rounds. Never guessed: no readable statement -> `unknown`.

    A round's order sentence names the proposal when its label carries the person's full name
    ("Lauri Lavannin muutosehdotusta"), or the surname alone ("Lavannin muutosehdotusta")
    provided no other proposer in the item shares it, and the label's kind noun — where it has
    one — is the proposal's own kind, so a palautusehdotus never claims a muutosehdotus round.
    """
    kasittely = re.sub(r"\s+", " ", (item.get("sections") or {}).get("kasittely") or "")
    proposals = item.get("proposals") or []
    namesakes = [
        p for p in proposals
        if p.get("proposer") != proposal.get("proposer") and surname_re and surname_re.search(p.get("proposer") or "")
    ]
    surname_ok = surname_re is not None and not namesakes

    def naming(label: str | None) -> int:
        """1 where the label is for the proposal, -1 where it names it as what the side is
        without or against ("pohjaehdotusta ilman Matti Kaurilan evästystä", 20252056-3),
        0 where it does not name it."""
        if not label:
            return 0
        m = (full_re and full_re.search(label)) or (surname_ok and surname_re.search(label))
        label_kind = _proposal_kind(label)
        if not m or not (label_kind is None or label_kind == proposal.get("kind")):
            return 0
        return -1 if _NEGATED_RE.search(label[: m.start()]) else 1

    def names_this(label: str | None) -> bool:
        return naming(label) == 1
    starts = []
    for p in item.get("proposals") or []:
        probe = (p.get("text") or "")[:40]
        pos = kasittely.find(probe) if probe else -1
        starts.append(pos)
    own = starts[(item.get("proposals") or []).index(proposal)] if proposal in (item.get("proposals") or []) else -1
    if own < 0:
        window = kasittely
    else:
        later = [s for s in starts if s > own]
        window = kasittely[own: min(later) if later else len(kasittely)]
    for sentence in _sentences(window):
        if re.search(r"\brauke\w*", sentence, re.IGNORECASE):
            return "lapsed", {"sentence": sentence[-240:]}
        if re.search(r"yksimielisesti", sentence, re.IGNORECASE):
            if re.search(r"\bei\b", sentence[: sentence.lower().find("yksimielisesti")], re.IGNORECASE):
                break  # "ei hyväksytty yksimielisesti": contested, read the rounds
            return "adopted_unanimously", {"sentence": sentence[-240:]}
    kind_side = _KIND_SIDE.get(proposal.get("kind") or "")
    same_kind = [p for p in item.get("proposals") or [] if p.get("kind") == proposal.get("kind")]
    # Every round that puts the proposal to a vote, in order (audit P17). A counter-proposal
    # that wins a first round goes on against the pohjaehdotus, so the first round alone is not
    # the outcome: the last round naming the proposal is.
    rounds: list[dict] = []
    for index, vote in enumerate(item.get("votes") or [], 1):
        direction = vote.get("direction") or {}
        side = None
        if names_this(direction.get("jaa_label")):
            side = "JAA"
        elif names_this(direction.get("ei_label")) or naming(direction.get("jaa_label")) == -1:
            side = "EI"
        elif naming(direction.get("ei_label")) == -1:
            side = "JAA"
        elif proposal.get("kind") in _MOVE_LABEL and len(same_kind) == 1 and (
            sum(bool(re.search(_MOVE_LABEL[proposal["kind"]], direction.get(f"{s}_label") or "", re.IGNORECASE))
                for s in ("jaa", "ei")) == 1
        ):
            # "asian jatkokäsittelyä | asian palauttamista" (20251944-3): both sides read as
            # procedural kinds, but only one label names the return itself.
            side = "JAA" if re.search(_MOVE_LABEL[proposal["kind"]], direction.get("jaa_label") or "", re.IGNORECASE) else "EI"
        elif kind_side and len(same_kind) == 1:
            if direction.get("jaa_kind") == kind_side and direction.get("ei_kind") != kind_side:
                side = "JAA"
            elif direction.get("ei_kind") == kind_side and direction.get("jaa_kind") != kind_side:
                side = "EI"
        if not side:
            continue
        winner = _winner(vote)
        rounds.append({"vote": f"{item['id']}-v{index}", "side": side, "winner": winner,
                       "won": (winner == side) if winner else None, "evidence": direction.get("evidence")})
        if winner is not None and winner != side:
            break  # lost: the proposal is out, later rounds are between the others
    if not rounds:
        return "unknown", {}
    last = rounds[-1]
    evidence = {k: last[k] for k in ("vote", "side", "winner", "evidence")}
    if len(rounds) > 1:
        evidence["rounds"] = [{k: r[k] for k in ("vote", "side", "winner", "won")} for r in rounds]
    if last["winner"] is None:
        return "unknown", evidence
    return ("won_vote" if last["won"] else "lost_vote"), evidence


def _proposer_patterns(proposer: str) -> tuple[re.Pattern[str] | None, None]:
    """`(full_re, None)` for another person's proposal, as `proposal_outcome` takes them.

    The written proposer may be "Etunimi Sukunimi" or "Sukunimi Etunimi", so both readings are
    joined. No surname-only pattern: a seconded proposal is matched by the full name alone."""
    tokens = proposer.split()
    if len(tokens) < 2:
        return None, None
    a = name_patterns(tokens[-1], " ".join(tokens[:-1]))[1]
    b = name_patterns(tokens[0], " ".join(tokens[1:]))[1]
    return re.compile(f"{a.pattern}|{b.pattern}", re.IGNORECASE), None


def _excerpt(match: re.Match, text: str, width: int = 240) -> str:
    start = max(0, match.start() - width // 3)
    return re.sub(r"\s+", " ", text[start: start + width]).strip()


def _percentile(value, pool: list) -> float | None:
    """Share of the pool at or below `value`, ties counted half (0-100)."""
    if value is None or not pool:
        return None
    below = sum(1 for v in pool if v < value)
    ties = sum(1 for v in pool if v == value)
    return round(100 * (below + ties / 2) / len(pool), 1)


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


class _Tally:
    """Framing-independent counts for one voter."""

    def __init__(self) -> None:
        self.rounds = 0
        self.with_group = [0, 0]   # same, judged
        self.with_winner = [0, 0]
        self.solo = 0

    def add(self, judged: dict) -> None:
        self.rounds += 1
        if judged["with_group"] is not None:
            self.with_group[1] += 1
            self.with_group[0] += judged["with_group"]
        if judged["with_winner"] is not None:
            self.with_winner[1] += 1
            self.with_winner[0] += judged["with_winner"]
        self.solo += judged["solo"]

    def rates(self) -> dict:
        return {
            "with_group_rate": _rate(*self.with_group),
            "with_winner_rate": _rate(*self.with_winner),
            "solo_dissents": self.solo,
        }


def build(
    muni: Municipality,
    *,
    name: str | None = None,
    result_ids=(),
    cache_dir: str | Path = ".cache",
    provisional: bool = False,
) -> dict:
    persons = load_persons(muni)
    identities, names, dq = resolve_identity(persons, name=name, result_ids=result_ids)
    if not names:
        raise KeyError("no persons.json row carries " + ", ".join(result_ids))
    keys = _name_keys(names)
    rosters = crawl.load_rosters(muni)
    # The candidate file writes "Sukunimi Etunimi"; the minutes and persons.json rows use
    # either order ("Lauri Lavanti" in one roll call), so the surname is read from the roster
    # entry the name matches, and only failing that from the query as written.
    canonical = next(
        (raw for n in sorted(names) for r in rosters.values() if (raw := r.raw_name(n))), None
    ) or (identities[0]["name"] if identities else name)
    tokens = re.sub(r'[."()]', "", canonical or "").split()
    surname, first = (tokens[0], tokens[1] if len(tokens) > 1 else None) if tokens else ("", None)
    surname_re, full_re = name_patterns(surname, first)
    party_by_term = {i["term"]: norm_party(i["party"]) for i in identities if i.get("party")}
    terms = sorted({i["term"] for i in identities}) or [t.election for t in muni.terms]

    meetings = _meetings(muni)
    present, attendance = _attendance(muni, meetings, keys, cache_dir)
    person_bodies_pre = _person_bodies(muni, meetings, present, keys) if provisional else set()
    provisional_meetings: list[dict] = []

    roles: dict[tuple[str, str], dict] = {}
    participated: list[dict] = []
    votes: list[dict] = []
    proposals: list[dict] = []
    seconded: list[dict] = []
    initiatives: dict[str, dict] = {}
    dissents: list[dict] = []
    mentions: list[dict] = []
    excluded: list[dict] = []
    outside_terms: list[str] = []
    own_tally = _Tally()
    pool: dict[str, _Tally] = defaultdict(_Tally)
    bodies_seen: set[str] = set()
    n_in_term = n_poytakirja = 0

    for body_dir, meeting in meetings:
        date = meeting.get("date")
        body = meeting.get("body")
        in_term = crawl.is_in_term(meeting, muni)
        term = muni.term_for_date(date)
        election = term.election if term else None
        roster = rosters.get(election) if election else None
        is_minutes = meeting.get("doctype") == "Pöytäkirja"
        n_poytakirja += is_minutes
        n_in_term += in_term
        # An agenda of the person's body, read only on request: its roll calls, proposals and
        # participation are the draft record, flagged on every row.
        named_in_meeting = provisional and _named_in(meeting, keys)
        is_provisional = (
            provisional and meeting.get("doctype") == "Esityslista" and term is not None
            and (body_dir in person_bodies_pre or named_in_meeting)
        )
        counted = (is_minutes and in_term) or is_provisional
        flag = {"provisional": True} if is_provisional else {}
        if is_provisional:
            provisional_meetings.append({"id": meeting["id"], "date": date, "body": body,
                                         "doctype": meeting.get("doctype"),
                                         "roll_calls": sum(len(i.get("votes") or []) for i in meeting.get("items") or []),
                                         "names_person": named_in_meeting})
        role = present.get(meeting["id"])
        if role:
            bodies_seen.add(body_dir)
            key = (body, role)
            r = roles.setdefault(key, {"body": body, "body_dir": body_dir, "role": role, "first": date, "last": date, "meetings": 0})
            r["first"], r["last"] = min(r["first"], date), max(r["last"], date)
            r["meetings"] += 1

        names_in_rounds = 0
        for item in meeting.get("items") or []:
            base = {"item": item["id"], "body": body, "date": date, "title": item.get("title"), "url": item.get("url")}
            sections = item.get("sections") or {}
            item_votes = item.get("votes") or []
            own_rounds: list[dict] = []

            for index, vote in enumerate(item_votes, 1):
                written = next((n for n in (vote.get("jaa", []) + vote.get("ei", []) + vote.get("tyhja", [])) if normalize(n) in keys), None)
                if written:
                    names_in_rounds += 1
                if not counted:
                    continue
                if election not in terms:
                    # The written name in a term the query's candidacies do not cover: the
                    # join is by id, so a namesake's round is never counted as this person's.
                    if written:
                        outside_terms.append(f"{item['id']}-v{index}")
                    continue
                groups = _groups(vote)
                winner = _winner(vote)
                suspect = bool(vote.get("suspect"))
                # The percentile pool: every voter of the round, through the same judgement.
                # A surname left `unresolved` is not a person, so it is not a pool member.
                if roster and not suspect:
                    unresolved = set(vote.get("unresolved") or [])
                    for outcome in ("jaa", "ei", "tyhja"):
                        for voter, (party, _how) in zip(vote.get(outcome, []), roster.attributed(vote, outcome)):
                            if voter in unresolved:
                                continue
                            judged = _judge(outcome.upper().replace("TYHJA", "TYHJÄ"), norm_party(party) if party else None, groups, winner)
                            pool[roster.key(voter) or normalize(voter)].add(judged)
                if not written:
                    continue
                side = _outcome_of(vote, written)
                party = party_by_term.get(election) or (norm_party(roster.party(written)) if roster and roster.party(written) else None)
                judged = _judge(side, party, groups, winner)
                if not suspect:
                    own_tally.add(judged)
                row = {
                    "id": f"{item['id']}-v{index}",
                    **base,
                    "round": index,
                    "term": election,
                    "written_as": written,
                    "his_side": side,
                    "direction": vote.get("direction"),
                    "totals": vote.get("totals"),
                    "own_group": {"party": party, **(groups.get(party) or {"jaa": 0, "ei": 0, "tyhja": 0, "majority": None})},
                    "winning_side": winner,
                    "groups": groups,
                    "with_group": judged["with_group"],
                    "with_winner": judged["with_winner"],
                    "solo": judged["solo"],
                    "suspect": suspect,
                    "named_by": vote.get("named_by") or "full_name",
                    "unresolved": vote.get("unresolved") or [],
                    **flag,
                }
                votes.append(row)
                own_rounds.append(row)

            # Participation needs evidence of presence: the Osallistujat table for minutes; for
            # an agenda only its own text naming the person in a roll call or a proposal.
            attended = bool(role) if is_minutes else (is_provisional and named_in_meeting)
            if attended:
                participated.append({**base, "decided_by": "vote" if item_votes else "consensus",
                                     "voted": bool(own_rounds),
                                     **({**flag, "presence_from": "named_in_meeting"} if is_provisional else {})})

            if is_minutes or is_provisional:
                for p in item.get("proposals") or []:
                    proposer = p.get("proposer")
                    if not proposer:
                        continue
                    if any(_is_person(s, keys) for s in p.get("seconders") or []):
                        # Seconded, not made: its own list, never a proposal of the person's.
                        outcome, evidence = proposal_outcome(item, p, *_proposer_patterns(proposer))
                        seconded.append({**base, "term": election, "kind": p.get("kind"), "text": p.get("text"),
                                         "proposer": proposer,
                                         "party": norm_party(p["party"]) if p.get("party") else None,
                                         "outcome": outcome, "evidence": evidence, **flag})
                    nominative = roster.resolve_proposer(proposer)[0] if roster else None
                    if not (_is_person(proposer, keys) or _is_person(nominative, keys)):
                        continue
                    outcome, evidence = proposal_outcome(item, p, full_re, surname_re)
                    proposals.append({**base, "term": election, "kind": p.get("kind"), "text": p.get("text"),
                                      "party": norm_party(p["party"]) if p.get("party") else None,
                                      "proposer": proposer, "outcome": outcome, "evidence": evidence, **flag})

            if is_minutes:
                ini = item.get("initiative")
                if ini:
                    named_as = None
                    first_signers = ini.get("first_signers") or []
                    if _is_person(ini.get("name"), keys) or any(_is_person(n, keys) for n in first_signers):
                        named_as = "proposer"
                    elif any(_is_person(n, keys) for n in ini.get("cosigners") or []):
                        # Listed among the signers after the first ones (audit P4).
                        named_as = "cosigner"
                    elif full_re and (
                        full_re.search(ini.get("proposer") or "")
                        or any(full_re.fullmatch(n) for n in first_signers)
                    ):
                        named_as = "signatory"
                    if named_as:
                        ref = ini.get("ref") or item["id"]
                        stage = "response" if re.search(r"vastaus", item.get("title") or "", re.IGNORECASE) else "filed"
                        entry = initiatives.setdefault(ref, {"ref": ini.get("ref"), "title": item.get("title"), "party": None, "named_as": named_as, "items": []})
                        if ini.get("party") and not entry["party"]:
                            entry["party"] = norm_party(ini["party"])
                        if named_as == "proposer":
                            entry["named_as"] = "proposer"
                        if stage == "filed":
                            entry["title"] = item.get("title")
                        entry["items"].append({**base, "stage": stage, "proposer_text": ini.get("proposer")})

                for d in parse_dissents(" ".join(v for v in sections.values() if v)):
                    if any(_is_person(n, keys) for n in d["names"]) or (full_re and full_re.search(d["window"])):
                        dissents.append({**base, "term": election, "window": d["window"], "names": d["names"],
                                         "parties": [norm_party(p) for p in d["parties"]]})

                for section, text in sections.items():
                    if not text:
                        continue
                    m = surname_re.search(text)
                    if not m:
                        continue
                    form = "full" if full_re and full_re.search(text) else "surname"
                    mentions.append({**base, "section": section, "form": form, "excerpt": _excerpt(m, text)})

        if names_in_rounds and not (is_minutes and in_term):
            bodies_seen.add(body_dir)
            excluded.append({"id": meeting["id"], "date": date, "body": body, "doctype": meeting.get("doctype"),
                             "roll_calls": sum(len(i.get("votes") or []) for i in meeting.get("items") or []),
                             "names_person": names_in_rounds,
                             "reason": "doctype" if not is_minutes else "out_of_term", **flag})

    # Excluded-doctype meetings of the person's bodies, also where the person is not named.
    person_bodies = bodies_seen | {b for r in roles.values() for b in [r["body_dir"]]}
    listed = {e["id"] for e in excluded}
    provisional_ids = {m["id"] for m in provisional_meetings}
    for body_dir, meeting in meetings:
        if body_dir in person_bodies and meeting.get("doctype") != "Pöytäkirja" and meeting["id"] not in listed:
            n_rounds = sum(len(i.get("votes") or []) for i in meeting.get("items") or [])
            if n_rounds:
                excluded.append({"id": meeting["id"], "date": meeting.get("date"), "body": meeting.get("body"),
                                 "doctype": meeting.get("doctype"), "roll_calls": n_rounds, "names_person": 0,
                                 "reason": "doctype",
                                 **({"provisional": True} if meeting["id"] in provisional_ids else {})})
    excluded.sort(key=lambda e: (e["date"] or "", e["id"]))

    role_rows = sorted(roles.values(), key=lambda r: (r["first"], r["body"], r["role"]))
    presence = [
        {"body": r["body"], "role_at_meeting": r["role"], "meetings": r["meetings"],
         "substitution": r["role"].lower().startswith("vara") and "puheenjohtaja" not in r["role"].lower()}
        for r in role_rows
    ]
    for r in role_rows:
        r.pop("meetings")
        r.pop("body_dir")

    own = own_tally.rates()
    pool_rates = {k: t.rates() for k, t in pool.items() if t.rounds >= MIN_POOL_VOTES}
    benchmark = {
        "pool": f"voters with >= {MIN_POOL_VOTES} non-suspect rounds in {', '.join(terms)}",
        "pool_n": len(pool_rates),
        "min_votes": MIN_POOL_VOTES,
    }
    for metric in ("with_group_rate", "with_winner_rate", "solo_dissents"):
        values = [r[metric] for r in pool_rates.values() if r[metric] is not None]
        benchmark[metric] = {
            "percentile": _percentile(own[metric], values),
            "median": round(median(values), 3) if values else None,
            "n": len(values),
        }
    summary = {
        "votes": len(votes),
        "rounds_judged": own_tally.rounds,
        "with_group_n": own_tally.with_group[1],
        "with_winner_n": own_tally.with_winner[1],
        **own,
        "low_n": own_tally.rounds < MIN_POOL_VOTES,
        "benchmark": benchmark,
    }

    # --- data quality ---
    if not attendance["available"]:
        dq.append({"code": "attendance_unavailable", "detail": f"{muni.engine} has no Osallistujat table; presence is empty"})
    elif attendance["meetings_with_table"] == 0:
        dq.append({"code": "attendance_unavailable", "detail": f"no cached meeting page in {cache_dir} has an Osallistujat table; presence is empty"})
    if attendance["pages_uncached"]:
        dq.append({"code": "attendance_pages_uncached", "count": attendance["pages_uncached"],
                   "detail": "meeting pages not in the cache; their attendance is unknown, not absent"})
    if attendance["from"]:
        dq.append({"code": "attendance_from", "date": attendance["from"],
                   "detail": "earliest Osallistujat table; no presence exists before it"})
    if identities and not roles and attendance["meetings_with_table"]:
        dq.append({"code": "no_presence", "detail": "a voter with no Osallistujat row in any cached meeting page"})
    for code, ids in (
        ("suspect_votes", [v["id"] for v in votes if v["suspect"]]),
        ("unresolved_surnames", [v["id"] for v in votes if v["unresolved"]]),
        ("no_direction", [v["id"] for v in votes if not v["direction"]]),
        ("proposal_outcome_unknown", [p["item"] for p in proposals if p["outcome"] == "unknown"]),
    ):
        if ids:
            dq.append({"code": code, "ids": ids})
    if outside_terms:
        dq.append({"code": "rounds_outside_identity_terms", "ids": outside_terms,
                   "detail": "the written name voted in a term none of the query's candidacy ids covers;"
                             " pass that term's --result-id to include them"})
    if excluded:
        dq.append({"code": "excluded_meetings", "meetings": excluded,
                   "detail": "roll calls outside the record: an Esityslista doctype or a pre-term date; "
                             "listed for the person's bodies, never counted"})
    surname_only = sum(1 for m in mentions if m["form"] == "surname")
    if surname_only:
        dq.append({"code": "mentions_surname_only", "count": surname_only,
                   "detail": "mention rows matching the surname without the first name; a namesake is possible"})

    return {
        "_meta": {
            "municipality": muni.slug,
            "query": {"name": name, "result_ids": list(result_ids)},
            "identities": identities,
            "names": sorted(names),
            "terms": terms,
            "data": {"meetings": len(meetings), "poytakirja": n_poytakirja, "in_term": n_in_term},
            "attendance": attendance,
            "provisional": {
                "enabled": provisional,
                "meetings": provisional_meetings,
                "votes": sum(1 for v in votes if v.get("provisional")),
                "proposals": sum(1 for p in proposals if p.get("provisional")),
                "participated": sum(1 for p in participated if p.get("provisional")),
                "detail": "Esityslista meetings of the person's bodies, read with --provisional: checked"
                          " minutes not yet published; every row from them carries provisional: true",
            },
            "counts": {
                "roles": len(role_rows), "presence_meetings": sum(p["meetings"] for p in presence),
                "participated": len(participated), "votes": len(votes), "proposals": len(proposals),
                "seconded": len(seconded),
                "initiatives": len(initiatives), "initiative_rows": sum(len(i["items"]) for i in initiatives.values()),
                "dissents": len(dissents), "mentions": len(mentions),
                "mentioned_items": len({m["item"] for m in mentions}),
            },
            "definitions": {
                "with_group": "same side as the own group's majority in that round (TYHJÄ excluded)",
                "with_winner": "same side as winning_side: direction.winner where stated, else the larger count",
                "solo": "against the own group's majority and the only group member on that side",
                "percentile": "share of the pool at or below the value, ties half, 0-100",
                "provisional": "the row comes from an Esityslista (unchecked draft minutes); absent otherwise",
            },
            "caller_must": CALLER_MUST,
        },
        "roles": role_rows,
        "presence": presence,
        "participated": participated,
        "votes": votes,
        "proposals": proposals,
        "seconded": seconded,
        "initiatives": sorted(
            ({**i, "items": sorted(i["items"], key=lambda r: r["date"] or "")} for i in initiatives.values()),
            key=lambda i: i["items"][0]["date"] or "",
        ),
        "dissents": dissents,
        "mentions": mentions,
        "summary": summary,
        "dq": dq,
    }


# --- CLI ------------------------------------------------------------------


def render_text(record: dict) -> str:
    meta = record["_meta"]
    c = meta["counts"]
    lines = [
        f"{', '.join(meta['names'])}  ({meta['municipality']}; terms {', '.join(meta['terms'])})",
        "identities: " + ("; ".join(
            f"{i['term']} {i['name']} {i['party'] or '-'} {i['match']} {','.join(i['result_ids']) or '-'}"
            for i in meta["identities"]) or "none in persons.json"),
        "",
        (f"roles {c['roles']}, presence {c['presence_meetings']} meetings, participated {c['participated']} items, "
        f"votes {c['votes']}, proposals {c['proposals']}, seconded {c['seconded']}, initiatives {c['initiatives']} ({c['initiative_rows']} rows), "
        f"dissents {c['dissents']}, mentions {c['mentions']} in {c['mentioned_items']} items"),
    ]
    if record["presence"]:
        lines += ["", "Presence (counts only; the minutes list no absentees):"]
        for p in record["presence"]:
            lines.append(f"  {p['meetings']:>3}  {p['body']} — {p['role_at_meeting']}" + ("  [substitution]" if p["substitution"] else ""))
    if record["votes"]:
        lines += ["", "Roll calls (his_side is raw; read direction before naming a position):"]
        for v in record["votes"]:
            d = v["direction"]
            meaning = f"JAA = {d['jaa_label']} | EI = {d['ei_label']}" if d else "äänestysjärjestys ei luettavissa"
            mark = (" ⚠" if v["suspect"] else "") + (" (prov.)" if v.get("provisional") else "")
            lines.append(f"  {v['date']} {v['id']}{mark} {v['his_side']}  group {v['own_group']['party']} {v['own_group']['majority']}"
                         f"  winner {v['winning_side']}  {meaning}")
            lines.append(f"    {v['url']}")
    if record["proposals"]:
        lines += ["", "Proposals:"]
        for p in record["proposals"]:
            prov = " (prov.)" if p.get("provisional") else ""
            lines.append(f"  {p['date']} {p['item']}{prov} {p['kind']}: {p['outcome']}  {(p['text'] or '')[:100]}")
    if record["seconded"]:
        lines += ["", "Seconded (another member's proposal):"]
        for p in record["seconded"]:
            prov = " (prov.)" if p.get("provisional") else ""
            lines.append(f"  {p['date']} {p['item']}{prov} {p['proposer']} {p['kind']}: {p['outcome']}  {(p['text'] or '')[:80]}")
    if record["initiatives"]:
        lines += ["", "Initiatives (by reference):"]
        for i in record["initiatives"]:
            stages = ", ".join(f"{r['date']} {r['stage']}" for r in i["items"])
            lines.append(f"  {i['ref'] or '-'} {i['named_as']} {i['party'] or '-'}: {i['title']}  [{stages}]")
    if record["dissents"]:
        lines += ["", "Dissents:"]
        for d in record["dissents"]:
            lines.append(f"  {d['date']} {d['item']}: {d['window'][:140]}")
    s = record["summary"]
    b = s["benchmark"]
    lines += ["", "Summary (framing-independent):"]
    for metric in ("with_group_rate", "with_winner_rate", "solo_dissents"):
        lines.append(f"  {metric}: {s[metric]}  percentile {b[metric]['percentile']} (pool n={b[metric]['n']}, median {b[metric]['median']})")
    if s["low_n"]:
        lines.append(f"  † fewer than {MIN_POOL_VOTES} rounds: anecdotal")
    prov = meta["provisional"]
    if prov["enabled"]:
        lines.append(f"  (prov.) {prov['votes']} rounds, {prov['proposals']} proposals, {prov['participated']} items "
                     f"from {len(prov['meetings'])} Esityslista meeting(s): unchecked draft minutes")
    lines += ["", "dq:"] + [f"  - {json.dumps(d, ensure_ascii=False)[:200]}" for d in record["dq"]]
    lines += ["", "The caller must:"] + [f"  {n}. {s}" for n, s in enumerate(CALLER_MUST, 1)]
    return "\n".join(lines)


def add_parser(sub, common) -> None:
    p = sub.add_parser(
        "person", parents=[common],
        help="one person's sourced record: presence, roll calls, proposals, initiatives, dissents (offline)",
    )
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--name", default=None, help='written name, "Sukunimi Etunimi"')
    who.add_argument("--result-id", dest="result_ids", nargs="+", default=None,
                     help="vaalit.fi election_results id(s), e.g. kunta-2025:257:133")
    p.add_argument(
        "--provisional", action="store_true",
        help="also roll calls, proposals and participation from Esityslista meetings of the person's"
             " bodies (checked minutes not yet published); every such row carries provisional: true",
    )
    p.add_argument("--json", action="store_true", help="emit the record as JSON")


def run(muni: Municipality, args) -> int:
    try:
        record = build(
            muni, name=args.name, result_ids=tuple(args.result_ids or ()), cache_dir=args.cache_dir,
            provisional=bool(getattr(args, "provisional", False)),
        )
    except KeyError as exc:
        print(exc.args[0], file=sys.stderr)
        return 2
    print(json.dumps(record, ensure_ascii=False, indent=2) if args.json else render_text(record))
    return 0
