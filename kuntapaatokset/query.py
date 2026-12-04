"""Motive-based position queries over the crawled decision record.

Answers "which parties have driven or resisted changes motivated by X" by returning the
**sourced record**, with a permalink per row — not a prediction and not a probability.

The design point that shapes everything here: whether a vote was *for* or *against* a motive is
a property of the (vote, motive) pair, not of the vote. The record shows that a party voted EI
and that EI meant "Kaurilan muutosehdotus"; only reading what Kaurila proposed says whether that
pushed toward or away from, say, nature preservation. So no computed figure is ever derived from
vote tallies. The one number this module computes, `initiative_drive`, counts signed initiatives
and dissents — evidence that is directional on its own, because an aloite's title states the
change its signatory wants and a dissent puts its filer on record against a decision.

Offline: reads `data/<muni>/meetings/` and never constructs a Fetcher.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

from .analysis import MIN_AGREE_N
from .config import Municipality
from .crawl import DATA_ROOT, load_rosters, roster_for_meeting
from .issues import classify_theme, norm_party
from .parse import parse_dissents

CONFIG_ROOT = Path(__file__).resolve().parent.parent / "config"
MOTIVES_PATH = CONFIG_ROOT / "motives.yaml"

# Where a motive's stems are matched. Deliberately excludes `selostus`: that is officer-written
# background, and an item whose only mention of a motive is in the background material was not
# argued on that basis by anyone.
SEARCH_SECTIONS = ("paatosehdotus", "paatos", "kasittely")

# Printed with every result, and carried as `_meta.caller_must` in JSON. The tool supplies
# record; turning record into a judgement is the caller's work, and these are the steps it takes.
CALLER_MUST = [
    "Read each item's proposals[].text against sections.paatosehdotus, the base proposal.",
    ("Decide whether that proposal moved toward or away from the motive — the record does not"
    " say, and a stem match only means the item mentions the motive."),
    "Only then map party -> side, via votes[].parties together with votes[].direction.",
    "Treat procedural_plain and unresolved as evidence not yet read, not as absence of one.",
    "Quote the permalink for any claim you publish.",
]


def load_motives() -> dict[str, dict]:
    """The reviewed motive taxonomy from `config/motives.yaml`."""
    if not MOTIVES_PATH.exists():
        return {}
    return yaml.safe_load(MOTIVES_PATH.read_text(encoding="utf-8")) or {}


def _compile(stems: list[str]) -> re.Pattern[str]:
    return re.compile("|".join(stems), re.IGNORECASE)


def _item_blob(item: dict) -> str:
    sections = item.get("sections") or {}
    parts = [item.get("title") or ""]
    parts += [sections.get(name) or "" for name in SEARCH_SECTIONS]
    return " ".join(parts)


def _matched_stems(stems: list[str], blob: str) -> list[str]:
    return [s for s in stems if re.search(s, blob, re.IGNORECASE)]


def _excerpt(pattern: re.Pattern[str], blob: str, width: int = 240) -> str | None:
    m = pattern.search(blob)
    if not m:
        return None
    start = max(0, m.start() - width // 3)
    return re.sub(r"\s+", " ", blob[start : start + width]).strip()


def build_bundle(
    muni: Municipality,
    *,
    motive: str | None = None,
    motive_text: str | None = None,
    theme: str | None = None,
    party: str | None = None,
    since: str | None = None,
    body: str | None = None,
    include_procedural: bool = True,
) -> dict:
    """The evidence bundle for one motive (and optional theme/party/date filters)."""
    motives = load_motives()
    if motive_text:
        stems = [s for s in re.split(r"\s*\|\s*", motive_text) if s]
        motive_key, label, stem_source = None, motive_text, "caller"
    elif motive:
        if motive not in motives:
            raise KeyError(
                f"unknown motive {motive!r}; known: {', '.join(sorted(motives))}"
                " (or pass --motive-text with your own stems)"
            )
        spec = motives[motive]
        stems = list(spec.get("stems") or [])
        motive_key, label, stem_source = motive, spec.get("label") or motive, "taxonomy"
    else:
        raise KeyError("pass --motive <key> or --motive-text <stems>")
    pattern = _compile(stems)

    rosters = load_rosters(muni)
    root = DATA_ROOT / muni.slug / "meetings"
    paths = sorted(root.glob(f"{body}/*.json" if body else "*/*.json"))

    items: list[dict] = []
    initiatives: list[dict] = []
    dissents: list[dict] = []
    procedural_plain: list[dict] = []
    unresolved: list[dict] = []
    coverage = {"parsed": 0, "agent": 0, "unresolved": 0}
    suspect_votes = 0
    repaired_items = 0
    roster_parties: set[str] = set()

    for path in paths:
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if since and (meeting.get("date") or "") < since:
            continue
        roster = roster_for_meeting(muni, rosters, meeting)
        if roster:
            roster_parties.update(norm_party(p) for p in roster.parties())

        for item in meeting.get("items", []):
            blob = _item_blob(item)
            hits = _matched_stems(stems, blob)
            if not hits:
                continue
            item_theme = classify_theme(item.get("title"), item.get("decision"))
            if theme and item_theme != theme:
                continue

            base = {
                "id": item["id"],
                "date": meeting.get("date"),
                "body": meeting.get("body"),
                "title": item.get("title"),
                "url": item.get("url"),
                "theme": item_theme,
                "theme_suggested": True,
                "matched_stems": hits,
                "excerpt": _excerpt(pattern, blob),
            }

            rows = []
            for index, vote in enumerate(item.get("votes") or [], 1):
                direction = vote.get("direction")
                # Normalize the per-party tallies to the same codes as `bundle["parties"]` and
                # the proposal/initiative rows. The roster spells one group both "pro yl" and
                # "prok", so an un-normalized key makes --party filter the evidence types on
                # different spellings and silently drop the mismatched ones.
                tallies = {
                    outcome: {
                        norm_party(code): n
                        for code, n in ((vote.get("parties") or {}).get(outcome) or {}).items()
                    }
                    for outcome in ("jaa", "ei", "tyhja")
                }
                rows.append(
                    {
                        "round": index,
                        "totals": vote.get("totals"),
                        "parties": tallies,
                        "suspect": bool(vote.get("suspect")),
                        "direction": direction,
                    }
                )

            proposals = [
                {**p, "party": norm_party(p.get("party") or "tuntematon")}
                for p in item.get("proposals") or []
            ]

            initiative = item.get("initiative")
            init_row = None
            if initiative:
                init_party = norm_party(
                    initiative.get("party")
                    or (roster.party(initiative["name"]) if roster and initiative.get("name") else None)
                    or "tuntematon"
                )
                init_row = {
                    "ref": initiative.get("ref"),
                    "name": initiative.get("name"),
                    "party": init_party,
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "date": meeting.get("date"),
                    "theme": item_theme,
                }

            dissent_rows = [
                {
                    **{k: base[k] for k in ("id", "title", "url", "date")},
                    **d,
                    "parties": [norm_party(p) for p in d["parties"]],
                }
                for d in parse_dissents(" ".join((item.get("sections") or {}).values()))
            ]

            # Apply --party to every evidence type before deciding whether the item is in scope.
            # Filtering votes and proposals first and returning early used to skip the
            # initiative and dissent blocks entirely, so a party's own signed initiatives
            # vanished from its own filtered query and `initiative_drive` reported a share
            # computed from a fraction of the record.
            if party:
                proposals = [p for p in proposals if p["party"] == party]
                rows = [
                    r for r in rows
                    if any(party in r["parties"][outcome] for outcome in ("jaa", "ei", "tyhja"))
                ]
                if init_row and init_row["party"] != party:
                    init_row = None
                dissent_rows = [d for d in dissent_rows if party in d["parties"]]
                if not (rows or proposals or init_row or dissent_rows):
                    continue

            # Counted only for items that survive the filter, so `coverage` and the buckets
            # describe the result actually returned rather than the unfiltered corpus.
            kept_rows = []
            for row in rows:
                direction = row["direction"]
                if row["suspect"]:
                    suspect_votes += 1
                if direction:
                    coverage["agent" if direction.get("source") == "agent" else "parsed"] += 1
                else:
                    coverage["unresolved"] += 1
                    unresolved.append({**base, "round": row["round"]})
                if direction and direction.get("kind") == "procedural_plain":
                    procedural_plain.append({**base, "round": row["round"]})
                    if not include_procedural:
                        continue
                kept_rows.append(row)

            if item.get("text_encoding") == "repaired":
                repaired_items += 1
            items.append({**base, "votes": kept_rows, "proposals": proposals})
            if init_row:
                initiatives.append(init_row)
            dissents.extend(dissent_rows)

    drive = _initiative_drive(initiatives, dissents, roster_parties)
    return {
        "municipality": muni.slug,
        "motive": motive_key,
        "motive_label": label,
        "stems": stems,
        "stem_source": stem_source,
        "filters": {"theme": theme, "party": party, "since": since, "body": body,
                    "include_procedural": include_procedural},
        "matched_items": len(items),
        "parties": sorted(roster_parties | set(drive)),
        "items": items,
        "initiatives": initiatives,
        "dissents": dissents,
        "procedural_plain": {"count": len(procedural_plain), "items": procedural_plain},
        "unresolved": {
            "count": len(unresolved),
            "reason": "no äänestysjärjestys could be read for this round",
            "items": unresolved,
        },
        "initiative_drive": drive,
        "coverage": coverage,
        "caveats": _caveats(coverage, suspect_votes, repaired_items, stem_source),
        "_meta": {"caller_must": CALLER_MUST},
    }


def _initiative_drive(
    initiatives: list[dict], dissents: list[dict], roster_parties: set[str]
) -> dict[str, dict]:
    """Per-party share of the directional evidence in the matched set.

    Counts signed initiatives and dissents only. Votes are excluded by construction, not by
    filtering: direction relative to a motive is not a property of a vote, so a vote cannot be
    summed into a figure without asserting something the record does not say.

    Read this as "who has driven change in this area", not "who supports the motive" — an
    initiative to increase logging matches the nature stems while opposing preservation.
    """
    counts: dict[str, dict] = {}
    for party in roster_parties:
        counts[party] = {"initiatives": 0, "dissents": 0}
    for record in initiatives:
        counts.setdefault(record["party"], {"initiatives": 0, "dissents": 0})["initiatives"] += 1
    for record in dissents:
        for party in set(record["parties"]) or {"tuntematon"}:
            counts.setdefault(party, {"initiatives": 0, "dissents": 0})["dissents"] += 1

    total = sum(c["initiatives"] + c["dissents"] for c in counts.values())
    out = {}
    for party, c in sorted(counts.items()):
        n = c["initiatives"] + c["dissents"]
        out[party] = {
            "n": n,
            "initiatives": c["initiatives"],
            "dissents": c["dissents"],
            "share": round(n / total, 3) if total else None,
            "low_n": n < MIN_AGREE_N,
        }
    return out


def _caveats(coverage: dict, suspect: int, repaired: int, stem_source: str) -> list[str]:
    out = [
        "Theme tags are machine suggestions requiring review.",
        "A stem match means the item mentions the motive, not that anyone argued for it.",
        f"initiative_drive counts initiatives and dissents only; †low_n marks n < {MIN_AGREE_N}.",
    ]
    if coverage["unresolved"]:
        out.append(
            f"{coverage['unresolved']} vote round(s) have no readable äänestysjärjestys; "
            "their JAA/EI cannot be given a direction and must not be read as one."
        )
    if suspect:
        out.append(f"⚠ {suspect} vote(s) failed the name/total integrity check.")
    if repaired:
        out.append(f"{repaired} item(s) had mac_roman-mangled text repaired on read.")
    if stem_source == "caller":
        out.append("Stems were supplied by the caller and are not a reviewed taxonomy.")
    return out


def render_text(bundle: dict) -> str:
    """Human-readable rendering of the bundle for terminal use."""
    lines = [
        (f"{bundle['motive_label']}  ({bundle['municipality']}, "
        f"stems: {bundle['stem_source']})"),
        (f"{bundle['matched_items']} matching item(s); "
        f"direction parsed {bundle['coverage']['parsed']}, "
        f"agent {bundle['coverage']['agent']}, "
        f"unresolved {bundle['coverage']['unresolved']}"),
        "",
        "initiative_drive — signed initiatives and dissents only, never votes:",
    ]
    for party, row in sorted(
        bundle["initiative_drive"].items(), key=lambda kv: (-kv[1]["n"], kv[0])
    ):
        flag = " †" if row["low_n"] else ""
        lines.append(
            f"  {party:<12} n={row['n']:<3} aloitteet={row['initiatives']:<3} "
            f"eriävät={row['dissents']:<3} osuus={row['share']}{flag}"
        )

    lines += ["", f"Items ({bundle['matched_items']}):"]
    for item in bundle["items"]:
        lines.append(f"  {item['date']} {item['body']} § {item['id']} — {item['title']}")
        lines.append(f"    {item['url']}")
        for p in item["proposals"]:
            text = (p.get("text") or "")[:120]
            lines.append(f"    ehdotus: {p['proposer']} ({p['party']}) {p['kind']}: {text}")
        for v in item["votes"]:
            d = v["direction"]
            mark = " ⚠" if v["suspect"] else ""
            if d:
                lines.append(
                    f"    kierros {v['round']}{mark}: JAA = {d['jaa_label']} "
                    f"| EI = {d['ei_label']}  [{d['kind']}, {d['source']}]"
                )
                lines.append(f"      {v['totals']}  {v['parties']}")
            else:
                lines.append(
                    f"    kierros {v['round']}{mark}: äänestysjärjestys ei luettavissa — "
                    f"suuntaa ei voi päätellä. {v['totals']}"
                )

    if bundle["initiatives"]:
        lines += ["", f"Aloitteet ({len(bundle['initiatives'])}):"]
        for i in bundle["initiatives"]:
            lines.append(f"  {i['date']} {i['party']:<10} {i['ref'] or '-'} {i['title']}")
            lines.append(f"    {i['url']}")
    if bundle["dissents"]:
        lines += ["", f"Eriävät mielipiteet ({len(bundle['dissents'])}):"]
        for d in bundle["dissents"]:
            lines.append(f"  {d['date']} {','.join(d['parties']) or '-'}: {d['window'][:140]}")
            lines.append(f"    {d['url']}")

    lines += ["", f"procedural_plain: {bundle['procedural_plain']['count']} round(s)"]
    lines.append(
        f"unresolved: {bundle['unresolved']['count']} round(s) — {bundle['unresolved']['reason']}"
    )
    lines += ["", "Caveats:"] + [f"  - {c}" for c in bundle["caveats"]]
    lines += ["", "The caller must:"] + [f"  {n}. {s}" for n, s in enumerate(CALLER_MUST, 1)]
    return "\n".join(lines)


def add_parser(sub, common) -> None:
    p = sub.add_parser(
        "query", parents=[common],
        help="sourced evidence bundle for a motive: who has driven changes like this (offline)",
    )
    p.add_argument("--motive", default=None, help="key from config/motives.yaml")
    p.add_argument("--motive-text", default=None, help="your own Finnish stems, |-separated")
    p.add_argument("--theme", default=None, help="restrict to one issues.py theme tag")
    p.add_argument("--party", default=None, help="restrict to one party code")
    p.add_argument("--since", default=None, help="meetings on or after YYYY-MM-DD")
    p.add_argument("--body", default=None, help="body slug under data/<muni>/meetings/")
    p.add_argument(
        "--no-procedural", action="store_true",
        help="drop rounds that are purely procedural with no stated rationale",
    )
    p.add_argument("--list-motives", action="store_true", help="print the motive taxonomy and exit")
    p.add_argument("--json", action="store_true", help="emit the bundle as JSON")


def run(muni: Municipality, args) -> int:
    if getattr(args, "list_motives", False):
        for key, spec in sorted(load_motives().items()):
            print(f"{key:26} {spec.get('label','')}  ({len(spec.get('stems') or [])} stems)")
        return 0
    try:
        bundle = build_bundle(
            muni,
            motive=args.motive,
            motive_text=args.motive_text,
            theme=args.theme,
            party=args.party,
            since=args.since,
            body=args.body,
            include_procedural=not args.no_procedural,
        )
    except KeyError as exc:
        print(exc.args[0], file=sys.stderr)
        return 2
    print(json.dumps(bundle, ensure_ascii=False, indent=2) if args.json else render_text(bundle))
    return 0
