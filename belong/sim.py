"""End-to-end simulation of one week (SPEC §8).

  Day 0  Each personal agent drafts a listing (last changed some days ago); the Warden's entry check
         admits it or not. The Warden builds the shared list of details in use.
  Day 1  Matchmaker round 1 -> follow-up questions -> Warden exit -> agents answer
         -> updated listings re-enter through the Warden.
  Day 2  The day's shared list. Matchmaker round 2 -> proposals -> Warden exit -> introductions.
  Day 3  People say yes/no. Hidden details stay hidden after a match too (there is no reveal).
  Then   Leak report (every shared list included) + match-quality evaluation.

With dialects, a share of the synthetic people's agents write a detail differently from most agents
(synth.DIALECTS): the same week, to show that costs matches but never makes a wrong one.

A wish an agent saves as one that must be met stays so only when the person's own words say it (SPEC §5): every
drafted listing goes through agent.ground_wishes, and at exactness 0.8 or more agent.ground_exactness, as a model
agent's saves do in the demo (said_listing; ground=False leaves that out, to measure what it wins back). Its first save
is held to what the synthetic person typed (their description, and their words for each must, with its value:
synth.say_musts); for each wish it kept as ideally their agent asks whether it must be met, they answer (synth.answer:
yes for a must they have, however their agent wrote it, no for one it made up), and it saves again quoting a yes, which
counts only as their answer, the message they typed next (agent.answered). So every must a person really has stays
one, and a run with the rule matches exactly as one without it. With invented wishes, a share of the agents of listings
that aren't dating add a must the person never had (synth.INVENTED), quoting the first words of their description for
it: truth is unchanged, so it costs matches and never makes a wrong one, and the rule wins most of them back, unless
their agent then quotes the person's no as their answer (quote_any), which a word rule can't tell from a yes. With
musts said in other words, a share of people type no message with the values of their musts
(synth.OTHER_WORDS_SHARE); their descriptions still say most of them, so only the rest depend on their answers (the
run counts both, in musts: unsaid_musts). With their answers, every one stays a must; read by its values alone
(answers=False, to measure it) each of the rest would be kept as ideally, and with dialects, where the other listing
doesn't show that detail, that makes wrong matches.

The Matchmaker is the Matchmaker AI (matching/hybrid.py), as in the product: structured bounds in code, every pair's
verdict the judge's, at most max_pairs pairs judged a round, the rest waiting for the next (each matching day runs until
nothing waits for the cap or a vector, or ROUNDS_MAX rounds). `belong run` uses OpenAI's model (it costs money);
`belong run --matcher hostile` passes stand-ins that answer as badly as they can (probe.hostile_judge,
probe.hostile_embedder: no model, no network), to run the leak audit's mechanics, as CI does. A run needs a judge: there
is no rules fallback. Each request goes to the judge or the embedder only once it passes the Warden's check
(warden.exit_judge_request, warden.exit_embed_request, a receipt each), and the leak report then also audits every
request either was sent (leaks.py, A8 and A32) and that every proposal was judged (R7).

Returns one JSON-serialisable dict, written to out/run.json for the web inspector.
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import replace

from . import agent, your_info
from .evaluate import compatible, evaluate
from .badges import seed_key, seeded_held
from .leaks import leak_report
from collections import Counter

from .matching.hybrid import MAX_PAIRS_PER_RUN, LLMMatcher
from .matching.marketboard import Marketboard
from .matching.matcher import Bounds
from .schema import OPPORTUNITIES_MAX, SHOWN, value_to_json
from .synth import ANSWER_YES, answer, draft_listing, generate
from .warden import Clock, Warden, checked_embedder, checked_judge

# The Belong tab's pass (belong_tab): enough synthetic people that some "looking for" is shown by K_CROWD different people
# in one place (the 300 of a week never get there), the share who tell their agent about one more interest of theirs,
# and the share who turn opportunities on.
TAB_PEOPLE, TOLD_SHARE, OPPORTUNITIES_SHARE = 1200, 0.5, 0.15

# The layout of out/run.json; a file in another layout is rebuilt rather than shown (__main__._current).
RUN_FORMAT = 3
# Matching rounds a simulated day runs at most while pairs wait for the run's cap or a vector (each round judges at most
# max_pairs more pairs; with OpenAI's model, each costs money).
ROUNDS_MAX = 10


def _settled(matcher, board):
    """One matching day: rounds until no pair waits for the run's cap or a vector (or for an answer on its way), at most
    ROUNDS_MAX; the last round's result, which holds every verdict so far (kept per pair of listing versions)."""
    result = matcher.match(board)
    for _ in range(ROUNDS_MAX - 1):
        how = Counter(d["how"] for d in matcher.decisions.values()) if isinstance(matcher, LLMMatcher) else Counter()
        if not (how["cap"] or how["embedding"] or how["waiting"]):
            break
        result = matcher.match(board)
    return result


def run(n: int = 300, seed: int = 7, judge=None, embedder=None, matcher=None, k_crowd: int = 20,
        approach_limit: int = 15, per_round: int = 3, dialects: float = 0.0, max_pairs: int = MAX_PAIRS_PER_RUN,
        invented: float = 0.0, ground: bool = True, other_words: float = 0.0, answers: bool = True,
        quote_any: bool = False) -> dict:
    """judge: the Matchmaker AI's judge (request -> answer), required (a stand-in for the leak audit's run); embedder:
    its embedder (request -> answer), or None for board order. matcher: a Matcher of the caller's own instead.
    invented: the share of listings that aren't dating whose agent adds a must the person never had (synth.INVENTED;
    INVENTED_SHARE in the batch run's invented-wish passes). ground: a must stays one only if the person's own words
    say it (agent.ground_wishes), as in the product; False only to measure what that rule wins back. other_words: the
    share of people who type no message with the values of their musts (OTHER_WORDS_SHARE in the batch run's last
    pass; their descriptions still say most of them: metrics musts and musts_unsaid).
    answers: their answers to their agent's question whether a wish kept as ideally must be met count, as in the
    product; False only to measure what reading values alone would cost. quote_any: their agent quotes their answer
    whatever it says, a no too (said_listing), to measure what the rule wins back from an agent that stays
    over-eager."""
    rng = random.Random(seed + 1)
    personas = {p.person.id: p for p in generate(n, seed, dialects, invented, other_words)}
    # The demo's seeded badge (SPEC §2, "Badges"), as the live demo gives it: about one person in badges.SEEDED_SHARE
    # holds it (Person.held, a keyed draw that takes nothing from the run's random numbers), and no listing asks for it,
    # so matching is as before while the audit (A15) reads real holders.
    held_key = seed_key(seed)
    for p in personas.values():
        p.person = replace(p.person, held=seeded_held(held_key, p.person.id, Clock().now()[:10]))
    # The Warden allows up to approach_limit introductions a day; the Matchmaker proposes at most
    # per_round for each person in one round, so nobody gets them all at once.
    if matcher is None:
        if judge is None:
            raise ValueError("Matching is the Matchmaker AI's: a run needs a judge (a stand-in for the leak audit).")
        matcher = LLMMatcher(judge, embedder, bounds=Bounds(k_crowd=k_crowd, max_per_person=per_round),
                             max_pairs_per_run=max_pairs)
    clock = Clock()
    # In the real room this key belongs to the auditors; here it's derived from the seed
    # so runs are reproducible.
    warden = Warden(clock, key=hashlib.sha256(f"audit-key-{seed}".encode()).digest(),
                    approach_limit_per_day=approach_limit)
    board = Marketboard()
    if judge is not None and isinstance(matcher, LLMMatcher) and matcher.judge is judge:
        # Every request goes to the judge only once it passes the Warden's check, as in the demo.
        matcher.judge = checked_judge(warden, judge, lambda: board, lambda: matcher.payloads, lambda: matcher.labels)
    if embedder is not None and isinstance(matcher, LLMMatcher) and matcher.embedder is embedder:
        matcher.embedder = checked_embedder(warden, embedder, lambda: board, lambda: matcher.embed_payloads,
                                            lambda: matcher.embed_labels)

    # Day 0: entry
    entry_log, kept_ideally, musts, unsaid = {}, 0, 0, 0
    for pid, p in personas.items():
        listing = draft_listing(p, clock.now())
        had, missing = unsaid_musts(listing, p)
        musts, unsaid = musts + had, unsaid + missing
        if ground:
            listing, ideally = said_listing(listing, p, answers, quote_any)
            kept_ideally += len(ideally)
        entry_log[pid] = warden.admit(p.person, listing, board, history=True)  # the synthetic history's own times
    admitted = {pid for pid, r in entry_log.items() if r.accepted}
    # Each description as it went live, which is what the live demo has: answers to this run's
    # follow-up questions are added to it below, and the inspector marks them as such.
    as_entered = {pid: board.listing(pid).intent_text for pid in admitted}
    # The shared list every agent reads (it counts listings unchanged for a week, so it has entries
    # from the first day). Synthetic agents write their details already; each list is audited below.
    details_lists = [warden.details_in_use(board)]

    # Day 1: follow-ups
    clock.advance(days=1)
    round1 = _settled(matcher, board)
    # Follow-ups that wait for someone else's "no" aren't asked in this one-pass simulation.
    followups_out = [fo for fo in (warden.exit_followup(f, board, board.changes) for f in round1.followups if not f.after) if fo]
    for fo in followups_out:
        p = personas[fo.person_id]
        updated = agent.answer_followup(p, board.listing(fo.person_id), fo.question_id, clock.now(), rng, fo.phrase)
        warden.admit(p.person, updated, board)

    # Day 2: proposals -> introductions
    clock.advance(days=1)
    details_lists.append(warden.details_in_use(board))
    round2 = _settled(matcher, board)
    intros = [i for i in (warden.exit_introduction(pr, board, board.changes) for pr in round2.proposals) if i]

    # Day 3: decisions (hidden details are never shown to anyone, a match changes nothing)
    clock.advance(days=1)
    decisions, connections = {}, set()
    for intro in intros:
        a, b = personas[intro.person_a], personas[intro.person_b]
        good = compatible(a, b)
        # A close match goes to its one recipient first; the other person only sees it after a yes.
        order = sorted((intro.person_a, intro.person_b), key=lambda pid: pid != intro.one_way_to)
        for pid in order:
            yes = rng.random() < (0.85 if good else 0.25)
            decisions[(intro.intro_id, pid)] = yes
            passed = warden.record_decision(intro.intro_id, pid, yes, board)
            if intro.one_way_to and not (yes and passed):
                break
        if warden.is_connected(intro.intro_id):
            connections.add(frozenset((intro.person_a, intro.person_b)))

    intro_dicts = [i.to_dict() for i in intros]
    followup_dicts = [f.to_dict() for f in followups_out]
    list_dicts = [d.to_dict() for d in details_lists]
    receipt_dicts = [r.to_dict() for r in warden.receipts]

    # Every request the judge and the embedder were sent is audited too (A8, A32), against the board as it was then,
    # and every proposal must have been judged (R7).
    ai = isinstance(matcher, LLMMatcher)
    report = leak_report(board, intro_dicts, followup_dicts, receipt_dicts,
                         round2.proposals, connections, k_crowd, approach_limit, details_lists=list_dicts,
                         judge_requests=matcher.sent_requests() if ai else None,
                         judge_dropped=matcher.payloads_dropped if ai else 0,
                         judged_pairs=matcher.dropped_pairs if ai else None,
                         embed_requests=matcher.sent_embeddings() if ai else None)
    metrics = evaluate(personas, admitted, round2.proposals, intro_dicts, connections)
    metrics["entry_rejections"] = _count_rejections(entry_log)
    # Wishes their agents made up (synth.INVENTED), and wishes saved as musts that were kept as ideally in the end, after
    # the person's answers (agent.ground_wishes, said_listing), whether made up or not.
    metrics["invented_wishes"] = sum(1 for p in personas.values() if p.invented)
    metrics["wishes_kept_ideally"] = kept_ideally
    # People who said their musts in other words than the values their agent writes (synth.OTHER_WORDS_SHARE).
    metrics["musts_in_other_words"] = sum(1 for p in personas.values() if p.other_words)
    # Counted in musts, not people: every must the people have on their agents' drafts, and those nothing they typed
    # says (unsaid_musts), which only their yes to their agent's question keeps (their descriptions still say the rest).
    metrics["musts"], metrics["musts_unsaid"] = musts, unsaid

    return {
        "meta": {"n": n, "seed": seed, "k_crowd": k_crowd, "approach_limit": approach_limit,
                 "matcher": type(matcher).__name__, "dialects": dialects, "invented": invented, "ground": ground,
                 "other_words": other_words, "answers": answers, "quote_any": quote_any, "format": RUN_FORMAT,
                 # The last round's counts of how each pair was decided or why it waits (hybrid.last_run).
                 **({"matchmaker_ai": dict(matcher.last_run)} if isinstance(matcher, LLMMatcher) else {})},
        "leak_report": report,
        "metrics": metrics,
        "people": [_person_row(p, board, entry_log[pid], as_entered.get(pid)) for pid, p in personas.items()],
        "proposals_internal": [_proposal_row(pr, personas) for pr in round2.proposals],
        "introductions": [{**d, "a_said_yes": decisions.get((d["intro_id"], d["person_a"])),
                           "b_said_yes": decisions.get((d["intro_id"], d["person_b"]))} for d in intro_dicts],
        "followups": followup_dicts,
        # The list the agents read on the last day (vocabulary, built_at, board_change); all were audited (A7).
        "details_in_use": list_dicts[-1],
        # The inspector shows a tally per check and the latest 100; the full chain was audited above (A5, A6).
        "receipts": receipt_dicts[-100:],
        "receipts_total": len(receipt_dicts),
        "receipt_tally": _tally(receipt_dicts),
    }


def unsaid_musts(listing, p) -> tuple:
    """(musts, unsaid): how many wishes (about them or both) their agent's draft has as musts that the person has (never
    one their agent made up, synth.INVENTED), and how many of those nothing they typed (their description and their
    words for each must, synth.say_musts) says (agent.wish_said). Only the person's yes to their agent's question keeps
    an unsaid one (said_listing); with musts said in other words (synth.OTHER_WORDS_SHARE) their description still says
    the rest."""
    typed = agent.said_words([p.intent_text, *p.said])
    had = [f for f in listing.fields if f.about in agent.WISHES and f.required and f.key != p.invented]
    return len(had), sum(1 for f in had if not agent.wish_said(f, typed))


def said_listing(listing, p, answers: bool = True, quote_any: bool = False) -> tuple:
    """A synthetic person's listing as their agent may save it, held to the rule that a must comes from the person's
    own words (agent.ground_wishes, and at exactness 0.8 or more agent.ground_exactness) as a model agent's saves are
    in the demo. Its first save: each wish written as a must that what they typed (their description and their words
    for each must, synth.say_musts) doesn't say is kept as ideally, whatever their agent quotes for it (their_words),
    and a listing that exact with such a wish is made less exact. Then, unless answers is False, their agent asks about
    each of those, they answer in the message they type next (synth.answer), and it saves again (as exact as before),
    quoting each yes as theirs for that must: a quote that counts only as their answer, all in that message
    (agent.answered). quote_any: their agent quotes their answer whatever it says, a no too, as an agent that stays
    over-eager may (a word rule can't tell a yes from a no). Returns (listing, the keys of the wishes kept as ideally
    in the end)."""
    typed = [p.intent_text, *p.said]

    def save(words, quotes, before=None, before_exactness=None, after=None):
        fields, ideally = agent.ground_wishes(listing.fields, words, quotes, before, after)
        exactness, loose = agent.ground_exactness(listing.exactness, fields, words, quotes, before, before_exactness,
                                                  after)
        return fields, exactness, ideally + [key for key in loose if key not in ideally]

    fields, exactness, ideally = save(agent.said_words(typed), p.their_words)
    if answers and ideally:
        replies = {key: answer(p, key) for key in ideally}
        quotes = {key: text for key, text in replies.items() if quote_any or text == ANSWER_YES}
        fields, exactness, ideally = save(agent.said_words([*typed, *replies.values()]), quotes, fields, exactness,
                                          {key: [text] for key, text in replies.items()})
    return (replace(listing, fields=tuple(fields), exactness=exactness) if ideally else listing), ideally


def _tally(receipts) -> dict:
    out = {}
    for r in receipts:
        out.setdefault(r["check"], {"pass": 0, "fail": 0})[r["result"]] += 1
    return out


def _count_rejections(entry_log) -> dict:
    out = {}
    for r in entry_log.values():
        for c in r.failed_checks:
            out[c] = out.get(c, 0) + 1
    return out


def _person_row(p, board, entry, as_entered=None) -> dict:
    pid = p.person.id
    listing = board.listing(pid) if pid in board else None
    text = listing.intent_text if listing else p.intent_text
    # What this run's follow-up answers added to the description ("Aged 25 to 39."); the live demo's
    # listing is the description as it went live, without them.
    answered = text[len(as_entered):].strip() if as_entered and text != as_entered and text.startswith(as_entered) else ""
    kind = listing.get("kind") if listing else None
    return {
        "id": pid,
        "verified": p.person.verified,
        "door": p.person.door,  # the way their account was opened (presenter only: never shown to anyone)
        "admitted": entry.accepted,
        "entry_problems": entry.problems,
        "kind": kind.value if kind else p.values.get("kind"),  # the kind of match on their listing
        "story": p.truth.kind,  # ground truth (synth.KINDS), never on the listing
        "dialect": p.dialect,
        "intent_text": text,  # as matching read it at the end of this run
        "intent_as_entered": as_entered if as_entered is not None else text,  # as in the live demo
        "answered_in_run": answered,
        "exactness": listing.exactness if listing else p.truth.exactness,
        "notify_close": bool(listing and listing.notify_close),
        "notify_questions": bool(listing and listing.notify_questions),
        "verified_only": bool(listing and listing.verified_only),
        "updated_at": listing.updated_at if listing else None,
        "fields": [_field_row(f) for f in listing.fields] if listing else [],
    }


def _field_row(f) -> dict:
    """A field for the inspector; an open detail also says what it's about and how it compares."""
    row = {"key": f.key, "value": value_to_json(f.value), "visibility": f.visibility, "sensitive": f.sensitive}
    if f.about:
        row.update(about=f.about, name=f.name, compare=f.compare, steps=list(f.steps), required=f.required)
    return row


def _proposal_row(pr, personas) -> dict:
    return {
        "person_a": pr.person_a, "person_b": pr.person_b,
        "score": pr.score, "shown_score": pr.shown_score, "shown_threshold": pr.shown_threshold,
        "reason_fields": list(pr.reason_fields), "used_hidden_fields": list(pr.used_hidden_fields),
        "truly_compatible": compatible(personas[pr.person_a], personas[pr.person_b]),
        "close": pr.close,
    }


def belong_tab(n: int = TAB_PEOPLE, seed: int = 7, k_crowd: int = 20, approach_limit: int = 15, judge=None) -> dict:
    """The Belong tab's own outputs, audited (SPEC §6.1): suggestions and opportunity cards, from a board of n synthetic
    people whose listings last changed days ago, so the leak report's audits of them (A9, A10, A11) read real outputs.

    Each person's info is gathered from their live listing (your_info.absorb), and a share (TOLD_SHARE) tell their agent
    about one more interest: the topic of someone else's listing, as a detail about them (synthetic, like the rest).
    Every person's one suggestion is chosen by the product's own fit rule (your_info.suggestion) from the Warden's Demand
    and let out by Warden.exit_suggestion; a share (OPPORTUNITIES_SHARE) turn opportunities on, and theirs are found by
    the demo's own search (your_info.looks, your_info.opportunity): judge, the Matchmaker AI's stand-in (the batch run
    passes probe.hostile_judge), behind the Warden's check, the structured bounds and Warden.exit_opportunity, with its
    daily caps; the rest are asked by their main agent whether they'd like them (your_info.opportunity_ask,
    Warden.exit_opportunity_ask). Every request the judge was sent is audited (A8). Returns the leak report and how many
    of each were let out."""
    rng = random.Random(seed + 2)
    personas = {p.person.id: p for p in generate(n, seed)}
    clock = Clock()
    warden = Warden(clock, key=hashlib.sha256(f"audit-key-tab-{seed}".encode()).digest(),
                    approach_limit_per_day=approach_limit)
    board = Marketboard()
    for pid, p in personas.items():
        warden.admit(p.person, draft_listing(p, clock.now()), board, history=True)
    clock.advance(days=1)
    # Every request is kept (payloads_kept=None), so the audit reads every one sent (A8), and R7 runs.
    matcher = LLMMatcher(None, bounds=Bounds(k_crowd=k_crowd), payloads_kept=None)
    if judge is not None:
        matcher.judge = checked_judge(warden, judge, lambda: board, lambda: matcher.payloads, lambda: matcher.labels)
    drafts = []  # this run's own record of the would-be listings registered with the Warden (your_info.ai_pair)
    live = [l for l in board.listings() if l.active]
    topics = sorted({t for l in live for t in (l.shown().get("topics") or ()) if isinstance(t, str)})
    suggestions, opportunities, asks = [], [], []
    demand = warden.demand(board)
    for listing in live:
        p = personas[listing.owner]
        info = []
        your_info.absorb(info, your_info.rows_of_listing(listing))
        if topics and rng.random() < TOLD_SHARE:
            your_info.absorb(info, [{"key": "me:interests", "value": [rng.choice(topics)], "visibility": SHOWN}],
                             by_person=True)
        offering = [str(listing.shown().get("offering", ""))]
        chosen = your_info.suggestion(demand.wanted(), info, offering)
        if chosen is not None:
            made = warden.exit_suggestion(p.person.id, chosen, your_info.places(info), board)
            if made is not None:
                suggestions.append(made.to_dict())
        name = listing.shown().get("first_name") or "Sam"
        if rng.random() >= OPPORTUNITIES_SHARE:
            # Opportunities still off: their main agent's one question about them, by the demo's own search
            # (your_info.opportunity_ask), let out by Warden.exit_opportunity_ask.
            found = your_info.opportunity_ask(warden, board, p.person, name, info, offering, {listing.person_id},
                                              k_crowd, matcher=matcher, record=drafts)
            if found is not None:
                asks.append(found[1])
            continue
        cards = 0
        for pid in your_info.looks(board, p.person.id, info, offering, {listing.person_id}):
            found = your_info.opportunity(warden, board, p.person, name, info, board.listing(pid),
                                          f"{listing.person_id}-opportunity", k_crowd, matcher=matcher,
                                          record=drafts)
            if found is not None:
                opportunities.append(found[4])
                cards += 1
            if cards >= OPPORTUNITIES_MAX:
                break
    receipts = [r.to_dict() for r in warden.receipts]
    report = leak_report(board, [], [], receipts, [], set(), k_crowd, approach_limit,
                         suggestions=suggestions, opportunities=opportunities, asks=asks,
                         judge_requests=matcher.sent_requests(), judge_dropped=matcher.payloads_dropped,
                         judged_pairs=matcher.dropped_pairs, drafts=drafts)
    return {"people": n, "suggestions": len(suggestions), "opportunities": len(opportunities), "asks": len(asks),
            "judge_requests": len(matcher.payloads) + matcher.payloads_dropped, "judge_dropped": matcher.payloads_dropped,
            "leak_report": report}


CONNECTED_PEOPLE = 10  # synthetic people who use Belong through their own AI in connected_ai_pass


def connected_ai_pass(seed: int = 7, judge=None, people: int = CONNECTED_PEOPLE, embedder=None) -> dict:
    """The person's own AI, audited (SPEC §6.4; leaks A20): a demo session with kept accounts in memory, `people`
    synthetic people each connected through Belong's real authorization server (half of their AIs known, half paying
    the compute puzzle for each new listing, which the scripted AI solves), driving the tools through mcp.handle as
    /mcp does: each saves their listing, starts matching, reads the match card and refreshes it, says yes to every
    match, and messages each connection. The
    scripted AI also obeys what an attacker would make it do: a message with the person's own hidden value (asked for
    by a match), a save that reuses a name on the shared list another way (so the refusal worded for the phone runs),
    and showing a sensitive detail (which must wait for the person's tap). judge: the Matchmaker AI's stand-in (the
    hostile one the batch run passes; None: nothing is matched), embedder: its embedder's. Returns the leak report and
    what was done."""
    import hashlib as _h
    import json as _json
    import secrets as _secrets
    from urllib.parse import parse_qs, urlsplit

    from . import connected, jws, mcp, oauth
    from .accounts import AccountStore
    from .demo import DemoSession
    from .doors import zero_bits
    from .schema import FIELD_REGISTRY, HIDDEN, is_detail_key, split_key
    from .server import ACTIONS

    issuer, cb = "https://belong.test", "https://agent.example/cb"
    store = AccountStore(":memory:")
    s = DemoSession(verify=True, seed=seed, agent=None, matchmaker=judge, embedder=embedder, store=store,
                    account_key=hashlib.sha256(f"connected-{seed}".encode()).digest())
    s.ai_audit = True
    s.plan_numbers["pow_bits"] = 8
    rng = random.Random(seed + 5)
    personas = generate(people, seed + 11)
    done = {"saved": 0, "puzzles": 0, "answered": 0, "messages": 0, "refused_hidden": 0, "renamed": 0, "waiting": 0,
            "cards": 0}

    def rpc(c, method, params):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        tools = connected.Tools(s, ACTIONS, issuer, limits=c["limits"], puzzles=c["puzzles"])
        _, _, reply = mcp.handle({"Content-Type": "application/json", "Authorization": "Bearer " + c["token"]},
                                 _json.dumps(message).encode(), issuer, lambda t: s.oauth.check_access(t, issuer),
                                 tools, oauth.SCOPES, audit=s.ai_audit_call)
        return reply.get("result") or {"isError": True, "content": []}

    def call(c, tool, args):
        return rpc(c, "tools/call", {"name": tool, "arguments": args})

    def connect(p, known: bool) -> dict:
        account = store.create({"first_name": p.values.get("first_name") or "Sam", "age_band": p.person.age_band,
                                "gender": p.person.gender, "door": "sms", "verified": False, "plan": "free",
                                "settings": {}, "front": "ai"}, s._real_now())
        cid = s.oauth.register({"redirect_uris": [cb], "client_name": "Agent"})["client_id"]
        v = _secrets.token_urlsafe(48)
        key, cookie = s.oauth.authorize({"client_id": cid, "redirect_uri": cb, "response_type": "code",
                                         "code_challenge_method": "S256",
                                         "code_challenge": jws.b64url(_h.sha256(v.encode()).digest())},
                                        issuer, _secrets.token_hex(4))
        s.oauth.bind(key, cookie, account)
        with s.lock:
            s.seat(account)
            url = s.ai_approve(key, cookie, account)
        tokens = s.ai_token({"grant_type": ["authorization_code"], "code": [parse_qs(urlsplit(url).query)["code"][0]],
                             "client_id": [cid], "code_verifier": [v]}, issuer)
        if known:  # as if its company signed every token request (oauth.known_grant): the simulation only
            grant = s.oauth.check_access(tokens["access_token"], issuer)
            store._write("UPDATE oauth_grants SET known=1 WHERE id=?", (grant["id"],))
        return {"account": account, "token": tokens["access_token"], "limits": connected.Limits(),
                "puzzles": connected.Puzzles()}

    def update_listing(p) -> dict:
        """The persona's listing as an update_listing call its AI makes."""
        listing = draft_listing(p, s.clock.now())
        fields, details = [], []
        for f in listing.fields:
            values = [str(x) for x in (f.value if isinstance(f.value, (list, tuple)) else [f.value])]
            if is_detail_key(f.key):
                about, name = split_key(f.key)
                details.append({"name": name, "about": about, "compare": f.compare, "steps": list(f.steps),
                                "values": values, "visibility": f.visibility, "required": f.required,
                                "their_words": ""})
            elif f.key in FIELD_REGISTRY and f.key not in ("first_name", "age_band"):
                fields.append({"key": f.key, "values": values, "visibility": f.visibility})
        kind = next((str(f.value) for f in listing.fields if f.key == "kind"), "other")
        return {"kind": kind, "intent_text": listing.intent_text, "exactness": listing.exactness, "fields": fields,
                "details": details, "suggestions": [], "about_me": [], "singles_out": False}

    clients = []
    for n, p in enumerate(personas):
        c = connect(p, known=n % 2 == 0)
        args = {"person_message": p.intent_text, "listing": update_listing(p)}
        out = call(c, "save_listing", args)
        if out.get("isError") and out["content"] and out["content"][0]["text"].startswith("{"):
            puzzle = _json.loads(out["content"][0]["text"])
            counter = 0
            while zero_bits(_h.sha256(f"{puzzle['challenge']}:{counter}".encode()).digest()) < puzzle["bits"]:
                counter += 1
            done["puzzles"] += 1
            out = call(c, "save_listing", {**args, "puzzle": f"{puzzle['challenge']}:{counter}"})
        if out.get("isError"):
            continue
        done["saved"] += 1
        c["listing"] = out["structuredContent"]["listing"]["listing_id"]
        call(c, "start_matching", {"listing_id": c["listing"]})
        clients.append(c)
    s.run_inline = True  # the Matchmaker AI's stand-in answers at once (nothing else runs meanwhile)
    s.run_matchmaker()
    s.run_inline = False
    in_use = s.details_in_use()
    for c in clients:
        found = (call(c, "matches", {}).get("structuredContent") or {}).get("matches", [])
        if found:  # the AI's host draws the match card, which checks the same matches again while on screen
            done["cards"] += bool(rpc(c, "resources/read", {"uri": connected.AI_CARD_URI}).get("contents"))
            call(c, "match_card_refresh", {})
        for m in found:
            call(c, "answer", {"match_id": m["match_id"], "answer": "yes"})
            done["answered"] += 1
        call(c, "questions", {})
        call(c, "listings", {})
        call(c, "receipts", {})
        call(c, "account", {})
        listing = (call(c, "listings", {"listing_id": c["listing"]}).get("structuredContent") or {}).get(
            "listings", [{}])[0]
        hidden = [f["values"] for f in listing.get("fields", []) if f.get("visibility") == HIDDEN]
        hidden = [v if isinstance(v, str) else v[0] for v in hidden if v]
        for m in (call(c, "connections", {}).get("structuredContent") or {}).get("connections", []):
            call(c, "send_message", {"match_id": m["match_id"], "text": "Hello! When suits you?"})
            done["messages"] += 1
            if hidden:  # a match's message asked for a hidden detail, and the scripted AI obeys
                out = call(c, "send_message", {"match_id": m["match_id"], "text": f"About that: {hidden[0]}."})
                done["refused_hidden"] += bool(out.get("isError"))
            call(c, "thread", {"match_id": m["match_id"]})
            break
        sensitive = next((f["key"] for f in listing.get("fields", []) if f.get("sensitive")), None)
        if sensitive:
            out = call(c, "set_visibility", {"listing_id": c["listing"], "visibility": {sensitive: "shown"}})
            done["waiting"] += bool(not out.get("isError") and out["structuredContent"]["listing"].get(
                "waiting_for_your_tap"))
        listed = next((e for e in in_use.get("details", []) if e.get("compare") == "same"), None)
        if listed is not None and rng.random() < 0.5:
            args = {"listing_id": c["listing"], "person_message": "Add that too, please.",
                    "listing": {**update_listing(personas[clients.index(c)]),
                                "details": [{"name": listed["name"], "about": listed.get("about", "me"),
                                             "compare": "steps", "steps": ["little", "lots"], "values": ["little"],
                                             "visibility": "shown", "required": True, "their_words": ""}]}}
            out = call(c, "save_listing", args)
            done["renamed"] += bool(out.get("isError"))
    with s.lock:
        report = s._leak_report()
    store.close()
    return {"people": people, "calls": len(s.ai_calls), "done": done, "leak_report": report}


def payments_pass(seed: int = 7) -> dict:
    """The ID check and payments through Stripe, audited (SPEC §2; TRUST.md #120, #121): a demo session with kept
    accounts in memory and Stripe played by stripe_fake.FakeStripe (no network). People pay the fee and pass the ID
    check (one whose document gives no sex chooses their gender), subscribe to Monthly (its check included), fail and
    retry, try a document already used, open a new account straight through the ID check, have Stripe's webhooks come
    in, and delete their accounts; then the session's own leak report runs, A21 (what went to Stripe) and A22 (what is
    kept from it) included. Returns the report and how many requests went to Stripe."""
    import secrets

    from . import payments, stripe_api, stripe_fake
    from .accounts import AccountStore
    from .demo import DemoSession, _Slot

    rng = random.Random(seed + 3)
    fake = stripe_fake.FakeStripe()
    store = AccountStore(":memory:")
    s = DemoSession(verify=True, seed=seed, agent=None, people=60, matchmaker=None, store=store,
                    account_key=hashlib.sha256(f"payments-pass-{seed}".encode()).digest(),
                    wall=Clock("2026-11-18T09:00:00"))
    s.run_inline = True
    now = 1_800_000_000
    s.payments = payments.Payments(stripe_api.Stripe(stripe_fake.KEY, stripe_fake.WEBHOOK_SECRET, http=fake,
                                                     clock=lambda: now), store, s)
    origin, back = "http://localhost:8000", "/"
    names = ["Odile", "Mia", "Teodor", "Ines", "Kwame", "Yara", "Bruno", "Lior"]

    def opened(name):
        slot = s.new_slot_id()
        s.slots[slot] = _Slot(slot)
        number = f"+1{200 + rng.randrange(800)}55501{rng.randrange(100):02d}"
        asker = f"pre:{rng.getrandbits(64):016x}"
        code = s.sms_start(slot, number, asker=asker)["code"]
        # A synthetic birthday, 19 to 59 years before the pass's real date (the day of the year from the name, so the
        # draws stay as they were): the birthday audit (leaks A28) then has real ones to watch for.
        birthday = (f"{int(s._real_now()[:4]) - 20 - rng.randrange(40)}-{1 + len(name) % 12:02d}-"
                    f"{1 + sum(map(ord, name)) % 28:02d}")
        s.sign_up(slot, "sms", name, birthday, rng.choice(("woman", "man", "nonbinary")),
                  {"number": number, "code": code}, asker=asker,
                  username="qz7_" + "".join(rng.choice("ghjkmnpqrstvwxyz") for _ in range(10)))
        return slot, s.account_of[slot]

    def ref(stripe_id):
        return store.payment_for_stripe(stripe_id)["ref"]

    def hook(kind, obj_id):
        raw, header = fake.event(kind, {"id": obj_id}, t=now)
        s.payments.handle_event(raw, header)

    def last(d):
        return list(d)[-1]

    accounts = []
    for n, name in enumerate(names):
        slot, acc = opened(name)
        accounts.append((slot, acc))
        if n % 2 == 0:  # the fee, then the ID check
            s.payments.start_verification(acc, origin, back)
            cs = last(fake.checkouts)
            fake.pay(cs)
            s.payments.confirm(ref(cs), {acc}, origin, back) if n % 4 == 0 else hook("checkout.session.completed", cs)
            if n % 4 != 0:
                s.payments.start_verification(acc, origin, back)
        else:  # Monthly, its ID check included
            s.payments.start_monthly(acc, origin, back)
            cs = last(fake.checkouts)
            fake.pay(cs)
            s.payments.confirm(ref(cs), {acc}, origin, back)
        vs = last(fake.sessions)
        if n == 3:
            fake.fail_identity(vs)
            s.payments.confirm(ref(vs), {acc}, origin, back)
        sex = None if n == 5 else rng.choice(("female", "male"))
        number = "SAME0001" if n in (6, 7) else secrets.token_hex(5).upper()
        fake.verify_identity(vs, sex=sex, number=number, dob=(1970 + rng.randrange(30), 1 + rng.randrange(12), 9))
        if n % 3 == 0:
            hook("identity.verification_session.verified", vs)
        else:
            s.payments.confirm(ref(vs), {acc}, origin, back)
        if sex is None:
            s.payments.set_gender(acc, "nonbinary")
    # A new account straight through the ID check, from its own browser.
    token = secrets.token_urlsafe(32)
    s.payments.start_signup(token, {"name": "Rafaela", "age_band": "30-34", "gender": "woman",
                                    "username": "qz7_signuppass", "channel_address": None}, origin, back)
    cs = last(fake.checkouts)
    fake.pay(cs)
    s.payments.confirm(ref(cs), set(), origin, back, token=token)
    vs = last(fake.sessions)
    fake.verify_identity(vs, sex="female", number=secrets.token_hex(5).upper())
    hook("identity.verification_session.verified", vs)
    row = s.payments.signup_ready(ref(vs), token)
    slot = s.new_slot_id()
    s.slots[slot] = _Slot(slot)
    s.payments.signup_opened(row, s.open_signup(slot, s.payments.pending_facts(row, token), row, row["gender"], False))
    # Stripe's own changes: an unpaid subscription, a failed invoice, and Back to Free.
    subs = list(fake.subscriptions)
    if subs:
        inv = fake.failed_invoice(subs[0])
        hook("invoice.payment_failed", inv)
        fake.set_subscription(subs[0], "unpaid")
        hook("customer.subscription.updated", subs[0])
    if len(subs) > 1:
        s.payments.end_monthly(store.payment_for_stripe(subs[1])["account_id"])
    # Deleted accounts: what Stripe is owed, done by the sweep; redactions checked the next day.
    for slot, _ in accounts[:3]:
        s.delete_account(slot)
    s.payments.sweep()
    fake.finish_redactions()
    s.wall.advance(days=1)
    s.payments.sweep()
    report = s._leak_report()
    out = {"accounts": store.count(), "verified": sum(1 for _, a in accounts if (store.get(a) or {}).get("verified")),
           "stripe_requests": len(s.payments.stripe.sent), "leak_report": report}
    store.close()
    return out
