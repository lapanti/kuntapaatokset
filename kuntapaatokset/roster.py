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


_STRONG = {"p": "pp", "k": "kk", "t": "tt", "ll": "lt", "rr": "rt", "mm": "mp", "ng": "nk", "d": "t", "v": "p"}
_WEAK_RE = re.compile(r"(ll|rr|mm|ng|p|k|t|d|v)([aeiouyäö]+)$", re.IGNORECASE)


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
    if stem.endswith("kse"):
        variants.append(stem[:-3] + "s")  # Kämpe-Hellenius -> Kämpe-Helleniuksen
    # Weak -> strong consonant gradation on the last cluster: Kilappa -> Kilapan, Männikkö ->
    # Männikön, Kelkka -> Kelkan, Lahti -> Lahden (with the e -> i reversal above).
    for variant in list(variants):
        m = _WEAK_RE.search(variant)
        if m and m.group(1) in _STRONG:
            variants.append(variant[: m.start(1)] + _STRONG[m.group(1)] + m.group(2))
    for variant in variants:
        if variant:
            out.append(" ".join(tokens[:-1] + [variant]))
    return out


class Roster:
    def __init__(self, mapping: dict[str, str]) -> None:
        self._by_name: dict[str, str] = {}
        self._raw: dict[str, str] = {}  # normalized key -> the mapping's raw name behind it
        for raw, party in mapping.items():
            key = normalize(raw)
            self._by_name[key] = party
            self._raw[key] = raw
        # A call name the candidate file wraps in quotes or parentheses ("Kauppinen Sirpa (Siru)")
        # is how a report may print the person ("Siru Kauppinen"). It is added as an alternate
        # "Sukunimi Kutsumanimi" entry, never over an existing one.
        for raw, party in mapping.items():
            call = re.search(r'[("]([^)"]+)[)"]', raw)
            if not call:
                continue
            surname = re.split(r'\s*[("]', raw, maxsplit=1)[0].split()[0]
            alt = normalize(f"{surname} {call.group(1)}")
            if alt not in self._by_name:
                self._by_name[alt] = party
                self._raw[alt] = raw

    def party(self, name: str) -> str | None:
        key = self.key(name)
        return self._by_name[key] if key is not None else None

    def raw_name(self, name: str) -> str | None:
        """The mapping's own spelling of the entry `name` matches (the candidate-file name, or
        the override key), or None. Callers that need provenance resolve through this rather
        than re-normalizing, so they see exactly the entry `party` used."""
        key = self.key(name)
        return self._raw[key] if key is not None else None

    def key(self, name: str) -> str | None:
        """The normalized roster entry `name` matches, or None. `persons` resolves candidacies
        through this, so a name's candidacy and its party come from the same entry."""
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

    def attributed(self, vote: dict, outcome: str) -> list[tuple[str | None, str | None]]:
        """`(party, how)` per voter in `vote[outcome]`, in order. `how` is "roster" for the
        election-data match, "report" where the roster finds nothing but the roll-call report
        itself printed the voter's party (`recorded_parties`, e.g. Vantaa's surname-only 2022
        reports), and None when neither knows. The report never overrides the roster: it only
        fills what the roster cannot place."""
        recorded = vote.get("recorded_parties")
        printed = recorded.get(outcome) if isinstance(recorded, dict) else None
        out = []
        for index, name in enumerate(vote.get(outcome, [])):
            party = self.party(name)
            if party:
                out.append((party, "roster"))
                continue
            stated = printed[index] if isinstance(printed, list) and index < len(printed) else None
            out.append((stated, "report") if stated else (None, None))
        return out

    def tally_vote(self, vote: dict, outcome: str) -> dict[str, int]:
        """`tally` for one outcome of a vote, with report-printed parties filling roster gaps."""
        counts: dict[str, int] = {}
        for party, _ in self.attributed(vote, outcome):
            key = party or "tuntematon"
            counts[key] = counts.get(key, 0) + 1
        return counts

    def tally(self, names: list[str]) -> dict[str, int]:
        """Count names by party; unmatched names count under the key 'tuntematon'."""
        counts: dict[str, int] = {}
        for name in names:
            party = self.party(name) or "tuntematon"
            counts[party] = counts.get(party, 0) + 1
        return counts
