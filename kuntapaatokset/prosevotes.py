"""Roll calls minuted as prose that name the voters by surname only.

Länsi-Uudenmaan aluevaltuusto minuted its roll calls this way from 2022 until its reports
moved to "Äänestystiedot" PDFs in 2026. One round reads:

    Niiden, jotka kannattivat aluehallituksen pohjaesitystä, tuli äänestää ”JAA”.
    Niiden, jotka kannattivat valtuutettu Ampujan muutosehdotusta, tuli äänestää ”EI”.
    Suoritetussa äänestyksessä aluehallituksen pohjaesitys sai 57 JAA-ääntä ja valtuutettu
    Ampujan muutosehdotus sai 7 EI-ääntä. Lisäksi annettiin 13 tyhjää ääntä.
    JAA-äänen antoivat puheenjohtaja Limnéll ja 3. varapuheenjohtaja Katainen sekä
    valtuutetut Ahjoniemi, … EI-äänen antoivat valtuutetut Ampuja, … Tyhjää äänestivät …

`parse.parse_votes` reads the "JAA äänestivät <full names>" layout and finds none of this, so
this module takes over whenever an item contains the "JAA-äänen antoivat" marker. It returns
the same vote and direction shapes. Two things differ from the other text layouts:

- **Surnames.** Every vote is marked `named_by: "surname"`. The names are role-stripped
  surnames as written; `resolve_surnames` turns them into full names against the meeting's own
  participant list (`parse.parse_participants`), never against the candidate roster, which
  holds hundreds of people from ten municipalities.
- **Directions by segment.** Each round's order sentences, tally and names sit between the
  previous round's names and its own. A round's direction comes only from the order sentences
  inside that segment, and only when there is exactly one JAA and one EI sentence. Anything
  else is left null rather than paired by position across rounds.

Kirkkonummi's committees use a second layout, a counted sentence with the voters in
parentheses ("äänet jakautuivat seuraavasti: 6 Jaa-ääntä (Lavanti, …)"). `parse_counted` reads
it; see the section of that name below.
"""

from __future__ import annotations

import re

from .roster import normalize

# Singular with one voter: "JAA-äänen antoi jäsen Pajuoja", "sai 1 JAA-äänen".
MARKER_RE = re.compile(r"JAA-äänen\s+antoi(?:vat)?\b", re.IGNORECASE)
_EI_MARK_RE = re.compile(r"\s*EI-äänen\s+antoi(?:vat)?\b", re.IGNORECASE)

_NUMBER_WORDS = {
    "yksi": 1, "kaksi": 2, "kolme": 3, "neljä": 4, "viisi": 5, "kuusi": 6, "seitsemän": 7,
    "kahdeksan": 8, "yhdeksän": 9, "kymmenen": 10, "yksitoista": 11, "kaksitoista": 12,
    "kolmetoista": 13, "neljätoista": 14, "viisitoista": 15,
}
_COUNT = r"(\d+|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) + r")"

# "Tyhjää äänestivät valtuutetut Alaviiri, …" names the voters; "tyhjää äänesti kaksi
# valtuutettua" only counts them and belongs to the tally sentence.
_TYHJA_MARK_RE = re.compile(rf"\s*Tyhjää\s+äänesti(?:vät)?\b(?!\s+{_COUNT}\b)", re.IGNORECASE)

# A list ends at a sentence end (period, then a capital: "… ja Valle. Koska …"), at the next
# list's marker, or at "Koska". "2. varapuheenjohtaja" and "1.varapuheenjohtaja" do not end it:
# the next letter is lower case.
# A first-name initial ("V. Laakso", "M. Laakso") is not a sentence end either.
_LIST_END_RE = re.compile(
    r"(?<![\s,][A-ZÅÄÖ])\.\s+(?=[A-ZÅÄÖ])|\.\s*$|\s+(?=EI-äänen\s+antoi)|\s+(?=[Tt]yhjää\s+äänest)|\s+(?=Koska\b)"
)

# Role words before a name: "puheenjohtaja", "1. varapuheenjohtaja", "1.varapuheejohtaja"
# (sic), "valtuutettu", "valtuutetut", "varavaltuutetut", "jäsen", "jäsenet".
_ROLE_RE = re.compile(
    r"^(?:\d+\.\s*)?(?:vara)?(?:puheen?johtaja|puheejohtaja|valtuutet+u|valtuutetut|jäsen|jäsenet)\b\s*",
    re.IGNORECASE,
)

# The order sentence. The JAA side is sometimes negated: "Niiden, jotka eivät kannattaneet
# toivomuksen hyväksymistä tuli äänestää "JAA"" — the negation is kept in the label, because
# dropping it inverts what JAA meant. Quotes vary (”JAA”, "JAA", an unclosed ”EI.).
_ORDER_RE = re.compile(
    # "…kannattivat, että jäsen Wickströmin ehdotus lisätään päätökseen, tuli äänestää…"
    r"[Nn]iiden,?\s+jotka\s+(?P<neg>eivät\s+)?kannat\w*,?\s+(?P<label>.{3,220}?)\s*,?\s*"
    r"tuli\s+äänestää\s*[\"”“]?\s*(?P<side>JAA|EI)\b[\"”“]?",
    re.DOTALL,
)
# "Suoritetussa äänestyksessä <a> sai 57 JAA-ääntä ja <b> (sai) 7 EI-ääntä." One tally misprints
# "sai EI-14 ääntä". A tally without the JAA/EI words ("sai 71 ääntä") is not read: mapping its
# counts to sides by label would be a guess.
_TALLY_RE = re.compile(
    r"Suoritetussa\s+äänestyksessä\s+(?P<a>.{3,220}?)\s+sai\s+(?P<jaa>\d+)\s+JAA-ään(?:tä|en)\s+ja\s+"
    r"(?P<b>.{3,220}?)\s+(?:sai\s+)?(?:EI-\s*(?P<ei1>\d+)\s+ään(?:tä|en)|(?P<ei2>\d+)\s+EI-ään(?:tä|en))",
    re.DOTALL,
)
_TYHJA_TOTAL_RE = re.compile(
    rf"Lisäksi\s+(?:annettiin\s+{_COUNT}\s+tyhj\w*\s+ään\w*|tyhjää\s+äänesti\s+{_COUNT}\s)",
    re.IGNORECASE,
)


def has_prose_votes(text: str | None) -> bool:
    return bool(text and MARKER_RE.search(text))


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBER_WORDS[word.lower()]


def _list_end(text: str, start: int) -> int:
    m = _LIST_END_RE.search(text, start)
    return m.start() if m else len(text)


def _parts(chunk: str) -> list[str]:
    """Role-stripped name parts, as written. "valtuutetut, Ampuja" leaves an empty role part,
    which is dropped; "Kajava Laitinen" (a missing comma) stays one part for the resolver."""
    out = []
    # A role word also starts a new part when the comma before it is missing:
    # "… Pelkonen, Rehn-Kivi jäsenet Hukari, …".
    # Not inside "1. varapuheenjohtaja", where the ordinal belongs to the role.
    role_start = r"(?<!\d\.)\s+(?=(?:\d+\.\s*)?(?:vara)?(?:puheenjohtaja|jäsen|jäsenet|valtuutet\w*)\b)"
    for part in re.split(rf",|\s+ja\s+|\s+sekä\s+|{role_start}", chunk):
        # "Frantsi -Lankia": a stray space at a hyphen.
        part = re.sub(r"\s*-\s*", "-", re.sub(r"\s+", " ", part)).strip(" .;:")
        while True:
            stripped = _ROLE_RE.sub("", part)
            if stripped == part:
                break
            part = stripped.strip()
        if part:
            out.append(part)
    return out


def _names_after(text: str, start: int) -> tuple[list[str], int]:
    end = _list_end(text, start)
    return _parts(text[start:end]), end


def _label(m: re.Match) -> str:
    label = re.sub(r"\s+", " ", m.group("label")).strip(" ,:.")
    return f"eivät kannattaneet {label}" if m.group("neg") else label


def _capitalised_stems(text: str) -> set[str]:
    return {w[:5].lower() for w in re.findall(r"\b[A-ZÅÄÖ][\wåäöé-]{2,}", text)}


def parse(own: str, kasittely: str | None = None) -> tuple[list[dict], list[dict | None]]:
    """`(votes, directions)` for every "JAA-äänen antoivat" round in `own`, in text order."""
    from .parse import (  # shared markers; private there on purpose
        _RATIONALE_RE,
        _side_kind,
    )

    votes: list[dict] = []
    directions: list[dict | None] = []
    floor = 0
    for marker in MARKER_RE.finditer(own):
        if marker.start() < floor:
            continue
        segment = own[floor:marker.start()]
        jaa, end = _names_after(own, marker.end())
        ei: list[str] = []
        tyhja: list[str] = []
        m_ei = _EI_MARK_RE.match(own, _skip_period(own, end))
        if m_ei:
            ei, end = _names_after(own, m_ei.end())
        m_ty = _TYHJA_MARK_RE.match(own, _skip_period(own, end))
        if m_ty:
            tyhja, end = _names_after(own, m_ty.end())
        floor = end

        vote: dict = {"jaa": jaa, "ei": ei, "tyhja": tyhja, "named_by": "surname"}
        tallies = list(_TALLY_RE.finditer(segment))
        tally = tallies[-1] if len(tallies) >= 1 else None
        if tally:
            totals = {"jaa": int(tally.group("jaa")), "ei": int(tally.group("ei1") or tally.group("ei2"))}
            t = _TYHJA_TOTAL_RE.search(segment, tally.end())
            totals["tyhja"] = _count(t.group(1) or t.group(2)) if t else 0
            vote["totals"] = totals
        votes.append(vote)
        directions.append(_direction(segment, tally, vote, _RATIONALE_RE, _side_kind))
    return votes, directions


def _skip_period(text: str, pos: int) -> int:
    m = re.match(r"\.?\s*", text[pos:])
    return pos + (m.end() if m else 0)


def _direction(segment, tally, vote, rationale_re, side_kind) -> dict | None:
    orders = list(_ORDER_RE.finditer(segment))
    jaa_orders = [m for m in orders if m.group("side") == "JAA"]
    ei_orders = [m for m in orders if m.group("side") == "EI"]
    if len(jaa_orders) != 1 or len(ei_orders) != 1:
        return None
    jo, eo = jaa_orders[0], ei_orders[0]
    if tally and tally.start() < max(jo.end(), eo.end()):
        return None  # the tally must follow the order it counts
    jaa_label, ei_label = _label(jo), _label(eo)
    # A negated side ("eivät kannattaneet X:n muutosehdotusta") is the rejection of X, not X:
    # its label matches X's markers, so `side_kind` would give it X's kind and invert the round.
    # It stays `other`; the label keeps the negation for a reader.
    jaa_kind = "other" if jo.group("neg") else side_kind(jaa_label)
    ei_kind = "other" if eo.group("neg") else side_kind(ei_label)
    procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
    rationale = None
    if procedural:
        r = rationale_re.search(segment[: min(jo.start(), eo.start())])
        rationale = re.sub(r"\s+", " ", r.group(0)).strip() if r else None
    kind = "substantive" if not procedural else ("procedural_substantive" if rationale else "procedural_plain")

    winner = None
    totals = vote.get("totals")
    if totals and totals["jaa"] != totals["ei"]:
        winner = "jaa" if totals["jaa"] > totals["ei"] else "ei"

    first, second = sorted((jo, eo), key=lambda m: m.start())
    evidence = re.sub(r"\s+", " ", f"{first.group(0)} … {second.group(0)}").strip()
    direction = {
        "jaa_label": jaa_label,
        "ei_label": ei_label,
        "jaa_kind": jaa_kind,
        "ei_kind": ei_kind,
        "kind": kind,
        "rationale": rationale,
        "winner": winner,
        "source": "parsed",
        "evidence": evidence,
    }
    if tally:
        tally_text = re.sub(r"\s+", " ", tally.group(0)).strip()
        direction["evidence"] = f"{evidence} — {tally_text}"
        # The tally names each side again. Where both name a person and the names differ
        # ("…Grönroosin muutosehdotusta…" vs "…Ampujan muutosehdotus sai 4 EI-ääntä"), the
        # minutes contradict themselves: the order is kept and the vote is flagged, not fixed.
        for label, said in ((jaa_label, tally.group("a")), (ei_label, tally.group("b"))):
            a, b = _capitalised_stems(label), _capitalised_stems(said)
            if a and b and not (a & b):
                direction["conflict"] = tally_text
                vote["suspect"] = True
    return direction


# --- counted roll calls (Kirkkonummi committees) -------------------------------------------
#
# Kirkkonummi's lautakunnat minute a roll call as one counted sentence that lists each side's
# voters in parentheses, usually by surname:
#
#     Puheenjohtaja päätti äänestyksen ja totesi, että äänet jakautuivat seuraavasti: 6 Jaa-ääntä
#     (Lavanti, Jeremejew, Björkqvist, Granström, Hedberg ja Salomaa ) ja 4 Ei-ääntä (Piili,
#     Oksanen, Kari ja Ekman) ja 1 Tyhjä-ääni (Utriainen), jolloin päätösehdotus voitti.
#
# Every part varies by clerk and year: "JAA-ääntä", "EI- ääntä", "2 kpl Jaa-ääniä", "Jaa-ääniä
# 2 kpl", bare "2 JAA (" and "JAA 1 (", "3 TYHJÄÄ (", the sides in any order, a side with no
# votes left out or written "ja 0 JAA-ääntä." without a list, a list after a colon instead of in
# parentheses ("4 JAA -ääntä : Sanni Jäppinen, …"), the names after the tally ("annettiin kaksi
# (2) ’JAA’ -ääntä … JAA: Lankinen Arttu, …"), a missing ")", and the document converter's stray
# spaces ("5 E I-ääntä", "0 TY HJÄ"). A pattern per side, run over the whole text, cannot tell a
# group from a restated tally or end a list that lost its ")", so a round is read whole, like
# `ktweb._INLINE_VOTE_RE` but in any side order: it starts at "jakautu…" or "annettiin" and runs
# over consecutive side groups.

_C_WORDS = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
_C_COUNT = rf"(?:(?P<n>\d+)|(?P<w>{_C_WORDS})(?:\s*\(\s*(?P<p>\d+)\s*\))?)"
_C_QUOTE = r"[’'\"”“]?"
# One stray space inside a side word: "E I", "TYHJ Ä", "TY HJÄ".
_C_SIDE = r"(?P<side>J\s?A\s?A|E\s?I|T\s?Y\s?H\s?J\s?Ä\s?Ä?|POISSA)"
_C_AANI = r"(?:\s*-\s*|\s+)ään\w*"
_C_END = r"(?![^\W\d_])"  # the side word ends here: "4 eivät" is no group
# "6 Jaa-ääntä", "2 kpl Jaa-ääniä", "kaksi (2) ’JAA’ -ääntä", "3 TYHJÄÄ", "2JAA-ääntä".
_COUNT_FIRST_RE = re.compile(
    rf"{_C_COUNT}\s*(?:kpl\s*)?{_C_QUOTE}{_C_SIDE}{_C_QUOTE}(?:{_C_AANI})?{_C_END}", re.IGNORECASE
)
# "Jaa-ääniä 2 kpl", "JAA 1", "EI 8".
_SIDE_FIRST_RE = re.compile(
    rf"{_C_QUOTE}{_C_SIDE}{_C_QUOTE}(?:{_C_AANI})?\s*{_C_COUNT}(?:\s*kpl)?{_C_END}", re.IGNORECASE
)
_ROUND_START_RE = re.compile(r"\b(?:jakautu\w*|annettiin)\b", re.IGNORECASE)
_C_SEP_RE = re.compile(r"\s*(?:[,;]\s*)?(?:(?:ja|sekä)\s+)?", re.IGNORECASE)
_C_PAREN_RE = re.compile(r"\s*\(")
_C_COLON_RE = re.compile(r"\s*:(?!\s*\d)\s*")
_C_JOLLOIN_RE = re.compile(r"\bjolloin\b")
# The names listed after the tally: "JAA: Lankinen Arttu, Piili Noora EI: Furu Pia, …".
_LISTING_RE = re.compile(r"\b(?P<side>JAA|EI|TYHJÄÄ|TYHJÄ|Tyhjää|Tyhjä|POISSA|Poissa)\s*:\s*")
# Where a list with no closing parenthesis ends: "jolloin", the chair's next sentence ("… Kim
# Liljequist Puheenjohtaja totesi"), or a period before a sentence ("Kelkka. Teemu teki" — not
# "S. Kelkka," or "P. Jäppinen", whose next word is a name).
_C_LIST_STOP_RE = re.compile(
    r"\bjolloin\b|\bPuheenjohtaja\b|\.\s+(?=[A-ZÅÄÖ][a-zåäö]+\s+[a-zåäö])|\.\s*$"
)
_C_KEY = {"j": "jaa", "e": "ei", "t": "tyhja", "p": "poissa"}
# A first-name initial, leading ("P. Jäppinen") or trailing ("Jäppinen P", the period stripped).
_INITIAL_FORM_RE = re.compile(r"^[A-ZÅÄÖ]\.|\s[A-ZÅÄÖ]\.?$")
# The minutes' own statement of a tied round's result: "jolloin puheenjohtajan muutosehdotus
# voitti", "totesi pohjaehdotuksen voittaneen".
_STATED_WINNER_RE = re.compile(r"(?P<won>[^.]{3,200}?)\s+(?:voitti|voittaneen)\b")


def _group_at(text: str, pos: int) -> re.Match | None:
    """The side group ("6 Jaa-ääntä", "JAA 1") starting at `pos`, which must start a word."""
    if pos > 0 and text[pos - 1].isalnum():
        return None
    return _COUNT_FIRST_RE.match(text, pos) or _SIDE_FIRST_RE.match(text, pos)


def _next_group(text: str, start: int, end: int) -> int | None:
    found = []
    for rx in (_COUNT_FIRST_RE, _SIDE_FIRST_RE):
        for m in rx.finditer(text, start, end):
            if m.start() == 0 or not text[m.start() - 1].isalnum():
                found.append(m.start())
                break
    return min(found) if found else None


def _group_count(m: re.Match) -> int:
    if m.group("n"):
        return int(m.group("n"))
    # "kaksi (2)": the digits, which the clerk wrote to remove doubt about the word.
    return int(m.group("p")) if m.group("p") else _NUMBER_WORDS[m.group("w").lower()]


def _list_stop(text: str, start: int, limit: int) -> int:
    """Where an unbracketed list ends: the next group, the next listing label, a stop word or
    sentence, or a section label ("… Virtanen Kari Päätös Sivistys- ja …")."""
    from .parse import _SECTION_RE

    ends = [limit]
    group = _next_group(text, start, limit)
    if group is not None:
        ends.append(group)
    for rx in (_LISTING_RE, _C_LIST_STOP_RE, _SECTION_RE):
        m = rx.search(text, start, limit)
        if m:
            ends.append(m.start())
    return min(ends)


def _paren_list(text: str, open_pos: int) -> tuple[str, int]:
    """`(content, end)` of the "(…)" list opening at `open_pos`. One nested level is part of
    the list ("P. Jäppinen(ei koneella), …"). A list whose ")" is missing ends where the next
    group or "jolloin" starts: "(Polkko, …, Dannbäck 4 EI- ääntä (Pekkarniemi, …)"."""
    limit = min(len(text), open_pos + 700)
    cut = _next_group(text, open_pos + 1, limit)
    jolloin = _C_JOLLOIN_RE.search(text, open_pos + 1, limit)
    if jolloin and (cut is None or jolloin.start() < cut):
        cut = jolloin.start()
    depth = 0
    for i in range(open_pos, limit):
        if cut is not None and i >= cut and depth == 1:
            break
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[open_pos + 1 : i], i + 1
    end = cut if cut is not None else _list_stop(text, open_pos + 1, limit)
    return text[open_pos + 1 : end], end


def _colon_list(text: str, start: int) -> tuple[str, int]:
    end = _list_stop(text, start, min(len(text), start + 700))
    return text[start:end], end


def _counted_names(chunk: str) -> list[str]:
    """Names as written, split with `_parts`. A per-voter note ("(ei koneella)") is dropped,
    and an initial split off by a comma ("Jäppinen, P.") rejoins its surname."""
    out: list[str] = []
    for part in _parts(re.sub(r"\([^()]*\)", " ", chunk)):
        part = re.sub(r"^(?:ja|sekä)\s+|\s+(?:ja|sekä)$", "", part).strip()  # "Kelkka ja, Salonen"
        if not part:
            continue
        if re.fullmatch(r"[A-ZÅÄÖ]", part) and out:
            out[-1] = f"{out[-1]} {part}"
            continue
        out.append(part)
    return out


def _read_round(text: str, pos: int) -> tuple[list[tuple], int] | None:
    """`(groups, end)` for the counted round whose marker ends at `pos`: each group is
    `(side, count, names or None)`. A few words may sit between the marker and the first group
    ("seuraavasti: äänestys:"), but no number or parenthesis."""
    first = None
    for i in range(pos, min(len(text), pos + 41)):
        first = _group_at(text, i)
        if first or text[i].isdigit() or text[i] in "()":
            break
    if not first:
        return None
    groups: list[tuple] = []
    m, end = first, first.end()
    while m:
        side = _C_KEY[re.sub(r"\s", "", m.group("side")).lower()[0]]
        if any(side == g[0] for g in groups):
            break  # a side named twice is the next round's
        names, end = None, m.end()
        paren = _C_PAREN_RE.match(text, m.end())
        colon = None if paren else _C_COLON_RE.match(text, m.end())
        if paren:
            chunk, end = _paren_list(text, paren.end() - 1)
            names = _counted_names(chunk)
        elif colon:
            chunk, end = _colon_list(text, colon.end())
            names = _counted_names(chunk)
        groups.append((side, _group_count(m), names))
        m = _group_at(text, _C_SEP_RE.match(text, end).end())
    return groups, end


def _listing(text: str, pos: int) -> tuple[dict[str, list[str]], int]:
    """The "JAA: … EI: …" names right after a tally that listed none, and where they end."""
    p = re.compile(r"\s*\.?\s*").match(text, pos).end()
    lists: dict[str, list[str]] = {}
    end = pos
    while (label := _LISTING_RE.match(text, p)):
        side = _C_KEY[label.group("side").lower()[0]]
        if side in lists:
            break
        chunk, end = _colon_list(text, label.end())
        lists[side] = _counted_names(chunk)
        p = re.compile(r"\s*").match(text, end).end()
    return lists, end


def _named_in_full(vote: dict) -> bool:
    """Every name has a first name ("Tommi Saranpää", "Lankinen Arttu"): the roster reads these
    as they are, and surname resolution would only fail on them."""
    names = [n for k in ("jaa", "ei", "tyhja") for n in vote[k]]
    return bool(names) and all(
        len(n.split()) >= 2 and not _INITIAL_FORM_RE.search(n) for n in names
    )


def parse_counted(own: str) -> tuple[list[dict], list[dict | None]]:
    """`(votes, directions)` for every counted round in `own` that names its voters.

    A tally that names nobody is not a roll call. Most are the chair restating the round just
    read ("koska äänestyksessä annettiin 5 JAA-ääntä ja 5 EI-ääntä, puheenjohtajan ääni
    ratkaisee"); they yield no vote but still bound the next round's text. `totals` holds each
    side's stated count, 0 for a side the minutes leave out, so `crawl`'s integrity guard flags
    a list that does not match its count. A round named by surname is `named_by: "surname"`
    and resolved by `resolve_surnames`; one that gives every first name is left to the roster.
    """
    rounds = []
    floor = 0
    for marker in _ROUND_START_RE.finditer(own):
        if marker.start() < floor:
            continue
        read = _read_round(own, marker.end())
        if not read:
            continue
        groups, end = read
        lists = {side: names for side, _, names in groups if names is not None}
        if not lists:
            lists, end = _listing(own, end)
        rounds.append((marker.start(), floor, end, groups, lists))
        floor = end

    named = [r for r in rounds if any(r[4].get(k) for k in ("jaa", "ei", "tyhja"))]
    votes: list[dict] = []
    directions: list[dict | None] = []
    for index, (start, floor, end, groups, lists) in enumerate(named):
        vote: dict = {k: lists.get(k, []) for k in ("jaa", "ei", "tyhja")}
        if not _named_in_full(vote):
            vote["named_by"] = "surname"
        totals = {"jaa": 0, "ei": 0, "tyhja": 0}
        for side, count, _ in groups:
            if side in totals:
                totals[side] = count
        vote["totals"] = totals
        # The restatement after a round is where the minutes say who won, so the winner is
        # read up to the next round that names voters, not the next tally.
        nxt = named[index + 1][0] if index + 1 < len(named) else len(own)
        votes.append(vote)
        directions.append(_counted_direction(own, floor, start, end, nxt, totals))
    return votes, directions


def _counted_direction(
    own: str, floor: int, start: int, end: int, nxt: int, totals: dict
) -> dict | None:
    """The round's direction from the one `parse._ORDER_RE` sentence between the previous round
    and this one, as in `cloudncvotes`. None, or two, leaves it null: an order is never borrowed
    from a neighbouring round. `start`/`end` bound the round, `nxt` is the next named round."""
    from .parse import _ORDER_RE, _RATIONALE_RE, _labels_match, _side_kind

    orders = list(_ORDER_RE.finditer(own, floor, start))
    if len(orders) != 1:
        return None
    order = orders[0]
    jaa_label = re.sub(r"\s+", " ", order.group("a")).strip(" ,:.")
    ei_label = re.sub(r"\s+", " ", order.group("b")).strip(" ,:.")
    jaa_kind, ei_kind = _side_kind(jaa_label), _side_kind(ei_label)
    procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
    rationale = None
    deliberation = _deliberation_start(own, order.start()) if procedural else None
    if deliberation is not None:
        # The reason stated in this round's own deliberation, never in selostus or päätösehdotus.
        r = _RATIONALE_RE.search(own, max(deliberation, floor), order.start())
        rationale = re.sub(r"\s+", " ", r.group(0)).strip() if r else None
    if not procedural:
        kind = "substantive"
    else:
        kind = "procedural_substantive" if rationale else "procedural_plain"

    sentence = _sentence_start(own, start, order.end())
    order_text = re.sub(r"\s+", " ", order.group(0)).strip()
    round_text = re.sub(r"\s+", " ", own[sentence:end]).strip()
    direction = {
        "jaa_label": jaa_label,
        "ei_label": ei_label,
        "jaa_kind": jaa_kind,
        "ei_kind": ei_kind,
        "kind": kind,
        "rationale": rationale,
        "winner": None,
        "source": "parsed",
        "evidence": f"{order_text} — {round_text}",
    }
    if totals["jaa"] != totals["ei"]:
        direction["winner"] = "jaa" if totals["jaa"] > totals["ei"] else "ei"
    elif totals["jaa"]:
        # A tie is decided by the chair's vote (kuntalaki 103 §). Where the minutes name the
        # winning side and it matches one label only, that is the winner; otherwise
        # `casting_vote` reads the chair's side once the names are resolved.
        stated = _stated_winner(own, end, min(nxt, end + 400))
        side = None
        if stated:
            in_jaa, in_ei = _labels_match(stated, jaa_label), _labels_match(stated, ei_label)
            if in_jaa != in_ei:
                side = "jaa" if in_jaa else "ei"
        direction["winner"] = side
        direction["winner_by"] = "minutes" if side else "casting_vote"
    return direction


def _deliberation_start(own: str, pos: int) -> int | None:
    """End of the Käsittely label when the text just before `pos` is the deliberation."""
    from .parse import _SECTION_RE, SECTION_LABELS

    last = None
    for m in _SECTION_RE.finditer(own, 0, pos):
        last = m
    return last.end() if last and SECTION_LABELS[last.group(1)] == "kasittely" else None


def _sentence_start(own: str, pos: int, lo: int) -> int:
    """Start of the sentence holding `pos`, not before `lo`: the evidence quotes the round
    from "Puheenjohtaja päätti äänestyksen ja totesi, että äänet jakautuivat …"."""
    stops = list(re.finditer(r"[.!?]\s+", own[lo:pos]))
    return lo + stops[-1].end() if stops else lo


def _stated_winner(own: str, start: int, stop: int) -> str | None:
    m = _STATED_WINNER_RE.search(own, start, stop)
    if not m:
        return None
    # The clause naming the winner: "…, puheenjohtajan ääni ratkaisee ja muutosehdotus (1)".
    clause = re.split(r"[,;:]|\b(?:jolloin|joten|ratkaisee|totesi)\b", m.group("won"))[-1]
    return clause.strip(" .") or None


def casting_vote(vote: dict, participants: list[tuple[str, str]] | None) -> None:
    """Settle a tied counted round whose minutes do not name the winner: the side the chair
    (`puheenjohtaja` in the meeting's Osallistujat) voted on wins, in place. Where the chair is
    not named exactly once, or not found on one side, the winner stays null."""
    direction = vote.get("direction") or {}
    if direction.get("winner_by") != "casting_vote" or direction.get("winner"):
        return
    chairs = [
        name for name, role in participants or []
        if any(r.strip().lower() == "puheenjohtaja" for r in role.split(","))
    ]
    sides = []
    if len(chairs) == 1:
        # Order-free: a resolved surname reads "Åström Kim", a full-name round "Kim Åström".
        chair = sorted(normalize(chairs[0]).split())
        sides = [
            side for side in ("jaa", "ei")
            if any(sorted(normalize(name).split()) == chair for name in vote.get(side) or [])
        ]
    if len(sides) == 1:
        direction["winner"] = sides[0]
    else:
        direction.pop("winner_by", None)


# --- surname resolution ------------------------------------------------------------------

# Roles that cast a vote: chair, vice-chairs, members and deputies of a council or board.
# "vanhusneuvoston puheenjohtaja" and officials are not in the pool, so an official who shares
# a councillor's surname cannot make that surname ambiguous or resolve to the wrong person.
# Vantaa numbers vice-chairs in Roman: "I varapuheenjohtaja".
_VOTING_ROLE_RE = re.compile(
    r"^(?:\d+\.\s*|I{1,3}\s+)?(?:vara)?(?:puheenjohtaja|valtuutet+u|jäsen)$", re.IGNORECASE
)


def voting_pool(participants: list[tuple[str, str]]) -> list[str]:
    pool = []
    for name, role in participants:
        if any(_VOTING_ROLE_RE.match(r.strip()) for r in role.split(",")):
            pool.append(name)
    return pool


def _index(pool: list[str]) -> tuple[dict[str, set[str]], dict[str, str]]:
    """{normalized surname: full names} and {normalized full name: full name}. A full name's
    surname is every leading run of its tokens but the last ("af Hällström Nina" gives
    "af hällström"), so a two-word surname resolves too."""
    by_surname: dict[str, set[str]] = {}
    by_full: dict[str, str] = {}
    for full in pool:
        n = normalize(full)
        by_full[n] = full
        tokens = n.split()
        for k in range(1, len(tokens)):
            by_surname.setdefault(" ".join(tokens[:k]), set()).add(full)
    return by_surname, by_full


def _resolve_part(part: str, by_surname, by_full) -> list[str] | None:
    """Full names for one written part, or None if it does not resolve uniquely."""
    # "V. Laakso", or trailing: "Jäppinen P." ("Jäppinen P" once `_parts` strips the period).
    initial = re.match(r"^([A-ZÅÄÖ])\.\s*(\S.*)$", part)
    trailing = None if initial else re.match(r"^(\S.*?)\s+([A-ZÅÄÖ])\.?$", part)
    if initial or trailing:
        # The surname's participants whose first name has that initial.
        if initial:
            letter, surname = initial.group(1).lower(), normalize(initial.group(2))
        else:
            letter, surname = trailing.group(2).lower(), normalize(trailing.group(1))
        hits = {
            full for full in by_surname.get(surname, set())
            if normalize(full)[len(surname):].strip().startswith(letter)
        }
        return [next(iter(hits))] if len(hits) == 1 else None
    n = normalize(part)
    if n in by_full:
        return [by_full[n]]
    hits = by_surname.get(n)
    if hits and len(hits) == 1:
        return [next(iter(hits))]
    if hits:
        return None  # ambiguous: two participants share the surname
    # A missing comma runs two surnames together: "Kajava Laitinen". Accept a split only when
    # every piece resolves uniquely.
    tokens = n.split()
    for cut in range(1, len(tokens)):
        left = _resolve_part(" ".join(tokens[:cut]), by_surname, by_full)
        right = _resolve_part(" ".join(tokens[cut:]), by_surname, by_full)
        if left and right:
            return left + right
    return None


def resolve_surnames(
    vote: dict,
    participants: list[tuple[str, str]] | None,
    term_participants=None,  # rows, or a zero-argument callable returning them
    aliases: dict[str, str] | None = None,
) -> None:
    """Replace the surnames of a `named_by: "surname"` vote with full names, in place.

    Resolves against the meeting's voting participants, and only a surname that is unique
    among them. Anything else stays as written and is listed in `unresolved`, so it counts as
    `tuntematon` downstream rather than being guessed. The written form is kept in
    `as_written`.

    Two narrow additions, each recorded on the vote:
    - `aliases` (config `surname_aliases`) corrects a misspelling in the minutes before lookup
      ("Thure-Toivainen" -> "Thure-Toivanen"), only for a written surname that matches nobody
      in the meeting's own list; the written form stays in `as_written`.
    - `term_participants` is the same body's voting participants across its meetings in this
      term. It is consulted only for a surname that matches *nobody* in the meeting's own list
      (a voter the Osallistujat table omits), only when unique there, and only for a person not
      already named in this vote. Such names are listed in `resolved_from_term`.
    """
    if vote.get("named_by") != "surname":
        return
    pool = voting_pool(participants or [])
    by_surname, by_full = _index(pool)
    term_index: list = []

    def term_lookup(part: str) -> list[str] | None:
        if not term_index:  # built on first use: most votes never need it
            rows = term_participants() if callable(term_participants) else term_participants
            term_index.append(_index(voting_pool(rows or [])))
        return _resolve_part(part, *term_index[0])
    aliases = {normalize(k): v for k, v in (aliases or {}).items()}
    as_written = {k: list(vote[k]) for k in ("jaa", "ei", "tyhja")}
    unresolved: list[str] = []
    from_term: list[str] = []
    for outcome in ("jaa", "ei", "tyhja"):
        written = as_written[outcome]
        # A shared surname written as often in one list as participants carry it ("Laakso"
        # twice, two Laaksos present) names all of them: each participant votes once.
        whole: dict[str, list[str]] = {}
        for part in set(written):
            hits = by_surname.get(normalize(part), set())
            if len(hits) > 1 and written.count(part) == len(hits):
                whole[part] = sorted(hits)
        out = []
        for part in written:
            if part in whole:
                if whole[part]:
                    out.append(whole[part].pop(0))
                continue
            # An alias corrects only a name the meeting's own list lacks: a written surname that
            # is a voter here stays that voter, even where it is someone else's misspelling.
            written_n = normalize(part)
            known = written_n in by_surname or written_n in by_full
            lookup = part if known else aliases.get(written_n, part)
            full = _resolve_part(lookup, by_surname, by_full) if pool else None
            # Only alongside the meeting's own list: with no list there is nothing to say who
            # attended, and a term-wide match would be a guess presented as a resolution.
            if not full and pool and normalize(lookup) not in by_surname:
                term = term_lookup(lookup)
                if term and len(term) == 1:
                    full = term
                    from_term.append((outcome, len(out), part, term[0]))
            if full:
                out.extend(full)
            else:
                out.append(part)
                unresolved.append(part)
        vote[outcome] = out
    # Never a second vote for one person: a term-resolved name that this vote already names
    # goes back to its written form.
    kept = []
    for outcome, index, part, name in from_term:
        if sum(vote[k].count(name) for k in ("jaa", "ei", "tyhja")) > 1:
            vote[outcome][index] = part
            unresolved.append(part)
        else:
            kept.append(name)
    vote["as_written"] = as_written
    vote["names_from"] = "osallistujat" if pool else None
    vote["unresolved"] = unresolved
    if kept:
        vote["resolved_from_term"] = kept
    else:
        vote.pop("resolved_from_term", None)
