"""Tests never call the network (CLAUDE.md): whatever the shell exports, the demo's Matchmaker runs on the rules here
unless a test passes a stub judge (DemoSession(matchmaker=judge)) or sets the choice itself, so a key in the
environment never makes a test ask a model. Stripe likewise: its keys are taken out of the environment, and the Stripe
client's one socket (stripe_api._http) raises if anything ever reaches it; tests pass a stub (stripe_fake.FakeStripe)."""
import os

os.environ["BELONG_MATCHMAKER"] = "rules"
for _name in ("STRIPE_SECRET_KEY", "STRIPE_PUBLISHABLE_KEY", "STRIPE_WEBHOOK_SECRET"):
    os.environ.pop(_name, None)


def _no_network(*args, **kwargs):
    raise AssertionError("A test reached Stripe's network layer (stripe_api._http): pass http= a stub.")


from belong import stripe_api as _stripe_api  # noqa: E402

_stripe_api._http = _no_network
