"""Run one share of the test suite, so a pull request's tests run side by side (.github/workflows/ci.yml).

    python3 tools/test_shard.py SHARES INDEX     # e.g. 6 0 ... 6 5: together they are every test, each once

Every test in tests/ is found as `python3 -m unittest` finds it, sorted by its id, and test number n belongs to share
n % SHARES, so the slow files' tests spread over every share. Exit status 1 on any failure or error, like unittest.
With BELONG_QUICK=1 the tests marked full_only (tests/helpers.py) skip: the quick set.
"""
import sys
import unittest
from pathlib import Path


def tests_of(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests_of(item)
        else:
            yield item


def main(argv) -> int:
    shares, index = int(argv[1]), int(argv[2])
    if not 0 <= index < shares:
        raise SystemExit(f"index {index} is not one of 0 to {shares - 1}")
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    found = list(tests_of(unittest.defaultTestLoader.discover(str(root / "tests"), top_level_dir=str(root))))
    mine = sorted(found, key=lambda t: t.id())[index::shares]  # a file that doesn't import is a failing test too
    result = unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite(mine))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
