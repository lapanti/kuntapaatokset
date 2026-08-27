# kuntapaatokset

Scrape and analyze Finnish municipal decisions from **oncloudos** (Dynasty/CloudOS) portals,
to see **what each party has actually driven** in local politics.

Generic over any `<municipality>.oncloudos.com` site: point it at a municipality with a
config file and the same crawler and parser apply. Built for Kirkkonummi first; reusable by
party members in other oncloudos municipalities against their own public records.

## Status

Walking skeleton. Working end-to-end:

- `roster` — build a name->party roster from **election open data**, keyed by municipality
  code (no hand-typing; see below).
- `bodies` — crawl the list of decision-making bodies (toimielimet).
- `meeting` — crawl one meeting and every agenda item (pykälä), extracting decisions and
  **named roll-call votes** (nimenhuutoäänestys), then tally each vote by party via the
  roster.
- `body` — crawl **all** meetings of one body (valtuusto, hallitus, a lautakunta),
  resumable. Handles valtuusto, hallitus and lautakunta alike — same parser, and votes in
  singular ("Tyhjää äänesti X") or plural, in either name order, all resolve.
- `analyze` — party-behavior report over crawled data (offline): per-party profile +
  cohesion, a pairwise same-side agreement matrix (coalitions), **valtuustoaloite authorship
  by party** (who *drives*, not just how they vote), and a browsable list of contested items
  with decision text and permalinks. Writes `analysis/reports/`.

Not built yet: viranhaltijapäätökset (`official_search`) and a SQLite query layer.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # requests + PyYAML (both often already present)
```

## Use

```bash
# Build the name->party roster from election open data (one per council term)
python -m kuntapaatokset roster -m kirkkonummi

# List Kirkkonummi's bodies
python -m kuntapaatokset bodies -m kirkkonummi

# Crawl one valtuusto meeting (09.03.2026 — contains the Pride-flagging roll call)
python -m kuntapaatokset meeting -m kirkkonummi --id 20262253

# Crawl a whole body: all of kunnanhallitus (id 2), or just the 5 most recent meetings
python -m kuntapaatokset body -m kirkkonummi --id 2
python -m kuntapaatokset body -m kirkkonummi --id 2 --limit 5

# Party-behavior report over everything crawled so far
python -m kuntapaatokset analyze -m kirkkonummi
```

Output is written under `data/<municipality>/`:

```
data/kirkkonummi/
  bodies.json
  meetings/<body>/<meeting_id>.json   # items, decisions, votes + per-party tallies
```

Cached HTTP responses go in `.cache/` (gitignored). Re-runs and re-parses hit the cache;
pass `--force` to refetch.

## How it maps to the portal

| Page | URL | Parser |
|------|-----|--------|
| Bodies | `?page=meeting_frames` | `parse_bodies` |
| Body's meetings | `?page=meetings&id=<body>` | `parse_meetings_list` |
| One meeting | `?page=meeting&id=<meeting>` | `parse_meeting` |
| One agenda item | `?page=meetingitem&id=<meeting>-<n>` | `parse_item` / `parse_votes` |
| Officer decisions | `?page=official_search&...` | *(not yet)* |

## Roster and party attribution

Roll-call minutes record votes as prose: *"JAA äänestivät Lavanti Lauri, …; EI äänestivät …"* —
names only, **no party**. The oncloudos portal never carries party affiliation (attendance
lists give name + role, nothing more), so party comes from an external source.

That source is **Finnish election open data** from the Ministry of Justice
(`tulospalvelu.vaalit.fi`): one national candidate file per election (`_ehd_maa`) lists every
candidate with their party, for all 308 municipalities. `python -m kuntapaatokset roster`
downloads it, filters to the municipality's code, and writes a roster per term. This is what
makes the tool cheap to reuse: **a new municipality needs only its `subdomain`,
`municipality_code`, and the `terms` list** — no hand-typed roster.

Mapping every *candidate* (not just elected members) is deliberate: votes are cast by elected
councillors and their deputies (varavaltuutetut), all of whom are candidates, so the candidate
list covers every possible voter. On the current-term Kirkkonummi meetings this gives 100%
voter-name coverage.

### One roster per council term

Each municipal election produces a new council, and **a councillor can switch parties between
terms** — in Kirkkonummi, e.g. Johanna Fleming sat as SDP (2021) and Vihreät (2025). So the
roster is per term (`data/<muni>/roster-<election>.json`), and each vote is attributed with the
roster of *its* term — the term whose `start` is the latest on/before the meeting date:

```yaml
municipality_code: "257"
terms:
  - {election: KV-2025, start: "2025-06-01"}
  - {election: KV-2021, start: "2021-08-01"}
```

A single flat roster applied across terms would confidently *misattribute* switchers on old
votes, and coverage checks can't catch that (the match succeeds, it's just wrong). Meetings
before the earliest term get no party attribution. `roster_overrides` apply on top of every
term (naming variants, documented mid-term switches); anything still unmatched aggregates under
`tuntematon` rather than being guessed.

### Cross-term fallback

People serving across a term boundary (the 2021-term hallitus keeps meeting into mid-2025
until the new one is appointed) appear in meetings of a term whose candidate file doesn't list
them. Each term's roster therefore layers `{all-terms merged → this term → overrides}`: the
meeting's own term wins (so a switcher is always matched correctly there), and only names
*absent* from it fall back to whichever term they did run in. The report splits coverage into
own-term (confident) / fallback (inference) / tuntematon so the two are never conflated.

**Coverage on the full 2022–2026 Kirkkonummi record:** 98% own-term, 1% cross-term fallback,
1% tuntematon (mostly lautakunta members who never ran for council, plus a few unparsable
name fragments). Votes whose parsed names fail their own count check are flagged `suspect` and
excluded from the aggregate statistics (kept, marked ⚠, in the per-decision list).

### Verification

- Parse: every vote's named lists are cross-checked against its stated totals (integrity guard).
- Current-term attribution anchored to an independent record: the Pride vote 30–14.
- Multi-term correctness: the Fleming SDP→Vihreät switch is attributed per term, and the
  KV-2021 candidate file was checked complete for Kirkkonummi (every sitting valtuutettu present).
- Pre-2025 identity spot-check: nationally-known figures (Purra→ps, Adlercreutz→rkp, Kaurila→kok)
  attribute correctly on old votes.

Per-party breakdowns are not published anywhere but the minutes themselves, so pre-2025
attribution rests on the roster mechanism above rather than an external per-vote source.

## Analytical honesty

"What parties drove" is only directly readable where the minutes record a roll-call vote;
many items pass *yksimielisesti* with no per-member record. Where votes are absent, party
attribution has to come from signed initiatives (aloitteet), presenter proposals, and
dissents (eriävät mielipiteet) — never from an imputed vote. Viranhaltijapäätökset are
officer (not political) decisions: a separate stream with no party dimension.

## Adding a municipality

Create `config/municipalities/<slug>.yaml` with the `subdomain`, `municipality_code`, and the
`terms` list (each election + the date its council first sat), then:

```bash
python -m kuntapaatokset roster -m <slug>   # one roster per term, by code
python -m kuntapaatokset bodies -m <slug>
```

No hand-typed roster needed. Works for oncloudos/Dynasty portals; other portal families
(Tweb, CaseM) would need a separate fetch/parse adapter.
