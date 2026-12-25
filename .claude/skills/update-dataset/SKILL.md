---
name: update-dataset
description: >-
  Create or update the crawled Kirkkonummi (or any oncloudos, KTweb or CloudNC municipality or wellbeing county) decision dataset:
  rosters, bodies, per-meeting minutes with roll-call votes, then the analysis backbone. Trigger
  when the user wants to refresh the data, pull new meetings, add a municipality or a new council
  term, or rebuild rosters. Runs in the main thread so the rate-limited crawl stays watchable.
argument-hint: "[municipality slug, default kirkkonummi]"
---

Fact-first, terse. This skill drives `python -m kuntapaatokset`. Read `README.md` for the design;
this is the operational procedure. Default municipality slug: `kirkkonummi`.

The crawler is polite: one request/second, on-disk cache in `.cache/` (gitignored). It is
**resumable** — re-running a body crawl skips meetings whose minutes are on disk. Watch it run; Ctrl-C
is safe (next run resumes).

## Setup (first time)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # requests + PyYAML only; Python ≥3.10
```

`analyze` and `issues` are offline and need only PyYAML. Crawling (`roster`, `bodies`, `body`,
`meeting`) needs `requests`.

## Create from nothing (order matters)

```bash
python -m kuntapaatokset roster  -m <slug>            # 1. name->party rosters, one per term
python -m kuntapaatokset bodies  -m <slug>            # 2. list decision bodies -> bodies.json + ids
python -m kuntapaatokset body    -m <slug> --id <N>   # 3. crawl each body (loop over the ids below)
python -m kuntapaatokset analyze -m <slug>            # 4. build the analysis backbone (offline)
```

Run `body` once per id in `data/<slug>/bodies.json`. `roster` must precede `body`/`meeting`: party
tallies are attached to each meeting at crawl time using the rosters on disk.

## Update (the common case)

- **Pull new meetings**: re-run `body --id <N>` for the bodies you track. It reads the meeting list
  from the portal and fetches the meetings not on disk, plus those stored as an agenda
  (Esityslista), until their minutes appear. Oncloudos keeps the agenda's id; CloudNC gives the
  minutes a new one, and the crawl replaces the agenda file. A failed refetch prints a warning and
  keeps the agenda. Then re-run `persons`, `analyze` (and `issues` if refreshing the report).
- **Catch new bodies / a new term**: re-run `bodies` — newly-created toimielimet appear as new ids. A
  new council election produces a new body set and needs a new roster.
- **`--force`**: refetch from the network, ignoring cache. Use only when the portal corrected a
  minutes or the cache is stale for one page — it costs network at 1 req/s.
- **Roster gotcha**: because party tallies are written into each meeting JSON at crawl time, if you
  rebuild or extend rosters (new term, new `roster_override`) the on-disk `parties` blocks reflect the
  *old* roster. Either re-crawl the affected meetings (`--force`), or rely on `analyze`/`issues`, which
  re-derive party attribution live from the current rosters and so always reflect the latest.
- **New council term**: add it to `config/municipalities/<slug>.yaml` under `terms` (newest first, with
  the date its council first sat), then `roster -m <slug>` before crawling that term's meetings.
- **Add a municipality**: create `config/municipalities/<slug>.yaml` with `subdomain` (oncloudos) or
  `engine: ktweb` + `host` (KTweb), `municipality_code` (or `hva_code` for a wellbeing-services
  county, whose terms are `AV-<year>`), and `terms`; then `roster` + `bodies`.
  Espoo is the second one (`-m espoo`; Valtuusto id 1, Kaupunginhallitus id 182). Vantaa is the
  third and the first on KTweb (`-m vantaa`; Kaupunginvaltuusto id 55038, Kaupunginhallitus id
  55015). Länsi-Uudenmaan hyvinvointialue is the first county (`-m lansi-uusimaa`, `hva_code: "03"`,
  AV terms; Aluevaltuusto id 3, Aluehallitus id 4; never the Swedish mirror bodies 11 and 547).
  Vantaan ja Keravan hyvinvointialue runs on CloudNC (`-m vantaa-kerava`, `engine: cloudnc`,
  `hva_code: "04"`; bodies by slug: `--id Aluevaltuusto`, `--id Aluehallitus`). A CloudNC
  meeting is learnt through its body page, so crawl meetings with `body`, not `meeting --id`.
  Another portal family needs a new engine module, see `README.md`.
- **Surname-only prose roll calls** (Länsi-Uusimaa before 2026): "JAA-äänen antoivat … Ahjoniemi,
  Aittakumpu …". `prosevotes` reads them and resolves each surname against the meeting page's
  Osallistujat table, never the roster. Such votes carry `named_by: surname`, `as_written` and
  `unresolved`; an unresolved surname counts as `tuntematon`. Check the `note … unresolved
  surnames` lines after a crawl, then `reparse`: a voter missing from one meeting's table resolves
  from the body's other meetings in the term (`resolved_from_term`) only once those are on disk.
  A misspelt surname gets a commented `surname_aliases` entry in the config.
- **Äänestyslista PDFs** (Espoo): the item text has no named roll call, only an "Äänestyslista §
  N" attachment. The crawl reads it with `pdftotext` (`apt install poppler-utils`); without it the
  crawl raises. Such votes carry `source: aanestyslista`, an `attachment` URL and a `direction`
  from the PDF's own "Jaa: … / Ei: …" header. `reparse` reuses the cached `.bin` PDFs.
  Länsi-Uusimaa's "Äänestystiedot: …" reports have no header; their labelled totals ("Ei (toivomus
  hyväksytään)") give the direction instead. A report whose own "Kokous" date precedes the meeting
  is skipped as an earlier stage's roll call.

## Verification (after any crawl, before trusting a report)

- **Integrity guard**: votes whose named lists don't match their stated totals are flagged `suspect`
  and excluded from aggregates (kept, marked `⚠`). A jump in suspect count means a parser regression —
  investigate before reporting.
- **Coverage** (`analyze` prints it): expect ~98% own-term / ~1% cross-term fallback / ~1% tuntematon.
  A drop in own-term coverage usually means a missing roster or a new unmatched name.
- **Anchor check**: the Pride vote (Kunnanvaltuusto 2026-03-09) is 30 JAA – 14 EI; per-party tally must
  reproduce it. This is the independent ground-truth for current-term attribution.
- **Multi-term check**: Johanna Fleming attributes as `sdp` on KV-2021 meetings and `vihr` on KV-2025 —
  a switcher must be attributed with the roster of the meeting's own term, not a flat roster.

## Body-id reference (Kirkkonummi, from `bodies.json`)

Flagship political bodies first:

| id | body |
|---|---|
| 1 | Kunnanvaltuusto |
| 2 | Kunnanhallitus |
| 55036 | Kuntakehityksen lautakunta |
| 1035 | Palvelutuotannon lautakunta |
| 141 | Perusturvalautakunta |
| 142 | Rakennus- ja ympäristölautakunta |
| 55028 | Sivistys- ja hyvinvointilautakunta |
| 7 | Sivistys- ja vapaa-aikalautakunta |
| 1033 | Yhdyskuntatekniikan lautakunta |
| 40735 | Työllisyys- ja elinkeinoasioiden lautakunta |
| 18341 | Toimitilapalvelujen lautakunta |
| 145 | Tarkastuslautakunta |
| 135 | Kirkkonummen Vesi -liikelaitoksen johtokunta |
| 6 | Keskusvaalilautakunta |
| 953 / 954 / 18339 / 18340 | Swedish/Finnish kasvatus- ja koulutus bodies |
| 29128 | Elinvoimajaosto |
| 5 | Henkilöstöjaosto |
| 24 | Kuntakehitysjaosto |
| 137 | Nimistötoimikunta |
| 138 | Nuorisovaltuusto |
| 147 | Vammaisneuvosto |
| 148 | Vanhusneuvosto |

Loop them from `bodies.json` rather than hand-copying, so a new body is picked up automatically:

```bash
for id in $(python3 -c "import json;print(*[b['id'] for b in json.load(open('data/kirkkonummi/bodies.json'))])"); do
  python -m kuntapaatokset body -m kirkkonummi --id "$id"
done
python -m kuntapaatokset analyze -m kirkkonummi
```
