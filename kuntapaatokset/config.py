"""Municipality configuration: which portal, which engine, and the councillor->party rosters.

A municipality is a YAML file under `config/municipalities/<slug>.yaml`. The roster is the
join key that turns per-councillor roll-call votes into per-party behavior.

`engine` names the crawler front-end: `oncloudos` (Dynasty/CloudOS, `<subdomain>.oncloudos.com`;
Kirkkonummi, Espoo, Länsi-Uusimaa), `ktweb` (Triplan KTweb at `host`; Vantaa) or `cloudnc`
(Innofactor CloudNC at `host`; Vantaa-Kerava). Engines differ in URLs and page layout only —
every engine writes the same meeting JSON.

Rosters are per council term: each Finnish municipal election produces a new council, and a
councillor can switch parties between terms, so a vote must be attributed with the roster of
*its* term. `terms` lists each election and the first day its council sat; a meeting's term
is the latest one whose start is on/before the meeting date.

A wellbeing-services county (hyvinvointialue) is configured the same way: its terms are AV
(aluevaalit) elections and its candidates are selected by `hva_code` instead of
`municipality_code`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .elections import is_county_election

CONFIG_ROOT = Path(__file__).resolve().parent.parent / "config" / "municipalities"


@dataclass
class Term:
    election: str   # e.g. "KV-2025" — the tulospalvelu.vaalit.fi election id
    start: str      # ISO date, first day this council sat (inclusive lower bound)


@dataclass
class Municipality:
    slug: str
    subdomain: str = ""           # oncloudos: `<subdomain>.oncloudos.com`
    engine: str = "oncloudos"     # which crawler front-end owns URL building and parsing
    host: str = ""                # ktweb: the portal's hostname, e.g. `paatokset.vantaa.fi`
    name: str = ""
    municipality_code: str = ""   # stable across elections (Kirkkonummi = 257); KV terms
    hva_code: str = ""            # hyvinvointialue code (Länsi-Uusimaa = 03); AV terms
    terms: list[Term] = field(default_factory=list)   # sorted by start, newest first
    # Manual name->party corrections that win over the election-derived roster (naming
    # variants, or a documented mid-term switch). Applied to every term.
    roster_overrides: dict[str, str] = field(default_factory=dict)
    # Misspelled surnames in surname-only roll calls -> the spelling the participant list uses.
    surname_aliases: dict[str, str] = field(default_factory=dict)
    # A `roster_overrides` name -> its spelling in the candidate file, so `persons` can link the
    # overridden voter to their candidacy (the override itself records only a party).
    candidate_aliases: dict[str, str] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        if self.engine == "ktweb":
            return f"https://{self.host}/ktwebbin/dbisa.dll/ktwebscr"
        if self.engine == "cloudnc":
            return f"https://{self.host}"
        return f"https://{self.subdomain}.oncloudos.com/cgi/DREQUEST.PHP"

    def url(self, **params: str) -> str:
        """An oncloudos `DREQUEST.PHP?page=…&id=…` URL. Other engines build their own."""
        # oncloudos expects raw `&`-joined params; ids like `20262253-5` are safe unencoded.
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{self.base_url}?{query}"

    def area_code(self, election: str) -> str:
        """The code that selects this body's candidates in `election`'s candidate file."""
        return self.hva_code if is_county_election(election) else self.municipality_code

    def term_for_date(self, date: str | None) -> Term | None:
        """The council term covering `date`, or None if the date predates every known term."""
        if not date:
            return None
        for term in self.terms:  # newest first
            if date >= term.start:
                return term
        return None


def load(slug_or_path: str) -> Municipality:
    path = Path(slug_or_path)
    if not path.exists():
        path = CONFIG_ROOT / f"{slug_or_path}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"No municipality config for {slug_or_path!r} (looked in {CONFIG_ROOT})")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    terms = [Term(election=t["election"], start=str(t["start"])) for t in data.get("terms") or []]
    terms.sort(key=lambda t: t.start, reverse=True)
    engine = data.get("engine", "oncloudos")
    if engine == "oncloudos" and not data.get("subdomain"):
        raise ValueError(f"{path}: an oncloudos municipality needs `subdomain`")
    if engine in ("ktweb", "cloudnc") and not data.get("host"):
        raise ValueError(f"{path}: a {engine} municipality needs `host`")
    if engine not in ("oncloudos", "ktweb", "cloudnc"):
        raise ValueError(f"{path}: unknown engine {engine!r} (oncloudos, ktweb or cloudnc)")
    for term in terms:
        county = is_county_election(term.election)
        key = "hva_code" if county else "municipality_code"
        if not data.get(key):
            raise ValueError(f"{path}: term {term.election} needs `{key}`")
    return Municipality(
        slug=data.get("slug", path.stem),
        subdomain=data.get("subdomain", ""),
        engine=engine,
        host=data.get("host", ""),
        name=data.get("name", ""),
        municipality_code=str(data.get("municipality_code", "")),
        hva_code=str(data.get("hva_code", "")),
        terms=terms,
        roster_overrides=data.get("roster_overrides") or {},
        surname_aliases=data.get("surname_aliases") or {},
        candidate_aliases=data.get("candidate_aliases") or {},
    )
