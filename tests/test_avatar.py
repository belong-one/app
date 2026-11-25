"""The profile icon's style (SPEC §3, Settings; TRUST.md #138): one of a fixed few (schema.AVATAR_STYLES), chosen by the
person, kept with their account's settings in the store (so it survives signing out and a restart), and shown only on
their own phone and pages: never to anyone else, never to an agent, the Matchmaker or a connected AI's tools. Setting it
never changes the account's switches, and a settings save never drops it. No network."""
from __future__ import annotations

import json
import secrets
import tempfile
import unittest
from pathlib import Path

from belong import accounts, leaks, main_agent
from belong import warden as warden_module
from belong.accounts import AccountStore
from belong.demo import DemoError, DemoSession, SETTINGS
from belong.schema import AVATAR_STYLES
from belong.server import ACTIONS, APP_PHONE_ACTIONS
from tests.helpers import born
from tests.mcp_helpers import Client, new_session
from tests.test_account_site import Site
from tests.test_store import session_over, sign_up_sms


def two() -> DemoSession:
    s = DemoSession(seed=7, agent=None)
    s.run_inline = True
    s.verify("A", "Rae", born(36), "woman")
    s.verify("B", "Teo", born(41), "man")
    return s


class TheStyle(unittest.TestCase):
    def test_a_fixed_few_the_first_the_default_and_the_pages_copies_agree(self):
        self.assertEqual(AVATAR_STYLES, ("coral", "mint", "ink", "cream", "split", "rings", "ember", "peach", "forest", "seafoam", "sand", "slate", "dusk", "stripes", "azure"))
        self.assertEqual(leaks._A26_AVATARS, AVATAR_STYLES)  # the audit's own copy
        app = (Path(__file__).resolve().parent.parent / "belong" / "web" / "app.js").read_text()
        self.assertIn('const AVATARS = [["coral", "Coral"], ["mint", "Mint"], ["ink", "Ink"], ["cream", "Cream"], '
                      '["split", "Coral and mint"], ["rings", "Coral rings"], ["ember", "Ember"], ["peach", "Peach"], '
                      '["forest", "Forest"], ["seafoam", "Seafoam"], ["sand", "Sand"], ["slate", "Slate"], '
                      '["dusk", "Coral and ink"], ["stripes", "Mint stripes"], ["azure", "Azure"]];', app)
        self.assertEqual(two().phone_state("A")["avatar"], "coral")

    def test_only_a_style_of_the_list_is_kept_and_anything_else_stores_nothing(self):
        s = two()
        self.assertIn("set_avatar", APP_PHONE_ACTIONS)
        ACTIONS["set_avatar"](s, {"slot": "A", "style": "rings"})
        self.assertEqual(s.phone_state("A")["avatar"], "rings")
        for bad in ("periwinkle", "Coral", "", None, 3, ["mint"], {"style": "mint"}, "mint ", "rings;"):
            with self.assertRaises(DemoError):
                ACTIONS["set_avatar"](s, {"slot": "A", "style": bad})
            self.assertEqual(s.phone_state("A")["avatar"], "rings", bad)
        with self.assertRaises(DemoError):  # no account, nothing to keep it on
            DemoSession(seed=7, agent=None).set_avatar("A", "mint")

    def test_settings_keep_the_style_and_the_style_keeps_the_settings(self):
        s = two()
        s.set_settings("A", {"always_close": True})
        before = dict(s.slots["A"].settings)
        s.set_avatar("A", "split")
        self.assertEqual(s.slots["A"].settings, before)
        self.assertEqual(set(s.phone_state("A")["settings"]), set(SETTINGS))  # never one of the switches
        s.set_settings("A", {"always_close": False})
        self.assertEqual(s.phone_state("A")["avatar"], "split")
        ACTIONS["settings"](s, {"slot": "A", "settings": {"always_close": True, "avatar": "mint"}})
        self.assertEqual(s.phone_state("A")["avatar"], "split")  # the switches' save never sets it either
        self.assertNotIn("avatar", s.slots["A"].settings)


class ItIsKept(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "kept" / "belong.db"
        self.key = secrets.token_bytes(32)

    def tearDown(self):
        self.tmp.cleanup()

    def test_it_survives_a_restart_with_the_switches_as_they_were(self):
        s = session_over(AccountStore(self.path), self.key)
        slot, aid = sign_up_sms(s)
        token = s.store.new_session(aid, s._real_now())
        s.set_settings(slot, {"always_close": True})
        s.set_avatar(slot, "ink")
        s.persist_accounts()
        self.assertEqual(s.store.get(aid)["settings"]["avatar"], "ink")
        s.store.close()
        again = session_over(AccountStore(self.path), self.key)  # the restart
        found = accounts.resolve_phone(again, again.store, {"belong_a_A": token}, "A", again._real_now(), False, 30, 180)
        self.assertEqual(again.phone_state(found.slot)["avatar"], "ink")
        self.assertTrue(again.slots[found.slot].settings["always_close"])
        again.store.close()

    def test_a_refused_style_leaves_the_kept_one_in_the_store(self):
        s = session_over(AccountStore(self.path), self.key)
        slot, aid = sign_up_sms(s)
        s.set_avatar(slot, "cream")
        s.persist_accounts()
        for bad in ("periwinkle", "Mint", None, 7):
            with self.assertRaises(DemoError):
                ACTIONS["set_avatar"](s, {"slot": slot, "style": bad})
            s.persist_accounts()
            self.assertEqual(s.store.get(aid)["settings"].get("avatar"), "cream", bad)
        s.store.close()

    def test_the_store_keeps_only_a_style_of_the_list(self):
        store = AccountStore(":memory:")
        facts = {"first_name": "Odile", "age_band": "30-34", "gender": "woman", "door": "sms", "verified": False,
                 "plan": "free", "front": "app"}
        for given, kept in (("cream", "cream"), ("coral", None), ("teal", None), (7, None), (None, None)):
            aid = store.create({**facts, "settings": {"avatar": given, "always_close": True}}, "2026-11-15T10:00:00Z")
            settings = store.get(aid)["settings"]
            self.assertEqual(settings.get("avatar"), kept, given)
            self.assertTrue(settings["always_close"])
        store.close()


class TheWebAppsRoute(Site):
    """POST /me/do/set_avatar as the web app sends it: the account's own slot from the sign-in, never the body's; a
    style off the list answered 400 with nothing changed; the reply through the Warden's exit check for the app view."""

    def me(self, email, name):
        b, status, out = self.sign_up(email=email, name=name)
        self.assertEqual(status, 200, out)
        return self.page(b.jar)

    def account(self, name):
        slot = next(s for s, st in self.app.slots.items() if st.person is not None and st.name == name)
        return slot, self.app.account_of[slot]

    def test_kept_on_the_signed_in_account_alone(self):
        ada, bea = self.me("ada@example.org", "Ada"), self.me("bea@example.org", "Bea")
        (a_slot, a_id), (b_slot, b_id) = self.account("Ada"), self.account("Bea")
        status, out = ada.post("/me/do/set_avatar", {"style": "mint"})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["phone"]["avatar"], "mint")
        self.assertEqual(self.store.get(a_id)["settings"].get("avatar"), "mint")
        for body in ({"style": "periwinkle"}, {"style": None}, {"style": "rings;"}):
            status, out = ada.post("/me/do/set_avatar", body)
            self.assertEqual(status, 400, (body, out))
        self.assertEqual(ada.get("/me/phone")[1]["phone"]["avatar"], "mint")
        self.assertEqual(self.store.get(a_id)["settings"].get("avatar"), "mint")
        status, out = ada.post("/me/do/set_avatar", {"style": "rings", "slot": b_slot})  # a body slot is never used
        self.assertEqual(status, 200, out)
        self.assertEqual(out["phone"]["avatar"], "rings")
        self.assertEqual(bea.get("/me/phone")[1]["phone"]["avatar"], "coral")
        self.assertIsNone(self.store.get(b_id)["settings"].get("avatar"))
        self.assertEqual(self.store.get(a_id)["settings"].get("avatar"), "rings")


class OnlyTheirOwn(unittest.TestCase):
    def test_no_other_phone_and_no_board_carries_it(self):
        s = two()
        s.set_avatar("A", "rings")
        self.assertEqual(s.phone_state("B")["avatar"], "coral")
        self.assertNotIn('"rings"', json.dumps(s.phone_state("B")))
        board = json.dumps([[f.value for f in l.fields] for l in s.board.listings(include_withdrawn=True)], default=str)
        self.assertNotIn("rings", board)

    def test_no_agent_and_no_connected_ai_is_given_it(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        with s.lock:
            ACTIONS["set_avatar"](s, {"slot": a.slot, "style": "rings"})
            phone = s.phone_state(a.slot)
        self.assertEqual(phone["avatar"], "rings")
        self.assertNotIn("rings", main_agent.context(phone))
        for tool in ("account", "settings", "listings", "receipts"):
            reply = json.dumps(a.data(tool))
            self.assertNotIn("avatar", reply, tool)
            self.assertNotIn('"rings"', reply, tool)


class TheWardenAndTheAudit(unittest.TestCase):
    def test_a_style_off_the_list_is_refused_and_found(self):
        view = {"slot": "s1", "avatar": "periwinkle"}
        owner = lambda slot: "acct"
        self.assertIn("a profile icon that isn't one of its styles",
                      warden_module.app_view_problems(view, "s1", "acct", owner))
        self.assertEqual(warden_module.app_view_problems({**view, "avatar": "mint"}, "s1", "acct", owner), [])
        received = [{"person": "p", "app": True, "reply": view, "account": "acct", "account_of_slot": "acct",
                     "where": "web app"}]
        found = leaks._received_problems({}, received, {})
        self.assertTrue(any("profile icon" in f for f in found), found)
        received[0]["reply"] = {**view, "avatar": "mint"}
        self.assertEqual(leaks._received_problems({}, received, {}), [])


if __name__ == "__main__":
    unittest.main()
