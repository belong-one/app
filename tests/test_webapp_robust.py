"""The web app's page (belong/web/app.js; SPEC §2 "The web app") when things happen out of order: answers arriving late,
pages closing mid-animation, a tab left hidden or idle, edits made in quick succession, redraws while someone types, and
keyboard use of its menus. Run with node on the small stand-in for the browser (tests/webapp_dom.js) and fed real views
(tests/test_webapp_page.py's world). No network: node and the stand-in only."""
from __future__ import annotations

import json
import unittest

from tests.test_webapp_page import _Page, app_view, world

STALE_GET = """const realFetch = env.ctx.fetch;
  // A read of the page that takes 3 seconds to come back, carrying the view as it was when it was asked for.
  const slowGets = () => { env.ctx.fetch = (u, o) => { const p = realFetch(u, o); return u.startsWith("/me/phone") ? new Promise(r => env.ctx.setTimeout(() => r(p), 3000)) : p; }; };
  const fresh = (f) => { const v = JSON.parse(JSON.stringify(env.view())); f(v.phone); v.version = "v" + Math.random(); return v; };"""


class OutOfOrder(_Page, unittest.TestCase):
    WIDTH = 1100   # the chat, with cards in it

    @classmethod
    def setUpClass(cls):
        cls.s, cls.slots, cls.canary, cls.lids = world()
        cls.ada = app_view(cls.s, cls.slots["Ada"])
        a, b = cls.slots["Ada"], cls.slots["Bea"]
        s2, slots2, _, lids2 = world()
        try:
            iid = s2.slots[slots2["Ada"]].listing(lids2["Ada"]).intro_ids[0]
            s2.decide(slots2["Ada"], iid, True)
            s2.decide(slots2["Bea"], iid, True)
            cls.connected, cls.iid = app_view(s2, slots2["Ada"]), iid
        finally:
            s2.store.close()

    @classmethod
    def tearDownClass(cls):
        cls.s.store.close()

    # ---- Not now ----
    def test_a_not_now_still_playing_is_dropped_when_the_page_switches_transport(self):
        # (the tour's sample card answered, then the tour left for the real account: its id never reaches the server)
        out = self.run_page("""env.click("cno-i0000"); await env.advance(100);
  await env.ctx.window.BelongApp.startReal(false, env.view()); await env.advance(2000);
  out.posts = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);
  out.toast = env.el("toast").textContent;""", self.ada)
        self.assertEqual(out["posts"], [])
        self.assertEqual(out["toast"], "")

    def test_a_not_now_still_playing_goes_when_the_page_closes_and_only_once(self):
        out = self.run_page("""env.click("cno-i0000"); await env.advance(200);
  out.before = env.calls.filter(c => c.url === "/me/do/decide").length;
  env.fire("pagehide"); await env.advance(10);
  out.closing = env.calls.filter(c => c.url === "/me/do/decide").map(c => c.body);
  await env.advance(2000);   // back from the browser's memory, the blink ends: nothing sent twice
  out.after = env.calls.filter(c => c.url === "/me/do/decide").length;""", self.ada)
        self.assertEqual(out["before"], 0)   # the blink still plays first, as the owner chose
        self.assertEqual(out["closing"], [{"intro_id": "i0000", "yes": False}])
        self.assertEqual(out["after"], 1)

    # ---- views in order ----
    def test_a_read_asked_for_before_an_actions_answer_never_rolls_the_page_back(self):
        out = self.run_page(f"""{STALE_GET}
  slowGets(); await env.advance(5100);   // a read is on its way, with the view from before
  const after = fresh(p => {{ p.main_chat.push({{ from: "agent", text: "Which harbor?" }}); }});
  env.view = () => after; env.onAct = () => ({{ body: after }});
  await env.ctx.window.BelongApp.act("app_opened", {{}});
  out.answered = env.app().includes("Which harbor?");
  await env.advance(3000); out.late = env.app().includes("Which harbor?");
  env.ctx.fetch = realFetch; await env.advance(6000); out.later = env.app().includes("Which harbor?");""", self.ada)
        self.assertEqual((out["answered"], out["late"], out["later"]), (True, True, True))

    def test_a_full_view_after_a_light_one_is_taken_even_at_the_same_version(self):
        # A hidden tab reads light views (no suggestion, no opportunities) and keeps the ones it had; back on screen,
        # the full view saying there are none now replaces them, though its version is the light view's.
        view = json.loads(json.dumps(self.ada))
        view["opportunities"] = [{"id": "o-1", "view": {"fields": {"first_name": "Cy"}}}]
        out = self.run_page("""const B = env.ctx.window.BelongApp;
  out.start = (B.view.opportunities || []).length;
  const none = JSON.parse(JSON.stringify(env.view())); none.phone.opportunities = []; none.phone.suggestion = null; none.version = "h-1";
  env.ctx.document.hidden = true; env.view = () => none; await env.advance(6000);
  out.hidden = (B.view.opportunities || []).length;
  env.ctx.document.hidden = false; await env.advance(61000);
  out.back = (B.view.opportunities || []).length;
  out.light = env.calls.some(c => c.url === "/me/phone?light=1");""", view)
        self.assertEqual((out["start"], out["hidden"], out["back"], out["light"]), (1, 1, 0, True))

    # ---- what was typed ----
    def test_a_message_whose_view_is_held_back_is_not_put_back_to_send_twice(self):
        # Belong answers 500 only once the message is kept (its view refused): the box stays empty, in both chats.
        out = self.run_page(f"""env.onAct = () => ({{ status: 500, body: {{ error: "Belong couldn't show that safely." }} }});
  env.type("comp-main", "Someone to sail with"); env.click("send-main"); await env.advance(50);
  out.main = env.el("comp-main").value;
  env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  env.click("nav-found"); await env.advance(10); env.click("frow-{self.iid}"); await env.advance(10);
  env.type("comp-{self.iid}", "Fair winds"); env.click("send-{self.iid}"); await env.advance(50);
  out.thread = env.el("comp-{self.iid}").value;
  out.sent = env.calls.filter(c => c.url === "/me/do/message" || c.url === "/me/do/main_message").length;""", self.connected)
        self.assertEqual((out["main"], out["thread"], out["sent"]), ("", "", 2))

    def test_words_typed_while_a_message_is_on_its_way_are_kept_when_it_fails(self):
        out = self.run_page(f"""env.onAct = () => ({{ delay: 1000, status: 400, body: {{ error: "That didn't work." }} }});
  env.type("comp-main", "Someone to sail with"); env.click("send-main"); await env.advance(100);
  env.type("comp-main", "and a boat"); await env.advance(1500);
  out.main = env.el("comp-main").value;
  env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);
  env.click("nav-found"); await env.advance(10); env.click("frow-{self.iid}"); await env.advance(10);
  env.type("comp-{self.iid}", "Fair winds"); env.click("send-{self.iid}"); await env.advance(100);
  env.type("comp-{self.iid}", "See you Sunday"); await env.advance(1500);
  out.thread = env.el("comp-{self.iid}").value;""", self.connected)
        self.assertEqual(out["main"], "Someone to sail with\nand a boat")
        self.assertEqual(out["thread"], "Fair winds\nSee you Sunday")

    def test_words_held_aside_for_a_suggestion_come_back_after_what_was_typed_meanwhile(self):
        bare = json.loads(json.dumps(self.ada))   # nothing open beside the chat: its suggestions are there
        bare["listings"], bare["chat_seq"]["listings"] = [], {}
        out = self.run_page("""const after = JSON.parse(JSON.stringify(env.view())); after.version = "v2";
  env.onAct = () => ({ delay: 1000, body: after });
  env.type("comp-main", "my own words"); const pr = env.ctx.document.querySelector(".prompt-btn"); out.prompt = !!pr;
  pr.click(); await env.advance(10); out.filled = env.el("comp-main").value;
  env.click("send-main"); await env.advance(100);
  env.type("comp-main", "typed meanwhile"); await env.advance(1500);
  out.main = env.el("comp-main").value;""", bare, width=1440)
        self.assertTrue(out["prompt"])
        self.assertNotEqual(out["filled"], "my own words")
        self.assertEqual(out["main"], "typed meanwhile\nmy own words")

    # ---- changes on a profile ----
    DASH = 'env.click("menu-btn"); await env.advance(10); env.click("mi-dashboard"); await env.advance(10);'

    def test_two_quick_changes_on_a_profile_go_one_after_the_other_and_keep_both(self):
        lid = self.ada["listings"][0]["id"]
        out = self.run_page(f"""{self.DASH}
  out.words = ["city", "seeking"].map(k => !!env.el("w-{lid}-" + k));
  env.onAct = (name, body) => {{
    if (name !== "save_draft") return {{}};
    const v = JSON.parse(JSON.stringify(env.view())), l = v.phone.listings.find(x => x.id === body.listing_id);
    l.draft.fields = body.draft.fields.map(f => Object.assign({{}}, l.draft.fields.find(g => g.key === f.key) || {{}}, f));
    v.version = "v" + Math.random(); env.view = () => v;
    return {{ delay: 1000, body: v }};
  }};
  // (Enter: Done itself waits while a change of this page's is on its way)
  const change = async (key, value) => {{ env.click("w-{lid}-" + key); await env.advance(10); env.type("edit-input", value); env.key("edit-input", "Enter"); await env.advance(10); }};
  await change("city", "Oslo"); await change("seeking", "a sailing partner");
  out.waiting = env.calls.filter(c => c.url === "/me/do/save_draft").length;
  await env.advance(3000);
  const saves = env.calls.filter(c => c.url === "/me/do/save_draft").map(c => Object.fromEntries(c.body.draft.fields.map(f => [f.key, f.value])));
  out.saves = saves.map(f => [f.city, f.seeking]);""", self.ada)
        self.assertEqual(out["words"], [True, True])
        self.assertEqual(out["waiting"], 1)   # the second waits for the first
        self.assertEqual(out["saves"], [["Oslo", "a rowing partner"], ["Oslo", "a sailing partner"]])

    def test_changes_made_while_the_agent_is_busy_all_wait_and_go_in_order(self):
        view = json.loads(json.dumps(self.ada))
        lid = view["listings"][0]["id"]
        view["listings"][0]["agent_busy"] = True
        out = self.run_page(f"""{self.DASH}
  env.onAct = (name, body) => {{
    if (name !== "save_draft") return {{}};
    const v = JSON.parse(JSON.stringify(env.view())), l = v.phone.listings.find(x => x.id === body.listing_id);
    l.draft.fields = body.draft.fields.map(f => Object.assign({{}}, l.draft.fields.find(g => g.key === f.key) || {{}}, f));
    v.version = "v" + Math.random(); env.view = () => v;
    return {{ body: v }};
  }};
  const change = async (key, value) => {{ env.click("w-{lid}-" + key); await env.advance(10); env.type("edit-input", value); env.key("edit-input", "Enter"); await env.advance(10); }};
  await change("city", "Oslo"); await change("seeking", "a sailing partner");
  out.waiting = env.calls.filter(c => c.url === "/me/do/save_draft").length;
  const free = JSON.parse(JSON.stringify(env.view())); free.phone.listings[0].agent_busy = false; free.version = "free"; env.view = () => free;
  await env.advance(6000);
  out.saves = env.calls.filter(c => c.url === "/me/do/save_draft").map(c => Object.fromEntries(c.body.draft.fields.map(f => [f.key, f.value]))).map(f => [f.city, f.seeking]);""", view)
        self.assertEqual(out["waiting"], 0)
        self.assertEqual(out["saves"], [["Oslo", "a rowing partner"], ["Oslo", "a sailing partner"]])

    # ---- a tab left alone ----
    def test_after_half_an_hour_idle_a_tap_reads_again_and_polling_goes_on(self):
        out = self.run_page("""const gets = () => env.calls.filter(c => c.url.startsWith("/me/phone")).length;
  await env.advance(31 * 60 * 1000); const idle = gets(); await env.advance(60000); out.stopped = gets() - idle;
  env.ctx.document.body.click(); await env.advance(100); out.tap = gets() - idle;
  await env.advance(11000); out.on = gets() - idle;""", self.ada)
        self.assertEqual(out["stopped"], 0)
        self.assertEqual(out["tap"], 1)
        self.assertGreaterEqual(out["on"], 3)

    # ---- what a draft still needs ----
    def test_a_dating_draft_ready_to_start_says_so_without_their_ages(self):
        # Start matching needs who and where (agent.still_needs, canSave); ages fall back to the listing's default, so
        # the checklist never counts them as needed while Start matching is on.
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        l.update(listed=False, active=False, intros=[], followups=[])
        l["draft"]["kind"] = "dating"
        l["draft"]["fields"].append({"key": "wants_gender", "label": "Interested in", "value": ["woman"], "enabled": True,
                                     "visibility": "shown"})
        l["wants"] = {"default": [30, 40]}
        out = self.run_page(f"""{self.DASH}
  const row = env.ctx.document.querySelector(".progress-row"); out.progress = row ? row.textContent.trim() : null;
  const go = env.ctx.document.querySelector('[data-act="submit"]'); out.start = !!go && !go.disabled;""", view)
        self.assertEqual(out["progress"], "Ready to start matching")
        self.assertTrue(out["start"])

    # ---- typing through a redraw ----
    def test_ages_typed_into_a_question_stay_through_a_redraw_until_answered(self):
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        lid = l["id"]
        l["followups"] = [{"question_id": "q-age", "question_text": "What ages would you like to meet?", "answer": {"type": "age_range"}}]
        l["wants"] = {"default": [30, 40]}
        k = f"{lid}-q-age"
        out = self.run_page(f"""{self.DASH}
  env.type("fu-min-{k}", "28"); env.type("fu-max-{k}", "45");
  const again = JSON.parse(JSON.stringify(env.view())); again.version = "v2"; env.view = () => again; await env.advance(6000);
  out.kept = [env.el("fu-min-{k}").value, env.el("fu-max-{k}").value];
  env.ctx.document.querySelector('[data-act="answer-ages"]').click(); await env.advance(10);
  out.post = env.calls.filter(c => c.url === "/me/do/answer").map(c => c.body.answer);
  const third = JSON.parse(JSON.stringify(env.view())); third.version = "v3"; env.view = () => third; await env.advance(6000);
  out.after = [env.el("fu-min-{k}").value, env.el("fu-max-{k}").value];""", view)
        self.assertEqual(out["kept"], ["28", "45"])
        self.assertEqual(out["post"], [{"min": 28, "max": 45}])
        self.assertEqual(out["after"], ["30", "40"])   # answered: back to what the listing says

    # ---- read only while on screen ----
    def test_a_chat_open_in_a_hidden_tab_is_not_marked_read_until_the_tab_is_back(self):
        iid = self.iid
        out = self.run_page(f"""{self.DASH}
  env.click("nav-found"); await env.advance(10); env.click("frow-{iid}"); await env.advance(10);
  const B = env.ctx.window.BelongApp, seen0 = B.ui.seen["{iid}"];
  const v = JSON.parse(JSON.stringify(env.view()));
  for (const l of v.phone.listings) for (const i of l.intros || []) if (i.intro_id === "{iid}") i.thread = (i.thread || []).concat([{{ mine: false, text: "Ahoy", at: new Date().toISOString(), reactions: [] }}]);
  v.version = "v2";
  env.ctx.document.hidden = true; env.view = () => v; await env.advance(6000);
  out.got = env.app().includes("Ahoy"); out.hidden = B.ui.seen["{iid}"] - seen0;
  env.ctx.document.hidden = false; env.ctx.document.body.dispatchEvent(new env.ctx.Event("visibilitychange")); await env.advance(10);
  out.back = B.ui.seen["{iid}"] - seen0;""", self.connected)
        self.assertTrue(out["got"])
        self.assertEqual(out["hidden"], 0)
        self.assertEqual(out["back"], 1)

    def test_the_log_watcher_lets_go_of_logs_a_redraw_replaced(self):
        out = self.run_page("""const watched = env.ctx.__watched;
  for (let n = 2; n < 6; n++) { const v = JSON.parse(JSON.stringify(env.view())); v.version = "v" + n; env.view = () => v; await env.advance(6000); }
  out.watched = watched.size; out.logs = env.ctx.document.querySelectorAll("[data-log]").length;
  out.live = [...watched].every(el => env.ctx.document.contains(el));""", self.ada,
                            extra="""env.ctx.__watched = new Set();
env.ctx.ResizeObserver = class { constructor(f) {} observe(el) { env.ctx.__watched.add(el); } unobserve(el) { env.ctx.__watched.delete(el); } disconnect() { env.ctx.__watched.clear(); } };""")
        self.assertGreaterEqual(out["logs"], 1)
        self.assertEqual(out["watched"], out["logs"])
        self.assertTrue(out["live"])

    # ---- notifications marked read ----
    def notes_view(self, listings):
        """Ada's view with these listings: (id, title, intro statuses), each intro Bea's, renamed apart."""
        v = json.loads(json.dumps(self.ada))
        base = v["listings"][0]
        out = []
        for lid, title, statuses in listings:
            l = json.loads(json.dumps(base))
            made = []
            for n, st in enumerate(statuses):
                i = json.loads(json.dumps(base["intros"][0]))
                i.update(intro_id=f"{lid}-i{n}", status=st, thread=[])
                made.append(i)
            l.update(id=lid, title=title, own_title=True, intros=made, followups=[], chat=[])
            out.append(l)
        v["listings"], v["chat_seq"]["listings"] = out, {}
        return v

    NOTES = """const notes = () => [...env.ctx.document.querySelectorAll("#chat-notes .note-btn")].map(b => b.id);
  const next = (p) => { const v = { phone: JSON.parse(JSON.stringify(p)), version: "v" + Math.random() }; env.view = () => v; };"""

    def test_a_notification_read_then_handled_shows_again_when_the_same_count_comes_back(self):
        one = self.notes_view([("a1", "Rowing", ["pending"])])
        none = self.notes_view([("a1", "Rowing", ["waiting"])])
        again = self.notes_view([("a1", "Rowing", ["waiting", "pending"])])
        out = self.run_page(f"""{self.NOTES}
  out.first = notes(); env.click("notes-read"); await env.advance(10); out.read = notes();
  next({json.dumps(none)}); await env.advance(6000); out.handled = notes();
  next({json.dumps(again)}); await env.advance(6000); out.again = notes();""", one, width=1440)
        self.assertEqual(out["first"], ["nt-l-a1-matches"])
        self.assertEqual((out["read"], out["handled"]), ([], []))
        self.assertEqual(out["again"], ["nt-l-a1-matches"])

    def test_mark_all_read_marks_the_rows_past_the_first_few_too(self):
        many = self.notes_view([(f"a{n}", f"Listing {n}", ["pending"]) for n in range(1, 8)])
        out = self.run_page(f"""{self.NOTES}
  out.first = notes().length; env.click("notes-read"); await env.advance(10); out.read = notes();""", many, width=1440)
        self.assertEqual(out["first"], 5)
        self.assertEqual(out["read"], [])

    # ---- where a chat log is scrolled ----
    def test_a_new_line_never_pulls_someone_reading_further_up_but_their_own_message_does(self):
        out = self.run_page("""const log = () => env.ctx.document.querySelector("[data-log]");
  log().scrollTop = 0;   // reading further up (the log is 1000 high in a 500 box)
  const v = JSON.parse(JSON.stringify(env.view())); v.phone.main_chat.push({ from: "agent", text: "Which harbor?" }); v.version = "v2";
  env.view = () => v; await env.advance(6000);
  out.arrived = env.app().includes("Which harbor?"); out.reading = log().scrollTop;
  env.onAct = () => ({ delay: 1000, body: v });
  env.type("comp-main", "Bergen"); env.click("send-main"); await env.advance(10);
  out.sent = log().scrollTop;""", self.ada)
        self.assertTrue(out["arrived"])
        self.assertEqual(out["reading"], 0)
        self.assertEqual(out["sent"], 1000)

    # ---- keyboard ----
    def test_a_multiple_choice_says_which_are_on_and_keeps_focus_through_a_tap(self):
        view = json.loads(json.dumps(self.ada))
        l = view["listings"][0]
        l["draft"]["fields"].append({"key": "pick", "label": "Pick", "value": ["North"], "enabled": True, "visibility": "shown",
                                     "multi": True, "options": ["North", "South", "East"]})
        lid = l["id"]
        out = self.run_page(f"""{self.DASH}
  const w = env.el("fact-{lid}-pick") || env.el("w-{lid}-pick"); out.found = !!w; w.click(); await env.advance(10);
  const pressed = () => [0, 1, 2].map(n => {{ const b = env.el("edit-chip-" + n); return b && b.getAttribute("aria-pressed"); }});
  out.before = pressed();
  env.el("edit-chip-1").focus(); env.click("edit-chip-1"); await env.advance(10);
  out.after = pressed(); out.focus = env.ctx.document.activeElement.id;""", view)
        self.assertTrue(out["found"])
        self.assertEqual(out["before"], ["true", "false", "false"])
        self.assertEqual(out["after"], ["true", "true", "false"])
        self.assertEqual(out["focus"], "edit-chip-1")

    # ---- logging out ----
    def test_log_out_refused_stays_on_the_page_and_says_why(self):
        out = self.run_page("""const realFetch = env.ctx.fetch;
  let status = 503;
  env.ctx.fetch = (u, o) => u === "/me/logout" ? Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve(status < 400 ? { next: "/bye" } : { error: "Try again in a moment." }) }) : realFetch(u, o);
  const out1 = async () => { env.click("menu-btn"); await env.advance(10); env.click("mi-logout"); await env.advance(10); env.click("dlg-go"); await env.advance(50); };
  await out1(); out.refused = env.replaced.slice(); out.toast = env.el("toast").textContent;
  status = 200; await out1(); out.done = env.replaced.slice();""", self.ada)
        self.assertEqual(out["refused"], [])
        self.assertIn("Try again in a moment.", out["toast"])
        self.assertEqual(out["done"], ["/bye"])

    def test_the_menu_and_the_reactions_move_with_the_arrow_keys(self):
        view = json.loads(json.dumps(self.connected))
        for l in view["listings"]:
            for i in l["intros"]:
                if i["intro_id"] == self.iid:
                    i["thread"] = [{"mine": False, "text": "Ahoy", "at": "2026-12-01T10:00:00Z", "reactions": []}]
        out = self.run_page(f"""const at = () => env.ctx.document.activeElement.id;
  env.click("menu-btn"); await env.advance(10);
  env.el("mi-profile").focus(); env.key("mi-profile", "ArrowDown"); out.down = at();
  env.key(at(), "End"); out.end = at(); env.key(at(), "ArrowUp"); out.up = at(); env.key(at(), "Home"); out.home = at();
  env.key(at(), "Escape"); await env.advance(10);
  {self.DASH}
  env.click("nav-found"); await env.advance(10); env.click("frow-{self.iid}"); await env.advance(10);
  const rb = env.ctx.document.querySelector('[data-act="react-open"]'); out.rb = !!rb;
  if (rb) {{ rb.click(); await env.advance(10);
    const first = env.ctx.document.querySelector('.react-picker [role="menuitem"]'); first.focus();
    env.key(first.id, "ArrowRight"); out.right = at(); out.second = env.ctx.document.querySelectorAll('.react-picker [role="menuitem"]')[1].id; }}""", view)
        self.assertEqual((out["down"], out["end"], out["up"], out["home"]), ("mi-settings", "mi-logout", "mi-account", "mi-profile"))
        self.assertTrue(out["rb"])
        self.assertEqual(out["right"], out["second"])


if __name__ == "__main__":
    unittest.main()
