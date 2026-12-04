"""Roll calls in CloudNC item pages (Vantaan ja Keravan hyvinvointialue).

The Kokouskäsittely panel minutes each round in prose, then lists the voters by full name:

    Äänestys 1: Ensin suoritettiin äänestys pohjaehdotuksen ja Gashaw Bibanin muutosesityksen
    välillä. JAA merkitsi pohjaehdotuksen kannattamista ja EI Gashaw Bibanin muutosesityksen
    kannattamista.
    JAA äänesti 52 aluevaltuutettu, EI äänesti 14 aluevaltuutettua ja 3 aluevaltuutettua
    äänesti tyhjää, joten aluevaltuusto hyväksyi pohjaehdotuksen äänin 52-14.
    Äänestysluettelo:
      • JAA: Marja Ahava, Emily Strohm, …
      • EI: Minttu Sillanpää, …

The order is also written "JAA merkitsi sitä, että hyväksytään … Ei merkitsi sitä, että ei
hyväksytä …". A round is anchored on its tally sentence. Its direction comes only from the
order sentence between the previous round and that tally, and only when there is exactly one;
its names only from the "Äänestysluettelo" list between that tally and the next. Anything else
stays null or empty, never borrowed from a neighbouring round.
"""

from __future__ import annotations

import html as htmllib
import re

# "JAA merkitsi <a> ja EI <b>." / "JAA merkitsi sitä, että <a>. Ei merkitsi sitä, että <b>."
# Also "JAA merkitsi että asian käsittelyä jatketaan ja EI merkitsi X:n esitystä …".
_THAT = r"(?:(?:sitä,?\s+)?että\s+)?"
# The aluehallitus also drops the "ja" ("JAA merkitsi pohjaehdotuksen kannattamista EI X:n …"),
# and once writes the two sides on lines of their own ("JAA = …" / "EI = …").
_ORDER_RE = re.compile(
    rf"\bJAA\s+merkits\w*,?\s+{_THAT}(?P<a>[^\n]{{3,400}}?)"
    rf"(?:\s+(?:ja\s+)?EI\s+(?:merkits\w*,?\s+{_THAT})?|\.\s+(?:EI|Ei)\s+merkits\w*,?\s+{_THAT})"
    # The EI side ends at a sentence end: a period not after a digit or "mm", optionally inside
    # a closing parenthesis, followed by a capital or the end of the line. "Funda Demirin 2.
    # muutosesityksen", "29.1.2025" and "Osa- alue 2. Yhteisömuotoinen" stay inside the label.
    r"(?P<b>[^\n]{3,600}?)(?<!\d)(?<!\bmm)\.\)?(?=\s+[A-ZÅÄÖ]|\s*$)"
    r"|^JAA\s*=\s*(?P<a2>[^\n]{3,600})\n(?:[^\n]*\n){0,3}?EI\s*=\s*(?P<b2>[^\n]{3,600})$",
    re.MULTILINE,
)
# "JAA äänesti 52 aluevaltuutettu(a), EI äänesti 14 … ja 3 … äänesti tyhjää". The noun runs to
# a few words ("aluevaltuuston jäsentä", "aluehallituksen jäsentä"), and the aluehallitus names
# its voters right there in parentheses: "JAA äänesti 15 aluehallituksen jäsentä (Marja Ahava,
# …) ja EI äänesti 2 aluehallituksen jäsentä (Antero Eerola, …)".
# Greedy, so the optional name parenthesis and tyhjä clause after it are reached; backtracking
# gives the words back where "ja EI" follows.
# Noun words stay on the line and are never "ja" or a count, so "… ja 3 … äänesti tyhjää" and
# the next line's "JAA:" are left for what follows.
_NOUN = r"(?:[ \t]+(?!ja\b)[^\s(),.:\d][^\s(),.:]*){0,3}"
_PAREN = r"(?:\s*\((?P<{}>[^)]*)\))?"
_TALLY_RE = re.compile(
    rf"\bJAA\s+äänesti\s+(?P<jaa>\d+){_NOUN}{_PAREN.format('jaa_names')}"
    rf"\s*(?:,|ja)\s+EI\s+äänesti\s+(?P<ei>\d+){_NOUN}{_PAREN.format('ei_names')}"
    rf"(?:\s*(?:,|ja)\s+(?:(?P<tyhja>\d+){_NOUN}\s+äänesti\s+tyhjää"
    rf"|tyhjää\s+äänesti\s+(?P<tyhja2>\d+){_NOUN}){_PAREN.format('tyhja_names')})?",
)
_LIST_RE = re.compile(r"Äänestysluettelo\s*:?", re.IGNORECASE)
_ROUND_RE = re.compile(r"Äänestys\s+\d+\s*:")
# "JAA: …", and in early 2022 "JAA 11: …" with the count before the colon.
_NAME_LINE_RE = re.compile(
    r"^\s*(?P<outcome>JAA|EI|TYHJÄÄ|TYHJÄ|Tyhjää|Tyhjä|POISSA|Poissa)\s*(?:\d+\s*)?:\s*(?P<names>.*)$",
    re.MULTILINE,
)
_OUTCOME_KEY = {"jaa": "jaa", "ei": "ei", "tyhjää": "tyhja", "tyhjä": "tyhja"}


def flatten(fragment: str) -> str:
    """Panel HTML as text with one line per paragraph and list item."""
    # Source line breaks inside a paragraph are not breaks in the text; only tags are.
    text = re.sub(r"\s+", " ", fragment)
    text = re.sub(r"(?i)<\s*(?:/p|br\s*/?|/li|li[^>]*|/ul|ul[^>]*)\s*>", "\n", text)
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = (re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _names(chunk: str) -> list[str]:
    """Voter names; "JAA: -" (nobody) gives none."""
    parts = (p.strip(" .;") for p in re.split(r",|\s+ja\s+", chunk))
    return [n for n in parts if n and re.search(r"[A-Za-zÅÄÖåäö]", n)]


def _clean(label: str) -> str:
    return re.sub(r"\s+", " ", label).strip(" ,.:")


def parse(kasittely_html: str, kasittely_text: str | None) -> tuple[list[dict], list[dict | None]]:
    """`(votes, directions)` for every tallied round in the panel, in text order."""
    from .parse import _RATIONALE_RE, _side_kind

    text = flatten(kasittely_html or "")
    tallies = list(_TALLY_RE.finditer(text))
    votes: list[dict] = []
    directions: list[dict | None] = []
    floor = 0
    for index, tally in enumerate(tallies):
        nxt = tallies[index + 1].start() if index + 1 < len(tallies) else len(text)
        vote: dict = {
            "jaa": [], "ei": [], "tyhja": [],
            "totals": {
                "jaa": int(tally.group("jaa")),
                "ei": int(tally.group("ei")),
                "tyhja": int(tally.group("tyhja") or tally.group("tyhja2") or 0),
            },
        }
        inline = {k: tally.group(f"{k}_names") for k in ("jaa", "ei", "tyhja")}
        # Names: only the list between this tally and the next round's text.
        listing = _LIST_RE.search(text, tally.end(), nxt)
        list_end = tally.end()
        if listing:
            nxt_order = _ORDER_RE.search(text, listing.end(), nxt)
            stop = nxt_order.start() if nxt_order else nxt
            list_end = listing.end()
            for line in _NAME_LINE_RE.finditer(text, listing.end(), stop):
                key = _OUTCOME_KEY.get(line.group("outcome").lower())
                if key:
                    vote[key].extend(_names(line.group("names")))
                list_end = line.end()
        elif any(inline.values()):
            # No separate list: the names the tally sentence itself gives in parentheses.
            for key, chunk in inline.items():
                vote[key] = _names(chunk or "")
        # Direction: exactly one order sentence between the previous round and this tally.
        orders = list(_ORDER_RE.finditer(text, floor, tally.start()))
        direction = None
        if len(orders) == 1:
            o = orders[0]
            jaa_label = _clean(o.group("a") or o.group("a2"))
            ei_label = _clean(o.group("b") or o.group("b2"))
            jaa_kind, ei_kind = _side_kind(jaa_label), _side_kind(ei_label)
            procedural = bool({"jatkokasittely", "evastys"} & {jaa_kind, ei_kind})
            rationale = None
            if procedural:
                r = _RATIONALE_RE.search(text, floor, o.start())
                rationale = re.sub(r"\s+", " ", r.group(0)).strip() if r else None
            totals = vote["totals"]
            winner = None
            if totals["jaa"] != totals["ei"]:
                winner = "jaa" if totals["jaa"] > totals["ei"] else "ei"
            direction = {
                "jaa_label": jaa_label,
                "ei_label": ei_label,
                "jaa_kind": jaa_kind,
                "ei_kind": ei_kind,
                "kind": "substantive" if not procedural else (
                    "procedural_substantive" if rationale else "procedural_plain"
                ),
                "rationale": rationale,
                "winner": winner,
                "source": "parsed",
                "evidence": f"{_clean(o.group(0))}. — {_clean(tally.group(0))}.",
            }
            # "Äänestys 2: … pohjaehdotuksen ja Funda Demirin 2. muutosesityksen välillä" names
            # the round where the order sentence repeats the same words for every round.
            heading = list(_ROUND_RE.finditer(text, floor, o.start()))
            if heading:
                lead = _clean(text[heading[-1].start() : o.start()])
                direction["evidence"] = f"{lead} {direction['evidence']}"
        votes.append(vote)
        directions.append(direction)
        floor = list_end  # the next round's heading and order come after this round's names
    return votes, directions
