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
_ORDER_RE = re.compile(
    r"\bJAA\s+merkits\w*\s+(?:sitä,\s+että\s+)?(?P<a>[^\n]{3,400}?)"
    r"(?:\s+ja\s+EI\s+(?:merkits\w*\s+(?:sitä,\s+että\s+)?)?|\.\s+(?:EI|Ei)\s+merkits\w*\s+(?:sitä,\s+että\s+)?)"
    r"(?P<b>[^\n]{3,400}?)\.(?=\s|$)",
)
# "JAA äänesti 52 aluevaltuutettu(a), EI äänesti 14 … ja 3 … äänesti tyhjää"
_TALLY_RE = re.compile(
    r"\bJAA\s+äänesti\s+(?P<jaa>\d+)\s+\w+(?:,|\s+ja)\s+EI\s+äänesti\s+(?P<ei>\d+)\s+\w+"
    r"(?:\s+ja\s+(?P<tyhja>\d+)\s+\w+\s+äänesti\s+tyhjää)?",
)
_LIST_RE = re.compile(r"Äänestysluettelo\s*:?", re.I)
_ROUND_RE = re.compile(r"Äänestys\s+\d+\s*:")
_NAME_LINE_RE = re.compile(
    r"^\s*(?P<outcome>JAA|EI|TYHJÄÄ|TYHJÄ|Tyhjää|Tyhjä|POISSA|Poissa)\s*:\s*(?P<names>.*)$", re.M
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
    return [n for n in (p.strip(" .;") for p in re.split(r",|\s+ja\s+", chunk)) if n]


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
                "tyhja": int(tally.group("tyhja") or 0),
            },
        }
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
        # Direction: exactly one order sentence between the previous round and this tally.
        orders = list(_ORDER_RE.finditer(text, floor, tally.start()))
        direction = None
        if len(orders) == 1:
            o = orders[0]
            jaa_label, ei_label = _clean(o.group("a")), _clean(o.group("b"))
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
