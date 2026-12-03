"""Measure the Matchmaker AI against the synthetic ground truth (SPEC §8.3).

    python3 tools/compare_judges.py [--n 300] [--seed 7] [--pairs 200] [--k 20] [--yes]

On a board of synthetic people (synth.generate(n, seed)), the Matchmaker AI's judge (matchmaker_openai.OpenAIJudge,
asked through hybrid.LLMMatcher.ask: the same requests, with the same redaction and the same strict reading of the
answer as in matching) judges a sample of the pairs the structured bounds allow, and its embedder
(matchmaker_openai.OpenAIEmbedder, through hybrid.LLMMatcher.embed) orders each sampled listing's candidates. It
prints, against the simulation's ground truth (evaluate.compatible):

  verdicts     precision and recall of "match" both ways, with the pairs it got wrong each way
  order        recall at k of the embedding order: of each listing's truly compatible candidates, the share among its
               k most similar (what the per-run cap lets the judge read first)

and the tokens used. Opt-in and live: it needs the Matchmaker AI's settings (OPENAI_API_KEY, or BELONG_MATCHMAKER_URL
and BELONG_MATCHMAKER_KEY; .env is loaded as `belong serve` loads it), it costs money, and it sends nothing without
--yes (without it, it says how many pairs and requests it would send). Synthetic profiles only. Tests run measure() and
main() with stub judges and embedders, never against a live model.
"""
from __future__ import annotations

import argparse
import hashlib
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from belong.evaluate import compatible  # noqa: E402
from belong.leaks import leak_report  # noqa: E402
from belong.matching.hybrid import MATCH, MAX_PER_REQUEST, LLMMatcher, counterpart_likeness  # noqa: E402
from belong.matching.marketboard import Marketboard  # noqa: E402
from belong.matching.matcher import Bounds  # noqa: E402
from belong.schema import K_CROWD  # noqa: E402
from belong.synth import draft_listing, generate  # noqa: E402
from belong.warden import Clock, Warden, checked_embedder, checked_judge  # noqa: E402

SHOWN_ROWS = 10  # example pairs printed per kind of mistake
FOCUS_FOR_ORDER = 30  # listings whose candidates' embedding order is measured


def board_of(n: int, seed: int) -> tuple:
    """(synthetic people by id, a board of every listing the Warden admits, the Warden), as the simulation's first
    day."""
    personas = {p.person.id: p for p in generate(n, seed)}
    clock = Clock()
    warden = Warden(clock, key=hashlib.sha256(f"compare-judges-{seed}".encode()).digest())
    board = Marketboard()
    for p in personas.values():
        warden.admit(p.person, draft_listing(p, clock.now()), board)
    return personas, board, warden


def plan(board, pairs: int, seed: int) -> tuple:
    """(the bounds' reading of the board, a sample of at most `pairs` of the pairs it allows, whole candidate lists of
    listings taken in a random order so they go as few requests, the listings whose order is measured), the same every
    time for the same seed."""
    run = Bounds().read(board)
    rng = random.Random(seed)
    focus = sorted(f for f in run.lists if run.lists[f])
    rng.shuffle(focus)
    chosen, allowed = set(), set(run.pairs)
    for f in focus:
        for b in run.lists[f]:
            pair = (f, b) if f < b else (b, f)
            if len(chosen) < pairs and pair in allowed:
                chosen.add(pair)
    return run, sorted(chosen), focus[:FOCUS_FOR_ORDER]


def _groups(pairs, per_request: int) -> list:
    """The pairs as few requests as can be: again and again, the listing in the most pairs left is a focus listing
    with all its pairs' other listings as candidates, at most per_request in one request."""
    left, out = set(pairs), []
    while left:
        count = Counter(x for pair in left for x in pair)
        focus = min(count, key=lambda x: (-count[x], x))
        mine = sorted(pair[1] if pair[0] == focus else pair[0] for pair in left if focus in pair)
        left = {pair for pair in left if focus not in pair}
        out += [(focus, mine[i:i + per_request]) for i in range(0, len(mine), per_request)]
    return out


def measure(n: int, seed: int, judge, embedder=None, pairs: int = 200, k: int = 20,
            per_request: int = MAX_PER_REQUEST) -> dict:
    """The judge's verdicts on a sample of the pairs the bounds allow against the ground truth, and the embedder's
    order (recall at k), each request through the Warden's check and the independent audit (A8, A32)."""
    personas, board, warden = board_of(n, seed)
    run, chosen, order_focus = plan(board, pairs, seed)
    matcher = LLMMatcher(judge, embedder)
    matcher.judge = checked_judge(warden, judge, lambda: board, lambda: matcher.payloads, lambda: matcher.labels)
    if embedder is not None:
        matcher.embedder = checked_embedder(warden, embedder, lambda: board, lambda: matcher.embed_payloads,
                                            lambda: matcher.embed_labels)
    verdicts, requests, failed = {}, 0, 0
    for focus, cands in _groups(chosen, per_request):
        requests += 1
        got = matcher.ask(board, focus, cands)
        if got is None:
            failed += 1
            continue
        for b, (fw, cw, fit) in got[0].items():
            verdicts[(focus, b) if focus < b else (b, focus)] = (fw, cw, fit) if focus < b else (cw, fw, fit)
    counts, wrong = Counter(), {"false_yes": [], "false_no": []}
    for pair, verdict in verdicts.items():
        truth = compatible(personas[pair[0]], personas[pair[1]])
        said = verdict[0] == MATCH and verdict[1] == MATCH
        counts[(said, truth)] += 1
        if said != truth:
            wrong["false_yes" if said else "false_no"].append({"pair": list(pair), "ai": list(verdict)})
    yes = counts[(True, True)] + counts[(True, False)]
    real = counts[(True, True)] + counts[(False, True)]
    order = None
    if embedder is not None:
        found = total = 0
        for f in order_focus:
            cands = list(run.lists[f])
            vectors = matcher.embed(board, [f, *cands])
            if f not in vectors:
                continue
            ranked = sorted(cands, key=lambda b: -counterpart_likeness(vectors[f], vectors.get(b)))
            good = {b for b in cands if compatible(personas[f], personas[b])}
            found += len(good & set(ranked[:k]))
            total += len(good)
        order = {"k": k, "recall": round(found / total, 3) if total else None, "compatible": total}
    usage = getattr(judge, "usage", None)
    audit = leak_report(board, [], [], [], [], set(), K_CROWD, 15, judge_requests=matcher.sent_requests(),
                        embed_requests=matcher.sent_embeddings())
    return {"board": {"n": n, "seed": seed, "listings": len(run.listings), "allowed_pairs": len(run.pairs)},
            "asked": {"pairs": len(chosen), "requests": requests, "failed": failed, "answered": len(verdicts)},
            "verdicts": {"precision": round(counts[(True, True)] / yes, 3) if yes else None,
                         "recall": round(counts[(True, True)] / real, 3) if real else None,
                         "counts": {f"{'yes' if s else 'no'}_{'compatible' if t else 'not'}": c
                                    for (s, t), c in sorted(counts.items())}},
            "wrong": wrong, "order": order, "usage": dict(usage) if isinstance(usage, dict) else None,
            "audit": {"ok": audit["ok"], "findings": audit["findings"][:20]}}


def report(result: dict) -> str:
    """The measure as text."""
    b, asked, v = result["board"], result["asked"], result["verdicts"]
    lines = [f"Board: {b['listings']} listings (generate({b['n']}, {b['seed']})), {b['allowed_pairs']} pairs the "
             f"structured bounds allow. Asked the Matchmaker AI about {asked['pairs']} of them in {asked['requests']} "
             f"requests ({asked['failed']} failed); {asked['answered']} pairs answered.",
             f"Verdicts against the ground truth: precision {v['precision']}, recall {v['recall']} ({v['counts']})."]
    for name, title in (("false_yes", "Said match, not compatible"), ("false_no", "Said no, compatible")):
        rows = result["wrong"][name]
        lines.append(f"{title}: {len(rows)}")
        for r in rows[:SHOWN_ROWS]:
            fw, cw, fit = r["ai"]
            lines.append(f"  {r['pair'][0]} + {r['pair'][1]}: AI {fw}/{cw}, fit {fit:.2f}")
    o = result["order"]
    if o:
        lines.append(f"Embedding order: recall at {o['k']} {o['recall']} ({o['compatible']} compatible candidates).")
    a = result["audit"]
    lines.append("Every request passed the leak audit (A8, A32)." if a["ok"] else
                 f"The leak audit found {len(a['findings'])} problem(s) in what was sent: {a['findings'][:3]}")
    u = result["usage"]
    if u:
        lines.append(f"Tokens: {u.get('prompt_tokens', 0)} in, {u.get('completion_tokens', 0)} out "
                     f"({u.get('reasoning_tokens', 0)} reasoning, {u.get('cached_tokens', 0)} cached); calls "
                     f"{u.get('calls', 0)}, failed {u.get('failed', 0)}.")
    return "\n".join(lines)


def main(argv=None, judge_factory=None, embedder_factory=None) -> int:
    ap = argparse.ArgumentParser(prog="compare_judges")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--pairs", type=int, default=200, help="pairs the structured bounds allow to ask about (a sample)")
    ap.add_argument("--k", type=int, default=20, help="how far down the embedding order recall is measured")
    ap.add_argument("--yes", action="store_true", help="send the requests (live: it costs money)")
    args = ap.parse_args(argv)
    if not args.yes:
        _, board, _ = board_of(args.n, args.seed)
        _, chosen, focus = plan(board, max(0, args.pairs), args.seed)
        print(f"Would ask the Matchmaker AI about {len(chosen)} pairs in {len(_groups(chosen, MAX_PER_REQUEST))} "
              f"requests, and its embedder about {len(focus)} listings' candidates. Nothing was sent: add --yes to "
              "send them (live, it costs money).")
        return 0
    from belong.matchmaker_openai import JudgeUnavailable
    if judge_factory is None:
        from belong.__main__ import load_dotenv
        from belong.matchmaker_openai import OpenAIEmbedder, OpenAIJudge
        load_dotenv()
        judge_factory, embedder_factory = OpenAIJudge, embedder_factory or OpenAIEmbedder
    try:
        judge = judge_factory()
        embedder = embedder_factory() if embedder_factory is not None else None
    except JudgeUnavailable as e:
        print(f"The Matchmaker AI can't run: {e}", file=sys.stderr)
        return 2
    print(report(measure(args.n, args.seed, judge, embedder, max(0, args.pairs), max(1, args.k))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
