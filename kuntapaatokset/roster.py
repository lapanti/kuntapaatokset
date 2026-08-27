"""Map councillor names to parties.

Roll-call minutes write names as "Sukunimi Etunimi" (e.g. "Lavanti Lauri"). Rosters may be
keyed either way; lookup is case/space-insensitive and tries the reversed order too, so a
roster entry "Lavanti Lauri" or "Lauri Lavanti" both match a vote for "Lavanti Lauri".
"""

from __future__ import annotations

import re


def normalize(name: str) -> str:
    # Drop periods so a middle initial matches with or without it ("Sinisalo Pekka M." == "…M").
    return re.sub(r"\s+", " ", name.replace(".", "")).strip().lower()


class Roster:
    def __init__(self, mapping: dict[str, str]) -> None:
        self._by_name = {normalize(k): v for k, v in mapping.items()}

    def party(self, name: str) -> str | None:
        n = normalize(name)
        if n in self._by_name:
            return self._by_name[n]
        tokens = n.split()
        if len(tokens) == 2:
            reversed_name = " ".join(reversed(tokens))
            if reversed_name in self._by_name:
                return self._by_name[reversed_name]
        return None

    def tally(self, names: list[str]) -> dict[str, int]:
        """Count names by party; unmatched names count under the key 'tuntematon'."""
        counts: dict[str, int] = {}
        for name in names:
            party = self.party(name) or "tuntematon"
            counts[party] = counts.get(party, 0) + 1
        return counts
