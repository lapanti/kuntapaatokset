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
"""

from __future__ import annotations

import re

from .roster import normalize

# Singular with one voter: "JAA-äänen antoi jäsen Pajuoja", "sai 1 JAA-äänen".
MARKER_RE = re.compile(r"JAA-äänen\s+antoi(?:vat)?\b", re.I)
_EI_MARK_RE = re.compile(r"\s*EI-äänen\s+antoi(?:vat)?\b", re.I)

_NUMBER_WORDS = {
    "yksi": 1, "kaksi": 2, "kolme": 3, "neljä": 4, "viisi": 5, "kuusi": 6, "seitsemän": 7,
    "kahdeksan": 8, "yhdeksän": 9, "kymmenen": 10, "yksitoista": 11, "kaksitoista": 12,
    "kolmetoista": 13, "neljätoista": 14, "viisitoista": 15,
}
_COUNT = r"(\d+|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) + r")"

# "Tyhjää äänestivät valtuutetut Alaviiri, …" names the voters; "tyhjää äänesti kaksi
# valtuutettua" only counts them and belongs to the tally sentence.
_TYHJA_MARK_RE = re.compile(rf"\s*Tyhjää\s+äänesti(?:vät)?\b(?!\s+{_COUNT}\b)", re.I)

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
    re.I,
)

# The order sentence. The JAA side is sometimes negated: "Niiden, jotka eivät kannattaneet
# toivomuksen hyväksymistä tuli äänestää "JAA"" — the negation is kept in the label, because
# dropping it inverts what JAA meant. Quotes vary (”JAA”, "JAA", an unclosed ”EI.).
_ORDER_RE = re.compile(
    # "…kannattivat, että jäsen Wickströmin ehdotus lisätään päätökseen, tuli äänestää…"
    r"[Nn]iiden,?\s+jotka\s+(?P<neg>eivät\s+)?kannat\w*,?\s+(?P<label>.{3,220}?)\s*,?\s*"
    r"tuli\s+äänestää\s*[\"”“]?\s*(?P<side>JAA|EI)\b[\"”“]?",
    re.S,
)
# "Suoritetussa äänestyksessä <a> sai 57 JAA-ääntä ja <b> (sai) 7 EI-ääntä." One tally misprints
# "sai EI-14 ääntä". A tally without the JAA/EI words ("sai 71 ääntä") is not read: mapping its
# counts to sides by label would be a guess.
_TALLY_RE = re.compile(
    r"Suoritetussa\s+äänestyksessä\s+(?P<a>.{3,220}?)\s+sai\s+(?P<jaa>\d+)\s+JAA-ään(?:tä|en)\s+ja\s+"
    r"(?P<b>.{3,220}?)\s+(?:sai\s+)?(?:EI-\s*(?P<ei1>\d+)\s+ään(?:tä|en)|(?P<ei2>\d+)\s+EI-ään(?:tä|en))",
    re.S,
)
_TYHJA_TOTAL_RE = re.compile(
    rf"Lisäksi\s+(?:annettiin\s+{_COUNT}\s+tyhj\w*\s+ään\w*|tyhjää\s+äänesti\s+{_COUNT}\s)",
    re.I,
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
    from .parse import _RATIONALE_RE, _side_kind  # shared markers; private there on purpose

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


# --- surname resolution ------------------------------------------------------------------

# Roles that cast a vote: chair, vice-chairs, members and deputies of a council or board.
# "vanhusneuvoston puheenjohtaja" and officials are not in the pool, so an official who shares
# a councillor's surname cannot make that surname ambiguous or resolve to the wrong person.
_VOTING_ROLE_RE = re.compile(r"^(?:\d+\.\s*)?(?:vara)?(?:puheenjohtaja|valtuutet+u|jäsen)$", re.I)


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
