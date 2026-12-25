"""Innofactor CloudNC (Vantaan ja Keravan hyvinvointialue, `vakehyva.cloudnc.fi`).

CloudNC is the newer Dynasty front-end. Despite the name it is server-rendered HTML (ASP.NET
WebForms), so this engine reads pages like the other two; it writes the same meeting JSON.

    /fi-FI/Toimielimet                          bodies, addressed by name slug
    /fi-FI/Toimielimet/Aluevaltuusto            every pöytäkirja, grouped by year
    /fi-FI/Toimielimet/Aluevaltuusto/Kokous_9122024
                                                one meeting: "Aluevaltuusto, kokous 9.12.2024",
                                                items as /fi-FI/content/{itemId}/{meetingId}
    /fi-FI/content/18293/13103                  one item: panels Perustelut, Ehdotus, Päätös,
                                                Kokouskäsittely; earlier stages in a separate
                                                "Aikaisempi käsittely" accordion

**Meeting identity.** The meeting slug is the date without zero padding, so 1.12. and 11.2.
of one year collide. The stable key is the numeric meeting id the item links carry, which a
meeting page is the only place to learn. `body_page` therefore reads each meeting page once
(cached, the crawl reuses it) and keys meetings on that id; a slug the body page lists twice
is reported, never guessed between.

**Item identity.** `"{meetingId}-{itemId}"`, which also rebuilds the item's permalink.

The Swedish site (`/sv-FI/Organ/…`) publishes the same meetings under other item ids; only the
Finnish one is read, so no roll call is counted twice.
"""

from __future__ import annotations

import html
import re
import sys

from . import parse as dynasty
from .config import Municipality

LANG = "fi-FI"

# Meeting page URLs learned by `body_page`, keyed by (host, numeric meeting id). `crawl_body`
# lists a body and then crawls its meetings in one process, so the registry is always filled
# before `meeting` needs it; an offline `reparse` never calls `meeting`.
_MEETING_URLS: dict[tuple[str, str], str] = {}


def base(muni: Municipality) -> str:
    return muni.base_url  # `https://{host}` for cloudnc; one definition, in config


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# --- bodies ------------------------------------------------------------------------------

# The index links bodies relatively ("Toimielimet/Aluehallitus"), other pages absolutely.
_BODY_LINK_RE = re.compile(rf'href="(?:/{LANG}/)?Toimielimet/([^"/#?]+)"[^>]*>(.*?)</a>', re.DOTALL)


def parse_bodies(page: str) -> list[dict]:
    seen: dict[str, str] = {}
    for slug, name in _BODY_LINK_RE.findall(page):
        name = _text(name)
        if slug not in seen and name:
            seen[slug] = name
    return [{"id": slug, "name": name} for slug, name in seen.items()]


# --- body page -----------------------------------------------------------------------------

_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL)


def meeting_links(page: str, body_slug: str) -> list[str]:
    """Meeting page paths in the order the body page lists them (newest first).

    Two meetings whose unpadded dates collide (1.12. and 11.2.) share one path, and the
    portal itself can then serve only one of them. That is reported, with both labels, rather
    than resolved: the other meeting is not reachable through this listing."""
    rx = re.compile(
        rf'href="(/{LANG}/Toimielimet/{re.escape(body_slug)}/Kokous_[^"]+)"[^>]*>(.*?)</a>', re.DOTALL
    )
    labels: dict[str, set[str]] = {}
    for path, label in rx.findall(page):
        labels.setdefault(path, set()).add(_text(label))
    for path, seen in labels.items():
        if len(seen) > 1:
            print(
                f"  WARNING {path} is listed for {len(seen)} meetings ({'; '.join(sorted(seen))}); "
                f"only the one the portal serves is crawled",
                file=sys.stderr,
            )
    return list(labels)


# --- meeting page --------------------------------------------------------------------------

# "Aluevaltuusto, kokous 9.12.2024"
_MEETING_H1_RE = re.compile(r"^(?P<body>.+?),\s*kokous\s+(?P<date>\d{1,2}\.\d{1,2}\.\d{4})", re.IGNORECASE)
# "Pöytäkirja", but "§ Esityslista"
_DOCTYPE_RE = re.compile(r"<h2[^>]*>\s*(?:§\s*)?(Pöytäkirja|Esityslista)\b", re.IGNORECASE)
_ITEM_LINK_RE = re.compile(
    rf'href="/{LANG}/content/(?P<item>\d+)/(?P<meeting>\d+)"[^>]*>(?P<title>.*?)</a>', re.DOTALL
)
_ORDINAL_RE = re.compile(r"^§\s*(\d+)\s*(.*)$")


def meeting_id_of(page: str) -> str | None:
    """The numeric meeting id the page's item links carry, or None (a meeting with no items)."""
    ids = {m.group("meeting") for m in _ITEM_LINK_RE.finditer(page)}
    return ids.pop() if len(ids) == 1 else None


def parse_meeting(page: str) -> dict:
    h1 = _H1_RE.search(page)
    heading = _text(h1.group(1)) if h1 else ""
    meta = _MEETING_H1_RE.search(heading)
    doctype = _DOCTYPE_RE.search(page)
    items = []
    seen: set[str] = set()
    for m in _ITEM_LINK_RE.finditer(page):
        title = _text(m.group("title"))
        o = _ORDINAL_RE.match(title)
        if not o:
            continue  # navigation links, not agenda items
        item_id = f"{m.group('meeting')}-{m.group('item')}"
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append({"id": item_id, "ordinal": o.group(1), "title": o.group(2).strip()})
    return {
        "title": heading or None,
        "body": meta.group("body").strip() if meta else None,
        "doctype": doctype.group(1).capitalize() if doctype else None,
        "date": dynasty.iso_date(meta.group("date")) if meta else None,
        "items": items,
    }


# --- item page ------------------------------------------------------------------------------

# The item's own panels and the section keys the other engines use. The history accordion's
# panels are `ucTopicHistory…` and never match these ids.
_PANELS = {
    "pnlDescription": "selostus",
    "pnlDecisionproposal": "paatosehdotus",
    "pnlDecision": "paatos",
    "pnlEventhandling": "kasittely",
}
_PANEL_START_RE = re.compile(r'<div id="Content_Content_(pnl\w+)"')
_HISTORY_DESCRIPTION_RE = re.compile(
    r'<div id="Content_Content_ucTopicHistory\w*_pnlHistoryDescription_\d+"'
)
_HEADING_RE = re.compile(r"^\s*<h3[^>]*>.*?</h3>", re.DOTALL)
_DIV_TAG_RE = re.compile(r"<(/?)div\b[^>]*>", re.IGNORECASE)


def _div_inner(page: str, start: int) -> str:
    """The inner HTML of the <div> opening at `start`, up to its own closing tag. Counting
    nested divs is what keeps the last panel from running on into the sidebar's list of the
    meeting's other items and the page footer."""
    open_end = page.index(">", start) + 1
    depth = 1
    for tag in _DIV_TAG_RE.finditer(page, open_end):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return page[open_end : tag.start()]
    return page[open_end:]


def panels(page: str) -> dict[str, str]:
    """{section key: panel HTML without its <h3>} for the item's own panels."""
    out: dict[str, str] = {}
    for m in _PANEL_START_RE.finditer(page):
        key = _PANELS.get(m.group(1))
        if key and key not in out:
            out[key] = _HEADING_RE.sub("", _div_inner(page, m.start()), count=1)
    return out


def history_description(page: str) -> str | None:
    """Perustelut of the earliest stage, used as background when the item has no own one."""
    m = _HISTORY_DESCRIPTION_RE.search(page)
    if not m:
        return None
    return _HEADING_RE.sub("", _div_inner(page, m.start()), count=1)


# "Liitteet", "Liitteet suomeksi", "Oheismateriaali", …
_ATTACHMENT_BLOCK_RE = re.compile(
    r"<h2>\s*(Liitteet|Oheismateriaali)[^<]*</h2>(.*?)(?=<h2>|$)", re.DOTALL
)
_ATTACHMENT_LINK_RE = re.compile(r'<a href="(/download/[^"]+)"[^>]*>(.*?)</a>', re.DOTALL)
_SIZE_RE = re.compile(r"\(([^()]*?(?:kt|Mt|kB|MB)[^()]*)\)")


def parse_attachments(page: str) -> list[dict]:
    out = []
    for group, block in _ATTACHMENT_BLOCK_RE.findall(page):
        for href, label in _ATTACHMENT_LINK_RE.findall(block):
            text = _text(label)
            size = _SIZE_RE.search(text)
            title = _SIZE_RE.sub("", text).strip()
            out.append({
                "group": "liite" if group == "Liitteet" else "oheismateriaali",
                "prefix": None,
                "title": title,
                "size": size.group(1).strip() if size else None,
                "href": href,
            })
    return out


def parse_item(page: str) -> dict:
    """The same dict `parse.parse_item` builds from a Dynasty page, from a CloudNC item page."""
    from . import (
        cloudncvotes,  # the roll-call reader; separate because its formats are many
    )

    raw = panels(page)
    if "selostus" not in raw:
        background = history_description(page)
        if background:
            raw["selostus"] = background
    sections = {k: t for k, v in raw.items() if (t := dynasty.to_text(v).strip())}
    kasittely_html = raw.get("kasittely") or ""
    votes, directions = cloudncvotes.parse(kasittely_html, sections.get("kasittely"))
    text = "\n\n".join(sections.values())
    return {
        "title": None,
        "decision": sections.get("paatos"),
        "sections": sections,
        "votes": votes,
        "directions": directions,
        "proposals": dynasty.parse_proposals(sections.get("kasittely")),
        "attachments": parse_attachments(page),
        "lang": "fi",
        "text_encoding": "ok",
        "paatos_labels": 1 if "paatos" in sections else 0,
        "text": text,
    }


def _stored_url(muni: Municipality, meeting_id: str) -> str | None:
    """The page URL a previous crawl recorded for this meeting, so `meeting --id` can recrawl
    one already on disk without listing its body first."""
    import json

    from .crawl import DATA_ROOT

    for path in (DATA_ROOT / muni.slug / "meetings").glob(f"*/{meeting_id}.json"):
        return json.loads(path.read_text(encoding="utf-8")).get("url")
    return None


# --- engine ----------------------------------------------------------------------------------


class Engine:
    """The crawl-facing interface; `crawl.engine_for` returns one per municipality."""

    # The minutes replace the agenda on the same page, but the page then carries a new meeting id.
    new_id_for_minutes = True

    def bodies(self, muni: Municipality, fetcher) -> list[dict]:
        bodies = parse_bodies(fetcher.get(f"{base(muni)}/{LANG}/Toimielimet", force=True))
        for b in bodies:
            b["url"] = f"{base(muni)}/{LANG}/Toimielimet/{b['id']}"
        return bodies

    def body_page(self, muni: Municipality, fetcher, body_id: str) -> dict:
        page = fetcher.get(f"{base(muni)}/{LANG}/Toimielimet/{body_id}", force=True)
        h1 = _H1_RE.search(page)
        body = _text(h1.group(1)) if h1 else body_id
        links = meeting_links(page, body_id)
        ids: list[str] = []
        for path in links:
            url = f"{base(muni)}{path}"
            mid = meeting_id_of(fetcher.get(url))
            if mid is None:
                # The cached copy may predate the item list, or be an error page.
                mid = meeting_id_of(fetcher.get(url, force=True))
            if mid is None:
                print(f"  WARNING {url}: no item links, so no meeting id; skipped", file=sys.stderr)
                continue
            if mid in ids:
                continue
            known = _MEETING_URLS.get((muni.host, mid))
            if known and known != url:
                print(f"  WARNING meeting {mid} listed as both {known} and {url}", file=sys.stderr)
            _MEETING_URLS[(muni.host, mid)] = url
            ids.append(mid)
        return {"body": body, "meeting_ids": ids}

    def meeting(self, muni: Municipality, fetcher, meeting_id: str) -> dict:
        url = _MEETING_URLS.get((muni.host, meeting_id)) or _stored_url(muni, meeting_id)
        if url is None:
            raise KeyError(
                f"CloudNC meeting {meeting_id} is unknown; crawl it through its body "
                f"(`body -m {muni.slug} --id <body slug>`), which learns its page"
            )
        page = fetcher.get(url)
        meeting = parse_meeting(page)
        meeting["url"] = url
        # Not always the id asked for: see `new_id_for_minutes`.
        meeting["id"] = meeting_id_of(page) or meeting_id
        return meeting

    def item_url(self, muni: Municipality, item: dict) -> str:
        meeting_id, item_id = item["id"].split("-", 1)
        return f"{base(muni)}/{LANG}/content/{item_id}/{meeting_id}"

    def item_sources(self, muni: Municipality, item: dict, read_text, read_bytes) -> dict | None:
        page = read_text(self.item_url(muni, item))
        return None if page is None else {"page": page}

    def parse_item(self, muni: Municipality, sources: dict, meeting: dict) -> dict:
        return parse_item(sources["page"])
