"""The web app's own listing profile and match cards (belong/web/app.js; SPEC §2 "The web app", §4 shown and hidden
fields, open details), proving on the web app the promises tests/test_demo.py once proved on the retired phone page:
what Start matching and a change send is what the person last chose (TRUST.md #34), what they'd like in the other
person is always shown, a match card names each open detail and keeps their wishes apart, a reissue with no reason
shows none (TRUST.md #12), a dating listing with no one wanted isn't saved (TRUST.md #33), and a new listing gets its
profile once, after the status line, for good (CLAUDE.md, Design). Run with node on the web app's stand-in browser
(tests/webapp_dom.js), fed real views from GET /me/phone's exit check. No network."""
from __future__ import annotations

import copy
import json
import re
import unittest

from belong import agent, probe
from belong.schema import HIDDEN, SHOWN, split_key
from tests.helpers import Node, web_text
from tests.test_webapp_page import _Page, app_view, world

# Every helper matchFacts reads, from app.js.
MATCH_FACTS = ("const val", "const andList", "const orList", "const cap", "const GENDER_LABELS", "const genderText",
               "const shownText", "const spanOf", "const agesText", "function wantsText", "const UNDERSTOOD",
               "const detailParts", "const isDetail", "const detailValues", "function matchFacts")
DASHBOARD = 'if (env.el("chat-main")) { env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10); }'


class OpenDetailsOnTheWebApp(Node, unittest.TestCase):
    """app.js (run with node): open details, read from their key as the server reads it, on a match card."""

    def test_the_key_is_read_as_the_server_reads_it(self):
        keys = ["me:skill", "them:skill level", "both:tempo", "city", "nobody:x", "me:", "wants_age"]
        out = self.run_js(("const detailParts",), f"console.log(JSON.stringify({json.dumps(keys)}.map(detailParts)));")
        for key, parts in zip(keys, out):
            about, name = split_key(key)
            self.assertEqual(parts, {"about": about, "name": name} if about else None, key)

    def test_a_match_card_names_each_open_detail_and_keeps_their_wishes_apart(self):
        fields = {"first_name": "Lea", "city": "Lyon", "me:skill": {"values": ["middle"], "compare": "steps", "steps": ["low", "middle"], "required": True},
                  "them:skill": {"values": ["low", "middle"], "compare": "steps", "steps": ["low", "middle"], "required": False},
                  "both:tempo": {"values": ["slow", "medium"], "compare": "same", "steps": [], "required": True}}
        out = self.run_js(MATCH_FACTS, f"console.log(JSON.stringify(matchFacts({json.dumps(fields)}, false)));")
        self.assertEqual([f["text"] for f in out["facts"]], ["Lyon", "Skill: middle", "Tempo: slow or medium"])
        self.assertEqual([f["text"] for f in out["wishes"]], ["Skill: low or middle (ideally)"])

    def test_a_match_card_lists_three_choices_as_a_sentence_does(self):
        """A list of choices reads "a, b or c", by the one helper (orList); what's about them reads as a list."""
        fields = {"them:tempo": {"values": ["slow", "medium", "quick"], "compare": "steps", "steps": ["slow", "medium", "quick"],
                                 "required": True},
                  "both:venue": {"values": ["hall", "yard", "roof"], "compare": "same", "steps": [], "required": True},
                  "me:tools": {"values": ["saw", "drill"], "compare": "same", "steps": [], "required": True}}
        out = self.run_js(MATCH_FACTS, f"console.log(JSON.stringify([matchFacts({json.dumps(fields)}, false), orList(['a']),"
                                       f" orList(['a', 'b']), wantsText(['woman', 'nonbinary'], null)]));")
        self.assertEqual([f["text"] for f in out[0]["wishes"]], ["Tempo: slow, medium or quick"])
        self.assertEqual([f["text"] for f in out[0]["facts"]], ["Venue: hall, yard or roof", "Tools: saw, drill"])
        self.assertEqual(out[1:], ["a", "a or b", "Female or Other"])

    def test_one_helper_for_or_lists(self):
        """The web app and the match card read about:name by the same rule, and neither joins a list with " or " by
        hand."""
        helper = lambda page: re.search(r"^const detailParts = .*$", web_text(page), flags=re.M).group(0)
        self.assertEqual(helper("match-card.html"), helper("app.js"))
        for page in ("app.js", "match-card.html"):
            self.assertNotIn('join(" or ")', web_text(page), page)


class TheProfileOnTheWebApp(_Page, unittest.TestCase):
    """app.js on the dashboard, fed a real account's view: what its profile and match cards draw and send."""

    OPENING = DASHBOARD

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])
        cls.lid = cls.lids["Ada"]

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    def mine(self, view):
        return next(l for l in view["listings"] if l["id"] == self.lid)

    def test_only_details_about_you_can_be_hidden(self):
        """The editor offers shown or hidden only for what's about the person: what they'd like in the other person
        and what the request needs them both to share are always shown (schema refuses either hidden)."""
        view = copy.deepcopy(self.ada)
        self.mine(view)["draft"]["fields"] += [agent.detail_row(about, "pitch", "same", (), ["low"], SHOWN, True)
                                               for about in ("me", "them", "both")]
        out = self.run_page(f"""
  env.click("row-{self.lid}"); await env.advance(50);
  for (const about of ["me", "them", "both"]) {{
    env.click("w-{self.lid}-" + about + ":pitch"); await env.advance(10);
    const h = env.app(), i = h.indexOf('class="fact-edit"');
    out[about] = h.slice(i, h.indexOf("edit-done", i));
    env.click("edit-cancel"); await env.advance(10);
  }}""", view)
        self.assertIn('id="vis-hidden"', out["me"])
        for about in ("them", "both"):
            self.assertNotIn('id="vis-hidden"', out[about], about)
            self.assertIn("Always shown", out[about])

    def test_an_introduction_without_a_reason_shows_none(self):
        """A reissue the Warden had to reduce has no reason (warden._reduced_views): the card shows no empty line, and
        one with a reason shows it, escaped (TRUST.md #12)."""
        seen = []
        for reason in ("", "You're both in Bergen."):
            view = copy.deepcopy(self.ada)
            intro = self.mine(view)["intros"][0]
            intro["view"]["reason"] = reason
            seen.append(self.run_page("out.html = env.app();", view)["html"])
        self.assertIn("Bea", seen[0])
        self.assertNotIn('class="reason"', seen[0])
        self.assertIn('<p class="reason">You&#39;re both in Bergen.</p>', seen[1])
        self.assertNotIn("holders-only", seen[1])  # not first issued through holders only: no such line (TRUST.md #97)

    def test_start_matching_sends_each_details_own_choice(self):
        """Start matching sends the view's own draft: each detail with the shown or hidden its person last chose,
        hidden ones hidden, nothing rebuilt on the page (TRUST.md #34)."""
        view = copy.deepcopy(self.ada)
        mine = self.mine(view)
        mine["listed"], mine["active"] = False, False
        fields = mine["draft"]["fields"]
        out = self.run_page(f"""
  env.click("row-{self.lid}"); await env.advance(50);
  env.click("start-{self.lid}"); await env.advance(50);
  out.sent = env.calls.filter(c => c.url === "/me/do/submit").map(c => c.body);""", view)
        self.assertEqual(len(out["sent"]), 1)
        sent = {f["key"]: f for f in out["sent"][0]["listing"]["fields"]}
        expected = {f["key"]: f for f in fields if f.get("enabled") and f.get("value") not in (None, "", [])}
        self.assertEqual(set(sent), set(expected))
        for key, f in expected.items():
            self.assertEqual((sent[key]["value"], sent[key]["visibility"]), (f["value"], f["visibility"]), key)
        self.assertEqual(sent["neighborhood"]["visibility"], HIDDEN)
        self.assertEqual(sent["neighborhood"]["value"], self.canary["Ada"])

    def test_a_change_is_held_with_its_shown_or_hidden_and_saves_on_the_newer_copy(self):
        """A change made on the profile is held with its shown or hidden, drawn on the newest copy Belong sends, and
        Save sends both together on that copy: a shown the person (or another window) has since changed can't come
        back with it (TRUST.md #34). A hide goes onto the draft the moment it's made, too."""
        view = copy.deepcopy(self.ada)
        newer = copy.deepcopy(view)
        for f in self.mine(newer)["draft"]["fields"]:
            if f["key"] == "country":  # hidden meanwhile in another window
                f["visibility"] = HIDDEN
        out = self.run_page(f"""
  env.onAct = () => ({{}});
  env.click("row-{self.lid}"); await env.advance(50);
  env.click("w-{self.lid}-city"); await env.advance(10);
  env.type("edit-input", "Oslo"); env.click("vis-hidden"); await env.advance(10);
  env.click("edit-done"); await env.advance(50);
  env.view = () => ({{ phone: {json.dumps(newer)}, version: "v2" }}); env.fire("focus"); await env.advance(6000);
  env.click("save-{self.lid}"); await env.advance(50);
  out.sent = env.calls.filter(c => ["/me/do/visibility", "/me/do/save_draft", "/me/do/save_profile", "/me/do/submit"].includes(c.url)).map(c => [c.url, c.body]);""", view)
        # The hide goes onto the draft at once (nothing else that reads it ever has it shown); the value waits for Save,
        # which carries the hide again.
        self.assertEqual([u for u, _ in out["sent"]], ["/me/do/visibility", "/me/do/save_profile"])
        self.assertEqual((out["sent"][0][1]["visibility"], out["sent"][0][1]["confirmed"]), ({"city": HIDDEN}, []))
        body = out["sent"][1][1]
        self.assertEqual((body["visibility"], body["confirmed"]), ({"city": HIDDEN}, []))
        saved = {f["key"]: f for f in body["draft"]["fields"]}
        self.assertEqual((saved["city"]["value"], saved["city"]["visibility"]), ("Oslo", HIDDEN))
        self.assertEqual(saved["country"]["visibility"], HIDDEN)  # never the older shown
        self.assertEqual(saved["neighborhood"]["visibility"], HIDDEN)
        base = {f["key"]: f for f in body["draft"]["base"]["fields"]}
        self.assertEqual((base["city"]["value"], base["country"]["visibility"]), ("Bergen", HIDDEN))  # the newer copy

    def test_a_dating_draft_with_no_one_wanted_cant_start_matching(self):
        """The phone won't save a dating listing with no known gender wanted (TRUST.md #33): Start matching stays
        off until the person says who."""
        view = copy.deepcopy(self.ada)
        mine = self.mine(view)
        mine["listed"], mine["active"] = False, False
        mine["draft"]["kind"] = "dating"
        mine["draft"]["fields"] = [f for f in mine["draft"]["fields"] if f["key"] not in ("wants_gender", "seeking", "offering")]
        mine["wants"] = {}
        out = self.run_page(f"""
  env.click("row-{self.lid}"); await env.advance(50);
  const h = env.app(), i = h.indexOf('id="start-{self.lid}"');
  out.button = i < 0 ? "" : h.slice(h.lastIndexOf("<button", i), h.indexOf("</button>", i));""", view)
        self.assertIn("Start matching", out["button"])
        self.assertIn("disabled", out["button"])


class ANewListingOnTheWebApp(_Page, unittest.TestCase):
    """app.js on the dashboard: a new listing is drafted in the agent's chat with no profile; the first time Belong
    says it has one (has_profile), the status line "Putting your profile together" (role="status") shows for at least
    1.5 s and until the page's saves and the agent's turn have finished, then the profile is there, and from then on
    for good, on any page and after a reload, even once its draft stops being ready; never a profile for a listing
    Belong says has none. With reduced motion, no pulse (CLAUDE.md, Design)."""

    OPENING = DASHBOARD

    @classmethod
    def setUpClass(cls):
        s = probe._real_world(12)
        try:
            slot = probe._real_account(s, "Cleo")
            s.slots[slot].greeted = False
            cls.before = app_view(s, slot)
            cls.lid = lid = s.new_listing(slot)
            s.slots[slot].listing(lid).chat.append({"from": "main", "text": "x"})
            s.slots[slot].main_chat.append({"from": "agent", "text": "Started.", "listings": [lid]})
            cls.drafting = app_view(s, slot)
            s.submit(slot, {"intent_text": "Looking for a rowing partner in Bergen.", "exactness": 0.6,
                            "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                                       {"first_name": "Cleo", "country": "Norway", "city": "Bergen",
                                        "seeking": "a rowing partner", "offering": "a rowing partner"}.items()]}, lid)
            cls.ready = app_view(s, slot)
        finally:
            s.store.close()
        mine = lambda v: next(l for l in v["listings"] if l["id"] == lid)
        assert not mine(cls.drafting)["has_profile"] and mine(cls.ready)["has_profile"]
        # Its agent still at work on it (a save on its way): the status line waits for it.
        cls.busy = copy.deepcopy(cls.ready)
        mine(cls.busy)["agent_busy"] = True
        # Once shown, a redraft that dropped the place: not ready any more, but Belong keeps that it had its profile.
        cls.unready = copy.deepcopy(cls.ready)
        m = mine(cls.unready)
        m["listed"], m["active"], m["ready"] = False, False, False
        m["draft"]["fields"] = [f for f in m["draft"]["fields"] if f["key"] not in ("city", "country")]
        # A reset elsewhere: the same id, a listing Belong says has no profile.
        cls.reset = copy.deepcopy(cls.drafting)

    def drive(self, then: str, start=None):
        """New listing, a message, Belong drafting it; then the test's own steps (views swapped with see())."""
        return self.run_page(f"""
  const see = (v, n) => {{ env.view = () => ({{ phone: v, version: "v" + n }}); env.onAct = () => ({{ body: env.view() }}); }};
  const status = () => env.app().includes("Putting your profile together");
  const row = () => env.app().includes('id="row-{self.lid}"');
  env.click("new-listing"); await env.advance(10);
  see({json.dumps(self.drafting)}, 2);
  env.type("comp-main", "A rowing partner"); env.click("send-main"); await env.advance(2000);
  out.drafting = env.app();
  {then}""", start or self.before)

    def test_the_status_line_waits_for_the_agent_then_the_profile_is_there(self):
        out = self.drive(f"""
  see({json.dumps(self.busy)}, 3); env.fire("focus"); await env.advance(1000);
  out.holding = env.app(); await env.advance(3000);
  out.waiting = [status(), row()];
  see({json.dumps(self.ready)}, 4); env.fire("focus"); await env.advance(6000);  // the next poll (every 2.5 s, 5 s idle)
  out.after = env.app();""")
        self.assertNotIn(f'id="row-{self.lid}"', out["drafting"])
        self.assertIn('<div class="assembling" role="status"', out["holding"])
        self.assertNotIn(f'id="row-{self.lid}"', out["holding"])
        self.assertEqual(out["waiting"], [True, False])  # well past 1.5 s, but its agent is still at work
        self.assertIn(f'id="row-{self.lid}"', out["after"])
        self.assertNotIn("Putting your profile together", out["after"])

    def test_it_happens_once_and_the_profile_stays_for_good(self):
        """After the profile is first shown, a draft that isn't ready any more still shows it: no status line again,
        and the page (and a fresh page, a reload) opens it with its profile."""
        out = self.drive(f"""
  see({json.dumps(self.ready)}, 3); env.fire("focus"); await env.advance(4000);
  see({json.dumps(self.unready)}, 4); env.fire("focus"); await env.advance(6000);
  out.after = env.app(); out.flags = [status(), row()];""")
        self.assertEqual(out["flags"], [False, True])
        self.assertIn(f'id="start-{self.lid}"', out["after"])  # its profile, with Start matching
        reload = self.run_page(f'env.click("row-{self.lid}"); await env.advance(50); out.h = env.app();', self.unready)
        self.assertIn(f'id="start-{self.lid}"', reload["h"])
        self.assertNotIn("Putting your profile together", reload["h"])

    def test_never_a_profile_for_a_listing_belong_says_has_none(self):
        """A reset in another window starts listing ids again: a listing Belong says has no profile is never drawn
        with one, whatever this page remembers of the old listing."""
        out = self.drive(f"""
  see({json.dumps(self.ready)}, 3); env.fire("focus"); await env.advance(4000);
  out.before = row();
  see({json.dumps(self.reset)}, 4); env.fire("focus"); await env.advance(6000);
  out.after = env.app();""")
        self.assertTrue(out["before"])
        # A begun draft stays on their listings, as a draft (onList), but never with a profile or Start matching.
        self.assertNotIn(f'id="start-{self.lid}"', out["after"])
        self.assertNotIn('class="profile', out["after"])
        self.assertNotIn("Putting your profile together", out["after"])

    def test_reduced_motion_stops_the_pulse_and_the_drop_in(self):
        css = web_text("app.css")
        self.assertRegex(css, r"\.assembling \.lines span \{[^}]*animation: assemble calc\(4 \* var\(--duration-slow\)\) var\(--ease-standard\)")
        reduce = "".join(re.findall(r"@media \(prefers-reduced-motion: reduce\) \{(.*?)\n\}", css, flags=re.S))
        self.assertRegex(reduce, r"\.assembling \.lines span \{ animation: none;")
        self.assertIn(".drop-in { animation: none; }", reduce)
        self.assertIn("transition: none !important;", reduce)


if __name__ == "__main__":
    unittest.main()
