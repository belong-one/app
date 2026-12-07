"""A wish about them that only repeats the person's own detail (SPEC §5).

What two people share already shows from both their own details, and the Matchmaker AI reads a wish that isn't met as
close at most, so a wish whose every value is already among the person's own detail of that name only narrows who
matches. Code never takes one off (whether the person said the other should have it is the agent's to judge): each save
with one tells the agent (agent_llm.WISH_MIRRORS), and its instructions say a wish never just repeats their own
details. Examples are unlike the reported case. No test calls the network: model agents are scripted stand-ins."""
from __future__ import annotations

import unittest

from belong.agent import detail_row
from belong.agent_llm import SYSTEM_PROMPT, WISH_MIRRORS, ClaudeAgent, mirror_wishes
from belong.demo import DemoSession
from belong.schema import SHOWN
from tests.helpers import born, gender_of
from tests.test_agent_llm import ScriptedClient, det, reply, text, tool
from tests.test_kept_changes import args


def row(about, name, *values):
    return detail_row(about, name, "same", (), values)


def pen_pal(*wish):
    return args(intent="Looking for a pen pal who writes letters, from Porto.",
                fields=[("city", "Porto", SHOWN), ("country", "Portugal", SHOWN), ("seeking", "a pen pal", SHOWN),
                        ("offering", "a pen pal", SHOWN), ("headline", "Writing letters from Porto", SHOWN)],
                details=[det("writing topics", "gardening", "astronomy", "old maps"),
                         det("writing topics", *wish, about="them", required=False)])


class MirrorWishes(unittest.TestCase):
    def test_a_wish_inside_their_own_detail_is_a_mirror(self):
        rows = [row("me", "writing topics", "gardening", "astronomy"), row("them", "writing topics", "Astronomy")]
        self.assertEqual(mirror_wishes(rows), ["writing topics"])

    def test_a_wish_that_asks_for_something_of_its_own_is_not(self):
        rows = [row("me", "writing topics", "gardening"), row("them", "writing topics", "gardening", "poetry")]
        self.assertEqual(mirror_wishes(rows), [])
        self.assertEqual(mirror_wishes([row("them", "writing topics", "gardening")]), [])  # nothing of theirs
        self.assertEqual(mirror_wishes([row("me", "writing topics", "gardening"),
                                        row("them", "letter length", "gardening")]), [])  # another detail

    def test_the_agent_is_told_after_a_save_with_one_and_only_then(self):
        for wish, told in ((("gardening", "old maps"), True), (("calligraphy",), False)):
            with self.subTest(wish=wish):
                client = ScriptedClient(reply(tool(pen_pal(*wish))), reply(text("Saved.")))
                s = DemoSession(seed=7, agent=ClaudeAgent(client=client))
                s.run_inline = True
                s.verify("A", "Noor", born(36), gender_of("Noor"))
                s.agent_message("A", "Looking for a pen pal from Porto, I write about gardening, astronomy and old maps.")
                result = client.requests[1]["messages"][-1]["content"][0]
                self.assertFalse(result.get("is_error"))  # a note, never a refusal: the save went through
                note = WISH_MIRRORS.format(name="writing topics")
                (self.assertIn if told else self.assertNotIn)(note, result["content"])
                keys = [f["key"] for f in s.slots["A"].listing().draft["fields"]]
                self.assertIn("them:writing topics", keys)  # code never takes it off: that's the agent's call

    def test_the_instructions_say_a_wish_never_just_repeats_their_own_details(self):
        self.assertIn("A wish never just repeats their own details", SYSTEM_PROMPT)
        self.assertIn("check it against what's on the profile", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
