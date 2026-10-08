"""CLI: `python -m kuntapaatokset <command>`.

Commands:
  bodies  --municipality kirkkonummi
  meeting --municipality kirkkonummi --id 20262253
"""

from __future__ import annotations

import argparse
import sys

from . import config, person, poles, query, show
from .analysis import write_report
from .crawl import (
    crawl_bodies,
    crawl_body,
    crawl_meeting,
    crawl_roster,
    reparse,
    roster_coverage,
)
from .http import Fetcher
from .issues import write_scaffold


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-m", "--municipality", default="kirkkonummi", help="config slug or path")
    common.add_argument("--cache-dir", default=".cache")
    common.add_argument("--force", action="store_true", help="ignore cache, refetch")

    parser = argparse.ArgumentParser(prog="kuntapaatokset")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("bodies", parents=[common], help="crawl the list of decision-making bodies")

    p_meeting = sub.add_parser("meeting", parents=[common], help="crawl one meeting and its items")
    p_meeting.add_argument("--id", required=True, help="meeting id, e.g. 20262253")

    p_body = sub.add_parser("body", parents=[common], help="crawl all meetings of one body")
    p_body.add_argument("--id", required=True, help="body id from `bodies` (e.g. 1=valtuusto, 2=hallitus)")
    p_body.add_argument("--limit", type=int, default=None, help="only the most recent N meetings")

    sub.add_parser(
        "roster", parents=[common], help="build name->party roster from election open data"
    )

    sub.add_parser(
        "analyze", parents=[common], help="party-behavior report over crawled votes (offline)"
    )

    sub.add_parser(
        "persons", parents=[common],
        help="voter -> vaalit.fi candidacy join table, data/<muni>/persons.json (offline)"
    )

    sub.add_parser(
        "issues", parents=[common],
        help="deterministic issue/theme scaffold for the 'what parties drive' report (offline)"
    )

    p_reparse = sub.add_parser(
        "reparse", parents=[common],
        help="re-derive item fields from cached pages, no network (offline)"
    )
    p_reparse.add_argument("--body", default=None, help="only this body slug under data/*/meetings/")
    p_reparse.add_argument("--limit", type=int, default=None, help="only the most recent N meetings")
    p_reparse.add_argument("--dry-run", action="store_true", help="report, write nothing")

    query.add_parser(sub, common)
    person.add_parser(sub, common)
    show.add_parsers(sub, common)
    poles.add_parser(sub, common)

    args = parser.parse_args(argv)
    muni = config.load(args.municipality)

    if args.command == "show":
        return show.run(muni, args)  # offline: never constructs a Fetcher

    if args.command == "query":
        return query.run(muni, args)  # offline: reads data/ only

    if args.command == "poles":
        return poles.run(muni, args)  # offline: reads data/ and config/ only

    if args.command == "person":
        return person.run(muni, args)  # offline: data/ plus the cache, read-only

    if args.command == "reparse":
        # Also offline: reads .cache/ only, so a missing page is an error, never a fetch.
        stats = reparse(
            muni, cache_dir=args.cache_dir, body=args.body, limit=args.limit,
            dry_run=args.dry_run,
        )
        print(
            f"{stats['meetings']} meetings, {stats['items']} items reparsed; "
            f"{stats['written']} files written, {stats['unchanged']} unchanged, "
            f"{stats['misses']} cache misses"
        )
        return 1 if stats["misses"] else 0

    fetcher = Fetcher(cache_dir=args.cache_dir)
    if args.force:
        _orig = fetcher.get
        fetcher.get = lambda url, **kw: _orig(url, force=True)  # type: ignore[method-assign]

    if args.command == "bodies":
        bodies = crawl_bodies(muni, fetcher)
        print(f"{len(bodies)} bodies for {muni.slug}:")
        for b in bodies:
            print(f"  {b['id']:>7}  {b['name']}")

    elif args.command == "roster":
        built = crawl_roster(muni, fetcher)
        for election, roster in built.items():
            print(f"  {election} (code {muni.area_code(election)}): {len(roster)} candidates"
                  f" -> data/{muni.slug}/roster-{election}.json")
        matched, unmatched = roster_coverage(muni)
        total = matched + len(unmatched)
        if total:
            print(f"coverage on crawled in-term meetings: {matched}/{total} voter names matched")
            for name in unmatched:
                print(f"  UNMATCHED: {name}")

    elif args.command == "persons":
        from . import persons

        path, data = persons.write(muni)
        print(f"  {path}: {data['_meta']['counts']}")

    elif args.command == "analyze":
        report, md_path = write_report(muni)
        rng = report["date_range"]
        span = f" ({rng[0]}–{rng[1]})" if rng else ""
        print(f"{report['meetings']} meetings{span}, {report['roll_call_votes']} roll-call votes"
              f" -> {md_path.relative_to(md_path.parents[2])}")
        for r in report["parties"]:
            c = r["cast"]
            coh = "—" if r["cohesion"] is None else f"{r['cohesion']:.2f}"
            print(f"  {r['party']:>11}: {r['roll_calls']:>2} votes  "
                  f"JAA {c['jaa']:>2} / EI {c['ei']:>2} / TYHJÄ {c['tyhja']:>2}  cohesion {coh}")
        inits = report.get("initiatives_by_party") or {}
        if inits:
            print(f"initiatives ({len(report.get('initiatives') or [])}): "
                  + ", ".join(f"{p} {n}" for p, n in inits.items()))

    elif args.command == "issues":
        scaffold, md_path = write_scaffold(muni)
        rng = scaffold["date_range"]
        span = f" ({rng[0]}–{rng[1]})" if rng else ""
        print(f"issue scaffold{span}: {scaffold['roll_call_votes']} roll-call votes, "
              f"{len(scaffold['theme_taxonomy'])} themes -> {md_path.relative_to(md_path.parents[2])}")
        print("  votes per theme (machine-suggested tags, review before use):")
        for theme, n in scaffold["votes_per_theme"].items():
            ini = scaffold["initiatives_per_theme"].get(theme, 0)
            print(f"    {theme:>34}: {n:>3} votes, {ini:>2} initiatives")

    elif args.command == "body":
        summary = crawl_body(muni, fetcher, args.id, limit=args.limit, force=args.force)
        print(f"{summary['body']} (id {summary['body_id']}): {summary['total_meetings']} meetings")
        print(f"  crawled {summary['crawled']}, skipped {summary['skipped']} (already on disk), "
              f"{summary['items_with_votes']} agenda items with votes")

    elif args.command == "meeting":
        meeting = crawl_meeting(muni, fetcher, args.id)
        print(f"{meeting['body']} — {meeting['doctype']} {meeting['date']} (id {meeting['id']})")
        print(f"{len(meeting['items'])} agenda items")
        for item in meeting["items"]:
            marker = f"  [{len(item['votes'])} vote(s)]" if item["votes"] else ""
            print(f"  § {item['ordinal']}: {item['title'][:70]}{marker}")
            for i, vote in enumerate(item["votes"], 1):
                t = vote.get("totals", {})
                print(f"      vote {i}: JAA {t.get('jaa')} / EI {t.get('ei')} / TYHJÄ {t.get('tyhja')}")
                for outcome in ("jaa", "ei", "tyhja"):
                    parties = {k: v for k, v in vote["parties"][outcome].items() if k != "tuntematon"}
                    if parties:
                        print(f"        {outcome.upper()} by party: {parties}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
