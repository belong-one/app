"""Tests never call the network (CLAUDE.md): whatever the shell exports, the demo's Matchmaker runs on the rules here
unless a test passes a stub judge (DemoSession(matchmaker=judge)) or sets the choice itself, so a key in the
environment never makes a test ask a model. Stripe likewise: its keys are taken out of the environment, and the Stripe
client's one socket (stripe_api._http) raises if anything ever reaches it; tests pass a stub (stripe_fake.FakeStripe)."""
import os

os.environ["BELONG_MATCHMAKER"] = "rules"
# Belong's review of public badge names likewise (badge_review.py): none unless a test passes a stub reviewer
# (DemoSession(badge_reviewer=stub)), so a model agent's key never makes a test ask a model to review a name.
os.environ["BELONG_BADGE_REVIEW"] = "rules"
# Belong's proof check of public badge applications likewise (proof_check.py): none unless a test passes a stub checker
# (DemoSession(proof_checker=stub)) or a stub HTTP layer (OpenAIProofChecker(post=stub)), so no test sends a proof anywhere.
os.environ["BELONG_PROOF_CHECK"] = "rules"
# Text messages and the ID check (belong/switches.py) are off unless BELONG_VERIFY=on, and off is the server's default.
# The suite's tests that exercise them (signing up by text message, the ID check, Verified marks, verified people only,
# staff verification) run with the switch on, set here whatever the shell exports; tests/test_verify_off.py turns it
# off in each of its tests (DemoSession(verify=False), or verify_on on the server's session), and checks that unset
# means off and that every surface hides them then.
os.environ["BELONG_VERIFY"] = "on"
# The message channel (belong/channel.py) is off unless BELONG_CHANNEL=on, and off is the server's default too. The
# suite's tests of the channel run with it on, set here whatever the shell exports; tests/test_channel_off.py turns it
# off in each of its tests (DemoSession(channel=False), or channel_on on the server's session) and checks that unset
# means off and that every surface hides it then.
os.environ["BELONG_CHANNEL"] = "on"
# A model agent's key likewise: real accounts' sessions pick OpenAI's model agent whenever OPENAI_API_KEY is set, so a
# test sets one itself (with a stub HTTP layer) when it wants one.
for _name in ("STRIPE_SECRET_KEY", "STRIPE_PUBLISHABLE_KEY", "STRIPE_WEBHOOK_SECRET", "OPENAI_API_KEY"):
    os.environ.pop(_name, None)


def _no_network(*args, **kwargs):
    raise AssertionError("A test reached Stripe's network layer (stripe_api._http): pass http= a stub.")


from belong import stripe_api as _stripe_api  # noqa: E402

_stripe_api._http = _no_network
