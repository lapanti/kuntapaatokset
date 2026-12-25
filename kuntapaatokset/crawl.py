"""High-level crawl operations that combine fetch + parse and write JSON to `data/`.

The portal-specific part — URLs, page layouts, how an item document is turned into the parsed
dict `apply_item` consumes — lives in an engine (`OncloudosEngine` here, `ktweb.Engine`).
Everything after that, from roster attribution to the integrity guard on vote totals, is
shared, so every engine writes the same record.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urljoin

import requests

from . import cloudnc, ktweb, prosevotes, seatgrid
from .config import Municipality
from .elections import build_roster_and_candidates
from .http import Fetcher, cache_path
from .http import cached_bytes as cache_read_bytes
from .parse import (
    iso_date,
    parse_bodies,
    parse_body_page,
    parse_initiative,
    parse_item,
    parse_meeting,
    parse_participants,
)
from .roster import Roster, genitive_candidates, normalize
from .votepdf import is_vote_attachment, parse_vote_pdf, pdf_text, report_meeting_date

# Where the record is read from and written to: `$KUNTAPAATOKSET_DATA` when set (a dataset kept
# in another repository or volume), else `data/` in this checkout.
DATA_ROOT = Path(os.environ.get("KUNTAPAATOKSET_DATA") or Path(__file__).resolve().parent.parent / "data")


class OncloudosEngine:
    """Dynasty/CloudOS: `DREQUEST.PHP?page=…&id=…` pages, parsed by `parse`.

    In every engine the two list pages, `bodies` and `body_page`, are read past the cache: a new
    body or meeting shows up only there, so a cached copy hides it.
    """

    def bodies(self, muni: Municipality, fetcher: Fetcher) -> list[dict]:
        bodies = parse_bodies(fetcher.get(muni.url(page="meeting_frames"), force=True))
        for b in bodies:
            b["url"] = muni.url(page="meetings", id=b["id"])
        return bodies

    def body_page(self, muni: Municipality, fetcher: Fetcher, body_id: str) -> dict:
        return parse_body_page(fetcher.get(muni.url(page="meetings", id=body_id), force=True))

    def meeting(self, muni: Municipality, fetcher: Fetcher, meeting_id: str) -> dict:
        url = muni.url(page="meeting", id=meeting_id)
        meeting = parse_meeting(fetcher.get(url))
        meeting["url"] = url
        return meeting

    def item_url(self, muni: Municipality, item: dict) -> str:
        return muni.url(page="meetingitem", id=item["id"])

    def item_sources(self, muni: Municipality, item: dict, read_text, read_bytes) -> dict | None:
        """The item page, or None when it is unavailable (reparse: not cached)."""
        page = read_text(self.item_url(muni, item))
        return None if page is None else {"page": page}

    def parse_item(self, muni: Municipality, sources: dict, meeting: dict) -> dict:
        return parse_item(sources["page"], meeting_date=meeting.get("date"))

    def participants(
        self, muni: Municipality, meeting: dict, read_text, read_bytes=None
    ) -> list[tuple[str, str]] | None:
        """The meeting page's Osallistujat rows, or None when the page is unavailable."""
        page = read_text(meeting.get("url") or muni.url(page="meeting", id=meeting["id"]))
        return None if page is None else parse_participants(page)


def engine_for(muni: Municipality):
    if muni.engine == "ktweb":
        return ktweb.Engine()
    if muni.engine == "cloudnc":
        return cloudnc.Engine()
    return OncloudosEngine()


def _write_json(path: Path, obj: dict | list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Through a temporary file, so an interrupted run never leaves half a JSON behind.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def roster_path(muni: Municipality, election: str) -> Path:
    return DATA_ROOT / muni.slug / f"roster-{election}.json"


def candidates_path(muni: Municipality, election: str) -> Path:
    return DATA_ROOT / muni.slug / f"candidates-{election}.json"


def load_candidates(muni: Municipality) -> dict[str, dict[str, list[dict]]]:
    """{election: {name: [candidacy, …]}} from `candidates-<election>.json`, `{}` per missing
    file (run `roster` to build them)."""
    out: dict[str, dict[str, list[dict]]] = {}
    for term in muni.terms:
        path = candidates_path(muni, term.election)
        out[term.election] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return out


def load_term_maps(muni: Municipality) -> dict[str, dict[str, str]]:
    """Raw name->party maps per election id (no overrides, no fallback)."""
    maps: dict[str, dict[str, str]] = {}
    for term in muni.terms:
        path = roster_path(muni, term.election)
        maps[term.election] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return maps


def load_rosters(muni: Municipality) -> dict[str, Roster]:
    """Per-term rosters. Each is layered: the meeting term's own candidates win, then a
    fall-back to every term's candidates merged, then manual overrides on top.

    The fallback covers people who serve across a term boundary — e.g. the 2021-term hallitus
    keeps meeting into mid-2025 until the new one is appointed, so 2025-term meetings contain
    2021 councillors. It is switcher-safe: a party-switcher is present in their own term's map
    (which wins), so fallback is only ever consulted for names absent from the meeting's term."""
    maps = load_term_maps(muni)
    merged: dict[str, str] = {}
    for term in reversed(muni.terms):  # oldest first; own-term map re-applied on top below
        merged.update(maps[term.election])
    return {
        term.election: Roster({**merged, **maps[term.election], **muni.roster_overrides})
        for term in muni.terms
    }


def roster_for_meeting(muni: Municipality, rosters: dict[str, Roster], meeting: dict) -> Roster | None:
    """The roster of the meeting's council term, or None if the date predates every term."""
    term = muni.term_for_date(meeting.get("date"))
    return rosters.get(term.election) if term else None


def crawl_bodies(muni: Municipality, fetcher: Fetcher) -> list[dict]:
    bodies = engine_for(muni).bodies(muni, fetcher)
    _write_json(DATA_ROOT / muni.slug / "bodies.json", bodies)
    return bodies


def crawl_roster(muni: Municipality, fetcher: Fetcher) -> dict[str, dict[str, str]]:
    """Build one roster per term: `data/<muni>/roster-<election>.json` from election data."""
    if not muni.terms:
        raise ValueError(f"{muni.slug}: set terms[] in the config")
    built: dict[str, dict[str, str]] = {}
    for term in muni.terms:
        code = muni.area_code(term.election)
        roster, candidates = build_roster_and_candidates(fetcher, term.election, code)
        _write_json(roster_path(muni, term.election), roster)
        _write_json(candidates_path(muni, term.election), candidates)
        built[term.election] = roster
    return built


def is_in_term(meeting: dict, muni: Municipality) -> bool:
    """True for minutes (Pöytäkirja) whose date falls in a known council term — the only
    meetings where party attribution is valid (each roster is one election's candidates)."""
    if meeting.get("doctype") != "Pöytäkirja":
        return False
    return muni.term_for_date(meeting.get("date")) is not None


def roster_coverage(muni: Municipality) -> tuple[int, list[str]]:
    """Return (matched, unmatched) distinct voter names across in-term meetings, each checked
    against its own term's roster (so a party-switcher isn't matched by the wrong term). A name
    unmatched in any of its meetings counts as unmatched."""
    rosters = load_rosters(muni)
    seen: set[str] = set()
    unmatched: set[str] = set()
    for path in (DATA_ROOT / muni.slug / "meetings").rglob("*.json"):
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if not is_in_term(meeting, muni):
            continue
        roster = roster_for_meeting(muni, rosters, meeting) or Roster({})
        for item in meeting.get("items", []):
            for vote in item.get("votes", []):
                for outcome in ("jaa", "ei", "tyhja"):
                    # Same attribution as the tallies: a voter the report itself gives a party
                    # (`recorded_parties`) is not a roster gap.
                    for name, (party, _) in zip(vote.get(outcome, []), roster.attributed(vote, outcome)):
                        seen.add(name)
                        if party is None:
                            unmatched.add(name)
    return len(seen) - len(unmatched), sorted(unmatched)


def _surname_only(name: str | None) -> bool:
    return bool(name) and len(name.split()) == 1


def _resolve_proposal_surnames(proposals: list[dict], participants) -> list[dict]:
    """Full names for surname-only proposers and seconders, from the meeting's participants.

    Only a surname unique among the voting participants resolves; anything else stays as
    written and the proposal lists it in `unresolved`. A resolved proposer keeps the written
    form in `proposer_written`."""
    by_surname, by_full = prosevotes._index(prosevotes.voting_pool(participants or []))
    out = []
    for p in proposals:
        p = dict(p)
        unresolved = []
        if _surname_only(p.get("proposer")):
            hit = prosevotes._resolve_part(p["proposer"], by_surname, by_full)
            if hit and len(hit) == 1:
                p["proposer_written"], p["proposer"] = p["proposer"], hit[0]
            else:
                unresolved.append(p["proposer"])
        seconders = []
        for s in p.get("seconders") or []:
            hit = prosevotes._resolve_part(s, by_surname, by_full) if _surname_only(s) else None
            if _surname_only(s) and not (hit and len(hit) == 1):
                unresolved.append(s)
            seconders.append(hit[0] if hit and len(hit) == 1 else s)
        p["seconders"] = seconders
        if unresolved:
            p["unresolved"] = unresolved
        out.append(p)
    return out


def _resolve_signers(initiative: dict, roster: Roster) -> None:
    """`first_signers` in the nominative, and `cosigners` without them (audit P4).

    The signer sentence counts the rest "in addition to" the first signers, in the genitive
    ("Kim Liljequistin lisäksi"); the roster validates the de-genitive candidate, and a name it
    does not know is kept as written. With no such clause the first signer is the initiative's
    own `name`. A plain "Aloitteen allekirjoittivat: A, B, C" list repeats the first signer, who
    is dropped from the cosigners."""
    written = initiative.get("first_signers_written")
    if written is None and "cosigners" not in initiative:
        return
    own = frozenset((initiative.get("name") or "").lower().split())

    def nominative(name: str) -> str:
        resolved = roster.resolve_proposer(name)[0]
        if resolved:
            return resolved
        # Not in the roster (a deputy, an older term): the initiative's own name, when it is
        # one of the de-genitive candidates, else the genitive as written.
        return next(
            (c for c in genitive_candidates(name) if own and frozenset(c.lower().split()) == own), name
        )

    first = [nominative(name) for name in written or []]
    if not first and initiative.get("name"):
        first = [initiative["name"]]
    initiative["first_signers"] = first
    keys = {roster.key(f) or f for f in first} | {frozenset(f.lower().split()) for f in first}
    if "cosigners" in initiative:
        initiative["cosigners"] = [
            c for c in initiative["cosigners"]
            if (roster.key(c) or c) not in keys and frozenset(c.lower().split()) not in keys
        ]


def _first_last(name: str, roster: Roster, pool_full: dict[str, str]) -> str:
    """`name` as "Etunimi Sukunimi", the order introductions use. A two-token name that
    matches the roster or the meeting's Osallistujat rows (both "Sukunimi Etunimi") exactly as
    written is surname-first ("(Kaurila Matti)" in a header, "Liljequist Kim" in a list) and is
    turned round; anything else stays as written."""
    tokens = name.split()
    if len(tokens) != 2:
        return name
    n = normalize(name)
    if n in roster._by_name or n in pool_full:
        return f"{tokens[1]} {tokens[0]}"
    return name


def _validate_seconders(proposals: list[dict], roster: Roster, participants) -> list[dict]:
    """Keep a seconder only where the roster or the meeting's Osallistujat rows know the name.

    A seconder is read from prose, so a misspelt object ("Lisäksi"), a cut name ("San") or a
    role word can pass the name pattern; a wrong person is worse than a missing one. An unknown
    name is dropped from `seconders` and listed in the proposal's `unresolved`."""
    pool = prosevotes.voting_pool(participants or [])
    _, by_full = prosevotes._index(pool)
    out = []
    for p in proposals:
        seconders, unresolved = [], list(p.get("unresolved") or [])
        for s in p.get("seconders") or []:
            n = normalize(s)
            tokens = n.split()
            known = (
                roster.party(s)
                or n in by_full
                or (len(tokens) == 2 and f"{tokens[1]} {tokens[0]}" in by_full)
            )
            if known:
                s = _first_last(s, roster, by_full)
                if s not in seconders:
                    seconders.append(s)
            elif s not in unresolved:
                unresolved.append(s)
        p = {**p, "seconders": seconders}
        if p.get("proposer") and p.get("source") == "introduction":
            written = p["proposer"]
            p["proposer"] = _first_last(written, roster, by_full)
            if p["proposer"] != written:
                p.setdefault("proposer_written", written)
        if unresolved:
            p["unresolved"] = unresolved
        out.append(p)
    return out


def _merge(a: list | None, b: list | None) -> list:
    """`a` then the items of `b` not already in it."""
    out = list(a or [])
    out += [x for x in (b or []) if x not in out]
    return out


def _attribute_proposals(proposals: list[dict], roster: Roster) -> list[dict]:
    """Attach a party to each proposal, and drop the ones that turn out not to name a person.

    A proposal read from an introduction sentence ("jäsen Ari Harinen on jättänyt ...") names
    its author explicitly, so it is kept whether or not the roster knows them — a lautakunta
    member who never ran for council is still the author. One read from the voting order is a
    genitive guess that a non-name can satisfy, so it is kept only where the roster confirms it,
    and is then stored under the nominative the roster matched.
    """
    out: list[dict] = []
    seen: dict[tuple[str | None, str], int] = {}
    for p in proposals:
        name, party = (
            roster.resolve_proposer(p["proposer"]) if p.get("proposer") else (None, None)
        )
        if p.get("source") == "order":
            if not party:
                continue
            p = {**p, "proposer": name}
        elif p.get("source") == "header" and party:
            # "Kim Männikön muutosehdotus:" — stored under the nominative the roster matched,
            # with the written genitive kept. An unmatched one stays as written: the header is
            # an explicit proposal, and its author may sit on a committee without a candidacy.
            p = {**p, "proposer": name, "proposer_written": p["proposer"]}
        entry = {**p, "party": party}
        if entry.get("seconders"):
            # Vantaa names the seconder in the genitive ("Minna Räsäsen kannattamana"); a
            # genitive the roster confirms is stored in the nominative, anything else as written.
            entry["seconders"] = [
                s if roster.party(s) else (roster.resolve_proposer(s)[0] or s) for s in entry["seconders"]
            ]
        # The same proposal is often named twice — once introduced, once referenced in the
        # voting order. Deduplicate only now, since it takes the roster to see that
        # "Jenny Mäkisen" and "Jenny Mäkinen" are one person, and that "Sahiluoma Anna" and
        # "Anna Sahiluoma" are too. The introduced form wins: it carries the proposal text.
        key = (roster.key(entry["proposer"] or "") or entry["proposer"], entry["kind"])
        if key in seen and entry.get("text") and out[seen[key]].get("text"):
            # Two texts by one proposer of one kind are two proposals (a header form and an
            # introduction both carrying text never describe the same one: the earlier capture
            # stops where the later starts).
            out.append(entry)
            continue
        if key in seen:
            kept = out[seen[key]]
            if entry.get("text") and not kept.get("text"):
                out[seen[key]] = {**entry, "seconders": _merge(entry.get("seconders"), kept.get("seconders"))}
            else:
                kept["seconders"] = _merge(kept.get("seconders"), entry.get("seconders"))
            continue
        seen[key] = len(out)
        out.append(entry)
    return out


def _split_merged_names(vote: dict, roster: Roster) -> None:
    """Split two voter names the minutes ran together without a comma.

    "Seppälä Ulla Sahiluoma Anna" (20221190-7) is one list element to the comma splitter, so
    the round loses a voter and fails its count check. An element is split only when it does
    not resolve in the roster itself and both halves do; anything else stays as written and the
    integrity guard flags the round. Every split is recorded in `names_split`, so the repair is
    visible rather than silent."""
    vote.pop("names_split", None)
    vote.pop("names_trimmed", None)
    splits, trims = [], []
    for outcome in ("jaa", "ei", "tyhja"):
        names = vote.get(outcome)
        if not names:
            continue
        out = []
        for index, name in enumerate(names):
            tokens = name.split()
            if "/" in name:
                # "Aidanjuuri-Niemi Tanja / Heikkinen Minna" is a member/deputy seat pair
                # (Vantaa's seat grid), resolved by `seatgrid`, never two merged voters.
                out.append(name)
                continue
            # A list that ends without its period runs on into the minutes' narrative:
            # "Kaihlaranta Kati Puheenjohtaja Timo Haapaniemi palasi kokoukseen", then
            # "varajäsen Marko Kari poistui …" as further elements. Keep the voter the element
            # starts with when the roster knows them, and drop the narrative after it.
            if len(tokens) > 3 and any(t[:1].islower() for t in tokens) and not roster.party(name):
                # Two tokens, or three where the third is an initial ("Sinisalo Pekka M.").
                cuts = (2, 3) if re.fullmatch(r"[A-ZÅÄÖ]\.", tokens[2]) else (2,)
                head = next(
                    (" ".join(tokens[:n]) for n in reversed(cuts) if roster.party(" ".join(tokens[:n]))), None
                )
                if head:
                    trims.append({"outcome": outcome, "from": names[index:], "to": head})
                    out.append(head)
                    break
            halves = None
            if len(tokens) >= 4 and not roster.party(name):
                for cut in range(2, len(tokens) - 1):
                    a, b = " ".join(tokens[:cut]), " ".join(tokens[cut:])
                    if roster.party(a) and roster.party(b):
                        halves = [a, b]
                        break
            if halves:
                splits.append({"outcome": outcome, "from": name, "to": halves})
                out.extend(halves)
            else:
                out.append(name)
        vote[outcome] = out
    if splits:
        vote["names_split"] = splits
    if trims:
        vote["names_trimmed"] = trims


def apply_item(
    item: dict,
    parsed: dict,
    item_url: str,
    roster: Roster,
    *,
    attachment_bytes: Callable[[str], bytes | None] | None = None,
    meeting_date: str | None = None,
    participants: Callable[[], dict | None] | None = None,
) -> dict:
    """Fill one agenda item from its parsed document (`parse.parse_item` or `ktweb.parse_item`).

    `participants()` returns the surname-resolution context (`_participants_reader`), or None
    when unavailable. It is called only for a roll call minuted by surname (`prosevotes`).

    Shared by the live crawl and the offline `reparse` backfill so the two cannot produce
    different records from the same bytes.

    `attachment_bytes(url)` returns a PDF attachment's bytes, or None when it is unavailable
    (reparse: not cached). It is consulted when the document text itself records no roll
    call (Espoo's layout, see `votepdf`), or when the engine marks the attachment as the roll
    call of record with `prefer_attachment_votes` (Vantaa, whose text names voters by surname
    at best). The text's votes stand only if no attachment yields any.
    """
    item["url"] = item_url
    item["decision"] = parsed["decision"]
    item["sections"] = parsed["sections"]
    item["lang"] = parsed["lang"]
    item["text_encoding"] = parsed["text_encoding"]
    # Surfaced rather than hidden: with more than one Päätös label, taking the last could pick
    # an earlier stage's decision.
    if parsed["paatos_labels"] > 1:
        item["paatos_labels"] = parsed["paatos_labels"]
    else:
        item.pop("paatos_labels", None)

    if parsed["attachments"] is not None:
        item["attachments"] = [
            {
                "group": a["group"],
                "prefix": a["prefix"],
                "title": a["title"],
                "size": a["size"],
                "url": urljoin(item_url, a["href"]),
            }
            for a in parsed["attachments"]
        ]
    else:
        # The attachments page was not available (reparse without it in cache): keep the
        # list an earlier crawl stored rather than erase the permalinks.
        item.setdefault("attachments", [])
    previous = item.get("votes") or []
    text_votes = parsed["votes"]
    item["votes"] = text_votes
    if attachment_bytes is not None and (not text_votes or parsed.get("prefer_attachment_votes")):
        votes, unavailable = _votes_from_attachments(item, attachment_bytes, meeting_date)
        if unavailable and not votes and all(v.get("source") == "aanestyslista" for v in previous):
            # Reparse without the PDF in cache: keep what an earlier crawl read from it rather
            # than erase a recorded roll call. The miss has already been reported.
            votes = previous
        if votes:
            _verify_kylla(item["id"], votes, text_votes)
            _carry_text_rationale(votes, text_votes, parsed["directions"])
            # A named text roll call no report covers (one report per vote and one is missing
            # or unreadable) is kept rather than dropped. A nameless tally is not: the report
            # is the roll call there, even where the minutes' count differs from it by one.
            covered = {(v["totals"]["jaa"], v["totals"]["ei"]) for v in votes if v.get("totals")}
            # An unconfirmed Kyllä/Ei report may be the minutes' round with JAA and EI the other
            # way round; it covers that text round too, or the round would be counted twice.
            covered |= {
                (v["totals"]["ei"], v["totals"]["jaa"])
                for v in votes
                if v.get("totals") and v.get("kylla_means_jaa") not in (None, "verified")
            }
            for index, tv in enumerate(text_votes):
                t = tv.get("totals") or {}
                if (t.get("jaa"), t.get("ei")) in covered or not (tv["jaa"] or tv["ei"]):
                    continue
                print(
                    f"  WARNING {item['id']}: text roll call {t} has no äänestyslista, kept from text",
                    file=sys.stderr,
                )
                tv["text_index"] = index
                votes.append(tv)
            item["votes"] = votes
    proposals = parsed["proposals"]
    if any(_surname_only(p.get("proposer")) or any(_surname_only(s) for s in p.get("seconders") or []) for p in proposals):
        # "jäsen Sahiluoma ehdotti …", "Jäsen Rehn-Kivi kannatti …" (Länsi-Uusimaa): resolved
        # against the meeting's Osallistujat rows like a surname roll call, unique or not at all.
        ctx = (participants() if participants else None) or {}
        proposals = _resolve_proposal_surnames(proposals, ctx.get("meeting"))
    attributed = _attribute_proposals(proposals, roster)
    if any(p.get("seconders") or p.get("source") == "introduction" for p in attributed):
        ctx = (participants() if participants else None) or {}
        attributed = _validate_seconders(attributed, roster, ctx.get("meeting"))
    item["proposals"] = attributed
    if re.search(r"aloit", item.get("title") or "", re.IGNORECASE):
        initiative = parse_initiative(parsed["text"], item["title"])
        if initiative:
            _resolve_signers(initiative, roster)
            item["initiative"] = initiative

    if any(v.get("named_by") == "surname" for v in item["votes"]):
        ctx = (participants() if participants else None) or {}
        if not ctx.get("meeting"):
            print(
                f"  WARNING {item['id']}: surname roll call but no Osallistujat rows on the "
                f"meeting page; surnames left unresolved",
                file=sys.stderr,
            )
        for vote in item["votes"]:
            prosevotes.resolve_surnames(
                vote, ctx.get("meeting"), ctx.get("term"), ctx.get("aliases")
            )
            if vote.get("unresolved"):
                print(
                    f"  note {item['id']}: unresolved surnames {vote['unresolved']}",
                    file=sys.stderr,
                )

    if any(v.get("named_by") == "seat" for v in item["votes"]):
        # A seat grid (`seatgrid`): the voter is whichever of member and deputy attended.
        ctx = (participants() if participants else None) or {}
        present = prosevotes.voting_pool(ctx.get("meeting") or [])
        for vote in item["votes"]:
            seatgrid.resolve_seats(vote, present)
            if vote.get("unresolved") and vote.get("named_by") == "seat":
                print(f"  note {item['id']}: unresolved seats {vote['unresolved']}", file=sys.stderr)

    directions = parsed["directions"]
    for vi, vote in enumerate(item["votes"], 1):
        _split_merged_names(vote, roster)
        vote["parties"] = {
            outcome: roster.tally_vote(vote, outcome) for outcome in ("jaa", "ei", "tyhja")
        }
        # What JAA/EI meant in this round, or None where the stated order could not be read.
        # Never inferred from the tally — see parse.parse_directions. A vote read from an
        # äänestyslista PDF arrives with its own direction (the report's header) and keeps it.
        if vote.get("source") == "aanestyslista":
            direction = vote.get("direction")
        else:
            # A text vote keeps the index it had in the text, which is what `directions`
            # is positional over, also when it sits after report votes in the list.
            ti = vote.pop("text_index", vi - 1)
            direction = directions[ti] if ti < len(directions) else None
        if direction:
            vote["direction"] = direction
            if direction.get("winner_by") == "casting_vote" and not direction.get("winner"):
                # A tied counted round whose minutes do not name the winner: the chair's side,
                # read from the names resolved above.
                ctx = (participants() if participants else None) or {}
                prosevotes.casting_vote(vote, ctx.get("meeting"))
        else:
            vote.pop("direction", None)
        # Integrity guard. The named lists are authoritative (analysis counts names, not
        # the summary). Cross-check against the stated totals: JAA/EI must agree. Older
        # summary lines sometimes omit the tyhjä count while still naming the tyhjä voters
        # — reconcile that by completing the total from the names, don't flag it. Flag only
        # a real JAA/EI disagreement (e.g. two names run together by a missing comma).
        totals = vote.get("totals")
        vote.pop("totals_missing", None)
        vote.pop("count_mismatch", None)
        if totals:
            lengths = {k: len(vote[k]) for k in ("jaa", "ei", "tyhja")}
            if lengths["jaa"] == totals["jaa"] and lengths["ei"] == totals["ei"]:
                totals["tyhja"] = lengths["tyhja"]  # complete an omitted tyhjä total
            elif lengths != totals:
                vote["suspect"] = True
                # Say why, so a consumer never has to rediscover it: the named lists and the
                # stated counts disagree (a dropped or merged voter name, most often).
                vote["count_mismatch"] = {"names": lengths, "totals": dict(totals)}
                print(
                    f"  WARNING {item['id']} vote {vi}: names {lengths} != totals {totals}",
                    file=sys.stderr,
                )
        else:
            # No tally sentence was read for this round, so the named lists went unchecked and
            # the winner can come only from the stated `direction.winner`. Explicit, so that a
            # consumer does not mistake an unchecked round for a checked one.
            vote["totals_missing"] = True
            if vote.get("source") == "aanestyslista" and not any(vote[k] for k in ("jaa", "ei", "tyhja")):
                # A report block that yielded neither totals nor names is not an empty roll call.
                vote["suspect"] = True
                print(f"  WARNING {item['id']} vote {vi}: report block read no totals and no names", file=sys.stderr)
    return item


def _verify_kylla(item_id: str, votes: list[dict], text_votes: list[dict]) -> None:
    """Confirm, per round, that a Finnish report's "Kyllä" is the JAA its header names.

    The report counts Kyllä/Ei; its header says "JAA=… EI=…". The two are the same only if the
    minutes' own tally agrees: some text roll call of the item must state the report's Kyllä
    count as JAA and its Ei count as EI. Where none does, the round keeps its names but loses
    its `direction`, and `kylla_means_jaa` records why.
    """
    stated = {
        (t["jaa"], t["ei"]) for v in text_votes if (t := v.get("totals")) and "jaa" in t and "ei" in t
    }
    for vote in votes:
        if vote.get("kylla_means_jaa") != "unverified":
            continue
        totals = vote.get("totals") or {}
        pair = (totals.get("jaa"), totals.get("ei"))
        if pair[0] is not None and pair[0] == pair[1]:
            # A tie reads the same either way round, so the minutes cannot confirm which side
            # Kyllä was — and a tie is where it matters most.
            reason = "tie: cannot be checked against the minutes"
        elif pair in stated and pair[::-1] not in stated:
            vote["kylla_means_jaa"] = "verified"
            continue
        elif pair in stated:
            # The item also has a round with the reverse counts; the match proves nothing.
            reason = "ambiguous: the minutes state both orders of these counts"
        else:
            reason = "no matching tally in the minutes"
        vote["kylla_means_jaa"] = reason
        if vote.pop("direction", None):
            print(
                f"  note {item_id}: Kyllä/Ei report {totals} not confirmed as JAA/EI ({reason}); "
                f"direction withheld",
                file=sys.stderr,
            )


def _carry_text_rationale(
    votes: list[dict], text_votes: list[dict], text_directions: list[dict | None]
) -> None:
    """Give a report-sourced procedural vote the rationale the minutes stated for it.

    A report header says only "JAA=käsittelyn jatkaminen EI=palautus"; the kasittely prose
    says what the palautus asked for, which is the political content. The join is by tally,
    the same content-verified key `parse.parse_directions` uses: the text vote must be the
    only one with the report vote's (JAA, EI) counts, and the report vote must still be
    `procedural_plain`. Nothing else is copied — the report's own labels and winner stand.
    """
    by_tally: dict[tuple[int, int], list[int]] = {}
    for index, v in enumerate(text_votes):
        t = v.get("totals") or {}
        if "jaa" in t and "ei" in t:
            by_tally.setdefault((t["jaa"], t["ei"]), []).append(index)
    for vote in votes:
        direction = vote.get("direction")
        totals = vote.get("totals")
        if not direction or direction.get("kind") != "procedural_plain" or not totals:
            continue
        matches = by_tally.get((totals["jaa"], totals["ei"]), [])
        if len(matches) != 1:
            continue
        source = text_directions[matches[0]] if matches[0] < len(text_directions) else None
        if source and source.get("rationale"):
            direction["rationale"] = source["rationale"]
            direction["kind"] = "procedural_substantive"
            direction["rationale_source"] = "kasittely"


_TITLE_DATE_RE = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b")


def _title_date(title: str) -> str | None:
    """The meeting date an attachment title names, if exactly one date is in it. A title
    with two dates ("… 4.11.2025 § 6, voimaan 1.1.2026") is ambiguous and names none."""
    dates = _TITLE_DATE_RE.findall(title or "")
    return iso_date(dates[0]) if len(dates) == 1 else None


def _votes_from_attachments(
    item: dict, attachment_bytes: Callable[[str], bytes | None], meeting_date: str | None
) -> tuple[list[dict], bool]:
    """Roll calls from the item's äänestyslista PDF attachments, in attachment order.

    Each vote carries the `attachment` URL it was read from, so the permalink a reader needs
    to verify the names is the PDF itself, not the item page that lacks them. Returns the
    votes and whether any attachment was unavailable (not cached, HTTP error, unreadable
    PDF). An unavailable one is reported and skipped, never guessed around, and it must not
    abort the crawl of the body: the meeting file is still written and the crawl moves on.

    A report titled with another meeting's date is an earlier stage's roll call that travels
    with the item (Vantaa attaches the hallitus reports to the valtuusto item; Espoo attaches
    the previous week's list to an item that was tabled). It is this meeting's attachment but
    not this meeting's vote, so it is skipped — the earlier meeting's own record holds it.
    """
    votes: list[dict] = []
    unavailable = False
    for a in item["attachments"]:
        if not is_vote_attachment(a["title"]):
            continue
        titled = _title_date(a["title"])
        if titled and meeting_date and titled != meeting_date:
            print(
                f"  note {item['id']}: äänestyslista dated {titled} is not this meeting's "
                f"({meeting_date}), skipped: {a['title']}",
                file=sys.stderr,
            )
            continue
        try:
            data = attachment_bytes(a["url"])
            problem = None if data is not None else "not cached"
        except (requests.RequestException, OSError) as exc:
            data, problem = None, f"fetch failed: {exc}"
        if data is not None:
            try:
                text = pdf_text(data)
            except (subprocess.CalledProcessError, OSError) as exc:
                problem = f"pdftotext failed: {exc}"
        if problem:
            unavailable = True
            print(f"  WARNING {item['id']}: äänestyslista {problem}, votes skipped: {a['url']}", file=sys.stderr)
            continue
        # The same rule when only the report itself states its session: Espoo attaches a
        # jaosto's report to the Kh item that decided weeks later. A later date is kept,
        # because a two-day session records day-two votes under the first day's minutes.
        recorded = report_meeting_date(text)
        recorded = iso_date(recorded) if recorded else None
        if recorded and meeting_date and recorded < meeting_date:
            print(
                f"  note {item['id']}: äänestyslista recorded {recorded} predates this meeting "
                f"({meeting_date}), skipped: {a['title']}",
                file=sys.stderr,
            )
            continue
        parsed = parse_vote_pdf(text)
        if not parsed:
            # A scanned report with no text layer, or a layout no parser recognises. The roll
            # call then stays unrecorded here — the permalink is still in `attachments`.
            print(
                f"  WARNING {item['id']}: äänestyslista yielded no roll call (no text layer or "
                f"unrecognised layout), votes skipped: {a['url']}",
                file=sys.stderr,
            )
        for vote in parsed:
            vote["attachment"] = a["url"]
            votes.append(vote)
    return votes, unavailable


def _participants_reader(
    engine,
    muni: Municipality,
    meeting: dict,
    read_cached,
    body_dir: str,
    term_memo: dict,
    read_cached_bytes=None,
):
    """A memoised zero-argument reader for `apply_item`'s surname resolution, or None when the
    engine has no participant list (KTweb). It returns
    `{"meeting": rows, "term": rows, "aliases": {...}}`:

    - `meeting`: this meeting's Osallistujat rows.
    - `term`: the rows of every meeting of the same body in the same term that is on disk,
      read from cache only (`read_cached` never fetches), memoised in `term_memo` per term.
    - `aliases`: the config's `surname_aliases`.
    """
    if not hasattr(engine, "participants"):
        return None
    memo: list = []

    def term_rows() -> list[tuple[str, str]]:
        term = muni.term_for_date(meeting.get("date"))
        if term is None:
            return []
        key = (body_dir, term.election)
        if key not in term_memo:
            rows: list[tuple[str, str]] = []
            for path in sorted((DATA_ROOT / muni.slug / "meetings" / body_dir).glob("*.json")):
                other = json.loads(path.read_text(encoding="utf-8"))
                if muni.term_for_date(other.get("date")) is term:
                    rows.extend(engine.participants(muni, other, read_cached, read_cached_bytes) or [])
            term_memo[key] = rows
        return term_memo[key]

    def read():
        if not memo:
            memo.append({
                "meeting": engine.participants(muni, meeting, read_cached, read_cached_bytes),
                "term": term_rows,  # called only when a surname misses the meeting's list
                "aliases": muni.surname_aliases,
            })
        return memo[0]

    return read


def crawl_meeting(
    muni: Municipality,
    fetcher: Fetcher,
    meeting_id: str,
    *,
    body: str | None = None,
    term_memo: dict | None = None,
    refetch: bool = False,
) -> dict:
    """Crawl one meeting and all its agenda items, attaching party tallies to votes.

    `body` is the body name the meetings list gave, when the caller has it: the file then
    lands in the folder `crawl_body` checks for resumability, whatever the meeting page
    calls the session. The meeting's own `body` field still records what its page says.

    `refetch` reads every page of the meeting past the cache. It raises `EmptyMeeting` instead of
    replacing the stored file with a meeting that lists no items.

    The meeting is stored under the id its page carries, which on CloudNC can differ from
    `meeting_id`.
    """
    if refetch:
        fetcher = fetcher.fresh()
    engine = engine_for(muni)
    meeting = engine.meeting(muni, fetcher, meeting_id)
    if refetch and not meeting["items"]:
        raise EmptyMeeting("the page lists no items")
    meeting.setdefault("id", meeting_id)
    # Attribute with the roster of this meeting's council term (None if it predates all terms).
    roster = roster_for_meeting(muni, load_rosters(muni), meeting) or Roster({})
    body_slug = _slug(body or meeting.get("body") or "unknown")

    def read_cached(url: str) -> str | None:
        path = cache_path(fetcher.cache_dir, url)
        return path.read_text(encoding="utf-8") if path.exists() else None

    def read_cached_bytes(url: str) -> bytes | None:
        return cache_read_bytes(fetcher.cache_dir, url)

    # `term_memo` is shared across a body crawl so the term pool is built once, not per meeting.
    # A live crawl sees only the meetings on disk so far; `reparse` afterwards is canonical.
    participants = _participants_reader(
        engine, muni, meeting, read_cached, body_slug, {} if term_memo is None else term_memo,
        read_cached_bytes,
    )
    for item in meeting["items"]:
        item_url = engine.item_url(muni, item)
        try:
            sources = engine.item_sources(muni, item, fetcher.get, fetcher.get_bytes)
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404:
                raise
            # The agenda lists an item the portal does not publish (a non-public decision:
            # CloudNC redirects it to a page that 404s). Recorded, not guessed around, and the
            # rest of the meeting is still crawled.
            print(f"  WARNING {item['id']}: item page 404, not published: {exc.response.url}", file=sys.stderr)
            item.update({"url": item_url, "votes": [], "unavailable": "HTTP 404"})
            continue
        apply_item(
            item,
            engine.parse_item(muni, sources, meeting),
            item_url,
            roster,
            attachment_bytes=fetcher.get_bytes,
            meeting_date=meeting.get("date"),
            participants=participants,
        )

    out = _write_json(DATA_ROOT / muni.slug / "meetings" / body_slug / f"{meeting['id']}.json", meeting)
    if getattr(engine, "new_id_for_minutes", False):
        _drop_replaced_agenda(out, meeting)
    return meeting


class EmptyMeeting(Exception):
    """A refetched meeting page lists no items: an error page, not a newer version."""


def _read_stored(path: Path) -> dict:
    """The meeting in `path`, or {} for a file an interrupted run cut short."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def _is_agenda(meeting: dict) -> bool:
    """Whether the stored meeting is an agenda or draft minutes, not the minutes. A page whose
    type was not recognised, and an unreadable file, count as one: refetching costs a few
    requests, skipping could hide the minutes for good."""
    return meeting.get("doctype") != "Pöytäkirja"


def _drop_replaced_agenda(stored: Path, meeting: dict) -> None:
    """Remove the agenda that the meeting just stored replaces and that has another id. Left in
    place, it would be counted as a second meeting. The date has to match too, because two
    meetings can share one page (`cloudnc.meeting_links`)."""
    for path in stored.parent.glob("*.json"):
        other = _read_stored(path)
        if path == stored or not _is_agenda(other):
            continue
        if (other.get("url"), other.get("date")) == (meeting["url"], meeting["date"]):
            path.unlink()
            print(f"  {path.stem}: agenda replaced by meeting {meeting['id']}", file=sys.stderr)


def crawl_body(
    muni: Municipality,
    fetcher: Fetcher,
    body_id: str,
    *,
    limit: int | None = None,
    force: bool = False,
) -> dict:
    """Crawl all meetings of one body (valtuusto, hallitus, a lautakunta, ...).

    Resumable: meetings whose minutes are on disk are skipped unless `force`. One stored as an
    agenda is refetched, because the portal publishes the minutes on the same page. When that
    fails, the stored agenda is kept and the crawl goes on.
    `limit` crawls only the most recent N meetings (the list is newest-first).
    """
    info = engine_for(muni).body_page(muni, fetcher, body_id)
    body_slug = _slug(info["body"] or f"body-{body_id}")
    meeting_ids = info["meeting_ids"]
    if limit is not None:
        meeting_ids = meeting_ids[:limit]

    crawled, refetched, skipped, vote_items = 0, 0, 0, 0
    term_memo: dict = {}
    for mid in meeting_ids:
        out = DATA_ROOT / muni.slug / "meetings" / body_slug / f"{mid}.json"
        agenda = out.exists() and _is_agenda(_read_stored(out))
        if out.exists() and not agenda and not force:
            skipped += 1
            continue
        try:
            meeting = crawl_meeting(
                muni, fetcher, mid, body=info["body"], term_memo=term_memo, refetch=agenda
            )
        except (requests.RequestException, EmptyMeeting) as exc:
            if not agenda:
                raise
            print(f"  WARNING {mid}: refetch failed, the stored agenda is kept: {exc}", file=sys.stderr)
            continue
        if agenda:
            refetched += 1
        else:
            crawled += 1
        vote_items += sum(1 for it in meeting["items"] if it["votes"])
    return {
        "body": info["body"],
        "body_id": body_id,
        "total_meetings": len(info["meeting_ids"]),
        "crawled": crawled,
        "refetched": refetched,
        "skipped": skipped,
        "items_with_votes": vote_items,
    }


def reparse(
    muni: Municipality,
    *,
    cache_dir: str = ".cache",
    body: str | None = None,
    limit: int | None = None,
    dry_run: bool = False,
) -> dict:
    """Re-derive every item's fields from the cached pages, without touching the network.

    The crawler stored only a title, a lossy decision and the vote tallies, so the section
    texts have to be backfilled across the whole record. Every cached response is still on
    disk, which makes this a local reparse rather than a re-crawl: at one request per second,
    4429 items would otherwise be over an hour of load on a public portal for data already
    held.

    Offline by design — no Fetcher is constructed, so a cache miss is reported and counted
    rather than silently fetched. Idempotent: every field is re-derived from the page, so a
    second run writes the same bytes.
    """
    rosters = load_rosters(muni)
    root = DATA_ROOT / muni.slug / "meetings"
    paths = sorted(root.glob(f"{body}/*.json" if body else "*/*.json"))
    if limit:
        # Order by meeting date, not by path. The glob sorts by body slug first, so slicing the
        # tail of it returned whichever body sorts last alphabetically rather than the most
        # recent meetings. Dates are read only when limiting, so the common full run is unaffected.
        dated = []
        for path in paths:
            try:
                date = json.loads(path.read_text(encoding="utf-8")).get("date") or ""
            except (ValueError, OSError):
                date = ""
            dated.append((date, str(path)))
        paths = [Path(p) for _, p in sorted(dated)[-limit:]]

    stats = {"meetings": 0, "items": 0, "misses": 0, "pdf_misses": 0, "written": 0, "unchanged": 0}
    missing: list[str] = []
    engine = engine_for(muni)

    def cached_text(url: str) -> str | None:
        # Same cache key `Fetcher.get` writes; None on a miss.
        path = cache_path(cache_dir, url)
        return path.read_text(encoding="utf-8") if path.exists() else None

    def cached_bytes(url: str) -> bytes | None:
        # Same cache key `Fetcher.get_bytes` writes; None on a miss, which the caller reports
        # and `apply_item` answers by keeping the votes an earlier crawl read from the PDF.
        path = cache_path(cache_dir, url).with_suffix(".bin")
        if not path.exists():
            stats["pdf_misses"] += 1
            return None
        return path.read_bytes()

    def cached_cover(url: str) -> bytes | None:
        # A participant list (KTweb's kansilehti). A miss means no list, not a missing roll
        # call, so it is not counted in `pdf_misses`.
        return cache_read_bytes(cache_dir, url)

    term_memo: dict = {}
    for path in paths:
        meeting = json.loads(path.read_text(encoding="utf-8"))
        if hasattr(engine, "meeting_body"):
            meeting["body"] = engine.meeting_body(meeting) or meeting.get("body")
        roster = roster_for_meeting(muni, rosters, meeting) or Roster({})
        participants = _participants_reader(
            engine, muni, meeting, cached_text, path.parent.name, term_memo, cached_cover
        )
        for item in meeting.get("items", []):
            if item.get("unavailable"):
                continue  # the portal does not publish it; there is no page to reparse
            item_url = engine.item_url(muni, item)
            sources = engine.item_sources(muni, item, cached_text, cached_bytes)
            if sources is None:
                stats["misses"] += 1
                missing.append(item["id"])
                continue
            apply_item(
                item,
                engine.parse_item(muni, sources, meeting),
                item_url,
                roster,
                attachment_bytes=cached_bytes,
                meeting_date=meeting.get("date"),
                participants=participants,
            )
            stats["items"] += 1
        stats["meetings"] += 1
        after = json.dumps(meeting, ensure_ascii=False, indent=2)
        if after == path.read_text(encoding="utf-8"):
            stats["unchanged"] += 1
        elif not dry_run:
            _write_json(path, meeting)
            stats["written"] += 1

    if missing:
        shown = ", ".join(missing[:10]) + ("..." if len(missing) > 10 else "")
        print(
            f"{len(missing)} items not in {cache_dir} ({shown})\n"
            f"  crawl them first: python -m kuntapaatokset body -m {muni.slug} --id <body id>",
            file=sys.stderr,
        )
    return stats


def _slug(name: str) -> str:
    import re
    import unicodedata

    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"
