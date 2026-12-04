"""Where the Matchmaker keeps its embedding vectors (SPEC §8.3, matching/hybrid.py step 6), compactly. OPEN SOURCE.

hybrid.LLMMatcher keeps each listing version's vectors ({part: unit vector}, hybrid.read_vectors) so only new or changed
listings are sent to the embedder. As tuples of Python floats one 512-number vector takes about 16 KB, so a board of
tens of thousands of listings, up to three vectors each, would hold over a gigabyte. CompactVectors keeps each one as an
array of 32-bit floats (2 KB): the same numbers to about seven significant digits, so a cosine moves by well under one
part in a million and the order candidates are read in is the same but for two whose likeness is that close (a vector
only ever orders: it never proposes or refuses a pair). It lives outside belong/matching/ because `array` is not among
the imports matching code may use (matching/__init__.py); the Matchmaker is handed it from outside, as plain data in and
out, like its judge and embedder, and reads it as any mapping. Nothing here reads, sends or writes anything else.
"""
from __future__ import annotations

from array import array
from collections.abc import MutableMapping


class CompactVectors(MutableMapping):
    """A mapping of key -> {part: vector} (what LLMMatcher keeps in _vectors) that stores every vector as array(typecode)
    ("f": 32-bit floats; "d" keeps 64-bit floats exactly, at twice the size). Reading gives the stored arrays, which
    hybrid's cosine reads like the tuples it was given (a length and the numbers in order)."""

    def __init__(self, typecode: str = "f"):
        if typecode not in ("f", "d"):
            raise ValueError("vectors are kept as 32-bit (f) or 64-bit (d) floats")
        self.typecode = typecode
        self._kept = {}

    def __getitem__(self, key):
        return self._kept[key]

    def __setitem__(self, key, parts) -> None:
        self._kept[key] = {part: array(self.typecode, vector) for part, vector in dict(parts).items()}

    def __delitem__(self, key) -> None:
        del self._kept[key]

    def __iter__(self):
        return iter(self._kept)

    def __len__(self) -> int:
        return len(self._kept)

    def __contains__(self, key) -> bool:
        return key in self._kept

    def clear(self) -> None:
        self._kept.clear()

    def values(self):
        return self._kept.values()
