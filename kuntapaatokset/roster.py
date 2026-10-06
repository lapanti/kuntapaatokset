"""Map councillor names to parties.

Roll-call minutes write names as "Sukunimi Etunimi" (e.g. "Lavanti Lauri"). Rosters may be
keyed either way; lookup is case/space-insensitive and tries the reversed order too, so a
roster entry "Lavanti Lauri" or "Lauri Lavanti" both match a vote for "Lavanti Lauri".
"""

from __future__ import annotations

import re


# Acute and grave accents the candidate file drops but the minutes keep ("Limnéll" / "Limnell").
# ä, ö and å are letters of their own in Finnish and Swedish and are left alone.
_ACCENTS = str.maketrans("éèêëáàâóòôúùûíìîç", "eeeeaaaooouuuiiic")


def normalize(name: str) -> str:
    # Drop periods so a middle initial matches with or without it ("Sinisalo Pekka M." == "…M"),
    # and the quotes or parentheses the candidate file puts around a call name
    # ("Kauppinen Sirpa (Siru)", 'Kauppinen Sirpa "Siru"'), which the minutes write bare.
    bare = re.sub(r'[."()]', "", name)
    return re.sub(r"\s+", " ", bare).strip().lower().translate(_ACCENTS)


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
    def __init__(
        self, mapping: dict[str, str], candidates: dict[str, list[dict]] | None = None
    ) -> None:
        self._by_name = {normalize(k): v for k, v in mapping.items()}
        # Optional {name: [candidacy, …]} for the person-level join (`candidate`). Kept apart
        # from the party map so overrides and fallbacks never invent a candidacy.
        self._candidates = {normalize(k): v for k, v in (candidates or {}).items()}

    def party(self, name: str) -> str | None:
        key = self.key(name)
        return self._by_name[key] if key is not None else None

    def candidate(self, name: str) -> list[dict] | None:
        """The candidacies the matched roster entry has, or None. Matched with exactly the
        rules `party` uses, so a name gets a candidacy only where it also gets its party
        from the same entry."""
        key = self.key(name)
        return self._candidates.get(key) if key is not None else None

    def key(self, name: str) -> str | None:
        """The normalized roster entry `name` matches, or None."""
        n = normalize(name)
        if n in self._by_name:
            return n
        tokens = n.split()
        if len(tokens) == 2:
            reversed_name = " ".join(reversed(tokens))
            if reversed_name in self._by_name:
                return reversed_name
        # A trailing middle name the candidate file omits: "Särkijärvi Jouni J", "Jama Mohamed
        # Ali", "Sistonen Markku Markku" (Espoo's äänestyslista) are roster "Särkijärvi Jouni",
        # "Jama Mohamed", "Sistonen Markku". The exact form was tried first, so a roster that
        # lists both "Virtanen Mika" and "Virtanen Mika Petteri" still tells them apart.
        if len(tokens) == 3:
            # "Nina af Hällström" (first name first, two-word surname) is roster
            # "af Hällström Nina".
            rotated = " ".join(tokens[1:] + tokens[:1])
            if rotated in self._by_name:
                return rotated
            # "Anni Juulia Tuomainen" (Vantaa's report, first names first) is roster
            # "Tuomainen Anni Juulia".
            surname_first = " ".join(tokens[-1:] + tokens[:-1])
            if surname_first in self._by_name:
                return surname_first
            return self.key(" ".join(tokens[:-1]))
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
