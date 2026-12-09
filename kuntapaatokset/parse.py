"""HTML parsers for oncloudos Dynasty/CloudOS pages.

Stdlib only (`re` + `html`). The pages are stable server-rendered HTML; the data we need is
either simple anchor patterns (bodies, meetings, agenda items) or prose (roll-call votes),
both of which regex handles cleanly and without a parsing dependency.

Page types:
  - meeting_frames : list of decision-making bodies (toimielimet)
  - meetings&id=B  : list of a body's meetings
  - meeting&id=M   : one meeting's agenda/minutes, links to its items
  - meetingitem&id=M-n : one agenda item (pykälä) — proposal, decision, votes
"""

from __future__ import annotations

import html
import re

# --- helpers ---------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")
_SCRIPT_STYLE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)


def to_text(page: str) -> str:
    """Strip a page to normalized visible text."""
    page = _SCRIPT_STYLE.sub(" ", page)
    text = html.unescape(_TAG.sub(" ", page))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _title(page: str) -> str:
    m = re.search(r"<title>(.*?)</title>", page, re.DOTALL | re.IGNORECASE)
    return html.unescape(m.group(1)).strip() if m else ""


# --- encoding repair -------------------------------------------------------

# Pages that declare ISO-8859-1 were cached through chardet's `mac_roman` guess (see
# http.py `_pick_encoding`), which renders `Päätös` as `P‰‰tˆs`. Re-encoding with mac_roman
# recovers the original wire bytes, which then decode correctly as latin-1.
_DECLARES_LATIN1 = re.compile(r"charset=[\"']?\s*(?:iso-?8859-1|latin-?1)", re.IGNORECASE)
# A label that only appears once the text is decoded correctly. Used to confirm the repair
# actually helped rather than assuming it did.
_GOOD_LABEL = re.compile(r"Päätös|Käsittely|Esittelijä|Beslut|Behandling")


def repair_encoding(page: str) -> str:
    """Undo the historical mac_roman mis-decode on already-cached pages.

    Self-validating and idempotent: the repair is kept only when it introduces a canonical
    section label the original lacked. A page that is already correct (including one fetched
    after the http.py fix, which declares the same charset) therefore passes through
    untouched, and so does one where re-encoding would lose characters.
    """
    if not _DECLARES_LATIN1.search(page[:2048]) or _GOOD_LABEL.search(page):
        return page
    try:
        repaired = page.encode("mac_roman").decode("iso-8859-1")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return page
    return repaired if _GOOD_LABEL.search(repaired) else page


# --- bodies (meeting_frames) ----------------------------------------------

_BODY_RE = re.compile(r"page=meetings&id=(\d+)'>([^<]+)</a>", re.IGNORECASE)


def parse_bodies(page: str) -> list[dict]:
    seen: dict[str, str] = {}
    for bid, name in _BODY_RE.findall(page):
        name = html.unescape(name).strip()
        if bid not in seen:
            seen[bid] = name
    return [{"id": bid, "name": name} for bid, name in seen.items()]


# --- meetings list (meetings&id=B) ----------------------------------------

_MEETING_LINK_RE = re.compile(r"page=meeting&id=(\d+)'", re.IGNORECASE)


def parse_meetings_list(page: str) -> list[str]:
    seen: list[str] = []
    for mid in _MEETING_LINK_RE.findall(page):
        if mid not in seen:
            seen.append(mid)
    return seen


def parse_body_page(page: str) -> dict:
    """A body's meetings-list page: its name plus every meeting id (document order,
    newest first). The page lists all of the body's meetings across years — no pagination."""
    title = _title(page)
    body = title.split("|")[0].strip() or None
    return {"body": body, "meeting_ids": parse_meetings_list(page)}


# --- meeting (meeting&id=M) ------------------------------------------------

_ITEM_LINK_RE = re.compile(r"page=meetingitem&id=([\d-]+)'[^>]*>(.*?)</a>", re.DOTALL | re.IGNORECASE)
# "<Body> Pöytäkirja|Esityslista DD.MM.YYYY ..." — anything after the date (time, location,
# Tarkastettu, a ⁄ separator) varies and is ignored. An Esityslista is an agenda for an
# unheld meeting (no votes/decisions yet); a Pöytäkirja is the minutes. A supplementary
# agenda is titled "Esityslista (+ lisälista) 24.09.2026": the parenthetical sits between
# the doctype and the date, and is skipped so the meeting keeps its date.
_META_RE = re.compile(
    r"^(?P<body>.+?)\s+(?P<doctype>Pöytäkirja|Esityslista)(?:\s*\([^)]*\))?\s+"
    r"(?P<date>\d{2}\.\d{2}\.\d{4})",
)


def iso_date(fi_date: str) -> str:
    """`d.m.yyyy` or `dd.mm.yyyy` → `yyyy-mm-dd`. The one converter every engine and the crawl
    use, so a date read from a title compares equal to one read from a caption."""
    d, m, y = fi_date.split(".")
    return f"{y}-{int(m):02d}-{int(d):02d}"


_iso_date = iso_date


def parse_meeting(page: str) -> dict:
    page = repair_encoding(page)
    title = _title(page)
    meta = _META_RE.search(title)
    items = []
    for item_id, raw in _ITEM_LINK_RE.findall(page):
        text = re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", raw))).strip()
        if not text:
            continue
        ordinal = item_id.split("-")[-1]
        items.append({"id": item_id, "ordinal": ordinal, "title": text})
    return {
        "title": title,
        "body": meta.group("body").strip() if meta else None,
        "doctype": meta.group("doctype") if meta else None,
        "date": _iso_date(meta.group("date")) if meta else None,
        "items": items,
    }


# Located by its caption, which both page layouts share: `<table class='tbl participants'>` and
# the 2026 `<table class='data-part-table'>`.
_PARTICIPANTS_TABLE_RE = re.compile(
    r"<table[^>]*>\s*<caption[^>]*>\s*Osallistujat\s*</caption>.*?</table>", re.DOTALL
)
_PARTICIPANT_ROW_RE = re.compile(
    r"<tr class='trDat[^']*'>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>", re.DOTALL
)


def parse_participants(page: str) -> list[tuple[str, str]]:
    """`(name, role)` rows of a meeting page's Osallistujat table, names "Sukunimi Etunimi".

    Not stored in the meeting file: it is read when surname-only roll calls need resolving
    (`prosevotes.resolve_surnames`). A page without the table gives `[]`.
    """
    table = _PARTICIPANTS_TABLE_RE.search(repair_encoding(page))
    if not table:
        return []
    clean = lambda s: re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", s))).strip()
    return [(clean(n), clean(r)) for n, r in _PARTICIPANT_ROW_RE.findall(table.group(0))]


# --- votes (within a meeting item) ----------------------------------------

# Minutes use singular or plural forms depending on how many voted: "ääntä"/"ääni" for the
# count, "äänestivät" (many) / "äänesti" (one) for the name list, "tyhjää"/"tyhjä".
# Small bodies (hallitus ~13, lautakunta ~11) routinely produce 1-vote minorities.
_AANI = r"ään(?:tä|i)"
_VERB = r"äänesti(?:vät)?"
_TOTALS_RE = re.compile(
    # "annettiin yhteensä 50 ääntä (yksi poissa), 20 JAA ääntä …" states the sum first.
    rf"annettiin\s+(?:yhteensä\s+\d+\s+{_AANI}\s*(?:\([^)]*\))?\s*,?\s*)?"
    rf"(\d+)\s+JAA\s+{_AANI}"
    # The EI label is occasionally left out ("28 JAA ääntä ja 23 ääntä", 20221190-7). The
    # second count is then still the EI count by the sentence's fixed order; group 3 records
    # that the label was missing so the vote can say so.
    rf"(?:\s*,\s*|\s+ja\s+)(\d+)\s+(EI\s+)?{_AANI}"
    # "ja 3 tyhjää" without the count word is common in 2022 minutes.
    rf"(?:(?:\s*,\s*|\s+ja\s+)(\d+)\s+tyhj(?:ää|ä)(?:\s+{_AANI})?)?",
    re.IGNORECASE,
)
_NAMELIST_RE = re.compile(rf"JAA\s+{_VERB}\b", re.IGNORECASE)
_BOUNDARY_RE = re.compile(
    rf"JAA\s+{_VERB}\b|Äänestyksessä\s+annettiin|Päätöshistoria|\bPäätös\b|\bPoissa\b", re.IGNORECASE
)
_EI_RE = re.compile(rf"EI\s+{_VERB}\b", re.IGNORECASE)
_TYHJA_RE = re.compile(rf"Tyhj(?:ää|ä)\s+{_VERB}\b", re.IGNORECASE)


def _split_names(chunk: str) -> list[str]:
    """Split one outcome's voter list into names, tolerating older-minutes formatting:
    a "JAA äänestivät:" colon, per-voter parentheticals ("(suullisesti)", a correction note),
    a trailing "Poissa: …" absentee list, `;` separators, and narrative after the list-ending
    period. Names appear as "Sukunimi Etunimi" or "Etunimi Sukunimi"; the roster matches both."""
    chunk = re.sub(r"\([^)]*\)", " ", chunk)              # drop per-voter annotations
    chunk = re.split(r"\bPoissa\b", chunk, maxsplit=1)[0]  # drop absentee list
    # Drop narrative after the list-ending period, but not at a middle initial: "Pekka M.
    # Sinisalo" would otherwise end the list and drop every voter after him.
    chunk = re.split(r"(?<![\s,][A-ZÅÄÖ])\.\s", chunk, maxsplit=1)[0]
    names = []
    for part in re.split(r"[,;]|\s+ja\s+", chunk):
        name = re.sub(r"\s+", " ", part).strip(" :;,.\t")
        if name:
            names.append(name)
    return names


def parse_votes(text: str) -> list[dict]:
    """Extract roll-call votes (nimenhuutoäänestys) from an item's visible text.

    Each result has totals {jaa, ei, tyhja} and the named voter lists. Multiple votes per
    item are returned in document order. Items decided `yksimielisesti` yield no votes.
    """
    totals = list(_TOTALS_RE.finditer(text))
    namelists = list(_NAMELIST_RE.finditer(text))
    boundaries = [m.start() for m in _BOUNDARY_RE.finditer(text)]
    paired = _pair_totals(totals, namelists)

    votes: list[dict] = []
    for idx, nl in enumerate(namelists):
        start = nl.end()
        after = [b for b in boundaries if b > start]
        block = text[start : min(after) if after else len(text)]

        jaa_part, ei_part, tyhja_part = block, "", ""
        m_ei = _EI_RE.search(block)
        if m_ei:
            jaa_part = block[: m_ei.start()]
            rest = block[m_ei.end() :]
            m_ty = _TYHJA_RE.search(rest)
            if m_ty:
                ei_part, tyhja_part = rest[: m_ty.start()], rest[m_ty.end() :]
            else:
                ei_part = rest

        vote = {
            "jaa": _split_names(jaa_part),
            "ei": _split_names(ei_part),
            "tyhja": _split_names(tyhja_part),
        }
        t = paired[idx]
        if t is not None:
            vote["totals"] = {
                "jaa": int(t.group(1)),
                "ei": int(t.group(2)),
                "tyhja": int(t.group(4)) if t.group(4) else 0,
            }
            if not t.group(3):
                vote["totals_ei_unlabelled"] = True
        votes.append(vote)
    return votes


def _pair_totals(totals: list[re.Match], namelists: list[re.Match]) -> list[re.Match | None]:
    """The tally sentence that belongs to each name list, or None.

    A round's tally sits between the previous round's name list and its own. Pairing by index
    instead handed the council's tallies to a committee's rounds quoted earlier in the same item
    (20221238-5: four 12-voter rounds took the council's first four tallies, the last four council
    rounds got none). The index pairing is kept only where the counts are equal and the window
    finds nothing at all, i.e. a layout that puts the tally after its list."""
    out: list[re.Match | None] = []
    for idx, nl in enumerate(namelists):
        lo = namelists[idx - 1].end() if idx else 0
        inside = [t for t in totals if lo <= t.start() < nl.start()]
        out.append(inside[-1] if inside else None)
    if all(t is None for t in out) and len(totals) == len(namelists):
        return list(totals)
    return out


# --- item sections ---------------------------------------------------------

# Item pages are Word/Aspose exports: no headings, no per-section classes, only `-aw-tabstop`
# spacer spans. Sections are delimited by these labels and nothing else, so the set has to be
# closed — the flattened text holds 963 distinct label-shaped strings, and all but these are
# päätöshistoria stage headers, content lines and name+party lines.
#
# Kirkkonummi is bilingual, so every label has a Swedish spelling in the record (`Beslut` 208
# items, `Behandling` 137, `Redogörelse` 125). The `P‰‰tˆs` spellings are the mac_roman
# mojibake; `repair_encoding` normally removes them before we get here, and they are listed so
# that a page where the repair bails still sections.
SECTION_LABELS: dict[str, str] = {
    "Päätösehdotus": "paatosehdotus",
    "Beslutsförslag": "paatosehdotus",
    "P‰‰tˆsehdotus": "paatosehdotus",
    "Päätös": "paatos",
    "Beslut": "paatos",
    "P‰‰tˆs": "paatos",
    "Käsittely": "kasittely",
    "Behandling": "kasittely",
    "K‰sittely": "kasittely",
    "Selostus": "selostus",
    "Redogörelse": "selostus",
    "Valmistelijat": "valmistelija",
    "Valmistelija": "valmistelija",
    "Beredare": "valmistelija",
    "Esittelijä": "esittelija",
    "Föredragande": "esittelija",
    "Esittelij‰": "esittelija",
    "Liitteet": "liitteet",
    "Liite": "liitteet",
    "Oheismateriaali": "oheismateriaali",
    "Tiedoksi": "tiedoksi",
    "För kännedom": "tiedoksi",
    "Sovelletut oikeusohjeet": "oikeusohjeet",
    "Lisäselvitykset": "lisaselvitykset",
}

# Longest first so `Päätösehdotus` beats `Päätös` and `Liitteet` beats `Liite`. The trailing
# guard is the word boundary `\b` cannot express against Finnish agglutination: it is what stops
# `Päätös` matching inside `Päätöshistoria`, and the leading guard stops a label matching
# mid-word.
_SECTION_RE = re.compile(
    r"(?<![A-Za-zÅÄÖåäö])("
    + "|".join(re.escape(s) for s in sorted(SECTION_LABELS, key=len, reverse=True))
    + r")(?![a-zåäöA-ZÅÄÖ])"
)

# Sections that repeat and should be joined rather than resolved to one occurrence.
_CONCAT_SECTIONS = {"liitteet", "oheismateriaali"}

# Page furniture that trails the last section. Two layouts exist: most pages close the content
# with `<div class="footer">`, which `content_region` cuts, but some omit it and put the
# navigation block *after* the body instead — on those, scoping alone leaves the chrome
# attached to the final section. Cutting each segment here handles both, and is safe because
# the other layout's navigation sits before the first label and so is never inside a segment.
_CHROME_RE = re.compile(
    r"Navigointi\s+Edellinen asia|Muutoksenhakuohje|Kokousasia PDF-muodossa|Kokousasia \(pdf"
)


def content_region(page: str) -> str:
    """The page's own content, without the surrounding chrome.

    `<div class="data">` ... `<div class="footer">` brackets the item body. Slicing here is
    what removes the `Navigointi Edellinen asia | Seuraava asia`, `Muutoksenhakuohje (pdf ...)`
    and `©` fragments structurally, rather than by chasing terminators — those fragments are
    what contaminate 1220 of the 3813 stored decisions today.
    """
    start = page.find('class="data"')
    if start < 0:
        return page
    end = page.find('class="footer"', start)
    return page[start:end] if end > start else page[start:]


def parse_sections(text: str) -> dict[str, str]:
    """Split one item's own-body text into its labelled sections.

    `text` must already be the body's own handling — split off the `Päätöshistoria` lineage
    first, or the earlier lautakunta/kunnanhallitus stages overwrite the current body's
    sections with their own.

    Where a label occurs more than once the **last** occurrence wins, and attachment lists
    concatenate. Last-wins because a single item page can carry several handling stages inline —
    the lautakunta's, then the kunnanhallitus's, then this meeting's — without a
    `Päätöshistoria` heading to split on, and the body's own stage is the final one. 34 items
    have more than one `Käsittely` and 197 more than one `Päätös`; taking the first `Käsittely`
    attributed an earlier stage's deliberation, and therefore its proposals and its stated
    rationale, to this body's votes.
    """
    marks = [(m.start(), m.end(), SECTION_LABELS[m.group(1)]) for m in _SECTION_RE.finditer(text)]
    sections: dict[str, str] = {}
    for i, (_, label_end, key) in enumerate(marks):
        stop = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        body = _CHROME_RE.split(text[label_end:stop], maxsplit=1)[0]
        body = re.sub(r"\s+", " ", body).strip(" :. ")
        if not body:
            continue
        if key in _CONCAT_SECTIONS and key in sections:
            sections[key] = f"{sections[key]}\n{body}"
        else:
            sections[key] = body
    return sections


def count_labels(text: str, key: str) -> int:
    """How many times `key`'s label opens a section — for flagging ambiguous items."""
    return sum(1 for m in _SECTION_RE.finditer(text) if SECTION_LABELS[m.group(1)] == key)


# --- attachments -----------------------------------------------------------

# Attachments live in a captioned table. Two layouts exist: the newer one puts the number in a
# `prefix` span and the size in a `filesize` span, the older one puts the number in its own `td`
# and gives no size. Scoping to the captioned table covers both, and is what separates real
# attachments from the `Muutoksenhakuohje` / `Kokousasia` chrome PDFs — those are the same kind
# of `../kokous/*.PDF` link but sit outside the table, and every item has them.
# Hrefs are relative and resolved against the item URL by the caller. Binaries are never
# downloaded — permalink and title only.
_ATTACH_TABLE_RE = re.compile(
    r"<caption[^>]*>\s*(Liitteet|Liite|Oheismateriaali)\s*</caption>(.*?)</table>", re.DOTALL | re.IGNORECASE
)
_ATTACH_LINK_RE = re.compile(
    r"<a[^>]+href=['\"]([^'\"]*kokous/[^'\"]+)['\"][^>]*>(.*?)</a>"
    r"(?:\s*<br\s*/?>\s*<span class=['\"]filesize['\"]>\(([^)]*)\)</span>)?",
    re.DOTALL | re.IGNORECASE,
)
_PREFIX_SPAN_RE = re.compile(r"<span class=['\"]prefix['\"]>([^<]*)</span>", re.IGNORECASE)


def parse_attachments(page: str) -> list[dict]:
    """Attachment references (title, relative href, size) from the item's captioned tables."""
    out: list[dict] = []
    seen: set[str] = set()
    for caption, table in _ATTACH_TABLE_RE.findall(page):
        group = "oheismateriaali" if caption.lower().startswith("oheis") else "liite"
        for href, inner, size in _ATTACH_LINK_RE.findall(table):
            if href in seen:
                continue
            seen.add(href)
            prefix_m = _PREFIX_SPAN_RE.search(inner)
            title = _PREFIX_SPAN_RE.sub("", inner)
            out.append(
                {
                    "group": group,
                    "prefix": html.unescape(prefix_m.group(1)).strip() if prefix_m else None,
                    "title": re.sub(r"\s+", " ", html.unescape(_TAG.sub("", title))).strip()
                    or None,
                    "href": href,
                    "size": size.strip() or None,
                }
            )
    return out


# --- proposals made during handling ---------------------------------------

_NAME = r"[A-ZÅÄÖ][\wåäö-]+ [A-ZÅÄÖ][\wåäö-]+"

# What each proposal noun means, longest stem first. `muutos`/`vasta` are the same move — a
# counter-proposal against the pohjaehdotus — while the rest are procedural moves that still
# carry substance (a palautus valmisteluun names what should change before the item returns).
_PROPOSAL_KINDS = [
    ("poydallepanoehdotus", r"pöydällepano|pöydalle|pöydälle"),
    ("palautusehdotus", r"palautus"),
    ("evastysehdotus", r"evästys|evästyks"),
    ("jatkokasittelyehdotus", r"jatkok[aä]sittely"),
    ("vastaehdotus", r"muutos|vasta|lisäys"),
]

# An optional "<role> <Name>n kannattamana " between the verb and the proposal noun. Bounded
# and free of sentence punctuation so it cannot bridge two sentences.
_SECONDED = r"(?:[^.:;\n]{0,80}?\bkannattamana\s+)?"

# "…keskustelun aikana jäsen Ari Harinen on jättänyt seuraavan muutosehdotuksen: <text>"
_PROPOSAL_RE = re.compile(
    rf"(?:jäsen|valtuutettu|Valtuutettu)?\s*({_NAME})\s+"
    r"(?:on\s+|oli\s+)?(?:jättän\w+|tehnyt|teki|jätti|esitti|ehdotti)\s+"
    # Vantaa minutes the seconder inside the introduction: "teki valtuutettu Tuomelan
    # kannattamana seuraavan muutosesityksen". The run-up is skipped, never captured.
    rf"{_SECONDED}"
    r"(?:seuraava\w*\s+)?"
    r"(\w*(?:muutos|vasta|palautus|evästys|pöydällepano|jatkok[aä]sittely|lisäys)\w*)"
    r"\s*:?\s*(.{0,900}?)"
    # Stop at the next proposal's introduction as well as at the vote. Without this the capture
    # ran on through "Pekka Jäppinen teki seuraavan evästysehdotuksen: ..." and stored one
    # councillor's proposal inside another's record — an attribution error, not untidiness.
    rf"(?=\s*(?:Puheenjohtaja|Äänestyk|Äänestys|Ensimmäise|Päätös|$"
    rf"|(?:jäsen\s+|valtuutettu\s+|Valtuutettu\s+)?{_NAME}\s+"
    r"(?:on\s+|oli\s+)?(?:jättän\w+|tehnyt|teki|jätti|esitti|ehdotti)\s+"
    rf"{_SECONDED}"
    r"(?:seuraava\w*\s+)?\w*(?:muutos|vasta|palautus|evästys|pöydällepano|lisäys)))",
    re.DOTALL,
)

# "…ne, jotka kannattavat Jenny Mäkisen vastaehdotusta…" — the order sentence names the
# proposer in the genitive even where no introduction sentence was minuted. Gives a proposer
# without any text, which is still a sourced party position.
_PROPOSAL_GENITIVE_RE = re.compile(
    rf"({_NAME}?n|[A-ZÅÄÖ][\wåäö-]+n)\s+"
    r"(\w*(?:muutos|vasta|palautus|evästys|pöydällepano)\w*)"
)


def _proposal_kind(noun: str) -> str | None:
    for kind, pattern in _PROPOSAL_KINDS:
        if re.search(pattern, noun, re.IGNORECASE):
            return kind
    return None


def parse_proposals(kasittely: str | None) -> list[dict]:
    """Proposals made during the body's handling of an item.

    Best-effort and null-safe: the minutes are prose and the clerking varies, so a miss yields
    nothing rather than a guess. `text` is None where only the äänestysjärjestys named the
    proposer (genitive form) and no introduction sentence was minuted.

    Procedural moves are extracted on the same footing as substantive ones. A
    `palautus valmisteluun evästyksin` states what the majority wanted changed, which is a
    position, not a scheduling note.
    """
    if not kasittely:
        return []
    out: list[dict] = []
    seen: set[tuple[str | None, str]] = set()
    for name, noun, text in _PROPOSAL_RE.findall(kasittely):
        kind = _proposal_kind(noun)
        if not kind:
            continue
        body = re.sub(r"\s+", " ", text).strip(" :.")
        # The chair often lists several proposals in one sentence ("... on jättänyt
        # palautusehdotuksen ja jäsen X evästysehdotuksia seuraavasti: <first proposal>"), so
        # the capture can open with a connective naming somebody else. Cut to the colon that
        # introduces the proposals, or the text reads as though this proposer wrote that name.
        # Cut a leading run-up to the colon that actually introduces the proposal. The chair
        # often lists several at once ("... on jättänyt palautusehdotuksen ja jäsen X
        # evästysehdotuksia seuraavasti: <first>"), and sometimes the capture opens mid-sentence
        # on the tail of the previous proposal ("Ehdotusta kannatettiin yksimielisesti. Sanni
        # Jäppinen teki seuraavan evästysehdotuksen: <text>"). Take the last such colon.
        intro = None
        for candidate in re.finditer(
            r"\bseuraava\w*(?:\s+\w*(?:muutos|vasta|palautus|evästys|pöydällepano|lisäys)\w*)?"
            r"\s*:\s*",
            body,
        ):
            # Only a run-up, never a colon deep inside the proposal itself: cutting at the last
            # colon anywhere would throw away the proposal and keep its closing remark.
            if candidate.start() <= 150:
                intro = candidate
        if intro:
            body = body[intro.end() :].strip(" :.")
        body = body or None
        key = (name, kind)
        if key in seen:
            continue
        seen.add(key)
        out.append({"proposer": name, "kind": kind, "text": body, "source": "introduction"})
    for genitive, noun in _PROPOSAL_GENITIVE_RE.findall(kasittely):
        kind = _proposal_kind(noun)
        if not kind:
            continue
        # Stored as the minutes wrote it, genitive and all. Reversing the inflection needs the
        # roster to say which candidate form is a real person, so that belongs to the caller.
        name = genitive
        if (name, kind) in seen:
            continue
        seen.add((name, kind))
        # `source: "order"` marks a name read out of the genitive in the voting-order sentence.
        # It is a morphological guess ("Asian palauttamista" looks identical to a surname), so
        # the caller must confirm it against the roster and drop it if it resolves to nobody.
        out.append({"proposer": name, "kind": kind, "text": None, "source": "order"})
    return out


# --- vote direction (äänestysjärjestys) -----------------------------------

# What JAA and EI *mean* is fixed per vote by the äänestysjärjestys, which the chair states and
# the minutes record verbatim. Without it a raw JAA is not "in favour" of anything, so this is
# the one thing that makes a directional reading of a roll call sourceable rather than guessed.
#
# The sentence is formulaic: "ne, jotka kannattavat <A> äänestävät JAA, ja ne, jotka kannattavat
# <B> äänestävät EI". The record's real variation has to be tolerated: both "ne jotka" and
# "ne, jotka", several support verbs, and the typo "äänestätävät" — hence `[aä]{2}nest\w+`
# rather than a literal. Note the minutes never use the word "äänestysesitys"; the phrase is
# "Puheenjohtaja ehdotti ... Äänestysjärjestys hyväksyttiin."
# `kannatta\w*` rather than a list of exact forms: the minutes contain "ne jotka kannattava
# Edla Niemen vastaehdotusta" (missing the final t) three separate times, and requiring the
# correct conjugation silently dropped those roll calls into the unresolved bucket.
_SUPPORT = r"(?:kannatta\w*|hyväksyv\w*|puolta\w*)"
# The minutes come out of a document converter that sometimes splits a word with a stray space
# ("ne, jot ka kannattavat", "ä änestävät"), so the two fixed words tolerate internal whitespace.
_JOTKA = r"jot\s*ka"
_AANESTAA = r"[aä]\s*[aä]\s*nest\w*"
# Kirkkonummi and Espoo write "ne, jotka"; Vantaa writes "he, jotka".
_NE = r"(?:ne|he),?"
_ORDER_RE = re.compile(
    rf"{_NE}\s+{_JOTKA}\s+{_SUPPORT}\s+(?P<a>.{{3,170}}?)\s*,?\s*{_AANESTAA}\s+JAA\b"
    rf".{{0,80}}?{_NE}\s+{_JOTKA}\s+{_SUPPORT}\s+(?P<b>.{{3,170}}?)\s*,?\s*{_AANESTAA}\s+EI\b",
    re.IGNORECASE | re.DOTALL,
)

# Only an explicit marker may normalize a side. Anything else stays "other" — never inferred.
_BASE_PROPOSAL_RE = re.compile(
    r"pohjaehdot|pohjaesit|päätösehdot|esittelijän ehdot|hallituksen ehdot|kaupunginjohtajan ehdot"
    # Vantaa's orders name the base as "kaupunginjohtajan esitystä" / "kaupunginhallituksen
    # esitystä" / "kaupunginhallituksen pohjaesitystä".
    r"|esittelijän esit|hallituksen esit|kaupunginjohtajan esit"
    # Espoo's äänestyslista header abbreviates the base proposal to "Kh" (kaupunginhallituksen
    # ehdotus, in valtuusto) or "Pohja" (in hallitus).
    r"|\bkh\b|\bpohja\b",
    re.IGNORECASE,
)
_PROCEDURAL_SIDE_RE = re.compile(r"jatkok[aä]sittely|pöydä|pöydel|palaut", re.IGNORECASE)
_COUNTER_SIDE_RE = re.compile(
    r"vastaehdot|vastaesity|muutosehdot|muutosesity|lisäys|hylkäy", re.IGNORECASE
)
# An evästys vote accepts or rejects an instruction to the preparers: procedural in form,
# substantive in content, which is why it gets a side kind of its own rather than "other".
_EVASTYS_SIDE_RE = re.compile(r"evästy", re.IGNORECASE)

# "Pohjaehdotus sai enemmän ääniä ja voitti." — states the outcome in the minutes' own words.
_WINNER_RE = re.compile(r"([^.]{3,120}?)\s+sai\s+enemmän\s+ääniä\s+ja\s+voitti", re.IGNORECASE)

# "Äänestyksessä annettiin 41 JAA ääntä ja 10 EI ääntä." The tally sentence follows its own
# order sentence, and `parse_votes` built each vote's `totals` from that same sentence — which
# makes the tally a content-based join key between an order and the vote it governs.
# Vantaa's hallitus tallies name the voters in between: "annettiin 13 jaa-ääntä (Karinen, …
# ja Tuomainen) ja 2 ei-ääntä" — one parenthesised run is skipped before the EI count.
# The converter also drops the hyphen ("14 eiääntä"). `ä` is a word character, so a plain `\b`
# after EI fails there; the count word is allowed to run straight on into "ääntä".
_COUNT_END = r"(?:\b|(?=ääntä|äänt))"
_TALLY_RE = re.compile(
    rf"annettiin\s+(\d+)\s*JAA{_COUNT_END}[^()\d]{{0,40}}?(?:\([^)]*\)[^()\d]{{0,20}}?)?"
    rf"(\d+)\s*EI{_COUNT_END}",
    re.IGNORECASE | re.DOTALL,
)

# "Vastaehdotuksen kaikkia kohtia ei hyväksytty yksimielisesti, joten puheenjohtaja ilmoitti
# että jokaisesta kohdasta on äänestettävä erikseen." — the chair states one voting order and
# then applies it to each point of a multi-part counter-proposal in turn. The order genuinely
# governs every round; it is simply minuted once.
_EACH_POINT_RE = re.compile(
    r"[^.]*(?:[aä]{2}nestett[aä]v[aä]\s+erikseen|[aä]{2}nestet[aä]{2}n\s+erikseen"
    r"|jokaisesta\s+kohdasta|kustakin\s+kohdasta|kohdittain)[^.]*\.",
    re.IGNORECASE,
)

# A procedural move's stated reason. `palautus valmisteluun evästyksin` is the dominant form,
# and its evästykset are what the majority wanted changed — substance, expressed procedurally.
_RATIONALE_RE = re.compile(
    r"[^.]*(?:evästy\w*|palaut\w*|valmisteluun|lisäselvity\w*|pöydäll\w*|pöydä\w*\s+pano\w*)"
    r"[^.]*\.",
    re.IGNORECASE,
)


def _side_kind(label: str) -> str:
    if _BASE_PROPOSAL_RE.search(label):
        return "pohjaehdotus"
    if _PROCEDURAL_SIDE_RE.search(label):
        return "jatkokasittely"
    if _EVASTYS_SIDE_RE.search(label):
        return "evastys"
    if _COUNTER_SIDE_RE.search(label):
        return "vastaehdotus"
    return "other"


def _tallies_by_order(orders: list[re.Match], own_text: str) -> dict[int, tuple[int, int]]:
    """The (JAA, EI) tally stated just after each order sentence, where one is readable.

    The search stops at the next order sentence. An order whose own tally is unreadable must
    stay unmatched; reaching past the next order would hand it that round's tally, and with it
    the next round's vote (Vantaa 2375663: Viilo's order took Karhu's 54–13)."""
    out: dict[int, tuple[int, int]] = {}
    for index, m in enumerate(orders):
        end = m.end() + 900
        if index + 1 < len(orders):
            end = min(end, orders[index + 1].start())
        t = _TALLY_RE.search(own_text, m.end(), end)
        if t:
            out[index] = (int(t.group(1)), int(t.group(2)))
    return out


def parse_directions(
    own_text: str | None, votes: list[dict], kasittely: str | None = None
) -> list[dict | None]:
    """Resolve what JAA and EI meant, per vote, from the stated äänestysjärjestys.

    `own_text` is the item's whole own-body text, not just its `kasittely`: older minutes
    record the roll call and its voting order under `Päätös` instead, and scanning only
    `kasittely` misses 14 of the 100 vote-bearing items for that reason. It must still be the
    body's own handling, with the `Päätöshistoria` lineage split off, or an earlier stage's
    order sentence is attributed to this body's vote.

    Returns one entry per vote, `None` where the order could not be read. Multi-round ballots
    state an order per round, so the result is positional: the i-th order sentence belongs to
    the i-th vote.

    An order is matched to its vote by the **tally sentence** that follows it ("Äänestyksessä
    annettiin 41 JAA ääntä ja 10 EI ääntä"), because `parse_votes` built that vote's `totals`
    from the same sentence. That makes the join content-verified rather than positional, so a
    multi-round item resolves every round whose order was minuted and leaves only the orderless
    ones null. Positional alignment is used only when the counts are equal and no tally-based
    match contradicts it.

    Ambiguity always resolves to `None`: two rounds sharing a tally, or an order whose tally
    matches no vote, are refused rather than guessed. Attaching one round's meaning to another
    round's tally is the misattribution this whole field exists to prevent.
    """
    votes = list(votes or [])
    if not own_text or not votes:
        return [None] * len(votes)
    orders = list(_ORDER_RE.finditer(own_text))
    if not orders:
        return [None] * len(votes)

    # (JAA, EI) per vote, from the stated totals where present, else from the named lists.
    vote_keys: list[tuple[int, int]] = []
    for v in votes:
        totals = v.get("totals") or {}
        if "jaa" in totals and "ei" in totals:
            vote_keys.append((totals["jaa"], totals["ei"]))
        else:
            vote_keys.append((len(v.get("jaa") or []), len(v.get("ei") or [])))

    # Join each order to a vote through its own tally sentence. Only JAA and EI are compared:
    # the tyhjä total gets rewritten from the name lists by the crawl's integrity guard, and
    # some tallies say "1 oli poissa" instead.
    # Walk both sequences forward together. The minutes are sequential and `parse_votes` read the
    # votes out of the same prose, so order i cannot govern a vote that appears before the vote
    # order i-1 governs. Requiring the tally to match *and* the position to advance makes the
    # pairing unique even in a twelve-round budget vote where several rounds share a 5-8 split —
    # matching on the numbers alone is ambiguous there, and refusing outright loses the lot.
    order_tallies = _tallies_by_order(orders, own_text)
    order_to_vote: dict[int, int] = {}
    cursor = 0
    for order_index in range(len(orders)):
        key = order_tallies.get(order_index)
        if key is None:
            continue  # unreadable tally: leave the cursor where it is and try the next order
        match = next((i for i in range(cursor, len(vote_keys)) if vote_keys[i] == key), None)
        if match is None:
            continue
        order_to_vote[order_index] = match
        cursor = match + 1

    # Positional fallback, for items whose tally sentences are phrased unparseably. Allowed only
    # when the counts line up exactly and every tally-verified match already sits at its own
    # index — otherwise the join is the only thing trusted.
    if len(orders) == len(votes) and all(
        vote_index == order_index for order_index, vote_index in order_to_vote.items()
    ):
        order_to_vote = {i: i for i in range(len(votes))}
        # An order whose tally was readable but named different numbers than the vote at its
        # index does not belong to that vote, whatever the counts say. Drop it: the positional
        # fallback exists for orders with no readable tally, not to override one that disagrees.
        for order_index, tally in order_tallies.items():
            if tally != vote_keys[order_index]:
                order_to_vote.pop(order_index, None)

    # One order minuted for several rounds: allowed only when the minutes say so outright, and
    # only when there is exactly one order to attribute, so there is no question which applies.
    each_point = _EACH_POINT_RE.search(own_text) if len(orders) == 1 else None
    if each_point and len(votes) > 1:
        order_to_vote = {0: 0}

    out: list[dict | None] = [None] * len(votes)
    for oi, m in enumerate(orders):
        if oi not in order_to_vote:
            continue
        jaa_label = re.sub(r"\s+", " ", m.group("a")).strip(" ,:.")
        ei_label = re.sub(r"\s+", " ", m.group("b")).strip(" ,:.")
        jaa_kind = _side_kind(jaa_label)
        ei_kind = _side_kind(ei_label)

        # Procedural in form: the vote is about how or when to handle the item, or about an
        # instruction to the preparers, rather than about the decision itself.
        procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
        rationale = None
        if procedural:
            # Only from the deliberation's own prose. Searching the whole own-body text would
            # lift a sentence out of selostus — officer-written background — and store it as
            # though the meeting had stated it as its reason.
            r = _RATIONALE_RE.search(kasittely) if kasittely else None
            rationale = re.sub(r"\s+", " ", r.group(0)).strip() if r else None
        if not procedural:
            kind = "substantive"
        elif rationale:
            kind = "procedural_substantive"
        else:
            kind = "procedural_plain"

        winner = None
        w = _WINNER_RE.search(own_text, m.end())
        if w:
            won = re.sub(r"\s+", " ", w.group(1)).strip(" ,:.")
            # Only call it when the winning label clearly matches one side and not the other.
            in_jaa = _labels_match(won, jaa_label)
            in_ei = _labels_match(won, ei_label)
            if in_jaa != in_ei:
                winner = "jaa" if in_jaa else "ei"

        evidence = re.sub(r"\s+", " ", m.group(0)).strip()
        if oi in order_tallies:
            # Carry the tally the pairing was checked against, so a reader can verify it.
            jaa, ei = order_tallies[oi]
            evidence = f"{evidence} — annettiin {jaa} JAA ja {ei} EI ääntä."
        out[order_to_vote[oi]] = {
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

    if each_point and out[0]:
        # The single stated order applies to every round. Each round is a separate point of the
        # same counter-proposal, so `applies_to` records that the order was minuted once and the
        # marker sentence is quoted, keeping the shared provenance visible.
        marker = re.sub(r"\s+", " ", each_point.group(0)).strip()
        # The copied rounds cite the order sentence and the marker, never round 1's tally —
        # that tally belongs to round 1 alone.
        order_text = re.sub(r"\s+", " ", orders[0].group(0)).strip()
        for index in range(len(votes)):
            if out[index] is None:
                out[index] = {
                    **out[0],
                    "winner": None,
                    "applies_to": "all_rounds",
                    "evidence": f"{order_text} — {marker}",
                }
        out[0] = {**out[0], "applies_to": "all_rounds"}
    return out


def _labels_match(a: str, b: str) -> bool:
    """Whether two side labels name the same thing, comparing significant word stems."""
    aw = {w[:6].lower() for w in re.findall(r"\w{4,}", a)}
    bw = {w[:6].lower() for w in re.findall(r"\w{4,}", b)}
    return bool(aw & bw)


# --- meeting item (meetingitem&id=M-n) ------------------------------------

_HISTORY_SPLIT_RE = re.compile(r"\bPäätöshistoria\b|\bBeslutshistoria\b")


# --- initiatives (valtuustoaloitteet) ------------------------------------

_ALOITE_REF = re.compile(r"aloit\w*\s+(\d+)\s*[/⁄]\s*(\d{4})", re.IGNORECASE)
# Ordered so more specific patterns win; matched against the proposer window.
_GROUP_PATTERNS = [
    ("vihr", r"Vihre"),
    ("rkp", r"\bRKP\b|Svenska|Ruotsalai"),
    ("vas", r"Vasemmist"),
    ("ps", r"Perussuomalais|\bPS\b"),
    ("sdp", r"\bSDP\b|Sosiaalidemokra"),
    ("kok", r"Kokoomu"),
    ("kesk", r"Keskusta"),
    ("kd", r"Kristillisdemokra|\bKD\b"),
    ("prok", r"Pro Kirkkonumm|Pro Yhteinen|\bProK\b|Pro yl"),
    ("liik", r"Liike Nyt|\bLIIK\b"),
]
_NAME = r"[A-ZÅÄÖ][\wåäö-]+ [A-ZÅÄÖ][\wåäö-]+"
_PROPOSER_NAME = re.compile(rf"(?:Valtuutettu|Kunnanvaltuutettu|/)\s*({_NAME})|({_NAME})\s*$")
_FILED = re.compile(r"jätt(?:i|ivät|äneet)\s+(?:(?:kunnan)?valtuuston|kokouksessa|seuraava)", re.IGNORECASE)


def _party_from_window(window: str) -> str | None:
    # Returns the first group keyword found, in list order. This is only unbiased while a
    # proposer window names at most one party — verified true for the whole Kirkkonummi record
    # (zero windows with ≥2 party keywords). A municipality with co-signed cross-party
    # initiatives would need a proximity-based tiebreak (nearest "valtuustoryhmä") instead.
    for code, pattern in _GROUP_PATTERNS:
        if re.search(pattern, window, re.IGNORECASE):
            return code
    return None


def parse_initiative(text: str, title: str) -> dict | None:
    """From an aloite item, extract the initiative reference, proposer text, and — where the
    minutes name a valtuustoryhmä or party — the proposing party. Returns None if the item
    isn't an initiative. `party` may be None (proposer given only by name → resolve via roster)."""
    ref_m = _ALOITE_REF.search(title or "")
    if not (ref_m or re.search(r"aloit", title or "", re.IGNORECASE)):
        return None
    ref = f"{ref_m.group(1)}/{ref_m.group(2)}" if ref_m else None

    # Proposer window: the clause just before "… jätti … kokouksessa", else after "Selostus".
    m = _FILED.search(text)
    if m:
        window = text[max(0, m.start() - 110):m.start()]
    else:
        s = re.search(r"\bSelostus\b", text)
        window = text[s.end():s.end() + 130] if s else ""
    # Drop a leading diaarinumero / "§ N" / date-origin prefix so the proposer sits at the end.
    window = re.sub(r".*(?:§\s*\d+|\d{3,}\s*/[\d.]+/\d{4})\s*", "", window).strip()
    if not window:
        return {"ref": ref, "proposer": None, "party": None, "name": None}

    party = _party_from_window(window)
    name_m = _PROPOSER_NAME.search(window)
    name = (name_m.group(1) or name_m.group(2)) if name_m else None
    if name:
        name = re.sub(r"^(?:Valtuutettu|Kunnanvaltuutettu)\s+", "", name).strip()
    return {"ref": ref, "proposer": window[-90:].strip(), "party": party, "name": name}


# --- dissents (eriävä mielipide) ------------------------------------------

# A dissent is a signed, directional statement — the filer is on record against the decision —
# which makes it the same class of evidence as an initiative, and unlike a vote it needs no
# äänestysjärjestys to interpret.
_DISSENT_CLAUSE = r"(?:jätti|jättivät|jättänyt)\s+(?:päätöksestä\s+)?eriäv\w+\s+mielipite\w+"
_DISSENT_RE = re.compile(rf"([^.]{{0,220}}?)\s*{_DISSENT_CLAUSE}", re.IGNORECASE)
# The clause alone, as a prefilter. `_DISSENT_RE` tries its lazy 220-char window at every
# position, so a long text costs ~220 steps per character even when it holds no dissent; a
# KTweb item is a whole PDF. Every `_DISSENT_RE` match ends in a clause match, so a text the
# clause does not match has no dissent, and skipping it changes no result.
_DISSENT_CLAUSE_RE = re.compile(_DISSENT_CLAUSE, re.IGNORECASE)


# Role words that precede a filer's name. A two-capitalised-words match would otherwise swallow
# the role and the given name as one person — "Valtuutetut Saara Huhmarniemi" was recorded as a
# filer called "Valtuutetut Saara", losing the actual councillor.
_ROLE_WORDS = (
    "Valtuutettu",
    "Valtuutetut",
    "Kunnanvaltuutettu",
    "Jäsen",
    "Jäsenet",
    "Puheenjohtaja",
    "Varapuheenjohtaja",
    "Lisäksi",
)
_ROLE_PREFIX_RE = re.compile(rf"\b(?:{'|'.join(_ROLE_WORDS)})\s+")


def _filer_names(window: str) -> list[str]:
    """Personal names in a dissent clause, with leading role words stripped."""
    return re.findall(_NAME, _ROLE_PREFIX_RE.sub("", window))


def parse_dissents(text: str | None) -> list[dict]:
    """Who filed an eriävä mielipide, from the clause naming them.

    Returns the names found and every party keyword present, as a list — the minutes often name
    several filers from different groups in one sentence ("... Lavanti (vihreät), Miisa Jeremejew
    (vihreät) ... sekä Eero Lankia (keskusta) jättivät ..."), so collapsing that to a single
    party would misattribute. Names and parties are deliberately not paired: the window does not
    reliably say which name carries which label.
    """
    out = []
    if not text or not _DISSENT_CLAUSE_RE.search(text):
        return out
    for m in _DISSENT_RE.finditer(text):
        window = re.sub(r"\s+", " ", m.group(1)).strip()
        if not window:
            continue
        parties = [code for code, pattern in _GROUP_PATTERNS if re.search(pattern, window, re.IGNORECASE)]
        out.append(
            {
                "window": window[-200:],
                "names": _filer_names(window),
                "parties": parties,
            }
        )
    return out


# A stage header inside the item: "Kirkkonummen Vesi-liikelaitoksen johtokunta 19.10.2022 § 44",
# then the page's non-breaking spacer. A reference in prose ("… korvaa 6.10.2021 § 48
# hyväksytyn", "poistettu virheen korjaamiseksi 19.10.2022 § 42.") runs on into text instead.
_STAGE_HEADER_RE = re.compile(
    r"(?<=\xa0)\s*(?P<body>[A-ZÅÄÖ][^\xa0\n§]{2,80}?)\s+(?P<date>\d{1,2}\.\d{1,2}\.\d{4})\s*§\s*\d+(?=\s*\xa0)"
)


def _own_stage_start(own: str, meeting_date: str | None) -> int:
    """Where this meeting's own handling begins. A body that handled an item twice (the first
    decision withdrawn for correction, then decided again) prints both stages before any
    `Päätöshistoria`: "… johtokunta 21.09.2022 § 34 …" then "… johtokunta 19.10.2022 § 44 …".
    The own stage then starts at the last header dated like the meeting, and only when an
    earlier-dated header **of the same body** precedes it. Another body's stage before it (the
    hallitus' stage on a valtuusto item) is the item's preparation and stays; a single-stage
    page is read whole, as before."""
    if not meeting_date:
        return 0
    headers = list(_STAGE_HEADER_RE.finditer(own))
    dates = [iso_date(h.group("date")) for h in headers]
    own_index = max((i for i, d in enumerate(dates) if d == meeting_date), default=None)
    if not own_index:
        return 0
    body = re.sub(r"\W+", "", headers[own_index].group("body")).lower()
    if not any(
        dates[i] < meeting_date and re.sub(r"\W+", "", headers[i].group("body")).lower() == body
        for i in range(own_index)
    ):
        return 0
    return headers[own_index].start()


def parse_item(page: str, meeting_date: str | None = None) -> dict:
    repaired = repair_encoding(page)
    text = to_text(repaired)
    # Votes, decision and sections belong to THIS body's handling, which precedes
    # `Päätöshistoria` (the lineage of earlier lautakunta/kunnanhallitus stages). Parsing the
    # whole item would pull sub-body roll calls — different membership and name order — into
    # the current meeting's votes, and overwrite this body's sections with an earlier stage's.
    own = _HISTORY_SPLIT_RE.split(to_text(content_region(repaired)), maxsplit=1)[0]
    own = own[_own_stage_start(own, meeting_date):]
    sections = parse_sections(own)
    from . import prosevotes  # imports this module's markers; deferred to avoid a cycle

    votes = parse_votes(own)
    directions = parse_directions(own, votes, sections.get("kasittely"))
    if prosevotes.has_prose_votes(own):
        # "JAA-äänen antoivat <surnames>" (Länsi-Uusimaa): its own layout and order sentences.
        # Both parsers run, so a full-name round in the same item is kept rather than dropped.
        # Their markers do not overlap ("JAA äänestivät" vs "JAA-äänen antoivat", "ne, jotka" vs
        # "Niiden, jotka"), so neither reads the other's rounds. Prose rounds come first; each
        # list keeps its own directions aligned.
        prose_votes, prose_directions = prosevotes.parse(own, sections.get("kasittely"))
        votes, directions = prose_votes + votes, prose_directions + directions
    if not votes:
        # Kirkkonummi's committees: "äänet jakautuivat seuraavasti: 6 Jaa-ääntä (Lavanti, …)".
        # Read only where no layout above found a round, so a council item that quotes a
        # committee's round (20221238-5) keeps its own roll calls and gains none. Appended,
        # like every list here, so each round keeps the index of its direction.
        counted_votes, counted_directions = prosevotes.parse_counted(own)
        votes, directions = votes + counted_votes, directions + counted_directions
    return {
        "title": _title(repaired),
        # The body's own decision. Previously reconstructed by splitting on the last standalone
        # `Päätös` and truncating at 600 chars, which cut 290 decisions short and left page
        # chrome on 1220 of them; it is simply the `paatos` section.
        "decision": sections.get("paatos"),
        "sections": sections,
        "votes": votes,
        "directions": directions,
        "proposals": parse_proposals(sections.get("kasittely")),
        "attachments": parse_attachments(repaired),
        "lang": "sv" if _is_swedish(sections, own) else "fi",
        "text_encoding": "repaired" if repaired != page else "ok",
        "paatos_labels": count_labels(own, "paatos"),
        "text": text,
    }


_SV_MARKERS = re.compile(r"\bBeslut\b|\bBeslutsförslag\b|\bBehandling\b|\bRedogörelse\b")


def _is_swedish(sections: dict, own: str) -> bool:
    """Whether the item was minuted in Swedish, by which label set matched."""
    return bool(sections) and bool(_SV_MARKERS.search(own)) and "Päätös" not in own
