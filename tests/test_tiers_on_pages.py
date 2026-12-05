"""Accounts, verification and plans on the pages (SPEC §2, §5): the Warden's badge on matches (what a phone is sent, and
the match card's words), a listing's verified people only off by default, the connector demo, a real client of
Belong's sign-in page, the mail page's sign-up link, and each account's tier never on a phone. The retired demo
phone's sign-up, plan screen and paused chats went with it; the web app's are in tests/test_webapp_page.py,
tests/test_webapp_phone.py and tests/test_site_pages.py."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from belong.demo import SMS_NOTE, DemoSession
from belong.schema import BADGE, SHOWN
from tests.helpers import born

WEB = Path(__file__).resolve().parent.parent / "belong" / "web"
CONNECTOR = (WEB / "connector.html").read_text()
CARD = (WEB / "match-card.html").read_text()
CHANNEL_PAGE = (WEB / "channel.html").read_text()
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
    s.sign_up(slot, "sms", name, born(34), "woman", {"number": NUMBER[slot], "code": code})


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


class TheWardensBadge(unittest.TestCase):
    """The Warden's badge on every match a phone is sent (an introduction, a Found entry), in its own two words only
    (schema.BADGE), and the match card's (match-card.html) shows only those words; a listing's "Verified people only"
    starts off. The web app, which shows no Verified mark while the ID check is off (the default), is checked in
    tests/test_webapp_phone.py (SwitchesOffOnTheWebApp)."""

    def test_the_badge_is_on_the_match_found_and_the_chat(self):
        s = session()
        s.verify("A", "Ines", born(34), "woman")
        go_live(s, "A", "Ines")
        stated(s, "B", "Noor")
        go_live(s, "B", "Noor")
        s.run_matchmaker()
        intro = [i for l in s.phone_state("A")["listings"] for i in l["intros"]][0]
        self.assertEqual(intro["view"]["verified"], BADGE[False])
        s.decide("A", intro["intro_id"], True)
        s.decide("B", intro["intro_id"], True)
        mine = next(i for l in s.phone_state("A")["listings"] for i in l["intros"] if i["intro_id"] == intro["intro_id"])
        self.assertEqual(mine["view"]["verified"], BADGE[False])  # Noor isn't verified
        theirs = next(i for l in s.phone_state("B")["listings"] for i in l["intros"]
                      if i["intro_id"] == intro["intro_id"])
        self.assertEqual(theirs["view"]["verified"], BADGE[True])  # Ines is
        self.assertIn(json.dumps(BADGE[True]), json.dumps(s.phone_state("B")))
        self.assertNotIn("door", json.dumps(s.phone_state("B")))

    def test_only_the_wardens_own_words(self):
        self.assertIn(f"const BADGE_WORDS = {json.dumps(list(BADGE.values()))};", CARD)  # the match card's
        # Verified or Not verified, only as the Warden says it (the card shows either word it is sent, nothing else).
        self.assertIn('if (BADGE_WORDS.includes(m.verified)) who.append(el("span", "caption tertiary", m.verified));', CARD)

    def test_the_gear_switch_is_off_by_default(self):
        s = session()
        stated(s, "A", "Ines")
        lid = go_live(s, "A", "Ines")
        mine = next(l for l in s.phone_state("A")["listings"] if l["id"] == lid)
        self.assertFalse(mine["prefs"].get("verified_only"))
        self.assertFalse(s.board.listing(lid).verified_only)


class Presenter(unittest.TestCase):
    """Each account's tier (verified or not, its door, its plan, and whether a listing asks for verified people only)
    goes to the session's whole view (room_state) and a simulation's run alone, never to a phone."""

    def test_the_presenter_sees_it_and_the_phone_never_its_door(self):
        s = session()
        stated(s, "A", "Ines")
        go_live(s, "A", "Ines")
        inside = s.room_state()["inside"][0]
        self.assertEqual(inside["account"], {"verified": False, "door": "sms", "plan": "free", "verified_only": False})
        mine = s.phone_state("A")
        self.assertNotIn("door", mine)
        self.assertNotIn('"door"', json.dumps(mine))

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
    """The connector demo: a real client of Belong's own sign-in page (registration, PKCE, the code swapped at
    /oauth/token, /mcp with its bearer token), so every account opens the same way as from any AI; it calls no phone
    action and holds no door of its own."""

    def test_it_uses_only_the_real_connection(self):
        self.assertEqual(re.findall(r'api\("(\w+)"', CONNECTOR), [])  # no phone action
        for path in ('"/oauth/register"', '"/oauth/authorize?"', '"/oauth/token"', '"/oauth/revoke"', '"/mcp"',
                     '"/api/connector/think"', '"/api/connector/phone"'):
            self.assertIn(path, CONNECTOR)
        self.assertIn('code_challenge_method: "S256"', CONNECTOR)
        for gone in ('door: "known_client"', 'door: "proof_of_work"', "DEMO_CLIENT", "client_sign_in",
                     "door_challenge", "/api/chat/", "sign_up", "sms_start"):
            self.assertNotIn(gone, CONNECTOR)


class ChannelSignUp(unittest.TestCase):
    """The sign-up link's page: a code by text message (the demo shows it, labeled), or the ID check; no coral."""

    def test_both_ways_and_the_code_shown_as_the_demos(self):
        block = re.findall(r"<script>(.*?)</script>", CHANNEL_PAGE, flags=re.S)[0]  # the page's pure helpers
        state = re.search(r"\nlet signupWay = .*?;\n", CHANNEL_PAGE).group(0)
        form = CHANNEL_PAGE[CHANNEL_PAGE.index("function idcheckHtml() {"):CHANNEL_PAGE.index("// What's typed on the sign-up page so far")]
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
        self.assertIn("Belong gets only that you're verified, your birthday and your gender.", verified)
        self.assertNotIn("id-number", verified)
        # The ID check's fee, as on the phone (the session's own number, from the inbox), simulated as it says.
        self.assertIn("Get verified for $3</button>", paid)
        self.assertIn("for $3. Belong gets only", paid)
        self.assertIn("Simulated: nothing is charged", paid)
        from belong import server
        s = DemoSession(seed=7, agent=None, people=30)
        s.plan_numbers["verification_fee_usd"] = 5
        self.assertEqual(server.inbox(s, "ren@post.example")["prices"], {"verification_usd": 5})
        self.assertIn('call("/api/channel/sms", { token: idcheck,', CHANNEL_PAGE)


if __name__ == "__main__":
    unittest.main()
