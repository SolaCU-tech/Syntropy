"""Entity resolution: spotting names that may be the same customer (spec section 7).

"Mr Ade", "Ade O." and "Adebayo" may be one person. We propose groups of possible
duplicates; the owner decides. Nothing is ever merged silently.
"""

import difflib
import re
from collections import defaultdict

HONORIFICS = {
    "mr",
    "mrs",
    "miss",
    "ms",
    "dr",
    "chief",
    "alhaji",
    "alhaja",
    "madam",
    "mama",
    "baba",
    "oga",
    "aunty",
    "auntie",
    "uncle",
    "engr",
    "prof",
    "pastor",
    "rev",
    "sir",
    "hon",
}
SIMILARITY = 0.86


def name_tokens(name: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", name.casefold())
    return [w for w in words if w not in HONORIFICS]


def _related(a: list[str], b: list[str]) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    first_a, first_b = a[0], b[0]
    short, long_ = sorted((first_a, first_b), key=len)
    if len(short) >= 3 and long_.startswith(short):
        rest_a, rest_b = a[1:], b[1:]
        if not rest_a or not rest_b:
            return True
        # "Ade O." vs "Adebayo Okafor": the remaining words agree by initial.
        return all(x[0] == y[0] for x, y in zip(rest_a, rest_b, strict=False))
    joined_a, joined_b = " ".join(a), " ".join(b)
    return difflib.SequenceMatcher(None, joined_a, joined_b).ratio() >= SIMILARITY


def duplicate_groups(names: dict[str, str]) -> list[list[str]]:
    """Group the keys of ``names`` (key -> display name) that may be the same entity.

    Only groups with two or more members are returned, each sorted, in a stable order.
    """
    tokens = {k: name_tokens(v) for k, v in names.items()}
    blocks: dict[str, list[str]] = defaultdict(list)
    for key, toks in tokens.items():
        if toks:
            blocks[toks[0][:2]].append(key)

    parent = {k: k for k in names}

    def find(k: str) -> str:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for members in blocks.values():
        members.sort()
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                if _related(tokens[a], tokens[b]):
                    parent[find(a)] = find(b)

    groups: dict[str, list[str]] = defaultdict(list)
    for key in names:
        groups[find(key)].append(key)
    result = [sorted(g) for g in groups.values() if len(g) > 1]
    return sorted(result)
