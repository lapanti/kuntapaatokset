"""High-level crawl operations that combine fetch + parse and write JSON to `data/`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .config import Municipality
from .elections import build_roster
from .http import Fetcher
from .parse import parse_bodies, parse_body_page, parse_item, parse_meeting
from .roster import Roster

DATA_ROOT = Path(__file__).resolve().parent.parent / "data"


def _write_json(path: Path, obj: dict | list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def roster_path(muni: Municipality) -> Path:
    return DATA_ROOT / muni.slug / "roster.json"


def load_roster(muni: Municipality) -> Roster:
    """Roster = election-derived `roster.json` merged with manual overrides (overrides win)."""
    path = roster_path(muni)
    generated = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return Roster({**generated, **muni.roster_overrides})


def crawl_bodies(muni: Municipality, fetcher: Fetcher) -> list[dict]:
    url = muni.url(page="meeting_frames")
    bodies = parse_bodies(fetcher.get(url))
    for b in bodies:
        b["url"] = muni.url(page="meetings", id=b["id"])
    _write_json(DATA_ROOT / muni.slug / "bodies.json", bodies)
    return bodies


def crawl_roster(muni: Municipality, fetcher: Fetcher) -> dict[str, str]:
    """Build `data/<muni>/roster.json` (name->party) from election open data."""
    if not muni.election_id or not muni.election_municipality_code:
        raise ValueError(
            f"{muni.slug}: set election.id and election.municipality_code in the config"
        )
    roster = build_roster(fetcher, muni.election_id, muni.election_municipality_code)
    _write_json(roster_path(muni), roster)
    return roster


def is_in_term(meeting: dict, muni: Municipality) -> bool:
    """True for minutes (Pöytäkirja) whose date is within the roster's council term.
    Party attribution is only valid here — the roster is one election's candidates."""
    if meeting.get("doctype") != "Pöytäkirja":
        return False
    term_start = muni.election_term_start
    return not (term_start and (meeting.get("date") or "") < term_start)


def roster_coverage(muni: Municipality) -> tuple[int, list[str]]:
    """Return (matched, unmatched) voter names across in-term crawled meetings only."""
    roster = load_roster(muni)
    names: set[str] = set()
    meetings_dir = DATA_ROOT / muni.slug / "meetings"
    for path in meetings_dir.rglob("*.json"):
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if not is_in_term(meeting, muni):
            continue
        for item in meeting.get("items", []):
            for vote in item.get("votes", []):
                for outcome in ("jaa", "ei", "tyhja"):
                    names.update(vote.get(outcome, []))
    unmatched = sorted(n for n in names if roster.party(n) is None)
    return len(names) - len(unmatched), unmatched


def crawl_meeting(muni: Municipality, fetcher: Fetcher, meeting_id: str) -> dict:
    """Crawl one meeting and all its agenda items, attaching party tallies to votes."""
    roster = load_roster(muni)
    meeting_url = muni.url(page="meeting", id=meeting_id)
    meeting = parse_meeting(fetcher.get(meeting_url))
    meeting["id"] = meeting_id
    meeting["url"] = meeting_url

    for item in meeting["items"]:
        item_url = muni.url(page="meetingitem", id=item["id"])
        parsed = parse_item(fetcher.get(item_url))
        item["url"] = item_url
        item["decision"] = parsed["decision"]
        item["votes"] = parsed["votes"]
        for vi, vote in enumerate(item["votes"], 1):
            vote["parties"] = {
                outcome: roster.tally(vote[outcome]) for outcome in ("jaa", "ei", "tyhja")
            }
            # Integrity guard: named lists are paired positionally with the stated totals,
            # so a count-only or differently phrased vote can silently misattach. Flag any
            # vote whose parsed names don't match its totals rather than writing bad data.
            totals = vote.get("totals")
            if totals:
                lengths = {k: len(vote[k]) for k in ("jaa", "ei", "tyhja")}
                if lengths != totals:
                    vote["suspect"] = True
                    print(
                        f"  WARNING {item['id']} vote {vi}: names {lengths} != totals {totals}",
                        file=sys.stderr,
                    )

    body_slug = _slug(meeting.get("body") or "unknown")
    _write_json(DATA_ROOT / muni.slug / "meetings" / body_slug / f"{meeting_id}.json", meeting)
    return meeting


def crawl_body(
    muni: Municipality,
    fetcher: Fetcher,
    body_id: str,
    *,
    limit: int | None = None,
    force: bool = False,
) -> dict:
    """Crawl all meetings of one body (valtuusto, hallitus, a lautakunta, ...).

    Resumable: meetings already on disk are skipped unless `force`. `limit` crawls only the
    most recent N meetings (the list is newest-first).
    """
    page = fetcher.get(muni.url(page="meetings", id=body_id))
    info = parse_body_page(page)
    body_slug = _slug(info["body"] or f"body-{body_id}")
    meeting_ids = info["meeting_ids"]
    if limit is not None:
        meeting_ids = meeting_ids[:limit]

    crawled, skipped, vote_items = 0, 0, 0
    for mid in meeting_ids:
        out = DATA_ROOT / muni.slug / "meetings" / body_slug / f"{mid}.json"
        if out.exists() and not force:
            skipped += 1
            continue
        meeting = crawl_meeting(muni, fetcher, mid)
        crawled += 1
        vote_items += sum(1 for it in meeting["items"] if it["votes"])
    return {
        "body": info["body"],
        "body_id": body_id,
        "total_meetings": len(info["meeting_ids"]),
        "crawled": crawled,
        "skipped": skipped,
        "items_with_votes": vote_items,
    }


def _slug(name: str) -> str:
    import re
    import unicodedata

    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"
