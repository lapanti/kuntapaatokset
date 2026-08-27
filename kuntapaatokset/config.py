"""Municipality configuration: which oncloudos site, and the councillor->party roster.

A municipality is a YAML file under `config/municipalities/<slug>.yaml`. The roster is the
join key that turns per-councillor roll-call votes into per-party behavior; without it, the
crawler still records who voted how, but party attribution stays null.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_ROOT = Path(__file__).resolve().parent.parent / "config" / "municipalities"


@dataclass
class Municipality:
    slug: str
    subdomain: str
    name: str = ""
    election_id: str = ""
    election_municipality_code: str = ""
    # First day of the council term this roster covers (ISO date). Party attribution is only
    # valid for meetings on/after this date — a KV-2025 roster silently misattributes
    # party-switchers on earlier meetings. Pre-term meetings need their own term's roster.
    election_term_start: str = ""
    # Manual name->party corrections that win over the election-derived roster
    # (e.g. a mid-term party switch, or a naming variant not in the candidate file).
    roster_overrides: dict[str, str] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        return f"https://{self.subdomain}.oncloudos.com/cgi/DREQUEST.PHP"

    def url(self, **params: str) -> str:
        from urllib.parse import urlencode

        # oncloudos expects raw `&`-joined params; ids like `20262253-5` are safe unencoded.
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{self.base_url}?{query}"


def load(slug_or_path: str) -> Municipality:
    path = Path(slug_or_path)
    if not path.exists():
        path = CONFIG_ROOT / f"{slug_or_path}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"No municipality config for {slug_or_path!r} (looked in {CONFIG_ROOT})")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    election = data.get("election") or {}
    return Municipality(
        slug=data.get("slug", path.stem),
        subdomain=data["subdomain"],
        name=data.get("name", ""),
        election_id=election.get("id", ""),
        election_municipality_code=str(election.get("municipality_code", "")),
        election_term_start=str(election.get("term_start", "")),
        roster_overrides=data.get("roster_overrides") or {},
    )
