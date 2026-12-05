"""The phone's own rules on the web app (belong/web/app.js; SPEC §2 "The web app", §6.1 the Belong tab), proving on
the web app the promises the retired demo phone's tests proved on its page (once test_settings, test_opportunities,
test_kept_changes, test_main_agent, test_your_agent, test_said_wishes and test_understood's OnThePhone): close matches
and questions off until turned on, one switch for both (TRUST.md #24); a listing's delete asks first; opportunities
not on screen until the person says yes (#47, #52); changes on the profile held until Save, then kept in one save
and told to the agent once (#34); the main agent's chat (#50, #51); display preferences change only this person's layout (#54); their own
opportunity limits in Your info (#53); a wish kept as ideally reads as ideally (limit 28); and a shown or hidden
choice held on the profile goes to Belong with Save, or before a message to the agent (#34); a new kind of match keeps open details (#34); and with text
messages, the ID check and the message channel off, nothing shows a Verified mark or offers the channel (#122, #136).
Run with node on the web app's stand-in browser
(tests/webapp_dom.js), fed real views from GET /me/phone's exit check. No network."""
from __future__ import annotations

import copy
import json
import re
import unittest

from belong import agent, main_agent, preferences
from belong.schema import HIDDEN, SHOWN
from tests.helpers import Node, web_text
from tests.test_webapp_page import PRIMARY, _Page, app_view, world

DASHBOARD = 'if (env.el("chat-main")) { env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10); }'
SETTINGS = 'env.click("user-chip"); await env.advance(10); env.click("mi-settings"); await env.advance(10);'
PROFILE = 'env.click("user-chip"); await env.advance(10); env.click("mi-profile"); await env.advance(10);'


class _World:
    OPENING = DASHBOARD

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])
        cls.lid = cls.lids["Ada"]

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    def view(self, **changes):
        """Ada's view, her listing changed by `changes`."""
        v = copy.deepcopy(self.ada)
        self.mine(v).update(changes)
        return v

    def mine(self, view):
        return next(l for l in view["listings"] if l["id"] == self.lid)


class SettingsOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_settings OnThePhone on app.js: the Settings page's switches (off by default), the gear's one "Close
    matches" switch for both flags (TRUST.md #24), and its delete confirmation (asks first, Cancel first and focused, a
    draft's or a paused listing's note never says it is being matched)."""

    GEAR = 'env.click("row-{lid}"); await env.advance(50); env.click("gear-btn"); await env.advance(10);'

    def gear(self, view, then: str, answer: str = "({})"):
        return self.run_page(f"""env.onAct = (what, body) => {answer};
  {self.GEAR.format(lid=self.lid)}
  {then}
  out.posts = env.calls.filter(c => c.method === "POST" && c.url !== "/me/do/app_opened").map(c => [c.url, c.body]);""", view)

    @staticmethod
    def pop(html: str) -> str:
        i = html.index('class="gear-pop')
        return html[i:html.index("</div>", html.index("pop-", i + 20)) + 6] if "confirm" in html[i:i + 30] else html[i:]

    def test_the_gear_has_active_close_matches_and_delete(self):
        out = self.gear(self.ada, "out.html = env.app(); out.focus = env.ctx.document.activeElement.id;")
        pop = out["html"][out["html"].index('class="gear-pop'):]
        self.assertEqual(re.findall(r'<span class="pop-label">([^<]*)</span>', pop)[:2], ["Active", "Close matches"])
        self.assertIn("People who almost fit, both ways", pop)
        self.assertIn('id="gear-del"', pop)
        self.assertIn("Delete listing", pop)
        self.assertNotIn(">Questions<", pop)
        self.assertNotIn("Always allow questions", out["html"])
        # Live, close matches off: only Active is on.
        self.assertEqual(len(re.findall(r'class="switch" id="gear-\w+" checked', pop)), 1)
        self.assertIn('id="gear-active" checked', pop)
        self.assertEqual(out["focus"], "gear-active")  # opening the menu puts focus on its first switch
        self.assertEqual(out["posts"], [])

    def test_the_close_matches_switch_keeps_each_tap(self):
        """One switch: each tap sends close matches on or off for the listing (the server sets questions with it), and a
        second tap before the first is answered sends its own new value, never the older one (which would undo the
        first tap, an opt-out turned back on)."""
        out = self.gear(self.ada, """
  env.change("gear-close", true); await env.advance(10); env.change("gear-close", false); await env.advance(10);
  out.shown = env.el("gear-close").checked;""", answer="({ delay: 5000 })")
        self.assertEqual(out["posts"], [["/me/do/set_prefs", {"listing_id": self.lid, "close": True}],
                                        ["/me/do/set_prefs", {"listing_id": self.lid, "close": False}]])
        self.assertFalse(out["shown"])  # while they're on their way, the switch shows what was tapped last

    def test_delete_asks_first_with_cancel_focused(self):
        out = self.gear(self.ada, 'env.click("gear-del"); await env.advance(10); out.html = env.app(); '
                                  'out.focus = env.ctx.document.activeElement.id;')
        ask = out["html"][out["html"].index('class="gear-pop'):]
        self.assertIn('role="alertdialog"', ask)
        self.assertIn("Delete this listing?", ask)
        self.assertIn("This can't be undone.", ask)
        self.assertLess(ask.index(">Cancel<"), ask.index(">Delete<"))  # the safe choice first
        self.assertEqual(out["focus"], "del-cancel")
        self.assertEqual(out["posts"], [])  # nothing deleted by asking

    def test_cancel_goes_back_to_the_menu_and_deletes_nothing(self):
        out = self.gear(self.ada, 'env.click("gear-del"); await env.advance(10); env.click("del-cancel"); await env.advance(10);'
                                  'out.html = env.app(); out.focus = env.ctx.document.activeElement.id;')
        pop = out["html"][out["html"].index('class="gear-pop'):]
        self.assertNotIn("Delete this listing?", pop)
        self.assertIn('role="dialog"', pop)
        self.assertIn("Delete listing", pop)
        self.assertEqual(out["focus"], "gear-del")
        self.assertEqual(out["posts"], [])

    def test_confirming_deletes_it_and_the_card_goes(self):
        gone = copy.deepcopy(self.ada)
        gone["listings"] = [l for l in gone["listings"] if l["id"] != self.lid]
        out = self.gear(self.ada, f"""env.click("gear-del"); await env.advance(10);
  env.onAct = () => {{ env.view = () => ({{ phone: {json.dumps(gone)}, version: "v2" }}); return {{ body: env.view() }}; }};
  env.click("del-go"); await env.advance(50); out.html = env.app();""")
        self.assertEqual(out["posts"], [["/me/do/delete_listing", {"listing_id": self.lid}]])
        self.assertNotIn(f'id="row-{self.lid}"', out["html"])
        self.assertNotIn("gear-pop", out["html"])

    def test_one_tap_deletes_and_a_second_sends_nothing(self):
        """The confirmation goes at once on the first tap, so a quick second tap never sends another delete (which the
        server would answer with an error, after a delete that worked)."""
        out = self.gear(self.ada, """env.click("gear-del"); await env.advance(10);
  env.onAct = () => ({ delay: 5000 });
  env.click("del-go"); await env.advance(10); out.again = !!env.el("del-go"); if (out.again) env.click("del-go");
  await env.advance(10);""")
        self.assertFalse(out["again"])
        self.assertEqual(out["posts"], [["/me/do/delete_listing", {"listing_id": self.lid}]])

    def test_a_drafts_and_a_paused_listings_note_never_say_it_is_being_matched(self):
        notes = {}
        for state, changes in (("live", {}), ("draft", {"listed": False, "active": False}),
                               ("paused", {"listed": True, "active": False})):
            out = self.gear(self.view(**changes), 'env.click("gear-del"); await env.advance(10); out.html = env.app();')
            notes[state] = re.search(r'<p class="pop-note" id="del-n">(.*?)</p>', out["html"], re.S).group(1)
        self.assertIn("It stops being matched", notes["live"])
        self.assertEqual(notes["draft"], "The draft goes. This can't be undone.")
        self.assertNotRegex(notes["draft"].lower(), r"match")
        self.assertEqual(notes["paused"], "Its matches and chats go. This can't be undone.")
        self.assertNotIn("being matched", notes["paused"])

    def test_escape_steps_back_and_focus_returns_where_it_was(self):
        """Escape on the confirmation goes back to the menu with focus on its Delete listing row; Escape on the menu
        closes it with focus on its gear."""
        out = self.gear(self.ada, """env.click("gear-del"); await env.advance(10);
  env.key("del-cancel", "Escape"); await env.advance(10); out.back = env.app(); out.f1 = env.ctx.document.activeElement.id;
  env.key("gear-del", "Escape"); await env.advance(10); out.closed = env.app(); out.f2 = env.ctx.document.activeElement.id;""")
        self.assertIn("Delete listing", out["back"])
        self.assertNotIn("Delete this listing?", out["back"])
        self.assertEqual(out["f1"], "gear-del")
        self.assertNotIn("gear-pop", out["closed"])
        self.assertEqual(out["f2"], "gear-btn")
        self.assertEqual(out["posts"], [])

    def test_the_settings_page_has_one_switch_for_close_matches_off_by_default(self):
        out = self.run_page(f"{SETTINGS} out.html = env.app();", self.ada)
        page = out["html"]
        labels = re.findall(r'<span class="pop-label">([^<]*)</span>', page)
        self.assertIn("Always include close matches", labels)
        self.assertIn("New listings start with them on", page)
        self.assertNotIn("Always allow questions", page)
        self.assertNotIn(">Questions<", page)
        self.assertNotRegex(page, r'id="set-close" checked')
        self.assertNotRegex(page, r'id="set-opps" checked')  # opportunities too, until turned on (TRUST.md #47)
        self.assertNotIn("atchmaker", page)  # never which Matchmaker runs
        on = copy.deepcopy(self.ada)
        on["settings"] = {**on.get("settings", {}), "always_close": True, "always_questions": True}
        self.assertRegex(self.run_page(f"{SETTINGS} out.html = env.app();", on)["html"], r'id="set-close" checked')

    def test_two_settings_tapped_quickly_both_keep_their_tap(self):
        """A second switch tapped before the first is answered never sends the first one's older value back (an
        opportunities turned off would come back on)."""
        on = copy.deepcopy(self.ada)
        on["tab"] = {**on["tab"], "opportunities": True, "suggestions": True}
        out = self.run_page(f"""{SETTINGS}
  env.onAct = () => ({{ delay: 5000 }});
  env.change("set-opps", false); await env.advance(10); env.change("set-suggest", false); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/tab_settings").map(c => c.body.settings);""", on)
        self.assertEqual(len(out["sent"]), 2)
        self.assertEqual(out["sent"][0].get("opportunities"), False)
        self.assertNotEqual(out["sent"][1].get("opportunities"), True)
        self.assertEqual(out["sent"][1]["suggestions"], False)

    def test_the_web_apps_profile_page_draws_their_own_profile_icon(self):
        """TRUST.md #138: their chosen style on their own profile page, once; one Belong doesn't keep draws the default."""
        for style, drawn in (("mint", "mint"), ("neon", "coral")):
            phone = {**copy.deepcopy(self.ada), "avatar": style}
            page = self.run_page(f"{PROFILE} out.html = env.el('app').querySelector('.main-profile').innerHTML;", phone)["html"]
            self.assertIn(f'class="monogram lg av-{drawn}"', page, style)
            self.assertEqual(page.count("av-"), 1, style)

    def test_the_question_promises_close_matches_only_one_way(self):
        view = self.view(intros=[], followups=[{"question_id": "broaden",
                                               "question_text": "Want to include close matches?"}])
        out = self.run_page(f'env.click("row-{self.lid}"); await env.advance(50); out.html = env.app();', view)
        self.assertIn("Want to include close matches?", out["html"])
        self.assertIn("It's one-way: they aren't told about you.", out["html"])
        self.assertNotIn("short question", out["html"])


class SettingsInTheChat(_World, _Page, unittest.TestCase):
    """The same listing settings in a listing's card in the chat."""

    OPENING = ""

    def test_one_tap_deletes_and_a_second_sends_nothing(self):
        lid = self.lid
        view = copy.deepcopy(self.ada)
        view["main_chat"].append({"from": "agent", "text": "Here's your listing.", "cards": [{"kind": "listing", "id": lid}]})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        out = self.run_page(f"""env.onAct = () => ({{ delay: 5000 }});
  env.click("cl-open-{lid}"); await env.advance(10);
  env.click("cl-del-{lid}"); await env.advance(10);
  env.click("cl-del-go-{lid}"); await env.advance(10);
  out.again = !!env.el("cl-del-go-{lid}"); if (out.again) env.click("cl-del-go-{lid}"); await env.advance(10);
  out.posts = env.calls.filter(c => c.url === "/me/do/delete_listing").map(c => c.body);""", view)
        self.assertEqual(out["posts"], [{"listing_id": lid}])


# Your info as Belong sends it (DemoSession._info_rows): a shown item, a hidden one.
INFO = [{"key": "city", "label": "City", "values": ["Bergen"], "visibility": SHOWN, "sensitive": False},
        {"key": "me:craft", "label": "Craft", "values": ["bookbinding"], "visibility": SHOWN, "sensitive": False},
        {"key": "employer", "label": "Employer", "values": ["Acme Bindery"], "visibility": HIDDEN, "sensitive": False}]
CARD = {"id": "op1", "category": "a word", "missing": [],
        "view": {"fields": {"first_name": "Cy", "seeking": "a night porter"}, "reason": "You both show Bergen."}}


class OpportunitiesOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_opportunities OnThePhone on app.js: nothing of opportunities on screen until the person says yes (TRUST.md
    #47, CLAUDE.md), no coral on a card, and Your info (from the menu, with or without a listing) shows each row to
    change and hidden ones in the red band."""

    OPENING = ""

    def test_nothing_of_opportunities_until_they_say_yes(self):
        """Off, even cards in the view draw nothing: no card, no notification, no "Opportunities" on the dashboard or in
        the chat."""
        off = copy.deepcopy(self.ada)
        off["tab"] = {**off["tab"], "opportunities": False}
        off["opportunities"] = [CARD]
        for opening in ("", DASHBOARD):
            out = self.run_page(f"{opening} out.html = env.app();", off)
            self.assertNotIn("opp-take-op1", out["html"], opening)
            self.assertNotIn("Cy", out["html"], opening)
            self.assertNotIn("pportunit", out["html"], opening)
        on = copy.deepcopy(off)
        on["tab"]["opportunities"] = True
        self.assertIn("opp-take-op1", self.run_page("out.html = env.app();", on)["html"])

    def test_a_card_has_no_coral_and_says_nothing_hidden(self):
        on = copy.deepcopy(self.ada)
        on["tab"] = {**on["tab"], "opportunities": True}
        on["opportunities"] = [CARD]
        html = self.run_page("out.html = env.app();", on)["html"]
        card = html[html.index('class="card sm intro opp-card"'):]
        card = card[:card.index('id="opp-no-op1"') + 200]
        self.assertEqual(PRIMARY.findall(card), [])  # every button on it secondary or ghost
        self.assertIn(">Interested</button>", card)
        self.assertIn("You both show Bergen.", card)
        self.assertNotIn(self.canary["Bea"], html)  # another person's hidden detail, never

    def test_your_info_is_there_before_any_listing(self):
        none = copy.deepcopy(self.ada)
        none["listings"], none["info"] = [], copy.deepcopy(INFO)
        out = self.run_page(f"{DASHBOARD} {PROFILE} out.html = env.app();", none)
        self.assertIn('class="card md main-profile"', out["html"])
        self.assertIn("bookbinding", out["html"])

    def test_your_info_shows_hidden_items_in_the_red_band_and_each_row_opens_its_editor(self):
        view = copy.deepcopy(self.ada)
        view["info"] = copy.deepcopy(INFO)
        out = self.run_page(f"""{DASHBOARD} {PROFILE}
  out.html = env.el("app").querySelector(".main-profile").innerHTML;
  env.click("fact-me-me:craft|shown"); await env.advance(10); out.edit = env.app();""", view)
        band = out["html"][out["html"].index('class="hidden-band"'):]
        self.assertIn("Acme Bindery", band)
        self.assertIn("Used for matching, never shown", band)
        self.assertIn(">Hidden<", band)
        self.assertNotIn("Acme Bindery", out["html"][:out["html"].index('class="hidden-band"')])
        self.assertIn('value="bookbinding"', out["edit"])
        for part in ('id="vis-shown"', 'id="vis-hidden"', 'id="edit-done"', "Remove"):
            self.assertIn(part, out["edit"])
        css = web_text("app.css")
        self.assertRegex(css, r"\.hidden-band \{[^}]*background: linear-gradient\(var\(--accent-error-muted\), var\(--accent-error-muted\)\), var\(--surface-card\)")


class KeptChangesOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_kept_changes SavedOnce on app.js (TRUST.md #34): changes made on the profile are held on the page and shown
    at once as edited, any number of them, with Save changes (or Start matching) active at once; pressing it sends them
    all in one save (save_profile, only the parts they changed, on the draft as Belong has it), after which the agent's
    work shows as "Updating your profile"; Discard changes lets them go and sends nothing; Save changes and Start
    matching wait for the agent; the change line is in the agent's color, and the offers take one tap each or all,
    never coral."""

    BTN = """const btn = id => { const h = env.app(), i = h.indexOf('id="' + id + '"'); return i < 0 ? null : h.slice(h.lastIndexOf("<button", i), h.indexOf(">", i) + 1); };"""
    POSTS = 'out.posts = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).map(c => [c.url, c.body]);'

    @staticmethod
    def edit(lid: str, key: str, text: str) -> str:
        return (f'env.click("w-{lid}-{key}"); await env.advance(10); env.type("edit-input", {json.dumps(text)}); '
                'env.click("edit-done"); await env.advance(50);')

    def edits(self, then: str, view=None, answer: str = "({})", app_js: str | None = None):
        return self.run_page(f"""{self.BTN} env.onAct = (what, body) => {answer};
  env.click("row-{self.lid}"); await env.advance(50);
  {then}
  {self.POSTS}""", view or self.ada, app_js=app_js)

    def several_then_save(self, app_js: str | None = None, view=None, button: str = "save"):
        return self.edits(f"""{self.edit(self.lid, "city", "Oslo")}
  out.afterOne = btn("{button}-{self.lid}"); out.early = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).length;
  {self.edit(self.lid, "seeking", "a sculling partner")}
  out.html = env.app();
  if (env.el("{button}-{self.lid}")) env.click("{button}-{self.lid}"); await env.advance(50);""", view=view, app_js=app_js)

    def assert_one_save(self, out, view=None):
        self.assertEqual(out["early"], 0)  # held: nothing goes before Save
        self.assertIsNotNone(out["afterOne"])
        self.assertNotIn("disabled", out["afterOne"])  # active right after the first change
        self.assertIn("Oslo", out["html"])  # shown at once as edited
        self.assertIn("a sculling partner", out["html"])
        self.assertEqual([u for u, _ in out["posts"]], ["/me/do/save_profile"])
        body = out["posts"][0][1]
        sent = {f["key"]: f["value"] for f in body["draft"]["fields"]}
        before = {f["key"]: f["value"] for f in self.mine(view or self.ada)["draft"]["fields"]}
        self.assertEqual((sent["city"], sent["seeking"]), ("Oslo", "a sculling partner"))
        self.assertEqual({k: v for k, v in sent.items() if k not in ("city", "seeking")},
                         {k: v for k, v in before.items() if k not in ("city", "seeking")})  # only what they changed
        self.assertEqual({f["key"]: f["value"] for f in body["draft"]["base"]["fields"]}, before)
        self.assertEqual((body["visibility"], body["confirmed"]), ({}, []))

    def test_several_changes_then_save_send_one_save_with_all_of_them(self):
        self.assert_one_save(self.several_then_save())

    def test_a_draft_starts_matching_with_all_of_them_in_one_save(self):
        view = self.view(listed=False, active=False)
        self.assert_one_save(self.several_then_save(view=view, button="start"), view)

    def test_without_holding_or_without_the_one_save_it_fails(self):
        """The rule taken out two ways: each change sent as it is made (as the page used to), or no change held at all,
        so Save sends the listing without them."""
        src = web_text("app.js")
        at_once = src.replace("    applyEdits();\n  }\n  ui.focusNext = `w-${l.id}-${f.key}`;",
                              "    applyEdits(); submitListing(l.id);\n  }\n  ui.focusNext = `w-${l.id}-${f.key}`;")
        unheld = src.replace("const hasEdits = l => !!(", "const hasEdits = l => false && !!(")
        for broken in (at_once, unheld):
            self.assertNotEqual(broken, src)
            with self.assertRaises(AssertionError):
                self.assert_one_save(self.several_then_save(app_js=broken))

    def test_closing_the_editor_without_a_change_holds_nothing(self):
        out = self.edits(f"""env.click("w-{self.lid}-city"); await env.advance(10); env.click("edit-done"); await env.advance(50);
  env.click("w-{self.lid}-city"); await env.advance(10); env.click("edit-cancel"); await env.advance(50);
  out.save = btn("save-{self.lid}");""")
        self.assertEqual(out["posts"], [])
        self.assertIsNone(out["save"])

    def test_a_change_made_back_holds_nothing(self):
        out = self.edits(f"""{self.edit(self.lid, "city", "Oslo")} {self.edit(self.lid, "city", "Bergen")}
  out.save = btn("save-{self.lid}");""")
        self.assertEqual(out["posts"], [])
        self.assertIsNone(out["save"])

    def test_discard_changes_restores_and_sends_nothing_and_is_never_coral(self):
        out = self.edits(f"""{self.edit(self.lid, "city", "Oslo")}
  out.discard = btn("discard-{self.lid}"); out.html = env.app();
  env.click("discard-{self.lid}"); await env.advance(50); out.after = env.app();""")
        self.assertEqual(out["posts"], [])
        self.assertIn('class="btn ghost sm"', out["discard"])
        self.assertIn("Discard changes", out["html"])
        self.assertLessEqual(len(PRIMARY.findall(out["html"])), 1)
        self.assertIn(">Bergen<", out["after"])
        self.assertNotIn("Oslo", out["after"])
        self.assertNotIn(f'id="save-{self.lid}"', out["after"])
        self.assertNotIn(f'id="discard-{self.lid}"', out["after"])

    def test_discard_changes_leaves_the_keyboard_on_the_profile(self):
        out = self.edits(f"""{self.edit(self.lid, "city", "Oslo")}
  env.el("discard-{self.lid}").focus(); env.click("discard-{self.lid}"); await env.advance(50);
  out.focus = env.ctx.document.activeElement.id;""")
        self.assertEqual(out["focus"], f"w-{self.lid}-city")

    def test_a_change_made_back_while_the_save_is_on_its_way_stays_held(self):
        """The person changes a part back while their save is on its way: it is compared with what the save will leave,
        so it stays held and Save changes stays, never lost to the save that lands after it."""
        saved = self.view()
        for f in self.mine(saved)["draft"]["fields"]:
            if f["key"] == "city":
                f["value"] = "Oslo"
        out = self.edits(f"""{self.edit(self.lid, "city", "Oslo")}
  env.click("save-{self.lid}"); await env.advance(50);
  {self.edit(self.lid, "city", "Bergen")}
  await env.advance(1000); out.save = btn("save-{self.lid}"); out.html = env.app();""",
                         answer=f'(what === "save_profile" ? {{ delay: 500, body: {{ phone: {json.dumps(saved)}, version: "v2" }} }} : {{}})')
        self.assertEqual([u for u, _ in out["posts"]], ["/me/do/save_profile"])
        self.assertIsNotNone(out["save"])  # Bergen, held, to save
        self.assertIn(">Bergen<", out["html"])

    def test_a_hide_goes_onto_the_draft_at_once_and_a_show_waits_for_save(self):
        """A detail hidden on the profile goes onto the draft the moment it's hidden (anything else that reads or makes
        live the draft has it hidden); a detail shown waits for Save, and Discard changes lets it go unsent."""
        out = self.edits(f"""env.click("w-{self.lid}-city"); await env.advance(10); env.click("vis-hidden"); env.click("edit-done"); await env.advance(50);
  out.first = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).map(c => [c.url, c.body]);""")
        self.assertEqual([u for u, _ in out["first"]], ["/me/do/visibility"])
        self.assertEqual(out["first"][0][1]["visibility"], {"city": HIDDEN})
        hidden = self.view()
        for f in self.mine(hidden)["draft"]["fields"]:
            if f["key"] == "city":
                f["visibility"] = HIDDEN
        out = self.edits(f"""env.click("fact-{self.lid}-city"); await env.advance(10); env.click("vis-shown"); env.click("edit-done"); await env.advance(50);
  out.held = btn("discard-{self.lid}");
  env.click("discard-{self.lid}"); await env.advance(50);""", view=hidden)
        self.assertEqual(out["posts"], [])
        self.assertIsNotNone(out["held"])

    def test_while_the_agent_brings_the_profile_in_line_the_save_says_it_is_saving(self):
        saving = self.view(agent_busy=True, saving=True, unsaved=True)
        out = self.edits(f"""{self.edit(self.lid, "city", "Oslo")}
  env.onAct = () => ({{ body: {{ phone: {json.dumps(saving)}, version: "v2" }} }});
  env.click("save-{self.lid}"); await env.advance(50); out.save = btn("save-{self.lid}"); out.html = env.app();""")
        self.assertIn('role="status">Saving your changes<', out["html"])
        self.assertIn("disabled", out["save"])
        self.assertNotIn(f'id="discard-{self.lid}"', out["html"])

    def test_while_the_agent_works_a_change_is_held_on_its_draft_and_saves_once_it_is_done(self):
        busy = self.view(agent_busy=True)
        done = self.view(agent_busy=False)
        for f in self.mine(done)["draft"]["fields"]:
            if f["key"] == "seeking":
                f["value"] = "a sculling partner"  # the agent's own update
        out = self.edits(f"""out.peek = env.app();
  {self.edit(self.lid, "city", "Oslo")}
  out.waiting = btn("save-{self.lid}");
  env.view = () => ({{ phone: {json.dumps(done)}, version: "v2" }}); env.fire("focus"); await env.advance(6000);
  out.ready = btn("save-{self.lid}"); out.html = env.app();
  env.click("save-{self.lid}"); await env.advance(50);""", busy)
        self.assertIn('<div class="bubble agent working" role="status">', out["peek"])
        self.assertIn("Updating your profile", out["peek"])
        self.assertIn("disabled", out["waiting"])  # Save waits for the agent
        self.assertNotIn("disabled", out["ready"])
        self.assertIn("Oslo", out["html"])  # theirs, still held, on top of the agent's draft
        saves = [b for u, b in out["posts"] if u == "/me/do/save_profile"]
        self.assertEqual(len(saves), 1)
        sent = {f["key"]: f["value"] for f in saves[0]["draft"]["fields"]}
        self.assertEqual(sent["city"], "Oslo")
        self.assertEqual(sent["seeking"], "a sculling partner")  # the agent's update stays

    def test_after_the_save_it_says_the_agent_is_updating_the_profile(self):
        busy = self.view(agent_busy=True)
        out = self.edits(f"""{self.edit(self.lid, "city", "Oslo")} out.before = env.app();
  env.onAct = () => ({{ body: {{ phone: {json.dumps(busy)}, version: "v2" }} }});
  env.click("save-{self.lid}"); await env.advance(50); out.after = env.app();""")
        self.assertNotIn("Updating your profile", out["before"])
        self.assertIn('<div class="bubble agent working" role="status">', out["after"])
        self.assertIn("Updating your profile", out["after"])
        self.assertIn(f'id="w-{self.lid}-city"', out["after"])  # the profile stays in front of them

    def test_start_matching_and_save_changes_wait_for_the_agent(self):
        btn = """const btn = id => { const h = env.app(), i = h.indexOf('id="' + id + '"'); return i < 0 ? null : h.slice(h.lastIndexOf("<button", i), h.indexOf(">", i) + 1); };"""
        for changes, button in (({"listed": False, "active": False}, "start"), ({"unsaved": True}, "save")):
            for busy in (True, False):
                out = self.run_page(f"""{btn} env.click("row-{self.lid}"); await env.advance(50); out.b = btn("{button}-{self.lid}");""",
                                    self.view(agent_busy=busy, **changes))
                self.assertIsNotNone(out["b"], button)
                self.assertEqual("disabled" in out["b"], busy, (button, busy))

    def test_start_matching_is_busy_until_belong_answers_and_more_taps_send_nothing(self):
        out = self.run_page(f"""env.onAct = () => ({{ delay: 4000 }});
  env.click("row-{self.lid}"); await env.advance(50);
  for (let i = 0; i < 3; i++) {{ if (env.el("start-{self.lid}")) env.click("start-{self.lid}"); await env.advance(10); }}
  const h = env.app(), i = h.indexOf('id="start-{self.lid}"'); out.b = h.slice(h.lastIndexOf("<button", i), h.indexOf(">", i) + 1);
  out.html = h; out.sent = env.calls.filter(c => c.url === "/me/do/submit").length;""",
                            self.view(listed=False, active=False))
        self.assertEqual(out["sent"], 1)
        self.assertIn("disabled", out["b"])
        self.assertIn('aria-busy="true"', out["b"])
        self.assertIn('role="status">Starting matching<', out["html"])

    def test_a_live_listing_offers_save_changes_only_with_something_to_save(self):
        for unsaved in (False, True):
            out = self.run_page(f'env.click("row-{self.lid}"); await env.advance(50); out.html = env.app();',
                                self.view(unsaved=unsaved))
            self.assertEqual(f'id="save-{self.lid}"' in out["html"], unsaved)
            self.assertEqual("Save changes" in out["html"], unsaved)

    def test_the_change_line_is_in_the_agents_color(self):
        view = copy.deepcopy(self.ada)
        view["main_chat"].append({"from": "change", "text": "You changed your city on your profile."})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        out = self.run_page("out.html = env.app();", view)
        self.assertIn('<p class="change-line">You changed your city on your profile.', out["html"])
        self.assertRegex(web_text("app.css"), r"\.change-line \{[^}]*color: var\(--text-ai\)")

    def test_offers_take_one_tap_each_or_all_and_are_never_coral(self):
        offers = [{"key": "seeking", "label": "Looking for", "after": "a sculling partner"},
                  {"key": "intent_text", "label": "Description", "after": "Looking for a sculling partner."}]
        out = self.run_page(f"""env.click("row-{self.lid}"); await env.advance(50);
  const h = env.app(), i = h.indexOf('class="offers-band"'); out.band = h.slice(i, h.indexOf("Leave as is", i) + 20);
  const tap = sel => env.ctx.document.querySelector(sel).click();
  tap('[data-act="offers"][data-keys="seeking"]'); await env.advance(10);
  tap('[data-act="offers"][data-keys="*"]'); await env.advance(10);
  tap('[data-act="offers"][data-keys=""]'); await env.advance(10);
  out.sent = env.calls.filter(c => c.url === "/me/do/offers").map(c => c.body.keys);
  out.live = env.calls.filter(c => c.url === "/me/do/offers").map(c => c.body.live);""", self.view(offers=offers))
        self.assertEqual(out["live"], [True, True, True])  # their own taps (after a save, what they take goes live)
        self.assertIn("Change these too?", out["band"])
        self.assertIn("a sculling partner", out["band"])
        self.assertIn("Change all", out["band"])
        self.assertIn("Leave as is", out["band"])
        self.assertEqual(PRIMARY.findall(out["band"]), [])  # never coral
        self.assertEqual(out["sent"], [["seeking"], ["seeking", "intent_text"], []])


class MainAgentOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_main_agent and test_your_agent OnThePhone on app.js: the page opens on the main agent's chat, full screen,
    on its greeting (TRUST.md #51), Send its one primary; what is sent shows at once with the agent replying, and once
    however the log comes back; the question about opportunities has two quiet buttons (#52); display preferences
    change only this person's layout (#54)."""

    OPENING = ""

    def test_the_page_opens_on_the_agent_on_its_greeting_with_send_the_one_primary(self):
        out = self.run_page("out.html = env.app(); out.main = !!env.el('chat-main');", self.ada, width=375)
        self.assertTrue(out["main"])
        html = out["html"]
        greeting = main_agent.greeting("Ada").replace("'", "&#39;")
        self.assertIn(greeting[:60], html)
        self.assertIn("as much or as little as you want to share", html)
        self.assertIn('id="send-main"', html)
        self.assertLessEqual(len(PRIMARY.findall(html)), 1)
        self.assertNotIn(" room", html.lower())

    def with_new_agent_line(self):
        view = copy.deepcopy(self.ada)
        view["main_chat"].append({"from": "agent", "text": "Your listing has a new match."})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        return view

    def test_the_chat_icon_shows_the_red_dot_until_its_chat_is_seen(self):
        """On the phone's own screens (TRUST.md #51): the agent's icon carries the red dot once a message arrives that
        the person hasn't seen, and not once they've opened its chat."""
        later = self.with_new_agent_line()
        out = self.run_page(f"""{DASHBOARD}
  const icon = () => {{ const b = env.el("agent-btn"); return b ? b.outerHTML : null; }};
  out.before = icon();
  env.view = () => ({{ phone: {json.dumps(later)}, version: "v9" }}); env.fire("focus"); await env.advance(6000);
  out.dotted = icon();
  env.click("agent-btn"); await env.advance(10); out.inChat = !!env.el("comp-main");
  env.click("back-btn"); await env.advance(10); out.after = icon();""", self.ada, width=375)
        dot = '<span class="dot" aria-label="new message"></span>'
        self.assertIsNotNone(out["before"])
        self.assertNotIn(dot, out["before"])
        self.assertIn(dot, out["dotted"])
        self.assertTrue(out["inChat"])
        self.assertIsNotNone(out["after"])
        self.assertNotIn(dot, out["after"])
        self.assertRegex(web_text("app.css"), r"\.home-btn \.dot \{[^}]*background: var\(--notify\)")

    def test_the_chat_icon_is_on_every_screen_but_its_own(self):
        """The phone's top bar carries the agent's icon on the Belong and Found tabs and a listing's profile, beside
        the menu (where Your info is), and not on the agent's own chat."""
        out = self.run_page(f"""{DASHBOARD}
  const top = () => {{ const t = env.ctx.document.querySelector(".ptop"); return t ? t.innerHTML : ""; }};
  out.belong = top();
  env.click("tab-found"); await env.advance(10); out.found = top();
  env.click("tab-belong"); await env.advance(10); env.click("lc-{self.lid}"); await env.advance(50); out.listing = top();
  env.click("agent-btn"); await env.advance(10); out.own = env.app();""", self.ada, width=375)
        for screen in ("belong", "found", "listing"):
            self.assertIn('id="agent-btn"', out[screen], screen)
            self.assertLess(out[screen].index('id="agent-btn"'), out[screen].index('id="menu-btn"'), screen)
        self.assertIn('id="comp-main"', out["own"])
        self.assertNotIn('id="agent-btn"', out["own"])

    def test_sending_shows_it_at_once_with_the_agent_replying(self):
        out = self.run_page("""env.onAct = () => ({ delay: 5000 });
  env.type("comp-main", "Pause my listing"); env.click("send-main"); await env.advance(10);
  out.html = env.app(); out.disabled = env.el("send-main").disabled;""", self.ada)
        self.assertEqual(out["html"].count('<div class="bubble me">Pause my listing</div>'), 1)
        self.assertIn('aria-label="Your agent is writing"', out["html"])
        self.assertTrue(out["disabled"])

    def test_a_check_in_while_it_replies_shows_the_message_once(self):
        busy = copy.deepcopy(self.ada)
        busy["main_busy"] = True
        busy["main_chat"].append({"from": "me", "text": "Pause my listing"})
        busy["chat_seq"]["main"].append(max(busy["chat_seq"]["main"] + [0]) + 10 ** 9)
        out = self.run_page(f"""env.onAct = () => ({{ delay: 20000 }});
  env.type("comp-main", "Pause my listing"); env.click("send-main"); await env.advance(10);
  env.view = () => ({{ phone: {json.dumps(busy)}, version: "v2" }}); env.fire("focus"); await env.advance(3000);
  out.html = env.app();""", self.ada)
        self.assertEqual(out["html"].count(">Pause my listing</div>"), 1)

    def test_the_question_about_opportunities_has_two_quiet_buttons_and_nothing_else_of_them(self):
        view = copy.deepcopy(self.ada)
        view["main_chat"].append({"from": "agent", "text": "We noticed bookbinding in your info.", "ask": True})
        view["chat_seq"]["main"].append(max(view["chat_seq"]["main"] + [0]) + 10 ** 9)
        view["asking"] = "bookbinding"
        view["opportunities"] = [CARD]  # off: none of them drawn, whatever the view holds
        html = self.run_page("out.html = env.app();", view)["html"]
        self.assertIn('<button class="btn secondary sm" id="ask-yes" data-act="opp-ask" data-yes="1">Yes, show me</button>', html)
        self.assertIn('<button class="btn ghost sm" id="ask-no" data-act="opp-ask" data-yes="0">No thanks</button>', html)
        self.assertNotIn("opp-take-op1", html)
        self.assertLessEqual(len(PRIMARY.findall(html)), 1)

    def test_display_preferences_change_only_this_persons_layout(self):
        """Hidden close matches leave the list and its count; hidden opportunities leave the chat unless asked for; and
        a layout sends nothing (TRUST.md #54)."""
        view = copy.deepcopy(self.ada)
        mine = self.mine(view)
        mine["intros"].append({**copy.deepcopy(mine["intros"][0]), "intro_id": "x1", "close": True,
                               "view": {"fields": {"first_name": "Noor"}, "reason": ""}})
        view["tab"] = {**view["tab"], "opportunities": True}
        view["opportunities"] = [CARD]
        look = f"""{DASHBOARD} env.click("row-{self.lid}"); await env.advance(50); out.dash = env.app();
  env.click("logo-home"); await env.advance(10); out.chat = env.app();
  out.posts = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).length;"""
        usual = self.run_page(look, view)
        self.assertIn("Noor", usual["dash"])
        self.assertIn('aria-label="2 waiting on you"', usual["dash"])
        self.assertIn("opp-take-op1", usual["chat"])
        hidden = copy.deepcopy(view)
        hidden["view"] = {**preferences.default_view(), "hide": ["close_matches", "opportunities"]}
        out = self.run_page(look, hidden)
        self.assertNotIn("Noor", out["dash"])
        self.assertIn('aria-label="1 waiting on you"', out["dash"])
        self.assertIn("Bea", out["dash"])
        self.assertNotIn("opp-take-op1", out["chat"])
        self.assertEqual((usual["posts"], out["posts"]), (0, 0))


class ShownOrHiddenOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_understood's pushVisibility rules on app.js (TRUST.md #34): a shown or hidden choice is made on the editor's
    Done; a hide goes onto the draft at once (and before anything the person then says to their agent, if it hadn't
    yet), a show is held with the profile's other changes and goes to Belong with Save, with a sensitive detail's
    confirmation."""

    def test_a_shown_or_hidden_choice_goes_before_a_message(self):
        out = self.run_page(f"""
  env.click("row-{self.lid}"); await env.advance(50);
  env.click("w-{self.lid}-city"); await env.advance(10); env.click("vis-hidden"); await env.advance(10);
  out.early = env.calls.filter(c => c.url === "/me/do/visibility").length;
  env.click("edit-done"); await env.advance(50);
  env.type("comp-main", "Make it Thursdays"); env.click("send-main"); await env.advance(50);
  out.posts = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).map(c => [c.url, c.body]);""", self.ada)
        self.assertEqual(out["early"], 0)  # Cancel would undo it: the choice is made on Done
        self.assertEqual([u for u, _ in out["posts"]], ["/me/do/visibility", "/me/do/main_message"])
        self.assertEqual(out["posts"][0][1], {"listing_id": self.lid, "visibility": {"city": HIDDEN}, "confirmed": []})

    def test_showing_a_sensitive_detail_carries_its_confirmation(self):
        view = copy.deepcopy(self.ada)
        self.mine(view)["draft"]["fields"].append({"key": "religion", "label": "Religion", "value": "Quaker",
                                                    "visibility": HIDDEN, "enabled": True, "sensitive": True})
        out = self.run_page(f"""env.ctx.window.confirm = () => true;
  env.click("row-{self.lid}"); await env.advance(50);
  env.click("fact-{self.lid}-religion"); await env.advance(10); env.click("vis-shown"); await env.advance(10);
  env.click("edit-done"); await env.advance(50); out.early = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).length;
  env.click("save-{self.lid}"); await env.advance(50);
  out.sent = env.calls.filter(c => c.url === "/me/do/save_profile").map(c => c.body);""", view)
        self.assertEqual(out["early"], 0)
        self.assertEqual([(b["listing_id"], b["visibility"], b["confirmed"]) for b in out["sent"]],
                         [(self.lid, {"religion": SHOWN}, ["religion"])])



class KindChangeOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_demo's kind-change tests on app.js (TRUST.md #34): changing the kind of match on the profile keeps open
    details, each with its values, its definition and its shown or hidden, and changes nothing else on the draft; the
    web app sets nothing aside on its own copy (so nothing set aside can outlive it), and Belong's Save draft does the
    rest (test_a_detail_a_new_kind_adds_takes_the_phones_choice_but_hidden_wins, test_demo.py)."""

    def test_a_new_kind_keeps_the_open_details_and_changes_only_the_kind(self):
        view = copy.deepcopy(self.ada)
        fields = self.mine(view)["draft"]["fields"]
        fields.append({"key": "kind", "label": "Kind of match", "value": "dating", "options": ["dating", "other"],
                       "visibility": SHOWN, "enabled": True, "sensitive": False, "multi": False, "locked": False})
        fields.append({"key": "me:free time", "label": "Free time", "about": "me", "name": "free time",
                       "value": ["evenings"], "visibility": HIDDEN, "compare": "same", "steps": [], "required": True,
                       "enabled": True, "sensitive": False, "multi": True, "locked": False})
        out = self.run_page(f"""env.onAct = () => ({{}});
  env.click("row-{self.lid}"); await env.advance(50);
  env.click("fact-{self.lid}-kind"); await env.advance(10);
  env.el("edit-input").value = "other"; env.change("edit-input", false); await env.advance(10);
  env.click("edit-done"); await env.advance(50); env.click("save-{self.lid}"); await env.advance(50);
  out.posts = env.calls.filter(c => c.method === "POST" && !/app_opened/.test(c.url)).map(c => [c.url, c.body]);""", view)
        # A change of kind is kept on its own, at once, so the new kind's details are on screen before Save (which
        # then sends the listing as Belong has it).
        self.assertEqual([u for u, _ in out["posts"]], ["/me/do/save_draft", "/me/do/submit"])
        sent = {f["key"]: f for f in out["posts"][0][1]["draft"]["fields"]}
        self.assertEqual(sent["kind"]["value"], "other")
        open_detail = sent["me:free time"]
        self.assertEqual((open_detail["value"], open_detail["visibility"]), (["evenings"], HIDDEN))
        self.assertEqual({k: open_detail[k] for k in ("about", "name", "compare", "steps", "required")},
                         {"about": "me", "name": "free time", "compare": "same", "steps": [], "required": True})
        before = {f["key"]: (f["value"], f["visibility"]) for f in fields}
        self.assertEqual({k: (f["value"], f["visibility"]) for k, f in sent.items() if k != "kind"},
                         {k: v for k, v in before.items() if k != "kind"})
        self.assertNotIn("stash", web_text("app.js"))  # nothing set aside on the web app's copy


class LogOutOnTheWebApp(_World, _Page, unittest.TestCase):
    """The retired demo phone's log out, on app.js (TRUST.md #76, #98, #130): Log out asks first, never says the account goes
    (logging out never deletes one), Cancel sends nothing, and Log out ends this browser's session where the server says;
    the menu shows the account's own username, from its own GET /me/state."""

    def test_log_out_asks_first_and_never_deletes(self):
        out = self.run_page("""env.click("user-chip"); await env.advance(10);
  out.who = env.el("user-chip").innerHTML;
  env.click("mi-logout"); await env.advance(10);
  out.ask = env.page(); out.focus = env.ctx.document.activeElement.id;
  env.click("dlg-cancel"); await env.advance(10);
  out.after_cancel = env.calls.filter(c => c.url === "/me/logout").length; out.gone = !env.el("dlg-go");
  env.click("user-chip"); await env.advance(10); env.click("mi-logout"); await env.advance(10);
  env.click("dlg-go"); await env.advance(50);
  out.sent = env.calls.filter(c => c.url === "/me/logout").map(c => [c.method, c.body]); out.replaced = env.replaced;""", self.ada)
        self.assertIn("ada.test", out["who"])  # the stand-in's GET /me/state: this account's own username
        dialog = out["ask"][out["ask"].index('role="alertdialog"'):]
        self.assertIn("Log out of Belong?", dialog)
        self.assertNotIn("delete", dialog.lower())
        self.assertEqual(PRIMARY.findall(dialog), [])
        self.assertEqual(out["focus"], "dlg-cancel")
        self.assertEqual((out["after_cancel"], out["gone"]), (0, True))
        self.assertEqual(out["sent"], [["POST", {}]])
        self.assertEqual(out["replaced"], ["https://belong.one/signin.html"])


class SwitchesOffOnTheWebApp(_World, _Page, unittest.TestCase):
    """test_verify_off OnThePhoneOff on app.js (TRUST.md #122): with text messages and the ID check off (the default,
    as world() runs), the web app's dashboard, a listing, its gear and matches, the Found tab, Settings and Your info
    show no Verified or Not verified, no Get verified, no verified people only and no ID check's fee. The message channel
    is retired: nothing shows anything of it, and app.js carries none of its words or actions."""

    VERIFY_WORDS = ("Verified", "Not verified", "Get verified", "verified people only", "Verified people only",
                    "Verification included", "ID check", "text message")
    CHANNEL_WORDS = ("channelSettings", "Address for messages", "Use Belong by message", "/demo/channel",
                     "channel_address", "channel_confirm", "channel_settings", "Belong by email", "mailbox")

    def screens(self) -> dict:
        lid = self.lid
        desk = self.run_page(f"""out.dash = env.app();
  env.click("row-{lid}"); await env.advance(50); out.listing = env.app();
  env.click("gear-btn"); await env.advance(10); out.gear = env.app();
  {SETTINGS} out.settings = env.app();
  {PROFILE} out.profile = env.app();""", self.ada)
        phone = self.run_page(f"""out.belong = env.app();
  env.click("tab-found"); await env.advance(10); out.found = env.app();
  env.click("tab-belong"); await env.advance(10); env.click("lc-{lid}"); await env.advance(50); out.listing = env.app();""",
                              self.ada, width=375)
        return {**{"desk " + k: v for k, v in desk.items()}, **{"phone " + k: v for k, v in phone.items()}}

    def test_with_text_messages_and_the_id_check_off_nothing_shows_a_verified_mark(self):
        self.assertIs(self.ada["verify"], False)
        for key in ("id_verified", "gender_stated"):
            self.assertNotIn(key, self.ada)  # the view the web app is handed carries none of it
        screens = self.screens()
        self.assertIn("Bea", screens["desk listing"])  # the match is there, without a badge
        self.assertIn('class="gear-pop', screens["desk gear"])
        self.assertIn("Always include close matches", screens["desk settings"])
        self.assertIn("main-profile", screens["desk profile"])
        self.assertIn('id="tab-found"', screens["phone found"])
        for name, html in screens.items():
            for words in self.VERIFY_WORDS:
                self.assertNotIn(words, html, (name, words))

    def test_nothing_offers_the_retired_message_channel(self):
        self.assertNotIn("channel", self.ada)
        source = web_text("app.js")
        for words in self.CHANNEL_WORDS:
            self.assertNotIn(words, source, words)
        for name, html in self.screens().items():
            for words in self.CHANNEL_WORDS + ("Messages</p>",):
                self.assertNotIn(words, html, (name, words))


if __name__ == "__main__":
    unittest.main()
