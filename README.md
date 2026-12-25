# kuntapaatokset

Scrape and analyze Finnish municipal decisions from **oncloudos** (Dynasty/CloudOS) and
**KTweb** (Triplan) portals, to see **what each party has actually driven** in local politics.

Generic over any `<municipality>.oncloudos.com` site and over KTweb portals such as
`paatokset.vantaa.fi`: point it at a municipality with a config file (`engine: oncloudos` or
`ktweb`) and the same analysis applies, because every engine writes the same meeting JSON.
Built for Kirkkonummi first (Espoo, Vantaa and two wellbeing counties follow); reusable by
anyone in other municipalities against their own public records.

The crawled record is not in this repository: `data/` is gitignored and rebuilt from the
portals (see [Use](#use) and [Adding a municipality](#adding-a-municipality)). Set
`KUNTAPAATOKSET_DATA` to keep it outside the checkout.

## Status

Walking skeleton. Working end-to-end:

- `roster` — build a name->party roster from **election open data**, keyed by municipality
  code (no hand-typing; see below).
- `bodies` — crawl the list of decision-making bodies (toimielimet).
- `meeting` — crawl one meeting and every agenda item (pykälä), extracting decisions and
  **named roll-call votes** (nimenhuutoäänestys), then tally each vote by party via the
  roster.
- `body` — crawl **all** meetings of one body (valtuusto, hallitus, a lautakunta),
  resumable: a meeting on disk is skipped, unless it is stored as an agenda (Esityslista), which
  is refetched until its minutes are out. Handles valtuusto, hallitus and lautakunta alike — same parser, and votes in
  singular ("Tyhjää äänesti X") or plural, in either name order, all resolve.
- `analyze` — party-behavior report over crawled data (offline): per-party profile +
  cohesion, a pairwise same-side agreement matrix (coalitions), **valtuustoaloite authorship
  by party** (who *drives*, not just how they vote), and a browsable list of contested items
  with decision text and permalinks. Writes `analysis/reports/`.
- `reparse` — re-derive every item's fields from the cached pages, **offline**. No Fetcher is
  constructed, so a cache miss is reported rather than fetched, and re-running writes nothing.
- `query` — **offline** evidence bundle for a motive ("which parties have driven changes
  motivated by fiscal discipline / nature preservation / pensioner benefits"). See below.
- `issues` — **offline** theme scaffold: machine-suggested theme tags per item and a
  framing-independent theme × party matrix. Writes `analysis/reports/`.
- `persons` — **offline** voter → vaalit.fi candidacy table, `data/<muni>/persons.json`. See
  "Linking voters to their candidacies".
- `person` — **offline** one voter's sourced record across terms and spellings. See
  "One person's record".
- `show` — **offline** read one meeting or item (`show meeting`, `show find`) with raw vote
  counts, the per-party split and permalinks; never fetches.

Not built yet: viranhaltijapäätökset (`official_search`) and a SQLite query layer.

## Decision texts

Each agenda item stores the sections the minutes actually carry, sectioned off a closed label
set covering Finnish, Swedish (`Beslut`, `Behandling`, `Redogörelse`) and the mac_roman
mojibake spellings:

```
sections       paatos, paatosehdotus, kasittely, selostus, valmistelija, esittelija,
               liitteet, oheismateriaali, tiedoksi, oikeusohjeet, lisaselvitykset
proposals      [{proposer, party, kind, text, source, seconders}] — what was moved during handling
initiative     {ref, proposer, party, name, first_signers, cosigners, …} — aloite items only
attachments    [{group, prefix, title, size, url}] — permalink and title only, never downloaded
lang           "fi" | "sv"          text_encoding  "ok" | "repaired"
paatos_labels  present only when >1 Päätös label makes last-wins ambiguous
decision       == sections.paatos
votes[].direction  what JAA and EI meant in that round (see below), absent where unreadable
```

`proposals[]` fields beyond the original five, all additive:

```
kind              vastaehdotus | palautusehdotus | poydallepanoehdotus | evastysehdotus |
                  jatkokasittelyehdotus | ponsiehdotus (new: toivomusponsi / ponsiehdotus)
source            introduction ("X teki seuraavan muutosehdotuksen: …", "X ehdotti, että asia
                  palautetaan …") | header ("Palautusesitys (Purra Riikka): …", "Kim Männikön
                  muutosehdotus: …") | order (a genitive in the voting order, roster-confirmed)
seconders         names from the past-tense seconding sentence that follows the proposal
                  ("Palautusesitystä kannattivat A, B ja C", "Jäsen X kannatti jäsen Y:n
                  ehdotusta", Vantaa's "Y:n kannattamana"), [] when none is written; never
                  the voting order's "kannattavat" or Länsi-Uusimaa's "Niiden, jotka kannattivat"
proposer_written  the form the minutes wrote, where `proposer` was resolved from it (a header's
                  genitive via the roster, a surname via the meeting's Osallistujat rows)
named_by          "surname" for a proposer written by surname only ("jäsen Sahiluoma ehdotti")
unresolved        that surname or seconder when the Osallistujat rows did not make it unique
```

A proposal text runs to the next proposal, the vote, the chair's next step or the seconding
sentence, and is cut at 900 characters rather than dropped.

`initiative` signer fields, read from the signer sentence after the initiative text
("Aloitteen allekirjoittivat Kim Liljequistin lisäksi seuraavat valtuutetut: …"):

```
first_signers_written  the names the rest are counted "in addition to", as written (genitive)
first_signers          the same in the nominative (roster-confirmed, else the initiative's name)
cosigners              every other listed signer; group headings and notes dropped
signers_evidence       the start of the sentence the lists came from
```

Absent when the minutes print no signer list ("Me allekirjoittaneet esitämme" names nobody).

Item pages are Word/Aspose exports with no headings and no per-section classes, so the labels
themselves are the only boundaries — hence a **closed** set: the flattened text holds 963
label-shaped strings, and everything outside the set stays in the body of its section.

### Vote direction — the one thing that makes a directional reading sourceable

A raw JAA is not "in favour". What JAA and EI mean is fixed per vote by the
**äänestysjärjestys** that the chair states and the minutes record verbatim:

> …ne, jotka kannattavat **pohjaehdotusta** äänestävät **JAA**, ja ne, jotka kannattavat
> **Jenny Mäkisen vastaehdotusta** äänestävät **EI**. Äänestysjärjestys hyväksyttiin.

`votes[].direction` holds that, per round, with the verbatim `evidence` quote it came from:

```
jaa_label / ei_label  the sides as the minutes name them
jaa_kind  / ei_kind   pohjaehdotus | vastaehdotus | jatkokasittely | evastys | other
kind                  substantive | procedural_substantive | procedural_plain
rationale             a procedural move's stated reason, from Käsittely only
winner                "jaa" | "ei" | null      source  "parsed" | "agent" | "aanestyslista"
winner_by             tied counted rounds only: "minutes" | "casting_vote"
```

`source: aanestyslista` marks a vote read from an Äänestyslista PDF attachment (Espoo). There
the report's own header — `Jaa: Kh / Ei: Saarentaus 6.1 / Tyhjä` — is the order for exactly that
round, so it is the direction source instead of the item text: Espoo's tally prose ("4 äänellä 70
ääntä vastaan hylkäsi palautusehdotuksen") names the winner's count first and cannot say which
number is JAA, and the attachment list is not in vote order. `winner` for these votes is the side
with more votes in the report's own tally.

Länsi-Uusimaa's "Äänestystiedot" reports print no such header. Each option carries its meaning
in parentheses instead, `Ei (toivomus hyväksytään)` / `Jaa (toivomusta ei hyväksytä)`, and those
labelled totals are the direction source.

Its earlier minutes (2022 to early 2026) write each round as prose: two "Niiden, jotka
kannattivat …, tuli äänestää ”JAA”/”EI”" sentences, a "Suoritetussa äänestyksessä … sai N
JAA-ääntä" tally, then "JAA-äänen antoivat <surnames>". `prosevotes` reads each round from its
own text segment and takes the direction only from the one JAA and one EI sentence inside it. A
negated side keeps its negation in the label ("eivät kannattaneet toivomuksen hyväksymistä"),
because dropping it would invert the side. Where the tally names a different proposer than the
order sentence, the order stands, `direction.conflict` quotes the tally and the vote is `suspect`.
The surnames resolve to full names against the meeting's own Osallistujat table, never against
the candidate roster; a surname that is shared stays as written under `unresolved`. When the
meeting has a table but it omits a voter entirely, that surname falls back to the same body's
participants across the term, only when unique there (`resolved_from_term`). A meeting page with
no table resolves nothing and the crawl warns. A misspelling in the minutes is corrected only by a
documented `surname_aliases` entry in the config, and only for a name the meeting's own table
lacks: a written surname that is a voter there stays that voter.

Kirkkonummi's committees write a round as one counted sentence with the voters in parentheses:
"äänet jakautuivat seuraavasti: 6 Jaa-ääntä (Lavanti, …, Hedberg ja Salomaa ) ja 4 Ei-ääntä
(Piili, …) ja 1 Tyhjä-ääni (Utriainen), jolloin päätösehdotus voitti". `prosevotes.parse_counted`
reads the whole round from "jakautu…" or "annettiin" over its side groups, in any order and in
every spelling the clerks used ("2 kpl Jaa-ääniä", "JAA 1 (", "3 TYHJÄÄ (", a list after a
colon, a missing ")"); a side with no votes is left out of the text and counts 0. It runs only
where no other layout found a round, so a council item that quotes a committee's round keeps its
own roll calls. A tally that names nobody is the chair restating the round and yields no vote.
`totals` holds the stated counts, so a list that does not match its count is `suspect`, with
`count_mismatch: {names, totals}` giving both sides. A round with no stated tally at all carries
`totals_missing: true` instead, so an unverifiable list is visible rather than silently unchecked;
a tally whose EI count has no label ("7 JAA ääntä ja 1 ääntä") is read positionally and marked
`totals_ei_unlabelled: true`. Each name list is paired with the last tally before it, not by
index, so a round without a tally no longer takes the next round's. Before the count check two
repairs run, each recorded: `names_split` (an element like "Seppälä Ulla Sahiluoma Anna" that the
roster does not know but whose two halves it does, split in two) and `names_trimmed` (a list that
ran on into the narrative without its period, cut after the last roster-confirmed voter).
Member/deputy seat pairs ("A / B") are never split. Rounds by
surname (`named_by: "surname"`, with "Jäppinen P." and "P. Jäppinen" resolved by the initial) go
through the surname resolution above; rounds that give first names ("Tommi Saranpää", "Lankinen
Arttu") are left to the roster. A round's direction comes from the one `parse._ORDER_RE` sentence
between the previous round and this one, or stays null; it is never borrowed from a neighbouring
round. A tie is decided by the chair's vote: where the minutes name the winning side ("jolloin
puheenjohtajan muutosehdotus voitti") `winner_by` is `minutes`, otherwise the side the meeting's
`puheenjohtaja` voted on wins with `winner_by: casting_vote`, or the winner stays null.

Of the 140 counted committee rounds in the record, 95 carry a direction. The other 45 state an
order in a form `parse._ORDER_RE` does not read — "JAA = pohjaehdotus, EI = …" (2022), sides
in quotes ("äänestävät ”JAA”"), "kannattivat", "eivät kannata", a missing verb, a typo
("ännestävät", "äänstävät") — which is a parser backlog, not a record without an order.

An order is paired with the vote it governs through the **tally sentence** that follows it
("Äänestyksessä annettiin 41 JAA ääntä ja 10 EI ääntä"), because `parse_votes` built that vote's
`totals` from the same sentence. Both sequences run in document order, so the pairing walks them
forward together: the tally must match *and* the position must advance. That is stricter than
positional alignment — verified by the minutes' own numbers rather than assumed — and the tally
is appended to `evidence` so a reader can check it. Positional alignment survives only as a
fallback for orders whose tally is phrased unparseably.

A side is normalized only on an explicit marker; everything else stays `other`. Ambiguity always
resolves to null rather than a guess.

**Coverage: 155 of 167 roll calls** (`analyze` reports it). The remaining 12 are not a parser
backlog — they are what the minutes do not say, and no override should invent them:

| item | rounds | why |
|---|--:|---|
| `20221238-5` Kaavoitusohjelma 2023–2027 | 4 | 11 orders minuted for 12 rounds; the tallies stop pairing after round 8 |
| `20221183-7` Asiakasmaksuohjeen muutokset | 4 | the tally is spelled out in words — "JAA-ääniä annettiin kahdeksan ja ja EI-ääniä kolme" — so there are no numbers to join on |
| `20221238-10` Vastaus aloitteisiin 6/2022 | 2 | one order for three rounds, with no "each point separately" marker to extend it |
| `20221291-8` Talousarvio 2023 | 2 | 4 orders minuted for 6 rounds |

Where an order *is* stated in prose the parser cannot read, that is a parser fix. Where the
minutes state no order at all, `unresolved` is the permanent and correct answer.

**Procedural votes are not discarded.** `palautus valmisteluun evästyksin` — return to
preparation *with instructions* — is the dominant procedural form, and the evästykset state
what the majority wanted changed. That is a position, not a scheduling note, so those rounds are
classified `procedural_substantive`, keep their `rationale`, and stay in query results. All 33
procedural rounds in the record carry a stated reason; `procedural_plain` (pure timing, no reason
given) currently matches none of them, and is listed rather than dropped if it ever does.

## Linking voters to their candidacies

Roll calls name a voter as written, and the same person is written differently across rounds
and terms. The stable identity is the vaalit.fi candidacy, keyed here as
`{kunta|alue}-{year}:{area code}:{candidate number}` (`elections.candidate_id`, built from the
candidate file's own fields). The same key joins this record to any other dataset keyed by the
candidacy. `roster` writes
`data/<muni>/candidates-<election>.json` alongside each roster with that id per candidate, and
`persons` writes `data/<muni>/persons.json`: one row per distinct voter per term, resolved
through the very roster party attribution uses (so a name's person is the one its party came
from) and labelled with how:

| `match` | meaning | candidacy |
|---|---|---|
| `own` | the meeting term's own candidate file | that file's entry |
| `fallback` | another term's file (serving across a term boundary) | that election's entry |
| `override` | `roster_overrides` gives a party for a spelling variant | only via a `candidate_aliases` entry naming the file's spelling, and only of the override's party |
| `tuntematon` | no match, including surnames left `unresolved` | none |

Join on `joinable: true` only: exactly one candidacy with an id. A name with two candidacies is
`ambiguous` and never joinable. `persons` refuses to run when a term's candidates file is
missing, rather than emit rows without ids. Vote files stay keyed by name; the table is rebuilt
offline from them. Which side a vote was on still comes only from `votes[].direction`.

### One person's record

```
python -m kuntapaatokset person -m kirkkonummi --name "Lavanti Lauri" --json
python -m kuntapaatokset person -m kirkkonummi --result-id kunta-2025:257:133 kunta-2021:257:32
```

`person` turns the record around: everything the minutes say one voter did, as sourced rows
with a permalink each. Identity is the candidacy id: `--name` finds the `persons.json` rows
under that spelling, takes their `candidates[].id`, and then every row sharing an id, so one
person written "Lavanti Lauri" in one roll call and "Lauri Lavanti" in another, across two
terms, is one record. `--result-id` restricts the record to the terms those ids cover; a
namesake's rounds in another term are listed in `dq.rounds_outside_identity_terms`, not
counted.

| section | what it is | what it is not |
|---|---|---|
| `roles`, `presence` | body and role per attended meeting, from the cached pages' Osallistujat tables (Kirkkonummi: from August 2022; Vantaa: the kansilehti from 2026, the Kooste prefix before it); a `varajäsen` row is a substitution | an attendance rate — the table lists nobody absent |
| `participated` | every item of an attended meeting, `decided_by: consensus` or `vote` | what the person argued |
| `votes` | the raw `his_side`, the round's `direction`, own-group and all-group tallies, `with_group`, `with_winner`, `solo`, `suspect` | a position: read `direction` first, as everywhere in this repo |
| `proposals` | each proposal with `outcome`: `adopted_unanimously` / `lapsed` from the handling text, `won_vote` / `lost_vote` from the last round whose order sentence names the proposal (read up to the round it loses; `evidence.rounds` lists every such round when there are several), else `unknown` | a guess: no readable statement stays `unknown` |
| `seconded` | other members' proposals whose `seconders` name the person: proposer, kind, text and the same `outcome` reading | the person's own proposals |
| `initiatives` | one entry per reference with every filing and response row, `named_as` `proposer` (named, or among `first_signers`), `cosigner` (among `cosigners`) or `signatory` (only the proposer text matches) | |
| `dissents`, `mentions` | eriävä mielipide rows naming the person; every section naming the surname in any inflection, with `form: full` or `surname` | |
| `summary` | `with_group_rate`, `with_winner_rate`, `solo_dissents` over non-suspect, non-TYHJÄ rounds, with percentiles among same-term voters of ≥ 5 rounds | |
| `dq` | uncached pages, the first attendance date, suspect or directionless rounds, unresolved surnames, roll calls in an Esityslista or pre-term meeting of the person's bodies | |

Offline and read-only: a meeting page missing from `.cache/` counts as `pages_uncached` and is
never fetched.

## Querying what parties drive

```bash
python -m kuntapaatokset query -m kirkkonummi --list-motives
python -m kuntapaatokset query -m kirkkonummi --motive nature_preservation
python -m kuntapaatokset query -m kirkkonummi --motive fiscal_discipline --party kok --json
python -m kuntapaatokset query -m kirkkonummi --motive-text "eläkeläis|ikäänty|omaishoi"
```

A **motive** is why a change might be wanted, and it is a second axis orthogonal to the themes
in `issues.py`: fiscal discipline turns up in kaavoitus, services and personnel alike, so it is
not a 13th theme. `config/motives.yaml` holds ten reviewed motives; `--motive-text` takes your
own stems and the bundle marks them `stem_source: "caller"`. Stems are matched over title,
päätösehdotus, päätös and käsittely — never `selostus`, since an item whose only mention of a
motive is in officer-written background was not argued on that basis by anyone.

The bundle returns matched items with their votes, directions, proposals and permalinks, plus
signed initiatives, dissents, a `procedural_plain` bucket, an explicit `unresolved` bucket, and
`caveats`. Every roster party is emitted, including `n: 0` rows.

**The one computed number, `initiative_drive`, counts signed initiatives and dissents only —
never votes.** Whether a vote was *for* or *against* a motive is a property of the
*(vote, motive)* pair, not of the vote: the record shows a party voted EI and that EI meant
"Kaurilan muutosehdotus", but only reading what Kaurila proposed says which way that pushed.
Summing votes into a for/against figure would assert what the record does not say. An aloite,
by contrast, is directional on its own, because its title states the change its signatory
wants — though even then `initiative_drive` reads as *who drives change in this area*, not *who
supports the motive*: an initiative to increase logging matches the nature stems while opposing
preservation. So the tool supplies record and the caller supplies the judgement; the steps are
printed with every result and carried as `_meta.caller_must`.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # requests + PyYAML (both often already present)
sudo apt install poppler-utils    # pdftotext, for äänestyslista PDF attachments (Espoo)
```

Municipalities are config files under `config/municipalities/` (`kirkkonummi`, `espoo`, `vantaa`, `lansi-uusimaa`, `vantaa-kerava`); pass
one with `-m <slug>`. Espoo's minutes keep the named roll call in an "Äänestyslista § N" PDF
attachment rather than in the item text; the crawl reads it with `pdftotext`, and such votes
carry `source: aanestyslista`, the `attachment` URL, and a `direction` taken from the report's
own "Jaa: … / Ei: …" header (see `kuntapaatokset/votepdf.py`).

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
  meetings/<body>/<meeting_id>.json   # items, section texts, votes + per-party tallies,
                                      # proposals, attachments, vote direction
```

Cached HTTP responses go in `.cache/` (gitignored). Re-runs and re-parses hit the cache,
with two exceptions: the lists of bodies and meetings always come from the portal, and `body`
refetches the pages of a meeting stored as an agenda. Pass `--force` to refetch the rest.

## How it maps to the portal

| Page | URL | Parser |
|------|-----|--------|
| Bodies | `?page=meeting_frames` | `parse_bodies` |
| Body's meetings | `?page=meetings&id=<body>` | `parse_meetings_list` |
| One meeting | `?page=meeting&id=<meeting>` | `parse_meeting` |
| One agenda item | `?page=meetingitem&id=<meeting>-<n>` | `parse_item` / `parse_votes` |
| Officer decisions | `?page=official_search&...` | *(not yet)* |

That is the `oncloudos` engine (`crawl.OncloudosEngine`). The `ktweb` engine
(`kuntapaatokset/ktweb.py`, Vantaa) maps the same steps onto Triplan's KTweb, base
`https://<host>/ktwebbin/dbisa.dll/ktwebscr`:

| Page | URL | Parser |
|------|-----|--------|
| Bodies | `pk_tek_tweb.htm` (the `kirjaamo` select) | `ktweb.parse_bodies` |
| Body's minutes | `pk_kokl_tweb.htm?kirjaamo=<body>&pvm1=<d.m.yyyy>&pvm2=<d.m.yyyy>&oper=where` | `ktweb.parse_body_page` |
| One meeting | `pk_asil_tweb.htm?bid=<meeting>` | `ktweb.parse_meeting` |
| One agenda item | `https://<host>/ktwebscr/fileshow?doctype=3&docid=<item>` — a PDF, read with `pdftotext` | `ktweb.parse_item` |
| Item attachments | `pk_attn_tweb.htm?id=<item>` | `ktweb.parse_attachments` |
| Participants (from 2026) | the "Pöytäkirjan kansilehti" row of the meeting page — a PDF | `ktweb.parse_participants` |

Body ids are KTweb `kirjaamo` ids (Vantaa: 55038 Kaupunginvaltuusto, 55015 Kaupunginhallitus);
meeting ids are `bid`s and item ids are `docid`s. The meetings list needs a date window, which
the engine takes from the earliest configured term to the end of the current year. An item PDF
holds every handling stage of the item; the engine keeps the block headed with this meeting's
date and reads the Dynasty-style sections (`<Role> esitys:` is the päätösehdotus) out of it.
Vantaa's text names voters by surname at best, so the "Äänestysraportti" attachment — full
names and the party the report states (`votes[].recorded_parties`) — is the roll call of
record; the text's tally stands only where no report is attached, with the names it has.

The lautakunnat, jaostot and the hallitus often attach no report and list the voters inline by
surname ("annettiin 1 jaa-ääni (Suursalmi-Seppälä) ja 14 ei-ääntä (Ahava, …)"). Such rounds are
`named_by: surname` and resolve through `prosevotes` against the meeting's kansilehti: its
Osallistujat table, read as present members and deputies only (the chairs of other bodies,
officials and the youth council's seats stay out of the voting pool). The kansilehti exists
from 2026 on. Earlier meetings carry the same table at the start of the "Kooste" PDF, which
bundles every attachment (tens to hundreds of MB) and is served without Range support: the
crawl reads a 2 MB prefix (8 MB when needed, `Fetcher.get_prefix`) and `ktweb.prefix_pdf`
rebuilds a readable PDF from the complete objects in it. Koostes written by Apache FOP put
every page object first and the page contents after the prefix, so those meetings keep no
list and their surnames stay `unresolved` (`tuntematon`).

A 2021 seat-grid "äänestysliite" (member | deputy | X under JAA/EI/TYHJÄ/POISSA, `seatgrid`)
records the seat's vote, not which of the two cast it. The voter is named only where the
meeting's list has exactly one of them present; otherwise the seat stays `unresolved`.
Tarkastuslautakunta names its sides instead of JAA/EI ("Pohjaesitys sai 9 ääntä (…) ja
muutosesitys 3 ääntä (…)"): the first side is stored as JAA, with `sides_named: true` and a
direction quoting the sentence.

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

A wellbeing-services county (hyvinvointialue) works the same way with aluevaalit (`AV-2022`,
`AV-2025`) terms and `hva_code` in place of `municipality_code`: the AV candidate file carries
the county code in its vaalipiiri column (03 Länsi-Uusimaa, 04 Vantaa-Kerava), so the roster
holds every candidate from all of the county's municipalities.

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

Create `config/municipalities/<slug>.yaml` with the `subdomain` (oncloudos) or `engine: ktweb` /
`engine: cloudnc` plus `host`, the `municipality_code` (or `hva_code` for a county with AV terms),
and the `terms` list (each election + the date its council first sat), then:

```bash
python -m kuntapaatokset roster -m <slug>   # one roster per term, by code
python -m kuntapaatokset bodies -m <slug>
```

No hand-typed roster needed. Works for oncloudos/Dynasty, KTweb/Triplan and Innofactor CloudNC
portals (`cloudnc.py`; Vantaan ja Keravan hyvinvointialue, bodies addressed by name slug, e.g.
`body -m vantaa-kerava --id Aluevaltuusto`). CloudNC minutes record roll calls in the item's
Kokouskäsittely with full names ("Äänestysluettelo: JAA: …", or in parentheses after the
aluehallitus tally) and the order as "JAA merkitsi … ja EI …" (`cloudncvotes.py`). Another
portal family (e.g. CaseM) needs a new engine: a module with the `ktweb.Engine` interface that
turns its pages into the parsed item dict `crawl.apply_item` consumes.

## License and data

The code is licensed under the GNU Affero General Public License v3.0 or later; see
[`LICENSE`](LICENSE).

The source documents — agendas, minutes, roll-call reports and their attachments — are public
records of the municipalities and wellbeing counties that publish them, and election results are
published by the Ministry of Justice at vaalit.fi. This repository contains none of them; it
fetches them from their publishers.

Data derived by this tool (the JSON under `data/`, the reports under `analysis/reports/`) may be
shared under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Attribute it as
"kuntapaatokset, derived from the public records of <publisher>" and keep the per-item
permalinks, so every claim stays verifiable against the original document.
