"""Which OpenAI model each use runs on, and when a use steps up to the stronger one (SPEC §3, §8.3). OPEN SOURCE.

Read by the Matchmaker AI's judge (matchmaker_openai.py, published) and by the personal agents (agent_openai.py), so
anyone can see which model judges a pair and why. Standard library only; no network: this file only names models and
decides, by fixed rules that are cheap to check, which one a call goes to.

Two tiers, mostly the first:
  LUNA   gpt-6-luna: about a tenth of TERRA's price per token, fast, higher rate limits, level with TERRA on many
         short structured tasks. It makes things up far more often (a hallucination rate of about 79% against 34% on
         one public measure) and is much weaker on hard reasoning. Over Chat Completions it calls tools only with
         reasoning_effort "none".
  TERRA  gpt-6.1-terra: far more faithful to what it is shown and much stronger at reasoning, for 10x the price. Over
         Chat Completions it lists structured outputs (a JSON schema) as supported, though OpenAI doesn't say so for
         reasoning on (the judge moves to plain JSON by itself if the server refuses a format), and it calls tools only
         through the Responses API, which this app doesn't use yet (chat_tools below). The judge and the one-listing
         check call no tools, so they run on it over Chat Completions.

Every use, its tier, its reasoning effort and why (ROUTES):
  listing, edit, reword, info, main   LUNA, effort "none": strict tool calls over Chat Completions, which LUNA makes
      only at "none" (also the fastest and cheapest). Raising LUNA's effort instead of stepping up costs more than
      TERRA at low and is slow (about 85 s to a first token at its highest), so it never does.
  persona   LUNA, "none": a few friendly sentences in a JSON schema; TERRA's nicer writing isn't worth 10x here.
  judge     TERRA, "low": whether two listings give each other what they want is where faithfulness to the shown text
      matters most, and TERRA's lower hallucination and stronger reasoning pay for themselves; one short verdict per
      pair keeps it cheap (a request of 1-3k tokens costs about a cent).
  hunt      TERRA, "low": whether one listing alone seems to hunt one particular person is a reasoning question (is
      this listing really after one particular person, or only specific?), so the stronger reasoner decides every
      such case from the start; it is a tiny request, once per version of a listing, so TERRA's price hardly shows.
      If TERRA isn't available to the key, LUNA answers instead (the fallback below). Whichever answered, a flag
      stands: the check can only drop pairs (the AI only ever stricter), so nothing is ever asked to clear a flag,
      which would flag a listing only when two models both said so, weaker than either alone. An unreadable answer
      or a refusal is no answer: the listing hasn't passed, and it is asked again later, checked again before each
      send.

When a use steps up to TERRA (escalate), by fixed rules only:
  - a tool use (listing, edit, reword, info, main): after TOOL_ERRORS_TO_ESCALATE rounds in a row whose tool calls were
    refused (unreadable arguments, or the draft's fixed checks said no), or for a listing turn whose message is longer
    than LONG_TURN_CHARS (long, many-detail turns are where LUNA drops or invents details). Only if the TERRA model
    can call tools over Chat Completions (chat_tools): the default gpt-6.1-terra can't, so by default these stay on
    LUNA and the step up is recorded as skipped. Setting OPENAI_TERRA_MODEL to a model that can turns it on.
  - judge, hunt and persona never step up: the judge and the one-listing check already run on TERRA, and the persona
    isn't worth it.

If a model isn't available to the key (an unknown model), the call falls back once to the other tier's model, if that
one can do what the use needs, and the fallback is recorded; otherwise it fails as before.

The ids are the research's (OpenAI's model pages and changelog, checked 2026-11-10): the newest of each tier. There is
no gpt-6.1-luna (the 6.1 line has only Sol and Terra), and neither model has dated snapshots or aliases on OpenAI's
pages. Each is a default only, overridable without code:
  OPENAI_LUNA_MODEL, OPENAI_TERRA_MODEL     the two tiers' models
  OPENAI_MODEL                              pins every personal-agent tool use to one model (no tiers, no step up), and
                                            the judge too unless OPENAI_MATCHMAKER_MODEL is set
  OPENAI_CHAT_MODEL                         the persona's model
  OPENAI_MATCHMAKER_MODEL                   pins every judge request (pairs and one-listing checks) to one model

Embeddings (embed): EMBEDDING_MODEL, text-embedding-3-small, overridable with OPENAI_EMBEDDING_MODEL. The Matchmaker
AI's embedder (matchmaker_openai.OpenAIEmbedder) turns the same redacted entries the judge is sent into vectors, and
those vectors only order which candidates the judge reads first: the judge decides every pair. So ranking quality, not
judgment, is what it needs: the small model is about a sixth of the large one's price, gives 1536 numbers per text,
reads many languages, and one listing is about 300 tokens, so a whole 5,000-listing board costs cents, and each listing
is sent again only when it changes. It is no chat model, so it has no tier, effort or step up (no Route).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

LUNA, TERRA = "luna", "terra"
TIER_MODELS = {LUNA: "gpt-6-luna", TERRA: "gpt-6.1-terra"}
TIER_ENV = {LUNA: "OPENAI_LUNA_MODEL", TERRA: "OPENAI_TERRA_MODEL"}
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_ENV = "OPENAI_EMBEDDING_MODEL"
# Numbers per vector asked of a model that can shorten its vectors (the text-embedding-3 family): a full batch of
# vectors at full length is bigger than the client reads back (matchmaker_openai.MAX_RESPONSE_BYTES), and ordering
# candidates needs no more.
EMBEDDING_DIMENSIONS = 512
EMBEDDING_WHY = ("orders which candidates the judge reads first, never decides; cheap, multilingual, sent again only "
                 "when a listing changes")

TOOL_ERRORS_TO_ESCALATE = 2  # tool rounds in a row whose calls were refused before a tool use steps up
LONG_TURN_CHARS = 1200  # a listing turn whose message is longer than this starts on the step-up model


@dataclass(frozen=True)
class Route:
    """One use: its tier, its reasoning effort, the tier it may step up to (or None), whether it calls tools, the
    environment variables that pin it to one model (the first one set wins), and why."""
    tier: str
    effort: str
    escalate: str | None
    tools: bool
    pins: tuple
    why: str


_AGENT = ("OPENAI_MODEL",)
ROUTES = {
    "listing": Route(LUNA, "none", TERRA, True, _AGENT, "strict tool calls on every turn; LUNA calls tools only at "
                                                        "'none'"),
    "edit": Route(LUNA, "none", TERRA, True, _AGENT, "the same tool loop, bringing a profile in line with a change"),
    "reword": Route(LUNA, "none", TERRA, True, _AGENT, "a short rewording of two fields"),
    "info": Route(LUNA, "none", TERRA, True, _AGENT, "simple extraction into private info, read strictly"),
    "main": Route(LUNA, "none", TERRA, True, _AGENT, "routing a request to the person's own tools"),
    "persona": Route(LUNA, "none", None, False, ("OPENAI_CHAT_MODEL",), "a few friendly sentences in a JSON schema"),
    "judge": Route(TERRA, "low", None, False, ("OPENAI_MATCHMAKER_MODEL", "OPENAI_MODEL"),
                   "pair verdicts, where faithfulness to the shown text matters most"),
    "hunt": Route(TERRA, "low", None, False, ("OPENAI_MATCHMAKER_MODEL", "OPENAI_MODEL"),
                  "one listing alone, decided by the stronger reasoner; LUNA if TERRA isn't available; a flag "
                  "stands and nothing clears it"),
}


def tier_model(tier: str, env=None) -> str:
    """The model of a tier: its environment variable, else the default id."""
    env = os.environ if env is None else env
    return (env.get(TIER_ENV[tier]) or "").strip() or TIER_MODELS[tier]


def pinned(use: str, env=None):
    """The model this use is pinned to by an environment variable (ROUTES[use].pins, the first one set), or None."""
    env = os.environ if env is None else env
    return next(((env.get(k) or "").strip() for k in ROUTES[use].pins if (env.get(k) or "").strip()), None)


def model_for(use: str, env=None) -> str:
    """The model a use starts on: pinned, else its tier's."""
    return pinned(use, env) or tier_model(ROUTES[use].tier, env)


def escalation_for(use: str, env=None):
    """The model a use may step up to, or None: none while the use is pinned, or when it has no step up, or when it is
    the model it starts on, or (for a tool use) when that model can't call tools over Chat Completions at the effort it
    would run at (chat_tools)."""
    route = ROUTES[use]
    if route.escalate is None or pinned(use, env):
        return None
    model = tier_model(route.escalate, env)
    if model == model_for(use, env) or (route.tools and not chat_tools(model, route.effort)):
        return None
    return model


def fallback_for(use: str, model: str, env=None):
    """The model to try once when `model` isn't available to the key: the other tier's, if it can do what the use needs
    (chat_tools for a tool use), else None."""
    route = ROUTES[use]
    for tier in (LUNA, TERRA):
        other = tier_model(tier, env)
        if other != model and (not route.tools or chat_tools(other, effort(other, route.effort) or "none")):
            return other
    return None


# Models that call tools over Chat Completions only through the Responses API (OpenAI's model pages, November 2026).
_TOOLS_NEED_RESPONSES = re.compile(r"gpt-6(?:\.\d+)?-(?:terra|sol|astra)\b")
# Models that call tools over Chat Completions only with reasoning_effort "none".
_TOOLS_ONLY_WITHOUT_REASONING = re.compile(r"gpt-6(?:\.\d+)?-luna\b")


def chat_tools(model: str, reasoning: str) -> bool:
    """Can this model call tools over Chat Completions at this reasoning effort? A fixed rule from the model's id."""
    if _TOOLS_NEED_RESPONSES.match(model):
        return False
    if _TOOLS_ONLY_WITHOUT_REASONING.match(model):
        return reasoning in ("none", None)
    return True


_GPT6 = re.compile(r"gpt-6")
_GPT5X = re.compile(r"gpt-5\.\d")  # gpt-5.1 and later take "none"
_GPT5 = re.compile(r"gpt-5")  # gpt-5, gpt-5-mini and gpt-5-nano: "minimal" is their lowest
_O = re.compile(r"o\d")


def effort(model: str, wanted: str):
    """The reasoning_effort to send for this model, or None to send none: the effort as routed for the GPT-6 family and
    gpt-5.1 on; for gpt-5 itself its lowest is "minimal"; for o-series models "low" at the least; for any other model
    (another server's) none at all, since not every server takes it."""
    if _GPT6.match(model) or _GPT5X.match(model):
        return wanted
    if _GPT5.match(model):
        return "minimal" if wanted == "none" else wanted if wanted in ("low", "medium", "high") else "high"
    if _O.match(model):
        return "low" if wanted in ("none", "low") else wanted if wanted in ("medium", "high") else "high"
    return None


def embedding_dimensions(model: str):
    """The vector length to ask this embeddings model for, or None (it can't be asked: its own length)."""
    return EMBEDDING_DIMENSIONS if str(model or "").startswith("text-embedding-3") else None


def embedding_model(env=None) -> str:
    """The embedder's model: OPENAI_EMBEDDING_MODEL, else EMBEDDING_MODEL."""
    env = os.environ if env is None else env
    return (env.get(EMBEDDING_ENV) or "").strip() or EMBEDDING_MODEL


def table(env=None) -> list:
    """The routing table as it stands with these settings, for the presenter and the docs: one row per use."""
    rows = []
    for use, route in ROUTES.items():
        model = model_for(use, env)
        rows.append({"use": use, "tier": route.tier if not pinned(use, env) else "pinned", "model": model,
                     "effort": effort(model, route.effort), "escalates_to": escalation_for(use, env),
                     "why": route.why})
    pin = (((os.environ if env is None else env).get(EMBEDDING_ENV)) or "").strip()
    rows.append({"use": "embed", "tier": "pinned" if pin else "embedding", "model": embedding_model(env),
                 "effort": None, "escalates_to": None, "why": EMBEDDING_WHY})
    return rows
