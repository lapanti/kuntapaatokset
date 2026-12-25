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
# keeps out "Äänestysalueet 2027". Vantaa puts the section first: "§ 6 äänestykset",
# "§ 15 äänestysraportti". Länsi-Uusimaa titles every report "Äänestystiedot: <item title>";
# Espoo uses that title once, for a jaosto's earlier roll call, which `report_meeting_date`
# lets the crawler tell apart from this meeting's vote. Vantaa's 2021 lautakunnat attach a seat
# grid, "Kaupunkikulttuurilautakunnan äänestysliite 1 asia 7", "§ 8 Vapaa-ajan lautakunnan
# äänestysliite_170821" (`parse_seat_grid`).
VOTE_ATTACHMENT_RE = re.compile(
    r"^Äänestys(?:lista|listat|raportti|tulosraportti|tiedot)?\b"
    r"|äänestys(?:lista|listat|raportti|tulosraportti)\b|\bäänestykset\b|äänestysliite",
    re.IGNORECASE,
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
    re.MULTILINE | re.IGNORECASE,
)
_JAA_WORD = re.compile(r"^Jaa:?\s*|\s*Jaa:?$", re.IGNORECASE)
_EI_WORD = re.compile(r"^Ei:?\s*|\s*Ei:?$", re.IGNORECASE)


def _header_labels(line: str) -> tuple[str, str] | None:
    """`(jaa_label, ei_label)` from a header line, or None if it does not have both sides."""
    parts = [p.strip() for p in line.split("/")]
    jaa = next((p for p in parts if _JAA_WORD.search(p)), None)
    ei = next((p for p in parts if p is not jaa and _EI_WORD.search(p)), None)
    if jaa is None or ei is None:
        return None
    return (_JAA_WORD.sub("", jaa).strip(" ,:."), _EI_WORD.sub("", ei).strip(" ,:."))
# Länsi-Uusimaa's reports print no order header. Each option carries its meaning in
# parentheses instead, in the totals and on every voter line:
#     Ei (toivomus hyväksytään)        62
#     Jaa (toivomusta ei hyväksytä)    6
# So a total may carry a label, and that label is the side's meaning when no header is found.
# Its aluehallitus reports also print it bare ("Jaa pohja   10", "Ei Värmälä   5") or wrap a long
# one past the count ("Ei (palautetaan   6" / "valmisteluun)"). "Ei äänestänyt   0" (abstained
# from voting) is a count of its own, never the EI total.
_TOTAL_SHAPES = (
    r"^[ \t\f]*{w}[ \t]+\((?P<label>[^()\n]*)\)[ \t]+(?P<n>\d+)[ \t]*$",
    r"^[ \t\f]*{w}[ \t]+\((?P<label>[^()\n]*?)[ \t]+(?P<n>\d+)[ \t]*\n[ \t]*(?P<wrap>[^()\n]*)\)[ \t]*$",
    r"^[ \t\f]*{w}[ \t]+(?P<n>\d+)[ \t]*$",
    r"^[ \t\f]*{w}[ \t]+(?!äänest|läsnä|poissa)(?P<label>[^\d\s(][^\n]*?)[ \t]{{2,}}(?P<n>\d+)[ \t]*$",
)
# The bare-label shape (last) can mistake another count line for a total, so it is tried only
# when none of the parenthesised or unlabelled shapes is found.
_FREE_LABEL_SHAPE = len(_TOTAL_SHAPES) - 1
_TOTAL_RE = {
    key: [re.compile(shape.format(w=word), re.MULTILINE) for shape in _TOTAL_SHAPES]
    for key, word in (("jaa", "Jaa"), ("ei", "Ei"), ("tyhja", "Tyhjä"))
}


def _find_total(head: str, key: str) -> tuple[int, str | None, str, int] | None:
    """`(count, label or None, the line(s) as printed without the count, position)` for one
    option."""
    shapes = _TOTAL_RE[key]
    found = [m for rx in shapes[:_FREE_LABEL_SHAPE] if (m := rx.search(head))]
    if not found:
        found = [m for rx in shapes[_FREE_LABEL_SHAPE:] if (m := rx.search(head))]
    if not found:
        return None
    m = min(found, key=lambda m: m.start())
    groups = m.groupdict()
    label = groups.get("label")
    if groups.get("wrap"):
        label = f"{label} {groups['wrap']}"
    label = re.sub(r"\s+", " ", label).strip() if label else None
    printed = re.sub(r"\s+", " ", head[m.start():m.start("n")] + head[m.end("n"):m.end()]).strip()
    return int(m.group("n")), label, printed, m.start()
_VOTERS_START = "Äänet äänestäjittäin"
# A voter line: name, whitespace, the outcome, end of line. Names may contain a lower-case
# particle ("af Hällström Nina") or an initial ("Särkijärvi Jouni J."). A substitute is written
# "Kling Eero (Nores Mia)" — the voter first, the absent member in parentheses — and a long
# one wraps, leaving "Hellström Martti (Guzenina Jaa" with a single space before the outcome
# and "Maria)" alone on the next line. The parenthetical is dropped from the name; the
# continuation line matches nothing. "Limnéll Jarno    (Ei äänestänyt)" is not a vote.
# Länsi-Uusimaa follows the outcome with its label, "Kajava Henna   Jaa (toivomusta ei
# hyväksytä)", which may wrap or share its line with the page number ("Ei (toivomus    1/ 2"),
# so anything from an opening parenthesis on is allowed after the outcome. Some reports print the
# outcomes in capitals ("Elo Simon   EI"); no other case is accepted, as prose may end in "ei".
_VOTER_RE = re.compile(
    r"^\s*(?P<name>\S.*?)\s+(?P<outcome>Jaa|JAA|Ei|EI|Tyhjä|TYHJÄ)(?:\s+\(.*)?\s*$", re.MULTILINE
)
_PAREN_RE = re.compile(r"\s*\(.*$")
# A voter whose outcome wraps past a page footer: "Vuornos Henrik      1 / 2jatketaan)" then
# "    Jaa (asian käsittelyä" on the next line. The footer and label tail are not the name.
_PAGE_MARK_RE = re.compile(r"\s+\d+\s*/\s*\d+.*$")
_OUTCOME_KEY = {"Jaa": "jaa", "Ei": "ei", "Tyhjä": "tyhja"}


def is_vote_attachment(title: str | None) -> bool:
    return bool(title and VOTE_ATTACHMENT_RE.search(title.strip()))


# Every report names the session it was recorded in: Cloudmeeting "Kokous   Aluevaltuusto
# 28.04.2026", Vantaa "Kokous:   Kaupunginhallituksen kokous 25.4.2022" and
# "Meeting:   Kaupunginvaltuuston kokous 27.2.2023".
_REPORT_MEETING_RE = re.compile(
    r"^\s*(?:Kokous|Meeting):?\s+\S.*?\b(\d{1,2}\.\d{1,2}\.\d{4})\s*$", re.MULTILINE
)
# The seat grid's heading: "KAUPUNKIKULTTUURILAUTAKUNNAN KOKOUS 12.10.2021 asia 7 / § 7, …",
# "VAPAA-AJAN LAUTAKUNNAN KOKOUS 17.8.2021 § 8" — the hallitus attaches a lautakunta's grid.
_GRID_MEETING_RE = re.compile(r"^\s*[A-ZÅÄÖ-]+(?: [A-ZÅÄÖ-]+)* KOKOUS (\d{1,2}\.\d{1,2}\.\d{4})\b", re.MULTILINE)


def report_meeting_date(text: str) -> str | None:
    """The `d.m.yyyy` date of the session a report was recorded in, if stated."""
    m = _REPORT_MEETING_RE.search(text) or _GRID_MEETING_RE.search(text)
    return m.group(1) if m else None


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


# --- Vantaa's "Äänestysraportti" (KTweb) -----------------------------------------------------
#
# A different voting system, so a different report. One PDF holds every roll call of the item,
# each opened by a `Vote name:` line that is the äänestysjärjestys itself:
#
#     Vote name:        JAA=käsittelyn jatkaminen EI=palautus
#     Agenda name:      § 9 Talousarvio 2026 ja taloussuunnitelma 2026–2029
#     Total Voting Results
#     Votes: 67
#     JAA               55           82,1%
#     EI                12           17,9%
#     Tyhjää            0            0%
#     Group Voting Results        (per-party counts, same three lines per party)
#     Individual Voting Results
#     JAA
#     Riku Aalto                  sdp
#     EI
#     Juha Järä                   ps
#     Tyhjää
#     Paula Lehmuskallio          kok
#
# Names are "Etunimi Sukunimi" and each carries the party the report itself states. The totals
# are the lines with a percentage — the per-party lines have none, which keeps them apart.
#
# The same system printed its 2022 reports in Finnish ("Äänestys Raportti"), with surnames only
# and the party beside each ("Abdi   sdp."):
#
#     Äänestyksen nimi:   JAA=pohjaesitys EI=Lundell
#     Aiheen nimi:        § 13 Vantaan kaupungin luottamushenkilötoiminnan eettiset periaatteet
#     Äänestyksen kokonais tulokset … Kyllä 12 80% / Ei 3 20% / Tyhjää 0 / DNPV 0
#     Puolueiden äänestys tulokset …
#     Henkilökohtaiset Äänestys tulokset
#     Kyllä
#     Abdi                       sdp.
#
# "Kyllä" is the yes button, which the round's own header names JAA. That reading is checked
# against the minutes' tally by the crawl (`kylla_means_jaa`), never assumed.
_REPORT_VOCAB = (
    {
        "mark": "Vote name:",
        "section": "Agenda name:",
        # Late-2022 reports keep the English "Vote name:" mark but print Finnish sections:
        # "Äänestystulokset", "Äänestystulos ryhmittäin", "Yksilöidyt äänestystulokset".
        "totals": ("Total Voting Results", "Äänestystulokset"),
        "groups": ("Group Voting Results", "Äänestystulos ryhmittäin"),
        "voters": ("Individual Voting Results", "Yksilöidyt äänestystulokset"),
    },
    {
        "mark": "Äänestyksen nimi:",
        "preamble_first": True,  # "Kokous:" and "Aiheen nimi:" are printed before the mark
        "section": "Aiheen nimi:",
        "totals": ("Äänestyksen kokonais tulokset",),
        "groups": ("Puolueiden äänestys tulokset",),
        "voters": ("Henkilökohtaiset Äänestys tulokset",),
    },
)
# Outcome words, any case, in every layout: JAA/Jaa/jaa, EI, TYHJÄ/Tyhjää, and the yes-button
# words Kyllä and Yes, which only the crawl's check against the minutes turns into JAA.
_OUTCOME_WORDS = {
    "jaa": "jaa", "kyllä": "jaa", "yes": "jaa",
    "ei": "ei", "no": "ei",
    "tyhjää": "tyhja", "tyhjä": "tyhja", "abstain": "tyhja",
}
_OUTCOME_RE = re.compile(
    r"^\s*(" + "|".join(sorted(map(re.escape, _OUTCOME_WORDS), key=len, reverse=True)) + r")\s*$",
    re.IGNORECASE,
)
_YES_BUTTON_RE = re.compile(r"^\s*(?:Kyllä|Yes)\b", re.IGNORECASE | re.MULTILINE)
# Page furniture seen in Vantaa reports wherever a page breaks: the report title and the
# meeting line ("Kaupunginhallituksen kokous 9.5.2022").
_FURNITURE_RE = re.compile(
    r"^\s*(?:Meeting Report|Äänestys\s*Raportti|Voting Details|Äänestyksen tiedot"
    r"|\S.*\bkokous\s+\d{1,2}\.\d{1,2}\.\d{4})\s*$",
    re.IGNORECASE,
)


def _heading_re(heading: str) -> re.Pattern:
    """A section heading, matched case-insensitively and with any spacing: reports print both
    "Henkilökohtaiset Äänestys tulokset" and "Henkilökohtaiset Äänestystulokset"."""
    chars = [re.escape(c) for c in re.sub(r"\s+", "", heading)]
    return re.compile(r"\s*".join(chars), re.IGNORECASE)


def _find(block: str, headings: tuple[str, ...]) -> tuple[int, int]:
    """`(start, end)` of the earliest of the alternative headings in `block`, or `(-1, -1)`."""
    found = [m for h in headings if (m := _heading_re(h).search(block))]
    if not found:
        return (-1, -1)
    m = min(found, key=lambda m: m.start())
    return (m.start(), m.end())
# A note may follow the party: "Tarja Eklund   sdp (ilmoitti äänen suullisesti)". The heading the
# name stands under is still its outcome, unless the note says the member did not vote.
_REPORT_VOTER_RE = re.compile(
    r"^\s*(?P<name>\S.*?\S)\s{2,}(?P<party>\S+)"
    r"(?:\s+\((?!\s*(?i:not voted|ei äänest|poissa|absent|esteellinen|jäävi))[^()]*\))?\s*$"
)
# A voter printed without a party column (a sitoutumaton, or a name so long the layout left
# one space): two or more capitalised words and nothing else.
_REPORT_LONE_NAME_RE = re.compile(r"^\s*(?P<name>[A-ZÅÄÖ][\wåäö'-]*(?:\s+[\wåäö'-]+)+)\s*$")
# A party pushed to its own line when the name column ran long: "Lundell   ." then "ps.".
_REPORT_PARTY_ONLY_RE = re.compile(r"^\s+(?P<party>[a-zåäö][\wåäö.-]*)\s*$")
# Headings that end an outcome's list: the names under them did not vote. DNPV = did not vote.
_REPORT_CLOSER_RE = re.compile(
    r"^\s*(?:Not Voted|Ei äänestänyt|Ei äänestäneet|Poissa|Absent|DNPV)\b", re.IGNORECASE
)
_PAGE_NUMBER_RE = re.compile(r"^\s*(?:Sivu|Page)\s+\d+\s*(?:/|of)\s*\d+\s*$", re.IGNORECASE)
# The next vote's preamble, which in the Finnish layout precedes its mark and so ends the
# current block: no voter is read past it.
_REPORT_PREAMBLE_RE = re.compile(
    r"^\s*(?:Äänestyksen tiedot|Voting Details|Kokous:|Meeting:|Aiheen nimi:|Agenda name:)", re.IGNORECASE
)


def _report_vocab(text: str) -> dict | None:
    for vocab in _REPORT_VOCAB:
        if vocab["mark"] in text:
            return vocab
    return None


# Spellings the reports use for a party the candidate files abbreviate otherwise: "sd" is SDP,
# "sfp" is RKP in Swedish. Any other code ("vkk", "lvl", "ja") is kept as printed.
_PARTY_SYNONYMS = {"sd": "sdp", "sfp": "rkp"}


def _party_code(raw: str) -> str | None:
    """"sdp." / "sdp" -> "sdp"; "sd." -> "sdp"; a bare "." is no party."""
    code = raw.strip().rstrip(".").lower()
    return _PARTY_SYNONYMS.get(code, code) or None


def _parse_vote_report(text: str, vocab: dict) -> list[dict]:
    """Every vote in one Vantaa Äänestysraportti, English or Finnish; same shape as
    `parse_vote_pdf` returns.

    One addition: `recorded_parties` gives the party the report prints beside each voter,
    as lists aligned with `jaa`/`ei`/`tyhja` (None where none is printed). It is the record's
    own statement, kept separate from the roster-derived `parties`, and positional because the
    Finnish layout prints surnames only, so two same-surname voters would collide in a map.
    """
    from .parse import _side_kind

    text = text.replace("\f", "\n")
    mark = vocab["mark"]
    header_re = re.compile(
        # A prefix may precede the order: "Äänestyksen nimi:  Asia 24 JAA=hyväksyminen EI=hylkäys".
        rf"{re.escape(mark)}[^\n]*?\bJAA\s*=\s*(?P<a>[^\n]*?)\s+EI\s*=\s*(?P<b>[^\n]*?)\s*$", re.MULTILINE
    )
    section_re = re.compile(rf"{re.escape(vocab['section'])}[^\n]*?§\s*(\d+)")
    words_by_key: dict[str, list[str]] = {}
    for word, key in _OUTCOME_WORDS.items():
        words_by_key.setdefault(key, []).append(re.escape(word))
    total_re = {
        key: re.compile(rf"^\s*(?:{'|'.join(words)})\s+(\d+)\b", re.MULTILINE | re.IGNORECASE)
        for key, words in words_by_key.items()
    }
    # Every page repeats the report's title lines ("Meeting Report", "Äänestys Raportti", the
    # meeting line). They are page furniture, not voters, wherever they fall in a list: the
    # known shapes (`_FURNITURE_RE`), plus whatever this report printed before its first mark.
    first_mark = text.find(mark)
    furniture = {line.strip() for line in text[: max(first_mark, 0)].splitlines() if line.strip()}

    starts = [m.start() for m in re.finditer(re.escape(mark), text)]
    votes: list[dict] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        block = text[start:end]
        if vocab.get("preamble_first"):
            # "Aiheen nimi: § 13 …" precedes this vote's mark; the block's own tail holds the
            # next vote's preamble, so search backwards from the mark instead.
            floor = starts[index - 1] if index else 0
            found = list(section_re.finditer(text, floor, start))
            section = found[-1] if found else None
        else:
            section = section_re.search(block)
        section_label = f"§ {section.group(1)}" if section else None

        vote: dict = {"jaa": [], "ei": [], "tyhja": [], "source": "aanestyslista"}
        recorded: dict[str, list] = {"jaa": [], "ei": [], "tyhja": []}
        voters_at, voters_end = _find(block, vocab["voters"])
        # The item-wide totals sit between the totals heading and the per-party block, with or
        # without a percentage column; the per-party lines look the same otherwise. Without
        # the totals heading no totals are read: the rest of the block holds per-party lines
        # ("Kyllä 1") that would pass for the round's total.
        totals_at, _ = _find(block, vocab["totals"])
        groups_at, _ = _find(block, vocab["groups"])
        head = "" if totals_at == -1 else block[
            totals_at : groups_at if groups_at > totals_at else (
                voters_at if voters_at > totals_at else len(block)
            )
        ]
        if voters_at != -1:
            current: str | None = None
            awaiting_party = False
            for line in block[voters_end:].splitlines():
                if (
                    line.strip() in furniture
                    or _PAGE_NUMBER_RE.match(line)
                    or _FURNITURE_RE.match(line)
                ):
                    continue
                if _REPORT_PREAMBLE_RE.match(line):
                    break
                o = _OUTCOME_RE.match(line)
                if o:
                    current = _OUTCOME_WORDS[o.group(1).lower()]
                    awaiting_party = False
                    continue
                if _REPORT_CLOSER_RE.match(line):
                    # The names under "Not Voted" did not vote; stop reading until the next
                    # outcome heading.
                    current = None
                    continue
                if not current:
                    continue
                if awaiting_party:
                    p = _REPORT_PARTY_ONLY_RE.match(line)
                    awaiting_party = False
                    if p:
                        recorded[current][-1] = _party_code(p.group("party"))
                        continue
                v = _REPORT_VOTER_RE.match(line)
                if v:
                    vote[current].append(re.sub(r"\s+", " ", v.group("name")))
                    party = _party_code(v.group("party"))
                    recorded[current].append(party)
                    awaiting_party = party is None
                    continue
                lone = _REPORT_LONE_NAME_RE.match(line)
                if lone:
                    # No party column: the vote is still the record's; the party is unknown
                    # here and left to the roster.
                    vote[current].append(re.sub(r"\s+", " ", lone.group("name")))
                    recorded[current].append(None)
        totals = {}
        for key, rx in total_re.items():
            t = rx.search(head)
            if t:
                totals[key] = int(t.group(1))
        if {"jaa", "ei"} <= totals.keys():
            totals.setdefault("tyhja", 0)
            vote["totals"] = totals
        if any(p for k in recorded for p in recorded[k]):
            vote["recorded_parties"] = recorded
        if section_label:
            vote["section"] = section_label
        if _YES_BUTTON_RE.search(block):
            vote["kylla_means_jaa"] = "unverified"  # the crawl checks it against the minutes

        h = header_re.search(block)
        if h:
            jaa_label = h.group("a").strip(" ,:.")
            ei_label = h.group("b").strip(" ,:.")
            jaa_kind = _side_kind(jaa_label)
            ei_kind = _side_kind(ei_label)
            procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
            winner = None
            if "totals" in vote and vote["totals"]["jaa"] != vote["totals"]["ei"]:
                winner = "jaa" if vote["totals"]["jaa"] > vote["totals"]["ei"] else "ei"
            evidence = re.sub(r"\s+", " ", h.group(0)).strip()
            if section_label:
                evidence = f"{evidence} ({section_label}, äänestysraportti)"
            vote["direction"] = {
                "jaa_label": jaa_label,
                "ei_label": ei_label,
                "jaa_kind": jaa_kind,
                "ei_kind": ei_kind,
                "kind": "procedural_plain" if procedural else "substantive",
                "rationale": None,
                "winner": winner,
                "source": "aanestyslista",
                "evidence": evidence,
            }
        votes.append(vote)
    return votes


def parse_vote_pdf(text: str) -> list[dict]:
    """Every vote in one Äänestystulosraportti, in the PDF's own order.

    Two report layouts exist: Espoo's Cloudmeeting report (below) and Vantaa's
    `Vote name:` report (`_parse_vote_report`). The text says which it is.

    Each vote is shaped like `parse.parse_votes` output (`jaa`/`ei`/`tyhja` name lists plus
    `totals`) with two additions: `source: "aanestyslista"` and a `direction` built from the
    report's own `Jaa: … / Ei: …` header. The header labels are kept verbatim; only
    `jaa_kind`/`ei_kind` normalise them, through the same markers `parse._side_kind` uses.
    A block with no header gets no `direction` — never a guessed one.

    `winner` is the side with more votes in the report's own tally. That is arithmetic on the
    stated count, not an inference about what the minutes meant.
    """
    from .parse import _side_kind  # shared markers; kept private there on purpose

    vocab = _report_vocab(text)
    if vocab:
        return _parse_vote_report(text, vocab)
    from .seatgrid import GRID_HEADER_RE, parse_seat_grid

    if GRID_HEADER_RE.search(text):
        return parse_seat_grid(text)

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
            # When the next vote's order header is not recognised, this block runs on into it, and
            # its "/ Tyhjä" end looks like a voter: "osin)/ Tyhjä", "… Ei vastaan / Tyhjä".
            if m.group("name").endswith("/"):
                continue
            name = _PAGE_MARK_RE.sub("", _PAREN_RE.sub("", m.group("name")))
            name = re.sub(r"\s+", " ", name).strip()
            if name:
                vote[_OUTCOME_KEY[m.group("outcome").capitalize()]].append(name)
        totals = {}
        total_lines: dict[str, tuple[int, str | None, str, int]] = {}
        for key in _TOTAL_RE:
            t = _find_total(head, key)
            if t:
                totals[key] = t[0]
                total_lines[key] = t
        if {"jaa", "ei"} <= totals.keys():
            totals.setdefault("tyhja", 0)
            vote["totals"] = totals
        if section_label:
            vote["section"] = section_label

        labels = None
        evidence = None
        if h:
            labels = _header_labels(h.group("line"))
            evidence = re.sub(r"\s+", " ", h.group(0)).strip()
        elif all(total_lines.get(k) and total_lines[k][1] for k in ("jaa", "ei")):
            labels = (total_lines["jaa"][1], total_lines["ei"][1])
            # Both labelled totals, in the report's own order, without their counts.
            lines = sorted((total_lines["jaa"], total_lines["ei"]), key=lambda t: t[3])
            evidence = " / ".join(t[2] for t in lines)
        if labels:
            jaa_label, ei_label = labels
            jaa_kind = _side_kind(jaa_label)
            ei_kind = _side_kind(ei_label)
            procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
            winner = None
            if "totals" in vote and vote["totals"]["jaa"] != vote["totals"]["ei"]:
                winner = "jaa" if vote["totals"]["jaa"] > vote["totals"]["ei"] else "ei"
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
