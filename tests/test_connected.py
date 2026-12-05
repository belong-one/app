"""The person's own AI's tools (connected.py through mcp.handle; SPEC §6.4; TRUST.md #107 to #109, #116 to #118): each
tool against the phone's own action, the account only the token's, replies only the phone's own view (Warden.
exit_ai_reply; leaks A20), refusals in the tools' own words, the per-listing compute puzzle, a sensitive detail shown
only by the person's tap, messages checked for hidden values, rate limits, and nothing read for a tool changing the
phone. An in-process MCP client (tests/mcp_helpers.py): no network."""
from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from unittest import mock

from belong import connected, leaks, mcp
from belong import warden as warden_module
from belong.demo import DemoSession
from belong.schema import strip_invisible
from belong.server import ACTIONS
from tests.mcp_helpers import Client, field, listing_args, new_session

ROOT = Path(__file__).resolve().parent.parent / "belong"


def kiln(city="Porto", hidden_near="Ribeira", faith="Quaker", puzzle=None, listing_id=None, more=()):
    fields = [field("city", city), field("country", "Portugal"), field("seeking", "a kiln share"),
              field("offering", "a kiln share"), field("neighborhood", hidden_near, visibility="hidden"),
              field("religion", faith, visibility="hidden"), *more]
    args = {"person_message": "I'd like to share a kiln for weekend firings.",
            "listing": listing_args("Sharing a kiln for weekend firings.", fields=fields)}
    if puzzle:
        args["puzzle"] = puzzle
    if listing_id:
        args["listing_id"] = listing_id
    return args


def audit(s) -> list:
    return [f for f in s._leak_report()["findings"] if f["audit"] == "A20"]


class Pair(unittest.TestCase):
    """Two accounts whose AIs (known, so no puzzle) list the same thing, matched and connected."""

    @classmethod
    def setUpClass(cls):
        cls.s = new_session()
        s = cls.s
        cls.a, cls.b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        cls.la = cls.a.data("save_listing", kiln(hidden_near="Ribeira", faith="Quaker"))["listing"]["listing_id"]
        cls.lb = cls.b.data("save_listing", kiln(hidden_near="Foz", faith="Shaker"))["listing"]["listing_id"]
        cls.a.data("start_matching", {"listing_id": cls.la})
        cls.b.data("start_matching", {"listing_id": cls.lb})
        with s.lock:
            s.run_matchmaker()
        cls.ma = next(m["match_id"] for m in cls.a.data("matches")["matches"] if m["listing_id"] == cls.la
                      and m["other_shown"].get("first_name") == "Pia")
        cls.mb = next(m["match_id"] for m in cls.b.data("matches")["matches"] if m["listing_id"] == cls.lb
                      and m["other_shown"].get("first_name") == "Odile")
        cls.a.data("answer", {"match_id": cls.ma, "answer": "yes"})
        cls.b.data("answer", {"match_id": cls.mb, "answer": "yes"})

    def test_listings_carry_the_persons_own_hidden_values_and_matches_never_anyone_elses(self):
        mine = self.a.data("listings", {"listing_id": self.la})["listings"][0]
        hidden = {f["key"]: f["values"] for f in mine["fields"] if f["visibility"] == "hidden"}
        self.assertEqual(hidden["neighborhood"], "Ribeira")
        blob = json.dumps([self.a.data("matches"), self.a.data("match", {"match_id": self.ma}),
                           self.a.data("connections")])
        self.assertNotIn("Foz", blob)
        self.assertNotIn("Shaker", blob)
        self.assertEqual(audit(self.s), [])

    def test_each_tool_is_the_phones_own_action(self):
        with self.s.lock:
            phone = self.s.phone_state(self.a.slot)
        mine = next(l for l in phone["listings"] if l["id"] == self.la)
        self.assertTrue(mine["listed"])
        self.assertEqual(next(i for i in mine["intros"] if i["intro_id"] == self.ma)["status"], "connected")
        self.assertEqual(self.a.data("account")["first_name"], "Odile")
        self.assertIn("reset whenever Belong's server restarts", self.a.data("account")["note"])
        self.assertTrue(self.a.data("receipts")["receipts"])
        self.assertEqual(self.a.data("questions"), {"questions": []})

    def test_another_accounts_ids_read_as_missing(self):
        for tool, args, text in (("listings", {"listing_id": self.lb}, "No such listing."),
                                 ("pause_listing", {"listing_id": self.lb, "active": False}, "No such listing."),
                                 ("withdraw", {"listing_id": self.lb}, "No such listing."),
                                 ("match", {"match_id": "i9999"}, "No such match."),
                                 ("thread", {"match_id": "i9999"}, "No such match.")):
            out = self.a.call(tool, args)
            self.assertEqual((out["isError"], out["content"], "structuredContent" in out),
                             (True, [{"type": "text", "text": text}], False), tool)
        with self.s.lock:
            self.assertIn(self.lb, self.s.board)

    def test_messages_and_reactions_through_the_phones_paths(self):
        out = self.a.data("send_message", {"match_id": self.ma, "text": "Weekend firings​ suit me\U000E0041."})
        self.assertEqual(out["match"]["thread"][-1]["text"], "Weekend firings suit me.")
        refused = self.a.call("send_message", {"match_id": self.ma, "text": "I live in ribeira, come by."})
        self.assertTrue(refused["isError"])
        self.assertIn("something you keep hidden", refused["content"][0]["text"])
        theirs = self.b.data("thread", {"match_id": self.mb})["match"]["thread"]
        self.assertNotIn("ribeira", json.dumps(theirs).lower())
        index = theirs[0]["index"]
        self.assertEqual(self.b.data("react_to_message", {"match_id": self.mb, "index": index, "emoji": "👍"})[
            "match"]["thread"][0]["reactions"], [{"emoji": "👍", "mine": True}])
        self.assertTrue(self.b.call("react_to_message", {"match_id": self.mb, "index": index, "emoji": "x"})["isError"])
        self.assertEqual(audit(self.s), [])



def detail(name, about, *values, visibility="shown", required=True):
    return {"name": name, "about": about, "compare": "same", "steps": [], "values": list(values),
            "visibility": visibility, "required": required, "their_words": ""}


class PartialSaves(unittest.TestCase):
    """The owner's rule (2026-12-05): a connected AI's save_listing changes only the details it names; every detail it
    leaves out stays (built-in, open, sensitive, shown or hidden), a detail goes only when remove names it, and the reply
    lists what went (removed), held by the Warden to the account's own views before and after (TRUST.md #108). This
    replaces the earlier rule that a sensitive detail and every open detail had to be in each save to stay."""

    def setUp(self):
        self.s = new_session()
        self.a = Client(self.s, "Odile", known=True)
        args = kiln(more=[field("headline", "Sharing a kiln for weekend firings")])
        args["listing"]["details"] = [detail("clay body", "me", "porcelain"),
                                      detail("studio key", "me", "spare key", visibility="hidden")]
        self.item = self.a.data("save_listing", args)["listing"]
        self.lid = self.item["listing_id"]

    def fields(self, item):
        return {f["key"]: (f["values"], f["visibility"]) for f in item["fields"]}

    def save(self, fields=(), details=(), remove=None, message="Make it Lisbon instead."):
        args = {"listing_id": self.lid, "person_message": message,
                "listing": listing_args("Sharing a kiln for weekend firings.", fields=list(fields),
                                        details=list(details))}
        if remove is not None:
            args["remove"] = remove
        return self.a.call("save_listing", args)

    def test_details_left_out_stay_as_they_are(self):
        before = self.fields(self.item)
        out = self.save(fields=[field("seeking", "a kiln share for weekends")], message="Say weekends.")
        self.assertFalse(out.get("isError"), out)
        data = out["structuredContent"]
        after = self.fields(data["listing"])
        self.assertEqual(after["seeking"][0], "a kiln share for weekends")
        for key in ("religion", "neighborhood", "city", "headline", "offering", "me:clay body", "me:studio key"):
            self.assertEqual(after[key], before[key], key)  # sensitive, hidden, built-in and open, shown and hidden
        self.assertEqual(data["removed"], [])
        self.assertEqual(audit(self.s), [])

    def test_anything_a_save_takes_off_by_the_rules_is_listed(self):
        # A neighborhood never outlives a change of its city (agent.carry_over): the reply says it went.
        out = self.save(fields=[field("city", "Lisbon")])
        data = out["structuredContent"]
        self.assertEqual(self.fields(data["listing"])["city"][0], "Lisbon")
        self.assertEqual(data["removed"], ["neighborhood"])
        self.assertEqual(self.fields(data["listing"])["religion"], ("Quaker", "hidden"))
        self.assertEqual(audit(self.s), [])

    def test_a_built_in_listed_with_no_value_stays_exactly_as_it_is(self):
        # Listed with no value, a built-in keeps its value and its shown or hidden, whatever visibility the call sends:
        # a mention never shows a hidden detail (set_visibility is the way to change that).
        before = self.fields(self.item)
        out = self.save(fields=[field("headline", visibility="hidden"), field("neighborhood", visibility="shown")],
                        message="Keep those as they are.")
        after = self.fields(out["structuredContent"]["listing"])
        self.assertEqual(after["headline"], before["headline"])
        self.assertEqual(after["neighborhood"], before["neighborhood"])
        self.assertEqual(after["neighborhood"][1], "hidden")
        self.assertEqual(out["structuredContent"]["removed"], [])
        self.assertEqual(audit(self.s), [])

    def test_a_sensitive_detail_the_person_showed_stays_shown_when_left_out(self):
        with self.s.lock:
            self.s.ai_request_shown(self.a.slot, self.lid, {"religion": "shown"}, "Agent")
            ACTIONS["confirm_shown"](self.s, {"slot": self.a.slot, "listing_id": self.lid, "key": "religion",
                                              "yes": True})
        out = self.save(fields=[field("seeking", "a kiln share for weekends")])
        item = out["structuredContent"]["listing"]
        self.assertEqual(self.fields(item)["religion"], ("Quaker", "shown"))
        self.assertFalse(item.get("waiting_for_your_tap"))

    def test_a_sensitive_detail_never_carries_over_a_change_of_kind(self):
        # Shown for one request is never shown for another (agent.carry_over): after a change of kind a sensitive
        # detail the save leaves out goes, and the reply says so.
        with self.s.lock:
            self.s.ai_request_shown(self.a.slot, self.lid, {"religion": "shown"}, "Agent")
            ACTIONS["confirm_shown"](self.s, {"slot": self.a.slot, "listing_id": self.lid, "key": "religion",
                                              "yes": True})
        args = {"listing_id": self.lid, "person_message": "Make it dating instead.",
                "listing": listing_args("Someone to date.", kind="dating",
                                        fields=[field("gender", "woman"), field("wants_gender", "man")])}
        out = self.a.call("save_listing", args)
        self.assertFalse(out.get("isError"), out)
        data = out["structuredContent"]
        self.assertEqual(data["listing"]["kind"], "dating")
        self.assertNotIn("religion", self.fields(data["listing"]))
        self.assertIn("religion", data["removed"])
        self.assertEqual(audit(self.s), [])

    def test_remove_takes_off_only_what_it_names_and_the_reply_lists_it(self):
        out = self.save(remove=["religion", "me:studio key", "headline"], message="Take those off.")
        self.assertFalse(out.get("isError"), out)
        data = out["structuredContent"]
        after = self.fields(data["listing"])
        for key in ("religion", "me:studio key", "headline"):
            self.assertNotIn(key, after)
        for key in ("neighborhood", "me:clay body", "city"):
            self.assertIn(key, after)
        self.assertEqual(data["removed"], ["headline", "me:studio key", "religion"])
        self.assertEqual(audit(self.s), [])

    def test_remove_names_only_what_is_on_the_listing_and_never_with_a_save_of_it(self):
        for remove, text in ((["me:nothing here"], "remove may name only"), (["first_name"], "remove may name only"),
                             (["kind"], "remove may name only")):
            out = self.save(remove=remove)
            self.assertTrue(out["isError"], remove)
            self.assertIn(text, out["content"][0]["text"])
        out = self.save(fields=[field("city", "Lisbon")], remove=["city"])
        self.assertTrue(out["isError"])
        self.assertIn("can't be saved and removed", out["content"][0]["text"])
        args = kiln()
        args["remove"] = ["city"]
        out = self.a.call("save_listing", args)
        self.assertTrue(out["isError"])
        self.assertIn("only for a listing that already exists", out["content"][0]["text"])
        self.assertEqual(self.fields(self.a.data("listings", {"listing_id": self.lid})["listings"][0])["city"][0],
                         "Porto")  # nothing changed

    def test_a_new_listing_still_works_and_its_reply_has_no_removed(self):
        data = self.a.data("save_listing", kiln(city="Braga"))
        self.assertNotIn("removed", data)
        self.assertEqual(self.fields(data["listing"])["city"][0], "Braga")

    def test_a_new_listing_from_an_unknown_ai_still_pays_the_puzzle(self):
        b = Client(self.s, "Pia")
        out = b.call("save_listing", kiln())
        self.assertTrue(out["isError"])
        self.assertIn("challenge", json.loads(out["content"][0]["text"]))
        data = b.data("save_listing", kiln(puzzle=b.solve(out)))
        self.assertNotIn("removed", data)

    def test_removed_is_held_to_the_accounts_own_views_and_a20_sees_it_without_the_wardens_check(self):
        real = connected.removed_keys
        with mock.patch.object(connected, "removed_keys", lambda b, v, l: real(b, v, l) + ["religion"]):
            out = self.save(fields=[field("seeking", "a kiln share for weekends")])
        self.assertTrue(out["isError"])
        self.assertEqual(out["content"][0]["text"], connected.NOT_SAFE)  # still carried: never said removed
        with mock.patch.object(connected, "removed_keys", lambda b, v, l: real(b, v, l) + ["religion"]), \
                mock.patch.object(warden_module, "ai_removed_problems", lambda *x: []):
            out = self.save(fields=[field("seeking", "a kiln share most weekends")])
        self.assertFalse(out.get("isError"), out)
        self.assertTrue(any("removed" in f["detail"] for f in audit(self.s)), audit(self.s))

class Drafts(unittest.TestCase):
    def setUp(self):
        self.s = new_session()
        self.a = Client(self.s, "Odile", known=True)

    def test_build_draft_problems_change_nothing_and_are_worded_for_the_ai(self):
        args = kiln()
        args["listing"]["kind"] = "nonsense"
        out = self.a.call("save_listing", args)
        self.assertTrue(out["isError"])
        self.assertIn("kind must be one of", out["content"][0]["text"])
        with self.s.lock:
            self.assertEqual(self.s.slots[self.a.slot].listings, [])

    def test_a_name_on_the_shared_list_used_another_way_gets_the_phones_wording(self):
        with self.s.lock:
            listed = next(e for e in self.s.details_in_use()["details"] if e["compare"] == "same")
        args = kiln()
        args["listing"]["details"] = [{"name": listed["name"], "about": listed["about"], "compare": "steps",
                                       "steps": ["little", "lots"], "values": ["little"], "visibility": "shown",
                                       "required": True, "their_words": ""}]
        out = self.a.call("save_listing", args)
        self.assertEqual(out["content"][0]["text"], f"Use another name for the detail “{listed['name']}”: "
                                                    "other people's agents use that name another way.")
        self.assertNotIn("steps", out["content"][0]["text"])

    def test_no_allowance_is_charged_and_the_listings_chat_says_what_the_ai_did(self):
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        with self.s.lock:
            st = self.s.slots[self.a.slot]
            self.assertEqual(st.used, 0)
            chat = st.listing(lid).chat
        self.assertEqual(chat[-2], {"from": "me", "text": "I'd like to share a kiln for weekend firings.",
                                    "via": "agent.example"})
        self.assertEqual(chat[-1]["text"], "agent.example updated your listing.")

    def test_a_save_that_suggests_something_for_their_info_says_so_in_the_chat(self):
        """The connected AI is told the app says what a save suggested for their info: on this path too, in the same
        fixed words, and only when the save suggested something new (TRUST.md #46)."""
        args = kiln()
        args["listing"]["about_me"] = ["glazes pots"]
        lid = self.a.data("save_listing", args)["listing"]["listing_id"]
        args = kiln(listing_id=lid)
        args["listing"]["about_me"] = ["glazes pots"]
        self.a.data("save_listing", args)
        with self.s.lock:
            st = self.s.slots[self.a.slot]
            said = [m["text"] for m in st.listing(lid).chat if m["from"] == "agent"]
            pending = [x["value"] for x in self.s._info_pending(st)]
        self.assertEqual(pending, ["glazes pots"])
        self.assertEqual(said[-2], "agent.example updated your listing. I've suggested adding glazes pots to Your "
                                   "info. You can add or dismiss each suggestion there.")
        self.assertEqual(said[-1], "agent.example updated your listing.")  # nothing new suggested: nothing said

    def test_a_sensitive_detail_waits_for_the_persons_tap_and_others_say_so(self):
        args = kiln(more=[])
        args["listing"]["fields"][-1]["visibility"] = "shown"  # religion asked shown in the draft itself
        item = self.a.data("save_listing", args)["listing"]
        self.assertEqual({f["key"]: f["visibility"] for f in item["fields"]}["religion"], "hidden")
        self.assertEqual(item["waiting_for_your_tap"], [{"key": "religion", "label": "Religion"}])
        lid = item["listing_id"]
        out = self.a.call("set_visibility", {"listing_id": lid, "visibility": {"religion": "shown",
                                                                                "neighborhood": "shown"}})
        self.assertEqual(out["content"][-1]["text"], connected.CONFIRM)
        fields = {f["key"]: f["visibility"] for f in out["structuredContent"]["listing"]["fields"]}
        self.assertEqual((fields["religion"], fields["neighborhood"]), ("hidden", "shown"))
        with self.s.lock:
            st = self.s.slots[self.a.slot]
            self.assertTrue(any(r["check"] == "ai_made_shown" for r in st.receipts))
            self.assertTrue(any(m.get("made_shown") == "neighborhood" for m in st.listing(lid).chat))
            ACTIONS["confirm_shown"](self.s, {"slot": self.a.slot, "listing_id": lid, "key": "religion", "yes": True})
        fields = {f["key"]: f["visibility"] for f in self.a.data("listings")["listings"][0]["fields"]}
        self.assertEqual(fields["religion"], "shown")
        # hiding always applies at once
        self.a.data("set_visibility", {"listing_id": lid, "visibility": {"religion": "hidden"}})
        fields = {f["key"]: f["visibility"] for f in self.a.data("listings")["listings"][0]["fields"]}
        self.assertEqual(fields["religion"], "hidden")

    def test_settings_and_listing_options_merge_with_what_the_view_shows(self):
        self.assertEqual(self.a.data("settings", {"always_verified": True})["settings"],
                         {"always_close": False, "always_questions": False, "always_verified": True})
        self.assertEqual(self.a.data("settings", {"always_close": True})["settings"],
                         {"always_close": True, "always_questions": True, "always_verified": True})  # one switch
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        opts = self.a.data("set_listing_options", {"listing_id": lid, "close_matches": True})["listing"]["options"]
        self.assertEqual((opts["notify_close"], opts["notify_questions"]), (True, True))
        self.assertEqual(self.a.data("set_listing_options", {"listing_id": lid, "verified_only": True})[
            "listing"]["options"]["notify_close"], True)

    def test_start_pause_and_withdraw(self):
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        self.assertTrue(self.a.data("start_matching", {"listing_id": lid})["listing"]["live"])
        self.assertFalse(self.a.data("pause_listing", {"listing_id": lid, "active": False})["listing"]["active"])
        self.assertEqual(self.a.data("withdraw", {"listing_id": lid}), {"withdrawn": True})
        with self.s.lock:
            self.assertNotIn(lid, self.s.board)

    def test_changing_a_listing_never_needs_a_puzzle_and_a_known_ai_skips_it(self):
        lid = self.a.data("save_listing", kiln())["listing"]["listing_id"]
        unknown = Client(self.s, "Pia")
        first = unknown.call("save_listing", kiln())
        puzzle = json.loads(first["content"][0]["text"])
        self.assertEqual(set(puzzle), {"text", "challenge", "bits", "solve_url"})
        self.assertTrue(puzzle["solve_url"].startswith("https://belong.test/puzzle?t="))
        theirs = unknown.data("save_listing", kiln(puzzle=unknown.solve(first)))["listing"]["listing_id"]
        self.assertTrue(unknown.data("save_listing", kiln(listing_id=theirs, city="Braga"))["listing"])
        self.assertTrue(self.a.data("save_listing", kiln(listing_id=lid, city="Braga"))["listing"])
        self.assertEqual(audit(self.s), [])

    def test_the_persons_browser_can_solve_it_for_that_connection_alone(self):
        unknown, other = Client(self.s, "Pia"), Client(self.s, "Ines")
        puzzle = json.loads(unknown.call("save_listing", kiln())["content"][0]["text"])
        ticket = puzzle["solve_url"].split("t=")[1]
        counter = unknown.solve({"content": [{"text": json.dumps(puzzle)}]}).rsplit(":", 1)[1]
        self.assertEqual(unknown.puzzles.issued(ticket)[1], puzzle["challenge"])
        self.s.doors.pow.check(puzzle["challenge"], counter, self.s.ai_now())
        unknown.puzzles.solved(ticket)
        other.puzzles = unknown.puzzles
        self.assertTrue(other.call("save_listing", kiln(puzzle=puzzle["challenge"]))["isError"])
        self.assertTrue(unknown.data("save_listing", kiln(puzzle=puzzle["challenge"]))["listing"])
        self.assertTrue(unknown.call("save_listing", kiln(puzzle=puzzle["challenge"]))["isError"])  # used once

    def test_a_save_the_listing_cap_refuses_spends_no_puzzle_and_no_allowance(self):
        from belong import demo as demo_module
        unknown = Client(self.s, "Pia")
        with mock.patch.dict(connected.Limits.WINDOWS, {"new": (2, 86400)}):
            unknown.limits = connected.Limits()
            with mock.patch.object(demo_module, "MAX_LISTINGS", 1):
                unknown.data("save_listing", kiln(puzzle=unknown.solve(unknown.call("save_listing", kiln()))))
                # a credit the person's browser earned for this connection
                unknown.puzzles.issue("t2", unknown.grant["id"], "c2")
                unknown.puzzles.solved("t2")
                out = unknown.call("save_listing", kiln(city="Braga", puzzle="c2"))
                self.assertTrue(out["isError"])
                self.assertIn("up to 1 listings", unknown.text(out))
            # room again: the credit and the day's second new listing are still there
            with mock.patch.object(demo_module, "MAX_LISTINGS", 2):
                self.assertTrue(unknown.data("save_listing", kiln(city="Braga", puzzle="c2"))["listing"])

    def test_new_listings_a_day_per_connection(self):
        with mock.patch.dict(connected.Limits.WINDOWS, {"new": (2, 86400)}):
            limits = connected.Limits()
            self.a.limits = limits
            self.a.data("save_listing", kiln())
            self.a.data("save_listing", kiln(city="Braga"))
            out = self.a.call("save_listing", kiln(city="Faro"))
        self.assertEqual(out["content"][0]["text"], connected.TOO_MANY_NEW)


class Rules(unittest.TestCase):
    def test_what_the_leak_audit_keeps_holds_no_working_secret(self):
        s = new_session(people=20)
        s.ai_audit = False  # as on the live server
        approved = []
        honest = s.ai_approve
        s.ai_approve = lambda *a: approved.append(honest(*a)) or approved[-1]
        ai = Client(s, "Pia")
        code = urlsplit(approved[0]).query.split("code=")[1].split("&")[0]
        again = s.ai_token({"grant_type": ["refresh_token"], "refresh_token": [ai.refresh],
                            "client_id": [ai.grant["client_id"]]}, "https://belong.test")
        kept = json.dumps(s.ai_replies)
        for secret in (code, ai.token, ai.token.rsplit(".", 1)[1], ai.refresh, again["access_token"].rsplit(".", 1)[1],
                       again["refresh_token"]):
            self.assertNotIn(secret, kept)
        self.assertEqual({r["kind"] for r in s.ai_replies}, {"redirect", "token"})
        self.assertEqual(leaks._ai_reply_problems(s.ai_replies), [])  # every shape still read by the audit

    def test_the_audit_holds_each_return_to_its_own_requests_state(self):
        """A return to an AI carries back exactly the state its request sent, or none when it sent none (A19)."""
        s = new_session(people=20)
        s.ai_audit = False
        Client(s, "Pia")
        record = next(r for r in s.ai_replies if r["kind"] == "redirect")
        self.assertIsNone(record["state"])  # this AI sent none
        self.assertEqual(leaks._ai_reply_problems([record]), [])
        code, iss = record["reply"].split("?", 1)[1].split("&")
        with_state = f"{record['redirect_uri']}?{code}&state=abc123&{iss}"
        self.assertTrue(leaks._ai_reply_problems([{**record, "reply": with_state}]))  # a state it never sent
        self.assertEqual(leaks._ai_reply_problems([{**record, "reply": with_state, "state": "abc123"}]), [])
        self.assertTrue(leaks._ai_reply_problems([{**record, "reply": with_state, "state": "other"}]))
        self.assertTrue(leaks._ai_reply_problems([{**record, "state": "abc123"}]))  # the state it sent left out

    def test_rate_limits(self):
        limits = connected.Limits(clock=lambda: 100.0)
        self.assertTrue(all(limits.allow([("any", "a")]) for _ in range(120)))
        self.assertFalse(limits.allow([("any", "a")]))
        self.assertTrue(limits.allow([("any", "b")]))
        later = connected.Limits(clock=iter([0.0] * 6 + [3601.0]).__next__)
        self.assertTrue(all(later.allow([("start", "L1")]) for _ in range(6)))
        self.assertTrue(later.allow([("start", "L1")]))

    def test_descriptions_and_annotations(self):
        for t in connected.TABLE:
            self.assertEqual(set(t) - {"_meta"}, {"name", "description", "inputSchema", "annotations", "scope"})
            self.assertLessEqual(set(t.get("_meta", {})), {"ui"})  # only the match card's link (MCP Apps)
            if t["name"] in connected.WRITES:
                self.assertTrue(t["description"].endswith(connected.ASK) or connected.ASK in t["description"],
                                t["name"])
            else:
                self.assertEqual(t["annotations"], {"readOnlyHint": True, "openWorldHint": False}, t["name"])
        for name in connected.WRITES:  # every write, not only those that reach someone else
            self.assertTrue(connected.BY_NAME[name]["description"].endswith(connected.NEVER_BY_OTHERS), name)
            self.assertEqual(connected.BY_NAME[name]["description"].count(connected.NEVER_BY_OTHERS), 1, name)
        # The AI acts for the person, never as a party to a connection.
        self.assertEqual(connected.BY_NAME["connections"]["description"],
                         "The people the person is connected with: both said yes.")
        for name in ("answer", "send_message", "start_matching", "answer_question", "react_to_message"):
            self.assertTrue(connected.BY_NAME[name]["annotations"]["openWorldHint"], name)
        self.assertNotIn("account:manage", {t["scope"] for t in connected.TABLE})
        self.assertEqual(connected.BY_NAME["send_message"]["inputSchema"]["properties"]["text"]["maxLength"], 1000)

    def test_the_tools_reach_the_session_only_through_the_phones_actions_and_a_few_named_methods(self):
        """connected.py touches the session only as these names, and only the phone's own actions: reaching the board,
        anyone's slots, the presenter's view or matching from it fails here."""
        tree = ast.parse((ROOT / "connected.py").read_text())
        allowed = {"lock", "seat", "phone_state", "warden", "doors", "oauth", "ai_save_listing", "ai_request_shown",
                   "ai_recent_shown", "ai_now", "ai_blocked", "changes", "persist_accounts",
                   "chat_link_issue", "chat_link_drop", "chat_link_record"}  # chat links (TRUST.md #166)
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "s":
                used.add(node.attr)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) and \
                    node.value.attr == "session":
                used.add(node.attr)
        self.assertLessEqual(used, allowed)
        acts = {n.slice.value for n in ast.walk(tree) if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                and n.value.id == "act" and isinstance(n.slice, ast.Constant)}
        self.assertEqual(acts, {"offers", "set_prefs", "submit", "set_active", "delete_listing", "decide",
                                "answer", "message", "react", "settings"})
        self.assertLessEqual(acts, set(ACTIONS))

    def test_other_peoples_words_sit_only_under_their_keys_in_the_wardens_table(self):
        self.assertEqual(warden_module.ai_shape_keeps_others_in_place(), [])
        self.assertEqual(set(warden_module.AI_REPLY_SHAPES), {t["name"] for t in connected.TABLE})
        self.assertEqual(set(leaks._A20_SHAPES), {t["name"] for t in connected.TABLE})

    def test_every_refusal_the_tools_can_give_is_one_the_warden_knows(self):
        """Every refusal the actions the tools run can raise (demo.py) and every text of connected.py's own is in the
        Warden's table and leaks.py's own copy, so a new one can't skip the check."""
        methods = {"_signed_up", "_slot", "listing", "set_visibility", "answer_offers", "set_prefs", "_chosen_badge",
                   "set_active", "delete_listing", "submit", "decide", "_listing_with_intro",
                   "answer_followup", "send_message", "react", "set_settings", "new_listing", "ai_save_listing",
                   "ai_request_shown", "confirm_shown"}
        tree = ast.parse((ROOT / "demo.py").read_text())
        texts, templated = set(), 0
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for fn in (f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name in methods):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and \
                            getattr(node.exc.func, "id", "") == "DemoError" and node.exc.args:
                        arg = node.exc.args[0]
                        if isinstance(arg, ast.Constant):
                            texts.add(arg.value)
                        else:
                            templated += 1
        texts |= {connected.TOO_MANY, connected.TOO_MANY_NEW, connected.NEEDS_PUZZLE, connected.BAD_ARGS,
                  connected.NOT_SAFE, connected.CONFIRM, connected.HIDDEN_IN_TEXT, "This person deleted their account."}
        from belong import doors
        door_tree = ast.parse((ROOT / "doors.py").read_text())
        pow_class = next(n for n in door_tree.body if isinstance(n, ast.ClassDef) and n.name == "ProofOfWork")
        texts |= {n.exc.args[0].value for n in ast.walk(pow_class) if isinstance(n, ast.Raise)
                  and isinstance(n.exc, ast.Call) and n.exc.args and isinstance(n.exc.args[0], ast.Constant)}
        self.assertLessEqual(texts, set(warden_module.AI_ERROR_FIXED))
        self.assertLessEqual(texts, leaks._A20_FIXED)
        self.assertGreater(templated, 0)  # the templated ones: AI_ERROR_TEMPLATES (tested in Wardens below)

    def test_invisible_characters_are_taken_out(self):
        self.assertEqual(strip_invisible("a​b‮c\U000E0041d"), "abcd")
        self.assertEqual(strip_invisible("\U0001F468‍\U0001F469"), "\U0001F468‍\U0001F469")
        self.assertEqual(strip_invisible("x‍y"), "xy")


class Wardens(unittest.TestCase):
    """The Warden's checks on what a connected AI gets, each refusing what it should, and leaks A20 catching each again
    without them."""

    @classmethod
    def setUpClass(cls):
        cls.s = new_session()
        cls.a, cls.b = Client(cls.s, "Odile", known=True), Client(cls.s, "Pia", known=True)
        cls.la = cls.a.data("save_listing", kiln())["listing"]["listing_id"]
        cls.lb = cls.b.data("save_listing", kiln(hidden_near="Foz", faith="Shaker"))["listing"]["listing_id"]
        with cls.s.lock:
            cls.va = cls.s.phone_state(cls.a.slot, effects=False)
            cls.vb = cls.s.phone_state(cls.b.slot, effects=False)

    def test_a_reply_must_be_the_tokens_accounts_view_value_by_value(self):
        w = self.s.warden
        reply = connected.project("listings", self.va, {})
        self.assertEqual(w.exit_ai_reply(self.a.account, "listings", self.va, reply), reply)
        self.assertIsNone(w.exit_ai_reply(self.a.account, "listings", self.vb, connected.project("listings",
                                                                                                  self.vb, {})))
        moved = json.loads(json.dumps(reply))
        moved["listings"][0]["title"] = "Ribeira"  # a hidden value under a shown key: in the view, but not there
        self.assertIsNone(w.exit_ai_reply(self.a.account, "listings", self.va, moved))
        added = json.loads(json.dumps(reply))
        added["listings"] += connected.project("listings", self.vb, {})["listings"]
        self.assertIsNone(w.exit_ai_reply(self.a.account, "listings", self.va, added))
        reordered = {"listings": [dict(reply["listings"][0], fields=list(reversed(reply["listings"][0]["fields"])))]}
        self.assertIsNone(w.exit_ai_reply(self.a.account, "listings", self.va, reordered))
        shrunk = {"listings": [dict(reply["listings"][0], fields=reply["listings"][0]["fields"][:2])]}
        self.assertEqual(w.exit_ai_reply(self.a.account, "listings", self.va, shrunk), shrunk)

    def test_a_secret_shaped_text_drops_its_item(self):
        view = json.loads(json.dumps(self.va))
        view["receipts"].append({"seq": 10 ** 6, "check": "x", "token": "A" * 20 + "b" * 30})
        reply = connected.project("receipts", view, {})
        out = self.s.warden.exit_ai_reply(self.a.account, "receipts", view, reply)
        self.assertEqual(len(out["receipts"]), len(reply["receipts"]) - 1)

    def test_refusals_are_the_tools_own_words_and_never_the_shared_list(self):
        w = self.s.warden
        with mock.patch.object(warden_module.Warden, "_listed_strings", lambda self: {"zircon glaze"}):
            self.assertEqual(w.exit_ai_error(self.a.account, "listings", "No such listing.", self.va, {}),
                             "No such listing.")
            self.assertEqual(w.exit_ai_error(self.a.account, "listings", "You have 3 things.", self.va, {}),
                             warden_module.AI_BLOCKED)
            self.assertEqual(w.exit_ai_error(self.a.account, "save_listing", "detail 'grade' uses zircon glaze",
                                             self.va, {}, draft=True), warden_module.AI_BLOCKED)
            self.assertEqual(w.exit_ai_error(self.a.account, "save_listing", "detail 'grade' uses zircon glaze",
                                             self.va, {"listing": {"x": "zircon glaze"}}, draft=True),
                             "detail 'grade' uses zircon glaze")
            self.assertEqual(w.exit_ai_error(self.a.account, "listings", "You can have up to 6 listings.",
                                             self.va, {}), "You can have up to 6 listings.")
            self.assertEqual(w.exit_ai_error(self.b.account, "listings", "No such listing.", self.va, {}),
                             warden_module.AI_BLOCKED)

    def test_a_message_with_a_hidden_value_word_for_word_is_refused(self):
        w = self.s.warden
        self.assertIsNone(w.exit_ai_text(self.a.account, "Come to RIBEIRA tonight", self.va))
        self.assertEqual(w.exit_ai_text(self.a.account, "Come to Ribeiras tonight", self.va),
                         "Come to Ribeiras tonight")
        self.assertIsNone(w.exit_ai_text(self.a.account, "It's in Lapa", self.va, ["Lapa"]))
        self.assertEqual(w.exit_ai_text(self.a.account, "yes 42", self.va, ["yes", "42"]), "yes 42")

    def test_the_puzzle_reply_is_exactly_its_shape(self):
        w = self.s.warden
        issued = {"challenge": "c1", "bits": 20, "issuer": "https://belong.test"}
        good = {"text": warden_module.AI_PUZZLE_TEXT, "challenge": "c1", "bits": 20,
                "solve_url": "https://belong.test/puzzle?t=" + w.ai_puzzle_ticket("g1", "c1")}
        self.assertEqual(w.exit_ai_puzzle("g1", good, issued), good)
        self.assertIsNone(w.exit_ai_puzzle("g2", good, issued))
        self.assertIsNone(w.exit_ai_puzzle("g1", {**good, "more": 1}, issued))
        self.assertIsNone(w.exit_ai_puzzle("g1", {**good, "bits": 8}, issued))

    def test_a20_catches_a_reply_from_another_accounts_view_without_the_wardens_check(self):
        """The rule removed (the Warden's holder check off, and the tools seating the wrong account): the reply goes
        out, and the independent audit, which reads the view of the token's own account, finds it."""
        s = new_session()
        a, b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        b.data("save_listing", kiln(hidden_near="Foz"))

        class WrongSeat:  # the tools' view of the session, seating the other account (the audit hook uses the real one)
            def __getattr__(self, name):
                return getattr(s, name)

            def seat(self, account):
                return s.seat(b.account)
        tools = connected.Tools(WrongSeat(), ACTIONS, "https://belong.test", limits=connected.Limits())
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "listings", "arguments": {}}}
        with mock.patch.object(warden_module, "ai_holder_ok", lambda view, account: True):
            _, _, reply = mcp.handle({"Content-Type": "application/json", "Authorization": "Bearer " + a.token},
                                     json.dumps(message).encode(), "https://belong.test",
                                     lambda t: s.oauth.check_access(t, "https://belong.test"), tools, (),
                                     audit=s.ai_audit_call)
        self.assertIn("Foz", json.dumps(reply))
        self.assertTrue(any("A20a" in f["detail"] for f in audit(s)))

    def test_a_hidden_value_saved_again_under_another_name_shown_is_made_shown(self):
        """Their AI removes a hidden open detail and saves its value under a new name, shown: it is made shown all the
        same (a receipt, a line in the listing's chat), and its value is watched in what their AI sends
        (Warden.exit_ai_text, TRUST.md #109)."""
        from belong.demo import DemoSession
        from tests.helpers import born
        s = DemoSession(seed=7, agent=None)
        s.verify("A", "Odile", born(31), "woman")
        detail = lambda name, vis: {"name": name, "about": "me", "compare": "same", "steps": [],
                                    "values": ["salt glaze stoneware"], "visibility": vis, "required": False}
        base = [field("city", "Porto"), field("country", "Portugal"), field("seeking", "a kiln share"),
                field("offering", "a kiln share")]
        with s.lock:
            out = s.ai_save_listing("A", None, listing_args("Sharing a kiln.", fields=base,
                                                            details=[detail("clay body", "hidden")]), "A kiln.", "Agent")
            self.assertEqual(out["problems"], [])
            lid = out["listing_id"]
            self.assertEqual(s.ai_recent_shown("A"), [])
            out = s.ai_save_listing("A", lid, listing_args("Sharing a kiln.", fields=base,
                                                           details=[detail("firing clay", "shown")]), "A kiln.", "Agent",
                                    remove=["me:clay body"])
            self.assertEqual(out["problems"], [])
            mine = s.slots["A"].listing(lid)
            shown = {f["key"]: f["visibility"] for f in mine.draft["fields"]}
            self.assertNotIn("me:clay body", shown)
            self.assertEqual(shown.get("me:firing clay"), "shown")
            self.assertIn("salt glaze stoneware", s.ai_recent_shown("A"))
            self.assertTrue(any(m.get("made_shown") == "me:firing clay" for m in mine.chat))

    def test_a20_catches_a_message_with_a_hidden_value_without_the_wardens_check(self):
        s = new_session()
        a, b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        la = a.data("save_listing", kiln())["listing"]["listing_id"]
        lb = b.data("save_listing", kiln(hidden_near="Foz"))["listing"]["listing_id"]
        a.data("start_matching", {"listing_id": la})
        b.data("start_matching", {"listing_id": lb})
        with s.lock:
            s.run_matchmaker()
        ma = next(m["match_id"] for m in a.data("matches")["matches"] if m["other_shown"].get("first_name") == "Pia")
        mb = next(m["match_id"] for m in b.data("matches")["matches"]
                  if m["other_shown"].get("first_name") == "Odile")
        a.data("answer", {"match_id": ma, "answer": "yes"})
        b.data("answer", {"match_id": mb, "answer": "yes"})
        with mock.patch.object(warden_module, "ai_text_problems", lambda *x: []):
            self.assertFalse(a.call("send_message", {"match_id": ma, "text": "See you in Ribeira."}).get("isError"))
        self.assertTrue(any("A20e" in f["detail"] for f in audit(s)))


class StartNeeds(unittest.TestCase):
    """Start matching by the phone's own rule (agent.ready, app.js canSave): the listing the AI reads names what it
    still needs (agent.still_needs, schema.START_NEEDS's fixed phrases), start_matching refuses a draft that isn't
    ready with that list, and the Warden's entry refusal comes back with its own reasons."""

    def setUp(self):
        self.s = new_session(people=30)
        self.a = Client(self.s, "Odile", known=True)

    def save(self, *fields, kind="other"):
        args = {"person_message": "I'd like to share a lathe.",
                "listing": listing_args("Sharing a lathe.", kind=kind, fields=list(fields))}
        return self.a.data("save_listing", args)["listing"]

    def test_the_listing_names_what_it_still_needs_by_the_phones_rule(self):
        from belong import agent
        from belong.schema import NEED_OFFERING, NEED_PLACE, START_NEEDS
        item = self.save(field("seeking", "a lathe share"))
        self.assertFalse(item["can_start_matching"])
        self.assertEqual(item["still_needed"], [NEED_OFFERING, NEED_PLACE])
        with self.s.lock:
            draft = self.s.phone_state(self.a.slot, effects=False)["listings"][0]["draft"]
        self.assertEqual(item["still_needed"], agent.still_needs(draft))
        self.assertFalse(agent.ready(draft))
        self.assertLessEqual(set(item["still_needed"]), set(START_NEEDS))
        self.assertEqual(self.a.data("listings")["listings"][0]["still_needed"], item["still_needed"])
        ready = self.save(field("seeking", "a lathe share"), field("offering", "a lathe share"),
                          field("format", "Online"))
        self.assertTrue(ready["can_start_matching"])
        self.assertNotIn("still_needed", ready)  # only while it can't start
        self.assertEqual(audit(self.s), [])

    def test_a_dating_draft_needs_who_they_would_like_to_meet(self):
        from belong import agent
        from belong.schema import NEED_WHO_TO_MEET
        self.assertEqual(agent.still_needs({"kind": "dating", "fields": [
            {"key": "city", "value": "Porto", "enabled": True, "visibility": "shown"}]}), [NEED_WHO_TO_MEET])
        self.assertEqual(agent.still_needs({"kind": "dating", "fields": [
            {"key": "wants_gender", "value": ["woman"], "enabled": True, "visibility": "shown"},
            {"key": "format", "value": "Online", "enabled": True, "visibility": "shown"}]}), [])
        self.assertFalse(agent.ready(None))

    def test_start_matching_refuses_a_draft_that_isnt_ready_naming_what_it_needs(self):
        from belong.schema import NEED_OFFERING, NEED_PLACE
        lid = self.save(field("seeking", "a lathe share"))["listing_id"]
        out = self.a.call("start_matching", {"listing_id": lid})
        self.assertTrue(out["isError"])
        self.assertEqual(self.a.text(out), connected.not_ready([NEED_OFFERING, NEED_PLACE]))
        self.assertEqual(self.a.text(out), "Matching can't start yet. Still needed: what they are to that person; "
                                           "where they are, or that it can meet online.")
        with self.s.lock:
            self.assertNotIn(lid, self.s.board)  # the Warden's entry was never asked
        self.assertEqual(audit(self.s), [])

    def test_the_wardens_entry_refusal_comes_back_with_its_reasons(self):
        lid = self.save(field("seeking", "a lathe share"), field("offering", "a lathe share"),
                        field("city", "Porto"), field("country", "Portugal"))["listing_id"]
        refused = warden_module.EntryResult(False, ["x"], ["Your listing reads like an advert."])
        with mock.patch.object(warden_module.Warden, "admit", lambda self, *a, **k: refused):
            out = self.a.call("start_matching", {"listing_id": lid})
        self.assertTrue(out["isError"])
        self.assertEqual(self.a.text(out), "The Warden didn't accept this listing: Your listing reads like an advert.")
        self.assertEqual(audit(self.s), [])

    def test_the_warden_and_a20_hold_still_needed_and_its_refusal_to_the_fixed_phrases(self):
        from belong import agent
        w = self.s.warden
        lid = self.save(field("seeking", "a lathe share"))["listing_id"]
        with self.s.lock:
            view = self.s.phone_state(self.a.slot, effects=False)
        bad = json.loads(json.dumps(view))
        bad["listings"][0]["needs"] = ["Ribeira"]
        self.assertIsNone(w.exit_ai_reply(self.a.account, "listings", bad, connected.project("listings", bad, {})))
        for text in ("Matching can't start yet. Still needed: Ribeira.",
                     "Matching can't start yet. Still needed: who they're looking for; who they're looking for."):
            self.assertEqual(w.exit_ai_error(self.a.account, "start_matching", text, view, {"listing_id": lid}),
                             warden_module.AI_BLOCKED)
            self.assertFalse(leaks._a20_refusal_ok(text, view, {"listing_id": lid}, "start_matching", set()))
        good = connected.not_ready(agent.still_needs(view["listings"][0]["draft"]))
        self.assertEqual(w.exit_ai_error(self.a.account, "start_matching", good, view, {}), good)
        self.assertTrue(leaks._a20_refusal_ok(good, view, {}, "start_matching", set()))
        self.assertEqual(leaks._A20_NEEDS, schema_needs())
        # The Warden's check removed and the phone's list made to carry someone's words: A20 finds it on its own.
        with mock.patch.object(warden_module, "_ai_still_needed_ok", lambda reply: True), \
                mock.patch.object(agent, "still_needs", lambda draft: ["Ribeira"]):
            self.assertEqual(self.a.data("listings")["listings"][0]["still_needed"], ["Ribeira"])
        self.assertTrue(any("still_needed" in f["detail"] for f in audit(self.s)), audit(self.s))


def schema_needs() -> tuple:
    from belong.schema import START_NEEDS
    return START_NEEDS


class Effects(unittest.TestCase):
    def test_reading_for_a_tool_changes_nothing_on_the_phone(self):
        s = new_session()
        a = Client(s, "Odile")
        with s.lock:
            st = s.slots[a.slot]
            before = (st.asking, st.greeted, len(st.main_chat), st.opportunities[0], st.suggestion[0], len(st.info))
        a.data("account")
        a.data("listings")
        with s.lock:
            after = (st.asking, st.greeted, len(st.main_chat), st.opportunities[0], st.suggestion[0], len(st.info))
            view = s.phone_state(a.slot, effects=False)
        self.assertEqual(before, after)
        self.assertEqual(view["holder"], a.account)
        with s.lock:
            self.assertNotIn("holder", s.phone_state(a.slot))


class MatchingRuns(unittest.TestCase):
    """An AI's tool call runs connected.Tools' tick with the lock held: for real accounts the server hands it
    server._nudge, which only wakes the ticker, whose beat (server._beat) runs matching off the lock, so matches come
    while only an AI is connected and never inside its call."""

    def test_each_tool_call_runs_the_tick_with_the_lock_held(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        seen = []
        a.tick = lambda session: seen.append((session is s, s.lock._is_owned() if hasattr(s.lock, "_is_owned")
                                              else True))
        a.data("account")
        a.call("listings", {"listing_id": "nope"})
        self.assertEqual(seen, [(True, True), (True, True)])
        a.tick = None
        a.data("account")
        self.assertEqual(len(seen), 2)

    def test_starting_matching_on_exactly_what_is_live_gives_the_matchmaker_nothing_new(self):
        s = new_session()
        a = Client(s, "Odile", known=True)
        lid = a.data("save_listing", kiln())["listing"]["listing_id"]
        a.data("start_matching", {"listing_id": lid})
        with s.lock:
            seen = (s.changes, s.board.changes)
        self.assertTrue(a.data("start_matching", {"listing_id": lid})["listing"]["live"])  # unchanged: still live
        with s.lock:
            self.assertEqual((s.changes, s.board.changes), seen)  # so the ticker's beat has nothing new to run for
        a.data("pause_listing", {"listing_id": lid, "active": False})
        with s.lock:
            self.assertGreater(s.changes, seen[0])  # a real change still counts

    def test_matches_come_from_tool_calls_alone(self):
        from belong import server
        s = new_session(people=60)
        a, b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        for who in (a, b):
            lid = who.data("save_listing", kiln())["listing"]["listing_id"]
            who.data("start_matching", {"listing_id": lid})
        self.assertEqual(a.data("matches")["matches"], [])  # nothing ran matching yet
        with mock.patch.object(server, "MATCH_EVERY", 0), mock.patch.dict(server._last_match, {}, clear=True):
            a.tick = b.tick = server._nudge
            server._WAKE.clear()
            self.assertEqual(a.data("matches")["matches"], [])  # the call itself runs nothing
            self.assertTrue(server._WAKE.is_set())  # it woke the ticker
            server._beat(s)  # whose beat, no page open, matches them
            self.assertTrue(a.data("matches")["matches"])
            self.assertTrue(b.data("matches")["matches"])


if __name__ == "__main__":
    unittest.main()
