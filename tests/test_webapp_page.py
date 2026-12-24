"""The web app's page (belong/web/app.js, app.html, tour/tour.js; SPEC §2 "The web app"; TRUST.md #134, #135), run with
node on a small stand-in for the browser (tests/webapp_dom.js) and fed real views: each one is what GET /me/phone hands
a signed-in account (a real session's phone_state through Warden.exit_app_view). At 1440 wide it is the dashboard, at
375 the phone's layout. The tour runs all in the page: it sends nothing, and leaving it reads the person's own view.
No network: node and the stand-in only."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from belong import main_agent, probe
from belong.schema import HIDDEN, SHOWN
from tests.helpers import full_only

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "belong" / "web"
DOM = Path(__file__).resolve().parent / "webapp_dom.js"
# One coral button: a .btn that isn't secondary, ghost or destructive (tests/test_tiers_on_pages.py's rule).
PRIMARY = re.compile(r'<button class="btn(?![^"]*\b(?:secondary|ghost|destructive)\b)[^"]*"[^>]*>([^<]*)<')
TOUR_ORDER = ["1a", "1b", "2a", "2b", "2c", "2d", "4", "4b", "3a", "3b", "3c", "3d", "5a", "5b", "6a", "6b", "7"]


def app_view(s, slot) -> dict:
    """What GET /me/phone hands this account (server._app_view)."""
    raw = s.phone_state(slot, effects=False)
    view = {k: v for k, v in raw.items() if k not in ("holder", "taken_over")}
    out = s.warden.exit_app_view(view, slot, s.account_of.get(slot), s.account_of.get)
    assert out is not None
    return json.loads(json.dumps(out, default=str))


def world():
    """Two real accounts with live listings that match, a hidden detail each (a canary), and a draft with no profile."""
    s = probe._real_world(11)
    slots, canary, lids = {}, {}, {}
    with s.lock:
        for name in ("Ada", "Bea"):
            slot = probe._real_account(s, name)
            slots[name], canary[name] = slot, probe._token()
            s.slots[slot].greeted = False
            lid = s.new_listing(slot)
            rows = [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                    {"first_name": name, "country": "Norway", "city": "Bergen", "seeking": "a rowing partner",
                     "offering": "a rowing partner"}.items()]
            rows.append({"key": "neighborhood", "value": canary[name], "visibility": HIDDEN})
            s.submit(slot, {"intent_text": "Looking for a rowing partner in Bergen.", "exactness": 0.6, "fields": rows}, lid)
            lids[name] = lid
        s.run_matchmaker()
    return s, slots, canary, lids


class _Page:
    OPENING = ""   # what each page does first, before the test's own body
    WIDTH = 1440   # the window's width when a test names none
    def run_page(self, body: str, phone: dict, width: int | None = None, seen: bool = True, storage: str = "ok",
                 tour: bool = True, extra: str = "", tour_json: str | None = None, hash: str = "", pathname: str = "/",
                 app_js: str | None = None) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        width = width or self.WIDTH
        app_path = str(WEB / "app.js")
        if app_js is not None:  # a changed copy of the page (a remove-the-rule case)
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
                f.write(app_js)
            app_path = f.name
        cfg = {"phone": phone, "width": width, "seen": seen, "storage": storage, "hash": hash, "pathname": pathname,
               "tourJson": tour_json or (WEB / "tour" / "tour.json").read_text(encoding="utf-8")}
        code = f"""const {{ makeEnv }} = require({json.dumps(str(DOM))});
const env = makeEnv({json.dumps(cfg)});
{extra}
env.load({json.dumps(app_path)});
{"env.load(" + json.dumps(str(WEB / "tour" / "tour.js")) + ");" if tour else ""}
(async () => {{
  const out = {{}};
  await env.advance(50);
  {self.OPENING}
  {body}
  console.log(JSON.stringify(out));
}})().catch(e => {{ console.error(e && e.stack || e); process.exit(1); }});
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(code)
        done = subprocess.run([node, f.name], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        return json.loads(done.stdout.strip().splitlines()[-1])


class TheDashboard(_Page, unittest.TestCase):
    # These test the dashboard: each page opens it from the menu first (the page opens on the chat).
    OPENING = 'if (env.el("chat-main")) { env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10); }'
    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    def test_a_new_listing_opens_with_the_concierge_offering_help_once(self):
        # Pressing New listing: a moment of the Concierge writing, then its question, once however often it's pressed,
        # and still there above what the person writes next.
        out = self.run_page("""
  const log = () => { const el = env.ctx.document.querySelector("#concierge [data-log], [data-log]"); return el ? el.innerHTML : ""; };
  const before = (log().match(/How can I assist[?]/g) || []).length;
  env.click("new-listing"); await env.advance(100);
  out.writing = log().includes("Your agent is writing"); out.early = log().includes("How can I assist?");
  await env.advance(800);
  out.asked = (log().match(/How can I assist[?]/g) || []).length - before;
  env.click("new-listing"); await env.advance(900);
  out.again = (log().match(/How can I assist[?]/g) || []).length - before;
  { const v = JSON.parse(JSON.stringify(env.view())); v.phone.main_chat.push({ from: "me", text: "Someone to cook with" }); v.version = "v9"; v.phone.chat_seq = Object.assign({}, v.phone.chat_seq, { main: [...v.phone.chat_seq.main, 9e15] }); env.onAct = () => { env.view = () => v; return { body: v }; }; }
  env.type("comp-main", "Someone to cook with"); env.click("send-main"); await env.advance(50);
  const h = log(); out.order = h.includes("Someone to cook with") && h.indexOf("How can I assist?") < h.indexOf("Someone to cook with");
  out.lined = h.lastIndexOf('class="topic-break"', h.indexOf("How can I assist?")) > -1;   // a new subject, under a line""", self.ada)
        self.assertTrue(out["writing"])
        self.assertFalse(out["early"])
        self.assertEqual(out["asked"], 1)
        self.assertEqual(out["again"], 1)
        self.assertTrue(out["order"])
        self.assertTrue(out["lined"])

    def test_the_greeting_never_drifts_below_a_reply_when_the_log_is_renumbered(self):
        # A reload (or a notice moved to the end) gives the log's entries new numbers: the greeting still sits above
        # the first thing the person said after New listing, never under the Concierge's latest reply.
        out = self.run_page("""
  const log = () => { const el = env.ctx.document.querySelector("#concierge [data-log], [data-log]"); return el ? el.innerHTML : ""; };
  env.click("new-listing"); await env.advance(900);
  { const v = JSON.parse(JSON.stringify(env.view()));
    v.phone.main_chat.push({ from: "me", text: "Someone to cook with" }, { from: "agent", text: "Which city are you in?" });
    // every entry renumbered, as after a reload, in the order it was said
    const listings = {}; let n = 0;
    for (const l of v.phone.listings || []) listings[l.id] = (l.chat || []).map(() => 7e15 + n++);
    v.version = "v9"; v.phone.chat_seq = Object.assign({}, v.phone.chat_seq,
      { main: v.phone.main_chat.map(() => 7e15 + n++), listings });
    env.onAct = () => { env.view = () => v; return { body: v }; }; }
  env.type("comp-main", "Someone to cook with"); env.click("send-main"); await env.advance(50);
  const h = log();
  out.count = (h.match(/How can I assist[?]/g) || []).length;
  out.above = h.indexOf("How can I assist?") < h.indexOf("Someone to cook with");
  out.last = h.lastIndexOf("How can I assist?") > h.lastIndexOf("Which city are you in?");""", self.ada)
        self.assertEqual(out["count"], 1)
        self.assertTrue(out["above"])
        self.assertFalse(out["last"])

    def test_what_started_a_listing_shows_with_that_listings_history(self):
        # Said before the listing existed (about a new listing), answered by the reply that opened it: with "Show
        # relevant chat history only" on that listing, both are its history; a new-listing talk that opened nothing
        # stays out.
        view = json.loads(json.dumps(self.ada))
        lid = view["listings"][0]["id"]
        chat, seqs = view["main_chat"], view["chat_seq"]["main"]
        add = [{"from": "me", "text": "Someone to sketch buildings with", "about": "new"},
               {"from": "agent", "text": "Which city are you in?", "about": "new"},
               {"from": "me", "text": "Lisbon please", "about": "new"},
               {"from": "agent", "text": "I started your sketching listing.", "about": "new", "listings": [lid]},
               {"from": "me", "text": "Thinking of a pottery class", "about": "new"},
               {"from": "agent", "text": "Where would you like it?", "about": "new"}]
        top = max(seqs or [0])
        chat.extend(add)
        seqs.extend(top + 10 + n for n in range(len(add)))
        out = self.run_page(f"""
  const log = () => {{ const el = env.ctx.document.querySelector("[data-log]"); return el ? el.innerHTML : ""; }};
  env.click("row-{lid}"); await env.advance(50);
  env.click("c-history"); await env.advance(50);
  out.h = log();
  const A = env.ctx.window.BelongApp; A.ui.mode = "chat"; A.render(); await env.advance(50);
  out.chatToggle = !!env.el("c-history"); out.chatAll = log().includes("Thinking of a pottery class");""", view)
        self.assertFalse(out["chatToggle"])  # the main chat has no such toggle, and never narrows
        self.assertTrue(out["chatAll"])
        for said in ("Someone to sketch buildings with", "Which city are you in?", "Lisbon please",
                     "I started your sketching listing."):
            self.assertIn(said, out["h"], said)
        self.assertNotIn("Thinking of a pottery class", out["h"])

    def test_a_listing_with_no_profile_yet_gets_no_card_or_link_until_it_has_one(self):
        # The owner's choice: a reply naming a listing whose profile isn't made yet (has_profile false) shows no card
        # and no "Open ..." link; once the profile is there, the same reply opens it.
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        l.update(listed=False, has_profile=False)
        title = l["title"]
        view["main_chat"].append({"from": "agent", "text": "Saved as a draft. Where are you?", "listings": [l["id"]]})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] or [0]) + 1)
        out = self.run_page(f"""
  const A = env.ctx.window.BelongApp; A.ui.mode = "chat"; A.render(); await env.advance(50);
  const pane = () => {{ const el = env.ctx.document.querySelector(".chat-pane") || env.ctx.document.body; return el.innerHTML; }};
  out.before = pane();
  const v = JSON.parse(JSON.stringify(A.view)); v.listings[0].has_profile = true; A.setView(v); await env.advance(50);
  out.after = pane();""", view)
        opener = "Open " + title[0].lower() + title[1:]
        self.assertNotIn(opener, out["before"])
        self.assertIn(opener, out["after"])

    def test_the_rail_one_coral_button_and_the_hidden_band(self):
        out = self.run_page("""out.html = env.app();""", self.ada)
        html = out["html"]
        self.assertIn('<span class="logo-tab">Belong<span class="stop-t">.</span></span>', html)
        self.assertIn('<span class="logo-tab">Found<span class="stop-t">.</span></span>', html)
        self.assertLessEqual(len(PRIMARY.findall(html)), 1, PRIMARY.findall(html))
        self.assertLessEqual(html.count("badge olive"), 1)
        # Ada's own hidden detail, in its band with the fixed look, on her own listing's profile.
        self.assertIn("hidden-band", html)
        self.assertIn(">Hidden<", html)
        self.assertIn("Used for matching, never shown", html)
        self.assertIn(self.canary["Ada"], html)
        self.assertNotIn(self.canary["Bea"], html)  # never Bea's
        for gone in ("Compare", "See what else", "Keyboard", "Open chat in Found", "Reveal"):
            self.assertNotIn(gone, html)

    def test_no_hidden_band_without_something_hidden(self):
        view = json.loads(json.dumps(self.ada))
        for l in view["listings"]:
            for f in l["draft"]["fields"]:
                f["visibility"] = SHOWN if f["key"] != "neighborhood" else f["visibility"]
                if f["key"] == "neighborhood":
                    f["enabled"] = False
        out = self.run_page("""out.html = env.app();""", view)
        self.assertNotIn("hidden-band", out["html"])

    def test_a_match_card_says_say_yes_not_now_and_close_match_without_hint_lines(self):
        view = json.loads(json.dumps(self.ada))
        intro = view["listings"][0]["intros"][0]
        self.assertEqual(intro["status"], "pending")
        intro["close"] = True
        out = self.run_page("""out.html = env.app();""", view)
        html = out["html"]
        self.assertIn(">Say yes<", html)
        self.assertIn(">Not now<", html)
        self.assertIn(">Close match<", html)
        self.assertNotIn("They're never told", html)
        self.assertNotIn("introduced if you both", html)
        self.assertIn("Bea", html)
        # Under the name, what they are looking for, from what they show (as the mockup has it).
        self.assertEqual(intro["view"]["fields"]["seeking"], "a rowing partner")
        self.assertIn("Looking for a rowing partner<", html)

    def test_the_settings_switch_sends_every_setting_keeping_the_others(self):
        # set_settings replaces every setting from what it is sent, so the switch sends them all, the others as they are.
        phone = json.loads(json.dumps(self.ada))
        phone["settings"] = {**phone.get("settings", {}), "always_verified": True}
        out = self.run_page("""env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  env.change("set-close", true); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/settings").map(c => c.body);""", phone)
        self.assertEqual(len(out["sent"]), 1)
        self.assertEqual(out["sent"][0]["settings"]["always_verified"], True)
        self.assertEqual((out["sent"][0]["settings"]["always_close"], out["sent"][0]["settings"]["always_questions"]),
                         (True, True))

    def test_settings_has_the_tour_again(self):
        # Once the tour is skipped it stays reachable: Settings has a Tour row that starts it again from the start.
        out = self.run_page("""env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.row = !!env.el("set-tour"); env.click("set-tour"); await env.advance(800);
  out.tour = !!env.ctx.window.BelongTour.active; out.legend = !!env.el("tour-legend");""", self.ada)
        self.assertEqual((out["row"], out["tour"], out["legend"]), (True, True, True))

    def test_the_user_chip_draws_their_chosen_profile_icon(self):
        phone = {**json.loads(json.dumps(self.ada)), "avatar": "split"}
        out = self.run_page("""out.chip = env.el("user-chip").innerHTML;""", phone)
        self.assertIn('class="monogram av-split"', out["chip"])
        out = self.run_page("""out.chip = env.el("user-chip").innerHTML;""", {**phone, "avatar": "teal"})
        self.assertIn('class="monogram av-coral"', out["chip"])  # anything off the list draws the default
        # Their listing's own profile carries the same chosen icon.
        lid = phone["listings"][0]["id"]
        out = self.run_page(f"""env.click("row-{lid}"); await env.advance(50);
  const h = env.ctx.document.querySelector(".hello-head"); out.hello = h ? h.innerHTML : "";""", phone)
        self.assertIn('class="monogram lg av-split"', out["hello"])

    def test_settings_offers_the_profile_icons_as_a_radio_group_and_choosing_one_posts_it(self):
        out = self.run_page("""env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.html = env.app();
  let n = 1; env.onAct = (what, body) => { const v = JSON.parse(JSON.stringify(env.view())); if (what === "set_avatar") v.phone.avatar = body.style;
    v.version = "v" + (++n); env.view = () => v; return { body: v }; };
  env.click("av-ink"); out.after = env.app(); out.chip = env.el("user-chip").innerHTML; await env.advance(10);
  env.key("av-ink", "ArrowRight"); await env.advance(10); env.key("av-cream", "ArrowLeft"); await env.advance(10);
  env.key("av-ink", "ArrowLeft"); await env.advance(10); env.key("av-mint", "ArrowLeft"); await env.advance(10);
  env.key("av-coral", "ArrowLeft"); await env.advance(10);
  out.burst = env.calls.filter(c => c.url === "/me/do/set_avatar").length; out.mid = env.el("user-chip").innerHTML;
  await env.advance(700); out.rested = env.el("user-chip").innerHTML;
  out.sent = env.calls.filter(c => c.url === "/me/do/set_avatar").map(c => c.body);
  out.settings = env.calls.filter(c => c.url === "/me/do/settings").length;""", self.ada)
        html = out["html"]
        self.assertIn(">Profile icon<", html)
        self.assertEqual(html.count('role="radiogroup"'), 1)
        self.assertEqual(re.findall(r'role="radio" id="av-(\w+)"', html), ["coral", "mint", "ink", "cream", "split", "rings", "ember", "peach", "forest", "seafoam", "sand", "slate", "dusk", "stripes", "azure"])
        self.assertIn('id="av-coral" aria-checked="true"', html)  # the default
        self.assertEqual(html.count('aria-checked="true"'), 1)
        self.assertIn('id="av-ink" aria-checked="true"', out["after"])  # at once
        self.assertIn('class="monogram av-ink"', out["chip"])
        # A click sends at once; a burst of arrows shows each step at once and sends one call, where it stops.
        self.assertEqual(out["burst"], 1)
        self.assertIn('class="monogram av-azure"', out["mid"])  # left from the first wraps to the last
        self.assertIn('class="monogram av-azure"', out["rested"])
        self.assertEqual([b["style"] for b in out["sent"]], ["ink", "azure"])
        self.assertEqual(out["settings"], 0)  # never the switches' save

    def test_a_profile_icon_belong_doesnt_keep_is_put_back(self):
        out = self.run_page("""env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  env.onAct = () => ({ status: 400, body: { error: "That isn't one of the styles." } });
  env.click("av-mint"); out.during = env.el("user-chip").innerHTML; await env.advance(50);
  out.after = env.el("user-chip").innerHTML; out.html = env.app();""", self.ada)
        self.assertIn('class="monogram av-mint"', out["during"])  # shown at once
        self.assertIn('class="monogram av-coral"', out["after"])  # and put back when it isn't kept
        self.assertIn('id="av-coral" aria-checked="true"', out["html"])

    def test_the_gear_has_one_close_matches_switch_that_sets_both(self):
        out = self.run_page("""env.click("gear-btn"); await env.advance(10); out.html = env.app();
  env.change("gear-close", true); await env.advance(10); out.calls = env.calls.filter(c => c.method === "POST");""", self.ada)
        self.assertEqual(out["html"].count('type="checkbox" class="switch"'), 2)  # Active and Close matches
        self.assertIn(">Close matches<", out["html"])
        self.assertIn("People who almost fit, both ways", out["html"])
        self.assertNotIn(">Questions<", out["html"])
        self.assertEqual([c["url"] for c in out["calls"] if c["url"] != "/me/do/app_opened"], ["/me/do/set_prefs"])
        sent = next(c for c in out["calls"] if c["url"] == "/me/do/set_prefs")["body"]
        self.assertEqual(sent, {"listing_id": self.lids["Ada"], "close": True})

    def test_the_concierge_says_what_is_open_and_every_message_carries_it(self):
        out = self.run_page("""
  out.chip1 = env.el("c-ctx").textContent; out.ph1 = env.el("comp-main").getAttribute("placeholder");
  env.type("comp-main", "Make it weekday mornings"); env.click("send-main"); await env.advance(10);
  env.click("user-chip"); await env.advance(10); env.click("mi-profile"); await env.advance(10);
  out.chip2 = env.el("c-ctx").textContent; out.ph2 = env.el("comp-main").getAttribute("placeholder");
  env.type("comp-main", "I speak two languages"); env.click("send-main"); await env.advance(10);
  env.click("page-back"); await env.advance(10); env.click("new-listing"); await env.advance(10);
  out.chip3 = env.el("c-ctx").textContent; out.ph3 = env.el("comp-main").getAttribute("placeholder");
  env.type("comp-main", "Someone to swap books with"); env.click("send-main"); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body);""", self.ada)
        title = self.ada["listings"][0]["title"]
        self.assertEqual(out["chip1"].lower(), title.lower())
        self.assertEqual(out["ph1"], "Discuss this listing")
        self.assertEqual((out["chip2"], out["ph2"]), ("Your profile", "Discuss your profile"))
        self.assertEqual((out["chip3"], out["ph3"]), ("New listing", "Describe your new listing"))
        self.assertEqual([b["context"] for b in out["sent"]], [self.lids["Ada"], "me", "new"])
        self.assertEqual([b["text"] for b in out["sent"]], ["Make it weekday mornings", "I speak two languages",
                                                          "Someone to swap books with"])

    def test_the_profile_suggests_what_a_listing_chat_heard_with_add_and_dismiss(self):
        """What a listing's agent heard them say about themselves is suggested on their own profile, not among its
        facts (TRUST.md #46): Add (secondary) and Dismiss (ghost), never coral; a hidden one in the hidden band's look.
        Each tap sends that suggestion's own key and value."""
        view = copy.deepcopy(self.ada)
        lid = self.lids["Ada"]
        view["info_suggested"] = [
            {"key": "me:skills and interests", "label": "Skills and interests", "value": "repairs clocks",
             "visibility": SHOWN, "listing": lid},
            {"key": "me:skills and interests", "label": "Skills and interests", "value": "sings in a choir",
             "visibility": HIDDEN, "listing": lid}]
        out = self.run_page("""env.click("user-chip"); await env.advance(10); env.click("mi-profile"); await env.advance(10);
  const h = env.app(); out.html = h; out.facts = h.indexOf('<div class="facts">');
  out.shown = h.indexOf("repairs clocks"); out.band = h.indexOf('class="hidden-band suggested"'); out.hidden = h.indexOf("sings in a choir");
  env.click("sug-add-0"); await env.advance(10); env.click("sug-no-1"); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/info_accept" || c.url === "/me/do/info_dismiss").map(c => [c.url, c.body]);""", view)
        html = out["html"]
        self.assertIn("Suggested for your profile", html)
        self.assertGreater(out["shown"], out["facts"])
        self.assertGreater(out["hidden"], out["band"])  # the hidden one in the hidden band's look
        self.assertGreater(out["band"], out["shown"])
        self.assertLessEqual(len(PRIMARY.findall(html)), 1, PRIMARY.findall(html))
        self.assertNotIn("Add", PRIMARY.findall(html))
        self.assertIn('class="btn secondary sm" id="sug-add-0"', html)
        self.assertIn('class="btn ghost sm" id="sug-no-1"', html)
        # A pending hidden suggestion feeds nothing yet: its band says so, never "Used for matching".
        note = html[out["band"]:html.index("never shown", out["band"]) + len("never shown")]
        self.assertTrue(note.endswith("Not used until you add it, never shown"), note)
        self.assertNotIn("Used for matching", note)
        self.assertEqual([(u, b["key"], b["value"]) for u, b in out["sent"]],
                         [("/me/do/info_accept", "me:skills and interests", "repairs clocks"),
                          ("/me/do/info_dismiss", "me:skills and interests", "sings in a choir")])

    def test_save_changes_is_busy_until_belong_answers_and_more_taps_send_nothing(self):
        # A slow answer: from the first tap the button is disabled and busy, the page says what it's doing in the
        # agent's color (announced), and tapping again sends nothing; once Belong answers, the button is back.
        lid = self.lids["Ada"]
        view = copy.deepcopy(self.ada)
        mine = next(l for l in view["listings"] if l["id"] == lid)
        mine["unsaved"] = True
        out = self.run_page(f"""
  env.onAct = () => ({{ delay: 4000 }});
  env.click("row-{lid}"); await env.advance(50);
  const btn = () => {{ const h = env.app(), i = h.indexOf('id="save-{lid}"'); return i < 0 ? "" : h.slice(h.lastIndexOf("<button", i), h.indexOf(">", i) + 1); }};
  out.idle = btn();
  env.click("save-{lid}"); await env.advance(10);
  out.busy = btn(); out.during = env.app();
  for (let i = 0; i < 5; i++) {{ env.click("save-{lid}"); await env.advance(200); }}
  out.sent = env.calls.filter(c => c.url === "/me/do/submit").length;
  await env.advance(5000);
  out.done = btn(); out.after = env.app();""", view)
        self.assertNotIn("disabled", out["idle"])
        self.assertIn("disabled", out["busy"])
        self.assertIn('aria-busy="true"', out["busy"])
        self.assertIn('role="status">Saving your changes<', out["during"])
        self.assertEqual(out["sent"], 1)
        self.assertNotIn("aria-busy", out["done"])
        self.assertNotIn("Saving your changes", out["after"])

    def test_a_new_listing_joins_the_column_only_with_its_profile_after_the_hold(self):
        s = probe._real_world(12)
        try:
            slot = probe._real_account(s, "Cleo")
            s.slots[slot].greeted = False
            before = app_view(s, slot)
            lid = s.new_listing(slot)
            s.slots[slot].listing(lid).chat.append({"from": "main", "text": "x"})
            s.slots[slot].main_chat.append({"from": "agent", "text": "Started.", "listings": [lid]})
            drafting = app_view(s, slot)
            s.submit(slot, {"intent_text": "Looking for a rowing partner in Bergen.", "exactness": 0.6,
                            "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in
                                       {"first_name": "Cleo", "country": "Norway", "city": "Bergen",
                                        "seeking": "a rowing partner", "offering": "a rowing partner"}.items()]}, lid)
            ready = app_view(s, slot)
        finally:
            s.store.close()
        self.assertFalse(drafting["listings"][0]["has_profile"])
        self.assertTrue(ready["listings"][0]["has_profile"])
        out = self.run_page(f"""
  env.click("new-listing"); await env.advance(10);
  env.view = () => ({{ phone: {json.dumps(drafting)}, version: "v2" }});
  env.onAct = () => ({{ body: env.view() }});
  env.type("comp-main", "A rowing partner"); env.click("send-main"); await env.advance(2000);
  out.drafting = env.app();
  env.view = () => ({{ phone: {json.dumps(ready)}, version: "v3" }});
  env.fire("focus"); await env.advance(1000);
  out.holding = env.app();
  await env.advance(2000);
  out.after = env.app();""", before)
        self.assertNotIn(f'id="row-{lid}"', out["drafting"])
        self.assertIn('role="status"', out["holding"])
        self.assertIn("Putting your profile together", out["holding"])
        self.assertNotIn(f'id="row-{lid}"', out["holding"])  # held: at least 1.5 seconds from when it was ready
        self.assertIn(f'id="row-{lid}"', out["after"])
        self.assertIn('aria-current="true"', out["after"].split(f'id="row-{lid}"')[1][:60])
        self.assertNotIn("Putting your profile together", out["after"])

    def test_a_draft_the_concierge_starts_with_nothing_open_is_followed_and_kept_across_tabs(self):
        # A listing with no profile is shown only while it is being drafted, so whenever a Concierge reply starts one
        # (whatever was open: here nothing, on an empty dashboard answering its first question), the page follows it;
        # and going to another tab and back carries on with it.
        s = probe._real_world(13)
        try:
            slot = probe._real_account(s, "Ines")
            s.slots[slot].greeted = False
            s.app_opened(slot)
            before = app_view(s, slot)
            s.main_message(slot, "Someone to repair bikes with in Ghent")
            started = app_view(s, slot)
        finally:
            s.store.close()
        lid = started["listings"][0]["id"]
        self.assertFalse(started["listings"][0]["has_profile"])
        self.assertEqual(started["current"], lid)
        out = self.run_page(f"""
  out.ph0 = env.el("comp-main").getAttribute("placeholder");
  env.view = () => ({{ phone: {json.dumps(started)}, version: "v2" }});
  env.onAct = () => ({{ body: env.view() }});
  env.type("comp-main", "Someone to repair bikes with in Ghent"); env.click("send-main"); await env.advance(2000);
  out.chip = env.el("c-ctx") && env.el("c-ctx").textContent; out.ph1 = env.el("comp-main").getAttribute("placeholder");
  out.drafting = env.app();
  env.click("nav-found"); await env.advance(10); env.click("nav-belong"); await env.advance(10);
  out.chip2 = env.el("c-ctx") && env.el("c-ctx").textContent;
  env.type("comp-main", "Weekends"); env.click("send-main"); await env.advance(2000);
  out.sent = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body);""", before)
        self.assertEqual(out["ph0"], "Message")
        self.assertEqual((out["chip"], out["ph1"]), ("New listing", "Describe your new listing"))
        self.assertIn(">New listing<", out["drafting"])
        self.assertEqual(out["chip2"], "New listing")
        self.assertEqual([b["context"] for b in out["sent"]], [None, lid])

    def test_found_shows_the_chat_and_their_profile_without_compare(self):
        s, slots, canary, lids = world()
        try:
            a, b = slots["Ada"], slots["Bea"]
            iid = s.slots[a].listing(lids["Ada"]).intro_ids[0]
            s.decide(a, iid, True)
            s.decide(b, iid, True)
            s.send_message(b, iid, "Hello from the water")
            view = app_view(s, a)
        finally:
            s.store.close()
        out = self.run_page(f"""env.click("nav-found"); await env.advance(10); env.click("frow-{iid}"); await env.advance(10);
  out.html = env.app();
  env.type("comp-{iid}", "Hi Bea"); env.click("send-{iid}"); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/message").map(c => c.body);""", view)
        html = out["html"]
        self.assertIn("Hello from the water", html)
        self.assertIn(">Their profile<", html)
        self.assertIn(">Chat<", html)
        self.assertNotIn("Compare", html)
        self.assertNotIn(canary["Bea"], html)
        self.assertEqual(out["sent"], [{"intro_id": iid, "text": "Hi Bea"}])

    def test_a_message_on_its_way_never_shows_twice(self):
        # The server keeps what the person wrote before the answer comes, and a poll can bring that copy back first:
        # their words show once, before, during and after, in the Concierge and in a chat with a match.
        s, slots, canary, lids = world()
        try:
            a, b = slots["Ada"], slots["Bea"]
            iid = s.slots[a].listing(lids["Ada"]).intro_ids[0]
            s.decide(a, iid, True)
            s.decide(b, iid, True)
            view = app_view(s, a)
        finally:
            s.store.close()
        out = self.run_page(f"""
  const count = (t) => (env.app().split(`bubble me">${{t}}<`).length - 1);   // as a bubble of their own (a list's preview is no bubble)
  const stored = (f) => {{ const v = JSON.parse(JSON.stringify(env.view())); f(v.phone); v.version = "v" + Math.random(); return v; }};
  // the Concierge: kept at once (seen by the next poll), answered nine seconds later
  env.onAct = (what) => {{
    const kept = stored(p => {{ p.main_chat.push({{ from: "me", text: "Someone to sail with" }}); p.main_busy = true; }});
    env.view = () => kept;
    const done = stored(p => {{ p.main_busy = false; p.main_chat.push({{ from: "agent", text: "Which harbor?" }}); }});
    env.ctx.setTimeout(() => {{ env.view = () => done; }}, 9000);   // and from then on, the server has the answer
    return {{ delay: 9000, body: done }};
  }};
  env.type("comp-main", "Someone to sail with"); env.click("send-main"); await env.advance(10);
  out.c0 = count("Someone to sail with");
  await env.advance(6000); out.c1 = count("Someone to sail with");   // a poll has brought the kept copy, the answer still to come
  await env.advance(4000); out.c2 = count("Someone to sail with"); out.reply = env.app().split(`bubble agent">Which harbor?<`).length - 1;
  // a chat with a match
  env.click("nav-found"); await env.advance(10); env.click("frow-{iid}"); await env.advance(10);
  const thread = p => {{ for (const l of p.listings) for (const i of l.intros || []) if (i.intro_id === "{iid}") return i; }};
  env.onAct = (what) => {{
    const kept = stored(p => {{ const i = thread(p); i.thread = (i.thread || []).concat([{{ mine: true, text: "Fair winds", at: new Date().toISOString(), reactions: [] }}]); }});
    env.view = () => kept;
    return {{ delay: 9000, body: kept }};
  }};
  env.type("comp-{iid}", "Fair winds"); env.click("send-{iid}"); await env.advance(10);
  out.t0 = count("Fair winds");
  await env.advance(6000); out.t1 = count("Fair winds");
  await env.advance(4000); out.t2 = count("Fair winds");""", view)
        self.assertEqual((out["c0"], out["c1"], out["c2"], out["reply"]), (1, 1, 1, 1))
        self.assertEqual((out["t0"], out["t1"], out["t2"]), (1, 1, 1))

    def test_the_phone_layout_at_375(self):
        out = self.run_page("""out.html = env.app();""", self.ada, width=375)
        html = out["html"]
        self.assertIn('class="phone-app"', html)
        self.assertIn('class="tabbar"', html)
        self.assertIn(">Belong.<", html.replace('<span class="dot" aria-label="needs you"></span>', ""))
        self.assertIn(">Found.<", html.replace('<span class="dot" aria-label="needs you"></span>', ""))
        self.assertNotIn("app-rail", html)
        self.assertLessEqual(len(PRIMARY.findall(html)), 1)

    def test_the_dashboard_starts_light_whatever_the_system_says_and_dark_is_the_persons_choice(self):
        """With the system asking for dark (the stand-in's matchMedia says yes to prefers-color-scheme: dark), the
        dashboard is light all the same, until the person presses the button; the choice is kept for next time."""
        system_dark = ('const mm0 = env.ctx.window.matchMedia; env.ctx.window.matchMedia = q => '
                       '/prefers-color-scheme: dark/.test(q) ? { matches: true, addEventListener() {} } : mm0(q);')
        out = self.run_page("""out.media = env.ctx.window.matchMedia("(prefers-color-scheme: dark)").matches;
  out.first = env.ctx.window.document.documentElement.dataset.theme;
  env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.label = env.page().match(/id="theme-btn" aria-label="([^"]*)"/)[1];
  env.click("theme-btn"); await env.advance(10);
  out.after = env.ctx.window.document.documentElement.dataset.theme; out.kept = env.storage.getItem("belong.theme");""", self.ada,
                            extra=system_dark)
        self.assertTrue(out["media"])  # the system says dark
        self.assertEqual(out["first"], "light")
        self.assertEqual(out["label"], "Dark mode")
        self.assertEqual((out["after"], out["kept"]), ("dark", "dark"))
        kept = self.run_page("""out.theme = env.ctx.window.document.documentElement.dataset.theme;""", self.ada,
                             extra=system_dark + ' env.storage.setItem("belong.theme", "dark");')
        self.assertEqual(kept["theme"], "dark")

    def test_markup_has_no_inline_handlers_and_storage_holds_only_its_three_keys(self):
        out = self.run_page("""env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.a = env.page(); env.click("theme-btn"); await env.advance(10); env.click("page-back"); await env.advance(10);
  env.click("c-pin"); await env.advance(10); out.b = env.page();
  out.keys = [...env.storage._map.keys()].sort();""", self.ada)
        for html in (out["a"], out["b"]):
            self.assertNotRegex(html, r"\son[a-z]+=")
        self.assertLessEqual(set(out["keys"]), {"belong.desk.v3", "belong.theme", "belong.tour"})
        for name in ("app.js", "tour/tour.js"):
            code = (WEB / name).read_text(encoding="utf-8")
            self.assertNotIn("serviceWorker", code)
            # never the browser's notification API (its name, alone or in any use); the plural word is the Concierge's
            # own "Notifications" heading (notifications)
            self.assertNotRegex(code, r"Notification(?!s\b)")
            self.assertNotRegex(code, r"localStorage\.setItem\((?!k, v\)|PREF,)")
        self.assertNotRegex((WEB / "app.html").read_text(encoding="utf-8"), r"<script>(?!</script>)|<script\s+(?!src=)|\son[a-z]+=")

    def test_the_pages_style_only_with_tokens(self):
        # One literal color by the user's choice: the notification dot's pure red (--notify). Everything else is a token.
        for name in ("app.css", "app.js", "tour/tour.js"):
            code = re.sub(r"TRUST\.md #\d+", "", (WEB / name).read_text(encoding="utf-8").replace("--notify: #ff0000", ""))
            self.assertNotRegex(code, r"(?i)rgba?\(|hsla?\(|#[0-9a-f]{3,8}\b(?![\w-])", name)

    def test_an_unchanged_version_skips_the_redraw_and_a_page_from_memory_reads_again(self):
        out = self.run_page("""const app = env.el("app"); let draws = 0;
  const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(app), "innerHTML");
  Object.defineProperty(app, "innerHTML", { get() { return desc.get.call(this); }, set(v) { draws++; desc.set.call(this, v); } });
  await env.advance(6000); out.same = draws;
  env.fire("pageshow", { persisted: true }); out.emptied = env.app(); await env.advance(6000);
  out.gets = env.calls.filter(c => c.url.startsWith("/me/phone")).length;""", self.ada)
        self.assertEqual(out["same"], 0)
        self.assertIn("Loading", out["emptied"])
        self.assertNotIn("Ada", out["emptied"])
        self.assertGreaterEqual(out["gets"], 2)

    def test_a_refused_view_keeps_the_last_good_one_says_so_once_and_keeps_reading(self):
        """TRUST.md #152: a poll or an action Belong answers 500 ("couldn't show that safely") never blanks the page."""
        refused = '{ status: 500, body: { error: "Belong couldn\'t show that safely." } }'
        out = self.run_page(f"""out.before = env.app();
  let n = 0; env.onPhone = () => {{ n++; return {refused}; }};
  env.onAct = () => ({{ status: 500, body: {{ error: "Belong couldn't show that safely." }} }});
  await env.advance(6000); out.toast = env.el("toast").textContent;
  await env.advance(10000); out.during = env.app(); out.refusedGets = n; out.quiet = env.el("toast").textContent;
  await env.ctx.window.BelongApp.act("app_opened", {{}}); out.afterAct = env.app();
  out.actQuiet = env.el("toast").textContent;
  env.onPhone = () => null; await env.advance(6000); out.back = env.app();
  await env.ctx.window.BelongApp.act("app_opened", {{}}); out.actToast = env.el("toast").textContent;""", self.ada)
        self.assertIn("Ada", out["before"])
        self.assertIn("Ada", out["during"])  # the last good view stays
        self.assertNotIn("Loading", out["during"])
        self.assertGreaterEqual(out["refusedGets"], 2)  # it keeps reading
        self.assertIn("Your page couldn't be updated just now.", out["toast"])
        self.assertNotIn("safely", out["toast"])
        self.assertEqual(out["quiet"], "")  # said once, not on every poll
        self.assertIn("Ada", out["afterAct"])  # an action whose view is refused keeps the last good one too
        self.assertEqual(out["actQuiet"], "")
        self.assertIn("Ada", out["back"])
        self.assertIn("Your page couldn't be updated just now.", out["actToast"])  # said again after a good view

    def test_a_refused_first_view_is_read_again_until_it_comes(self):
        out = self.run_page("""out.first = env.app(); out.toast = env.el("toast").textContent;
  env.onPhone = () => null; await env.advance(6000); out.later = env.app();""", self.ada,
                            extra='env.onPhone = () => ({ status: 500, body: { error: "Belong couldn\'t show that safely." } });')
        self.assertIn("Loading", out["first"])  # never an empty page
        self.assertIn("Your page couldn't be updated just now.", out["toast"])
        self.assertIn("Ada", out["later"])


class TheChat(_Page, unittest.TestCase):
    """The page opens on one chat with the person's agent (the owner's choice); the dashboard is a menu item away and
    shows the same account. Cards draw inline here: a desktop window too narrow for the panel beside the chat
    (TheSidePanel has the wide one)."""
    WIDTH = 1100
    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    def test_the_page_opens_on_the_chat_on_every_layout_and_never_offers_the_tour(self):
        for width in (1440, 375):
            with self.subTest(width=width):
                out = self.run_page("""await env.advance(500); out.html = env.app();
  out.tour = !!env.ctx.window.BelongTour.active || !!env.el("tour-card");""", self.ada, width=width, seen=False)
                html = out["html"]
                self.assertIn('id="chat-main"', html)
                self.assertIn('id="comp-main"', html)
                # The far-left rail stays at desktop widths, with neither tab current.
                self.assertEqual("app-rail" in html, width >= 1024)
                self.assertNotIn('aria-current="page"', html)
                self.assertNotIn('class="tabbar"', html)
                self.assertFalse(out["tour"])
                self.assertNotIn(self.canary["Bea"], html)

    def test_a_reply_a_poll_brings_first_frees_the_composer_for_the_next_message(self):
        # Belong keeps the message and answers it before the send's own answer comes back (a slow request): once a read
        # has brought the reply, the next message goes at once, the same words or others, on every layout and chat
        # style; the first one's late answer neither holds the next one back nor puts anything back in the box.
        for width, style, second in ((1440, "hybrid", "What changed today?"), (375, "hybrid", "Show my receipts"),
                                     (1440, "messenger", "Show my receipts"), (375, "messenger", "What changed today?")):
            with self.subTest(width=width, style=style, second=second):
                out = self.run_page(f"""
  const stored = (f) => {{ const v = JSON.parse(JSON.stringify(env.view())); f(v.phone); v.version = "v" + Math.random(); return v; }};
  env.onAct = (what, body) => {{
    if (what !== "main_message") return {{}};
    const kept = stored(p => {{ p.main_chat.push({{ from: "me", text: body.text }}); p.main_busy = true; }});
    env.view = () => kept;
    env.ctx.setTimeout(() => {{ const done = stored(p => {{ p.main_busy = false; p.main_chat.push({{ from: "agent", text: "Answered: " + body.text }}); }}); env.view = () => done; }}, 3000);
    return {{ delay: 20000, get body() {{ return env.view(); }} }};   // its own answer, long after the reply is kept
  }};
  const sent = () => env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text);
  env.type("comp-main", "What changed today?"); env.click("send-main"); await env.advance(8000);
  out.reply = env.app().includes("Answered: What changed today?");
  out.free = !env.el("send-main").hasAttribute("disabled");
  env.type("comp-main", {json.dumps(second)}); env.click("send-main"); await env.advance(10);
  out.sent = sent(); out.box = env.el("comp-main").value;
  await env.advance(40000);
  out.after = [env.el("comp-main").value, env.el("send-main").hasAttribute("disabled"), env.app().includes("Answered: " + {json.dumps(second)})];""",
                                    self.ada, width=width, extra=f'env.storage.setItem("belong.chatStyle", {json.dumps(style)});')
                self.assertTrue(out["reply"])
                self.assertTrue(out["free"])
                self.assertEqual(out["sent"], ["What changed today?", second])
                self.assertEqual(out["box"], "")
                self.assertEqual(out["after"], ["", False, True])

    def test_on_the_chat_the_rail_has_no_tabs_and_its_own_button_opens_the_menu(self):
        out = self.run_page("""out.before = env.app(); env.click("menu-btn"); await env.advance(10);
  out.items = [...env.ctx.document.querySelectorAll(".app-rail .menu [role=menuitem]")].map(b => b.id);
  out.top = !!env.ctx.document.querySelector(".chat-top");
  env.click("mi-dashboard"); await env.advance(10);
  out.tabs = !!env.el("nav-belong") && !!env.el("nav-found"); out.chat = !!env.el("chat-main");""", self.ada, width=1440)
        self.assertNotIn('id="nav-belong"', out["before"])
        self.assertNotIn('id="nav-found"', out["before"])
        self.assertIn('class="rail-me"', out["before"])
        self.assertFalse(out["top"])
        self.assertIn("mi-dashboard", out["items"])
        self.assertTrue(out["tabs"])  # the dashboard keeps its tabs
        self.assertFalse(out["chat"])

    def test_the_rails_own_button_draws_their_chosen_profile_icon_and_nobody_elses(self):
        phone = {**json.loads(json.dumps(self.ada)), "avatar": "rings"}
        out = self.run_page("""out.me = env.el("menu-btn").innerHTML; out.html = env.app();""", phone, width=1440)
        self.assertIn('class="monogram av-rings"', out["me"])
        # Their own button and their own profiles alone (a listing's, Your info's): never anyone else's icon.
        own = out["html"].count('class="monogram lg av-rings"')
        self.assertEqual(out["html"].count("av-rings"), 1 + own)

    def test_receipts_open_from_settings_and_account_opens_in_a_new_tab(self):
        out = self.run_page("""env.click("menu-btn"); await env.advance(10);
  const a = env.el("mi-account"); out.account = [a.tagName, a.getAttribute("href"), a.getAttribute("target"), a.getAttribute("rel"), a.textContent.trim(), !!a.querySelector("svg")];
  out.receiptsInMenu = !!env.el("mi-receipts");
  env.click("mi-settings"); await env.advance(10); env.click("set-receipts"); await env.advance(10);
  out.title = (env.el("h-page") || {}).textContent;
  env.click("page-back"); await env.advance(10);
  out.back = [(env.el("h-page") || {}).textContent, env.ctx.document.activeElement && env.ctx.document.activeElement.id];""", self.ada)
        self.assertEqual(out["account"], ["A", "/account", "_blank", "noopener", "Account, opens in a new tab", True])
        self.assertFalse(out["receiptsInMenu"])
        self.assertEqual(out["title"], "Receipts")
        self.assertEqual(out["back"], ["Settings", "set-receipts"])  # back from receipts returns to Settings

    def test_the_menu_switches_to_the_dashboard_and_back_keeping_the_account(self):
        lid = self.lids["Ada"]
        out = self.run_page("""env.click("menu-btn"); await env.advance(10);
  out.items = [...env.ctx.document.querySelectorAll(".menu [role=menuitem]")].map(b => b.id);
  env.click("mi-dashboard"); await env.advance(10);
  out.dash = env.app().includes("app-rail") && !env.el("chat-main");
  env.click("user-chip"); await env.advance(10); out.back = !!env.el("mi-chat");
  env.click("mi-chat"); await env.advance(10); out.chat = !!env.el("chat-main");""", self.ada)
        self.assertEqual(out["items"], ["mi-profile", "mi-settings", "mi-dashboard", "mi-account", "mi-logout"])
        self.assertTrue(out["dash"])
        self.assertTrue(out["back"])
        self.assertTrue(out["chat"])

    def test_a_listing_the_agent_opens_shows_as_one_card_that_opens_in_place(self):
        lid = self.lids["Ada"]
        out = self.run_page(f"""
  const v = JSON.parse(JSON.stringify(env.view())); v.version = "v9";
  v.phone.main_chat.push({{ from: "me", text: "Change my rowing listing" }}, {{ from: "agent", text: "Done.", listings: ["{lid}"] }},
                         {{ from: "me", text: "And again" }}, {{ from: "agent", text: "Done again.", listings: ["{lid}"] }});
  env.onAct = () => {{ env.view = () => v; return {{ body: v }}; }};
  env.type("comp-main", "Change my rowing listing"); env.click("send-main"); await env.advance(50);
  out.sent = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body);
  const h = env.app(); out.cards = h.split('class="card chat-card"').length - 1;
  out.after = h.indexOf("chat-card") > h.indexOf("Done again.");
  out.chat = !!env.el("chat-main");
  out.introsBefore = h.split('data-intro="i0000"').length - 1;
  env.click("cl-open-{lid}"); await env.advance(10);
  const o = env.app();
  out.open = {{ chat: !!env.el("chat-main") && !!env.el("comp-main"), dash: o.includes("pane-profile"), more: !!env.el("cl-more-{lid}"),
    expanded: env.el("cl-open-{lid}").getAttribute("aria-expanded"),
    intros: o.split('data-intro="i0000"').length - 1, inCard: !!env.el("cl-more-{lid}").querySelector('[data-intro="i0000"]') }};
  env.change("cl-close-{lid}", true); await env.advance(10);
  env.change("cl-active-{lid}", false); await env.advance(10);
  env.click("cl-del-{lid}"); await env.advance(10); out.confirm = !!env.el("cl-del-go-{lid}") && env.app().includes("Delete this listing?");
  env.click("cl-del-cancel-{lid}"); await env.advance(10); out.cancelled = !env.el("cl-del-go-{lid}") && !!env.el("cl-del-{lid}");
  env.click("cl-del-{lid}"); await env.advance(10); env.click("cl-del-go-{lid}"); await env.advance(10);
  out.posts = env.calls.filter(c => c.method === "POST" && !/main_message|app_opened/.test(c.url)).map(c => [c.url, c.body]);
  out.still = !!env.el("chat-main");""", self.ada)
        self.assertEqual(out["sent"], [{"text": "Change my rowing listing", "context": None}])
        self.assertEqual(out["cards"], 1)          # once, under the latest reply that names it
        self.assertTrue(out["after"])
        self.assertTrue(out["chat"])               # a listing from the chat never switches screens by itself
        self.assertEqual(out["introsBefore"], 1)
        # Open unfolds the card where it is: its matches (the match now inside it, still once) and its settings.
        self.assertEqual(out["open"], {"chat": True, "dash": False, "more": True, "expanded": "true", "intros": 1, "inCard": True})
        self.assertTrue(out["confirm"])
        self.assertTrue(out["cancelled"])
        self.assertEqual(out["posts"], [["/me/do/set_prefs", {"listing_id": lid, "close": True}],
                                        ["/me/do/set_active", {"listing_id": lid, "active": False}],
                                        ["/me/do/delete_listing", {"listing_id": lid}]])
        self.assertTrue(out["still"])

    # Each open item renders once, under the latest entry that refers to it, else at the end (chatItems).
    COUNT = """const keys = [...env.ctx.document.querySelectorAll("[data-chat-item]")].map(e => e.getAttribute("data-chat-item"));
  out.keys = keys; out.once = new Set(keys).size === keys.length;"""

    def test_a_match_notice_shows_its_match_card_once_and_its_buttons_post_decide(self):
        out = self.run_page(f"""{self.COUNT}
  const h = env.app(); out.under = h.indexOf('data-chat-item="intro:i0000"') > h.indexOf("Belong found someone for this listing.");
  out.atEnd = !!env.ctx.document.querySelector(".chat-open");
  out.buttons = [env.el("cyes-i0000").textContent, env.el("cno-i0000").textContent];
  env.click("cno-i0000"); await env.advance(1500);
  env.click("cyes-i0000"); await env.advance(1500);
  out.posts = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);
  out.html = env.app();""", self.ada)
        self.assertEqual(out["keys"], ["intro:i0000"])
        self.assertTrue(out["once"])
        self.assertTrue(out["under"])
        self.assertFalse(out["atEnd"])
        self.assertEqual(out["buttons"], ["Say yes", "Not now"])
        # Not now goes after its blink; pressing again meanwhile does nothing more than one answer each.
        self.assertEqual(out["posts"][0], {"intro_id": "i0000", "yes": False})
        self.assertNotIn(self.canary["Bea"], out["html"])

    def test_a_match_said_yes_to_keeps_its_card_with_its_live_status(self):
        view = json.loads(json.dumps(self.ada))
        out = self.run_page("""const v = JSON.parse(JSON.stringify(env.view()));
  env.onAct = (name) => { v.version = "v" + Math.random(); v.phone.listings[0].intros[0].status = "waiting"; env.view = () => v; return { body: v }; };
  env.click("cyes-i0000"); await env.advance(1500);
  out.post = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);
  out.html = env.app();""", view)
        self.assertEqual(out["post"], [{"intro_id": "i0000", "yes": True}])
        self.assertIn("Waiting on the other person", out["html"])
        self.assertIn('data-chat-item="intro:i0000"', out["html"])

    def test_an_item_with_nothing_referring_to_it_still_shows_once_at_the_end(self):
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        l["chat"] = l["chat"][:1]  # its opening line alone, which belongs to its own chat: nothing in the log is about it
        out = self.run_page(f"""{self.COUNT}
  const end = env.ctx.document.querySelector(".chat-open");
  out.inEnd = !!end && !!end.querySelector('[data-intro="i0000"]');
  out.last = env.app().lastIndexOf("bubble agent") < env.app().indexOf("chat-open");""", view)
        self.assertEqual(out["keys"], ["intro:i0000"])
        self.assertTrue(out["inEnd"])
        self.assertTrue(out["last"])

    def begun_draft(self, asks):
        """Ada's view with a second listing begun in the chat and no profile yet (no place said), its agent's questions
        on it (asks) or none."""
        view = json.loads(json.dumps(self.ada))
        l = json.loads(json.dumps(view["listings"][0]))
        lid = l["id"] + "d"
        draft = l["draft"]
        draft["fields"] = [f for f in draft["fields"] if f["key"] not in ("city", "country")]
        if asks:
            draft["ask_first"] = asks
        l.update(id=lid, n=l["n"] + 1, title="", listed=False, active=False, has_profile=False, intros=[], followups=[],
                 offers=[], show_requests=[], chat=[{"from": "main", "text": "A sailing crew"}], draft=draft)
        view["listings"].append(l)
        view["chat_seq"]["listings"][lid] = [1]
        view["main_chat"].append({"from": "agent", "text": "Started.", "listings": [lid]})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] or [0]) + 1)
        return view, lid

    def test_finish_later_keeps_the_draft_on_their_listings_and_it_opens_its_chat_again(self):
        # The agent's questions on a draft with no profile come with Finish later and Cancel listing (no skip on the
        # phone). Finish later lands on their listings with the draft there, and it opens its chat again; Cancel listing
        # deletes it through the same path as Delete listing. Neither is coral.
        view, lid = self.begun_draft(["Which days suit you?"])
        for width, opener in ((1100, f"row-{lid}"), (375, f"lc-{lid}")):
            with self.subTest(width=width):
                out = self.run_page(f"""
  const h = env.app(); out.asks = h.includes("Which days suit you?"); out.skip = h.includes("Skip questions");
  out.later = !!env.el("later-{lid}") && !!env.el("cancel-{lid}");
  out.primary = [env.el("later-{lid}"), env.el("cancel-{lid}")].map(b => b.getAttribute("class"));
  env.click("later-{lid}"); await env.advance(10);
  out.chat = !!env.el("chat-main"); out.row = !!env.el("{opener}");
  env.click("{opener}"); await env.advance(10);
  out.drafting = !!env.el("comp-main");
  out.opened = env.calls.filter(c => c.url === "/me/do/open_listing").map(c => c.body);""", view, width=width)
                self.assertTrue(out["asks"])
                self.assertFalse(out["skip"])
                self.assertTrue(out["later"])
                self.assertTrue(all(re.search(r"\b(secondary|ghost)\b", c) for c in out["primary"]), out["primary"])
                self.assertFalse(out["chat"])
                self.assertTrue(out["row"])
                self.assertTrue(out["drafting"])
                self.assertEqual(out["opened"], [{"listing_id": lid}])
        out = self.run_page(f"""env.click("cancel-{lid}"); await env.advance(10);
  out.posts = env.calls.filter(c => c.url === "/me/do/delete_listing").map(c => c.body);""", view)
        self.assertEqual(out["posts"], [{"listing_id": lid}])

    def test_a_begun_draft_whose_questions_went_is_still_on_their_listings(self):
        # The vanished draft: once its questions are gone (answered, said to go ahead) and it still has no profile, the
        # chat holds no item of it, and the listings must still show it, never only while its chat is open.
        view, lid = self.begun_draft(None)
        for width, opener in ((1100, f"row-{lid}"), (375, f"lc-{lid}")):
            with self.subTest(width=width):
                out = self.run_page(f"""env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  if (env.el("tab-belong")) {{ env.click("tab-belong"); await env.advance(10); }}
  out.row = !!env.el("{opener}");""", view, width=width)
                self.assertTrue(out["row"])

    def test_a_begun_draft_is_on_a_phones_listings_after_a_refresh(self):
        # Opened again with a draft under way (no profile yet): the phone's dashboard lists it, and it opens its chat.
        view, lid = self.begun_draft(["Which days suit you?"])
        view["listings"], view["current"] = [l for l in view["listings"] if l["id"] == lid], lid
        steps = f"""env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  out.empty = env.app().includes("No listings"); out.row = !!env.el("lc-{lid}");
  if (out.row) {{ env.click("lc-{lid}"); await env.advance(10); out.chat = !!env.el("comp-main"); }}"""
        out = self.run_page(steps, view, width=375)
        self.assertEqual(out, {"empty": False, "row": True, "chat": True})
        # Remove the rule (a draft under way left off the phone's list, and still under way there) and it is gone.
        app = (WEB / "app.js").read_text(encoding="utf-8")
        for new, old in (('listings().filter(onList).sort((a, b) => b.n - a.n)',
                          'listings().filter(l => onList(l) && !(ui.drafting && ui.drafting.lid === l.id))'),
                         ('if (ui.mode === "chat" || !isDesk()) park();', 'if (ui.mode === "chat") park();')):
            self.assertEqual(app.count(new), 1)
            app = app.replace(new, old)
        self.assertEqual(self.run_page(steps, view, width=375, app_js=app), {"empty": True, "row": False})
        # On a computer its chat is open beside the column, which never says there are no listings.
        out = self.run_page("""env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  out.empty = env.app().includes("No listings"); out.chat = !!env.el("comp-main");
  out.row = !!env.el("row-%s"); env.click("c-min"); await env.advance(10);
  out.closed = !env.el("comp-main"); out.listed = !!env.el("row-%s");""" % (lid, lid), view, width=1100)
        self.assertEqual(out, {"empty": False, "chat": True, "row": False, "closed": True, "listed": True})

    def test_question_cards_post_answer_in_the_wardens_words(self):
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        lid = l["id"]
        l["followups"] = [
            {"question_id": "q-yn", "question_text": "Would you also meet online?", "answer": {"type": "yes_no"}},
            {"question_id": "q-age", "question_text": "What ages would you like to meet?", "answer": {"type": "age_range"}},
            {"question_id": "broaden", "question_text": "Include close matches?", "answer": {"type": "yes_no"}}]
        l["wants"] = {"default": [30, 40]}
        l["chat"].append({"from": "agent", "text": "Belong has 3 questions for this listing.", "notice": "question", "count": 3})
        view["chat_seq"]["listings"][lid].append(view["chat_seq"]["listings"][lid][-1] + 1)
        k = f"{lid}-q-age"
        out = self.run_page(f"""{self.COUNT}
  const h = env.app();
  out.under = ["Would you also meet online?", "What ages would you like to meet?", "Include close matches?"].map(t => h.indexOf(t) > h.indexOf("Belong has 3 questions"));
  const yes = [...env.ctx.document.querySelectorAll('[data-q="q-yn"]')].find(b => b.textContent === "Yes"); yes.click(); await env.advance(10);
  env.el("fu-min-{k}").value = "28"; env.el("fu-max-{k}").value = "45";
  env.ctx.document.querySelector('[data-act="answer-ages"]').click(); await env.advance(10);
  env.click("br-no-{lid}"); await env.advance(10);
  out.posts = env.calls.filter(c => c.url === "/me/do/answer").map(c => c.body);""", view)
        self.assertTrue(out["once"])
        self.assertEqual(sorted(out["keys"]), sorted(["intro:i0000", f"q:{lid}:q-yn", f"q:{lid}:q-age", f"q:{lid}:broaden"]))
        self.assertEqual(out["under"], [True, True, True])
        self.assertEqual(out["posts"], [
            {"listing_id": lid, "question_id": "q-yn", "answer": {"yes": True}},
            {"listing_id": lid, "question_id": "q-age", "answer": {"min": 28, "max": 45}},
            {"listing_id": lid, "question_id": "broaden", "answer": {"yes": False}}])

    def test_the_question_about_opportunities_has_yes_and_no_that_post_its_answer(self):
        view = json.loads(json.dumps(self.ada))
        view["main_chat"].append({"from": "agent", "text": "Would you like opportunities?", "ask": True})
        view["chat_seq"]["main"].append(view["chat_seq"]["main"][-1] + 10 ** 9)
        view["asking"] = "a word of theirs"
        for yes in (True, False):
            with self.subTest(yes=yes):
                out = self.run_page(f"""{self.COUNT}
  const h = env.app(); out.under = h.indexOf('data-chat-item="ask"') > h.indexOf("Would you like opportunities?");
  out.words = [env.el("ask-yes").textContent, env.el("ask-no").textContent];
  env.click("{'ask-yes' if yes else 'ask-no'}"); await env.advance(10);
  out.posts = env.calls.filter(c => c.url === "/me/do/opportunity_ask").map(c => c.body);""", view)
                self.assertTrue(out["once"])
                self.assertIn("ask", out["keys"])
                self.assertTrue(out["under"])
                self.assertEqual(out["words"], ["Yes, show me", "No thanks"])
                self.assertEqual(out["posts"], [{"yes": yes}])

    def test_opportunity_cards_ask_what_is_missing_then_post_take_or_dismiss(self):
        view = json.loads(json.dumps(self.ada))
        view["tab"]["opportunities"] = True
        view["opportunities"] = [{"id": "op1", "category": "a word", "missing": ["Shift"],
                                  "view": {"fields": {"first_name": "Cy", "seeking": "a night porter",
                                                      "them:shift": {"values": ["Mornings", "Evenings"]}},
                                           "reason": "You both show Bergen."}}]
        out = self.run_page(f"""{self.COUNT}
  out.before = env.el("opp-take-op1").disabled;
  env.click("opp-pick-op1-0-1"); await env.advance(10);
  out.after = env.el("opp-take-op1").disabled; out.on = env.el("opp-pick-op1-0-1").getAttribute("aria-pressed");
  env.click("opp-take-op1"); await env.advance(10);
  env.click("opp-no-op1"); await env.advance(10);
  out.posts = env.calls.filter(c => /opportunity/.test(c.url)).map(c => [c.url, c.body]);""", view)
        self.assertTrue(out["once"])
        self.assertIn("opp:op1", out["keys"])
        self.assertEqual((out["before"], out["after"], out["on"]), (True, False, "true"))
        self.assertEqual(out["posts"], [["/me/do/take_opportunity", {"id": "op1", "answers": {"shift": "Evenings"}}],
                                        ["/me/do/dismiss_opportunity", {"id": "op1"}]])

    def test_interested_says_a_match_went_out_only_when_one_did(self):
        view = json.loads(json.dumps(self.ada))
        view["tab"]["opportunities"] = True
        view["opportunities"] = [{"id": "op1", "category": "a word", "missing": [],
                                  "view": {"fields": {"first_name": "Cy", "seeking": "a night porter"}, "reason": ""}}]
        for sent in (True, False):
            with self.subTest(sent=sent):
                out = self.run_page(f"""const v = JSON.parse(JSON.stringify(env.view()));
  env.onAct = () => {{ v.version = "v" + Math.random(); v.phone.opportunities = [];
    const made = JSON.parse(JSON.stringify(v.phone.listings[0])); made.id = "lnew"; made.chat = made.chat.slice(0, 1);
    made.intros = {'[{ ...made.intros[0], intro_id: "i9", status: "waiting" }]' if sent else '[]'};
    v.phone.listings.push(made); env.view = () => v; return {{ body: v }}; }};
  env.click("opp-take-op1"); await env.advance(10);
  out.toast = env.el("toast").textContent;""", view)
                self.assertIn("Match sent with your yes" if sent else "Listing made from your info.", out["toast"])
                if not sent:
                    self.assertNotIn("Match sent", out["toast"])

    def test_a_listing_a_notice_is_about_has_its_card_and_settings_in_the_chat(self):
        """A listing no reply of the agent named (made on the dashboard) still shows once under its latest notice, and
        opens in place to its close matches switch."""
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        lid = l["id"]
        view["main_chat"] = [m for m in view["main_chat"] if lid not in (m.get("listings") or [])]
        l["chat"].append({"from": "agent", "text": "Belong turned on close matches.", "notice": "close", "count": 1})
        view["chat_seq"]["listings"][lid].append(view["chat_seq"]["listings"][lid][-1] + 1)
        out = self.run_page(f"""const h = env.app(); out.cards = h.split('class="card chat-card"').length - 1;
  out.under = h.indexOf("chat-card") > h.indexOf("Belong turned on close matches.");
  env.click("cl-open-{lid}"); await env.advance(10);
  out.close = !!env.el("cl-close-{lid}"); out.chat = !!env.el("chat-main");""", view)
        self.assertEqual(out["cards"], 1)
        self.assertTrue(out["under"])
        self.assertTrue(out["close"])
        self.assertTrue(out["chat"])

    def test_the_suggestion_starts_through_the_agent_or_goes(self):
        view = json.loads(json.dumps(self.ada))
        view["suggestion"] = {"seeking": "a night porter", "city": "Bergen"}
        out = self.run_page(f"""{self.COUNT}
  out.text = env.app().includes("A night porter is wanted in Bergen.");
  env.click("suggest-start"); await env.advance(10); env.click("suggest-no"); await env.advance(10);
  out.posts = env.calls.filter(c => /suggest/.test(c.url)).map(c => [c.url, c.body]); out.chat = !!env.el("chat-main");""", view)
        self.assertTrue(out["once"])
        self.assertIn("suggest", out["keys"])
        self.assertTrue(out["text"])
        self.assertEqual(out["posts"], [["/me/do/suggest_ask", {}], ["/me/do/dismiss_suggestion", {}]])
        self.assertTrue(out["chat"])

    # The agent's cards (main_chat "cards": a fixed kind and an id of their own; main_agent.show_card): each draws
    # from the current view under the latest reply that refers to it, once.
    def with_reply(self, *replies):
        view = json.loads(json.dumps(self.ada))
        for text, cards in replies:
            view["main_chat"].append({"from": "agent", "text": text, "cards": cards})
            view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        return view

    def connected_view(self):
        """Ada's view once she and Bea both said yes and Bea wrote, with a reply showing that match (its chat inline)."""
        s, slots, canary, lids = world()
        try:
            a, b = slots["Ada"], slots["Bea"]
            iid = s.slots[a].listing(lids["Ada"]).intro_ids[0]
            s.decide(a, iid, True)
            s.decide(b, iid, True)
            s.send_message(b, iid, "Hello from the harbor")
            view = app_view(s, a)
        finally:
            s.store.close()
        view["main_chat"].append({"from": "agent", "text": "Here's your chat with Bea.", "cards": [{"kind": "match", "id": iid}]})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        return view, iid, canary

    def test_the_chat_in_a_match_card_pops_out_into_a_window_of_its_own(self):
        """The inline chat's header has a ghost icon button that opens that chat in a window sized for a chat, at the
        same-origin /chat/<id>, from the click alone (nothing sent to Belong); with the popup blocked, its link opens
        the chat as links do."""
        view, iid, _ = self.connected_view()
        out = self.run_page(f"""const opened = []; let give = {{ focus() {{}} }};
  env.ctx.window.open = (url, name, features) => {{ opened.push([url, name, features]); return give; }};
  const b = env.el("cpop-{iid}");
  out.html = b ? b.outerHTML : null; out.inThread = !!(b && b.closest("[data-chat-thread]"));
  const before = env.calls.length;
  out.followed = b.click(); await env.advance(10);
  out.sent = env.calls.slice(before).map(c => c.method + " " + c.url);
  give = null; out.blockedFollowed = env.el("cpop-{iid}").click(); await env.advance(10);
  out.opened = opened;""", view)
        html = out["html"]
        self.assertIsNotNone(html)
        self.assertTrue(out["inThread"])
        self.assertIn('aria-label="Open chat in a new window"', html)
        self.assertIn('title="Open chat in a new window"', html)
        self.assertIn(f'href="/chat/{iid}"', html)
        self.assertIn('class="icon-sq chat-pop"', html)  # a quiet icon button, never a coral one
        self.assertNotIn("btn", html)
        self.assertEqual(out["opened"][0][0], f"/chat/{iid}")
        self.assertIn("popup", out["opened"][0][2])
        self.assertFalse(out["followed"])  # opened as a window, so the link itself isn't followed too
        self.assertEqual(out["sent"], [])  # the click sends nothing to Belong
        self.assertEqual(len(out["opened"]), 2)
        self.assertTrue(out["blockedFollowed"])  # blocked: the plain link opens it

    def test_the_chat_window_shows_only_that_chat_live_and_sends_from_there(self):
        view, iid, canary = self.connected_view()
        out = self.run_page(f"""out.html = env.app(); out.title = env.ctx.document.title;
  out.opened = env.calls.filter(c => c.url === "/me/do/app_opened").length;
  env.type("comp-{iid}", "See you at the pier"); env.click("send-{iid}"); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/message").map(c => c.body);
  {{ const v = JSON.parse(JSON.stringify(env.view())); for (const l of v.phone.listings) for (const i of l.intros) if (i.intro_id === "{iid}") i.thread.push({{ mine: false, text: "Great, at noon", at: "2026-12-05T12:00:00+00:00", reactions: [] }});
    v.version = "v2"; env.view = () => v; }}
  const polls = env.calls.filter(c => c.url.startsWith("/me/phone")).length;
  await env.advance(6000);
  out.polled = env.calls.filter(c => c.url.startsWith("/me/phone")).length > polls;
  out.later = env.app();""", view, pathname=f"/chat/{iid}")
        html = out["html"]
        self.assertIn("Hello from the harbor", html)
        self.assertIn('class="pop-chat"', html)
        self.assertNotIn("Here's your chat with Bea.", html)  # nothing of the main chat
        self.assertNotIn('id="comp-main"', html)
        self.assertNotIn("cpop-", html)  # no pop-out inside the window itself
        self.assertNotIn(canary["Bea"], html)
        self.assertEqual(out["title"], "Bea on Belong")
        self.assertEqual(out["opened"], 0)
        self.assertEqual(out["sent"], [{"intro_id": iid, "text": "See you at the pier"}])
        self.assertTrue(out["polled"])
        self.assertIn("Great, at noon", out["later"])
        gone = self.run_page("out.html = env.app();", view, pathname="/chat/i9999")
        self.assertIn("This chat isn't available.", gone["html"])
        self.assertNotIn("Hello from the harbor", gone["html"])

    def test_a_reply_with_a_profile_card_draws_the_profile_once_under_the_latest_reply(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here it is again.", [{"kind": "profile", "id": None}]))
        view["info"] = [{"key": "city", "label": "City", "values": ["Bergen"], "visibility": "shown", "sensitive": False},
                        {"key": "me:allergy", "label": "Allergy", "values": ["pollen"], "visibility": "hidden", "sensitive": False}]
        out = self.run_page(f"""{self.COUNT}
  const h = env.app(); out.under = h.indexOf('data-chat-item="profile"') > h.indexOf("Here it is again.");
  out.profiles = h.split('class="card md main-profile"').length - 1;
  out.hidden = h.includes("Used for matching, never shown"); out.city = h.includes("I live in");
  env.click("w-me-city"); await env.advance(10); out.editing = !!env.el("edit-input");""", view)
        self.assertTrue(out["once"])
        self.assertEqual(out["keys"].count("profile"), 1)
        self.assertEqual(out["profiles"], 1)
        self.assertTrue(out["under"])
        self.assertTrue(out["hidden"])  # hidden items in the fixed look
        self.assertTrue(out["city"])
        self.assertTrue(out["editing"])  # editable as on the Profile page

    def test_the_profile_shows_the_age_band_and_keeps_the_birthday_in_the_hidden_band(self):
        """The age band is what listings show of their age; the birthday is never shown to anyone (TRUST.md #137), so
        the profile draws it with what is hidden, never among the shown facts."""
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        view["age_band"], view["birthday"], view["info"] = "40-49", "1985-11-20", []
        out = self.run_page("""const h = env.app(); const facts = h.indexOf('<div class="facts">'), band = h.indexOf('class="hidden-band"', facts);
  out.band = band; out.born = h.indexOf("Birthday", facts); out.facts = facts;
  out.seg = h.slice(out.facts, band);""", view)
        self.assertGreater(out["band"], -1)
        self.assertGreater(out["born"], out["band"])  # the birthday sits in the hidden band
        self.assertIn(">Age<", out["seg"])  # the age band is a shown fact
        self.assertIn("40\u201349", out["seg"])

    def test_the_profile_shows_the_public_badges_they_hold_and_how_each_was_proven(self):
        """A public badge they hold is on their own profile with how it was proven, in Belong's fixed words; one they
        only applied for is not (one that closed never reaches the page at all; even if it did, it isn't shown)."""
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        apps = [{"ref": "0123456789ab", "name": "Kite fliers", "state": "held", "proven": "Verified by a public register."},
                {"ref": "ba9876543210", "name": "Harbor pilots", "state": "proof"},
                {"ref": "aaaaaaaaaaaa", "name": "Glass blowers", "state": "closed"}]
        view["badges"] = {**(view.get("badges") or {}), "applications": apps}
        out = self.run_page("""const h = env.app(); const top = h.indexOf('class="profile-top"'), facts = h.indexOf('<div class="facts">', top);
  out.seg = h.slice(top, facts); out.green = /class="badge success held-badge"[^>]*>Kite fliers/.test(out.seg);
  out.label = out.seg.indexOf(">Badges<") > -1;""", view)
        self.assertTrue(out["green"])  # under their name, in green, unlabeled
        self.assertFalse(out["label"])
        self.assertIn("Kite fliers", out["seg"])
        self.assertIn("Verified by a public register.", out["seg"])
        self.assertNotIn("Harbor pilots", out["seg"])
        self.assertNotIn("Glass blowers", out["seg"])

    def test_a_held_badges_note_says_what_it_means_then_how_it_was_verified(self):
        """The hover note of a held badge on their profile: the line Belong's AI wrote once for the badge (the same for
        everyone), then how it was verified in fixed words (TRUST.md #153)."""
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        apps = [{"ref": "0123456789ab", "name": "Bee keepers", "state": "held",
                 "about": "Keeps honey bees and looks after their hives.", "proven": "Verified by a public register."}]
        view["badges"] = {**(view.get("badges") or {}), "applications": apps}
        out = self.run_page("""const h = env.app(); const t = h.indexOf('class="held-tip"'); out.tip = h.slice(t, h.indexOf("</span></span>", t));""",
                            view)
        self.assertIn("Keeps honey bees and looks after their hives.", out["tip"])
        self.assertLess(out["tip"].index("Keeps honey bees"), out["tip"].index("Verified by a public register."))

    def test_a_badge_card_names_its_checklist_what_a_proof_missed_and_narrower_choices(self):
        """A badge with its own words shows them, never a generic caption: its checklist before anything is sent, what a
        refused proof didn't show in that checklist's words, the plain lapse line; a refusal of a name too broad offers
        the narrower names as buttons on that very reply (no card), and picking one asks for it as their own message
        (TRUST.md #153, #154)."""
        items = ["The rescue body that issued it", "The rescue grade it shows", "A date it is still valid until"]
        due = {"ref": "0123456789ab", "name": "Swift water rescuers", "state": "proof",
               "proof": {"kinds": ["issuer_confirms"], "lapses": True}, "why": None, "until": None,
               "guide": "Send a photo of your rescue technician certificate.", "questions": None, "again": "not_shown",
               "short": None, "late": False, "proven": None, "about": None, "checklist": items, "missing": [items[1]]}
        view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        refusal = ("Belong can't offer that badge because its name is too broad to check one way. A narrower one could "
                   "work instead: Swift water rescuers or Mountain rescuers. Pick one below.")
        view["main_chat"].append({"from": "agent", "text": refusal, "choices": ["Swift water rescuers",
                                                                               "Mountain rescuers"]})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        view["badges"] = {**(view.get("badges") or {}), "applications": [due], "can_apply": True, "can_check": True}
        out = self.run_page(f"""{TheSidePanel.WHERE} look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.due = card("{due['ref']}"); out.items = look().all;
  out.picks = [...D.querySelectorAll("[data-act=badge-choice]")].map(x => x.textContent);
  out.coral = [...D.querySelectorAll("[data-act=badge-choice]")].some(x => x.classList.contains("primary"));
  const ids = [...D.querySelectorAll("[data-act=badge-choice]")].map(x => x.id);
  env.click(ids[1]); await env.advance(20);
  out.sent = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text);""", view)
        for i in items:
            self.assertIn(i, out["due"])
        self.assertIn("It didn&#39;t show: The rescue grade it shows.", out["due"].replace("'", "&#39;"))
        self.assertIn("You&#39;ll renew it when your proof expires, or after a year.", out["due"].replace("'", "&#39;"))
        for generic in ("Proof:", "public register", "Lasts until", "Doesn"):
            self.assertNotIn(generic, out["due"])
        self.assertEqual([k for k in out["items"] if k.startswith("bapp:")], ["bapp:" + due["ref"]])  # none for it
        self.assertEqual(out["picks"], ["Swift water rescuers", "Mountain rescuers"])
        self.assertFalse(out["coral"])
        self.assertEqual(out["sent"], ["I'd like the Mountain rescuers badge."])

    def test_a_badge_proven_by_two_photos_asks_for_each_in_a_slot_of_its_own(self):
        """Two document kinds Belong's review chose to need together (badges.two_slots): the card asks for the document's
        photo and the ID's, each in its own slot, with the number field where it also takes a register, and sends
        nothing until both are added. The same kinds with any one enough keep one photo slot."""
        both = {"ref": "0123456789ab", "name": "Harbor pilots", "state": "proof",
                "proof": {"kinds": ["identity_document", "public_register", "issuer_confirms"], "lapses": True,
                          "together": True},
                "why": None, "until": None, "guide": "Send a photo of your pilot license and a photo of your ID.",
                "questions": None, "again": None, "short": None, "late": False, "proven": None, "about": None,
                "checklist": None, "where": None, "missing": None, "code": None, "sites": None}
        one = {**both, "ref": "ba9876543210", "name": "Kite fliers",
               "proof": {"kinds": ["identity_document", "issuer_confirms"], "lapses": True, "together": False},
               "guide": "Send a photo of your club card."}
        view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [both, one], "can_apply": True, "can_check": True}
        out = self.run_page(f"""{TheSidePanel.WHERE} look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.both = card("{both['ref']}"); out.one = card("{one['ref']}");
  env.click("bproof-{both['ref']}"); await env.advance(20);
  out.sent = env.calls.filter(c => c.url === "/me/proof").length;""", view)
        for words in ("The document that grants it", "Your ID", "Register or license number",
                      f'id="proof-file-{both["ref"]}"', f'id="proof-id-{both["ref"]}"'):
            self.assertIn(words, out["both"])
        self.assertIn("Photo of your proof", out["one"])
        self.assertNotIn(f'proof-id-{one["ref"]}', out["one"])
        self.assertNotIn("Your ID", out["one"])
        self.assertEqual(out["sent"], 0)  # neither photo added: nothing goes
        js = (Path(__file__).parent.parent / "belong" / "web" / "app.js").read_text()
        self.assertIn('"proof-id-photo"', js)
        self.assertIn("id_photo: idPhoto", js)

    def test_a_badge_card_asks_no_id_photo_after_the_id_check(self):
        """Once Belong's ID check verified them (id_checked, TRUST.md #160), a badge that takes an identity document asks
        no photo of it: with the document that grants it needed too, only that photo's slot; with an identity document
        alone, nothing to add, and Send proof goes as it is. Without it, the ID slot stays."""
        both = {"ref": "0123456789ab", "name": "Lighthouse keepers", "state": "proof",
                "proof": {"kinds": ["identity_document", "issuer_confirms"], "lapses": True, "together": True},
                "why": None, "until": None, "guide": "Send a photo of your keeper certificate and your ID.",
                "questions": None, "again": None, "short": None, "late": False, "proven": None, "about": None,
                "checklist": None, "where": None, "missing": None, "code": None, "sites": None, "place": None,
                "place_ask": None, "place_hint": None, "regions": None, "place_state": None, "documents": None,
                "register": None, "id_checked": True}
        alone = {**both, "ref": "ba9876543210", "name": "Adult members",
                 "proof": {"kinds": ["identity_document"], "lapses": False, "together": False},
                 "guide": "Send a photo of your ID."}
        plain = {**both, "ref": "aaaaaaaaaaaa", "name": "Bridge wardens", "id_checked": False}
        view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [both, alone, plain], "can_apply": True,
                          "can_check": True}
        out = self.run_page(f"""{TheSidePanel.WHERE} look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.both = card("{both['ref']}"); out.alone = card("{alone['ref']}"); out.plain = card("{plain['ref']}");
  env.click("bproof-{alone['ref']}"); await env.advance(20);
  out.sent = env.calls.filter(c => c.url === "/me/proof").map(c => c.body);""", view)
        self.assertIn("The document that grants it", out["both"])
        self.assertIn("Your ID check covers your ID.", out["both"])
        self.assertNotIn(f'proof-id-{both["ref"]}', out["both"])
        self.assertNotIn(f'proof-file-{alone["ref"]}', out["alone"])  # an ID alone proves it: nothing to add
        self.assertIn(f'id="bproof-{alone["ref"]}"', out["alone"])
        self.assertIn(f'proof-id-{plain["ref"]}', out["plain"])  # not ID-checked: the ID slot stays
        self.assertNotIn("Your ID check covers your ID.", out["plain"])
        self.assertEqual([(b.get("ref"), b.get("photo"), b.get("id_photo")) for b in out["sent"]],
                         [(alone["ref"], None, None)])

    def test_a_badge_card_whose_proof_doesnt_depend_on_where_goes_straight_to_its_proof(self):
        """A badge whose setup says what proves it is the same wherever it is held, or whose name fixes the place
        (by_place false, TRUST.md #159): no place fields come, and the card asks nothing about location, showing the
        badge's own line, list and proof fields at once."""
        row = {"ref": "0123456789ab", "name": "Canal lock keepers", "state": "proof",
               "proof": {"kinds": ["issuer_confirms"], "lapses": True, "together": False},
               "why": None, "until": None, "guide": "Send a photo of your lock keeper card from the canal trust.",
               "questions": None, "again": None, "short": None, "late": False, "proven": None, "about": None,
               "checklist": ["The trust that issued it", "A date it is valid until"], "where": None, "missing": None,
               "code": None, "sites": None, "place": None, "place_ask": None, "place_hint": None, "regions": None,
               "place_state": None, "documents": None, "register": None, "id_checked": False}
        view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [row], "can_apply": True, "can_check": True}
        out = self.run_page(f"""{TheSidePanel.WHERE} look(); const e = D.querySelector('[data-chat-item="bapp:{row['ref']}"]');
  out.card = e ? e.innerHTML : "";""", view)
        self.assertNotIn("Where do you hold it?", out["card"])
        self.assertNotIn("You hold it in", out["card"])
        for words in ("Send a photo of your lock keeper card", "The trust that issued it", f'proof-file-{row["ref"]}',
                      f'id="bproof-{row["ref"]}"'):
            self.assertIn(words, out["card"])

    def test_a_badge_card_asks_where_you_hold_it_first_then_shows_that_places_documents(self):
        """Where they hold it comes first on the card (TRUST.md #159): a country select starting on their own shown
        country, nothing to send until it is said; a region from its research's list where the country grants it by
        region; only a status while Belong looks it up; then that place's own line, documents and register in place of the
        badge's own list. Continue sends the place through the same action their agent uses."""
        base = {"ref": "0123456789ab", "name": "Harbor pilots", "state": "proof",
                "proof": {"kinds": ["issuer_confirms"], "lapses": True, "together": False},
                "why": None, "until": None, "guide": "Send a photo of your current card with its number readable.",
                "questions": None, "again": None, "short": None, "late": False, "proven": None, "about": None,
                "checklist": None, "where": [{"country": "AU", "proof": "A card from the national board"}],
                "missing": None, "code": None, "sites": None, "place": None, "place_ask": "country",
                "place_hint": "NZ", "regions": None, "place_state": None, "documents": None, "register": None}
        region = {**base, "ref": "ba9876543210", "name": "Kite fliers", "place": {"country": "CA", "region": None},
                  "place_ask": "region", "place_hint": None, "regions": ["Northshore", "Bayside"]}
        looking = {**base, "ref": "aaaaaaaaaaaa", "name": "Tower riggers", "place": {"country": "NZ", "region": None},
                   "place_ask": None, "place_hint": None, "place_state": "looking"}
        done = {**base, "ref": "bbbbbbbbbbbb", "name": "Reef guides", "place": {"country": "CA", "region": "Bayside"},
                "place_ask": None, "place_hint": None, "place_state": "done", "where": None,
                "guide": "Send a photo of your reef guide card from the coastal office.",
                "checklist": ["The office that issued it", "A date it is valid until"],
                "documents": ["A reef guide card from the coastal office"],
                "register": "The card's entry in the coastal office's public list"}
        view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [base, region, looking, done],
                          "can_apply": True, "can_check": True, "countries": ["AU", "CA", "NZ"]}
        out = self.run_page(f"""{TheSidePanel.WHERE} look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.base = card("{base['ref']}"); out.region = card("{region['ref']}"); out.looking = card("{looking['ref']}");
  out.done = card("{done['ref']}");
  env.click("bplace-{base['ref']}"); await env.advance(20);
  const sel = D.getElementById("place-region-{region['ref']}"); sel.value = "Bayside"; env.change(sel.id, false);
  env.click("bplace-{region['ref']}"); await env.advance(20);
  out.sent = env.calls.filter(c => c.url === "/me/do/badge_public_place").map(c => c.body);""", view)
        self.assertIn("Where do you hold it?", out["base"])
        self.assertIn('<option value="NZ" selected>New Zealand</option>', out["base"])
        self.assertNotIn('id="bproof-', out["base"])  # nothing to send until it is said
        self.assertNotIn(f'proof-file-{base["ref"]}', out["base"])
        self.assertIn("Where in Canada do you hold it?", out["region"])
        self.assertIn("Bayside", out["region"])
        self.assertIn("Looking up how it&#39;s verified there.", out["looking"].replace("'", "&#39;"))
        for words in ("A card from the national board", "Send a photo of your current card", 'id="bproof-',
                      f'proof-file-{looking["ref"]}'):  # nothing but that it is looking, meanwhile
            self.assertNotIn(words, out["looking"])
        self.assertIn("You hold it in New Zealand.", out["looking"])
        for words in ("You hold it in Bayside, Canada.", "A reef guide card from the coastal office",
                      "The card&#39;s entry in the coastal office&#39;s public list", 'id="bproof-'):
            self.assertIn(words, out["done"].replace("'", "&#39;"))
        self.assertNotIn("A card from the national board", out["done"])
        self.assertEqual([{k: b.get(k) for k in ("ref", "country", "region")} for b in out["sent"]],
                         [{"ref": base["ref"], "country": "NZ", "region": None},
                          {"ref": region["ref"], "country": "CA", "region": "Bayside"}])

    def test_a_badge_proven_by_a_code_on_a_profile_shows_the_code_the_sites_and_the_link_field(self):
        """A code on a public profile (badges.PROFILE_CODE): the card shows the applicant's own one-time code with a copy
        button, the sites where such a profile shows the badge, and one field for the link, which is what is sent."""
        row = {"ref": "0123456789ab", "name": "Tower crane operators", "state": "proof",
               "proof": {"kinds": ["profile_code"], "lapses": True, "together": False},
               "why": None, "until": None, "guide": "Put the code on your profile and send the link.",
               "questions": None, "again": "code_missing", "short": None, "late": False, "proven": None, "about": None,
               "checklist": None, "where": None, "missing": None, "code": "belong-abcdefghij",
               "sites": ["cranes-register.org"]}
        view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [row], "can_apply": True, "can_check": True}
        out = self.run_page(f"""{TheSidePanel.WHERE} look(); const e = D.querySelector('[data-chat-item="bapp:{row['ref']}"]');
  out.card = e ? e.innerHTML : "";""", view)
        for words in ("belong-abcdefghij", "cranes-register.org", "Link to your profile", f'id="proof-link-{row["ref"]}"',
                      f'id="bcopy-{row["ref"]}"', "Your code wasn&#39;t on that page."):
            self.assertIn(words, out["card"])
        self.assertNotIn("Photo of your proof", out["card"])
        js = (Path(__file__).parent.parent / "belong" / "web" / "app.js").read_text()
        self.assertIn("...(link ? { link } : {})", js)
        self.assertIn('"copy-code"', js)

    def test_a_sent_back_proof_names_which_part_in_the_stores_fixed_words(self):
        """Why a proof went back, with which part of what was sent it was about (badges.AGAIN_PART, TRUST.md #149): the
        card says the store's own fixed words for that code and part, in the error color, in place of the code's own;
        with no part, the code's own words (AGAIN)."""
        from belong import badges
        kinds = {"document": (["issuer_confirms"], False), "id": (["identity_document", "issuer_confirms"], True),
                 "number": (["public_register"], False), "profile": (["profile_code"], False)}

        def row(ref, code, part):
            k, together = kinds[part or "document"]
            return {"ref": ref, "name": "Harbor pilots", "state": "proof",
                    "proof": {"kinds": k, "lapses": True, "together": together}, "why": None, "until": None,
                    "guide": "Send what proves it.", "questions": None, "again": code, "again_part": part,
                    "short": None, "late": False, "proven": None, "about": None, "checklist": None, "where": None,
                    "missing": None, "code": "belong-abcdefghij" if part == "profile" else None,
                    "sites": ["cranes-register.org"] if part == "profile" else None}
        self.assertEqual(set(badges.AGAIN_PART), {(c, p) for c in badges.PART_CODES for p in badges.PROOF_PARTS})
        for code in badges.PART_CODES:
            rows = [row(f"{i:012x}", code, part) for i, part in enumerate(badges.PROOF_PARTS)]
            rows.append(row("ffffffffffff", code, None))
            view = self.with_reply((main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
            view["badges"] = {**(view.get("badges") or {}), "applications": rows, "can_apply": True, "can_check": True}
            refs = json.dumps([r["ref"] for r in rows])
            out = self.run_page(f"""{TheSidePanel.WHERE} look(); out.cards = {{}};
  for (const ref of {refs}) {{ const e = D.querySelector(`[data-chat-item="bapp:${{ref}}"]`); out.cards[ref] = e ? e.innerHTML : null; }}""", view)
            for r in rows:
                with self.subTest(code=code, part=r["again_part"]):
                    card = out["cards"][r["ref"]].replace("&#39;", "'")
                    words = badges.again_words(code, r["again_part"])
                    self.assertIn(f'<p class="body-s text-error" role="alert">{words}', card)
                    others = [w for (c, p), w in badges.AGAIN_PART.items() if (c, p) != (code, r["again_part"])]
                    self.assertFalse([w for w in others if w in card])
                    if r["again_part"] is not None:
                        self.assertNotIn(badges.AGAIN[code], card)

    def test_the_cards_words_for_each_kind_are_the_badge_stores(self):
        """The card's plain words for each kind of proof, and how a held badge was verified, are the badge store's own
        (badges.KIND_SEND, PROVEN_KIND), and so is why a proof was sent back (AGAIN)."""
        from belong import badges
        js = (Path(__file__).parent.parent / "belong" / "web" / "app.js").read_text()
        for const, words in (("PROOF_WORDS", badges.KIND_SEND), ("VERIFIED_WORDS", badges.PROVEN_KIND),
                             ("AGAIN_WORDS", badges.AGAIN)):
            body = re.search(r"const " + const + r" = \{(.*?)\};", js, re.S).group(1)
            got = dict(re.findall(r'(\w+): "((?:[^"\\]|\\.)*)"', body))
            self.assertEqual(got, dict(words), const)
        body = re.search(r"const AGAIN_PART_WORDS = \{(.*?)\};", js, re.S).group(1)
        got = {tuple(k.split(":")): w for k, w in re.findall(r'"(\w+:\w+)": "((?:[^"\\]|\\.)*)"', body)}
        self.assertEqual(got, dict(badges.AGAIN_PART), "AGAIN_PART_WORDS")

    def test_a_reply_with_a_listing_card_draws_that_listing_once_under_it(self):
        lid = self.lids["Ada"]
        view = self.with_reply(("Here's your listing.", [{"kind": "listing", "id": lid}]))
        out = self.run_page("""const h = env.app(); out.cards = h.split('class="card chat-card"').length - 1;
  out.under = h.lastIndexOf("chat-card") > h.indexOf("Here's your listing.");""", view)
        self.assertEqual(out["cards"], 1)
        self.assertTrue(out["under"])

    def test_a_reply_with_a_matches_card_moves_the_match_under_it_and_shows_any_state(self):
        view = self.with_reply(("Here are your matches.", [{"kind": "matches", "id": None}]))
        out = self.run_page(f"""{self.COUNT}
  const h = env.app(); out.under = h.indexOf('data-chat-item="intro:i0000"') > h.indexOf("Here are your matches.");""", view)
        self.assertEqual(out["keys"], ["intro:i0000"])
        self.assertTrue(out["under"])
        waiting = json.loads(json.dumps(view))
        waiting["listings"][0]["intros"][0]["status"] = "waiting"  # said yes: it shows once asked for, in its state
        out = self.run_page(f"""{self.COUNT} out.html = env.app();""", waiting)
        self.assertEqual(out["keys"], ["intro:i0000"])
        self.assertIn("Waiting on the other person", out["html"])
        plain = json.loads(json.dumps(self.ada))
        plain["listings"][0]["intros"][0]["status"] = "waiting"
        out = self.run_page(f"""{self.COUNT}""", plain)
        self.assertEqual(out["keys"], [])  # without the card, a match said yes to isn't drawn again

    def test_the_listings_card_opens_each_listing_in_place(self):
        lid = self.lids["Ada"]
        view = self.with_reply(("Here are your listings.", [{"kind": "listings", "id": None}]))
        out = self.run_page(f"""{self.COUNT}
  out.row = !!env.el("lc-open-{lid}"); out.before = env.app().split('class="card chat-card"').length - 1;
  env.click("lc-open-{lid}"); await env.advance(10);
  const h = env.app(); out.after = h.split('class="card chat-card"').length - 1;
  out.inCard = !!env.ctx.document.querySelector('[data-chat-item="listings"] .chat-card');""", view)
        self.assertTrue(out["once"])
        self.assertIn("listings", out["keys"])
        self.assertTrue(out["row"])
        self.assertEqual(out["after"], 1)  # once, in place inside the listings card
        self.assertTrue(out["inCard"])

    def test_a_newer_reply_naming_a_listing_opened_in_the_listings_card_draws_it_under_itself(self):
        lid = self.lids["Ada"]
        view = self.with_reply(("Here are your listings.", [{"kind": "listings", "id": None}]))
        newer = self.with_reply(("Here are your listings.", [{"kind": "listings", "id": None}]),
                                ("Here it is: tap Start matching.", [{"kind": "listing", "id": lid}]))
        out = self.run_page(f"""env.click("lc-open-{lid}"); await env.advance(10);
  out.unfolded = env.el("cl-open-{lid}").textContent.trim();
  env.click("cl-open-{lid}"); await env.advance(10);
  out.folded = !!env.el("lc-open-{lid}") && !env.ctx.document.querySelector('[data-chat-item="listings"] .chat-card');""", view)
        self.assertEqual(out["unfolded"], "Close")  # one step: it opens already unfolded
        self.assertTrue(out["folded"])  # and Close folds it back to its row
        # A newer reply names the listing: picking it in the older listings card draws it under that reply, once.
        out = self.run_page(f"""env.click("lc-open-{lid}"); await env.advance(10);
  const h = env.app(); out.cards = h.split('class="card chat-card"').length - 1;
  out.under = h.lastIndexOf('class="card chat-card"') > h.indexOf("Here it is: tap Start matching.");
  out.inOverview = !!env.ctx.document.querySelector('[data-chat-item="listings"] .chat-card');""", newer)
        self.assertEqual(out["cards"], 1)
        self.assertTrue(out["under"])
        self.assertFalse(out["inOverview"])

    def test_settings_and_receipts_cards_draw_in_the_chat(self):
        view = self.with_reply(("Here are your settings.", [{"kind": "settings", "id": None}, {"kind": "receipts", "id": None}]))
        out = self.run_page(f"""{self.COUNT} out.switch = !!env.el("set-close"); out.chat = !!env.el("comp-main");""", view)
        self.assertTrue(out["once"])
        self.assertTrue({"settings", "receipts"} <= set(out["keys"]))
        self.assertTrue(out["switch"])
        self.assertTrue(out["chat"])

    def test_markdown_from_the_agent_is_drawn_as_plain_text_and_never_as_html(self):
        view = json.loads(json.dumps(self.ada))
        view["main_chat"].append({"from": "agent", "text": "### Your profile **Location: Tokyo** - *Age:* 30 `x` <script>alert(1)</script> <b>no</b>"})
        view["chat_seq"]["main"].append(view["chat_seq"]["main"][-1] + 10 ** 9)
        view["main_chat"].append({"from": "me", "text": "**mine** stays as typed"})
        view["chat_seq"]["main"].append(view["chat_seq"]["main"][-1] + 10 ** 9 + 1)
        out = self.run_page("""const b = [...env.ctx.document.querySelectorAll(".bubble.agent")].map(e => e.innerHTML);
  out.agent = b.find(x => x.includes("Tokyo")); out.me = [...env.ctx.document.querySelectorAll(".bubble.me")].map(e => e.innerHTML).pop();
  out.scripts = env.ctx.document.querySelectorAll(".chat-pane script, .chat-pane b").length;""", view)
        self.assertIn("<strong>Location: Tokyo</strong>", out["agent"])
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out["agent"])
        self.assertIn("&lt;b&gt;no&lt;/b&gt;", out["agent"])
        for mark in ("**", "###", "`", "*Age"):
            self.assertNotIn(mark, out["agent"])
        self.assertIn("Age:", out["agent"])
        self.assertEqual(out["scripts"], 0)
        self.assertIn("**mine**", out["me"])  # the person's own words are drawn exactly as typed

    def test_a_list_from_the_agent_keeps_its_lines_and_a_lone_asterisk_mid_line_stays(self):
        view = json.loads(json.dumps(self.ada))
        view["main_chat"].append({"from": "agent", "text": "Here it is:\n* Location: Tokyo\n* Level: one\nThat is 2 * 3 sets"})
        view["chat_seq"]["main"].append(view["chat_seq"]["main"][-1] + 10 ** 9)
        out = self.run_page("""out.agent = [...env.ctx.document.querySelectorAll(".bubble.agent")].map(e => e.innerHTML).find(x => x.includes("Tokyo"));""", view)
        self.assertIn("\n- Location: Tokyo\n- Level: one\n", out["agent"])
        self.assertIn("2 * 3", out["agent"])

    def test_pages_open_over_the_chat_and_back(self):
        out = self.run_page("""env.click("menu-btn"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.page = !!env.el("set-close") && !!env.el("chat-main") && !env.el("comp-main");
  env.click("page-back"); await env.advance(10); out.back = !!env.el("comp-main");""", self.ada)
        self.assertTrue(out["page"])
        self.assertTrue(out["back"])


class TheSidePanel(_Page, unittest.TestCase):
    """On wide screens what the agent shows opens in a panel beside the chat (the owner's choice), one entry's at a
    time, and the chat keeps a quiet control on each line that opened something; narrower windows draw it inline."""
    WIDTH = 1440
    with_reply = TheChat.with_reply

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    # Where each item is, the panel's heading, the chat's controls, and whether every id on the page is its own.
    WHERE = """const D = env.ctx.document, keysIn = sel => [...D.querySelectorAll(sel + " [data-chat-item]")].map(e => e.getAttribute("data-chat-item"));
  const look = () => { const ids = [...D.querySelectorAll("[id]")].map(e => e.id), all = keysIn("#app");
    return { side: keysIn("#chat-side"), log: keysIn(".chat-pane"), all, once: new Set(all).size === all.length, ids: new Set(ids).size === ids.length,
      title: env.el("h-side") ? env.el("h-side").textContent.trim() : null, panel: !!env.el("chat-side"),
      dangling: [...D.querySelectorAll("[aria-controls]")].filter(b => !env.el(b.getAttribute("aria-controls"))).map(b => b.id),
      refs: [...D.querySelectorAll(".chat-pane .ref-btn")].map(b => [b.id, b.textContent.trim(), b.classList.contains("on")]),
      focus: D.activeElement && D.activeElement.id }; };"""

    def test_a_card_that_only_repeats_its_reply_gets_no_control(self):
        # A card is opened from a reply only when it shows more than the reply says or offers something to do. An
        # application that is over has no card at all (it is deleted from the person's view at once): a refusal's reply
        # gets no control, and its narrower badges, if any, are buttons on the reply itself. Under a reply that lists
        # the person's badges, each one still open does.
        from belong import badges as badges_module, main_agent
        live = {"ref": "ba9876543210", "name": "Loom weavers", "state": "proof",
                "proof": {"kinds": ["public_register"], "lapses": True}, "why": None, "until": None}
        refusal = main_agent.BADGE_REFUSED.format(reason=badges_module.REFUSALS["harmful"])
        view = self.with_reply((refusal, []))
        view["badges"] = {**(view.get("badges") or {}), "applications": [live], "can_apply": True}
        out = self.run_page(f"""{self.WHERE} out.a = look(); const bubble = t => [...D.querySelectorAll(".bubble.agent")]
  .filter(b => b.textContent.includes(t)).map(b => [...b.querySelectorAll(".ref-btn")].map(x => x.textContent.trim()));
  out.refusal = bubble({json.dumps(refusal)});""", view)
        self.assertEqual(out["refusal"], [[]])
        view = self.with_reply(("I've applied for Loom weavers for you. Send your proof on its card.",
                                [{"kind": "badge_application", "id": live["ref"]}]),
                               (main_agent.YOUR_BADGES, [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [live], "can_apply": True}
        out = self.run_page(f"""{self.WHERE} out.a = look(); const bubble = t => [...D.querySelectorAll(".bubble.agent")]
  .filter(b => b.textContent.includes(t)).map(b => [...b.querySelectorAll(".ref-btn")].map(x => x.textContent.trim()));
  out.list = bubble({json.dumps(main_agent.YOUR_BADGES)});""", view)
        self.assertEqual(out["list"], [["Open badge"]])
        self.assertEqual(out["a"]["side"], ["bapp:" + live["ref"]])
        # A refusal that offers narrower names to pick: its buttons are on the reply itself, never a card.
        said = main_agent.BADGE_REFUSED.format(reason=badges_module.REFUSALS["too_broad"]) + " " + \
            main_agent.badge_narrower(["Scientific glass blowers", "Art glass blowers"], True)
        view = self.with_reply((said, []))
        view["main_chat"][-1]["choices"] = ["Scientific glass blowers", "Art glass blowers"]
        out = self.run_page(f"""{self.WHERE} out.a = look(); const bubble = t => [...D.querySelectorAll(".bubble.agent")]
  .filter(b => b.textContent.includes(t)).map(b => [...b.querySelectorAll(".ref-btn")].map(x => x.textContent.trim()));
  out.refusal = bubble({json.dumps(said)}); out.picks = [...D.querySelectorAll("[data-act=badge-choice]")].map(x => x.textContent);""", view)
        self.assertEqual(out["refusal"], [[]])
        self.assertEqual(out["picks"], ["Scientific glass blowers", "Art glass blowers"])
        self.assertTrue(out["a"]["once"] and out["a"]["ids"])

    def test_a_badge_card_says_what_to_send_and_offers_only_that(self):
        # Waiting for proof, a card says what to send before anything is sent (the badge's own line), and offers only
        # what that badge takes: a number field (no upload) where a register shows it; a proof sent back says why first.
        # Every public badge is verified: a card never shows answer fields, nor sends answers, even for a row that
        # names answers to questions (the Warden refuses one, so this is the page's own rule), and a held one never
        # says it was verified by answers.
        qs = ["Which piece did you make first?", "What do you like most about the work?", "Which tool would you keep?"]
        light = {"ref": "0123456789ab", "name": "Kiln hobbyists", "state": "proof",
                 "proof": {"kinds": ["questions"], "lapses": False}, "why": None, "until": None,
                 "guide": "Answer a few short questions about it.", "questions": qs, "again": None, "short": None,
                 "late": False, "proven": None}
        listed = {"ref": "ba9876543210", "name": "Harbor pilots", "state": "proof",
                  "proof": {"kinds": ["public_register"], "lapses": True}, "why": None, "until": None,
                  "guide": "Send your number in the national pilots register.", "questions": None, "again": "wrong_kind",
                  "short": None, "late": False, "proven": None}
        held = {"ref": "aaaaaaaaaaaa", "name": "Loom tinkerers", "state": "held",
                "proof": {"kinds": ["questions"], "lapses": False}, "why": None, "until": None, "guide": None,
                "questions": None, "again": None, "short": None, "late": False, "proven": None}
        view = self.with_reply(("Here are your badge applications.", [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [light, listed, held], "can_apply": True,
                          "can_check": True}
        out = self.run_page(f"""{self.WHERE} out.a = look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.light = card("{light['ref']}"); out.listed = card("{listed['ref']}"); out.held = card("{held['ref']}");
  out.fields = D.querySelectorAll('[id^="proof-answer-"]').length;
  if (env.el("bproof-{light['ref']}")) env.click("bproof-{light['ref']}"); await env.advance(20);
  out.sent = env.calls.filter(c => c.url === "/me/proof").map(c => c.body);""", view)
        self.assertTrue(out["a"]["ids"])
        for q in qs:
            self.assertNotIn(q, out["light"])
        self.assertEqual(out["fields"], 0)
        self.assertNotIn("Send answers", out["light"])
        self.assertNotIn("answers", out["light"].lower())
        self.assertEqual(out["sent"], [])  # nothing added: nothing sent, and never answers
        self.assertIn('<p class="body-s text-error" role="alert">That isn&#39;t a kind of proof this badge accepts. '
                      "Please send one that is.</p>", out["listed"].replace("'", "&#39;"))
        self.assertIn("Register or license number", out["listed"])
        self.assertNotIn('type="file"', out["listed"])  # a register needs a number, not a photo
        self.assertNotIn("answers", out["held"].lower())
        app_js = (Path(__file__).parent.parent / "belong" / "web" / "app.js").read_text()
        for gone in ("proof-answer", "proofAnswers", "Send answers", 'questions: "answers'):
            self.assertNotIn(gone, app_js)

    def test_a_proof_whose_view_is_refused_keeps_the_last_good_view_and_is_not_offered_again(self):
        # TRUST.md #152: POST /me/proof answering 500 means the proof was taken but the view refused: the held notice
        # (never the server's words), the last good view stays, and the sent number is cleared, not offered again.
        listed = {"ref": "0123456789ab", "name": "Sluice keepers", "state": "proof",
                  "proof": {"kinds": ["public_register"], "lapses": True}, "why": None, "until": None,
                  "guide": "Send your number in the national sluice keepers register.", "questions": None,
                  "again": None, "short": None, "late": False, "proven": None}
        view = self.with_reply(("Here are your badge applications.", [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [listed], "can_apply": True, "can_check": True}
        r = listed["ref"]
        out = self.run_page(f"""{self.WHERE} look();
  env.onProof = () => ({{ status: 500, body: {{ error: "Belong couldn't show that safely." }} }});
  env.type("proof-text-{r}", "SK-4471"); env.click("bproof-{r}"); await env.advance(20);
  out.toast = env.el("toast").textContent; out.sent = env.calls.filter(c => c.url === "/me/proof").length;
  out.left = (env.ctx.window.BelongApp.ui.proofText || {{}})["{r}"] || null;
  out.html = env.app();""", view)
        self.assertEqual(out["sent"], 1)
        self.assertIn("Your page couldn't be updated just now.", out["toast"])
        self.assertNotIn("safely", out["toast"])
        self.assertIsNone(out["left"])  # the proof was taken: nothing to send again
        self.assertIn("Sluice keepers", out["html"])  # the last good view stays

    def test_a_badge_card_lists_where_its_proof_comes_from_by_country(self):
        # Waiting for proof, a card lists where its proof comes from in the main countries (the badge's own list, the
        # same for everyone): each country by the browser's own name for its code, then that country's phrase, escaped;
        # a code the browser can't name is left out. Nothing is sent about which one the person reads. Made-up examples.
        where = [{"country": "NZ", "proof": "A tide gauge permit from the harbor board"},
                 {"country": "XK", "proof": "An entry in the gauge readers <b>roll</b>"},
                 {"country": "ZZ", "proof": "A card from nowhere"}, {"country": "QQ", "proof": "A card from no one"}]
        listed = {"ref": "ba9876543210", "name": "Tide gauge readers", "state": "proof",
                  "proof": {"kinds": ["public_register"], "lapses": True}, "why": None, "until": None,
                  "guide": "Send a photo of your gauge permit or the permit number printed on it.", "questions": None,
                  "again": None, "short": None, "late": False, "proven": None, "checklist": None, "where": where}
        bare = {**listed, "ref": "aaaaaaaaaaaa", "name": "Sluice keepers", "where": None}
        view = self.with_reply(("Here are your badge applications.", [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [listed, bare], "can_apply": True,
                          "can_check": True}
        out = self.run_page(f"""{self.WHERE} out.a = look(); const card = r => D.querySelector('[data-chat-item="bapp:' + r + '"]');
  const items = e => e ? [...e.querySelectorAll("ul.checklist li")].map(li => li.textContent) : null;
  out.items = items(card("{listed['ref']}")); out.html = card("{listed['ref']}") ? card("{listed['ref']}").innerHTML : "";
  out.bare = card("{bare['ref']}") ? card("{bare['ref']}").innerHTML : null; out.calls = JSON.stringify(env.calls);""",
                            view, width=320)
        names = {"NZ": "New Zealand", "XK": "Kosovo"}
        self.assertEqual(out["items"], [f"{names[e['country']]}: {e['proof']}" for e in where[:2]])
        self.assertIn("Where it comes from", out["html"])
        self.assertIn("&lt;b&gt;roll&lt;/b&gt;", out["html"])
        self.assertNotIn("<b>", out["html"])
        self.assertNotIn("nowhere", out["html"])
        self.assertNotIn("no one", out["html"])
        self.assertIsNotNone(out["bare"])
        self.assertNotIn("Where it comes from", out["bare"])
        for said in ("New Zealand", "Kosovo", '"NZ"', '"XK"'):  # nothing sent about which country is read
            self.assertNotIn(said, out["calls"])

    def test_a_badge_card_says_a_slow_check_and_how_a_held_badge_was_proven_and_never_which_answers_fell_short(self):
        # A check tried again says it is taking longer; a held badge says how it was proven in Belong's fixed words. No
        # public badge is proven by answers: a row sent back for answers that fell short (one the Warden refuses) says
        # nothing about answers on the page.
        qs = ["Which trail did you hike first?", "What do you pack every time?"]
        short = {"ref": "0123456789ab", "name": "Trail hikers", "state": "proof",
                 "proof": {"kinds": ["questions"], "lapses": False}, "why": None, "until": None,
                 "guide": "Answer a short question or two about it.", "questions": qs, "again": "answers_short",
                 "short": [None, "copied_question"], "late": False, "proven": None}
        late = {"ref": "ba9876543210", "name": "Tide gauge readers", "state": "checking",
                "proof": {"kinds": ["issuer_confirms"], "lapses": True}, "why": None, "until": None, "guide": None,
                "questions": None, "again": None, "short": None, "late": True, "proven": None}
        held = {"ref": "aaaaaaaaaaaa", "name": "Harbor pilots", "state": "held",
                "proof": {"kinds": ["public_register"], "lapses": True}, "why": None, "until": "2027-11-27",
                "guide": None, "questions": None, "again": None, "short": None, "late": False,
                "proven": "Verified by a public register."}
        view = self.with_reply(("Here are your badge applications.", [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [short, late, held], "can_apply": True,
                          "can_check": True}
        out = self.run_page(f"""{self.WHERE} out.a = look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.short = card("{short['ref']}"); out.late = card("{late['ref']}"); out.held = card("{held['ref']}");""", view)
        self.assertNotIn("answers", out["short"].lower())
        self.assertNotIn("Answer 2", out["short"])
        self.assertIn("Checking is taking longer than usual. Belong will keep trying.", out["late"])
        self.assertIn("Verified by a public register.", out["held"])

    def test_a_held_badge_card_has_a_small_shown_switch_and_only_badges_on_are_on_the_profile(self):
        """Each held badge's card has its small "Shown on your profile" switch at its top right (the success green while on, never
        coral), and the trash icon at its bottom right; one turned off says so in fixed words, and only badges turned on are on their profile
        (TRUST.md #161). A tap sends the phone's own action."""
        held = lambda ref, name, active: {
            "ref": ref, "name": name, "state": "held", "proof": {"kinds": ["public_register"], "lapses": False,
                                                                 "together": False},
            "why": None, "until": None, "guide": None, "questions": None, "again": None, "short": None, "late": False,
            "proven": "Verified by a public register.", "active": active}
        on, off = held("0123456789ab", "Canal pilots", True), held("ba9876543210", "Ferry stokers", False)
        view = self.with_reply(("Here are your badge applications.", [{"kind": "badges", "id": None}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [on, off], "can_apply": True, "can_check": True}
        out = self.run_page(f"""{self.WHERE} look(); const card = r => {{ const e = D.querySelector('[data-chat-item="bapp:' + r + '"]'); return e ? e.innerHTML : ""; }};
  out.on = card("{on['ref']}"); out.off = card("{off['ref']}");
  env.change("bactive-{on['ref']}", false); await env.advance(20);
  out.sent = env.calls.filter(c => c.url === "/me/do/badge_public_active").map(c => c.body);""", view)
        for card in (out["on"], out["off"]):
            self.assertIn("Shown on your profile", card)
            self.assertIn('class="switch sm live"', card)
            self.assertLess(card.index('id="bactive-'), card.index("<h3"))  # top right, beside the status, above the name
            self.assertIn('aria-label="Remove badge"', card)  # the trash icon stays
        self.assertIn("checked", out["on"].split('id="bactive-0123456789ab"')[1].split(">")[0])
        self.assertNotIn("checked", out["off"].split('id="bactive-ba9876543210"')[1].split(">")[0])
        self.assertIn("Turned off: you keep it, but it isn", out["off"])
        self.assertNotIn("Turned off", out["on"])
        self.assertEqual([(b.get("ref"), b.get("active")) for b in out["sent"]], [(on["ref"], False)])
        css = (Path(__file__).parent.parent / "belong" / "web" / "app.css").read_text()
        self.assertIn("input.switch.live:checked { background: var(--sf-signal-success); }", css)
        profile = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        profile["badges"] = {**(profile.get("badges") or {}), "applications": [on, off]}
        seg = self.run_page("""const h = env.app(); const top = h.indexOf('class="profile-top"'), facts = h.indexOf('<div class="facts">', top);
  out.seg = h.slice(top, facts);""", profile)["seg"]
        self.assertIn("Canal pilots", seg)
        self.assertNotIn("Ferry stokers", seg)

    def test_the_agents_progress_line_on_a_badge_comes_with_its_card(self):
        # The agent's own fixed line when proof is sent (main_agent.BADGE_PROOF_SENT) is a plain agent bubble in the
        # main chat, with the application's card beside it to follow.
        from belong import main_agent
        app = {"ref": "0123456789ab", "name": "Harbor pilots", "state": "checking",
               "proof": {"kinds": ["public_register"], "lapses": True}, "why": None, "until": None, "guide": None,
               "questions": None, "again": None, "short": None, "late": False, "proven": None}
        line = main_agent.BADGE_PROOF_SENT.format(name="Harbor pilots")
        view = self.with_reply((line, [{"kind": "badge_application", "id": app["ref"]}]))
        view["badges"] = {**(view.get("badges") or {}), "applications": [app], "can_apply": True, "can_check": True}
        out = self.run_page(f"""{self.WHERE} out.a = look();
  out.bubble = [...D.querySelectorAll(".bubble.agent")].some(b => b.textContent.includes({json.dumps(line)}));""", view)
        self.assertTrue(out["bubble"])
        self.assertEqual(out["a"]["side"], ["bapp:" + app["ref"]])

    def test_a_reply_with_a_profile_card_opens_it_in_the_panel_and_not_in_the_chat(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        view["info"] = [{"key": "city", "label": "City", "values": ["Bergen"], "visibility": "shown", "sensitive": False}]
        out = self.run_page(f"""{self.WHERE} out.a = look();
  const side = env.el("chat-side"); out.role = side.getAttribute("role"); out.label = side.getAttribute("aria-label");
  out.inBubble = [...D.querySelectorAll(".bubble.agent")].some(b => b.textContent.includes("Here's your profile.") && !!b.querySelector(".ref-btn"));
  out.closeName = env.el("side-close").getAttribute("aria-label");
  out.expanded = [...D.querySelectorAll(".chat-pane .ref-btn")].map(b => b.getAttribute("aria-expanded"));
  env.click("w-me-city"); await env.advance(10); out.editing = !!D.querySelector("#chat-side #edit-input");""", view)
        a = out["a"]
        self.assertEqual(a["side"], ["profile"])
        self.assertEqual(a["log"], [])  # the chat stays plain text
        self.assertTrue(a["once"] and a["ids"])
        self.assertEqual(a["title"], "Profile")
        self.assertIn(["ref-" + a["refs"][-1][0][4:], "Open profile", True], a["refs"])
        self.assertTrue(out["inBubble"])  # the control ends the reply's own line
        self.assertEqual((out["role"], out["label"], out["closeName"]), ("complementary", "Cards", "Close"))
        self.assertTrue(out["editing"])  # the profile edits in the panel as in the chat
        self.assertEqual(out["expanded"][-1], "true")  # what is open is said, not only colored
        self.assertEqual(out["expanded"].count("true"), 1)

    def test_a_lines_control_reopens_an_older_entrys_cards_and_focus_moves_to_the_panel(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here are your settings.", [{"kind": "settings", "id": None}]))
        out = self.run_page(f"""{self.WHERE} out.a = look();
  const older = out.a.refs.find(r => r[1] === "Open profile")[0]; out.older = older;
  env.click(older); await env.advance(10); out.b = look();""", view)
        self.assertEqual(out["a"]["side"], ["settings"])
        self.assertEqual(out["a"]["title"], "Settings")
        self.assertEqual(out["b"]["side"], ["profile"])
        self.assertEqual(out["b"]["title"], "Profile")
        self.assertEqual(out["b"]["focus"], "h-side")
        self.assertEqual(out["b"]["log"], [])
        self.assertTrue(out["b"]["once"] and out["b"]["ids"])
        self.assertTrue(any(r[0] == out["older"] and r[2] for r in out["b"]["refs"]))  # its control marks what is open

    def test_a_newer_reply_with_cards_replaces_the_panel_and_never_takes_focus_from_the_composer(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here are your settings.", [{"kind": "settings", "id": None}]))
        out = self.run_page(f"""{self.WHERE}
  env.click(look().refs.find(r => r[1] === "Open profile")[0]); await env.advance(10);
  env.type("comp-main", "half a thought");
  const v = JSON.parse(JSON.stringify(env.view().phone));
  v.main_chat.push({{ from: "agent", text: "Here are your receipts.", cards: [{{ kind: "receipts", id: null }}] }});
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1);
  env.ctx.window.BelongApp.setView(v); await env.advance(10);
  out.a = look(); out.draft = env.el("comp-main").value;""", view)
        self.assertEqual(out["a"]["side"], ["receipts"])
        self.assertEqual(out["a"]["title"], "Receipts")
        self.assertEqual(out["a"]["focus"], "comp-main")
        self.assertEqual(out["draft"], "half a thought")
        self.assertTrue(out["a"]["once"] and out["a"]["ids"])

    def test_close_with_nothing_waiting_takes_the_panel_away_and_gives_focus_back(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here are your settings.", [{"kind": "settings", "id": None}]))
        out = self.run_page(f"""{self.WHERE}
  const older = look().refs.find(r => r[1] === "Open profile")[0]; out.older = older;
  env.click(older); await env.advance(10); env.click("side-close"); await env.advance(10); out.a = look();
  out.controls = [...D.querySelectorAll(".chat-pane .ref-btn")].map(b => b.getAttribute("aria-controls"));
  env.click(older); await env.advance(10); out.b = look();
  env.el("comp-main").focus(); env.ctx.document.activeElement = env.el("comp-main");
  const v = JSON.parse(JSON.stringify(env.view().phone)); v.main_chat.push({{ from: "agent", text: "Here are your receipts.", cards: [{{ kind: "receipts", id: null }}] }});
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1); env.ctx.window.BelongApp.setView(v); await env.advance(10);
  env.click("side-close"); await env.advance(10); out.c = look();""", view)
        a = out["a"]
        self.assertEqual((a["side"], a["title"], a["panel"]), ([], None, False))  # no empty frame: the chat has the layout
        self.assertEqual(a["focus"], out["older"])  # back to the control that opened it
        self.assertTrue(out["controls"] and all(c is None for c in out["controls"]))  # nothing points at a panel not there
        self.assertEqual(a["log"], [])
        self.assertEqual(out["b"]["side"], ["profile"])  # and it opens again from there
        self.assertTrue(out["b"]["panel"])
        self.assertEqual((out["c"]["side"], out["c"]["panel"]), ([], False))
        self.assertEqual(out["c"]["focus"], "comp-main")  # opened by itself: back to the composer
        for k in ("b", "c"):
            self.assertEqual(out[k]["dangling"], [])
        self.assertEqual(a["dangling"], [])

    def test_the_panel_is_there_only_when_something_is_open_in_it(self):
        view = json.loads(json.dumps(self.ada))
        view["listings"] = []  # nothing waits on them and nothing has been brought up
        out = self.run_page(f"""{self.WHERE} out.a = look(); out.main = !!env.ctx.document.querySelector("#chat-main .chat-col");
  const v = JSON.parse(JSON.stringify(env.view().phone));
  v.main_chat.push({{ from: "agent", text: "Here are your settings.", cards: [{{ kind: "settings", id: null }}] }});
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1); env.ctx.window.BelongApp.setView(v); await env.advance(10);
  out.b = look(); out.controls = [...D.querySelectorAll(".chat-pane .ref-btn")].map(b => b.getAttribute("aria-controls"));""", view)
        self.assertEqual((out["a"]["panel"], out["a"]["side"], out["a"]["refs"]), (False, [], []))  # no empty frame
        self.assertTrue(out["main"])  # the chat alone
        self.assertTrue(out["b"]["panel"])  # a reply that brings a card opens it
        self.assertEqual((out["b"]["side"], out["b"]["log"]), (["settings"], []))
        self.assertEqual(out["controls"], ["chat-side"])
        self.assertEqual(out["b"]["dangling"], [])
        self.assertTrue(out["b"]["once"] and out["b"]["ids"])

    # A newer view without the latest entry's cards (a poll that drops them: a match withdrawn, a card gone).
    DROP_LAST = """let shown = JSON.parse(JSON.stringify(env.view().phone));
  const dropLast = async () => { shown = JSON.parse(JSON.stringify(shown)); shown.main_chat.pop(); shown.chat_seq.main.pop();
    env.ctx.window.BelongApp.setView(shown); await env.advance(10); };"""

    def test_when_the_latest_entrys_cards_go_away_a_closed_or_picked_panel_stays_as_it_was(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here are your settings.", [{"kind": "settings", "id": None}]),
                               ("Here are your receipts.", [{"kind": "receipts", "id": None}]))
        out = self.run_page(f"""{self.WHERE} {self.DROP_LAST}
  env.click(look().refs.find(r => r[1] === "Open profile")[0]); await env.advance(10);
  env.el("comp-main").focus(); await dropLast(); out.picked = look();
  env.click("side-close"); await env.advance(10); await dropLast(); out.closed = look();""", view)
        self.assertEqual((out["picked"]["side"], out["picked"]["title"]), (["profile"], "Profile"))  # their choice holds
        self.assertEqual((out["closed"]["side"], out["closed"]["title"]), ([], None))  # an older entry never reopens it
        for k in ("picked", "closed"):
            self.assertTrue(out[k]["once"] and out[k]["ids"])

    def test_a_newer_reply_waits_while_they_work_in_the_panel(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here are your settings.", [{"kind": "settings", "id": None}]))
        view["info"] = [{"key": "city", "label": "City", "values": ["Bergen"], "visibility": "shown", "sensitive": False}]
        out = self.run_page(f"""{self.WHERE}
  env.click(look().refs.find(r => r[1] === "Open profile")[0]); await env.advance(10);
  const inside = env.ctx.document.querySelector("#chat-side #w-me-city"); out.inside = inside.id; inside.focus();
  const v = JSON.parse(JSON.stringify(env.view().phone)); v.main_chat.push({{ from: "agent", text: "Here are your receipts.", cards: [{{ kind: "receipts", id: null }}] }});
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1); env.ctx.window.BelongApp.setView(v); await env.advance(10);
  out.a = look(); out.newRef = out.a.refs.find(r => r[1] === "Open receipts");
  env.el("comp-main").focus(); env.ctx.window.BelongApp.setView(JSON.parse(JSON.stringify(v))); await env.advance(10);
  out.b = look();""", view)
        # The owner's choice: a newer reply with one thing to open opens it at once, even with focus on something in
        # the panel; only typing or changing something there holds it (the next test).
        self.assertEqual(out["a"]["side"], ["receipts"])
        self.assertTrue(out["newRef"] and out["newRef"][2])
        self.assertEqual(out["b"]["side"], ["receipts"])

    def test_a_newer_single_reply_waits_while_they_are_changing_something_in_the_panel(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        view["info"] = [{"key": "city", "label": "City", "values": ["Bergen"], "visibility": "shown", "sensitive": False}]
        out = self.run_page(f"""{self.WHERE}
  env.click(look().refs.find(r => r[1] === "Open profile")[0]); await env.advance(10);
  const A = env.ctx.window.BelongApp; A.ui.editing = {{ lid: "me", key: "city" }};
  const v = JSON.parse(JSON.stringify(env.view().phone)); v.main_chat.push({{ from: "agent", text: "Here are your receipts.", cards: [{{ kind: "receipts", id: null }}] }});
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1); A.setView(v); await env.advance(10);
  out.a = look(); out.newRef = out.a.refs.find(r => r[1] === "Open receipts");
  A.ui.editing = null; env.el("comp-main").focus(); A.setView(JSON.parse(JSON.stringify(v))); await env.advance(10);
  out.b = look();""", view)
        self.assertEqual(out["a"]["side"], ["profile"])  # what they're changing stays open
        self.assertTrue(out["newRef"] and not out["newRef"][2])  # the newer reply waits behind its button
        self.assertEqual(out["b"]["side"], ["receipts"])  # and opens once they're done
        for k in ("a", "b"):
            self.assertTrue(out[k]["once"] and out[k]["ids"])

    def test_what_waits_on_them_stays_in_the_panel_under_what_is_open_and_once_closed(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        l = view["listings"][0]
        l["chat"] = l["chat"][:1]  # nothing in the log is about the match: it waits at the end
        out = self.run_page(f"""{self.WHERE} out.a = look();
  out.under = !!env.ctx.document.querySelector('#chat-side .chat-open [data-intro="i0000"]');
  out.order = env.app().indexOf('data-chat-item="profile"') < env.app().indexOf('data-chat-item="intro:i0000"');
  env.click("side-close"); await env.advance(10); out.b = look(); out.closeBtn = !!env.el("side-close");
  out.alone = env.ctx.document.querySelector("#chat-side .chat-open").getAttribute("aria-label");
  env.click("cyes-i0000"); await env.advance(1500);
  out.posts = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);""", view)
        self.assertEqual(out["a"]["side"], ["profile", "intro:i0000"])
        self.assertTrue(out["under"] and out["order"])
        self.assertTrue(out["a"]["once"] and out["a"]["ids"])
        self.assertEqual(out["b"]["side"], ["intro:i0000"])
        self.assertEqual(out["b"]["title"], "Waiting on you")
        self.assertFalse(out["closeBtn"])
        self.assertIsNone(out["alone"])  # the heading names them; no second name
        self.assertEqual(out["b"]["log"], [])
        self.assertEqual(out["posts"], [{"intro_id": "i0000", "yes": True}])  # its buttons work in the panel

    def test_a_listing_card_in_the_panel_opens_in_place_with_its_settings_and_delete(self):
        lid = self.lids["Ada"]
        view = self.with_reply(("Here's your listing.", [{"kind": "listing", "id": lid}]))
        out = self.run_page(f"""{self.WHERE} out.a = look();
  out.inSide = !!env.ctx.document.querySelector("#chat-side .chat-card"); out.inLog = !!env.ctx.document.querySelector(".chat-pane .chat-card");
  env.click("cl-open-{lid}"); await env.advance(10);
  out.more = !!env.ctx.document.querySelector("#chat-side #cl-more-{lid}"); out.b = look();
  env.change("cl-close-{lid}", true); await env.advance(10);
  env.click("cl-del-{lid}"); await env.advance(10); out.confirm = !!env.el("cl-del-go-{lid}");
  env.click("cl-del-cancel-{lid}"); await env.advance(10); out.focus = env.ctx.document.activeElement.id;
  out.posts = env.calls.filter(c => c.method === "POST" && !/main_message|app_opened/.test(c.url)).map(c => [c.url, c.body]);""", view)
        self.assertTrue(out["inSide"])
        self.assertFalse(out["inLog"])
        self.assertTrue(out["more"])
        self.assertTrue(out["b"]["once"] and out["b"]["ids"])
        self.assertTrue(out["confirm"])
        self.assertEqual(out["focus"], f"cl-del-{lid}")
        self.assertEqual(out["posts"], [["/me/do/set_prefs", {"listing_id": lid, "close": True}]])

    def test_crossing_the_width_moves_cards_between_the_panel_and_the_chat(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]))
        out = self.run_page(f"""{self.WHERE} out.wide = look();
  env.resize(1100, 900); await env.advance(50); out.narrow = look();
  env.resize(1440, 900); await env.advance(50); out.back = look();
  env.click(out.back.refs.find(r => r[1] !== "Open profile")[0]); await env.advance(10); out.back.opened = look().side;""", view)
        self.assertEqual((out["wide"]["side"], out["wide"]["log"]), (["profile"], []))
        self.assertEqual((out["narrow"]["panel"], sorted(out["narrow"]["log"]), out["narrow"]["refs"]), (False, ["intro:i0000", "profile"], []))
        # wide, the match its notice refers to waits behind that line's control instead
        self.assertIn("intro:i0000", out["back"]["opened"])
        self.assertEqual((out["back"]["side"], out["back"]["log"]), (["profile"], []))
        for k in ("wide", "narrow", "back"):
            self.assertTrue(out[k]["once"] and out[k]["ids"])

    def test_a_page_over_the_chat_has_no_panel_beside_it(self):
        view = self.with_reply(("Here are your settings.", [{"kind": "settings", "id": None}]))
        out = self.run_page("""env.click("menu-btn"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.panel = !!env.el("chat-side"); out.switches = env.ctx.document.querySelectorAll("#set-close").length;
  env.click("page-back"); await env.advance(10); out.back = !!env.ctx.document.querySelector("#chat-side #set-close");""", view)
        self.assertFalse(out["panel"])
        self.assertEqual(out["switches"], 1)
        self.assertTrue(out["back"])


class TheChatStyles(_Page, unittest.TestCase):
    """The chat's looks (the owner's choice): a radio group behind the rail's chat style button, above dark mode, flips between
    three, kept in this browser alone and never sent; cards draw once in each, inline and in the panel beside the chat."""
    WIDTH = 1440
    with_reply = TheChat.with_reply
    STYLES = ["hybrid", "mono", "messenger"]

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    LOOK = """const D = env.ctx.document;
  const pick = () => { const g = D.querySelector('.cs-pick[role="radiogroup"]'); if (!g) return null;
    const rs = [...g.querySelectorAll('[role="radio"]')];
    return { label: g.getAttribute("aria-label"), names: rs.map(r => r.getAttribute("aria-label")), keys: rs.map(r => r.dataset.style),
      checked: rs.filter(r => r.getAttribute("aria-checked") === "true").map(r => r.dataset.style),
      tabbable: rs.filter(r => r.getAttribute("tabindex") === "0").map(r => r.dataset.style), inRail: !!g.closest(".app-rail") }; };
  const root = () => { const r = D.querySelector(".chat-app"); return r ? r.className : null; };
  const kept = () => { try { return env.storage.getItem("belong.chatStyle"); } catch (e) { return "throws"; } };"""

    def test_the_picker_is_a_radio_group_of_three_with_hybrid_the_default(self):
        out = self.run_page(f"""{self.LOOK} out.pick = pick(); out.root = root(); out.kept = kept();""", self.ada)
        p = out["pick"]
        self.assertEqual(p["label"], "Chat style")
        self.assertEqual(p["keys"], self.STYLES)
        self.assertEqual(p["names"], ["Hybrid", "Mono", "Messenger"])
        self.assertEqual((p["checked"], p["tabbable"]), (["hybrid"], ["hybrid"]))
        self.assertTrue(p["inRail"])
        self.assertIn("cs-hybrid", out["root"].split())
        self.assertIsNone(out["kept"])  # nothing stored until they choose
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertIn(".rail-cs-wrap:hover .cs-pop, .rail-cs-wrap.open .cs-pop { display: block; }", css)  # opens on hover

    def test_the_rails_chat_style_button_sits_above_dark_mode_and_opens_its_tiles_for_touch_and_keys(self):
        out = self.run_page("""const D = env.ctx.document, rail = D.querySelector(".app-rail");
  const ids = [...rail.querySelectorAll("button")].map(b => b.id).filter(Boolean);
  out.order = ids.indexOf("cs-btn") < ids.indexOf("theme-btn") && ids.indexOf("cs-btn") > -1;
  const b = env.el("cs-btn"); out.btn = [b.getAttribute("aria-label"), b.getAttribute("aria-haspopup"), b.getAttribute("aria-expanded")];
  env.click("cs-btn"); await env.advance(10);
  out.open = [env.el("cs-btn").getAttribute("aria-expanded"), !!D.querySelector(".rail-cs-wrap.open"), D.activeElement && D.activeElement.id];
  env.key("cs-hybrid", "Escape"); await env.advance(10);
  out.closed = [env.el("cs-btn").getAttribute("aria-expanded"), D.activeElement && D.activeElement.id];""", self.ada)
        self.assertTrue(out["order"])
        self.assertEqual(out["btn"], ["Chat style", "true", "false"])
        self.assertEqual(out["open"], ["true", True, "cs-hybrid"])  # focus goes to the chosen tile
        self.assertEqual(out["closed"], ["false", "cs-btn"])

    def test_the_tiles_stay_open_after_a_choice_and_close_on_a_click_outside_or_the_button(self):
        out = self.run_page("""const D = env.ctx.document, open = () => !!D.querySelector(".rail-cs-wrap.open");
  env.click("cs-btn"); await env.advance(10); env.click("cs-hybrid"); await env.advance(10);
  out.afterPick = [open(), (D.querySelector(".chat-app") || {}).className.includes("cs-hybrid")];
  env.click("cs-messenger"); await env.advance(10); out.again = open();
  env.click("comp-main"); await env.advance(10); out.outside = open();
  env.click("cs-btn"); await env.advance(10); out.reopened = open();
  env.click("cs-btn"); await env.advance(10); out.button = open();""", self.ada)
        self.assertEqual(out["afterPick"], [True, True])  # choosing keeps them open
        self.assertTrue(out["again"])
        self.assertFalse(out["outside"])  # a click outside closes them
        self.assertTrue(out["reopened"])
        self.assertFalse(out["button"])  # and so does the button again

    def test_clicks_and_arrows_change_the_look_and_keep_it_and_send_nothing(self):
        out = self.run_page(f"""{self.LOOK} const before = env.writes().length;
  env.click("cs-mono"); await env.advance(10); out.a = {{ root: root(), pick: pick(), kept: kept(), focus: D.activeElement && D.activeElement.id,
    page: env.ctx.document.documentElement.dataset.theme }};
  env.key("cs-mono", "ArrowDown"); await env.advance(10); out.b = {{ root: root(), kept: kept(), focus: D.activeElement && D.activeElement.id }};
  env.key("cs-messenger", "ArrowRight"); await env.advance(10); out.fwd = {{ root: root(), kept: kept(), focus: D.activeElement && D.activeElement.id }};
  env.key("cs-hybrid", "ArrowUp"); await env.advance(10);
  out.c = {{ root: root(), kept: kept(), pick: pick() }};
  out.writes = env.writes().slice(before).filter(c => c.method !== "GET").map(c => c.url);""", self.ada)
        self.assertIn("cs-mono", out["a"]["root"].split())
        self.assertEqual(out["a"]["pick"]["checked"], ["mono"])
        self.assertEqual(out["a"]["kept"], "mono")
        self.assertEqual(out["a"]["focus"], "cs-mono")
        self.assertEqual(out["a"]["page"], "light")  # the page stays light
        self.assertEqual((out["b"]["kept"], out["b"]["focus"]), ("messenger", "cs-messenger"))
        self.assertIn("cs-messenger", out["b"]["root"].split())
        self.assertEqual((out["fwd"]["kept"], out["fwd"]["focus"]), ("hybrid", "cs-hybrid"))  # wrapping round forward
        self.assertIn("cs-hybrid", out["fwd"]["root"].split())
        self.assertEqual(out["c"]["kept"], "messenger")  # and back
        self.assertEqual((out["c"]["pick"]["checked"], out["c"]["pick"]["tabbable"]), (["messenger"], ["messenger"]))
        self.assertEqual(out["writes"], [])  # nothing sent to Belong

    def test_a_stored_look_is_used_and_an_unknown_one_reads_as_hybrid(self):
        for stored, want in (("mono", "mono"), ("dark", "hybrid"), ("window", "hybrid"), ("neon", "hybrid"), ("", "hybrid")):
            with self.subTest(stored=stored):
                out = self.run_page(f"""{self.LOOK} out.root = root(); out.pick = pick();""", self.ada,
                                    extra=f'env.storage.setItem("belong.chatStyle", {json.dumps(stored)});')
                self.assertIn("cs-" + want, out["root"].split())
                self.assertEqual(out["pick"]["checked"], [want])

    def test_storage_that_throws_still_draws_and_still_changes(self):
        out = self.run_page(f"""{self.LOOK} out.a = root(); env.click("cs-messenger"); await env.advance(10); out.b = root(); out.pick = pick();""",
                            self.ada, storage="throws")
        self.assertIn("cs-hybrid", out["a"].split())
        self.assertIn("cs-messenger", out["b"].split())
        self.assertEqual(out["pick"]["checked"], ["messenger"])

    def test_only_on_the_chats_desktop_layout(self):
        out = self.run_page(f"""{self.LOOK} out.phone = pick(); out.root = root();""", self.ada, width=375,
                            extra='env.storage.setItem("belong.chatStyle", "hybrid");')
        self.assertIsNone(out["phone"])  # the phone's composer fills the bottom: no switch there
        self.assertIn("cs-hybrid", out["root"].split())  # but the look chosen holds
        dash = self.run_page("""out.before = !!env.ctx.document.querySelector(".cs-pick");
  env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  out.dash = !env.el("chat-main"); out.pick = !!env.ctx.document.querySelector(".cs-pick");""", self.ada)
        self.assertEqual((dash["before"], dash["dash"], dash["pick"]), (True, True, False))  # not on the dashboard

    def test_cards_draw_once_in_every_look_inline_and_beside_the_chat(self):
        view = self.with_reply(("Here's your profile.", [{"kind": "profile", "id": None}]),
                               ("Here's your listing.", [{"kind": "listing", "id": self.lids["Ada"]}]))
        for width in (1440, 1100):
            for style in self.STYLES:
                with self.subTest(width=width, style=style):
                    out = self.run_page(f"""{self.LOOK}
  const keys = sel => [...D.querySelectorAll(sel + " [data-chat-item]")].map(e => e.getAttribute("data-chat-item"));
  const ids = [...D.querySelectorAll("[id]")].map(e => e.id);
  out.root = root(); out.side = keys("#chat-side"); out.log = keys(".chat-pane"); out.all = keys("#app");
  out.cards = D.querySelectorAll("#app .chat-card").length; out.logCards = D.querySelectorAll(".chat-pane .chat-card").length;
  out.sideCards = D.querySelectorAll("#chat-side .chat-card").length; out.ids = new Set(ids).size === ids.length;""", view, width=width,
                                        extra=f'env.storage.setItem("belong.chatStyle", {json.dumps(style)});')
                    self.assertIn("cs-" + style, out["root"].split())
                    self.assertEqual(len(out["all"]), len(set(out["all"])))  # each once
                    self.assertTrue(out["ids"])
                    if width == 1440:
                        self.assertEqual((out["log"], out["logCards"]), ([], 0))  # beside the chat, not in it
                        self.assertEqual(out["sideCards"], 1)  # the latest reply's listing, once
                    else:
                        self.assertEqual(out["side"], [])
                        self.assertIn("profile", out["log"])
                        self.assertEqual(out["cards"], 1)  # the listing's card, once


class TheSuggestions(_Page, unittest.TestCase):
    """While nothing is open beside the chat, its place holds a few things to ask (the owner's choice): each fills the
    composer as if typed and sends nothing; which ones follow from what the person has; the panel takes their place."""
    WIDTH = 1440

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    def view(self, listed=None):
        """Ada's view with nothing open beside the chat: no listings, or one listing (live, or a draft) with no matches
        and no lines of its own in the chat (a line about it would open it there)."""
        v = json.loads(json.dumps(self.ada))
        if listed is None:
            v["listings"] = []
        else:
            l = v["listings"][0]
            l.update(intros=[], followups=[], listed=listed, active=True, chat=[])
            v["listings"] = [l]
        v["chat_seq"]["listings"] = {}
        return v

    LOOK = """const D = env.ctx.document;
  const look = () => { const g = env.el("chat-prompts"), h = env.el("h-prompts");
    return { ids: g ? [...g.querySelectorAll("button")].map(b => b.id) : null, panel: !!env.el("chat-side"),
      role: g && g.getAttribute("role"), labelled: g && g.getAttribute("aria-labelledby"), caption: h && h.textContent.trim(),
      live: g ? !!g.closest("[aria-live]") || g.hasAttribute("aria-live") : null }; };"""

    def test_the_suggestions_sit_beside_the_chat_and_follow_what_the_person_has(self):
        lid = self.ada["listings"][0]["id"]
        # Theirs first (here the one listing, live or a draft ready to start), then the fixed ones they don't already
        # cover (new matches and editing their listings, when the one listing has its own), none cut.
        self.assertTrue(self.ada["listings"][0]["own_title"])  # the server says its title is its own
        for listed, ids in ((None, ["pr-new", "pr-show-profile", "pr-profile", "pr-settings", "pr-badge-new", "pr-receipts"]),
                            (True, ["pr-new", "pr-matches", "pr-questions", "pr-listings", "pr-edit-listings", "pr-pause-listing", "pr-remove-listing", "pr-all-matches", "pr-show-profile", "pr-profile", "pr-settings", "pr-badge-new", "pr-receipts"]),
                            (False, [f"pr-l-{lid}-start", "pr-new", "pr-listings", "pr-remove-listing", "pr-all-matches", "pr-show-profile", "pr-profile", "pr-settings", "pr-badge-new", "pr-receipts"])):
            with self.subTest(listed=listed):
                out = self.run_page(f"""{self.LOOK} out.a = look();
  out.words = [...D.querySelectorAll("#chat-prompts button")].map(b => b.textContent.trim());""", self.view(listed))
                a = out["a"]
                self.assertEqual(a["ids"], ids)
                self.assertFalse(a["panel"])
                self.assertEqual((a["role"], a["labelled"], a["caption"], a["live"]), ("group", "h-prompts", "Suggestions", False))
        title = self.ada["listings"][0]["title"]
        self.assertEqual(out["words"], [f"Start matching for {title[0].lower() + title[1:]}", "Make a new listing", "Show my listings",
                                        "Remove a listing", "Show my matches", "Show my profile", "Update my profile",
                                        "Show my settings", "Create a badge", "Show my receipts"])

    def test_show_close_matches_is_offered_only_once_they_have_one(self):
        """A prompt about something only once they have it: close matches once a listing has a close match."""
        for close in (False, True):
            with self.subTest(close=close):
                v = self.view(True)
                theirs = copy.deepcopy(self.ada["listings"][0]["intros"][:1]) or [{"intro_id": "i1", "status": "closed",
                                                                                  "view": {"fields": {}}}]
                for i in theirs:  # one that waits on nothing, so the suggestions, not its card, sit beside the chat
                    i.update(close=close, status="closed")
                v["listings"][0]["intros"] = theirs
                out = self.run_page(f"""{self.LOOK} out.a = look();""", v)
                self.assertEqual("pr-close-matches" in out["a"]["ids"], close)

    def mine(self, listings, info=(), current=None):
        """Ada's view with these listings ((id, title, status) each, made from her own) and info rows. A title of None is
        what the server sends for a listing with no words of its own yet: its stand-in, not its own."""
        v = self.view(True)
        base = v["listings"][0]
        v["listings"] = []
        for lid, title, status in listings:
            l = json.loads(json.dumps(base))
            l.update(id=lid, title=title or "New listing", own_title=title is not None, listed=status != "draft",
                     active=status == "live", has_profile=True)
            v["listings"].append(l)
        v["info"] = [dict(i) for i in info]
        v["current"] = current
        return v

    PILLS = """out.ids = [...env.ctx.document.querySelectorAll("#chat-prompts button")].map(b => b.id);
  out.words = [...env.ctx.document.querySelectorAll("#chat-prompts button")].map(b => b.textContent);
  out.html = env.el("chat-prompts") ? env.el("chat-prompts").innerHTML : "";"""

    def test_their_own_come_first_from_their_listings_and_shown_info_by_fixed_rules(self):
        info = [{"key": "me:home_town", "label": "home town", "values": ["Ghent"], "visibility": "shown", "sensitive": False},
                {"key": "religion", "label": "Religion", "values": ["Quaker"], "visibility": "hidden", "sensitive": True},
                {"key": "me:night_shift", "label": "night shift", "values": ["QZXCANARY"], "visibility": "hidden", "sensitive": False},
                {"key": "me:favourite_tea", "label": "Favourite tea", "values": ["Oolong"], "visibility": "shown", "sensitive": False},
                {"key": "me:third_thing", "label": "third thing", "values": ["x"], "visibility": "shown", "sensitive": False}]
        v = self.mine([("a1", "Kayak trips", "live"), ("a2", "Pottery wheel time", "paused"),
                       ("a3", "Someone to share a very long drive across the whole country", "live"), ("a4", None, "live"),
                       ("a6", "\u2605 \u2605 !", "live"), ("a5", "Board game nights", "live")], info, current="a2")
        out = self.run_page(self.PILLS, v)
        # The open listing first, then the rest in order (at most two listings; one with no title of its own, none with a
        # letter or digit, or too long a title left out, never cut), then shown info by label (at most two; never
        # sensitive, never hidden), then every fixed one (none cut; here no listing covers them all).
        self.assertEqual(out["ids"][:9], ["pr-l-a2-resume", "pr-i-me-home_town", "pr-i-me-favourite_tea",
                                          "pr-new", "pr-matches", "pr-questions", "pr-listings", "pr-edit-listings", "pr-pause-listing"])
        self.assertEqual(out["ids"][-5:], ["pr-show-profile", "pr-profile", "pr-settings", "pr-badge-new", "pr-receipts"])
        self.assertEqual(out["words"][:4], ["Resume pottery wheel time", "Update home town on my profile",
                                            "Update favourite tea on my profile", "Make a new listing"])
        self.assertNotIn("Any new matches for", out["html"])  # one fixed "Any new matches?", never one per listing
        self.assertEqual(len(set(out["ids"])), len(out["ids"]))
        self.assertFalse([i for i in out["ids"] if i.startswith(("pr-l-a3", "pr-l-a4", "pr-l-a6"))])
        for word in ("QZXCANARY", "Quaker", "eligion", "night shift", "Ghent", "Oolong", "board game", "long drive", "third thing",
                     "\u2605"):
            self.assertNotIn(word.lower(), out["html"].lower())
        # A draft ready to start: Start matching for it (its card holds the button; the agent only puts it there).
        out = self.run_page(self.PILLS, self.mine([("d1", "Choir practice", "draft")]))
        self.assertEqual(out["ids"][0], "pr-l-d1-start")
        self.assertEqual(out["words"][0], "Start matching for choir practice")
        # A title that starts with an initialism keeps its capitals; a live listing has no matches pill of its own
        # (the owner's choice): the fixed "Any new matches?" stands for all of them.
        out = self.run_page(self.PILLS, self.mine([("u1", "DIY bike repair", "paused")]))
        self.assertEqual(out["words"][0], "Resume DIY bike repair")
        out = self.run_page(self.PILLS, self.mine([("u1", "DIY bike repair", "live")]))
        self.assertIn("pr-matches", out["ids"])
        self.assertNotIn("pr-l-u1-matches", out["ids"])
        self.assertIn("pr-receipts", out["ids"])
        # Nothing of theirs to name: only the fixed ones.
        out = self.run_page(self.PILLS, self.mine([("a4", None, "live")], info[1:3]))
        self.assertFalse([i for i in out["ids"] if i.startswith(("pr-l-", "pr-i-"))])

    def test_a_title_is_text_and_a_click_sends_it_as_typed(self):
        title = '<b>Bold</b> "q" & \'a\''
        out = self.run_page(self.PILLS + """
  env.click("pr-l-x-y-resume"); await env.advance(50);
  out.bold = !!env.ctx.document.querySelector("#chat-prompts b");
  out.msgs = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text);""",
                            self.mine([("x.y", title, "paused")]))
        self.assertEqual(out["ids"][0], "pr-l-x-y-resume")
        self.assertEqual(out["words"][0], f"Resume {title}")
        self.assertFalse(out["bold"])  # drawn as text
        self.assertEqual(out["msgs"], [f"Resume {title}"])

    def test_while_a_reply_is_coming_a_suggestion_waits_in_the_box(self):
        # Nothing is sent over a reply still being written: the suggestion waits in the box, as if typed.
        out = self.run_page(self.PILLS + """
  const v = JSON.parse(JSON.stringify(env.view().phone)); v.main_busy = true;
  env.ctx.window.BelongApp.setView(v); await env.advance(10);
  env.click("pr-settings"); await env.advance(50);
  out.value = env.el("comp-main").value;
  out.msgs = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text);""",
                            self.mine([("k1", "Weekend canoe club", "live")]))
        self.assertEqual(out["value"], "Show my settings")
        self.assertEqual(out["msgs"], [])

    def test_the_panel_takes_their_place_and_they_come_back_once_it_closes(self):
        out = self.run_page(f"""{self.LOOK} out.a = look();
  const v = JSON.parse(JSON.stringify(env.view().phone));
  v.main_chat.push({{ from: "agent", text: "Here are your settings.", cards: [{{ kind: "settings", id: null }}] }});
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1); env.ctx.window.BelongApp.setView(v); await env.advance(10);
  out.b = look(); env.click("side-close"); await env.advance(10); out.c = look();""", self.view())
        self.assertEqual((out["a"]["panel"], bool(out["a"]["ids"])), (False, True))
        self.assertEqual((out["b"]["panel"], out["b"]["ids"]), (True, None))  # one or the other, never both
        self.assertEqual((out["c"]["panel"], out["c"]["ids"]), (False, ["pr-new", "pr-show-profile", "pr-profile", "pr-settings", "pr-badge-new", "pr-receipts"]))

    def test_a_suggestion_is_sent_at_once_and_never_loses_what_was_typed(self):
        # A suggestion is entered as if typed and sent (the owner's choice): one message, its own words, never merged
        # with what they had typed, which is held aside and comes back once it is sent.
        out = self.run_page(f"""{self.LOOK}
  const box = () => env.el("comp-main");
  env.click("pr-new"); await env.advance(50);
  out.first = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text); out.after = box().value;
  env.type("comp-main", "half a thought"); env.click("pr-settings"); await env.advance(50);
  out.msgs = env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text); out.back = box().value;""", self.view(True))
        self.assertEqual(out["first"], ["Make a new listing"])
        self.assertEqual(out["after"], "")
        self.assertEqual(out["msgs"], ["Make a new listing", "Show my settings"])
        self.assertEqual(out["back"], "half a thought")  # what they typed stays

    def test_focus_on_a_suggestion_the_panel_replaces_goes_to_the_composer(self):
        out = self.run_page("""env.el("pr-settings").focus();
  const v = JSON.parse(JSON.stringify(env.view().phone));
  v.main_chat.push({ from: "agent", text: "Here are your settings.", cards: [{ kind: "settings", id: null }] });
  v.chat_seq.main.push(Math.max(...v.chat_seq.main) + 1); env.ctx.window.BelongApp.setView(v); await env.advance(10);
  out.panel = !!env.el("chat-side"); out.prompts = !!env.el("chat-prompts");
  out.focus = env.ctx.document.activeElement && env.ctx.document.activeElement.id;""", self.view())
        self.assertEqual((out["panel"], out["prompts"]), (True, False))
        self.assertEqual(out["focus"], "comp-main")

    def test_only_beside_the_chat_on_wide_windows_never_on_a_page_or_the_dashboard(self):
        for width in (1100, 375):
            with self.subTest(width=width):
                out = self.run_page("""out.on = !!env.el("chat-prompts"); out.chat = !!env.el("comp-main");""", self.view(), width=width)
                self.assertEqual((out["on"], out["chat"]), (False, True))
        out = self.run_page("""env.click("menu-btn"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.page = !!env.el("h-page"); out.settings = !env.el("chat-prompts");
  env.click("page-back"); await env.advance(10); out.back = !!env.el("chat-prompts");
  env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  out.dash = !!env.el("h-listings") && !env.el("chat-prompts");""", self.view())
        self.assertTrue(out["page"] and out["settings"])
        self.assertTrue(out["back"])
        self.assertTrue(out["dash"])
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertNotIn("accent-default", css[css.index(".chat-prompts {"):css.index(".chat-app .ref-btn {")])  # never coral


class TheNotifications(_Page, unittest.TestCase):
    """Above the suggestions, what waits on the person (the owner's choice): one item for each thing their own view
    already marks with a red dot (a match or a question waiting on a listing, a chat with new messages) or that waits on
    them (a badge's proof; opportunities not yet on screen): a list of rows, each showing a fixed statement of what
    happened and sending separate fixed words like a suggestion; gone once handled, and its sent words never also among
    the suggestions. Nothing at all, not even a heading, while nothing waits."""
    WIDTH = 1440

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    def view(self, intros=(), **extra):
        """Ada's one live listing with these introductions (Bea's, changed) and nothing in the chat that opens a panel."""
        v = json.loads(json.dumps(self.ada))
        l = v["listings"][0]
        base = l["intros"][0]
        made = []
        for n, (name, status, thread) in enumerate(intros):
            i = json.loads(json.dumps(base))
            i.update(intro_id=f"i{n}", status=status, thread=thread)
            i["view"]["fields"]["first_name"] = name
            made.append(i)
        l.update(intros=made, followups=[], chat=[])
        v["chat_seq"]["listings"] = {}
        v.update(extra)
        return v

    LOOK = """const D = env.ctx.document;
  const look = () => { const g = env.el("chat-notes"), a = env.el("chat-aside");
    return { notes: g ? [...g.querySelectorAll(".note-btn")].map(b => b.id) : null, words: g ? [...g.querySelectorAll(".note-btn")].map(b => b.textContent) : null,
      chips: g ? g.querySelectorAll(".prompt-btn").length + g.querySelectorAll(".prompt-list").length : 0,
      dots: g ? g.querySelectorAll(".note-btn .unread-dot").length : 0, role: g && g.getAttribute("role"), labelled: g && g.getAttribute("aria-labelledby"),
      caption: env.el("h-notes") && env.el("h-notes").textContent.trim(), html: g ? g.innerHTML : "", panel: !!env.el("chat-side"),
      above: !!(a && g && a.innerHTML.indexOf('id="chat-notes"') < a.innerHTML.indexOf('id="chat-prompts"')),
      prompts: [...D.querySelectorAll("#chat-prompts button")].map(b => b.textContent) }; };
  const msgs = () => env.calls.filter(c => c.url === "/me/do/main_message").map(c => c.body.text);
  const setView = async f => { const v = JSON.parse(JSON.stringify(env.view().phone)); f(v); env.ctx.window.BelongApp.setView(v); await env.advance(10); };"""

    def rows(self, html):
        """How many rows the notifications' list holds, each one button in its own item with the red dot first; and
        nothing else in it."""
        self.assertIn('<ul class="note-list">', html)
        html = html[html.index('<ul class="note-list">'):]  # the list itself (Mark all read sits in its header)
        rows = re.findall(r'<li><button type="button" class="note-btn"[^>]*><span class="unread-dot" aria-hidden="true"></span><span class="note-text">[^<]*</span></button></li>', html)
        self.assertEqual(html.count("<button"), len(rows))
        return len(rows)

    def test_nothing_waiting_shows_nothing_not_even_a_heading(self):
        out = self.run_page(f"""{self.LOOK} out.a = look(); out.page = env.app();""", self.view())
        self.assertIsNone(out["a"]["notes"])
        self.assertNotIn("Notifications", out["page"])
        self.assertTrue(out["a"]["prompts"])  # the suggestions as before

    def test_a_chat_with_new_messages_and_a_click_sends_its_words_until_it_is_read(self):
        theirs = [{"mine": False, "text": "QZXSECRET see you at the dock", "at": "2026-11-28T10:00:00+00:00"}]
        out = self.run_page(f"""{self.LOOK} out.a = look();
  env.click("nt-c-i0"); await env.advance(50); out.sent = msgs();
  await setView(v => {{ v.listings[0].intros[0].thread.push({{ mine: true, text: "See you", at: "2026-11-28T10:05:00+00:00" }}); }});
  out.b = look();""", self.view([("Bea", "connected", theirs)]))
        a = out["a"]
        self.assertEqual(a["notes"], ["nt-c-i0"])
        self.assertEqual(a["words"], ["You have a new message from Bea"])  # what happened, not what it sends
        self.assertEqual((a["role"], a["labelled"], a["caption"], a["dots"]), ("group", "h-notes", "Notifications", 1))
        self.assertEqual((self.rows(a["html"]), a["chips"]), (1, 0))  # a list's row, the dot first, never a chip
        self.assertTrue(a["above"])
        self.assertNotIn("QZXSECRET", a["html"])  # never what a chat holds
        self.assertEqual(out["sent"], ["Open my chat with Bea"])  # sent at once, as a suggestion is
        self.assertIsNone(out["b"]["notes"])  # answered: gone by itself
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertNotIn("accent-default", css[css.index(".chat-aside {"):css.index(".chat-app .ref-btn {")])  # never coral

    def test_a_chat_read_but_not_answered_stays_until_answered(self):
        # The owner's choice: reading a chat doesn't take its notification away while the last word is theirs; it says
        # they're waiting for a reply, and goes once the person answers.
        theirs = [{"mine": False, "text": "QZXSECRET are you free Sunday?", "at": "2026-11-28T10:00:00+00:00"}]
        out = self.run_page(f"""{self.LOOK}
  const A = env.ctx.window.BelongApp; A.ui.seen["i0"] = 1; A.render(); await env.advance(20); out.a = look();
  await setView(v => {{ v.listings[0].intros[0].thread.push({{ mine: true, text: "Yes", at: "2026-11-28T10:05:00+00:00" }}); }});
  out.b = look();""", self.view([("Bea", "connected", theirs)]))
        self.assertEqual(out["a"]["notes"], ["nt-c-i0"])
        self.assertEqual(out["a"]["words"], ["Bea is waiting for your reply"])
        self.assertEqual(out["a"]["dots"], 1)
        self.assertNotIn("QZXSECRET", out["a"]["html"])  # never what a chat holds
        self.assertIsNone(out["b"]["notes"])  # answered: gone

    def test_mark_all_read_hides_them_until_something_new_comes(self):
        """Mark all read, at the top right of the list (the owner's choice): every row shown goes, nothing is sent, and
        the area goes with them; a row comes back only once what it counts changes (another message). Kept on this
        browser as keys and counts only, and dropped at log out."""
        msg = [{"mine": False, "text": "hi", "at": "2026-11-28T10:00:00+00:00"}]
        out = self.run_page(f"""{self.LOOK} out.a = look(); out.head = env.el("chat-notes").querySelector(".notes-head").innerHTML;
  env.click("notes-read"); await env.advance(20); out.b = look(); out.sent = msgs();
  out.kept = env.ctx.window.localStorage.getItem("belong.notesRead");
  await setView(v => {{ v.listings[0].intros[0].thread.push({{ mine: false, text: "again", at: "2026-11-28T10:09:00+00:00" }}); }});
  out.c = look();""", self.view([("Bea", "connected", msg), ("Cy", "connected", [])]))
        self.assertEqual(len(out["a"]["notes"]), 2)
        self.assertIn('id="notes-read"', out["head"])
        self.assertIn("Mark all read", out["head"])
        self.assertLess(out["head"].index("Notifications"), out["head"].index("Mark all read"))  # on the right
        self.assertIsNone(out["b"]["notes"])  # all gone, the heading too
        self.assertEqual(out["sent"], [])  # marking read sends nothing
        self.assertNotIn("Bea", out["kept"] or "")  # keys and counts, never names
        self.assertEqual(out["c"]["words"], ["You have new messages from Bea"])  # a new message brings its row back
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("store.del(notesReadKey())", js[js.index("async function logout()"):])

    def test_the_rows_stack_full_width_apart_from_the_suggestion_chips(self):
        css = (WEB / "app.css").read_text(encoding="utf-8")
        rule = lambda sel: css[css.index(sel + " {"):css.index("}", css.index(sel + " {"))]
        self.assertIn("flex-direction: column", rule(".note-list"))
        self.assertNotIn("wrap", rule(".note-list"))
        self.assertIn("width: 100%", rule(".note-btn"))
        self.assertIn("white-space: normal", rule(".note-btn"))
        self.assertNotIn("radius-pill", rule(".note-btn"))
        self.assertNotIn("chat-notes", rule(".chat-prompts .prompt-list"))
        msg = [{"mine": False, "text": "hi", "at": "2026-11-28T10:00:00+00:00"}, {"mine": False, "text": "there", "at": "2026-11-28T10:01:00+00:00"}]
        out = self.run_page(f"""{self.LOOK} out.a = look(); out.cls = env.el("chat-notes").className;""",
                            self.view([("Bea", "connected", msg), ("Cy", "connected", [])]))
        self.assertEqual(out["a"]["words"], ["You're connected with Cy", "You have new messages from Bea"])
        self.assertEqual((self.rows(out["a"]["html"]), out["a"]["chips"]), (2, 0))
        self.assertNotIn("chat-prompts", out["cls"])  # its own list, never the suggestions' container

    def test_a_match_waiting_names_the_listing_never_the_person_and_takes_its_suggestion(self):
        lid = self.ada["listings"][0]["id"]
        title = self.ada["listings"][0]["title"]
        v = self.view([("QZXNAME", "pending", [])])
        # a reply that put the match on screen, so its panel can be closed (a match no reply refers to waits there)
        v["main_chat"].append({"from": "agent", "text": "Here's a match.", "cards": [{"kind": "match", "id": "i0"}]})
        v["chat_seq"]["main"].append(max(v["chat_seq"]["main"] or [0]) + 1)
        out = self.run_page(f"""{self.LOOK} out.open = look();
  env.click("side-close"); await env.advance(10); out.a = look();
  await setView(v => {{ v.listings[0].intros[0].status = "waiting"; }}); out.b = look();""", v)
        # the panel holds it, and the notification stays in sight above the panel
        self.assertEqual((out["open"]["panel"], out["open"]["notes"]), (True, [f"nt-l-{lid}-matches"]))
        a = out["a"]
        self.assertEqual(a["notes"], [f"nt-l-{lid}-matches"])
        want = f"Any new matches for {title[0].lower() + title[1:]}?"
        self.assertEqual(a["words"], [f"You have new matches on {title[0].upper() + title[1:]}"])  # never a number of them
        self.assertNotIn("QZXNAME", a["html"])
        self.assertNotIn(want, a["prompts"])  # its words once, as a notification
        self.assertIsNone(out["b"]["notes"])  # answered: gone, and the one fixed suggestion stays
        self.assertIn("Any new matches?", out["b"]["prompts"])
        self.assertNotIn(want, out["b"]["prompts"])

    def test_a_question_says_what_waits_and_a_click_sends_the_question_ask(self):
        lid, title = self.ada["listings"][0]["id"], self.ada["listings"][0]["title"]
        v = self.view()
        v["listings"][0]["followups"] = [
            {"question_id": "q-yn", "question_text": "QZXQUESTION also online?", "answer": {"type": "yes_no"}},
            {"question_id": "q-ag", "question_text": "What ages?", "answer": {"type": "age_range"}}]
        v["badges"] = dict(v["badges"], can_check=True, applications=[
            {"ref": f"b{n}", "name": f"Badge {n}", "state": "proof", "proof": {"kinds": ["public_register"]}}
            for n in range(2)])
        out = self.run_page(f"""{self.LOOK} out.a = look();
  env.click(out.a.notes[0]); await env.advance(50); out.sent = msgs();""", v)
        self.assertTrue(out["a"]["panel"])  # "Waiting on you" holds them, and the list stays above it
        self.assertEqual(out["a"]["words"], [f"{title[0].upper() + title[1:]} has questions for you",
                                             "2 badge applications waiting on your proof"])
        self.assertNotIn("QZXQUESTION", out["a"]["html"])
        self.assertEqual(out["sent"], [f"Any new questions for {title[0].lower() + title[1:]}?"])

    def test_a_brand_new_match_no_reply_refers_to_is_a_notification_above_waiting_on_you(self):
        lid, title = self.ada["listings"][0]["id"], self.ada["listings"][0]["title"]
        out = self.run_page(f"""{self.LOOK} out.a = look(); out.head = env.el("h-side") && env.el("h-side").textContent;
  out.close = !!env.el("side-close"); env.click(out.a.notes[0]); await env.advance(50); out.sent = msgs();""",
                            self.view([("QZXNAME", "pending", [])]))
        self.assertEqual((out["a"]["panel"], out["head"], out["close"]), (True, "Waiting on you", False))
        self.assertEqual(out["a"]["notes"], [f"nt-l-{lid}-matches"])
        self.assertEqual(out["a"]["words"], [f"You have new matches on {title[0].upper() + title[1:]}"])
        self.assertNotIn("QZXNAME", out["a"]["html"])
        self.assertEqual(out["sent"], [f"Any new matches for {title[0].lower() + title[1:]}?"])

    def test_the_most_waiting_first_at_most_five_and_a_shared_name_is_never_guessed(self):
        msg = [{"mine": False, "text": "hi", "at": "2026-11-28T10:00:00+00:00"}]
        people = [(n, "connected", [dict(msg[0], at=f"2026-11-28T1{k}:00:00+00:00")]) for k, n in
                  enumerate(["Ana", "ana", "Bo", "Cy", "Di", "Ed", "Fa"])]
        out = self.run_page(f"""{self.LOOK} out.a = look();""", self.view(people))
        self.assertEqual(out["a"]["words"], [f"You have a new message from {n}" for n in ("Fa", "Ed", "Di", "Cy", "Bo")])
        out = self.run_page(f"""{self.LOOK} out.a = look(); env.click(out.a.notes[0]); await env.advance(50); out.sent = msgs();""",
                            self.view(people[:2]))
        self.assertEqual(out["a"]["words"], ["You have a new message"])  # two named Ana: one row, no name guessed
        self.assertEqual(out["sent"], ["Show my connections"])
        self.assertNotIn("Show my connections", out["a"]["prompts"])

    def test_a_badge_waiting_on_proof_and_opportunities_not_yet_on_screen(self):
        v = self.view()
        v["badges"] = dict(v["badges"], can_check=True, applications=[{"ref": "b1", "name": "Lifeguard", "state": "proof",
                                                                       "proof": {"kinds": ["public_register"]}}])
        v["tab"] = dict(v["tab"], opportunities=True)
        v["view"] = dict(v["view"], hide=["opportunities"])
        v["opportunities"] = [{"id": "o1", "view": {"fields": {"first_name": "Zed", "seeking": "a rowing partner"}},
                               "missing": [], "category": "x"}]
        out = self.run_page(f"""{self.LOOK} out.a = look();
  env.click("nt-opportunities"); await env.advance(50); out.sent = msgs();
  await setView(v => {{ v.main_chat.push({{ from: "agent", text: "Here are your opportunities.", cards: [{{ kind: "opportunities", id: null }}] }});
    v.chat_seq.main.push(Math.max(0, ...v.chat_seq.main) + 1); }});
  env.click("side-close"); await env.advance(10); out.b = look();""", v)
        self.assertEqual(out["a"]["words"], ["1 badge application waiting on your proof", "New opportunities"])
        self.assertNotIn("Zed", out["a"]["html"])
        self.assertNotIn("Any opportunities?", out["a"]["prompts"])  # dedupe by the words sent
        self.assertEqual(out["sent"], ["Any opportunities?"])
        self.assertEqual(out["b"]["words"], ["1 badge application waiting on your proof"])  # the card was on screen: no longer new


class TheTour(_Page, unittest.TestCase):
    # The tour is no longer offered by itself: a first visit (seen=False) starts it as Settings' Tour row does.
    OPENING = 'if (!env.ctx.window.BelongTour.active && env.ctx.window.innerWidth >= 1024 && !JSON.parse(env.storage.getItem("belong.tour") || "{}").seen) { await env.ctx.window.BelongTour.start(); await env.advance(50); }'
    @classmethod
    def setUpClass(cls):
        s = probe._real_world(13)
        try:
            slot = probe._real_account(s, "Dara")
            cls.empty = app_view(s, slot)
        finally:
            s.store.close()
        cls.data = json.loads((WEB / "tour" / "tour.json").read_text(encoding="utf-8"))

    def test_the_steps_their_order_lines_and_narration(self):
        self.assertEqual([s["id"] for s in self.data["steps"]], TOUR_ORDER)
        self.assertEqual([i for g in self.data["legend"] for i in g["steps"]], TOUR_ORDER)
        for step in self.data["steps"]:
            self.assertNotIn("[", step["line"])
            self.assertTrue((WEB / "tour" / "voice" / f"{step['audio']}.mp3").is_file(), step["audio"])
        self.assertEqual(self.data["intro"]["line"], "This is Maya's Belong.\nFeel free to click around; nothing here is saved.")
        self.assertTrue((WEB / "tour" / "voice" / f"{self.data['intro']['audio']}.mp3").is_file())
        self.assertEqual(self.data["steps"][-1]["line"], "And that's the tour! Using Belong, I've found matches for all the little things I love doing. Now go find yours!")

    def test_started_it_sends_nothing_and_leaving_shows_their_own(self):
        # Never offered by itself now: their own Belong opens first, then the tour starts as Settings' Tour row starts it.
        out = self.run_page("""
  out.offered = !!env.el("tour-card") && env.page().includes("Start tour");
  out.appOpenedBefore = env.calls.some(c => c.url === "/me/do/app_opened");
  const readsBefore = env.calls.filter(c => c.url.startsWith("/me/phone")).length;
  env.click("tour-start"); env.click("tour-play"); await env.advance(5000);   // playing the whole tour, in the middle of a step now
  out.bars = [];
  for (let g = 0; g < 4; g++) {   // each entry of the legend, the first one taking over from the play Start began
    // clicking around between steps: pressing things the person may press
    if (env.el("nav-found")) { env.click("nav-found"); await env.advance(50); env.click("nav-belong"); await env.advance(50); }
    const p = env.ctx.window.BelongTour.playGroup(g);
    await env.settle(p);
    out.bars.push(!!env.el("tour-legend"));
  }
  out.done = env.page().includes("Start using Belong");
  out.maya = env.page().includes("Maya");
  out.sent = env.writes().filter(c => !(c.method === "GET" && c.url.startsWith("/me/phone")) && c.url !== "/me/do/app_opened" && c.url !== "/me/state");
  out.gotPhoneDuring = env.calls.filter(c => c.url.startsWith("/me/phone")).length - readsBefore;
  env.click("tour-use"); await env.advance(200);
  out.after = env.app(); out.afterCalls = env.calls.slice(-4).map(c => c.method + " " + c.url);
  out.tourPref = JSON.parse(env.storage.getItem("belong.tour"));""", self.empty, seen=False)
        self.assertTrue(out["offered"])
        self.assertTrue(out["appOpenedBefore"])   # their own Belong first: nothing offers the tour by itself
        self.assertEqual(out["bars"], [True] * 4)
        self.assertTrue(out["done"])
        self.assertTrue(out["maya"])
        self.assertEqual(out["sent"], [])  # nothing but the tour's own files while it ran
        self.assertEqual(out["gotPhoneDuring"], 0)  # no read of their own while it ran
        self.assertIn("GET /me/phone", out["afterCalls"])
        self.assertIn("POST /me/do/app_opened", out["afterCalls"])
        self.assertNotIn("Maya", out["after"])
        self.assertNotIn("Lucía", out["after"])
        self.assertIn("Dara", out["after"])
        self.assertEqual(out["tourPref"], {"seen": True, "muted": False})

    @full_only
    def test_every_way_of_playing_a_step_closes_the_welcome_or_last_card(self):
        # The welcome card and the last step's card are what the tour shows between steps: however a step starts
        # (Start the tour, the legend's Play, a step in its list, or BelongTour's own calls), the
        # card goes first, so no step plays underneath it.
        for width in (1440, 1024):   # the dashboard's layout (the tour plays there alone)
            for how in ("tour-next", "jump", "playGroup", "playAll"):
                with self.subTest(width=width, how=how):
                    out = self.run_page("""
  const T = env.ctx.window.BelongTour, how = %s;
  out.before = !!env.el("tour-card");
  if (how === "playGroup") T.playGroup(0); else if (how === "playAll") T.playAll();
  else if (how === "jump") env.ctx.document.querySelector('[data-tour="jump"][data-n="0"]').click();
  else env.click(how);
  await env.advance(200);
  out.during = !!env.el("tour-card"); out.current = T.current;
  if (how === "playGroup") {
    for (let g = 1; g < 4; g++) { const p = T.playGroup(g); await env.settle(p); }
    out.done = !!env.el("tour-use");
    T.playGroup(3); await env.advance(200);
    out.replay = !!env.el("tour-card");
  }""" % json.dumps(how), self.empty, width=width, seen=False)
                    self.assertTrue(out["before"])
                    self.assertFalse(out["during"], out)
                    self.assertGreaterEqual(out["current"], 0)
                    if how == "playGroup":
                        self.assertTrue(out["done"])
                        self.assertFalse(out["replay"])

    def test_a_match_card_turns_green_on_yes_and_blinks_red_then_goes_on_not_now(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour, A = env.ctx.window.BelongApp;
  const lena = () => A.view.listings.find(l => l.id === "t-movies").intros.some(i => i.intro_id === "i-lena");
  env.click("dno-i-lena"); await env.advance(300);
  const lenaCard = () => [...env.ctx.document.querySelectorAll(".intro")].find(c => c.innerHTML.includes("dno-i-lena"));
  out.noClass = lenaCard() ? lenaCard().className : null; out.stillThere = lena();
  env.click("dno-i-lena"); await env.advance(1200);   // pressing again while it plays does nothing more
  out.gone = !lena() && !env.el("dno-i-lena");
  env.click("dyes-i-lucia"); await env.advance(100);
  out.yesClass = (env.app().match(/class="card sm intro[^"]*"/g) || []).join(" ");
  await env.advance(1000);
  const classes = () => (env.app().match(/class="card sm intro[^"]*"/g) || []).join(" ");
  out.waiting = classes();   // she hasn't answered yet: the outline only
  await env.advance(3000);
  out.both = classes();      // she said yes too: the whole card green
  const c = env.ctx.document.querySelector(".intro.said-yes"); out.stays = !!c;""", self.empty, seen=False)
        self.assertIn("deciding-no", out["noClass"])
        self.assertTrue(out["stillThere"])   # the red blink and fade play before the choice goes
        self.assertTrue(out["gone"])
        self.assertIn("yes-now", out["yesClass"])
        self.assertTrue(out["stays"])         # green while waiting and once introduced
        self.assertIn("said-yes", out["waiting"]); self.assertNotIn("both-yes", out["waiting"])
        self.assertIn("both-yes", out["both"])

    def test_captions_show_the_line_being_said_and_mute_is_a_real_mute(self):
        # Sound and captions sit at the right of the legend's row of buttons; captions (on by default, and muting keeps
        # them on) show the line being said, a sentence at a time; Mute silences the voice that is playing, and unmuting
        # brings the same voice back where it is.
        out = self.run_page("""
  const T = env.ctx.window.BelongTour, cap = () => { const el = env.el("tour-caption"); return el ? el.textContent : null; };
  // voices that keep time as real ones do: each lasts its line's length, and knows where it is
  const D = { "1a": 14.9 }, made = [];
  env.ctx.Audio = env.ctx.window.Audio = class { constructor(src) { this.src = src; this._l = {}; this.t0 = env.now; this.duration = D[src.split("/").pop().replace(".mp3", "")] || 3; made.push(this); }
    get currentTime() { return Math.min(this.duration, (env.now - this.t0) / 1000); }
    addEventListener(t, f) { this._l[t] = f; } play() { env.ctx.setTimeout(() => this._l.ended && this._l.ended(), this.duration * 1000); return Promise.resolve(); } pause() {} };
  const row = env.el("tour-legend").querySelector(".t-actions").innerHTML;
  out.inRow = row.includes('id="tour-mute"') && row.includes('id="tour-cc"') && row.indexOf('id="tour-leave"') < row.indexOf('id="tour-cc"');
  env.click("tour-mute"); await env.advance(10);
  out.cc = env.el("tour-cc").getAttribute("aria-pressed");
  const p = T.playGroup(0); await env.advance(1500);
  out.first = cap(); out.audios = made.length; out.muted = made[0] && made[0].muted;   // the voice plays on, muted
  await env.advance(5000);
  out.later = cap(); out.stillOn = T.steps[T.current];
  env.click("tour-cc"); await env.advance(300);
  out.off = cap();
  // unmuted part-way through the line: the same voice is heard again where it is (nothing starts over)
  const before = made.length; env.click("tour-mute"); await env.advance(50);
  out.restarted = made.length - before; out.sameStep = T.steps[T.current]; out.heard = made[made.length - 1].muted === false;""", self.empty, seen=False)
        said = self.data["steps"][0]["said"]
        self.assertTrue(out["inRow"])   # in the legend's row of buttons, after Skip tour
        self.assertEqual(out["cc"], "true")
        self.assertEqual(out["audios"], 1)
        self.assertTrue(out["muted"])
        self.assertEqual(out["stillOn"], "1a")   # the muted voice keeps its time: still on 1a's line
        self.assertTrue(out["first"] and said.startswith(out["first"]), out["first"])   # its first sentence
        self.assertTrue(out["later"] and out["later"] in said and out["later"] != out["first"], out["later"])
        self.assertIsNone(out["off"])
        self.assertEqual(out["restarted"], 0)
        self.assertTrue(out["heard"])   # the same voice, no longer muted
        self.assertEqual(out["sameStep"], "1a")

    def test_captions_are_on_by_default_and_a_voice_the_browser_wont_play_still_keeps_its_time(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  env.ctx.Audio = env.ctx.window.Audio = class { constructor() { this._l = {}; } addEventListener(t, f) { this._l[t] = f; } play() { return Promise.reject(new Error("NotAllowedError")); } pause() {} };
  out.before = env.el("tour-cc") ? env.el("tour-cc").getAttribute("aria-pressed") : null;
  T.playGroup(0); await env.advance(1500);
  out.cc = env.el("tour-cc").getAttribute("aria-pressed"); out.caption = !!env.el("tour-caption");
  await env.advance(6000); out.stillOn = T.steps[T.current];   // silently, 1a still takes its 14.9 s
  env.click("tour-cc"); await env.advance(300); out.off = !env.el("tour-caption");
  out.pref = JSON.parse(env.storage.getItem("belong.tour")).captions;""", self.empty, seen=False)
        self.assertEqual(out["before"], "true")
        self.assertEqual(out["cc"], "true")
        self.assertTrue(out["caption"])
        self.assertEqual(out["stillOn"], "1a")
        self.assertTrue(out["off"])
        self.assertIs(out["pref"], False)   # turned off, remembered

    def test_skip_asks_first_and_keep_watching_plays_on(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  env.click("tour-start"); env.click("tour-play"); await env.advance(3000);
  out.label = env.el("tour-leave").textContent.trim();
  env.click("tour-leave"); await env.advance(100);
  out.asked = env.el("tour-confirm") ? env.el("tour-confirm").textContent : null; out.paused = !!env.el("tour-resume");
  env.click("tour-skip-stay"); await env.advance(500);
  out.closed = !env.el("tour-confirm"); out.playing = !!env.el("tour-pause");
  env.click("tour-leave"); await env.advance(100); env.click("tour-skip-go"); await env.advance(300);
  out.left = !env.el("tour-legend") && !env.el("tour-confirm");""", self.empty, seen=False)
        self.assertEqual(out["label"], "Skip")
        self.assertIn("Are you sure you want to skip the tour and head to your new dashboard?", out["asked"])
        self.assertTrue(out["paused"])
        self.assertTrue(out["closed"] and out["playing"])
        self.assertTrue(out["left"])

    def test_the_concierge_sets_subjects_apart_and_can_show_one_subjects_history_alone(self):
        out = self.run_page("""
  const A = env.ctx.window.BelongApp, log = () => { const el = env.ctx.document.querySelector("[data-log]"); return el ? el.innerHTML : ""; };
  env.click("row-t-movies"); await env.advance(50);   // one of their listings open
  env.type("comp-main", "Could it say evenings only"); env.click("send-main"); await env.advance(2000);
  const h = log(), at = h.indexOf("Could it say evenings only");
  out.lined = h.lastIndexOf('class="topic-break"', at) > h.lastIndexOf("bubble", at - 40);   // a line before the new subject
  out.timed = h.slice(at).includes('class="msg-time');
  out.before = (h.match(/class="bubble /g) || []).length;
  env.click("c-history"); await env.advance(50);
  const k = log();
  out.pressed = env.el("c-history").getAttribute("aria-pressed"); out.title = env.el("c-history").getAttribute("title");
  out.after = (k.match(/class="bubble /g) || []).length; out.kept = k.includes("Could it say evenings only");
  out.noLines = !k.includes("topic-break");
  out.aboutOthers = k.includes("dinner");   // a message about another listing is left out""", self.empty, seen=False)
        self.assertTrue(out["lined"])
        self.assertTrue(out["timed"])
        self.assertEqual(out["pressed"], "true")
        self.assertEqual(out["title"], "Show relevant chat history only")
        self.assertTrue(out["kept"])
        self.assertLess(out["after"], out["before"])
        self.assertTrue(out["noLines"])
        self.assertFalse(out["aboutOthers"])

    def test_the_end_card_thanks_them_and_keep_exploring_stays_and_the_minimized_list_is_one_row(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  env.click("tour-min"); await env.advance(50);
  const lg = env.el("tour-legend");
  out.mini = [lg.textContent.includes("Belong Tour"), !!lg.querySelector(".t-mini"), lg.querySelector(".t-name").textContent,
              !!lg.querySelector(".t-mini .icon-sq svg"), lg.querySelector(".t-mini .icon-sq").textContent.trim()];
  env.click("tour-min"); await env.advance(50);
  const p = T.playGroup(3); await env.settle(p);
  out.end = env.el("tour-card") ? env.el("tour-card").textContent : null;
  out.mark = env.el("tour-card").innerHTML.includes("belong-wordmark");
  env.click("tour-explore"); await env.advance(100);
  out.explored = [!env.el("tour-card"), !!env.el("tour-legend"), env.page().includes("Maya")];""", self.empty, seen=False)
        self.assertEqual(out["mini"], [False, True, "Your profile", True, ""])   # the step, its fill, a play icon only
        self.assertIn("Thanks for taking the tour!", out["end"])
        self.assertIn("Keep exploring", out["end"])
        self.assertIn("Start using Belong", out["end"])
        self.assertTrue(out["mark"])
        self.assertEqual(out["explored"], [True, True, True])   # Maya's Belong stays, to click around in

    def test_starting_at_a_later_entry_fills_the_ones_before_it(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  env.ctx.document.querySelector('[data-tour="jump"][data-n="2"]').click(); await env.advance(500);
  const fills = () => [...env.el("tour-legend").querySelectorAll(".t-fill")].map(el => parseFloat(el.style.width));
  out.fills = fills();
  // and back to an earlier one: it and the ones after it are empty again, to fill as they play
  env.ctx.document.querySelector('[data-tour="jump"][data-n="1"]').click(); await env.advance(500);
  out.back = fills();""", self.empty, seen=False)
        self.assertEqual(out["fills"][:2], [100, 100])
        self.assertLess(out["fills"][2], 100)
        self.assertEqual(out["fills"][3], 0)
        self.assertEqual(out["back"][0], 100)
        self.assertLess(out["back"][1], 20)
        self.assertEqual(out["back"][2:], [0, 0])

    @full_only
    def test_play_and_a_step_in_the_list_play_on_to_the_end_and_there_is_no_play_all(self):
        # The owner's choice: Play is Play all. After one entry, Play goes on through the rest; so does a step chosen in
        # the list, and Resume after a pause.
        for how in ("tour-next", "jump"):
            with self.subTest(how=how):
                out = self.run_page("""
  const T = env.ctx.window.BelongTour, how = %s;
  out.allButton = !!env.el("tour-all");
  const p = T.playGroup(0); await env.settle(p);
  out.allAfter = !!env.el("tour-all"); out.label = env.el("tour-next").textContent.trim();
  if (how === "jump") env.ctx.document.querySelector('[data-tour="jump"][data-n="1"]').click(); else env.click(how);
  for (let n = 0; n < 3000 && !env.el("tour-use"); n++) await env.advance(100);
  out.done = !!env.el("tour-use");""" % json.dumps(how), self.empty, seen=False)
                self.assertFalse(out["allButton"] or out["allAfter"])
                self.assertEqual(out["label"], "Play")
                self.assertTrue(out["done"])

    def test_leaving_while_a_tour_reply_is_on_its_way_leaves_the_real_page_idle_and_its_own(self):
        out = self.run_page("""
  env.click("tour-start"); env.click("tour-play"); await env.advance(5000);
  const A = env.ctx.window.BelongApp;
  env.type("comp-main", "Something to say to the tour"); env.click("send-main"); await env.advance(10);
  out.busyInTour = A.busy;
  env.ctx.window.BelongTour.leave(); await env.advance(5000);
  out.busyAfter = A.busy;
  out.after = env.app();""", self.empty, seen=False)
        self.assertTrue(out["busyInTour"])
        self.assertFalse(out["busyAfter"])
        self.assertNotIn("Maya", out["after"])
        self.assertIn("Dara", out["after"])

    def test_a_message_the_story_doesnt_script_goes_to_the_persons_agent_and_changes_only_the_tours_copy(self):
        # Anything typed to the tour's Concierge that its story doesn't script goes, with the sample as it is now, to
        # the tour's Concierge on the server (tour_agent.py); what comes back changes the tour's own copy alone. With no
        # answer from it, the tour's own fixed words.
        draft = {"intent_text": "A chess partner", "exactness": 0.6, "fields": [
            {"key": "first_name", "label": "First name", "value": "Maya", "visibility": "shown", "enabled": True, "locked": True},
            {"key": "seeking", "label": "Looking for", "value": "a chess partner", "visibility": "shown", "enabled": True}]}
        answer = {"reply": "I started a listing for a chess partner and deleted your movie listing.", "opened": ["t-new-1"],
                  "effects": [{"op": "new", "id": "t-new-1", "listing": {"id": "t-new-1", "n": 7, "title": "New listing",
                               "listed": False, "active": True, "has_profile": False, "kind": None, "draft": None, "chat": [],
                               "intros": [], "followups": [], "prefs": {"notify_close": False, "notify_questions": False},
                               "offers": [], "show_requests": [], "entry": None, "unsaved": False, "agent_busy": False, "wants": None}},
                              {"op": "listing", "id": "t-new-1", "title": "a chess partner", "draft": draft,
                               "said": "A chess partner", "reply": "Which evenings suit you?", "ready": False},
                              {"op": "delete", "id": "t-movies"}]}
        for answered in (True, False):
            with self.subTest(answered=answered):
                out = self.run_page("""
  const A = env.ctx.window.BelongApp, sent = [];
  env.onTour = body => { sent.push(body); return %s ? { body: %s } : null; };
  env.click("tour-start"); await env.advance(8000);   // the intro, then it waits for Play
  env.type("comp-main", "Find me a chess partner and delete the movie listing"); env.click("send-main");
  await env.advance(3000);
  out.sent = sent.map(b => ({ text: b.text, ids: b.sample.listings.map(l => l.id), last: (b.sample.main_chat.slice(-1)[0] || {}).text }));
  out.ids = A.view.listings.map(l => l.id);
  const n = A.view.listings.find(l => l.id === "t-new-1");
  out.newOne = n ? [n.title, n.chat.map(m => m.from + ":" + m.text)] : null;
  const said = A.view.main_chat.filter(m => m.from === "agent");
  out.reply = said[said.length - 1].text; out.busy = A.view.main_busy;
  out.writes = env.writes().filter(c => c.url.startsWith("/me/do/") && c.url !== "/me/do/app_opened").length;   // (their own Belong opened before the tour started)""" % (json.dumps(answered), json.dumps(answer)),
                                    self.empty, seen=False)
                self.assertEqual(len(out["sent"]), 1)
                self.assertEqual(out["sent"][0]["text"], "Find me a chess partner and delete the movie listing")
                self.assertIn("t-movies", out["sent"][0]["ids"])
                self.assertNotEqual(out["sent"][0]["last"], out["sent"][0]["text"])  # the chat so far, without the new message
                self.assertEqual(out["writes"], 0)  # nothing to the person's own account
                self.assertFalse(out["busy"])
                if answered:
                    self.assertNotIn("t-movies", out["ids"])
                    self.assertEqual(out["newOne"], ["a chess partner", ["main:A chess partner", "agent:Which evenings suit you?"]])
                    self.assertEqual(out["reply"], answer["reply"])
                else:
                    self.assertIn("t-movies", out["ids"])
                    self.assertIsNone(out["newOne"])
                    self.assertIn(out["reply"], json.loads((WEB / "tour" / "tour.json").read_text())["concierge"]["canned"])

    def test_pausing_while_the_tours_concierge_answers_never_leaves_it_busy(self):
        out = self.run_page("""
  const A = env.ctx.window.BelongApp, T = env.ctx.window.BelongTour;
  env.onTour = () => ({ delay: 5000, body: { reply: "Late words.", effects: [{ op: "delete", id: "t-movies" }], opened: [] } });
  env.click("tour-start"); env.click("tour-play"); await env.advance(3000);
  env.type("comp-main", "Something the story doesn't script"); env.click("send-main");
  await env.advance(1500);   // the request is out
  out.busyBefore = A.view.main_busy;
  env.click("tour-pause"); await env.advance(8000);
  out.busyAfter = A.view.main_busy;
  out.late = A.view.main_chat.some(m => m.text === "Late words.") || !A.view.listings.some(l => l.id === "t-movies");
  out.sendable = !(env.el("comp-main") || {}).disabled;""", self.empty, seen=False)
        self.assertTrue(out["busyBefore"])
        self.assertFalse(out["busyAfter"])
        self.assertFalse(out["late"])  # an answer for a copy that was let go changes nothing
        self.assertTrue(out["sendable"])

    @full_only
    def test_each_step_plays_from_its_checkpoint_whatever_was_changed_between(self):
        out = self.run_page("""
  env.click("tour-start"); env.click("tour-play"); await env.advance(5000);   // playing the whole tour, in the middle of a step now
  const T = env.ctx.window.BelongTour, A = env.ctx.window.BelongApp;
  let p = T.playGroup(1); await env.settle(p);   // a new listing, to the end of its steps (taking over)
  out.tennis = A.view.listings.some(l => l.id === "t-tennis" && l.listed);
  out.change = A.view.listings.find(l => l.id === "t-tennis").chat.filter(m => m.from === "change").map(m => m.text);
  // meddle: delete the new listing, say no to everyone on another, wander off to Found
  env.click("row-t-tennis"); await env.advance(50); env.click("gear-btn"); await env.advance(50); env.click("gear-del"); await env.advance(50);
  env.click("del-go"); await env.advance(50);
  env.click("row-t-movies"); await env.advance(50);
  for (const id of ["dno-i-lucia", "dno-i-lena"]) { if (env.el(id)) { env.click(id); await env.advance(50); } }
  env.click("nav-found"); await env.advance(50);
  out.meddled = !A.view.listings.some(l => l.id === "t-tennis");
  env.ctx.document.querySelector('[data-tour="jump"][data-n="1"]').click();   // the new listing again: settings, its last
  for (let n = 0; n < 600 && T.steps[T.current] !== "2d"; n++) await env.advance(100);   // (it was on "4" when pressed)
  for (let n = 0; n < 600 && T.steps[T.current] !== "4"; n++) await env.advance(100);
  await env.advance(300);
  out.settings = [A.view.listings.some(l => l.id === "t-tennis"), A.ui.selected, T.current];   // its checkpoint has it back
  await env.advance(60000);
  p = T.playGroup(2); await env.settle(p);   // matches, to say yes: Lucía is there again, and says yes too
  const movies = A.view.listings.find(l => l.id === "t-movies");
  out.lucia = movies.intros.find(i => i.intro_id === "i-lucia").status;
  out.lena = movies.intros.some(i => i.intro_id === "i-lena");
  out.sent = env.writes().filter(c => !c.url.startsWith("/me/phone"));""", self.empty, seen=False, hash="#tour")
        self.assertTrue(out["tennis"])
        # The part is named as its label reads on the profile, never lowercased into the sentence.
        self.assertEqual(out["change"], ["You changed \u201cWhen\u201d on your profile."])
        self.assertTrue(out["meddled"])
        self.assertEqual(out["settings"], [True, "t-tennis", 6], out["settings"])  # step 4, the seventh of the list
        self.assertEqual(out["lucia"], "connected")
        self.assertFalse(out["lena"])  # Not now (the step before) took her off, as the story has it
        self.assertEqual(out["sent"], [])

    @full_only
    def test_start_the_tour_plays_every_step_in_order_to_the_end_card(self):
        # Start the tour is the only press: every step plays, in the legend's order, and the last step's card ends it.
        for width in (1440, 1024):   # the dashboard's layout (the tour plays there alone)
            with self.subTest(width=width):
                out = self.run_page("""
  const T = env.ctx.window.BelongTour, order = [];
  env.click("tour-start"); env.click("tour-play");
  for (let n = 0; n < 4800 && !env.el("tour-use"); n++) {
    await env.advance(250); const c = T.steps[T.current]; if (c !== undefined && order[order.length - 1] !== c) order.push(c);
  }
  out.order = order; out.missed = T.missed; out.done = !!env.el("tour-use");
  out.legend = env.el("tour-legend").textContent; out.leave = env.el("tour-leave").textContent;""",
                                    self.empty, width=width, seen=False)
                self.assertEqual(out["order"], TOUR_ORDER)
                self.assertEqual(out["missed"], [])
                self.assertTrue(out["done"])
                self.assertIn("4 of 4", out["legend"])
                self.assertEqual(out["leave"], "Finish")

    @full_only
    def test_a_step_starts_from_the_screen_as_it_is_unless_the_person_changed_it(self):
        # A step that starts where the step before left off is not redrawn (no flash between steps); one the person
        # changed something on since (a menu opened, words typed, another page) is put back to its checkpoint first.
        for width in (1440, 1024):   # the dashboard's layout (the tour plays there alone)
            with self.subTest(width=width):
                out = self.run_page("""
  const T = env.ctx.window.BelongTour, A = env.ctx.window.BelongApp;
  let redraws = 0; const orig = A.restore; A.restore = function (s, v) { redraws++; return orig.call(this, s, v); };
  let p = T.playGroup(0); await env.settle(p);         // 0, 1a, 1b: each from where the last left off
  p = T.playGroup(1); await env.settle(p);             // nothing changed since: the same
  out.untouched = redraws;
  // Changed between steps, though nothing in the story's view or the page's places: the menu open, words typed.
  env.click(A.isDesk() ? "user-chip" : "menu-btn"); await env.advance(50);
  out.menuOpen = A.ui.menu;
  if (env.el("comp-main")) { env.type("comp-main", "Words not sent"); await env.advance(50); }
  out.typed = Object.values(A.ui.drafts).some(Boolean);
  p = T.playGroup(2); await env.advance(10);
  out.changed = [redraws, A.ui.menu, Object.values(A.ui.drafts).some(Boolean)];
  await env.settle(p);
  // Another page: put back too.
  env.click(A.isDesk() ? "nav-found" : env.el("home-btn") ? "home-btn" : "tab-found"); await env.advance(50);
  const before = redraws; p = T.playGroup(3); await env.advance(10);
  out.moved = redraws - before;
  await env.settle(p);
  out.missed = T.missed;""", self.empty, width=width, seen=False)
                self.assertEqual(out["untouched"], 0, out)
                self.assertTrue(out["menuOpen"])
                self.assertEqual(out["changed"], [1, False, False], out)
                self.assertEqual(out["moved"], 1, out)
                self.assertEqual(out["missed"], [])

    @full_only
    def test_a_play_taken_over_mid_step_never_presses_on_the_newer_ones_screen(self):
        # The person presses a legend entry while Start the tour is playing a step (the pointer on its way, words being
        # typed), or while that entry is still being replayed up to its first step (then another): every older play stops
        # where it is and presses, types or replays nothing more, and the newest plays as written.
        for at in (300, 1000, 2500, 4000):
            for jumps in ([0], [1], [2, 3]):
                with self.subTest(at=at, jumps=jumps):
                    out = self.run_page("""
  const T = env.ctx.window.BelongTour, A = env.ctx.window.BelongApp, at = %d, jumps = %s;
  out.warned = []; env.ctx.console = Object.assign({}, console, { warn: m => out.warned.push(String(m)) });
  const jump = n => env.ctx.document.querySelector('[data-tour="jump"][data-n="' + n + '"]').click();
  env.click("tour-start"); env.click("tour-play");
  for (let k = 0; k < 200 && T.steps[T.current] !== "1a"; k++) await env.advance(100);
  await env.advance(at);
  jump(jumps[0]);
  if (jumps.length > 1) { await env.advance(500); out.replaying = T.steps[T.current]; jump(jumps[1]); }
  const n = jumps[jumps.length - 1];
  const first = { 0: "1a", 1: "2a", 3: "5a" }[n], last = "7";   // every play goes on to the end of the tour
  // Until the newest play's own first step is under way, nothing it hasn't done yet may happen: the menu stays shut
  // (the profile's first press opens it), no new listing starts matching.
  out.early = []; const t0 = env.now;
  for (let k = 0; k < 900 && T.steps[T.current] !== first; k++) {
    await env.advance(100);
    const ten = A.view.listings.find(l => l.id === "t-tennis");
    if (A.ui.menu || (n === 3 ? false : ten && ten.listed)) out.early.push([T.steps[T.current], A.ui.menu, !!(ten && ten.listed)]);
  }
  out.took = env.now - t0;   // the replay to its first step runs fast: no pointer, no waiting
  if (n !== 0) for (let k = 0; k < 30; k++) { await env.advance(100); if (A.ui.menu) out.early.push([T.steps[T.current], "menu"]); }
  for (let k = 0; k < 4000 && !(T.steps[T.current] === last && !env.el("tour-pause")) && !env.el("tour-use"); k++) await env.advance(100);
  await env.advance(5000);
  out.missed = T.missed; out.current = T.steps[T.current];
  out.pets = A.view.info.find(i => i.key === "me:pets").values;
  const ten = A.view.listings.find(l => l.id === "t-tennis");
  out.tennis = ten ? [ten.listed, ten.draft.fields.find(f => f.key === "when").value] : null;
  const lucia = A.view.listings.find(l => l.id === "t-movies").intros.find(i => i.intro_id === "i-lucia");
  out.thread = (lucia.thread || []).length;
  out.open = [A.ui.menu, A.ui.editing, A.ui.gear];""" % (at, json.dumps(jumps)), self.empty, seen=False)
                    self.assertEqual((out["missed"], out["warned"]), ([], []), out)
                    self.assertEqual(out["early"], [], out)
                    self.assertLess(out["took"], 15000, out)
                    self.assertEqual(out["pets"], ["Two cats"])
                    self.assertEqual(out["current"], "7")   # on to the end, whichever entry it was taken over by
                    self.assertEqual(out["tennis"], [True, "Tuesday and Thursday evenings"])
                    self.assertEqual(out["thread"], 3)   # her hello, Lucía's invitation, her yes
                    self.assertEqual(out["open"], [False, None, False], out)

    # The whole tour, played through on the dashboard (it plays there alone): every step finds what it presses and what
    # it points at, and the story ends as written.
    PLAY_ALL = """
  const T = env.ctx.window.BelongTour, A = env.ctx.window.BelongApp;
  out.warned = []; env.ctx.console = Object.assign({}, console, { warn: m => out.warned.push(String(m)) });
  env.click("tour-start"); env.click("tour-play");   // plays the whole tour by itself
  const rings = new Set(), order = [];
  for (let n = 0; n < 4800 && !env.el("tour-use"); n++) {
    await env.advance(250); if (env.el("tour-ring")) rings.add(T.current);
    const c = T.steps[T.current]; if (c !== undefined && order[order.length - 1] !== c) order.push(c);
    if (out.turnAt && n === 20 + 2 * out.turnAt) {   // narrowed mid-tour: it pauses under a notice; wide again, Resume plays on
      env.resize(375, 812); await env.advance(500);
      out.narrowed = [!!env.el("tour-narrow"), !!env.el("tour-resume"), T.steps[T.current]];
      await env.advance(3000); out.held = T.steps[T.current];
      env.resize(1440, 900); await env.advance(500);
      out.widened = !env.el("tour-narrow"); env.click("tour-resume");
    }
  }
  out.rings = [...rings].map(i => T.steps[i]); out.order = order;
  out.missed = T.missed; out.done = !!env.el("tour-use");
  const info = A.view.info.find(i => i.key === "me:pets"), ten = A.view.listings.find(l => l.id === "t-tennis");
  const movies = A.view.listings.find(l => l.id === "t-movies"), lucia = movies.intros.find(i => i.intro_id === "i-lucia");
  out.pets = info.values; out.tennis = ten && [ten.listed, ten.draft.fields.find(f => f.key === "when").value];
  out.lena = movies.intros.some(i => i.intro_id === "i-lena"); out.lucia = lucia.status;
  out.thread = (lucia.thread || []).map(m => [m.mine, m.text]);
  out.sent = env.writes().filter(c => !c.url.startsWith("/me/phone"));"""

    @full_only
    def test_the_whole_tour_plays_on_the_dashboard(self):
        for width in (1440, 1024):
            with self.subTest(width=width):
                # From the tour link: the tour alone, with no real page started first, so anything sent is the tour's.
                out = self.run_page(self.PLAY_ALL, self.empty, width=width, seen=False, hash="#tour")
                self.assertEqual(out["missed"], [])
                self.assertEqual(out["warned"], [])
                self.assertTrue(out["done"])
                self.assertEqual(out["order"], TOUR_ORDER)   # every step, in order, from Start the tour alone
                self.assertEqual(out["pets"], ["Two cats"])
                self.assertEqual(out["tennis"], [True, "Tuesday and Thursday evenings"])
                self.assertFalse(out["lena"])
                self.assertEqual(out["lucia"], "connected")
                self.assertEqual(out["thread"], [[True, "Hi Lucía! So glad we matched. What are your favorite movies?"],
                                                 [False, self.data["replies"]["i-lucia"]], [True, "Sure!"]])
                self.assertEqual(out["sent"], [])
                # No step draws an outline around what it is about (the owner's choice); the camera still frames it.
                self.assertEqual(out["rings"], [])
        # Narrowed past the dashboard's layout in the middle of a step (at several moments): the tour pauses there under
        # the notice and holds; wide again, the notice goes, Resume plays that step again and the story ends as written.
        for turn in (12, 30, 55, 70, 90, 120, 140):
            with self.subTest(turn=turn):
                out = self.run_page("out.turnAt = %d;" % turn + self.PLAY_ALL, self.empty, width=1440, seen=False)
                self.assertEqual(out["narrowed"][:2], [True, True])
                self.assertEqual(out["held"], out["narrowed"][2])
                self.assertTrue(out["widened"])
                self.assertEqual((out["missed"], out["warned"], out["done"]), ([], [], True))
                self.assertEqual((out["pets"], out["tennis"], out["lena"], out["lucia"]),
                                 (["Two cats"], [True, "Tuesday and Thursday evenings"], False, "connected"))
                self.assertEqual(len(out["thread"]), 3)

    def test_a_step_that_cannot_find_its_target_says_so_and_stops(self):
        data = json.loads(json.dumps(self.data))
        step = next(s for s in data["steps"] if s["id"] == "1a")
        step["do"][0] = {"click": "not-on-any-screen"}
        for width in (1440, 1024):
            with self.subTest(width=width):
                out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  out.warned = []; env.ctx.console = Object.assign({}, console, { warn: m => out.warned.push(String(m)) });
  env.click("tour-start"); env.click("tour-play"); await env.advance(120000);   // Start the tour plays on, to the step that can't
  out.missed = T.missed; out.current = T.steps[T.current];
  out.nextOn = !env.el("tour-next").hasAttribute("disabled");""", self.empty, width=width, seen=False,
                                    tour_json=json.dumps(data))
                self.assertEqual([(m["step"], m["what"]) for m in out["missed"]], [("1a", "not-on-any-screen")])
                self.assertEqual(len(out["warned"]), 1)
                self.assertEqual(out["current"], "1a")  # play-all stopped there: the story never runs on without it
                self.assertTrue(out["nextOn"])

    # A stand-in layout: the legend is 300 wide (fewer rows when squeezed), the panels sit where the test puts them.
    LAYOUT = """
  const W = () => env.ctx.window.innerWidth, H = () => env.ctx.window.innerHeight;
  const boxes = {};
  const legendBox = el => { const f2 = el.classList.contains("fit2") || el.classList.contains("min"), f1 = el.classList.contains("fit1");
    const w = f2 ? 200 : 300, h = Math.min(f2 ? 44 : f1 ? 180 : 520, H() - 32);   // its CSS max-height: the window less 32
    const left = el.style.left ? parseFloat(el.style.left) : W() - w - 16, top = el.style.top ? parseFloat(el.style.top) : 16;
    return { left, top, right: left + w, bottom: top + h, width: w, height: h }; };
  env.rectOf = el => {
    if (el.id === "tour-legend") return legendBox(el);
    for (const [sel, r] of Object.entries(boxes)) if (el.matches(sel)) return Object.assign({ width: r.right - r.left, height: r.bottom - r.top }, r);
    return null;
  };
  const meets = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
  const inside = r => r.left >= 0 && r.top >= 0 && r.right <= W() && r.bottom <= H();
  const T = env.ctx.window.BelongTour;
  // The legend as the welcome card leaves it; each test plays the steps it needs itself (playGroup closes the card).
  const lg = env.el("tour-legend");
  Object.defineProperty(lg, "offsetWidth", { get: () => legendBox(lg).width });
  Object.defineProperty(lg, "offsetHeight", { get: () => legendBox(lg).height });
  const legend = () => env.rectOf(lg);
"""

    def test_the_legend_never_moves_by_itself_whatever_a_step_shows_or_the_page_says(self):
        # The owner's choice: the legend stays top right through every step, even over what a step points at, the
        # panel that's in, or the page's own notice; it never shrinks by itself either.
        for width in (1440, 1024):
            with self.subTest(width=width):
                out = self.run_page(self.LAYOUT + """
  const W0 = W();
  boxes[".intro"] = { left: W0 - 400, top: 20, right: W0 - 10, bottom: 300 };
  boxes["#pane-listing"] = { left: W0 - 500, top: 0, right: W0, bottom: H() };
  boxes[".main-profile"] = { left: 0, top: 0, right: W0, bottom: H() };
  boxes["#toast .toast-card"] = { left: W0 - 340, top: 16, right: W0 - 8, bottom: 90 };
  const start = [legend().left, legend().top];
  out.places = new Set(); out.classes = new Set();
  const p = T.playGroup(0); let q = null;
  for (let n = 0; n < 1200; n++) {
    await env.advance(100);
    if (n === 40) env.ctx.document.getElementById("toast").innerHTML = '<div class="toast-card"><span>Notice</span></div>';
    if (n === 300 && !q) { await p; q = T.playGroup(2); }
    out.places.add(legend().left + "," + legend().top); out.classes.add(lg.className);
  }
  if (q) await q;
  out.start = start; out.places = [...out.places]; out.classes = [...out.classes];
  out.inside = inside(legend());""", self.empty, width=width, seen=False)
                self.assertEqual(out["places"], ["%d,%d" % tuple(out["start"])], out)
                self.assertEqual(out["start"][1], 16 if width >= 600 else 8)
                self.assertTrue(all("fit1" not in c and "fit2" not in c for c in out["classes"]), out["classes"])
                self.assertTrue(out["inside"])

    def test_the_legend_stays_inside_the_window_after_a_resize_or_rotation(self):
        out = self.run_page(self.LAYOUT + """
  env.resize(1024, 700); await env.advance(500);
  out.rotated = [inside(legend()), legend()];
  env.resize(1280, 640); await env.advance(500);
  out.rotatedBack = [inside(legend()), legend()];
  env.resize(1440, 900); await env.advance(500);
  out.back = [inside(legend()), legend()];""", self.empty, seen=False)
        for k in ("rotated", "rotatedBack", "back"):
            self.assertTrue(out[k][0], out[k][1])

    def test_a_dragged_legend_stays_where_it_was_put_for_the_rest_of_the_tour(self):
        out = self.run_page(self.LAYOUT + """
  const drag = (x, y) => { const head = lg.querySelector("[data-tour-drag]"), r = legend();
    const ev = (t, cx, cy) => new env.ctx.Event(t, { bubbles: true, button: 0, pointerId: 1, clientX: cx, clientY: cy });
    head.dispatchEvent(ev("pointerdown", r.left + 10, r.top + 10)); head.dispatchEvent(ev("pointermove", x + 10, y + 10)); head.dispatchEvent(ev("pointerup", x + 10, y + 10)); };
  drag(500, 300);
  out.dragged = [legend().left, legend().top];
  // what the steps show sits right under it: it stays anyway
  boxes[".main-profile"] = { left: 400, top: 250, right: 900, bottom: 700 };
  boxes[".main-profile .hidden-band"] = { left: 400, top: 250, right: 900, bottom: 500 };
  out.seen = new Set();
  let p = T.playGroup(0);
  for (let n = 0; n < 600; n++) { await env.advance(100); out.seen.add(legend().left + "," + legend().top); }
  await p; p = T.playGroup(1);
  for (let n = 0; n < 600; n++) { await env.advance(100); out.seen.add(legend().left + "," + legend().top); }
  await env.settle(p);
  out.seen = [...out.seen];
  env.resize(1024, 640); await env.advance(500);
  out.small = inside(legend());""", self.empty, seen=False)
        self.assertEqual(out["dragged"], [500, 300])
        self.assertEqual(out["seen"], ["500,300"])
        self.assertTrue(out["small"])

    def test_the_tour_is_for_the_dashboard_alone(self):
        # The owner's choice: on a window narrower than the dashboard's layout the tour is never offered or started, a
        # first visit there leaves it unseen (offered later on a wider window), and Settings has no Tour row.
        out = self.run_page("""env.click("menu-btn"); await env.advance(10); env.click("mi-settings"); await env.advance(10);
  out.row = !!env.el("set-tour");""", self.empty, width=375)
        self.assertFalse(out["row"])
        out = self.run_page("""await env.advance(500);
  out.tour = !!env.ctx.window.BelongTour.active; out.card = !!env.el("tour-card");
  out.seen = JSON.parse(env.storage.getItem("belong.tour") || "{}").seen || false;""", self.empty, width=375, seen=False)
        self.assertEqual((out["tour"], out["card"], out["seen"]), (False, False, False))
        out = self.run_page("""await env.advance(500); out.tour = !!env.ctx.window.BelongTour.active;""",
                            self.empty, width=768, hash="#tour")
        self.assertFalse(out["tour"])
        out = self.run_page("""await env.advance(500); out.tour = !!env.ctx.window.BelongTour.active;""",
                            self.empty, width=1440, hash="#tour")
        self.assertTrue(out["tour"])

    def test_a_narrower_window_pauses_the_tour_under_a_notice_until_it_is_wide_again(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  env.click("tour-start"); env.click("tour-play");
  for (let n = 0; n < 400 && T.steps[T.current] !== "1b"; n++) await env.advance(100);
  env.resize(390, 844); await env.advance(500);
  out.narrow = [!!env.el("tour-narrow"), !!env.el("tour-resume"), T.steps[T.current]];
  await env.advance(20000); out.held = T.steps[T.current];
  env.resize(1440, 900); await env.advance(500);
  out.wide = [!env.el("tour-narrow"), !!env.el("tour-resume")];
  env.resize(390, 844); await env.advance(500); env.click("tour-narrow-leave"); await env.advance(500);
  out.left = [!T.active, !env.el("tour-narrow"), !env.el("tour-legend")];""", self.empty, seen=False)
        self.assertEqual(out["narrow"], [True, True, "1b"])
        self.assertEqual(out["held"], "1b")
        self.assertEqual(out["wide"], [True, True])
        self.assertEqual(out["left"], [True, True, True])

    def test_pause_stops_the_play_zooms_out_and_resume_plays_on_from_that_step(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour, app = env.el("app");
  env.click("tour-start"); env.click("tour-play");
  for (let n = 0; n < 400 && T.steps[T.current] !== "2b"; n++) await env.advance(100);
  out.pauseShown = !!env.el("tour-pause") && !env.el("tour-next");
  env.click("tour-pause"); await env.advance(50);
  out.at = T.steps[T.current]; out.zoom = app.style.transform || "";
  out.resumeShown = !!env.el("tour-resume");
  const typedBefore = JSON.stringify(env.ctx.window.BelongApp.view.main_chat.length);
  await env.advance(20000);
  out.stillAt = T.steps[T.current]; out.quiet = JSON.stringify(env.ctx.window.BelongApp.view.main_chat.length) === typedBefore;
  env.click("tour-resume");
  for (let n = 0; n < 2400 && !env.page().includes("Start using Belong"); n++) await env.advance(100);
  out.done = env.page().includes("Start using Belong"); out.missed = T.missed;""", self.empty, seen=False)
        self.assertTrue(out["pauseShown"])
        self.assertEqual(out["at"], "2b")
        self.assertEqual(out["zoom"], "")
        self.assertTrue(out["resumeShown"])
        self.assertEqual(out["stillAt"], "2b")
        self.assertTrue(out["quiet"])  # nothing more happens while paused
        self.assertTrue(out["done"])   # Resume plays on to the end, as Start the tour did
        self.assertEqual(out["missed"], [])

    def test_the_pointer_circles_the_shown_then_the_hidden_details_on_their_words_and_presses_nothing(self):
        # 1b, as a presenter would: on the shown details at first (never the hidden ones), a loop around the shown details
        # on "shown", one around the hidden details on "hidden", then it rests on the hidden details; nothing is pressed.
        out = self.run_page(self.LAYOUT + """
  boxes[".main-profile .profile-details"] = { left: 300, top: 200, right: 900, bottom: 360 };
  boxes[".main-profile .hidden-band"] = { left: 300, top: 400, right: 900, bottom: 520 };
  const pos = () => { const c = env.el("tour-cursor"); if (!c || c.style.opacity === "0") return null;
    const m = (c.style.transform || "").match(/-?[0-9.]+/g); return m ? [+m[0], +m[1]] : null; };
  const p = T.playGroup(0);
  for (let n = 0; n < 1200 && T.steps[T.current] !== "1b"; n++) await env.advance(20);
  out.clicked = 0; env.ctx.document.addEventListener("click", () => out.clicked++, true);
  out.track = [];
  for (let n = 0; n < 300 && T.steps[T.current] === "1b"; n++) { await env.advance(20); out.track.push([n * 20, pos()]); }
  await env.advance(20000); await p;""", self.empty, seen=False)
        track = out["track"]
        hidden_box = (300, 400, 900, 520)
        on = lambda p, b: p and b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]
        self.assertFalse(any(on(p, hidden_box) for t, p in track if t < 500), track[:30])   # not on the hidden ones yet
        self.assertTrue(on([p for t, p in track if 300 <= t < 500][-1], (300, 200, 900, 360)))   # but on the shown ones
        def loop(t0, t1, box):
            pts = [p for t, p in track if t0 <= t < t1 and p]
            self.assertTrue(len(pts) > 10, (t0, t1))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            # it goes all the way around the box: past each of its edges
            self.assertTrue(min(xs) < box[0] and max(xs) > box[2] and min(ys) < box[1] and max(ys) > box[3], (box, pts))
        loop(400, 1950, (300, 200, 900, 360))
        loop(1950, 3800, (300, 400, 900, 520))
        # then it rests on the hidden details (a resting hand drifts a few pixels) until the part ends and it rides out
        # with the page's zoom
        rest = [p for t, p in track if 4400 <= t < 5000 and p and abs(p[0] - 600) <= 8 and abs(p[1] - 460) <= 8]
        self.assertTrue(rest, [p for t, p in track if 4400 <= t < 5000])
        self.assertEqual(out["clicked"], 0)

    def test_the_pointer_never_jumps_or_vanishes_and_drifts_while_resting(self):
        # One hand on one mouse, through the whole tour on the dashboard (with the camera zooming): once on screen the
        # pointer never disappears, every move is a glide (no leap between two frames), and at rest it isn't frozen.
        out = self.run_page(self.LAYOUT + """
  const W0 = W();
  boxes[".main-profile"] = { left: 200, top: 120, right: 1000, bottom: 700 };
  boxes[".main-profile .profile-details"] = { left: 300, top: 200, right: 900, bottom: 360 };
  boxes[".main-profile .hidden-band"] = { left: 300, top: 400, right: 900, bottom: 520 };
  boxes["#concierge"] = { left: 200, top: 600, right: 1000, bottom: 880 };
  boxes["button, input, textarea, .fact, .chip, [id]"] = { left: 500, top: 300, right: 560, bottom: 330 };
  const pos = () => { const c = env.el("tour-cursor"); if (!c) return null;
    const m = (c.style.transform || "").match(/-?[0-9.]+/g); return [c.style.opacity, m ? +m[0] : null, m ? +m[1] : null]; };
  env.click("tour-start"); env.click("tour-play");
  out.leaps = []; out.vanished = 0; out.zoomed = false; out.track = []; let prev = null, seen = false;
  for (let n = 0; n < 9000 && !env.page().includes("Start using Belong"); n++) {
    await env.advance(20);
    if (env.el("app").style.transform) out.zoomed = true;
    const p = pos(); if (!p) continue;
    if (p[0] === "1") seen = true; else if (seen) out.vanished++;
    if (prev && seen && Math.hypot(p[1] - prev[1], p[2] - prev[2]) > 150) out.leaps.push([T.steps[T.current], prev, p]);
    if (seen) out.track.push([p[1], p[2]]);
    prev = p;
  }
  out.done = env.page().includes("Start using Belong");""", self.empty, seen=False)
        self.assertTrue(out["done"])
        self.assertTrue(out["zoomed"])
        self.assertEqual(out["vanished"], 0)
        self.assertEqual(out["leaps"], [])
        # The longest stretch where the hand only rests (it never moves more than a slow drift between two frames): it
        # keeps moving, alive rather than frozen, but stays within a few pixels.
        track, best, start = out["track"], (0, 0), 0
        for i in range(1, len(track) + 1):
            if i == len(track) or abs(track[i][0] - track[i - 1][0]) + abs(track[i][1] - track[i - 1][1]) > 3:
                if i - start > best[1] - best[0]: best = (start, i)
                start = i
        rest = track[best[0]:best[1]]
        self.assertGreater(len(rest), 50, best)   # a second or more of resting
        spots = {tuple(p) for p in rest}
        spread = max(p[0] for p in rest) - min(p[0] for p in rest) + max(p[1] for p in rest) - min(p[1] for p in rest)
        self.assertGreater(len(spots), 10)        # alive, not frozen
        self.assertTrue(0 < spread <= 24, spread)  # but only a few pixels

    def test_the_pointer_starts_over_with_the_tour_and_stays_inside_a_resized_window(self):
        out = self.run_page(self.LAYOUT + """
  boxes[".main-profile"] = { left: 200, top: 120, right: 1000, bottom: 700 };
  boxes[".main-profile .profile-details"] = { left: 300, top: 200, right: 900, bottom: 360 };
  boxes[".main-profile .hidden-band"] = { left: 900, top: 600, right: 1400, bottom: 860 };
  const c = () => env.el("tour-cursor"), xy = () => (c().style.transform.match(/-?[0-9.]+/g) || []).map(Number);
  const p = T.playGroup(0);
  for (let n = 0; n < 2000 && !(T.steps[T.current] === "1b" && xy()[0] > 1100); n++) await env.advance(20);
  out.before = xy();
  for (const k of Object.keys(boxes)) delete boxes[k];   // nothing to point at past the narrower window's edge
  env.resize(1024, 700); await env.advance(20);
  out.after = xy(); out.inside = out.after[0] <= 1024 && out.after[1] <= 700;
  // from the menu's Tour item: again from the start, with no pointer left over on the welcome card
  env.click("tour-pause"); await env.advance(50);
  await T.start(); await env.advance(50);
  out.leftOver = !!c() && c().style.opacity === "1";""", self.empty, seen=False)
        self.assertGreater(out["before"][0], 1024)   # it was past where the narrower window ends
        self.assertTrue(out["inside"], out["after"])
        self.assertFalse(out["leftOver"])

    def test_each_part_of_the_list_ends_zoomed_back_out_before_the_next_begins(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour, app = env.el("app");
  env.click("tour-start"); env.click("tour-play");
  let prev = null, prevT = ""; out.zoomed = false; out.atSwitch = [];
  for (let n = 0; n < 3000 && !env.page().includes("Start using Belong"); n++) {
    await env.advance(100);
    const t = app.style.transform || "", at = T.steps[T.current];
    if (t) out.zoomed = true;
    if (prev && at !== prev) out.atSwitch.push([prev, at, prevT]);   // the camera just before the next step began
    prev = at; prevT = t;
  }
  out.end = app.style.transform || "";""", self.empty, seen=False)
        self.assertTrue(out["zoomed"])  # the camera does zoom in during the parts
        groups = {sid: g for g, entry in enumerate(self.data["legend"]) for sid in entry["steps"]}
        crossings = [s for s in out["atSwitch"] if groups[s[0]] != groups[s[1]]]
        self.assertEqual(len(crossings), len(self.data["legend"]) - 1, out["atSwitch"])
        for before, after, t in crossings:
            self.assertEqual(t, "", (before, after))
        self.assertEqual(out["end"], "")

    def test_the_active_entry_fills_steadily_from_empty_to_full_and_stays_full_once_done(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour, w = () => { const el = env.el("tour-seek"); return el ? parseFloat(el.style.width) : null; };
  env.click("tour-start"); env.click("tour-play"); out.widths = [];
  for (let n = 0; n < 1800 && !env.page().includes("Start using Belong"); n++) {   // the whole tour, with room to spare
    await env.advance(100);
    const g = env.el("tour-legend").querySelector('[aria-current="step"]');
    out.widths.push([g ? g.querySelector(".t-name").textContent.trim() : null, w()]);
  }
  for (let n = 0; n < 10; n++) { await env.advance(100); out.widths.push(["Found", w()]); }   // a moment after the end
  out.full = [...env.el("tour-legend").querySelectorAll(".t-fill")].map(el => parseFloat(el.style.width));
  out.marks = !!env.el("tour-legend").querySelector(".t-mark");""", self.empty, seen=False)
        by = {}
        for name, width in out["widths"]:
            if name is not None:
                self.assertIsNotNone(width)
                by.setdefault(name, []).append(width)
        self.assertEqual(list(by), ["Your profile", "New listing", "Matches", "Found"])
        for name, ws in by.items():
            self.assertEqual(ws, sorted(ws), name)  # it only ever moves forward within an entry
            self.assertLess(ws[0], 10, name)        # from empty
            self.assertGreater(ws[-1], 90, name)    # to full
            self.assertLessEqual(max(b - a for a, b in zip(ws, ws[1:])), 25, (name, ws))   # gliding, never leaping
        self.assertEqual(out["full"], [100.0, 100.0, 100.0, 100.0])   # every entry stays filled once done
        self.assertFalse(out["marks"])   # no check marks: the fill says it

    def test_captions_have_no_em_dashes(self):
        for item in [self.data["intro"], *self.data["steps"]]:
            self.assertNotIn("\u2014", item.get("said", ""), item.get("id", "intro"))

    def test_each_steps_length_is_its_voices(self):
        # The fill's pace comes from each step's "dur": it must be its voice's length (128 kbps clips: bytes * 8 / 128000).
        for step in self.data["steps"]:
            size = (WEB / "tour" / "voice" / f"{step['audio']}.mp3").stat().st_size
            self.assertAlmostEqual(step["dur"], size * 8 / 128000, delta=0.3, msg=step["id"])

    def test_mute_is_remembered_and_works_without_storage(self):
        for storage in ("ok", "throws"):
            with self.subTest(storage=storage):
                out = self.run_page("""env.click("tour-mute"); await env.advance(10);
  out.label = [env.el("tour-mute").getAttribute("aria-label"), env.el("tour-mute").getAttribute("aria-pressed"), !!env.el("tour-mute").querySelector("svg"), env.el("tour-mute").textContent.trim()];
  env.click("tour-start"); env.click("tour-play"); await env.advance(5000);
  out.audios = env.audioEls.length; out.allMuted = env.audioEls.every(a => a.muted === true);
  out.pref = (() => { try { return env.storage.getItem("belong.tour"); } catch (e) { return null; } })();""",
                                    self.empty, seen=False, storage=storage)
                if storage == "ok":
                    self.assertEqual(out["label"], ["Mute", "true", True, ""])   # an icon, its name for screen readers, pressed
                    self.assertGreater(out["audios"], 0)   # the voice plays on, every line of it muted (a real mute)
                    self.assertTrue(out["allMuted"])
                    self.assertEqual(json.loads(out["pref"])["muted"], True)
                else:
                    # Nothing can be remembered: the tour still runs (and, unable to recall a mute, plays its voice).
                    self.assertEqual(out["label"][0], "Mute")

    def test_start_plays_the_intro_then_the_tour_waits_for_play(self):
        out = self.run_page("""
  const T = env.ctx.window.BelongTour;
  env.click("tour-start"); await env.advance(30000);
  out.card = !!env.el("tour-card"); out.current = T.current; out.play = !!env.el("tour-play");
  out.rows = [...env.el("tour-legend").querySelectorAll(".t-step")].map(b => b.textContent.trim());
  env.click("tour-play"); await env.advance(4000);
  out.after = T.steps[T.current]; out.pause = !!env.el("tour-pause");""", self.empty, seen=False)
        self.assertFalse(out["card"])
        self.assertEqual(out["current"], -1)   # the intro is no step, and nothing plays until Play
        self.assertTrue(out["play"])
        self.assertEqual(out["rows"], ["Your profile", "New listing", "Matches", "Found"])
        self.assertEqual(out["after"], "1a")
        self.assertTrue(out["pause"])

    def test_audio_starts_only_after_start_the_tour(self):
        out = self.run_page("""out.before = env.audios.length; env.click("tour-start"); await env.advance(100);
  out.after = env.audios.slice();""", self.empty, seen=False)
        self.assertEqual(out["before"], 0)
        self.assertEqual(out["after"], ["/tour/voice/0.mp3"])

    def test_the_tour_link_starts_the_tour_for_anyone_signed_in_and_leaves_the_address(self):
        for phone in (self.empty,):
            out = self.run_page("""await env.advance(3000);
  out.legend = !!env.el("tour-legend"); out.maya = env.page().includes("Maya"); out.hash = env.ctx.location.hash;
  out.sent = env.writes().filter(c => !(c.method === "GET" && c.url.startsWith("/me/phone")) && c.url !== "/me/state");""",
                                phone, seen=True, hash="#tour")
            self.assertTrue(out["legend"])
            self.assertTrue(out["maya"])
            self.assertEqual(out["hash"], "")
            self.assertEqual(out["sent"], [])
        out = self.run_page("""out.legend = !!env.el("tour-legend");""", self.empty, seen=True, hash="#other")
        self.assertFalse(out["legend"])
        # followed on a page already open: the address changes without a reload
        out = self.run_page("""out.before = !!env.el("tour-legend");
  env.ctx.location.hash = "#tour"; env.fire("hashchange"); await env.advance(3000);
  out.legend = !!env.el("tour-legend"); out.hash = env.ctx.location.hash;""", self.empty, seen=True)
        self.assertEqual((out["before"], out["legend"], out["hash"]), (False, True, ""))

    def test_the_legend_lists_only_step_names_and_says_the_line_to_screen_readers(self):
        out = self.run_page("""env.click("tour-start"); env.click("tour-play"); await env.advance(4000);
  const lg = env.el("tour-legend"); out.html = lg ? lg.innerHTML : "";""", self.empty, seen=False)
        self.assertNotIn('class="t-line"', out["html"])
        self.assertIn('class="t-said" role="status"', out["html"])
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertIn("backdrop-filter: blur(", css)

    def test_the_local_tour_preview_plays_the_tour_with_no_account_read(self):
        out = self.run_page("""await env.advance(3000);
  out.legend = !!env.el("tour-legend"); out.maya = env.page().includes("Maya");
  out.reads = env.calls.filter(c => c.url.startsWith("/me/")).map(c => c.url);""", self.empty, seen=True, pathname="/tour-preview")
        self.assertEqual((out["legend"], out["maya"], out["reads"]), (True, True, []))

    def test_the_tour_preview_route_is_off_unless_switched_on_and_never_on_the_hosted_server(self):
        from unittest import mock
        from belong import server
        for env, on in (({}, False), ({"BELONG_TOUR_PREVIEW": "on"}, True),
                        ({"BELONG_TOUR_PREVIEW": "on", "BELONG_HOSTS": "app.belong.one"}, False),
                        ({"BELONG_TOUR_PREVIEW": "yes"}, False)):
            with mock.patch.dict(os.environ, {"BELONG_TOUR_PREVIEW": "", "BELONG_HOSTS": "", **env}):
                self.assertEqual(server.tour_preview_on(), on, env)

    def test_not_offered_once_seen_or_with_listings(self):
        out = self.run_page("""out.card = !!env.el("tour-card"); out.opened = env.calls.some(c => c.url === "/me/do/app_opened");""",
                            self.empty, seen=True)
        self.assertFalse(out["card"])
        self.assertTrue(out["opened"])


if __name__ == "__main__":
    unittest.main()
