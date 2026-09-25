"""Offline reader for crawled meetings. No network, ever.

The crawl commands (`meeting`, `body`) fetch; this one only reads what is already under
data/<muni>/meetings/. It exists so an agent that needs one decision does not refetch the
Dynasty page — the parsed record is already on disk, and the other repos are told to come
here rather than WebFetch oncloudos.

Honesty constraint from CLAUDE.md, enforced by the output format: JAA/EI is defined per
vote by the äänestysjärjestys, so this prints raw JAA/EI/TYHJÄ counts and names and never
labels a side "for" or "against". Votes the parser flagged are marked ⚠. Every item carries
its permalink so the primary record can be checked.

CLI: python3 -m kuntapaatokset show <subcommand>
  meeting --id <id> [--item N] [--votes]   one meeting, its items, optionally the roll calls
  find [--body slug] [--since d] [--date d] [--title text] [--limit N]
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import Municipality
from .crawl import DATA_ROOT, load_rosters, roster_for_meeting


def _meetings_dir(muni: Municipality) -> Path:
    return DATA_ROOT / muni.slug / "meetings"


def _iter_meeting_paths(muni: Municipality, body: str | None = None):
    root = _meetings_dir(muni)
    if not root.exists():
        return []
    paths = sorted(root.rglob("*.json"))
    if body:
        paths = [p for p in paths if body.lower() in p.parent.name.lower()]
    return paths


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def find_meeting(muni: Municipality, meeting_id: str) -> tuple[Path, dict] | None:
    for path in _iter_meeting_paths(muni):
        if path.stem == meeting_id:
            return path, _load(path)
    # An item id like 20262395-4 names its meeting.
    base = meeting_id.split("-")[0]
    for path in _iter_meeting_paths(muni):
        if path.stem == base:
            return path, _load(path)
    return None


def _party_line(vote: dict, roster) -> str:
    """Per-party JAA/EI/TYHJÄ, from the stored breakdown or recomputed from names."""
    parties = vote.get("parties")
    if not isinstance(parties, dict):
        return ""
    # Stored shape is {outcome: {party: n}}; invert to {party: {outcome: n}}.
    by_party: dict[str, dict[str, int]] = {}
    for outcome in ("jaa", "ei", "tyhja"):
        for party, n in (parties.get(outcome) or {}).items():
            by_party.setdefault(party, {})[outcome] = n
    if not by_party:
        return ""
    out = []
    for party, counts in sorted(by_party.items(), key=lambda kv: -sum(kv[1].values())):
        bits = "/".join(f"{counts.get(o, 0)}" for o in ("jaa", "ei", "tyhja"))
        out.append(f"{party} {bits}")
    return "      per party (JAA/EI/TYHJÄ): " + ", ".join(out)


def _print_votes(item: dict, roster, names: bool) -> None:
    for i, vote in enumerate(item.get("votes") or [], 1):
        totals = vote.get("totals") or {
            o: len(vote.get(o) or []) for o in ("jaa", "ei", "tyhja")
        }
        flag = "  ⚠ parser flagged this vote" if vote.get("suspect") else ""
        print(f"      vote {i}: JAA {totals.get('jaa')} / EI {totals.get('ei')} "
              f"/ TYHJÄ {totals.get('tyhja')}{flag}")
        # What JAA and EI meant in this round. Printed unconditionally, including when it is
        # unknown: a bare 41/10 tally with no marker is exactly the reading this repo forbids,
        # and silence here would let a caller assume JAA was "for".
        d = vote.get("direction")
        if d:
            print(f"        JAA = {d.get('jaa_label')}")
            print(f"        EI  = {d.get('ei_label')}")
            print(f"        ({d.get('kind')}, lähde: {d.get('source')}"
                  + (f", voitti: {d['winner'].upper()}" if d.get("winner") else "")
                  + ")")
            if d.get("rationale"):
                print(f"        peruste: {d['rationale'][:220]}")
        else:
            print("        äänestysjärjestys ei luettavissa — suuntaa ei voi päätellä")
        line = _party_line(vote, roster)
        if line:
            print(line)
        if names:
            for outcome in ("jaa", "ei", "tyhja"):
                who = vote.get(outcome) or []
                if who:
                    print(f"        {outcome.upper()}: " + ", ".join(who))


def cmd_meeting(muni: Municipality, args) -> int:
    hit = find_meeting(muni, args.id)
    if not hit:
        print(f"meeting {args.id} is not on disk under {_meetings_dir(muni).relative_to(DATA_ROOT.parent)}/.")
        print(f"Crawl it first: python3 -m kuntapaatokset meeting --id {args.id.split('-')[0]}")
        return 1
    path, meeting = hit
    if args.json:
        print(json.dumps(meeting, ensure_ascii=False, indent=1))
        return 0
    roster = roster_for_meeting(muni, load_rosters(muni), meeting)
    print(f"{meeting.get('body')} — {meeting.get('doctype')} {meeting.get('date')} (id {meeting.get('id')})")
    print(f"source: {meeting.get('url')}")
    print(f"file:   {path}")
    items = meeting.get("items") or []
    if args.item:
        items = [it for it in items if str(it.get("ordinal")) == str(args.item) or it.get("id") == args.item]
        if not items:
            print(f"no item {args.item!r} in this meeting ({len(meeting.get('items') or [])} items)")
            return 1
    print(f"{len(items)} agenda item(s)")
    for item in items:
        votes = item.get("votes") or []
        marker = f"  [{len(votes)} roll-call vote(s)]" if votes else ""
        print(f"\n  § {item.get('ordinal')} ({item.get('id')}): {item.get('title')}{marker}")
        print(f"    {item.get('url')}")
        decision = (item.get("decision") or "").strip()
        if decision:
            body = decision if (args.item or args.full) else (decision[:600] + ("…" if len(decision) > 600 else ""))
            print("    decision: " + body.replace("\n", "\n    "))
        for p in item.get("proposals") or []:
            text = (p.get("text") or "").strip()
            if not (args.item or args.full):
                text = text[:200] + ("…" if len(text) > 200 else "")
            print(f"    ehdotus: {p.get('proposer')} ({p.get('party')}) {p.get('kind')}"
                  + (f": {text}" if text else ""))
        sections = item.get("sections") or {}
        if sections and (args.item or args.full):
            for name, body in sections.items():
                if name == "paatos":
                    continue  # already printed as `decision`
                print(f"    {name}: " + body.replace("\n", "\n      "))
        elif sections:
            print("    sections: " + ", ".join(sections))
        if votes and (args.votes or args.item):
            _print_votes(item, roster, names=args.names)
    if not args.votes and not args.item and any(it.get("votes") for it in items):
        print("\n--votes prints the roll calls, --names the individual voters. "
              "JAA/EI is set per vote by the äänestysjärjestys — it is not 'for'/'against'.")
    return 0


def cmd_find(muni: Municipality, args) -> int:
    rows = []
    for path in _iter_meeting_paths(muni, args.body):
        m = _load(path)
        if args.date and m.get("date") != args.date:
            continue
        if args.since and (m.get("date") or "") < args.since:
            continue
        if args.doctype and (m.get("doctype") or "") != args.doctype:
            continue
        if args.title and args.title.lower() not in (m.get("title") or "").lower():
            continue
        votes = sum(len(it.get("votes") or []) for it in m.get("items") or [])
        rows.append({"date": m.get("date") or "", "id": m.get("id"), "body": m.get("body"),
                     "doctype": m.get("doctype"), "items": len(m.get("items") or []),
                     "votes": votes, "url": m.get("url")})
    rows.sort(key=lambda r: r["date"], reverse=True)
    total = len(rows)
    rows = rows[: args.limit]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    if not rows:
        print("(no meetings on disk match)")
        return 0
    print(f"{'date':<11} {'id':<12} {'doctype':<12} {'items':>5} {'votes':>5}  body")
    print("-" * 78)
    for r in rows:
        print(f"{r['date']:<11} {str(r['id']):<12} {str(r['doctype'] or ''):<12} "
              f"{r['items']:>5} {r['votes']:>5}  {r['body']}")
    print(f"\n{len(rows)} of {total}. `show meeting --id <id>` for one meeting.")
    return 0


def add_parsers(sub, common) -> None:
    """Registers `show` and its subcommands on the main parser."""
    p = sub.add_parser("show", parents=[common],
                       help="read crawled meetings from disk (offline, no fetch)")
    inner = p.add_subparsers(dest="show_command", required=True)

    m = inner.add_parser("meeting", help="one meeting, its items and roll calls")
    m.add_argument("--id", required=True, help="meeting id (20262395) or item id (20262395-4)")
    m.add_argument("--item", help="only this ordinal or item id; prints the full decision text")
    m.add_argument("--votes", action="store_true", help="print roll-call totals and party split")
    m.add_argument("--names", action="store_true", help="also print individual voters")
    m.add_argument("--full", action="store_true", help="do not truncate decision texts")
    m.add_argument("--json", action="store_true")

    f = inner.add_parser("find", help="list crawled meetings")
    f.add_argument("--body", help="body slug substring, e.g. kuntakehityksen")
    f.add_argument("--date", help="exact date YYYY-MM-DD")
    f.add_argument("--since", help="date >= this")
    f.add_argument("--doctype", help="Pöytäkirja | Esityslista")
    f.add_argument("--title", help="substring of the meeting title")
    f.add_argument("--limit", type=int, default=30)
    f.add_argument("--json", action="store_true")


def run(muni: Municipality, args) -> int:
    if args.show_command == "meeting":
        return cmd_meeting(muni, args)
    if args.show_command == "find":
        return cmd_find(muni, args)
    return 2
