"""Tests never call the network (CLAUDE.md). Matching is the Matchmaker AI's, so every session in the suite gets the
suite's stand-ins for its judge and embedder (tests.helpers.stub_judge, stub_embedder) unless the test passes its own
(DemoSession(matchmaker=judge, embedder=...)) or None for none; the Matchmaker AI's client's one socket
(matchmaker_openai._http_post) raises if anything ever reaches it (tests of the client pass post= a stub), and its keys
and endpoints are taken out of the environment, so a key in the shell never makes a test ask a model. Stripe likewise:
its keys are taken out of the environment, and the Stripe client's one socket (stripe_api._http) raises if anything ever
reaches it; tests pass a stub (stripe_fake.FakeStripe)."""
import os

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
for _name in ("STRIPE_SECRET_KEY", "STRIPE_PUBLISHABLE_KEY", "STRIPE_WEBHOOK_SECRET", "OPENAI_API_KEY",
              "BELONG_MATCHMAKER_KEY", "BELONG_MATCHMAKER_URL", "BELONG_EMBEDDINGS_URL", "BELONG_EMBEDDINGS_KEY"):
    os.environ.pop(_name, None)


def _no_network(*args, **kwargs):
    raise AssertionError("A test reached Stripe's network layer (stripe_api._http): pass http= a stub.")


def _no_matchmaker_network(*args, **kwargs):
    if kwargs.get("opener") is not None:  # a test's own in-process opener, which reaches no network
        return _real_http_post(*args, **kwargs)
    raise AssertionError("A test reached the Matchmaker AI's network layer (matchmaker_openai._http_post): pass post= a "
                         "stub.")


from belong import matchmaker_openai as _matchmaker_openai  # noqa: E402
from belong import stripe_api as _stripe_api  # noqa: E402

_stripe_api._http = _no_network
_real_http_post = _matchmaker_openai._http_post
_matchmaker_openai._http_post = _no_matchmaker_network

# The stand-ins as every session's default: a session left on "auto" (the product's choice of OpenAI's model) gets the
# suite's stub judge and embedder instead, so matching runs as it does with the Matchmaker AI, with no network. A test
# of a session with no Matchmaker AI passes matchmaker=None.
from belong import demo as _demo  # noqa: E402
from tests.helpers import stub_embedder as _stub_embedder, stub_judge as _stub_judge  # noqa: E402

_session_init = _demo.DemoSession.__init__


def _with_stand_ins(self, *args, **kwargs):
    if kwargs.get("matchmaker", "auto") == "auto" and len(args) < 3:
        kwargs["matchmaker"] = _stub_judge
        if kwargs.get("embedder", "auto") == "auto":
            kwargs["embedder"] = _stub_embedder
    elif kwargs.get("embedder", "auto") == "auto" and callable(kwargs.get("matchmaker")):
        kwargs["embedder"] = _stub_embedder
    _session_init(self, *args, **kwargs)


_demo.DemoSession.__init__ = _with_stand_ins

# A simulated week likewise: a run given no judge gets the stand-ins.
from belong import sim as _sim  # noqa: E402

_sim_run = _sim.run


def _run_with_stand_ins(*args, **kwargs):
    if kwargs.get("judge") is None and kwargs.get("matcher") is None and len(args) < 3:
        kwargs["judge"] = _stub_judge
        kwargs.setdefault("embedder", _stub_embedder)
    return _sim_run(*args, **kwargs)


_sim.run = _run_with_stand_ins
