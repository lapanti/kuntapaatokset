"""High-level crawl operations that combine fetch + parse and write JSON to `data/`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .config import Municipality
from .http import Fetcher
from .parse import parse_bodies, parse_item, parse_meeting
from .roster import Roster

DATA_ROOT = Path(__file__).resolve().parent.parent / "data"


def _write_json(path: Path, obj: dict | list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def crawl_bodies(muni: Municipality, fetcher: Fetcher) -> list[dict]:
    url = muni.url(page="meeting_frames")
    bodies = parse_bodies(fetcher.get(url))
    for b in bodies:
        b["url"] = muni.url(page="meetings", id=b["id"])
    _write_json(DATA_ROOT / muni.slug / "bodies.json", bodies)
    return bodies


def crawl_meeting(muni: Municipality, fetcher: Fetcher, meeting_id: str) -> dict:
    """Crawl one meeting and all its agenda items, attaching party tallies to votes."""
    roster = Roster(muni.roster)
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


def _slug(name: str) -> str:
    import re
    import unicodedata

    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"
