"""The Matchmaker's vectors kept compactly (vector_store.CompactVectors, handed to hybrid.LLMMatcher from outside
belong/matching/): a fraction of the memory, and the same order of candidates as vectors kept as tuples, so the same
requests go to the judge. Stub judges and embedders only; no network."""
from __future__ import annotations

import hashlib
import random
import sys
import unittest
from array import array

from belong import probe
from belong.demo import DemoSession
from belong.matching.hybrid import (LLMMatcher, MAX_PER_REQUEST, counterpart_likeness, counterpart_order,
                                    embed_parts, read_vectors)
from belong.matching.matcher import Bounds
from belong.vector_store import CompactVectors

DIM = 512


def gaussian_embedder(request: dict) -> dict:
    """A 512-number vector per part of each entry, from a hash of its text: deterministic, the size a real one is."""
    out = {}
    for label, entry in (request.get("listings") or {}).items():
        out[label] = {}
        for part, text in embed_parts(entry).items():
            r = random.Random(hashlib.sha256(repr(text).encode()).digest())
            out[label][part] = [r.gauss(0, 1) for _ in range(DIM)]
    return {"vectors": out}


def unit_parts(r: random.Random, parts=("entry", "wants", "offers")) -> dict:
    labels = ["c1"]
    answer = {"vectors": {"c1": {p: [r.gauss(0, 1) for _ in range(DIM)] for p in parts}}}
    return read_vectors(answer, labels, {"c1": parts})[0]["c1"]


class TheStore(unittest.TestCase):
    def test_a_mapping_of_32_bit_arrays(self):
        store = CompactVectors()
        parts = unit_parts(random.Random(1))
        store[("a", 1)] = parts
        self.assertIn(("a", 1), store)
        self.assertEqual((len(store), list(store)), (1, [("a", 1)]))
        kept = store[("a", 1)]
        self.assertEqual(set(kept), set(parts))
        for part, vec in kept.items():
            self.assertIsInstance(vec, array)
            self.assertEqual((vec.typecode, len(vec)), ("f", DIM))
            self.assertLess(max(abs(x - y) for x, y in zip(vec, parts[part])), 1e-7)
        self.assertIs(store.get(("b", 1)), None)
        store.clear()
        self.assertEqual(len(store), 0)
        with self.assertRaises(ValueError):
            CompactVectors("i")

    def test_a_fraction_of_the_memory(self):
        parts = unit_parts(random.Random(2), ("entry",))
        as_tuple = sys.getsizeof(parts["entry"]) + sum(sys.getsizeof(x) for x in parts["entry"])
        store = CompactVectors()
        store["k"] = parts
        self.assertLess(sys.getsizeof(store["k"]["entry"]) * 7, as_tuple)  # about 2 KB against about 16 KB

    def test_d_keeps_the_numbers_exactly(self):
        parts = unit_parts(random.Random(3))
        store = CompactVectors("d")
        store["k"] = parts
        self.assertEqual({p: tuple(v) for p, v in store["k"].items()}, parts)


class SameOrder(unittest.TestCase):
    def test_every_focus_listings_candidates_come_in_the_same_order(self):
        r = random.Random(7)
        tuples = {}
        for i in range(400):  # some listings with only one of wants and offers, as real ones have
            parts = ("entry", "wants", "offers") if i % 5 else (("entry", "wants") if i % 2 else ("entry", "offers"))
            tuples[f"L{i}"] = unit_parts(r, parts)
        compact = CompactVectors()
        for k, v in tuples.items():
            compact[k] = v
        for f in list(tuples)[:40]:
            cands = [b for b in tuples if b != f]
            orders = []
            for store in (tuples, compact):
                vectors = {b: store[b] for b in cands}
                like = {b: counterpart_likeness(store[f], vectors[b]) for b in cands}
                ranked = sorted(cands, key=lambda b: (-like[b], b))
                orders.append(counterpart_order(ranked, like, vectors, MAX_PER_REQUEST))
            self.assertEqual(orders[0], orders[1], f)

    def test_a_run_over_a_board_sends_the_same_requests(self):
        """Two Matchmakers over one board of 300 synthetic listings, one keeping tuples and one CompactVectors, with a
        cap well under the pairs so the order decides which are sent: the same requests, the same decisions."""
        s = DemoSession(people=300, agent=None, seed=11, matchmaker=probe.agreeable_judge, embedder=gaussian_embedder)
        runs = []
        for vectors in (None, CompactVectors()):
            m = LLMMatcher(probe.agreeable_judge, gaussian_embedder, bounds=Bounds(), max_pairs_per_run=120,
                           vectors=vectors)
            m.match(s.board)
            self.assertGreater(m.last_run.get("over_cap", 0), 0)  # the order mattered
            runs.append(([(x["request"], x["labels"]) for x in m.sent_requests()],
                         {pair: d["how"] for pair, d in m.decisions.items()}))
        self.assertTrue(runs[0][0])
        self.assertEqual(runs[0], runs[1])

    def test_the_demo_and_real_accounts_keep_their_vectors_compactly(self):
        s = probe._real_world(3, embedder=gaussian_embedder)
        self.assertIsInstance(s.matcher._vectors, CompactVectors)
        with s.lock:
            slot = probe._real_account(s, "Odile")
            probe._real_listing(s, slot, "Odile", "a chess partner")
            other = probe._real_account(s, "Imre")
            probe._real_listing(s, other, "Imre", "a chess partner")
            s.run_matchmaker()
        self.assertTrue(s.matcher._vectors)
        self.assertTrue(all(isinstance(v, array) for parts in s.matcher._vectors.values() for v in parts.values()))
        self.assertTrue(s.intros)
        self.assertTrue(s._leak_report()["ok"])


if __name__ == "__main__":
    unittest.main()
