"""Roll calls recorded in an äänestyslista PDF attachment rather than in the minutes' text.

Espoo's Dynasty minutes say "Äänestyslista on pöytäkirjan liitteenä" and attach a Cloudmeeting
"Äänestystulosraportti" PDF per vote (or one PDF with numbered votes, "Äänestyslistat § 118").
The item page itself carries only the chair's order sentence and a prose tally, so
`parse.parse_votes` finds nothing there. This module reads the PDF instead.

The PDF is structured, not prose:

    § 84          Tuloveroprosentti ja kiinteistöveroprosentit vuodelle 2027
    Äänestys:     Jaa: Kh / Ei: Saarentaus 6.1/ Tyhjä
    Annettuja ääniä yhteensä   75
    Äänet vaihtoehdoittain     Jaa 72 / Ei 3 / Tyhjä 0
    Äänet äänestäjittäin       Rodriguez Elina   Ei   ...

The `Jaa: … / Ei: …` header is the äänestysjärjestys for exactly this vote, so it is the
direction source — not the item's kasittely order sentence. Two reasons: Espoo's tally prose
("4 äänellä 70 ääntä vastaan hylkäsi palautusehdotuksen") names the winner's count first and
so cannot say which number is JAA, and the attachment list is not in vote order (the 2027
budget item lists "§ 85 Saarentaus" before "§ 85 palautus" although the palautus round came
first). Joining a header to a kasittely sentence by position would attach one round's meaning
to another round's names, which is the misattribution `votes[].direction` exists to prevent.

Text extraction uses poppler's `pdftotext -layout` (Debian/Ubuntu package `poppler-utils`),
the only non-stdlib piece: pure-Python PDF readers are a dependency this repo does not carry.
In `-layout` mode each voter is one line, "<Sukunimi Etunimi>   <Jaa|Ei|Tyhjä>", including the
second column that the report wraps to; the voter block is scoped to after
"Äänet äänestäjittäin" so the header line (which also ends in "Tyhjä") is never read as a voter.
"""

from __future__ import annotations

import re
import shutil
import subprocess

# Attachment titles seen so far: "Äänestyslista § 85", "Äänestyslistat § 118",
# "Äänestysraportti § 84", "Äänestyslista § 85 Saarentaus", "Äänestys § 74 Jama",
# "Kaupunginhallitus 25.11.2024 äänestyslista § 299". The word boundary after "Äänestys"
# keeps out "Äänestysalueet 2027" and "Äänestystiedot …", which are not roll calls.
VOTE_ATTACHMENT_RE = re.compile(
    r"^Äänestys(?:lista|listat|raportti|tulosraportti)?\b|äänestyslista", re.I
)

# One per vote, always present; the block anchor. "Äänestys:" / "1. Äänestys:" is printed only
# by some reports, so it cannot be the anchor.
_ANCHOR = "Annettuja ääniä yhteensä"
_SECTION_RE = re.compile(r"§\s*(\d+)")
# The order header is one line, "/"-separated, optionally prefixed "1. Äänestys:". The outcome
# word sits before or after its label, with or without a colon, in either case, and the two
# sides need not use the same form:
#   "Jaa: Kh / Ei: Saarentaus 6.1/ Tyhjä"       "Jaa Pohja / Ei Nevanlinna / Tyhjä"
#   "Kajava Jaa / vastaan Ei / Tyhjä"            "JAA: Palautus / EI: Jatkuu / Tyhjää"
#   "Jaa esittelijä/ Partanen Ei / Tyhjä"        "Jaa Esittelijä / Partanen 2. Ei / Tyhjä"
# So the line is located by shape (a Jaa part and an Ei part joined by "/") and each part is
# read by stripping its outcome word. A voter line never contains "/", a totals line never
# contains both words, so neither can pass as a header.
# `\f`: a page break lands as a form feed at the start of the line that opens the next vote.
_HEADER_LINE_RE = re.compile(
    r"^[ \t\f]*(?:\d+\.\s*)?(?:Äänestys:\s*)?(?P<line>[^/\n]*\bJaa:?\b[^/\n]*/[^\n]*\bEi:?\b[^\n]*)$",
    re.M | re.I,
)
_JAA_WORD = re.compile(r"^Jaa:?\s*|\s*Jaa:?$", re.I)
_EI_WORD = re.compile(r"^Ei:?\s*|\s*Ei:?$", re.I)


def _header_labels(line: str) -> tuple[str, str] | None:
    """`(jaa_label, ei_label)` from a header line, or None if it does not have both sides."""
    parts = [p.strip() for p in line.split("/")]
    jaa = next((p for p in parts if _JAA_WORD.search(p)), None)
    ei = next((p for p in parts if p is not jaa and _EI_WORD.search(p)), None)
    if jaa is None or ei is None:
        return None
    return (_JAA_WORD.sub("", jaa).strip(" ,:."), _EI_WORD.sub("", ei).strip(" ,:."))
_TOTAL_RE = {
    "jaa": re.compile(r"^\s*Jaa\s+(\d+)\s*$", re.M),
    "ei": re.compile(r"^\s*Ei\s+(\d+)\s*$", re.M),
    "tyhja": re.compile(r"^\s*Tyhjä\s+(\d+)\s*$", re.M),
}
_VOTERS_START = "Äänet äänestäjittäin"
# A voter line: name, whitespace, the outcome, end of line. Names may contain a lower-case
# particle ("af Hällström Nina") or an initial ("Särkijärvi Jouni J."). A substitute is written
# "Kling Eero (Nores Mia)" — the voter first, the absent member in parentheses — and a long
# one wraps, leaving "Hellström Martti (Guzenina Jaa" with a single space before the outcome
# and "Maria)" alone on the next line. The parenthetical is dropped from the name; the
# continuation line matches nothing. "Limnéll Jarno    (Ei äänestänyt)" is not a vote.
_VOTER_RE = re.compile(r"^\s*(?P<name>\S.*?)\s+(?P<outcome>Jaa|Ei|Tyhjä)\s*$", re.M)
_PAREN_RE = re.compile(r"\s*\(.*$")
_OUTCOME_KEY = {"Jaa": "jaa", "Ei": "ei", "Tyhjä": "tyhja"}


def is_vote_attachment(title: str | None) -> bool:
    return bool(title and VOTE_ATTACHMENT_RE.search(title.strip()))


def pdf_text(data: bytes) -> str:
    """Plain text of a PDF, via `pdftotext -layout`. Raises RuntimeError if poppler is missing."""
    if shutil.which("pdftotext") is None:
        raise RuntimeError(
            "pdftotext not found: install poppler-utils to read äänestyslista PDF attachments"
        )
    proc = subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, check=True
    )
    return proc.stdout.decode("utf-8", errors="replace")


def parse_vote_pdf(text: str) -> list[dict]:
    """Every vote in one Äänestystulosraportti, in the PDF's own order.

    Each vote is shaped like `parse.parse_votes` output (`jaa`/`ei`/`tyhja` name lists plus
    `totals`) with two additions: `source: "aanestyslista"` and a `direction` built from the
    report's own `Jaa: … / Ei: …` header. The header labels are kept verbatim; only
    `jaa_kind`/`ei_kind` normalise them, through the same markers `parse._side_kind` uses.
    A block with no header gets no `direction` — never a guessed one.

    `winner` is the side with more votes in the report's own tally. That is arithmetic on the
    stated count, not an inference about what the minutes meant.
    """
    from .parse import _side_kind  # shared markers; kept private there on purpose

    section = _SECTION_RE.search(text)
    section_label = f"§ {section.group(1)}" if section else None

    anchors = [m.start() for m in re.finditer(re.escape(_ANCHOR), text)]
    if not anchors:
        return []

    # Per vote: header line (somewhere before the anchor, after the previous vote's voters),
    # totals (anchor .. voter list start), voters (voter list start .. next vote's header).
    headers: list[re.Match | None] = []
    voter_starts: list[int] = []
    floor = 0
    for anchor in anchors:
        found = [
            m for m in _HEADER_LINE_RE.finditer(text, floor, anchor) if _header_labels(m.group("line"))
        ]
        headers.append(found[-1] if found else None)
        vs = text.find(_VOTERS_START, anchor)
        vs = vs if vs != -1 else anchor
        voter_starts.append(vs)
        floor = vs

    votes: list[dict] = []
    for index, anchor in enumerate(anchors):
        h = headers[index]
        vs = voter_starts[index]
        if index + 1 < len(anchors):
            nxt = headers[index + 1]
            end = nxt.start() if nxt else anchors[index + 1]
        else:
            end = len(text)
        head = text[anchor:vs]
        voters = text[vs:end]

        vote: dict = {"jaa": [], "ei": [], "tyhja": [], "source": "aanestyslista"}
        for m in _VOTER_RE.finditer(voters):
            name = re.sub(r"\s+", " ", _PAREN_RE.sub("", m.group("name"))).strip()
            if name:
                vote[_OUTCOME_KEY[m.group("outcome")]].append(name)
        totals = {}
        for key, rx in _TOTAL_RE.items():
            t = rx.search(head)
            if t:
                totals[key] = int(t.group(1))
        if {"jaa", "ei"} <= totals.keys():
            totals.setdefault("tyhja", 0)
            vote["totals"] = totals
        if section_label:
            vote["section"] = section_label

        if h:
            jaa_label, ei_label = _header_labels(h.group("line"))
            jaa_kind = _side_kind(jaa_label)
            ei_kind = _side_kind(ei_label)
            procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
            winner = None
            if "totals" in vote and vote["totals"]["jaa"] != vote["totals"]["ei"]:
                winner = "jaa" if vote["totals"]["jaa"] > vote["totals"]["ei"] else "ei"
            evidence = re.sub(r"\s+", " ", h.group(0)).strip()
            if section_label:
                evidence = f"{evidence} ({section_label}, äänestyslista)"
            vote["direction"] = {
                "jaa_label": jaa_label,
                "ei_label": ei_label,
                "jaa_kind": jaa_kind,
                "ei_kind": ei_kind,
                # The report states no rationale, so a procedural round is `procedural_plain`.
                "kind": "procedural_plain" if procedural else "substantive",
                "rationale": None,
                "winner": winner,
                "source": "aanestyslista",
                "evidence": evidence,
            }
        votes.append(vote)
    return votes
