# kuntapaatokset

Scrape and analyze Finnish municipal decisions from **oncloudos** (Dynasty/CloudOS) portals,
to see **what each party has actually driven** in local politics.

Generic over any `<municipality>.oncloudos.com` site: point it at a municipality with a
config file and the same crawler and parser apply. Built for Kirkkonummi first; reusable by
party members in other oncloudos municipalities against their own public records.

## Status

Walking skeleton. Working end-to-end:

- `bodies` — crawl the list of decision-making bodies (toimielimet).
- `meeting` — crawl one meeting and every agenda item (pykälä), extracting decisions and
  **named roll-call votes** (nimenhuutoäänestys), then tally each vote by party via the
  roster.

Not built yet: full-corpus crawl (all bodies × all meetings), viranhaltijapäätökset
(`official_search`), a SQLite query layer, and the `analysis/` party-behavior reports.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # requests + PyYAML (both often already present)
```

## Use

```bash
# List Kirkkonummi's ~30 bodies
python -m kuntapaatokset bodies -m kirkkonummi

# Crawl one valtuusto meeting (09.03.2026 — contains the Pride-flagging roll call)
python -m kuntapaatokset meeting -m kirkkonummi --id 20262253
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

Roll-call minutes record votes as prose: *"JAA äänestivät Lavanti Lauri, …; EI äänestivät …"*.
`config/municipalities/<slug>.yaml` maps each councillor to a party; that join is what turns
named votes into party behavior. **The roster ships as a 2-entry stub**, so party aggregates
are effectively empty until it is filled — the two seed names are well-known public figures,
not a cited roster. Unmatched voters aggregate under `tuntematon` rather than being guessed.
Fill the roster from the official valtuusto list before trusting any party aggregate.

Sourcing the roster by hand does not scale to other municipalities. Before the full crawl,
decide whether valtuutettu→ryhmä can be lifted from the portal itself (attendance lists,
valtuustoryhmä pages) so the next municipality is cheap to wire up.

## Analytical honesty

"What parties drove" is only directly readable where the minutes record a roll-call vote;
many items pass *yksimielisesti* with no per-member record. Where votes are absent, party
attribution has to come from signed initiatives (aloitteet), presenter proposals, and
dissents (eriävät mielipiteet) — never from an imputed vote. Viranhaltijapäätökset are
officer (not political) decisions: a separate stream with no party dimension.

## Adding a municipality

Create `config/municipalities/<slug>.yaml` with the `subdomain` and a roster, then run the
same commands with `-m <slug>`. Works for oncloudos/Dynasty portals; other portal families
(Tweb, CaseM) would need a separate fetch/parse adapter.
