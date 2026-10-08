# CLAUDE.md

Guidance for agents working in this repo. Read `README.md` for the full pipeline and the roster/
attribution design; this file is the short entry point plus the rules that are easy to get wrong.

## What this repo is

Scrapes Finnish municipal decisions from oncloudos (Dynasty/CloudOS) portals and analyzes **what
each party actually drove** in local politics. Generic over any `<municipality>.oncloudos.com` site
via a config file; built for Kirkkonummi first. Pure-Python stdlib crawler + regex parsers; output
is a tree of JSON files under `data/<municipality>/`, plus generated reports under
`analysis/reports/`.

## Analytical honesty — the rules that bind every output

- **A raw JAA is NOT "in favor."** JAA/EI is defined per vote by the äänestysjärjestys (usually
  pohjaehdotus vs vastaehdotus), so a JAA can mean either side depending on the day. Never state or
  imply a directional position from a vote without having read that vote's actual proposal/decision
  text. Framing-independent metrics (cohesion, same-side agreement, initiative authorship) are safe;
  directional claims are not, unless sourced. **Where that source now exists**, it is
  `votes[].direction` with its verbatim `evidence` quote — 155 of 167 roll calls. For the other 12
  the minutes state no voting order, so a directional claim about them is unavailable, not just
  shaky; `README.md` names those four items. Never write a `direction` override for them: there is
  no quote to attach, because the record is silent.
- **Never impute a vote.** Where the minutes record no roll call (items pass *yksimielisesti*),
  party positions come only from signed initiatives, presenter proposals, and dissents — never from
  a guessed vote.
- **Separate confident from inferred from unknown.** Own-term roster matches, cross-term fallback
  inference, and `tuntematon` are three different things; never conflate them. Quantify caveats with
  exact counts/percentages, flag `suspect` votes with `⚠` and low-N statistics with `†`.
- **Every claim carries its primary-source permalink** so a reader can verify against the minutes.

## Content delivery

All output — chat, skill runs, reports, commit messages — follows the **fact-first /
technical-concise** register: lead with the fact, middle register (Google developer-documentation
style), concrete over abstract (file paths, commands, numbers), short. This is copied from the
sibling repo and is the source of truth: `../a notes repository/AGENTS.md` ("Response Tone") and
`../a notes repository/.claude/output-styles/technical-concise.md`. It is wired here via
`.claude/settings.json` (`outputStyle: "Technical Concise"`) + `.claude/output-styles/technical-concise.md`.

Also from that repo's conventions: never fabricate a source; mark any unsourced claim explicitly;
keep the author's own stance separate from external/primary-record claims.

The report is in **Finnish** and applies the same register in Finnish. `CLAUDE.md`, the skills, and
code are in **English** (matches the README + code comments). The a sibling repository `write` blog voice is
a persuasive op-ed register and is **not** used for these analytical reports.

## Git & delivery conventions

Follow the sibling `a sibling repository` repo's git conventions:

- **Feature branch** — never commit directly to `main`. Branch from an up-to-date `main`:
  `git checkout -b type/{short-kebab-description}` (e.g. `feat/issues-report`).
- **Conventional micro-commits** — each commit is one logical, independently reversible change, in
  [Conventional Commits](https://www.conventionalcommits.org/) form `type(scope): description`
  (`feat`, `fix`, `chore`, `docs`, `refactor`, `perf`, `test`, `style`), lowercase.
- **Push immediately** after each commit.
- **Co-authored-by trailer** on every AI commit: `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`.
- **Draft PR, proposed first** — after the first pushed commit, propose the PR title + body to the
  user for approval, then `gh pr create --draft`. First line of the PR body:
  `> This PR containes AI-generated code. The author has reviewed and is responsible for all AI-generated content.`
- **Never mark ready** — leave the PR as a draft; the human author reviews and runs `gh pr ready`.
- Never `--no-verify` or skip hooks; never commit secrets or `.env`.

**Report delivery**: narrative analysis reports (`analysis/reports/*-issues-parties-drive.md`) are
delivered to the user as **claude.ai Artifacts**, not committed — they're gitignored. The machine
backbones they build on (`*-party-behavior.*`, `*-issues-scaffold.*`) stay tracked and reproducible.

## Where to go

- **Read one meeting or decision** → `python3 -m kuntapaatokset show meeting --id <meeting or item id> [--votes] [--names]`
  and `show find [--body <slug>] [--since <date>] [--title <text>]`. Strictly offline: it reads
  `data/<muni>/meetings/` and never constructs a Fetcher, so it is the right entry point when an
  agent needs a decision and must not refetch the Dynasty page. It prints raw JAA/EI/TYHJÄ counts,
  the per-party split, `⚠` on parser-flagged votes and a permalink per item — it never labels a
  side. If the meeting is not on disk, it prints the crawl command instead of fetching. The other
  repos are pointed here by a guard rule that blocks WebFetch of `kirkkonummi.oncloudos.com`.
- **Ask what a party would back** → `python3 -m kuntapaatokset query -m <muni> --motive <key>`
  (`--list-motives` for the taxonomy in `config/motives.yaml`, `--motive-text "<stems>"` for your
  own, `--json` for the bundle). Offline. Returns a **sourced evidence bundle**: matched items
  with their votes, `direction`, `proposals` and permalinks, plus signed initiatives, dissents,
  a `procedural_plain` bucket and an explicit `unresolved` bucket. The one computed number,
  `initiative_drive`, counts initiatives and dissents **only** — never vote tallies, because
  direction-relative-to-a-motive is a property of the *(vote, motive)* pair, not of the vote.
  Read `_meta.caller_must` before drawing any conclusion: the tool supplies record, you supply
  the judgement.
- **Read what a decision actually said** → item `sections` in
  `data/<muni>/meetings/<body>/<id>.json` (`paatos`, `paatosehdotus`, `kasittely`, `selostus`, …)
  and `votes[].direction`, which records what JAA and EI meant in that round with a verbatim
  `evidence` quote. `direction` absent or null means the äänestysjärjestys could not be read —
  then a directional claim about that vote is **not** available, not merely uncertain. Procedural
  rounds (`palautus valmisteluun evästyksin` and the like) are `procedural_substantive` and carry
  a `rationale`: they are political, not scheduling, so do not dismiss them.
- **Place a vote on a topic's pole** → `python3 -m kuntapaatokset poles -m <muni>`
  (`--draft`, `--apply`, `--validate`, `--export`). Poles come only from the judged ledger
  `config/vote-poles/<muni>.yaml`; never place a vote on a topic pole anywhere else. The
  export `data/<muni>/placed-votes.json` is what a words-vs-actions comparison consumes; that
  comparison and any vaalikone data live outside this repo.
- **Backfill or re-derive item fields** → `python3 -m kuntapaatokset reparse -m <muni>`
  (`--dry-run`, `--body`, `--limit`). Reads `.cache/` only and never fetches; a cache miss exits
  non-zero and names the crawl command. Idempotent.
- **Build or update the dataset** → the `/update-dataset` skill (`.claude/skills/update-dataset/`).
  Create-from-nothing and the update flow (resumable crawls, `--force`, new terms, verification).
  Two engines, chosen by `engine:` in the municipality config: `oncloudos` (Kirkkonummi, Espoo)
  and `ktweb` (Vantaa, `kuntapaatokset/ktweb.py`). Vantaa's body ids are KTweb `kirjaamo` ids
  (55038 Kaupunginvaltuusto, 55015 Kaupunginhallitus), its item documents are PDFs, and its
  roll call of record is the "Äänestysraportti" attachment, which also states each voter's
  party (`votes[].recorded_parties`). Crawl every host only through `kuntapaatokset.http.Fetcher`.
- **Write the "issues parties drive" report** → the `/issues-report` skill
  (`.claude/skills/issues-report/`). The method: deterministic scaffold first, agent judgment on top.
- **Join a voter to their vaalikone answers** → `python3 -m kuntapaatokset persons -m <muni>` writes
  `data/<muni>/persons.json`: each in-term voter with `candidates[].id`, the
  `an external dataset` `election_results.id` (`kunta-2025:257:133`, `alue-2022:03:168`), and a
  `match` of `own` / `fallback` / `override` / `tuntematon`. Join only rows with
  `joinable: true` (exactly one candidacy with an id). Rebuild after
  `roster` (which writes `candidates-<election>.json`) or a crawl.
- **Read one person's record** → `python3 -m kuntapaatokset person -m <muni> (--name "Sukunimi
  Etunimi" | --result-id <id>…) [--json]`. Offline: `data/` plus the cached meeting pages for
  the Osallistujat tables, read-only, no Fetcher. Identity is joined on `persons.json`
  `candidates[].id` across terms and spellings, never on the written name alone. Returns
  `roles`, `presence` (counts only — the minutes list no absentees, so no rate exists),
  `participated` (items decided while present, `consensus` or `vote`), `votes` with the raw
  side, its `direction`, `with_group` / `with_winner` and a `pole` from `placed-votes.json`
  when that file exists, `proposals` with an outcome read from the minutes, `initiatives` by
  reference, `dissents`, `mentions`, a `summary` with percentiles over same-term voters, and
  `dq` (uncached pages, excluded Esityslista roll calls, suspect or directionless rounds).
  `his_side` is still a raw JAA/EI: read `direction` before naming a position.
- **Deterministic metrics** are generated by code, not hand-authored:
  - `python -m kuntapaatokset analyze` → `analysis/reports/<muni>-party-behavior.{md,json}` (cohesion,
    same-side agreement, initiative authorship, contested-items list). Source of truth in
    `kuntapaatokset/analysis.py`.
  - `python -m kuntapaatokset issues` → `analysis/reports/<muni>-issues-scaffold.{json,md}`
    (machine-**suggested** theme tags + framing-independent theme×party matrix). Source of truth in
    `kuntapaatokset/issues.py`. Theme tags are suggestions requiring agent review; the subcommand
    never infers vote direction.
