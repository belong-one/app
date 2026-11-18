"""CONNECTING.md, the guide for other front ends (STANDARD.md): its compute puzzle reads as Belong's doors hand it out.
The challenge's shape is the one in belong/doors.py on the accounts work (POW_VERSION "b1", _CHALLENGE), copied here
because this branch doesn't carry doors.py: change both together."""
from __future__ import annotations

import re
import unittest
from pathlib import Path
from urllib.parse import unquote

GUIDE = (Path(__file__).resolve().parent.parent / "CONNECTING.md").read_text()
POW_VERSION = "b1"
CHALLENGE = re.compile(rf"{POW_VERSION}\.([0-9a-f]{{32}})\.([0-9]{{1,2}})\.([0-9]{{8}}T[0-9]{{6}}Z)\.([0-9a-f]{{64}})")
COUNTER_MAX = 20


class ThePuzzle(unittest.TestCase):
    def test_the_example_puzzle_is_a_challenge_as_belong_hands_it_out_and_a_counter(self):
        found = re.findall(r"[?&]puzzle=([^&\s]+)", GUIDE) + re.findall(r'"puzzle": "([^"]+)"', GUIDE)
        self.assertTrue(found, "an example sends a puzzle with a new listing")
        for value in found:
            challenge, sep, counter = unquote(value).rpartition(":")
            self.assertEqual(sep, ":", value)
            self.assertIsNotNone(CHALLENGE.fullmatch(challenge), challenge)
            self.assertTrue(counter.isascii() and counter.isdigit() and len(counter) <= COUNTER_MAX, counter)

    def test_the_guide_says_the_challenges_shape_and_version(self):
        text = " ".join(GUIDE.split())
        self.assertIn(f"`{POW_VERSION}.<nonce>.<bits>.<expiry>.<signature>`", text)
        self.assertIn("at most 20", text)


if __name__ == "__main__":
    unittest.main()
