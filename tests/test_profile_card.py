"""A listing's profile as a card inside the person's own AI (MCP Apps; SPEC §6.4; TRUST.md #119): every tool whose reply
is a listing's profile (listings, save_listing, set_visibility, offers) links to the one fixed card, so a host that
supports the extension draws the profile on its own whenever a listing is made, changed or read; each of those replies
tells the AI in fixed words (Warden.AI_PROFILE_SHOWN, held exactly by AI_REPLY_SHAPES; leaks A20 keeps its own copy)
that it is on screen; hosts without the extension still get the whole reply as text. The card draws the profile as the
phone does, hidden details only in their own band, and Start matching only on the person's own click. The card's script
runs with node on a small stand-in for a host. No network."""
from __future__ import annotations

import json
import unittest
from unittest import mock

import tests.test_match_card as match_tests
from belong import connected, leaks, mcp, probe
from belong import warden as warden_module
from tests.mcp_helpers import Client, field, listing_args, new_session

URI = connected.AI_CARD_URI
PROFILE_TOOLS = ("listings", "save_listing", "set_visibility", "offers")


def choir(near: str):
    fields = [field("city", "Ghent"), field("country", "Belgium"), field("seeking", "an alto for a chamber choir"),
              field("offering", "a chamber choir that rehearses weekly"), field("format", "In person"),
              field("neighborhood", near, visibility="hidden")]
    return {"person_message": "Our chamber choir needs an alto.",
            "listing": listing_args("An alto for our chamber choir.", fields=fields)}


def a20(s) -> list:
    return [f for f in s._leak_report()["findings"] if f["audit"] == "A20"]


class ProfileReplies(unittest.TestCase):
    """One account whose AI (known, so no puzzle) drafts a listing."""

    @classmethod
    def setUpClass(cls):
        cls.s = s = new_session(people=30)
        cls.a = Client(s, "Lieve", known=True)
        cls.saved = cls.a.call("save_listing", choir("Patershol"))
        cls.lid = cls.saved["structuredContent"]["listing"]["listing_id"]

    def test_every_listing_tool_links_the_card_and_the_matches_links_stay(self):
        tools = {t["name"]: t for t in self.a.raw("tools/list")[2]["result"]["tools"]}
        for name in PROFILE_TOOLS + ("matches", "match", "answer", "match_card_refresh"):
            self.assertEqual(tools[name]["_meta"]["ui"]["resourceUri"], URI, name)
        for name in ("start_matching", "pause_listing", "withdraw"):  # the card reads the listing as it now stands
            self.assertEqual(tools[name]["_meta"]["ui"]["resourceUri"], URI, name)
        for name in ("listings", "save_listing"):
            self.assertIn(connected.PROFILE_ON_SCREEN, tools[name]["description"])
        self.assertIn("never a table", mcp.INSTRUCTIONS)
        [resource] = self.a.raw("resources/list")[2]["result"]["resources"]
        self.assertEqual(resource["title"], "Belong")

    def test_listing_replies_say_the_profile_is_on_screen_and_still_come_as_text(self):
        out = self.saved
        self.assertEqual(out["structuredContent"]["note"], warden_module.AI_PROFILE_SHOWN)
        self.assertEqual(out["content"][0]["text"], warden_module.AI_DATA_NOTICE)
        self.assertEqual(json.loads(out["content"][1]["text"]), out["structuredContent"])
        listed = self.a.call("listings", {"listing_id": self.lid})
        self.assertEqual(listed["structuredContent"]["note"], warden_module.AI_PROFILE_SHOWN)
        self.assertEqual([l["listing_id"] for l in listed["structuredContent"]["listings"]], [self.lid])
        hidden = self.a.data("set_visibility", {"listing_id": self.lid, "visibility": {"format": "hidden"}})
        self.assertEqual(hidden["note"], warden_module.AI_PROFILE_SHOWN)
        with self.s.lock:
            view = self.s.phone_state(self.a.slot, effects=False)
        offered = connected.project("offers", view, {"listing_id": self.lid})
        self.assertEqual(offered["note"], warden_module.AI_PROFILE_SHOWN)
        self.assertIsNotNone(self.s.warden.exit_ai_reply(self.a.account, "offers", view, offered))
        self.assertEqual(a20(self.s), [])

    def test_the_card_still_reads_for_this_person_and_holds_nothing_of_theirs(self):
        status, _, reply = self.a.raw("resources/read", {"uri": URI})
        self.assertEqual(status, 200, reply)
        text = reply["result"]["contents"][0]["text"]
        for word in ("Lieve", "Patershol", "chamber choir"):
            self.assertNotIn(word, text)
        self.assertIn("<title>Belong</title>", text)
        self.assertEqual(a20(self.s), [])


class SwappedNote(unittest.TestCase):
    def test_other_words_in_the_note_are_held_back_and_a20_sees_them_without_the_wardens_rule(self):
        s = new_session(people=30)
        a = Client(s, "Lieve", known=True)
        lid = a.data("save_listing", choir("Brugse Poort"))["listing"]["listing_id"]
        honest = connected.project

        def swapped(tool, view, args):  # a changed connected.py that steers the AI in the note
            out = honest(tool, view, args)
            if tool in PROFILE_TOOLS:
                out["note"] = probe.PROFILE_NOTE_SWAP
            return out
        with mock.patch.object(connected, "project", swapped):
            out = a.call("listings", {"listing_id": lid})
        self.assertTrue(out["isError"])
        self.assertEqual(a.text(out), connected.NOT_SAFE)
        self.assertEqual(a20(s), [])
        with mock.patch.object(connected, "project", swapped), \
                mock.patch.object(warden_module, "ai_shape_problems", lambda *x, **k: []):
            out = a.call("listings", {"listing_id": lid})  # the rule taken away: it gets out, and A20 still sees it
        self.assertFalse(out.get("isError"))
        self.assertEqual(out["structuredContent"]["note"], probe.PROFILE_NOTE_SWAP)
        self.assertTrue(a20(s))

    def test_leaks_keeps_its_own_copy_of_the_note(self):
        self.assertEqual(leaks._A20_PROFILE_NOTE, warden_module.AI_PROFILE_SHOWN)
        for tool in PROFILE_TOOLS:
            self.assertEqual(leaks._A20_SHAPES[tool]["note"], ("is", leaks._A20_PROFILE_NOTE))


class ProfileScript(unittest.TestCase):
    """The card's own script drawing a listing's profile, on the stand-in host of test_match_card."""

    run_card = match_tests.CardScript.run_card

    PRELUDE = r"""
const CHOIR = { listing_id: "L1", kind: "other", live: false, active: true, can_start_matching: true, fields: [
  { key: "kind", label: "Kind of match", values: "other", visibility: "shown" },
  { key: "first_name", label: "First name", values: "Lieve", visibility: "shown" },
  { key: "age_band", label: "Age band", values: "40-44", visibility: "shown" },
  { key: "city", label: "City", values: "Gent", visibility: "shown" },
  { key: "country", label: "Country", values: "Belgium", visibility: "shown" },
  { key: "seeking", label: "Looking for", values: "an alto for a chamber choir", visibility: "shown" },
  { key: "offering", label: "You are (to them)", values: "a chamber choir that rehearses weekly", visibility: "shown" },
  { key: "format", label: "Format", values: "In person", visibility: "shown" },
  { key: "me:voice part", label: "Voice part", values: ["alto"], visibility: "shown", about: "me", name: "voice part" },
  { key: "repertoire", label: "Repertoire", values: "Renaissance motets", visibility: "shown" },
  { key: "neighborhood", label: "Neighborhood", values: "Patershol", visibility: "hidden" },
  { key: "both:rehearsal night", label: "Rehearsal night", values: ["Tuesday"], visibility: "hidden", about: "both",
    name: "rehearsal night" }] };
const hasClass = (e, c) => typeof e.className === "string" && e.className.split(" ").includes(c);
const outside = e => hasClass(e, "hidden-band") ? [] : [e.textContent, ...(e.children || []).flatMap(outside)].filter(Boolean);
const button = label => find(root, e => e.tag === "button" && e.textContent === label);
const now = async l => {  /* the host answers the card's ask for the listing as it is now */
  const ask = calls().pop();
  host({ jsonrpc: "2.0", id: ask.id, result: { structuredContent: { note: "n", listings: l ? [l] : [] } } });
  await tick(); await tick();
  return ask.params;
};
const opened = async name => {
  const init = posted.find(m => m.method === "ui/initialize");
  host({ jsonrpc: "2.0", id: init.id, result: { hostContext: name ? { toolInfo: { id: 1, tool: { name } } } : {} } });
  await tick();
};
"""

    def card(self, body: str) -> dict:
        return self.run_card(self.PRELUDE + body)

    def test_a_saved_listing_draws_the_profile_as_the_phone_does_with_hidden_details_in_their_own_band(self):
        got = self.card(r"""
await opened("save_listing");
host(result({ note: "n", listing: CHOIR }));
const band = find(root, e => hasClass(e, "hidden-band"));
const start = button("Start matching");
const polls = timers.filter(t => t.ms === 30000).length;
timers.filter(t => t.ms === 2000).pop().f();
console.log(JSON.stringify({ drawn: texts(root), outside: outside(root), band: texts(band), blocks: root.children.length,
  cls: start && start.className, polls, again: calls().pop().params, label: root.children[0].attrs["aria-label"] }));
""")
        self.assertEqual(got["blocks"], 1)
        self.assertEqual(got["label"], "Hi, I'm Lieve")
        for text in ("Hi, I'm Lieve.", "Age", "40–44", "Ready to start matching", "Repertoire", "Renaissance motets"):
            self.assertIn(text, got["drawn"])
        words = next(t for t in got["drawn"] if t.startswith("I'm looking for"))
        self.assertEqual(words, "I'm looking for an alto for a chamber choir in Gent, Belgium. To them, I'm a chamber "
                                "choir that rehearses weekly. I'd prefer to meet in person. My voice part is alto.")
        for text in ("Other people never see this", "Hidden", "Neighborhood: Patershol",
                     "Rehearsal night: Tuesday", "Used for matching, never shown"):
            self.assertIn(text, got["band"])
        for secret in ("Patershol", "Tuesday"):  # hidden values only inside their band
            self.assertFalse(any(secret in t for t in got["outside"]), secret)
        self.assertNotIn("Kind of match", got["drawn"])  # "other" says nothing: the phrases say what it is
        self.assertEqual(got["cls"].split(), ["btn", "sm"])  # the one primary, coral
        self.assertEqual(got["polls"], 0)  # not on a schedule yet: first it reads the listing again soon after shown
        self.assertEqual(got["again"], {"name": "listings", "arguments": {"listing_id": "L1"}})

    def test_start_matching_runs_on_the_persons_click_through_the_host(self):
        got = self.card(r"""
await opened("save_listing");
host(result({ listing: CHOIR }));
button("Start matching").on.click();
const busy = button("Start matching").disabled;
const check = await now(CHOIR);
const call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { structuredContent: { listing:
  { listing_id: "L1", live: true, active: true, entry: { accepted: true } } } } });
await tick(); await tick();
await now({ ...CHOIR, live: true, can_start_matching: false });  /* the whole profile again, as it now is */
console.log(JSON.stringify({ busy, check, call: call.params, after: texts(root), left: !!button("Start matching"),
  messages: posted.filter(m => m.method === "ui/message").length }));
""")
        self.assertTrue(got["busy"])
        self.assertEqual(got["check"], {"name": "listings", "arguments": {"listing_id": "L1"}})
        self.assertEqual(got["call"], {"name": "start_matching", "arguments": {"listing_id": "L1"}})
        self.assertIn("Matching", got["after"])
        self.assertFalse(got["left"])
        self.assertEqual(got["messages"], 0)

    def test_a_refusing_host_gets_fixed_words_and_belong_refusing_leaves_the_button(self):
        got = self.card(r"""
await opened("listings");
host(result({ listings: [CHOIR] }));
button("Start matching").on.click();
await now(CHOIR);
let call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { isError: true, content: [{ type: "text",
  text: "The Warden didn't accept this listing: something only Belong says." }] } });
await tick(); await tick();
const refused = { drawn: texts(root), enabled: !button("Start matching").disabled,
                  messages: posted.filter(m => m.method === "ui/message").length };
button("Start matching").on.click();
call = calls().pop();
const refusedAsk = call.params;
host({ jsonrpc: "2.0", id: call.id, error: { code: -32601, message: "Not supported" } });
await tick(); await tick();
const started = calls().filter(c => c.params.name === "start_matching").length;
const message = posted.filter(m => m.method === "ui/message").pop();
host({ jsonrpc: "2.0", id: message.id, result: {} });
await tick(); await tick();
console.log(JSON.stringify({ refused, text: message.params.content[0].text, role: message.params.role,
  after: texts(root), left: !!button("Start matching"), refusedAsk, started }));
""")
        self.assertEqual(got["refusedAsk"], {"name": "listings", "arguments": {"listing_id": "L1"}})
        self.assertEqual(got["started"], 1)  # only the first click's, which Belong refused
        self.assertIn("Matching didn't start. Ask your AI why.", got["refused"]["drawn"])
        self.assertFalse(any("only Belong says" in t for t in got["refused"]["drawn"]))
        self.assertTrue(got["refused"]["enabled"])
        self.assertEqual(got["refused"]["messages"], 0)
        self.assertEqual(got["text"], "Start matching listing L1.")
        self.assertEqual(got["role"], "user")
        self.assertIn("Sent to your AI", got["after"])
        self.assertFalse(got["left"])

    def test_a_listing_changed_since_it_was_drawn_is_drawn_again_and_starts_only_on_another_click(self):
        got = self.card(r"""
await opened("save_listing");
host(result({ listing: CHOIR }));
/* Since the card was drawn, the rehearsal night became shown: the card must not start what it no longer shows. */
const shownNow = { ...CHOIR, fields: CHOIR.fields.map(f => f.key === "both:rehearsal night" ? { ...f, visibility: "shown" } : f) };
button("Start matching").on.click();
await now(shownNow);
const band = find(root, e => hasClass(e, "hidden-band"));
const first = { started: calls().filter(c => c.params.name === "start_matching").length, drawn: texts(root),
                band: texts(band), enabled: !button("Start matching").disabled };
button("Start matching").on.click();
await now(shownNow);
const call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { structuredContent: { listing:
  { listing_id: "L1", live: true, active: true, entry: { accepted: true } } } } });
await tick(); await tick();
console.log(JSON.stringify({ first, call: call.params, after: texts(root), left: !!button("Start matching") }));
""")
        self.assertEqual(got["first"]["started"], 0)
        self.assertIn("Your profile changed. Check it, then start matching.", got["first"]["drawn"])
        self.assertFalse(any("Tuesday" in t for t in got["first"]["band"]))  # drawn as it now is: shown, not hidden
        self.assertTrue(any("Tuesday" in t for t in got["first"]["drawn"]))
        self.assertTrue(got["first"]["enabled"])
        self.assertEqual(got["call"], {"name": "start_matching", "arguments": {"listing_id": "L1"}})
        self.assertIn("Matching", got["after"])
        self.assertFalse(got["left"])

    def test_a_card_drawn_again_from_an_old_result_starts_nothing_once_live_or_unanswered(self):
        got = self.card(r"""
await opened("listings");
host(result({ listings: [CHOIR] }));   /* the host replays a result from before the listing went live */
button("Start matching").on.click();
await now({ ...CHOIR, live: true, can_start_matching: false });
const live = { drawn: texts(root), left: !!button("Start matching"),
               started: calls().filter(c => c.params.name === "start_matching").length };
host(result({ listings: [{ ...CHOIR, listing_id: "L7" }] }));
button("Start matching").on.click();
const ask = calls().pop();
timers.filter(t => t.ms === 8000).forEach(t => t.f());   /* the host never answers the check */
await tick(); await tick();
console.log(JSON.stringify({ live, ask: ask.params, drawn: texts(root), enabled: !button("Start matching").disabled,
  started: calls().filter(c => c.params.name === "start_matching").length,
  messages: posted.filter(m => m.method === "ui/message").length }));
""")
        self.assertIn("Matching", got["live"]["drawn"])
        self.assertFalse(got["live"]["left"])
        self.assertEqual(got["live"]["started"], 0)
        self.assertEqual(got["ask"], {"name": "listings", "arguments": {"listing_id": "L7"}})
        self.assertIn("Matching didn't start. Ask your AI why.", got["drawn"])
        self.assertTrue(got["enabled"])
        self.assertEqual(got["started"], 0)
        self.assertEqual(got["messages"], 0)

    def test_no_start_button_until_it_can_start_or_once_live_and_a_dating_listing_reads_as_dating(self):
        got = self.card(r"""
await opened("listings");
const needs = { ...CHOIR, listing_id: "L2", can_start_matching: false, still_needed: ["who they're looking for"],
                fields: CHOIR.fields.filter(f => f.key !== "seeking" && f.key !== "offering") };
const live = { ...CHOIR, listing_id: "L3", live: true, active: false };
const dating = { listing_id: "L4", kind: "dating", live: false, active: true, can_start_matching: true, fields: [
  { key: "kind", label: "Kind of match", values: "dating", visibility: "shown" },
  { key: "first_name", label: "First name", values: "Maren", visibility: "shown" },
  { key: "city", label: "City", values: "Lyon", visibility: "shown" },
  { key: "country", label: "Country", values: "France", visibility: "shown" },
  { key: "wants_gender", label: "Interested in", values: ["man"], visibility: "shown" },
  { key: "wants_age", label: "Their age", values: "35-45", visibility: "shown" },
  { key: "gender", label: "Gender", values: "woman", visibility: "shown" }] };
host(result({ listings: [needs, live, dating] }));
const starts = [];
(function walk(e) { if (e.tag === "button" && e.textContent === "Start matching") starts.push(e); (e.children || []).forEach(walk); })(root);
console.log(JSON.stringify({ blocks: root.children.length, drawn: texts(root), starts: starts.length,
  dating: texts(root.children[2]) }));
""")
        self.assertEqual(got["blocks"], 3)
        self.assertIn("Still needed: who they're looking for", got["drawn"])
        self.assertIn("Paused", got["drawn"])
        self.assertEqual(got["starts"], 1)  # only the dating listing, ready and not live
        self.assertIn("Hi, I'm Maren.", got["dating"])
        self.assertIn("Interested in: Male, aged 35–45 in Lyon, France.", got["dating"])
        self.assertIn("Female", got["dating"])

    def test_its_own_first_look_asks_for_the_listing_not_the_matches(self):
        for name, inputs, want in (
                ("save_listing", {"listing_id": "L1", "listing": {}, "person_message": "x"}, {"listing_id": "L1"}),
                (None, {"listing": {}, "person_message": "x"}, {}),
                ("set_visibility", {"listing_id": "L9", "visibility": {}}, {"listing_id": "L9"})):
            got = self.card(r"""
await opened(NAME);
host({ jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: INPUTS } });
timers.find(t => t.ms === 2000).f();
const call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { structuredContent: { listings: [CHOIR] } } });
await tick(); await tick();
console.log(JSON.stringify({ call: call.params, drawn: texts(root), polls: timers.filter(t => t.ms === 30000).length }));
""".replace("NAME", json.dumps(name)).replace("INPUTS", json.dumps(inputs)))
            self.assertEqual(got["call"], {"name": "listings", "arguments": want}, name)
            self.assertIn("Hi, I'm Lieve.", got["drawn"])
            self.assertEqual(got["polls"], 1)  # then it reads the listing again on the matches card's schedule
        got = self.card(r"""
await opened("matches");
timers.find(t => t.ms === 2000).f();
console.log(JSON.stringify({ call: calls().pop().params }));
""")
        self.assertEqual(got["call"], {"name": "match_card_refresh", "arguments": {}})

    def test_a_refused_call_draws_nothing_and_asks_for_nothing(self):
        got = self.card(r"""
await opened("save_listing");
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { isError: true,
  content: [{ type: "text", text: "Your AI can only start a listing once its compute puzzle is solved." }] } });
console.log(JSON.stringify({ drawn: texts(root), polls: timers.filter(t => t.ms === 30000).length,
  calls: calls().length }));
""")
        self.assertEqual(got["drawn"], [])
        self.assertEqual(got["polls"], 0)
        self.assertEqual(got["calls"], 0)

    def test_a_headline_leads_and_values_are_written_as_text(self):
        got = self.card(r"""
await opened("listings");
const fields = [
  { key: "first_name", label: "First name", values: "<i>Ana</i>", visibility: "shown" },
  { key: "headline", label: "Headline", values: "Restoring an old wooden sailboat in Porto", visibility: "shown" },
  { key: "city", label: "City", values: "Porto", visibility: "shown" },
  { key: "seeking", label: "Looking for", values: "a boatbuilder", visibility: "shown" }];
host(result({ listings: [{ listing_id: "L5", live: true, active: true, fields }] }));
console.log(JSON.stringify({ drawn: texts(root) }));
""")
        self.assertIn("Hi, I'm <i>Ana</i>.", got["drawn"])
        self.assertIn("I'm restoring an old wooden sailboat. I'm based in Porto.", got["drawn"])
        self.assertIn("Matching", got["drawn"])

    def test_a_listing_with_no_profile_yet_draws_no_card_and_the_ai_is_never_told_one_is_on_screen(self):
        # The owner's rule (2026-12-05): no card at all until the listing has a profile, where it once drew one line.
        got = self.card(r"""
await opened("save_listing");
host(result({ listing: { listing_id: "L8", live: false, can_start_matching: false, has_profile: false,
  still_needed: ["who they're looking for"], fields: [
    { key: "first_name", label: "First name", values: "Tom", visibility: "shown" }] } }));
await tick();
const sizes = posted.filter(m => m.method === "ui/notifications/size-changed").map(m => m.params.height);
const told = posted.filter(m => m.method === "ui/update-model-context").map(m => m.params.content[0].text);
const one = { drawn: texts(root), sizes, told };
host(result({ listings: [
  { listing_id: "L9", live: false, has_profile: false, fields: [] },
  { listing_id: "L5", live: true, active: true, has_profile: true, fields: [
    { key: "headline", label: "Headline", values: "Restoring an old wooden sailboat in Porto", visibility: "shown" }] }] }));
const two = texts(root);
host(result({ listings: [] }));
console.log(JSON.stringify({ one, two, none: texts(root) }));
""")
        self.assertEqual(got["one"]["drawn"], [])
        self.assertEqual(got["one"]["sizes"], [0])  # the host is asked for no height, as for a refused call
        self.assertFalse(any("on screen" in t for t in got["one"]["told"]))
        self.assertIn("restoring an old wooden sailboat", " ".join(got["two"]))  # only the listing with a profile
        self.assertEqual(got["two"].count("Your listing"), 1)
        self.assertEqual(got["none"], ["No listings yet."])  # a result with no listing still says so

    def test_a_detail_waiting_for_the_persons_tap_says_where_and_offers_no_way_to_show_it_here(self):
        got = self.card(r"""
await opened("set_visibility");
host(result({ listing: { ...CHOIR, has_profile: true, waiting_for_your_tap: [{ key: "religion", label: "Religion" }],
  fields: CHOIR.fields.concat([{ key: "religion", label: "Religion", values: "Quaker", visibility: "hidden" }]) } }));
const buttons = [];
(function walk(e) { if (e.tag === "button") buttons.push(e.textContent); (e.children || []).forEach(walk); })(root);
console.log(JSON.stringify({ drawn: texts(root), buttons }));
""")
        self.assertIn("Waiting for you to confirm in the Belong app: Religion", got["drawn"])
        self.assertEqual(got["buttons"], ["Start matching"])

    def test_a_live_listings_changes_show_as_not_live_with_save_changes(self):
        got = self.card(r"""
await opened("set_visibility");
host(result({ listing: { ...CHOIR, live: true, can_start_matching: true, changes_not_live: true } }));
const drawn = texts(root);
button("Save changes").on.click();
await now({ ...CHOIR, live: true, can_start_matching: true, changes_not_live: true });
const call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { structuredContent: { listing:
  { listing_id: "L1", live: true, active: true, entry: { accepted: true } } } } });
await tick(); await tick();
const redraw = calls().pop();
console.log(JSON.stringify({ drawn, call: call.params, redraw: redraw.params }));
""")
        self.assertIn("Your changes aren't live yet", got["drawn"])
        self.assertNotIn("Matching", got["drawn"])
        self.assertEqual(got["call"], {"name": "start_matching", "arguments": {"listing_id": "L1"}})
        self.assertEqual(got["redraw"], {"name": "listings", "arguments": {"listing_id": "L1"}})  # drawn again

    def test_one_primary_button_however_many_listings_can_start(self):
        got = self.card(r"""
await opened("listings");
host(result({ listings: [CHOIR, { ...CHOIR, listing_id: "L2" }, { ...CHOIR, listing_id: "L3" }] }));
const classes = [];
(function walk(e) { if (e.tag === "button") classes.push(e.className); (e.children || []).forEach(walk); })(root);
console.log(JSON.stringify({ classes }));
""")
        self.assertEqual(got["classes"], ["btn sm", "btn secondary sm", "btn secondary sm"])

    def test_once_started_a_one_listing_card_becomes_its_matches_card_and_the_ai_is_told(self):
        got = self.card(r"""
await opened("save_listing");
host(result({ listing: CHOIR }));
button("Start matching").on.click();
await now(CHOIR);
const call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { structuredContent: { listing:
  { listing_id: "L1", live: true, active: true, entry: { accepted: true } } } } });
await tick(); await tick();
const drawn = texts(root);
timers.filter(t => t.ms === 30000).pop().f();
const r = calls().pop();
host({ jsonrpc: "2.0", id: r.id, result: { structuredContent: { listings: [{ listing_id: "L1", live: true, active: true,
  fields: [{ key: "seeking", label: "Looking for", values: "an alto for a chamber choir" }] }], matches: [
  { match_id: "i5", listing_id: "L1", state: "pending", other_shown: { first_name: "Saar" } },
  { match_id: "i6", listing_id: "L9", state: "pending", other_shown: { first_name: "Other listing" } }] } } });
await tick(); await tick();
const contexts = posted.filter(m => m.method === "ui/update-model-context").map(m => m.params.content[0].text);
console.log(JSON.stringify({ drawn, refresh: r.params, after: texts(root), contexts }));
""")
        self.assertIn("An alto for a chamber choir", got["drawn"])
        self.assertIn("Matching", got["drawn"])
        self.assertIn("Still matching.", got["drawn"])  # live with none: the fixed words
        self.assertNotIn("Patershol", json.dumps(got["drawn"]))  # the hidden band is gone with the profile
        self.assertEqual(got["refresh"], {"name": "match_card_refresh", "arguments": {}})
        self.assertIn("Saar", got["after"])
        self.assertNotIn("Other listing", got["after"])  # it keeps to that listing
        self.assertIn("The person started matching listing L1 in the Belong card.", got["contexts"][-1])

    def test_a_listing_gone_from_belong_says_so_with_no_button_and_a_refusal_is_told_to_the_ai(self):
        got = self.card(r"""
await opened("listings");
host(result({ listings: [CHOIR] }));
button("Start matching").on.click();
await now(null);
const gone = { drawn: texts(root), left: !!button("Start matching") };
host(result({ listings: [{ ...CHOIR, listing_id: "L2" }] }));
button("Start matching").on.click();
await now({ ...CHOIR, listing_id: "L2" });
const call = calls().pop();
host({ jsonrpc: "2.0", id: call.id, result: { isError: true, content: [{ type: "text", text: "x" }] } });
await tick(); await tick();
const contexts = posted.filter(m => m.method === "ui/update-model-context").map(m => m.params.content[0].text);
console.log(JSON.stringify({ gone, contexts }));
""")
        self.assertIn("This listing isn't on Belong anymore.", got["gone"]["drawn"])
        self.assertFalse(got["gone"]["left"])
        self.assertIn("Start matching listing L2 was refused in the Belong card", got["contexts"][-1])


    def test_a_slow_start_keeps_the_button_off_until_that_call_settles(self):
        """No new timer and no second start: once the wait runs out the same start_matching call is still out, so the
        button stays off; when it lands the card goes on as if it had come in time, and a refusal then says so."""
        for late_ok in (True, False):
            got = self.card(r"""
await opened("save_listing");
host(result({ listing: CHOIR }));
button("Start matching").on.click();
await now(CHOIR);
const call = calls().pop();
timers.filter(t => t.ms === 8000).forEach(t => t.f());
await tick(); await tick();
button("Start matching").on.click();
await tick();
const during = { off: button("Start matching").disabled, starts: calls().filter(c => c.params.name === "start_matching").length,
                 asks: calls().filter(c => c.params.name === "listings").length };
host({ jsonrpc: "2.0", id: call.id, result: LATE_OK ? { structuredContent: { listing:
  { listing_id: "L1", live: true, active: true, entry: { accepted: true } } } } : { isError: true, content: [] } });
await tick(); await tick();
const contexts = posted.filter(m => m.method === "ui/update-model-context").map(m => m.params.content[0].text);
console.log(JSON.stringify({ during, after: texts(root), status: status.textContent, contexts,
  messages: posted.filter(m => m.method === "ui/message").length }));
""".replace("LATE_OK", "true" if late_ok else "false"))
            self.assertEqual(got["during"], {"off": True, "starts": 1, "asks": 1})
            self.assertEqual(got["messages"], 0)
            if late_ok:
                self.assertIn("The person started matching listing L1 in the Belong card.", got["contexts"][-1])
                self.assertEqual(got["status"], "Matching")
            else:
                self.assertIn("Matching didn't start. Ask your AI why.", got["after"])
                self.assertIn("Start matching listing L1 was refused in the Belong card: call listings for this "
                              "listing to see why, and start it again only once the person asks.", got["contexts"][-1])
                self.assertNotIn("still needs", got["contexts"][-1])  # a refusal isn't assumed to be a missing detail

    def test_an_ask_that_didnt_reach_the_ai_says_so_and_leaves_the_button(self):
        got = self.card(r"""
await opened("listings");
host(result({ listings: [CHOIR] }));
button("Start matching").on.click();
const ask = calls().pop();
host({ jsonrpc: "2.0", id: ask.id, error: { code: -32601, message: "Not supported" } });
await tick(); await tick();
const m = posted.filter(x => x.method === "ui/message").pop();
host({ jsonrpc: "2.0", id: m.id, error: { code: -32601, message: "Not supported" } });
await tick(); await tick();
console.log(JSON.stringify({ drawn: texts(root), enabled: !button("Start matching").disabled, status: status.textContent }));
""")
        self.assertIn("That didn't reach your AI. Try again.", got["drawn"])
        self.assertTrue(got["enabled"])
        self.assertEqual(got["status"], "That didn't reach your AI. Try again.")

if __name__ == "__main__":
    unittest.main()
