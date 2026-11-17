"""Accounts, verification and plans on the pages (SPEC §2, §5): the phone's sign-up through a code by text message (shown
on screen as the demo's own, never sent) or straight through the ID check; the plan screen; Settings' "Always verified
people only" and the listing's own switch; the Warden's badge on matches; a paused agent's chats; the connector's two
AI-client doors (a registered client, or a compute puzzle solved in the browser); the mail page's sign-up link; and each
account's tier shown to the presenter alone. Each page is run with node on real states from a DemoSession."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from belong import clients, doors, plans, server
from belong.demo import SMS_NOTE, DemoSession
from belong.schema import BADGE, DOORS, ID_CHECK, SHOWN
from tests.test_demo import _Page

WEB = Path(__file__).resolve().parent.parent / "belong" / "web"
PAGE = (WEB / "demo.html").read_text()
CHAT = (WEB / "chat.html").read_text()
MAIL = (WEB / "mail.html").read_text()
INSPECTOR = (WEB / "index.html").read_text()
NUMBER = {"A": "+44 7700 900123", "B": "+44 7700 900456"}
# A coral primary: a .btn that is neither secondary, ghost nor destructive.
PRIMARY = re.compile(r'<button class="btn(?![^"]*\b(?:secondary|ghost|destructive)\b)[^"]*"[^>]*>([^<]*)<')


def session() -> DemoSession:
    s = DemoSession(seed=7, agent=None)
    s.run_inline = True
    return s


def stated(s: DemoSession, slot: str, name: str) -> None:
    """An account through the text message door: not verified."""
    code = s.sms_start(slot, NUMBER[slot])["code"]
    s.sign_up(slot, "sms", name, 34, "woman", {"number": NUMBER[slot], "code": code})


def go_live(s: DemoSession, slot: str, name: str) -> str:
    lid = s.new_listing(slot)
    fields = {"first_name": name, "country": "Iceland", "city": "Akureyri", "age_band": "30-34", "kind": "other",
              "seeking": "a sea kayak partner", "offering": "a sea kayak partner"}
    s.submit(slot, {"intent_text": "Looking for someone to paddle the fjord with at weekends.", "exactness": 0.6,
                    "fields": [{"key": k, "value": v, "visibility": SHOWN} for k, v in fields.items()]}, lid)
    assert s.slots[slot].listing(lid).entry["accepted"], s.slots[slot].listing(lid).entry
    return lid


def state(s: DemoSession) -> dict:
    return json.loads(json.dumps(s.state()))


class OnThePhone(_Page, unittest.TestCase):
    def phone(self, st, then: str, answer=None):
        """Phone A with this state, then the steps in `then` (they may await); every request is recorded, and answered
        with `answer` when given."""
        return self.run_page(f"""
const calls = [], reply = {json.dumps(answer)};
fetch = (url, o) => {{ calls.push([url, o ? JSON.parse(o.body) : null]);
  return reply ? Promise.resolve({{ json: () => Promise.resolve(reply) }}) : new Promise(() => {{}}); }};
S = {json.dumps(st)};
(async () => {{
  {then}
  console.log(JSON.stringify({{ calls, after: phone("A"), out: typeof out === "undefined" ? null : out }}));
}})().catch(e => console.log(JSON.stringify({{ error: String(e && e.stack || e) }})));""")


class SignUp(OnThePhone):
    """Belong's own app opens an account with a code by text message, the code shown on screen as the demo's (no text
    message is sent), and the age and gender as the person gives them; or straight through the ID check. One coral
    button at each step, and the gender never coral."""

    def test_the_form_asks_a_number_first_and_shows_one_coral_send_code(self):
        out = self.phone(state(session()), 'local.A.signin = true; renderPhone("A"); var out = phone("A");')
        page = out["out"]
        self.assertIn("Create your account", page)
        self.assertNotIn("You say your age and gender yourself", page)  # no note above the form: nearly text-free
        self.assertIn('id="number-A" type="tel"', page)
        self.assertEqual(PRIMARY.findall(page), ["Send code"])
        self.assertIn("Get verified instead ($3)", page)  # the price is the admin panel's number, from the server
        self.assertNotIn('id="code-A"', page)  # no code to type before one is sent
        self.assertNotIn("btn", re.search(r'role="radiogroup"[^>]*>(.*?)</div>', page, re.S).group(1))

    def test_the_code_is_shown_as_the_demos_and_creates_an_unverified_account(self):
        s = session()
        door = s.sms_start("A", NUMBER["A"])
        answer = {**state(s), "door": door}
        out = self.phone(state(session()), f"""
local.A.signin = true; Object.assign(local.A.form, {{ name: "Ines", age: "34", gender: "woman", number: "{NUMBER['A']}" }});
renderPhone("A");
await sendCode("A");
var out = phone("A");
local.A.form.code = "{door['code']}";
await createAccount("A");""", answer)
        page = out["out"]
        self.assertEqual(door["note"], SMS_NOTE)
        self.assertIn(f'<p class="label" style="margin:0">{SMS_NOTE}</p>', page)
        self.assertIn(f'<span class="sms-code">{door["code"]}</span>', page)
        self.assertRegex(page, r'id="code-A" inputmode="numeric" autocomplete="one-time-code" maxlength="6"')
        self.assertEqual(PRIMARY.findall(page), ["Create account"])
        urls = [u for u, _ in out["calls"]]
        self.assertEqual(urls, ["/api/sms_start", "/api/sign_up"])
        self.assertEqual(out["calls"][0][1], {"slot": "A", "number": NUMBER["A"]})
        sent = out["calls"][1][1]
        self.assertEqual({k: sent[k] for k in ("door", "name", "gender", "proof")},
                         {"door": "sms", "name": "Ines", "gender": "woman",
                          "proof": {"number": NUMBER["A"], "code": door["code"]}})
        # What the page sends is what the server takes: an account, not verified.
        s.sign_up("A", sent["door"], sent["name"], sent["age"], sent["gender"], sent["proof"], sent["email"])
        self.assertEqual((s.slots["A"].person.verified, s.slots["A"].person.door), (False, "sms"))

    def test_no_code_is_asked_for_before_the_rest_is_filled_in(self):
        out = self.phone(state(session()), 'local.A.signin = true; Object.assign(local.A.form, { name: "Ines", age: "34" }); '
                                           'renderPhone("A"); await sendCode("A");')
        self.assertEqual(out["calls"], [])

    def test_or_straight_through_the_id_check_with_its_three_facts(self):
        out = self.phone(state(session()), """
local.A.signin = true; Object.assign(local.A.form, { name: "Ines", age: "34", gender: "woman" }); renderPhone("A");
signupWay("A", "verified"); var out = phone("A"); verify("A");""")
        page = out["out"]
        # Nearly text-free (the owner's choice): no note above the form and no "demo" reminder; the trust page says
        # what Belong receives and what is simulated.
        self.assertNotIn("We receive only three facts", page)
        self.assertNotIn("Simulated in this demo", page)
        self.assertEqual(PRIMARY.findall(page), ["Get verified for $3"])
        self.assertIn("Use a text message instead", page)
        self.assertNotIn('id="number-A"', page)
        self.assertEqual([(u, b["gender"]) for u, b in out["calls"]], [("/api/verify", "woman")])

    def test_the_phone_routes_on_having_an_account_verified_or_not(self):
        s = session()
        stated(s, "A", "Ines")
        out = self.phone(state(s), 'go("A", "belong"); var out = phone("A");')
        self.assertNotIn("Create your account", out["out"])
        self.assertIn('class="menu-btn"', out["out"])
        self.assertNotIn("p.verified", PAGE)  # "verified" was the old name for having an account
        self.assertIn("if (!p.account) return \"verify\";", PAGE)


class PlanScreen(OnThePhone):
    """The menu's Plan screen: their plan, today's use and verified or not, their own alone. One coral button
    (Subscribe, on Free), and the page says what is simulated."""

    def test_on_free_not_verified(self):
        s = session()
        stated(s, "A", "Ines")
        out = self.phone(state(s), 'go("A", "belong"); toggleMenu("A"); var out = phone("A"); menuGo("A", "plan");')
        menu = re.findall(r'role="menuitem"[^>]*>([^<]*)<', out["out"])
        self.assertEqual(menu, ["Profile", "Settings", "Badges", "Plan", "Receipts", "Log out"])  # Badges: SPEC §2
        page = out["after"]
        self.assertIn('aria-label="Home"', page)
        self.assertIn('<span class="badge ">Not verified</span>', page)
        self.assertEqual(PRIMARY.findall(page), ["Subscribe for $9 a month"])
        self.assertIn("Get verified for $3", page)
        self.assertIn("Your agents have used 0% of today's allowance.", page)
        self.assertNotIn("Simulated in this demo", page)  # disclosures live on the trust page, not the screen

    def test_on_monthly_verified_by_it(self):
        s = session()
        stated(s, "A", "Ines")
        s.subscribe("A")
        out = self.phone(state(s), 'menuGo("A", "plan"); var out = phone("A");')
        page = out["out"]
        self.assertIn('<span class="badge ">Verified</span>', page)
        self.assertEqual(PRIMARY.findall(page), [])
        self.assertIn("Go back to Free", page)
        self.assertNotIn("Get verified for", page)

    def test_its_buttons_reach_the_servers_actions(self):
        for action in ("get_verified", "subscribe", "end_plan", "sms_start", "sign_up", "verify"):
            self.assertIn(f'api("{action}"', PAGE)
            self.assertIn(action, server.ACTIONS)

    def test_settings_shows_the_plan_and_profile_says_where_the_facts_come_from(self):
        s = session()
        stated(s, "A", "Ines")
        out = self.phone(state(s), 'menuGo("A", "settings"); var out = [phone("A")]; menuGo("A", "me"); out.push(phone("A")); '
                                   'openView("A", "info"); out.push(phone("A"));')
        settings, me, info = out["out"]
        self.assertIn("See your plan", settings)
        self.assertIn("as you gave them when you signed up", me)
        self.assertNotIn("come from your ID check", me)
        self.assertIn("As you gave them when you signed up, so your agent never asks.", info)
        s.get_verified("A")
        out = self.phone(state(s), 'menuGo("A", "me"); var out = phone("A");')
        self.assertIn("Your age band and gender come from your ID check and can't be changed.", out["out"])


class Paused(OnThePhone):
    """Their agents paused for the day: every chat with an agent says why and points to the plan, its composer takes
    nothing (the server refuses anyway), and a Free notice offers the plans, never with the coral button."""

    def test_each_agent_chat_says_why_and_offers_the_plan(self):
        s = session()
        stated(s, "A", "Ines")
        lid = s.new_listing("A")
        st = s.slots["A"]
        with s.lock:
            s._charge(st, plans.daily_tokens(s.plan_numbers, "free"), st.main_chat)
        self.assertTrue(s.phone_state("A")["usage"]["paused"])
        self.assertEqual(st.main_chat[-1]["plan_notice"], "paused")
        out = self.phone(state(s), f"""
openView("A", "agent"); var out = [phone("A")];
local.A.current = "{lid}"; openView("A", "profile"); out.push(phone("A"));
openView("A", "info"); local.A.infoChatMin = false; renderPhone("A"); out.push(phone("A"));""")
        main, listing, info = out["out"]
        for page in (main, listing, info):
            self.assertIn("Your agents are paused until tomorrow.", page)
            self.assertIn('placeholder="Paused until tomorrow" disabled', page)
            self.assertRegex(page, r'<button class="btn" [^>]*disabled[^>]*>Send</button>')
            self.assertIn("openView('A','plan')", page)
        self.assertIn(plans.NOTICE[("free", "paused")].replace("'", "&#39;"), main)
        self.assertIn('<button class="btn secondary sm" onclick="openView(\'A\',\'plan\')">See plans</button>', main)

    def test_not_paused_nothing_changes(self):
        s = session()
        stated(s, "A", "Ines")
        out = self.phone(state(s), 'openView("A", "agent"); var out = phone("A");')
        self.assertNotIn("paused", out["out"].lower())


class Badges(OnThePhone):
    """The Warden's badge on every match the phone shows: a match card (close matches too), Found and the chat, and an
    opportunity card. Only its own two words, as a plain badge."""

    def test_the_badge_is_on_the_match_found_and_the_chat(self):
        s = session()
        s.verify("A", "Ines", 34, "woman")
        go_live(s, "A", "Ines")
        stated(s, "B", "Noor")
        go_live(s, "B", "Noor")
        s.run_matchmaker()
        intro = [i for l in s.phone_state("A")["listings"] for i in l["intros"]][0]
        self.assertEqual(intro["view"]["verified"], BADGE[False])
        out = self.phone(state(s), 'go("A", "belong"); var out = phone("A");')
        card = out["out"][out["out"].index('class="card sm intro"'):]
        self.assertIn('Noor</h3><span class="badge ">Not verified</span>', card)
        s.decide("A", intro["intro_id"], True)
        s.decide("B", intro["intro_id"], True)
        out = self.phone(state(s), f'go("A", "found"); var out = [phone("A")]; openView("A", "thread", {{ thread: "{intro["intro_id"]}" }}); out.push(phone("A"));')
        found, thread = out["out"]
        self.assertIn('Noor <span class="badge ">Not verified</span>', found)
        self.assertIn('Noor <span class="badge ">Not verified</span></div>', thread)
        theirs = self.phone(json.loads(json.dumps({**state(s), "phones": {"A": s.phone_state("B")}})),
                            'go("A", "found"); var out = phone("A");')
        self.assertIn('Ines <span class="badge ">Verified</span>', theirs["out"])

    def test_only_the_wardens_own_words(self):
        self.assertIn(f"const BADGE_WORDS = {json.dumps(list(BADGE.values()))};", PAGE)
        out = self.run_page('console.log(JSON.stringify([verifiedBadge({ verified: "Verified by me" }), '
                            'verifiedBadge({ verified: "<b>x</b>" }), verifiedBadge({}), verifiedBadge({ verified: "Verified" })]));')
        self.assertEqual(out, ["", "", "", '<span class="badge ">Verified</span>'])
        for page in (PAGE, CHAT):  # never coral, mint or the agent's colour
            self.assertIn("verifiedBadge(", page)
        for card in ("verifiedBadge(i.view)", "verifiedBadge(o.view)"):
            self.assertIn(card, PAGE)

    def test_the_gear_switch_is_off_by_default(self):
        s = session()
        stated(s, "A", "Ines")
        lid = go_live(s, "A", "Ines")
        out = self.phone(state(s), f'go("A", "belong"); toggleGear("A", "{lid}"); var out = phone("A");')
        self.assertIn(f"setPref('A','{lid}','verified_only',this.checked)", out["out"])
        self.assertRegex(out["out"], rf'data-switch="{lid}:verified_only" class="switch"  ')


class Presenter(unittest.TestCase):
    """Each account's tier (verified or not, its door, its plan, and whether a listing asks for verified people only)
    goes to the presenter's panel and the inspector alone, never to a phone."""

    def test_the_presenter_sees_it_and_the_phone_never_its_door(self):
        s = session()
        stated(s, "A", "Ines")
        go_live(s, "A", "Ines")
        inside = s.room_state()["inside"][0]
        self.assertEqual(inside["account"], {"verified": False, "door": "sms", "plan": "free", "verified_only": False})
        mine = s.phone_state("A")
        self.assertNotIn("door", mine)
        self.assertNotIn('"door"', json.dumps(mine))
        self.assertIn("accountRow(l.account)", PAGE)

    def test_the_doors_are_named_for_every_way_in(self):
        for page in (PAGE, INSPECTOR):
            names = re.search(r"const DOOR_NAMES = (\{[^}]*\});", page).group(1)
            self.assertEqual(set(re.findall(r"(\w+):", names)), set(DOORS) | {ID_CHECK})
        self.assertIn("<th>Account</th>", INSPECTOR)

    def test_the_batch_run_says_each_persons_door(self):
        from belong import sim
        from belong.matching.marketboard import Marketboard
        from belong.synth import generate
        p = next(x for x in generate(40, seed=7) if not x.person.verified)  # one who came in through a door
        entry = type("E", (), {"accepted": False, "problems": []})()
        row = sim._person_row(p, Marketboard(), entry)
        self.assertEqual((row["verified"], row["door"], row["verified_only"]), (p.person.verified, p.person.door, False))


def node(code: str):
    exe = shutil.which("node")
    if not exe:
        raise unittest.SkipTest("node isn't installed")
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(code)
    out = subprocess.run([exe, f.name], capture_output=True, text=True)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


class Connector(unittest.TestCase):
    """The connector mockup's two doors for an AI client: ChatGPT as the registered client it stands for, and "Other
    AI", which solves Belong's compute puzzle in the browser before it signs up."""

    def test_it_calls_only_the_connectors_actions(self):
        called = set(re.findall(r'api\("(\w+)"', CHAT))
        self.assertLessEqual({"sign_up", "door_challenge", "new_listing"}, called)
        self.assertLessEqual(called, server.CHAT_ACTIONS)
        self.assertNotIn('api("verify"', CHAT)  # an AI client's account is never the ID check's way in
        self.assertIn("sms_start", server.CHAT_ACTIONS)  # its test phone signs up as the app does

    def test_the_registered_client_is_the_published_one(self):
        self.assertIn(f'const DEMO_CLIENT = "{clients.DEMO_CLIENT}", DEMO_REDIRECT = "{clients.DEMO_REDIRECT}";', CHAT)
        self.assertIn('door: "known_client"', CHAT)
        self.assertIn('door: "proof_of_work"', CHAT)
        self.assertIn("Other AI", CHAT)

    def test_the_browser_solves_belongs_own_puzzle(self):
        """The page's solver, run in node (WebCrypto, as in the browser), answers a real challenge the server checks."""
        settings = {**plans.defaults(), "pow_bits": 12}
        pow_ = doors.ProofOfWork(b"k" * 32, settings)
        now = "2026-11-14T12:00:00Z"
        c = pow_.challenge(now)
        solver = re.search(r"(// How many zero bits.*?\n)// An unverified account", CHAT, re.S).group(1)
        counter = node(solver + f"solvePuzzle({json.dumps(c['challenge'])}, {c['bits']}).then(n => process.stdout.write(JSON.stringify(n)));")
        pow_.check(c["challenge"], counter, now)  # raises if it doesn't solve it
        with self.assertRaises(doors.DoorError):
            pow_.check(c["challenge"], counter, now)  # once only


class MailSignUp(unittest.TestCase):
    """The sign-up link's page: a code by text message (the demo shows it, labelled), or the ID check; no coral."""

    def test_both_ways_and_the_code_shown_as_the_demos(self):
        block = re.findall(r"<script>(.*?)</script>", MAIL, flags=re.S)[0]  # the page's pure helpers
        state = re.search(r"\nlet signupWay = .*?;\n", MAIL).group(0)
        form = MAIL[MAIL.index("function idcheckHtml() {"):MAIL.index("// What's typed on the sign-up page so far")]
        out = node(block + "\nlet idcheck = null, box = null;" + state + form + """
idcheck = "t"; const sms = idcheckHtml();
smsSent = { code: "123456", note: "%s" }; const sent = idcheckHtml();
signupWay = "verified"; const verified = idcheckHtml();
box = { prices: { verification_usd: 3 } }; const paid = idcheckHtml();
process.stdout.write(JSON.stringify([sms, sent, verified, paid]));""" % SMS_NOTE)
        sms, sent, verified, paid = out
        for page in out:
            self.assertIn('data-way="sms">Text message</button>', page)
            self.assertIn('data-way="verified">Get verified</button>', page)
            self.assertEqual(PRIMARY.findall(page), [])
        self.assertIn('id="id-number" type="tel"', sms)
        self.assertRegex(sms, r'type="submit" disabled>Create account')
        self.assertIn(SMS_NOTE, sent)
        self.assertIn('id="id-code" inputmode="numeric" autocomplete="one-time-code" maxlength="6"', sent)
        self.assertIn("Belong gets only that you're verified, your age band and your gender.", verified)
        self.assertNotIn("id-number", verified)
        # The ID check's fee, as on the phone (the session's own number, from the mailbox), simulated as it says.
        self.assertIn("Get verified for $3</button>", paid)
        self.assertIn("for $3. Belong gets only", paid)
        self.assertIn("Simulated: nothing is charged", paid)
        from belong import server
        s = DemoSession(seed=7, agent=None, people=30)
        s.plan_numbers["verification_fee_usd"] = 5
        self.assertEqual(server.mailbox(s, "ren@mail.example")["prices"], {"verification_usd": 5})
        self.assertIn('call("/api/mail/sms", { token: idcheck,', MAIL)


if __name__ == "__main__":
    unittest.main()
