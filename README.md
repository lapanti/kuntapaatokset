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
- `analyze` — party-behavior report over crawled roll-call votes (offline): per-party
  profile + cohesion, a pairwise same-side agreement matrix (coalitions), and a browsable
  list of contested items with decision text and permalinks. Writes `analysis/reports/`.

Not built yet: viranhaltijapäätökset (`official_search`), a SQLite query layer, and
initiative (aloite) authorship attribution.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # requests + PyYAML (both often already present)
```

## Use

```bash
# Build the name->party roster from election open data (once per election)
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
downloads it, filters to the municipality's code, and writes `data/<muni>/roster.json`
(name -> party). This is what makes the tool cheap to reuse: **a new municipality needs only
its `subdomain` and `municipality_code`** — no hand-typed roster.

Mapping every *candidate* (not just elected members) is deliberate: valtuusto votes are cast
by elected councillors and their deputies (varavaltuutetut), all of whom are candidates, so
the candidate list covers every possible voter. Across the five 2026 Kirkkonummi valtuusto
meetings crawled so far this gives **100% coverage** (64/64 distinct voter names resolve to a
party). The `roster` command prints coverage against already-crawled meetings and lists any
unmatched names.

`roster_overrides` in the municipality config apply on top and win — use them for mid-term
party switches or a name the candidate file spells differently. Anything still unmatched
aggregates under `tuntematon` rather than being guessed.

Caveat: election data is an election-day snapshot. Mid-term defections, resignations, and
deputies who joined later are corrected via `roster_overrides`, not by the base file.

## Analytical honesty

"What parties drove" is only directly readable where the minutes record a roll-call vote;
many items pass *yksimielisesti* with no per-member record. Where votes are absent, party
attribution has to come from signed initiatives (aloitteet), presenter proposals, and
dissents (eriävät mielipiteet) — never from an imputed vote. Viranhaltijapäätökset are
officer (not political) decisions: a separate stream with no party dimension.

## Adding a municipality

Create `config/municipalities/<slug>.yaml` with the `subdomain` and the `election`
(`id` + `municipality_code`), then:

```bash
python -m kuntapaatokset roster -m <slug>   # roster from election data, by code
python -m kuntapaatokset bodies -m <slug>
```

No hand-typed roster needed. Works for oncloudos/Dynasty portals; other portal families
(Tweb, CaseM) would need a separate fetch/parse adapter.
