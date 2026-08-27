"""Municipality configuration: which oncloudos site, and the councillor->party rosters.

A municipality is a YAML file under `config/municipalities/<slug>.yaml`. The roster is the
join key that turns per-councillor roll-call votes into per-party behavior.

Rosters are per council term: each Finnish municipal election produces a new council, and a
councillor can switch parties between terms, so a vote must be attributed with the roster of
*its* term. `terms` lists each election and the first day its council sat; a meeting's term
is the latest one whose start is on/before the meeting date.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_ROOT = Path(__file__).resolve().parent.parent / "config" / "municipalities"


@dataclass
class Term:
    election: str   # e.g. "KV-2025" — the tulospalvelu.vaalit.fi election id
    start: str      # ISO date, first day this council sat (inclusive lower bound)


@dataclass
class Municipality:
    slug: str
    subdomain: str
    name: str = ""
    municipality_code: str = ""   # stable across elections (Kirkkonummi = 257)
    terms: list[Term] = field(default_factory=list)   # sorted by start, newest first
    # Manual name->party corrections that win over the election-derived roster (naming
    # variants, or a documented mid-term switch). Applied to every term.
    roster_overrides: dict[str, str] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        return f"https://{self.subdomain}.oncloudos.com/cgi/DREQUEST.PHP"

    def url(self, **params: str) -> str:
        # oncloudos expects raw `&`-joined params; ids like `20262253-5` are safe unencoded.
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{self.base_url}?{query}"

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
    return Municipality(
        slug=data.get("slug", path.stem),
        subdomain=data["subdomain"],
        name=data.get("name", ""),
        municipality_code=str(data.get("municipality_code", "")),
        terms=terms,
        roster_overrides=data.get("roster_overrides") or {},
    )
