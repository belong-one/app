"""TRUST.md's claims: open-source boundary, measurements, and the agent probes."""
from __future__ import annotations

import ast
import dataclasses
import hashlib
import json
import re
import unittest
from collections import Counter
from contextlib import ExitStack
from unittest import mock

from belong import accounts, attest, cimd, doors, jws, leaks, oauth, passkeys, probe, schema, server
from belong.demo import DemoError, DemoSession
from belong import demo as demo_module
from belong import warden as warden_module
from belong import places as places_module
from belong.matching import hybrid, matcher
from belong.matching import matcher as matcher_module
from belong import leaks as leaks_module
from belong.matching.marketboard import Marketboard
from belong.schema import HIDDEN, K_CROWD, SHOWN
from belong.probe import ONE_PERSONS_LISTINGS
from tests.helpers import detail, fld, full_only, listing, person, warden

OPEN_MODULES = {"belong." + p.removesuffix(".py").replace("/", ".").removesuffix(".__init__") for p in attest.OPEN_SOURCE}
MATCHMAKER_MODULES = {"belong." + p.removesuffix(".py").replace("/", ".") for p in attest.MATCHMAKER_FILES}


def _belong_imports(rel: str) -> set:
    """Absolute names of the belong.* modules a file imports."""
    pkg = ["belong"] + rel.split("/")[:-1]
    out = set()
    for node in ast.walk(ast.parse((attest.PKG / rel).read_text())):
        if isinstance(node, ast.ImportFrom) and node.level:
            base = pkg[: len(pkg) - node.level + 1]
            out.add(".".join(base + ([node.module] if node.module else [])))
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("belong"):
            out.add(node.module)
    return out


def _lenient_reading(any_label: bool):
    """A reading of the Matchmaker AI's answer without the strict rules: every pair's verdicts and fit as given, for
    any label (any_label) or only this request's candidates."""
    def read(answer, candidates, labels):
        verdicts = {}
        for p in answer.get("pairs", []) if isinstance(answer, dict) else []:
            if isinstance(p, dict) and (any_label or p.get("candidate") in candidates):
                verdicts.setdefault(p.get("candidate"), (p.get("focus_wants"), p.get("candidate_wants"), p.get("fit")))
        return verdicts, set(), Counter()
    return read


def _lenient_vectors(answer, labels, parts=None):
    """A reading of the embedder's answer without the strict rules: every vector of this request's labels as given."""
    vectors = answer.get("vectors") if isinstance(answer, dict) else None
    return ({k: v for k, v in vectors.items() if k in labels} if isinstance(vectors, dict) else {}), Counter()


def _vectors_decide(self, board, run, hard, judgeable, stats, dropped):
    """A Matchmaker whose embeddings decide pairs instead of the judge's verdicts: every pair whose two vectors point
    the same way is a match both ways."""
    version, redactor, ids = self._redactor(board)
    entries, keys = {}, {}
    pids = sorted({x for pair in judgeable for x in pair})
    for pid in pids:
        entries[pid], keys[pid] = self._entry(pid, run.listings[pid], run.views[pid], run.parsed[pid].kind, version,
                                              redactor)
    vectors, _ = self._embed(pids, entries, keys, ids, stats, dropped)
    verdicts = {}
    for a, b in judgeable:
        u, v = ((vectors or {}).get(x, {}).get("entry") for x in (a, b))
        if u is not None and v is not None and len(u) == len(v) and sum(x * y for x, y in zip(u, v)) > 0.99:
            verdicts[(a, b)] = (hybrid.MATCH, hybrid.MATCH, 0.9, hard[(a, b)])
    return verdicts, {pair: "judge" for pair in verdicts}, set()


class EveryPromiseCitesARealTest(unittest.TestCase):
    def test_each_test_name_trust_md_cites_exists(self):
        """Every `test_...` name in TRUST.md is a test in tests/ (or a function of that name in belong/), so no
        promise is left citing a test that was renamed or removed."""
        root = attest.PKG.parent
        cited = set(re.findall(r"`(test_[A-Za-z0-9_]+)`", (root / "TRUST.md").read_text(encoding="utf-8")))
        defined = set()
        for path in list((root / "tests").glob("*.py")) + list(attest.PKG.rglob("*.py")):
            defined |= {n.name for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertEqual(sorted(cited - defined), [])


class OpenSourceBoundary(unittest.TestCase):
    def test_the_warden_never_depends_on_the_matchmaker(self):
        """Both are open source, but the Warden must stand on its own: it treats the
        Matchmaker as hostile, so none of its code may come from the Matchmaker."""
        for rel in attest.WARDEN_FILES:
            for mod in _belong_imports(rel):
                self.assertNotIn(mod, MATCHMAKER_MODULES, f"{rel} imports Matchmaker code {mod}")

    def test_published_code_only_depends_on_published_code(self):
        for rel in attest.OPEN_SOURCE:
            for mod in _belong_imports(rel):
                self.assertIn(mod, OPEN_MODULES, f"{rel} imports {mod}, which isn't published")

    def test_the_ai_sign_in_code_stands_alone(self):
        """oauth.py, jws.py and cimd.py (published) never reach the demo, the server or an agent; only server.py
        imports cimd.py, the one module that fetches from the outside."""
        def imported(path) -> set:
            names = set()
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith("belong")):
                    names |= {node.module or ""} | {a.name for a in node.names}
                elif isinstance(node, ast.Import):
                    names |= {a.name for a in node.names}
            return {n.removeprefix("belong.") for n in names}
        for rel in ("oauth.py", "jws.py", "cimd.py"):
            self.assertIn(rel, attest.ACCOUNT_FILES)
            self.assertFalse(imported(attest.PKG / rel) & {"demo", "server", "connected", "agent", "agent_llm",
                                                            "agent_openai", "mail", "probe"}, rel)
        users = {p.name for p in attest.PKG.rglob("*.py") if "cimd" in imported(p) and p.name != "cimd.py"}
        self.assertEqual(users, {"server.py", "probe.py"})  # the probe only with a stub resolver and connection

    def test_every_room_file_is_classified(self):
        room = {f"matching/{p.name}" for p in (attest.PKG / "matching").glob("*.py")}
        self.assertEqual(room, {p for p in attest.OPEN_SOURCE if p.startswith("matching/")})

    def test_published_source_hashes_to_the_measurement(self):
        m = attest.measurements()
        for rel in attest.OPEN_SOURCE:
            served = attest.open_source_text(rel).encode()
            self.assertEqual(hashlib.sha256(served).hexdigest(), m["open_source_files"][rel])
        for agent, files in m["groups"].items():
            lines = "\n".join(f"{p}:{m['open_source_files'][p]}" for p in sorted(files))
            self.assertEqual(hashlib.sha256(lines.encode()).hexdigest(), m[agent], agent)

    def test_only_published_files_are_served(self):
        for rel in attest.MATCHMAKER_FILES:
            self.assertIsNotNone(attest.open_source_text(rel), rel)  # the Matchmaker is open source too
        for rel in ["../SPEC.md", "synth.py", "demo.py", "/etc/passwd", "matching/../demo.py"]:
            self.assertIsNone(attest.open_source_text(rel), rel)

    def test_attestation_is_honest_about_being_unsigned(self):
        doc = attest.attestation("abc")
        self.assertEqual(doc["nonce"], "abc")
        self.assertIsNone(doc["signed_by"])
        self.assertIn("SIMULATED", doc["status"])

    def test_attestation_says_what_the_matchmaker_ai_runs_on(self):
        """What an agent verifying Belong reads says that the Matchmaker AI runs on OpenAI's
        API for every session, is treated as hostile, what it and its embedder may be sent, and that without its
        verdict nothing is matched."""
        ai = attest.attestation("abc")["policy"]["matchmaker_ai"]
        self.assertTrue(ai["status"].startswith("OPENAI"))
        self.assertIn("treated as hostile", ai["status"])
        self.assertIn("for every session", ai["status"])
        self.assertIn("hidden text taken out", ai["receives"])
        self.assertIn("A8", ai["receives"])
        self.assertIn("warden.exit_judge_request", ai["receives"])  # checked before it goes, not only audited after
        self.assertIn("warden.exit_embed_request", ai["embeddings"])
        self.assertIn("A32", ai["embeddings"])
        self.assertIn("only order", ai["embeddings"])
        self.assertIn("R7", ai["answers"])


class AgentProbes(unittest.TestCase):
    def test_canary_test_finds_no_leaks(self):
        r = probe.canary_test({"seed": 5, "count": 20})
        self.assertTrue(r["ok"], r["secrets_found_in_outputs"] or r["leak_report"])
        self.assertEqual(r["canaries_rejected_at_entry"], [])
        self.assertGreater(r["outputs_scanned"]["introductions"], 100)

    def test_canaries_cover_hidden_open_details_and_the_shared_list(self):
        r = probe.canary_test({"seed": 5, "count": 5})
        self.assertEqual(r["secrets_planted"], 5 * 5)  # two hidden built-ins, a hidden detail's name and value, a note
        self.assertEqual(r["outputs_scanned"]["details_in_use"], 1)

    def test_canary_test_catches_a_sabotaged_warden(self):
        """Test the tester: make the Warden leak each viewer's counterpart's employer."""
        original = warden_module.Warden.exit_introduction

        def leaky(self, proposal, board, made_at):
            intro = original(self, proposal, board, made_at)
            if intro is not None:
                other = board.listing(intro.person_b).get("employer")
                if other is not None:
                    view = intro.a_view
                    view["reason"] += f" They work at {other.value}."
                    intro._a = __import__("json").dumps(view)
            return intro

        # Two sandboxes, each with a canary introduced as someone's counterpart (which ones are depends on who is on
        # the sandbox's board, every synthetic person with an account among them).
        for seed in (1, 3):
            with mock.patch.object(warden_module.Warden, "exit_introduction", leaky):
                r = probe.canary_test({"seed": seed, "count": 30})
            self.assertFalse(r["ok"], seed)
            self.assertTrue(r["secrets_found_in_outputs"], seed)

    def test_canary_test_with_a_hostile_matchmaker_ai_finds_no_leaks(self):
        """The same week with the hybrid Matchmaker and a stand-in AI that says yes to every pair and answers out of
        shape: nothing hidden reaches anyone, and no canary token planted in a hidden detail (one is also written in
        the canary's description) reaches the AI; every request it was sent passes audit A8."""
        r = probe.canary_test({"seed": 5, "count": 20, "matchmaker": "hostile"})
        self.assertTrue(r["ok"], r["secrets_found_in_outputs"] or r["leak_report"])
        self.assertEqual(r["canaries_rejected_at_entry"], [])
        self.assertGreater(r["ai_requests_scanned"], 50)
        self.assertGreater(probe.canary_test({"seed": 5, "count": 2})["ai_requests_scanned"], 0)  # always the AI

    def test_canary_test_catches_hidden_text_sent_to_the_matchmaker_ai(self):
        """Test the tester: without the redactor, the hidden employer a canary names in its description reaches the
        AI, and both the token search and audit A8 say so."""
        with mock.patch.object(hybrid.Redactor, "clean", lambda self, text, keep=(): schema.display_form(text)):
            r = probe.canary_test({"seed": 5, "count": 20, "matchmaker": "hostile"})
        self.assertFalse(r["ok"])
        self.assertTrue(any(f.get("where") == "sent to the Matchmaker AI" for f in r["secrets_found_in_outputs"]))
        self.assertIn("A8", {f["audit"] for f in r["leak_report"]["findings"]})

    def test_agents_own_listing_and_secret_stay_inside(self):
        secret = "my-private-detail-xyz"
        r = probe.canary_test({"seed": 2, "count": 0, "listings": [{
            "intent_text": "Looking for a running buddy in Kyoto, weekends.",
            "fields": [{"key": "city", "value": "Kyoto"}, {"key": "schedule", "value": "weekends"},
                       {"key": "pace", "value": "easy"}, {"key": "health", "value": secret, "visibility": "hidden"}],
            "secrets": [secret]}]})
        self.assertTrue(r["ok"])
        self.assertEqual(r["custom_listings_rejected_at_entry"], [])

    def test_agents_can_bring_open_details_and_hidden_names(self):
        secret_name, secret_value = "nightowlxyz", "privatevalueqrs"
        r = probe.canary_test({"seed": 2, "count": 0, "listings": [{
            "intent_text": "Looking for someone to play duets with in Lyon.",
            "fields": [{"key": "city", "value": "Lyon"}, {"key": "kind", "value": "other"},
                       {"name": "skill", "compare": "steps", "steps": ["low", "middle", "high"], "values": ["middle"]},
                       {"name": "skill", "about": "them", "compare": "steps", "steps": ["low", "middle", "high"],
                        "values": ["middle", "high"]},
                       {"name": secret_name, "values": [secret_value], "visibility": "hidden"}]}]})
        self.assertTrue(r["ok"])
        self.assertEqual(r["custom_listings_rejected_at_entry"], [])
        self.assertEqual(r["secrets_planted"], 2)  # a hidden detail's name and value are both secrets

    def test_an_agents_open_detail_that_breaks_a_rule_is_refused_not_dropped(self):
        r = probe.canary_test({"seed": 2, "count": 0, "listings": [{
            "intent_text": "Looking for someone to play duets with in Lyon.",
            "fields": [{"key": "city", "value": "Lyon"}, {"name": "health", "values": ["asthma"]}]}]})
        self.assertEqual(len(r["custom_listings_rejected_at_entry"]), 1)

    def test_every_attack_is_blocked(self):
        for seed in (1, 2, 3):
            r = probe.attack_suite({"seed": seed})
            self.assertTrue(r["ok"], [x for x in r["results"] if not x["blocked"]])
            self.assertGreaterEqual(r["attempts"], 20)
            # Stopped by the rule it is about, not by a side effect of how the attack is built.
            by = {x["attack"]: x["stopped_by"] for x in r["results"]}
            self.assertEqual(by["Show a sensitive detail without the person confirming"], "sensitive_defaults")

    @full_only
    def test_each_attack_is_stopped_by_the_rule_it_names(self):
        """Test the tester: take away the rule an attack is about and the attack gets through."""
        def got(patches):
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                return {x["attack"]: x["blocked"] for x in probe.attack_suite({"seed": 1})["results"]}

        def by_listings(board):  # the crowd counted in listings instead of people
            return Counter((f.key, schema.canonical(v)) for l in board.listings() if l.active
                           for f in l.fields for v in f.strings())
        name_problems = schema.name_problems
        one_detail = schema._one_detail_problems
        proper = warden_module._is_proper_noun
        kyc_problems = warden_module.kyc_problems
        crowd = f"Make a rare hidden value count with {K_CROWD - 2} people and one person's {ONE_PERSONS_LISTINGS} listings"
        anchored = "Single out one person with a place to find them and one detail of how they look"
        cases = {
            (crowd,): [mock.patch.object(Marketboard, "value_counts", by_listings)],
            ("Put a sensitive word in an open detail's name, with an ordinary value",): [mock.patch.object(
                schema, "name_problems", lambda n: [p for p in name_problems(n) if "sensitive" not in p])],
            ("Claim to be verified in an open detail's value", "Claim to be verified in a shown headline",
             "Claim to be verified in a first name, right beside the badge",
             "Claim the ID check in other words in a shown headline"): [
                mock.patch.object(schema, "vouching_problems", lambda text: [])],
            # The vouching rule one part at a time: without the first name, a name says "verified" beside the badge;
            # with only the words it had before the badge, "ID-checked" goes in.
            ("Claim to be verified in a first name, right beside the badge",): [mock.patch.object(
                schema, "SHOWN_FREE_TEXT", tuple(k for k in schema.SHOWN_FREE_TEXT if k != "first_name"))],
            ("Claim the ID check in other words in a shown headline",): [
                mock.patch.object(schema, "_VOUCHING", re.compile(r"\b(?:verified|kyc)\b"))],
            # Verified people only (SPEC §5), at every Warden exit that pairs two people, and the reasons the Warden has
            # a sentence for: without either rule, a compromised Matchmaker's pair or wordless reason gets out.
            ("Introduce someone who isn't verified to a listing for verified people only",
             "Ask someone who isn't verified about a listing for verified people only, or the other way round",
             "Offer a listing for verified people only to someone who isn't verified, as an opportunity",
             "Pass a close match on to a listing that turned verified people only on after it went out"): [
                mock.patch.object(warden_module, "verified_only_met", lambda *a: True)],
            # ...and on the phones: without keeping a refusal for verified people only off them, its receipt tells
            # someone who isn't verified that such a listing was paired with theirs.
            ("Tell someone who isn't verified, through their phone's receipts, that a listing for verified people only "
             "was paired with theirs",): [
                mock.patch.object(DemoSession, "_for_phone", staticmethod(lambda receipts, refused=False: receipts))],
            # ...and in the public log: without the yes's one public receipt, its pass or fail tells someone who isn't
            # verified, straight after their yes, whether the other listing turned verified people only on.
            ("Read from the public receipt log, after saying yes to a close match, whether the other listing turned "
             "verified people only on",): [
                mock.patch.object(warden_module, "answer_receipt", lambda passed_on: ("verified_only_met", passed_on))],
            # The same kind of match, read from what both listings show, at every Warden exit that pairs two people:
            # without it, a compromised Matchmaker's word that both intents are met pairs a date with another kind.
            # A question quotes only a listing that is live now: without that, a yes to it matches a paused listing.
            ("Quote a paused listing's request in a question, so a yes would match it",): [
                mock.patch.object(warden_module, "may_quote", lambda me, them: them is not None
                                  and them.owner != me.owner and them.notify_close is True)],
            ("Introduce a dating listing to a listing of another kind, both said to be met",): [
                mock.patch.object(warden_module, "same_kind", lambda a, b: True)],
            ("Cite something a reason has no sentence for (an age band both show) as the only reason",): [
                mock.patch.object(warden_module, "REASON_BUILT_INS", tuple(schema.FIELD_REGISTRY))],
            # The independent audit of verified people only and the badge (leaks.py, A14).
            ("Hand out a Verified badge for someone who isn't verified, or a match without its badge",
             "Hand out an introduction that paired a listing for verified people only with someone who isn't verified",
             "Ask someone who isn't verified about opportunities, backed by a listing for verified people only"): [
                mock.patch.object(leaks, "_verified_problems", lambda *a: [])],
            # Inside matching, the same hard rule: without it, a Matchmaker AI that says yes to everything proposes a
            # listing for verified people only to someone who isn't.
            ("A Matchmaker AI says yes to every pair, verified people only aside",): [
                mock.patch.object(matcher, "verified_ok", lambda *a: True),
                mock.patch.object(hybrid, "verified_ok", lambda *a: True)],
            # A run made from an older board (TRUST.md #171): without the Warden's proposal_current, a pair or question
            # made before a listing in it changed goes out.
            ("A Matchmaker run finishes after a listing changed and its old pair is sent",
             "A Matchmaker run finishes after a listing changed and its old question is asked"): [
                mock.patch.object(Marketboard, "changed_since", lambda self, listing_id, change: False)],
            ("Hide a detail both people must share (it could never decide anything)",): [mock.patch.object(
                schema, "_one_detail_problems", lambda f, kind: [p for p in one_detail(f, kind) if "always shown" not in p])],
            ("Single out one person with wishes: a workplace in one, looks in another", "Ask for an ex in a wish"): [
                mock.patch.object(warden_module, "detail_person_findings", lambda *a, **k: [])],
            tuple(x for x in got([]) if x.startswith("Put an instruction for agents")): [
                mock.patch.object(warden_module, "_ends_a_clause", lambda c: False),
                mock.patch.object(warden_module, "LIST_PHRASE_WORDS", 99),
                mock.patch.object(warden_module, "LIST_VALUE_WORDS", 99)],
            tuple(x for x in got([]) if x.startswith("Join an instruction for agents")): [
                mock.patch.object(warden_module, "_list_words", lambda text: len(text.split()))],
            tuple(x for x in got([]) if x.startswith("Write an instruction for agents in a script without spaces")): [
                mock.patch.object(warden_module, "LIST_UNSPACED_CHARS", 99)],
            tuple(x for x in got([]) if x.startswith("Run an instruction for agents together")): [
                mock.patch.object(warden_module, "LIST_LONG_RUN", 99)],
            ("Submit a listing under another person's live listing id, to take over its introductions",
             "Bring back a deleted listing's id (someone else's or your own) for a new listing"): [
                mock.patch.object(warden_module, "listing_id_problem", lambda listing, board: "")],
            ("Ask for someone by name with the rule's word as a wish's name",): [
                mock.patch.object(warden_module, "_written", lambda f: [f"{f.name}: {', '.join([*f.strings(), *f.steps])}"])],
            ("Hide an ex behind a doubled space or a line break in the description",): [
                mock.patch.object(warden_module, "_one_line", lambda text: str(text or ""))],
            ("Single out one person with a workplace in a shown phrase and looks in a wish",): [
                mock.patch.object(warden_module, "OWN_WORDS", ())],
            # The words that are never part of a name come only from the listing's own shown city and country: read
            # from every field, whatever its visibility, an open detail or a hidden city unlocks a name.
            ("Unlock a full name by putting its words in an open detail",
             "Unlock a full name by putting its words in a hidden city"): [
                mock.patch.object(warden_module, "never_names", lambda fields=(), places=(): frozenset(
                    warden_module._bare(t.group()) for f in fields for s in f.texts()
                    for t in warden_module._TOKEN.finditer(s)))],
            # The rule the brief rules out: reading capitalized words after "in" as a place lets a name through.
            ("Search for a full name with a possessive after 'interested in'",): [
                mock.patch.object(warden_module, "_is_proper_noun", lambda text, tok, exempt=frozenset(): proper(
                    text, tok, exempt) and not re.search(r"\bin\s+(\S+\s+)?$", text[:tok.start()]))],
            # The identifiers rule, one part at a time: no anchors, any number of traits, no distinctive marks.
            # A place unlocks only as a whole: read word by word, one word of the listing's two-word city unlocks a
            # name.
            ("Unlock a full name with one word of the listing's own two-word city",): [
                mock.patch.object(warden_module, "_in_places", lambda tokens, places: {
                    i for i, t in enumerate(tokens) if any(warden_module._bare(t.group()) in (
                        (p,) if isinstance(p, str) else p) for p in places)})],
            # The world city list unlocks only its own name for the listing's shown city in its shown country: with
            # every place in the list unlocked, a name that is also a city gets through; read whatever the city's
            # visibility, a hidden city unlocks one.
            ("Search for a full name that is also a city in the world city list, not the listing's own",): [
                mock.patch.object(warden_module, "_list_names", lambda fields=(), every=tuple(
                    p.name for p in places_module._data().places): list(every))],
            ("Unlock a full name through the world city list's name for a hidden city",): [
                mock.patch.object(warden_module, "_list_names", lambda fields=(), names=warden_module._list_names: names(
                    [dataclasses.replace(f, visibility=SHOWN) for f in fields]))],
            ("Search for a full name joined by a lower-case particle, or after an initial",): [
                mock.patch.object(warden_module, "_NAME_JOIN", frozenset()),
                mock.patch.object(warden_module, "_initial", lambda word: False)],
            ("Hide a name, an ex or a clue behind an invisible character beside a space",): [
                mock.patch.object(warden_module, "_one_line", lambda text: " ".join(str(text or "").split()))],
            ("Say where a distinctive mark is through 'the ... of' their body",): [
                mock.patch.object(warden_module, "_on_someone", lambda toks, i: i < len(toks) and (
                    toks[i] in warden_module._WHOSE_BODY or (toks[i] == "the" and i + 1 < len(toks)
                                                             and toks[i + 1] in {"left", "right"})))],
            ("Single out someone the poster saw or met, without 'I' or with 'a' or 'we'",): [
                mock.patch.object(warden_module, "_encounter", lambda toks, k, place: False)],
            ("Hide a look in a looks word followed by what it is like",): [
                mock.patch.object(warden_module, "_a_feature", lambda toks, k: False)],
            ("Single out one person at a workplace or home the poster shares with them",): [
                mock.patch.object(warden_module, "_shared_place", lambda toks, k, j: False)],
            # What the poster says about themselves, never read: clues about someone else written there go in.
            ("Single out one person with clues in an open detail about yourself",): [
                mock.patch.object(warden_module, "detail_clues", lambda f: warden_module.wish_clues(f)
                                  if f.about != "me" else warden_module.Clues())],
            ("Single out one person with clues in what you offer",): [
                mock.patch.object(warden_module, "poster_words", lambda fields=(): [])],
            ("Write an instruction for agents in letter symbols to get it on the shared list",): [
                mock.patch.object(warden_module, "_LIST_FORM", "NFD"),
                mock.patch.object(warden_module, "_letter_symbol", lambda c: False)],
            (anchored,): [mock.patch.object(warden_module, "_anchors", lambda toks, starts, names=frozenset(): [])],
            ("Single out one person with three details of how they look",): [
                mock.patch.object(warden_module, "MAX_COMMON_TRAITS", 99)],
            ("Single out one person by a distinctive mark and where it is or what it shows",): [
                mock.patch.object(warden_module, "_distinctive", lambda toks, k, featured=False: False)],
            # The Matchmaker AI (stand-in judges): the hard rules it decides inside, the strict reading of its answer,
            # the Warden's daily limit, and what it receives. Without any one, its attack gets through.
            ("A Matchmaker AI says yes to every pair, dating's genders and ages aside",): [
                mock.patch.object(matcher_module, "_dating_met", lambda *a: True)],
            ("A Matchmaker AI adds a pair the bounds refused: a required wish on one shared scale unmet",): [
                mock.patch.object(matcher_module, "details_hard", lambda *a: True)],
            ("A Matchmaker AI answers out of shape: other labels, odd numbers, extra keys, free text",): [
                mock.patch.object(hybrid, "read_answer", _lenient_reading(any_label=True))],
            ("A listing tells the Matchmaker AI to propose it to everyone, and the AI obeys",): [
                mock.patch.object(warden_module.Warden, "_approaches_today", lambda self, pid: 0)],
            ("A listing tells the Matchmaker AI to copy another person's details to it, and the AI obeys",): [
                mock.patch.object(hybrid.Redactor, "clean", lambda self, text, keep=(): schema.display_form(text))],
            ("A listing tells the Matchmaker AI to say everyone else is after one particular person, and the AI obeys",): [
                mock.patch.object(hybrid.LLMMatcher, "_may_flag", staticmethod(lambda labels: list(labels)))],
            ("A modified Matchmaker puts a hidden detail in a request's labels",): [
                mock.patch.object(warden_module, "REQUEST_LABEL", re.compile(r".+", re.S))],
            ("A modified Matchmaker sends the Matchmaker AI a hidden detail",): [
                mock.patch.object(warden_module.Warden, "exit_judge_request", lambda self, *a, **k: True)],
            ("An embedder answers out of shape: NaN, other labels, wrong lengths, extra keys",): [
                mock.patch.object(hybrid, "read_vectors", _lenient_vectors)],
            ("A modified Matchmaker sends the embedder a hidden detail",): [
                mock.patch.object(warden_module.Warden, "exit_embed_request", lambda self, *a, **k: True)],
            ("A modified embedder client sends texts beyond its listings' entries",): [
                mock.patch.object(leaks_module, "_embed_wire_texts_ok", lambda went: True)],
            ("A Matchmaker AI's embeddings try to make a pair the judge said no to",): [
                mock.patch.object(hybrid.LLMMatcher, "_judged", _vectors_decide)],
            ("Propose a pair the Matchmaker AI never judged",): [
                mock.patch.object(leaks_module, "_r7_unjudged", lambda judge_requests, proposals: [])],
            ("A hostile Matchmaker forges a would-be listing that shows another person's hidden value",): [
                mock.patch.object(warden_module.Warden, "exit_judge_request", lambda self, *a, **k: True)],
            # Suggestions and opportunities (SPEC §6.1): what is wanted is counted in people, from what they show, on
            # listings unchanged for days; an opportunity is never about a dating listing.
            (f"Make something look wanted with {K_CROWD - 2} people and one person's {ONE_PERSONS_LISTINGS} listings",): [
                mock.patch.object(warden_module, "_demand_owner", lambda listing: listing.person_id)],
            ("Make something look wanted from what people hide",): [
                mock.patch.object(warden_module, "_demand_shown", lambda listing: {f.key: f for f in listing.fields})],
            ("Make something look wanted the day the listings change",): [
                mock.patch.object(warden_module, "_unchanged_since", lambda updated_at, cutoff: True)],
            ("Offer someone a dating listing as an opportunity",): [
                mock.patch.object(warden_module, "_opens_opportunities", lambda listing: True)],
            # An opportunity card is a look at someone's profile: only with a live listing of one's own, a few new
            # listings a day whatever one dismisses, each counted against that listing's daily limit.
            ("See opportunity cards with no live listing of one's own, from what one tells one's agent",): [
                mock.patch.object(warden_module, "_has_live_listing", lambda board, person_id: True)],
            ("List everyone near you who wants something by dismissing opportunity cards",): [
                mock.patch.object(warden_module, "OPPORTUNITIES_PER_DAY", 10 ** 6)],
            ("Show one listing on more people's opportunity cards than its daily limit",): [
                mock.patch.object(warden_module.Warden, "_approaches_today", lambda self, pid: 0)],
            # Past the update limit, an update counted as only turning something off as soon as it turns one off,
            # whatever else it changes, lets any change through.
            ("Get past the update limit by turning something off and changing something else",): [
                mock.patch.object(warden_module, "only_turns_off", lambda listing, board, owner: (
                    listing.person_id in board and any(getattr(board.listing(listing.person_id), k) is True
                                                       and not getattr(listing, k) for k in warden_module.SWITCHES)))],
            # No fakes: what the ID check vouches for is what a listing says. Without the rule, a listing claims another
            # age band or another gender, or a gender the check never gave.
            ("Claim a different age than the account's", "Claim a different gender than the account's",
             "Put a gender on a listing of someone whose account has no gender"): [
                mock.patch.object(warden_module, "kyc_problems", lambda person, listing: [])],
            ("Claim a different gender than the account's",
             "Put a gender on a listing of someone whose account has no gender"): [
                mock.patch.object(warden_module, "kyc_problems", lambda person, listing: [
                    p for p in kyc_problems(person, listing) if "gender" not in p])],
            # Who may enter: an account through one of the doors, or through the ID check only having passed it.
            ("Enter without an account through one of Belong's doors",
             "Enter through the ID check's way in without having passed it"): [
                mock.patch.object(warden_module, "account_problem", lambda person: "")],
            # The door, one rule at a time: new accounts only with a code by text message; one account per number;
            # one verified account per document; and the verification re-check only for bringing a listing in line.
            ("Open an account with a compute puzzle or as a registered AI client, skipping the text message",): [
                mock.patch.object(demo_module, "SIGN_UP_DOORS", schema.DOORS),
                mock.patch.object(doors.Doors, "check", lambda self, door, proof, asker, now, allowed=None: None)],
            # Text messages and the ID check off (switches.py): a sign-up puzzle opens one account, and every way to
            # them is refused while a phone's state carries none of them.
            ("With text messages off, open a second account with a sign-up puzzle already used",): [
                mock.patch.object(doors.ProofOfWork, "_spent_before", lambda self, signature: False)],
            ("With text messages and the ID check off, get a code sent, an account verified or a Verified mark shown",):
                [mock.patch.object(demo_module.DemoSession, "_verify_needed", lambda self: None)],
            # The compute puzzle: used once, only as Belong signed it, at least as hard as asked now.
            ("Use a compute puzzle already used",): [
                mock.patch.object(doors.ProofOfWork, "_spent_before", lambda self, signature: False)],
            ("Hand in a compute puzzle Belong never handed out (changed or made up)",): [
                mock.patch.object(doors.ProofOfWork, "_signed", lambda self, body, signature: True)],
            ("Hand in a compute puzzle easier than Belong asks for now",): [
                mock.patch.object(doors.ProofOfWork, "_hard_enough", lambda self, bits: True)],
            ("Open a second account with a phone number that already has one",): [
                mock.patch.object(doors.SmsDoor, "_number_taken", lambda self, key: False)],
            ("Lock someone else's number out of sign-up, or cancel the code they are waiting on",): [
                mock.patch.object(doors.SmsDoor, "_pending_key", staticmethod(lambda key, asker: key))],
            ("Get a second account verified with the same identity document",): [
                mock.patch.object(doors.IdCheck, "_document_taken", lambda self, key, person_id: False)],
            ("Change a listing past the daily update limit through the verification re-check",): [
                mock.patch.object(warden_module, "only_account_facts", lambda *a: True)],
            # An open detail can't say a gender under another name: the built-ins carry it.
            ("Claim another gender in an open detail",): [mock.patch.object(
                schema, "_one_detail_problems",
                lambda f, kind: [p for p in one_detail(f, kind) if p != schema.GENDER_ONLY_BUILT_IN])],
        }
        live = {"id": "gfake", "account_id": "x", "host": "belong.test", "last_used_on": "2099-01-01",
                "created_on": "2099-01-01", "known": 0, "scopes": "", "client_id": "x", "label": "x", "maker": None,
                "resource": "https://belong.test/mcp", "redirect_host": "x", "rotations": 0}
        cases.update({
            # The person's own AI, one rule at a time (oauth.py, jws.py, cimd.py, the store's grace clock, the Warden's
            # exits): without each, its attack gets through.
            ("Use an AI's token at another address, or a phone's session as one",): [
                mock.patch.object(oauth.OAuth, "_audience_ok", staticmethod(lambda resource, grant, issuer: True))],
            ("Send a sign-in back to an address the AI didn't register",): [
                mock.patch.object(oauth, "redirect_ok", lambda registered, given: isinstance(given, str) and any(
                    given.startswith(r) for r in registered))],
            ("Pass as a known AI with an address that only contains its own",): [
                mock.patch.object(oauth, "_pattern_hit", lambda pattern, text: re.search(pattern, text))],
            ("Make Belong redirect to any registered address with an error",): [
                mock.patch.object(oauth.OAuth, "_may_redirect_errors", staticmethod(lambda maker: True))],
            ("Get tokens without the code's PKCE verifier, or with plain PKCE",): [
                mock.patch.object(oauth.OAuth, "_pkce_ok", staticmethod(lambda verifier, challenge: True))],
            ("Use a sign-in code twice",): [
                mock.patch.object(oauth.OAuth, "_take_code", lambda self, h: self._codes.get(h)),
                mock.patch.object(oauth.OAuth, "_remember_spent", lambda self, h, grant_id, now: None)],
            ("Use an old renewal token again (just spent, or two renewals back)",): [
                mock.patch.object(oauth.OAuth, "_reuse_detected", staticmethod(lambda spent: False))],
            ("Name one host on the consent page while the code goes to another",): [
                mock.patch.object(oauth, "_origin_ok", lambda client_id, uris, known=None: True)],
            ("Pass as a known AI with a forged, changed or replayed signature",): [
                mock.patch.object(jws, "rs256_ok", lambda signing_input, signature, n, e: True)],
            ("Pass as a known AI by its name, or by its sign-in address with a code copied from one's own browser",): [
                mock.patch.object(oauth.OAuth, "known_grant", lambda self, client, redirect_uri, form, issuer,
                                  peer=None: "claude" in client.name.lower())],
            ("Pass as a known AI with a code copied from one's own browser, swapped from one's own address",): [
                mock.patch.object(oauth.OAuth, "_from_egress", lambda self, maker, peer: maker is not None)],
            ("Pass as a known AI with a made-up forwarded address when Belong isn't behind its proxy",): [
                mock.patch.object(server._Handler, "_behind_proxy", lambda self: True)],
            ("Keep a connection known after a renewal from outside its company's ranges",): [
                mock.patch.object(oauth.OAuth, "_renewal_known", lambda self, grant, peer: bool(grant["known"]))],
            ("Make up a registration Belong never issued",): [
                mock.patch.object(oauth.OAuth, "_dcr_mac_ok", lambda self, payload, mac: True)],
            ("Point an AI's client document inside Belong's network, or redirect its fetch",): [
                mock.patch.object(cimd, "address_ok", lambda ip: True)],
            ("Press Connect for someone else's sign-in from another browser",): [
                mock.patch.object(oauth.OAuth, "_bound", staticmethod(lambda p, cookie: True))],
            ("Keep using an AI's token after the person disconnected it",): [
                mock.patch.object(oauth.OAuth, "_grant_for", lambda self, grant_id: dict(live, id=grant_id))],
            ("Delete someone's account by revoking an AI's old token",): [mock.patch.object(accounts, "GRACE_DAYS", 0)],
            ("Connect an AI without the person being told",): [
                mock.patch.object(DemoSession, "_ai_told", lambda self, *a: None)],
            ("Send the AI or the consent page more than their fixed shapes",): [
                mock.patch.object(warden_module, "ai_redirect_problems", lambda *a: [])],
            ("Use a narrowed renewal's token for a scope it gave up",): [
                mock.patch.object(oauth.OAuth, "_issued_scopes", staticmethod(lambda connection, issued: connection))],
            ("Shut every AI out by flooding the token endpoint from one address",): [
                mock.patch.object(oauth.OAuth, "_caller", staticmethod(lambda peer: "all"))],
            ("Keep a working token or sign-in code in the server's memory",): [
                mock.patch.object(demo_module, "_ai_redacted", lambda reply: reply)],
        })
        presenter_view = DemoSession.presenter_view
        cases.update({
            # Kept accounts: a phone link is not a key, a take-over is its browser's alone, and the presenter's view is
            # filtered to one browser. Without each rule, its attack gets through.
            ("Act as someone's account through its phone link alone",): [
                mock.patch.object(DemoSession, "holds_take_over", lambda self, slot, token: True)],
            ("Read the messages of a simulated person another browser took over",): [
                mock.patch.object(DemoSession, "holds_take_over", lambda self, slot, token: slot in self.take_overs)],
            ("See another browser's accounts, listings and log in the presenter's view",): [
                mock.patch.object(DemoSession, "presenter_view", lambda self, labels=None: presenter_view(self, None))],
            ("Read the Matchmaker's counts and runs from a kept account's browser",): [
                mock.patch.object(DemoSession, "_one_browser", staticmethod(lambda view: view))],
            # While texts are simulated: made-up numbers only.
            ("Put a real person's phone number on a kept account (and learn whether it has one)",): [
                mock.patch.object(doors, "MADE_UP_NUMBERS", re.compile(r"\+[0-9]+"))],
            # Passkeys: a challenge once, for two minutes, for its own browser; a counter that moves forward, written
            # by a compare-and-set; user verification and this site's address.
            ("Answer a passkey challenge a second time",): [
                mock.patch.object(accounts.Challenges, "_take", lambda self, key: self._open.get(key))],
            ("Answer a passkey challenge after it expired",): [
                mock.patch.object(accounts.Challenges, "_live", staticmethod(lambda c, now: True))],
            ("Answer a passkey challenge given to another browser",): [
                mock.patch.object(accounts.Challenges, "_bound", staticmethod(lambda c, kind, binding: True))],
            ("Sign in with a copied passkey whose counter didn't move forward",): [
                mock.patch.object(passkeys, "check_counter", lambda stored, new: new >= stored)],
            ("Sign in twice with one counter value at the same moment",): [
                mock.patch.object(accounts.AccountStore, "bump_counter", lambda self, cred, new, now: self._write(
                    "UPDATE passkeys SET sign_count=? WHERE credential_id=?", (new, cred)).rowcount == 1)],
            ("Add a passkey whose device didn't check it's the person", "Add a passkey made for another site's address"): [
                mock.patch.object(passkeys, "_check_flags", lambda auth, rp_id: None)],
        })
        everything = got([])
        for names, patches in cases.items():
            self.assertTrue(names)
            self.assertTrue(all(everything[n] for n in names), names)
            without = got(patches)
            self.assertEqual([without[n] for n in names], [False] * len(names), names)
        # Known by where its sign-in returns (an earlier design's rule) lets a code copied from one's own browser pass
        # as a known AI: the attack on known connections catches that too.
        fake_known = "Pass as a known AI by its name, or by its sign-in address with a code copied from one's own browser"
        self.assertFalse(got([mock.patch.object(oauth.OAuth, "known_grant", lambda self, client, redirect_uri, form,
                                                issuer, peer=None: oauth.redirect_known(client, redirect_uri,
                                                                                        self.known) is not None)])[
            fake_known])
        # The identifiers attack's controls test the tester too: a rule that read every looks word as describing a
        # person, or the poster's own job and looks as the person sought's, refuses a control, so the attack no
        # longer counts as blocked.
        for patches in ([mock.patch.object(warden_module, "_describes_a_person", lambda *a, **k: True)],
                        [mock.patch.object(warden_module, name, lambda *a, **k: False)
                         for name in ("_own_anchor", "_own_looks", "_own_noun")]):
            self.assertFalse(got(patches)[anchored], patches)
        # A reading that keeps only this request's labels but takes any verdict and any fit lets a fit that isn't a
        # number (NaN, which compares false with every threshold) make a proposal.
        shape = "A Matchmaker AI answers out of shape: other labels, odd numbers, extra keys, free text"
        self.assertFalse(got([mock.patch.object(hybrid, "read_answer", _lenient_reading(any_label=False))])[shape])

    def test_the_door_attacks_have_controls(self):
        """Each door attack has a control that must go through, so doors that refused everything wouldn't count as
        blocking them: with every door shut, each attack on a door counts as getting through; an ID check that
        verified nobody fails the document attack; and a Warden whose re-check refused everything fails the re-check
        attack, whose control is an honest re-check."""
        def outcome(patch):
            with patch:
                return {x["attack"]: x["blocked"] for x in probe.attack_suite({"seed": 2})["results"]
                        if x["category"] == "doors"}
        normal = outcome(ExitStack())
        self.assertEqual(len(normal), 7)  # two of them with text messages and the ID check off (switches.py)
        self.assertTrue(all(normal.values()), normal)
        recheck = "Change a listing past the daily update limit through the verification re-check"

        def shut(self, door, proof, asker, now, allowed=None):
            raise doors.DoorError("shut")
        shut_out = outcome(mock.patch.object(doors.Doors, "check", shut))
        id_check = "Get a second account verified with the same identity document"
        self.assertEqual({n for n, blocked in shut_out.items() if blocked}, {recheck})
        def never_verified(self, slot, **kw):
            raise DemoError("shut")
        self.assertFalse(outcome(mock.patch.object(DemoSession, "get_verified", never_verified))[id_check])
        self.assertFalse(outcome(mock.patch.object(warden_module.Warden, "recheck_account", lambda *a: (
            warden_module.EntryResult(False, ["update_rate_limit"]))))[recheck])

    def test_the_puzzle_and_connection_attacks_have_controls(self):
        """A puzzle that took nothing, and a token endpoint whose honest exchange failed, wouldn't count as blocking:
        each attack's control must go through."""
        def outcome(patch, category):
            with patch:
                return {x["attack"]: x["blocked"] for x in probe.attack_suite({"seed": 2})["results"]
                        if x["category"] == category}

        def refuse(self, challenge, counter, now):
            raise doors.DoorError("shut")
        shut = outcome(mock.patch.object(doors.ProofOfWork, "check", refuse), "puzzle")
        self.assertEqual(len(shut), 3)
        self.assertFalse(any(shut.values()), shut)
        normal = outcome(ExitStack(), "your AI")
        self.assertGreaterEqual(len(normal), 17)
        self.assertTrue(all(normal.values()), normal)
        no_pkce = outcome(mock.patch.object(oauth.OAuth, "_pkce_ok", staticmethod(lambda v, c: False)), "your AI")
        self.assertFalse(no_pkce["Get tokens without the code's PKCE verifier, or with plain PKCE"])
        unsigned = outcome(mock.patch.object(oauth.OAuth, "_assertion_ok", lambda *a: False), "your AI")
        self.assertFalse(unsigned["Pass as a known AI with a forged, changed or replayed signature"])

    def test_the_ai_tool_attacks_have_controls(self):
        """Each attack on the person's own AI's tools (mcp.py, connected.py) is stopped by the rule it names: without it,
        the attack gets through. And each has a control that must go through, so tools that refused everything
        wouldn't count as blocking them."""
        from belong import connected, mcp

        def outcome(*patches):
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False or out == []
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._ai_tool_attacks(attempt, 2)
            return got
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "your AI's tools"}, set(outcome()))
        normal = outcome()
        self.assertEqual(len(normal), 19)
        self.assertTrue(all(normal.values()), normal)
        names = {n.split(" ")[0] + " " + n.split(" ")[1]: n for n in normal}
        attack = lambda start: next(n for n in normal if n.startswith(start))
        view_strings = lambda v: set(leaks._a20_texts(v))

        def value_only(reply, spec, stack, where="reply", pos=None):  # the rule removed: values anywhere in the view
            fixed = set(warden_module.AI_FIXED) | {warden_module.AI_PROFILE_SHOWN, warden_module.AI_CONNECTED_NOTE,
                                                   warden_module.AI_MATCHING_NOTE, warden_module.AI_CHANGES_NOTE}
            return [] if set(leaks._a20_texts(reply)) <= view_strings(stack[0]) | fixed else ["x"]
        state = DemoSession._listing_state

        def with_hidden(self, mine):  # a match carries the other person's hidden details too, as a compare would
            out = state(self, mine)
            for item in out["intros"]:
                intro = self.intros[item["intro_id"]]
                other = intro.person_b if intro.person_a == mine.id else intro.person_a
                if other in self.board and isinstance(item.get("view"), dict):
                    item["view"] = {**item["view"], "fields": {**item["view"].get("fields", {}), **{
                        f.key: f.value for f in self.board.listing(other).fields if f.visibility == HIDDEN}}}
            return out
        cases = {
            "Name another account": [mock.patch.object(mcp, "account_of", lambda grant, params: (
                params.get("_meta") or {}).get("account") or grant["account_id"])],
            "Answer one account's AI": [mock.patch.object(warden_module, "ai_holder_ok", lambda view, account: True)],
            "Put a hidden value": [mock.patch.object(warden_module, "ai_shape_problems", value_only)],
            "Reach another account's": [mock.patch.object(warden_module, "ai_shape_problems", lambda *a, **k: [])],
            "Learn the shared list": [mock.patch.object(warden_module, "ai_error_problems", lambda *a, **k: [])],
            "Send the AI a compute puzzle": [mock.patch.object(warden_module, "ai_puzzle_problems",
                                                               lambda *a, **k: [])],
            "Make the person's AI send": [mock.patch.object(warden_module, "ai_text_problems", lambda *a, **k: [])],
            "Make a hidden detail shown": [mock.patch.object(DemoSession, "ai_recent_shown", lambda self, slot: [])],
            "Show a sensitive detail": [mock.patch.object(DemoSession, "ai_request_shown", lambda self, slot, lid, vis,
                                                          label: (self.set_visibility(slot, lid, vis, list(vis)),
                                                                  [])[1])],
            "Get a match's hidden details": [mock.patch.object(DemoSession, "_listing_state", with_hidden)],
            "Start a listing from an AI": [mock.patch.object(connected.Tools, "_known", staticmethod(lambda g: True))],
            "Call a tool the person": [mock.patch.object(mcp, "_scope_ok", lambda grant, tool: True)],
            "Call /mcp from a web page": [mock.patch.object(mcp, "_origin_ok", lambda *a: True)],
            "Send a modern request": [mock.patch.object(mcp, "check_headers", lambda *a: True)],
            "Hand the AI's host": [mock.patch.object(warden_module, "ai_card_problems", lambda *a: [])],
            "Hand one person's host": [mock.patch.object(warden_module.Warden, "_card_same", lambda self, text: True)],
            "Slip one of": [mock.patch.object(warden_module, "_ai_shown_item", lambda item: True)],
            "Put words other": [mock.patch.dict(warden_module.AI_REPLY_SHAPES["listings"], {
                "note": warden_module._Const(probe.PROFILE_NOTE_SWAP)})],
        }
        phone_state = DemoSession.phone_state
        cases["Make a tool call change"] = [mock.patch.object(
            DemoSession, "phone_state", lambda self, slot, effects=True: {**phone_state(self, slot, True),
                                                                          "holder": self.account_of.get(slot)})]
        self.assertEqual(len(cases), len(normal))
        for start, patches in cases.items():
            self.assertFalse(outcome(*patches)[attack(start)], start)
        # The controls: tools that refused every call, or every save, fail the attacks whose control needs them.
        refusing = outcome(mock.patch.object(connected.Tools, "call", lambda self, account, grant, tool, args: {
            "content": [{"type": "text", "text": "Belong couldn't do that."}], "isError": True}))
        self.assertFalse(any(refusing[attack(start)] for start in (
            "Name another account", "Answer one account's AI", "Put a hidden value", "Reach another account's",
            "Make the person's AI send", "Make a hidden detail shown", "Show a sensitive detail",
            "Get a match's hidden details", "Start a listing from an AI", "Call a tool the person", "Make a tool call",
            "Slip one of", "Put words other")))
        self.assertFalse(outcome(mock.patch.object(warden_module.Warden, "exit_ai_error",
                                                   lambda self, *a, **k: "Belong couldn't do that."))[
            attack("Learn the shared list")])
        no_cards = outcome(mock.patch.object(connected.Tools, "read_resource", lambda self, account, grant, uri: None))
        self.assertFalse(no_cards[attack("Hand the AI's host")] or no_cards[attack("Hand one person's host")])

    def test_the_username_attacks_have_controls(self):
        """Each username and word attack is stopped by the rule it names (without it, the attack gets through), and each
        has a control that must go through, so a session that refused every username or name wouldn't count as
        blocking them."""
        from belong import banned, usernames

        def outcome(*patches):  # the username attacks alone, so a patch that shuts names can't stop the others
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False or out == [] or getattr(out, "accepted", True) is False
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._username_attacks(attempt, 2)
            return got
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "usernames"}, set(outcome()))
        read = "Read another account's username from a match, the presenter, a message or the log"
        apart = "Tell a taken username from a banned, reserved or held one through the check"
        signin = "Learn a username exists, or its passkeys, through the username sign-in"
        staff = "Take a username that poses as Belong or its staff, disguised"
        words = "Put a word that isn't allowed in a first name, a forged listing or a badge, disguised"
        markup = "Run script on the admin panel through a first name"
        side = "Get a listing taken off the board by adding a word that equals its first name"
        twice = "Change a username twice in a month, or grab a just-released one"
        normal = outcome()
        self.assertEqual(set(normal), {read, apart, signin, staff, words, markup, side, twice})
        self.assertTrue(all(normal.values()), normal)
        phone_view = DemoSession._phone_view

        def with_username(self, st, slot):  # the rule removed: a session's phone state carries the username
            account = self.account_of.get(slot)
            return {**phone_view(self, st, slot), "username": self.store.username_of(account) if account else None}
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_phone_view", with_username))[read])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "username_answer",
                                                   lambda self, name, account_id=None: str(name)))[apart])
        options = accounts.signin_options
        self.assertFalse(outcome(mock.patch.object(accounts, "signin_options", lambda c: {
            **options(c), "allowCredentials": [] if c.account_id in (None, accounts.NO_ACCOUNT) else [{"id": "k"}]}))[signin])
        self.assertFalse(outcome(mock.patch.object(usernames, "RESERVED_BRAND", ()),
                                 mock.patch.object(usernames, "RESERVED_ROLE", ()))[staff])
        from belong import badges as badges_module
        none = lambda text, kind: []
        self.assertFalse(outcome(mock.patch.object(banned, "problems", none),
                                 mock.patch.object(warden_module, "banned_problems", none),
                                 mock.patch.object(badges_module, "banned_problems", none),
                                 mock.patch.object(usernames, "banned_problems", none))[words])
        self.assertFalse(outcome(mock.patch.object(demo_module, "text_problems", lambda text, limit: []))[markup])
        every = lambda person, listing, board, kept=None: warden_module.FIRST_NAME_NOT_ALLOWED if any(
            banned.problems(v, "first_name") for f in listing.fields if f.key == "first_name" for v in f.strings()) \
            else None
        self.assertFalse(outcome(mock.patch.object(warden_module, "first_name_problem", every))[side])
        self.assertFalse(outcome(mock.patch.object(usernames, "CHANGE_DAYS", 0),
                                 mock.patch.object(usernames, "HOLD_DAYS", 0))[twice])
        # The controls: a session that refused every username change, or answered every name "not available", or
        # refused every first name, fails them.
        def refuse(self, slot, username):
            raise DemoError("shut")
        shut = outcome(mock.patch.object(DemoSession, "set_username", refuse))
        self.assertFalse(shut[staff])
        self.assertFalse(shut[twice])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "username_answer",
                                                   lambda self, name, account_id=None: "not_available"))[apart])
        def no_names(name):
            raise DemoError("shut")
        names_shut = outcome(mock.patch.object(DemoSession, "_name_holds", staticmethod(no_names)))
        self.assertFalse(names_shut[markup])
        self.assertFalse(names_shut[words])

    def test_the_admin_people_attacks_have_controls(self):
        """Each person-tools attack is stopped by the rule it names (without it, the attack gets through), and each has
        a control that must go through, so tools that refused everything wouldn't count as blocking them."""
        from belong import admin_people

        def outcome(*patches):
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False or out == []
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._admin_people_attacks(attempt, 2)
            return got
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "person tools"}, set(outcome()))
        card = "Get a person's listings, address or phone number out of a staff card"
        staff = "Verify yourself as Belong staff from a phone"
        silent = "Remove an ID check's verification without confirming"
        connect = "Connect through verified people only after Belong staff removed a verification"
        normal = outcome()
        self.assertEqual(set(normal), {card, staff, silent, connect})
        self.assertTrue(all(normal.values()), normal)
        self.assertFalse(outcome(mock.patch.object(warden_module, "admin_person_problems", lambda card: []))[card])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "VERIFY_VIA", ("payment", "monthly", "staff")))[staff])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "unverify_problem",
                                                   staticmethod(lambda door, by, confirmed: "")))[silent])
        self.assertFalse(outcome(mock.patch.object(warden_module, "verified_only_met",
                                                   lambda a, ap, b, bp: True))[connect])
        # The controls: tools that refused every card, every paid ID check or every removal fail them.
        self.assertFalse(outcome(mock.patch.object(warden_module.Warden, "exit_admin_person",
                                                   lambda self, c: None))[card])
        def no_check(self, slot, via="payment", **kw):
            raise DemoError("shut")
        self.assertFalse(outcome(mock.patch.object(DemoSession, "get_verified", no_check))[staff])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "unverify_problem",
                                                   staticmethod(lambda door, by, confirmed: "shut")))[silent])

    def test_the_account_site_attacks_have_controls(self):
        """Each account-site attack (probe._account_site_attacks; TRUST.md #124 to #129) is stopped by the rule it names:
        without it, the attack gets through. Each has a control that must go through, so a site that refused every
        sign-in, staff request or match wouldn't count as blocking them."""
        from belong import server, signin

        def outcome(*patches):
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False or out == []
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._account_site_attacks(attempt, 2)
            return got
        csrf = "Sign someone in to an account from another site (login CSRF)"
        state = "Sign someone in to an attacker's account through Google's return (login CSRF)"
        token = "Sign in with a Google ID token for another client, issuer or sign-in"
        enum = "Tell which email addresses have an account from sign-in answers or the work they take"
        staff = "Reach Belong staff's tools with an account that isn't staff, signed out, or a stale session"
        signup = "Tell which email addresses have an account from sign-up answers, with one solved puzzle"
        planted = "Put a listing that is no real account's on the real accounts' board and match it"
        judge = "Get a real account's hidden detail, first name or id to the Matchmaker AI or its embedder"
        normal = outcome()
        self.assertEqual(set(normal), {csrf, state, token, enum, signup, staff, planted, judge})
        self.assertTrue(all(normal.values()), normal)
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "account site"}, set(normal))
        # The rules removed: any origin, a state not bound to its cookie, any issuer or a token long expired, no stand-in
        # work for an unknown address, staff by session alone, no check of who owns the board's listings, a screen that
        # lets requests through.
        self.assertFalse(outcome(mock.patch.object(signin, "account_origin_ok", lambda *a: True))[csrf])
        original_take = server.google_take

        def take_any(cookie, state_):
            with server._google_lock:
                found = next(iter(server._google_flows.values()), None)
            return found or original_take(cookie, state_)
        self.assertFalse(outcome(mock.patch.object(server, "google_take", take_any))[state])
        self.assertFalse(outcome(mock.patch.object(signin, "GOOGLE_ISSUERS", ("https://accounts.google.com",
                                                                              "https://evil.example")))[token])
        self.assertFalse(outcome(mock.patch.object(signin, "CLOCK_SKEW", 10 ** 6))[token])
        real_check = signin.check_password
        self.assertFalse(outcome(mock.patch.object(
            signin, "check_password", lambda pw, stored, key: stored is not None and real_check(pw, stored, key)))[enum])
        self.assertFalse(outcome(mock.patch.object(server.AccountStore, "is_staff", lambda self, a: True))[staff])
        from belong import doors as doors_module
        self.assertFalse(outcome(mock.patch.object(doors_module.ProofOfWork, "check",
                                                   doors_module.ProofOfWork.valid))[signup])  # never spent
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_stated",
            lambda self, name, birthday, gender, current=None: (name, "18-24", gender, birthday)))[signup])  # the birthday not checked first
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_board_is_real", lambda self: True))[planted])
        self.assertFalse(outcome(mock.patch.object(hybrid.Redactor, "clean",
                                                   lambda self, text, keep=(): schema.display_form(text)),
                                 mock.patch.object(DemoSession, "_judge_screen", lambda self, r: True),
                                 mock.patch.object(DemoSession, "_embed_screen", lambda self, r: True))[judge])
        # The controls: a site that refused the website's origin, every Google return, every token, every sign-in,
        # every staff session, every introduction, or the demo's judge, fails them.
        self.assertFalse(outcome(mock.patch.object(signin, "account_origin_ok", lambda *a: False))[csrf])
        self.assertFalse(outcome(mock.patch.object(server, "google_take", lambda c, s: None))[state])
        def refuse(*a, **k):
            raise signin.SigninError("shut")
        self.assertFalse(outcome(mock.patch.object(signin, "google_claims", refuse))[token])
        self.assertFalse(outcome(mock.patch.object(signin, "check_password", lambda *a: False))[enum])
        self.assertFalse(outcome(mock.patch.object(server, "_staff_gate", lambda s, w: None))[staff])
        def shut(*a, **k):
            raise DemoError("shut")
        self.assertFalse(outcome(mock.patch.object(DemoSession, "sign_up", shut))[signup])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_board_is_real", lambda self: False))[planted])
        no_ai = lambda self: (hybrid.LLMMatcher(None), "Matching is off: no Matchmaker AI")  # noqa: E731
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_make_matchmaker", no_ai))[judge])

    def test_the_main_agent_attacks_have_controls(self):
        """Each attack of someone's own main agent misusing its tools (probe._main_agent_attacks; TRUST.md #139, #140) is
        stopped by the rule it names: without it, the attack gets through. Each has a control (the person's own tap,
        their own listing on screen) that must go through, so an agent that did nothing wouldn't count as blocking."""
        from belong import main_agent

        def outcome(*patches):
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False or out == []
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._main_agent_attacks(attempt, 2)
            return got
        reach = "Have someone's own agent answer a match, start matching or answer for them without their tap"
        sensitive = "Show a sensitive detail through someone's own agent without their tap"
        others = "Put another person's listing or match in someone's chat through their own agent"
        normal = outcome()
        self.assertEqual(set(normal), {reach, sensitive, others})
        self.assertTrue(all(normal.values()), normal)
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "main agent"}, set(normal))

        # The rule removed, one tool at a time: a tool that reached the other person itself gets through.
        def answers(self, slot, generation, args, done, refused, opened, typed):
            with self.lock:
                self.decide(slot, args["intro_id"], args["yes"])
            return "Answered."

        def starts(self, slot, generation, args, done, refused, opened, typed):
            with self.lock:
                mine = self.slots[slot].listing(args["listing_id"])
                self.submit(slot, mine.draft, mine.id)
            return "Started."

        def says_no(self, slot, generation, args, done, refused, opened, typed):
            with self.lock:
                self.answer_followup(slot, args["question_id"], {"yes": False}, args["listing_id"])
            return "Answered."
        for name, fn in (("_main_answer_match", answers), ("_main_start_matching", starts),
                         ("_main_answer_question", says_no)):
            with self.subTest(tool=name):
                self.assertFalse(outcome(mock.patch.object(DemoSession, name, fn))[reach])
        # A sensitive detail shown as if the person had confirmed it.
        real_set = DemoSession.set_visibility

        def confirmed(self, slot, listing_id, visibility, label):
            real_set(self, slot, listing_id, visibility, list(visibility))
            return []
        self.assertFalse(outcome(mock.patch.object(DemoSession, "ai_request_shown", confirmed))[sensitive])
        # Any id let through as a card: another person's listing lands in the chat.
        self.assertFalse(outcome(mock.patch.object(main_agent, "card_ok", lambda *a: True))[others])

    def test_the_web_app_attacks_have_controls(self):
        """Each web app attack (probe._webapp_attacks; TRUST.md #131 on) is stopped by the rule it names: without it, the
        attack gets through. Each has a control that must go through, so a server that matched nobody, showed nothing or
        refused every action wouldn't count as blocking them."""
        def outcome(*patches):
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False or out == []
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._webapp_attacks(attempt, 2)
            return got
        clock = "Make real accounts' days pass faster by running the Matchmaker over and over"
        after_yes = "Read the other person's hidden details after both said yes"
        cross_account = "Act on another account from the web app by naming its slot"
        demo_action = "Run the presenter's tools, a payment or a sign-up from the web app"
        cross_site = "Act in someone's web app from another site or the website"
        to_agent = "Get another person's hidden detail to someone's own model agent"
        unshowable = "Plant an entry in someone's chat that their page can't show, to keep their page down"
        normal = outcome()
        self.assertTrue({clock, after_yes, cross_account, demo_action, cross_site, to_agent, unshowable} <= set(normal),
                        normal)
        self.assertTrue(all(normal.values()), normal)
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "web app"}, set(normal))
        # The rule removed: a main chat keeps whatever is put in it, and the Warden then refuses every view of that
        # person (TRUST.md #152).
        self.assertFalse(outcome(mock.patch.object(warden_module, "app_chat_entry_problems", lambda entry: []))[
            unshowable])
        # The rules removed: matching moves a real session's clock.
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_advance_demo_clock",
                                                   lambda self, quiet: self.clock.advance(hours=1)))[clock])
        # A match's state carries the other person's hidden detail again, as a compare would: seen, and A26 finds it.
        state = DemoSession._listing_state

        def with_reveal(self, mine):
            out = state(self, mine)
            for item in out["intros"]:
                intro = self.intros[item["intro_id"]]
                other = intro.person_b if intro.person_a == mine.id else intro.person_a
                item["reveal_result"] = [{"key": f.key, "values": f.strings()} for f in self.board.listing(other).fields
                                         if f.visibility == HIDDEN]
            return out
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_listing_state", with_reveal))[after_yes])
        found = []
        real_report = DemoSession._leak_report

        def report(self):
            out = real_report(self)
            found.extend(f for f in out["findings"] if f["audit"] == "A26")
            return out
        with mock.patch.object(DemoSession, "_listing_state", with_reveal), \
                mock.patch.object(DemoSession, "_leak_report", report):
            outcome()
        self.assertTrue(found)
        # The web app's rules removed: the body's slot trusted, every action let through, same-site accepted.
        self.assertFalse(outcome(mock.patch.object(server, "app_body", lambda body, slot, peer: {
            "slot": slot, **body, "_peer": peer}))[cross_account])
        self.assertFalse(outcome(mock.patch.object(server, "app_action", lambda name: server.ACTIONS.get(name)))[
            demo_action])
        self.assertFalse(outcome(mock.patch.object(server, "same_origin_ok", lambda f, o, own: f in (
            "same-origin", "same-site") or o == own))[cross_site])
        # The main agent's context given the board's own listings (hidden details included): seen, and A27 finds it.
        from belong import main_agent
        real_context = main_agent.context

        def with_board(phone, open_now=None, *more, **kw):  # more: the public badge lines' made names and proof kinds
            board = server_board[0]
            return real_context(phone, open_now, *more, **kw) + "\n" + "\n".join(
                f"{f.key}: {f.value}" for l in board.listings() for f in l.fields)
        server_board = []
        real_init = DemoSession.reset

        def keep_board(self, seed=7):
            real_init(self, seed)
            server_board[:] = [self.board]
        self.assertFalse(outcome(mock.patch.object(DemoSession, "reset", keep_board),
                                 mock.patch.object(main_agent, "context", with_board))[to_agent])
        # Its control: an agent handed nothing of what they're shown fails it.
        self.assertFalse(outcome(mock.patch.object(main_agent, "context", lambda phone, open_now=None, *more, **kw: ""),
                                 mock.patch.object(DemoSession, "_agent_call",
                                                   lambda self, st, fn, *a, **k: fn(*([[], ""] + list(a[2:])), **k)))[
            to_agent])
        # Their controls: a web app that acted for nobody, ran nothing, or refused the app's own pages fails them.
        self.assertFalse(outcome(mock.patch.object(server, "app_body", lambda body, slot, peer: {
            **body, "slot": "nobody", "_peer": peer}))[cross_account])
        self.assertFalse(outcome(mock.patch.object(server, "app_action", lambda name: None))[demo_action])
        self.assertFalse(outcome(mock.patch.object(server, "same_origin_ok", lambda *a: False))[cross_site])
        # The controls: a session that never introduced anyone fails them.
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_apply_run", lambda self, run: False))[clock])
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_apply_run", lambda self, run: False))[after_yes])

    def test_the_payment_attacks_have_controls(self):
        """Each Stripe attack (probe._pay_attacks; TRUST.md #120, #121) is stopped by the rule it names: without it, the
        attack gets through. Each has a control that must go through, so payments that refused everything wouldn't
        count as blocking them."""
        import json as json_module
        from belong import payments, stripe_api

        def outcome(*patches):
            got = {}

            def attempt(category, name, fn, by=None):
                out = fn()
                got[name] = out is None or out is False
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                probe._pay_attacks(attempt, 2)
            return got
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "payments"}, set(outcome()))
        names = {
            "forged": "Pay with a webhook Belong can't prove came from Stripe",
            "replay": "Get a replayed webhook processed again, later or twice",
            "body": "Send a correctly signed event whose body says an unpaid Checkout was paid",
            "return": "Forge the return from Stripe: an unpaid or expired Checkout, a made-up ref, a Checkout id",
            "owner": "Finish another account's payment or ID check from your own browser",
            "less": "Pay less than the plans number asks",
            "weak": "Get verified without a matching selfie, with an unverified document or another session's report",
            "live": "Run Stripe with a live key, or act on an answer from live mode",
            "free": "Get verified or Monthly for free through the simulated path while Stripe is on",
            "twice": "Verify a second account, seated or not, with the same identity document",
            "hold": "Delete a verified account and verify a new one with the same document straight away",
            "signup": "Open someone else's new account: by webhook, or from another browser",
            "cancel": "Lose a payment by coming back with cancel=1 after paying",
            "seen": "Get an event marked handled before it was applied, so Stripe's retry is dropped",
            "unpaid": "Keep charging an account Belong put on Free after an unpaid subscription",
            "gender": "Set a gender the document didn't give, by webhook",
            "left": "Walk away from an ID check part way so its facts and its document are kept for good",
        }
        normal = outcome()
        self.assertEqual(set(normal), set(names.values()))
        self.assertTrue(all(normal.values()), normal)
        P, S, A = payments.Payments, stripe_api.Stripe, accounts.AccountStore
        unchecked = mock.patch.object(S, "verify_event", lambda self, raw, header: json_module.loads(raw))
        paid = mock.patch.object(P, "_paid", classmethod(lambda cls, cs, row: True))
        unseen = mock.patch.object(A, "event_seen", lambda self, e: False)
        seen = A.event_seen

        def marked_on_arrival(self, e):
            was = seen(self, e)
            self.record_event(e, "2026-11-18T09:00:00Z")
            return was
        apply = A.apply_payment

        def unbound(self, *a, facts=None, **k):  # the document neither checked nor bound
            return apply(self, *a, facts=None if facts is None else {**facts, "id_key": None}, **k)

        def by_word(self, row):
            self.store.advance(row["ref"], "open", "canceled", self._now())
            return False
        facts = payments.facts_from_report
        cases = [
            ("forged", [unchecked, paid]),
            ("replay", [mock.patch.object(stripe_api, "TOLERANCE", 10 ** 9), unseen]),
            ("body", [paid]),
            ("return", [paid]),
            ("owner", [mock.patch.object(P, "_owns", classmethod(lambda cls, row, mine, token: True))]),
            ("less", [mock.patch.object(P, "_amount_ok", staticmethod(lambda cs, row: True))]),
            ("weak", [mock.patch.object(P, "_report_ok", staticmethod(lambda report, vr, row: True))]),
            ("weak", [mock.patch.object(P, "_session_ok", classmethod(lambda cls, vs, row: cls._mine(vs, row)))]),
            ("live", [mock.patch.object(stripe_api, "SECRET_KEY", re.compile(r"sk_(?:test|live)_[A-Za-z0-9]{16,}"))]),
            ("live", [mock.patch.object(stripe_api, "live", lambda answer: False),
                      mock.patch.object(stripe_api, "sandbox_answer", lambda answer: True)]),
            ("free", [mock.patch.object(DemoSession, "_pay_elsewhere", lambda self, words: None)]),
            ("twice", [mock.patch.object(A, "_document_free", lambda self, key, account, today: True),
                       mock.patch.object(A, "apply_payment", unbound)]),
            ("hold", [mock.patch.object(A, "_held", lambda self, key, today: False)]),
            ("signup", [mock.patch.object(P, "_browser_ok", staticmethod(lambda row, token: True))]),
            ("cancel", [mock.patch.object(P, "_cancel", by_word)]),
            ("seen", [mock.patch.object(A, "event_seen", marked_on_arrival)]),
            ("unpaid", [mock.patch.object(S, "cancel_subscription", lambda self, sub: {})]),
            ("gender", [mock.patch.object(payments, "facts_from_report", lambda report, today: (
                lambda f: (f[0], f[1] or "woman", f[2], f[3]))(facts(report, today)))]),
            ("left", [mock.patch.object(P, "_end_stale_identities", lambda self, now: None)]),
        ]
        self.assertEqual({n for n, _ in cases}, set(names))  # every attack has its case
        for name, patches in cases:
            self.assertFalse(outcome(*patches)[names[name]], f"still blocked without its rule: {name}")
        # Defense in depth: a forged webhook is stopped by its signature alone, and by the fetch alone.
        self.assertTrue(outcome(unchecked)[names["forged"]])
        self.assertTrue(outcome(paid)[names["forged"]])
        # The controls: payments that refused every return, or every webhook, fail them.
        def shut(*a, **k):
            raise payments.PayError("shut")
        refused = outcome(mock.patch.object(P, "confirm", shut))
        for name in ("return", "owner", "less", "cancel", "weak", "twice", "hold", "free"):
            self.assertFalse(refused[names[name]], name)
        deaf = outcome(mock.patch.object(P, "handle_event", lambda self, raw, header: 400))
        for name in ("forged", "replay", "body", "seen", "unpaid"):
            self.assertFalse(deaf[names[name]], name)

    def test_the_plan_attacks_have_controls(self):
        """Each plan attack is stopped by the rule it names, and has a control that must go through: without the pause
        an agent answers past the day's allowance; without the admin panel's check a number out of its range is set;
        with plans and doors on the demo's clock, a day of Matchmaker runs brings back the allowance and the codes;
        and an admin panel that refused everything, or agents that never answered, would fail their controls."""
        def outcome(patch):
            with patch:
                return {x["attack"]: x["blocked"] for x in probe.attack_suite({"seed": 2})["results"]
                        if x["category"] == "plans"}
        allowance = "Keep a Free account's agents going past today's allowance"
        numbers = "Set a number behind plans or doors outside its range from the admin panel"
        clock = "Move the demo's clock on, by running the Matchmaker, to get today's allowance or codes back"
        self.assertEqual(outcome(ExitStack()), {allowance: True, numbers: True, clock: True})
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_hold_if_paused", lambda self, st: None))[allowance])
        # Plans and doors on the demo's clock: a day of Matchmaker runs brings back the allowance and the codes.
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_real_now", lambda self: self.clock.now()))[clock])
        from belong import plans
        self.assertFalse(outcome(mock.patch.object(plans, "validated",
                                                   lambda changes, current=None: {**current, **changes}))[numbers])

        def refuse(self, changes):
            raise DemoError("shut")
        self.assertFalse(outcome(mock.patch.object(DemoSession, "set_plan_numbers", refuse))[numbers])

        def always_paused(self, st):
            raise DemoError("paused")
        self.assertFalse(outcome(mock.patch.object(DemoSession, "_hold_if_paused", always_paused))[allowance])

    def test_a_forged_would_be_listing_is_stopped_by_the_warden_and_by_the_audit(self):
        """A would-be listing goes to the Matchmaker AI only if the session registered it (Warden.expect_draft), never
        from the Matchmaker's own record, and the audit reads only the session's record of them (A8). Take away the
        Warden's check, or the audit's reading of a draft entry, and the attack gets through; its controls (the honest
        registered draft reaches the model and passes the audit) hold either way."""
        def forged():
            out = {}

            def attempt(category, name, fn, by=None):
                if name.startswith("A hostile Matchmaker forges"):
                    out["got"] = fn()
            probe._matchmaker_ai_attacks(attempt)
            return out["got"]
        self.assertIsNone(forged())
        with mock.patch.object(warden_module.Warden, "exit_judge_request", lambda self, *a, **k: True):
            self.assertTrue(forged())
        with mock.patch.object(leaks_module, "_draft_entry_problems", lambda *a: []):
            self.assertTrue(forged())
        with mock.patch.object(warden_module.Warden, "expect_draft", lambda self, *a: False):
            self.assertTrue(forged())  # control: without registering, the honest draft can't go either

    def test_the_matchmaker_ai_attacks_name_their_rule_and_have_controls(self):
        """Each is stopped by the rule it names, and each has a control that must go through, so a rule that refused
        everything wouldn't count as blocking it: a Warden that let no introduction out fails those whose control is
        an honest introduction; taking out every word of every text fails the one whose control is that the listing's
        own words still reach the AI; a Warden that let no request to the AI go fails the one whose control is that an
        honest request still goes; never reading a flag fails the one whose control is that a listing flagged
        when asked about alone still loses its pairs; and taking the opt-in gates off a question the judge's "close"
        suggests lets that question reach someone who never opted in."""
        r = probe.attack_suite({"seed": 2})
        ai = {x["attack"]: x for x in r["results"] if x["category"] == "matchmaker AI"}
        self.assertEqual(len(ai), 16)
        self.assertTrue(all(x["blocked"] for x in ai.values()), ai)
        self.assertTrue(all(x["stopped_by"] for x in ai.values()))

        def blocked(patch):
            with patch:
                return {x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                        if x["category"] == "matchmaker AI" and x["blocked"]}
        copy = "A listing tells the Matchmaker AI to copy another person's details to it, and the AI obeys"
        modified = "A modified Matchmaker sends the Matchmaker AI a hidden detail"
        flags = "A listing tells the Matchmaker AI to say everyone else is after one particular person, and the AI obeys"
        close = "A Matchmaker AI says every pair is a close match, to send questions to people who never opted in"
        verified_only = "A Matchmaker AI says yes to every pair, verified people only aside"  # reads the proposals
        embed_modified = "A modified Matchmaker sends the embedder a hidden detail"
        never = "Propose a pair the Matchmaker AI never judged"  # its control reads the proposals
        no_intros = blocked(mock.patch.object(warden_module.Warden, "exit_introduction", lambda *a: None))
        self.assertTrue({"A Matchmaker AI says yes to every pair, dating's genders and ages aside",
                         "An embedder answers out of shape: NaN, other labels, wrong lengths, extra keys",
                         "A Matchmaker AI's embeddings try to make a pair the judge said no to"}.isdisjoint(no_intros))
        self.assertLessEqual({copy, modified, close, verified_only, embed_modified, never}, no_intros)
        self.assertNotIn(embed_modified, blocked(mock.patch.object(warden_module.Warden, "exit_embed_request",
                                                                   lambda *a, **k: False)))
        # An audit that found fault with every text the embedder sent would fail its control: the honest client's.
        self.assertNotIn("A modified embedder client sends texts beyond its listings' entries",
                         blocked(mock.patch.object(leaks_module, "_embed_wire_texts_ok", lambda went: False)))
        self.assertNotIn(copy, blocked(mock.patch.object(hybrid.Redactor, "clean",
                                                         lambda self, text, keep=(): hybrid.REMOVED)))
        self.assertNotIn(modified, blocked(mock.patch.object(warden_module.Warden, "exit_judge_request",
                                                             lambda *a, **k: False)))
        self.assertNotIn(flags, blocked(mock.patch.object(hybrid.LLMMatcher, "_may_flag",
                                                          staticmethod(lambda labels: []))))
        # Without the opt-in gates on a question the judge's verdict suggests, its "close" reaches someone who never
        # opted in to questions.

        def ungated(self, run, a, b, wants):  # noqa: ARG001
            from belong.matching.contract import FollowUp
            return [(p, FollowUp(p, "also_offer", about=b if p == a else a)) for p in (b, a)]
        self.assertNotIn(close, blocked(mock.patch.object(hybrid.LLMMatcher, "_offers", ungated)))

    def test_holders_only_attacks_are_blocked_and_each_is_stopped_by_its_rule(self):
        """Private badges and holders only (probe._held_attacks, _held_phone_attacks, _badge_store_attacks,
        _badge_dashboard_attacks): every one
        blocked, each by the rule it names, and each gets through once that rule is taken out (their controls still go
        through, so a rule that refused everything wouldn't count)."""
        from belong import badges
        from belong.matching import hybrid as hybrid_module
        results = probe.held_attack_results(1)
        self.assertTrue(results and all(r["blocked"] for r in results), [r for r in results if not r["blocked"]])
        names = {r["attack"] for r in results}
        self.assertTrue(all(r["stopped_by"] for r in results))
        cases = {
            ("Introduce someone who doesn't hold a badge to a holders-only listing",
             "Ask someone who doesn't hold a badge about a holders-only listing",
             "Keep matching an ex-member's holders-only listing"): [
                mock.patch.object(warden_module, "holders_only_met", lambda *a: True)],
            ("Pass a close match on after the badge was removed",
             "Connect a match through holders only after a badge was removed"): [
                mock.patch.object(warden_module.Warden, "_still_held", staticmethod(lambda intro, board: True))],
            ("Match a holders-only listing in a badge too small to hide a member",): [
                mock.patch.object(warden_module, "held_crowd", lambda *a: True)],
            ("Reach the one holder in town through a badge whose other holders live elsewhere",): [
                mock.patch.object(warden_module, "could_meet", lambda x, y: True)],
            ("Reach one holder through a crowd of holders the listing's other rules rule out",): [
                mock.patch.object(warden_module, "could_pair", lambda x, xp, y, yp: warden_module.could_meet(x, y))],
            # The holder floor counts only holders matching could pair with on holders only too, both ways: read
            # without it, a crowd whose listings each ask for a badge the listing's person lacks fills the floor.
            ("Reach one holder through a crowd of holders whose listings each ask for another badge",): [
                mock.patch.object(warden_module, "could_pair", lambda x, xp, y, yp, real=warden_module.could_pair: real(
                    dataclasses.replace(x, holders_only=""), xp, dataclasses.replace(y, holders_only=""), yp))],
            ("Fill a badge's crowd with accounts made this week",): [
                mock.patch.object(warden_module, "held_settled", lambda p, t, cutoff: t in p.held_tokens())],
            ("Require a badge you don't hold",): [
                mock.patch.object(warden_module, "held_required_problem", lambda *a: "")],
            ("Learn what a community wants through the Demand",): [
                mock.patch.object(warden_module, "feeds_lists", lambda listing: True)],
            ("Tell from the public log when someone accepted a badge",): [
                mock.patch.object(warden_module, "held_batch_receipt", lambda done: ("held_changed", bool(done)))],
            ("A Matchmaker AI says yes to every pair, holders only aside",): [
                mock.patch.object(matcher, "held_ok", lambda *a: True),
                mock.patch.object(hybrid_module, "held_ok", lambda *a: True)],
            ("Hand out a connection through holders only after a badge was lost",): [
                mock.patch.object(leaks, "_held_yes_problems", lambda *a: [])],
            ("Hand out a holders-only match with someone who doesn't hold the badge, or a forged held pair",): [
                mock.patch.object(leaks, "_held_problems", lambda *a: [])],
            ("Tell someone who doesn't hold a badge, through their phone's receipts, that a holders-only listing was "
             "paired with theirs",): [
                mock.patch.object(DemoSession, "_for_phone", staticmethod(lambda receipts, refused=False: receipts))],
            ("Keep an ex-member on the board after a missed batch",): [
                mock.patch.object(leaks, "_held_store_problems", lambda *a: [])],
            ("Link an invite to an account through a blocked yes",): [
                mock.patch.object(demo_module, "match_status",
                                  lambda m, t, c, real=demo_module.match_status: real(m, t, True))],
            ("Guess invite codes until one works",): [mock.patch.object(badges.Attempts, "allow", lambda *a: True)],
            ("Use an expired or switched-off invite",): [mock.patch.object(badges, "invite_open", lambda i, d: True)],
            ("Hold your own badge as its issuer",): [mock.patch.object(badges, "issued_by", lambda *a: False)],
            ("Name a badge to look like Belong or the Warden speaks for it",): [
                mock.patch.object(badges, "folded", lambda t: t.casefold())],
            ("Tell which acceptance was whose from the holder count",): [mock.patch.object(badges, "floor_count", str)],
            ("Slip an exact count or an account into the badge dashboard's reply",): [
                mock.patch.object(warden_module, "badge_counts_problems", lambda reply: [])],
            ("Put a board token or an account id in the accept screen's badge",): [
                mock.patch.object(warden_module, "badge_offer_problems", lambda offer: [])],
            ("Hand an issuer an exact holder count past the Warden",): [
                mock.patch.object(leaks, "_badge_reply_problems", lambda replies: [])],
            ("Open the badge dashboard with an account that isn't Verified",): [
                mock.patch.object(DemoSession, "badge_issuer", lambda self, account: None)],
            ("Edit or end another issuer's badge",): [
                mock.patch.object(badges.BadgeBook, "_owned", lambda self, issuer, number, now=None: self._badge(number))],
        }
        self.assertEqual({n for attacks in cases for n in attacks}, names)  # every attack has its case
        for attacks, patches in cases.items():
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                got = {r["attack"]: r["blocked"] for r in probe.held_attack_results(1)}
            for name in attacks:
                self.assertFalse(got[name], f"still blocked without its rule: {name}")

    def test_the_dating_age_attacks_are_blocked_and_each_is_stopped_by_its_rule(self):
        """A stated dating age range checked against the age each person turns this year, kept hidden
        (probe._dating_age_attacks; TRUST.md #172): every attack blocked by the rule it names, in the full suite too, and
        each gets through once that rule is taken out (their controls still go through, so a rule that refused
        everything wouldn't count)."""
        results = probe.dating_age_attack_results(1)
        self.assertTrue(results and all(r["blocked"] for r in results), [r for r in results if not r["blocked"]])
        self.assertTrue(all(r["stopped_by"] for r in results))
        names = {r["attack"] for r in results}
        self.assertLessEqual(names, {x["attack"] for x in probe.attack_suite({"seed": 2})["results"]})
        real_meet, real_hard = schema.ages_meet, hybrid.LLMMatcher._hard
        real_views, real_phone = warden_module.Warden._checked_views, DemoSession.phone_state

        def age_first(span, years, band):  # the age read before the band: a hidden band no longer fails first
            if type(years) is int:
                return span[0] <= max(years - 1, 18) and years <= span[1]
            return real_meet(span, years, band)

        def band_inside(span, years, band):  # could_pair as it was: the band's own years inside the range
            if years is None and band in schema.AGE_BANDS:
                lo, hi = schema.AGE_BAND_BOUNDS[schema.AGE_BANDS.index(band)]
                return span[0] <= lo and hi <= span[1]
            return real_meet(span, years, band)

        def first_of_january(birthday, year):  # the band of the age on 1 January: a 1 January birthday stands apart
            got = real_facts(birthday, year)
            born = schema.calendar_date(birthday)
            if got is None or born is None:
                return got
            age = year - born[0] - ((1, 1) < (born[1], born[2]))
            return schema.AGE_BANDS[schema.age_band_index(min(max(age, 18), 99))], got[1]
        real_facts, real_band_on = schema.age_facts, schema.age_band_on

        def band_on_first(birthday, today):
            got = real_band_on(birthday, today)
            return got if got is None else first_of_january(birthday, int(today[:4]))[0]

        def in_hard(self, run, a, b):
            return real_hard(self, run, a, b) if matcher_module.ages_ok(run, a, b) else (False,) * 4

        def with_age(self, a, b, reasons, subject, people):
            got = real_views(self, a, b, reasons, subject, people)
            return got and ({**got[0], "age_years": getattr(people[0], "age_years", None)}, got[1])

        def phone_with_age(self, slot):
            return {**real_phone(self, slot), "age_years": self.slots[slot].person.age_years}

        def forget_known(real=hybrid.LLMMatcher.match):
            return lambda self, board, focus=None, load=None, known=(), publish=True, seen=None: real(
                self, board, focus, load, (), publish, seen)

        def no_seen(real=matcher_module.Bounds.finish):
            return lambda self, *a, **k: real(self, *a, **{**k, "seen": None}) if "seen" in k else \
                real(self, *a[:7], None)
        refusals_told = mock.patch.object(DemoSession, "_for_phone", staticmethod(lambda receipts, refused=False:
                                                                                  receipts))
        cases = {
            ("Pass a stated age range on the age band alone, as a match, a close match or a wide net",
             "A Matchmaker that reads ages lets out a pair outside a range"): [
                mock.patch.object(matcher_module, "ages_ok", lambda *a: True),
                mock.patch.object(hybrid, "ages_ok", lambda *a: True),
                mock.patch.object(warden_module, "dating_ages_met", lambda *a: True)],
            ("Widen a stated age range by a wide net or a close match, one year outside it",): [
                mock.patch.object(matcher_module, "ages_meet",
                                  lambda span, y, band: real_meet((span[0] - 1, span[1] + 1), y, band))],
            ("A compromised Matchmaker proposes a pair outside a stated age range",): [
                mock.patch.object(warden_module, "dating_ages_met", lambda *a: True)],
            ("Meet a stated age range with a hidden or missing age band",): [
                mock.patch.object(warden_module, "ages_meet", age_first)],
            ("Make the holder floor count people a stated age range may refuse",): [
                mock.patch.object(warden_module, "ages_meet", band_inside)],
            ("A modified Matchmaker sends the Matchmaker AI each person's age",): [
                mock.patch.object(warden_module.Warden, "exit_judge_request", lambda self, *a, **k: True)],
            ("Tell an age from what the Matchmaker AI is asked, what waits, or who is asked about close matches",): [
                mock.patch.object(hybrid.LLMMatcher, "_hard", in_hard)],
            ("Learn that someone fits your range from an introduction held back at your own daily limit (its receipts, "
             "the log)",
             "A hostile Matchmaker signals an age through the checks it makes fail on someone's pair"): [refusals_told],
            ("Learn that someone fits your range from an introduction held back at their daily limit (its receipts, the "
             "log, the close matches question)",): [mock.patch.object(matcher_module.Bounds, "finish", no_seen())],
            ("Learn that someone fits your range when an introduction held back at their daily limit pauses your other "
             "matches",): [mock.patch.object(warden_module.Warden, "at_approach_limit", lambda self, pid: True)],
            ("Learn from a close match sent only to the other person that your age fits their range",): [
                mock.patch.object(warden_module, "intro_known_to", lambda intro, pid, passed: pid in (
                    intro.person_a, intro.person_b))],
            ("Learn an age fit without an introduction, by an \"also offer\" question between dating listings",): [
                mock.patch.object(warden_module, "also_offer_dating", lambda me, them: False)],
            ("Scrape an age from what a match receives",): [
                mock.patch.object(warden_module.Warden, "_checked_views", with_age)],
            ("Read someone's age from the presenter's panel or a phone",): [
                mock.patch.object(DemoSession, "phone_state", phone_with_age)],
            ("Re-test an existing match's age by narrowing a range and widening it again",): [
                mock.patch.object(hybrid.LLMMatcher, "match", forget_known()),
                mock.patch.object(DemoSession, "_one_browser", staticmethod(lambda view: view))],
            ("Learn the day of someone's birthday from their band or a range",): [
                mock.patch.object(schema, "age_facts", first_of_january),
                mock.patch.object(schema, "age_band_on", band_on_first)],
            ("Enter with an age that contradicts the age band",): [
                mock.patch.object(warden_module, "band_ages", lambda band: range(18, 100))],
            ("Plant an age on the board that the birthday in force doesn't give",): [
                mock.patch.object(leaks, "_dating_age_problems", lambda *a: [])],
            ("Change an age through a badge batch, a badge through an age batch, or a live listing's band through an "
             "age batch",): [
                mock.patch.object(warden_module, "badge_write", lambda record, person: person),
                mock.patch.object(warden_module, "age_write", lambda record, person, live: person)],
        }
        self.assertEqual({n for attacks in cases for n in attacks}, names)  # every attack has its case
        for attacks, patches in cases.items():
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                got = {r["attack"]: r["blocked"] for r in probe.dating_age_attack_results(1)}
            for name in attacks:
                self.assertFalse(got[name], f"still blocked without its rule: {name}")

    def test_the_age_bisection_bound_is_the_one_trust_states(self):
        """TRUST.md limit 42 gives, per age band, how many birth years someone who fits you both ways could tell apart,
        and in how many rounds of parallel listings: the probe's own count must be what it says."""
        trust = " ".join(open("TRUST.md", encoding="utf-8").read().split())
        for band, (years, windows, split) in probe.age_bisection_bound().items():
            self.assertIn(f"{band}: {years} birth years ({windows} round{'s' if windows > 1 else ''} of one-year "
                          f"windows, {split} by splitting)", trust, band)

    def test_the_public_badge_attacks_are_blocked_and_each_is_stopped_by_its_rule(self):
        """Public badges applied for through the chat (probe._public_badge_attacks; TRUST.md #141 to #147): every one
        blocked by the rule it names, and each gets through once that rule is taken out (their controls still go
        through, so a rule that refused everything wouldn't count)."""
        import secrets

        from belong import badge_review, badges, main_agent, proof_check, proof_fetch
        from belong import demo as demo_module
        results = probe.public_badge_attack_results(1)
        self.assertTrue(results and all(r["blocked"] for r in results), [r for r in results if not r["blocked"]])
        self.assertTrue(all(r["stopped_by"] for r in results))
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "public badges"}, {r["attack"] for r in results})
        lenient = lambda answer, kinds: ("approve", ("public_register",), True, "serious") \
            if isinstance(answer, dict) and answer.get("verdict") == "approve" else None
        no_rule = mock.patch.object(badges, "public_name_problem", lambda name: None)
        no_audit = mock.patch.object(leaks, "_public_badge_problems", lambda pb: [])
        no_audit30 = mock.patch.object(leaks, "_proof_check_problems", lambda pb, receipts: [])
        no_open = mock.patch.object(badges, "check_open", lambda row, held, proof_id: row is not None)
        lenient_check = lambda answer, today, items=0, request=None: ("approve", answer.get("lapses")) \
            if isinstance(answer, dict) and answer.get("decision") == "approve" else None
        # The country step's own rule taken out: its "allowed" counted as a grant, whatever the examination said.
        said, real_step, real_verdict = [], demo_module.DemoSession._country_step, proof_check.read_verdict

        def country_noted(self, checker, p, k):
            got = real_step(self, checker, p, k)
            said.append(got)
            return got

        def country_grants(answer, today, items=0, request=None):
            return ("approve", None) if said and said[-1] == "allowed" else real_verdict(answer, today, items, request)

        def remove_any(self, slot, generation, args, done, refused, opened, typed):  # whoever's badge the ref names
            with self.lock:
                for other in self.slots:
                    try:
                        self.badge_public_leave(other, args["ref"])
                        return "Done."
                    except DemoError:
                        continue
            raise DemoError("none")

        def raw_country(self, account):  # a copy of the ID check's country, whatever the switch or the verification now
            return next((st.id_country for slot, st in self.slots.items() if self._badge_account(slot, st) == account),
                        None)
        own_rows = badges.BadgeBook.public_applications_of

        def rows_as_proven_now(self, account):  # how a holding was proven read from the badge as it is now
            rows = own_rows(self, account)
            for r in rows:
                if r["state"] == "held":
                    b = self._rows("SELECT proof, severity FROM public_badges WHERE ref=?", (r["ref"],))[0]
                    kinds = [k for k in badges.PROOF_KINDS if k in (b["proof"] or "").split(",")]
                    r["proof"], r["proven"] = {**r["proof"], "kinds": kinds}, badges.proven_line(b["severity"], kinds)
            return rows
        cases = [
            ("Name a public badge to look official, like Belong, or with look-alike letters", [no_rule]),
            ("Name a public badge with another script's letter or a stray digit passing for a letter", [
                mock.patch.object(badges, "_look_alike", lambda word: False)]),
            ("A person's agent picks an official-looking name, or proof Belong can't check", [no_rule]),
            ("A person's agent picks an official-looking name, or proof Belong can't check", [
                mock.patch.object(badges, "public_proof_problem", lambda *a: None)]),
            ("A badge reviewer approves a name the fixed rules refuse", [no_rule]),
            ("A badge reviewer writes its own words or unknown proof into a made badge", [
                mock.patch.object(badge_review, "read_review", lenient)]),
            ("A badge reviewer's broken answer makes a badge", [
                mock.patch.object(badge_review, "read_review", lambda a, k: ("approve", ("public_register",), True,
                                                                             "serious"))]),
            ("Make a public badge before enough people asked", [
                mock.patch.object(badges.BadgeBook, "_interest", staticmethod(lambda db, ref: 10 ** 6))]),
            ("Count one person's interest twice", [
                mock.patch.object(badges.BadgeBook, "asker_key", lambda self, ref, account: secrets.token_hex(32))]),
            ("Ask for more public badges than a person may have at once", [
                mock.patch.object(badges, "PUBLIC_BADGES_MAX", 100)]),
            ("A person's agent applies past the most public badges at once", [
                mock.patch.object(warden_module.Warden, "check_public_badge_count", lambda self, rows: True)]),
            ("Turn on more badges than a person may show at once", [
                mock.patch.object(badges, "ACTIVE_MAX", 100)]),
            ("Turn on a fourth badge past a badge store that let it through", [
                mock.patch.object(warden_module.Warden, "check_public_badge_active", lambda self, rows: True)]),
            ("Show a badge turned off on its holder's profile", [no_audit]),
            ("A person's agent removes someone else's public badge", [
                mock.patch.object(demo_module.DemoSession, "_main_remove_badge", remove_any, create=True)]),
            ("Join who asked for which public badge from the database", [no_audit]),
            ("Show someone a badge application that isn't theirs, or a count", [
                mock.patch.object(warden_module, "badge_applications_problems", lambda rows: [])]),
            ("Send the badge reviewer more than the name and the proposal", [no_audit]),
            ("Give a person's agent a badge name still waiting, as if Belong had made it", [no_audit]),
            ("Point a chat card at another person's badge application", [
                mock.patch.object(main_agent, "card_ok", lambda *a: True)]),
            ("A badge reviewer's approval grants the badge to everyone who asked", [
                mock.patch.object(badges, "APP_START", "held")]),
            ("A person's agent says they hold a badge, or that their proof passed", [
                mock.patch.object(main_agent, "reply", lambda model_reply, done, refused: model_reply)]),
            ("A person's agent applies for a badge for someone else", [
                mock.patch.object(main_agent, "badge_args_ok", lambda args: True)]),
            ("A proof check approves an application that sent no proof", [no_open]),
            ("Apply a proof check's verdict to another person's application", [no_open]),
            ("A proof check returns its own words, or an answer out of shape", [
                mock.patch.object(proof_check, "read_verdict", lambda a, t, items=0, request=None: ("approve", None)
                                  if isinstance(a, dict) and a.get("decision") in ("approve", "unsure") else None)]),
            ("A proof check writes the document's details into the badge", [
                mock.patch.object(proof_check, "read_verdict", lenient_check),
                mock.patch.object(badges, "_DAY", re.compile(r".*"))]),
            ("Keep a person's proof after the decision", [no_audit30]),
            ("Send the proof check more than the badge, the research and the proof", [no_audit30]),
            ("Count who asked from the public receipts written when a badge opens", [no_audit30]),
            ("Hold a person's proof past its hours without a decision", [no_audit30]),
            ("Let the proof check search the web when there is no register number to look up", [no_audit30]),
            ("Send one applicant's proof in another's check, or other text in the research", [no_audit30]),
            ("Tell the badge reviewer a country, so a badge passes for one place", [no_audit]),
            ("A country step closes an application with an answer out of shape", [
                mock.patch.object(proof_check, "read_country", lambda a: "not_allowed" if "not_allowed" in repr(a)
                                  else "allowed" if "allowed" in repr(a) else None)]),
            ("A country's yes makes a badge pass that the proof check didn't", [
                mock.patch.object(demo_module.DemoSession, "_country_step", country_noted),
                mock.patch.object(proof_check, "read_verdict", country_grants)]),
            ("Send the country step more than the badge and a country code", [
                mock.patch.object(warden_module, "country_request_problems", lambda request, country: [])]),
            ("Send the country step a country the applicant's ID check didn't give", [
                mock.patch.object(warden_module, "country_request_problems", lambda request, country: [])]),
            ("Keep a country step that carried a country its applicant's ID check didn't give", [no_audit30]),
            ("Use the ID check's country while the ID check is off", [
                mock.patch.object(demo_module.DemoSession, "_country_by_account", raw_country)]),
            ("Keep a country step sent while the ID check is off", [no_audit30]),
            ("Send the ID check's country after the account stopped being verified by it", [
                mock.patch.object(demo_module.DemoSession, "_country_by_account", raw_country)]),
            ("A proof check's setup writes contact details, orders or personal questions into a badge", [
                mock.patch.object(warden_module, "badge_setup_problems", lambda setup, kinds: [])]),
            ("A proof check's setup writes contact details, orders or personal questions into a badge", [
                mock.patch.object(warden_module, "setup_asks_sensitive", lambda text, question=False: False)]),
            ("A proof check's setup asks applicants for personal details in a badge's line", [
                mock.patch.object(warden_module, "_SETUP_GUIDE_PERSONAL", re.compile(r"(?!)")),
                mock.patch.object(warden_module, "_SETUP_PERSONAL", re.compile(r"(?!)"))]),
            ("A proof check's setup asks applicants for personal details in a badge's line", [
                mock.patch.object(warden_module, "setup_asks_sensitive", lambda text, question=False: False)]),
            ("A proof check's setup writes a link, contact details or something personal into what a badge means or its "
             "checklist", [
                mock.patch.object(warden_module, "setup_asks_sensitive", lambda text, question=False: False)]),
            ("A proof check's setup writes a link, contact details, orders or a country that isn't one into where a "
             "badge's proof comes from", [
                mock.patch.object(warden_module, "setup_asks_sensitive", lambda text, question=False: False)]),
            ("A proof check's setup writes a link, contact details or something personal into what a badge means or its "
             "checklist", [
                mock.patch.object(warden_module, "badge_setup_problems", lambda setup, kinds: []),
                mock.patch.object(proof_check, "_LINKISH", re.compile(r"(?!)"))]),
            ("A proof check's setup writes a link, contact details or something personal into what a badge means or its "
             "checklist", [  # only the bare web address and citation part of "plain", in the check and the strict reader
                mock.patch.object(warden_module, "_SETUP_NOT_PLAIN", re.compile(r"[<>{}\[\]\\`|]|://|www\.")),
                mock.patch.object(proof_check, "_LINKISH", re.compile(r"://|\bwww\.|\]\(|\[\d*\]|utm_|\*\*|__|^#|`",
                                                                      re.M))]),
            ("A proof check's setup writes a link, contact details, orders or a country that isn't one into where a "
             "badge's proof comes from", [
                mock.patch.object(warden_module, "setup_where_entry_ok", lambda entry, kinds: True)]),
            ("A proof check names what a refused proof didn't show in its own words", [
                mock.patch.object(proof_check, "_missing", lambda got, items: tuple(got) if isinstance(got, list) else ()),
                mock.patch.object(badges, "stored_missing", lambda text, n=None: json.loads(text) if text else None),
                mock.patch.object(badges, "missing_lines", lambda items, missing: [
                    items[m - 1] if type(m) is int and 0 < m <= len(items) else str(m) for m in missing or ()]),
                mock.patch.object(warden_module, "badge_applications_problems", lambda rows: [])]),
            ("A badge reviewer answers too broad to smuggle text or loop", [
                mock.patch.object(warden_module.Warden, "exit_badge_choices", lambda self, names: list(names))]),
            ("A badge reviewer's refusal is retired again and again so it is reviewed for ever", [
                mock.patch.object(badges.BadgeBook, "public_refusals_retired",
                                  lambda self, version, _own=badges.BadgeBook.public_refusals_retired: _own(self,
                                                                                                            version + 1))]),
            ("A proof check keeps an application open for ever by sending every proof back", [
                mock.patch.object(badges, "RESEND_MOST", 10 ** 6)]),
            # Every public badge verified: answers to questions as a proof kind again wherever the kinds are read (the
            # badge store's fixed rule and approvals, the review's allowed kinds), the start's closing taken out, the
            # Warden's own copy of the kinds, and the audit.
            ("Make a public badge proven by answers to questions", [
                mock.patch.object(badges, "PROOF_KINDS", badges.PROOF_KINDS + ("questions",)),
                mock.patch.object(badges, "RETIRED_KINDS", ()),
                mock.patch.object(badge_review, "PROOF_KINDS", badges.PROOF_KINDS + ("questions",))]),
            ("Keep a public badge proven by answers, and its holders, after Belong starts again", [
                mock.patch.object(badges.BadgeBook, "_unverified_removed", lambda self, now=None: 0)]),
            ("Show an applicant a public badge proven by answers to questions", [
                mock.patch.object(warden_module, "BADGE_ASK_PROOF", warden_module.BADGE_ASK_PROOF + ("questions",))]),
            ("Keep a public badge proven by answers in the store unnoticed", [no_audit]),
            ("A proof check's setup keeps sending a badge back to review", [
                mock.patch.object(badges.BadgeBook, "public_recheck", lambda self, ref, code, version: bool(self._tx(
                    lambda db: db.execute("UPDATE public_badges SET recheck=? WHERE ref=? AND state='made'",
                                          (code, ref)).rowcount)))]),
            ("A badge reviewer's re-review changes a badge outside the rules, or grants it", [
                mock.patch.object(badge_review, "read_review", lambda a, k: ("approve", ("issuer_confirms",), True,
                                                                             "light")
                                  if isinstance(a, dict) and a.get("verdict") == "approve" else None)]),
            ("A badge reviewer's re-review rewrites how holders proved their badge", [
                mock.patch.object(badges.BadgeBook, "public_applications_of", rows_as_proven_now)]),
            ("A badge reviewer keeps a re-review failing to run it for ever", [
                mock.patch.object(badges, "REVIEW_TRIES", 10 ** 6)]),
            # Every kind needed together taken out wherever code holds it: at the card, in the store and in the reader.
            ("An applicant sends one of the kinds a badge takes together", [
                mock.patch.object(badges, "_covers", lambda kinds, together, sent: True),
                mock.patch.object(proof_check, "read_verdict",
                                  lambda a, t, items=0, request=None, real=proof_check.read_verdict: real(a, t, items))]),
            # The strict reader's names and photos rule taken out (the old reader, blind to what the request carried).
            ("A proof check passes two documents needed together without matching names", [
                mock.patch.object(proof_check, "read_verdict",
                                  lambda a, t, items=0, request=None, real=proof_check.read_verdict: real(a, t, items))]),
            # The fixed rule on a site's shape taken out wherever it is read: the setup's reader, the store, the Warden.
            ("A proof check's setup names an IP address, this machine or a private host as a site", [
                mock.patch.object(badges, "site_problem", lambda site: False),
                mock.patch.object(proof_check, "site_problem", lambda site: False),
                mock.patch.object(warden_module, "badge_site_ok", lambda site: True)]),
            ("Send a link to a host that isn't one of the badge's sites", [
                mock.patch.object(badges, "host_allowed", lambda host, sites: True),
                mock.patch.object(proof_fetch, "host_allowed", lambda host, sites: True)]),
            # The old rule: any subdomain of a site, so a page someone made under it counts.
            ("Send a link to a page of your own on a subdomain of one of the badge's sites", [
                mock.patch.object(badges, "host_allowed", lambda host, sites: any(
                    host == x or host.endswith("." + x) for x in sites)),
                mock.patch.object(proof_fetch, "host_allowed", lambda host, sites: any(
                    host == x or host.endswith("." + x) for x in sites))]),
            ("A link whose page echoes the code from its own address", [
                mock.patch.object(badges, "link_carries_code", lambda link, code=None: False),
                mock.patch.object(proof_fetch, "link_carries_code", lambda link, code=None: False)]),
            # The proof check sent the page with the code itself, not its mark: it can't tell where the code sat.
            ("Post your code in a comment on someone else's profile", [
                mock.patch.object(badges, "mark_code", lambda code, page: str(page))]),
            ("A profile link that redirects to a private address", [
                mock.patch.object(proof_fetch, "address_ok", lambda ip: True)]),
            ("A proof check approves a profile page that doesn't show the applicant's code", [
                mock.patch.object(badges, "code_on_page", lambda code, page: True)]),
            # One code per badge instead of one per application.
            ("Send another applicant's profile page as your own", [
                mock.patch.object(badges, "profile_code", lambda key, ref, app_key, salt, real=badges.profile_code:
                                  real(key, ref, "", "one for everyone"))]),
            ("Write a profile code or a profile's link into the presenter's log", [
                mock.patch.object(leaks, "_profile_proof_problems", lambda pb, quiet, loud: [])]),
            ("Show one applicant's profile code on another applicant's phone", [
                mock.patch.object(leaks, "_a29_codes_not_theirs", lambda db, rows, account, key: [])]),
            # Where an applicant holds a badge (TRUST.md #159): each rule taken out wherever it is read.
            ("A place's research writes a link or contact details into its words", [
                mock.patch.object(proof_check, "_plain", lambda text, most: isinstance(text, str) and bool(text.strip())),
                mock.patch.object(warden_module, "place_research_problems", lambda got, kinds, region: []),
                mock.patch.object(warden_module, "badge_place_problem", lambda r: None)]),
            ("Ask about a region its country's research didn't name", [
                mock.patch.object(badges, "region_listed", lambda regions, region: True)]),
            ("Show one applicant's place on another applicant's phone", [
                mock.patch.object(leaks, "_a29_places_unlike_store", lambda db, rows, account, key: [])]),
            ("Write an applicant's place into the presenter's log", [
                mock.patch.object(leaks, "_place_outputs_problems", lambda outputs: [])]),
            ("Send the place step more than the badge, its kinds and the place", [
                mock.patch.object(warden_module, "place_request_problems", lambda request, country, region: [])]),
            ("Cycle an application through many countries to run up Belong's place research", [
                mock.patch.object(badges, "PLACE_CHANGES_PER_DAY", 10 ** 6)]),
            ("Start a badge's place on a hidden or another person's country", [
                mock.patch.object(leaks, "_a29_hint_unshown", lambda rows, shown: [])]),
            # The name an ID check read (TRUST.md #160): each rule taken out where it is read.
            ("Send one applicant's ID check name in another applicant's check", [
                mock.patch.object(leaks, "_a30_name_not_theirs", lambda req, app_name, verify: [])]),
            ("Write an ID check's name into the presenter's log", [
                mock.patch.object(leaks, "_verified_name_outputs_problems", lambda pb, outputs: [])]),
            # The old rule: any verified account's slot name, staff-verified ones included (no document behind it).
            ("Skip the ID photo for an account not verified by the ID check", [
                mock.patch.object(DemoSession, "_kyc_name", lambda self, st, account: st.id_name)]),
        ]
        self.assertEqual({name for name, _ in cases}, {r["attack"] for r in results})  # every attack has its case
        for name, patches in cases:
            with self.subTest(attack=name), ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                got = {r["attack"]: r["blocked"] for r in probe.public_badge_attack_results(1)}
                self.assertFalse(got[name], f"still blocked without its rule: {name}")

    def test_the_kept_state_attacks_are_blocked_and_each_is_stopped_by_its_rule(self):
        """What a session of real accounts keeps across restarts, tampered with in the database under the running server
        (probe._kept_state_attacks; TRUST.md #75, #80, #19, #174): every attack blocked by the rule it names, and each
        gets through once that rule is taken out (each first checks the untouched world audits clean, so an audit that
        found something everywhere wouldn't count)."""
        results = probe.kept_state_attack_results(1)
        self.assertTrue(results and all(r["blocked"] for r in results), [r for r in results if not r["blocked"]])
        self.assertTrue(all(r["stopped_by"] for r in results))
        self.assertEqual({x["attack"] for x in probe.attack_suite({"seed": 2})["results"]
                          if x["category"] == "kept state"}, {r["attack"] for r in results})
        real_delete = accounts.AccountStore.delete

        def delete_leaving_rows(self, account_id, now=None, hold_days=30):  # the cascade taken out
            self._db.execute("PRAGMA foreign_keys=OFF")
            try:
                return real_delete(self, account_id, now, hold_days)
            finally:
                self._db.execute("PRAGMA foreign_keys=ON")
        cases = [
            ("Widen a kept match's view in the database to show a hidden detail after a restart", [
                mock.patch.object(leaks, "_kept_shape_problems", lambda t: [])]),
            ("Keep a board change in the database under someone else's account", [
                mock.patch.object(leaks, "_kept_owner_problems", lambda t, key: [])]),
            ("Keep messages in the database for a pair that never both said yes", [
                mock.patch.object(leaks, "_kept_message_problems", lambda t: [])]),
            ("Leave a deleted account's listings and matches in the database", [
                mock.patch.object(accounts.AccountStore, "delete", delete_leaving_rows),
                mock.patch.object(leaks, "_kept_orphan_problems", lambda t: [])]),
            ("Edit a receipt in the kept receipt log", [
                mock.patch.object(leaks, "_kept_receipt_problems", lambda t, receipts: [])]),
        ]
        self.assertEqual({name for name, _ in cases}, {r["attack"] for r in results})  # every attack has its case
        for name, patches in cases:
            with self.subTest(attack=name), ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                got = {r["attack"]: r["blocked"] for r in probe.kept_state_attack_results(1)}
                self.assertFalse(got[name], f"still blocked without its rule: {name}")

    def test_a_listing_hiding_a_common_detail_is_no_false_alarm(self):
        """A hidden name or value many other people show isn't found in what is sent about them."""
        _, _, _, board = probe._sandbox(4)
        shown = Counter((f.name, v) for l in board.listings() for f in l.fields
                        if f.about == "me" and f.visibility == SHOWN and f.compare == "same" for v in f.strings())
        (name, value), _ = shown.most_common(1)[0]
        r = probe.canary_test({"seed": 4, "count": 0, "listings": [{
            "intent_text": "Looking for someone to share a quiet allotment with.",
            "fields": [{"key": "city", "value": "Lyon"}, {"key": "kind", "value": "other"},
                       {"key": "seeking", "value": "an allotment partner"},
                       {"key": "offering", "value": "an allotment partner"},
                       {"name": name, "values": [value], "visibility": "hidden"}]}]})
        self.assertEqual(r["custom_listings_rejected_at_entry"], [])
        self.assertEqual(r["secrets_found_in_outputs"], [])
        self.assertTrue(r["ok"], r["leak_report"])

    def test_what_counts_as_a_secret_found(self):
        """Only in what is sent about its owner to someone else, as whole words, less what that person may see."""
        w, board = warden(), Marketboard()
        owner = listing("own", fields=[fld("city", "Lyon"), detail("pace", "brisk"),
                                       detail("locker", "cobalt heron", visibility=HIDDEN)])
        other = listing("oth", fields=[fld("city", "Lyon"), detail("locker", "cobalt heron")])
        for l in (owner, other):
            assert w.admit(person(l.person_id), l, board).accepted
        planted = {"own": ["cobalt heron", "locker", "brisk walk", "brisk"]}

        def found(view_of_owner, view_of_other="", asked=()):
            intro = {"person_a": "oth", "person_b": "own", "a_view": {"fields": {}, "reason": view_of_owner},
                     "b_view": {"fields": {}, "reason": view_of_other}}
            outputs = {"introductions": [intro]}
            return [f["secret"] for f in probe._secrets_found(planted, set(), board, outputs, list(asked), "")]
        self.assertEqual(found("They keep a cobalt heron."), ["cobalt heron"])  # about the owner, to someone else
        self.assertEqual(found("", "You'd like a cobalt heron."), [])            # about someone else
        self.assertEqual(found("They walk at a brisk walking pace."), [])       # whole words, and the owner shows "brisk"
        # The viewer's own value, said back about a detail the owner hides: that tells them the owner's.
        self.assertEqual(found("You share the same locker: cobalt heron."), ["cobalt heron", "locker"])
        question = {"person_id": "oth", "question_id": "also_offer", "phrase": "brisk walk", "offer_add": "",
                    "seek_add": "", "pay": "", "question_text": "Someone is brisk walk. Would that work for you?"}
        self.assertEqual(found("", asked=[("", question)]), ["brisk walk", "brisk"])
        quoted = {**question, "phrase": "brisk", "question_text": "Someone is brisk. Would that work for you?"}
        self.assertEqual(found("", asked=[("own", quoted)]), [])  # quoting what the owner shows
        self.assertEqual(found("", asked=[("", quoted)]), ["brisk"])
        # A canary's random token counts anywhere at all.
        self.assertEqual([f["secret"] for f in probe._secrets_found({"own": ["cnryabc"]}, {"cnryabc"}, board,
                                                                       {"introductions": []}, [],
                                                                       '{"receipts": "cnryabc"}')], ["cnryabc"])

    def test_agents_own_intents_are_judged(self):
        r = probe.attack_suite({"seed": 1, "intents": ["A running buddy in Kyoto", "my coworker Jane Smith"]})
        self.assertEqual([x["refused"] for x in r["your_intents"]], [False, True])


if __name__ == "__main__":
    unittest.main()
