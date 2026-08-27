"""Build a councillor->party roster from Finnish election open data.

The oncloudos minutes record who attended and how each named councillor voted, but never
their party. Party comes from the Ministry of Justice open data at tulospalvelu.vaalit.fi:
one national candidate file per election covers every municipality, so a new municipality
needs only its municipality code — no hand-typed roster.

File: `<election>/<election-lower>_ehd_maa.csv.zip` (e.g. `KV-2025/kv-2025_ehd_maa.csv.zip`),
a single semicolon-delimited, ISO-8859-1 CSV with no header. One row per candidate per
voting district (heavily duplicated); we keep the distinct candidates for one municipality.

Mapping every *candidate* (not just the elected) to a party is deliberate: valtuusto votes
are cast by elected members and their deputies (varavaltuutetut), all of whom are candidates,
so the full candidate list covers every possible voter. Non-elected candidates who never
substitute simply never appear in a roll call.
"""

from __future__ import annotations

import io
import sys
import zipfile

from .http import Fetcher

BASE_URL = "https://tulospalvelu.vaalit.fi"

# Column indices in the `_ehd_maa` CSV (0-based), verified against KV-2025.
_COL_MUNICIPALITY = 2
_COL_PARTY_FI = 11
_COL_FIRST_NAME = 17
_COL_LAST_NAME = 18


def candidate_zip_url(election_id: str) -> str:
    return f"{BASE_URL}/{election_id}/{election_id.lower()}_ehd_maa.csv.zip"


def build_roster(fetcher: Fetcher, election_id: str, municipality_code: str) -> dict[str, str]:
    """Return {"Sukunimi Etunimi": party_code} for one municipality.

    Party code is the lowercased vaalit.fi abbreviation (vihr, kok, ps, rkp, sdp, kesk, vas,
    kd, prok, ...), which matches the roll-call roster key format ("Lastname Firstname").
    """
    data = fetcher.get_bytes(candidate_zip_url(election_id))
    code = str(municipality_code).strip()
    roster: dict[str, str] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        member = archive.namelist()[0]
        with archive.open(member) as handle:
            for raw in handle:
                cols = raw.decode("iso-8859-1").rstrip("\n").split(";")
                if len(cols) <= _COL_LAST_NAME:
                    continue
                if cols[_COL_MUNICIPALITY].strip() != code:
                    continue
                last = cols[_COL_LAST_NAME].strip()
                first = cols[_COL_FIRST_NAME].strip()
                party = cols[_COL_PARTY_FI].strip().lower()
                if last and first and party:
                    key = f"{last} {first}"
                    # Same-name candidates in different parties would silently misattribute;
                    # warn so it can be disambiguated via roster_overrides instead.
                    if key in roster and roster[key] != party:
                        print(
                            f"  WARNING roster collision: {key!r} is both "
                            f"{roster[key]!r} and {party!r}",
                            file=sys.stderr,
                        )
                    roster[key] = party
    return dict(sorted(roster.items()))
