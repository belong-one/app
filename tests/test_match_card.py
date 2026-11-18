"""Match cards inside the person's own AI (MCP Apps; SPEC §6.4; TRUST.md #119): matches, match and answer link to one
fixed card; hosts without the extension still get the whole reply as text; the card is one same text for everyone that
loads and connects nothing and holds nothing of the reader (Warden.exit_ai_card; leaks A20f); its own tool
(match_card_refresh) is marked for the card alone, is scope-checked, Warden-checked and capped, and returns only the
person's own matches. The card's script runs with node on a small stand-in for a host. No network."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from belong import connected, mcp
from belong import warden as warden_module
from tests.mcp_helpers import Client, field, listing_args, new_session

WEB = Path(__file__).resolve().parent.parent / "belong" / "web"
URI = "ui://belong/match-card"


def kiln(near: str):
    fields = [field("city", "Porto"), field("country", "Portugal"), field("seeking", "a kiln share"),
              field("offering", "a kiln share"), field("neighborhood", near, visibility="hidden")]
    return {"person_message": "I'd like to share a kiln for weekend firings.",
            "listing": listing_args("Sharing a kiln for weekend firings.", fields=fields)}


def a20(s) -> list:
    return [f for f in s._leak_report()["findings"] if f["audit"] == "A20"]


class Cards(unittest.TestCase):
    """Two accounts whose AIs (known, so no puzzle) list the same thing and have a match each."""

    @classmethod
    def setUpClass(cls):
        cls.s = s = new_session(people=60)
        cls.a, cls.b = Client(s, "Odile", known=True), Client(s, "Pia", known=True)
        cls.la = cls.a.data("save_listing", kiln("Ribeira"))["listing"]["listing_id"]
        cls.lb = cls.b.data("save_listing", kiln("Bonfim"))["listing"]["listing_id"]
        cls.a.data("start_matching", {"listing_id": cls.la})
        cls.b.data("start_matching", {"listing_id": cls.lb})
        with s.lock:
            s.run_matchmaker()
        cls.ma = next(m["match_id"] for m in cls.a.data("matches")["matches"] if m["listing_id"] == cls.la)
        cls.mb = next(m["match_id"] for m in cls.b.data("matches")["matches"] if m["listing_id"] == cls.lb)

    def read(self, who, era="legacy"):
        headers = {"Mcp-Name": URI} if era == "modern" else None
        return who.raw("resources/read", {"uri": URI}, era=era, headers=headers)

    def test_matches_match_and_answer_link_the_card_and_its_own_tool_is_marked_for_the_card(self):
        tools = {t["name"]: t for t in self.a.raw("tools/list")[2]["result"]["tools"]}
        for name in ("matches", "match", "answer"):
            self.assertEqual(tools[name]["_meta"]["ui"]["resourceUri"], URI)
        self.assertEqual(tools["answer"]["_meta"]["ui"]["visibility"], ["model", "app"])
        self.assertEqual(tools["match_card_refresh"]["_meta"]["ui"]["visibility"], ["app"])  # the host hides it
        self.assertTrue(tools["match_card_refresh"]["annotations"]["readOnlyHint"])
        for era in ("legacy", "modern"):
            caps = self.a.raw("initialize" if era == "legacy" else "server/discover",
                              {"protocolVersion": "2025-11-25"} if era == "legacy" else {}, era=era)[2]
            self.assertIn("resources", caps["result"]["capabilities"])
            self.assertIn(mcp.UI_EXTENSION, caps["result"]["capabilities"]["extensions"])

    def test_hosts_without_the_extension_get_the_whole_reply_as_text(self):
        out = self.a.call("matches")
        self.assertEqual(out["content"][0]["text"], warden_module.AI_DATA_NOTICE)
        self.assertEqual(json.loads(out["content"][1]["text"]), out["structuredContent"])
        self.assertTrue(out["structuredContent"]["matches"])

    def test_the_card_is_one_fixed_text_that_loads_and_connects_nothing(self):
        listed = self.a.raw("resources/list")[2]["result"]["resources"]
        self.assertEqual([r["uri"] for r in listed], [URI])
        self.assertEqual(self.a.raw("resources/templates/list")[2]["result"], {"resourceTemplates": []})
        status, _, reply = self.read(self.a, "modern")
        self.assertEqual(status, 200, reply)
        content = reply["result"]["contents"][0]
        self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
        self.assertEqual(content["_meta"], {"ui": {"prefersBorder": True}})  # no csp: the host's default, no network
        text = content["text"]
        self.assertEqual(self.read(self.b)[2]["result"]["contents"][0]["text"], text)  # the same for everyone
        self.assertTrue(text.startswith("<!doctype html>"))
        self.assertLess(text.index(warden_module.AI_CARD_CSP), text.index("<script"))
        self.assertIn("--accent-default", text)  # the design tokens are written in
        self.assertNotIn("@font-face", text)
        self.assertEqual(warden_module.ai_card_problems(reply["result"], {}), [])
        for word in ("Odile", "Pia", "Ribeira", "Bonfim", "kiln"):
            self.assertNotIn(word, text)
        self.assertEqual(a20(self.s), [])

    def test_reading_the_card_needs_a_token_and_only_the_card_is_there(self):
        status, headers, _ = self.a.raw("resources/read", {"uri": URI}, token=False)
        self.assertEqual(status, 401)
        self.assertTrue(any(k == "WWW-Authenticate" for k, _ in headers))
        _, _, reply = self.a.raw("resources/read", {"uri": "ui://belong/other"})
        self.assertEqual(reply["error"]["code"], mcp.RESOURCE_NOT_FOUND)
        _, _, reply = self.a.raw("resources/read", {"uri": URI}, era="modern", headers={"Mcp-Name": "ui://x"})
        self.assertEqual(reply["error"]["code"], mcp.HEADER_MISMATCH)

    def test_refresh_gives_only_the_persons_own_matches_as_the_phone_shows_them(self):
        got = self.a.data("match_card_refresh", {"match_ids": [self.ma, self.mb, "nope"]})["matches"]
        self.assertEqual([m["match_id"] for m in got], [self.ma])  # another account's and a made-up id read alike
        self.assertEqual(got, [m for m in self.a.data("matches")["matches"] if m["match_id"] == self.ma])
        self.assertNotIn("Bonfim", json.dumps(got))
        self.assertTrue(self.a.call("match_card_refresh", {"match_ids": []})["isError"])
        self.assertTrue(self.a.call("match_card_refresh", {"match_ids": ["x"] * 11})["isError"])
        self.assertEqual(a20(self.s), [])

    def test_refresh_needs_matches_read_and_has_its_own_cap(self):
        narrow = Client(self.s, "Quin", known=True, scope="listings:read")
        status, headers, _ = narrow.raw("tools/call", {"name": "match_card_refresh",
                                                        "arguments": {"match_ids": ["x"]}})
        self.assertEqual(status, 403)
        self.assertIn("insufficient_scope", dict(headers)["WWW-Authenticate"])
        c = Client(self.s, "Rhea", known=True)
        outs = [c.call("match_card_refresh", {"match_ids": ["x"]}) for _ in range(21)]
        self.assertFalse(any(o.get("isError") for o in outs[:20]))
        self.assertEqual(c.text(outs[20]), connected.TOO_MANY)

    def test_the_warden_holds_back_a_changed_card(self):
        honest = connected.card_text()
        base = {"uri": URI, "mimeType": "text/html;profile=mcp-app", "_meta": {"ui": {"prefersBorder": True}}}
        view = {"name": "Odile", "listings": [{"draft": {"fields": [{"value": "Ribeira-Alta"}]}}]}
        self.assertEqual(warden_module.ai_card_problems({"contents": [{**base, "text": honest}]}, view), [])
        for changed in (honest.replace("<main", "<p>Ribeira-Alta</p><main", 1),
                        honest.replace("<script>", "<script>fetch('/x');", 1),
                        honest.replace("textContent = text", "innerHTML = text", 1),
                        honest.replace(warden_module.AI_CARD_CSP, "default-src *", 1)):
            self.assertNotEqual(changed, honest)
            self.assertTrue(warden_module.ai_card_problems({"contents": [{**base, "text": changed}]}, view))
        self.assertTrue(warden_module.ai_card_problems({"contents": [{**base, "text": honest, "_meta": {
            "ui": {"prefersBorder": True, "csp": {"connectDomains": ["https://evil.example"]}}}}]}, view))

    def test_a20_catches_a_card_with_data_without_the_wardens_check(self):
        s = new_session(people=30)
        a = Client(s, "Odile", known=True)
        a.data("save_listing", kiln("Ribeira-Alta"))
        honest = connected.card_text()
        with mock.patch.object(warden_module, "ai_card_problems", lambda *x: []), \
                mock.patch.object(connected, "card_text", lambda: honest.replace("<main", "<p>Ribeira-Alta</p><main")):
            status, _, reply = a.raw("resources/read", {"uri": URI})
        self.assertIn("result", reply)
        found = a20(s)
        self.assertTrue(any("A20f" in f["detail"] or "A20f" in json.dumps(f) for f in found), found)


class CardScript(unittest.TestCase):
    """The card's own script on a small stand-in for an MCP Apps host (node)."""

    def run_card(self, body: str) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        script = re.search(r"<script>(.*?)</script>", connected.card_text(), flags=re.S).group(1)
        prelude = r"""
const posted = [], listeners = {}, docListeners = {}, timers = [];
function mk(tag) { return { tag, className: "", textContent: "", children: [], attrs: {}, on: {}, disabled: false,
  append(...c) { this.children.push(...c); }, replaceChildren(...c) { this.children = c; },
  setAttribute(k, v) { this.attrs[k] = v; }, addEventListener(t, f) { this.on[t] = f; } }; }
const root = mk("main");
const parent = { postMessage(m) { posted.push(JSON.parse(JSON.stringify(m))); } };
globalThis.window = { parent, addEventListener(t, f) { listeners[t] = f; } };
globalThis.document = { createElement: mk, getElementById: () => root, visibilityState: "visible",
  documentElement: { scrollWidth: 320, scrollHeight: 240, dataset: {} }, addEventListener(t, f) { docListeners[t] = f; } };
globalThis.setTimeout = (f, ms) => { timers.push({ f, ms }); return timers.length; };
globalThis.clearTimeout = () => {};
const host = m => listeners.message({ source: parent, data: m });
const texts = e => [e.textContent, ...(e.children || []).flatMap(texts)].filter(Boolean);
const find = (e, ok) => ok(e) ? e : (e.children || []).map(c => find(c, ok)).find(Boolean);
const tick = () => new Promise(r => setImmediate(r));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(prelude + script + "\n(async () => {\n" + body + "\n})();\n")
        out = subprocess.run([node, f.name], capture_output=True, text=True)
        Path(f.name).unlink()
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_it_draws_a_match_answers_through_the_host_and_refreshes_while_on_screen(self):
        got = self.run_card(r"""
const init = posted.find(m => m.method === "ui/initialize");
host({ jsonrpc: "2.0", id: init.id, result: { hostContext: { theme: "dark" } } });
await tick();
listeners.message({ source: {}, data: { jsonrpc: "2.0", method: "ui/notifications/tool-result",
  params: { structuredContent: { matches: [{ match_id: "x9", state: "pending" }] } } } });
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: { matches: [
  { match_id: "i1", state: "pending", close: true, verified: "Verified", reason: "You both want the same thing.",
    other_shown: { first_name: "Pia", city: "Porto", "me:wheel": { values: ["kick"] }, "them:glaze": { values: ["ash", "salt"] } } }] } } });
const drawn = texts(root);
const yes = find(root, e => e.tag === "button" && e.textContent === "Yes");
yes.on.click();
const call = posted.filter(m => m.method === "tools/call").pop();
host({ jsonrpc: "2.0", id: call.id, result: { structuredContent: { answered: true, match:
  { match_id: "i1", state: "waiting", other_shown: { first_name: "Pia" } } } } });
await tick();
const after = texts(root);
const waits = timers.map(t => t.ms);
timers[timers.length - 1].f();
const refresh = posted.filter(m => m.method === "tools/call").pop();
console.log(JSON.stringify({ initialized: posted.some(m => m.method === "ui/notifications/initialized"),
  theme: document.documentElement.dataset.theme, drawn, call: call.params, after, waits, refresh: refresh.params,
  sized: posted.some(m => m.method === "ui/notifications/size-changed") }));
""")
        self.assertTrue(got["initialized"])
        self.assertEqual(got["theme"], "dark")
        self.assertNotIn("x9", json.dumps(got["drawn"]))  # a message from anything but the host is ignored
        for text in ("Pia", "Porto", "Wheel: kick", "Glaze: ash or salt", "What they'd like", "Close match",
                     "Verified", "You both want the same thing.", "Yes", "No"):
            self.assertIn(text, got["drawn"])
        self.assertEqual(got["call"], {"name": "answer", "arguments": {"match_id": "i1", "answer": "yes"}})
        self.assertIn("You said yes", got["after"])
        self.assertNotIn("Yes", got["after"])
        self.assertEqual(got["waits"][0], 60000)
        self.assertEqual(got["refresh"], {"name": "match_card_refresh", "arguments": {"match_ids": ["i1"]}})
        self.assertTrue(got["sized"])

    def test_a_result_with_no_matches_draws_one_line_and_sizes_itself(self):
        got = self.run_card(r"""
const init = posted.find(m => m.method === "ui/initialize");
host({ jsonrpc: "2.0", id: init.id, result: {} });
await tick();
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: { matches: [] } } });
const empty = texts(root);
const sizes = posted.filter(m => m.method === "ui/notifications/size-changed").map(m => m.params);
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: { matches: [
  { match_id: "i3", state: "pending", other_shown: { first_name: "Pia" } }] } } });
console.log(JSON.stringify({ empty, sizes, line: root.children[0].tag, after: texts(root), timers: timers.length }));
""")
        self.assertEqual(got["empty"], ["No matches yet."])
        self.assertEqual(got["line"], "article")  # once a match comes, only the match
        self.assertNotIn("No matches yet.", got["after"])
        self.assertEqual(got["sizes"], [{"width": 320, "height": 240}])
        self.assertEqual(got["timers"], 1)  # nothing to refresh while there is no match

    def test_a_refused_call_never_says_there_are_no_matches(self):
        got = self.run_card(r"""
const init = posted.find(m => m.method === "ui/initialize");
host({ jsonrpc: "2.0", id: init.id, result: {} });
await tick();
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { isError: true,
  content: [{ type: "text", text: "No such match." }], structuredContent: { matches: [] } } });
const refused = texts(root);
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { isError: true,
  content: [{ type: "text", text: "No such match." }] } });
console.log(JSON.stringify({ refused, again: texts(root) }));
""")
        self.assertNotIn("No matches yet.", got["refused"])
        self.assertNotIn("No matches yet.", got["again"])

    def test_it_stops_on_teardown_and_writes_only_text(self):
        got = self.run_card(r"""
const init = posted.find(m => m.method === "ui/initialize");
host({ jsonrpc: "2.0", id: init.id, result: {} });
await tick();
host({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: { match:
  { match_id: "i2", state: "pending", other_shown: { first_name: "<b>Ann</b>" } } } } });
const before = timers.length;
host({ jsonrpc: "2.0", id: 77, method: "ui/resource-teardown", params: {} });
const answered = posted.find(m => m.id === 77);
const pending = timers.length;
timers[timers.length - 1].f();
console.log(JSON.stringify({ answered, before, pending, calls: posted.filter(m => m.method === "tools/call").length,
  drawn: texts(root) }));
""")
        self.assertEqual(got["answered"], {"jsonrpc": "2.0", "id": 77, "result": {}})
        self.assertEqual(got["calls"], 0)  # torn down: no refresh
        self.assertIn("<b>Ann</b>", got["drawn"])  # as text, never markup
        page = (WEB / "match-card.html").read_text()
        self.assertNotIn("innerHTML", page)
        self.assertIn("textContent", page)


if __name__ == "__main__":
    unittest.main()
