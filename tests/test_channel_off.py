"""The message channel off (belong/switches.py, belong/channel.py; TRUST.md #136). Off is the default: unset, or
anything but BELONG_CHANNEL=on, leaves it off, and then none of its routes answers (404, as an unknown route), no phone,
page, website or trust page offers it or shows an address for it, an address typed at sign-up is refused, and nothing
is sent or read. It is never on for real accounts. The rest of the suite runs with it on (tests/__init__.py); each test
here turns it off itself, and checks the same surface with it on where that is the contrast. No network."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from belong import channel as M
from belong import server, switches
from belong.demo import DemoError, DemoSession
from belong.leaks import leak_report
from belong.schema import K_CROWD
from tests.helpers import born

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from build_site import build  # noqa: E402
WEB = ROOT / "belong" / "web"
ADDRESS = "odile@post.example"


def session(channel=False) -> DemoSession:
    s = DemoSession(seed=7, agent=None, people=60, matchmaker="rules", verify=True, channel=channel)
    s.run_inline = True
    return s


class TheSwitch(unittest.TestCase):
    def test_off_unless_exactly_on(self):
        self.assertFalse(switches.channel_on({}))
        for value in ("", "off", "1", "true", "yes", "enabled", "onn"):
            self.assertFalse(switches.channel_on({"BELONG_CHANNEL": value}), value)
        for value in ("on", "ON", " On \n"):
            self.assertTrue(switches.channel_on({"BELONG_CHANNEL": value}), value)
        text = "a<!--#channel-->B<!--#/channel--><!--#nochannel-->C<!--#/nochannel-->d /*#channel*/E/*#/channel*/f"
        self.assertEqual(switches.strip_channel(text, True), "aBd Ef")
        self.assertEqual(switches.strip_channel(text, False), "aCd f")
        # The two switches' markers are each their own: one never cuts the other's.
        both = "<!--#verify-->V<!--#/verify--><!--#channel-->C<!--#/channel-->"
        self.assertEqual(switches.strip_channel(both, False), "<!--#verify-->V<!--#/verify-->")
        self.assertEqual(switches.strip_verify(both, False), "<!--#channel-->C<!--#/channel-->")

    def test_a_session_defaults_to_off(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("BELONG_CHANNEL", None)
            self.assertFalse(DemoSession(seed=7, agent=None, people=30, matchmaker="rules").channel_on)
        with mock.patch.dict(os.environ, {"BELONG_CHANNEL": "on"}):
            self.assertTrue(DemoSession(seed=7, agent=None, people=30, matchmaker="rules").channel_on)
            # Never for real accounts, whatever the switch says.
            self.assertFalse(DemoSession(people=0, agent=None, real=True).channel_on)


class NothingWhileOff(unittest.TestCase):
    def test_nothing_is_sent_read_or_offered(self):
        s = session(channel=False)
        s.verify("A", "Odile", born(40), "woman")
        for step in (lambda: s.set_channel_address("A", ADDRESS), lambda: s.confirm_channel("A", "123456"),
                     lambda: s.set_channel_prefs("A", {"on": True, "updates": True})):
            with self.assertRaises(DemoError):
                step()
        with self.assertRaises(DemoError):  # an address typed at sign-up is refused, and nothing is opened
            s.verify("B", "Maud", born(31), "woman", "maud@post.example")
        self.assertIsNone(s.slots["B"].person)
        with self.assertRaises(M.ChannelError):
            s.channel.signup("0" * 32, "Eve", born(30), "woman")
        msg = {"from": "eve@post.example", "to": M.BELONG_ADDRESS, "subject": "", "body": "Sign me up",
               "auth": M.simulated_auth("eve@post.example", "pass")}
        self.assertEqual(s.channel.receive(msg), "ignored")
        s.channel._send("eve@post.example", "notice", "Hello", "Hello")
        s.channel.sync()
        self.assertEqual((s.channel.sent, s.channel.boxes, s.channel.pending), ([], {}, {}))
        self.assertNotIn("channel", s.phone_state("A"))
        self.assertNotIn("channel", s.blank_phone("C"))
        report = leak_report(s.board, [i.to_dict() for i in s.intros.values()], [], [], [], s.connections, K_CROWD,
                             15, details_lists=s.outputs["details_in_use"], channel=s.channel.audit_input())
        self.assertTrue(report["ok"], report["findings"])
        self.assertEqual(report["checked"]["channel_messages"], 0)

    def test_with_it_on_the_same_steps_reach_the_address(self):
        """The control: the same steps work with the switch on."""
        s = session(channel=True)
        s.verify("A", "Odile", born(40), "woman")
        s.set_channel_address("A", ADDRESS)
        self.assertIn("channel", s.phone_state("A"))
        self.assertTrue(s.channel.sent)


class Routes(unittest.TestCase):
    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.env = mock.patch.dict(os.environ, {"BELONG_PASSWORD": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    ROUTES = [("/api/channel?address=" + ADDRESS, None), ("/api/channel?phone=A", None),
              ("/api/channel/send", {"from": ADDRESS, "to": M.BELONG_ADDRESS, "body": "hi", "auth": "pass"}),
              ("/api/channel/signup", {"token": "x"}), ("/api/channel/sms", {"token": "x", "number": "+15550100"}),
              ("/api/channel_address", {"slot": "A", "address": ADDRESS}),
              ("/api/channel_confirm", {"slot": "A", "code": "123456"}),
              ("/api/channel_settings", {"slot": "A", "settings": {"on": True}}), ("/demo/channel", None)]

    def test_routes_off_and_on(self):
        with mock.patch.object(server.SESSION, "channel_on", False):
            for path, body in self.ROUTES:
                self.assertEqual(self.call(path, body)[0], 404, path)
            page = self.call("/demo")[1]
            for words in ("channelSettings", "Address for messages", "/demo/channel", "Use Belong by message"):
                self.assertNotIn(words, page)
            self.assertNotRegex(page, r"(<!--|/\*)#/?(no)?channel")
            trust = self.call("/demo/trust")[1]
            self.assertNotIn("confirmed channel address", trust)
            self.assertNotRegex(trust, r"(<!--|/\*)#/?(no)?channel")
            state = json.loads(self.call("/api/state?phone=A")[1])
            self.assertNotIn("channel", state["phones"]["A"])
        with mock.patch.object(server.SESSION, "channel_on", True):
            self.assertEqual(self.call("/demo/channel")[0], 200)
            self.assertNotEqual(self.call("/api/channel?address=" + ADDRESS)[0], 404)
            self.assertIn("channelSettings", self.call("/demo")[1])
            self.assertIn("confirmed channel address", self.call("/demo/trust")[1])


class OnThePages(unittest.TestCase):
    def test_the_phone_offers_nothing_while_off(self):
        page = (WEB / "demo.html").read_text()
        off = switches.strip_channel(page, False)
        for words in ("channelSettings", "Address for messages", "Use Belong by message", "/demo/channel",
                      '"channel_address"', "channel_confirm", "channel_settings"):
            self.assertNotIn(words, off)
            self.assertIn(words, switches.strip_channel(page, True))
        # And on a page read without the server's cut, the phone shows it only when its state carries "channel".
        self.assertIn('const channelOn = p => !!p && "channel" in p;', page)
        self.assertIn("${channelOn(p) ? `<p class=\"eyebrow group-title\">Messages</p>", page)

    def test_the_pages_and_the_website_say_nothing_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            build(Path(d), verify=False)
            pages = {p.relative_to(d).as_posix(): p.read_text() for p in Path(d).rglob("*")
                     if p.suffix in (".html", ".md", ".txt")}
        for name, text in pages.items():
            for words in ("send an email", "Belong through Email", "s-mail", "Belong by email", "Email or SMS"):
                self.assertNotIn(words, text, (name, words))
        self.assertIn("Two ways to use Belong", pages["index.html"])
        self.assertIn("account.html", pages)  # the account page is the website's now, read with the rest above
        for name in ("trust.html", "demo.html", "authorize.html", "app.html"):
            text = switches.strip_channel((WEB / name).read_text(), False)
            self.assertNotRegex(text, r"(?i)belong by email|mailbox", name)


class Genders(unittest.TestCase):
    """Not the channel, but in the same change: genders show as Female, Male and Other everywhere it renders them."""

    def test_a_channel_message_shows_genders_as_labels(self):
        self.assertEqual(M._value(["man"], "wants_gender"), "Male")
        self.assertEqual(M._value(["woman", "man", "nonbinary"], "wants_gender"), "Anyone")
        self.assertEqual(M._value("nonbinary", "gender"), "Other")
        self.assertEqual(M._value("Valencia", "city"), "Valencia")


if __name__ == "__main__":
    unittest.main()
