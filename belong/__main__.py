"""Command line (SPEC §8).

  python3 -m belong run    [--n 300] [--seed 7]   simulate, write out/run.json, print summary; then the same
                                                  week with agent dialects (synth.DIALECTS), summary only; then
                                                  both again with invented wishes (synth.INVENTED: a share of agents
                                                  add a must the person never had), with the rule that a must comes
                                                  from the person's own words (agent.ground_wishes, as in every run)
                                                  and without it, to show what it wins back, and with it while their
                                                  agent quotes the person's answer whatever it says (a no too), to show
                                                  what it doesn't; then the dialects' week
                                                  with nobody typing their musts with their values
                                                  (synth.OTHER_WORDS_SHARE): their descriptions still say most of
                                                  them, and the rest (counted in musts: sim.unsaid_musts) only their
                                                  yes to their agent's question keeps; with that yes and by values
                                                  alone, to show what reading values alone would cost on those musts
                                                  (only with --matcher hostile); then people using
                                                  Belong through their own AI (sim.connected_ai_pass), audited with
                                                  A19 and A20; then the ID check and payments through Stripe, played
                                                  in memory (sim.payments_pass: no network), audited with A21 and A22
                           [--matcher ai] [--ai-pairs N]   the default: matching is the Matchmaker AI's, on
                                                  OpenAI's API (BELONG_MATCHMAKER_URL and BELONG_EMBEDDINGS_URL
                                                  name others; it costs money): it judges up to N pairs a round
                                                  (default hybrid.MAX_PER_REQUEST for each person), the rest wait for
                                                  the next round. Without OPENAI_API_KEY (or the endpoint's key) it
                                                  says so and exits 2: there is no rules fallback
                           [--matcher hostile]    stand-ins for the Matchmaker AI that say yes to every pair, answer
                                                  out of shape and send malformed vectors (probe.hostile_judge,
                                                  probe.hostile_embedder; no model, no network, every pair unless
                                                  --ai-pairs): the leak reports, which then audit every request they
                                                  were sent, still pass. CI's run. Writes nothing.
  The other passes (your own AI, payments, public badges) audit mechanics and leaks, not match quality, so they always
  match with the stand-ins: no cost.
  python3 -m belong serve  [--port 8000] [--host 127.0.0.1]   run (if needed) and serve the account site and the
                                                  demo; both are matched by the Matchmaker AI when OPENAI_API_KEY is
                                                  set, and by nothing otherwise (demo.DemoSession)
  python3 -m belong staff  add|remove|list [username]   Belong staff (TRUST.md #126): marks the account with that
                                                  username as staff or not, in BELONG_DB with BELONG_ACCOUNT_KEY (both
                                                  must be set; it never makes a database), or lists staff usernames.
                                                  The only way anyone becomes staff. Prints only "added", "removed",
                                                  "no such account" or the usernames.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .matching.hybrid import MAX_PER_REQUEST
from .matchmaker_openai import JudgeUnavailable, OpenAIEmbedder, OpenAIJudge
from .probe import public_badge_pass
from .sim import RUN_FORMAT, belong_tab, connected_ai_pass, payments_pass, run
from .synth import DIALECT_SHARE, INVENTED_SHARE, OTHER_WORDS_SHARE

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "run.json"


def _current(n: int) -> bool:
    """Is there already a batch run for n people (the demo's own) in today's layout, so the inspector
    matches the demo?"""
    try:
        meta = json.loads(OUT.read_text())["meta"]
        off = meta.get("matchmaker") == "off" and bool(os.environ.get("OPENAI_API_KEY"))  # a key since: run again
        return meta["n"] == n and meta.get("format") == RUN_FORMAT and not off
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _run(n: int, seed: int, **options) -> dict:
    result = run(n=n, seed=seed, **options)
    _write(result)
    return result


def _inspector_run(n: int, seed: int) -> None:
    """The inspector's run of the demo's people, with the Matchmaker AI when it can run (it costs money); without it a
    run that says plainly that nothing was matched (meta "matchmaker": "off"), since there is no rules fallback."""
    try:
        options = {"judge": OpenAIJudge()}
    except JudgeUnavailable:
        _write({"meta": {"n": n, "seed": seed, "format": RUN_FORMAT, "matchmaker": "off"}})
        return
    try:
        options["embedder"] = OpenAIEmbedder()
    except JudgeUnavailable:
        pass
    _summary(_run(n, seed, **options))


def _write(result: dict) -> None:
    OUT.parent.mkdir(exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False))
    tmp.replace(OUT)  # never a half-written file for the inspector


def _summary(result: dict, dialects: dict = None, wrote: bool = True, invented=(), other=()) -> None:
    """invented: (title, with the rule, without it, with it while their agent quotes every answer, a no too) for each
    invented-wish pass, printed after the first two; other: (title, with the person's answers, by values alone) for the
    pass where nobody types their musts with their values, printed last, with how many musts the people have and how
    many of them nothing they typed says (sim.unsaid_musts)."""
    m, lr = result["metrics"], result["leak_report"]
    print(f"People: {result['meta']['n']}   admitted: {m['admitted']}   rejected at entry: {m['entry_rejections']}")
    print(f"Proposals: {m['proposals']}   correct by ground truth: {m['proposals_correct']}   "
          f"precision: {m['precision']}   coverage: {m['coverage']}")
    print(f"Introductions: {m['introductions']}   connections: {m['connections']}")
    used = result["details_in_use"]
    print("Details in use (shared list): " + "   ".join(f"{section}: {len(used[section])}" for section in
                                                       ("details", "scales", "values", "phrases", "places")))
    _leaks(lr)
    if dialects is not None:
        d = dialects["metrics"]
        print(f"With agent dialects ({dialects['meta']['dialects']:.0%} of people): proposals: {d['proposals']}   "
              f"correct by ground truth: {d['proposals_correct']}   precision: {d['precision']}   "
              f"coverage: {d['coverage']}")
        _leaks(dialects["leak_report"], "  ")
    for title, ruled, unruled, quoted in invented:
        for line, run_ in ((title, ruled),
                           ("  Without the rule that a must comes from the person's own words", unruled),
                           ("  With the rule, and their agent quoting the person's answer whatever it says (a no too)",
                            quoted)):
            m = run_["metrics"]
            print(f"{line}: proposals: {m['proposals']}   correct by ground truth: {m['proposals_correct']}   "
                  f"precision: {m['precision']}   coverage: {m['coverage']}   wishes made up: {m['invented_wishes']}   "
                  f"kept as ideally: {m['wishes_kept_ideally']}")
            _leaks(run_["leak_report"], "  ")
    for title, answered, alone in other:
        for line, run_ in ((title, answered), ("  Reading only the values, not the person's yes to their agent's question",
                                               alone)):
            m = run_["metrics"]
            print(f"{line}: proposals: {m['proposals']}   correct by ground truth: {m['proposals_correct']}   "
                  f"precision: {m['precision']}   coverage: {m['coverage']}   musts: {m['musts']}   "
                  f"not in what they typed: {m['musts_unsaid']}   kept as ideally: {m['wishes_kept_ideally']}")
            _leaks(run_["leak_report"], "  ")
    if wrote:
        print(f"Wrote {OUT.relative_to(ROOT)}")


def _leaks(lr: dict, indent: str = "") -> None:
    status = "PASS - no hidden detail was revealed" if lr["ok"] else f"FAIL - {len(lr['findings'])} finding(s)"
    print(f"{indent}Leak report: {status}   checked: {lr['checked']}")
    for f in lr["findings"][:20]:
        print(f"{indent}  [{f['audit']}] {f['detail']}")


def _ai_summary(judge, embedder=None) -> None:
    """What the Matchmaker AI did over both runs: requests, how many failed (their pairs waited), tokens; and its
    embedder's."""
    u = judge.usage
    print(f"Matchmaker AI: {judge.describe()} (synthetic people)   requests: "
          f"{u['calls']}   answered: {u['answered']}   failed (their pairs waited): {u['failed']}   tokens: "
          f"{u['prompt_tokens']} in, {u['completion_tokens']} out ({u['reasoning_tokens']} reasoning)")
    if embedder is not None:
        e = embedder.usage
        print(f"Embeddings: {embedder.describe()}   requests: {e['calls']}   answered: {e['answered']}   failed: "
              f"{e['failed']}   tokens: {e['total_tokens']}")


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Read KEY=VALUE lines from .env (git-ignored) into the environment, without
    overriding anything already set. Used for OPENAI_API_KEY and friends."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        os.environ.setdefault(key, value.strip().strip('"').strip("'"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="belong")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--n", type=int, default=300)
    r.add_argument("--seed", type=int, default=7)
    # Matching is the Matchmaker AI's; the hostile stand-ins run the leak audit with no network (CI).
    r.add_argument("--matcher", choices=("ai", "hostile"), default="ai")
    r.add_argument("--ai-pairs", type=int, default=None)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    # Loopback only unless told otherwise (the hosted container sets BELONG_HOST=0.0.0.0).
    s.add_argument("--host", default=os.environ.get("BELONG_HOST", "127.0.0.1"))
    st = sub.add_parser("staff")
    st.add_argument("action", choices=("add", "remove", "list"))
    st.add_argument("username", nargs="?")
    args = ap.parse_args(argv)

    if args.cmd == "staff":
        return staff(args.action, args.username)

    if args.cmd == "run":
        from .probe import hostile_embedder, hostile_judge  # stand-ins, no network: they cost nothing
        if args.matcher == "ai":
            load_dotenv()
            try:
                judge = OpenAIJudge()
            except JudgeUnavailable as e:
                print(f"The Matchmaker AI can't run: {e}. Matching is the Matchmaker AI's; `python3 -m belong run "
                      "--matcher hostile` runs the leak audit with a stand-in (no network).", file=sys.stderr)
                return 2
            try:
                embedder = OpenAIEmbedder()
            except JudgeUnavailable as e:
                print(f"No embeddings ({e}): candidates are judged in board order.", file=sys.stderr)
                embedder = None
            pairs = MAX_PER_REQUEST * args.n if args.ai_pairs is None else max(0, args.ai_pairs)
            print(f"The Matchmaker AI judges up to {pairs} pairs a round on OpenAI's API (this costs money).")
            options = {"judge": judge, "embedder": embedder, "max_pairs": pairs}
        else:
            options = {"judge": hostile_judge, "embedder": hostile_embedder,
                       "max_pairs": 10 ** 9 if args.ai_pairs is None else max(0, args.ai_pairs)}
        hostile = args.matcher == "hostile"
        # A hostile stand-in's week isn't the inspector's: it's printed, never written.
        result = (run if hostile else _run)(n=args.n, seed=args.seed, **options)
        dialects = run(n=args.n, seed=args.seed, dialects=DIALECT_SHARE, **options)
        # The same two weeks with invented wishes, with the rule, without it, and with it while the agent that made a
        # must up quotes the person's answer whatever it says (a word rule can't tell a yes from a no); only with the
        # stand-ins: OpenAI's model costs money for each.
        invented = [] if args.matcher == "ai" else [
            (title, *(run(n=args.n, seed=args.seed, dialects=share, invented=INVENTED_SHARE, ground=ground,
                          quote_any=quote_any, **options)
                      for ground, quote_any in ((True, False), (False, False), (True, True))))
            for title, share in ((f"With invented wishes ({INVENTED_SHARE:.0%} of listings that aren't dating)", 0.0),
                                 (f"With invented wishes and agent dialects ({DIALECT_SHARE:.0%} of people)",
                                  DIALECT_SHARE))]
        # The dialects' week with nobody typing their musts with their values (their descriptions still say most), with
        # the person's yes when their agent asks whether one their words don't say must be met, and by values alone.
        other = [] if args.matcher == "ai" else [
            (f"With no must typed with its value, and agent dialects ({DIALECT_SHARE:.0%} of people)",
             *(run(n=args.n, seed=args.seed, dialects=DIALECT_SHARE, other_words=OTHER_WORDS_SHARE, answers=answers,
                   **options) for answers in (True, False)))]
        _summary(result, dialects, wrote=not hostile, invented=invented, other=other)
        # The Belong tab's suggestions and opportunity cards, on a board big enough for a crowd (sim.belong_tab): the
        # pass fails unless it let some of each out, so audits A9 and A10 always read real outputs.
        tab = belong_tab(seed=args.seed, judge=hostile_judge)
        print(f"Belong tab ({tab['people']} people): suggestions: {tab['suggestions']}   "
              f"opportunity cards: {tab['opportunities']}   questions about opportunities: {tab['asks']}")
        _leaks(tab["leak_report"], "  ")
        if not (tab["suggestions"] and tab["opportunities"] and tab["asks"]):
            print("  FAIL - the Belong tab's pass let out no suggestion, no opportunity card or no question about "
                  "opportunities, so A9, A10 or A11 read nothing")
        # The person's own AI through the tools (sim.connected_ai_pass): replies, refusals and messages audited (A20).
        # Mechanics and leaks, not quality: always the stand-ins (no cost).
        mine = connected_ai_pass(seed=args.seed, judge=hostile_judge, embedder=hostile_embedder)
        d = mine["done"]
        print(f"Your own AI ({mine['people']} people, {mine['calls']} tool calls): listings saved: {d['saved']}   "
              f"puzzles solved: {d['puzzles']}   answers: {d['answered']}   messages: {d['messages']}   messages "
              f"with a hidden value refused: {d['refused_hidden']}   names in use another way refused: {d['renamed']}"
              f"   sensitive details waiting for a tap: {d['waiting']}   match cards read: {d['cards']}")
        if not d["cards"]:
            print("  FAIL - no match card was read, so A20f read nothing")
        _leaks(mine["leak_report"], "  ")
        # The ID check and payments through Stripe (sim.payments_pass): Stripe played in memory, no network; the pass
        # fails unless requests went to Stripe, so A21 and A22 always read real ones.
        paid = payments_pass(seed=args.seed)
        print(f"Payments (Stripe's sandbox, played in memory): accounts: {paid['accounts']}   verified: "
              f"{paid['verified']}   requests to Stripe: {paid['stripe_requests']}")
        _leaks(paid["leak_report"], "  ")
        if not paid["stripe_requests"]:
            print("  FAIL - the payments pass sent nothing to Stripe, so A21 and A22 read nothing")
        # Public badges applied for through the chat (probe.public_badge_pass): people's agents choose the names and
        # proof, Belong's review and proof check stand-ins (hostile_reviewer and hostile_checker with --matcher hostile,
        # which must open and grant nothing); the pass fails unless applications were let out and a review and a proof
        # check were sent, so A29 and A30 always read real ones.
        public = public_badge_pass(seed=args.seed, hostile=hostile)
        print(f"Public badges (applied for through the chat): lists of applications let out: {public['asks']}   "
              f"reviews sent: {public['requests']}   names given to agents: {public['lists']}   opened: "
              f"{public['made']}   proof checks sent: {public['checks']}   held: {public['held']}")
        _leaks(public["leak_report"], "  ")
        if not (public["asks"] and public["requests"] and public["lists"] and public["checks"]) \
                or (hostile and (public["made"] or public["held"])) or (not hostile and not public["held"]):
            print("  FAIL - the public badge pass let nothing out, sent no review or proof check, or a hostile review "
                  "or check opened or granted a badge")
        reports = [result, dialects, mine, *(r for _, *runs in [*invented, *other] for r in runs), paid]
        if hostile:
            sent = [str(r["leak_report"]["checked"].get("judge_requests", 0)) for r in reports]
            print("Matchmaker AI: a hostile stand-in (no model, no network) that says yes to every pair and answers out "
                  "of shape. Proposals and precision above are what the structured bounds let it make; the leak reports "
                  f"audited every request it was sent ({', '.join(sent[:-1])} and {sent[-1]}).")
        else:
            _ai_summary(options["judge"], options["embedder"])
        return 0 if all(r["leak_report"]["ok"] for r in reports) and tab["leak_report"]["ok"] and tab["suggestions"] \
            and tab["opportunities"] and tab["asks"] and paid["stripe_requests"] and public["leak_report"]["ok"] \
            and public["asks"] and public["requests"] and public["lists"] and public["checks"] \
            and not (hostile and (public["made"] or public["held"])) and (hostile or public["held"]) else 1
    load_dotenv()
    if os.environ.get("BELONG_REQUIRE_PASSWORD") and not os.environ.get("BELONG_PASSWORD"):
        # Hosted (deploy/belong.service, Dockerfile): never start open to everyone by mistake.
        print("BELONG_PASSWORD isn't set. Add it (e.g. to .env) before starting the hosted demo.", file=sys.stderr)
        return 2
    from .server import PEOPLE, serve
    if not _current(PEOPLE):
        # The inspector shows the same people as the demo. Built in the background, so the site
        # starts straight away; the inspector says it's being prepared until then.
        import threading
        OUT.unlink(missing_ok=True)
        threading.Thread(target=lambda: _inspector_run(PEOPLE, 7), daemon=True).start()
    serve(args.port, args.host)
    return 0


def staff(action: str, username, environ=None) -> int:
    """python3 -m belong staff: the server's own database (BELONG_DB) with its key (BELONG_ACCOUNT_KEY), never a new
    one; refused when either is missing, the key doesn't match, or it runs as root on a database owned by someone else
    (its write-ahead files would then belong to root and the service couldn't write)."""
    from .accounts import AccountStore, StoreError, load_account_key
    env = os.environ if environ is None else environ
    path = env.get("BELONG_DB")
    if not path or not env.get("BELONG_ACCOUNT_KEY"):
        print("Set BELONG_DB and BELONG_ACCOUNT_KEY (the server's own).", file=sys.stderr)
        return 2
    if not Path(path).exists():
        print("There is no database at BELONG_DB.", file=sys.stderr)
        return 2
    if hasattr(os, "geteuid") and os.geteuid() == 0 and Path(path).stat().st_uid != 0:
        print("Run this as the database's own user (see README, \"Belong staff\").", file=sys.stderr)
        return 2
    try:
        key = load_account_key(env)
    except StoreError as e:
        print(str(e), file=sys.stderr)
        return 2
    store = AccountStore(path)
    try:
        if not store.check_key(key):
            print("The account key doesn't match this database.", file=sys.stderr)
            return 2
        if action == "list":
            for name in store.staff_usernames():
                print(name)
            return 0
        if not username:
            print("Give a username.", file=sys.stderr)
            return 2
        done = store.set_staff(username, action == "add")
        print(("added" if action == "add" else "removed") if done else "no such account")
        return 0 if done else 1
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
