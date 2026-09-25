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
_SCRIPT_STYLE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)


def to_text(page: str) -> str:
    """Strip a page to normalized visible text."""
    page = _SCRIPT_STYLE.sub(" ", page)
    text = html.unescape(_TAG.sub(" ", page))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _title(page: str) -> str:
    m = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
    return html.unescape(m.group(1)).strip() if m else ""


# --- encoding repair -------------------------------------------------------

# Pages that declare ISO-8859-1 were cached through chardet's `mac_roman` guess (see
# http.py `_pick_encoding`), which renders `Päätös` as `P‰‰tˆs`. Re-encoding with mac_roman
# recovers the original wire bytes, which then decode correctly as latin-1.
_DECLARES_LATIN1 = re.compile(r"charset=[\"']?\s*(?:iso-?8859-1|latin-?1)", re.I)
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

_BODY_RE = re.compile(r"page=meetings&id=(\d+)'>([^<]+)</a>", re.I)


def parse_bodies(page: str) -> list[dict]:
    seen: dict[str, str] = {}
    for bid, name in _BODY_RE.findall(page):
        name = html.unescape(name).strip()
        if bid not in seen:
            seen[bid] = name
    return [{"id": bid, "name": name} for bid, name in seen.items()]


# --- meetings list (meetings&id=B) ----------------------------------------

_MEETING_LINK_RE = re.compile(r"page=meeting&id=(\d+)'", re.I)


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

_ITEM_LINK_RE = re.compile(r"page=meetingitem&id=([\d-]+)'[^>]*>(.*?)</a>", re.S | re.I)
# "<Body> Pöytäkirja|Esityslista DD.MM.YYYY ..." — anything after the date (time, location,
# Tarkastettu, a ⁄ separator) varies and is ignored. An Esityslista is an agenda for an
# unheld meeting (no votes/decisions yet); a Pöytäkirja is the minutes.
_META_RE = re.compile(
    r"^(?P<body>.+?)\s+(?P<doctype>Pöytäkirja|Esityslista)\s+(?P<date>\d{2}\.\d{2}\.\d{4})",
)


def _iso_date(fi_date: str) -> str:
    d, m, y = fi_date.split(".")
    return f"{y}-{m}-{d}"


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


# --- votes (within a meeting item) ----------------------------------------

# Minutes use singular or plural forms depending on how many voted: "ääntä"/"ääni" for the
# count, "äänestivät" (many) / "äänesti" (one) for the name list, "tyhjää"/"tyhjä".
# Small bodies (hallitus ~13, lautakunta ~11) routinely produce 1-vote minorities.
_AANI = r"ään(?:tä|i)"
_VERB = r"äänesti(?:vät)?"
_TOTALS_RE = re.compile(
    rf"annettiin\s+(\d+)\s+JAA\s+{_AANI}"
    rf"(?:\s*,\s*|\s+ja\s+)(\d+)\s+EI\s+{_AANI}"
    rf"(?:(?:\s*,\s*|\s+ja\s+)(\d+)\s+tyhj(?:ää|ä)\s+{_AANI})?",
    re.I,
)
_NAMELIST_RE = re.compile(rf"JAA\s+{_VERB}\b", re.I)
_BOUNDARY_RE = re.compile(
    rf"JAA\s+{_VERB}\b|Äänestyksessä\s+annettiin|Päätöshistoria|\bPäätös\b|\bPoissa\b", re.I
)
_EI_RE = re.compile(rf"EI\s+{_VERB}\b", re.I)
_TYHJA_RE = re.compile(rf"Tyhj(?:ää|ä)\s+{_VERB}\b", re.I)


def _split_names(chunk: str) -> list[str]:
    """Split one outcome's voter list into names, tolerating older-minutes formatting:
    a "JAA äänestivät:" colon, per-voter parentheticals ("(suullisesti)", a correction note),
    a trailing "Poissa: …" absentee list, `;` separators, and narrative after the list-ending
    period. Names appear as "Sukunimi Etunimi" or "Etunimi Sukunimi"; the roster matches both."""
    chunk = re.sub(r"\([^)]*\)", " ", chunk)              # drop per-voter annotations
    chunk = re.split(r"\bPoissa\b", chunk, maxsplit=1)[0]  # drop absentee list
    chunk = re.split(r"\.\s", chunk, maxsplit=1)[0]        # drop narrative after the list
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
        if idx < len(totals):
            t = totals[idx]
            vote["totals"] = {
                "jaa": int(t.group(1)),
                "ei": int(t.group(2)),
                "tyhja": int(t.group(3)) if t.group(3) else 0,
            }
        votes.append(vote)
    return votes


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

    Where a label occurs more than once, `paatos` takes the last (matching the long-standing
    `_decision` behaviour, since the body's own decision follows its deliberation), attachment
    lists concatenate, and anything else takes the first.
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
        elif key == "paatos" or key not in sections:
            sections[key] = body
    return sections


def count_labels(text: str, key: str) -> int:
    """How many times `key`'s label opens a section — for flagging ambiguous items."""
    return sum(1 for m in _SECTION_RE.finditer(text) if SECTION_LABELS[m.group(1)] == key)


# --- meeting item (meetingitem&id=M-n) ------------------------------------

_DECISION_END_RE = re.compile(
    r"\b(?:Selostus|Valmistelijat?|Käsittely|Muutoksenhaku|Lisätiedot|Liitteet|Esittelijä|Jakelu)\b"
)


def _decision(text: str) -> str | None:
    """The body's own decision line: the last standalone `Päätös` block before the
    `Päätöshistoria` lineage, cut at the next section (Selostus, Valmistelijat, ...).
    (`Päätösehdotus` is not a standalone `Päätös` so it is not matched.)"""
    head = re.split(r"\bPäätöshistoria\b", text, maxsplit=1)[0]
    parts = re.split(r"\bPäätös\b", head)
    if len(parts) < 2:
        return None
    tail = _DECISION_END_RE.split(parts[-1], maxsplit=1)[0]
    return re.sub(r"\s+", " ", tail).strip()[:600] or None


# --- initiatives (valtuustoaloitteet) ------------------------------------

_ALOITE_REF = re.compile(r"aloit\w*\s+(\d+)\s*[/⁄]\s*(\d{4})", re.I)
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
_FILED = re.compile(r"jätt(?:i|ivät|äneet)\s+(?:(?:kunnan)?valtuuston|kokouksessa|seuraava)", re.I)


def _party_from_window(window: str) -> str | None:
    # Returns the first group keyword found, in list order. This is only unbiased while a
    # proposer window names at most one party — verified true for the whole Kirkkonummi record
    # (zero windows with ≥2 party keywords). A municipality with co-signed cross-party
    # initiatives would need a proximity-based tiebreak (nearest "valtuustoryhmä") instead.
    for code, pattern in _GROUP_PATTERNS:
        if re.search(pattern, window, re.I):
            return code
    return None


def parse_initiative(text: str, title: str) -> dict | None:
    """From an aloite item, extract the initiative reference, proposer text, and — where the
    minutes name a valtuustoryhmä or party — the proposing party. Returns None if the item
    isn't an initiative. `party` may be None (proposer given only by name → resolve via roster)."""
    ref_m = _ALOITE_REF.search(title or "")
    if not (ref_m or re.search(r"aloit", title or "", re.I)):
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


def parse_item(page: str) -> dict:
    page = repair_encoding(page)
    text = to_text(page)
    # Votes and decision belong to THIS body's handling, which precedes `Päätöshistoria`
    # (the lineage of earlier lautakunta/kunnanhallitus stages). Parsing the whole item
    # would pull sub-body roll calls — different membership and name order — into the
    # current meeting's votes.
    own = re.split(r"\bPäätöshistoria\b", text, maxsplit=1)[0]
    votes = parse_votes(own)
    decision = _decision(text)
    return {
        "title": _title(page),
        "decision": decision,
        "votes": votes,
        "text": text,
    }
