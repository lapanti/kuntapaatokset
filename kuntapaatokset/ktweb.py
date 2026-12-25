"""KTweb (Triplan) engine: Vantaa's `paatokset.vantaa.fi`.

KTweb is a different product from Dynasty/CloudOS, so the URLs and page layouts here are its
own, but the output is the same meeting JSON `crawl` writes for every engine. The portal, as
probed in October 2026:

    B = https://<host>/ktwebbin/dbisa.dll/ktwebscr
    B/pk_tek_tweb.htm                       bodies: the `kirjaamo` <select>
    B/pk_kokl_tweb.htm?kirjaamo=<id>&pvm1=d.m.yyyy&pvm2=d.m.yyyy&oper=where
                                            a body's minutes (pöytäkirjat) in a date window;
                                            without a window the list comes back empty
    B/pk_asil_tweb.htm?bid=<meeting>        the agenda: § / title / attachment count per item
    B/pk_attn_tweb.htm?id=<item>            the item's attachments
    https://<host>/ktwebscr/fileshow?doctype=3&docid=<item>[&version=N]
                                            the item document itself — a PDF, or HTML when the
                                            agenda offers an accessible version (the same URL
                                            under `dbisa.dll` answers "File type error")

Only minutes are crawled (`pk_*`); the agendas of unheld meetings (`epj_*`) are not.

An item document is one PDF per agenda item: title, diary number, the background text, then
one block per handling stage, each opened by a header such as `Kaupunginhallitus 24.8.2026 § 6`
and closed with `_____`. Inside a stage the labels are `<Role> esitys:`, `Käsittely:`,
`Päätös:`, `Liitteet`, `Muutoksenhakuohje:`, `Lisätiedot:`. The meeting's own stage is the last
block whose header date is the meeting date; everything before the first header is the
selostus. Roll calls are minuted two ways: the hallitus writes the voters inline by surname
("annettiin 13 jaa-ääntä (Karinen, Tammi, … ja Tuomainen) ja 2 ei-ääntä (Roininen, Niikko)"),
the valtuusto writes the counts only — and both attach an "Äänestysraportti" PDF with every
voter's full name and party (`votepdf._parse_vote_report`). The report is therefore the roll
call of record here, and `parse_item` says so with `prefer_attachment_votes`; the inline
surnames are kept only when no report is attached.
"""

from __future__ import annotations

import html
import re
import subprocess
import sys
from datetime import date
from urllib.parse import urlencode

import requests

from . import parse as dynasty
from .config import Municipality
from .http import prefix_key
from .votepdf import pdf_text

# --- URLs ---------------------------------------------------------------------------------


def script_url(muni: Municipality, script: str, **params: str) -> str:
    query = f"?{urlencode(params)}" if params else ""
    return f"{muni.base_url}/{script}{query}"


def file_url(muni: Municipality, docid: str, version: str | None = None) -> str:
    """Permalink of an item document or attachment. Host-root path, see the module docstring."""
    suffix = f"&version={version}" if version else ""
    return f"https://{muni.host}/ktwebscr/fileshow?doctype=3&docid={docid}{suffix}"


def _fi_date(iso: str) -> str:
    y, m, d = iso.split("-")
    return f"{int(d)}.{int(m)}.{y}"


def meetings_url(muni: Municipality, body_id: str, since: str, until: str) -> str:
    """The body's minutes between two ISO dates (inclusive)."""
    return script_url(
        muni, "pk_kokl_tweb.htm",
        kirjaamo=body_id, pvm1=_fi_date(since), pvm2=_fi_date(until), oper="where",
    )


# --- bodies (pk_tek_tweb.htm) -----------------------------------------------------------

_SELECT_RE = re.compile(r'<select[^>]+name="kirjaamo"[^>]*>(.*?)</select>', re.DOTALL | re.IGNORECASE)
_OPTION_RE = re.compile(r'<option[^>]*value="(\d+)"[^>]*>(.*?)</option>', re.DOTALL | re.IGNORECASE)


def parse_bodies(page: str) -> list[dict]:
    m = _SELECT_RE.search(page)
    if not m:
        return []
    seen: dict[str, str] = {}
    for bid, name in _OPTION_RE.findall(m.group(1)):
        name = re.sub(r"\s+", " ", html.unescape(name)).strip()
        if bid not in seen and name:
            seen[bid] = name
    return [{"id": bid, "name": name} for bid, name in seen.items()]


# --- meetings list (pk_kokl_tweb.htm) ---------------------------------------------------

_MEETING_ROW_RE = re.compile(
    r'<tr class="data\d">\s*<td class="data"\s*>(?P<body>.*?)</td>\s*'
    r'<td class="data"\s*><a\s+href="[^"]*pk_asil_tweb\.htm\?bid=(?P<bid>\d+)"[^>]*>(?P<when>.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)


def parse_body_page(page: str) -> dict:
    """The body's name and its meeting ids, newest first as the portal lists them."""
    body = None
    ids: list[str] = []
    for m in _MEETING_ROW_RE.finditer(page):
        if body is None:
            # "Kaupunginvaltuusto: Kaupunginvaltuusto" — Toimielin: Kokous.
            body = html.unescape(m.group("body")).split(":")[0].strip() or None
        if m.group("bid") not in ids:
            ids.append(m.group("bid"))
    return {"body": body, "meeting_ids": ids}


# --- meeting agenda (pk_asil_tweb.htm) --------------------------------------------------

_CAPTION_RE = re.compile(
    r"Kokouksen tiedot:\s*(?P<body>.+?),\s*(?P<doctype>Pöytäkirja|Esityslista)\s+"
    r"(?P<date>\d{1,2}\.\d{1,2}\.\d{4})",
    re.DOTALL,
)
_ITEM_ROW_RE = re.compile(
    r'<tr class="data\d">\s*<td class="data"\s*>(?P<ordinal>.*?)</td>\s*'
    r'<td class="data"\s*><a\s+href="[^"]*fileshow\?doctype=3&(?:amp;)?docid=(?P<docid>\d+)[^"]*"[^>]*>'
    r'(?P<title>.*?)</a>(?P<rest>.*?)</td>\s*<td class="data"\s*>(?P<attn>.*?)</td>',
    re.DOTALL | re.IGNORECASE,
)
_ATTN_LINK_RE = re.compile(r"pk_attn_tweb\.htm\?id=(\d+)", re.IGNORECASE)


_iso_date = dynasty.iso_date


def _dedupe_body(name: str) -> str:
    """"Kaupunginvaltuusto Kaupunginvaltuusto" → "Kaupunginvaltuusto": the caption prints
    Toimielin and Kokous back to back, and the meeting is normally named after its body.
    "Kaupunginvaltuusto Kaupunginvaltuusto TS" (the budget session) is the same body with a
    suffixed meeting name, so the body is the repeated prefix and the suffix is dropped."""
    words = name.split()
    for n in range(len(words) // 2, 0, -1):
        if words[:n] == words[n : 2 * n]:
            return " ".join(words[:n])
    # The committees name the meeting in the genitive and number it: "Tarkastuslautakunta
    # Tarkastuslautakunnan kokous 7/2022 22.4.2022", "Vantaan Suun terveydenhuollon
    # liikelaitoksen johtokunta Suun terveydenhuollon …". The meeting name starts again with
    # the stem of one of the body's first two words.
    stems = [(k, w[:5].lower()) for k, w in enumerate(words[:2]) if len(w) >= 4]
    for n in range(1, len(words)):
        if any(n > k and words[n][:5].lower() == stem for k, stem in stems):
            return " ".join(words[:n])
    return name


def parse_meeting(muni: Municipality, page: str) -> dict:
    page = html.unescape(page)
    meta = _CAPTION_RE.search(page)
    items = []
    for m in _ITEM_ROW_RE.finditer(page):
        ordinal = dynasty.to_text(m.group("ordinal")).strip()
        if not ordinal:
            continue  # kansilehti, muutoksenhakuohjeet: not agenda items
        item = {
            "id": m.group("docid"),
            "ordinal": ordinal,
            "title": re.sub(r"\s+", " ", dynasty.to_text(m.group("title"))).strip(),
        }
        attn = _ATTN_LINK_RE.search(m.group("attn"))
        if attn:
            item["attachments_url"] = script_url(muni, "pk_attn_tweb.htm", id=attn.group(1))
        items.append(item)
    body = re.sub(r"\s+", " ", meta.group("body")).strip() if meta else None
    return {
        "title": re.sub(r"\s+", " ", meta.group(0)).strip() if meta else None,
        "body": _dedupe_body(body) if body else None,
        "doctype": meta.group("doctype") if meta else None,
        "date": _iso_date(meta.group("date")) if meta else None,
        "items": items,
    }


# --- attachments (pk_attn_tweb.htm) -----------------------------------------------------

_ATTACHMENT_RE = re.compile(
    r'<a\s+href="[^"]*fileshow\?doctype=3&(?:amp;)?docid=(\d+)(?:&(?:amp;)?version=(\d+))?"[^>]*>(.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)


def parse_attachments(muni: Municipality, page: str) -> list[dict]:
    out = []
    for docid, version, title in _ATTACHMENT_RE.findall(page):
        out.append({
            "group": "liitteet",
            "prefix": None,
            "title": re.sub(r"\s+", " ", dynasty.to_text(html.unescape(title))).strip(),
            "href": file_url(muni, docid, version or None),
            "size": None,
        })
    return out


# --- item document ----------------------------------------------------------------------


def item_text(data: bytes) -> str:
    """Plain text of an item document, PDF or HTML, normalised for the text parsers."""
    if data[:5] == b"%PDF-":
        text = pdf_text(data)
    else:
        m = re.search(rb"""charset=["']?\s*([A-Za-z0-9_-]+)""", data[:2048], re.IGNORECASE)
        encoding = m.group(1).decode("ascii", "ignore") if m else "utf-8"
        text = dynasty.to_text(data.decode(encoding, errors="replace"))
    text = text.replace("\f", "\n")
    # `pdftotext` keeps the justified layout's soft hyphens: "takauk-\nsen" is one word. Only
    # a lower-case letter before the hyphen is a syllable break; "ICT-\ntaidot", "EU-\nmaat"
    # are real hyphens in compounds and keep them.
    text = re.sub(r"(?<=[a-zåäö])-\n[ \t]*(?=[a-zåäö])", "", text)
    text = re.sub(r"(?<=[A-ZÅÄÖ0-9])-\n[ \t]*(?=[a-zåäö])", "-", text)
    return text


# One block per handling stage. The header is the body and the meeting that handled the item:
# "Kaupunginhallitus 24.8.2026 § 6", "Kaupunginvaltuusto 21.9.2026 § 5". A prose line can end
# the same way ("… on ollut kaupunginhallituksen päätöksen 26.1.2026 § 16"), so a header also
# has to be followed by a section label — `_stage_headers` checks that.
# The § is missing where the stage was minuted before its number was set: "Kaupunginvaltuusto
# 25.8.2025" (3207540), so it is optional; `_stage_headers` still requires a section label next
# or a paragraph of its own. The PDF text can also lose the § glyph alone: "Kaupunginvaltuusto
# 16.12.2024 30" (3056371).
_STAGE_RE = re.compile(
    r"^[ \t]*(?P<body>[A-ZÅÄÖ][^\n§]{2,80}?)[ \t]+(?P<date>\d{1,2}\.\d{1,2}\.\d{4})(?:[ \t]+§?[ \t]*(?P<n>\d+))?[ \t]*$",
    re.MULTILINE,
)

# Section labels at the start of a line, either alone on it or followed by a colon. The
# `<Role> esitys:` form is Vantaa's päätösehdotus ("Kaupunginjohtajan esitys:",
# "Kaupunginhallituksen esitys:"); the colon is required there so a sentence that happens to
# open with "esitys" is not a label. Swedish for the Swedish-language bodies.
_LABELS: list[tuple[str, str | None]] = [
    # "Kaupunginjohtajan esitys", "Kaupunkiympäristön toimialan apulaiskaupunginjohtajan
    # esitys:" — one to five words of role, colon optional when the label is alone on its line.
    (r"[A-ZÅÄÖ][\wåäö.-]+(?: [\wåäö.-]+){0,4} esitys:?", "paatosehdotus"),
    (r"[A-ZÅÄÖ][\wåäö.-]+(?: [\wåäö.-]+){0,4} förslag:?", "paatosehdotus"),
    (r"Käsittely:?", "kasittely"),
    (r"Behandling:?", "kasittely"),
    (r"Päätös:?", "paatos"),
    (r"Beslut:?", "paatos"),
    (r"Liitteet:?", "liitteet"),
    (r"Liite:?", "liitteet"),
    (r"Bilagor:?", "liitteet"),
    (r"Oheismateriaali:?", "oheismateriaali"),
    (r"Tiedoksi:?", "tiedoksi"),
    (r"Täytäntöönpano:?", "taytantoonpano"),
    (r"Esittelijä:?", "esittelija"),
    (r"Valmistelijat?:?", "valmistelija"),
    (r"Muutoksenhakuohje:?", None),
    (r"Lisätiedot:?", None),
]
_LABEL_RE = re.compile(
    r"^[ \t]*(?P<label>" + "|".join(f"(?:{p})" for p, _ in _LABELS) + r")(?=[ \t]*$|[ \t]*:|:)",
    re.MULTILINE,
)
_LABEL_KEYS = [(re.compile(rf"^{p}$"), key) for p, key in _LABELS]
_SV_LABELS = {"Behandling", "Beslut", "Bilagor", "förslag"}


def _label_key(label: str) -> str | None:
    for rx, key in _LABEL_KEYS:
        if rx.match(label):
            return key
    return None


def _at_paragraph_start(text: str, pos: int) -> bool:
    """Whether `pos` opens a paragraph: block start, or only whitespace with a blank line
    since the previous text. Wrapped prose never has that; a label always does."""
    before = text[:pos]
    return not before.strip() or bool(re.search(r"\n[ \t]*\n[ \t]*$", before))


def _labels(block: str) -> list[re.Match]:
    """Section labels in `block`. The `<Role> esitys:` form is also prose ("… valtuutettu
    Kasosen esitys: …" can wrap onto a line start), so it counts only at a paragraph start."""
    out = []
    for m in _LABEL_RE.finditer(block):
        key = _label_key(m.group("label"))
        if key == "paatosehdotus" and not _at_paragraph_start(block, m.start()):
            continue
        out.append(m)
    return out


def _sections(block: str) -> tuple[dict[str, str], int, bool]:
    """`(sections, paatos label count, swedish)` for one stage's text. Last label wins, as in
    `parse.parse_sections`; attachment lists concatenate."""
    marks = [(m.start(), m.end(), m.group("label")) for m in _labels(block)]
    sections: dict[str, str] = {}
    paatos_labels = 0
    swedish = False
    for i, (_, end, label) in enumerate(marks):
        key = _label_key(label)
        if any(sv in label for sv in _SV_LABELS):
            swedish = True
        if key == "paatos":
            paatos_labels += 1
        stop = marks[i + 1][0] if i + 1 < len(marks) else len(block)
        body = re.sub(r"\s+", " ", block[end:stop]).strip(" :.")
        if not key or not body:
            continue
        if key in ("liitteet", "oheismateriaali") and key in sections:
            sections[key] = f"{sections[key]}\n{body}"
        else:
            sections[key] = body
    return sections, paatos_labels, swedish


# "Äänestyksessä annettiin 13 jaa-ääntä (Karinen, Tammi, … ja Tuomainen) ja 2 ei-ääntä
# (Roininen, Niikko)." / "annettiin 53 jaa-ääntä, 12 ei-ääntä ja yksi tyhjä-ääni".
_NUMBER_WORDS = {
    "yksi": 1, "kaksi": 2, "kolme": 3, "neljä": 4, "viisi": 5,
    "kuusi": 6, "seitsemän": 7, "kahdeksan": 8, "yhdeksän": 9, "kymmenen": 10,
}
_COUNT = r"(\d+|yksi|kaksi|kolme|neljä|viisi|kuusi|seitsemän|kahdeksan|yhdeksän|kymmenen)"
# "jaa-ääntä", "jaa ääntä", "ei -ääntä", "eiääntä": the clerks space and hyphenate freely. A
# voter list normally closes with ")"; one the clerk left open ("(Hartikainen, Karhu. Puheen-
# johtaja totesi …") ends at the sentence's full stop instead of the next parenthesis.
# A closed list wins, so an initial inside it ("Laakso V. Rahkala") does not end it.
_VOTERS = r"(?:\s*\(((?:[^()]*(?=\)))|(?:[^)]*?(?=\.\s+[A-ZÅÄÖ])))[).])?"
_INLINE_VOTE_RE = re.compile(
    rf"annettiin\s+{_COUNT}\s+jaa\s*-?\s*ään\w*{_VOTERS}"
    rf"(?:\s*,\s*|\s+ja\s+){_COUNT}\s+ei\s*-?\s*ään\w*{_VOTERS}"
    rf"(?:(?:\s*,\s*|\s+ja\s+){_COUNT}\s+tyhj\w*(?:\s*-?\s*ään\w*)?{_VOTERS})?",
    re.IGNORECASE,
)
# The label-first form, Sosiaali- ja terveyslautakunta 2021: "JAA-ääniä annettiin 9 (Orpana, …)
# ja Ei-ääniä 4 (Ibrahim, …)".
_SEP = r"(?:\s*,\s*|\s+ja\s+)"
_INLINE_VOTE_LABEL_FIRST_RE = re.compile(
    rf"jaa\s*-?\s*ään\w*\s+annettiin\s+{_COUNT}{_VOTERS}"
    rf"{_SEP}ei\s*-?\s*ään\w*(?:\s+annettiin)?\s+{_COUNT}{_VOTERS}"
    rf"(?:{_SEP}tyhj\w*(?:\s*-?\s*ään\w*)?(?:\s+annettiin)?\s+{_COUNT}{_VOTERS})?",
    re.IGNORECASE,
)
# The sides named instead of JAA/EI, Tarkastuslautakunta 9.4.2025: "Pohjaesitys sai 9 ääntä
# (Kaimio, …) ja muutosesitys 3 ääntä (Ahokas, …)". The minutes define the two sides by name, so
# the round is stored with the first side as JAA and a `direction` quoting the sentence.
_NAMED_SIDES_RE = re.compile(
    rf"(?P<a>Pohja(?:esitys|ehdotus))\s+sai\s+{_COUNT}\s+ään\w*{_VOTERS}{_SEP}"
    rf"(?P<b>(?:[\wåäö-]+\s+){{0,3}}?(?:muutos|vasta)(?:esitys|ehdotus))(?:\s+sai)?\s+{_COUNT}\s+ään\w*{_VOTERS}",
    re.IGNORECASE,
)


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBER_WORDS[word.lower()]


def _names(chunk: str | None) -> list[str]:
    if not chunk:
        return []
    names = []
    for part in re.split(r",|\s+ja\s+", chunk):
        name = re.sub(r"\s+", " ", part).strip(" .;:")
        if name:
            names.append(name)
    return names


def parse_inline_votes(text: str) -> list[dict]:
    """Roll calls minuted in the text: counts always, voters (by surname) when the clerk
    listed them. A vote without voters is a tally, not a roll call; `crawl` replaces it with
    the Äänestysraportti's names where one is attached. A vote that names its voters is
    `named_by: "surname"`, so `crawl` resolves the surnames against the meeting's kansilehti
    (`parse_participants`) where one exists."""
    votes = []
    matches = sorted(
        [*_INLINE_VOTE_RE.finditer(text), *_INLINE_VOTE_LABEL_FIRST_RE.finditer(text),
         *_NAMED_SIDES_RE.finditer(text)],
        key=lambda m: m.start(),
    )
    for m in matches:
        if m.re is _NAMED_SIDES_RE:
            votes.append(_named_sides_vote(m))
            continue
        jaa_n, jaa_names, ei_n, ei_names, tyhja_n, tyhja_names = m.groups()
        vote = {
            "jaa": _names(jaa_names),
            "ei": _names(ei_names),
            "tyhja": _names(tyhja_names),
            "totals": {
                "jaa": _count(jaa_n),
                "ei": _count(ei_n),
                "tyhja": _count(tyhja_n) if tyhja_n else 0,
            },
        }
        if vote["jaa"] or vote["ei"] or vote["tyhja"]:
            vote["named_by"] = "surname"
        votes.append(vote)
    return votes


def _named_sides_vote(m: re.Match) -> dict:
    a_label, a_n, a_names, b_label, b_n, b_names = m.groups()
    a, b = _count(a_n), _count(b_n)
    vote = {
        "jaa": _names(a_names),
        "ei": _names(b_names),
        "tyhja": [],
        "totals": {"jaa": a, "ei": b, "tyhja": 0},
        # JAA/EI here is storage only: the minutes name the sides, quoted in `direction`.
        "sides_named": True,
        "direction": {
            "jaa_label": a_label, "ei_label": b_label,
            "jaa_kind": dynasty._side_kind(a_label), "ei_kind": dynasty._side_kind(b_label),
            "kind": "substantive", "rationale": None,
            "winner": None if a == b else ("jaa" if a > b else "ei"),
            "source": "named_sides",
            "evidence": re.sub(r"\s+", " ", m.group(0)).strip(),
        },
    }
    if vote["jaa"] or vote["ei"]:
        vote["named_by"] = "surname"
    return vote


def _stage_headers(text: str) -> list[re.Match]:
    """Stage headers: a `<Body> d.m.yyyy § n` line that is a paragraph of its own (blank
    lines on both sides) or whose next non-blank line is a section label. A sentence in the
    selostus that happens to end with a decision reference ("… on ollut kaupunginhallituksen
    päätöksen 26.1.2026 § 16" / "mukaisesti nähtävillä") wraps straight into more prose and
    is neither, so it stays in the text it belongs to."""
    out = []
    for m in _STAGE_RE.finditer(text):
        following = text[m.end():]
        isolated = _at_paragraph_start(text, m.start()) and bool(
            re.match(r"[ \t]*\n[ \t]*\n", following)
        )
        nxt = re.match(r"\s*([^\n]*)", following)
        label = _LABEL_RE.match(nxt.group(1) if nxt else "")
        labelled = bool(label and _label_key(label.group("label")))
        if m.group("n"):
            if isolated or labelled:
                out.append(m)
        # Without "§ n" a title or a quoted document can look the same ("Numera Palvelut Oy:n
        # varsinainen yhtiökokous 21.5.2026", "Tarkastuslautakunta pöytäkirja 06.10.2021"), so
        # it is a stage only right after the "_____" that closes the previous one, with a label next.
        elif labelled and re.fullmatch(r"[ \t]*_{3,}", text[: m.start()].rstrip().rsplit("\n", 1)[-1]):
            out.append(m)
    return out


def _own_stage(text: str, meeting: dict) -> tuple[str, str]:
    """`(preamble, own block)`: the text before the first stage header, and the block of the
    stage this meeting minuted — the last header dated like the meeting, else the last header
    at all, else the whole text (a `Kokouksen laillisuus` item has no stages)."""
    headers = _stage_headers(text)
    if not headers:
        return "", text
    preamble = text[: headers[0].start()]
    date = meeting.get("date")
    own = None
    for h in headers:
        if date and _iso_date(h.group("date")) == date:
            own = h
    own = own or headers[-1]
    index = headers.index(own)
    end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
    return preamble, text[own.end():end]


def _foreign_fallback(text: str, meeting: dict) -> bool:
    """Whether `_own_stage` fell back to a header of another body: no header is dated like the
    meeting and the last one names a body other than the meeting's."""
    headers = _stage_headers(text)
    date, body = meeting.get("date"), meeting.get("body")
    if not headers or not date or not body or any(_iso_date(h.group("date")) == date for h in headers):
        return False
    key = lambda s: re.sub(r"\W+", "", s).lower()
    return key(headers[-1].group("body")) != key(body)


def parse_item(text: str, meeting: dict, attachments: list[dict] | None) -> dict:
    """The same dict `parse.parse_item` builds from a Dynasty page, from a KTweb item text.

    `attachments` is the parsed attachments page, `[]` when the agenda listed none, or None
    when the page was not available (an offline reparse without it in cache) — the caller
    then keeps the list an earlier crawl stored.
    """
    preamble, own = _own_stage(text, meeting)
    sections, paatos_labels, swedish = _sections(own)
    background = re.sub(r"\s+", " ", preamble).strip()
    if background and "selostus" not in sections:
        sections["selostus"] = background
    # The fallback block of another body (no stage of this meeting was found) is that body's
    # handling: its roll calls are not this meeting's, so none are read from it. Its sections
    # stay, as the nearest record of what was decided.
    votes = [] if _foreign_fallback(text, meeting) else (parse_inline_votes(own) or dynasty.parse_votes(own))
    kasittely = sections.get("kasittely")
    directions = list(dynasty.parse_directions(own, votes, kasittely))
    # A round whose sentence names its sides carries its own direction (`_named_sides_vote`).
    for index, vote in enumerate(votes):
        if vote.get("sides_named"):
            directions += [None] * (index + 1 - len(directions))
            directions[index] = vote.pop("direction")
    return {
        "title": None,
        "decision": sections.get("paatos"),
        "sections": sections,
        "votes": votes,
        "directions": directions,
        "proposals": dynasty.parse_proposals(kasittely),
        "attachments": attachments,
        "lang": "sv" if swedish and "Päätös" not in own else "fi",
        "text_encoding": "ok",
        "paatos_labels": paatos_labels,
        "text": own,
        # The report names every voter in full; the text names them by surname or not at all.
        "prefer_attachment_votes": True,
    }


# --- participants (Pöytäkirjan kansilehti) ----------------------------------------------
#
# From 2026 the minutes open with a "Pöytäkirjan kansilehti" agenda row: a PDF whose
# Osallistujat table lists every member and deputy, each followed by a presence mark ("x",
# "x (klo 16.40–20.19, §:t 3–17)" or "-"). The table is laid out in columns — "Jäsenet" and
# "Varajäsenet" side by side, the valtuusto's members in two "Jäsenet" columns — under header
# lines that also name the non-voting rows ("Kaupunginhallituksen edustaja", "Nuorisovaltuuston
# edustaja", "Muut osallistujat"). Earlier meetings have no kansilehti; their table is only in
# the "Kooste" PDF, which bundles every attachment (tens to hundreds of MB) and is not read.

_COVER_ROW_RE = re.compile(
    r'fileshow\?doctype=3&(?:amp;)?docid=(\d+)[^"]*"[^>]*>\s*Pöytäkirjan kansilehti\s*<', re.IGNORECASE
)
_PARTICIPANTS_START_RE = re.compile(r"^\s*Osallistujat\b")
_HAS_PARTICIPANTS_RE = re.compile(r"^\s*Osallistujat\b", re.MULTILINE)
_PARTICIPANTS_END_RE = re.compile(
    r"^\s*(?:Kokouksen laillisuus|Allekirjoitukset|Käsitellyt asiat|Pöytäkirjan tarkastus)\b"
)
_PAGE_HEADER_RE = re.compile(r"^\s*Nro\s+\d+\s*/\s*\d{4}\s*$")
_CELL_RE = re.compile(r"\S+(?: \S+)*")  # cells are separated by two or more spaces
# "Kähärä Sirkka-Liisa, puheenjohtaja", "el Issaoui Naima", "Tuomainen Anni Juulia", with a
# presence mark run into the cell by a single space when the name is long.
_UPPER = "A-ZÅÄÖÜÉ"
_PERSON_RE = re.compile(
    rf"^(?P<name>(?:(?:af|av|von|van|de|da|di|el|al)\s+)*[{_UPPER}][^\s,]*(?:\s+[{_UPPER}][^\s,]*)+)"
    r"(?:\s*,\s*(?P<role>.*?))?(?:\s+(?P<mark>[xX-]))?\s*$"
)
# "x", "x (klo 16.40–20.19, §:t 3–17)", or only the times attended: "klo 17.00–18.24,".
_PRESENT_RE = re.compile(r"^(?:x(?:\s|\(|$)|klo\s+\d{1,2}[.:]\d{2}|\d{1,2}[.:]\d{2}\s*[–-])", re.IGNORECASE)
_PRESENCE_HEADERS = {"läsnä", "paikalla"}
_COLUMN_ROLES = {
    "jäsenet": "jäsen",
    "varajäsenet": "varajäsen",
    "valtuutetut": "valtuutettu",
    "varavaltuutetut": "varavaltuutettu",
    "muut osallistujat": "muu osallistuja",
}
# Columns whose rows are this body's own members or deputies, so a written role ("puheenjohtaja")
# is their role here. Any other column ("Lisäjäsen", "Kaupunginvaltuuston puheenjohtajisto")
# qualifies the written role, which keeps those rows out of `prosevotes.voting_pool`.
_MEMBER_ROLES = {"jäsen", "varajäsen", "valtuutettu", "varavaltuutettu"}
# Keskusvaalilautakunta writes "Palmu Hannu, pj" / "Pirjetä Matti, vpj".
_ROLE_ABBREVIATIONS = {"pj": "puheenjohtaja", "vpj": "varapuheenjohtaja"}


def cover_docid(agenda_page: str) -> str | None:
    """The kansilehti's docid on a meeting's agenda page, or None when it has none."""
    m = _COVER_ROW_RE.search(agenda_page)
    return m.group(1) if m else None


# Before 2026 the same table opens the "Kooste (PDF)": a table of contents, then the cover page,
# then every item and attachment. The portal answers no Range request and the file is not
# linearised, so the crawl reads a prefix of the stream, and `prefix_pdf` rebuilds a PDF from
# the complete objects in it plus a page tree of its own.
_KOOSTE_RE = re.compile(
    r'Kooste \(PDF\)\s*»\s*<a\s+href="[^"]*fileshow\?doctype=3&(?:amp;)?docid=(\d+)', re.IGNORECASE
)
KOOSTE_PREFIXES = (2_097_152, 8_388_608)  # bytes; the larger one only when the first lacks it
_KOOSTE_ROWS: dict[str, list[tuple[str, str]]] = {}  # parsed rows per prefix cache key
_KOOSTE_PAGES = 8


def kooste_docid(agenda_page: str) -> str | None:
    m = _KOOSTE_RE.search(agenda_page)
    return m.group(1) if m else None


_OBJ_TAIL_RE = re.compile(rb" 0 obj\s*<<")
_PAGE_TYPE_RE = re.compile(rb"/Type\s*/Page(?![s\w])")


def _obj_header(data: bytes, pos: int) -> tuple[int, int, int] | None:
    """`(start, digits_end, end)` of the first `rb"(\\d+) 0 obj\\s*<<"` match at or after
    `pos`. The pattern itself restarts its greedy `\\d+` at every digit, which is quadratic in
    a long digit run; a Kooste stream holds runs of 190 000 digits. Finding the tail first
    (by `bytes.find`, then the regex to confirm) after a digit at or after `pos`, and walking
    back to the run's first digit, but not before `pos`, gives the same leftmost match."""
    at = pos + 1
    while True:
        at = data.find(b" 0 obj", at)
        if at < 0:
            return None
        if 48 <= data[at - 1] <= 57 and (tail := _OBJ_TAIL_RE.match(data, at)):  # bytes `\d` is ASCII 0-9
            break
        at += 1
    start = tail.start() - 1
    while start > pos and 48 <= data[start - 1] <= 57:  # bytes `\d` is ASCII 0-9
        start -= 1
    return start, tail.start(), tail.end()


def _page_objects(data: bytes) -> list[bytes]:
    """Object numbers of the page objects, as
    `re.findall(rb"(\\d+) 0 obj\\s*<<(?:(?!endobj).)*?/Type\\s*/Page(?![s\\w])", data, re.S)`
    returns them, without that pattern's quadratic cost on long digit runs and its per-byte
    lookahead across every stream.

    A match at a header needs `/Type /Page` before the object's first `endobj`. The search
    reads two bytes past that `endobj` so the trailing lookahead sees what the full pattern
    sees ("/Pag" + "endobj" is no match). A header that fails fails for every start inside
    its digit run too, so the next try begins after the header."""
    pages: list[bytes] = []
    pos = 0
    while header := _obj_header(data, pos):
        start, digits_end, body = header
        end = data.find(b"endobj", body)
        end = len(data) if end < 0 else end
        page = _PAGE_TYPE_RE.search(data, body, end + 2)
        if page and page.start() < end:
            pages.append(data[start:digits_end])
            pos = page.end()
        else:
            pos = body
    return pages


def prefix_pdf(data: bytes) -> bytes:
    """A readable PDF from the opening bytes of a larger one: the complete objects, a page
    tree over every page object among them, and a catalog. `pdftotext` rebuilds the xref."""
    data = data[: data.rfind(b"endobj") + len(b"endobj")] if b"endobj" in data else b""
    pages = _page_objects(data)
    kids = b" ".join(p + b" 0 R" for p in pages)
    return data + (
        b"\n999998 0 obj <</Type/Pages/Kids[" + kids + b"]/Count " + str(len(pages)).encode()
        + b">> endobj\n999999 0 obj <</Type/Catalog/Pages 999998 0 R>> endobj\n"
        b"trailer <</Root 999999 0 R/Size 1000000>>\n%%EOF\n"
    )


def kooste_text(data: bytes) -> str:
    """The opening pages of a Kooste prefix as layout text; "" when nothing is readable."""
    pdf = prefix_pdf(data)
    proc = subprocess.run(
        ["pdftotext", "-layout", "-l", str(_KOOSTE_PAGES), "-", "-"], input=pdf, capture_output=True,
        check=False,
    )
    return proc.stdout.decode("utf-8", errors="replace").replace("\f", "\n")


def _column_role(header: str) -> str:
    h = re.sub(r"\s+", " ", header).strip(" :").lower()
    return _COLUMN_ROLES.get(h, re.sub(r"jäsenet$", "jäsen", h))


def parse_participants(text: str) -> list[tuple[str, str]]:
    """`(name, role)` for everyone the kansilehti marks present, names "Sukunimi Etunimi".

    The role is the one written after the name ("puheenjohtaja", "I varapuheenjohtaja",
    "apulaiskaupunginjohtaja"), else the column's header in the singular ("jäsen",
    "varajäsen", "kaupunginhallituksen edustaja"). A row marked "-", or a deputy with no mark,
    did not attend and is left out, as the Dynasty Osallistujat table leaves them out.
    Continuation lines of a presence note ("20.19, §:t 3–17)") are skipped. The valtuusto's
    deputies and some officials are written "Etunimi Sukunimi"; the order is kept as printed.
    """
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    columns: list[tuple[int, str]] = []
    inside = False
    pending: tuple[int, str] | None = None  # a row whose role wraps onto the next line
    for line in text.splitlines():
        if not inside:
            inside = bool(_PARTICIPANTS_START_RE.match(line))
            if not inside:
                continue
        if _PARTICIPANTS_END_RE.match(line):
            break
        if _PAGE_HEADER_RE.match(line) or not line.strip():
            continue
        cells = [(m.start(), m.group(0)) for m in _CELL_RE.finditer(line)]
        people = [(i, _PERSON_RE.match(c)) for i, (_, c) in enumerate(cells)]
        if pending is not None and cells and cells[0][0] <= 4 and cells[0][1][:1].islower():
            # "Kaimio Tuire," / "puheenjohtaja": the role wrapped onto the next line.
            index, column_role = pending
            role = _ROLE_ABBREVIATIONS.get(cells[0][1].lower(), cells[0][1].strip(" ,"))
            if column_role and column_role not in _MEMBER_ROLES:
                role = f"{role} ({column_role})"
            rows[index] = (rows[index][0], role)
        pending = None
        if not any(p for _, p in people):
            # A header line names the columns that follow; anything else is a continuation,
            # including a wrapped name ("Forsblom-Prittinen" / "Frida" in the right column).
            if cells and cells[0][1][0].isupper() and cells[0][0] <= 4:
                found = [
                    (start, _column_role(c)) for start, c in cells
                    if c.lower() not in _PRESENCE_HEADERS and c.lower() != "osallistujat"
                ]
                # "Nuorisovaltuuston edustaja | Varajäsenet": a deputy of a non-voting row is
                # not a deputy member, so the voting pool must not read them as one.
                if found and found[0][1] not in _MEMBER_ROLES:
                    found = [
                        (s, f"{found[0][1]} (varajäsen)" if r == "varajäsen" else r)
                        for s, r in found
                    ]
                columns = found or columns
            continue
        for i, person in people:
            if not person:
                continue
            start = cells[i][0]
            mark = person.group("mark")
            if mark is None and i + 1 < len(cells) and not people[i + 1][1]:
                mark = cells[i + 1][1]
            if not mark or not _PRESENT_RE.match(mark):
                continue
            column = [role for col, role in columns if col <= start + 4]
            column_role = column[-1] if column else ""
            role = (person.group("role") or "").strip(" ,")
            role = _ROLE_ABBREVIATIONS.get(role.lower(), role)
            if not role:
                role = column_role
            elif column_role and column_role not in _MEMBER_ROLES:
                # "Kaupunginvaltuuston puheenjohtajisto: Rokkanen Sakari, puheenjohtaja" chairs
                # another body; here they are a guest, not this body's chair.
                role = f"{role} ({column_role})"
            name = re.sub(r"\s+", " ", person.group("name"))
            if name not in seen:
                seen.add(name)
                rows.append((name, role))
                if i == 0 and cells[i][1].rstrip().endswith(",") and not person.group("role"):
                    pending = (len(rows) - 1, column_role)
    return rows


# --- engine ------------------------------------------------------------------------------


class Engine:
    """The crawl-facing interface; `crawl.engine_for` returns one per municipality."""

    def bodies(self, muni: Municipality, fetcher) -> list[dict]:
        bodies = parse_bodies(fetcher.get(script_url(muni, "pk_tek_tweb.htm"), force=True))
        since, until = self._window(muni)
        for b in bodies:
            b["url"] = meetings_url(muni, b["id"], since, until)
        return bodies

    @staticmethod
    def _window(muni: Municipality) -> tuple[str, str]:
        since = min((t.start for t in muni.terms), default="2000-01-01")
        until = f"{date.today().year}-12-31"
        return since, until

    def body_page(self, muni: Municipality, fetcher, body_id: str) -> dict:
        since, until = self._window(muni)
        return parse_body_page(fetcher.get(meetings_url(muni, body_id, since, until), force=True))

    def meeting(self, muni: Municipality, fetcher, meeting_id: str) -> dict:
        url = script_url(muni, "pk_asil_tweb.htm", bid=meeting_id)
        page = fetcher.get(url)
        meeting = parse_meeting(muni, page)
        meeting["url"] = url
        # Fetched now so `participants`, which reads the cache only, finds it.
        cover = cover_docid(page)
        kooste = kooste_docid(page)
        if cover:
            fetcher.get_bytes(file_url(muni, cover))
        elif kooste:
            # Attendance is an enrichment: a failed or unreadable download is reported and the
            # meeting is still crawled; its surnames then stay unresolved.
            try:
                for nbytes in KOOSTE_PREFIXES:
                    data = fetcher.get_prefix(file_url(muni, kooste), nbytes)
                    if _HAS_PARTICIPANTS_RE.search(kooste_text(data)) or b"Apache FOP" in data[:4096]:
                        break  # found, or a FOP file whose page contents no prefix reaches
            except (requests.RequestException, OSError) as exc:
                print(f"  WARNING meeting {meeting_id}: Kooste prefix unavailable ({exc}); no participant list", file=sys.stderr)
        return meeting

    def meeting_body(self, meeting: dict) -> str | None:
        """The body name from a stored meeting's caption, for `reparse`: the name is derived
        from the caption, so a fix to `_dedupe_body` reaches meetings already on disk."""
        meta = _CAPTION_RE.search(meeting.get("title") or "")
        return _dedupe_body(re.sub(r"\s+", " ", meta.group("body")).strip()) if meta else None

    def participants(
        self, muni: Municipality, meeting: dict, read_text, read_bytes=None
    ) -> list[tuple[str, str]] | None:
        """The present rows of the kansilehti, or before 2026 of the Kooste's cover page; `[]`
        for a meeting with neither, None when the agenda page or the PDF is not in the cache."""
        page = read_text(meeting.get("url") or script_url(muni, "pk_asil_tweb.htm", bid=meeting["id"]))
        if page is None:
            return None
        page = html.unescape(page)
        cover, kooste = cover_docid(page), kooste_docid(page)
        if read_bytes is None:
            return None if (cover or kooste) else []
        if cover:
            data = read_bytes(file_url(muni, cover))
            return None if data is None else parse_participants(item_text(data))
        if not kooste:
            return []
        missing = True
        for nbytes in KOOSTE_PREFIXES:
            key = prefix_key(file_url(muni, kooste), nbytes)
            if key in _KOOSTE_ROWS:  # rendering a prefix runs pdftotext; once per process
                rows = _KOOSTE_ROWS[key]
            else:
                data = read_bytes(key)
                if data is None:
                    continue
                rows = _KOOSTE_ROWS[key] = parse_participants(kooste_text(data))
            missing = False
            if rows:
                return rows
        return None if missing else []

    def item_url(self, muni: Municipality, item: dict) -> str:
        return file_url(muni, item["id"])

    def item_sources(self, muni: Municipality, item: dict, read_text, read_bytes) -> dict | None:
        """The item document's bytes plus, where the agenda listed attachments, that page.
        None when the document itself is unavailable; a missing attachments page is `None`
        inside the dict, which `parse_item` passes through as "keep the stored list"."""
        data = read_bytes(self.item_url(muni, item))
        if data is None:
            return None
        attn_url = item.get("attachments_url")
        try:
            attn = read_text(attn_url) if attn_url else ""
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404:
                raise
            # The document is public; only its attachments page is not. Keep the item.
            print(f"  WARNING {item['id']}: attachments page 404, attachments not listed", file=sys.stderr)
            attn = None
        return {"document": data, "attachments_page": attn}

    def parse_item(self, muni: Municipality, sources: dict, meeting: dict) -> dict:
        page = sources["attachments_page"]
        attachments = None if page is None else parse_attachments(muni, page)
        return parse_item(item_text(sources["document"]), meeting, attachments)
