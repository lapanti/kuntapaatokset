"""Vantaa's 2021 seat-grid äänestysliite: one row per seat, an X under the seat's outcome.

    KAUPUNKIKULTTUURILAUTAKUNNAN KOKOUS 12.10.2021 asia 7 / § 7, äänestysliite 1
     Jäsen                   Varajäsen              JAA         EI          TYHJÄ   POISSA
     Aidanjuuri-Niemi,       Heikkinen, Minna       X
     Tanja
     Kähärä, Sirkka-Liisa,   Uskola, Nina                       X
     pj
     Yhteensä                                       11          6
    JAA = POHJAESITYS
    EI = MUUTOSESITYS

The grid says how the seat voted, not which of the member and the deputy cast the vote. Every
row is therefore a seat, and `resolve_seats` names the voter only where the meeting's
participant list has exactly one of the two present; otherwise the seat stays `unresolved`
and counts as `tuntematon`. A name that wraps continues on the next line, which has no X.
"""

from __future__ import annotations

import re

from .roster import normalize

GRID_HEADER_RE = re.compile(
    r"^(?P<line>\s*Jäsen\s{2,}Varajäsen\s{2,}JAA\s{2,}EI\s{2,}TYHJÄ\s{2,}POISSA)\s*$", re.MULTILINE
)
_TOTAL_RE = re.compile(r"^(?P<line>\s*Yhteensä\b.*)$", re.MULTILINE)
_LEGEND_RE = re.compile(r"^\s*(?P<side>JAA|EI)\s*=\s*(?P<label>\S.*?)\s*$", re.MULTILINE)
_ROLE_RE = re.compile(r",?\s*\b(?:v?pj|puheenjohtaja|varapuheenjohtaja)\.?\s*$", re.IGNORECASE)
_CELLS_RE = re.compile(r"\S+(?: \S+)*")
_OUTCOMES = ("jaa", "ei", "tyhja", "poissa")


def _name(raw: str) -> str:
    """"Kähärä, Sirkka-Liisa, pj" → "Kähärä Sirkka-Liisa"; "Lasse Norres, vpj" → "Lasse
    Norres". The comma form is "Sukunimi, Etunimi"; otherwise the order is kept as printed."""
    name = _ROLE_RE.sub("", re.sub(r"\s+", " ", raw).strip()).strip(" ,")
    if "," in name:
        last, first = (part.strip() for part in name.split(",", 1))
        name = f"{last} {first}"
    return name


def _join_wrap(head: str, tail: str) -> str:
    """"Mar-" + "jukka" is one word; "Kallio-" + "Ouvinen" keeps its hyphen; else a space."""
    if head.endswith("-"):
        return head[:-1] + tail if tail[:1].islower() else head + tail
    return f"{head} {tail}" if head else tail


def seat_label(seat: dict) -> str:
    """How an unresolved seat is written in a vote's name list: "Member / Deputy"."""
    return f"{seat['member']} / {seat['deputy']}" if seat.get("deputy") else seat["member"]


def parse_seat_grid(text: str) -> list[dict]:
    """The roll call of a seat-grid äänestysliite, or `[]` when there is no grid."""
    from .parse import _side_kind  # shared markers; kept private there on purpose

    header = GRID_HEADER_RE.search(text)
    if not header:
        return []
    line = header.group("line")
    deputy_col = line.index("Varajäsen")
    columns = [line.index(w) for w in ("JAA", "EI", "TYHJÄ", "POISSA")]
    total = _TOTAL_RE.search(text, header.end())
    body = text[header.end(): total.start() if total else len(text)]

    def outcome_at(pos: int) -> str:
        return _OUTCOMES[min(range(4), key=lambda i: abs(columns[i] - pos))]

    rows: list[dict] = []
    for raw in body.splitlines():
        cells = [(m.start(), m.group(0)) for m in _CELLS_RE.finditer(raw)]
        if not cells:
            continue
        member = " ".join(c for s, c in cells if s < deputy_col - 2)
        deputy = " ".join(c for s, c in cells if deputy_col - 2 <= s < columns[0] - 2)
        marks = [s for s, c in cells if s >= columns[0] - 2 and c.upper() == "X"]
        if marks:
            rows.append({"member": member, "deputy": deputy, "outcome": outcome_at(marks[0])})
        elif rows:
            if member:
                rows[-1]["member"] = _join_wrap(rows[-1]["member"], member)
            if deputy:
                rows[-1]["deputy"] = _join_wrap(rows[-1]["deputy"], deputy)
    if not rows:
        return []

    seats = [
        {"member": _name(r["member"]), "deputy": _name(r["deputy"]) or None, "outcome": r["outcome"]}
        for r in rows if r["outcome"] != "poissa"
    ]
    vote: dict = {"jaa": [], "ei": [], "tyhja": [], "source": "aanestyslista", "named_by": "seat",
                  "seats": seats}
    for seat in seats:
        vote[seat["outcome"]].append(seat_label(seat))
    if total:
        counts = {"jaa": 0, "ei": 0, "tyhja": 0}
        for m in re.finditer(r"\d+", total.group("line")):
            key = outcome_at(m.start())
            if key in counts:
                counts[key] = int(m.group(0))
        vote["totals"] = counts
    legend = {m.group("side").lower(): m.group("label") for m in _LEGEND_RE.finditer(text, header.end())}
    if {"jaa", "ei"} <= legend.keys():
        jaa_label, ei_label = legend["jaa"], legend["ei"]
        jaa_kind, ei_kind = _side_kind(jaa_label), _side_kind(ei_label)
        t = vote.get("totals") or {}
        winner = None
        if t and t["jaa"] != t["ei"]:
            winner = "jaa" if t["jaa"] > t["ei"] else "ei"
        vote["direction"] = {
            "jaa_label": jaa_label, "ei_label": ei_label, "jaa_kind": jaa_kind, "ei_kind": ei_kind,
            "kind": "procedural_plain" if {"jatkokasittely", "evastys"} & {jaa_kind, ei_kind} else "substantive",
            "rationale": None, "winner": winner, "source": "aanestyslista",
            "evidence": f"JAA = {jaa_label} / EI = {ei_label} (äänestysliite)",
        }
    return [vote]


def _key(name: str) -> frozenset[str]:
    # Order-free: the grid writes "Jenni Chen", the participant list "Chen Jenni".
    return frozenset(normalize(name).split())


def resolve_seats(vote: dict, present: list[str] | None) -> None:
    """Name each seat's voter from the meeting's present voting participants, in place.

    The member is the voter when the member is present and the deputy is not; the deputy when
    the reverse holds. Both present (one left, the other arrived) or neither listed leaves the
    seat as written under `unresolved`. With no participant list nothing resolves.
    """
    if vote.get("named_by") != "seat":
        return
    pool = {_key(n) for n in present or []}
    lists: dict[str, list[str]] = {"jaa": [], "ei": [], "tyhja": []}
    unresolved = []
    for seat in vote.get("seats", []):
        member_in = _key(seat["member"]) in pool
        deputy_in = bool(seat.get("deputy")) and _key(seat["deputy"]) in pool
        if member_in and not deputy_in:
            seat["voter"] = "member"
            lists[seat["outcome"]].append(seat["member"])
        elif deputy_in and not member_in:
            seat["voter"] = "deputy"
            lists[seat["outcome"]].append(seat["deputy"])
        else:
            seat.pop("voter", None)
            label = seat_label(seat)
            lists[seat["outcome"]].append(label)
            unresolved.append(label)
    vote.update(lists)
    vote["unresolved"] = unresolved
