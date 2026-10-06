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


def genitive_candidates(name: str) -> list[str]:
    """`name` plus the nominative forms it could be the genitive of.

    Finnish marks the genitive with a trailing -n on the surname, over stem changes the
    nominative does not show: Mäkinen -> Mäkisen, Huhmarniemi -> Huhmarniemen,
    Björk -> Björkin, Lavanti -> Lavannin (nt -> nn gradation), Kaurila -> Kaurilan.
    Rather than guess which rule applies, offer every reversal and let the caller's roster
    decide which one is a real person.
    """
    out = [name]
    tokens = name.split()
    if not tokens:
        return out
    surname = tokens[-1]
    if not surname.endswith("n"):
        return out
    stem = surname[:-1]
    variants = [stem]
    if stem.endswith("se"):
        variants.append(stem[:-2] + "nen")
    if stem.endswith("e"):
        variants.append(stem[:-1] + "i")
    if stem.endswith("i"):
        variants.append(stem[:-1])
    if "nn" in stem:
        variants.append(stem.replace("nn", "nt"))
    for variant in variants:
        if variant:
            out.append(" ".join(tokens[:-1] + [variant]))
    return out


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
        # A trailing middle initial the candidate file omits: "Särkijärvi Jouni J" (Espoo's
        # äänestyslista) is roster "Särkijärvi Jouni". Only a lone letter is dropped, so two
        # people who differ by a full middle name stay distinct.
        if len(tokens) == 3 and len(tokens[-1]) == 1:
            return self.party(" ".join(tokens[:-1]))
        return None

    def parties(self) -> set[str]:
        """Every party represented in this roster. Used to emit all parties symmetrically."""
        return set(self._by_name.values())

    def resolve_proposer(self, name: str) -> tuple[str | None, str | None]:
        """`(nominative name, party)` for a name that may be in the genitive.

        The äänestysjärjestys names a counter-proposal's author in the genitive ("ne, jotka
        kannattavat Jenny Mäkisen vastaehdotusta"), so a direct lookup misses. Candidate
        de-genitive forms are generated and the roster itself is the validator: a wrong
        candidate simply fails to match, so this cannot invent an attribution. Returns
        `(None, None)` when nothing matches, which is how a non-name ("Asian palauttamista")
        gets rejected.
        """
        for candidate in genitive_candidates(name):
            party = self.party(candidate)
            if party:
                return candidate, party
        return None, None

    def tally(self, names: list[str]) -> dict[str, int]:
        """Count names by party; unmatched names count under the key 'tuntematon'."""
        counts: dict[str, int] = {}
        for name in names:
            party = self.party(name) or "tuntematon"
            counts[party] = counts.get(party, 0) + 1
        return counts
