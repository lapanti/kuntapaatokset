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

Two election types are read, in the same file layout:
- **KV** (kuntavaalit, municipal council): filtered by the municipality code (column 2).
- **AV** (aluevaalit, wellbeing-services county council): filtered by the hyvinvointialue
  code, which AV files carry in the vaalipiiri column (column 1): 03 Länsi-Uusimaa,
  04 Vantaa-Kerava. A county's candidates come from every one of its municipalities.
"""

from __future__ import annotations

import io
import sys
import zipfile

from .http import Fetcher

BASE_URL = "https://tulospalvelu.vaalit.fi"

# Column indices in the `_ehd_maa` CSV (0-based), verified against KV-2025, AV-2022, AV-2025.
_COL_REGION = 1        # vaalipiiri; in AV files, the hyvinvointialue code
_COL_MUNICIPALITY = 2
_COL_PARTY_FI = 11
_COL_NUMBER = 14       # ehdokasnumero, zero-padded ("0069")
_COL_FIRST_NAME = 17
_COL_LAST_NAME = 18


def candidate_zip_url(election_id: str) -> str:
    return f"{BASE_URL}/{election_id}/{election_id.lower()}_ehd_maa.csv.zip"


def is_county_election(election_id: str) -> bool:
    """True for an aluevaalit id (`AV-2025`), False for a kuntavaalit id (`KV-2025`).

    Any other prefix raises: filtering an unknown election on the wrong column would return
    an empty or wrong roster without complaint.
    """
    prefix = election_id.split("-", 1)[0].upper()
    if prefix == "AV":
        return True
    if prefix == "KV":
        return False
    raise ValueError(f"unsupported election {election_id!r}: expected KV-<year> or AV-<year>")


def candidate_id(election_id: str, area_code: str, number: int) -> str:
    """The candidacy key, built from the vaalit.fi candidate file's own fields:
    `{kunta|alue}-{year}:{area code}:{candidate number}`, e.g. `kunta-2025:257:2`,
    `alue-2022:03:100`. Area code as the file writes it (3 digits for a municipality, 2 for a
    county), candidate number unpadded. Stable for as long as the published results are."""
    kind = "alue" if is_county_election(election_id) else "kunta"
    year = election_id.split("-", 1)[1]
    return f"{kind}-{year}:{str(area_code).strip()}:{int(number)}"


def _candidate_rows(fetcher: Fetcher, election_id: str, area_code: str):
    """`("Sukunimi Etunimi", party, number)` per row for one municipality or county; rows
    repeat once per voting district."""
    column = _COL_REGION if is_county_election(election_id) else _COL_MUNICIPALITY
    data = fetcher.get_bytes(candidate_zip_url(election_id))
    code = str(area_code).strip()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        member = archive.namelist()[0]
        with archive.open(member) as handle:
            for raw in handle:
                cols = raw.decode("iso-8859-1").rstrip("\n").split(";")
                if len(cols) <= _COL_LAST_NAME:
                    continue
                if cols[column].strip() != code:
                    continue
                last = cols[_COL_LAST_NAME].strip()
                first = cols[_COL_FIRST_NAME].strip()
                party = cols[_COL_PARTY_FI].strip().lower()
                number = cols[_COL_NUMBER].strip()
                if last and first and party:
                    yield f"{last} {first}", party, int(number) if number.isdigit() else None


def build_roster(fetcher: Fetcher, election_id: str, area_code: str) -> dict[str, str]:
    """Return {"Sukunimi Etunimi": party_code} for one municipality or county.

    `area_code` is the municipality code for a KV election and the hyvinvointialue code for
    an AV election. Party code is the lowercased vaalit.fi abbreviation (vihr, kok, ps, rkp,
    sdp, kesk, vas, kd, prok, ...), which matches the roll-call roster key format
    ("Lastname Firstname").
    """
    return roster_from_rows(list(_candidate_rows(fetcher, election_id, area_code)))


def build_roster_and_candidates(
    fetcher: Fetcher, election_id: str, area_code: str
) -> tuple[dict[str, str], dict[str, list[dict]]]:
    """Both outputs from one read of the national candidate file."""
    rows = list(_candidate_rows(fetcher, election_id, area_code))
    return roster_from_rows(rows), candidates_from_rows(rows, election_id, area_code)


def roster_from_rows(rows: list[tuple]) -> dict[str, str]:
    roster: dict[str, str] = {}
    for key, party, _ in rows:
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


def build_candidates(fetcher: Fetcher, election_id: str, area_code: str) -> dict[str, list[dict]]:
    """Return {"Sukunimi Etunimi": [{"party", "number", "id"}, …]} for one municipality or
    county: the roster plus each candidacy's number and `candidate_id`.

    A list, because two candidates can share a name; a consumer must treat more than one
    entry as ambiguous rather than pick one.
    """
    rows = list(_candidate_rows(fetcher, election_id, area_code))
    return candidates_from_rows(rows, election_id, area_code)


def candidates_from_rows(rows: list[tuple], election_id: str, area_code: str) -> dict[str, list[dict]]:
    # Rows repeat once per voting district, so a candidacy is deduplicated by its number. A row
    # with no readable number cannot be told apart that way; it is kept per party, with no id,
    # so it is never joinable and two such same-name candidates in different parties stay two.
    out: dict[str, dict[tuple, dict]] = {}
    for key, party, number in rows:
        entry = {
            "party": party,
            "number": number,
            "id": candidate_id(election_id, area_code, number) if number is not None else None,
        }
        slot = (0, number, "") if number is not None else (1, 0, party)
        out.setdefault(key, {})[slot] = entry
    return {k: [v[s] for s in sorted(v)] for k, v in sorted(out.items())}
