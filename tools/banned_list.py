"""Maintain the list of words that aren't allowed (belong/banned_words.txt; belong/banned.py; SPEC §2).

  python3 tools/banned_list.py --check "some text"            prints only "refused" or "fine" (and the kinds it is refused for)
  python3 tools/banned_list.py --add WORD --mode t --cat slur  adds an entry (t: whole word; s: inside words, 6+ letters)
  python3 tools/banned_list.py --remove LINE                   removes the entry on that line of the file
  python3 tools/banned_list.py --reveal                        prints the decoded list, for review in a terminal only

Before adding, check: a word people use to name themselves or their community (a sexuality, a gender identity, an
ethnicity, a religion, a disability) is never an entry, a reclaimed one included. --add refuses a word that would
refuse a word, a name or two adjacent words of the ordinary sample (banned.add_problem). Never run --reveal in CI or
pipe it to a log. Nothing here prints a word except --reveal.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from belong import banned  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check")
    ap.add_argument("--add")
    ap.add_argument("--mode", choices=("t", "s"), default="t")
    ap.add_argument("--cat", choices=banned.CATEGORIES, default="slur")
    ap.add_argument("--remove", type=int)
    ap.add_argument("--reveal", action="store_true")
    a = ap.parse_args()
    lines = banned.LIST_FILE.read_text(encoding="utf-8").splitlines()
    if a.check is not None:
        kinds = [k for k in banned.KINDS if banned.problems(a.check, k)]
        print(f"refused ({', '.join(kinds)})" if kinds else "fine")
        return 0
    if a.add is not None:
        problem = banned.add_problem(a.add, a.mode, a.cat)
        if problem:
            print(problem)
            return 1
        lines.append(f"{a.mode} {a.cat} {banned.encode(a.add.strip().casefold())}")
        banned.LIST_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Added on line {len(lines)}.")
        return 0
    if a.remove is not None:
        if not 0 < a.remove <= len(lines) or lines[a.remove - 1].startswith("#"):
            print("No entry on that line.")
            return 1
        del lines[a.remove - 1]
        banned.LIST_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Removed line {a.remove}.")
        return 0
    if a.reveal:
        for n, line in enumerate(lines, 1):
            if line.strip() and not line.startswith("#"):
                parts = line.split()
                print(n, *parts[:-1], banned.decode(parts[-1]))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
